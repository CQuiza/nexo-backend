from __future__ import annotations

from typing import Any

from httpx import AsyncClient

from tests.organization.helpers import create_admin, tenant_headers
from tests.records.helpers import publish_dataset

GEO_SCHEMA: dict[str, Any] = {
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
            "name": "correo",
            "label": "Correo",
            "type": "string",
            "is_public": True,
            "masking": "partial",
        },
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

POINTS = [
    ("G-1", "Norte", 100, [-74.1, 4.6]),
    ("G-2", "Centro", 200, [-74.0, 4.5]),
    ("G-3", "Sur", 300, [-75.5, 5.5]),
]


async def seed(api: AsyncClient, token: str, *, slug: str, visibility: str) -> dict:
    dataset = await publish_dataset(api, token, slug=slug, schema=GEO_SCHEMA, visibility=visibility)
    for codigo, nombre, habitantes, coordinates in POINTS:
        response = await api.post(
            f"/api/v1/catalog/datasets/{dataset['id']}/records",
            headers=tenant_headers(token),
            json={
                "attributes": {
                    "codigo": codigo,
                    "nombre": nombre,
                    "habitantes": habitantes,
                    "documento": f"DOC-{codigo}",
                    "correo": f"{codigo.lower()}@acme.example.org",
                },
                "geometry": {"type": "Point", "coordinates": coordinates},
            },
        )
        assert response.status_code == 201, response.text
    return dataset


async def test_public_tiles_style_and_layers(api: AsyncClient, owner_db, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed(api, token, slug="gis-publico", visibility="public")
    tiles = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/tiles/0/0/0",
        headers={"host": "acme.localhost"},
    )
    assert tiles.status_code == 200, tiles.text
    assert tiles.headers["content-type"].startswith("application/vnd.mapbox-vector-tile")
    assert tiles.content
    etag = tiles.headers["etag"]
    cached = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/tiles/0/0/0",
        headers={"host": "acme.localhost", "if-none-match": etag},
    )
    assert cached.status_code == 304
    filtered = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/tiles/0/0/0",
        params={"filter": "habitantes:gte:200"},
        headers={"host": "acme.localhost"},
    )
    assert filtered.status_code == 200, filtered.text
    assert filtered.headers["etag"] != tiles.headers["etag"]
    bbox_tile = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/tiles/0/0/0",
        params={"bbox": "-74.5,3.5,-73.5,5.5"},
        headers={"host": "acme.localhost"},
    )
    assert bbox_tile.status_code == 200, bbox_tile.text
    private_filter = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/tiles/0/0/0",
        params={"filter": "documento:eq:DOC-G-1"},
        headers={"host": "acme.localhost"},
    )
    assert private_filter.status_code in (400, 422)
    masked_filter = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/tiles/0/0/0",
        params={"filter": "correo:eq:g-1@acme.example.org"},
        headers={"host": "acme.localhost"},
    )
    assert masked_filter.status_code in (400, 422)

    style = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/style",
        headers={"host": "acme.localhost"},
    )
    assert style.status_code == 200, style.text
    body = style.json()
    assert body["layers"][0]["type"] == "circle"
    assert body["tiles_url"].endswith("/{z}/{x}/{y}")
    assert any(field["name"] == "codigo" for field in body["popup_fields"])
    assert all(field["name"] != "documento" for field in body["popup_fields"])
    assert all(field["name"] != "correo" for field in body["popup_fields"])

    layers = await api.get("/api/v1/gis/layers", headers=tenant_headers(token))
    assert layers.status_code == 200
    assert any(item["dataset_id"] == dataset["id"] for item in layers.json())


async def test_private_layer_requires_token(api: AsyncClient, owner_db, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed(api, token, slug="gis-privado", visibility="private")
    blocked = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/tiles/0/0/0",
        headers={"host": "acme.localhost"},
    )
    assert blocked.status_code in (403, 404)

    issued = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/token", headers=tenant_headers(token)
    )
    assert issued.status_code == 200
    tile_token = issued.json()["token"]
    allowed = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/tiles/0/0/0?token={tile_token}",
        headers={"host": "acme.localhost"},
    )
    assert allowed.status_code == 200
    assert allowed.content


async def test_analysis_and_exports(api: AsyncClient, owner_db, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed(api, token, slug="gis-analisis", visibility="public")
    polygon = {
        "type": "Polygon",
        "coordinates": [[[-74.5, 3.5], [-73.5, 3.5], [-73.5, 5.5], [-74.5, 5.5], [-74.5, 3.5]]],
    }
    headers = tenant_headers(token)
    area = await api.post("/api/v1/gis/analysis/area", headers=headers, json={"geometry": polygon})
    assert area.status_code == 200, area.text
    assert area.json()["area"] > 0
    assert area.json()["perimeter"] > 0

    within = await api.post(
        f"/api/v1/gis/datasets/{dataset['id']}/analysis/within",
        headers=headers,
        json={"geometry": polygon},
    )
    assert within.status_code == 200, within.text
    assert within.json()["count"] == 2
    assert all("documento" not in item["attributes"] for item in within.json()["items"])

    buffer = await api.post(
        f"/api/v1/gis/datasets/{dataset['id']}/analysis/buffer",
        headers=headers,
        json={"geometry": polygon, "distance_m": 5000},
    )
    assert buffer.status_code == 200
    assert buffer.json()["count"] >= 2

    nearest = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/analysis/nearest?lon=-74.0&lat=4.5",
        headers=headers,
    )
    assert nearest.status_code == 200
    assert nearest.json()["items"][0]["attributes"]["codigo"] in {"G-1", "G-2"}

    geojson = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/export?format=geojson", headers=headers
    )
    assert geojson.status_code == 200
    properties = geojson.json()["features"][0]["properties"]
    assert "documento" not in properties
    assert "***" in properties["correo"]

    kml = await api.get(f"/api/v1/gis/datasets/{dataset['id']}/export?format=kml", headers=headers)
    assert kml.status_code == 200
    assert b"<kml" in kml.content

    shapefile = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/export?format=shapefile", headers=headers
    )
    assert shapefile.status_code == 200
    assert shapefile.content[:2] == b"PK"


async def test_private_style_token_and_wms_guard(
    api: AsyncClient, owner_db, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed(api, token, slug="gis-privado-estilo", visibility="private")
    denied = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/style",
        headers={"host": "acme.localhost"},
    )
    assert denied.status_code == 404

    issued = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/token", headers=tenant_headers(token)
    )
    tile_token = issued.json()["token"]
    style = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/style?token={tile_token}",
        headers={"host": "acme.localhost"},
    )
    assert style.status_code == 200, style.text
    assert style.json()["token"] == tile_token

    forged = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/tiles/0/0/0?token=forged.token",
        headers={"host": "acme.localhost"},
    )
    assert forged.status_code == 404

    wms = await api.get(
        "/api/v1/gis/wms/capabilities",
        params={"url": "https://example.com/wms?SERVICE=WMS&REQUEST=GetCapabilities"},
        headers=tenant_headers(token),
    )
    assert wms.status_code == 403

    bad_filter = await api.get(
        f"/api/v1/gis/datasets/{dataset['id']}/tiles/0/0/0",
        params={"token": tile_token, "filter": "desconocido:eq:x"},
        headers={"host": "acme.localhost"},
    )
    assert bad_filter.status_code in (400, 422)
