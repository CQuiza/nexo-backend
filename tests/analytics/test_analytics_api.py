from __future__ import annotations

from typing import Any

from httpx import AsyncClient
from sqlalchemy import func, select

from nexo.analytics.infrastructure.models import DashboardCacheModel
from nexo.governance.infrastructure.repositories import GovernanceRepository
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
        },
        {"name": "categoria", "label": "Categoría", "type": "string", "is_public": True},
        {"name": "habitantes", "label": "Habitantes", "type": "integer", "is_public": True},
        {"name": "fecha", "label": "Fecha", "type": "date", "is_public": True},
        {"name": "documento", "label": "Documento", "type": "string", "is_public": False},
    ],
    "unique_key": ["codigo"],
    "upsert_mode": "upsert",
}

ROWS = [
    ("A-1", "urbano", 100, "2024-01-15"),
    ("A-2", "urbano", 200, "2024-02-15"),
    ("A-3", "urbano", 300, "2024-02-20"),
    ("A-4", "rural", 400, "2024-03-10"),
]


async def seed(api: AsyncClient, token: str, *, visibility: str = "public") -> dict:
    dataset = await publish_dataset(
        api, token, slug=f"analitica-{visibility}", schema=SCHEMA, visibility=visibility
    )
    for codigo, categoria, habitantes, fecha in ROWS:
        response = await api.post(
            f"/api/v1/catalog/datasets/{dataset['id']}/records",
            headers=tenant_headers(token),
            json={
                "attributes": {
                    "codigo": codigo,
                    "categoria": categoria,
                    "habitantes": habitantes,
                    "fecha": fecha,
                    "documento": f"DOC-{codigo}",
                }
            },
        )
        assert response.status_code == 201, response.text
    return dataset


