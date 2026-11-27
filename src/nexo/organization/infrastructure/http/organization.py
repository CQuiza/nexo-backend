from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.infrastructure.http.dependencies import (
    current_actor,
    dataset_resource,
    require_permission,
)
from nexo.bootstrap.logging import get_request_id
from nexo.identity.infrastructure.http.dependencies import get_tenant_session
from nexo.organization.application.commands import (
    CreateDependencyCommand,
    CreateRoleCommand,
    RoleAssignmentInput,
    UpdateDependencyCommand,
    UpdateMemberCommand,
    UpsertAclCommand,
)
from nexo.organization.application.service import OrganizationService
from nexo.organization.domain.models import DependencyView, MemberView, RoleView
from nexo.organization.infrastructure.http.schemas import (
    AclResponse,
    AclUpsertRequest,
    DependencyCreateRequest,
    DependencyResponse,
    DependencyUpdateRequest,
    MemberResponse,
    MemberUpdateRequest,
    PermissionResponse,
    RoleAssignmentSchema,
    RoleCreateRequest,
    RolePermissionsRequest,
    RoleResponse,
)
from nexo.organization.infrastructure.services import OrganizationServices
from nexo.tenancy.infrastructure.http.dependencies import client_meta

router = APIRouter(prefix="/api/v1/organization", tags=["organization"])


def _services(request: Request, session: AsyncSession) -> OrganizationService:
    services: OrganizationServices = request.app.state.container.organization
    return services.service(session)


def _dependency_response(view: DependencyView) -> DependencyResponse:
    return DependencyResponse(
        id=view.id,
        slug=view.slug,
        name=view.name,
        parent_id=view.parent_id,
        is_root=view.is_root,
        active=view.active,
        member_count=view.member_count,
    )


def _role_response(view: RoleView) -> RoleResponse:
    return RoleResponse(
        id=view.id,
        key=view.key,
        name=view.name,
        description=view.description,
        is_system=view.is_system,
        permissions=list(view.permissions),
    )


def _member_response(view: MemberView) -> MemberResponse:
    return MemberResponse(
        membership_id=view.membership_id,
        user_id=view.user_id,
        email=view.email,
        full_name=view.full_name,
        status=view.status,
        is_org_admin=view.is_org_admin,
        dependency_ids=list(view.dependency_ids),
        roles=[
            RoleAssignmentSchema(
                role_id=item.role_id,
                role_key=item.role_key,
                dependency_id=item.dependency_id,
            )
            for item in view.roles
        ],
    )


@router.get(
    "/dependencies",
    response_model=list[DependencyResponse],
    summary="Árbol de dependencias",
)
async def list_dependencies(
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    _: object = Depends(require_permission("dependency:read")),
) -> list[DependencyResponse]:
    actor = current_actor(request)
    views = await _services(request, session).list_dependencies(actor)
    return [_dependency_response(view) for view in views]


