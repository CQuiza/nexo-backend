from __future__ import annotations

from httpx import AsyncClient

from tests.organization.helpers import create_admin, tenant_headers
from tests.records.helpers import publish_dataset


async def test_cross_tenant_reads_and_exports_are_blocked(
    api: AsyncClient, owner_db, settings, tenant, provisioner
) -> None:
    token_a, _user_a, _membership_a = await create_admin(owner_db, settings, tenant)
    beta = await provisioner("beta-sec", domain="beta-sec.localhost")
    token_b, _user_b, _membership_b = await create_admin(
        owner_db, settings, beta, email="admin@beta-sec.example.org"
    )
    dataset_a = await publish_dataset(
        api,
        token_a,
        slug="security-acme",
        schema={
            "fields": [
                {
                    "name": "codigo",
                    "label": "Código",
                    "type": "string",
                    "required": True,
                    "is_public": True,
                },
            ],
            "unique_key": ["codigo"],
            "upsert_mode": "upsert",
        },
    )
    dataset_b = await publish_dataset(
        api,
        token_b,
        slug="security-beta",
        schema={
            "fields": [
                {
                    "name": "codigo",
                    "label": "Código",
                    "type": "string",
                    "required": True,
                    "is_public": True,
                },
            ],
            "unique_key": ["codigo"],
            "upsert_mode": "upsert",
        },
        visibility="private",
        domain="beta-sec.localhost",
    )
    headers_a = tenant_headers(token_a)
    headers_b = tenant_headers(token_b, domain="beta-sec.localhost")

    for method, path in [
        ("GET", f"/api/v1/catalog/datasets/{dataset_b['id']}"),
        ("GET", f"/api/v1/catalog/datasets/{dataset_b['id']}/records"),
        ("GET", f"/api/v1/catalog/datasets/{dataset_b['id']}/records/export"),
        ("GET", f"/api/v1/gis/datasets/{dataset_b['id']}/style"),
    ]:
        response = await api.request(method, path, headers=headers_a)
        assert response.status_code in (403, 404), (path, response.status_code)

    # Un token de Beta no puede usarse contra el host de ACME.
    cross = await api.get(
        f"/api/v1/catalog/datasets/{dataset_a['id']}", headers=tenant_headers(token_b)
    )
    assert cross.status_code == 401

    dashboards = await api.post(
        "/api/v1/analytics/dashboards",
        headers=headers_b,
        json={"slug": "beta-security", "title": "Beta", "visibility": "private"},
    )
    assert dashboards.status_code == 201, dashboards.text
    dashboard_id = dashboards.json()["id"]
    assert (
        await api.get(f"/api/v1/analytics/dashboards/{dashboard_id}", headers=headers_a)
    ).status_code == 404

    # La exportación pública de un dataset privado no existe para nadie sin contexto.
    public_export = await api.get(
        f"/api/v1/public/datasets/{dataset_b['id']}/export?format=csv",
        headers={"host": "beta-sec.localhost"},
    )
    assert public_export.status_code == 404
