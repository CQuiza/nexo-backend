from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.bootstrap.settings import Settings
from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database
from nexo.tenancy.domain.tenant import TenantContext, TenantStatus
from nexo.tenancy.infrastructure.models import (
    ImpersonationSessionModel,
    TenantDomainModel,
    TenantModel,
)


def normalize_host(host: str) -> str:
    value = (host or "").strip().lower()
    value = value.split("]")[0].lstrip("[") if value.startswith("[") else value.split(":")[0]
    return value.rstrip(".")


def _context_from_model(
    tenant: TenantModel,
    *,
    impersonation_id: UUID | None = None,
    impersonated_by: str | None = None,
) -> TenantContext:
    return TenantContext(
        id=tenant.id,
        slug=tenant.slug,
        name=tenant.name,
        status=TenantStatus(tenant.status),
        branding=tenant.branding or {},
        limits=tenant.limits or {},
        settings=tenant.settings or {},
        impersonation_id=impersonation_id,
        impersonated_by=impersonated_by,
    )


class TenantResolver:
    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings

    async def resolve_host(self, host: str) -> TenantContext | None:
        normalized = normalize_host(host)
        if not normalized:
            return None
        platform_context = RequestContext(is_platform_admin=True)
        async with self.database.session(platform_context) as session:
            result = await session.execute(
                select(TenantModel)
                .join(TenantDomainModel, TenantDomainModel.tenant_id == TenantModel.id)
                .where(TenantDomainModel.domain == normalized)
            )
            tenant = result.scalar_one_or_none()
            if tenant is not None:
                return _context_from_model(tenant)

            root = self.settings.public_root_domain.lower().strip(".")
            if root and normalized.endswith(f".{root}"):
                slug = normalized[: -(len(root) + 1)].split(".")[0]
                tenant = await self._by_slug(session, slug)
                if tenant is not None:
                    return _context_from_model(tenant)

            if (
                not self.settings.is_production
                and self.settings.default_tenant_slug
                and normalized in {"localhost", "127.0.0.1", "::1"}
            ):
                tenant = await self._by_slug(session, self.settings.default_tenant_slug)
                if tenant is not None:
                    return _context_from_model(tenant)
        return None

    async def resolve_impersonation(self, token: str) -> TenantContext | None:
        if not token:
            return None
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        platform_context = RequestContext(is_platform_admin=True)
        async with self.database.session(platform_context) as session:
            result = await session.execute(
                select(ImpersonationSessionModel, TenantModel)
                .join(TenantModel, TenantModel.id == ImpersonationSessionModel.tenant_id)
                .where(
                    ImpersonationSessionModel.token_hash == token_hash,
                    ImpersonationSessionModel.expires_at > datetime.now(UTC),
                    ImpersonationSessionModel.revoked_at.is_(None),
                )
            )
            row = result.one_or_none()
            if row is None:
                return None
            impersonation, tenant = row
            return _context_from_model(
                tenant,
                impersonation_id=impersonation.id,
                impersonated_by=impersonation.actor_label,
            )

    @staticmethod
    async def _by_slug(session: AsyncSession, slug: str) -> TenantModel | None:
        result = await session.execute(select(TenantModel).where(TenantModel.slug == slug))
        return result.scalar_one_or_none()
