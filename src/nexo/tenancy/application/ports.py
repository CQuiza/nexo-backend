from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from nexo.shared.domain.clock import Clock
from nexo.shared.domain.pagination import PageParams
from nexo.tenancy.domain.tenant import (
    Dependency,
    Tenant,
    TenantDomain,
    TenantStatus,
)


class TenantRepositoryPort(Protocol):
    async def get(self, tenant_id: UUID) -> Tenant | None: ...

    async def get_by_slug(self, slug: str) -> Tenant | None: ...

    async def list(
        self,
        params: PageParams,
        *,
        status: TenantStatus | None = None,
    ) -> tuple[list[Tenant], int]: ...

    async def add(self, tenant: Tenant) -> Tenant: ...

    async def update(self, tenant: Tenant) -> Tenant: ...


class TenantDomainRepositoryPort(Protocol):
    async def get_by_domain(self, domain: str) -> TenantDomain | None: ...

    async def get_primary(self, tenant_id: UUID) -> TenantDomain | None: ...

    async def add(self, domain: TenantDomain) -> TenantDomain: ...


class DependencyRepositoryPort(Protocol):
    async def add(self, dependency: Dependency) -> Dependency: ...


class RoleCatalogPort(Protocol):
    async def ensure_system_roles(self, tenant_id: UUID) -> None: ...


class AuditPort(Protocol):
    async def record(
        self,
        *,
        tenant_id: UUID | None,
        action: str,
        entity_type: str,
        actor_type: str = "system",
        actor_id: UUID | None = None,
        actor_label: str | None = None,
        entity_id: str | None = None,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> None: ...


class OutboxPort(Protocol):
    async def append(
        self,
        tenant_id: UUID,
        event_type: str,
        payload: dict[str, Any],
        *,
        available_at: datetime | None = None,
    ) -> Any: ...


class ImpersonationRepositoryPort(Protocol):
    async def add(
        self,
        *,
        tenant_id: UUID,
        actor_label: str,
        reason: str,
        token_hash: str,
        expires_at: datetime,
    ) -> UUID: ...


ClockPort = Clock
