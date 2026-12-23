from __future__ import annotations

from typing import Any

from httpx import AsyncClient

from tests.organization.helpers import create_admin, tenant_headers
from tests.records.helpers import publish_dataset

POINT_SCHEMA: dict[str, Any] = {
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
        {"name": "categoria", "label": "Categoría", "type": "string", "is_public": True},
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


async def seed_points(api: AsyncClient, token: str, *, slug: str) -> dict[str, Any]:
    dataset = await publish_dataset(
        api, token, slug=slug, schema=POINT_SCHEMA, visibility="public"
    )
    rows = [
        ("P-1", 10, 100, "urbano", [-74.1, 4.6]),
        ("P-2", 20, 200, "rural", [-74.0, 4.5]),
        ("P-3", 30, 300, "urbano", [-73.9, 4.7]),
        ("P-4", 40, 400, "rural", [-73.8, 4.4]),
    ]
    for codigo, casos, poblacion, categoria, coordinates in rows:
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
                "geometry": {"type": "Point", "coordinates": coordinates},
            },
        )
        assert response.status_code == 201, response.text
    return dataset


async def analyze(api: AsyncClient, token: str, dataset_id: str, spec: dict[str, Any]):
    return await api.post(
        f"/api/v1/explorer/datasets/{dataset_id}/thematic/analyze",
        headers=tenant_headers(token),
        json=spec,
    )


async def test_point_kinds_and_derived_payloads(api, owner_db, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed_points(api, token, slug="avanzado-puntos")
    dataset_id = dataset["id"]

    proportional = await analyze(
        api,
        token,
        dataset_id,
        {
            "v": 1,
            "kind": "proportional",
            "field": "casos",
            "palette": "seq:blues",
            "size": {"min_px": 4, "max_px": 20},
        },
    )
    assert proportional.status_code == 200, proportional.text
    body = proportional.json()
    assert body["classification"]["type"] == "proportional"
    assert body["classification"]["min"] == 10
    assert body["classification"]["max"] == 40
    assert body["size"] == {"min": 10.0, "max": 40.0, "min_px": 4, "max_px": 20}
    assert body["resolved"][0]["property"] == "casos"

    color_size = await analyze(
        api,
        token,
        dataset_id,
        {
            "v": 1,
            "kind": "color_size",
            "field": "casos",
            "size_field": {"k": "per_capita", "a": "casos", "b": "poblacion"},
            "method": "equal",
            "classes": 2,
            "palette": "seq:greens",
            "size": {"min_px": 5, "max_px": 15},
        },
    )
    assert color_size.status_code == 200, color_size.text
    cs_body = color_size.json()
    assert cs_body["classification"]["type"] == "stepped"
    assert len(cs_body["classification"]["classes"]) == 2
    assert cs_body["size"]["min"] == 0.1
    assert cs_body["size"]["max"] == 0.1
    assert cs_body["size"]["min_px"] == 5
    assert [(item["slot"], item["property"]) for item in cs_body["resolved"]] == [
        ("field", "casos"),
        ("size_field", "__d0"),
    ]
    assert cs_body["resolved"][1]["ref"] == "per_capita(casos,poblacion)"

    heatmap = await analyze(
        api,
        token,
        dataset_id,
        {"v": 1, "kind": "heatmap", "palette": "heat:default"},
    )
    assert heatmap.status_code == 200, heatmap.text
    heat_body = heatmap.json()
    assert heat_body["classification"]["type"] == "heatmap"
    assert heat_body["classification"]["stops"]
    assert heat_body["stats"]["count"] == 4
    assert heat_body["resolved"] == []

    weighted = await analyze(
        api,
        token,
        dataset_id,
        {
            "v": 1,
            "kind": "heatmap",
            "field": {"k": "diff", "a": "casos", "b": "poblacion"},
            "palette": "heat:default",
        },
    )
    assert weighted.status_code == 200, weighted.text
    weighted_body = weighted.json()
    assert weighted_body["stats"]["min"] == -360
    assert weighted_body["stats"]["max"] == -90
    assert weighted_body["resolved"][0]["property"] == "__d0"
    assert weighted_body["classification"]["type"] == "heatmap"
