from __future__ import annotations

from typing import Any

from httpx import AsyncClient
from sqlalchemy import func, select, update

from nexo.ingestion.infrastructure.models import ChangesetRowModel
from nexo.records.infrastructure.models import RecordModel, RecordRevisionModel
from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database
from nexo.shared.infrastructure.models import OutboxEventModel
from tests.organization.helpers import (
    create_admin,
    create_member,
    mint_token,
    tenant_headers,
)
from tests.records.helpers import publish_dataset

CSV = (
    "codigo,nombre,habitantes,categoria,documento,fecha\n"
    "G-1,Medellín,2500000,urbano,DOC-1,2024-01-01\n"
    "G-2,Bogotá,8000000,rural,DOC-2,2024-01-02\n"
)


async def create_users(owner_db: Database, settings, tenant):
    token, user, _membership = await create_admin(owner_db, settings, tenant)
    editor, editor_membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="editor.gov@acme.example.org",
        role_key="editor",
    )
    reviewer, reviewer_membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="reviewer.gov@acme.example.org",
        role_key="reviewer",
    )
    editor_token = await mint_token(
        owner_db, settings, tenant_id=tenant.id, user=editor, membership=editor_membership
    )
    reviewer_token = await mint_token(
        owner_db,
        settings,
        tenant_id=tenant.id,
        user=reviewer,
        membership=reviewer_membership,
    )
    return token, editor_token, reviewer_token, user


async def ingest_changeset(
    api: AsyncClient, token: str, dataset_id: str, content: str = CSV
) -> dict[str, Any]:
    headers = tenant_headers(token)
    created = await api.post(
        "/api/v1/ingestion/jobs",
        headers=headers,
        json={
            "dataset_id": dataset_id,
            "filename": "gobernanza.csv",
            "size_bytes": len(content.encode("utf-8")),
            "content_type": "text/csv",
        },
    )
    assert created.status_code == 201, created.text
    payload = created.json()
    await api.put(
        payload["upload_url"],
        headers={**headers, "Content-Type": "text/csv"},
        content=content.encode("utf-8"),
    )
    confirmed = await api.post(
        f"/api/v1/ingestion/jobs/{payload['job']['id']}/confirm", headers=headers
    )
    assert confirmed.status_code == 200, confirmed.text
    job = confirmed.json()
    assert job["status"] == "awaiting_mapping", job
    validated = await api.put(
        f"/api/v1/ingestion/jobs/{job['id']}/mapping",
        headers=headers,
        json={"mapping": job["mapping"]},
    )
    assert validated.status_code == 200, validated.text
    body = validated.json()
    assert body["changeset_id"], body
    return body


async def approve_and_publish(
    api: AsyncClient, author_token: str, reviewer_token: str, changeset_id: str
) -> dict[str, Any]:
    submitted = await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/submit",
        headers=tenant_headers(author_token),
        json={"summary": "Alta inicial de registros"},
    )
    assert submitted.status_code == 200, submitted.text
    headers = tenant_headers(reviewer_token)
    approved = await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/approve", headers=headers
    )
    assert approved.status_code == 200, approved.text
    published = await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/publish", headers=headers
    )
    assert published.status_code == 200, published.text
    return published.json()


