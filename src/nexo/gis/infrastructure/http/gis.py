from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.domain.models import Actor
from nexo.bootstrap.container import get_platform_session
from nexo.bootstrap.metrics import TILE_REQUESTS
from nexo.catalog.infrastructure.http.dependencies import catalog_actor
from nexo.gis.infrastructure.http.schemas import (
    AreaRequest,
    BufferRequest,
    TokenResponse,
    WithinRequest,
)
from nexo.gis.infrastructure.service import GISService
from nexo.gis.infrastructure.services import GISServices
from nexo.identity.infrastructure.http.dependencies import get_tenant_session
from nexo.tenancy.domain.tenant import TenantContext
from nexo.tenancy.infrastructure.http.dependencies import require_tenant

router = APIRouter(prefix="/api/v1/gis", tags=["gis"])
public_router = APIRouter(prefix="/api/v1/public/gis", tags=["public-gis"])


def _service(request: Request, session: AsyncSession) -> GISService:
    services: GISServices = request.app.state.container.gis
    return services.service(session)


@router.get("/layers", summary="Capas geoespaciales disponibles")
async def list_layers(
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> list[dict]:
    return await _service(request, session).list_layers(actor)


@public_router.get("/layers", summary="Capas públicas")
async def public_layers(
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> list[dict]:
    return await _service(request, session).public_layers(tenant.id)


@router.get("/datasets/{dataset_id}/token", response_model=TokenResponse)
async def issue_token(
    dataset_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> TokenResponse:
    data = await _service(request, session).issue_token(actor, dataset_id)
    return TokenResponse(**data)


@router.get("/datasets/{dataset_id}/style", summary="Estilo MapLibre desde metadatos")
async def dataset_style(
    dataset_id: UUID,
    request: Request,
    token: str | None = Query(default=None),
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> dict:
    return await _service(request, session).style(tenant.id, dataset_id, token=token)


@router.get("/datasets/{dataset_id}/tiles/{z}/{x}/{y}", summary="Tesela MVT")
async def dataset_tile(
    dataset_id: UUID,
    z: int,
    x: int,
    y: int,
    request: Request,
    token: str | None = Query(default=None),
    filter: list[str] | None = Query(default=None),
    bbox: str | None = Query(default=None),
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> Response:
    payload, etag = await _service(request, session).tile(
        tenant.id,
        dataset_id,
        z=z,
        x=x,
        y=y,
        token=token,
        filters=filter,
        bbox=bbox,
        if_none_match=request.headers.get("if-none-match"),
    )
    if payload is None:
        TILE_REQUESTS.labels("304").inc()
        return Response(status_code=304, headers={"ETag": etag})
    TILE_REQUESTS.labels("200").inc()
    return Response(
        content=payload,
        media_type="application/vnd.mapbox-vector-tile",
        headers={
            "ETag": etag,
            "Cache-Control": "private, max-age=60",
        },
    )


@router.post("/analysis/area", summary="Área y perímetro")
async def analysis_area(
    payload: AreaRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict:
    return await _service(request, session).area(payload.geometry, crs=payload.crs)


@router.post("/datasets/{dataset_id}/analysis/buffer", summary="Conteo dentro de un buffer")
async def analysis_buffer(
    dataset_id: UUID,
    payload: BufferRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict:
    return await _service(request, session).buffer(
        actor,
        dataset_id,
        geometry=payload.geometry,
        distance_m=payload.distance_m,
        limit=payload.limit,
    )


@router.post("/datasets/{dataset_id}/analysis/within", summary="Features dentro de un polígono")
async def analysis_within(
    dataset_id: UUID,
    payload: WithinRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict:
    return await _service(request, session).within(
        actor, dataset_id, geometry=payload.geometry, limit=payload.limit
    )


@router.get("/datasets/{dataset_id}/analysis/nearest", summary="N más cercanos")
async def analysis_nearest(
    dataset_id: UUID,
    request: Request,
    lon: float = Query(ge=-180, le=180),
    lat: float = Query(ge=-90, le=90),
    limit: int = Query(default=10, ge=1, le=50),
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict:
    return await _service(request, session).nearest(
        actor, dataset_id, lon=lon, lat=lat, limit=limit
    )


@router.get("/datasets/{dataset_id}/export", summary="Exportar capa filtrada")
async def export_layer(
    dataset_id: UUID,
    request: Request,
    format: str = Query(default="geojson", pattern="^(geojson|kml|shapefile)$"),
    filter: list[str] | None = Query(default=None),
    bbox: str | None = Query(default=None),
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> Response:
    content_type, filename, content = await _service(request, session).export_layer(
        actor, dataset_id, fmt=format, filters=filter, bbox=bbox
    )
    return Response(
        content=content,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/wms/capabilities", summary="Proxy de GetCapabilities WMS")
async def wms_capabilities(
    request: Request,
    url: str = Query(min_length=8, max_length=2000),
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> Response:
    content_type, content = await _service(request, session).wms_capabilities(url)
    return Response(
        content=content,
        media_type=content_type,
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/wms/proxy", summary="Proxy de peticiones WMS/WMTS")
async def wms_proxy(
    request: Request,
    url: str = Query(min_length=8, max_length=2000),
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> Response:
    content_type, content = await _service(request, session).wms_proxy(url)
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=300",
        },
    )
