from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

VISIBILITIES = {"private", "internal", "public"}
DATASET_STATUSES = {"active", "archived"}
VERSION_STATUSES = {"draft", "published", "superseded"}


@dataclass
class Category:
    id: UUID
    tenant_id: UUID
    key: str
    name: str
    description: str = ""
    position: int = 0


@dataclass
class Dataset:
    id: UUID
    tenant_id: UUID
    slug: str
    name: str
    description: str = ""
    dependency_id: UUID | None = None
    category_id: UUID | None = None
    visibility: str = "private"
    status: str = "active"
    license: str = ""
    tags: list[str] = field(default_factory=list)
    dcat: dict[str, Any] = field(default_factory=dict)
    style: dict[str, Any] = field(default_factory=dict)
    current_version_id: UUID | None = None
    created_by: UUID | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    archived_at: datetime | None = None


@dataclass
class DatasetVersion:
    id: UUID
    tenant_id: UUID
    dataset_id: UUID
    version_number: int
    status: str = "draft"
    schema: dict[str, Any] = field(default_factory=dict)
    schema_hash: str = ""
    base_version_id: UUID | None = None
    changeset_id: UUID | None = None
    created_by: UUID | None = None
    published_at: datetime | None = None
    stats: dict[str, Any] = field(default_factory=dict)
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class DatasetField:
    id: UUID
    tenant_id: UUID
    dataset_id: UUID
    version_id: UUID
    name: str
    label: str
    type: str
    required: bool = False
    is_public: bool = False
    masking: str = "none"
    searchable: bool = False
    sortable: bool = False
    filterable: bool = False
    aggregatable: bool = False
    options: list[Any] = field(default_factory=list)
    validation: dict[str, Any] = field(default_factory=dict)
    relation: dict[str, Any] | None = None
    style: dict[str, Any] | None = None
    geo_role: str | None = None
    dimension: str = "2d"
    position: int = 0
    default_value: Any = None
    help_text: str = ""
    is_key: bool = False
