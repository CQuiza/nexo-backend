from __future__ import annotations

import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pyotp
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from nexo.audit.infrastructure.models import AuditEventModel
from nexo.bootstrap.app import create_app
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
from nexo.shared.domain.ids import uuid7
from nexo.shared.infrastructure.db import Database
from nexo.shared.infrastructure.health import CheckResult
from tests.helpers import make_settings
from tests.tenancy.env import get_test_env

ADMIN_EMAIL = "admin@acme.example.org"
ADMIN_PASSWORD = "AdminPass123!"
PLATFORM_EMAIL = "platform@nexo.example.org"
PLATFORM_PASSWORD = "PlatformPass123!"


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
        platform_admin_email=PLATFORM_EMAIL,
        platform_admin_password=PLATFORM_PASSWORD,
        acme_admin_password=ADMIN_PASSWORD,
        default_tenant_slug=None,
        environment="test",
        return_dev_tokens=True,
        cookie_secure=False,
        log_format="text",
    )


@pytest.fixture
def app():
    return create_app(api_settings(), health_checker=FakeHealth())


@pytest.fixture
async def api(app) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
async def seeded(provisioner, owner_db: Database, platform_context: RequestContext):
    tenant = await provisioner("acme", domain="acme.localhost", name="ACME Gobierno")
    now = datetime.now(UTC)
    async with owner_db.session(platform_context) as session:
        users = UserRepository(session)
        memberships = MembershipRepository(session)
        admin = await users.get_by_email(ADMIN_EMAIL)
        if admin is None:
            admin = User(
                id=uuid7(),
                email=ADMIN_EMAIL,
                password_hash=hash_password(ADMIN_PASSWORD),
                full_name="Admin ACME",
                status=UserStatus.ACTIVE,
                is_platform_admin=False,
                email_verified_at=now,
            )
            await users.add(admin)
        membership = await memberships.get_for_user(tenant.id, admin.id)
        if membership is None:
            membership = Membership(
                id=uuid7(),
                tenant_id=tenant.id,
                user_id=admin.id,
                dependency_id=None,
                status=MembershipStatus.ACTIVE,
                is_org_admin=True,
            )
            await memberships.add(membership)
        platform = await users.get_by_email(PLATFORM_EMAIL)
        if platform is None:
            platform = User(
                id=uuid7(),
                email=PLATFORM_EMAIL,
                password_hash=hash_password(PLATFORM_PASSWORD),
                full_name="Platform Admin",
                status=UserStatus.ACTIVE,
                is_platform_admin=True,
                email_verified_at=now,
            )
            await users.add(platform)
    return tenant, admin, platform


