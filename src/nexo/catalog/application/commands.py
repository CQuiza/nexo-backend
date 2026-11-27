from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from nexo.catalog.domain.models import Dataset, DatasetField, DatasetVersion


@dataclass(frozen=True)
class CreateCategoryCommand:
    key: str
    name: str
    description: str = ""
    position: int = 0


@dataclass(frozen=True)
class CreateDatasetCommand:
    slug: str
    name: str
    description: str = ""
    dependency_id: UUID | None = None
    category_id: UUID | None = None
    visibility: str = "private"
    license: str = ""
    tags: tuple[str, ...] = ()
    dcat: dict[str, Any] = field(default_factory=dict)
    style: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class UpdateDatasetCommand:
    name: str | None = None
    description: str | None = None
    dependency_id: UUID | None = None
    category_id: UUID | None = None
    set_dependency: bool = False
    set_category: bool = False
    visibility: str | None = None
    license: str | None = None
    tags: tuple[str, ...] | None = None
    dcat: dict[str, Any] | None = None
    style: dict[str, Any] | None = None


@dataclass(frozen=True)
class CreateVersionCommand:
    base_version_id: UUID | None = None


@dataclass(frozen=True)
class ValidateSchemaCommand:
    schema: dict[str, Any]
    dataset_id: UUID | None = None
    base_version_id: UUID | None = None


@dataclass(frozen=True)
class CatalogItem:
    dataset: Dataset
    published_version: DatasetVersion | None
    draft_version: DatasetVersion | None
    field_count: int


@dataclass(frozen=True)
class DatasetDetail:
    dataset: Dataset
    versions: tuple[DatasetVersion, ...]
    published: DatasetVersion | None
    draft: DatasetVersion | None
    fields: tuple[DatasetField, ...]
