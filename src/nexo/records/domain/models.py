from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID


@dataclass(frozen=True)
class RecordData:
    id: UUID
    dataset_id: UUID
    record_key: str
    attributes: dict[str, Any]
    geometry: dict[str, Any] | None
    revision: int
    is_deleted: bool
    created_at: datetime
    updated_at: datetime
    updated_version_id: UUID | None = None


@dataclass(frozen=True)
class RevisionData:
    id: int
    record_id: UUID
    operation: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    actor_label: str | None
    version_id: UUID | None
    created_at: datetime
