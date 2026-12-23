from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.bootstrap.container import get_platform_session
from nexo.explorer.application.service import ExplorerService
from nexo.explorer.infrastructure.services import ExplorerServices
from nexo.tenancy.domain.tenant import TenantContext
from nexo.tenancy.infrastructure.http.dependencies import require_tenant

public_router = APIRouter(prefix="/api/v1/public/explorer", tags=["public-explorer"])


def _service(request: Request, session: AsyncSession) -> ExplorerService:
    services: ExplorerServices = request.app.state.container.explorer
    return services.service(session)


@public_router.get(
    "/datasets/{dataset_id}/tiles/{z}/{x}/{y}",
    summary="Tesela MVT temática pública",
)
async def public_dataset_tile(
    dataset_id: UUID,
    z: int,
    x: int,
    y: int,
    request: Request,
    spec: str = Query(..., description="ThematicSpec en base64url"),
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> Response:
    payload, etag = await _service(request, session).tile_public(
        tenant.id,
        dataset_id,
        z=z,
        x=x,
        y=y,
        spec_token=spec,
        if_none_match=request.headers.get("if-none-match"),
    )
    if payload is None:
        return Response(status_code=304, headers={"ETag": etag})
    return Response(
        content=payload,
        media_type="application/vnd.mapbox-vector-tile",
        headers={
            "ETag": etag,
            "Cache-Control": "private, max-age=60",
            "X-Content-Type-Options": "nosniff",
        },
    )
