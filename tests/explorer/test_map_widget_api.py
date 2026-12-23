from __future__ import annotations

from typing import Any
from uuid import uuid4

from httpx import AsyncClient

from tests.explorer.test_explorer_api import seed
from tests.organization.helpers import create_admin, tenant_headers

MAP_THEME: dict[str, Any] = {
    "v": 1,
    "kind": "graduated",
    "field": "habitantes",
    "method": "quantile",
    "classes": 3,
    "palette": "seq:blues",
}

MAP_CONFIG: dict[str, Any] = {
    "v": 1,
    "theme": MAP_THEME,
    "view": {
        "bbox": [-75.0, 4.0, -74.0, 5.0],
        "basemap": "osm",
        "aspect": "16:9",
        "legend": True,
    },
}


async def create_dashboard(
    api: AsyncClient,
    token: str,
    *,
    visibility: str = "public",
    slug: str | None = None,
    filters: list[str] | None = None,
) -> dict[str, Any]:
    response = await api.post(
        "/api/v1/analytics/dashboards",
        headers=tenant_headers(token),
        json={
            "slug": slug or f"tablero-{uuid4().hex[:8]}",
            "title": "Tablero público",
            "description": "Mapa temático",
            "visibility": visibility,
            "filters": filters or [],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def add_map_widget(
    api: AsyncClient,
    token: str,
    dashboard_id: str,
    dataset_id: str,
    *,
    config: dict[str, Any] | None = None,
    title: str = "Mapa de habitantes",
    width: int = 6,
    description: str = "",
):
    return await api.post(
        f"/api/v1/analytics/dashboards/{dashboard_id}/widgets",
        headers=tenant_headers(token),
        json={
            "type": "map",
            "title": title,
            "description": description,
            "dataset_id": dataset_id,
            "config": config or MAP_CONFIG,
            "width": width,
        },
    )


async def test_map_widget_public_payload_and_cache(api, owner_db, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed(api, token, slug="mapa-publico", visibility="public")
    dashboard = await create_dashboard(api, token, visibility="public", slug="mapa-publico")
    headers = tenant_headers(token)

    created = await add_map_widget(api, token, dashboard["id"], dataset["id"], width=6)
    assert created.status_code == 201, created.text
    widget = created.json()
    assert widget["type"] == "map"
    assert widget["width"] == 12
    assert widget["config"]["v"] == 1
    assert widget["config"]["theme"]["v"] == 1
    assert widget["config"]["view"] == {**MAP_CONFIG["view"], "grid_m": 500.0}

    data = await api.get(
        f"/api/v1/analytics/dashboards/{dashboard['id']}/data", headers=headers
    )
    assert data.status_code == 200, data.text
    payload = data.json()["widgets"][0]
    assert payload["type"] == "map"
    assert payload["width"] == 12
    assert payload["cached"] is False
    assert payload["data"] == []
    assert payload["map"]["spec_version"] == 1
    assert payload["map"]["dataset"]["id"] == dataset["id"]
    assert payload["map"]["dataset"]["version"] == 1
    assert payload["map"]["view"]["bbox"] == MAP_CONFIG["view"]["bbox"]
    assert payload["map"]["view"]["grid_m"] == 500.0
    assert payload["description"] == ""
    assert payload["map"]["tiles_url"] == (
        f"/api/v1/gis/datasets/{dataset['id']}/tiles/{{z}}/{{x}}/{{y}}"
    )
    analysis = payload["map"]["analysis"]
    assert analysis["classification"]["type"] == "stepped"
    assert [item["count"] for item in analysis["classification"]["classes"]] == [2, 2, 2]
    assert analysis["stats"]["count"] == 6

    cached = await api.get(
        f"/api/v1/analytics/dashboards/{dashboard['id']}/data", headers=headers
    )
    assert cached.status_code == 200
    assert cached.json()["widgets"][0]["cached"] is True
    assert cached.json()["widgets"][0]["map"]["analysis"]["stats"]["count"] == 6

    tiles = await api.get(
        payload["map"]["tiles_url"]
        .replace("{z}", "0")
        .replace("{x}", "0")
        .replace("{y}", "0"),
        headers={"host": "acme.localhost"},
    )
    assert tiles.status_code == 200, tiles.text
    assert tiles.headers["content-type"].startswith(
        "application/vnd.mapbox-vector-tile"
    )

    published = await api.post(
        f"/api/v1/analytics/dashboards/{dashboard['id']}/publish", headers=headers
    )
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "published"

    public = await api.get(
        f"/api/v1/public/analytics/dashboards/{dashboard['slug']}",
        headers={"host": "acme.localhost"},
    )
    assert public.status_code == 200, public.text
    public_widget = public.json()["widgets"][0]
    assert public_widget["type"] == "map"
    assert public_widget["width"] == 12
    assert public_widget["map"]["analysis"]["classification"]["classes"]
    assert "error" not in public_widget


async def test_map_widget_filters_validation_and_exports(
    api, owner_db, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    public_dataset = await seed(api, token, slug="mapa-filtros", visibility="public")
    internal_dataset = await seed(api, token, slug="mapa-privado", visibility="internal")
    headers = tenant_headers(token)

    private_dashboard = await create_dashboard(
        api, token, visibility="public", slug="mapa-privado-prueba"
    )
    rejected = await add_map_widget(
        api, token, private_dashboard["id"], internal_dataset["id"]
    )
    assert rejected.status_code == 422
    assert "público" in rejected.json()["detail"]

    invalid_theme = await add_map_widget(
        api,
        token,
        private_dashboard["id"],
        public_dataset["id"],
        config={**MAP_CONFIG, "theme": {**MAP_THEME, "field": "correo"}},
    )
    assert invalid_theme.status_code == 422

    invalid_view = await add_map_widget(
        api,
        token,
        private_dashboard["id"],
        public_dataset["id"],
        config={
            **MAP_CONFIG,
            "view": {**MAP_CONFIG["view"], "bbox": [10, 10, 0, 0]},
        },
    )
    assert invalid_view.status_code == 422

    extra_key = await add_map_widget(
        api,
        token,
        private_dashboard["id"],
        public_dataset["id"],
        config={**MAP_CONFIG, "extra": True},
    )
    assert extra_key.status_code == 422

    filtered_dashboard = await create_dashboard(
        api,
        token,
        visibility="public",
        slug="mapa-con-filtro",
        filters=["categoria:eq:urbano"],
    )
    created = await add_map_widget(
        api, token, filtered_dashboard["id"], public_dataset["id"]
    )
    assert created.status_code == 201, created.text
    data = await api.get(
        f"/api/v1/analytics/dashboards/{filtered_dashboard['id']}/data",
        headers=headers,
    )
    assert data.status_code == 200, data.text
    widget = data.json()["widgets"][0]
    assert widget["map"]["analysis"]["stats"]["count"] == 3
    assert "filter=categoria%3Aeq%3Aurbano" in widget["map"]["tiles_url"]

    preview = await api.post(
        "/api/v1/analytics/preview",
        headers=headers,
        json={
            "dataset_id": public_dataset["id"],
            "type": "map",
            "config": MAP_CONFIG,
            "filters": ["categoria:eq:rural"],
        },
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["type"] == "map"
    assert preview.json()["width"] == 12
    assert preview.json()["map"]["analysis"]["stats"]["count"] == 3
    assert preview.json()["widget_id"] is None

    export = await api.post(
        f"/api/v1/analytics/dashboards/{filtered_dashboard['id']}/exports",
        headers=headers,
        json={"format": "csv"},
    )
    assert export.status_code == 200, export.text
    assert export.json()["status"] == "ready"
    download = await api.get(
        f"/api/v1/analytics/exports/{export.json()['id']}/download", headers=headers
    )
    assert download.status_code == 200
    assert b"Mapa de habitantes" not in download.content

    pdf_export = await api.post(
        f"/api/v1/analytics/dashboards/{filtered_dashboard['id']}/exports",
        headers=headers,
        json={"format": "pdf"},
    )
    assert pdf_export.status_code == 200, pdf_export.text
    assert pdf_export.json()["status"] == "ready"
    pdf_download = await api.get(
        f"/api/v1/analytics/exports/{pdf_export.json()['id']}/download",
        headers=headers,
    )
    assert pdf_download.status_code == 200
    assert pdf_download.content.startswith(b"%PDF-1.4")
    assert b"Mapa tem" in pdf_download.content
    assert b"Conteo de puntos" in pdf_download.content or b"Count" in pdf_download.content


async def test_map_widget_with_derived_theme_uses_explorer_tiles(
    api, owner_db, settings, tenant
) -> None:
    from tests.explorer.test_explorer_tiles import seed_advanced

    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed_advanced(api, token, slug="mapa-derivado")
    dashboard = await create_dashboard(api, token, visibility="public", slug="mapa-derivado")
    theme = {
        "v": 1,
        "kind": "graduated",
        "field": {"k": "ratio", "a": "casos", "b": "poblacion"},
        "method": "equal",
        "classes": 2,
        "palette": "seq:blues",
    }
    config = {**MAP_CONFIG, "theme": theme}
    created = await add_map_widget(api, token, dashboard["id"], dataset["id"], config=config)
    assert created.status_code == 201, created.text
    headers = tenant_headers(token)
    data = await api.get(
        f"/api/v1/analytics/dashboards/{dashboard['id']}/data", headers=headers
    )
    assert data.status_code == 200, data.text
    widget = data.json()["widgets"][0]
    map_payload = widget["map"]
    assert map_payload["tiles_url"].startswith(
        f"/api/v1/public/explorer/datasets/{dataset['id']}/tiles/{{z}}/{{x}}/{{y}}?spec="
    )
    assert map_payload["analysis"]["resolved"][0]["property"] == "__d0"
    tiles = await api.get(
        map_payload["tiles_url"]
        .replace("{z}", "8")
        .replace("{x}", "75")
        .replace("{y}", "124"),
        headers={"host": "acme.localhost"},
    )
    assert tiles.status_code == 200, tiles.text
    assert b"__d0" in tiles.content


async def test_map_widget_description_and_grid_validation(
    api, owner_db, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed(api, token, slug="mapa-descripcion", visibility="public")
    dashboard = await create_dashboard(
        api, token, visibility="public", slug="mapa-descripcion"
    )
    headers = tenant_headers(token)
    description = "La concentración al norte explica el crecimiento de solicitudes."

    created = await add_map_widget(
        api,
        token,
        dashboard["id"],
        dataset["id"],
        description=description,
        config={
            **MAP_CONFIG,
            "view": {**MAP_CONFIG["view"], "grid_m": 1000},
        },
    )
    assert created.status_code == 201, created.text
    widget = created.json()
    assert widget["description"] == description
    assert widget["config"]["view"]["grid_m"] == 1000.0

    data = await api.get(
        f"/api/v1/analytics/dashboards/{dashboard['id']}/data", headers=headers
    )
    assert data.status_code == 200, data.text
    payload = data.json()["widgets"][0]
    assert payload["description"] == description
    assert payload["map"]["view"]["grid_m"] == 1000.0

    updated = await api.patch(
        f"/api/v1/analytics/widgets/{widget['id']}",
        headers=headers,
        json={"description": "Descripción actualizada del fenómeno."},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["description"] == "Descripción actualizada del fenómeno."

    published = await api.post(
        f"/api/v1/analytics/dashboards/{dashboard['id']}/publish", headers=headers
    )
    assert published.status_code == 200, published.text
    public = await api.get(
        f"/api/v1/public/analytics/dashboards/{dashboard['slug']}",
        headers={"host": "acme.localhost"},
    )
    assert public.status_code == 200, public.text
    assert (
        public.json()["widgets"][0]["description"]
        == "Descripción actualizada del fenómeno."
    )

    pdf_export = await api.post(
        f"/api/v1/analytics/dashboards/{dashboard['id']}/exports",
        headers=headers,
        json={"format": "pdf"},
    )
    assert pdf_export.status_code == 200, pdf_export.text
    pdf_download = await api.get(
        f"/api/v1/analytics/exports/{pdf_export.json()['id']}/download",
        headers=headers,
    )
    assert pdf_download.status_code == 200
    assert b"actualizada del fen" in pdf_download.content

    invalid_grid = await add_map_widget(
        api,
        token,
        dashboard["id"],
        dataset["id"],
        config={**MAP_CONFIG, "view": {**MAP_CONFIG["view"], "grid_m": 5}},
    )
    assert invalid_grid.status_code == 422
    no_legend = await add_map_widget(
        api,
        token,
        dashboard["id"],
        dataset["id"],
        config={**MAP_CONFIG, "view": {**MAP_CONFIG["view"], "legend": False}},
    )
    assert no_legend.status_code == 422


async def test_map_widget_invert_flags_colors(
    api, owner_db, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed(api, token, slug="mapa-invertido", visibility="public")
    dashboard = await create_dashboard(
        api, token, visibility="public", slug="mapa-invertido"
    )
    headers = tenant_headers(token)
    theme = {**MAP_THEME, "invert": True}
    created = await add_map_widget(
        api, token, dashboard["id"], dataset["id"], config={**MAP_CONFIG, "theme": theme}
    )
    assert created.status_code == 201, created.text
    assert created.json()["config"]["theme"]["invert"] is True
    data = await api.get(
        f"/api/v1/analytics/dashboards/{dashboard['id']}/data", headers=headers
    )
    assert data.status_code == 200, data.text
    widget = data.json()["widgets"][0]
    classes = widget["map"]["analysis"]["classification"]["classes"]
    assert classes[0]["color"] != classes[-1]["color"]
    assert widget["map"]["analysis"]["spec"]["invert"] is True
