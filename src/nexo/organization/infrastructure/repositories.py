from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete, func, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.infrastructure.models import (
    DatasetAclModel,
    PermissionModel,
    RolePermissionModel,
)
from nexo.identity.infrastructure.models import (
    MembershipDependencyModel,
    MembershipModel,
    MembershipRoleModel,
    UserModel,
)
from nexo.organization.domain.models import (
    AclView,
    DependencyView,
    MemberView,
    RoleAssignmentView,
    RoleView,
)
from nexo.shared.domain.errors import NotFoundError
from nexo.shared.domain.ids import uuid7
from nexo.tenancy.infrastructure.models import DependencyModel, RoleModel


def _dependency_view(row: DependencyModel, member_count: int) -> DependencyView:
    return DependencyView(
        id=row.id,
        slug=row.slug,
        name=row.name,
        parent_id=row.parent_id,
        is_root=row.is_root,
        active=row.active,
        member_count=member_count,
    )


def _acl_view(row: DatasetAclModel) -> AclView:
    return AclView(
        id=row.id,
        principal_type=row.principal_type,
        principal_id=row.principal_id,
        can_read=row.can_read,
        can_write=row.can_write,
        can_approve=row.can_approve,
    )


class DependencyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_all(self, tenant_id: UUID) -> list[DependencyView]:
        rows = (
            await self.session.scalars(
                select(DependencyModel)
                .where(DependencyModel.tenant_id == tenant_id)
                .order_by(DependencyModel.is_root.desc(), DependencyModel.name)
            )
        ).all()
        primary = select(
            MembershipModel.dependency_id.label("dependency_id"),
            MembershipModel.id.label("membership_id"),
        ).where(
            MembershipModel.tenant_id == tenant_id,
            MembershipModel.dependency_id.is_not(None),
        )
        extra = select(
            MembershipDependencyModel.dependency_id,
            MembershipDependencyModel.membership_id,
        ).where(MembershipDependencyModel.tenant_id == tenant_id)
        union = union_all(primary, extra).subquery()
        counts: dict[UUID, int] = dict(
            (
                await self.session.execute(
                    select(
                        union.c.dependency_id, func.count(func.distinct(union.c.membership_id))
                    ).group_by(union.c.dependency_id)
                )
            ).all()
        )
        return [_dependency_view(row, int(counts.get(row.id, 0))) for row in rows]

    async def get(self, tenant_id: UUID, dependency_id: UUID) -> DependencyModel | None:
        row = await self.session.get(DependencyModel, dependency_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return row

    async def get_by_slug(self, tenant_id: UUID, slug: str) -> DependencyModel | None:
        return (
            await self.session.execute(
                select(DependencyModel).where(
                    DependencyModel.tenant_id == tenant_id,
                    DependencyModel.slug == slug,
                )
            )
        ).scalar_one_or_none()

    async def add(
        self,
        *,
        tenant_id: UUID,
        slug: str,
        name: str,
        parent_id: UUID | None,
        is_root: bool = False,
    ) -> DependencyModel:
        row = DependencyModel(
            id=uuid7(),
            tenant_id=tenant_id,
            slug=slug,
            name=name,
            parent_id=parent_id,
            is_root=is_root,
            active=True,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def update(
        self,
        row: DependencyModel,
        *,
        name: str | None,
        parent_id: UUID | None,
        set_parent: bool,
        active: bool | None,
    ) -> DependencyModel:
        if name is not None:
            row.name = name
        if set_parent:
            row.parent_id = parent_id
        if active is not None:
            row.active = active
        row.updated_at = datetime.now(UTC)
        await self.session.flush()
        return row

    async def children(self, dependency_id: UUID) -> int:
        return int(
            (
                await self.session.execute(
                    select(func.count())
                    .select_from(DependencyModel)
                    .where(DependencyModel.parent_id == dependency_id)
                )
            ).scalar_one()
        )

    async def membership_links(self, dependency_id: UUID) -> int:
        primary = (
            await self.session.execute(
                select(func.count())
                .select_from(MembershipModel)
                .where(MembershipModel.dependency_id == dependency_id)
            )
        ).scalar_one()
        extra = (
            await self.session.execute(
                select(func.count())
                .select_from(MembershipDependencyModel)
                .where(MembershipDependencyModel.dependency_id == dependency_id)
            )
        ).scalar_one()
        return int(primary) + int(extra)

    async def delete(self, row: DependencyModel) -> None:
        await self.session.delete(row)
        await self.session.flush()

    async def ancestors(self, dependency_id: UUID) -> list[UUID]:
        chain: list[UUID] = []
        current: UUID | None = dependency_id
        seen: set[UUID] = set()
        while current is not None and current not in seen:
            seen.add(current)
            row = await self.session.get(DependencyModel, current)
            if row is None:
                break
            chain.append(row.id)
            current = row.parent_id
        return chain


class RoleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_all(self, tenant_id: UUID) -> list[RoleView]:
        rows = (
            await self.session.execute(
                select(RoleModel, PermissionModel.key)
                .outerjoin(RolePermissionModel, RolePermissionModel.role_id == RoleModel.id)
                .outerjoin(PermissionModel, PermissionModel.id == RolePermissionModel.permission_id)
                .where(RoleModel.tenant_id == tenant_id)
                .order_by(RoleModel.is_system.desc(), RoleModel.name)
            )
        ).all()
        grouped: dict[UUID, RoleView] = {}
        permissions: dict[UUID, set[str]] = {}
        for row, permission_key in rows:
            if row.id not in grouped:
                grouped[row.id] = RoleView(
                    id=row.id,
                    key=row.key,
                    name=row.name,
                    description=row.description,
                    is_system=row.is_system,
                    permissions=(),
                )
            permissions.setdefault(row.id, set())
            if permission_key is not None:
                permissions[row.id].add(str(permission_key))
        return [
            RoleView(
                id=role.id,
                key=role.key,
                name=role.name,
                description=role.description,
                is_system=role.is_system,
                permissions=tuple(sorted(permissions.get(role.id, set()))),
            )
            for role in grouped.values()
        ]

    async def get(self, tenant_id: UUID, role_id: UUID) -> RoleModel | None:
        row = await self.session.get(RoleModel, role_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return row

    async def get_by_key(self, tenant_id: UUID, key: str) -> RoleModel | None:
        return (
            await self.session.execute(
                select(RoleModel).where(RoleModel.tenant_id == tenant_id, RoleModel.key == key)
            )
        ).scalar_one_or_none()

    async def create(
        self,
        *,
        tenant_id: UUID,
        key: str,
        name: str,
        description: str,
        is_system: bool = False,
    ) -> RoleModel:
        row = RoleModel(
            id=uuid7(),
            tenant_id=tenant_id,
            key=key,
            name=name,
            description=description,
            is_system=is_system,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def catalog(self) -> list[PermissionModel]:
        return list(
            (
                await self.session.scalars(select(PermissionModel).order_by(PermissionModel.key))
            ).all()
        )

    async def permission_ids(self, keys: tuple[str, ...]) -> dict[str, UUID]:
        if not keys:
            return {}
        rows = (
            await self.session.execute(
                select(PermissionModel.key, PermissionModel.id).where(PermissionModel.key.in_(keys))
            )
        ).all()
        return {str(key): permission_id for key, permission_id in rows}

    async def set_permissions(
        self, *, tenant_id: UUID, role_id: UUID, permission_ids: list[UUID]
    ) -> None:
        await self.session.execute(
            delete(RolePermissionModel).where(
                RolePermissionModel.tenant_id == tenant_id,
                RolePermissionModel.role_id == role_id,
            )
        )
        for permission_id in permission_ids:
            self.session.add(
                RolePermissionModel(
                    id=uuid7(),
                    tenant_id=tenant_id,
                    role_id=role_id,
                    permission_id=permission_id,
                )
            )
        await self.session.flush()

    async def permission_keys(self, tenant_id: UUID, role_id: UUID) -> list[str]:
        rows = (
            await self.session.scalars(
                select(PermissionModel.key)
                .join(RolePermissionModel, RolePermissionModel.permission_id == PermissionModel.id)
                .where(
                    RolePermissionModel.tenant_id == tenant_id,
                    RolePermissionModel.role_id == role_id,
                )
                .order_by(PermissionModel.key)
            )
        ).all()
        return [str(row) for row in rows]

    async def assignment_count(self, role_id: UUID) -> int:
        return int(
            (
                await self.session.execute(
                    select(func.count())
                    .select_from(MembershipRoleModel)
                    .where(MembershipRoleModel.role_id == role_id)
                )
            ).scalar_one()
        )

    async def delete(self, row: RoleModel) -> None:
        await self.session.delete(row)
        await self.session.flush()


class MemberRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_all(self, tenant_id: UUID) -> list[MemberView]:
        rows = (
            await self.session.execute(
                select(MembershipModel, UserModel)
                .join(UserModel, UserModel.id == MembershipModel.user_id)
                .where(MembershipModel.tenant_id == tenant_id)
                .order_by(UserModel.full_name, UserModel.email)
            )
        ).all()
        membership_ids = [membership.id for membership, _ in rows]
        dependencies = await self._dependencies_by_membership(tenant_id, membership_ids)
        roles = await self._roles_by_membership(membership_ids)
        return [
            MemberView(
                membership_id=membership.id,
                user_id=user.id,
                email=user.email,
                full_name=user.full_name,
                status=membership.status,
                is_org_admin=membership.is_org_admin,
                dependency_ids=tuple(dependencies.get(membership.id, [])),
                roles=tuple(roles.get(membership.id, [])),
            )
            for membership, user in rows
        ]

    async def _dependencies_by_membership(
        self, tenant_id: UUID, membership_ids: list[UUID]
    ) -> dict[UUID, list[UUID]]:
        if not membership_ids:
            return {}
        primary_rows = (
            await self.session.execute(
                select(MembershipModel.id, MembershipModel.dependency_id).where(
                    MembershipModel.tenant_id == tenant_id,
                    MembershipModel.dependency_id.is_not(None),
                )
            )
        ).all()
        extra_rows = (
            await self.session.execute(
                select(
                    MembershipDependencyModel.membership_id,
                    MembershipDependencyModel.dependency_id,
                ).where(MembershipDependencyModel.tenant_id == tenant_id)
            )
        ).all()
        grouped: dict[UUID, set[UUID]] = {}
        for membership_id, dependency_id in [*primary_rows, *extra_rows]:
            if dependency_id is None:
                continue
            grouped.setdefault(membership_id, set()).add(dependency_id)
        return {membership_id: sorted(values) for membership_id, values in grouped.items()}

    async def _roles_by_membership(
        self, membership_ids: list[UUID]
    ) -> dict[UUID, list[RoleAssignmentView]]:
        if not membership_ids:
            return {}
        rows = (
            await self.session.execute(
                select(
                    MembershipRoleModel.membership_id,
                    MembershipRoleModel.role_id,
                    MembershipRoleModel.dependency_id,
                    RoleModel.key,
                )
                .join(RoleModel, RoleModel.id == MembershipRoleModel.role_id)
                .where(MembershipRoleModel.membership_id.in_(membership_ids))
            )
        ).all()
        grouped: dict[UUID, list[RoleAssignmentView]] = {}
        for membership_id, role_id, dependency_id, role_key in rows:
            grouped.setdefault(membership_id, []).append(
                RoleAssignmentView(
                    role_id=role_id,
                    role_key=str(role_key),
                    dependency_id=dependency_id,
                )
            )
        return grouped

    async def get(self, tenant_id: UUID, membership_id: UUID) -> MemberView | None:
        members = await self.list_all(tenant_id)
        return next((item for item in members if item.membership_id == membership_id), None)

    async def set_dependencies(
        self, *, tenant_id: UUID, membership_id: UUID, dependency_ids: list[UUID]
    ) -> None:
        await self.session.execute(
            delete(MembershipDependencyModel).where(
                MembershipDependencyModel.tenant_id == tenant_id,
                MembershipDependencyModel.membership_id == membership_id,
            )
        )
        membership = await self.session.get(MembershipModel, membership_id)
        if membership is not None:
            membership.dependency_id = dependency_ids[0] if dependency_ids else None
        for dependency_id in dependency_ids:
            self.session.add(
                MembershipDependencyModel(
                    id=uuid7(),
                    tenant_id=tenant_id,
                    membership_id=membership_id,
                    dependency_id=dependency_id,
                )
            )
        await self.session.flush()

    async def set_roles(
        self,
        *,
        tenant_id: UUID,
        membership_id: UUID,
        assignments: list[tuple[UUID, UUID | None]],
    ) -> None:
        await self.session.execute(
            delete(MembershipRoleModel).where(
                MembershipRoleModel.tenant_id == tenant_id,
                MembershipRoleModel.membership_id == membership_id,
            )
        )
        for role_id, dependency_id in assignments:
            self.session.add(
                MembershipRoleModel(
                    id=uuid7(),
                    tenant_id=tenant_id,
                    membership_id=membership_id,
                    role_id=role_id,
                    dependency_id=dependency_id,
                )
            )
        await self.session.flush()

    async def update(
        self,
        membership: MembershipModel,
        *,
        status: str | None,
        is_org_admin: bool | None,
    ) -> None:
        if status is not None:
            membership.status = status
        if is_org_admin is not None:
            membership.is_org_admin = is_org_admin
        membership.updated_at = datetime.now(UTC)
        await self.session.flush()

    async def get_model(self, tenant_id: UUID, membership_id: UUID) -> MembershipModel | None:
        row = await self.session.get(MembershipModel, membership_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return row

    async def count_active_admins(
        self, tenant_id: UUID, *, exclude_membership_id: UUID | None = None
    ) -> int:
        stmt = (
            select(func.count())
            .select_from(MembershipModel)
            .where(
                MembershipModel.tenant_id == tenant_id,
                MembershipModel.status == "active",
                MembershipModel.is_org_admin.is_(True),
            )
        )
        if exclude_membership_id is not None:
            stmt = stmt.where(MembershipModel.id != exclude_membership_id)
        return int((await self.session.execute(stmt)).scalar_one())

    async def role_ids_in_tenant(self, tenant_id: UUID, role_ids: list[UUID]) -> set[UUID]:
        if not role_ids:
            return set()
        rows = (
            await self.session.scalars(
                select(RoleModel.id).where(
                    RoleModel.tenant_id == tenant_id, RoleModel.id.in_(role_ids)
                )
            )
        ).all()
        return set(rows)

    async def dependency_ids_in_tenant(
        self, tenant_id: UUID, dependency_ids: list[UUID]
    ) -> set[UUID]:
        if not dependency_ids:
            return set()
        rows = (
            await self.session.scalars(
                select(DependencyModel.id).where(
                    DependencyModel.tenant_id == tenant_id,
                    DependencyModel.id.in_(dependency_ids),
                )
            )
        ).all()
        return set(rows)

    async def user_is_member(self, tenant_id: UUID, user_id: UUID) -> bool:
        row = (
            await self.session.execute(
                select(MembershipModel.id).where(
                    MembershipModel.tenant_id == tenant_id,
                    MembershipModel.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        return row is not None


class AclRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def dataset_exists(self, tenant_id: UUID, dataset_id: UUID) -> bool:
        from nexo.catalog.infrastructure.models import DatasetModel

        found = (
            await self.session.execute(
                select(DatasetModel.id).where(
                    DatasetModel.tenant_id == tenant_id,
                    DatasetModel.id == dataset_id,
                )
            )
        ).first()
        return found is not None

    async def list_all(self, tenant_id: UUID, dataset_id: UUID) -> list[AclView]:
        rows = (
            await self.session.scalars(
                select(DatasetAclModel)
                .where(
                    DatasetAclModel.tenant_id == tenant_id,
                    DatasetAclModel.dataset_id == dataset_id,
                )
                .order_by(DatasetAclModel.principal_type, DatasetAclModel.created_at)
            )
        ).all()
        return [_acl_view(row) for row in rows]

    async def get(self, tenant_id: UUID, acl_id: UUID) -> DatasetAclModel | None:
        row = await self.session.get(DatasetAclModel, acl_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return row

    async def upsert(
        self,
        *,
        tenant_id: UUID,
        dataset_id: UUID,
        principal_type: str,
        principal_id: UUID,
        can_read: bool,
        can_write: bool,
        can_approve: bool,
        created_by: UUID | None,
    ) -> DatasetAclModel:
        row = (
            await self.session.execute(
                select(DatasetAclModel).where(
                    DatasetAclModel.tenant_id == tenant_id,
                    DatasetAclModel.dataset_id == dataset_id,
                    DatasetAclModel.principal_type == principal_type,
                    DatasetAclModel.principal_id == principal_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            row = DatasetAclModel(
                id=uuid7(),
                tenant_id=tenant_id,
                dataset_id=dataset_id,
                principal_type=principal_type,
                principal_id=principal_id,
                can_read=can_read,
                can_write=can_write,
                can_approve=can_approve,
                created_by=created_by,
            )
            self.session.add(row)
        else:
            row.can_read = can_read
            row.can_write = can_write
            row.can_approve = can_approve
            row.updated_at = datetime.now(UTC)
        await self.session.flush()
        return row

    async def delete(self, row: DatasetAclModel) -> None:
        await self.session.delete(row)
        await self.session.flush()


def require_dependency(row: DependencyModel | None) -> DependencyModel:
    if row is None:
        raise NotFoundError("Dependencia no encontrada.")
    return row
