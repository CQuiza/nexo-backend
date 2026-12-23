from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient

from nexo.explorer.domain.spec import encode_spec_token
from tests.organization.helpers import create_admin, tenant_headers
from tests.records.helpers import publish_dataset

ADVANCED_SCHEMA: dict[str, Any] = {
    "fields": [
        {
            "name": "codigo",
            "label": "Código",
            "type": "string",
            "required": True,
            "is_public": True,
        },
        {"name": "casos", "label": "Casos", "type": "integer", "is_public": True},
        {"name": "poblacion", "label": "Población", "type": "integer", "is_public": True},
        {
            "name": "categoria",
            "label": "Categoría",
            "type": "select",
            "is_public": True,
            "options": [
                {"value": "urbano", "label": "Urbano"},
                {"value": "rural", "label": "Rural"},
            ],
        },
        {
            "name": "geom",
            "label": "Geometría",
            "type": "geo",
            "geo_role": "polygon",
            "is_public": True,
        },
    ],
    "unique_key": ["codigo"],
    "upsert_mode": "upsert",
}


def _polygon(offset: float) -> dict[str, Any]:
    minx = -74.2 + offset
    miny = 4.5 + offset
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [minx, miny],
                [minx + 0.05, miny],
                [minx + 0.05, miny + 0.05],
                [minx, miny + 0.05],
                [minx, miny],
            ]
        ],
    }


async def seed_advanced(
    api: AsyncClient, token: str, *, slug: str, visibility: str = "public"
) -> dict[str, Any]:
    dataset = await publish_dataset(
        api, token, slug=slug, schema=ADVANCED_SCHEMA, visibility=visibility
    )
    rows = [
        ("C-1", 10, 100, "urbano"),
        ("C-2", 20, 100, "rural"),
        ("C-3", 30, 100, "urbano"),
        ("C-4", 40, 100, "rural"),
    ]
    for index, (codigo, casos, poblacion, categoria) in enumerate(rows):
        response = await api.post(
            f"/api/v1/catalog/datasets/{dataset['id']}/records",
            headers=tenant_headers(token),
            json={
                "attributes": {
                    "codigo": codigo,
                    "casos": casos,
                    "poblacion": poblacion,
                    "categoria": categoria,
                },
                "geometry": _polygon(index * 0.2),
            },
        )
        assert response.status_code == 201, response.text
    return dataset


async def analyze(
    api: AsyncClient, token: str, dataset_id: str, spec: dict[str, Any]
):
    return await api.post(
        f"/api/v1/explorer/datasets/{dataset_id}/thematic/analyze",
        headers=tenant_headers(token),
        json=spec,
    )


