from __future__ import annotations

from uuid import UUID

from nexo.authorization.application.ports import (
    DatasetAclRepositoryPort,
    PermissionCatalogPort,
    RoleAssignmentRepositoryPort,
)
from nexo.authorization.domain.catalog import DATASET_ACL_FLAGS
from nexo.authorization.domain.models import AclEntry, Actor, Resource, RoleAssignment
from nexo.identity.domain.models import Principal
from nexo.shared.domain.errors import ForbiddenError


class AuthorizationService:
    """Evalúa permisos combinando roles, ámbito de dependencia y ACL.

    La instancia vive lo que dura un request: las decisiones y las entradas de
    ACL se cachean en memoria solo durante esa unidad de trabajo.
    """

    def __init__(
        self,
        *,
        assignments: RoleAssignmentRepositoryPort,
        catalog: PermissionCatalogPort,
        acl: DatasetAclRepositoryPort,
    ) -> None:
        self.assignments = assignments
        self.catalog = catalog
        self.acl = acl
        self._assignments: dict[UUID, list[RoleAssignment]] = {}
        self._acl: dict[tuple[UUID, UUID], list[AclEntry]] = {}
        self._all_keys: list[str] | None = None

    async def actor_from_principal(self, principal: Principal) -> Actor:
        if principal.membership is None or principal.tenant_id is None:
            raise ForbiddenError("No perteneces a este tenant.")
        membership = principal.membership
        cached = self._assignments.get(membership.id)
        if cached is None:
            cached = await self.assignments.assignments(membership.id)
            self._assignments[membership.id] = cached
        role_keys = {assignment.role_key for assignment in cached}
        if membership.is_org_admin:
            role_keys.add("org_admin")
        return Actor(
            user_id=principal.user.id,
            tenant_id=principal.tenant_id,
            membership_id=membership.id,
            email=principal.user.email,
            is_org_admin=membership.is_org_admin or "org_admin" in role_keys,
            role_keys=frozenset(role_keys),
            assignments=tuple(cached),
        )

    async def can(
        self,
        actor: Actor,
        permission: str,
        resource: Resource | None = None,
    ) -> bool:
        if actor.is_org_admin:
            return True
        scoped = self._scope_allows(actor, permission, resource)
        if resource is not None and resource.type == "dataset" and resource.id is not None:
            return await self._acl_allows(actor, permission, resource.id, fallback=scoped)
        return scoped

    async def ensure(
        self,
        actor: Actor,
        permission: str,
        resource: Resource | None = None,
    ) -> None:
        if not await self.can(actor, permission, resource):
            raise ForbiddenError("No tienes permiso para esta acción.")

    async def permissions_for(self, principal: Principal) -> list[str]:
        actor = await self.actor_from_principal(principal)
        if actor.is_org_admin:
            return sorted(await self._catalog_keys())
        grants: set[str] = set()
        for assignment in actor.assignments:
            grants.update(assignment.permissions)
        return sorted(grants)

    def _scope_allows(
        self,
        actor: Actor,
        permission: str,
        resource: Resource | None,
    ) -> bool:
        for assignment in actor.assignments:
            if permission not in assignment.permissions:
                continue
            if assignment.dependency_id is None:
                return True
            if resource is not None and resource.dependency_id == assignment.dependency_id:
                return True
        return False

    async def _acl_allows(
        self,
        actor: Actor,
        permission: str,
        dataset_id: UUID,
        *,
        fallback: bool,
    ) -> bool:
        flag = DATASET_ACL_FLAGS.get(permission)
        if flag is None:
            return fallback
        entries = await self._acl_entries(actor.tenant_id, dataset_id)
        relevant = [
            entry
            for entry in entries
            if (entry.principal_type == "user" and entry.principal_id == actor.user_id)
            or (entry.principal_type == "role" and entry.principal_id in self._role_ids(actor))
        ]
        if not relevant:
            return fallback
        if flag == "can_read":
            return any(entry.can_read or entry.can_write for entry in relevant)
        if flag == "can_write":
            return any(entry.can_write for entry in relevant)
        return any(entry.can_approve for entry in relevant)

    @staticmethod
    def _role_ids(actor: Actor) -> set[UUID]:
        return {assignment.role_id for assignment in actor.assignments}

    async def _acl_entries(self, tenant_id: UUID, dataset_id: UUID) -> list[AclEntry]:
        key = (tenant_id, dataset_id)
        cached = self._acl.get(key)
        if cached is None:
            cached = await self.acl.entries(tenant_id, dataset_id)
            self._acl[key] = cached
        return cached

    async def _catalog_keys(self) -> list[str]:
        if self._all_keys is None:
            self._all_keys = await self.catalog.keys()
        return self._all_keys