@router.post(
    "/dependencies",
    response_model=DependencyResponse,
    summary="Crear dependencia",
)
async def create_dependency(
    payload: DependencyCreateRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    _: object = Depends(require_permission("dependency:manage")),
) -> DependencyResponse:
    actor = current_actor(request)
    ip, user_agent = client_meta(request)
    view = await _services(request, session).create_dependency(
        actor,
        CreateDependencyCommand(slug=payload.slug, name=payload.name, parent_id=payload.parent_id),
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return _dependency_response(view)


@router.patch(
    "/dependencies/{dependency_id}",
    response_model=DependencyResponse,
    summary="Editar dependencia",
)
async def update_dependency(
    dependency_id: UUID,
    payload: DependencyUpdateRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    _: object = Depends(require_permission("dependency:manage")),
) -> DependencyResponse:
    actor = current_actor(request)
    ip, user_agent = client_meta(request)
    view = await _services(request, session).update_dependency(
        actor,
        dependency_id,
        UpdateDependencyCommand(
            name=payload.name,
            parent_id=payload.parent_id,
            set_parent="parent_id" in payload.model_fields_set,
            active=payload.active,
        ),
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return _dependency_response(view)


@router.delete(
    "/dependencies/{dependency_id}",
    status_code=204,
    summary="Eliminar dependencia",
)
async def delete_dependency(
    dependency_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    _: object = Depends(require_permission("dependency:manage")),
) -> None:
    actor = current_actor(request)
    ip, user_agent = client_meta(request)
    await _services(request, session).delete_dependency(
        actor,
        dependency_id,
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )


@router.get("/permissions", response_model=list[PermissionResponse], summary="Catálogo de permisos")
async def list_permissions(
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    _: object = Depends(require_permission("role:read")),
) -> list[PermissionResponse]:
    actor = current_actor(request)
    definitions = await _services(request, session).list_permissions(actor)
    return [
        PermissionResponse(
            key=item.key,
            resource=item.resource,
            action=item.action,
            name=item.name,
            description=item.description,
        )
        for item in definitions
    ]


@router.get("/roles", response_model=list[RoleResponse], summary="Roles del tenant")
async def list_roles(
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    _: object = Depends(require_permission("role:read")),
) -> list[RoleResponse]:
    actor = current_actor(request)
    views = await _services(request, session).list_roles(actor)
    return [_role_response(view) for view in views]


@router.post("/roles", response_model=RoleResponse, summary="Crear rol")
async def create_role(
    payload: RoleCreateRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    _: object = Depends(require_permission("role:manage")),
) -> RoleResponse:
    actor = current_actor(request)
    ip, user_agent = client_meta(request)
    view = await _services(request, session).create_role(
        actor,
        CreateRoleCommand(
            key=payload.key,
            name=payload.name,
            description=payload.description,
            permissions=tuple(payload.permissions),
        ),
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return _role_response(view)


@router.put(
    "/roles/{role_id}/permissions",
    response_model=RoleResponse,
    summary="Actualizar matriz de permisos",
)
async def update_role_permissions(
    role_id: UUID,
    payload: RolePermissionsRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    _: object = Depends(require_permission("role:manage")),
) -> RoleResponse:
    actor = current_actor(request)
    ip, user_agent = client_meta(request)
    view = await _services(request, session).update_role_permissions(
        actor,
        role_id,
        tuple(payload.permissions),
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return _role_response(view)


@router.delete("/roles/{role_id}", status_code=204, summary="Eliminar rol personalizado")
async def delete_role(
    role_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    _: object = Depends(require_permission("role:manage")),
) -> None:
    actor = current_actor(request)
    ip, user_agent = client_meta(request)
    await _services(request, session).delete_role(
        actor,
        role_id,
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )


@router.get("/members", response_model=list[MemberResponse], summary="Miembros del tenant")
async def list_members(
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    _: object = Depends(require_permission("member:read")),
) -> list[MemberResponse]:
    actor = current_actor(request)
    views = await _services(request, session).list_members(actor)
    return [_member_response(view) for view in views]


@router.patch(
    "/members/{membership_id}",
    response_model=MemberResponse,
    summary="Actualizar roles y dependencias de un miembro",
)
async def update_member(
    membership_id: UUID,
    payload: MemberUpdateRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    _: object = Depends(require_permission("member:manage")),
) -> MemberResponse:
    actor = current_actor(request)
    ip, user_agent = client_meta(request)
    view = await _services(request, session).update_member(
        actor,
        membership_id,
        UpdateMemberCommand(
            status=payload.status,
            is_org_admin=payload.is_org_admin,
            dependency_ids=(
                tuple(payload.dependency_ids) if payload.dependency_ids is not None else None
            ),
            role_assignments=(
                tuple(
                    RoleAssignmentInput(role_id=item.role_id, dependency_id=item.dependency_id)
                    for item in payload.role_assignments
                )
                if payload.role_assignments is not None
                else None
            ),
        ),
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return _member_response(view)


@router.get(
    "/datasets/{dataset_id}/acl",
    response_model=list[AclResponse],
    summary="ACL de un dataset",
)
async def list_acl(
    dataset_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    _: object = Depends(require_permission("acl:read", dataset_resource, not_found=True)),
) -> list[AclResponse]:
    actor = current_actor(request)
    entries = await _services(request, session).list_acl(actor, dataset_id)
    return [
        AclResponse(
            id=entry.id,
            principal_type=entry.principal_type,
            principal_id=entry.principal_id,
            can_read=entry.can_read,
            can_write=entry.can_write,
            can_approve=entry.can_approve,
        )
        for entry in entries
    ]


@router.put(
    "/datasets/{dataset_id}/acl",
    response_model=AclResponse,
    summary="Crear o actualizar una entrada de ACL",
)
async def upsert_acl(
    dataset_id: UUID,
    payload: AclUpsertRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    _: object = Depends(require_permission("acl:manage", dataset_resource, not_found=True)),
) -> AclResponse:
    actor = current_actor(request)
    ip, user_agent = client_meta(request)
    entry = await _services(request, session).upsert_acl(
        actor,
        dataset_id,
        UpsertAclCommand(
            principal_type=payload.principal_type,
            principal_id=payload.principal_id,
            can_read=payload.can_read,
            can_write=payload.can_write,
            can_approve=payload.can_approve,
        ),
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return AclResponse(
        id=entry.id,
        principal_type=entry.principal_type,
        principal_id=entry.principal_id,
        can_read=entry.can_read,
        can_write=entry.can_write,
        can_approve=entry.can_approve,
    )


@router.delete(
    "/datasets/{dataset_id}/acl/{acl_id}",
    status_code=204,
    summary="Eliminar una entrada de ACL",
)
async def delete_acl(
    dataset_id: UUID,
    acl_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    _: object = Depends(require_permission("acl:manage", dataset_resource, not_found=True)),
) -> None:
    actor = current_actor(request)
    ip, user_agent = client_meta(request)
    await _services(request, session).delete_acl(
        actor,
        dataset_id,
        acl_id,
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
