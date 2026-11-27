from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from nexo.catalog.infrastructure.http.schemas import VersionSummary
from nexo.ingestion.infrastructure.models import ChangesetCommentModel, DatasetChangesetModel


class CommentResponse(BaseModel):
    id: UUID
    author_label: str | None
    body: str
    created_at: datetime

    @classmethod
    def from_model(cls, comment: ChangesetCommentModel) -> CommentResponse:
        return cls(
            id=comment.id,
            author_label=comment.author_label,
            body=comment.body,
            created_at=comment.created_at,
        )


class ChangesetResponse(BaseModel):
    id: UUID
    dataset_id: UUID
    dataset_name: str = ""
    status: str
    source: str
    title: str
    summary: str
    base_version_id: UUID | None
    published_version_id: UUID | None
    submitted_at: datetime | None
    reviewed_at: datetime | None
    rejection_reason: str | None
    created_by: UUID | None
    created_at: datetime
    updated_at: datetime
    counts: dict[str, Any] = Field(default_factory=dict)
    is_author: bool = False

    @classmethod
    def from_model(
        cls,
        changeset: DatasetChangesetModel,
        *,
        dataset_name: str = "",
        counts: dict[str, Any] | None = None,
        is_author: bool = False,
    ) -> ChangesetResponse:
        return cls(
            id=changeset.id,
            dataset_id=changeset.dataset_id,
            dataset_name=dataset_name,
            status=changeset.status,
            source=changeset.source,
            title=changeset.title,
            summary=changeset.summary,
            base_version_id=changeset.base_version_id,
            published_version_id=changeset.published_version_id,
            submitted_at=changeset.submitted_at,
            reviewed_at=changeset.reviewed_at,
            rejection_reason=changeset.rejection_reason,
            created_by=changeset.created_by,
            created_at=changeset.created_at,
            updated_at=changeset.updated_at,
            counts=counts or {},
            is_author=is_author,
        )


class ChangesetListResponse(BaseModel):
    items: list[ChangesetResponse]
    total: int


class ChangesetDetailResponse(BaseModel):
    changeset: ChangesetResponse
    comments: list[CommentResponse]


class CommentCreateRequest(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


class SubmitRequest(BaseModel):
    summary: str = Field(min_length=5, max_length=4000)


class RejectRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


class DiffItem(BaseModel):
    row_number: int
    record_key: str
    operation: str
    classification: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    changed_fields: list[dict[str, Any]]
    status: str


class SchemaDiff(BaseModel):
    added: list[str]
    removed: list[str]
    modified: list[str]


class DiffResponse(BaseModel):
    items: list[DiffItem]
    total: int
    summary: dict[str, Any]


class PublishResponse(BaseModel):
    changeset: ChangesetResponse
    version: VersionSummary
    applied: int


class RollbackRequest(BaseModel):
    target_version_id: UUID
    reason: str = Field(min_length=5, max_length=2000)
    emergency: bool = False
