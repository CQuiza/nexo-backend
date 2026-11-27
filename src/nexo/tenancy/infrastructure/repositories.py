from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.shared.domain.ids import uuid7
from nexo.shared.domain.pagination import PageParams
from nexo.tenancy.domain.tenant import (
    Dependency,
    Role,
    Tenant,
    TenantBranding,
    TenantDomain,
    TenantLimits,
    TenantStatus,
)
from nexo.tenancy.infrastructure.models import (
    DependencyModel,
    ImpersonationSessionModel,
    RoleModel,
    TenantDomainModel,
    TenantModel,
)


def _tenant_to_domain(row: TenantModel) -> Tenant:
    return Tenant(
        id=row.id,
        slug=row.slug,
        name=row.name,
        status=TenantStatus(row.status),
        settings=row.settings or {},
        branding=TenantBranding.from_dict(row.branding, fallback_name=row.name),
        limits=TenantLimits.from_dict(row.limits),
        archived_at=row.archived_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _domain_to_domain(row: TenantDomainModel) -> TenantDomain:
    return TenantDomain(
        id=row.id,
        tenant_id=row.tenant_id,
        domain=row.domain,
        is_primary=row.is_primary,
        verified_at=row.verified_at,
        created_at=row.created_at,
    )


class TenantRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, tenant_id: UUID) -> Tenant | None:
        row = await self.session.get(TenantModel, tenant_id)
        return _tenant_to_domain(row) if row else None

    async def get_by_slug(self, slug: str) -> Tenant | None:
        result = await self.session.execute(select(TenantModel).where(TenantModel.slug == slug))
        row = result.scalar_one_or_none()
        return _tenant_to_domain(row) if row else None

    async def list(
        self,
        params: PageParams,
        *,
        status: TenantStatus | None = None,
    ) -> tuple[list[Tenant], int]:
        stmt = select(TenantModel)
        if status is not None:
            stmt = stmt.where(TenantModel.status == status.value)
        if params.query:
            pattern = f"%{params.query.strip()}%"
            stmt = stmt.where(TenantModel.name.ilike(pattern) | TenantModel.slug.ilike(pattern))
        count_stmt = select(func.count()).select_from(stmt.subquery())
        total = int((await self.session.execute(count_stmt)).scalar_one())
        rows = (
            await self.session.scalars(
                stmt.order_by(TenantModel.created_at.desc())
                .limit(params.limit)
                .offset(params.offset)
            )
        ).all()
        return [_tenant_to_domain(row) for row in rows], total

    async def add(self, tenant: Tenant) -> Tenant:
        row = TenantModel(
            id=tenant.id,
            slug=tenant.slug,
            name=tenant.name,
            status=tenant.status.value,
            settings=tenant.settings,
            branding=tenant.branding.to_dict(),
            limits=tenant.limits.to_dict(),
            archived_at=tenant.archived_at,
        )
        self.session.add(row)
        await self.session.flush()
        return tenant

    async def update(self, tenant: Tenant) -> Tenant:
        row = await self.session.get(TenantModel, tenant.id)
        if row is None:
            return tenant
        row.slug = tenant.slug
        row.name = tenant.name
        row.status = tenant.status.value
        row.settings = tenant.settings
        row.branding = tenant.branding.to_dict()
        row.limits = tenant.limits.to_dict()
        row.archived_at = tenant.archived_at
        await self.session.flush()
        return tenant


class TenantDomainRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_domain(self, domain: str) -> TenantDomain | None:
        result = await self.session.execute(
            select(TenantDomainModel).where(TenantDomainModel.domain == domain)
        )
        row = result.scalar_one_or_none()
        return _domain_to_domain(row) if row else None

    async def get_primary(self, tenant_id: UUID) -> TenantDomain | None:
        result = await self.session.execute(
            select(TenantDomainModel).where(
                TenantDomainModel.tenant_id == tenant_id,
                TenantDomainModel.is_primary.is_(True),
            )
        )
        row = result.scalar_one_or_none()
        return _domain_to_domain(row) if row else None

    async def get_primary_many(self, tenant_ids: list[UUID]) -> dict[UUID, str]:
        if not tenant_ids:
            return {}
        rows = (
            await self.session.scalars(
                select(TenantDomainModel).where(
                    TenantDomainModel.tenant_id.in_(tenant_ids),
                    TenantDomainModel.is_primary.is_(True),
                )
            )
        ).all()
        return {row.tenant_id: row.domain for row in rows}

    async def add(self, domain: TenantDomain) -> TenantDomain:
        row = TenantDomainModel(
            id=domain.id,
            tenant_id=domain.tenant_id,
            domain=domain.domain,
            is_primary=domain.is_primary,
            verified_at=domain.verified_at,
        )
        self.session.add(row)
        await self.session.flush()
        return domain


class DependencyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, dependency: Dependency) -> Dependency:
        row = DependencyModel(
            id=dependency.id,
            tenant_id=dependency.tenant_id,
            slug=dependency.slug,
            name=dependency.name,
            parent_id=dependency.parent_id,
            is_root=dependency.is_root,
            active=dependency.active,
        )
        self.session.add(row)
        await self.session.flush()
        return dependency


class RoleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, role: Role) -> Role:
        row = RoleModel(
            id=role.id,
            tenant_id=role.tenant_id,
            key=role.key,
            name=role.name,
            description=role.description,
            is_system=role.is_system,
        )
        self.session.add(row)
        await self.session.flush()
        return role


class ImpersonationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(
        self,
        *,
        tenant_id: UUID,
        actor_label: str,
        reason: str,
        token_hash: str,
        expires_at: datetime,
    ) -> UUID:
        session_id = uuid7()
        row = ImpersonationSessionModel(
            id=session_id,
            tenant_id=tenant_id,
            actor_label=actor_label,
            reason=reason,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        self.session.add(row)
        await self.session.flush()
        return session_id

    async def get_by_token_hash(self, token_hash: str) -> ImpersonationSessionModel | None:
        result = await self.session.execute(
            select(ImpersonationSessionModel).where(
                ImpersonationSessionModel.token_hash == token_hash,
                ImpersonationSessionModel.expires_at > datetime.now(UTC),
                ImpersonationSessionModel.revoked_at.is_(None),
            )
        )
        return result.scalar_one_or_none()
