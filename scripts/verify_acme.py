#!/usr/bin/env python3
"""Verifica que el tenant ACME tenga el contenido mínimo de la demo."""

from __future__ import annotations

import asyncio
import sys

from sqlalchemy import text

from nexo.bootstrap.settings import get_settings
from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database

DATASETS = 10
MIN_RECORDS = {
    "areas-verdes": 20,
    "catastro": 20,
    "contratos": 50,
    "finanzas": 50,
    "licencias": 50,
    "movilidad": 20,
    "obras": 20,
    "poblacion": 50,
    "recaudacion": 50,
    "salud": 20,
}


async def main() -> int:
    database = Database(get_settings().database_url)
    problems: list[str] = []
    try:
        async with database.session(RequestContext(is_platform_admin=True)) as session:
            tenant_id = (
                await session.execute(text("SELECT id FROM tenants WHERE slug = 'acme'"))
            ).scalar_one_or_none()
            if tenant_id is None:
                print("ACME no existe.")
                return 1

            async def scalar(sql: str) -> int:
                return int((await session.execute(text(sql), {"t": tenant_id})).scalar_one())

            datasets = await scalar("SELECT count(*) FROM datasets WHERE tenant_id = :t")
            published = await scalar(
                "SELECT count(*) FROM datasets WHERE tenant_id = :t "
                "AND current_version_id IS NOT NULL"
            )
            draft = await scalar(
                "SELECT count(*) FROM datasets WHERE tenant_id = :t AND current_version_id IS NULL"
            )
            deps = await scalar("SELECT count(*) FROM dependencies WHERE tenant_id = :t")
            users = await scalar(
                "SELECT count(*) FROM users WHERE email IN ("
                "'admin@acme.example.org','reviewer@acme.example.org',"
                "'editor@acme.example.org','viewer@acme.example.org')"
            )
            dashboards = await scalar("SELECT count(*) FROM dashboards WHERE tenant_id = :t")
            widgets = await scalar("SELECT count(*) FROM dashboard_widgets WHERE tenant_id = :t")
            connectors = await scalar(
                "SELECT count(*) FROM connectors WHERE tenant_id = :t AND enabled = false"
            )
            review = await scalar(
                "SELECT count(*) FROM dataset_changesets WHERE tenant_id = :t "
                "AND status IN ('submitted', 'in_review')"
            )
            applied = await scalar(
                "SELECT count(*) FROM dataset_changesets WHERE tenant_id = :t "
                "AND status IN ('applied', 'published')"
            )

            counts = {
                str(slug): int(count)
                for slug, count in (
                    await session.execute(
                        text(
                            "SELECT d.slug, count(r.id) FROM datasets d "
                            "LEFT JOIN records r ON r.dataset_id = d.id AND r.is_deleted = false "
                            "WHERE d.tenant_id = :t GROUP BY d.slug"
                        ),
                        {"t": tenant_id},
                    )
                ).all()
            }
            geometries = {
                str(kind): int(count)
                for kind, count in (
                    await session.execute(
                        text(
                            "SELECT GeometryType(geometry) AS kind, count(*) FROM records "
                            "WHERE tenant_id = :t AND geometry IS NOT NULL GROUP BY kind"
                        ),
                        {"t": tenant_id},
                    )
                ).all()
            }
            private_fields = await scalar(
                "SELECT count(*) FROM dataset_fields WHERE tenant_id = :t AND is_public = false"
            )
            masked_fields = await scalar(
                "SELECT count(*) FROM dataset_fields WHERE tenant_id = :t "
                "AND coalesce(masking, '') <> ''"
            )

            slugs = {
                str(slug)
                for slug in (
                    await session.execute(
                        text("SELECT slug FROM datasets WHERE tenant_id = :t"),
                        {"t": tenant_id},
                    )
                ).scalars()
            }
            missing = set(MIN_RECORDS) - slugs
            if missing:
                problems.append(f"faltan datasets base: {', '.join(sorted(missing))}")
            if published < 9:
                problems.append(f"datasets publicados={published}, esperado >= 9")
            if draft < 1:
                problems.append("falta al menos un dataset en draft")
            if deps < 6:
                problems.append(f"dependencias={deps}, esperado >= 6")
            if users != 4:
                problems.append(f"usuarios demo={users}, esperado 4")
            if dashboards < 4:
                problems.append(f"tableros={dashboards}, esperado >= 4")
            if widgets < 8:
                problems.append(f"widgets={widgets}, esperado >= 8")
            if connectors < 1:
                problems.append("falta el conector de ejemplo deshabilitado")
            if review < 1:
                problems.append("falta un changeset en revisión")
            if applied < 1:
                problems.append("falta un changeset publicado")
            if geometries.get("POLYGON", 0) < 2 * 20:
                problems.append("faltan registros con polígonos")
            if geometries.get("POINT", 0) < 2 * 20:
                problems.append("faltan registros con puntos")
            if geometries.get("LINESTRING", 0) < 20:
                problems.append("faltan registros con líneas")
            if private_fields < 1:
                problems.append("falta al menos un campo restringido")
            if masked_fields < 1:
                problems.append("falta al menos un campo con masking")
            for slug, minimum in MIN_RECORDS.items():
                if counts.get(slug, 0) < minimum:
                    problems.append(
                        f"{slug}={counts.get(slug, 0)} registros, esperado >= {minimum}"
                    )

            print(f"ACME {tenant_id}")
            print(
                f"datasets={datasets} published={published} draft={draft} "
                f"deps={deps} usuarios={users} tableros={dashboards} widgets={widgets}"
            )
            print(f"changesets: en revisión={review}, publicados={applied}")
            print(
                "geometrías: "
                + ", ".join(f"{kind}={count}" for kind, count in sorted(geometries.items()))
            )
            print(
                "registros: "
                + ", ".join(f"{slug}={count}" for slug, count in sorted(counts.items()))
            )
    finally:
        await database.dispose()

    if problems:
        print("\nIncidencias:")
        for problem in problems:
            print(f"- {problem}")
        return 1
    print("\nACME OK")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
