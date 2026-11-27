from __future__ import annotations

from collections.abc import AsyncIterator
from urllib.parse import urlsplit

import pytest
from sqlalchemy import text

from nexo.audit.infrastructure.service import AuditService
from nexo.authorization.infrastructure.seeder import SystemRoleSeeder
from nexo.shared.application.context import RequestContext
from nexo.shared.domain.clock import SystemClock
from nexo.shared.infrastructure.db import Database
from nexo.shared.infrastructure.outbox import OutboxRepository
from nexo.tenancy.application.provision_tenant import ProvisionTenant, ProvisionTenantCommand
from nexo.tenancy.domain.tenant import Tenant
from nexo.tenancy.infrastructure.repositories import (
    DependencyRepository,
    TenantDomainRepository,
    TenantRepository,
)
from tests.tenancy.env import get_test_env

TABLES = (
    "notifications",
    "notification_preferences",
    "notification_templates",
    "analytics_exports",
    "dashboard_cache",
    "dashboard_widgets",
    "dashboards",
    "changeset_comments",
    "connector_runs",
    "connectors",
    "changeset_rows",
    "dataset_changesets",
    "ingestion_jobs",
    "record_revisions",
    "records",
    "attachments",
    "dataset_field_indexes",
    "dataset_fields",
    "dataset_acl",
    "dataset_versions",
    "datasets",
    "categories",
    "role_permissions",
    "membership_dependencies",
    "session_refresh_tokens",
    "sessions",
    "password_resets",
    "invitations",
    "membership_roles",
    "memberships",
    "login_throttle",
    "api_keys",
    "sso_configs",
    "users",
    "idempotency_keys",
    "outbox_events",
    "audit_events",
    "roles",
    "dependencies",
    "impersonation_sessions",
    "platform_admins",
    "tenant_domains",
    "tenants",
)


def _url(name: str) -> str:
    value = get_test_env(name)
    if not value:
        pytest.skip(f"{name} no configurado")
    if not urlsplit(value).path.endswith("_test"):
        pytest.fail(f"{name} debe apuntar a una base *_test")
    return value


@pytest.fixture
async def owner_db() -> AsyncIterator[Database]:
    database = Database(_url("TEST_DATABASE_URL"))
    yield database
    await database.dispose()


@pytest.fixture
async def app_db() -> AsyncIterator[Database]:
    database = Database(_url("TEST_APP_DATABASE_URL"))
    yield database
    await database.dispose()


@pytest.fixture
def platform_context() -> RequestContext:
    return RequestContext(is_platform_admin=True, actor_label="pytest-platform")


@pytest.fixture(autouse=True)
async def clean_db(owner_db: Database, platform_context: RequestContext) -> None:
    from nexo.shared.infrastructure.storage import MemoryStorage

    MemoryStorage.clear()
    async with owner_db.session(platform_context) as session:
        await session.execute(
            text(f"TRUNCATE TABLE {', '.join(f'public.{table}' for table in TABLES)} CASCADE")
        )


@pytest.fixture
def provisioner(owner_db: Database, platform_context: RequestContext):
    async def _provision(
        slug: str,
        *,
        domain: str | None = None,
        name: str | None = None,
    ) -> Tenant:
        async with owner_db.session(platform_context) as session:
            use_case = ProvisionTenant(
                tenants=TenantRepository(session),
                domains=TenantDomainRepository(session),
                dependencies=DependencyRepository(session),
                catalog=SystemRoleSeeder(session),
                audit=AuditService(session),
                outbox=OutboxRepository(session),
                clock=SystemClock(),
            )
            return await use_case.execute(
                ProvisionTenantCommand(
                    slug=slug,
                    name=name or f"Tenant {slug}",
                    primary_domain=domain or f"{slug}.localhost",
                    root_domain="localhost",
                    actor_label="pytest-platform",
                )
            )

    return _provision