async def create_dashboard(
    api: AsyncClient, token: str, *, visibility: str = "private", slug: str | None = None
) -> dict:
    response = await api.post(
        "/api/v1/analytics/dashboards",
        headers=tenant_headers(token),
        json={
            "slug": slug or f"tablero-{visibility}",
            "title": "Tablero de prueba",
            "description": "Indicadores de habitantes",
            "visibility": visibility,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def add_widget(
    api: AsyncClient,
    token: str,
    dashboard_id: str,
    *,
    widget_type: str,
    title: str,
    dataset_id: str,
    config: dict,
) -> Any:
    return await api.post(
        f"/api/v1/analytics/dashboards/{dashboard_id}/widgets",
        headers=tenant_headers(token),
        json={
            "type": widget_type,
            "title": title,
            "dataset_id": dataset_id,
            "config": config,
        },
    )


async def test_dashboard_widgets_data_cache_and_exports(
    api: AsyncClient, owner_db, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed(api, token)
    dashboard = await create_dashboard(api, token, visibility="private")
    headers = tenant_headers(token)

    widgets = [
        ("kpi", "Total habitantes", {"aggregation": "sum", "field": "habitantes"}),
        ("bar", "Por categoría", {"aggregation": "count", "group_by": "categoria"}),
        (
            "line",
            "Evolución",
            {"aggregation": "sum", "field": "habitantes", "group_by": "fecha", "bucket": "month"},
        ),
        ("pie", "Distribución", {"aggregation": "count", "group_by": "categoria"}),
        (
            "table",
            "Detalle",
            {"columns": ["codigo", "categoria", "habitantes"], "limit": 20},
        ),
    ]
    for widget_type, title, config in widgets:
        response = await add_widget(
            api,
            token,
            dashboard["id"],
            widget_type=widget_type,
            title=title,
            dataset_id=dataset["id"],
            config=config,
        )
        assert response.status_code == 201, response.text

    data = await api.get(f"/api/v1/analytics/dashboards/{dashboard['id']}/data", headers=headers)
    assert data.status_code == 200, data.text
    payload = data.json()
    by_type = {item["type"]: item for item in payload["widgets"]}
    assert by_type["kpi"]["value"] == 1000
    assert {item["label"]: item["value"] for item in by_type["bar"]["data"]} == {
        "urbano": 3,
        "rural": 1,
    }
    assert by_type["line"]["data"]
    assert sum(item["value"] for item in by_type["pie"]["data"]) == 4
    assert by_type["table"]["total"] == 4
    assert set(by_type["table"]["columns"]) == {"codigo", "categoria", "habitantes"}

    cached = await api.get(f"/api/v1/analytics/dashboards/{dashboard['id']}/data", headers=headers)
    assert all(item["cached"] for item in cached.json()["widgets"])

    filtered = await api.get(
        f"/api/v1/analytics/dashboards/{dashboard['id']}/data",
        headers=headers,
        params={"filter": "categoria:eq:urbano"},
    )
    assert filtered.status_code == 200
    filtered_types = {item["type"]: item for item in filtered.json()["widgets"]}
    assert filtered_types["kpi"]["value"] == 600

    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        cached_rows = (
            await session.execute(select(func.count()).select_from(DashboardCacheModel))
        ).scalar_one()
        assert cached_rows > 0
        await GovernanceRepository(session).invalidate_analytics_cache(tenant.id, dataset["id"])

    after = await api.get(f"/api/v1/analytics/dashboards/{dashboard['id']}/data", headers=headers)
    assert any(not item["cached"] for item in after.json()["widgets"])

    csv_export = await api.post(
        f"/api/v1/analytics/dashboards/{dashboard['id']}/exports",
        headers=headers,
        json={"format": "csv"},
    )
    assert csv_export.status_code == 200, csv_export.text
    job = csv_export.json()
    assert job["status"] == "ready"
    download = await api.get(f"/api/v1/analytics/exports/{job['id']}/download", headers=headers)
    assert download.status_code == 200
    assert b"widget" in download.content

    pdf_export = await api.post(
        f"/api/v1/analytics/dashboards/{dashboard['id']}/exports",
        headers=headers,
        json={"format": "pdf"},
    )
    assert pdf_export.status_code == 200, pdf_export.text
    pdf_download = await api.get(
        f"/api/v1/analytics/exports/{pdf_export.json()['id']}/download", headers=headers
    )
    assert pdf_download.status_code == 200
    assert pdf_download.content.startswith(b"%PDF-1.4")


async def test_public_dashboard_and_restricted_fields(
    api: AsyncClient, owner_db, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await seed(api, token, visibility="public")
    dashboard = await create_dashboard(api, token, visibility="public")
    headers = tenant_headers(token)
    for widget_type, title, config in [
        ("kpi", "Total", {"aggregation": "count"}),
        ("bar", "Por categoría", {"aggregation": "count", "group_by": "categoria"}),
        (
            "table",
            "Detalle público",
            {"columns": ["codigo", "categoria", "habitantes"]},
        ),
    ]:
        response = await add_widget(
            api,
            token,
            dashboard["id"],
            widget_type=widget_type,
            title=title,
            dataset_id=dataset["id"],
            config=config,
        )
        assert response.status_code == 201, response.text

    restricted = await add_widget(
        api,
        token,
        dashboard["id"],
        widget_type="kpi",
        title="Restringido",
        dataset_id=dataset["id"],
        config={"aggregation": "count_distinct", "field": "documento"},
    )
    assert restricted.status_code == 422

    masked_filter = await api.post(
        "/api/v1/analytics/preview",
        headers=headers,
        json={
            "dataset_id": dataset["id"],
            "type": "kpi",
            "config": {"aggregation": "count", "filters": ["documento:eq:DOC-A-1"]},
        },
    )
    assert masked_filter.status_code == 422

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
    assert len(public.json()["widgets"]) == 3
    assert all("error" not in item for item in public.json()["widgets"])

    private_dataset = await seed(api, token, visibility="private")
    private_dashboard = await create_dashboard(
        api, token, visibility="public", slug="tablero-privado-bloqueado"
    )
    await add_widget(
        api,
        token,
        private_dashboard["id"],
        widget_type="kpi",
        title="Privado",
        dataset_id=private_dataset["id"],
        config={"aggregation": "count"},
    )
    blocked = await api.post(
        f"/api/v1/analytics/dashboards/{private_dashboard['id']}/publish",
        headers=headers,
    )
    assert blocked.status_code == 409
