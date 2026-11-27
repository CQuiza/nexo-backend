#!/usr/bin/env python3
"""Seed idempotente del tenant ACME (datos sintéticos, sin PII real)."""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import delete, select

from nexo.authorization.infrastructure.seeder import SystemRoleSeeder
from nexo.bootstrap.settings import get_settings
from nexo.catalog.infrastructure.models import DatasetVersionModel
from nexo.identity.domain.models import Membership, MembershipStatus, User, UserStatus
from nexo.identity.domain.security import hash_password, issue_access_token
from nexo.identity.infrastructure.models import LoginThrottleModel
from nexo.identity.infrastructure.repositories import (
    MembershipRepository,
    SessionRepository,
    UserRepository,
)
from nexo.identity.infrastructure.services import security_config
from nexo.records.domain.validation import record_key, search_text
from nexo.records.infrastructure.models import RecordModel
from nexo.records.infrastructure.repositories import RecordRepository, RevisionRepository
from nexo.shared.application.context import RequestContext
from nexo.shared.domain.clock import SystemClock
from nexo.shared.domain.ids import uuid7
from nexo.shared.infrastructure.db import Database
from nexo.shared.infrastructure.outbox import OutboxRepository
from nexo.tenancy.application.provision_tenant import ProvisionTenant, ProvisionTenantCommand
from nexo.tenancy.domain.tenant import Dependency, TenantBranding
from nexo.tenancy.infrastructure.models import DependencyModel, RoleModel
from nexo.tenancy.infrastructure.repositories import (
    DependencyRepository,
    TenantDomainRepository,
    TenantRepository,
)

PASSWORD = os.environ.get("ACME_DEMO_PASSWORD", "DemoPass123!")
API = os.environ.get("NEXO_API_URL", "http://127.0.0.1:8000").rstrip("/")
HOST = "acme.localhost"


def schema(*, geo_role: str | None = None, relation_id: str | None = None) -> dict[str, Any]:
    fields: list[dict[str, Any]] = [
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
        {"name": "categoria", "label": "Categoría", "type": "string", "is_public": True},
        {"name": "valor", "label": "Valor", "type": "number", "is_public": True},
        {"name": "fecha", "label": "Fecha", "type": "date", "is_public": True},
        {"name": "documento", "label": "Documento interno", "type": "string", "is_public": False},
        {
            "name": "correo",
            "label": "Correo",
            "type": "string",
            "is_public": True,
            "masking": "partial",
        },
    ]
    if relation_id:
        fields.append(
            {
                "name": "contrato_id",
                "label": "Contrato",
                "type": "relation",
                "is_public": True,
                "relation": {
                    "dataset_id": relation_id,
                    "display_field": "codigo",
                    "allow_multiple": False,
                },
            }
        )
    if geo_role:
        fields.append(
            {
                "name": "geom",
                "label": "Geometría",
                "type": "geo",
                "geo_role": geo_role,
                "is_public": True,
            }
        )
    return {"fields": fields, "unique_key": ["codigo"], "upsert_mode": "upsert"}


