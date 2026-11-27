from __future__ import annotations

from typing import Any

from httpx import AsyncClient

from tests.organization.helpers import tenant_headers

BASE_SCHEMA: dict[str, Any] = {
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
        {
            "name": "habitantes",
            "label": "Habitantes",
            "type": "integer",
            "is_public": True,
            "filterable": True,
            "sortable": True,
            "validation": {"min": 0},
        },
        {
            "name": "categoria",
            "label": "Categoría",
            "type": "select",
            "is_public": True,
            "filterable": True,
            "options": [
                {"value": "urbano", "label": "Urbano"},
                {"value": "rural", "label": "Rural"},
            ],
        },
        {
            "name": "documento",
            "label": "Documento",
            "type": "string",
            "is_public": False,
        },
        {
            "name": "fecha",
            "label": "Fecha",
            "type": "date",
            "is_public": True,
            "sortable": True,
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
    "evolution": {},
}


async def publish_dataset(
    api: AsyncClient,
    token: str,
    *,
    slug: str,
    schema: dict[str, Any] | None = None,
    visibility: str = "internal",
    dependency_id: str | None = None,
    domain: str = "acme.localhost",
) -> dict[str, Any]:
    headers = tenant_headers(token, domain=domain)
    created = await api.post(
        "/api/v1/catalog/datasets",
        headers=headers,
        json={
            "slug": slug,
            "name": slug.title(),
            "description": "Dataset de registros",
            "visibility": visibility,
            "dependency_id": dependency_id,
        },
    )
    assert created.status_code == 200, created.text
    dataset = created.json()["dataset"]
    draft = created.json()["draft_version"]
    saved = await api.put(
        f"/api/v1/catalog/versions/{draft['id']}/schema",
        headers=headers,
        json={"schema": schema or BASE_SCHEMA},
    )
    assert saved.status_code == 200, saved.text
    published = await api.post(f"/api/v1/catalog/versions/{draft['id']}/publish", headers=headers)
    assert published.status_code == 200, published.text
    return dataset


async def create_record(
    api: AsyncClient,
    token: str,
    dataset_id: str,
    *,
    codigo: str,
    nombre: str = "Registro",
    habitantes: int = 100,
    categoria: str = "urbano",
    documento: str = "DOC-1",
    fecha: str = "2024-01-15",
    geometry: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    attributes: dict[str, Any] = {
        "codigo": codigo,
        "nombre": nombre,
        "habitantes": habitantes,
        "categoria": categoria,
        "documento": documento,
        "fecha": fecha,
        **(extra or {}),
    }
    response = await api.post(
        f"/api/v1/catalog/datasets/{dataset_id}/records",
        headers=tenant_headers(token),
        json={"attributes": attributes, "geometry": geometry},
    )
    assert response.status_code == 201, response.text
    return response.json()
