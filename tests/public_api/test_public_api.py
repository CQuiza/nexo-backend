from __future__ import annotations

from typing import Any

from httpx import AsyncClient

from nexo.identity.infrastructure.services import IdentityServices
from nexo.shared.application.context import RequestContext
from tests.organization.helpers import create_admin, tenant_headers
from tests.records.helpers import publish_dataset

SCHEMA: dict[str, Any] = {
    "fields": [
        {
            "name": "codigo",
            "label": "Código",
            "type": "string",
            "required": True,
            "is_public": True,
            "searchable": True,
        },
        {
            "name": "nombre",
            "label": "Nombre",
            "type": "text",
            "is_public": True,
            "searchable": True,
        },
        {"name": "habitantes", "label": "Habitantes", "type": "integer", "is_public": True},
        {"name": "documento", "label": "Documento", "type": "string", "is_public": False},
        {
            "name": "geom",
            "label": "Geometría",
            "type": "geo",
            "geo_role": "point",
            "is_public": True,
        },
    ],
    "unique_key": ["codigo"],
    "upsert_mode": "upsert",
}


async def seed(api: AsyncClient, token: str) -> dict[str, Any]:
    dataset = await publish_dataset(
        api, token, slug="api-publica", schema=SCHEMA, visibility="public"
    )
    for codigo, nombre, habitantes, coordinates in [
        ("API-1", "Norte", 100, [-74.1, 4.6]),
        ("API-2", "Sur", 200, [-74.2, 4.5]),
    ]:
        response = await api.post(
            f"/api/v1/catalog/datasets/{dataset['id']}/records",
            headers=tenant_headers(token),
            json={
                "attributes": {
                    "codigo": codigo,
                    "nombre": nombre,
                    "habitantes": habitantes,
                    "documento": f"DOC-{codigo}",
                },
                "geometry": {"type": "Point", "coordinates": coordinates},
            },
        )
        assert response.status_code == 201, response.text
    return dataset


async def make_key(
    owner_db,
    settings,
    tenant,
    user,
    *,
    scopes: list[str] | None = None,
    rate_limit: int = 60,
    daily_quota: int = 10_000,
    monthly_quota: int = 200_000,
) -> tuple[str, str]:
    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        created = (
            await IdentityServices.build(settings)
            .auth(session)
            .create_api_key(
                tenant_id=tenant.id,
                name="Consumidor de prueba",
                scopes=scopes or ["catalog:read", "records:read", "stats:read"],
                rate_limit_per_min=rate_limit,
                daily_quota=daily_quota,
                monthly_quota=monthly_quota,
                expires_at=None,
                created_by=user.id,
                request_id=None,
            )
        )
    return created.token, str(created.api_key.id)


def key_headers(key: str) -> dict[str, str]:
    return {"X-API-Key": key, "host": "acme.localhost"}


