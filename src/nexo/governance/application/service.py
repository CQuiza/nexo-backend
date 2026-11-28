from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import update

from nexo.audit.infrastructure.service import AuditService
from nexo.authorization.application.service import AuthorizationService
from nexo.authorization.domain.models import Actor, Resource
from nexo.bootstrap.settings import Settings
from nexo.catalog.domain.schema import field_map, schema_hash
from nexo.catalog.infrastructure.repositories import (
    DatasetRepository,
    FieldRepository,
    VersionRepository,
)
from nexo.governance.infrastructure.repositories import GovernanceRepository
from nexo.ingestion.domain.models import StagedRow
from nexo.ingestion.infrastructure.models import DatasetChangesetModel
from nexo.ingestion.infrastructure.repositories import ChangesetRepository
from nexo.records.domain.validation import record_key, search_text
from nexo.records.infrastructure.repositories import RecordRepository, RevisionRepository
from nexo.shared.domain.clock import Clock
from nexo.shared.domain.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from nexo.shared.domain.geometry import geometry_dimension, schema_geometry_dimension
from nexo.shared.infrastructure.db import Database
from nexo.shared.infrastructure.outbox import OutboxRepository
from nexo.shared.infrastructure.rate_limit import RedisCache

GOVERNANCE_READ = "governance:read"
GOVERNANCE_SUBMIT = "governance:submit"
GOVERNANCE_APPROVE = "governance:approve"


@dataclass(frozen=True)
class DiffEntry:
    row_number: int
    record_key: str
    operation: str
    classification: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    changed_fields: tuple[dict[str, Any], ...]
    status: str


