from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.domain.models import AclEntry, RoleAssignment
from nexo.authorization.infrastructure.models import (
    DatasetAclModel,
    PermissionModel,
    RolePermissionModel,
)
from nexo.identity.infrastructure.models import MembershipRoleModel
from nexo.tenancy.infrastructure.models import RoleModel


def _acl_entry(row: DatasetAclModel) -> AclEntry:
    return AclEntry(
        id=row.id,
        principal_type=row.principal_type,
        principal_id=row.principal_id,
        can_read=row.can_read,
        can_write=row.can_write,
        can_approve=row.can_approve,
    )


class RoleAssignmentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def assignments(self, membership_id: UUID) -> list[RoleAssignment]:
        rows = (
            await self.session.execute(
                select(
                    MembershipRoleModel.role_id,
                    MembershipRoleModel.dependency_id,
                    RoleModel.key,
                    PermissionModel.key,
                )
                .join(RoleModel, RoleModel.id == MembershipRoleModel.role_id)
                .outerjoin(
                    RolePermissionModel,
                    RolePermissionModel.role_id == MembershipRoleModel.role_id,
                )
                .outerjoin(PermissionModel, PermissionModel.id == RolePermissionModel.permission_id)
                .where(MembershipRoleModel.membership_id == membership_id)
            )
        ).all()
        grouped: dict[tuple[UUID, UUID | None, str], set[str]] = {}
        for role_id, dependency_id, role_key, permission_key in rows:
            key = (role_id, dependency_id, str(role_key))
            grouped.setdefault(key, set())
            if permission_key is not None:
                grouped[key].add(str(permission_key))
        return [
            RoleAssignment(
                role_id=role_id,
                role_key=role_key,
                dependency_id=dependency_id,
                permissions=frozenset(permissions),
            )
            for (role_id, dependency_id, role_key), permissions in grouped.items()
        ]


class PermissionCatalogRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def keys(self) -> list[str]:
        rows = (
            await self.session.scalars(select(PermissionModel.key).order_by(PermissionModel.key))
        ).all()
        return [str(row) for row in rows]


class DatasetAclRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def entries(self, tenant_id: UUID, dataset_id: UUID) -> list[AclEntry]:
        rows = (
            await self.session.scalars(
                select(DatasetAclModel).where(
                    DatasetAclModel.tenant_id == tenant_id,
                    DatasetAclModel.dataset_id == dataset_id,
                )
            )
        ).all()
        return [_acl_entry(row) for row in rows]
