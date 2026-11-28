from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from nexo.catalog.domain.models import (
    Category,
    Dataset,
    DatasetField,
    DatasetVersion,
)


class CategoryResponse(BaseModel):
    id: UUID
    key: str
    name: str
    description: str
    position: int

    @classmethod
    def from_domain(cls, category: Category) -> CategoryResponse:
        return cls(
            id=category.id,
            key=category.key,
            name=category.name,
            description=category.description,
            position=category.position,
        )


class CategoryCreateRequest(BaseModel):
    key: str = Field(min_length=2, max_length=41)
    name: str = Field(min_length=2, max_length=200)
    description: str = Field(default="", max_length=1000)
    position: int = Field(default=0, ge=0, le=10000)


class DatasetResponse(BaseModel):
    id: UUID
    slug: str
    name: str
    description: str
    dependency_id: UUID | None
    category_id: UUID | None
    visibility: str
    status: str
    license: str
    tags: list[str]
    dcat: dict[str, Any]
    style: dict[str, Any]
    current_version_id: UUID | None
    created_at: datetime | None
    updated_at: datetime | None

    @classmethod
    def from_domain(cls, dataset: Dataset) -> DatasetResponse:
        return cls(
            id=dataset.id,
            slug=dataset.slug,
            name=dataset.name,
            description=dataset.description,
            dependency_id=dataset.dependency_id,
            category_id=dataset.category_id,
            visibility=dataset.visibility,
            status=dataset.status,
            license=dataset.license,
            tags=dataset.tags,
            dcat=dataset.dcat,
            style=dataset.style,
            current_version_id=dataset.current_version_id,
            created_at=dataset.created_at,
            updated_at=dataset.updated_at,
        )


class DatasetCreateRequest(BaseModel):
    slug: str = Field(min_length=3, max_length=63)
    name: str = Field(min_length=2, max_length=200)
    description: str = Field(default="", max_length=5000)
    dependency_id: UUID | None = None
    category_id: UUID | None = None
    visibility: str = Field(default="private", pattern="^(private|internal|public)$")
    license: str = Field(default="", max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=30)
    dcat: dict[str, Any] = Field(default_factory=dict)
    style: dict[str, Any] = Field(default_factory=dict)


class DatasetUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    dependency_id: UUID | None = None
    category_id: UUID | None = None
    visibility: str | None = Field(default=None, pattern="^(private|internal|public)$")
    license: str | None = Field(default=None, max_length=200)
    tags: list[str] | None = Field(default=None, max_length=30)
    dcat: dict[str, Any] | None = None
    style: dict[str, Any] | None = None


class VersionSummary(BaseModel):
    id: UUID
    version_number: int
    status: str
    schema_hash: str
    published_at: datetime | None

    @classmethod
    def from_domain(cls, version: DatasetVersion) -> VersionSummary:
        return cls(
            id=version.id,
            version_number=version.version_number,
            status=version.status,
            schema_hash=version.schema_hash,
            published_at=version.published_at,
        )


class VersionResponse(VersionSummary):
    dataset_id: UUID
    base_version_id: UUID | None
    changeset_id: UUID | None
    schema_: dict[str, Any] = Field(alias="schema")
    stats: dict[str, Any]

    model_config = ConfigDict(populate_by_name=True)
    created_at: datetime | None

    @classmethod
    def from_domain(cls, version: DatasetVersion) -> VersionResponse:
        return cls(
            id=version.id,
            dataset_id=version.dataset_id,
            version_number=version.version_number,
            status=version.status,
            schema_hash=version.schema_hash,
            base_version_id=version.base_version_id,
            changeset_id=version.changeset_id,
            schema_=version.schema,
            stats=version.stats,
            published_at=version.published_at,
            created_at=version.created_at,
        )


class FieldResponse(BaseModel):
    id: UUID
    name: str
    label: str
    type: str
    required: bool
    is_public: bool
    masking: str
    searchable: bool
    sortable: bool
    filterable: bool
    aggregatable: bool
    options: list[Any]
    validation: dict[str, Any]
    relation: dict[str, Any] | None
    style: dict[str, Any] | None
    geo_role: str | None
    dimension: str
    position: int
    default_value: Any
    help_text: str
    is_key: bool

    @classmethod
    def from_domain(cls, field: DatasetField) -> FieldResponse:
        return cls(
            id=field.id,
            name=field.name,
            label=field.label,
            type=field.type,
            required=field.required,
            is_public=field.is_public,
            masking=field.masking,
            searchable=field.searchable,
            sortable=field.sortable,
            filterable=field.filterable,
            aggregatable=field.aggregatable,
            options=field.options,
            validation=field.validation,
            relation=field.relation,
            style=field.style,
            geo_role=field.geo_role,
            dimension=field.dimension,
            position=field.position,
            default_value=field.default_value,
            help_text=field.help_text,
            is_key=field.is_key,
        )


class CatalogItemResponse(BaseModel):
    dataset: DatasetResponse
    published_version: VersionSummary | None
    draft_version: VersionSummary | None
    field_count: int


class CatalogListResponse(BaseModel):
    items: list[CatalogItemResponse]
    total: int


class VersionCreateRequest(BaseModel):
    base_version_id: UUID | None = None


class DatasetCreateResponse(BaseModel):
    dataset: DatasetResponse
    draft_version: VersionResponse


class DatasetDetailResponse(BaseModel):
    dataset: DatasetResponse
    versions: list[VersionSummary]
    published: VersionResponse | None
    draft: VersionResponse | None
    fields: list[FieldResponse]


class VersionDetailResponse(BaseModel):
    version: VersionResponse
    fields: list[FieldResponse]


class SchemaUpdateRequest(BaseModel):
    schema_: dict[str, Any] = Field(alias="schema")

    model_config = ConfigDict(populate_by_name=True)


class SchemaValidateRequest(BaseModel):
    schema_: dict[str, Any] = Field(alias="schema")

    model_config = ConfigDict(populate_by_name=True)
    dataset_id: UUID | None = None
    base_version_id: UUID | None = None


class SchemaIssue(BaseModel):
    field: str
    code: str
    message: str


class SchemaValidateResponse(BaseModel):
    valid: bool
    errors: list[SchemaIssue]


class PublicDatasetResponse(BaseModel):
    dataset: dict[str, Any]
    version: int
    schema_: dict[str, Any] = Field(alias="schema")

    model_config = ConfigDict(populate_by_name=True)
