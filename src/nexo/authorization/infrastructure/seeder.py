from __future__ import annotations

from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.domain.catalog import SYSTEM_ROLES
from nexo.authorization.infrastructure.models import PermissionModel, RolePermissionModel
from nexo.shared.domain.ids import uuid7
from nexo.tenancy.infrastructure.models import RoleModel


class SystemRoleSeeder:
    """Crea y sincroniza los roles de sistema de un tenant.

    Es idempotente: se ejecuta al aprovisionar y puede repetirse para reparar
    permisos de tenants existentes.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def ensure_system_roles(self, tenant_id: UUID) -> None:
        permission_ids = dict(
            (await self.session.execute(select(PermissionModel.key, PermissionModel.id))).all()
        )
        for key, definition in SYSTEM_ROLES.items():
            role = (
                await self.session.execute(
                    select(RoleModel).where(RoleModel.tenant_id == tenant_id, RoleModel.key == key)
                )
            ).scalar_one_or_none()
            if role is None:
                role = RoleModel(
                    id=uuid7(),
                    tenant_id=tenant_id,
                    key=key,
                    name=definition.name,
                    description=definition.description,
                    is_system=True,
                )
                self.session.add(role)
                await self.session.flush()
            else:
                role.name = definition.name
                role.description = definition.description
                role.is_system = True
                await self.session.flush()
            desired = {
                permission_ids[permission]
                for permission in definition.permissions
                if permission in permission_ids
            }
            current_rows = (
                (
                    await self.session.execute(
                        select(RolePermissionModel.permission_id).where(
                            RolePermissionModel.tenant_id == tenant_id,
                            RolePermissionModel.role_id == role.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            current = set(current_rows)
            for permission_id in desired - current:
                self.session.add(
                    RolePermissionModel(
                        id=uuid7(),
                        tenant_id=tenant_id,
                        role_id=role.id,
                        permission_id=permission_id,
                    )
                )
            stale = current - desired
            if stale:
                await self.session.execute(
                    delete(RolePermissionModel).where(
                        RolePermissionModel.tenant_id == tenant_id,
                        RolePermissionModel.role_id == role.id,
                        RolePermissionModel.permission_id.in_(stale),
                    )
                )
            await self.session.flush()
