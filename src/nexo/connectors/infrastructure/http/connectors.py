from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.infrastructure.http.dependencies import (
    current_actor,
    require_permission,
)
from nexo.bootstrap.container import get_container
from nexo.bootstrap.logging import get_request_id
from nexo.connectors.application.commands import (
    ConnectorPayload,
    UpdateConnectorPayload,
)
from nexo.connectors.application.service import ConnectorService
from nexo.connectors.infrastructure.http.schemas import (
    ConnectorCreateRequest,
    ConnectorPreviewResponse,
    ConnectorResponse,
    ConnectorRunResponse,
    ConnectorTestRequest,
    ConnectorTestResponse,
    ConnectorUpdateRequest,
)
from nexo.connectors.infrastructure.services import ConnectorsServices
from nexo.identity.infrastructure.http.dependencies import get_tenant_session

router = APIRouter(prefix="/api/v1/connectors", tags=["connectors"])


def _service(request: Request, session: AsyncSession) -> ConnectorService:
    services: ConnectorsServices = request.app.state.container.connectors
    return services.service(session)


def _enqueue_run(run_id: UUID, connector_id: UUID, tenant_id: UUID) -> None:
    from nexo.workers.tasks.connectors import run_connector_task

    run_connector_task.delay(str(run_id), str(connector_id), str(tenant_id))


@router.get(
    "",
    response_model=list[ConnectorResponse],
    dependencies=[Depends(require_permission("connector:read"))],
)
async def list_connectors(
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> list[ConnectorResponse]:
    pairs = await _service(request, session).list_connectors(current_actor(request))
    return [ConnectorResponse.from_domain(connector, run) for connector, run in pairs]


@router.post(
    "",
    response_model=ConnectorResponse,
    status_code=201,
    dependencies=[Depends(require_permission("connector:manage"))],
)
async def create_connector(
    payload: ConnectorCreateRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> ConnectorResponse:
    connector = await _service(request, session).create_connector(
        current_actor(request),
        ConnectorPayload(
            name=payload.name,
            dataset_id=payload.dataset_id,
            type=payload.type,
            config=payload.config,
            secrets=payload.secrets,
            mapping=payload.mapping,
            schedule_cron=payload.schedule_cron,
            timezone=payload.timezone,
            enabled=payload.enabled,
            full_refresh=payload.full_refresh,
            incremental_field=payload.incremental_field,
            max_failures=payload.max_failures,
        ),
        request_id=get_request_id(),
    )
    return ConnectorResponse.from_domain(connector)


@router.post(
    "/test",
    response_model=ConnectorTestResponse,
    dependencies=[Depends(require_permission("connector:manage"))],
)
async def test_payload(
    payload: ConnectorTestRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> ConnectorTestResponse:
    result = await _service(request, session).test_payload(
        current_actor(request),
        connector_type=payload.type,
        config=payload.config,
        secrets=payload.secrets,
    )
    return ConnectorTestResponse.model_validate(result)


@router.get(
    "/{connector_id}",
    response_model=ConnectorResponse,
    dependencies=[Depends(require_permission("connector:read"))],
)
async def get_connector(
    connector_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> ConnectorResponse:
    service = _service(request, session)
    connector = await service.get_connector(current_actor(request), connector_id)
    runs = await service.list_runs(current_actor(request), connector_id)
    return ConnectorResponse.from_domain(connector, runs[0] if runs else None)


@router.patch(
    "/{connector_id}",
    response_model=ConnectorResponse,
    dependencies=[Depends(require_permission("connector:manage"))],
)
async def update_connector(
    connector_id: UUID,
    payload: ConnectorUpdateRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> ConnectorResponse:
    connector = await _service(request, session).update_connector(
        current_actor(request),
        connector_id,
        UpdateConnectorPayload(**payload.model_dump(exclude_unset=True)),
        request_id=get_request_id(),
    )
    return ConnectorResponse.from_domain(connector)


@router.delete(
    "/{connector_id}",
    status_code=204,
    dependencies=[Depends(require_permission("connector:manage"))],
)
async def delete_connector(
    connector_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> Response:
    await _service(request, session).delete_connector(
        current_actor(request), connector_id, request_id=get_request_id()
    )
    return Response(status_code=204)


@router.post(
    "/{connector_id}/test",
    response_model=ConnectorTestResponse,
    dependencies=[Depends(require_permission("connector:manage"))],
)
async def test_connector(
    connector_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> ConnectorTestResponse:
    result = await _service(request, session).test_connector(current_actor(request), connector_id)
    return ConnectorTestResponse.model_validate(result)


@router.get(
    "/{connector_id}/preview",
    response_model=ConnectorPreviewResponse,
    dependencies=[Depends(require_permission("connector:read"))],
)
async def preview_connector(
    connector_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> ConnectorPreviewResponse:
    result = await _service(request, session).preview(current_actor(request), connector_id)
    return ConnectorPreviewResponse.model_validate(result)


@router.post(
    "/{connector_id}/run",
    response_model=ConnectorRunResponse,
    dependencies=[Depends(require_permission("connector:manage"))],
)
async def run_connector(
    connector_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> ConnectorRunResponse:
    actor = current_actor(request)
    run = await _service(request, session).start_run(
        actor, connector_id, request_id=get_request_id()
    )
    container = get_container(request)
    if not container.settings.connector_sync_runs and run.status == "running":
        _enqueue_run(run.id, connector_id, actor.tenant_id)
    return ConnectorRunResponse.from_domain(run)


@router.get(
    "/{connector_id}/runs",
    response_model=list[ConnectorRunResponse],
    dependencies=[Depends(require_permission("connector:read"))],
)
async def list_runs(
    connector_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> list[ConnectorRunResponse]:
    runs = await _service(request, session).list_runs(current_actor(request), connector_id)
    return [ConnectorRunResponse.from_domain(run) for run in runs]
