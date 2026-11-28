from __future__ import annotations

import zipfile

from httpx import AsyncClient
from sqlalchemy import func, select

from nexo.ingestion.infrastructure.models import (
    ChangesetRowModel,
    DatasetChangesetModel,
    IngestionJobModel,
)
from nexo.records.infrastructure.models import RecordModel
from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database
from tests.organization.helpers import (
    create_admin,
    tenant_headers,
)
from tests.records.helpers import publish_dataset

CSV = (
    "codigo,nombre,habitantes,categoria,documento,fecha\n"
    "C-1,Medellín,2500000,urbano,DOC-1,2024-01-01\n"
    "C-2,Bogotá,8000000,rural,DOC-2,2024-01-02\n"
)


async def _upload_csv(
    api: AsyncClient, token: str, dataset_id: str, content: str, filename: str = "datos.csv"
) -> dict:
    headers = tenant_headers(token)
    created = await api.post(
        "/api/v1/ingestion/jobs",
        headers=headers,
        json={
            "dataset_id": dataset_id,
            "filename": filename,
            "size_bytes": len(content.encode("utf-8")),
            "content_type": "text/csv",
        },
    )
    assert created.status_code == 201, created.text
    payload = created.json()
    upload = await api.put(
        payload["upload_url"],
        headers={**headers, "Content-Type": "text/csv"},
        content=content.encode("utf-8"),
    )
    assert upload.status_code == 200, upload.text
    confirmed = await api.post(
        f"/api/v1/ingestion/jobs/{payload['job']['id']}/confirm", headers=headers
    )
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


async def test_csv_ingestion_flow_creates_changeset(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="ingesta")
    job = await _upload_csv(api, token, dataset["id"], CSV)
    headers = tenant_headers(token)
    assert job["status"] == "awaiting_mapping"
    assert job["checksum"]
    assert "codigo" in [column["name"] for column in job["columns"]]

    mapping = job["mapping"]
    assert mapping["fields"]["codigo"]["source"] == "codigo"
    validated = await api.put(
        f"/api/v1/ingestion/jobs/{job['id']}/mapping",
        headers=headers,
        json={"mapping": mapping},
    )
    assert validated.status_code == 200, validated.text
    body = validated.json()
    assert body["status"] == "validated"
    assert body["stats"]["valid"] == 2
    assert body["stats"]["invalid"] == 0
    assert body["changeset_id"]

    preview = await api.get(f"/api/v1/ingestion/jobs/{job['id']}/preview", headers=headers)
    assert preview.status_code == 200
    assert preview.json()[0]["attributes"]["codigo"] == "C-1"

    errors = await api.get(f"/api/v1/ingestion/jobs/{job['id']}/errors.csv", headers=headers)
    assert errors.status_code == 200
    assert errors.text.startswith("fila")

    staged = await api.post(f"/api/v1/ingestion/jobs/{job['id']}/stage", headers=headers)
    assert staged.status_code == 200, staged.text
    assert staged.json()["status"] == "staged"

    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        changeset = await session.get(DatasetChangesetModel, body["changeset_id"])
        assert changeset is not None and changeset.status == "draft"
        valid_rows = (
            await session.execute(
                select(func.count())
                .select_from(ChangesetRowModel)
                .where(
                    ChangesetRowModel.changeset_id == changeset.id,
                    ChangesetRowModel.status == "valid",
                )
            )
        ).scalar_one()
        assert valid_rows == 2
        records = (
            await session.execute(select(func.count()).select_from(RecordModel))
        ).scalar_one()
        assert records == 0

    listing = await api.get(f"/api/v1/ingestion/jobs?dataset_id={dataset['id']}", headers=headers)
    assert listing.status_code == 200
    assert [item["id"] for item in listing.json()] == [job["id"]]


async def test_validation_errors_and_stage_block(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="ingesta-errores")
    content = (
        "codigo,nombre,habitantes,categoria,documento,fecha\n"
        ",Sin código,10,urbano,DOC-1,2024-01-01\n"
        "E-2,Con código,20,rural,DOC-2,2024-01-02\n"
    )
    job = await _upload_csv(api, token, dataset["id"], content)
    headers = tenant_headers(token)
    mapping = job["mapping"]
    validated = await api.put(
        f"/api/v1/ingestion/jobs/{job['id']}/mapping",
        headers=headers,
        json={"mapping": mapping},
    )
    assert validated.status_code == 200, validated.text
    assert validated.json()["stats"]["valid"] == 1
    assert validated.json()["stats"]["invalid"] == 1

    errors = await api.get(f"/api/v1/ingestion/jobs/{job['id']}/errors.csv", headers=headers)
    assert "Sin código" in errors.text or "required" in errors.text

    broken_mapping = {**mapping, "fields": {**mapping["fields"], "codigo": {"source": None}}}
    incomplete = await api.put(
        f"/api/v1/ingestion/jobs/{job['id']}/mapping",
        headers=headers,
        json={"mapping": broken_mapping},
    )
    assert incomplete.status_code == 422

    all_invalid = (
        "codigo,nombre,habitantes,categoria,documento,fecha\n"
        ",Uno,10,urbano,DOC-1,2024-01-01\n"
        ",Dos,20,rural,DOC-2,2024-01-02\n"
    )
    job2 = await _upload_csv(api, token, dataset["id"], all_invalid)
    validated2 = await api.put(
        f"/api/v1/ingestion/jobs/{job2['id']}/mapping",
        headers=headers,
        json={"mapping": job2["mapping"]},
    )
    assert validated2.status_code == 200
    blocked = await api.post(f"/api/v1/ingestion/jobs/{job2['id']}/stage", headers=headers)
    assert blocked.status_code == 422