async def test_derived_analysis_and_tiles(api, owner_db, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed_advanced(api, token, slug="avanzado-derivados")
    dataset_id = dataset["id"]

    ratio_spec: dict[str, Any] = {
        "v": 1,
        "kind": "graduated",
        "field": {"k": "ratio", "a": "casos", "b": "poblacion"},
        "method": "equal",
        "classes": 3,
        "palette": "seq:blues",
    }
    ratio = await analyze(api, token, dataset_id, ratio_spec)
    assert ratio.status_code == 200, ratio.text
    body = ratio.json()
    assert body["resolved"][0]["slot"] == "field"
    assert body["resolved"][0]["ref"] == "ratio(casos,poblacion)"
    assert body["resolved"][0]["property"] == "__d0"
    assert body["resolved"][0]["label"] == "Casos / Población"
    assert body["fields"][0]["ref"] == "ratio(casos,poblacion)"
    assert body["stats"]["min"] == pytest.approx(0.1)
    assert body["stats"]["max"] == pytest.approx(0.4)
    assert body["stats"]["mean"] == pytest.approx(0.25)
    assert sum(item["count"] for item in body["classification"]["classes"]) == 4

    per_area_spec = {
        "v": 1,
        "kind": "graduated",
        "field": {"k": "per_area", "a": "casos"},
        "method": "equal",
        "classes": 2,
    }
    per_area = await analyze(api, token, dataset_id, per_area_spec)
    assert per_area.status_code == 200, per_area.text
    area_body = per_area.json()
    assert area_body["resolved"][0]["ref"] == "per_area(casos)"
    assert area_body["stats"]["min"] > 0
    assert area_body["stats"]["max"] > area_body["stats"]["min"]

    spec_token = encode_spec_token(ratio_spec)
    tile = await api.get(
        f"/api/v1/explorer/datasets/{dataset_id}/tiles/8/75/124?spec={spec_token}",
        headers=tenant_headers(token),
    )
    assert tile.status_code == 200, tile.text
    assert tile.headers["content-type"].startswith("application/vnd.mapbox-vector-tile")
    assert tile.content
    assert b"__d0" in tile.content
    etag = tile.headers["etag"]
    not_modified = await api.get(
        f"/api/v1/explorer/datasets/{dataset_id}/tiles/8/75/124?spec={spec_token}",
        headers={**tenant_headers(token), "If-None-Match": etag},
    )
    assert not_modified.status_code == 304

    public_tile = await api.get(
        f"/api/v1/public/explorer/datasets/{dataset_id}/tiles/8/75/124?spec={spec_token}",
        headers={"host": "acme.localhost"},
    )
    assert public_tile.status_code == 200, public_tile.text
    assert public_tile.content

    internal_dataset = await seed_advanced(
        api, token, slug="avanzado-privado", visibility="internal"
    )
    hidden = await api.get(
        f"/api/v1/public/explorer/datasets/{internal_dataset['id']}"
        f"/tiles/8/75/124?spec={spec_token}",
        headers={"host": "acme.localhost"},
    )
    assert hidden.status_code == 404

    bad_spec = await api.get(
        f"/api/v1/explorer/datasets/{dataset_id}/tiles/8/75/124"
        "?spec=no-es-base64",
        headers=tenant_headers(token),
    )
    assert bad_spec.status_code == 422

    bad_zoom = await api.get(
        f"/api/v1/explorer/datasets/{dataset_id}/tiles/21/0/0?spec={spec_token}",
        headers=tenant_headers(token),
    )
    assert bad_zoom.status_code == 422


async def test_bivariate_and_categorical_advanced(api, owner_db, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed_advanced(api, token, slug="avanzado-bivariado")
    dataset_id = dataset["id"]

    bivariate_spec = {
        "v": 1,
        "kind": "bivariate",
        "field_x": {"k": "ratio", "a": "casos", "b": "poblacion"},
        "field_y": "casos",
        "method": "equal",
        "palette": "biv:blue_red",
    }
    response = await analyze(api, token, dataset_id, bivariate_spec)
    assert response.status_code == 200, response.text
    body = response.json()
    classification = body["classification"]
    assert classification["type"] == "bivariate"
    assert len(classification["x"]["classes"]) == 3
    assert len(classification["y"]["classes"]) == 3
    assert len(classification["matrix"]) == 9
    assert sum(cell["count"] for cell in classification["matrix"]) == 4
    assert all(cell["color"].startswith("#") for cell in classification["matrix"])
    slots = [(item["slot"], item["property"]) for item in body["resolved"]]
    assert slots == [("field_x", "__d0"), ("field_y", "casos")]
    assert body["stats_y"]["max"] == 40
    assert body["stats"]["max"] == pytest.approx(0.4)

    token_spec = encode_spec_token(bivariate_spec)
    tile = await api.get(
        f"/api/v1/explorer/datasets/{dataset_id}/tiles/8/75/124?spec={token_spec}",
        headers=tenant_headers(token),
    )
    assert tile.status_code == 200, tile.text
    assert b"__d0" in tile.content

    manual_missing = await analyze(
        api,
        token,
        dataset_id,
        {**bivariate_spec, "method": "manual"},
    )
    assert manual_missing.status_code == 422

    exposed = await analyze(
        api,
        token,
        dataset_id,
        {
            "v": 1,
            "kind": "proportional",
            "field": {"k": "ratio", "a": "casos", "b": "poblacion"},
        },
    )
    assert exposed.status_code == 422
    assert "puntos" in exposed.json()["detail"]
