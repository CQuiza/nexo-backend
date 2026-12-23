from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.domain.models import Actor
from nexo.catalog.infrastructure.http.dependencies import catalog_actor
from nexo.explorer.application.service import ExplorerService
from nexo.explorer.infrastructure.services import ExplorerServices
from nexo.identity.infrastructure.http.dependencies import get_tenant_session

router = APIRouter(prefix="/api/v1/explorer", tags=["explorer"])


def _service(request: Request, session: AsyncSession) -> ExplorerService:
    services: ExplorerServices = request.app.state.container.explorer
    return services.service(session)


@router.get("/catalog", summary="Catálogo temático")
async def catalog(
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    _actor: Actor = Depends(catalog_actor),
) -> dict[str, Any]:
    return _service(request, session).catalog()


@router.get("/datasets/{dataset_id}/metadata", summary="Metadatos tematizables del dataset")
async def metadata(
    dataset_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict[str, Any]:
    return await _service(request, session).metadata(actor, dataset_id)


@router.post(
    "/datasets/{dataset_id}/thematic/analyze",
    summary="Analiza una spec temática",
)
async def analyze(
    dataset_id: UUID,
    request: Request,
    payload: dict[str, Any] = Body(...),
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict[str, Any]:
    return await _service(request, session).analyze(actor, dataset_id, payload)


@router.get("/datasets/{dataset_id}/tiles/{z}/{x}/{y}", summary="Tesela MVT temática")
async def dataset_tile(
    dataset_id: UUID,
    z: int,
    x: int,
    y: int,
    request: Request,
    spec: str = Query(..., description="ThematicSpec en base64url"),
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> Response:
    payload, etag = await _service(request, session).tile(
        actor,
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