def geometry(kind: str, index: int) -> dict[str, Any] | None:
    x = -74.15 + (index % 5) * 0.02
    y = 4.55 + (index // 5) * 0.02
    if kind == "point":
        return {"type": "Point", "coordinates": [x, y]}
    if kind == "polygon":
        return {
            "type": "Polygon",
            "coordinates": [
                [[x, y], [x + 0.015, y], [x + 0.015, y + 0.015], [x, y + 0.015], [x, y]]
            ],
        }
    if kind == "line":
        return {"type": "LineString", "coordinates": [[x, y], [x + 0.02, y + 0.01]]}
    return None


def rows(prefix: str, count: int, kind: str | None) -> list[dict[str, Any]]:
    result = []
    for i in range(1, count + 1):
        result.append(
            {
                "codigo": f"{prefix}-{i:03d}",
                "nombre": f"{prefix.title()} sintético {i}",
                "categoria": ["urbano", "rural", "mixto"][i % 3],
                "valor": 1000 + i * 37,
                "fecha": f"2024-{1 + i % 12:02d}-15",
                "documento": f"SINT-{prefix}-{i:03d}",
                "correo": f"demo{i}@example.org",
                "geometry": geometry(kind, i) if kind else None,
            }
        )
    return result


async def ensure_db() -> tuple[Any, str, Any, Any, Any]:
    settings = get_settings()
    database = Database(settings.app_database_url or settings.database_url)
    context = RequestContext(is_platform_admin=True, actor_label="seed-acme")
    async with database.session(context) as session:
        tenants = TenantRepository(session)
        acme = await tenants.get_by_slug("acme")
        if acme is None:
            provision = ProvisionTenant(
                tenants=tenants,
                domains=TenantDomainRepository(session),
                dependencies=DependencyRepository(session),
                catalog=SystemRoleSeeder(session),
                audit=__import__(
                    "nexo.audit.infrastructure.service", fromlist=["AuditService"]
                ).AuditService(session),
                outbox=OutboxRepository(session),
                clock=SystemClock(),
            )
            acme = await provision.execute(
                ProvisionTenantCommand(
                    slug="acme",
                    name="ACME Gobierno",
                    primary_domain=HOST,
                    root_domain=settings.public_root_domain,
                    actor_label="seed-acme",
                )
            )
        acme.branding = TenantBranding(
            name="ACME Gobierno", primary_color="#0b1f3a", accent_color="#1f8a70"
        )
        acme.settings = {
            **acme.settings,
            "timezone": "America/Bogota",
            "default_license": "CC-BY-4.0",
            "synthetic": True,
            "legal": {
                "privacy": "Datos sintéticos de demostración de ACME.",
                "terms": "Uso libre para evaluación de NEXO.",
                "contact": "datos@acme.example.org",
            },
        }
        await tenants.update(acme)
        root = (
            await session.execute(
                select(DependencyModel).where(
                    DependencyModel.tenant_id == acme.id, DependencyModel.is_root.is_(True)
                )
            )
        ).scalar_one()
        deps: dict[str, Any] = {"root": root}
        for slug, name in (
            ("finanzas", "Finanzas"),
            ("obras", "Obras"),
            ("salud", "Salud"),
            ("planeacion", "Planeación"),
            ("servicios", "Servicios"),
        ):
            existing = (
                await session.execute(
                    select(DependencyModel).where(
                        DependencyModel.tenant_id == acme.id, DependencyModel.slug == slug
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                dep = Dependency(
                    id=uuid7(), tenant_id=acme.id, slug=slug, name=name, parent_id=root.id
                )
                await DependencyRepository(session).add(dep)
                existing = await session.get(DependencyModel, dep.id)
            deps[slug] = existing

        roles = {
            row.key: row.id
            for row in (
                await session.scalars(select(RoleModel).where(RoleModel.tenant_id == acme.id))
            ).all()
        }
        users = UserRepository(session)
        memberships = MembershipRepository(session)
        user_specs = [
            ("admin@acme.example.org", "Admin ACME", "org_admin", None, True, None),
            ("reviewer@acme.example.org", "Revisora ACME", "reviewer", "planeacion", False, None),
            ("editor@acme.example.org", "Editor de Obras", "editor", "obras", False, "obras"),
            ("viewer@acme.example.org", "Consulta ACME", "viewer", None, False, None),
        ]
        admin_user: User | None = None
        for email, full_name, role_key, dep_key, is_admin, role_scope in user_specs:
            user = await users.get_by_email(email)
            if user is None:
                user = User(
                    id=uuid7(),
                    email=email,
                    password_hash=hash_password(PASSWORD),
                    full_name=full_name,
                    status=UserStatus.ACTIVE,
                    is_platform_admin=False,
                    email_verified_at=datetime.now(UTC),
                )
                await users.add(user)
            else:
                user.password_hash = hash_password(PASSWORD)
                user.status = UserStatus.ACTIVE
                # El seed es la base de E2E: deja a los usuarios demo sin TOTP.
                user.totp_enabled = False
                user.totp_secret_encrypted = None
                user.totp_recovery_hashes = []
                user.totp_last_used_step = None
                await users.update(user)
            membership = await memberships.get_for_user(acme.id, user.id)
            dep_id = deps[dep_key].id if dep_key else None
            if membership is None:
                membership = Membership(
                    id=uuid7(),
                    tenant_id=acme.id,
                    user_id=user.id,
                    dependency_id=dep_id,
                    status=MembershipStatus.ACTIVE,
                    is_org_admin=is_admin,
                )
                await memberships.add(membership)
            else:
                membership.status = MembershipStatus.ACTIVE
                membership.is_org_admin = is_admin
                membership.dependency_id = dep_id
                await memberships.update(membership)
            if dep_id:
                await memberships.link_dependency(
                    tenant_id=acme.id, membership_id=membership.id, dependency_id=dep_id
                )
            role_dep_id = deps[role_scope].id if role_scope else None
            await memberships.add_role(
                acme.id, membership.id, roles[role_key], dependency_id=role_dep_id
            )
            if email.startswith("admin@"):
                admin_user = user
        for email, *_ in user_specs:
            await session.execute(
                delete(LoginThrottleModel).where(LoginThrottleModel.key.like(f"%:{email}"))
            )
        session_data = await SessionRepository(session).create(
            user_id=admin_user.id,
            tenant_id=acme.id,
            membership_id=(await memberships.get_for_user(acme.id, admin_user.id)).id,
            ip="127.0.0.1",
            user_agent="seed-acme",
            amr=["pwd"],
            expires_at=datetime.now(UTC).replace(year=datetime.now(UTC).year + 1),
        )
        config = replace(security_config(settings), access_token_minutes=240)
        token = issue_access_token(
            config,
            user_id=admin_user.id,
            email=admin_user.email,
            tenant_id=acme.id,
            membership_id=session_data.membership_id,
            is_org_admin=True,
            is_platform_admin=False,
            session_id=session_data.id,
            amr=["pwd"],
        )
    return acme, token, admin_user.id, settings, database


async def login(client: httpx.AsyncClient, email: str) -> str:
    response = await client.post(
        f"{API}/api/v1/auth/login",
        headers={"Host": HOST},
        json={"email": email, "password": PASSWORD},
    )
    response.raise_for_status()
    token = response.json().get("access_token")
    if not token:
        raise RuntimeError(f"Login sin token para {email}.")
    return str(token)


async def api(client: httpx.AsyncClient, token: str, method: str, path: str, **kwargs: Any) -> Any:
    response = await client.request(
        method,
        f"{API}/api/v1{path}",
        headers={"Host": HOST, "Authorization": f"Bearer {token}"},
        **kwargs,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> {response.status_code}: {response.text[:400]}")
    return response.json() if response.content else None


async def wait_for_job(client, token: str, job_id: str, *, timeout: float = 90.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = await api(client, token, "GET", f"/ingestion/jobs/{job_id}")
        if job["status"] in {"awaiting_mapping", "validated", "staged"}:
            return job
        if job["status"] in {"failed", "cancelled", "expired"}:
            raise RuntimeError(
                f"Job {job_id} terminó en estado {job['status']}: {job.get('error')}"
            )
        await asyncio.sleep(0.5)
    raise RuntimeError(f"Timeout esperando el job {job_id}.")


async def ensure_ingestion_workflow(
    client,
    token: str,
    reviewer_token: str,
    dataset: dict,
    fixture_name: str,
    *,
    publish: bool,
) -> None:
    """Crea un job de ingesta desde fixture y deja un changeset en revisión o publicado."""
    title = f"Ingesta {fixture_name}"
    listed = await api(client, token, "GET", "/governance/changesets?limit=200")
    changeset = next((item for item in listed["items"] if item["title"] == title), None)
    if changeset is None:
        payload = (
            Path(__file__).resolve().parent.parent / "fixtures" / "acme" / fixture_name
        ).read_bytes()
        jobs = await api(client, token, "GET", f"/ingestion/jobs?dataset_id={dataset['id']}")
        job = next(
            (
                item
                for item in jobs
                if item["filename"] == fixture_name
                and item["status"] in {"awaiting_mapping", "validated", "staged"}
            ),
            None,
        )
        if job is None:
            for stale in jobs:
                if stale["filename"] == fixture_name and stale["status"] == "queued":
                    await api(client, token, "POST", f"/ingestion/jobs/{stale['id']}/cancel")
            created = await api(
                client,
                token,
                "POST",
                "/ingestion/jobs",
                json={
                    "dataset_id": dataset["id"],
                    "filename": fixture_name,
                    "size_bytes": len(payload),
                    "content_type": "text/csv",
                },
            )
            job = created["job"]
            uploaded = await client.put(
                created["upload_url"],
                content=payload,
                headers={"Content-Type": "text/csv"},
            )
            uploaded.raise_for_status()
            job = await api(client, token, "POST", f"/ingestion/jobs/{job['id']}/confirm")
            job = await wait_for_job(client, token, job["id"])
        if job["status"] == "awaiting_mapping":
            mapping = job.get("mapping") or {}
            if not (mapping.get("fields") or {}).get("codigo", {}).get("source"):
                mapping = {
                    "fields": {
                        str(field["name"]): {"source": str(field["name"])}
                        for field in dataset["schema"]["fields"]
                        if field.get("type") != "geo"
                    },
                    "geometry": None,
                }
            job = await api(
                client,
                token,
                "PUT",
                f"/ingestion/jobs/{job['id']}/mapping",
                json={"mapping": mapping},
            )
        if job["status"] == "validated":
            job = await api(client, token, "POST", f"/ingestion/jobs/{job['id']}/stage")
        changeset = await api(client, token, "GET", f"/governance/changesets/{job['changeset_id']}")
        changeset = changeset["changeset"]
    changeset_id = changeset["id"]
    if changeset["status"] == "draft":
        changeset = await api(
            client,
            token,
            "POST",
            f"/governance/changesets/{changeset_id}/submit",
            json={"summary": f"Datos de demostración de {fixture_name}."},
        )
    if publish and changeset["status"] not in {"applied", "published"}:
        if changeset["status"] in {"submitted", "in_review"}:
            await api(
                client, reviewer_token, "POST", f"/governance/changesets/{changeset_id}/review"
            )
            await api(
                client, reviewer_token, "POST", f"/governance/changesets/{changeset_id}/approve"
            )
            changeset["status"] = "approved"
        if changeset["status"] == "approved":
            await api(client, token, "POST", f"/governance/changesets/{changeset_id}/publish")


async def ensure_dataset(
    client, token, database, admin_id, acme_id, *, slug, name, schema_def, records, publish=True
) -> dict:
    existing = await api(client, token, "GET", f"/catalog/datasets?q={slug}&limit=50")
    for item in existing["items"]:
        if item["dataset"]["slug"] == slug:
            item["dataset"]["schema"] = schema_def
            if records:
                await bulk_records(
                    database, acme_id, admin_id, item["dataset"]["id"], schema_def, records
                )
            return item["dataset"]
    created = await api(
        client,
        token,
        "POST",
        "/catalog/datasets",
        json={
            "slug": slug,
            "name": name,
            "description": f"Dataset sintético de {name} para la demo de ACME.",
            "visibility": "public" if publish else "internal",
            "license": "CC-BY-4.0",
        },
    )
    dataset = created["dataset"]
    draft = created["draft_version"]
    await api(
        client, token, "PUT", f"/catalog/versions/{draft['id']}/schema", json={"schema": schema_def}
    )
    if publish:
        await api(client, token, "POST", f"/catalog/versions/{draft['id']}/publish")
    else:
        dataset = created["dataset"]
    if records:
        await bulk_records(database, acme_id, admin_id, dataset["id"], schema_def, records)
    dataset["schema"] = schema_def
    return dataset


async def bulk_records(database, tenant_id, admin_id, dataset_id, schema_def, records) -> None:
    from uuid import UUID

    async with database.session_for_tenant(
        tenant_id, user_id=admin_id, actor_label="seed-acme"
    ) as session:
        known = set(
            (
                await session.scalars(
                    select(RecordModel.record_key).where(
                        RecordModel.dataset_id == UUID(str(dataset_id)),
                        RecordModel.is_deleted.is_(False),
                    )
                )
            ).all()
        )
        version = (
            await session.execute(
                select(DatasetVersionModel.id)
                .where(DatasetVersionModel.dataset_id == UUID(str(dataset_id)))
                .order_by(DatasetVersionModel.version_number.desc())
                .limit(1)
            )
        ).scalar_one()
        repo = RecordRepository(session)
        revisions = RevisionRepository(session)
        for row in records:
            attributes = {k: v for k, v in row.items() if k != "geometry"}
            key = record_key(schema_def, attributes)
            if key and key in known:
                continue
            record = await repo.insert(
                tenant_id=tenant_id,
                dataset_id=UUID(str(dataset_id)),
                version_id=version,
                record_key=key,
                attributes=attributes,
                geometry=row.get("geometry"),
                search_text=search_text(schema_def, attributes),
                actor_id=admin_id,
            )
            await revisions.add(
                tenant_id=tenant_id,
                dataset_id=UUID(str(dataset_id)),
                record_id=record.id,
                version_id=version,
                operation="insert",
                before=None,
                after={
                    "record_key": record.record_key,
                    "attributes": record.attributes,
                    "geometry": record.geometry,
                    "revision": record.revision,
                    "is_deleted": record.is_deleted,
                },
                actor_id=admin_id,
                actor_label="seed-acme",
            )
            if key:
                known.add(key)


async def ensure_dashboard(client, token, *, slug, title, visibility, widgets) -> None:
    existing = await api(client, token, "GET", "/analytics/dashboards")
    dashboard = next((item for item in existing if item["slug"] == slug), None)
    present: set[str] = set()
    if dashboard is None:
        dashboard = await api(
            client,
            token,
            "POST",
            "/analytics/dashboards",
            json={
                "slug": slug,
                "title": title,
                "description": "Tablero sintético de ACME.",
                "visibility": visibility,
            },
        )
    else:
        detail = await api(client, token, "GET", f"/analytics/dashboards/{dashboard['id']}")
        present = {widget["title"] for widget in detail.get("widgets", [])}
    for widget in widgets:
        if widget["title"] in present:
            continue
        await api(
            client, token, "POST", f"/analytics/dashboards/{dashboard['id']}/widgets", json=widget
        )
    if visibility == "public":
        await api(client, token, "POST", f"/analytics/dashboards/{dashboard['id']}/publish")


async def main() -> None:
    acme, token, admin_id, _settings, database = await ensure_db()
    async with httpx.AsyncClient(timeout=60) as client:
        datasets = {}
        datasets["contratos"] = await ensure_dataset(
            client,
            token,
            database,
            admin_id,
            acme.id,
            slug="contratos",
            name="Contratos",
            schema_def=schema(),
            records=rows("CON", 60, None),
        )
        datasets["licencias"] = await ensure_dataset(
            client,
            token,
            database,
            admin_id,
            acme.id,
            slug="licencias",
            name="Licencias",
            schema_def=schema(),
            records=rows("LIC", 60, None),
        )
        datasets["poblacion"] = await ensure_dataset(
            client,
            token,
            database,
            admin_id,
            acme.id,
            slug="poblacion",
            name="Población",
            schema_def=schema(),
            records=rows("POB", 60, None),
        )
        datasets["recaudacion"] = await ensure_dataset(
            client,
            token,
            database,
            admin_id,
            acme.id,
            slug="recaudacion",
            name="Recaudación",
            schema_def=schema(),
            records=rows("REC", 60, None),
        )
        datasets["catastro"] = await ensure_dataset(
            client,
            token,
            database,
            admin_id,
            acme.id,
            slug="catastro",
            name="Catastro",
            schema_def=schema(geo_role="polygon"),
            records=rows("CAT", 25, "polygon"),
        )
        datasets["obras"] = await ensure_dataset(
            client,
            token,
            database,
            admin_id,
            acme.id,
            slug="obras",
            name="Obras públicas",
            schema_def=schema(geo_role="polygon", relation_id=datasets["contratos"]["id"]),
            records=rows("OBR", 25, "polygon"),
        )
        datasets["salud"] = await ensure_dataset(
            client,
            token,
            database,
            admin_id,
            acme.id,
            slug="salud",
            name="Salud",
            schema_def=schema(geo_role="point"),
            records=rows("SAL", 25, "point"),
        )
        datasets["areas-verdes"] = await ensure_dataset(
            client,
            token,
            database,
            admin_id,
            acme.id,
            slug="areas-verdes",
            name="Áreas verdes",
            schema_def=schema(geo_role="point"),
            records=rows("VER", 25, "point"),
        )
        datasets["movilidad"] = await ensure_dataset(
            client,
            token,
            database,
            admin_id,
            acme.id,
            slug="movilidad",
            name="Movilidad",
            schema_def=schema(geo_role="line"),
            records=rows("MOV", 25, "line"),
        )
        datasets["finanzas"] = await ensure_dataset(
            client,
            token,
            database,
            admin_id,
            acme.id,
            slug="finanzas",
            name="Finanzas (borrador)",
            schema_def=schema(),
            records=rows("FIN", 60, None),
            publish=False,
        )

        await ensure_dashboard(
            client,
            token,
            slug="municipal",
            title="Panel municipal",
            visibility="public",
            widgets=[
                {
                    "type": "kpi",
                    "title": "Predios registrados",
                    "dataset_id": datasets["catastro"]["id"],
                    "config": {"aggregation": "count"},
                },
                {
                    "type": "bar",
                    "title": "Obras por categoría",
                    "dataset_id": datasets["obras"]["id"],
                    "config": {"aggregation": "count", "group_by": "categoria"},
                },
                {
                    "type": "line",
                    "title": "Recaudación mensual",
                    "dataset_id": datasets["recaudacion"]["id"],
                    "config": {
                        "aggregation": "sum",
                        "field": "valor",
                        "group_by": "fecha",
                        "bucket": "month",
                    },
                },
                {
                    "type": "table",
                    "title": "Contratos recientes",
                    "dataset_id": datasets["contratos"]["id"],
                    "config": {"columns": ["codigo", "nombre", "categoria", "valor"]},
                },
            ],
        )
        await ensure_dashboard(
            client,
            token,
            slug="obras-demo",
            title="Obras y contratos",
            visibility="internal",
            widgets=[
                {
                    "type": "kpi",
                    "title": "Valor de obras",
                    "dataset_id": datasets["obras"]["id"],
                    "config": {"aggregation": "sum", "field": "valor"},
                },
                {
                    "type": "kpi",
                    "title": "Valor promedio de obras",
                    "dataset_id": datasets["obras"]["id"],
                    "config": {"aggregation": "avg", "field": "valor"},
                },
                {
                    "type": "bar",
                    "title": "Contratos por categoría",
                    "dataset_id": datasets["contratos"]["id"],
                    "config": {"aggregation": "count", "group_by": "categoria"},
                },
            ],
        )
        await ensure_dashboard(
            client,
            token,
            slug="salud-demo",
            title="Salud territorial",
            visibility="internal",
            widgets=[
                {
                    "type": "pie",
                    "title": "Centros por categoría",
                    "dataset_id": datasets["salud"]["id"],
                    "config": {"aggregation": "count", "group_by": "categoria"},
                },
                {
                    "type": "table",
                    "title": "Centros",
                    "dataset_id": datasets["salud"]["id"],
                    "config": {"columns": ["codigo", "nombre", "categoria"]},
                },
            ],
        )
        await ensure_dashboard(
            client,
            token,
            slug="finanzas-demo",
            title="Finanzas",
            visibility="internal",
            widgets=[
                {
                    "type": "table",
                    "title": "Recaudación reciente",
                    "dataset_id": datasets["recaudacion"]["id"],
                    "config": {"columns": ["codigo", "nombre", "valor"]},
                },
            ],
        )

        reviewer_token = await login(client, "reviewer@acme.example.org")
        await ensure_ingestion_workflow(
            client,
            token,
            reviewer_token,
            datasets["licencias"],
            "ingesta-revision.csv",
            publish=False,
        )
        await ensure_ingestion_workflow(
            client,
            token,
            reviewer_token,
            datasets["recaudacion"],
            "ingesta-publicada.csv",
            publish=True,
        )

        connectors = await api(client, token, "GET", "/connectors")
        items = connectors.get("items", []) if isinstance(connectors, dict) else connectors
        if not any(item.get("name") == "Demo URL deshabilitada" for item in items):
            await api(
                client,
                token,
                "POST",
                "/connectors",
                json={
                    "name": "Demo URL deshabilitada",
                    "dataset_id": datasets["poblacion"]["id"],
                    "type": "url",
                    "config": {"url": "https://example.com/acme/poblacion.csv", "format": "csv"},
                    "secrets": {},
                    "schedule_cron": "",
                    "timezone": "America/Bogota",
                    "enabled": False,
                },
            )
    print(f"ACME seed complete: {acme.id}, 10 datasets, tableros y conector demo")
    print("Usuarios demo: admin@acme.example.org / reviewer@... / editor@... / viewer@...")
    await database.dispose()
    print(f"Contraseña temporal: {PASSWORD}")


if __name__ == "__main__":
    asyncio.run(main())
