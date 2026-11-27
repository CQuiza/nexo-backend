from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.domain.models import Actor
from nexo.bootstrap.logging import get_request_id
from nexo.catalog.infrastructure.http.dependencies import catalog_actor
from nexo.identity.infrastructure.http.dependencies import get_tenant_session
from nexo.records.application.service import RecordService
from nexo.records.infrastructure.http.schemas import (
    RecordCreateRequest,
    RecordIndexResponse,
    RecordPageResponse,
    RecordResponse,
    RecordUpdateRequest,
    RevisionResponse,
)
from nexo.records.infrastructure.services import RecordsServices
from nexo.tenancy.infrastructure.http.dependencies import client_meta

router = APIRouter(prefix="/api/v1", tags=["records"])


def _service(request: Request, session: AsyncSession) -> RecordService:
    services: RecordsServices = request.app.state.container.records
    return services.service(session)


@router.get(
    "/catalog/datasets/{dataset_id}/records",
    response_model=RecordPageResponse,
    summary="Listar registros",
)
async def list_records(
    dataset_id: UUID,
    request: Request,
    q: str | None = Query(default=None, max_length=300),
    filter: list[str] | None = Query(default=None),
    bbox: str | None = Query(default=None),
    sort: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    include_total: bool = Query(default=False),
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> RecordPageResponse:
    page = await _service(request, session).list_records(
        actor,
        dataset_id,
        filters=filter,
        query=q,
        bbox=bbox,
        sort=sort,
        cursor=cursor,
        limit=limit,
        include_total=include_total,
    )
    return RecordPageResponse(
        items=[RecordResponse.from_domain(item) for item in page.items],
        next_cursor=page.next_cursor,
        total=page.total,
    )


@router.post(
    "/catalog/datasets/{dataset_id}/records",
    response_model=RecordResponse,
    status_code=201,
    summary="Crear o upsert de registro",
)
async def create_record(
    dataset_id: UUID,
    payload: RecordCreateRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> RecordResponse:
    ip, user_agent = client_meta(request)
    record = await _service(request, session).create(
        actor,
        dataset_id,
        attributes=payload.attributes,
        geometry=payload.geometry,
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return RecordResponse.from_domain(record)


@router.patch(
    "/records/{record_id}",
    response_model=RecordResponse,
    summary="Actualizar registro",
)
async def update_record(
    record_id: UUID,
    payload: RecordUpdateRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> RecordResponse:
    ip, user_agent = client_meta(request)
    record = await _service(request, session).update(
        actor,
        record_id,
        attributes=payload.attributes,
        geometry=payload.geometry,
        expected_revision=payload.expected_revision,
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return RecordResponse.from_domain(record)


@router.delete(
    "/records/{record_id}",
    response_model=RecordResponse,
    summary="Borrar registro lógicamente",
)
async def delete_record(
    record_id: UUID,
    request: Request,
    expected_revision: int | None = Query(default=None),
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> RecordResponse:
    ip, user_agent = client_meta(request)
    record = await _service(request, session).delete(
        actor,
        record_id,
        expected_revision=expected_revision,
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return RecordResponse.from_domain(record)


@router.get(
    "/records/{record_id}/revisions",
    response_model=list[RevisionResponse],
    summary="Historial del registro",
)
async def record_history(
    record_id: UUID,
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    before_id: int | None = Query(default=None),
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> list[RevisionResponse]:
    revisions = await _service(request, session).history(
        actor, record_id, limit=limit, before_id=before_id
    )
    return [RevisionResponse.from_domain(item) for item in revisions]


@router.post(
    "/catalog/datasets/{dataset_id}/indexes/rebuild",
    response_model=RecordIndexResponse,
    summary="Reconstruir índices dinámicos",
)
async def rebuild_indexes(
    dataset_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> RecordIndexResponse:
    result = await _service(request, session).rebuild_indexes(actor, dataset_id)
    return RecordIndexResponse(**result)


@router.get(
    "/catalog/datasets/{dataset_id}/records/export",
    summary="Exportar registros",
)
async def export_records(
    dataset_id: UUID,
    request: Request,
    format: str = Query(default="csv", pattern="^(csv|geojson|kml)$"),
    q: str | None = Query(default=None, max_length=300),
    filter: list[str] | None = Query(default=None),
    bbox: str | None = Query(default=None),
    sort: str | None = Query(default=None),
    public_only: bool = Query(default=False),
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> Response:
    content_type, filename, content = await _service(request, session).export(
        actor,
        dataset_id,
        fmt=format,
        filters=filter,
        query=q,
        bbox=bbox,
        sort=sort,
        public_only=public_only,
    )
    return Response(
        content=content,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
