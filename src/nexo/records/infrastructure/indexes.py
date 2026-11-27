from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

from sqlalchemy import select, text

from nexo.bootstrap.settings import Settings
from nexo.catalog.domain.models import DatasetField
from nexo.catalog.infrastructure.models import DatasetFieldIndexModel
from nexo.records.infrastructure.models import RecordModel  # noqa: F401
from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database

FIELD_EXPRESSIONS: dict[str, str] = {
    # Las funciones son LEAKPROOF para que los índices puedan usarse con RLS.
    "integer": "nexo_attr_integer(attributes, '{field}')",
    "number": "nexo_attr_float(attributes, '{field}')",
    "date": "nexo_attr_text(attributes, '{field}')",
    "datetime": "nexo_attr_text(attributes, '{field}')",
    "boolean": "nexo_attr_boolean(attributes, '{field}')",
}
GLOBAL_KINDS = {"gin", "gist", "unique"}


class RecordIndexService:
    """Materializa índices de expresión en ``records``.

    El DDL se ejecuta con la conexión de mantenimiento (rol propietario), no
    con el rol de aplicación. Usa CREATE INDEX no concurrente; para tablas
    grandes se programa una ventana de mantenimiento.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def rebuild(
        self, *, tenant_id: UUID, dataset_id: UUID, fields: list[DatasetField]
    ) -> dict[str, int]:
        types = {field.name: field.type for field in fields}
        database = Database(self.settings.maintenance_database_url)
        created = 0
        ready = 0
        failed = 0
        desired: set[str] = set()
        stale: list[str] = []
        try:
            async with database.session(
                RequestContext(is_platform_admin=True, actor_label="record-indexes")
            ) as session:
                rows = (
                    await session.scalars(
                        select(DatasetFieldIndexModel).where(
                            DatasetFieldIndexModel.tenant_id == tenant_id,
                            DatasetFieldIndexModel.dataset_id == dataset_id,
                        )
                    )
                ).all()
                for row in rows:
                    if row.kind in GLOBAL_KINDS:
                        row.status = "ready"
                        ready += 1
                        continue
                    field_type = types.get(row.field_name, "string")
                    expression = FIELD_EXPRESSIONS.get(
                        field_type, "nexo_attr_text(attributes, '{field}')"
                    ).format(field=row.field_name)
                    name = _index_name(dataset_id, row.field_name, row.kind, expression)
                    desired.add(name)
                    try:
                        # Incluye updated_at para que el listado por defecto
                        # (filtro + ORDER BY updated_at) use el índice sin recorrer
                        # la partición completa del dataset. El predicado debe
                        # coincidir con el `is_deleted IS FALSE` que genera el
                        # repositorio para que PostgreSQL acepte el índice parcial.
                        await session.execute(
                            text(
                                f'CREATE INDEX IF NOT EXISTS "{name}" '
                                f"ON public.records ({expression}, updated_at DESC) "
                                f"WHERE dataset_id = '{dataset_id}' AND is_deleted IS FALSE"
                            )
                        )
                        row.status = "ready"
                        created += 1
                    except Exception:
                        row.status = "failed"
                        failed += 1
                stale = await self._stale_indexes(session, dataset_id, desired)
                for name in stale:
                    await session.execute(text(f'DROP INDEX IF EXISTS public."{name}"'))
                await session.flush()
        finally:
            await database.dispose()
        return {"created": created, "ready": ready, "failed": failed, "dropped": len(stale)}

    async def _stale_indexes(self, session: Any, dataset_id: UUID, desired: set[str]) -> list[str]:
        prefix = f"ix_rec_{dataset_id.hex[:10]}_"
        rows = (
            (
                await session.execute(
                    text(
                        "SELECT indexname FROM pg_indexes "
                        "WHERE schemaname = 'public' AND indexname LIKE :prefix"
                    ),
                    {"prefix": f"{prefix}%"},
                )
            )
            .scalars()
            .all()
        )
        return [name for name in rows if name not in desired]


def _index_name(dataset_id: UUID, field_name: str, kind: str, expression: str) -> str:
    safe = "".join(char if char.isalnum() or char == "_" else "_" for char in field_name)
    # El hash de la definición permite que un rebuild reemplace índices cuyo
    # cast u orden cambiaron, sin reutilizar un índice incompatible.
    digest = hashlib.sha1(
        f"{expression}|updated_at DESC|is_deleted IS FALSE".encode()
    ).hexdigest()[:8]
    return f"ix_rec_{dataset_id.hex[:10]}_{safe[:24]}_{kind}_{digest}"