def tenant_headers(token: str | None = None) -> dict[str, str]:
    headers = {"host": "acme.localhost"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


async def setup_admin_totp(api: AsyncClient) -> tuple[dict, str]:
    login = await api.post(
        "/api/v1/auth/login",
        headers={"host": "acme.localhost"},
        json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
    )
    assert login.status_code == 202
    setup_token = login.json()["setup_token"]
    setup = await api.post(
        "/api/v1/auth/totp/setup",
        headers={"host": "acme.localhost"},
        json={"setup_token": setup_token},
    )
    assert setup.status_code == 200
    secret = setup.json()["secret"]
    code = pyotp.TOTP(secret).now()
    verify = await api.post(
        "/api/v1/auth/totp/verify",
        headers={"host": "acme.localhost"},
        json={"setup_token": setup_token, "code": code},
    )
    assert verify.status_code == 200
    return verify.json(), secret


async def test_admin_login_requires_totp_setup_and_me(api: AsyncClient, seeded) -> None:
    data, _secret = await setup_admin_totp(api)
    assert len(data["recovery_codes"]) == 8
    access = data["login"]["access_token"]
    response = await api.get("/api/v1/auth/me", headers=tenant_headers(access))
    assert response.status_code == 200
    body = response.json()
    assert body["user"]["email"] == ADMIN_EMAIL
    assert body["membership"]["is_org_admin"] is True
    assert "org_admin" in body["roles"]


async def test_login_with_totp_challenge(api: AsyncClient, seeded) -> None:
    _data, secret = await setup_admin_totp(api)
    response = await api.post(
        "/api/v1/auth/login",
        headers={"host": "acme.localhost"},
        json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
    )
    assert response.status_code == 202
    mfa_token = response.json()["mfa_token"]
    response = await api.post(
        "/api/v1/auth/login/mfa",
        headers={"host": "acme.localhost"},
        json={"mfa_token": mfa_token, "code": pyotp.TOTP(secret).at(time.time() + 30)},
    )
    assert response.status_code == 200
    assert response.json()["access_token"]


async def test_totp_replay_is_rejected(api: AsyncClient, seeded) -> None:
    _data, secret = await setup_admin_totp(api)
    first = await api.post(
        "/api/v1/auth/login",
        headers={"host": "acme.localhost"},
        json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
    )
    second = await api.post(
        "/api/v1/auth/login",
        headers={"host": "acme.localhost"},
        json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
    )
    code = pyotp.TOTP(secret).at(time.time() + 30)
    first_mfa = await api.post(
        "/api/v1/auth/login/mfa",
        headers={"host": "acme.localhost"},
        json={"mfa_token": first.json()["mfa_token"], "code": code},
    )
    assert first_mfa.status_code == 200
    replay = await api.post(
        "/api/v1/auth/login/mfa",
        headers={"host": "acme.localhost"},
        json={"mfa_token": second.json()["mfa_token"], "code": code},
    )
    assert replay.status_code == 401


async def test_mfa_rate_limit_blocks_bruteforce(api: AsyncClient, seeded) -> None:
    _data, _secret = await setup_admin_totp(api)
    login = await api.post(
        "/api/v1/auth/login",
        headers={"host": "acme.localhost"},
        json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
    )
    mfa_token = login.json()["mfa_token"]
    for _ in range(5):
        response = await api.post(
            "/api/v1/auth/login/mfa",
            headers={"host": "acme.localhost"},
            json={"mfa_token": mfa_token, "code": "111111"},
        )
        assert response.status_code == 401
    blocked = await api.post(
        "/api/v1/auth/login/mfa",
        headers={"host": "acme.localhost"},
        json={"mfa_token": mfa_token, "code": "111111"},
    )
    assert blocked.status_code == 429


async def test_recovery_codes_are_strong_and_single_use(api: AsyncClient, seeded) -> None:
    data, _secret = await setup_admin_totp(api)
    codes = data["recovery_codes"]
    assert len(codes) == 8
    assert all(len(code) >= 16 for code in codes)
    login = await api.post(
        "/api/v1/auth/login",
        headers={"host": "acme.localhost"},
        json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
    )
    old_access = data["login"]["access_token"]
    used = await api.post(
        "/api/v1/auth/login/mfa",
        headers={"host": "acme.localhost"},
        json={"mfa_token": login.json()["mfa_token"], "code": codes[0]},
    )
    assert used.status_code == 202
    assert used.json()["totp_setup_required"] is True
    # El uso de un código de recuperación revoca las sesiones y exige re-enrolamiento.
    revoked = await api.get("/api/v1/auth/me", headers=tenant_headers(old_access))
    assert revoked.status_code == 401
    setup_token = used.json()["setup_token"]
    setup = await api.post(
        "/api/v1/auth/totp/setup",
        headers={"host": "acme.localhost"},
        json={"setup_token": setup_token},
    )
    assert setup.status_code == 200
    secret = setup.json()["secret"]
    code = pyotp.TOTP(secret).at(time.time() + 30)
    verify = await api.post(
        "/api/v1/auth/totp/verify",
        headers={"host": "acme.localhost"},
        json={"setup_token": setup_token, "code": code},
    )
    assert verify.status_code == 200
    assert len(verify.json()["recovery_codes"]) == 8


async def test_admin_can_reset_totp_with_password_and_step_up(api: AsyncClient, seeded) -> None:
    data, _secret = await setup_admin_totp(api)
    access = data["login"]["access_token"]
    csrf = api.cookies.get("nexo_csrf") or ""
    wrong = await api.post(
        "/api/v1/auth/totp/reset",
        headers={**tenant_headers(access), "X-CSRF-Token": csrf},
        json={"password": "incorrecta", "reason": "prueba de reset fallido"},
    )
    assert wrong.status_code == 401
    reset = await api.post(
        "/api/v1/auth/totp/reset",
        headers={**tenant_headers(access), "X-CSRF-Token": csrf},
        json={"password": ADMIN_PASSWORD, "reason": "prueba de reset de tenant"},
    )
    assert reset.status_code == 200
    revoked = await api.get("/api/v1/auth/me", headers=tenant_headers(access))
    assert revoked.status_code == 401
    login = await api.post(
        "/api/v1/auth/login",
        headers={"host": "acme.localhost"},
        json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
    )
    assert login.status_code == 202
    assert login.json()["totp_setup_required"] is True


async def test_totp_reset_failure_is_audited_and_rate_limited(
    api: AsyncClient, seeded, owner_db: Database, platform_context: RequestContext
) -> None:
    data, _secret = await setup_admin_totp(api)
    access = data["login"]["access_token"]
    csrf = api.cookies.get("nexo_csrf") or ""
    for _ in range(5):
        response = await api.post(
            "/api/v1/auth/totp/reset",
            headers={**tenant_headers(access), "X-CSRF-Token": csrf},
            json={"password": "incorrecta", "reason": "prueba de reset fallido"},
        )
        assert response.status_code == 401
    blocked = await api.post(
        "/api/v1/auth/totp/reset",
        headers={**tenant_headers(access), "X-CSRF-Token": csrf},
        json={"password": "incorrecta", "reason": "prueba de reset fallido"},
    )
    assert blocked.status_code == 429
    async with owner_db.session(platform_context) as session:
        events = (
            await session.scalars(
                select(AuditEventModel).where(
                    AuditEventModel.action == "auth.totp_reset_denied"
                )
            )
        ).all()
    codes = {str((event.after or {}).get("code")) for event in events}
    assert "invalid_password" in codes
    assert "rate_limited" in codes


async def test_refresh_rotation_and_reuse_detection(api: AsyncClient, app, seeded) -> None:
    await setup_admin_totp(api)
    old_refresh = api.cookies.get("nexo_refresh")
    csrf = api.cookies.get("nexo_csrf")
    assert old_refresh and csrf

    response = await api.post(
        "/api/v1/auth/refresh",
        headers={"host": "acme.localhost", "X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    new_refresh = api.cookies.get("nexo_refresh")
    new_access = response.json()["access_token"]
    assert new_refresh and new_refresh != old_refresh

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"nexo_refresh": old_refresh, "nexo_csrf": csrf},
    ) as reuse:
        reused = await reuse.post(
            "/api/v1/auth/refresh",
            headers={"host": "acme.localhost", "X-CSRF-Token": csrf},
        )
        assert reused.status_code == 401

    revoked = await api.get("/api/v1/auth/me", headers=tenant_headers(new_access))
    assert revoked.status_code == 401


async def test_csrf_is_required(api: AsyncClient, seeded) -> None:
    data, _secret = await setup_admin_totp(api)
    access = data["login"]["access_token"]
    response = await api.post("/api/v1/auth/refresh", headers={"host": "acme.localhost"})
    assert response.status_code == 403
    response = await api.post(
        "/api/v1/auth/invitations",
        headers=tenant_headers(access),
        json={"email": "viewer@acme.example.org"},
    )
    assert response.status_code == 403


async def test_invitation_accept_and_viewer_login(api: AsyncClient, seeded) -> None:
    data, _secret = await setup_admin_totp(api)
    access = data["login"]["access_token"]
    csrf = api.cookies.get("nexo_csrf")
    response = await api.post(
        "/api/v1/auth/invitations",
        headers={**tenant_headers(access), "X-CSRF-Token": csrf or ""},
        json={"email": "viewer@acme.example.org", "is_org_admin": False},
    )
    assert response.status_code == 200
    dev_token = response.json()["dev_token"]
    assert dev_token

    accept = await api.post(
        "/api/v1/auth/invitations/accept",
        headers={"host": "acme.localhost"},
        json={
            "token": dev_token,
            "full_name": "Viewer ACME",
            "password": "ViewerPass123!",
        },
    )
    assert accept.status_code == 200

    login = await api.post(
        "/api/v1/auth/login",
        headers={"host": "acme.localhost"},
        json={"email": "viewer@acme.example.org", "password": "ViewerPass123!"},
    )
    assert login.status_code == 200
    viewer_access = login.json()["access_token"]
    me = await api.get("/api/v1/auth/me", headers=tenant_headers(viewer_access))
    assert me.status_code == 200
    assert me.json()["membership"]["is_org_admin"] is False


async def test_password_reset(api: AsyncClient, seeded) -> None:
    forgot = await api.post(
        "/api/v1/auth/password/forgot",
        headers={"host": "acme.localhost"},
        json={"email": ADMIN_EMAIL},
    )
    assert forgot.status_code == 200
    dev_token = forgot.json()["dev_token"]
    assert dev_token
    reset = await api.post(
        "/api/v1/auth/password/reset",
        headers={"host": "acme.localhost"},
        json={"token": dev_token, "password": "NewAdminPass123!"},
    )
    assert reset.status_code == 200
    login = await api.post(
        "/api/v1/auth/login",
        headers={"host": "acme.localhost"},
        json={"email": ADMIN_EMAIL, "password": "NewAdminPass123!"},
    )
    assert login.status_code == 202


async def test_api_keys(api: AsyncClient, seeded) -> None:
    data, _secret = await setup_admin_totp(api)
    access = data["login"]["access_token"]
    csrf = api.cookies.get("nexo_csrf")
    response = await api.post(
        "/api/v1/auth/api-keys",
        headers={**tenant_headers(access), "X-CSRF-Token": csrf or ""},
        json={"name": "Integración", "scopes": ["records:read"]},
    )
    assert response.status_code == 200
    key = response.json()
    assert key["token"].startswith("nexo_")
    listing = await api.get("/api/v1/auth/api-keys", headers=tenant_headers(access))
    assert listing.status_code == 200
    assert listing.json()["items"][0]["prefix"] == key["prefix"]
    revoked = await api.delete(
        f"/api/v1/auth/api-keys/{key['id']}",
        headers={**tenant_headers(access), "X-CSRF-Token": csrf or ""},
    )
    assert revoked.status_code == 200


async def test_platform_login_and_me(api: AsyncClient, seeded) -> None:
    login = await api.post(
        "/api/v1/platform/auth/login",
        json={"email": PLATFORM_EMAIL, "password": PLATFORM_PASSWORD},
    )
    assert login.status_code == 202
    setup_token = login.json()["setup_token"]
    setup = await api.post("/api/v1/platform/auth/totp/setup", json={"setup_token": setup_token})
    assert setup.status_code == 200
    code = pyotp.TOTP(setup.json()["secret"]).now()
    verify = await api.post(
        "/api/v1/platform/auth/totp/verify",
        json={"setup_token": setup_token, "code": code},
    )
    assert verify.status_code == 200
    access = verify.json()["login"]["access_token"]
    me = await api.get("/api/v1/platform/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert me.status_code == 200
    assert me.json()["is_platform_admin"] is True

    tenants = await api.get(
        "/api/v1/platform/tenants", headers={"Authorization": f"Bearer {access}"}
    )
    assert tenants.status_code == 200


async def test_wrong_password_is_rejected(api: AsyncClient, seeded) -> None:
    response = await api.post(
        "/api/v1/auth/login",
        headers={"host": "acme.localhost"},
        json={"email": ADMIN_EMAIL, "password": "incorrecta"},
    )
    assert response.status_code == 401


async def test_tenant_token_cannot_cross_tenant(api: AsyncClient, provisioner, seeded) -> None:
    data, _secret = await setup_admin_totp(api)
    access = data["login"]["access_token"]
    await provisioner("beta", domain="beta.localhost")
    response = await api.get(
        "/api/v1/auth/me", headers={"host": "beta.localhost", "Authorization": f"Bearer {access}"}
    )
    assert response.status_code == 401
