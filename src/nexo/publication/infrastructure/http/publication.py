from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.bootstrap.container import get_platform_session
from nexo.publication.application.service import PublicationService
from nexo.tenancy.domain.tenant import TenantContext
from nexo.tenancy.infrastructure.http.dependencies import require_tenant

router = APIRouter(prefix="/api/v1/public", tags=["publication"])
sitemap_router = APIRouter(tags=["publication"])


def _service(request: Request, session: AsyncSession) -> PublicationService:
    return PublicationService(session, request.app.state.container.settings)


@router.get("/portal", summary="Resumen del portal público")
async def portal(
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> dict:
    payload = await _service(request, session).portal(tenant.id)
    payload["tenant"] = {
        "slug": tenant.slug,
        "name": tenant.name,
        "branding": tenant.branding,
    }
    return payload


@sitemap_router.get("/sitemap.xml", summary="Sitemap público")
async def sitemap(
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> Response:
    scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("host", "localhost")
    content = await _service(request, session).sitemap(tenant.id, f"{scheme}://{host}")
    return Response(content=content, media_type="application/xml")


@router.get("/datasets/{dataset_id}", summary="Detalle público de un dataset")
async def public_dataset(
    dataset_id: UUID,
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> dict:
    return await _service(request, session).dataset_detail(tenant.id, dataset_id)


@router.get("/datasets/{dataset_id}/export", summary="Descarga pública de un dataset")
async def public_export(
    dataset_id: UUID,
    request: Request,
    format: str = Query(default="csv", pattern="^(csv|geojson|kml|shapefile)$"),
    filter: list[str] | None = Query(default=None),
    bbox: str | None = Query(default=None),
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> Response:
    content_type, filename, content = await _service(request, session).export(
        tenant.id, dataset_id, fmt=format, filters=filter, bbox=bbox
    )
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )
