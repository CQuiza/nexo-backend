from __future__ import annotations

from httpx import AsyncClient

from tests.organization.helpers import create_admin, tenant_headers


async def test_tenant_settings_branding_usage_and_audit(
    api: AsyncClient, owner_db, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    headers = tenant_headers(token)

    current = await api.get("/api/v1/tenant/settings", headers=headers)
    assert current.status_code == 200, current.text
    assert current.json()["slug"] == "acme"

    updated = await api.patch(
        "/api/v1/tenant/settings",
        headers=headers,
        json={
            "name": "ACME Datos",
            "timezone": "America/Bogota",
            "default_license": "CC-BY-4.0",
            "legal": {
                "privacy": "Aviso de privacidad de ACME.",
                "terms": "Términos de uso.",
                "contact": "datos@acme.example.org",
            },
            "branding": {
                "name": "ACME Abierto",
                "logo_url": "https://acme.example.org/logo.png",
                "favicon_url": "https://acme.example.org/favicon.ico",
                "primary_color": "#123456",
                "accent_color": "#1f8a70",
            },
        },
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["name"] == "ACME Datos"
    assert body["branding"]["name"] == "ACME Abierto"
    assert body["settings"]["default_license"] == "CC-BY-4.0"

    context = await api.get("/api/v1/tenant", headers=headers)
    assert context.json()["branding"]["primary_color"] == "#123456"

    usage = await api.get("/api/v1/tenant/usage", headers=headers)
    assert usage.status_code == 200
    assert usage.json()["usage"]["users"] >= 1

    audit = await api.get(
        "/api/v1/audit/events",
        headers=headers,
        params={"action": "tenant.settings_updated"},
    )
    assert audit.status_code == 200, audit.text
    assert audit.json()["total"] >= 1
    assert audit.json()["items"][0]["after"]["branding"]["name"] == "ACME Abierto"

    exported = await api.get("/api/v1/audit/events/export", headers=headers)
    assert exported.status_code == 200
    assert b"tenant.settings_updated" in exported.content

    members = await api.get("/api/v1/organization/members", headers=headers)
    assert members.status_code == 200
    assert any(item["email"] == "admin@acme.example.org" for item in members.json())

    invalid = await api.patch(
        "/api/v1/tenant/settings",
        headers=headers,
        json={"branding": {"name": "X", "primary_color": "rojo"}},
    )
    assert invalid.status_code == 422
