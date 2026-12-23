from __future__ import annotations

from httpx import AsyncClient

from nexo.identity.application.links import tenant_base_url, tenant_link
from nexo.identity.infrastructure.email import EmailService
from tests.organization.helpers import create_member, tenant_headers
from tests.organization.test_rbac_api import admin_token


def test_tenant_base_url_uses_primary_domain_or_subdomain() -> None:
    assert (
        tenant_base_url(
            frontend_url="https://example.com",
            public_root_domain="example.com",
            tenant_slug="acme",
            tenant_domain="acme.example.com",
        )
        == "https://acme.example.com"
    )
    assert (
        tenant_base_url(
            frontend_url="https://example.com",
            public_root_domain="example.com",
            tenant_slug="acme",
            tenant_domain="datos.municipio.gob",
        )
        == "https://datos.municipio.gob"
    )
    assert (
        tenant_base_url(
            frontend_url="https://example.com",
            public_root_domain="example.com",
            tenant_slug="acme",
            tenant_domain=None,
        )
        == "https://acme.example.com"
    )
    assert (
        tenant_base_url(
            frontend_url="http://localhost:5173",
            public_root_domain="localhost",
            tenant_slug="acme",
            tenant_domain=None,
        )
        == "http://acme.localhost:5173"
    )
    assert (
        tenant_link(
            frontend_url="https://example.com/app/",
            public_root_domain="example.com",
            tenant_slug="acme",
            path="invitaciones/token-123",
        )
        == "https://acme.example.com/app/invitaciones/token-123"
    )


async def test_invitation_email_url_includes_tenant_domain(
    api: AsyncClient, owner_db, settings, tenant, monkeypatch
) -> None:
    sent: list[dict[str, object]] = []

    async def fake_send(
        self, *, to: str, tenant_name: str, url: str, expires_hours: int
    ) -> None:
        sent.append(
            {
                "to": to,
                "tenant_name": tenant_name,
                "url": url,
                "expires_hours": expires_hours,
            }
        )

    monkeypatch.setattr(EmailService, "send_invitation", fake_send)
    token, _membership = await admin_token(owner_db, settings, tenant)
    headers = {**tenant_headers(token), "X-CSRF-Token": "csrf-token"}
    api.cookies.set("nexo_csrf", "csrf-token")
    response = await api.post(
        "/api/v1/auth/invitations",
        headers=headers,
        json={"email": "invitado-url@acme.example.org"},
    )
    assert response.status_code == 200, response.text
    dev_token = response.json()["dev_token"]
    assert len(sent) == 1
    assert sent[0]["to"] == "invitado-url@acme.example.org"
    assert sent[0]["url"] == f"http://acme.localhost:5173/invitaciones/{dev_token}"

    # El enlace debe poder aceptarse resolviendo el tenant por su host.
    accepted = await api.post(
        "/api/v1/auth/invitations/accept",
        headers={"host": "acme.localhost"},
        json={
            "token": dev_token,
            "full_name": "Invitado URL",
            "password": "InvitadoPass123!",
        },
    )
    assert accepted.status_code == 200, accepted.text

    # Abrir el mismo token desde el host raíz (sin tenant) sigue siendo inválido.
    wrong_host = await api.post(
        "/api/v1/auth/invitations/accept",
        headers={"host": "localhost"},
        json={
            "token": "otro-token",
            "full_name": "Invitado URL",
            "password": "InvitadoPass123!",
        },
    )
    assert wrong_host.status_code in {400, 404}


async def test_password_reset_email_url_includes_tenant_domain(
    api: AsyncClient, owner_db, tenant, monkeypatch
) -> None:
    await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="reset-url@acme.example.org",
        role_key="viewer",
    )
    sent: list[str] = []

    async def fake_send(
        self, *, to: str, url: str, expires_minutes: int
    ) -> None:
        sent.append(url)

    monkeypatch.setattr(EmailService, "send_password_reset", fake_send)
    response = await api.post(
        "/api/v1/auth/password/forgot",
        headers={"host": "acme.localhost"},
        json={"email": "reset-url@acme.example.org"},
    )
    assert response.status_code == 200, response.text
    dev_token = response.json()["dev_token"]
    assert sent == [f"http://acme.localhost:5173/recuperar/{dev_token}"]
