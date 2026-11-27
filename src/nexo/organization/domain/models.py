from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class DependencyView:
    id: UUID
    slug: str
    name: str
    parent_id: UUID | None
    is_root: bool
    active: bool
    member_count: int


@dataclass(frozen=True)
class RoleView:
    id: UUID
    key: str
    name: str
    description: str
    is_system: bool
    permissions: tuple[str, ...]


@dataclass(frozen=True)
class RoleAssignmentView:
    role_id: UUID
    role_key: str
    dependency_id: UUID | None


@dataclass(frozen=True)
class MemberView:
    membership_id: UUID
    user_id: UUID
    email: str
    full_name: str
    status: str
    is_org_admin: bool
    dependency_ids: tuple[UUID, ...]
    roles: tuple[RoleAssignmentView, ...]


@dataclass(frozen=True)
class AclView:
    id: UUID
    principal_type: str
    principal_id: UUID
    can_read: bool
    can_write: bool
    can_approve: bool
