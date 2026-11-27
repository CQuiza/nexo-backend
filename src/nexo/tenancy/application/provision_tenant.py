from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from nexo.shared.domain.errors import ConflictError, ValidationError
from nexo.tenancy.application.ports import (
    AuditPort,
    ClockPort,
    DependencyRepositoryPort,
    OutboxPort,
    RoleCatalogPort,
    TenantDomainRepositoryPort,
    TenantRepositoryPort,
)
from nexo.tenancy.domain.tenant import (
    Dependency,
    Tenant,
    TenantBranding,
    TenantDomain,
    TenantLimits,
)

SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])?$")


@dataclass(frozen=True)
class ProvisionTenantCommand:
    slug: str
    name: str
    primary_domain: str | None = None
    root_domain: str = "localhost"
    limits: TenantLimits | None = None
    branding: TenantBranding | None = None
    actor_label: str = "platform-admin"
    request_id: str | None = None


class ProvisionTenant:
    def __init__(
        self,
        *,
        tenants: TenantRepositoryPort,
        domains: TenantDomainRepositoryPort,
        dependencies: DependencyRepositoryPort,
        catalog: RoleCatalogPort,
        audit: AuditPort,
        outbox: OutboxPort,
        clock: ClockPort,
    ) -> None:
        self.tenants = tenants
        self.domains = domains
        self.dependencies = dependencies
        self.catalog = catalog
        self.audit = audit
        self.outbox = outbox
        self.clock = clock

    async def execute(self, command: ProvisionTenantCommand) -> Tenant:
        slug = command.slug.strip().lower()
        if not SLUG_RE.match(slug):
            raise ValidationError(
                "El slug debe tener entre 3 y 63 caracteres, minúsculas, números o guiones.",
                errors=[{"field": "slug", "code": "invalid", "message": "slug inválido"}],
            )

        existing = await self.tenants.get_by_slug(slug)
        if existing is not None:
            await self.catalog.ensure_system_roles(existing.id)
            return existing

        domain_name = (command.primary_domain or f"{slug}.{command.root_domain}").lower()
        if await self.domains.get_by_domain(domain_name) is not None:
            raise ConflictError(
                "El dominio ya está asignado a otro tenant.",
                errors=[{"field": "primary_domain", "code": "duplicate", "message": domain_name}],
            )

        tenant = Tenant.create(
            slug=slug,
            name=command.name.strip(),
            limits=command.limits,
            branding=command.branding,
        )
        await self.tenants.add(tenant)
        await self.domains.add(
            TenantDomain.create(tenant_id=tenant.id, domain=domain_name, is_primary=True)
        )
        await self.dependencies.add(
            Dependency.create(
                tenant_id=tenant.id,
                slug="root",
                name="Organización",
                is_root=True,
            )
        )
        await self.catalog.ensure_system_roles(tenant.id)

        after = self._snapshot(tenant)
        await self.audit.record(
            tenant_id=tenant.id,
            actor_type="platform_admin",
            actor_label=command.actor_label,
            action="tenant.created",
            entity_type="tenant",
            entity_id=str(tenant.id),
            after=after,
            request_id=command.request_id,
        )
        await self.outbox.append(
            tenant.id,
            "tenant.created",
            {
                "tenant_id": str(tenant.id),
                "slug": tenant.slug,
                "name": tenant.name,
                "primary_domain": domain_name,
            },
        )
        return tenant

    @staticmethod
    def _snapshot(tenant: Tenant) -> dict[str, Any]:
        return {
            "id": str(tenant.id),
            "slug": tenant.slug,
            "name": tenant.name,
            "status": tenant.status.value,
            "limits": tenant.limits.to_dict(),
            "branding": tenant.branding.to_dict(),
        }
