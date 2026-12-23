from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient

from nexo.explorer.domain.spec import encode_spec_token
from tests.organization.helpers import create_admin, tenant_headers
from tests.records.helpers import publish_dataset

TARGET_SCHEMA: dict[str, Any] = {
    "fields": [
        {
            "name": "codigo",
            "label": "Código",
            "type": "string",
            "required": True,
            "is_public": True,
        },
        {
            "name": "zona",
            "label": "Zona",
            "type": "select",
            "is_public": True,
            "options": [
                {"value": "A", "label": "A"},
                {"value": "B", "label": "B"},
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

SOURCE_SCHEMA: dict[str, Any] = {
    "fields": [
        {
            "name": "codigo",
            "label": "Código",
            "type": "string",
            "required": True,
            "is_public": True,
        },
        {"name": "casos", "label": "Casos", "type": "integer", "is_public": True},
        {"name": "fecha", "label": "Fecha", "type": "date", "is_public": True},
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
            "geo_role": "point",
            "is_public": True,
        },
    ],
    "unique_key": ["codigo"],
    "upsert_mode": "upsert",
}


def _polygon(minx: float, miny: float) -> dict[str, Any]:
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


async def seed_target(
    api: AsyncClient, token: str, *, slug: str, visibility: str = "public"
) -> dict[str, Any]:
    dataset = await publish_dataset(
        api, token, slug=slug, schema=TARGET_SCHEMA, visibility=visibility
    )
    rows = [
        ("T-A", "A", _polygon(-74.1, 4.6)),
        ("T-B", "B", _polygon(-74.0, 4.6)),
    ]
    for codigo, zona, geometry in rows:
        response = await api.post(
            f"/api/v1/catalog/datasets/{dataset['id']}/records",
            headers=tenant_headers(token),
            json={"attributes": {"codigo": codigo, "zona": zona}, "geometry": geometry},
        )
        assert response.status_code == 201, response.text
    return dataset


async def seed_source(
    api: AsyncClient, token: str, *, slug: str, visibility: str = "public"
) -> dict[str, Any]:
    dataset = await publish_dataset(
        api, token, slug=slug, schema=SOURCE_SCHEMA, visibility=visibility
    )
    rows = [
        ("S-1", 10, "2024-02-01", "urbano", [-74.08, 4.62]),
        ("S-2", 20, "2023-06-01", "rural", [-74.06, 4.63]),
        ("S-3", 25, "2024-03-01", "urbano", [-73.98, 4.62]),
        ("S-4", 40, "2024-04-01", "rural", [-73.5, 4.2]),
    ]
    for codigo, casos, fecha, categoria, coordinates in rows:
        response = await api.post(
            f"/api/v1/catalog/datasets/{dataset['id']}/records",
            headers=tenant_headers(token),
            json={
                "attributes": {
                    "codigo": codigo,
                    "casos": casos,
                    "fecha": fecha,
                    "categoria": categoria,
                },
                "geometry": {"type": "Point", "coordinates": coordinates},
            },
        )
        assert response.status_code == 201, response.text
    return dataset


def source_config(
    source_id: str,
    op: str,
    *,
    field: str | None = None,
    filters: list[str] | None = None,
) -> dict[str, Any]:
    source: dict[str, Any] = {"dataset_id": source_id, "op": op}
    if field is not None:
        source["field"] = field
    if filters:
        source["filters"] = filters
    return source


def agg_theme(source: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    theme: dict[str, Any] = {
        "v": 1,
        "kind": "graduated",
        "source": source,
        "method": "equal",
        "classes": 2,
        "palette": "seq:blues",
        "opacity": 0.8,
        "filters": [],
    }
    theme.update(overrides)
    return theme


async def analyze(api: AsyncClient, token: str, dataset_id: str, spec: dict[str, Any]):
    return await api.post(
        f"/api/v1/explorer/datasets/{dataset_id}/thematic/analyze",
        headers=tenant_headers(token),
        json=spec,
    )


async def create_dashboard(api: AsyncClient, token: str) -> dict[str, Any]:
    response = await api.post(
        "/api/v1/analytics/dashboards",
        headers=tenant_headers(token),
        json={
            "slug": f"tablero-{uuid4().hex[:8]}",
            "title": "Tablero agregación",
            "description": "",
            "visibility": "public",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_spatial_aggregation_analysis(api, owner_db, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    target = await seed_target(api, token, slug="agg-target")
    source = await seed_source(api, token, slug="agg-source")
    target_id = target["id"]
    source_id = source["id"]

    counted = await analyze(api, token, target_id, agg_theme(source_config(source_id, "count")))
    assert counted.status_code == 200, counted.text
    body = counted.json()
    assert body["resolved"] == [
        {
            "slot": "field",
            "ref": "agg:count",
            "label": "Conteo de puntos",
            "type": "number",
            "property": "__agg",
        }
    ]
    assert body["fields"][0]["ref"] == "agg:count"
    assert body["stats"]["count"] == 2
    assert body["stats"]["min"] == 1.0
    assert body["stats"]["max"] == 2.0
    assert body["stats"]["mean"] == pytest.approx(1.5)
    assert sum(item["count"] for item in body["classification"]["classes"]) == 2

    summed = await analyze(
        api, token, target_id, agg_theme(source_config(source_id, "sum", field="casos"))
    )
    assert summed.status_code == 200, summed.text
    summed_body = summed.json()
    assert summed_body["resolved"][0]["label"] == "Suma de Casos"
    assert summed_body["stats"]["min"] == 25.0
    assert summed_body["stats"]["max"] == 30.0

    ranged = await analyze(
        api,
        token,
        target_id,
        agg_theme(
            source_config(
                source_id,
                "sum",
                field="casos",
                filters=["fecha:between:2024-01-01|2024-12-31"],
            )
        ),
    )
    assert ranged.status_code == 200, ranged.text
    ranged_body = ranged.json()
    assert ranged_body["stats"]["min"] == 10.0
    assert ranged_body["stats"]["max"] == 25.0

    averaged = await analyze(
        api,
        token,
        target_id,
        agg_theme(
            source_config(
                source_id,
                "avg",
                field="casos",
                filters=["fecha:between:2023-01-01|2023-12-31"],
            )
        ),
    )
    assert averaged.status_code == 200, averaged.text
    avg_body = averaged.json()
    assert avg_body["stats"]["min"] == 20.0
    assert avg_body["stats"]["max"] == 20.0
    assert avg_body["stats"]["nulls"] == 1
    assert avg_body["no_data"]["count"] == 1
    assert sum(item["count"] for item in avg_body["classification"]["classes"]) == 1

    empty_count = await analyze(
        api,
        token,
        target_id,
        agg_theme(
            source_config(
                source_id,
                "count",
                filters=["categoria:eq:inexistente"],
            )
        ),
    )
    assert empty_count.status_code == 200, empty_count.text
    assert empty_count.json()["stats"]["min"] == 0.0
    assert empty_count.json()["stats"]["max"] == 0.0

    target_filtered = await analyze(
        api,
        token,
        target_id,
        agg_theme(source_config(source_id, "count"), filters=["zona:eq:A"]),
    )
    assert target_filtered.status_code == 200, target_filtered.text
    assert target_filtered.json()["stats"]["count"] == 1
    assert target_filtered.json()["stats"]["min"] == 2.0


async def test_spatial_aggregation_validation(api, owner_db, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    target = await seed_target(api, token, slug="agg-target-errores")
    source = await seed_source(api, token, slug="agg-source-errores")
    other_polygon = await seed_target(api, token, slug="agg-otro-poligono")
    target_id = target["id"]
    source_id = source["id"]

    same = await analyze(
        api, token, target_id, agg_theme(source_config(target_id, "count"))
    )
    assert same.status_code == 422
    assert "distinto" in same.json()["detail"]

    wrong_source = await analyze(
        api, token, target_id, agg_theme(source_config(other_polygon["id"], "count"))
    )
    assert wrong_source.status_code == 422
    assert "puntos" in wrong_source.json()["detail"]

    wrong_target = await analyze(
        api, token, source_id, agg_theme(source_config(target_id, "count"))
    )
    assert wrong_target.status_code == 422
    assert "polígonos" in wrong_target.json()["detail"]

    missing_field = await analyze(
        api, token, target_id, agg_theme(source_config(source_id, "sum", field="no_existe"))
    )
    assert missing_field.status_code == 422
    assert "no existe" in missing_field.json()["detail"]

    bad_filter = await analyze(
        api,
        token,
        target_id,
        agg_theme(source_config(source_id, "count", filters=["no_existe:eq:x"])),
    )
    assert bad_filter.status_code == 422

    figure = {"v": 1, "kind": "graduated", "field": "casos", "source": {
        "dataset_id": source_id, "op": "count"
    }}
    top_field = await analyze(api, token, target_id, figure)
    assert top_field.status_code == 422
    assert "no admite field" in top_field.json()["detail"]


async def test_spatial_aggregation_tiles_and_widget(
    api, owner_db, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    target = await seed_target(api, token, slug="agg-target-widget")
    source = await seed_source(api, token, slug="agg-source-widget")
    target_id = target["id"]
    source_id = source["id"]
    theme = agg_theme(source_config(source_id, "count"))
    spec_token = encode_spec_token(theme)

    tile = await api.get(
        f"/api/v1/explorer/datasets/{target_id}/tiles/8/75/124?spec={spec_token}",
        headers=tenant_headers(token),
    )
    assert tile.status_code == 200, tile.text
    assert b"__agg" in tile.content
    etag = tile.headers["etag"]
    cached = await api.get(
        f"/api/v1/explorer/datasets/{target_id}/tiles/8/75/124?spec={spec_token}",
        headers={**tenant_headers(token), "If-None-Match": etag},
    )
    assert cached.status_code == 304

    public_tile = await api.get(
        f"/api/v1/public/explorer/datasets/{target_id}/tiles/8/75/124?spec={spec_token}",
        headers={"host": "acme.localhost"},
    )
    assert public_tile.status_code == 200, public_tile.text
    assert b"__agg" in public_tile.content

    dashboard = await create_dashboard(api, token)
    config = {
        "v": 1,
        "theme": theme,
        "view": {
            "bbox": [-74.1, 4.6, -73.95, 4.65],
            "basemap": "osm",
            "aspect": "16:9",
            "legend": True,
        },
    }
    created = await api.post(
        f"/api/v1/analytics/dashboards/{dashboard['id']}/widgets",
        headers=tenant_headers(token),
        json={
            "type": "map",
            "title": "Puntos por zona",
            "dataset_id": target_id,
            "config": config,
        },
    )
    assert created.status_code == 201, created.text
    data = await api.get(
        f"/api/v1/analytics/dashboards/{dashboard['id']}/data",
        headers=tenant_headers(token),
    )
    assert data.status_code == 200, data.text
    widget = data.json()["widgets"][0]
    map_payload = widget["map"]
    assert map_payload["tiles_url"].startswith(
        f"/api/v1/public/explorer/datasets/{target_id}/tiles/{{z}}/{{x}}/{{y}}?spec="
    )
    assert map_payload["analysis"]["resolved"][0]["property"] == "__agg"
    assert map_payload["analysis"]["stats"]["max"] == 2.0
    widget_tile = await api.get(
        map_payload["tiles_url"]
        .replace("{z}", "8")
        .replace("{x}", "75")
        .replace("{y}", "124"),
        headers={"host": "acme.localhost"},
    )
    assert widget_tile.status_code == 200, widget_tile.text
    assert b"__agg" in widget_tile.content

    internal_source = await seed_source(
        api, token, slug="agg-source-interna", visibility="internal"
    )
    internal_config = {
        **config,
        "theme": agg_theme(source_config(internal_source["id"], "count")),
    }
    rejected = await api.post(
        f"/api/v1/analytics/dashboards/{dashboard['id']}/widgets",
        headers=tenant_headers(token),
        json={
            "type": "map",
            "title": "Origen privado",
            "dataset_id": target_id,
            "config": internal_config,
        },
    )
    assert rejected.status_code == 422
    assert "público" in rejected.json()["detail"] or "disponible" in rejected.json()["detail"]
