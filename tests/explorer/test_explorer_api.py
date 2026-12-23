from __future__ import annotations

from typing import Any

from httpx import AsyncClient

from tests.organization.helpers import create_admin, tenant_headers
from tests.records.helpers import publish_dataset

EXPLORER_SCHEMA: dict[str, Any] = {
    "fields": [
        {
            "name": "codigo",
            "label": "Código",
            "type": "string",
            "required": True,
            "is_public": True,
        },
        {"name": "habitantes", "label": "Habitantes", "type": "integer", "is_public": True},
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
        {"name": "documento", "label": "Documento", "type": "string", "is_public": False},
        {
            "name": "correo",
            "label": "Correo",
            "type": "string",
            "is_public": True,
            "masking": "partial",
        },
        {"name": "fecha", "label": "Fecha", "type": "date", "is_public": True},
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

RECORDS = [
    ("Z-1", 10, "urbano"),
    ("Z-2", 20, "rural"),
    ("Z-3", 30, "urbano"),
    ("Z-4", 40, "rural"),
    ("Z-5", 50, "urbano"),
    ("Z-6", 60, "rural"),
]


def _polygon(offset: float) -> dict[str, Any]:
    minx = -74.2 + offset
    miny = 4.5 + offset
    maxx = minx + 0.05
    maxy = miny + 0.05
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [minx, miny],
                [maxx, miny],
                [maxx, maxy],
                [minx, maxy],
                [minx, miny],
            ]
        ],
    }


