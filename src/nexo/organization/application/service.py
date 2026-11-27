from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from nexo.authorization.application.service import AuthorizationService
from nexo.authorization.domain.catalog import SYSTEM_ROLE_KEYS, PermissionDefinition
from nexo.authorization.domain.models import Actor, Resource
from nexo.organization.application.commands import (
    CreateDependencyCommand,
    CreateRoleCommand,
    UpdateDependencyCommand,
    UpdateMemberCommand,
    UpsertAclCommand,
)
from nexo.organization.application.ports import AuditPort
from nexo.organization.domain.models import (
    AclView,
    DependencyView,
    MemberView,
    RoleView,
)
from nexo.organization.infrastructure.repositories import (
    AclRepository,
    DependencyRepository,
    MemberRepository,
    RoleRepository,
)
from nexo.shared.domain.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError

SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])?$")
ROLE_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{2,40}$")
MEMBER_STATUSES = {"active", "invited", "suspended"}


class OrganizationService:
    def __init__(
        self,
        *,
        authz: AuthorizationService,
        dependencies: DependencyRepository,
        roles: RoleRepository,
        members: MemberRepository,
        acl: AclRepository,
        audit: AuditPort,
    ) -> None:
        self.authz = authz
        self.dependencies = dependencies
        self.roles = roles
        self.members = members
        self.acl = acl
        self.audit = audit

    # Dependencias -------------------------------------------------------

    async def list_dependencies(self, actor: Actor) -> list[DependencyView]:
        await self.authz.ensure(actor, "dependency:read")
        return await self.dependencies.list_all(actor.tenant_id)

    async def create_dependency(
        self,
        actor: Actor,
        command: CreateDependencyCommand,
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> DependencyView:
        await self.authz.ensure(actor, "dependency:manage")
        slug = command.slug.strip().lower()
        name = command.name.strip()
        if not SLUG_RE.match(slug):
            raise ValidationError(
                "El slug debe tener entre 3 y 63 caracteres, minúsculas, números o guiones.",
                errors=[{"field": "slug", "code": "invalid", "message": "slug inválido"}],
            )
        if not name:
            raise ValidationError("El nombre es obligatorio.")
        if await self.dependencies.get_by_slug(actor.tenant_id, slug) is not None:
            raise ConflictError("Ya existe una dependencia con ese slug.")
        if command.parent_id is not None and (
            await self.dependencies.get(actor.tenant_id, command.parent_id) is None
        ):
            raise NotFoundError("La dependencia padre no existe.")
        row = await self.dependencies.add(
            tenant_id=actor.tenant_id,
            slug=slug,
            name=name,
            parent_id=command.parent_id,
        )
        await self._audit(
            actor,
            action="dependency.created",
            entity_type="dependency",
            entity_id=row.id,
            after={"slug": row.slug, "name": row.name, "parent_id": _str(row.parent_id)},
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return DependencyView(
            id=row.id,
            slug=row.slug,
            name=row.name,
            parent_id=row.parent_id,
            is_root=row.is_root,
            active=row.active,
            member_count=0,
        )

    async def update_dependency(
        self,
        actor: Actor,
        dependency_id: UUID,
        command: UpdateDependencyCommand,
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> DependencyView:
        await self.authz.ensure(actor, "dependency:manage")
        row = await self.dependencies.get(actor.tenant_id, dependency_id)
        if row is None:
            raise NotFoundError("Dependencia no encontrada.")
        if command.name is not None and not command.name.strip():
            raise ValidationError("El nombre es obligatorio.")
        if command.set_parent:
            if row.is_root:
                raise ValidationError("La dependencia raíz no puede tener padre.")
            if command.parent_id == row.id:
                raise ValidationError("Una dependencia no puede ser su propio padre.")
            if command.parent_id is not None:
                parent = await self.dependencies.get(actor.tenant_id, command.parent_id)
                if parent is None:
                    raise NotFoundError("La dependencia padre no existe.")
                ancestors = await self.dependencies.ancestors(parent.id)
                if row.id in ancestors:
                    raise ValidationError("El cambio de padre crearía un ciclo.")
        if command.active is False and row.is_root:
            raise ValidationError("La dependencia raíz no puede desactivarse.")
        before = {"name": row.name, "parent_id": _str(row.parent_id), "active": row.active}
        await self.dependencies.update(
            row,
            name=command.name.strip() if command.name is not None else None,
            parent_id=command.parent_id,
            set_parent=command.set_parent,
            active=command.active,
        )
        await self._audit(
            actor,
            action="dependency.updated",
            entity_type="dependency",
            entity_id=row.id,
            before=before,
            after={"name": row.name, "parent_id": _str(row.parent_id), "active": row.active},
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        member_count = await self.dependencies.membership_links(row.id)
        return DependencyView(
            id=row.id,
            slug=row.slug,
            name=row.name,
            parent_id=row.parent_id,
            is_root=row.is_root,
            active=row.active,
            member_count=member_count,
        )

    async def delete_dependency(
        self,
        actor: Actor,
        dependency_id: UUID,
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        await self.authz.ensure(actor, "dependency:manage")
        row = await self.dependencies.get(actor.tenant_id, dependency_id)
        if row is None:
            raise NotFoundError("Dependencia no encontrada.")
        if row.is_root:
            raise ConflictError("No puedes eliminar la dependencia raíz.")
        if await self.dependencies.children(row.id) > 0:
            raise ConflictError("Reasigna las dependencias hijas antes de eliminar.")
        if await self.dependencies.membership_links(row.id) > 0:
            raise ConflictError("Reasigna a los miembros antes de eliminar la dependencia.")
        before = {"slug": row.slug, "name": row.name}
        await self.dependencies.delete(row)
        await self._audit(
            actor,
            action="dependency.deleted",
            entity_type="dependency",
            entity_id=dependency_id,
            before=before,
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )

    # Roles --------------------------------------------------------------

    async def list_permissions(self, actor: Actor) -> list[PermissionDefinition]:
        await self.authz.ensure(actor, "role:read")
        rows = await self.roles.catalog()
        return [
            PermissionDefinition(
                key=str(row.key),
                name=row.name,
                description=row.description,
            )
            for row in rows
        ]

    async def list_roles(self, actor: Actor) -> list[RoleView]:
        await self.authz.ensure(actor, "role:read")
        return await self.roles.list_all(actor.tenant_id)

    async def create_role(
        self,
        actor: Actor,
        command: CreateRoleCommand,
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> RoleView:
        await self.authz.ensure(actor, "role:manage")
        key = command.key.strip().lower()
        name = command.name.strip()
        if not ROLE_KEY_RE.match(key):
            raise ValidationError("La clave del rol debe ser minúsculas y guiones bajos.")
        if key in SYSTEM_ROLE_KEYS:
            raise ConflictError("Los roles de sistema son inmutables.")
        if not name:
            raise ValidationError("El nombre es obligatorio.")
        if await self.roles.get_by_key(actor.tenant_id, key) is not None:
            raise ConflictError("Ya existe un rol con esa clave.")
        permission_ids = await self._permission_ids(command.permissions)
        row = await self.roles.create(
            tenant_id=actor.tenant_id,
            key=key,
            name=name,
            description=command.description.strip(),
        )
        await self.roles.set_permissions(
            tenant_id=actor.tenant_id,
            role_id=row.id,
            permission_ids=list(permission_ids.values()),
        )
        await self._audit(
            actor,
            action="role.created",
            entity_type="role",
            entity_id=row.id,
            after={"key": row.key, "permissions": sorted(command.permissions)},
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return RoleView(
            id=row.id,
            key=row.key,
            name=row.name,
            description=row.description,
            is_system=row.is_system,
            permissions=tuple(sorted(command.permissions)),
        )

    async def update_role_permissions(
        self,
        actor: Actor,
        role_id: UUID,
        permissions: tuple[str, ...],
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> RoleView:
        await self.authz.ensure(actor, "role:manage")
        row = await self.roles.get(actor.tenant_id, role_id)
        if row is None:
            raise NotFoundError("Rol no encontrado.")
        if row.is_system:
            raise ConflictError("Los roles de sistema son inmutables.")
        permission_ids = await self._permission_ids(permissions)
        before = await self.roles.permission_keys(actor.tenant_id, row.id)
        await self.roles.set_permissions(
            tenant_id=actor.tenant_id,
            role_id=row.id,
            permission_ids=list(permission_ids.values()),
        )
        await self._audit(
            actor,
            action="role.permissions_updated",
            entity_type="role",
            entity_id=row.id,
            before={"permissions": before},
            after={"permissions": sorted(permissions)},
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return RoleView(
            id=row.id,
            key=row.key,
            name=row.name,
            description=row.description,
            is_system=row.is_system,
            permissions=tuple(sorted(permissions)),
        )

    async def delete_role(
        self,
        actor: Actor,
        role_id: UUID,
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        await self.authz.ensure(actor, "role:manage")
        row = await self.roles.get(actor.tenant_id, role_id)
        if row is None:
            raise NotFoundError("Rol no encontrado.")
        if row.is_system:
            raise ConflictError("Los roles de sistema son inmutables.")
        if await self.roles.assignment_count(row.id) > 0:
            raise ConflictError("El rol tiene miembros asignados.")
        before = {"key": row.key, "name": row.name}
        await self.roles.delete(row)
        await self._audit(
            actor,
            action="role.deleted",
            entity_type="role",
            entity_id=role_id,
            before=before,
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )

    # Miembros -----------------------------------------------------------

    async def list_members(self, actor: Actor) -> list[MemberView]:
        await self.authz.ensure(actor, "member:read")
        return await self.members.list_all(actor.tenant_id)

    async def update_member(
        self,
        actor: Actor,
        membership_id: UUID,
        command: UpdateMemberCommand,
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> MemberView:
        await self.authz.ensure(actor, "member:manage")
        membership = await self.members.get_model(actor.tenant_id, membership_id)
        if membership is None:
            raise NotFoundError("Miembro no encontrado.")
        if command.status is not None and command.status not in MEMBER_STATUSES:
            raise ValidationError("Estado de membresía inválido.")
        if (command.is_org_admin or command.role_assignments) and not actor.is_org_admin:
            admin_role = await self.roles.get_by_key(actor.tenant_id, "org_admin")
            assigns_admin = bool(
                admin_role is not None
                and command.role_assignments is not None
                and any(item.role_id == admin_role.id for item in command.role_assignments)
            )
            if command.is_org_admin or assigns_admin:
                raise ForbiddenError("Solo un administrador puede conceder el rol org_admin.")
        before_status = membership.status
        before_admin = membership.is_org_admin
        currently_admin = membership.is_org_admin and membership.status == "active"
        next_status = command.status or membership.status
        next_admin = (
            membership.is_org_admin if command.is_org_admin is None else command.is_org_admin
        )
        loses_admin = currently_admin and (not next_admin or next_status != "active")
        if loses_admin:
            remaining = await self.members.count_active_admins(
                actor.tenant_id, exclude_membership_id=membership.id
            )
            if remaining == 0:
                raise ConflictError("El tenant debe conservar al menos un administrador activo.")
        if command.dependency_ids is not None:
            valid = await self.members.dependency_ids_in_tenant(
                actor.tenant_id, list(command.dependency_ids)
            )
            if len(valid) != len(set(command.dependency_ids)):
                raise NotFoundError("Alguna dependencia no existe en el tenant.")
            await self.members.set_dependencies(
                tenant_id=actor.tenant_id,
                membership_id=membership.id,
                dependency_ids=list(dict.fromkeys(command.dependency_ids)),
            )
        if command.role_assignments is not None:
            role_ids = [item.role_id for item in command.role_assignments]
            valid_roles = await self.members.role_ids_in_tenant(actor.tenant_id, role_ids)
            if len(valid_roles) != len(set(role_ids)):
                raise NotFoundError("Algún rol no existe en el tenant.")
            dependency_ids = [
                item.dependency_id
                for item in command.role_assignments
                if item.dependency_id is not None
            ]
            valid_dependencies = await self.members.dependency_ids_in_tenant(
                actor.tenant_id, list(dict.fromkeys(dependency_ids))
            )
            if len(valid_dependencies) != len(set(dependency_ids)):
                raise NotFoundError("Alguna dependencia del rol no existe en el tenant.")
            await self.members.set_roles(
                tenant_id=actor.tenant_id,
                membership_id=membership.id,
                assignments=[
                    (item.role_id, item.dependency_id) for item in command.role_assignments
                ],
            )
        await self.members.update(
            membership,
            status=command.status,
            is_org_admin=command.is_org_admin,
        )
        if command.is_org_admin is not None:
            await self._sync_admin_role(actor.tenant_id, membership.id, command.is_org_admin)
        await self._audit(
            actor,
            action="member.updated",
            entity_type="membership",
            entity_id=membership.id,
            before={"status": before_status, "is_org_admin": before_admin},
            after={
                "status": command.status,
                "is_org_admin": command.is_org_admin,
                "role_assignments": [
                    {"role_id": str(item.role_id), "dependency_id": _str(item.dependency_id)}
                    for item in command.role_assignments or ()
                ],
            },
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        updated = await self.members.get(actor.tenant_id, membership.id)
        if updated is None:  # pragma: no cover - la membresía existe
            raise NotFoundError("Miembro no encontrado.")
        return updated

    async def _sync_admin_role(
        self, tenant_id: UUID, membership_id: UUID, is_org_admin: bool
    ) -> None:
        role = await self.roles.get_by_key(tenant_id, "org_admin")
        if role is None:
            return
        member = await self.members.get(tenant_id, membership_id)
        if member is None:
            return
        assignments = [(item.role_id, item.dependency_id) for item in member.roles]
        if is_org_admin:
            if not any(role_id == role.id and dep is None for role_id, dep in assignments):
                assignments.append((role.id, None))
        else:
            assignments = [(role_id, dep) for role_id, dep in assignments if role_id != role.id]
        await self.members.set_roles(
            tenant_id=tenant_id,
            membership_id=membership_id,
            assignments=assignments,
        )

    # ACL ----------------------------------------------------------------

    async def list_acl(self, actor: Actor, dataset_id: UUID) -> list[AclView]:
        await self.authz.ensure(actor, "acl:read", Resource(type="dataset", id=dataset_id))
        return await self.acl.list_all(actor.tenant_id, dataset_id)

    async def upsert_acl(
        self,
        actor: Actor,
        dataset_id: UUID,
        command: UpsertAclCommand,
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> AclView:
        await self.authz.ensure(actor, "acl:manage", Resource(type="dataset", id=dataset_id))
        if command.principal_type not in {"user", "role"}:
            raise ValidationError("El principal debe ser user o role.")
        if not await self.acl.dataset_exists(actor.tenant_id, dataset_id):
            raise NotFoundError("Dataset no encontrado.")
        if command.principal_type == "user":
            if not await self.members.user_is_member(actor.tenant_id, command.principal_id):
                raise NotFoundError("El usuario no pertenece al tenant.")
        else:
            if command.principal_id not in await self.members.role_ids_in_tenant(
                actor.tenant_id, [command.principal_id]
            ):
                raise NotFoundError("El rol no existe en el tenant.")
        row = await self.acl.upsert(
            tenant_id=actor.tenant_id,
            dataset_id=dataset_id,
            principal_type=command.principal_type,
            principal_id=command.principal_id,
            can_read=command.can_read,
            can_write=command.can_write,
            can_approve=command.can_approve,
            created_by=actor.user_id,
        )
        await self._audit(
            actor,
            action="dataset_acl.updated",
            entity_type="dataset_acl",
            entity_id=row.id,
            after={
                "dataset_id": str(dataset_id),
                "principal_type": row.principal_type,
                "principal_id": str(row.principal_id),
                "can_read": row.can_read,
                "can_write": row.can_write,
                "can_approve": row.can_approve,
            },
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return AclView(
            id=row.id,
            principal_type=row.principal_type,
            principal_id=row.principal_id,
            can_read=row.can_read,
            can_write=row.can_write,
            can_approve=row.can_approve,
        )

    async def delete_acl(
        self,
        actor: Actor,
        dataset_id: UUID,
        acl_id: UUID,
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        await self.authz.ensure(actor, "acl:manage", Resource(type="dataset", id=dataset_id))
        row = await self.acl.get(actor.tenant_id, acl_id)
        if row is None or row.dataset_id != dataset_id:
            raise NotFoundError("Entrada de ACL no encontrada.")
        before = {
            "principal_type": row.principal_type,
            "principal_id": str(row.principal_id),
        }
        await self.acl.delete(row)
        await self._audit(
            actor,
            action="dataset_acl.deleted",
            entity_type="dataset_acl",
            entity_id=acl_id,
            before=before,
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )

    # Internos -----------------------------------------------------------

    async def _permission_ids(self, keys: tuple[str, ...]) -> dict[str, UUID]:
        unique = tuple(dict.fromkeys(keys))
        mapping = await self.roles.permission_ids(unique)
        missing = sorted(set(unique) - set(mapping))
        if missing:
            raise ValidationError(
                "Permisos desconocidos.",
                errors=[
                    {"field": "permissions", "code": "unknown", "message": key} for key in missing
                ],
            )
        return mapping

    async def _audit(
        self,
        actor: Actor,
        *,
        action: str,
        entity_type: str,
        entity_id: object,
        before: Mapping[str, Any] | None = None,
        after: Mapping[str, Any] | None = None,
        request_id: str | None,
        ip: str | None,
        user_agent: str | None,
    ) -> None:
        await self.audit.record(
            tenant_id=actor.tenant_id,
            actor_type="user",
            actor_id=actor.user_id,
            actor_label=actor.email,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            before=dict(before) if before is not None else None,
            after=dict(after) if after is not None else None,
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )


def _str(value: UUID | None) -> str | None:
    return str(value) if value is not None else None
