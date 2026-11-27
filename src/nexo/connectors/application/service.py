from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from croniter import croniter  # type: ignore[import-untyped]

from nexo.authorization.application.service import AuthorizationService
from nexo.authorization.domain.models import Actor
from nexo.bootstrap.settings import Settings
from nexo.catalog.infrastructure.repositories import DatasetRepository, VersionRepository
from nexo.connectors.application.commands import ConnectorPayload, UpdateConnectorPayload
from nexo.connectors.application.ports import AuditPort
from nexo.connectors.domain.models import Connector, ConnectorRun
from nexo.connectors.domain.validation import validate_connector
from nexo.connectors.infrastructure.remote import (
    FetchResult,
    fetch_ckan,
    fetch_rest,
    fetch_socrata,
    fetch_sql,
    fetch_url,
)
from nexo.connectors.infrastructure.repositories import (
    ConnectorRepository,
    ConnectorRunRepository,
)
from nexo.identity.domain.security import decrypt_secret, encrypt_secret
from nexo.identity.infrastructure.services import security_config
from nexo.ingestion.domain.mapping import suggest_mapping, validate_mapping
from nexo.ingestion.domain.validation import validate_batch
from nexo.ingestion.infrastructure.repositories import ChangesetRepository
from nexo.records.domain.validation import record_key
from nexo.records.infrastructure.repositories import RecordRepository
from nexo.shared.domain.clock import Clock
from nexo.shared.domain.errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from nexo.shared.domain.ids import uuid7