async def test_diff_review_publish(api: AsyncClient, owner_db: Database, settings, tenant) -> None:
    admin_token, editor_token, reviewer_token, _admin_user = await create_users(
        owner_db, settings, tenant
    )
    dataset = await publish_dataset(api, admin_token, slug="gobernanza")
    job = await ingest_changeset(api, editor_token, dataset["id"])
    changeset_id = job["changeset_id"]
    headers = tenant_headers(editor_token)

    detail = await api.get(f"/api/v1/governance/changesets/{changeset_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["changeset"]["status"] == "draft"
    assert detail.json()["changeset"]["is_author"] is True

    diff = await api.get(f"/api/v1/governance/changesets/{changeset_id}/diff", headers=headers)
    assert diff.status_code == 200, diff.text
    assert diff.json()["summary"]["added"] == 2
    assert diff.json()["items"][0]["classification"] == "added"

    reviewer_headers = tenant_headers(reviewer_token)
    comment = await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/comments",
        headers=reviewer_headers,
        json={"body": "Revisando los datos de prueba."},
    )
    assert comment.status_code == 200

    submitted = await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/submit",
        headers=headers,
        json={"summary": "Alta inicial de registros"},
    )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "submitted"

    self_approve = await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/approve", headers=headers
    )
    assert self_approve.status_code == 403

    approved = await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/approve",
        headers=reviewer_headers,
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"

    published = await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/publish",
        headers=reviewer_headers,
    )
    assert published.status_code == 200, published.text
    body = published.json()
    assert body["applied"] == 2
    assert body["version"]["version_number"] == 2
    assert body["changeset"]["status"] == "applied"

    detail = await api.get(
        f"/api/v1/governance/changesets/{changeset_id}", headers=reviewer_headers
    )
    assert len(detail.json()["comments"]) == 1

    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        records = (
            await session.execute(select(func.count()).select_from(RecordModel))
        ).scalar_one()
        revisions = (
            await session.execute(select(func.count()).select_from(RecordRevisionModel))
        ).scalar_one()
        outbox = (
            await session.execute(
                select(func.count())
                .select_from(OutboxEventModel)
                .where(OutboxEventModel.event_type == "dataset.published")
            )
        ).scalar_one()
        assert records == 2
        assert revisions == 2
        assert outbox == 1

    again = await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/publish",
        headers=reviewer_headers,
    )
    assert again.status_code == 409


async def test_reject_and_reopen(api: AsyncClient, owner_db: Database, settings, tenant) -> None:
    admin_token, editor_token, reviewer_token, _ = await create_users(owner_db, settings, tenant)
    dataset = await publish_dataset(api, admin_token, slug="gobernanza-rechazo")
    job = await ingest_changeset(api, editor_token, dataset["id"])
    changeset_id = job["changeset_id"]
    editor_headers = tenant_headers(editor_token)
    reviewer_headers = tenant_headers(reviewer_token)

    await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/submit",
        headers=editor_headers,
        json={"summary": "Envío para rechazo"},
    )
    missing_reason = await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/reject",
        headers=reviewer_headers,
        json={"reason": ""},
    )
    assert missing_reason.status_code == 422

    rejected = await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/reject",
        headers=reviewer_headers,
        json={"reason": "Faltan validaciones de origen."},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"

    reopened = await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/reopen", headers=editor_headers
    )
    assert reopened.status_code == 200
    assert reopened.json()["status"] == "draft"

    resubmitted = await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/submit",
        headers=editor_headers,
        json={"summary": "Corregido y reenviado"},
    )
    assert resubmitted.status_code == 200
    assert resubmitted.json()["status"] == "submitted"


async def test_stale_changeset_blocks_submit(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    admin_token, editor_token, _reviewer_token, _ = await create_users(owner_db, settings, tenant)
    dataset = await publish_dataset(api, admin_token, slug="gobernanza-stale")
    job = await ingest_changeset(api, editor_token, dataset["id"])
    changeset_id = job["changeset_id"]
    editor_headers = tenant_headers(editor_token)
    admin_headers = tenant_headers(admin_token)

    draft = await api.post(
        f"/api/v1/catalog/datasets/{dataset['id']}/versions", headers=admin_headers
    )
    assert draft.status_code == 201
    schema = await api.get(f"/api/v1/catalog/datasets/{dataset['id']}", headers=admin_headers)
    published = await api.post(
        f"/api/v1/catalog/versions/{draft.json()['id']}/publish", headers=admin_headers
    )
    assert published.status_code == 200, published.text
    _ = schema

    stale = await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/submit",
        headers=editor_headers,
        json={"summary": "Intento sobre base vieja"},
    )
    assert stale.status_code == 409, stale.text
    detail = await api.get(f"/api/v1/governance/changesets/{changeset_id}", headers=editor_headers)
    assert detail.json()["changeset"]["status"] == "stale"


