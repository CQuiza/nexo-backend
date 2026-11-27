#!/usr/bin/env python3
"""Crea tenants y usuarios de desarrollo idempotentes: ACME, Beta y admins."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from nexo.audit.infrastructure.service import AuditService
from nexo.authorization.infrastructure.seeder import SystemRoleSeeder
from nexo.bootstrap.settings import get_settings
from nexo.identity.domain.models import (
    Membership,
    MembershipStatus,
    User,
    UserStatus,
)
from nexo.identity.domain.security import hash_password
from nexo.identity.infrastructure.repositories import (
    MembershipRepository,
    UserRepository,
)
from nexo.shared.application.context import RequestContext
from nexo.shared.domain.clock import SystemClock
from nexo.shared.domain.ids import uuid7
from nexo.shared.infrastructure.db import Database
from nexo.shared.infrastructure.outbox import OutboxRepository
from nexo.tenancy.application.provision_tenant import ProvisionTenant, ProvisionTenantCommand
from nexo.tenancy.infrastructure.repositories import (
    DependencyRepository,
    TenantDomainRepository,
    TenantRepository,
)

TENANTS = (
    ("acme", "ACME Gobierno", "acme.localhost"),
    ("beta", "Beta Municipio", "beta.localhost"),
)


async def _ensure_user(
    users: UserRepository,
    *,
    email: str,
    password: str,
    full_name: str,
    is_platform_admin: bool,
) -> User:
    now = datetime.now(UTC)
    user = await users.get_by_email(email)
    if user is None:
        user = User(
            id=uuid7(),
            email=email,
            password_hash=hash_password(password),
            full_name=full_name,
            status=UserStatus.ACTIVE,
            is_platform_admin=is_platform_admin,
            email_verified_at=now,
        )
        await users.add(user)
        return user
    user.password_hash = hash_password(password)
    user.full_name = full_name
    user.status = UserStatus.ACTIVE
    user.is_platform_admin = is_platform_admin
    user.email_verified_at = now
    await users.update(user)
    return user


async def main() -> None:
    settings = get_settings()
    database = Database(settings.app_database_url or settings.database_url)
    context = RequestContext(is_platform_admin=True, actor_label="seed-dev")
    try:
        for slug, name, domain in TENANTS:
            async with database.session(context) as session:
                provision = ProvisionTenant(
                    tenants=TenantRepository(session),
                    domains=TenantDomainRepository(session),
                    dependencies=DependencyRepository(session),
                    catalog=SystemRoleSeeder(session),
                    audit=AuditService(session),
                    outbox=OutboxRepository(session),
                    clock=SystemClock(),
                )
                tenant = await provision.execute(
                    ProvisionTenantCommand(
                        slug=slug,
                        name=name,
                        primary_domain=domain,
                        root_domain=settings.public_root_domain,
                        actor_label="seed-dev",
                    )
                )
                print(f"tenant {tenant.slug}: {tenant.id} ({domain})")

        async with database.session(context) as session:
            users = UserRepository(session)
            if settings.platform_admin_password:
                await _ensure_user(
                    users,
                    email=settings.platform_admin_email.lower(),
                    password=settings.platform_admin_password.get_secret_value(),
                    full_name="Platform Admin",
                    is_platform_admin=True,
                )
                print(f"platform admin: {settings.platform_admin_email.lower()}")

        if settings.acme_admin_password:
            async with database.session(context) as session:
                tenants = TenantRepository(session)
                acme = await tenants.get_by_slug("acme")
                if acme is not None:
                    users = UserRepository(session)
                    admin = await _ensure_user(
                        users,
                        email="admin@acme.example.org",
                        password=settings.acme_admin_password.get_secret_value(),
                        full_name="Admin ACME",
                        is_platform_admin=False,
                    )
                    memberships = MembershipRepository(session)
                    membership = await memberships.get_for_user(acme.id, admin.id)
                    if membership is None:
                        membership = Membership(
                            id=uuid7(),
                            tenant_id=acme.id,
                            user_id=admin.id,
                            dependency_id=None,
                            status=MembershipStatus.ACTIVE,
                            is_org_admin=True,
                        )
                        await memberships.add(membership)
                    else:
                        membership.status = MembershipStatus.ACTIVE
                        membership.is_org_admin = True
                        await memberships.update(membership)
                    print("acme org admin: admin@acme.example.org")
    finally:
        await database.dispose()


if __name__ == "__main__":
    asyncio.run(main())