async def seed(
    api: AsyncClient,
    token: str,
    *,
    slug: str = "explorador",
    visibility: str = "internal",
) -> dict[str, Any]:
    dataset = await publish_dataset(
        api,
        token,
        slug=slug,
        schema=EXPLORER_SCHEMA,
        visibility=visibility,
    )
    for index, (codigo, habitantes, categoria) in enumerate(RECORDS):
        response = await api.post(
            f"/api/v1/catalog/datasets/{dataset['id']}/records",
            headers=tenant_headers(token),
            json={
                "attributes": {
                    "codigo": codigo,
                    "habitantes": habitantes,
                    "categoria": categoria,
                    "documento": f"DOC-{codigo}",
                    "correo": f"{codigo.lower()}@acme.example.org",
                    "fecha": "2024-01-15",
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


async def test_explorer_catalog_and_metadata(api, owner_db, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed(api, token)

    catalog = await api.get("/api/v1/explorer/catalog", headers=tenant_headers(token))
    assert catalog.status_code == 200, catalog.text
    body = catalog.json()
    assert body["spec_version"] == 1
    assert [item["id"] for item in body["kinds"]] == [
        "graduated",
        "categorical",
        "bivariate",
        "proportional",
        "color_size",
        "heatmap",
    ]
    assert {item["id"] for item in body["methods"]} >= {
        "equal",
        "quantile",
        "jenks",
        "stddev",
        "manual",
        "continuous",
    }
    assert any(item["id"] == "seq:blues" for item in body["palettes"])

    metadata = await api.get(
        f"/api/v1/explorer/datasets/{dataset['id']}/metadata",
        headers=tenant_headers(token),
    )
    assert metadata.status_code == 200, metadata.text
    payload = metadata.json()
    assert payload["dataset"]["geometry_role"] == "polygon"
    assert payload["dataset"]["version"] == 1
    assert payload["dataset"]["bbox"] is not None
    names = {field["name"] for field in payload["fields"]}
    assert {"habitantes", "categoria"} <= names
    assert "documento" not in names
    assert "correo" not in names
    filter_names = {field["name"] for field in payload["filter_fields"]}
    assert "documento" not in filter_names
    assert "correo" not in filter_names
    assert "fecha" in filter_names

    unauthenticated = await api.get("/api/v1/explorer/catalog")
    assert unauthenticated.status_code == 401


async def test_explorer_graduated_methods(api, owner_db, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed(api, token)
    dataset_id = dataset["id"]

    quantile = await analyze(
        api,
        token,
        dataset_id,
        {
            "v": 1,
            "kind": "graduated",
            "field": "habitantes",
            "method": "quantile",
            "classes": 3,
            "palette": "seq:blues",
        },
    )
    assert quantile.status_code == 200, quantile.text
    body = quantile.json()
    assert body["cached"] is False
    assert body["spec"]["method"] == "quantile"
    assert body["stats"] == {
        "count": 6,
        "nulls": 0,
        "min": 10.0,
        "max": 60.0,
        "mean": 35.0,
        "stddev": body["stats"]["stddev"],
    }
    classification = body["classification"]
    assert classification["type"] == "stepped"
    classes = classification["classes"]
    assert len(classes) == 3
    assert [item["count"] for item in classes] == [2, 2, 2]
    assert sum(item["count"] for item in classes) == 6
    assert all(item["color"].startswith("#") for item in classes)
    assert classes[0]["lower"] is None
    assert classes[-1]["upper"] is None
    assert sum(body["histogram"]["bins"]) == 6
    assert body["no_data"] == {"count": 0, "color": "#9ca3af"}

    equal = await analyze(
        api,
        token,
        dataset_id,
        {
            "v": 1,
            "kind": "graduated",
            "field": "habitantes",
            "method": "equal",
            "classes": 3,
        },
    )
    assert equal.status_code == 200, equal.text
    assert [item["count"] for item in equal.json()["classification"]["classes"]] == [2, 2, 2]

    jenks = await analyze(
        api,
        token,
        dataset_id,
        {
            "v": 1,
            "kind": "graduated",
            "field": "habitantes",
            "method": "jenks",
            "classes": 2,
        },
    )
    assert jenks.status_code == 200, jenks.text
    assert jenks.json()["classification"]["type"] == "stepped"
    assert sum(item["count"] for item in jenks.json()["classification"]["classes"]) == 6

    stddev = await analyze(
        api,
        token,
        dataset_id,
        {
            "v": 1,
            "kind": "graduated",
            "field": "habitantes",
            "method": "stddev",
            "classes": 4,
        },
    )
    assert stddev.status_code == 200, stddev.text
    assert sum(item["count"] for item in stddev.json()["classification"]["classes"]) == 6

    manual = await analyze(
        api,
        token,
        dataset_id,
        {
            "v": 1,
            "kind": "graduated",
            "field": "habitantes",
            "method": "manual",
            "classes": 3,
            "breaks": [25, 45],
        },
    )
    assert manual.status_code == 200, manual.text
    assert [item["count"] for item in manual.json()["classification"]["classes"]] == [2, 2, 2]

    continuous = await analyze(
        api,
        token,
        dataset_id,
        {
            "v": 1,
            "kind": "graduated",
            "field": "habitantes",
            "method": "continuous",
        },
    )
    assert continuous.status_code == 200, continuous.text
    assert continuous.json()["classification"]["type"] == "continuous"
    assert continuous.json()["classification"]["stops"]


async def test_explorer_filters_and_categorical(api, owner_db, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed(api, token, slug="explorador-filtros")
    dataset_id = dataset["id"]

    filtered = await analyze(
        api,
        token,
        dataset_id,
        {
            "v": 1,
            "kind": "graduated",
            "field": "habitantes",
            "method": "equal",
            "classes": 2,
            "filters": ["categoria:eq:urbano"],
        },
    )
    assert filtered.status_code == 200, filtered.text
    body = filtered.json()
    assert body["stats"]["count"] == 3
    assert body["stats"]["min"] == 10.0
    assert body["stats"]["max"] == 50.0
    assert sum(item["count"] for item in body["classification"]["classes"]) == 3

    categorical = await analyze(
        api,
        token,
        dataset_id,
        {"v": 1, "kind": "categorical", "field": "categoria"},
    )
    assert categorical.status_code == 200, categorical.text
    payload = categorical.json()
    assert payload["classification"]["type"] == "categorical"
    categories = payload["classification"]["categories"]
    assert {item["value"]: item["count"] for item in categories} == {
        "urbano": 3,
        "rural": 3,
    }
    assert all(item["color"].startswith("#") for item in categories)
    assert payload["histogram"] is None
    assert payload["stats"]["count"] == 6


async def test_explorer_rejects_invalid_requests(api, owner_db, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed(api, token, slug="explorador-errores")
    dataset_id = dataset["id"]

    missing = await api.get(
        "/api/v1/explorer/datasets/00000000-0000-0000-0000-000000000000/metadata",
        headers=tenant_headers(token),
    )
    assert missing.status_code == 404

    masked = await analyze(
        api,
        token,
        dataset_id,
        {"v": 1, "kind": "graduated", "field": "correo"},
    )
    assert masked.status_code == 422

    private_field = await analyze(
        api,
        token,
        dataset_id,
        {"v": 1, "kind": "graduated", "field": "documento"},
    )
    assert private_field.status_code == 422

    out_of_range = await analyze(
        api,
        token,
        dataset_id,
        {
            "v": 1,
            "kind": "graduated",
            "field": "habitantes",
            "method": "manual",
            "classes": 2,
            "breaks": [500],
        },
    )
    assert out_of_range.status_code == 422

    unsorted = await analyze(
        api,
        token,
        dataset_id,
        {
            "v": 1,
            "kind": "graduated",
            "field": "habitantes",
            "method": "manual",
            "classes": 3,
            "breaks": [45, 25],
        },
    )
    assert unsorted.status_code == 422

    empty = await analyze(
        api,
        token,
        dataset_id,
        {
            "v": 1,
            "kind": "graduated",
            "field": "habitantes",
            "filters": ["categoria:eq:inexistente"],
        },
    )
    assert empty.status_code == 422
    assert "valores numéricos" in empty.json()["detail"]