async def test_public_api_key_scope_records_etag_and_dcat(
    api: AsyncClient, owner_db, settings, tenant
) -> None:
    token, user, _membership = await create_admin(owner_db, settings, tenant)
    await seed(api, token)
    key, _key_id = await make_key(owner_db, settings, tenant, user)

    missing = await api.get("/api/v1/public-api/datasets", headers={"host": "acme.localhost"})
    assert missing.status_code == 401

    invalid = await api.get(
        "/api/v1/public-api/datasets",
        headers={"X-API-Key": "nexo_invalid", "host": "acme.localhost"},
    )
    assert invalid.status_code == 401

    datasets = await api.get("/api/v1/public-api/datasets", headers=key_headers(key))
    assert datasets.status_code == 200, datasets.text
    assert datasets.json()["total"] == 1
    assert datasets.json()["items"][0]["slug"] == "api-publica"
    assert datasets.headers["etag"]
    cached = await api.get(
        "/api/v1/public-api/datasets",
        headers={**key_headers(key), "If-None-Match": datasets.headers["etag"]},
    )
    assert cached.status_code == 304

    detail = await api.get("/api/v1/public-api/datasets/api-publica", headers=key_headers(key))
    assert detail.status_code == 200, detail.text
    assert detail.json()["record_count"] == 2
    assert all(field["name"] != "documento" for field in detail.json()["fields"])
    detail_cached = await api.get(
        "/api/v1/public-api/datasets/api-publica",
        headers={**key_headers(key), "If-None-Match": detail.headers["etag"]},
    )
    assert detail_cached.status_code == 304

    records = await api.get(
        "/api/v1/public-api/datasets/api-publica/records",
        headers=key_headers(key),
        params={"limit": 1, "filter": "habitantes:gte:100"},
    )
    assert records.status_code == 200, records.text
    body = records.json()
    assert len(body["items"]) == 1
    assert body["next_cursor"]
    assert "documento" not in body["items"][0]["attributes"]
    assert body["items"][0]["attributes"]["codigo"] in {"API-1", "API-2"}
    records_cached = await api.get(
        "/api/v1/public-api/datasets/api-publica/records",
        headers={**key_headers(key), "If-None-Match": records.headers["etag"]},
        params={"limit": 1, "filter": "habitantes:gte:100"},
    )
    assert records_cached.status_code == 304

    csv = await api.get(
        "/api/v1/public-api/datasets/api-publica/records",
        headers=key_headers(key),
        params={"format": "csv"},
    )
    assert csv.status_code == 200
    assert "Código".encode() in csv.content
    assert b"documento" not in csv.content

    geojson = await api.get(
        "/api/v1/public-api/datasets/api-publica/records",
        headers=key_headers(key),
        params={"format": "geojson"},
    )
    assert geojson.status_code == 200
    assert geojson.json()["features"][0]["geometry"]["type"] == "Point"
    assert "documento" not in geojson.json()["features"][0]["properties"]

    invalid_format = await api.get(
        "/api/v1/public-api/datasets/api-publica/records",
        headers=key_headers(key),
        params={"format": "xml"},
    )
    assert invalid_format.status_code == 422

    stats = await api.get("/api/v1/public-api/stats", headers=key_headers(key))
    assert stats.status_code == 200
    assert stats.json()["datasets"] == 1
    assert stats.json()["records"] == 2

    catalog = await api.get("/api/v1/public-api/catalog.jsonld", headers=key_headers(key))
    assert catalog.status_code == 200
    assert catalog.json()["@type"] == "dcat:Catalog"
    assert catalog.json()["dcat:dataset"][0]["dct:title"] == "Api-Publica"

    catalog_only, _ = await make_key(owner_db, settings, tenant, user, scopes=["catalog:read"])
    forbidden = await api.get(
        "/api/v1/public-api/datasets/api-publica/records", headers=key_headers(catalog_only)
    )
    assert forbidden.status_code == 403

    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        await (
            IdentityServices.build(settings)
            .auth(session)
            .revoke_api_key(tenant_id=tenant.id, api_key_id=__import__("uuid").UUID(_key_id))
        )
    revoked = await api.get("/api/v1/public-api/datasets", headers=key_headers(key))
    assert revoked.status_code == 401


async def test_public_api_rate_limit_and_quota(
    api: AsyncClient, owner_db, settings, tenant
) -> None:
    token, user, _membership = await create_admin(owner_db, settings, tenant)
    await seed(api, token)
    limited, _ = await make_key(owner_db, settings, tenant, user, rate_limit=1)
    first = await api.get("/api/v1/public-api/datasets", headers=key_headers(limited))
    assert first.status_code == 200
    second = await api.get("/api/v1/public-api/datasets", headers=key_headers(limited))
    assert second.status_code == 429
    assert second.headers["retry-after"] == "60"
    assert "X-RateLimit-Limit" in second.headers

    quota, _ = await make_key(owner_db, settings, tenant, user, rate_limit=100, daily_quota=1)
    first_quota = await api.get("/api/v1/public-api/datasets", headers=key_headers(quota))
    assert first_quota.status_code == 200
    second_quota = await api.get("/api/v1/public-api/datasets", headers=key_headers(quota))
    assert second_quota.status_code == 429
    assert second_quota.headers["retry-after"] == "3600"


async def test_public_api_tenant_cors_and_cross_tenant(
    api: AsyncClient, owner_db, settings, tenant, provisioner
) -> None:
    from nexo.tenancy.infrastructure.models import TenantModel

    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        row = await session.get(TenantModel, tenant.id)
        assert row is not None
        row.settings = {"api_cors_origins": ["https://partner.example"]}

    allowed = await api.options(
        "/api/v1/public-api/datasets",
        headers={
            "host": "acme.localhost",
            "Origin": "https://partner.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert allowed.status_code == 204
    assert allowed.headers["access-control-allow-origin"] == "https://partner.example"

    blocked = await api.options(
        "/api/v1/public-api/datasets",
        headers={
            "host": "acme.localhost",
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert blocked.status_code == 403

    beta = await provisioner("beta-public-api", domain="beta-api.localhost")
    _beta_token, beta_user, _beta_membership = await create_admin(
        owner_db, settings, beta, email="admin@beta-public-api.example.org"
    )
    beta_key, _ = await make_key(owner_db, settings, beta, beta_user)
    cross = await api.get("/api/v1/public-api/datasets", headers=key_headers(beta_key))
    assert cross.status_code == 401
