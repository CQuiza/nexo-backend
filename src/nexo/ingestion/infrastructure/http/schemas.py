from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from nexo.ingestion.infrastructure.models import IngestionJobModel


class JobResponse(BaseModel):
    id: UUID
    dataset_id: UUID
    status: str
    format: str
    filename: str
    size_bytes: int
    checksum: str | None
    columns: list[dict[str, Any]]
    mapping: dict[str, Any]
    preview: list[Any]
    stats: dict[str, Any]
    error: str | None
    changeset_id: UUID | None
    expires_at: datetime
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, job: IngestionJobModel) -> JobResponse:
        return cls(
            id=job.id,
            dataset_id=job.dataset_id,
            status=job.status,
            format=job.format,
            filename=job.filename,
            size_bytes=job.size_bytes,
            checksum=job.checksum,
            columns=list(job.columns or []),
            mapping=dict(job.mapping or {}),
            preview=list(job.preview or []),
            stats=dict(job.stats or {}),
            error=job.error,
            changeset_id=job.changeset_id,
            expires_at=job.expires_at,
            created_at=job.created_at,
            updated_at=job.updated_at,
        )


class JobCreateRequest(BaseModel):
    dataset_id: UUID
    filename: str = Field(min_length=1, max_length=300)
    size_bytes: int = Field(gt=0)
    content_type: str = Field(default="", max_length=120)


class JobCreatedResponse(BaseModel):
    job: JobResponse
    upload_url: str
    expires_at: datetime


class MappingRequest(BaseModel):
    mapping: dict[str, Any]
    options: dict[str, Any] = Field(default_factory=dict)
