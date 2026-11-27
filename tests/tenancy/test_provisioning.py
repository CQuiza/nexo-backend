from __future__ import annotations

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError

from nexo.audit.infrastructure.models import AuditEventModel
from nexo.shared.application.context import RequestContext
from nexo.shared.domain.errors import ConflictError, ValidationError
from nexo.shared.domain.ids import uuid7
from nexo.shared.infrastructure.db import Database
from nexo.shared.infrastructure.models import OutboxEventModel
from nexo.tenancy.domain.tenant import TenantStatus
from nexo.tenancy.infrastructure.models import (
    DependencyModel,
    RoleModel,
    TenantDomainModel,
    TenantModel,
)


async def test_provision_creates_tenant_graph(
    provisioner,
    owner_db: Database,
    platform_context: RequestContext,
) -> None:
    tenant = await provisioner("acme", domain="acme.localhost", name="ACME Gobierno")
    assert tenant.slug == "acme"
    assert tenant.status == TenantStatus.ACTIVE
    assert tenant.limits.max_datasets == 50

    async with owner_db.session(platform_context) as session:
        domain = (
            await session.execute(
                select(TenantDomainModel).where(TenantDomainModel.tenant_id == tenant.id)
            )
        ).scalar_one()
        assert domain.domain == "acme.localhost"

        root = (
            await session.execute(
                select(DependencyModel).where(DependencyModel.tenant_id == tenant.id)
            )
        ).scalar_one()
        assert root.slug == "root" and root.is_root

        roles = (
            (await session.execute(select(RoleModel).where(RoleModel.tenant_id == tenant.id)))
            .scalars()
            .all()
        )
        assert {role.key for role in roles} >= {"org_admin", "reviewer", "editor", "viewer"}
        assert all(role.is_system for role in roles)

        outbox = (
            await session.execute(
                select(OutboxEventModel).where(OutboxEventModel.tenant_id == tenant.id)
            )
        ).scalar_one()
        assert outbox.event_type == "tenant.created"

        audit = (
            await session.execute(
                select(AuditEventModel).where(AuditEventModel.tenant_id == tenant.id)
            )
        ).scalar_one()
        assert audit.action == "tenant.created"


async def test_provision_is_idempotent(provisioner, owner_db: Database, platform_context) -> None:
    first = await provisioner("acme", domain="acme.localhost")
    second = await provisioner("acme", domain="acme.localhost")
    assert first.id == second.id

    async with owner_db.session(platform_context) as session:
        total = (await session.execute(select(func.count()).select_from(TenantModel))).scalar_one()
        assert total == 1


async def test_invalid_slug_is_rejected(provisioner) -> None:
    with pytest.raises(ValidationError):
        await provisioner("ACME!", domain="acme.localhost")


async def test_duplicate_domain_is_rejected(provisioner) -> None:
    await provisioner("alpha", domain="shared.localhost")
    with pytest.raises(ConflictError):
        await provisioner("beta", domain="shared.localhost")


async def test_rls_isolates_tenant_reads_and_writes(
    provisioner,
    app_db: Database,
    owner_db: Database,
    platform_context: RequestContext,
) -> None:
    alpha = await provisioner("alpha", domain="alpha.localhost")
    beta = await provisioner("beta", domain="beta.localhost")

    async with app_db.session(RequestContext(tenant_id=alpha.id)) as session:
        tenants = (await session.execute(select(TenantModel))).scalars().all()
        assert [row.slug for row in tenants] == ["alpha"]

        dependencies = (await session.execute(select(DependencyModel))).scalars().all()
        assert dependencies and all(row.tenant_id == alpha.id for row in dependencies)

        domains = (await session.execute(select(TenantDomainModel))).scalars().all()
        assert domains and all(row.tenant_id == alpha.id for row in domains)

    with pytest.raises(DBAPIError) as exc:
        async with app_db.session(RequestContext(tenant_id=alpha.id)) as session:
            session.add(
                DependencyModel(
                    id=uuid7(),
                    tenant_id=beta.id,
                    slug="intruso",
                    name="Intruso",
                    is_root=False,
                    active=True,
                )
            )
            await session.flush()
    assert "row-level security" in str(exc.value).lower() or "policy" in str(exc.value).lower()

    async with app_db.session(RequestContext()) as session:
        assert (await session.execute(select(TenantModel))).scalars().all() == []
        assert (await session.execute(select(DependencyModel))).scalars().all() == []

    async with owner_db.session(platform_context) as session:
        assert (
            await session.execute(select(func.count()).select_from(TenantModel))
        ).scalar_one() == 2
        assert (
            await session.execute(select(func.count()).select_from(DependencyModel))
        ).scalar_one() == 2


async def test_audit_is_append_only(app_db: Database, provisioner) -> None:
    alpha = await provisioner("alpha", domain="alpha.localhost")
    with pytest.raises(DBAPIError):
        async with app_db.session(RequestContext(tenant_id=alpha.id)) as session:
            await session.execute(update(AuditEventModel).values(action="hacked"))
            await session.flush()
    with pytest.raises(DBAPIError):
        async with app_db.session(RequestContext(tenant_id=alpha.id)) as session:
            await session.execute(AuditEventModel.__table__.delete())
            await session.flush()


async def test_platform_context_sees_all_tenants(
    provisioner,
    owner_db: Database,
    platform_context: RequestContext,
) -> None:
    await provisioner("alpha", domain="alpha.localhost")
    await provisioner("beta", domain="beta.localhost")
    async with owner_db.session(platform_context) as session:
        rows = (await session.execute(select(TenantModel))).scalars().all()
        assert sorted(row.slug for row in rows) == ["alpha", "beta"]
