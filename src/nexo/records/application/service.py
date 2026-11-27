from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text

from nexo.authorization.application.service import AuthorizationService
from nexo.authorization.domain.models import Actor, Resource
from nexo.catalog.domain.models import Dataset, DatasetVersion
from nexo.catalog.domain.schema import public_record, public_schema
from nexo.catalog.infrastructure.repositories import (
    DatasetRepository,
    FieldRepository,
    VersionRepository,
)
from nexo.records.application.ports import AuditPort
from nexo.records.domain.models import RecordData, RevisionData
from nexo.records.domain.validation import (
    FieldIssue,
    record_key,
    search_text,
    validate_record,
)
from nexo.records.infrastructure.indexes import RecordIndexService
from nexo.records.infrastructure.query import (
    parse_bbox,
    parse_filters,
    parse_sort,
)
from nexo.records.infrastructure.repositories import RecordRepository, RevisionRepository
from nexo.shared.domain.clock import Clock
from nexo.shared.domain.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)

EXPORT_LIMIT = 50_000


@dataclass(frozen=True)
class RecordPage:
    items: list[RecordData]
    next_cursor: str | None
    total: int | None


class RecordService:
    def __init__(
        self,
        *,
        authz: AuthorizationService,
        datasets: DatasetRepository,
        versions: VersionRepository,
        fields: FieldRepository,
        records: RecordRepository,
        revisions: RevisionRepository,
        indexes: RecordIndexService,
        audit: AuditPort,
        clock: Clock,
    ) -> None:
        self.authz = authz
        self.datasets = datasets
        self.versions = versions
        self.fields = fields
        self.records = records
        self.revisions = revisions
        self.indexes = indexes
        self.audit = audit
        self.clock = clock

    async def create(
        self,
        actor: Actor,
        dataset_id: UUID,
        *,
        attributes: dict[str, Any],
        geometry: dict[str, Any] | None,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> RecordData:
        dataset, version, schema = await self._write_context(actor, dataset_id)
        normalized, issues = validate_record(schema, attributes, geometry=geometry)
        await self._validate_relations(actor, schema, normalized, issues)
        await self._raise(issues)
        key = record_key(schema, normalized)
        existing = await self.records.find_by_key(actor.tenant_id, dataset.id, key) if key else None
        upsert_mode = str(schema.get("upsert_mode") or "insert_only")
        if existing is not None and upsert_mode != "upsert":
            raise ConflictError(
                "Ya existe un registro con esa clave.",
                errors=[{"field": "unique_key", "code": "duplicate", "message": key}],
            )
        if existing is not None:
            updated = await self.records.update_record(
                tenant_id=actor.tenant_id,
                record_id=existing.id,
                version_id=version.id,
                record_key=key,
                attributes=normalized,
                geometry=geometry,
                search_text=search_text(schema, normalized),
                actor_id=actor.user_id,
            )
            await self._revision(
                actor,
                dataset.id,
                existing.id,
                version.id,
                "upsert",
                existing,
                updated,
                request_id,
            )
            await self._audit(
                actor,
                action="record.upserted",
                entity_type="record",
                entity_id=updated.id,
                before={"attributes": existing.attributes},
                after={"attributes": updated.attributes},
                request_id=request_id,
                ip=ip,
                user_agent=user_agent,
            )
            return updated
        created = await self.records.insert(
            tenant_id=actor.tenant_id,
            dataset_id=dataset.id,
            version_id=version.id,
            record_key=key,
            attributes=normalized,
            geometry=geometry,
            search_text=search_text(schema, normalized),
            actor_id=actor.user_id,
        )
        await self._revision(
            actor, dataset.id, created.id, version.id, "insert", None, created, request_id
        )
        await self._audit(
            actor,
            action="record.created",
            entity_type="record",
            entity_id=created.id,
            after={"dataset_id": str(dataset.id), "record_key": created.record_key},
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return created

    async def update(
        self,
        actor: Actor,
        record_id: UUID,
        *,
        attributes: dict[str, Any],
        geometry: dict[str, Any] | None,
        expected_revision: int | None,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> RecordData:
        current = await self.records.get(actor.tenant_id, record_id)
        if current is None:
            raise NotFoundError("Registro no encontrado.")
        dataset, version, schema = await self._write_context(actor, current.dataset_id)
        if expected_revision is not None and expected_revision != current.revision:
            raise ConflictError(
                "El registro cambió desde que lo cargaste.",
                errors=[
                    {
                        "field": "expected_revision",
                        "code": "conflict",
                        "message": str(current.revision),
                    }
                ],
            )
        normalized, issues = validate_record(schema, attributes, geometry=geometry)
        await self._validate_relations(actor, schema, normalized, issues)
        await self._raise(issues)
        key = record_key(schema, normalized)
        if key and key != current.record_key:
            other = await self.records.find_by_key(actor.tenant_id, dataset.id, key)
            if other is not None and other.id != current.id:
                raise ConflictError("La nueva clave ya está en uso.")
        updated = await self.records.update_record(
            tenant_id=actor.tenant_id,
            record_id=current.id,
            version_id=version.id,
            record_key=key or current.record_key,
            attributes=normalized,
            geometry=geometry,
            search_text=search_text(schema, normalized),
            actor_id=actor.user_id,
        )
        await self._revision(
            actor,
            dataset.id,
            current.id,
            version.id,
            "update",
            current,
            updated,
            request_id,
        )
        await self._audit(
            actor,
            action="record.updated",
            entity_type="record",
            entity_id=current.id,
            before={"attributes": current.attributes},
            after={"attributes": updated.attributes},
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return updated

    async def delete(
        self,
        actor: Actor,
        record_id: UUID,
        *,
        expected_revision: int | None = None,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> RecordData:
        current = await self.records.get(actor.tenant_id, record_id)
        if current is None:
            raise NotFoundError("Registro no encontrado.")
        dataset, version, _schema = await self._write_context(actor, current.dataset_id)
        if expected_revision is not None and expected_revision != current.revision:
            raise ConflictError("El registro cambió desde que lo cargaste.")
        deleted = await self.records.soft_delete(
            tenant_id=actor.tenant_id,
            record_id=current.id,
            version_id=version.id,
            actor_id=actor.user_id,
        )
        await self._revision(
            actor,
            dataset.id,
            current.id,
            version.id,
            "delete",
            current,
            deleted,
            request_id,
        )
        await self._audit(
            actor,
            action="record.deleted",
            entity_type="record",
            entity_id=current.id,
            before={"attributes": current.attributes},
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return deleted

    async def list_records(
        self,
        actor: Actor,
        dataset_id: UUID,
        *,
        filters: list[str] | None = None,
        query: str | None = None,
        bbox: str | None = None,
        sort: str | None = None,
        cursor: str | None = None,
        limit: int = 100,
        include_total: bool = False,
    ) -> RecordPage:
        dataset, _version, schema = await self._read_context(actor, dataset_id)
        await self._set_timeout()
        specs = parse_filters(filters, schema)
        sort_field, direction = parse_sort(sort, schema)
        items, next_cursor, total = await self.records.list_records(
            tenant_id=actor.tenant_id,
            dataset_id=dataset.id,
            schema=schema,
            filters=specs,
            query=query,
            bbox=parse_bbox(bbox),
            sort_field=sort_field,
            direction=direction,
            cursor=cursor,
            limit=min(max(limit, 1), 1000),
            include_total=include_total,
        )
        return RecordPage(items=items, next_cursor=next_cursor, total=total)

    async def history(
        self,
        actor: Actor,
        record_id: UUID,
        *,
        limit: int = 50,
        before_id: int | None = None,
    ) -> list[RevisionData]:
        record = await self.records.get(actor.tenant_id, record_id, include_deleted=True)
        if record is None:
            raise NotFoundError("Registro no encontrado.")
        await self._read_context(actor, record.dataset_id)
        return await self.revisions.list_for_record(
            tenant_id=actor.tenant_id,
            record_id=record.id,
            limit=min(max(limit, 1), 200),
            before_id=before_id,
        )

    async def rebuild_indexes(self, actor: Actor, dataset_id: UUID) -> dict[str, int]:
        dataset, version, _schema = await self._write_context(actor, dataset_id)
        fields = await self.fields.list_for_version(version.id)
        result = await self.indexes.rebuild(
            tenant_id=actor.tenant_id, dataset_id=dataset.id, fields=fields
        )
        await self._audit(
            actor,
            action="record_indexes.rebuilt",
            entity_type="dataset",
            entity_id=dataset.id,
            after={**result, "fields": len(fields), "version": version.version_number},
            request_id=None,
            ip=None,
            user_agent=None,
        )
        return result

    async def public_export(
        self,
        tenant_id: UUID,
        dataset_id: UUID,
        *,
        fmt: str,
        filters: list[str] | None = None,
        query: str | None = None,
        bbox: str | None = None,
        sort: str | None = None,
    ) -> tuple[str, str, bytes]:
        dataset = await self.datasets.get(tenant_id, dataset_id)
        if dataset is None or dataset.status != "active" or dataset.visibility != "public":
            raise NotFoundError("Dataset no encontrado.")
        version = await self.versions.published(dataset.id)
        if version is None:
            raise NotFoundError("Dataset no encontrado.")
        schema = public_schema(version.schema)
        await self._set_timeout()
        specs = parse_filters(filters, schema)
        sort_field, direction = parse_sort(sort, schema)
        rows = await self.records.all_for_export(
            tenant_id=tenant_id,
            dataset_id=dataset.id,
            schema=schema,
            filters=specs,
            query=query,
            bbox=parse_bbox(bbox),
            sort_field=sort_field,
            direction=direction,
            limit=EXPORT_LIMIT,
        )
        if fmt == "csv":
            return (
                "text/csv; charset=utf-8",
                f"{dataset.slug}.csv",
                _to_csv(version.schema, rows, public_only=True),
            )
        if fmt == "geojson":
            return (
                "application/geo+json",
                f"{dataset.slug}.geojson",
                _to_geojson(version.schema, rows, public_only=True),
            )
        if fmt == "kml":
            return (
                "application/vnd.google-earth.kml+xml",
                f"{dataset.slug}.kml",
                _to_kml(version.schema, rows, public_only=True),
            )
        raise ValidationError("Formato de exportación no soportado.")

    async def export(
        self,
        actor: Actor,
        dataset_id: UUID,
        *,
        fmt: str,
        filters: list[str] | None = None,
        query: str | None = None,
        bbox: str | None = None,
        sort: str | None = None,
        public_only: bool = False,
    ) -> tuple[str, str, bytes]:
        dataset, _version, schema = await self._read_context(actor, dataset_id)
        await self._set_timeout()
        if public_only and dataset.visibility != "public":
            raise ForbiddenError("El dataset no es público.")
        specs = parse_filters(filters, schema)
        sort_field, direction = parse_sort(sort, schema)
        rows = await self.records.all_for_export(
            tenant_id=actor.tenant_id,
            dataset_id=dataset.id,
            schema=schema,
            filters=specs,
            query=query,
            bbox=parse_bbox(bbox),
            sort_field=sort_field,
            direction=direction,
            limit=EXPORT_LIMIT,
        )
        if fmt == "csv":
            content = _to_csv(schema, rows, public_only=public_only)
            return "text/csv; charset=utf-8", f"{dataset.slug}.csv", content
        if fmt == "geojson":
            content = _to_geojson(schema, rows, public_only=public_only)
            return "application/geo+json", f"{dataset.slug}.geojson", content
        if fmt == "kml":
            content = _to_kml(schema, rows, public_only=public_only)
            return "application/vnd.google-earth.kml+xml", f"{dataset.slug}.kml", content
        raise ValidationError("Formato de exportación no soportado.")

    async def _set_timeout(self) -> None:
        await self.records.session.execute(text("SET LOCAL statement_timeout = '5000ms'"))

    async def _read_context(
        self, actor: Actor, dataset_id: UUID
    ) -> tuple[Dataset, DatasetVersion, dict[str, Any]]:
        dataset = await self.datasets.get(actor.tenant_id, dataset_id)
        if dataset is None:
            raise NotFoundError("Dataset no encontrado.")
        if not await self.authz.can(
            actor,
            "dataset:read",
            Resource(type="dataset", id=dataset.id, dependency_id=dataset.dependency_id),
        ):
            raise NotFoundError("Dataset no encontrado.")
        version = await self.versions.published(dataset.id)
        if version is None:
            raise ConflictError("El dataset no tiene una versión publicada.")
        return dataset, version, version.schema

    async def _write_context(
        self, actor: Actor, dataset_id: UUID
    ) -> tuple[Dataset, DatasetVersion, dict[str, Any]]:
        dataset, version, schema = await self._read_context(actor, dataset_id)
        if dataset.status != "active":
            raise ConflictError("El dataset está archivado.")
        if not await self.authz.can(
            actor,
            "dataset:write",
            Resource(type="dataset", id=dataset.id, dependency_id=dataset.dependency_id),
        ):
            raise NotFoundError("Dataset no encontrado.")
        return dataset, version, schema

    async def _validate_relations(
        self,
        actor: Actor,
        schema: dict[str, Any],
        attributes: dict[str, Any],
        issues: list[FieldIssue],
    ) -> None:
        for field in schema.get("fields", []):
            if field.get("type") != "relation":
                continue
            value = attributes.get(str(field["name"]))
            if value is None:
                continue
            relation = field.get("relation") or {}
            try:
                target_dataset_id = UUID(str(relation.get("dataset_id")))
            except (TypeError, ValueError):
                issues.append(
                    FieldIssue(str(field["name"]), "invalid_relation", "Relación inválida.")
                )
                continue
            target = await self.records.get(actor.tenant_id, UUID(str(value)))
            if target is None or target.dataset_id != target_dataset_id:
                issues.append(
                    FieldIssue(
                        str(field["name"]),
                        "relation_not_found",
                        "El registro relacionado no existe.",
                    )
                )

    async def _raise(self, issues: list[FieldIssue]) -> None:
        if issues:
            raise ValidationError(
                "El registro no es válido.",
                errors=[issue.as_dict() for issue in issues],
            )

    async def _revision(
        self,
        actor: Actor,
        dataset_id: UUID,
        record_id: UUID,
        version_id: UUID,
        operation: str,
        before: RecordData | None,
        after: RecordData | None,
        request_id: str | None,
    ) -> None:
        await self.revisions.add(
            tenant_id=actor.tenant_id,
            dataset_id=dataset_id,
            record_id=record_id,
            version_id=version_id,
            operation=operation,
            before=_snapshot(before),
            after=_snapshot(after),
            actor_id=actor.user_id,
            actor_label=actor.email,
        )

    async def _audit(
        self,
        actor: Actor,
        *,
        action: str,
        entity_type: str,
        entity_id: object,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        request_id: str | None,
        ip: str | None,
        user_agent: str | None,
    ) -> None:
        await self.audit.record(
            tenant_id=actor.tenant_id,
            actor_type="user",
            actor_id=actor.user_id,
            actor_label=actor.email,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            before=before,
            after=after,
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )


def _snapshot(record: RecordData | None) -> dict[str, Any] | None:
    if record is None:
        return None
    return {
        "record_key": record.record_key,
        "attributes": record.attributes,
        "geometry": record.geometry,
        "revision": record.revision,
        "is_deleted": record.is_deleted,
    }


def _visible_fields(schema: dict[str, Any], *, public_only: bool) -> list[dict[str, Any]]:
    fields = schema.get("fields", [])
    if not public_only:
        return [field for field in fields if field.get("type") != "geo"]
    return [field for field in fields if field.get("is_public") and field.get("type") != "geo"]


def _row_attributes(
    schema: dict[str, Any], record: RecordData, *, public_only: bool
) -> dict[str, Any]:
    return public_record(record.attributes, schema) if public_only else record.attributes


def _to_csv(schema: dict[str, Any], rows: list[RecordData], *, public_only: bool) -> bytes:
    fields = _visible_fields(schema, public_only=public_only)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([field.get("label") or field["name"] for field in fields] + ["geometry"])
    for record in rows:
        attributes = _row_attributes(schema, record, public_only=public_only)
        writer.writerow(
            [_format_csv(attributes.get(str(field["name"]))) for field in fields]
            + [json.dumps(record.geometry) if record.geometry else ""]
        )
    return buffer.getvalue().encode("utf-8")


def _to_geojson(schema: dict[str, Any], rows: list[RecordData], *, public_only: bool) -> bytes:
    features = []
    for record in rows:
        attributes = _row_attributes(schema, record, public_only=public_only)
        geometry = None
        if public_only:
            geo_fields = [
                field
                for field in schema.get("fields", [])
                if field.get("type") == "geo" and field.get("is_public")
            ]
            geometry = record.geometry if geo_fields else None
        else:
            geometry = record.geometry
        features.append(
            {
                "type": "Feature",
                "id": str(record.id),
                "geometry": geometry,
                "properties": attributes,
            }
        )
    payload = {"type": "FeatureCollection", "features": features}
    return json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")


def _to_kml(schema: dict[str, Any], rows: list[RecordData], *, public_only: bool) -> bytes:
    placemarks = []
    for record in rows:
        attributes = _row_attributes(schema, record, public_only=public_only)
        if not record.geometry:
            continue
        geometry = record.geometry
        if geometry.get("type") != "Point":
            continue
        coordinates = geometry.get("coordinates") or []
        if len(coordinates) < 2:
            continue
        name = str(attributes.get("nombre")) if attributes.get("nombre") else str(record.id)
        placemarks.append(
            f"<Placemark><name>{_xml(name)}</name>"
            f"<Point><coordinates>{coordinates[0]},{coordinates[1]},0</coordinates></Point>"
            f"</Placemark>"
        )
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
        + "".join(placemarks)
        + "</Document></kml>"
    )
    return document.encode("utf-8")


def _format_csv(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _xml(value: str) -> str:
    return (
        value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )
