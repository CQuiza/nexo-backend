from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select

from nexo.bootstrap.settings import Settings
from nexo.identity.domain import security
from nexo.identity.domain.models import Membership, MembershipStatus, Principal, User, UserStatus
from nexo.identity.domain.security import hash_password
from nexo.identity.infrastructure.repositories import (
    MembershipRepository,
    SessionRepository,
    UserRepository,
)
from nexo.identity.infrastructure.services import security_config
from nexo.shared.application.context import RequestContext
from nexo.shared.domain.ids import uuid7
from nexo.shared.infrastructure.db import Database
from nexo.tenancy.infrastructure.models import RoleModel
from tests.helpers import make_settings
from tests.tenancy.env import get_test_env

PASSWORD = "MemberPass123!"


def organization_settings() -> Settings:
    owner = get_test_env("TEST_DATABASE_URL")
    app_url = get_test_env("TEST_APP_DATABASE_URL")
    return make_settings(
        database_url=app_url,
        app_database_url=app_url,
        test_database_url=owner,
        test_app_database_url=app_url,
        platform_admin_email="platform@nexo.example.org",
        platform_admin_password="PlatformPass123!",
        acme_admin_password=PASSWORD,
        default_tenant_slug=None,
        environment="test",
        return_dev_tokens=True,
        cookie_secure=False,
        storage_backend="memory",
        ingestion_sync_processing=True,
        connector_sync_runs=True,
        analytics_sync_exports=True,
        debug=False,
        log_format="text",
    )


async def create_member(
    owner_db: Database,
    *,
    tenant_id: UUID,
    email: str,
    role_key: str | None,
    dependency_id: UUID | None = None,
    is_org_admin: bool = False,
    full_name: str = "Miembro",
) -> tuple[User, Membership]:
    now = datetime.now(UTC)
    async with owner_db.session(
        RequestContext(is_platform_admin=True, actor_label="pytest")
    ) as session:
        users = UserRepository(session)
        memberships = MembershipRepository(session)
        user = await users.get_by_email(email)
        if user is None:
            user = User(
                id=uuid7(),
                email=email,
                password_hash=hash_password(PASSWORD),
                full_name=full_name,
                status=UserStatus.ACTIVE,
                is_platform_admin=False,
                email_verified_at=now,
            )
            await users.add(user)
        membership = await memberships.get_for_user(tenant_id, user.id)
        if membership is None:
            membership = Membership(
                id=uuid7(),
                tenant_id=tenant_id,
                user_id=user.id,
                dependency_id=dependency_id,
                status=MembershipStatus.ACTIVE,
                is_org_admin=is_org_admin,
            )
            await memberships.add(membership)
        if dependency_id is not None:
            await memberships.link_dependency(
                tenant_id=tenant_id,
                membership_id=membership.id,
                dependency_id=dependency_id,
            )
        if role_key is not None:
            role_id = (
                await session.execute(
                    select(RoleModel.id).where(
                        RoleModel.tenant_id == tenant_id, RoleModel.key == role_key
                    )
                )
            ).scalar_one()
            await memberships.add_role(
                tenant_id, membership.id, role_id, dependency_id=dependency_id
            )
    return user, membership


async def mint_token(
    owner_db: Database,
    settings: Settings,
    *,
    tenant_id: UUID,
    user: User,
    membership: Membership,
    amr: list[str] | None = None,
) -> str:
    config = security_config(settings)
    async with owner_db.session(
        RequestContext(is_platform_admin=True, actor_label="pytest")
    ) as session:
        sessions = SessionRepository(session)
        instance = await sessions.create(
            user_id=user.id,
            tenant_id=tenant_id,
            membership_id=membership.id,
            ip="127.0.0.1",
            user_agent="pytest",
            amr=amr or ["pwd"],
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
    return security.issue_access_token(
        config,
        user_id=user.id,
        email=user.email,
        tenant_id=tenant_id,
        membership_id=membership.id,
        is_org_admin=membership.is_org_admin,
        is_platform_admin=False,
        session_id=instance.id,
        amr=amr or ["pwd"],
    )


def build_principal(*, tenant_id: UUID, user: User, membership: Membership) -> Principal:
    return Principal(
        user=user,
        tenant_id=tenant_id,
        membership=membership,
        is_platform_admin=False,
        session_id=None,
        amr=["pwd"],
        roles=[],
    )


def tenant_headers(token: str, domain: str = "acme.localhost") -> dict[str, str]:
    return {"host": domain, "Authorization": f"Bearer {token}"}


async def create_admin(
    owner_db: Database,
    settings: Settings,
    tenant,
    *,
    email: str = "admin@acme.example.org",
) -> tuple[str, User, Membership]:
    user, membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email=email,
        role_key="org_admin",
        is_org_admin=True,
        full_name="Admin ACME",
    )
    token = await mint_token(
        owner_db, settings, tenant_id=tenant.id, user=user, membership=membership
    )
    return token, user, membership
