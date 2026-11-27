from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from nexo.organization.domain.models import (
    AclView,
    DependencyView,
    MemberView,
    RoleView,
)


@dataclass(frozen=True)
class CreateDependencyCommand:
    slug: str
    name: str
    parent_id: UUID | None = None


@dataclass(frozen=True)
class UpdateDependencyCommand:
    name: str | None = None
    parent_id: UUID | None = None
    set_parent: bool = False
    active: bool | None = None


@dataclass(frozen=True)
class CreateRoleCommand:
    key: str
    name: str
    description: str = ""
    permissions: tuple[str, ...] = ()


@dataclass(frozen=True)
class RoleAssignmentInput:
    role_id: UUID
    dependency_id: UUID | None = None


@dataclass(frozen=True)
class UpdateMemberCommand:
    status: str | None = None
    is_org_admin: bool | None = None
    dependency_ids: tuple[UUID, ...] | None = None
    role_assignments: tuple[RoleAssignmentInput, ...] | None = None


@dataclass(frozen=True)
class UpsertAclCommand:
    principal_type: str
    principal_id: UUID
    can_read: bool
    can_write: bool
    can_approve: bool


@dataclass(frozen=True)
class OrganizationSnapshot:
    dependencies: tuple[DependencyView, ...] = ()
    roles: tuple[RoleView, ...] = ()
    members: tuple[MemberView, ...] = ()
    acl: tuple[AclView, ...] = ()
