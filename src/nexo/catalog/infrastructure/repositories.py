from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.catalog.domain.models import (
    Category,
    Dataset,
    DatasetField,
    DatasetVersion,
)
from nexo.catalog.infrastructure.models import (
    CategoryModel,
    DatasetFieldIndexModel,
    DatasetFieldModel,
    DatasetModel,
    DatasetVersionModel,
)
from nexo.shared.domain.ids import uuid7
from nexo.shared.domain.pagination import PageParams


def _category(row: CategoryModel) -> Category:
    return Category(
        id=row.id,
        tenant_id=row.tenant_id,
        key=row.key,
        name=row.name,
        description=row.description,
        position=row.position,
    )


def _dataset(row: DatasetModel) -> Dataset:
    return Dataset(
        id=row.id,
        tenant_id=row.tenant_id,
        slug=row.slug,
        name=row.name,
        description=row.description,
        dependency_id=row.dependency_id,
        category_id=row.category_id,
        visibility=row.visibility,
        status=row.status,
        license=row.license,
        tags=list(row.tags or []),
        dcat=dict(row.dcat or {}),
        style=dict(row.style or {}),
        current_version_id=row.current_version_id,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
        archived_at=row.archived_at,
    )


def _version(row: DatasetVersionModel) -> DatasetVersion:
    return DatasetVersion(
        id=row.id,
        tenant_id=row.tenant_id,
        dataset_id=row.dataset_id,
        version_number=row.version_number,
        status=row.status,
        schema=dict(row.schema or {}),
        schema_hash=row.schema_hash,
        base_version_id=row.base_version_id,
        changeset_id=row.changeset_id,
        created_by=row.created_by,
        published_at=row.published_at,
        stats=dict(row.stats or {}),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _field(row: DatasetFieldModel) -> DatasetField:
    return DatasetField(
        id=row.id,
        tenant_id=row.tenant_id,
        dataset_id=row.dataset_id,
        version_id=row.version_id,
        name=row.name,
        label=row.label,
        type=row.type,
        required=row.required,
        is_public=row.is_public,
        masking=row.masking,
        searchable=row.searchable,
        sortable=row.sortable,
        filterable=row.filterable,
        aggregatable=row.aggregatable,
        options=list(row.options or []),
        validation=dict(row.validation or {}),
        relation=dict(row.relation) if row.relation else None,
        style=dict(row.style) if row.style else None,
        geo_role=row.geo_role,
        dimension=row.dimension or "2d",
        position=row.position,
        default_value=row.default_value,
        help_text=row.help_text,
        is_key=row.is_key,
    )


class CategoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(self, tenant_id: UUID) -> list[Category]:
        rows = (
            await self.session.scalars(
                select(CategoryModel)
                .where(CategoryModel.tenant_id == tenant_id)
                .order_by(CategoryModel.position, CategoryModel.name)
            )
        ).all()
        return [_category(row) for row in rows]

    async def get(self, tenant_id: UUID, category_id: UUID) -> Category | None:
        row = await self.session.get(CategoryModel, category_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return _category(row)

    async def get_by_key(self, tenant_id: UUID, key: str) -> Category | None:
        row = (
            await self.session.execute(
                select(CategoryModel).where(
                    CategoryModel.tenant_id == tenant_id, CategoryModel.key == key
                )
            )
        ).scalar_one_or_none()
        return _category(row) if row else None

    async def add(
        self,
        *,
        tenant_id: UUID,
        key: str,
        name: str,
        description: str = "",
        position: int = 0,
    ) -> Category:
        row = CategoryModel(
            id=uuid7(),
            tenant_id=tenant_id,
            key=key,
            name=name,
            description=description,
            position=position,
        )
        self.session.add(row)
        await self.session.flush()
        return _category(row)


class DatasetRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_all(
        self,
        tenant_id: UUID,
        params: PageParams,
        *,
        status: str | None = None,
        visibility: str | None = None,
        dependency_id: UUID | None = None,
        category_id: UUID | None = None,
        tag: str | None = None,
    ) -> tuple[list[Dataset], int]:
        stmt = select(DatasetModel).where(DatasetModel.tenant_id == tenant_id)
        if status is not None:
            stmt = stmt.where(DatasetModel.status == status)
        if visibility is not None:
            stmt = stmt.where(DatasetModel.visibility == visibility)
        if dependency_id is not None:
            stmt = stmt.where(DatasetModel.dependency_id == dependency_id)
        if category_id is not None:
            stmt = stmt.where(DatasetModel.category_id == category_id)
        if tag:
            stmt = stmt.where(DatasetModel.tags.contains([tag]))
        if params.query:
            pattern = f"%{params.query.strip()}%"
            stmt = stmt.where(
                DatasetModel.name.ilike(pattern)
                | DatasetModel.slug.ilike(pattern)
                | DatasetModel.description.ilike(pattern)
            )
        total = int(
            (
                await self.session.execute(select(func.count()).select_from(stmt.subquery()))
            ).scalar_one()
        )
        rows = (
            await self.session.scalars(
                stmt.order_by(DatasetModel.updated_at.desc())
                .limit(params.limit)
                .offset(params.offset)
            )
        ).all()
        return [_dataset(row) for row in rows], total

    async def list_public(
        self,
        tenant_id: UUID,
        params: PageParams,
        *,
        category_id: UUID | None = None,
        tag: str | None = None,
    ) -> tuple[list[tuple[Dataset, DatasetVersion]], int]:
        stmt = (
            select(DatasetModel, DatasetVersionModel)
            .join(
                DatasetVersionModel,
                (DatasetVersionModel.dataset_id == DatasetModel.id)
                & (DatasetVersionModel.status == "published"),
            )
            .where(
                DatasetModel.tenant_id == tenant_id,
                DatasetModel.status == "active",
                DatasetModel.visibility == "public",
            )
        )
        if category_id is not None:
            stmt = stmt.where(DatasetModel.category_id == category_id)
        if tag:
            stmt = stmt.where(DatasetModel.tags.contains([tag]))
        if params.query:
            pattern = f"%{params.query.strip()}%"
            stmt = stmt.where(
                DatasetModel.name.ilike(pattern)
                | DatasetModel.slug.ilike(pattern)
                | DatasetModel.description.ilike(pattern)
            )
        total = int(
            (
                await self.session.execute(select(func.count()).select_from(stmt.subquery()))
            ).scalar_one()
        )
        rows = (
            await self.session.execute(
                stmt.order_by(DatasetModel.updated_at.desc())
                .limit(params.limit)
                .offset(params.offset)
            )
        ).all()
        return [(_dataset(row[0]), _version(row[1])) for row in rows], total

    async def get(self, tenant_id: UUID, dataset_id: UUID) -> Dataset | None:
        row = await self.session.get(DatasetModel, dataset_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return _dataset(row)

    async def get_by_slug(self, tenant_id: UUID, slug: str) -> Dataset | None:
        row = (
            await self.session.execute(
                select(DatasetModel).where(
                    DatasetModel.tenant_id == tenant_id, DatasetModel.slug == slug
                )
            )
        ).scalar_one_or_none()
        return _dataset(row) if row else None

    async def add(
        self,
        *,
        tenant_id: UUID,
        slug: str,
        name: str,
        description: str,
        dependency_id: UUID | None,
        category_id: UUID | None,
        visibility: str,
        license: str,
        tags: list[str],
        dcat: dict[str, Any],
        style: dict[str, Any],
        created_by: UUID | None,
    ) -> Dataset:
        row = DatasetModel(
            id=uuid7(),
            tenant_id=tenant_id,
            slug=slug,
            name=name,
            description=description,
            dependency_id=dependency_id,
            category_id=category_id,
            visibility=visibility,
            status="active",
            license=license,
            tags=tags,
            dcat=dcat,
            style=style,
            created_by=created_by,
        )
        self.session.add(row)
        await self.session.flush()
        return _dataset(row)

    async def update(self, dataset: Dataset) -> Dataset:
        row = await self.session.get(DatasetModel, dataset.id)
        if row is None:
            return dataset
        row.name = dataset.name
        row.description = dataset.description
        row.dependency_id = dataset.dependency_id
        row.category_id = dataset.category_id
        row.visibility = dataset.visibility
        row.status = dataset.status
        row.license = dataset.license
        row.tags = dataset.tags
        row.dcat = dataset.dcat
        row.style = dataset.style
        row.current_version_id = dataset.current_version_id
        row.archived_at = dataset.archived_at
        row.updated_at = datetime.now(UTC)
        await self.session.flush()
        return _dataset(row)

    async def set_current_version(self, dataset_id: UUID, version_id: UUID) -> None:
        await self.session.execute(
            update(DatasetModel)
            .where(DatasetModel.id == dataset_id)
            .values(current_version_id=version_id, updated_at=datetime.now(UTC))
        )
        await self.session.flush()

    async def has_relations_to(self, dataset_id: UUID) -> bool:
        found = (
            await self.session.execute(
                select(DatasetFieldModel.id)
                .where(DatasetFieldModel.relation["dataset_id"].astext == str(dataset_id))
                .limit(1)
            )
        ).first()
        return found is not None


class VersionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_for_dataset(self, dataset_id: UUID) -> list[DatasetVersion]:
        rows = (
            await self.session.scalars(
                select(DatasetVersionModel)
                .where(DatasetVersionModel.dataset_id == dataset_id)
                .order_by(DatasetVersionModel.version_number.desc())
            )
        ).all()
        return [_version(row) for row in rows]

    async def get(self, tenant_id: UUID, version_id: UUID) -> DatasetVersion | None:
        row = await self.session.get(DatasetVersionModel, version_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return _version(row)

    async def get_model(self, version_id: UUID) -> DatasetVersionModel | None:
        return await self.session.get(DatasetVersionModel, version_id)

    async def published(self, dataset_id: UUID) -> DatasetVersion | None:
        row = (
            await self.session.execute(
                select(DatasetVersionModel).where(
                    DatasetVersionModel.dataset_id == dataset_id,
                    DatasetVersionModel.status == "published",
                )
            )
        ).scalar_one_or_none()
        return _version(row) if row else None

    async def latest_draft(self, dataset_id: UUID) -> DatasetVersion | None:
        row = (
            await self.session.execute(
                select(DatasetVersionModel)
                .where(
                    DatasetVersionModel.dataset_id == dataset_id,
                    DatasetVersionModel.status == "draft",
                )
                .order_by(DatasetVersionModel.version_number.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return _version(row) if row else None

    async def max_number(self, dataset_id: UUID) -> int:
        value = (
            await self.session.execute(
                select(func.max(DatasetVersionModel.version_number)).where(
                    DatasetVersionModel.dataset_id == dataset_id
                )
            )
        ).scalar_one()
        return int(value or 0)

    async def add(
        self,
        *,
        tenant_id: UUID,
        dataset_id: UUID,
        version_number: int,
        schema: dict[str, Any],
        schema_hash: str,
        base_version_id: UUID | None,
        created_by: UUID | None,
        changeset_id: UUID | None = None,
    ) -> DatasetVersion:
        row = DatasetVersionModel(
            id=uuid7(),
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            version_number=version_number,
            status="draft",
            schema=schema,
            schema_hash=schema_hash,
            base_version_id=base_version_id,
            changeset_id=changeset_id,
            created_by=created_by,
            stats={},
        )
        self.session.add(row)
        await self.session.flush()
        return _version(row)

    async def update_schema(
        self, version_id: UUID, *, schema: dict[str, Any], schema_hash: str
    ) -> DatasetVersion:
        row = await self.session.get(DatasetVersionModel, version_id)
        if row is None:
            raise ValueError("version missing")
        row.schema = schema
        row.schema_hash = schema_hash
        row.updated_at = datetime.now(UTC)
        await self.session.flush()
        return _version(row)

    async def delete(self, version_id: UUID) -> None:
        row = await self.session.get(DatasetVersionModel, version_id)
        if row is None:
            return
        await self.session.delete(row)
        await self.session.flush()

    async def publish(self, version_id: UUID, published_at: datetime) -> DatasetVersion:
        row = await self.session.get(DatasetVersionModel, version_id)
        if row is None:
            raise ValueError("version missing")
        row.status = "published"
        row.published_at = published_at
        row.updated_at = published_at
        await self.session.flush()
        return _version(row)

    async def supersede_others(self, dataset_id: UUID, keep_version_id: UUID) -> None:
        await self.session.execute(
            update(DatasetVersionModel)
            .where(
                DatasetVersionModel.dataset_id == dataset_id,
                DatasetVersionModel.status == "published",
                DatasetVersionModel.id != keep_version_id,
            )
            .values(status="superseded", updated_at=datetime.now(UTC))
        )
        await self.session.flush()


class FieldRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def replace(
        self,
        *,
        tenant_id: UUID,
        dataset_id: UUID,
        version_id: UUID,
        schema: dict[str, Any],
    ) -> None:
        await self.session.execute(
            delete(DatasetFieldModel).where(DatasetFieldModel.version_id == version_id)
        )
        key_names = {str(item) for item in schema.get("unique_key", [])}
        for position, spec in enumerate(schema.get("fields", [])):
            name = str(spec["name"])
            default_value = spec.get("default")
            if default_value in ("",):
                default_value = None
            self.session.add(
                DatasetFieldModel(
                    id=uuid7(),
                    tenant_id=tenant_id,
                    dataset_id=dataset_id,
                    version_id=version_id,
                    name=name,
                    label=str(spec.get("label") or name.replace("_", " ").title()),
                    type=str(spec["type"]),
                    required=bool(spec.get("required", False)),
                    is_public=bool(spec.get("is_public", False)),
                    masking=str(spec.get("masking") or "none"),
                    searchable=bool(spec.get("searchable", False)),
                    sortable=bool(spec.get("sortable", False)),
                    filterable=bool(spec.get("filterable", False)),
                    aggregatable=bool(spec.get("aggregatable", False)),
                    options=list(spec.get("options") or []),
                    validation=dict(spec.get("validation") or {}),
                    relation=dict(spec["relation"]) if spec.get("relation") else None,
                    style=dict(spec["style"]) if spec.get("style") else None,
                    geo_role=spec.get("geo_role"),
                    dimension=str(spec.get("dimension") or "2d").lower(),
                    position=position,
                    default_value=default_value,
                    help_text=str(spec.get("help") or spec.get("help_text") or ""),
                    is_key=name in key_names,
                )
            )
        await self.session.flush()

    async def list_for_version(self, version_id: UUID) -> list[DatasetField]:
        rows = (
            await self.session.scalars(
                select(DatasetFieldModel)
                .where(DatasetFieldModel.version_id == version_id)
                .order_by(DatasetFieldModel.position)
            )
        ).all()
        return [_field(row) for row in rows]


class FieldIndexRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def sync(
        self,
        *,
        tenant_id: UUID,
        dataset_id: UUID,
        fields: list[DatasetField],
    ) -> None:
        await self.session.execute(
            delete(DatasetFieldIndexModel).where(
                DatasetFieldIndexModel.tenant_id == tenant_id,
                DatasetFieldIndexModel.dataset_id == dataset_id,
            )
        )
        seen: set[tuple[str, str]] = set()
        for field in fields:
            if field.type == "geo":
                self._add(tenant_id, dataset_id, field.name, "gist", seen)
                continue
            if field.is_key:
                self._add(tenant_id, dataset_id, field.name, "unique", seen)
            if field.searchable or field.filterable or field.sortable:
                kind = (
                    "gin" if field.type in {"text", "string", "select", "multiselect"} else "btree"
                )
                self._add(tenant_id, dataset_id, field.name, kind, seen)
        await self.session.flush()

    def _add(
        self,
        tenant_id: UUID,
        dataset_id: UUID,
        field_name: str,
        kind: str,
        seen: set[tuple[str, str]],
    ) -> None:
        if (field_name, kind) in seen:
            return
        seen.add((field_name, kind))
        self.session.add(
            DatasetFieldIndexModel(
                id=uuid7(),
                tenant_id=tenant_id,
                dataset_id=dataset_id,
                field_name=field_name,
                kind=kind,
                status="pending",
            )
        )
