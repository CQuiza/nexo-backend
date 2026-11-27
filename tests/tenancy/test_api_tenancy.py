from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pyotp
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from nexo.audit.infrastructure.models import AuditEventModel
from nexo.bootstrap.app import create_app
from nexo.identity.domain.models import User, UserStatus
from nexo.identity.domain.security import hash_password
from nexo.identity.infrastructure.repositories import UserRepository
from nexo.shared.application.context import RequestContext
from nexo.shared.domain.ids import uuid7
from nexo.shared.infrastructure.db import Database
from nexo.shared.infrastructure.health import CheckResult
from nexo.tenancy.infrastructure.models import ImpersonationSessionModel
from tests.helpers import make_settings
from tests.organization.helpers import create_admin
from tests.tenancy.env import get_test_env


class FakeHealth:
    async def check(self) -> tuple[bool, list[CheckResult]]:
        return True, [CheckResult(name="fake", ok=True, detail="ok")]


def api_settings():
    owner = get_test_env("TEST_DATABASE_URL")
    app_url = get_test_env("TEST_APP_DATABASE_URL")
    return make_settings(
        database_url=app_url,
        app_database_url=app_url,
        test_database_url=owner,
        test_app_database_url=app_url,
        platform_admin_password="PlatformPass123!",
        platform_admin_email="platform@nexo.example.org",
        default_tenant_slug=None,
        environment="test",
    )


@pytest.fixture
async def api() -> AsyncIterator[AsyncClient]:
    app = create_app(api_settings(), health_checker=FakeHealth())
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def test_tenant_resolution_by_host(api: AsyncClient, provisioner) -> None:
    await provisioner("alpha", domain="alpha.localhost")
    await provisioner("beta", domain="beta.localhost")

    response = await api.get("/api/v1/tenant", headers={"host": "alpha.localhost"})
    assert response.status_code == 200
    assert response.json()["slug"] == "alpha"

    response = await api.get("/api/v1/tenant", headers={"host": "beta.localhost"})
    assert response.status_code == 200
    assert response.json()["slug"] == "beta"

    response = await api.get("/api/v1/tenant", headers={"host": "unknown.localhost"})
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")

    response = await api.get("/api/v1/tenant")
    assert response.status_code == 404


async def platform_headers(
    api: AsyncClient, owner_db: Database, platform_context
) -> dict[str, str]:
    settings = api_settings()
    email = settings.platform_admin_email
    async with owner_db.session(platform_context) as session:
        users = UserRepository(session)
        user = await users.get_by_email(email)
        if user is None:
            user = User(
                id=uuid7(),
                email=email,
                password_hash=hash_password("PlatformPass123!"),
                full_name="Platform Admin",
                status=UserStatus.ACTIVE,
                is_platform_admin=True,
            )
            await users.add(user)
        else:
            user.password_hash = hash_password("PlatformPass123!")
            user.is_platform_admin = True
            user.status = UserStatus.ACTIVE
            user.totp_enabled = False
            user.totp_secret_encrypted = None
            user.totp_recovery_hashes = []
            user.totp_last_used_step = None
            await users.update(user)
    login = await api.post(
        "/api/v1/platform/auth/login",
        json={"email": email, "password": "PlatformPass123!"},
    )
    assert login.status_code == 202
    setup_token = login.json()["setup_token"]
    setup = await api.post(
        "/api/v1/platform/auth/totp/setup", json={"setup_token": setup_token}
    )
    code = pyotp.TOTP(setup.json()["secret"]).now()
    verify = await api.post(
        "/api/v1/platform/auth/totp/verify",
        json={"setup_token": setup_token, "code": code},
    )
    assert verify.status_code == 200
    return {"Authorization": f"Bearer {verify.json()['login']['access_token']}"}


async def test_static_platform_token_has_no_access(api: AsyncClient) -> None:
    response = await api.get(
        "/api/v1/platform/tenants",
        headers={"X-Platform-Admin-Token": "test-platform-token"},
    )
    assert response.status_code == 401