async def test_rollback_creates_new_version(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    admin_token, editor_token, reviewer_token, _ = await create_users(owner_db, settings, tenant)
    dataset = await publish_dataset(api, admin_token, slug="gobernanza-rollback")
    job = await ingest_changeset(api, editor_token, dataset["id"])
    published = await approve_and_publish(api, editor_token, reviewer_token, job["changeset_id"])
    assert published["version"]["version_number"] == 2

    admin_headers = tenant_headers(admin_token)
    versions = await api.get(
        f"/api/v1/catalog/datasets/{dataset['id']}/versions", headers=admin_headers
    )
    target = next(item for item in versions.json() if item["version_number"] == 1)

    rollback = await api.post(
        f"/api/v1/governance/datasets/{dataset['id']}/rollback",
        headers=admin_headers,
        json={
            "target_version_id": target["id"],
            "reason": "Datos de prueba incorrectos",
            "emergency": True,
        },
    )
    assert rollback.status_code == 200, rollback.text
    rollback_id = rollback.json()["changeset"]["id"]
    assert rollback.json()["changeset"]["source"] == "rollback"
    assert rollback.json()["changeset"]["status"] == "approved"

    reverted = await api.post(
        f"/api/v1/governance/changesets/{rollback_id}/publish",
        headers=admin_headers,
    )
    assert reverted.status_code == 200, reverted.text
    assert reverted.json()["version"]["version_number"] == 3
    assert reverted.json()["applied"] == 2

    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        alive = (
            await session.execute(
                select(func.count())
                .select_from(RecordModel)
                .where(RecordModel.is_deleted.is_(False))
            )
        ).scalar_one()
        assert alive == 0


async def test_publication_is_atomic_on_conflict(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    admin_token, editor_token, reviewer_token, _ = await create_users(owner_db, settings, tenant)
    dataset = await publish_dataset(api, admin_token, slug="gobernanza-atomica")
    admin_headers = tenant_headers(admin_token)
    created = await api.post(
        f"/api/v1/catalog/datasets/{dataset['id']}/records",
        headers=admin_headers,
        json={
            "attributes": {
                "codigo": "G-1",
                "nombre": "Existente",
                "habitantes": 1,
                "categoria": "urbano",
                "documento": "D",
                "fecha": "2024-01-01",
            }
        },
    )
    assert created.status_code == 201, created.text

    job = await ingest_changeset(api, editor_token, dataset["id"])
    changeset_id = job["changeset_id"]
    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        await session.execute(
            update(ChangesetRowModel)
            .where(ChangesetRowModel.changeset_id == changeset_id)
            .values(operation="insert")
        )

    editor_headers = tenant_headers(editor_token)
    reviewer_headers = tenant_headers(reviewer_token)
    await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/submit",
        headers=editor_headers,
        json={"summary": "Publicación atómica"},
    )
    await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/approve",
        headers=reviewer_headers,
    )
    failed = await api.post(
        f"/api/v1/governance/changesets/{changeset_id}/publish",
        headers=reviewer_headers,
    )
    assert failed.status_code == 409

    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        records = (
            await session.execute(
                select(func.count())
                .select_from(RecordModel)
                .where(RecordModel.is_deleted.is_(False))
            )
        ).scalar_one()
        assert records == 1
    detail = await api.get(f"/api/v1/catalog/datasets/{dataset['id']}", headers=admin_headers)
    assert detail.json()["published"]["version_number"] == 1


async def test_org_admin_cannot_approve_own_changeset(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    admin_token, _editor_token, _reviewer_token, _ = await create_users(owner_db, settings, tenant)
    dataset = await publish_dataset(api, admin_token, slug="gobernanza-auto")
    author, author_membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="admin2.gov@acme.example.org",
        role_key="org_admin",
        is_org_admin=True,
    )
    author_token = await mint_token(
        owner_db, settings, tenant_id=tenant.id, user=author, membership=author_membership
    )
    job = await ingest_changeset(api, author_token, dataset["id"])
    headers = tenant_headers(author_token)
    submitted = await api.post(
        f"/api/v1/governance/changesets/{job['changeset_id']}/submit",
        headers=headers,
        json={"summary": "Cambio del administrador autor"},
    )
    assert submitted.status_code == 200
    approve = await api.post(
        f"/api/v1/governance/changesets/{job['changeset_id']}/approve", headers=headers
    )
    assert approve.status_code == 403
