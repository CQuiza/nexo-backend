from __future__ import annotations

import asyncio
import csv
import io
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import UUID

from nexo.authorization.application.service import AuthorizationService
from nexo.authorization.domain.models import Actor, Resource
from nexo.bootstrap.settings import Settings
from nexo.catalog.domain.models import Dataset
from nexo.catalog.infrastructure.repositories import DatasetRepository, VersionRepository
from nexo.ingestion.application.ports import AuditPort
from nexo.ingestion.domain.mapping import suggest_mapping, validate_mapping
from nexo.ingestion.domain.security import (
    sanitize_filename,
    sha256_file,
    validate_content,
    validate_upload_request,
)
from nexo.ingestion.domain.validation import validate_batch
from nexo.ingestion.infrastructure.models import IngestionJobModel
from nexo.ingestion.infrastructure.parsers import parse_file
from nexo.ingestion.infrastructure.repositories import ChangesetRepository, JobRepository
from nexo.records.domain.validation import record_key
from nexo.records.infrastructure.repositories import RecordRepository
from nexo.shared.domain.clock import Clock
from nexo.shared.domain.errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from nexo.shared.infrastructure.storage import ObjectStorage


@dataclass(frozen=True)
class JobCreated:
    job: IngestionJobModel
    upload_url: str
    expires_at: datetime


