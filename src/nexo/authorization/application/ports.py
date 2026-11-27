from __future__ import annotations

from typing import Protocol
from uuid import UUID

from nexo.authorization.domain.models import AclEntry, RoleAssignment


class RoleAssignmentRepositoryPort(Protocol):
    async def assignments(self, membership_id: UUID) -> list[RoleAssignment]: ...


class PermissionCatalogPort(Protocol):
    async def keys(self) -> list[str]: ...


class DatasetAclRepositoryPort(Protocol):
    async def entries(self, tenant_id: UUID, dataset_id: UUID) -> list[AclEntry]: ...
