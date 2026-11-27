from __future__ import annotations

from typing import Any

from httpx import AsyncClient
from sqlalchemy import func, select, text

from nexo.connectors.infrastructure.models import ConnectorModel
from nexo.connectors.infrastructure.remote import FetchResult
from nexo.ingestion.domain.models import ColumnInfo, ParsedRow
from nexo.ingestion.infrastructure.models import ChangesetRowModel
from nexo.records.infrastructure.models import RecordModel
from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database
from tests.organization.helpers import (
    create_admin,
    create_member,
    mint_token,
    tenant_headers,
)
from tests.records.helpers import publish_dataset

ROWS = [
    {
        "codigo": "RC-1",
        "nombre": "Remoto Uno",
        "habitantes": 100,
        "categoria": "urbano",
        "documento": "DOC-1",
        "fecha": "2024-01-01",
    },
    {
        "codigo": "RC-2",
        "nombre": "Remoto Dos",
        "habitantes": 200,
        "categoria": "rural",
        "documento": "DOC-2",
        "fecha": "2024-02-01",
    },
]


def fake_result(rows: list[dict[str, Any]]) -> FetchResult:
    columns = [
        ColumnInfo(
            name=name,
            sample_type=("integer" if name == "habitantes" else "string"),
        )
        for name in rows[0]
    ]
    return FetchResult(
        rows=[ParsedRow(row_number=index + 1, values=row) for index, row in enumerate(rows)],
        columns=columns,
        source_total=len(rows),
        warnings=[],
    )


