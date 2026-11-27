from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.analytics.infrastructure.services import AnalyticsServices
from nexo.bootstrap.settings import Settings
from nexo.catalog.domain.schema import public_schema
from nexo.catalog.infrastructure.repositories import (
    CategoryRepository,
    DatasetRepository,
    VersionRepository,
)
from nexo.gis.infrastructure.services import GISServices
from nexo.records.infrastructure.models import RecordModel
from nexo.records.infrastructure.services import RecordsServices
from nexo.shared.domain.errors import NotFoundError
from nexo.shared.domain.pagination import PageParams
from nexo.tenancy.infrastructure.repositories import TenantRepository


class PublicationService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.datasets = DatasetRepository(session)
        self.versions = VersionRepository(session)
        self.categories = CategoryRepository(session)
        self.tenants = TenantRepository(session)
        self.records = RecordsServices.build(settings).service(session)
        self.gis = GISServices.build(settings).service(session)
        self.analytics = AnalyticsServices.build(settings).service(session)

    async def portal(self, tenant_id: UUID) -> dict[str, Any]:
        rows, total = await self.datasets.list_public(tenant_id, PageParams(limit=6))
        datasets = [_public_card(dataset, version) for dataset, version in rows]
        dashboards = await self.analytics.public_list(tenant_id)
        tenant = await self.tenants.get(tenant_id)
        legal = (tenant.settings or {}).get("legal", {}) if tenant else {}
        categories = await self.categories.list(tenant_id)
        return {
            "datasets": datasets,
            "dashboard_total": len(dashboards),
            "dataset_total": total,
            "dashboards": dashboards[:3],
            "categories": [
                {"id": str(item.id), "key": item.key, "name": item.name} for item in categories
            ],
            "legal": {
                "privacy": legal.get("privacy")
                or (
                    "Los datos publicados son de carácter público. "
                    "No se publican campos restringidos."
                ),
                "terms": legal.get("terms")
                or "Uso libre con atribución. Consulta la licencia de cada dataset.",
                "contact": legal.get("contact") or "Datos abiertos de la organización.",
            },
        }

    async def dataset_detail(self, tenant_id: UUID, dataset_id: UUID) -> dict[str, Any]:
        dataset = await self.datasets.get(tenant_id, dataset_id)
        if dataset is None or dataset.status != "active" or dataset.visibility != "public":
            raise NotFoundError("Dataset no encontrado.")
        version = await self.versions.published(dataset.id)
        if version is None:
            raise NotFoundError("Dataset no encontrado.")
        count, updated = (
            await self.session.execute(
                select(func.count(), func.max(RecordModel.updated_at)).where(
                    RecordModel.tenant_id == tenant_id,
                    RecordModel.dataset_id == dataset.id,
                    RecordModel.is_deleted.is_(False),
                )
            )
        ).one()
        stamp = updated or dataset.updated_at
        return {
            "dataset": {
                "id": str(dataset.id),
                "slug": dataset.slug,
                "name": dataset.name,
                "description": dataset.description,
                "license": dataset.license,
                "tags": dataset.tags,
                "dcat": dataset.dcat,
                "updated_at": stamp.isoformat() if stamp else None,
            },
            "version": version.version_number,
            "schema": public_schema(version.schema),
            "record_count": int(count or 0),
        }

    async def sitemap(self, tenant_id: UUID, base_url: str) -> str:
        rows, _total = await self.datasets.list_public(tenant_id, PageParams(limit=200))
        dashboards = await self.analytics.public_list(tenant_id)
        entries = [base_url + path for path in ("/", "/catalogo", "/mapa", "/tableros", "/api")]
        entries.extend(f"{base_url}/catalogo/{dataset.id}" for dataset, _version in rows)
        entries.extend(f"{base_url}/tableros/{dashboard['slug']}" for dashboard in dashboards)
        body = "".join(f"  <url><loc>{_xml(value)}</loc></url>\n" for value in entries)
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            f"{body}</urlset>\n"
        )

    async def export(
        self,
        tenant_id: UUID,
        dataset_id: UUID,
        *,
        fmt: str,
        filters: list[str] | None = None,
        bbox: str | None = None,
    ) -> tuple[str, str, bytes]:
        if fmt == "shapefile":
            return await self.gis.public_export(
                tenant_id, dataset_id, fmt=fmt, filters=filters, bbox=bbox
            )
        return await self.records.public_export(
            tenant_id, dataset_id, fmt=fmt, filters=filters, bbox=bbox
        )


def _xml(value: str) -> str:
    return (
        value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )


def _public_card(dataset: Any, version: Any) -> dict[str, Any]:
    schema = public_schema(version.schema)
    return {
        "id": str(dataset.id),
        "slug": dataset.slug,
        "name": dataset.name,
        "description": dataset.description,
        "license": dataset.license,
        "tags": dataset.tags,
        "dcat": dataset.dcat,
        "updated_at": dataset.updated_at.isoformat() if dataset.updated_at else None,
        "version": version.version_number,
        "field_count": len(schema.get("fields", [])),
    }