class GovernanceService:
    def __init__(
        self,
        *,
        authz: AuthorizationService,
        governance: GovernanceRepository,
        changesets: ChangesetRepository,
        datasets: DatasetRepository,
        versions: VersionRepository,
        fields: FieldRepository,
        records: RecordRepository,
        revisions: RevisionRepository,
        audit: AuditService,
        outbox: OutboxRepository,
        clock: Clock,
        settings: Settings,
        cache: RedisCache | None = None,
    ) -> None:
        self.authz = authz
        self.governance = governance
        self.changesets = changesets
        self.datasets = datasets
        self.versions = versions
        self.fields = fields
        self.records = records
        self.revisions = revisions
        self.audit = audit
        self.outbox = outbox
        self.clock = clock
        self.settings = settings
        self.cache = cache

    # Listado y detalle --------------------------------------------------

    async def list_changesets(
        self,
        actor: Actor,
        *,
        dataset_id: UUID | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[tuple[DatasetChangesetModel, str, dict[str, int]]], int]:
        await self.authz.ensure(actor, GOVERNANCE_READ)
        return await self.governance.list_changesets(
            actor.tenant_id,
            dataset_id=dataset_id,
            status=status,
            limit=limit,
            offset=offset,
        )

    async def detail(self, actor: Actor, changeset_id: UUID) -> dict[str, Any]:
        await self.authz.ensure(actor, GOVERNANCE_READ)
        changeset = await self._get(actor, changeset_id)
        counts = await self.governance.row_counts(changeset.id)
        comments = await self.governance.comments(changeset.id)
        return {
            "changeset": changeset,
            "dataset_name": await self.governance.dataset_name(
                actor.tenant_id, changeset.dataset_id
            ),
            "counts": counts,
            "comments": comments,
            "is_author": changeset.created_by == actor.user_id,
        }

    async def add_comment(
        self, actor: Actor, changeset_id: UUID, body: str, *, request_id: str | None = None
    ) -> Any:
        await self.authz.ensure(actor, GOVERNANCE_READ)
        changeset = await self._get(actor, changeset_id)
        if not body.strip():
            raise ValidationError("El comentario no puede estar vacío.")
        comment = await self.governance.add_comment(
            tenant_id=actor.tenant_id,
            changeset_id=changeset.id,
            author_id=actor.user_id,
            author_label=actor.email,
            body=body.strip(),
        )
        await self._audit(
            actor,
            "governance.comment_added",
            changeset.id,
            request_id=request_id,
        )
        return comment

    # Diff ---------------------------------------------------------------

    async def diff(
        self,
        actor: Actor,
        changeset_id: UUID,
        *,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
    ) -> dict[str, Any]:
        await self.authz.ensure(actor, GOVERNANCE_READ)
        changeset = await self._get(actor, changeset_id)
        rows = await self.governance.rows_page(
            changeset.id, limit=limit, offset=offset, status=status
        )
        base = await self._base_version(actor, changeset)
        page = await self._classify(actor, changeset.dataset_id, rows, base)
        summary, field_changes = await self._diff_summary(actor, changeset, base)
        if changeset.schema is not None and base is not None:
            summary["schema"] = _schema_diff(base.schema, changeset.schema)
        else:
            summary["schema"] = {"added": [], "removed": [], "modified": []}
        summary["changed_fields"] = field_changes
        return {
            "items": [entry.__dict__ for entry in page],
            "total": sum(
                summary.get(key, 0) for key in ("added", "changed", "removed", "unchanged")
            ),
            "summary": summary,
        }

    async def _classify(
        self,
        actor: Actor,
        dataset_id: UUID,
        rows: list[Any],
        base: Any,
    ) -> list[DiffEntry]:
        keys = [row.record_key for row in rows if row.record_key]
        existing = await self.governance.records_by_keys(actor.tenant_id, dataset_id, keys)
        entries: list[DiffEntry] = []
        for row in rows:
            before = existing.get(row.record_key)
            before_attributes = dict(before.attributes) if before else None
            after_attributes = dict(row.attributes)
            if row.operation == "delete":
                classification = "removed" if before else "unchanged"
            elif before is None:
                classification = "added"
            elif before_attributes == after_attributes:
                classification = "unchanged"
            else:
                classification = "changed"
            changed = []
            if classification == "changed":
                for name in sorted(
                    set((before_attributes or {}).keys()) | set(after_attributes.keys())
                ):
                    old = (before_attributes or {}).get(name)
                    new = after_attributes.get(name)
                    if old != new:
                        changed.append({"field": name, "before": old, "after": new})
            entries.append(
                DiffEntry(
                    row_number=row.row_number,
                    record_key=row.record_key,
                    operation=row.operation,
                    classification=classification,
                    before=before_attributes,
                    after=None if row.operation == "delete" else after_attributes,
                    changed_fields=tuple(changed),
                    status=row.status,
                )
            )
        return entries

    async def _diff_summary(
        self, actor: Actor, changeset: DatasetChangesetModel, base: Any
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        counts: dict[str, Any] = {
            "added": 0,
            "changed": 0,
            "removed": 0,
            "unchanged": 0,
            "invalid": 0,
        }
        changed_fields: dict[str, dict[str, Any]] = {}
        after_id = 0
        while True:
            chunk = await self.governance.rows_chunk(changeset.id, after_id=after_id, limit=1000)
            if not chunk:
                break
            after_id = chunk[-1].id
            keys = [row.record_key for row in chunk if row.record_key]
            existing = await self.governance.records_by_keys(
                actor.tenant_id, changeset.dataset_id, keys
            )
            for row in chunk:
                if row.status != "valid":
                    counts["invalid"] += 1
                    continue
                before = existing.get(row.record_key)
                if row.operation == "delete":
                    classification = "removed" if before else "unchanged"
                elif before is None:
                    classification = "added"
                elif dict(before.attributes) == dict(row.attributes):
                    classification = "unchanged"
                else:
                    classification = "changed"
                    for name in set(before.attributes) | set(row.attributes):
                        if before.attributes.get(name) != row.attributes.get(name):
                            changed_fields[name] = {
                                "before": before.attributes.get(name),
                                "after": row.attributes.get(name),
                            }
                counts[classification] += 1
        schema = await self._schema_diff_for(actor, changeset, base)
        counts["schema"] = schema
        return counts, [
            {"field": name, **values} for name, values in sorted(changed_fields.items())
        ]

    async def _schema_diff_for(
        self, actor: Actor, changeset: DatasetChangesetModel, base: Any
    ) -> dict[str, Any]:
        if changeset.schema is None or base is None:
            return {"added": [], "removed": [], "modified": []}
        return _schema_diff(base.schema, changeset.schema)

    # Estados ------------------------------------------------------------

    async def submit(
        self,
        actor: Actor,
        changeset_id: UUID,
        *,
        summary: str,
        request_id: str | None = None,
    ) -> DatasetChangesetModel:
        changeset = await self._get(actor, changeset_id)
        await self._ensure_author(actor, changeset)
        dataset = await self._dataset(actor, changeset.dataset_id)
        await self.authz.ensure(
            actor,
            GOVERNANCE_SUBMIT,
            Resource(
                type="dataset",
                id=dataset.id,
                dependency_id=dataset.dependency_id,
            ),
        )
        if changeset.status == "submitted":
            return changeset
        if changeset.status not in {"draft", "stale", "rejected"}:
            raise ConflictError("El changeset no se puede enviar en su estado actual.")
        if not summary.strip():
            raise ValidationError("El resumen de revisión es obligatorio.")
        counts = await self.governance.row_counts(changeset.id)
        if counts.get("valid", 0) == 0:
            raise ValidationError("El changeset no tiene filas válidas.")
        if (
            changeset.base_version_id is None
            or dataset.current_version_id != changeset.base_version_id
        ):
            await self._mark_stale(actor.tenant_id, changeset.id)
            raise ConflictError("La versión base cambió. Rebase el changeset.")
        if changeset.schema is not None:
            await self._validate_schema_change(changeset, actor)
        changeset.status = "submitted"
        changeset.summary = summary.strip()
        changeset.submitted_at = self.clock.now()
        changeset.submitted_by = actor.user_id
        changeset.rejection_reason = None
        await self.governance.save(changeset)
        await self.outbox.append(
            actor.tenant_id,
            "changeset.submitted",
            {
                "changeset_id": str(changeset.id),
                "dataset_id": str(changeset.dataset_id),
                "author_id": str(changeset.created_by) if changeset.created_by else None,
            },
        )
        await self._audit(actor, "governance.submitted", changeset.id, request_id=request_id)
        return changeset

    async def start_review(
        self, actor: Actor, changeset_id: UUID, *, request_id: str | None = None
    ) -> DatasetChangesetModel:
        await self.authz.ensure(actor, GOVERNANCE_APPROVE)
        changeset = await self._get(actor, changeset_id)
        if changeset.status not in {"submitted", "in_review"}:
            raise ConflictError("El changeset no está pendiente de revisión.")
        changeset.status = "in_review"
        await self.governance.save(changeset)
        await self._audit(actor, "governance.review_started", changeset.id, request_id=request_id)
        return changeset

    async def approve(
        self, actor: Actor, changeset_id: UUID, *, request_id: str | None = None
    ) -> DatasetChangesetModel:
        await self.authz.ensure(actor, GOVERNANCE_APPROVE)
        changeset = await self._get(actor, changeset_id)
        if changeset.created_by == actor.user_id:
            raise ForbiddenError("No puedes aprobar tu propio changeset.")
        if changeset.status not in {"submitted", "in_review"}:
            raise ConflictError("El changeset no está pendiente de aprobación.")
        dataset = await self._dataset(actor, changeset.dataset_id)
        if dataset.current_version_id != changeset.base_version_id:
            await self._mark_stale(actor.tenant_id, changeset.id)
            raise ConflictError("La versión base cambió. El changeset quedó obsoleto.")
        counts = await self.governance.row_counts(changeset.id)
        if counts.get("valid", 0) == 0:
            raise ValidationError("El changeset no tiene filas válidas.")
        changeset.status = "approved"
        changeset.reviewed_at = self.clock.now()
        changeset.reviewed_by = actor.user_id
        await self.governance.save(changeset)
        await self.outbox.append(
            actor.tenant_id,
            "changeset.approved",
            {"changeset_id": str(changeset.id), "dataset_id": str(changeset.dataset_id)},
        )
        await self._audit(actor, "governance.approved", changeset.id, request_id=request_id)
        return changeset

    async def reject(
        self,
        actor: Actor,
        changeset_id: UUID,
        *,
        reason: str,
        request_id: str | None = None,
    ) -> DatasetChangesetModel:
        await self.authz.ensure(actor, GOVERNANCE_APPROVE)
        changeset = await self._get(actor, changeset_id)
        if changeset.created_by == actor.user_id:
            raise ForbiddenError("No puedes revisar tu propio changeset.")
        if changeset.status not in {"submitted", "in_review"}:
            raise ConflictError("El changeset no está pendiente de revisión.")
        if not reason.strip():
            raise ValidationError("El rechazo exige un motivo.")
        changeset.status = "rejected"
        changeset.rejection_reason = reason.strip()
        changeset.reviewed_at = self.clock.now()
        changeset.reviewed_by = actor.user_id
        await self.governance.save(changeset)
        await self.outbox.append(
            actor.tenant_id,
            "changeset.rejected",
            {"changeset_id": str(changeset.id), "reason": reason.strip()},
        )
        await self._audit(actor, "governance.rejected", changeset.id, request_id=request_id)
        return changeset

    async def reopen(
        self, actor: Actor, changeset_id: UUID, *, request_id: str | None = None
    ) -> DatasetChangesetModel:
        changeset = await self._get(actor, changeset_id)
        await self._ensure_author(actor, changeset)
        if changeset.status not in {"rejected", "stale"}:
            raise ConflictError("Solo se reabren changesets rechazados u obsoletos.")
        changeset.status = "draft"
        changeset.rejection_reason = None
        changeset.reviewed_at = None
        changeset.reviewed_by = None
        await self.governance.save(changeset)
        await self._audit(actor, "governance.reopened", changeset.id, request_id=request_id)
        return changeset

    async def rebase(
        self,
        actor: Actor,
        changeset_id: UUID,
        *,
        request_id: str | None = None,
    ) -> DatasetChangesetModel:
        changeset = await self._get(actor, changeset_id)
        await self._ensure_author(actor, changeset)
        if changeset.status not in {"stale", "rejected", "draft"}:
            raise ConflictError("Solo se rebasan changesets abiertos u obsoletos.")
        dataset = await self._dataset(actor, changeset.dataset_id)
        if dataset.current_version_id is None:
            raise ConflictError("El dataset no tiene versión publicada.")
        if changeset.base_version_id == dataset.current_version_id:
            return changeset
        if changeset.schema is not None:
            changeset.base_version_id = dataset.current_version_id
            await self._validate_schema_change(changeset, actor)
        rows: list[StagedRow] = []
        after_id = 0
        while True:
            chunk = await self.governance.rows_chunk(changeset.id, after_id=after_id, limit=1000)
            if not chunk:
                break
            after_id = chunk[-1].id
            for row in chunk:
                operation = row.operation
                if row.status == "valid" and operation != "delete":
                    existing = (
                        await self.records.find_by_key(actor.tenant_id, dataset.id, row.record_key)
                        if row.record_key
                        else None
                    )
                    operation = "insert" if existing is None else "upsert"
                rows.append(
                    StagedRow(
                        row_number=row.row_number,
                        record_key=row.record_key,
                        attributes=dict(row.attributes),
                        geometry=row.geometry,
                        errors=list(row.errors or []),
                        status=row.status,
                        operation=operation,
                    )
                )
        await self.changesets.replace_rows(
            tenant_id=actor.tenant_id,
            dataset_id=dataset.id,
            changeset_id=changeset.id,
            rows=rows,
        )
        changeset.base_version_id = dataset.current_version_id
        changeset.status = "draft"
        changeset.rejection_reason = None
        changeset.reviewed_at = None
        changeset.reviewed_by = None
        await self.governance.save(changeset)
        await self._audit(
            actor,
            "governance.rebased",
            changeset.id,
            after={"base_version_id": str(dataset.current_version_id), "rows": len(rows)},
            request_id=request_id,
        )
        return changeset

    async def cancel(
        self, actor: Actor, changeset_id: UUID, *, request_id: str | None = None
    ) -> DatasetChangesetModel:
        changeset = await self._get(actor, changeset_id)
        await self._ensure_author(actor, changeset)
        if changeset.status in {"applied", "cancelled"}:
            raise ConflictError("El changeset ya está cerrado.")
        changeset.status = "cancelled"
        await self.governance.save(changeset)
        await self._audit(actor, "governance.cancelled", changeset.id, request_id=request_id)
        return changeset

    # Publicación --------------------------------------------------------

    async def publish(
        self, actor: Actor, changeset_id: UUID, *, request_id: str | None = None
    ) -> dict[str, Any]:
        await self.authz.ensure(actor, GOVERNANCE_APPROVE)
        changeset = await self._get(actor, changeset_id)
        if changeset.status != "approved":
            raise ConflictError("El changeset debe estar aprobado para publicar.")
        dataset = await self._dataset(actor, changeset.dataset_id)
        if dataset.current_version_id != changeset.base_version_id:
            await self._mark_stale(actor.tenant_id, changeset.id)
            raise ConflictError("La versión base cambió. El changeset quedó obsoleto.")
        base = (
            await self.versions.get(actor.tenant_id, changeset.base_version_id)
            if changeset.base_version_id
            else None
        )
        if base is None:
            raise ConflictError("La versión base no existe.")
        schema = changeset.schema or base.schema
        if changeset.schema is not None:
            await self._validate_schema_change(changeset, actor)

        number = await self.versions.max_number(dataset.id) + 1
        version = await self.versions.add(
            tenant_id=actor.tenant_id,
            dataset_id=dataset.id,
            version_number=number,
            schema=schema,
            schema_hash=schema_hash(schema),
            base_version_id=base.id,
            created_by=actor.user_id,
            changeset_id=changeset.id,
        )
        await self.fields.replace(
            tenant_id=actor.tenant_id,
            dataset_id=dataset.id,
            version_id=version.id,
            schema=schema,
        )
        applied = 0
        rows: list[Any] = []
        after_id = 0
        while True:
            chunk = await self.governance.rows_chunk(changeset.id, after_id=after_id, limit=1000)
            if not chunk:
                break
            after_id = chunk[-1].id
            rows.extend(row for row in chunk if row.status == "valid")
        for row in sorted(rows, key=lambda item: item.row_number):
            key = row.record_key or record_key(schema, row.attributes)
            existing = (
                await self.records.find_by_key(actor.tenant_id, dataset.id, key) if key else None
            )
            if row.operation == "delete":
                if existing is None:
                    continue
                deleted = await self.records.soft_delete(
                    tenant_id=actor.tenant_id,
                    record_id=existing.id,
                    version_id=version.id,
                    actor_id=actor.user_id,
                )
                await self.revisions.add(
                    tenant_id=actor.tenant_id,
                    dataset_id=dataset.id,
                    record_id=existing.id,
                    version_id=version.id,
                    operation="delete",
                    before=_snapshot(existing),
                    after=_snapshot(deleted),
                    actor_id=actor.user_id,
                    actor_label=actor.email,
                )
                applied += 1
                continue
            if row.geometry is not None:
                expected_dimension = schema_geometry_dimension(schema)
                actual_dimension = geometry_dimension(row.geometry)
                if actual_dimension and actual_dimension != expected_dimension:
                    raise ValidationError(
                        f"La fila {row.row_number} tiene geometría {actual_dimension}D "
                        f"y el esquema espera {expected_dimension}D."
                    )
            if existing is not None and row.operation == "insert":
                raise ConflictError(f"La clave '{key}' ya existe en la versión base.")
            if existing is not None:
                updated = await self.records.update_record(
                    tenant_id=actor.tenant_id,
                    record_id=existing.id,
                    version_id=version.id,
                    record_key=key,
                    attributes=dict(row.attributes),
                    geometry=row.geometry,
                    search_text=search_text(schema, row.attributes),
                    actor_id=actor.user_id,
                )
                await self.revisions.add(
                    tenant_id=actor.tenant_id,
                    dataset_id=dataset.id,
                    record_id=existing.id,
                    version_id=version.id,
                    operation="update",
                    before=_snapshot(existing),
                    after=_snapshot(updated),
                    actor_id=actor.user_id,
                    actor_label=actor.email,
                )
            else:
                created = await self.records.insert(
                    tenant_id=actor.tenant_id,
                    dataset_id=dataset.id,
                    version_id=version.id,
                    record_key=key,
                    attributes=dict(row.attributes),
                    geometry=row.geometry,
                    search_text=search_text(schema, row.attributes),
                    actor_id=actor.user_id,
                )
                await self.revisions.add(
                    tenant_id=actor.tenant_id,
                    dataset_id=dataset.id,
                    record_id=created.id,
                    version_id=version.id,
                    operation="insert",
                    before=None,
                    after=_snapshot(created),
                    actor_id=actor.user_id,
                    actor_label=actor.email,
                )
            applied += 1

        await self.versions.supersede_others(dataset.id, version.id)
        published = await self.versions.publish(version.id, self.clock.now())
        dataset.current_version_id = published.id
        await self.datasets.update(dataset)
        await self.governance.invalidate_analytics_cache(actor.tenant_id, dataset.id)
        if self.cache is not None:
            await self.cache.delete_prefix(f"analytics:{actor.tenant_id}:{dataset.id}:")
        changeset.status = "applied"
        changeset.published_version_id = published.id
        await self.governance.save(changeset)
        await self.outbox.append(
            actor.tenant_id,
            "dataset.published",
            {
                "dataset_id": str(dataset.id),
                "version_id": str(published.id),
                "version_number": published.version_number,
                "changeset_id": str(changeset.id),
                "rows": applied,
            },
        )
        await self.outbox.append(
            actor.tenant_id,
            "dataset.cache_invalidate",
            {"dataset_id": str(dataset.id), "version_id": str(published.id)},
        )
        await self._audit(
            actor,
            "governance.published",
            changeset.id,
            after={"version_id": str(published.id), "rows": applied},
            request_id=request_id,
        )
        return {
            "changeset": changeset,
            "version": published,
            "applied": applied,
        }

    async def rollback(
        self,
        actor: Actor,
        dataset_id: UUID,
        *,
        target_version_id: UUID,
        reason: str,
        emergency: bool = False,
        request_id: str | None = None,
    ) -> DatasetChangesetModel:
        await self.authz.ensure(actor, GOVERNANCE_APPROVE)
        dataset = await self._dataset(actor, dataset_id)
        target = await self.versions.get(actor.tenant_id, target_version_id)
        if target is None or target.dataset_id != dataset.id:
            raise NotFoundError("La versión objetivo no existe.")
        if dataset.current_version_id is None:
            raise ConflictError("El dataset no tiene versión publicada.")
        current = await self.versions.get(actor.tenant_id, dataset.current_version_id)
        if current is None or target.version_number >= current.version_number:
            raise ConflictError("La versión objetivo debe ser anterior a la actual.")
        versions = await self.versions.list_for_dataset(dataset.id)
        newer_ids = [
            version.id for version in versions if version.version_number > target.version_number
        ]
        revisions = await self.governance.revisions_for_versions(dataset.id, newer_ids)
        restored: dict[str, Any] = {}
        for revision in sorted(revisions, key=lambda item: item.id, reverse=True):
            before = revision.before
            after = revision.after
            key = (before or after or {}).get("record_key")
            if not key or key in restored:
                continue
            restored[key] = before
        now = self.clock.now()
        changeset = await self.changesets.add(
            tenant_id=actor.tenant_id,
            dataset_id=dataset.id,
            base_version_id=current.id,
            title=f"Rollback a v{target.version_number}",
            created_by=actor.user_id,
            source="rollback",
        )
        staged: list[StagedRow] = []
        for key, before in restored.items():
            if before is None:
                staged.append(
                    StagedRow(
                        row_number=len(staged) + 1,
                        record_key=key,
                        attributes={},
                        geometry=None,
                        errors=[],
                        status="valid",
                        operation="delete",
                    )
                )
            else:
                staged.append(
                    StagedRow(
                        row_number=len(staged) + 1,
                        record_key=key,
                        attributes=dict(before.get("attributes") or {}),
                        geometry=before.get("geometry"),
                        errors=[],
                        status="valid",
                        operation="upsert",
                    )
                )
        await self.changesets.replace_rows(
            tenant_id=actor.tenant_id,
            dataset_id=dataset.id,
            changeset_id=changeset.id,
            rows=staged,
        )
        changeset.summary = reason.strip()
        if emergency:
            if not actor.is_org_admin:
                raise ForbiddenError("Solo un org_admin puede forzar un rollback de emergencia.")
            changeset.status = "approved"
            changeset.reviewed_at = now
            changeset.reviewed_by = actor.user_id
            await self._audit(
                actor,
                "governance.rollback_emergency",
                changeset.id,
                after={"reason": reason.strip(), "target": str(target.id)},
                request_id=request_id,
            )
        await self.governance.save(changeset)
        await self._audit(
            actor,
            "governance.rollback_created",
            changeset.id,
            after={"target_version_id": str(target.id), "rows": len(staged)},
            request_id=request_id,
        )
        return changeset

    # Internos -----------------------------------------------------------

    async def _mark_stale(self, tenant_id: UUID, changeset_id: UUID) -> None:
        database = Database(self.settings.app_database_url or self.settings.database_url)
        try:
            async with database.session_for_tenant(
                tenant_id, actor_label="governance-stale"
            ) as session:
                await session.execute(
                    update(DatasetChangesetModel)
                    .where(DatasetChangesetModel.id == changeset_id)
                    .values(status="stale", updated_at=self.clock.now())
                )
        finally:
            await database.dispose()

    async def _get(self, actor: Actor, changeset_id: UUID) -> DatasetChangesetModel:
        changeset = await self.governance.get(actor.tenant_id, changeset_id)
        if changeset is None:
            raise NotFoundError("Changeset no encontrado.")
        return changeset

    async def _dataset(self, actor: Actor, dataset_id: UUID) -> Any:
        dataset = await self.datasets.get(actor.tenant_id, dataset_id)
        if dataset is None:
            raise NotFoundError("Dataset no encontrado.")
        return dataset

    async def _base_version(self, actor: Actor, changeset: DatasetChangesetModel) -> Any:
        if changeset.base_version_id is None:
            return None
        return await self.versions.get(actor.tenant_id, changeset.base_version_id)

    async def _ensure_author(self, actor: Actor, changeset: DatasetChangesetModel) -> None:
        if changeset.created_by != actor.user_id and not actor.is_org_admin:
            raise ForbiddenError("Solo el autor puede modificar este changeset.")

    async def _validate_schema_change(self, changeset: DatasetChangesetModel, actor: Actor) -> None:
        from nexo.catalog.domain.schema import (
            validate_evolution,
            validate_schema,
        )

        base = (
            await self.versions.get(actor.tenant_id, changeset.base_version_id)
            if changeset.base_version_id
            else None
        )
        issues = validate_schema(changeset.schema or {})
        issues.extend(validate_evolution(base.schema if base else None, changeset.schema or {}))
        if issues:
            raise ValidationError(
                "El esquema del changeset no es válido.",
                errors=[issue.as_dict() for issue in issues],
            )

    async def _audit(
        self,
        actor: Actor,
        action: str,
        changeset_id: UUID,
        *,
        after: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> None:
        await self.audit.record(
            tenant_id=actor.tenant_id,
            actor_type="user",
            actor_id=actor.user_id,
            actor_label=actor.email,
            action=action,
            entity_type="dataset_changeset",
            entity_id=str(changeset_id),
            after=after,
            request_id=request_id,
        )


def _snapshot(record: Any) -> dict[str, Any]:
    return {
        "record_key": record.record_key,
        "attributes": record.attributes,
        "geometry": record.geometry,
        "revision": record.revision,
        "is_deleted": record.is_deleted,
    }


def _schema_diff(base: dict[str, Any], proposed: dict[str, Any]) -> dict[str, Any]:
    base_fields = field_map(base)
    proposed_fields = field_map(proposed)
    added = sorted(set(proposed_fields) - set(base_fields))
    removed = sorted(set(base_fields) - set(proposed_fields))
    modified = sorted(
        name
        for name in set(base_fields) & set(proposed_fields)
        if base_fields[name] != proposed_fields[name]
    )
    return {"added": added, "removed": removed, "modified": modified}