class IngestionService:
    def __init__(
        self,
        *,
        authz: AuthorizationService,
        jobs: JobRepository,
        changesets: ChangesetRepository,
        datasets: DatasetRepository,
        versions: VersionRepository,
        records: RecordRepository,
        storage: ObjectStorage,
        audit: AuditPort,
        clock: Clock,
        settings: Settings,
    ) -> None:
        self.authz = authz
        self.jobs = jobs
        self.changesets = changesets
        self.datasets = datasets
        self.versions = versions
        self.records = records
        self.storage = storage
        self.audit = audit
        self.clock = clock
        self.settings = settings

    async def create_job(
        self,
        actor: Actor,
        *,
        dataset_id: UUID,
        filename: str,
        size_bytes: int,
        content_type: str,
        request_id: str | None = None,
    ) -> JobCreated:
        dataset = await self._dataset_for_write(actor, dataset_id)
        clean_name = sanitize_filename(filename)
        fmt = validate_upload_request(
            filename=clean_name,
            size_bytes=size_bytes,
            content_type=content_type,
            max_bytes=self.settings.ingestion_max_bytes,
        )
        expires_at = self.clock.now() + timedelta(hours=self.settings.ingestion_expire_hours)
        job = await self.jobs.add(
            tenant_id=actor.tenant_id,
            dataset_id=dataset.id,
            fmt=fmt,
            filename=clean_name,
            object_key="",
            content_type=content_type,
            size_bytes=size_bytes,
            created_by=actor.user_id,
            expires_at=expires_at,
        )
        object_key = f"tenants/{actor.tenant_id}/ingestion/{job.id}/{clean_name}"
        job.object_key = object_key
        await self.jobs.update(job, object_key=object_key)
        upload_url = (
            f"/api/v1/ingestion/jobs/{job.id}/upload"
            if self.settings.storage_backend == "memory"
            else self.storage.presigned_put(
                object_key,
                content_type=content_type or "application/octet-stream",
                expires_seconds=self.settings.upload_expire_minutes * 60,
            )
        )
        await self._audit(
            actor,
            action="ingestion.job_created",
            job_id=job.id,
            after={"dataset_id": str(dataset.id), "format": fmt, "size": size_bytes},
            request_id=request_id,
        )
        return JobCreated(job=job, upload_url=upload_url, expires_at=expires_at)

    async def store_upload(self, actor: Actor, job_id: UUID, data: bytes) -> None:
        job = await self._writable_upload(actor, job_id)
        if len(data) == 0:
            raise ValidationError("El archivo está vacío.")
        if len(data) > job.size_bytes:
            raise ValidationError("El archivo supera el tamaño declarado.")
        await asyncio.to_thread(
            self.storage.put_bytes, job.object_key, data, job.content_type
        )

    async def store_upload_file(
        self, actor: Actor, job_id: UUID, fileobj: Any, size_bytes: int
    ) -> None:
        job = await self._writable_upload(actor, job_id)
        if size_bytes == 0:
            raise ValidationError("El archivo está vacío.")
        if size_bytes > job.size_bytes:
            raise ValidationError("El archivo supera el tamaño declarado.")
        fileobj.seek(0)
        await asyncio.to_thread(
            self.storage.upload_fileobj,
            job.object_key,
            fileobj,
            content_type=job.content_type,
        )

    async def _writable_upload(self, actor: Actor, job_id: UUID) -> IngestionJobModel:
        job = await self._job_for_write(actor, job_id)
        if job.status != "queued":
            raise ConflictError("El job ya no acepta subidas.")
        if not job.object_key:
            raise ConflictError("El job no tiene una ruta de almacenamiento.")
        return job

    async def confirm_upload(
        self, actor: Actor, job_id: UUID, *, request_id: str | None = None
    ) -> IngestionJobModel:
        job = await self._job_for_write(actor, job_id)
        if job.status != "queued":
            raise ConflictError("El job ya fue confirmado.")
        if not self.storage.exists(job.object_key):
            raise ValidationError("El archivo no está en el almacenamiento.")
        await self.jobs.update(job, status="running")
        await self._audit(
            actor,
            action="ingestion.upload_confirmed",
            job_id=job.id,
            request_id=request_id,
        )
        return job

    async def parse_job(self, job_id: UUID, *, tenant_id: UUID) -> IngestionJobModel:
        job = await self.jobs.get(tenant_id, job_id)
        if job is None:
            raise NotFoundError("Job no encontrado.")
        if job.status in {"cancelled", "expired", "staged"}:
            return job
        await self.jobs.update(job, status="running", error=None)
        try:
            with TemporaryDirectory(prefix="nexo-ingest-") as temp:
                local = Path(temp) / f"source.{_suffix(job.format)}"
                self.storage.download_to(job.object_key, local)
                validate_content(local, job.format)
                if job.size_bytes and local.stat().st_size > job.size_bytes * 1.01 + 1024:
                    raise ValidationError("El archivo excede el tamaño declarado.")
                checksum = sha256_file(local)
                parsed = parse_file(
                    local,
                    job.format,
                    max_rows=self.settings.ingestion_max_rows,
                )
                dataset = await self.datasets.get(tenant_id, job.dataset_id)
                if dataset is None:
                    raise NotFoundError("Dataset no encontrado.")
                version = await self.versions.published(dataset.id)
                schema = version.schema if version else {"fields": []}
                mapping = suggest_mapping(parsed.columns, schema)
                preview = [
                    {
                        "row_number": row.row_number,
                        "values": row.values,
                        "geometry": row.geometry,
                    }
                    for row in parsed.rows[:10]
                ]
                await self.jobs.update(
                    job,
                    status="awaiting_mapping",
                    columns=[column.as_dict() for column in parsed.columns],
                    mapping=mapping,
                    preview=preview,
                    checksum=checksum,
                    stats={
                        "total_rows": parsed.total_rows,
                        "parsed_rows": len(parsed.rows),
                        "truncated": parsed.truncated,
                        "warnings": parsed.warnings,
                    },
                )
                await self._audit(
                    None,
                    action="ingestion.parsed",
                    job_id=job.id,
                    tenant_id=tenant_id,
                    after={
                        "rows": parsed.total_rows,
                        "format": job.format,
                        "truncated": parsed.truncated,
                    },
                )
                return job
        except Exception as exc:
            await self.jobs.update(job, status="failed", error=str(exc)[:2000])
            await self._audit(
                None,
                action="ingestion.failed",
                job_id=job.id,
                tenant_id=tenant_id,
                after={"error": str(exc)[:500]},
            )
            return job

    async def set_mapping(
        self,
        actor: Actor,
        job_id: UUID,
        mapping: dict[str, Any],
        *,
        request_id: str | None = None,
    ) -> IngestionJobModel:
        job = await self._job_for_write(actor, job_id)
        if job.status not in {"awaiting_mapping", "validated", "failed"}:
            raise ConflictError("El job no está listo para mapeo.")
        dataset = await self._dataset_for_write(actor, job.dataset_id)
        version = await self.versions.published(dataset.id)
        if version is None:
            raise ConflictError("El dataset no tiene una versión publicada.")
        schema = version.schema
        issues = validate_mapping(mapping, schema)
        if issues:
            raise ValidationError(
                "El mapeo está incompleto.",
                errors=[{**issue, "field": issue.get("field", "mapping")} for issue in issues],
            )
        await self.jobs.update(job, mapping=mapping, status="running", error=None)
        with TemporaryDirectory(prefix="nexo-ingest-") as temp:
            local = Path(temp) / f"source.{_suffix(job.format)}"
            self.storage.download_to(job.object_key, local)
            parsed = parse_file(local, job.format, max_rows=self.settings.ingestion_max_rows)
        staged, stats = validate_batch(parsed.rows, mapping, schema)
        await self._check_relations_and_keys(actor, dataset, schema, staged)
        stats = {
            "total": len(staged),
            "valid": sum(1 for row in staged if row.status == "valid"),
            "invalid": sum(1 for row in staged if row.status == "invalid"),
            "skipped": 0,
            "source_rows": parsed.total_rows,
            "truncated": parsed.truncated,
        }
        changeset = (
            await self.changesets.get(actor.tenant_id, job.changeset_id)
            if job.changeset_id
            else None
        )
        if changeset is None:
            changeset = await self.changesets.add(
                tenant_id=actor.tenant_id,
                dataset_id=dataset.id,
                base_version_id=version.id,
                title=f"Ingesta {job.filename}",
                created_by=actor.user_id,
            )
        await self.changesets.replace_rows(
            tenant_id=actor.tenant_id,
            dataset_id=dataset.id,
            changeset_id=changeset.id,
            rows=staged,
        )
        preview = [
            {
                "row_number": row.row_number,
                "attributes": row.attributes,
                "geometry": row.geometry,
                "status": row.status,
                "errors": row.errors,
            }
            for row in staged[:20]
        ]
        await self.jobs.update(
            job,
            status="validated",
            stats=stats,
            preview=preview,
            changeset_id=changeset.id,
        )
        await self._audit(
            actor,
            action="ingestion.validated",
            job_id=job.id,
            after={**stats, "changeset_id": str(changeset.id)},
            request_id=request_id,
        )
        return job

    async def stage(
        self, actor: Actor, job_id: UUID, *, request_id: str | None = None
    ) -> IngestionJobModel:
        job = await self._job_for_write(actor, job_id)
        if job.status != "validated" or job.changeset_id is None:
            raise ConflictError("El job no tiene una validación completa.")
        counts = await self.changesets.counts(job.changeset_id)
        if counts.get("valid", 0) == 0:
            raise ValidationError("No hay filas válidas para enviar a staging.")
        changeset = await self.changesets.get(actor.tenant_id, job.changeset_id)
        if changeset is None:
            raise NotFoundError("Changeset no encontrado.")
        changeset.summary = (
            f"{counts.get('valid', 0)} filas válidas, {counts.get('invalid', 0)} con errores."
        )
        changeset.title = f"Ingesta {job.filename}"
        await self.jobs.update(job, status="staged")
        await self._audit(
            actor,
            action="ingestion.staged",
            job_id=job.id,
            after={"changeset_id": str(changeset.id), **counts},
            request_id=request_id,
        )
        return job

    async def cancel(self, actor: Actor, job_id: UUID) -> IngestionJobModel:
        job = await self._job_for_write(actor, job_id)
        if job.status in {"staged", "cancelled", "expired"}:
            raise ConflictError("El job no se puede cancelar en su estado actual.")
        self.storage.delete(job.object_key)
        if job.changeset_id:
            await self.changesets.delete(actor.tenant_id, job.changeset_id)
        await self.jobs.update(job, status="cancelled", error="Cancelado por el usuario.")
        await self._audit(actor, action="ingestion.cancelled", job_id=job.id)
        return job

    async def retry(self, actor: Actor, job_id: UUID) -> IngestionJobModel:
        job = await self._job_for_write(actor, job_id)
        if job.status not in {"failed", "cancelled"}:
            raise ConflictError("Solo se reintentan jobs fallidos o cancelados.")
        await self.jobs.update(job, status="queued", error=None)
        await self._audit(actor, action="ingestion.retried", job_id=job.id)
        return job

    async def mark_failed(
        self, actor: Actor, job_id: UUID, error: str, *, request_id: str | None = None
    ) -> IngestionJobModel:
        job = await self._job_for_write(actor, job_id)
        await self.jobs.update(job, status="failed", error=error[:2000])
        await self._audit(
            actor,
            action="ingestion.failed",
            job_id=job.id,
            after={"error": error[:500]},
            request_id=request_id,
        )
        return job

    async def cleanup_expired(self, *, limit: int = 100) -> int:
        expired = await self.jobs.list_expired(self.clock.now(), limit=limit)
        for job in expired:
            self.storage.delete(job.object_key)
            if job.changeset_id:
                await self.changesets.delete(job.tenant_id, job.changeset_id)
            await self.jobs.update(job, status="expired")
            await self._audit(
                None,
                action="ingestion.expired",
                job_id=job.id,
                tenant_id=job.tenant_id,
            )
        return len(expired)

    async def errors_csv(self, actor: Actor, job_id: UUID) -> bytes:
        job = await self._job_for_read(actor, job_id)
        if job.changeset_id is None:
            raise NotFoundError("El job no tiene validación.")
        rows = await self.changesets.error_rows(job.changeset_id)
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["fila", "campos", "errores", "atributos"])
        for row in rows:
            writer.writerow(
                [
                    row.row_number,
                    ", ".join(sorted({error.get("field", "") for error in row.errors})),
                    " | ".join(error.get("message", "") for error in row.errors),
                    str(row.attributes),
                ]
            )
        return buffer.getvalue().encode("utf-8")

    async def preview(self, actor: Actor, job_id: UUID, *, limit: int = 20) -> list[Any]:
        job = await self._job_for_read(actor, job_id)
        return job.preview[: max(1, min(limit, 100))]

    async def list_jobs(
        self, actor: Actor, dataset_id: UUID | None = None
    ) -> list[IngestionJobModel]:
        if dataset_id is not None:
            await self._dataset_for_read(actor, dataset_id)
        return await self.jobs.list_for_dataset(actor.tenant_id, dataset_id)

    async def get_job(self, actor: Actor, job_id: UUID) -> IngestionJobModel:
        return await self._job_for_read(actor, job_id)

    async def _check_relations_and_keys(
        self,
        actor: Actor,
        dataset: Dataset,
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
                    target = await self.records.get(actor.tenant_id, UUID(str(value)))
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
                existing = await self.records.find_by_key(actor.tenant_id, dataset.id, key)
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

    async def _dataset_for_read(self, actor: Actor, dataset_id: UUID) -> Dataset:
        dataset = await self.datasets.get(actor.tenant_id, dataset_id)
        if dataset is None:
            raise NotFoundError("Dataset no encontrado.")
        if not await self.authz.can(
            actor,
            "dataset:read",
            Resource(type="dataset", id=dataset.id, dependency_id=dataset.dependency_id),
        ):
            raise NotFoundError("Dataset no encontrado.")
        return dataset

    async def _dataset_for_write(self, actor: Actor, dataset_id: UUID) -> Dataset:
        dataset = await self._dataset_for_read(actor, dataset_id)
        if not await self.authz.can(
            actor,
            "dataset:write",
            Resource(type="dataset", id=dataset.id, dependency_id=dataset.dependency_id),
        ):
            raise NotFoundError("Dataset no encontrado.")
        return dataset

    async def _job_for_read(self, actor: Actor, job_id: UUID) -> IngestionJobModel:
        job = await self.jobs.get(actor.tenant_id, job_id)
        if job is None:
            raise NotFoundError("Job no encontrado.")
        await self._dataset_for_read(actor, job.dataset_id)
        return job

    async def _job_for_write(self, actor: Actor, job_id: UUID) -> IngestionJobModel:
        job = await self._job_for_read(actor, job_id)
        await self._dataset_for_write(actor, job.dataset_id)
        return job

    async def _audit(
        self,
        actor: Actor | None,
        *,
        action: str,
        job_id: UUID,
        tenant_id: UUID | None = None,
        after: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> None:
        await self.audit.record(
            tenant_id=tenant_id or (actor.tenant_id if actor else None),
            actor_type="user" if actor else "system",
            actor_id=actor.user_id if actor else None,
            actor_label=actor.email if actor else "ingestion-worker",
            action=action,
            entity_type="ingestion_job",
            entity_id=str(job_id),
            after=after,
            request_id=request_id,
        )


def _suffix(fmt: str) -> str:
    return "zip" if fmt == "shapefile" else fmt
