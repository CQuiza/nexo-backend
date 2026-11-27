from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, Field


class DependencyResponse(BaseModel):
    id: UUID
    slug: str
    name: str
    parent_id: UUID | None
    is_root: bool
    active: bool
    member_count: int


class DependencyCreateRequest(BaseModel):
    slug: str = Field(min_length=3, max_length=63)
    name: str = Field(min_length=2, max_length=200)
    parent_id: UUID | None = None


class DependencyUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    parent_id: UUID | None = None
    active: bool | None = None


class PermissionResponse(BaseModel):
    key: str
    resource: str
    action: str
    name: str
    description: str


class RoleResponse(BaseModel):
    id: UUID
    key: str
    name: str
    description: str
    is_system: bool
    permissions: list[str]


class RoleCreateRequest(BaseModel):
    key: str = Field(min_length=3, max_length=41)
    name: str = Field(min_length=2, max_length=200)
    description: str = Field(default="", max_length=500)
    permissions: list[str] = Field(default_factory=list)


class RolePermissionsRequest(BaseModel):
    permissions: list[str] = Field(default_factory=list)


class RoleAssignmentSchema(BaseModel):
    role_id: UUID
    role_key: str | None = None
    dependency_id: UUID | None = None


class MemberResponse(BaseModel):
    membership_id: UUID
    user_id: UUID
    email: str
    full_name: str
    status: str
    is_org_admin: bool
    dependency_ids: list[UUID]
    roles: list[RoleAssignmentSchema]


class MemberUpdateRequest(BaseModel):
    status: str | None = None
    is_org_admin: bool | None = None
    dependency_ids: list[UUID] | None = None
    role_assignments: list[RoleAssignmentSchema] | None = None


class AclResponse(BaseModel):
    id: UUID
    principal_type: str
    principal_id: UUID
    can_read: bool
    can_write: bool
    can_approve: bool


class AclUpsertRequest(BaseModel):
    principal_type: str = Field(pattern="^(user|role)$")
    principal_id: UUID
    can_read: bool = False
    can_write: bool = False
    can_approve: bool = False
