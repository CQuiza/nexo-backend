from __future__ import annotations

from uuid import UUID

from httpx import AsyncClient
from sqlalchemy import select

from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database
from nexo.tenancy.infrastructure.models import RoleModel
from tests.catalog.test_schema_unit import VALID_SCHEMA
from tests.organization.helpers import (
    create_admin,
    create_member,
    mint_token,
    tenant_headers,
)


async def _create_dataset(
    api: AsyncClient,
    headers: dict[str, str],
    *,
    slug: str,
    visibility: str = "internal",
    dependency_id: UUID | None = None,
) -> dict:
    response = await api.post(
        "/api/v1/catalog/datasets",
        headers=headers,
        json={
            "slug": slug,
            "name": slug.title(),
            "description": "Dataset de prueba",
            "visibility": visibility,
            "dependency_id": str(dependency_id) if dependency_id else None,
            "tags": ["prueba"],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_dataset_lifecycle_and_immutability(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    headers = tenant_headers(token)
    created = await _create_dataset(api, headers, slug="predios")
    dataset_id = created["dataset"]["id"]
    draft = created["draft_version"]
    assert draft["version_number"] == 1
    assert draft["status"] == "draft"

    saved = await api.put(
        f"/api/v1/catalog/versions/{draft['id']}/schema",
        headers=headers,
        json={"schema": VALID_SCHEMA},
    )
    assert saved.status_code == 200, saved.text
    assert {field["name"] for field in saved.json()["fields"]} == {
        "codigo",
        "nombre",
        "habitantes",
        "categoria",
        "fecha",
    }
    assert saved.json()["version"]["schema_hash"]

    invalid = await api.put(
        f"/api/v1/catalog/versions/{draft['id']}/schema",
        headers=headers,
        json={"schema": {"fields": [{"name": "MAL", "type": "nope"}]}},
    )
    assert invalid.status_code == 422
    detail = await api.get(f"/api/v1/catalog/datasets/{dataset_id}", headers=headers)
    assert len(detail.json()["fields"]) == 5

    published = await api.post(f"/api/v1/catalog/versions/{draft['id']}/publish", headers=headers)
    assert published.status_code == 200, published.text
    body = published.json()
    assert body["published"]["status"] == "published"
    assert body["published"]["version_number"] == 1
    assert body["draft"] is None

    immutable = await api.put(
        f"/api/v1/catalog/versions/{draft['id']}/schema",
        headers=headers,
        json={"schema": VALID_SCHEMA},
    )
    assert immutable.status_code == 409

    new_draft = await api.post(f"/api/v1/catalog/datasets/{dataset_id}/versions", headers=headers)
    assert new_draft.status_code == 201
    assert new_draft.json()["version_number"] == 2
    assert new_draft.json()["base_version_id"] == draft["id"]
    assert new_draft.json()["schema"]["fields"][0]["name"] == "codigo"

    listing = await api.get("/api/v1/catalog/datasets", headers=headers)
    assert listing.status_code == 200
    item = next(row for row in listing.json()["items"] if row["dataset"]["id"] == dataset_id)
    assert item["published_version"]["version_number"] == 1
    assert item["draft_version"]["version_number"] == 2
    assert item["field_count"] == 5

    archived = await api.delete(f"/api/v1/catalog/datasets/{dataset_id}", headers=headers)
    assert archived.status_code == 200
    assert archived.json()["status"] == "archived"


async def test_relations_are_validated_and_block_archive(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    headers = tenant_headers(token)
    target = await _create_dataset(api, headers, slug="destino")
    target_draft = target["draft_version"]
    await api.put(
        f"/api/v1/catalog/versions/{target_draft['id']}/schema",
        headers=headers,
        json={"schema": VALID_SCHEMA},
    )
    await api.post(f"/api/v1/catalog/versions/{target_draft['id']}/publish", headers=headers)

    source = await _create_dataset(api, headers, slug="origen")
    source_draft = source["draft_version"]
    relation_schema = {
        "fields": [
            {
                "name": "codigo",
                "label": "Código",
                "type": "string",
                "required": True,
            },
            {
                "name": "destino",
                "label": "Destino",
                "type": "relation",
                "relation": {
                    "dataset_id": target["dataset"]["id"],
                    "display_field": "no_existe",
                    "allow_multiple": False,
                },
            },
        ],
        "unique_key": ["codigo"],
    }
    invalid = await api.put(
        f"/api/v1/catalog/versions/{source_draft['id']}/schema",
        headers=headers,
        json={"schema": relation_schema},
    )
    assert invalid.status_code == 422
    assert "display" in invalid.text or "destino" in invalid.text

    relation_schema["fields"][1]["relation"]["display_field"] = "nombre"
    valid = await api.put(
        f"/api/v1/catalog/versions/{source_draft['id']}/schema",
        headers=headers,
        json={"schema": relation_schema},
    )
    assert valid.status_code == 200, valid.text

    blocked = await api.delete(
        f"/api/v1/catalog/datasets/{target['dataset']['id']}", headers=headers
    )
    assert blocked.status_code == 409


async def test_public_view_hides_restricted_fields(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    headers = tenant_headers(token)
    created = await _create_dataset(api, headers, slug="publico", visibility="public")
    draft = created["draft_version"]
    schema = {
        "fields": [
            {
                "name": "codigo",
                "label": "Código",
                "type": "string",
                "required": True,
                "is_public": True,
            },
            {"name": "nombre", "label": "Nombre", "type": "string", "is_public": True},
            {
                "name": "documento",
                "label": "Documento",
                "type": "string",
                "is_public": False,
            },
        ],
        "unique_key": ["codigo"],
    }
    assert (
        await api.put(
            f"/api/v1/catalog/versions/{draft['id']}/schema",
            headers=headers,
            json={"schema": schema},
        )
    ).status_code == 200
    assert (
        await api.post(f"/api/v1/catalog/versions/{draft['id']}/publish", headers=headers)
    ).status_code == 200

    public = await api.get(
        f"/api/v1/public/catalog/{created['dataset']['id']}",
        headers={"host": "acme.localhost"},
    )
    assert public.status_code == 200, public.text
    field_names = [field["name"] for field in public.json()["schema"]["fields"]]
    assert field_names == ["codigo", "nombre"]
    assert "documento" not in field_names

    internal = await _create_dataset(api, headers, slug="privado", visibility="private")
    hidden = await api.get(
        f"/api/v1/public/catalog/{internal['dataset']['id']}",
        headers={"host": "acme.localhost"},
    )
    assert hidden.status_code == 404


async def test_cross_tenant_and_dependency_scope(
    api: AsyncClient, owner_db: Database, settings, tenant, provisioner
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    headers = tenant_headers(token)
    beta = await provisioner("beta", domain="beta.localhost")
    beta_token, _beta_user, _beta_membership = await create_admin(
        owner_db, settings, beta, email="admin@beta.example.org"
    )
    beta_headers = tenant_headers(beta_token, domain="beta.localhost")
    beta_dataset = await _create_dataset(api, beta_headers, slug="beta-datos")

    cross = await api.get(
        f"/api/v1/catalog/datasets/{beta_dataset['dataset']['id']}", headers=headers
    )
    assert cross.status_code == 404
    listing = await api.get("/api/v1/catalog/datasets", headers=headers)
    assert all(item["dataset"]["slug"] != "beta-datos" for item in listing.json()["items"])

    dep_a = (
        await api.post(
            "/api/v1/organization/dependencies",
            headers=headers,
            json={"slug": "dep-a", "name": "Dep A"},
        )
    ).json()
    dep_b = (
        await api.post(
            "/api/v1/organization/dependencies",
            headers=headers,
            json={"slug": "dep-b", "name": "Dep B"},
        )
    ).json()
    editor, editor_membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="editor.cat@acme.example.org",
        role_key="editor",
        dependency_id=UUID(dep_a["id"]),
    )
    editor_headers = tenant_headers(
        await mint_token(
            owner_db, settings, tenant_id=tenant.id, user=editor, membership=editor_membership
        )
    )
    own = await _create_dataset(
        api, editor_headers, slug="desde-editor", dependency_id=UUID(dep_a["id"])
    )
    assert own["dataset"]["dependency_id"] == dep_a["id"]
    denied = await api.post(
        "/api/v1/catalog/datasets",
        headers=editor_headers,
        json={
            "slug": "fuera-scope",
            "name": "Fuera",
            "dependency_id": dep_b["id"],
        },
    )
    assert denied.status_code == 403

    await _create_dataset(api, headers, slug="dataset-b", dependency_id=UUID(dep_b["id"]))
    editor_list = await api.get("/api/v1/catalog/datasets", headers=editor_headers)
    slugs = {item["dataset"]["slug"] for item in editor_list.json()["items"]}
    assert "desde-editor" in slugs
    assert "dataset-b" not in slugs


async def test_acl_can_hide_dataset(api: AsyncClient, owner_db: Database, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    headers = tenant_headers(token)
    dataset = await _create_dataset(api, headers, slug="reservado")
    viewer, viewer_membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="viewer.cat@acme.example.org",
        role_key="viewer",
    )
    viewer_headers = tenant_headers(
        await mint_token(
            owner_db, settings, tenant_id=tenant.id, user=viewer, membership=viewer_membership
        )
    )
    visible = await api.get(
        f"/api/v1/catalog/datasets/{dataset['dataset']['id']}", headers=viewer_headers
    )
    assert visible.status_code == 200

    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        viewer_role = (
            await session.execute(
                select(RoleModel).where(RoleModel.tenant_id == tenant.id, RoleModel.key == "viewer")
            )
        ).scalar_one()
    denied_acl = await api.put(
        f"/api/v1/organization/datasets/{dataset['dataset']['id']}/acl",
        headers=headers,
        json={
            "principal_type": "role",
            "principal_id": str(viewer_role.id),
            "can_read": False,
            "can_write": False,
            "can_approve": False,
        },
    )
    assert denied_acl.status_code == 200
    hidden = await api.get(
        f"/api/v1/catalog/datasets/{dataset['dataset']['id']}", headers=viewer_headers
    )
    assert hidden.status_code == 404


async def test_categories_crud(api: AsyncClient, owner_db: Database, settings, tenant) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    headers = tenant_headers(token)
    created = await api.post(
        "/api/v1/catalog/categories",
        headers=headers,
        json={"key": "territorio", "name": "Territorio", "position": 1},
    )
    assert created.status_code == 200, created.text
    assert created.json()["key"] == "territorio"

    listing = await api.get("/api/v1/catalog/categories", headers=headers)
    assert listing.status_code == 200
    assert [item["key"] for item in listing.json()] == ["territorio"]

    duplicate = await api.post(
        "/api/v1/catalog/categories",
        headers=headers,
        json={"key": "territorio", "name": "Otra"},
    )
    assert duplicate.status_code == 409


async def test_discard_draft_version(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    headers = tenant_headers(token)
    created = await _create_dataset(api, headers, slug="borrador-descartable")
    dataset_id = created["dataset"]["id"]
    draft = created["draft_version"]

    discarded = await api.delete(f"/api/v1/catalog/versions/{draft['id']}", headers=headers)
    assert discarded.status_code == 200, discarded.text
    assert discarded.json()["status"] == "draft"

    detail = await api.get(f"/api/v1/catalog/datasets/{dataset_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["draft"] is None
    assert detail.json()["published"] is None

    recreated = await api.post(
        f"/api/v1/catalog/datasets/{dataset_id}/versions", headers=headers, json={}
    )
    assert recreated.status_code == 201, recreated.text
    assert recreated.json()["status"] == "draft"

    saved = await api.put(
        f"/api/v1/catalog/versions/{recreated.json()['id']}/schema",
        headers=headers,
        json={"schema": VALID_SCHEMA},
    )
    assert saved.status_code == 200, saved.text
    published = await api.post(
        f"/api/v1/catalog/versions/{recreated.json()['id']}/publish", headers=headers
    )
    assert published.status_code == 200, published.text
    blocked = await api.delete(
        f"/api/v1/catalog/versions/{recreated.json()['id']}", headers=headers
    )
    assert blocked.status_code == 409