async def create_connector(
    api: AsyncClient,
    token: str,
    dataset_id: str,
    *,
    name: str = "API remota",
    full_refresh: bool = True,
    incremental_field: str | None = None,
    max_failures: int = 3,
) -> dict[str, Any]:
    response = await api.post(
        "/api/v1/connectors",
        headers=tenant_headers(token),
        json={
            "name": name,
            "dataset_id": dataset_id,
            "type": "rest",
            "config": {
                "url": "https://api.example.com/items",
                "records_path": "data",
                "auth_type": "bearer",
                "pagination": {"type": "none"},
            },
            "secrets": {"token": "super-secret-token"},
            "schedule_cron": "0 3 * * *",
            "timezone": "America/Bogota",
            "full_refresh": full_refresh,
            "incremental_field": incremental_field,
            "max_failures": max_failures,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_connector_crud_encrypts_and_hides_secrets(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="conector")
    connector = await create_connector(api, token, dataset["id"])
    assert "super-secret-token" not in str(connector)
    assert "secrets" not in connector
    assert connector["next_run_at"]
    assert connector["config"]["url"] == "https://api.example.com/items"

    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        row = await session.get(ConnectorModel, connector["id"])
        assert row is not None
        assert "super-secret-token" not in row.secrets_encrypted
        assert row.secrets_encrypted

    listing = await api.get("/api/v1/connectors", headers=tenant_headers(token))
    assert listing.status_code == 200
    assert "super-secret-token" not in listing.text

    viewer, viewer_membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="viewer.conn@acme.example.org",
        role_key="viewer",
    )
    viewer_token = await mint_token(
        owner_db, settings, tenant_id=tenant.id, user=viewer, membership=viewer_membership
    )
    forbidden = await api.get("/api/v1/connectors", headers=tenant_headers(viewer_token))
    assert forbidden.status_code == 403


async def test_test_and_run_connector(
    api: AsyncClient, owner_db: Database, settings, tenant, monkeypatch
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="conector-run")
    connector = await create_connector(api, token, dataset["id"])

    import nexo.connectors.application.service as connector_service

    async def fake_fetch(config, secrets, *, max_rows, max_bytes=0):
        assert secrets["token"] == "super-secret-token"
        return fake_result(ROWS)

    monkeypatch.setattr(connector_service, "fetch_rest", fake_fetch)
    headers = tenant_headers(token)

    tested = await api.post(f"/api/v1/connectors/{connector['id']}/test", headers=headers)
    assert tested.status_code == 200, tested.text
    assert tested.json()["columns"][0]["name"] == "codigo"
    assert tested.json()["mapping"]["fields"]["codigo"]["source"] == "codigo"

    run = await api.post(f"/api/v1/connectors/{connector['id']}/run", headers=headers)
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["status"] == "success"
    assert body["stats"]["valid"] == 2
    assert body["changeset_id"]

    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        records = (
            await session.execute(select(func.count()).select_from(RecordModel))
        ).scalar_one()
        assert records == 0
        rows = (
            await session.execute(
                select(func.count())
                .select_from(ChangesetRowModel)
                .where(ChangesetRowModel.changeset_id == body["changeset_id"])
            )
        ).scalar_one()
        assert rows == 2

    runs = await api.get(f"/api/v1/connectors/{connector['id']}/runs", headers=headers)
    assert runs.status_code == 200
    assert runs.json()[0]["status"] == "success"


async def test_incremental_watermark_and_failure_disable(
    api: AsyncClient,
    owner_db: Database,
    settings,
    tenant,
    monkeypatch,
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="conector-watermark")
    connector = await create_connector(
        api,
        token,
        dataset["id"],
        name="Incremental",
        full_refresh=False,
        incremental_field="fecha",
        max_failures=1,
    )
    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        await session.execute(
            text(
                'UPDATE connectors SET watermark = \'{"field": "fecha", '
                '"value": "2024-06-01"}\'::jsonb WHERE id = :id'
            ),
            {"id": connector["id"]},
        )

    import nexo.connectors.application.service as connector_service

    rows = [
        {**ROWS[0], "codigo": "W-1", "fecha": "2024-01-01"},
        {**ROWS[1], "codigo": "W-2", "fecha": "2024-07-01"},
        {**ROWS[0], "codigo": "W-3", "fecha": "2024-08-01"},
    ]

    async def fake_fetch(config, secrets, *, max_rows, max_bytes=0):
        return fake_result(rows)

    monkeypatch.setattr(connector_service, "fetch_rest", fake_fetch)
    headers = tenant_headers(token)
    run = await api.post(f"/api/v1/connectors/{connector['id']}/run", headers=headers)
    assert run.status_code == 200
    assert run.json()["status"] == "success"
    assert run.json()["stats"]["skipped"] == 1
    assert run.json()["stats"]["valid"] == 2

    updated = await api.get(f"/api/v1/connectors/{connector['id']}", headers=headers)
    assert updated.json()["watermark"]["value"] == "2024-08-01"

    async def failing_fetch(config, secrets, *, max_rows, max_bytes=0):
        raise RuntimeError("origen caído super-secret-token")

    monkeypatch.setattr(connector_service, "fetch_rest", failing_fetch)
    failed = await api.post(f"/api/v1/connectors/{connector['id']}/run", headers=headers)
    assert failed.status_code == 200
    assert failed.json()["status"] == "failed"
    assert "super-secret-token" not in failed.json()["error"]

    final = await api.get(f"/api/v1/connectors/{connector['id']}", headers=headers)
    assert final.json()["watermark"]["value"] == "2024-08-01"
    assert final.json()["enabled"] is False
    assert final.json()["failure_count"] == 1


async def test_ssrf_and_cross_tenant(
    api: AsyncClient, owner_db: Database, settings, tenant, provisioner
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="conector-ssrf")
    headers = tenant_headers(token)

    blocked = await api.post(
        "/api/v1/connectors/test",
        headers=headers,
        json={
            "type": "url",
            "config": {"url": "http://127.0.0.1/secreto.csv"},
            "secrets": {},
        },
    )
    assert blocked.status_code == 422

    connector = await create_connector(api, token, dataset["id"], name="Aislado")
    beta = await provisioner("beta", domain="beta.localhost")
    beta_token, _beta_user, _beta_membership = await create_admin(
        owner_db, settings, beta, email="admin@beta.example.org"
    )
    cross = await api.get(
        f"/api/v1/connectors/{connector['id']}",
        headers=tenant_headers(beta_token, domain="beta.localhost"),
    )
    assert cross.status_code == 404
