from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.domain.models import Actor
from nexo.bootstrap.container import get_container
from nexo.bootstrap.logging import get_request_id
from nexo.catalog.infrastructure.http.dependencies import catalog_actor
from nexo.identity.infrastructure.http.dependencies import get_tenant_session
from nexo.ingestion.application.service import IngestionService
from nexo.ingestion.domain.security import validate_upload_request
from nexo.ingestion.infrastructure.http.schemas import (
    JobCreatedResponse,
    JobCreateRequest,
    JobResponse,
    MappingRequest,
)
from nexo.ingestion.infrastructure.services import IngestionServices

router = APIRouter(prefix="/api/v1/ingestion", tags=["ingestion"])


def _service(request: Request, session: AsyncSession) -> IngestionService:
    services: IngestionServices = request.app.state.container.ingestion
    return services.service(session)


def _enqueue_parse(job_id: UUID, tenant_id: UUID) -> None:
    from nexo.workers.tasks.ingestion import parse_job_task

    parse_job_task.delay(str(job_id), str(tenant_id))


@router.post(
    "/jobs", response_model=JobCreatedResponse, status_code=201, summary="Crear job de ingesta"
)
async def create_job(
    payload: JobCreateRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> JobCreatedResponse:
    created = await _service(request, session).create_job(
        actor,
        dataset_id=payload.dataset_id,
        filename=payload.filename,
        size_bytes=payload.size_bytes,
        content_type=payload.content_type,
        request_id=get_request_id(),
    )
    return JobCreatedResponse(
        job=JobResponse.from_model(created.job),
        upload_url=created.upload_url,
        expires_at=created.expires_at,
    )


@router.get("/jobs", response_model=list[JobResponse], summary="Jobs de ingesta")
async def list_jobs(
    request: Request,
    dataset_id: UUID | None = Query(default=None),
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> list[JobResponse]:
    jobs = await _service(request, session).list_jobs(actor, dataset_id)
    return [JobResponse.from_model(job) for job in jobs]


@router.get("/jobs/{job_id}", response_model=JobResponse, summary="Detalle del job")
async def get_job(
    job_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> JobResponse:
    job = await _service(request, session).get_job(actor, job_id)
    return JobResponse.from_model(job)


@router.put("/jobs/{job_id}/upload", summary="Subida directa (solo pruebas)")
async def upload_memory(
    job_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict[str, str]:
    body = await request.body()
    await _service(request, session).store_upload(actor, job_id, body)
    return {"status": "uploaded"}


@router.post("/jobs/{job_id}/confirm", response_model=JobResponse, summary="Confirmar subida")
async def confirm_upload(
    job_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> JobResponse:
    container = get_container(request)
    service = _service(request, session)
    job = await service.confirm_upload(actor, job_id, request_id=get_request_id())
    if container.settings.ingestion_sync_processing:
        job = await service.parse_job(job.id, tenant_id=actor.tenant_id)
    else:
        _enqueue_parse(job.id, actor.tenant_id)
    return JobResponse.from_model(job)


@router.put("/jobs/{job_id}/mapping", response_model=JobResponse, summary="Guardar mapeo y validar")
async def set_mapping(
    job_id: UUID,
    payload: MappingRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> JobResponse:
    job = await _service(request, session).set_mapping(
        actor,
        job_id,
        payload.mapping,
        request_id=get_request_id(),
    )
    return JobResponse.from_model(job)


@router.post("/jobs/{job_id}/stage", response_model=JobResponse, summary="Confirmar staging")
async def stage_job(
    job_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> JobResponse:
    job = await _service(request, session).stage(actor, job_id, request_id=get_request_id())
    return JobResponse.from_model(job)


@router.post("/jobs/{job_id}/cancel", response_model=JobResponse, summary="Cancelar job")
async def cancel_job(
    job_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> JobResponse:
    job = await _service(request, session).cancel(actor, job_id)
    return JobResponse.from_model(job)


@router.post("/jobs/{job_id}/retry", response_model=JobResponse, summary="Reintentar job")
async def retry_job(
    job_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> JobResponse:
    container = get_container(request)
    service = _service(request, session)
    job = await service.retry(actor, job_id)
    if container.settings.ingestion_sync_processing:
        job = await service.parse_job(job.id, tenant_id=actor.tenant_id)
    else:
        _enqueue_parse(job.id, actor.tenant_id)
    return JobResponse.from_model(job)


@router.get("/jobs/{job_id}/preview", response_model=list[dict], summary="Previsualización")
async def preview_job(
    job_id: UUID,
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> list[dict]:
    return await _service(request, session).preview(actor, job_id, limit=limit)


@router.get("/jobs/{job_id}/errors.csv", summary="Errores de validación en CSV")
async def errors_csv(
    job_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> Response:
    content = await _service(request, session).errors_csv(actor, job_id)
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="errores.csv"'},
    )


@router.post("/validate-upload", summary="Validar archivo antes de firmar")
async def validate_upload(
    filename: str = Query(min_length=1, max_length=300),
    size_bytes: int = Query(gt=0),
    content_type: str = Query(default="", max_length=120),
) -> dict[str, str]:
    fmt = validate_upload_request(
        filename=filename,
        size_bytes=size_bytes,
        content_type=content_type,
        max_bytes=5 * 1024**3,
    )
    return {"format": fmt}
