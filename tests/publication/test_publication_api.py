from __future__ import annotations

from typing import Any

from httpx import AsyncClient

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
        },
        {"name": "nombre", "label": "Nombre", "type": "text", "is_public": True},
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


async def seed(api: AsyncClient, token: str, *, slug: str, visibility: str) -> dict[str, Any]:
    dataset = await publish_dataset(api, token, slug=slug, schema=SCHEMA, visibility=visibility)
    for codigo, nombre, habitantes, coordinates in [
        ("P-1", "Norte", 100, [-74.1, 4.6]),
        ("P-2", "Sur", 200, [-74.2, 4.5]),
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


async def test_public_portal_catalog_detail_exports_and_sitemap(
    api: AsyncClient, owner_db, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    public = await seed(api, token, slug="portal-publico", visibility="public")
    private = await seed(api, token, slug="portal-privado", visibility="private")
    host = {"host": "acme.localhost"}

    portal = await api.get("/api/v1/public/portal", headers=host)
    assert portal.status_code == 200, portal.text
    body = portal.json()
    assert body["dataset_total"] == 1
    assert [item["id"] for item in body["datasets"]] == [public["id"]]
    assert body["tenant"]["slug"] == "acme"
    assert body["legal"]["privacy"]

    catalog = await api.get("/api/v1/public/catalog/datasets", headers=host)
    assert catalog.status_code == 200, catalog.text
    assert catalog.json()["total"] == 1
    assert all(item["id"] != private["id"] for item in catalog.json()["items"])

    filtered = await api.get(
        "/api/v1/public/catalog/datasets", headers=host, params={"q": "portal-publico"}
    )
    assert filtered.json()["total"] == 1
    hidden = await api.get(
        "/api/v1/public/catalog/datasets", headers=host, params={"q": "portal-privado"}
    )
    assert hidden.json()["total"] == 0

    detail = await api.get(f"/api/v1/public/datasets/{public['id']}", headers=host)
    assert detail.status_code == 200, detail.text
    assert detail.json()["record_count"] == 2
    fields = detail.json()["schema"]["fields"]
    assert all(field["name"] != "documento" for field in fields)

    missing = await api.get(f"/api/v1/public/datasets/{private['id']}", headers=host)
    assert missing.status_code == 404

    for fmt in ("csv", "geojson", "kml", "shapefile"):
        exported = await api.get(
            f"/api/v1/public/datasets/{public['id']}/export",
            headers=host,
            params={"format": fmt},
        )
        assert exported.status_code == 200, (fmt, exported.text)
        assert b"DOC-P-1" not in exported.content
        if fmt == "csv":
            assert "Código".encode() in exported.content
            assert b"documento" not in exported.content
        if fmt == "shapefile":
            assert exported.content[:2] == b"PK"

    private_export = await api.get(
        f"/api/v1/public/datasets/{private['id']}/export",
        headers=host,
        params={"format": "csv"},
    )
    assert private_export.status_code == 404

    layers = await api.get("/api/v1/public/gis/layers", headers=host)
    assert layers.status_code == 200, layers.text
    assert [layer["dataset_id"] for layer in layers.json()] == [public["id"]]

    dashboard = await api.post(
        "/api/v1/analytics/dashboards",
        headers=tenant_headers(token),
        json={
            "slug": "tablero-portal",
            "title": "Tablero público",
            "visibility": "public",
        },
    )
    assert dashboard.status_code == 201, dashboard.text
    dashboard_id = dashboard.json()["id"]
    widget = await api.post(
        f"/api/v1/analytics/dashboards/{dashboard_id}/widgets",
        headers=tenant_headers(token),
        json={
            "type": "table",
            "title": "Detalle",
            "dataset_id": public["id"],
            "config": {"columns": ["codigo", "nombre", "habitantes"]},
        },
    )
    assert widget.status_code == 201, widget.text
    published = await api.post(
        f"/api/v1/analytics/dashboards/{dashboard_id}/publish",
        headers=tenant_headers(token),
    )
    assert published.status_code == 200, published.text

    dashboards = await api.get("/api/v1/public/analytics/dashboards", headers=host)
    assert dashboards.status_code == 200
    assert [item["slug"] for item in dashboards.json()] == ["tablero-portal"]

    sitemap = await api.get("/sitemap.xml", headers=host)
    assert sitemap.status_code == 200, sitemap.text
    assert public["id"] in sitemap.text
    assert "tablero-portal" in sitemap.text
    assert private["id"] not in sitemap.text
