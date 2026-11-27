from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from nexo.shared.domain.clock import Clock
from nexo.shared.domain.errors import ForbiddenError, NotFoundError
from nexo.tenancy.application.ports import (
    AuditPort,
    ImpersonationRepositoryPort,
    TenantRepositoryPort,
)
from nexo.tenancy.domain.tenant import Tenant, TenantStatus


@dataclass(frozen=True)
class ImpersonationGrant:
    token: str
    expires_at: datetime
    tenant: Tenant


@dataclass(frozen=True)
class StartImpersonationCommand:
    tenant_id: UUID
    reason: str
    actor_label: str = "platform-admin"
    ttl_minutes: int = 60
    request_id: str | None = None


class StartImpersonation:
    def __init__(
        self,
        *,
        tenants: TenantRepositoryPort,
        impersonations: ImpersonationRepositoryPort,
        audit: AuditPort,
        clock: Clock,
    ) -> None:
        self.tenants = tenants
        self.impersonations = impersonations
        self.audit = audit
        self.clock = clock

    async def execute(self, command: StartImpersonationCommand) -> ImpersonationGrant:
        tenant = await self.tenants.get(command.tenant_id)
        if tenant is None:
            raise NotFoundError("Tenant no encontrado.")
        if tenant.status != TenantStatus.ACTIVE:
            raise ForbiddenError("Solo se puede impersonar un tenant activo.")
        ttl_minutes = max(1, min(240, command.ttl_minutes))
        expires_at = self.clock.now() + timedelta(minutes=ttl_minutes)
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        session_id = await self.impersonations.add(
            tenant_id=tenant.id,
            actor_label=command.actor_label,
            reason=command.reason,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        await self.audit.record(
            tenant_id=tenant.id,
            actor_type="platform_admin",
            actor_label=command.actor_label,
            action="tenant.impersonation_started",
            entity_type="tenant",
            entity_id=str(tenant.id),
            after={
                "impersonation_id": str(session_id),
                "expires_at": expires_at.isoformat(),
                "reason": command.reason,
            },
            request_id=command.request_id,
        )
        return ImpersonationGrant(token=token, expires_at=expires_at, tenant=tenant)
