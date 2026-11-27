from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from nexo.records.domain.models import RecordData, RevisionData


class RecordResponse(BaseModel):
    id: UUID
    dataset_id: UUID
    record_key: str
    attributes: dict[str, Any]
    geometry: dict[str, Any] | None
    revision: int
    is_deleted: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_domain(cls, record: RecordData) -> RecordResponse:
        return cls(
            id=record.id,
            dataset_id=record.dataset_id,
            record_key=record.record_key,
            attributes=record.attributes,
            geometry=record.geometry,
            revision=record.revision,
            is_deleted=record.is_deleted,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )


class RecordPageResponse(BaseModel):
    items: list[RecordResponse]
    next_cursor: str | None
    total: int | None


class RecordCreateRequest(BaseModel):
    attributes: dict[str, Any] = Field(default_factory=dict)
    geometry: dict[str, Any] | None = None


class RecordUpdateRequest(BaseModel):
    attributes: dict[str, Any] = Field(default_factory=dict)
    geometry: dict[str, Any] | None = None
    expected_revision: int | None = None


class RecordDeleteRequest(BaseModel):
    expected_revision: int | None = None


class RevisionResponse(BaseModel):
    id: int
    record_id: UUID
    operation: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    actor_label: str | None
    version_id: UUID | None
    created_at: datetime

    @classmethod
    def from_domain(cls, revision: RevisionData) -> RevisionResponse:
        return cls(
            id=revision.id,
            record_id=revision.record_id,
            operation=revision.operation,
            before=revision.before,
            after=revision.after,
            actor_label=revision.actor_label,
            version_id=revision.version_id,
            created_at=revision.created_at,
        )


class RecordIndexResponse(BaseModel):
    created: int
    ready: int
    failed: int
    dropped: int