class ConnectorService:
    def __init__(
        self,
        *,
        authz: AuthorizationService,
        connectors: ConnectorRepository,
        runs: ConnectorRunRepository,
        datasets: DatasetRepository,
        versions: VersionRepository,
        changesets: ChangesetRepository,
        records: RecordRepository,
        audit: AuditPort,
        clock: Clock,
        settings: Settings,
    ) -> None:
        self.authz = authz
        self.connectors = connectors
        self.runs = runs
        self.datasets = datasets
        self.versions = versions
        self.changesets = changesets
        self.records = records
        self.audit = audit
        self.clock = clock
        self.settings = settings
        self.security = security_config(settings)

    # CRUD ---------------------------------------------------------------

    async def list_connectors(self, actor: Actor) -> list[tuple[Connector, ConnectorRun | None]]:
        await self.authz.ensure(actor, "connector:read")
        connectors = await self.connectors.list_all(actor.tenant_id)
        latest = await self.runs.latest_map([item.id for item in connectors])
        return [(item, latest.get(item.id)) for item in connectors]

    async def get_connector(self, actor: Actor, connector_id: UUID) -> Connector:
        await self.authz.ensure(actor, "connector:read")
        connector = await self.connectors.get(actor.tenant_id, connector_id)
        if connector is None:
            raise NotFoundError("Conector no encontrado.")
        return connector

    async def create_connector(
        self,
        actor: Actor,
        payload: ConnectorPayload,
        *,
        request_id: str | None = None,
    ) -> Connector:
        await self.authz.ensure(actor, "connector:manage")
        await self._ensure_dataset(actor, payload.dataset_id)
        validate_connector(
            connector_type=payload.type,
            config=payload.config,
            secrets=payload.secrets,
            schedule_cron=payload.schedule_cron,
            timezone=payload.timezone,
            incremental_field=payload.incremental_field,
        )
        if await self.connectors.get_by_name(actor.tenant_id, payload.name.strip()):
            raise ConflictError("Ya existe un conector con ese nombre.")
        now = self.clock.now()
        connector = Connector(
            id=uuid7(),
            tenant_id=actor.tenant_id,
            dataset_id=payload.dataset_id,
            name=payload.name.strip(),
            type=payload.type,
            config=payload.config,
            secrets_encrypted=(
                encrypt_secret(self.security, json.dumps(payload.secrets))
                if payload.secrets
                else ""
            ),
            mapping=payload.mapping,
            schedule_cron=payload.schedule_cron,
            timezone=payload.timezone,
            enabled=payload.enabled,
            full_refresh=payload.full_refresh,
            incremental_field=payload.incremental_field,
            max_failures=payload.max_failures,
            watermark={},
            next_run_at=self._next_run(payload.schedule_cron, payload.timezone, now),
            created_by=actor.user_id,
        )
        created = await self.connectors.add(connector)
        await self._audit(
            actor,
            action="connector.created",
            connector_id=created.id,
            after={
                "type": created.type,
                "dataset_id": str(created.dataset_id),
                "schedule": created.schedule_cron,
            },
            request_id=request_id,
        )
        return created

    async def update_connector(
        self,
        actor: Actor,
        connector_id: UUID,
        payload: UpdateConnectorPayload,
        *,
        request_id: str | None = None,
    ) -> Connector:
        await self.authz.ensure(actor, "connector:manage")
        connector = await self.get_connector(actor, connector_id)
        before = {
            "name": connector.name,
            "enabled": connector.enabled,
            "schedule": connector.schedule_cron,
            "full_refresh": connector.full_refresh,
            "incremental_field": connector.incremental_field,
        }
        if payload.name is not None:
            name = payload.name.strip()
            if name != connector.name:
                other = await self.connectors.get_by_name(actor.tenant_id, name)
                if other is not None and other.id != connector.id:
                    raise ConflictError("Ya existe un conector con ese nombre.")
            connector.name = name
        if payload.config is not None:
            connector.config = payload.config
        if payload.mapping is not None:
            connector.mapping = payload.mapping
        if payload.secrets is not None:
            connector.secrets_encrypted = (
                encrypt_secret(self.security, json.dumps(payload.secrets))
                if payload.secrets
                else ""
            )
        if payload.schedule_cron is not None:
            connector.schedule_cron = payload.schedule_cron
        if payload.timezone is not None:
            connector.timezone = payload.timezone
        if payload.enabled is not None:
            connector.enabled = payload.enabled
            if payload.enabled:
                connector.failure_count = 0
        if payload.full_refresh is not None:
            if payload.full_refresh != connector.full_refresh:
                await self._audit(
                    actor,
                    action="connector.strategy_changed",
                    connector_id=connector.id,
                    after={"full_refresh": payload.full_refresh},
                    request_id=request_id,
                )
            connector.full_refresh = payload.full_refresh
        if payload.incremental_field is not None:
            connector.incremental_field = payload.incremental_field or None
        if payload.max_failures is not None:
            connector.max_failures = payload.max_failures
        validate_connector(
            connector_type=connector.type,
            config=connector.config,
            secrets=self._secrets(connector),
            schedule_cron=connector.schedule_cron,
            timezone=connector.timezone,
            incremental_field=connector.incremental_field,
        )
        connector.next_run_at = self._next_run(
            connector.schedule_cron, connector.timezone, self.clock.now()
        )
        updated = await self.connectors.update(connector)
        await self._audit(
            actor,
            action="connector.updated",
            connector_id=updated.id,
            before=before,
            after={
                "name": updated.name,
                "enabled": updated.enabled,
                "schedule": updated.schedule_cron,
                "full_refresh": updated.full_refresh,
                "incremental_field": updated.incremental_field,
            },
            request_id=request_id,
        )
        return updated

    async def delete_connector(
        self, actor: Actor, connector_id: UUID, *, request_id: str | None = None
    ) -> None:
        await self.authz.ensure(actor, "connector:manage")
        connector = await self.get_connector(actor, connector_id)
        await self.connectors.delete(connector)
        await self._audit(
            actor,
            action="connector.deleted",
            connector_id=connector_id,
            before={"name": connector.name, "type": connector.type},
            request_id=request_id,
        )

    # Pruebas y ejecución -------------------------------------------------

    async def test_payload(
        self,
        actor: Actor,
        *,
        connector_type: str,
        config: dict[str, Any],
        secrets: dict[str, Any],
    ) -> dict[str, Any]:
        await self.authz.ensure(actor, "connector:manage")
        validate_connector(
            connector_type=connector_type,
            config=config,
            secrets=secrets,
            schedule_cron="",
            timezone="UTC",
            incremental_field=None,
        )
        result = await self._fetch(connector_type, config, secrets, max_rows=20)
        return await self._preview_payload(actor, result, dataset_id=None)

    async def test_connector(self, actor: Actor, connector_id: UUID) -> dict[str, Any]:
        await self.authz.ensure(actor, "connector:manage")
        connector = await self.get_connector(actor, connector_id)
        result = await self._fetch_connector(connector, max_rows=20)
        return await self._preview_payload(actor, result, dataset_id=connector.dataset_id)

    async def preview(self, actor: Actor, connector_id: UUID, *, limit: int = 10) -> dict[str, Any]:
        await self.authz.ensure(actor, "connector:read")
        connector = await self.get_connector(actor, connector_id)
        result = await self._fetch_connector(connector, max_rows=max(1, min(limit, 50)))
        return {
            "columns": [column.as_dict() for column in result.columns],
            "rows": [
                {"row_number": row.row_number, "values": row.values, "geometry": row.geometry}
                for row in result.rows[:limit]
            ],
            "source_total": result.source_total,
        }

    async def start_run(
        self, actor: Actor, connector_id: UUID, *, request_id: str | None = None
    ) -> ConnectorRun:
        await self.authz.ensure(actor, "connector:manage")
        connector = await self.get_connector(actor, connector_id)
        if await self.runs.has_running(connector.id):
            raise ConflictError("Ya hay una ejecución en curso para este conector.")
        run = await self.runs.add(
            tenant_id=actor.tenant_id,
            connector_id=connector.id,
            trigger="manual",
        )
        await self._audit(
            actor,
            action="connector.run_started",
            connector_id=connector.id,
            after={"run_id": str(run.id), "trigger": "manual"},
            request_id=request_id,
        )
        if self.settings.connector_sync_runs:
            return await self.execute_run(run.id, connector.id, actor.tenant_id)
        return run

    async def execute_run(self, run_id: UUID, connector_id: UUID, tenant_id: UUID) -> ConnectorRun:
        connector = await self.connectors.get(tenant_id, connector_id)
        if connector is None:
            return await self.runs.finish(
                run_id,
                status="failed",
                stats={},
                error="Conector no encontrado.",
                changeset_id=None,
            )
        try:
            result = await self._fetch_connector(
                connector, max_rows=self.settings.ingestion_max_rows
            )
            dataset = await self.datasets.get(tenant_id, connector.dataset_id)
            if dataset is None:
                raise ValidationError("El dataset del conector no existe.")
            version = await self.versions.published(dataset.id)
            if version is None:
                raise ValidationError("El dataset no tiene una versión publicada.")
            schema = version.schema
            mapping = connector.mapping or suggest_mapping(result.columns, schema)
            issues = validate_mapping(mapping, schema)
            if issues:
                raise ValidationError(
                    "El mapeo del conector está incompleto: "
                    + "; ".join(issue["message"] for issue in issues)
                )
            rows = self._filter_incremental(connector, result.rows)
            staged, stats = validate_batch(rows, mapping, schema)
            await self._check_relations_and_keys(tenant_id, dataset.id, schema, staged)
            stats = {
                "total": len(staged),
                "valid": sum(1 for row in staged if row.status == "valid"),
                "invalid": sum(1 for row in staged if row.status == "invalid"),
                "skipped": len(result.rows) - len(rows),
                "source_total": result.source_total,
                "fetched": len(result.rows),
            }
            changeset_id = None
            if staged:
                changeset = await self.changesets.add(
                    tenant_id=tenant_id,
                    dataset_id=dataset.id,
                    base_version_id=version.id,
                    title=f"Conector {connector.name}",
                    created_by=connector.created_by,
                )
                await self.changesets.replace_rows(
                    tenant_id=tenant_id,
                    dataset_id=dataset.id,
                    changeset_id=changeset.id,
                    rows=staged,
                )
                changeset_id = changeset.id
            now = self.clock.now()
            connector.last_run_at = now
            connector.failure_count = 0
            connector.next_run_at = self._next_run(connector.schedule_cron, connector.timezone, now)
            if connector.incremental_field and not connector.full_refresh:
                watermark_value = self._max_value(result.rows, connector.incremental_field)
                if watermark_value is not None:
                    connector.watermark = {
                        "field": connector.incremental_field,
                        "value": watermark_value,
                        "updated_at": now.isoformat(),
                    }
            if not connector.mapping:
                connector.mapping = mapping
            await self.connectors.update(connector)
            run = await self.runs.finish(
                run_id,
                status="success",
                stats={**stats, "changeset_id": str(changeset_id) if changeset_id else None},
                error=None,
                changeset_id=changeset_id,
            )
            await self._audit(
                None,
                action="connector.run_succeeded",
                connector_id=connector.id,
                tenant_id=tenant_id,
                after={**stats, "run_id": str(run_id)},
            )
            return run
        except Exception as exc:
            message = self._sanitize_error(connector, str(exc))
            now = self.clock.now()
            connector.last_run_at = now
            connector.failure_count += 1
            if connector.failure_count >= connector.max_failures:
                connector.enabled = False
            connector.next_run_at = self._next_run(connector.schedule_cron, connector.timezone, now)
            await self.connectors.update(connector)
            run = await self.runs.finish(
                run_id,
                status="failed",
                stats={},
                error=message[:2000],
                changeset_id=None,
            )
            await self._audit(
                None,
                action="connector.run_failed",
                connector_id=connector.id,
                tenant_id=tenant_id,
                after={
                    "error": message[:500],
                    "failure_count": connector.failure_count,
                    "enabled": connector.enabled,
                },
            )
            return run

    async def list_runs(self, actor: Actor, connector_id: UUID) -> list[ConnectorRun]:
        await self.get_connector(actor, connector_id)
        return await self.runs.list_for_connector(actor.tenant_id, connector_id)

    async def schedule_due(self) -> list[tuple[UUID, UUID, UUID]]:
        now = self.clock.now()
        connectors = await self.connectors.due(now)
        scheduled: list[tuple[UUID, UUID, UUID]] = []
        for connector in connectors:
            if await self.runs.has_running(connector.id):
                continue
            run = await self.runs.add(
                tenant_id=connector.tenant_id,
                connector_id=connector.id,
                trigger="schedule",
            )
            connector.next_run_at = self._next_run(connector.schedule_cron, connector.timezone, now)
            await self.connectors.update(connector)
            scheduled.append((run.id, connector.id, connector.tenant_id))
        return scheduled

    # Internos ------------------------------------------------------------

    async def _ensure_dataset(self, actor: Actor, dataset_id: UUID) -> None:
        dataset = await self.datasets.get(actor.tenant_id, dataset_id)
        if dataset is None:
            raise NotFoundError("Dataset no encontrado.")

    async def _fetch_connector(self, connector: Connector, *, max_rows: int) -> FetchResult:
        return await self._fetch(
            connector.type,
            connector.config,
            self._secrets(connector),
            max_rows=max_rows,
        )

    async def _fetch(
        self,
        connector_type: str,
        config: dict[str, Any],
        secrets: dict[str, Any],
        *,
        max_rows: int,
    ) -> FetchResult:
        if connector_type == "url":
            return await fetch_url(config, secrets, max_rows=max_rows)
        if connector_type == "ckan":
            return await fetch_ckan(config, secrets, max_rows=max_rows)
        if connector_type == "socrata":
            return await fetch_socrata(config, secrets, max_rows=max_rows)
        if connector_type == "rest":
            return await fetch_rest(config, secrets, max_rows=max_rows)
        if connector_type == "sql":
            return await fetch_sql(config, secrets, max_rows=max_rows)
        raise ValidationError("Tipo de conector no soportado.")

    async def _preview_payload(
        self, actor: Actor, result: FetchResult, dataset_id: UUID | None
    ) -> dict[str, Any]:
        mapping: dict[str, Any] = {}
        if dataset_id is not None:
            dataset = await self.datasets.get(actor.tenant_id, dataset_id)
            if dataset is not None:
                version = await self.versions.published(dataset.id)
                if version is not None:
                    mapping = suggest_mapping(result.columns, version.schema)
        return {
            "columns": [column.as_dict() for column in result.columns],
            "rows": [
                {
                    "row_number": row.row_number,
                    "values": row.values,
                    "geometry": row.geometry,
                }
                for row in result.rows[:10]
            ],
            "mapping": mapping,
            "source_total": result.source_total,
        }

    def _secrets(self, connector: Connector) -> dict[str, Any]:
        if not connector.secrets_encrypted:
            return {}
        try:
            return json.loads(decrypt_secret(self.security, connector.secrets_encrypted))
        except Exception:
            return {}

    def _sanitize_error(self, connector: Connector, message: str) -> str:
        sanitized = message
        for value in self._secrets(connector).values():
            if value:
                sanitized = sanitized.replace(str(value), "***")
        return sanitized

    def _next_run(self, cron: str, timezone: str, after: datetime) -> datetime | None:
        if not cron:
            return None
        try:
            local = after.astimezone(ZoneInfo(timezone))
            return croniter(cron, local).get_next(datetime).astimezone(UTC)
        except Exception:
            return None

    def _filter_incremental(self, connector: Connector, rows: list[Any]) -> list[Any]:
        field = connector.incremental_field
        if connector.full_refresh or not field:
            return rows
        watermark = (connector.watermark or {}).get("value")
        if watermark is None:
            return rows
        threshold = _comparable(watermark)
        return [
            row
            for row in rows
            if row.values.get(field) is not None and _comparable(row.values.get(field)) > threshold
        ]

    def _max_value(self, rows: list[Any], field: str) -> Any:
        values = [row.values.get(field) for row in rows if row.values.get(field) is not None]
        if not values:
            return None
        try:
            return max(values, key=_comparable)
        except TypeError:
            return None

    async def _check_relations_and_keys(
        self,
        tenant_id: UUID,
        dataset_id: UUID,
        schema: dict[str, Any],
        staged: list[Any],
    ) -> None:
        relation_fields = [
            field for field in schema.get("fields", []) if field.get("type") == "relation"
        ]
        upsert_mode = str(schema.get("upsert_mode") or "insert_only")
        for row in staged:
            if row.status != "valid":
                continue
            for field in relation_fields:
                value = row.attributes.get(str(field["name"]))
                if value is None:
                    continue
                try:
                    target = await self.records.get(tenant_id, UUID(str(value)))
                except (ValueError, TypeError):
                    target = None
                relation = field.get("relation") or {}
                if target is None or str(target.dataset_id) != str(relation.get("dataset_id")):
                    row.errors.append(
                        {
                            "field": str(field["name"]),
                            "code": "relation_not_found",
                            "message": "El registro relacionado no existe.",
                        }
                    )
            key = record_key(schema, row.attributes)
            if key:
                existing = await self.records.find_by_key(tenant_id, dataset_id, key)
                if existing is not None and upsert_mode != "upsert":
                    row.errors.append(
                        {
                            "field": "unique_key",
                            "code": "duplicate",
                            "message": "La clave ya existe en el dataset.",
                        }
                    )
                else:
                    row.operation = "upsert" if existing is not None else "insert"
            if row.errors:
                row.status = "invalid"

    async def _audit(
        self,
        actor: Actor | None,
        *,
        action: str,
        connector_id: UUID,
        tenant_id: UUID | None = None,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> None:
        await self.audit.record(
            tenant_id=tenant_id or (actor.tenant_id if actor else None),
            actor_type="user" if actor else "system",
            actor_id=actor.user_id if actor else None,
            actor_label=actor.email if actor else "connector-worker",
            action=action,
            entity_type="connector",
            entity_id=str(connector_id),
            before=before,
            after=after,
            request_id=request_id,
        )


def _comparable(value: Any) -> Any:
    if isinstance(value, (int, float)):
        return value
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return str(value)