async def test_failed_parse_retry_and_cancel(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="ingesta-ciclo")
    headers = tenant_headers(token)
    content = b"no es un xlsx"
    created = await api.post(
        "/api/v1/ingestion/jobs",
        headers=headers,
        json={
            "dataset_id": dataset["id"],
            "filename": "roto.xlsx",
            "size_bytes": len(content),
            "content_type": "application/octet-stream",
        },
    )
    payload = created.json()
    await api.put(
        payload["upload_url"],
        headers={**headers, "Content-Type": "application/octet-stream"},
        content=content,
    )
    confirmed = await api.post(
        f"/api/v1/ingestion/jobs/{payload['job']['id']}/confirm", headers=headers
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "failed"
    assert confirmed.json()["error"]

    retried = await api.post(
        f"/api/v1/ingestion/jobs/{payload['job']['id']}/retry", headers=headers
    )
    assert retried.status_code == 200
    assert retried.json()["status"] == "failed"

    cancelled = await api.post(
        f"/api/v1/ingestion/jobs/{payload['job']['id']}/cancel", headers=headers
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"


async def test_malicious_zip_is_rejected(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="ingesta-zip")
    headers = tenant_headers(token)
    buffer = __import__("io").BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("../evil.shp", b"x")
        archive.writestr("../evil.dbf", b"x")
    content = buffer.getvalue()
    created = await api.post(
        "/api/v1/ingestion/jobs",
        headers=headers,
        json={
            "dataset_id": dataset["id"],
            "filename": "malicioso.zip",
            "size_bytes": len(content),
            "content_type": "application/zip",
        },
    )
    assert created.status_code == 201
    payload = created.json()
    await api.put(
        payload["upload_url"],
        headers={**headers, "Content-Type": "application/zip"},
        content=content,
    )
    confirmed = await api.post(
        f"/api/v1/ingestion/jobs/{payload['job']['id']}/confirm", headers=headers
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "failed"


async def test_filename_is_sanitized(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="ingesta-nombre")
    response = await api.post(
        "/api/v1/ingestion/jobs",
        headers=tenant_headers(token),
        json={
            "dataset_id": dataset["id"],
            "filename": "../../etc/datos.csv",
            "size_bytes": 10,
            "content_type": "text/csv",
        },
    )
    assert response.status_code == 201
    assert response.json()["job"]["filename"] == "datos.csv"


async def test_job_is_tenant_isolated(
    api: AsyncClient, owner_db: Database, settings, tenant, provisioner
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="ingesta-tenant")
    job = await _upload_csv(api, token, dataset["id"], CSV)
    beta = await provisioner("beta", domain="beta.localhost")
    beta_token, _beta_user, _beta_membership = await create_admin(
        owner_db, settings, beta, email="admin@beta.example.org"
    )
    response = await api.get(
        f"/api/v1/ingestion/jobs/{job['id']}",
        headers=tenant_headers(beta_token, domain="beta.localhost"),
    )
    assert response.status_code == 404

    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        stored = await session.get(IngestionJobModel, job["id"])
        assert stored is not None


async def test_3d_geometry_ingestion_and_dimension_validation(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    import copy

    from tests.records.helpers import BASE_SCHEMA

    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    schema = copy.deepcopy(BASE_SCHEMA)
    schema["fields"][-1]["dimension"] = "3d"
    dataset = await publish_dataset(api, token, slug="ingesta-3d", schema=schema)
    headers = tenant_headers(token)

    content_3d = (
        "codigo,nombre,habitantes,categoria,documento,fecha,geom\n"
        'C-3D,Uno,10,urbano,DOC-1,2024-01-01,"POINT Z (-74.1 4.6 2500)"\n'
    )
    job_3d = await _upload_csv(api, token, dataset["id"], content_3d)
    assert job_3d["mapping"]["geometry"] == "geom"
    validated_3d = await api.put(
        f"/api/v1/ingestion/jobs/{job_3d['id']}/mapping",
        headers=headers,
        json={"mapping": job_3d["mapping"]},
    )
    assert validated_3d.status_code == 200, validated_3d.text
    assert validated_3d.json()["stats"]["valid"] == 1

    content_2d = (
        "codigo,nombre,habitantes,categoria,documento,fecha,geom\n"
        'C-2D,Dos,10,urbano,DOC-2,2024-01-02,"POINT (-74.1 4.6)"\n'
    )
    job_2d = await _upload_csv(api, token, dataset["id"], content_2d)
    validated_2d = await api.put(
        f"/api/v1/ingestion/jobs/{job_2d['id']}/mapping",
        headers=headers,
        json={"mapping": job_2d["mapping"]},
    )
    assert validated_2d.status_code == 200, validated_2d.text
    assert validated_2d.json()["stats"]["invalid"] == 1
    errors = await api.get(f"/api/v1/ingestion/jobs/{job_2d['id']}/errors.csv", headers=headers)
    assert "geometría 3D" in errors.text and "dato tiene 2D" in errors.text
