from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.infrastructure.http.dependencies import (
    current_actor,
    require_permission,
)
from nexo.bootstrap.logging import get_request_id
from nexo.catalog.infrastructure.http.schemas import VersionSummary
from nexo.governance.application.service import GovernanceService
from nexo.governance.infrastructure.http.schemas import (
    ChangesetDetailResponse,
    ChangesetListResponse,
    ChangesetResponse,
    CommentCreateRequest,
    CommentResponse,
    DiffItem,
    DiffResponse,
    PublishResponse,
    RejectRequest,
    RollbackRequest,
    SubmitRequest,
)
from nexo.governance.infrastructure.services import GovernanceServices
from nexo.identity.infrastructure.http.dependencies import get_tenant_session

router = APIRouter(prefix="/api/v1/governance", tags=["governance"])


def _service(request: Request, session: AsyncSession) -> GovernanceService:
    services: GovernanceServices = request.app.state.container.governance
    return services.service(session)


@router.get(
    "/changesets",
    response_model=ChangesetListResponse,
    dependencies=[Depends(require_permission("governance:read"))],
)
async def list_changesets(
    request: Request,
    dataset_id: UUID | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_tenant_session),
) -> ChangesetListResponse:
    items, total = await _service(request, session).list_changesets(
        current_actor(request),
        dataset_id=dataset_id,
        status=status,
        limit=limit,
        offset=offset,
    )
    return ChangesetListResponse(
        items=[
            ChangesetResponse.from_model(changeset, dataset_name=name, counts=counts)
            for changeset, name, counts in items
        ],
        total=total,
    )


