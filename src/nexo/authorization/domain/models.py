from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class RoleAssignment:
    role_id: UUID
    role_key: str
    dependency_id: UUID | None
    permissions: frozenset[str]


@dataclass(frozen=True)
class Actor:
    user_id: UUID
    tenant_id: UUID
    membership_id: UUID
    email: str
    is_org_admin: bool
    role_keys: frozenset[str]
    assignments: tuple[RoleAssignment, ...]


@dataclass(frozen=True)
class Resource:
    type: str
    id: UUID | None = None
    dependency_id: UUID | None = None


@dataclass(frozen=True)
class AclEntry:
    id: UUID
    principal_type: str
    principal_id: UUID
    can_read: bool
    can_write: bool
    can_approve: bool
