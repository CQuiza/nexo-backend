from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from nexo.shared.domain.clock import Clock
from nexo.shared.domain.errors import ConflictError, NotFoundError
from nexo.tenancy.application.ports import AuditPort, OutboxPort, TenantRepositoryPort
from nexo.tenancy.domain.tenant import Tenant, TenantLimits, TenantStatus


@dataclass(frozen=True)
class ChangeTenantStatusCommand:
    tenant_id: UUID
    target: TenantStatus
    reason: str | None = None
    actor_label: str = "platform-admin"
    request_id: str | None = None


class ChangeTenantStatus:
    def __init__(
        self,
        *,
        tenants: TenantRepositoryPort,
        audit: AuditPort,
        outbox: OutboxPort,
        clock: Clock,
    ) -> None:
        self.tenants = tenants
        self.audit = audit
        self.outbox = outbox
        self.clock = clock

    async def execute(self, command: ChangeTenantStatusCommand) -> Tenant:
        tenant = await self.tenants.get(command.tenant_id)
        if tenant is None:
            raise NotFoundError("Tenant no encontrado.")
        if tenant.status == command.target:
            return tenant
        if tenant.status == TenantStatus.ARCHIVED:
            raise ConflictError("Un tenant archivado no puede cambiar de estado.")
        if command.target == TenantStatus.ACTIVE and tenant.status != TenantStatus.SUSPENDED:
            raise ConflictError("Solo un tenant suspendido puede reactivarse.")

        before = {"status": tenant.status.value}
        tenant.status = command.target
        tenant.updated_at = self.clock.now()
        if command.target == TenantStatus.ARCHIVED:
            tenant.archived_at = self.clock.now()
        await self.tenants.update(tenant)

        action = {
            TenantStatus.ACTIVE: "tenant.activated",
            TenantStatus.SUSPENDED: "tenant.suspended",
            TenantStatus.ARCHIVED: "tenant.archived",
        }[command.target]
        after = {"status": tenant.status.value, "reason": command.reason}
        await self.audit.record(
            tenant_id=tenant.id,
            actor_type="platform_admin",
            actor_label=command.actor_label,
            action=action,
            entity_type="tenant",
            entity_id=str(tenant.id),
            before=before,
            after=after,
            request_id=command.request_id,
        )
        await self.outbox.append(
            tenant.id,
            "tenant.status_changed",
            {"tenant_id": str(tenant.id), "status": tenant.status.value, "reason": command.reason},
        )
        return tenant


@dataclass(frozen=True)
class UpdateTenantLimitsCommand:
    tenant_id: UUID
    limits: dict[str, int]
    actor_label: str = "platform-admin"
    request_id: str | None = None


class UpdateTenantLimits:
    def __init__(
        self,
        *,
        tenants: TenantRepositoryPort,
        audit: AuditPort,
        outbox: OutboxPort,
        clock: Clock,
    ) -> None:
        self.tenants = tenants
        self.audit = audit
        self.outbox = outbox
        self.clock = clock

    async def execute(self, command: UpdateTenantLimitsCommand) -> Tenant:
        tenant = await self.tenants.get(command.tenant_id)
        if tenant is None:
            raise NotFoundError("Tenant no encontrado.")
        before: dict[str, Any] = tenant.limits.to_dict()
        tenant.limits = TenantLimits.from_dict(command.limits)
        tenant.updated_at = self.clock.now()
        await self.tenants.update(tenant)
        after = tenant.limits.to_dict()
        await self.audit.record(
            tenant_id=tenant.id,
            actor_type="platform_admin",
            actor_label=command.actor_label,
            action="tenant.limits_updated",
            entity_type="tenant",
            entity_id=str(tenant.id),
            before=before,
            after=after,
            request_id=command.request_id,
        )
        await self.outbox.append(
            tenant.id,
            "tenant.limits_updated",
            {"tenant_id": str(tenant.id), "limits": after},
        )
        return tenant