@router.get(
    "/changesets/{changeset_id}",
    response_model=ChangesetDetailResponse,
    dependencies=[Depends(require_permission("governance:read"))],
)
async def get_changeset(
    changeset_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> ChangesetDetailResponse:
    detail = await _service(request, session).detail(current_actor(request), changeset_id)
    return ChangesetDetailResponse(
        changeset=ChangesetResponse.from_model(
            detail["changeset"],
            dataset_name=detail["dataset_name"],
            counts=detail["counts"],
            is_author=detail["is_author"],
        ),
        comments=[CommentResponse.from_model(item) for item in detail["comments"]],
    )


@router.get(
    "/changesets/{changeset_id}/diff",
    response_model=DiffResponse,
    dependencies=[Depends(require_permission("governance:read"))],
)
async def changeset_diff(
    changeset_id: UUID,
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    status: str | None = Query(default=None),
    session: AsyncSession = Depends(get_tenant_session),
) -> DiffResponse:
    data = await _service(request, session).diff(
        current_actor(request),
        changeset_id,
        limit=limit,
        offset=offset,
        status=status,
    )
    return DiffResponse(
        items=[DiffItem.model_validate(item) for item in data["items"]],
        total=data["total"],
        summary=data["summary"],
    )


@router.post(
    "/changesets/{changeset_id}/comments",
    response_model=CommentResponse,
    dependencies=[Depends(require_permission("governance:read"))],
)
async def add_comment(
    changeset_id: UUID,
    payload: CommentCreateRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> CommentResponse:
    comment = await _service(request, session).add_comment(
        current_actor(request),
        changeset_id,
        payload.body,
        request_id=get_request_id(),
    )
    return CommentResponse.from_model(comment)


@router.post(
    "/changesets/{changeset_id}/submit",
    response_model=ChangesetResponse,
    dependencies=[Depends(require_permission("governance:submit"))],
)
async def submit_changeset(
    changeset_id: UUID,
    payload: SubmitRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> ChangesetResponse:
    changeset = await _service(request, session).submit(
        current_actor(request),
        changeset_id,
        summary=payload.summary,
        request_id=get_request_id(),
    )
    return ChangesetResponse.from_model(changeset)


@router.post(
    "/changesets/{changeset_id}/review",
    response_model=ChangesetResponse,
    dependencies=[Depends(require_permission("governance:approve"))],
)
async def start_review(
    changeset_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> ChangesetResponse:
    changeset = await _service(request, session).start_review(
        current_actor(request), changeset_id, request_id=get_request_id()
    )
    return ChangesetResponse.from_model(changeset)


@router.post(
    "/changesets/{changeset_id}/approve",
    response_model=ChangesetResponse,
    dependencies=[Depends(require_permission("governance:approve"))],
)
async def approve_changeset(
    changeset_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> ChangesetResponse:
    changeset = await _service(request, session).approve(
        current_actor(request), changeset_id, request_id=get_request_id()
    )
    return ChangesetResponse.from_model(changeset)


@router.post(
    "/changesets/{changeset_id}/reject",
    response_model=ChangesetResponse,
    dependencies=[Depends(require_permission("governance:approve"))],
)
async def reject_changeset(
    changeset_id: UUID,
    payload: RejectRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> ChangesetResponse:
    changeset = await _service(request, session).reject(
        current_actor(request),
        changeset_id,
        reason=payload.reason,
        request_id=get_request_id(),
    )
    return ChangesetResponse.from_model(changeset)


@router.post(
    "/changesets/{changeset_id}/reopen",
    response_model=ChangesetResponse,
    dependencies=[Depends(require_permission("governance:read"))],
)
async def reopen_changeset(
    changeset_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> ChangesetResponse:
    changeset = await _service(request, session).reopen(
        current_actor(request), changeset_id, request_id=get_request_id()
    )
    return ChangesetResponse.from_model(changeset)


@router.post(
    "/changesets/{changeset_id}/rebase",
    response_model=ChangesetResponse,
    dependencies=[Depends(require_permission("governance:submit"))],
)
async def rebase_changeset(
    changeset_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> ChangesetResponse:
    changeset = await _service(request, session).rebase(
        current_actor(request), changeset_id, request_id=get_request_id()
    )
    return ChangesetResponse.from_model(changeset)


@router.post(
    "/changesets/{changeset_id}/cancel",
    response_model=ChangesetResponse,
    dependencies=[Depends(require_permission("governance:read"))],
)
async def cancel_changeset(
    changeset_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> ChangesetResponse:
    changeset = await _service(request, session).cancel(
        current_actor(request), changeset_id, request_id=get_request_id()
    )
    return ChangesetResponse.from_model(changeset)


@router.post(
    "/changesets/{changeset_id}/publish",
    response_model=PublishResponse,
    dependencies=[Depends(require_permission("governance:approve"))],
)
async def publish_changeset(
    changeset_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> PublishResponse:
    service = _service(request, session)
    actor = current_actor(request)
    result = await service.publish(actor, changeset_id, request_id=get_request_id())
    detail = await service.detail(actor, changeset_id)
    return PublishResponse(
        changeset=ChangesetResponse.from_model(
            detail["changeset"],
            dataset_name=detail["dataset_name"],
            counts=detail["counts"],
            is_author=detail["is_author"],
        ),
        version=VersionSummary.from_domain(result["version"]),
        applied=result["applied"],
    )


@router.post(
    "/datasets/{dataset_id}/rollback",
    response_model=ChangesetDetailResponse,
    dependencies=[Depends(require_permission("governance:approve"))],
)
async def rollback_dataset(
    dataset_id: UUID,
    payload: RollbackRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
) -> ChangesetDetailResponse:
    service = _service(request, session)
    actor = current_actor(request)
    changeset = await service.rollback(
        actor,
        dataset_id,
        target_version_id=payload.target_version_id,
        reason=payload.reason,
        emergency=payload.emergency,
        request_id=get_request_id(),
    )
    detail = await service.detail(actor, changeset.id)
    return ChangesetDetailResponse(
        changeset=ChangesetResponse.from_model(
            detail["changeset"],
            dataset_name=detail["dataset_name"],
            counts=detail["counts"],
            is_author=detail["is_author"],
        ),
        comments=[],
    )