async def test_platform_tenant_lifecycle(
    api: AsyncClient,
    provisioner,
    owner_db: Database,
    platform_context: RequestContext,
) -> None:
    await provisioner("alpha", domain="alpha.localhost")

    assert (await api.get("/api/v1/platform/tenants")).status_code == 401
    assert (
        await api.get(
            "/api/v1/platform/tenants",
            headers={"X-Platform-Admin-Token": "wrong"},
        )
    ).status_code == 401

    headers = await platform_headers(api, owner_db, platform_context)
    response = await api.get("/api/v1/platform/tenants", headers=headers)
    assert response.status_code == 200
    assert response.json()["total"] == 1

    response = await api.post(
        "/api/v1/platform/tenants",
        headers=headers,
        json={
            "slug": "gamma",
            "name": "Gamma Gobierno",
            "primary_domain": "gamma.localhost",
            "limits": {"max_datasets": 10},
        },
    )
    assert response.status_code == 201
    gamma = response.json()
    assert gamma["slug"] == "gamma"
    assert gamma["limits"]["max_datasets"] == 10

    response = await api.get("/api/v1/tenant", headers={"host": "gamma.localhost"})
    assert response.status_code == 200
    assert response.json()["slug"] == "gamma"

    response = await api.post(
        f"/api/v1/platform/tenants/{gamma['id']}/suspend",
        headers=headers,
        json={"reason": "prueba"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "suspended"

    response = await api.get("/api/v1/tenant", headers={"host": "gamma.localhost"})
    assert response.status_code == 403

    response = await api.post(f"/api/v1/platform/tenants/{gamma['id']}/activate", headers=headers)
    assert response.status_code == 200
    assert response.json()["status"] == "active"

    response = await api.post(
        f"/api/v1/platform/tenants/{gamma['id']}/impersonate",
        headers=headers,
        json={"reason": "soporte al tenant"},
    )
    assert response.status_code == 200
    token = response.json()["token"]

    response = await api.get(
        "/api/v1/tenant",
        headers={"host": "unknown.localhost", "X-Impersonation-Token": token},
    )
    assert response.status_code == 200
    assert response.json()["slug"] == "gamma"
    assert response.json()["impersonated_by"] == "platform@nexo.example.org"

    async with owner_db.session(platform_context) as session:
        actions = (
            (
                await session.execute(
                    select(AuditEventModel.action).where(
                        AuditEventModel.action.in_(
                            [
                                "tenant.created",
                                "tenant.suspended",
                                "tenant.activated",
                                "tenant.impersonation_started",
                            ]
                        )
                    )
                )
            )
            .scalars()
            .all()
        )
        assert "tenant.impersonation_started" in actions
        assert "tenant.suspended" in actions

    async with owner_db.session(platform_context) as session:
        await session.execute(
            update(ImpersonationSessionModel).values(
                expires_at=datetime.now(UTC) - timedelta(minutes=1)
            )
        )
    response = await api.get(
        "/api/v1/tenant",
        headers={"host": "unknown.localhost", "X-Impersonation-Token": token},
    )
    assert response.status_code == 403


async def test_platform_updates_limits_and_usage(
    api: AsyncClient, provisioner, owner_db: Database, platform_context
) -> None:
    tenant = await provisioner("alpha", domain="alpha.localhost")
    headers = await platform_headers(api, owner_db, platform_context)
    listing = await api.get("/api/v1/platform/tenants", headers=headers)
    tenant_id = listing.json()["items"][0]["id"]

    response = await api.patch(
        f"/api/v1/platform/tenants/{tenant_id}/limits",
        headers=headers,
        json={"max_datasets": 7, "max_upload_bytes": 1024},
    )
    assert response.status_code == 200
    assert response.json()["limits"]["max_datasets"] == 7

    token, _user, _membership = await create_admin(
        owner_db, api_settings(), tenant, email="admin-alpha@example.org"
    )
    response = await api.get(
        "/api/v1/tenant/usage",
        headers={"host": "alpha.localhost", "Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json()["limits"]["max_datasets"] == 7
    assert response.json()["usage"]["datasets"] == 0
