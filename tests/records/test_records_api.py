from __future__ import annotations

import copy
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError

from nexo.records.infrastructure.models import RecordRevisionModel
from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database
from nexo.tenancy.infrastructure.models import RoleModel
from tests.organization.helpers import create_admin, create_member, mint_token, tenant_headers
from tests.records.helpers import BASE_SCHEMA, create_record, publish_dataset

POINT = {"type": "Point", "coordinates": [-74.1, 4.6]}


async def test_record_lifecycle_and_revisions(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="predios")
    headers = tenant_headers(token)
    record = await create_record(
        api, token, dataset["id"], codigo="P-1", nombre="Predio Uno", geometry=POINT
    )
    assert record["revision"] == 1
    assert record["geometry"]["type"] == "Point"
    assert record["attributes"]["habitantes"] == 100

    listing = await api.get(f"/api/v1/catalog/datasets/{dataset['id']}/records", headers=headers)
    assert listing.status_code == 200
    assert listing.json()["items"][0]["id"] == record["id"]

    updated = await api.patch(
        f"/api/v1/records/{record['id']}",
        headers=headers,
        json={
            "attributes": {
                **record["attributes"],
                "nombre": "Predio Uno actualizado",
                "habitantes": 120,
            },
            "geometry": POINT,
            "expected_revision": 1,
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["revision"] == 2

    conflict = await api.patch(
        f"/api/v1/records/{record['id']}",
        headers=headers,
        json={
            "attributes": {**record["attributes"], "nombre": "Otro"},
            "geometry": None,
            "expected_revision": 1,
        },
    )
    assert conflict.status_code == 409

    history = await api.get(f"/api/v1/records/{record['id']}/revisions", headers=headers)
    assert history.status_code == 200
    operations = [item["operation"] for item in history.json()]
    assert operations == ["update", "insert"]
    assert history.json()[0]["before"]["attributes"]["nombre"] == "Predio Uno"

    deleted = await api.delete(
        f"/api/v1/records/{record['id']}?expected_revision=2", headers=headers
    )
    assert deleted.status_code == 200
    assert deleted.json()["is_deleted"] is True

    empty = await api.get(f"/api/v1/catalog/datasets/{dataset['id']}/records", headers=headers)
    assert empty.json()["items"] == []
    history = await api.get(f"/api/v1/records/{record['id']}/revisions", headers=headers)
    assert [item["operation"] for item in history.json()] == ["delete", "update", "insert"]


async def test_validation_errors(api: AsyncClient, owner_db: Database, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="validacion")
    headers = tenant_headers(token)
    base = {
        "codigo": "A-1",
        "nombre": "A",
        "habitantes": 10,
        "categoria": "urbano",
        "documento": "D",
        "fecha": "2024-01-01",
    }

    missing = await api.post(
        f"/api/v1/catalog/datasets/{dataset['id']}/records",
        headers=headers,
        json={"attributes": {"nombre": "Sin código"}},
    )
    assert missing.status_code == 422
    assert any(error["field"] == "codigo" for error in missing.json()["errors"])

    wrong_type = await api.post(
        f"/api/v1/catalog/datasets/{dataset['id']}/records",
        headers=headers,
        json={"attributes": {**base, "habitantes": "muchos"}},
    )
    assert wrong_type.status_code == 422
    assert any(error["field"] == "habitantes" for error in wrong_type.json()["errors"])

    unknown = await api.post(
        f"/api/v1/catalog/datasets/{dataset['id']}/records",
        headers=headers,
        json={"attributes": {**base, "inventado": 1}},
    )
    assert unknown.status_code == 422
    assert any(error["field"] == "inventado" for error in unknown.json()["errors"])

    bad_option = await api.post(
        f"/api/v1/catalog/datasets/{dataset['id']}/records",
        headers=headers,
        json={"attributes": {**base, "categoria": "otra"}},
    )
    assert bad_option.status_code == 422

    bad_rule = await api.post(
        f"/api/v1/catalog/datasets/{dataset['id']}/records",
        headers=headers,
        json={"attributes": {**base, "habitantes": -5}},
    )
    assert bad_rule.status_code == 422


async def test_upsert_and_duplicate(api: AsyncClient, owner_db: Database, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="upsert")
    first = await create_record(api, token, dataset["id"], codigo="U-1", habitantes=10)
    second = await create_record(api, token, dataset["id"], codigo="U-1", habitantes=20)
    assert second["id"] == first["id"]
    assert second["revision"] == 2
    listing = await api.get(
        f"/api/v1/catalog/datasets/{dataset['id']}/records?include_total=true",
        headers=tenant_headers(token),
    )
    assert listing.json()["total"] == 1

    insert_only = copy.deepcopy(BASE_SCHEMA)
    insert_only["upsert_mode"] = "insert_only"
    dataset2 = await publish_dataset(api, token, slug="insert-only", schema=insert_only)
    await create_record(api, token, dataset2["id"], codigo="I-1")
    duplicate = await api.post(
        f"/api/v1/catalog/datasets/{dataset2['id']}/records",
        headers=tenant_headers(token),
        json={
            "attributes": {
                "codigo": "I-1",
                "nombre": "Duplicado",
                "habitantes": 10,
                "categoria": "urbano",
                "documento": "D",
                "fecha": "2024-01-01",
            }
        },
    )
    assert duplicate.status_code == 409


async def test_query_filters_sort_cursor_and_injection(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="consulta")
    for code, name, people, category, date in (
        ("Q-1", "Predio Norte", 50, "urbano", "2024-01-01"),
        ("Q-2", "Predio Centro", 150, "rural", "2024-02-01"),
        ("Q-3", "Predio Sur", 250, "urbano", "2024-03-01"),
    ):
        await create_record(
            api,
            token,
            dataset["id"],
            codigo=code,
            nombre=name,
            habitantes=people,
            categoria=category,
            fecha=date,
        )
    headers = tenant_headers(token)
    base = f"/api/v1/catalog/datasets/{dataset['id']}/records"

    filtered = await api.get(f"{base}?filter=habitantes:gte:100", headers=headers)
    assert filtered.status_code == 200, filtered.text
    assert len(filtered.json()["items"]) == 2

    rural = await api.get(f"{base}?filter=categoria:eq:rural", headers=headers)
    assert [item["attributes"]["codigo"] for item in rural.json()["items"]] == ["Q-2"]

    unknown = await api.get(f"{base}?filter=no_existe:eq:1", headers=headers)
    assert unknown.status_code == 422

    injection = await api.get(f"{base}?filter=codigo:eq:%27%20OR%20%271%27=%271", headers=headers)
    assert injection.status_code == 200
    assert injection.json()["items"] == []

    sorted_page = await api.get(f"{base}?sort=habitantes:desc&limit=2", headers=headers)
    assert [item["attributes"]["habitantes"] for item in sorted_page.json()["items"]] == [
        250,
        150,
    ]
    assert sorted_page.json()["next_cursor"]

    next_page = await api.get(
        f"{base}?sort=habitantes:desc&limit=2&cursor={sorted_page.json()['next_cursor']}",
        headers=headers,
    )
    assert [item["attributes"]["habitantes"] for item in next_page.json()["items"]] == [50]

    dated = await api.get(f"{base}?sort=fecha:desc&limit=2", headers=headers)
    assert [item["attributes"]["codigo"] for item in dated.json()["items"]] == ["Q-3", "Q-2"]
    dated_next = await api.get(
        f"{base}?sort=fecha:desc&limit=2&cursor={dated.json()['next_cursor']}",
        headers=headers,
    )
    assert [item["attributes"]["codigo"] for item in dated_next.json()["items"]] == ["Q-1"]

    bad_sort = await api.get(f"{base}?sort=documento:asc", headers=headers)
    assert bad_sort.status_code == 422

    bad_cursor = await api.get(f"{base}?cursor=no-es-un-cursor", headers=headers)
    assert bad_cursor.status_code == 400

    total = await api.get(f"{base}?include_total=true", headers=headers)
    assert total.json()["total"] == 3


async def test_search_and_bbox(api: AsyncClient, owner_db: Database, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="busqueda")
    await create_record(
        api,
        token,
        dataset["id"],
        codigo="S-1",
        nombre="Predio Norte",
        geometry={"type": "Point", "coordinates": [-74.1, 4.6]},
    )
    await create_record(
        api,
        token,
        dataset["id"],
        codigo="S-2",
        nombre="Predio Sur",
        geometry={"type": "Point", "coordinates": [-75.5, 5.5]},
    )
    headers = tenant_headers(token)
    base = f"/api/v1/catalog/datasets/{dataset['id']}/records"

    search = await api.get(f"{base}?q=predio", headers=headers)
    assert len(search.json()["items"]) == 2
    assert (await api.get(f"{base}?q=zzzz", headers=headers)).json()["items"] == []

    bbox = await api.get(f"{base}?bbox=-74.5,3.5,-73.5,5.0", headers=headers)
    assert [item["attributes"]["codigo"] for item in bbox.json()["items"]] == ["S-1"]
    assert (await api.get(f"{base}?bbox=1,2,3", headers=headers)).status_code == 422


async def test_relation_validation(api: AsyncClient, owner_db: Database, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    target = await publish_dataset(api, token, slug="destino-rel")
    target_record = await create_record(api, token, target["id"], codigo="T-1")
    relation_schema = {
        "fields": [
            {
                "name": "codigo",
                "label": "Código",
                "type": "string",
                "required": True,
                "is_public": True,
            },
            {
                "name": "destino",
                "label": "Destino",
                "type": "relation",
                "relation": {
                    "dataset_id": target["id"],
                    "display_field": "nombre",
                    "allow_multiple": False,
                },
            },
        ],
        "unique_key": ["codigo"],
        "upsert_mode": "insert_only",
    }
    source = await publish_dataset(api, token, slug="origen-rel", schema=relation_schema)
    headers = tenant_headers(token)
    valid = await api.post(
        f"/api/v1/catalog/datasets/{source['id']}/records",
        headers=headers,
        json={"attributes": {"codigo": "O-1", "destino": target_record["id"]}},
    )
    assert valid.status_code == 201, valid.text

    invalid = await api.post(
        f"/api/v1/catalog/datasets/{source['id']}/records",
        headers=headers,
        json={"attributes": {"codigo": "O-2", "destino": str(uuid4())}},
    )
    assert invalid.status_code == 422
    assert any(error["code"] == "relation_not_found" for error in invalid.json()["errors"])


async def test_export_csv_geojson_and_masking(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="exportable", visibility="public")
    await create_record(
        api,
        token,
        dataset["id"],
        codigo="E-1",
        nombre="Export Uno",
        documento="SECRETO-1",
        geometry=POINT,
    )
    headers = tenant_headers(token)
    csv_response = await api.get(
        f"/api/v1/catalog/datasets/{dataset['id']}/records/export?format=csv",
        headers=headers,
    )
    assert csv_response.status_code == 200
    assert "SECRETO-1" in csv_response.text
    assert "Código" in csv_response.text

    geojson = await api.get(
        f"/api/v1/catalog/datasets/{dataset['id']}/records/export?format=geojson",
        headers=headers,
    )
    assert geojson.status_code == 200
    assert geojson.json()["features"][0]["properties"]["documento"] == "SECRETO-1"

    public_csv = await api.get(
        f"/api/v1/catalog/datasets/{dataset['id']}/records/export?format=csv&public_only=true",
        headers=headers,
    )
    assert "SECRETO-1" not in public_csv.text
    assert "Documento" not in public_csv.text

    public_geojson = await api.get(
        f"/api/v1/catalog/datasets/{dataset['id']}/records/export?format=geojson&public_only=true",
        headers=headers,
    )
    properties = public_geojson.json()["features"][0]["properties"]
    assert "documento" not in properties
    assert properties["codigo"] == "E-1"

    private = await publish_dataset(api, token, slug="no-publica", visibility="private")
    forbidden = await api.get(
        f"/api/v1/catalog/datasets/{private['id']}/records/export?public_only=true",
        headers=headers,
    )
    assert forbidden.status_code == 403


async def test_acl_hides_records(api: AsyncClient, owner_db: Database, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="restringido")
    await create_record(api, token, dataset["id"], codigo="R-1")
    viewer, viewer_membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="viewer.records@acme.example.org",
        role_key="viewer",
    )
    viewer_token = await mint_token(
        owner_db, settings, tenant_id=tenant.id, user=viewer, membership=viewer_membership
    )
    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        viewer_role = (
            await session.execute(
                select(RoleModel).where(RoleModel.tenant_id == tenant.id, RoleModel.key == "viewer")
            )
        ).scalar_one()
    await api.put(
        f"/api/v1/organization/datasets/{dataset['id']}/acl",
        headers=tenant_headers(token),
        json={
            "principal_type": "role",
            "principal_id": str(viewer_role.id),
            "can_read": False,
            "can_write": False,
            "can_approve": False,
        },
    )
    hidden = await api.get(
        f"/api/v1/catalog/datasets/{dataset['id']}/records",
        headers=tenant_headers(viewer_token),
    )
    assert hidden.status_code == 404


async def test_revisions_are_append_only(
    api: AsyncClient, owner_db: Database, settings, tenant, app_db: Database
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="revisiones")
    record = await create_record(api, token, dataset["id"], codigo="V-1")
    with pytest.raises(DBAPIError):
        async with app_db.session(
            RequestContext(tenant_id=tenant.id, user_id=record["id"])
        ) as session:
            await session.execute(update(RecordRevisionModel).values(operation="hacked"))
            await session.flush()


async def test_3d_geometry_is_stored_and_dimension_mismatch_is_rejected(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    schema = copy.deepcopy(BASE_SCHEMA)
    schema["fields"][-1]["dimension"] = "3d"
    dataset = await publish_dataset(api, token, slug="predios-3d", schema=schema)
    headers = tenant_headers(token)
    point_3d = {"type": "Point", "coordinates": [-74.1, 4.6, 2550.4]}

    created = await api.post(
        f"/api/v1/catalog/datasets/{dataset['id']}/records",
        headers=headers,
        json={
            "attributes": {
                "codigo": "P-3D",
                "nombre": "Predio 3D",
                "habitantes": 10,
                "categoria": "urbano",
                "documento": "DOC-3D",
                "fecha": "2024-01-15",
            },
            "geometry": point_3d,
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["geometry"]["coordinates"] == point_3d["coordinates"]

    mismatch = await api.post(
        f"/api/v1/catalog/datasets/{dataset['id']}/records",
        headers=headers,
        json={
            "attributes": {
                "codigo": "P-2D",
                "nombre": "Predio 2D",
                "habitantes": 10,
                "categoria": "urbano",
                "documento": "DOC-2D",
                "fecha": "2024-01-15",
            },
            "geometry": {"type": "Point", "coordinates": [-74.1, 4.6]},
        },
    )
    assert mismatch.status_code == 422
    assert "geometry_dimension" in mismatch.text
