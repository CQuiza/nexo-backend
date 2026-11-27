from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from nexo.authorization.application.service import AuthorizationService
from nexo.authorization.domain.models import Actor, Resource
from nexo.catalog.application.commands import (
    CatalogItem,
    CreateCategoryCommand,
    CreateDatasetCommand,
    CreateVersionCommand,
    DatasetDetail,
    UpdateDatasetCommand,
    ValidateSchemaCommand,
)
from nexo.catalog.application.ports import AuditPort
from nexo.catalog.domain.models import (
    VISIBILITIES,
    Category,
    Dataset,
    DatasetField,
    DatasetVersion,
)
from nexo.catalog.domain.schema import (
    ValidationIssue,
    dcat_with_defaults,
    empty_schema,
    field_names,
    public_schema,
    schema_hash,
    validate_dcat,
    validate_evolution,
    validate_schema,
    validate_style,
)
from nexo.catalog.infrastructure.repositories import (
    CategoryRepository,
    DatasetRepository,
    FieldIndexRepository,
    FieldRepository,
    VersionRepository,
)
from nexo.shared.domain.clock import Clock
from nexo.shared.domain.errors import ConflictError, NotFoundError, ValidationError
from nexo.shared.domain.pagination import PageParams

SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])?$")
CATEGORY_KEY_RE = re.compile(r"^[a-z][a-z0-9_-]{1,40}$")


class CatalogService:
    def __init__(
        self,
        *,
        authz: AuthorizationService,
        categories: CategoryRepository,
        datasets: DatasetRepository,
        versions: VersionRepository,
        fields: FieldRepository,
        indexes: FieldIndexRepository,
        audit: AuditPort,
        clock: Clock,
    ) -> None:
        self.authz = authz
        self.categories = categories
        self.datasets = datasets
        self.versions = versions
        self.fields = fields
        self.indexes = indexes
        self.audit = audit
        self.clock = clock

    # Categorías ---------------------------------------------------------

    async def list_categories(self, actor: Actor) -> list[Category]:
        return await self.categories.list(actor.tenant_id)

    async def create_category(
        self,
        actor: Actor,
        command: CreateCategoryCommand,
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> Category:
        await self.authz.ensure(actor, "dataset:write")
        key = command.key.strip().lower()
        name = command.name.strip()
        if not CATEGORY_KEY_RE.match(key):
            raise ValidationError("La clave de categoría es inválida.")
        if not name:
            raise ValidationError("El nombre de la categoría es obligatorio.")
        if await self.categories.get_by_key(actor.tenant_id, key) is not None:
            raise ConflictError("Ya existe una categoría con esa clave.")
        category = await self.categories.add(
            tenant_id=actor.tenant_id,
            key=key,
            name=name,
            description=command.description.strip(),
            position=command.position,
        )
        await self._audit(
            actor,
            action="category.created",
            entity_type="category",
            entity_id=category.id,
            after={"key": category.key, "name": category.name},
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return category

    # Datasets -----------------------------------------------------------

    async def list_datasets(
        self,
        actor: Actor,
        params: PageParams,
        *,
        status: str | None = None,
        visibility: str | None = None,
        dependency_id: UUID | None = None,
        category_id: UUID | None = None,
        tag: str | None = None,
    ) -> tuple[list[CatalogItem], int]:
        candidates, _ = await self.datasets.list_all(
            actor.tenant_id,
            PageParams(limit=200, offset=0, query=params.query),
            status=status,
            visibility=visibility,
            dependency_id=dependency_id,
            category_id=category_id,
            tag=tag,
        )
        visible: list[CatalogItem] = []
        for dataset in candidates:
            resource = Resource(type="dataset", id=dataset.id, dependency_id=dataset.dependency_id)
            if not await self.authz.can(actor, "dataset:read", resource):
                continue
            published = await self.versions.published(dataset.id)
            draft = await self.versions.latest_draft(dataset.id)
            version = published or draft
            field_count = len(await self.fields.list_for_version(version.id)) if version else 0
            visible.append(
                CatalogItem(
                    dataset=dataset,
                    published_version=published,
                    draft_version=draft,
                    field_count=field_count,
                )
            )
        total = len(visible)
        start = max(params.offset, 0)
        end = start + params.limit
        return visible[start:end], total

    async def get_dataset(self, actor: Actor, dataset_id: UUID) -> DatasetDetail:
        dataset = await self._load_dataset(actor, dataset_id)
        await self._ensure(actor, "dataset:read", dataset)
        versions = await self.versions.list_for_dataset(dataset.id)
        published = await self.versions.published(dataset.id)
        draft = await self.versions.latest_draft(dataset.id)
        version = published or draft
        fields = await self.fields.list_for_version(version.id) if version else []
        return DatasetDetail(
            dataset=dataset,
            versions=tuple(versions),
            published=published,
            draft=draft,
            fields=tuple(fields),
        )

    async def create_dataset(
        self,
        actor: Actor,
        command: CreateDatasetCommand,
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> tuple[Dataset, DatasetVersion]:
        await self.authz.ensure(
            actor,
            "dataset:write",
            Resource(type="dataset", dependency_id=command.dependency_id),
        )
        slug = command.slug.strip().lower()
        name = command.name.strip()
        if not SLUG_RE.match(slug):
            raise ValidationError("El slug del dataset es inválido.")
        if not name:
            raise ValidationError("El nombre del dataset es obligatorio.")
        if command.visibility not in VISIBILITIES:
            raise ValidationError("Visibilidad inválida.")
        if await self.datasets.get_by_slug(actor.tenant_id, slug) is not None:
            raise ConflictError("Ya existe un dataset con ese slug.")
        if command.category_id is not None and (
            await self.categories.get(actor.tenant_id, command.category_id) is None
        ):
            raise NotFoundError("La categoría no existe.")
        if command.dependency_id is not None:
            from nexo.organization.infrastructure.repositories import DependencyRepository

            dependency = await DependencyRepository(self.datasets.session).get(
                actor.tenant_id, command.dependency_id
            )
            if dependency is None or not dependency.active:
                raise NotFoundError("La dependencia no existe o está inactiva.")
        dcat = dcat_with_defaults(command.dcat, license=command.license)
        await self._raise_issues(validate_dcat(command.dcat))
        if command.style:
            await self._raise_issues(validate_style(command.style, empty_schema()))
        dataset = await self.datasets.add(
            tenant_id=actor.tenant_id,
            slug=slug,
            name=name,
            description=command.description.strip(),
            dependency_id=command.dependency_id,
            category_id=command.category_id,
            visibility=command.visibility,
            license=command.license.strip(),
            tags=[tag.strip() for tag in command.tags if tag.strip()],
            dcat=dcat,
            style={},
            created_by=actor.user_id,
        )
        draft = await self._new_version(actor, dataset, base=None, schema=empty_schema(), number=1)
        await self._audit(
            actor,
            action="dataset.created",
            entity_type="dataset",
            entity_id=dataset.id,
            after={"slug": dataset.slug, "name": dataset.name, "visibility": dataset.visibility},
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return dataset, draft

    async def update_dataset(
        self,
        actor: Actor,
        dataset_id: UUID,
        command: UpdateDatasetCommand,
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> Dataset:
        dataset = await self._load_dataset(actor, dataset_id)
        await self._ensure(actor, "dataset:write", dataset)
        _ensure_active(dataset)
        before = {
            "name": dataset.name,
            "visibility": dataset.visibility,
            "dependency_id": str(dataset.dependency_id) if dataset.dependency_id else None,
            "category_id": str(dataset.category_id) if dataset.category_id else None,
        }
        if command.name is not None:
            if not command.name.strip():
                raise ValidationError("El nombre es obligatorio.")
            dataset.name = command.name.strip()
        if command.description is not None:
            dataset.description = command.description.strip()
        if command.set_dependency:
            if command.dependency_id is not None:
                from nexo.organization.infrastructure.repositories import DependencyRepository

                dependency = await DependencyRepository(self.datasets.session).get(
                    actor.tenant_id, command.dependency_id
                )
                if dependency is None or not dependency.active:
                    raise NotFoundError("La dependencia no existe o está inactiva.")
            dataset.dependency_id = command.dependency_id
        if command.set_category:
            if command.category_id is not None and (
                await self.categories.get(actor.tenant_id, command.category_id) is None
            ):
                raise NotFoundError("La categoría no existe.")
            dataset.category_id = command.category_id
        if command.visibility is not None:
            if command.visibility not in VISIBILITIES:
                raise ValidationError("Visibilidad inválida.")
            dataset.visibility = command.visibility
        if command.license is not None:
            dataset.license = command.license.strip()
        if command.tags is not None:
            dataset.tags = [tag.strip() for tag in command.tags if tag.strip()]
        if command.dcat is not None:
            await self._raise_issues(validate_dcat(command.dcat))
            dataset.dcat = dcat_with_defaults(command.dcat, license=dataset.license)
        if command.style is not None:
            current = await self._schema_version(dataset)
            schema = current.schema if current else empty_schema()
            await self._raise_issues(validate_style(command.style, schema))
            dataset.style = command.style
        updated = await self.datasets.update(dataset)
        await self._audit(
            actor,
            action="dataset.updated",
            entity_type="dataset",
            entity_id=dataset.id,
            before=before,
            after={
                "name": updated.name,
                "visibility": updated.visibility,
                "dependency_id": str(updated.dependency_id) if updated.dependency_id else None,
                "category_id": str(updated.category_id) if updated.category_id else None,
            },
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return updated

    async def archive_dataset(
        self,
        actor: Actor,
        dataset_id: UUID,
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> Dataset:
        dataset = await self._load_dataset(actor, dataset_id)
        await self._ensure(actor, "dataset:write", dataset)
        if dataset.status == "archived":
            return dataset
        if await self.datasets.has_relations_to(dataset.id):
            raise ConflictError("Otro dataset referencia este dataset; elimina la relación antes.")
        dataset.status = "archived"
        dataset.archived_at = self.clock.now()
        updated = await self.datasets.update(dataset)
        await self._audit(
            actor,
            action="dataset.archived",
            entity_type="dataset",
            entity_id=dataset.id,
            before={"status": "active"},
            after={"status": "archived"},
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return updated

    # Versiones ----------------------------------------------------------

    async def list_versions(self, actor: Actor, dataset_id: UUID) -> list[DatasetVersion]:
        dataset = await self._load_dataset(actor, dataset_id)
        await self._ensure(actor, "dataset:read", dataset)
        return await self.versions.list_for_dataset(dataset.id)

    async def fields_for_version(self, actor: Actor, version_id: UUID) -> list[DatasetField]:
        version = await self.get_version(actor, version_id)
        return await self.fields.list_for_version(version.id)

    async def get_version(self, actor: Actor, version_id: UUID) -> DatasetVersion:
        version = await self.versions.get(actor.tenant_id, version_id)
        if version is None:
            raise NotFoundError("Versión no encontrada.")
        dataset = await self._load_dataset(actor, version.dataset_id)
        await self._ensure(actor, "dataset:read", dataset)
        return version

    async def create_draft(
        self,
        actor: Actor,
        dataset_id: UUID,
        command: CreateVersionCommand,
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> DatasetVersion:
        dataset = await self._load_dataset(actor, dataset_id)
        await self._ensure(actor, "dataset:write", dataset)
        _ensure_active(dataset)
        existing = await self.versions.latest_draft(dataset.id)
        if existing is not None:
            return existing
        base: DatasetVersion | None = None
        if command.base_version_id is not None:
            base = await self.versions.get(actor.tenant_id, command.base_version_id)
            if base is None or base.dataset_id != dataset.id:
                raise NotFoundError("La versión base no existe en este dataset.")
            if base.status != "published":
                raise ValidationError("Solo puedes partir de una versión publicada.")
        else:
            base = await self.versions.published(dataset.id)
        number = await self.versions.max_number(dataset.id) + 1
        schema = _copy_schema(base.schema) if base else empty_schema()
        draft = await self._new_version(actor, dataset, base=base, schema=schema, number=number)
        await self._audit(
            actor,
            action="dataset_version.created",
            entity_type="dataset_version",
            entity_id=draft.id,
            after={
                "dataset_id": str(dataset.id),
                "version": draft.version_number,
                "base_version_id": str(base.id) if base else None,
            },
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return draft

    async def discard_draft(
        self,
        actor: Actor,
        version_id: UUID,
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> DatasetVersion:
        version = await self.versions.get(actor.tenant_id, version_id)
        if version is None:
            raise NotFoundError("Versión no encontrada.")
        if version.status != "draft":
            raise ConflictError("Solo se descarta una versión en borrador.")
        dataset = await self._load_dataset(actor, version.dataset_id)
        await self._ensure(actor, "dataset:write", dataset)
        _ensure_active(dataset)
        if dataset.current_version_id == version.id:
            raise ConflictError("No se puede descartar la versión publicada.")
        await self.versions.delete(version.id)
        await self._audit(
            actor,
            action="dataset_version.discarded",
            entity_type="dataset_version",
            entity_id=version.id,
            before={
                "dataset_id": str(dataset.id),
                "version": version.version_number,
                "status": version.status,
            },
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return version

    async def update_schema(
        self,
        actor: Actor,
        version_id: UUID,
        schema: dict[str, Any],
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> DatasetVersion:
        version = await self.versions.get(actor.tenant_id, version_id)
        if version is None:
            raise NotFoundError("Versión no encontrada.")
        if version.status != "draft":
            raise ConflictError("Una versión publicada es inmutable.")
        dataset = await self._load_dataset(actor, version.dataset_id)
        await self._ensure(actor, "dataset:write", dataset)
        _ensure_active(dataset)
        base = (
            await self.versions.get(actor.tenant_id, version.base_version_id)
            if version.base_version_id
            else await self.versions.published(dataset.id)
        )
        await self._validate_against(actor, dataset, schema, base=base)
        updated = await self.versions.update_schema(
            version.id, schema=schema, schema_hash=schema_hash(schema)
        )
        await self.fields.replace(
            tenant_id=actor.tenant_id,
            dataset_id=dataset.id,
            version_id=version.id,
            schema=schema,
        )
        await self._audit(
            actor,
            action="dataset_version.schema_updated",
            entity_type="dataset_version",
            entity_id=version.id,
            after={"schema_hash": updated.schema_hash, "fields": field_names(schema)},
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return updated

    async def validate_schema(
        self,
        actor: Actor,
        command: ValidateSchemaCommand,
    ) -> list[ValidationIssue]:
        if command.dataset_id is None:
            await self.authz.ensure(actor, "dataset:write")
            base = None
            dataset = None
        else:
            dataset = await self._load_dataset(actor, command.dataset_id)
            await self._ensure(actor, "dataset:write", dataset)
            base = None
            if command.base_version_id is not None:
                base = await self.versions.get(actor.tenant_id, command.base_version_id)
                if base is None or base.dataset_id != dataset.id:
                    raise NotFoundError("La versión base no existe en este dataset.")
            else:
                base = await self.versions.published(dataset.id)
        issues = validate_schema(command.schema)
        issues.extend(validate_evolution(base.schema if base else None, command.schema))
        if dataset is not None:
            issues.extend(validate_style(dataset.style, command.schema))
            issues.extend(validate_dcat(dataset.dcat))
        issues.extend(await self._relation_issues(actor, command.schema, dataset))
        return issues

    async def publish_version(
        self,
        actor: Actor,
        version_id: UUID,
        *,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> tuple[DatasetVersion, Dataset]:
        version = await self.versions.get(actor.tenant_id, version_id)
        if version is None:
            raise NotFoundError("Versión no encontrada.")
        if version.status != "draft":
            raise ConflictError("Solo se publica una versión en borrador.")
        dataset = await self._load_dataset(actor, version.dataset_id)
        await self._ensure(actor, "dataset:approve", dataset)
        _ensure_active(dataset)
        base = (
            await self.versions.get(actor.tenant_id, version.base_version_id)
            if version.base_version_id
            else await self.versions.published(dataset.id)
        )
        await self._validate_against(actor, dataset, version.schema, base=base, require_fields=True)
        await self.versions.supersede_others(dataset.id, version.id)
        published = await self.versions.publish(version.id, self.clock.now())
        await self.datasets.set_current_version(dataset.id, published.id)
        fields = await self.fields.list_for_version(published.id)
        await self.indexes.sync(tenant_id=actor.tenant_id, dataset_id=dataset.id, fields=fields)
        dataset.current_version_id = published.id
        await self.datasets.update(dataset)
        await self._audit(
            actor,
            action="dataset_version.published",
            entity_type="dataset_version",
            entity_id=published.id,
            after={
                "dataset_id": str(dataset.id),
                "version": published.version_number,
                "schema_hash": published.schema_hash,
            },
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return published, dataset

    # Vista pública ------------------------------------------------------

    async def public_list(
        self,
        tenant_id: UUID,
        params: PageParams,
        *,
        category_id: UUID | None = None,
        tag: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        rows, total = await self.datasets.list_public(
            tenant_id, params, category_id=category_id, tag=tag
        )
        items: list[dict[str, Any]] = []
        for dataset, version in rows:
            schema = public_schema(version.schema)
            items.append(
                {
                    "id": dataset.id,
                    "slug": dataset.slug,
                    "name": dataset.name,
                    "description": dataset.description,
                    "license": dataset.license,
                    "tags": dataset.tags,
                    "dcat": dataset.dcat,
                    "updated_at": dataset.updated_at,
                    "version": version.version_number,
                    "field_count": len(schema.get("fields", [])),
                }
            )
        return items, total

    async def public_view(self, tenant_id: UUID, dataset_id: UUID) -> dict[str, Any]:
        dataset = await self.datasets.get(tenant_id, dataset_id)
        if dataset is None or dataset.status != "active" or dataset.visibility != "public":
            raise NotFoundError("Dataset no encontrado.")
        published = await self.versions.published(dataset.id)
        if published is None:
            raise NotFoundError("Dataset no encontrado.")
        return {
            "dataset": {
                "id": dataset.id,
                "slug": dataset.slug,
                "name": dataset.name,
                "description": dataset.description,
                "license": dataset.license,
                "tags": dataset.tags,
                "dcat": dataset.dcat,
                "updated_at": dataset.updated_at,
            },
            "version": published.version_number,
            "schema": public_schema(published.schema),
        }

    # Internos -----------------------------------------------------------

    async def _load_dataset(self, actor: Actor, dataset_id: UUID) -> Dataset:
        dataset = await self.datasets.get(actor.tenant_id, dataset_id)
        if dataset is None:
            raise NotFoundError("Dataset no encontrado.")
        return dataset

    async def _ensure(self, actor: Actor, permission: str, dataset: Dataset) -> None:
        resource = Resource(type="dataset", id=dataset.id, dependency_id=dataset.dependency_id)
        if not await self.authz.can(actor, permission, resource):
            raise NotFoundError("Dataset no encontrado.")

    async def _schema_version(self, dataset: Dataset) -> DatasetVersion | None:
        return await self.versions.published(dataset.id) or await self.versions.latest_draft(
            dataset.id
        )

    async def _new_version(
        self,
        actor: Actor,
        dataset: Dataset,
        *,
        base: DatasetVersion | None,
        schema: dict[str, Any],
        number: int,
    ) -> DatasetVersion:
        draft = await self.versions.add(
            tenant_id=actor.tenant_id,
            dataset_id=dataset.id,
            version_number=number,
            schema=schema,
            schema_hash=schema_hash(schema),
            base_version_id=base.id if base else None,
            created_by=actor.user_id,
        )
        await self.fields.replace(
            tenant_id=actor.tenant_id,
            dataset_id=dataset.id,
            version_id=draft.id,
            schema=schema,
        )
        return draft

    async def _validate_against(
        self,
        actor: Actor,
        dataset: Dataset,
        schema: dict[str, Any],
        *,
        base: DatasetVersion | None,
        require_fields: bool = True,
    ) -> None:
        issues = validate_schema(schema, require_fields=require_fields)
        issues.extend(validate_evolution(base.schema if base else None, schema))
        issues.extend(validate_style(dataset.style, schema))
        issues.extend(validate_dcat(dataset.dcat))
        issues.extend(await self._relation_issues(actor, schema, dataset))
        await self._raise_issues(issues)

    async def _relation_issues(
        self,
        actor: Actor | None,
        schema: dict[str, Any],
        dataset: Dataset | None,
    ) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        own_names = set(field_names(schema))
        specs = {str(item["name"]): item for item in schema.get("fields", []) if "name" in item}
        for name, spec in specs.items():
            if spec.get("type") != "relation":
                continue
            relation = spec.get("relation") or {}
            raw_target = relation.get("dataset_id")
            try:
                target_id = UUID(str(raw_target))
            except (TypeError, ValueError):
                issues.append(
                    ValidationIssue(f"field:{name}", "invalid_relation", "dataset_id inválido.")
                )
                continue
            if dataset is not None and target_id == dataset.id:
                if str(relation.get("display_field")) not in own_names:
                    issues.append(
                        ValidationIssue(
                            f"field:{name}",
                            "missing_display",
                            "display_field no existe en el esquema.",
                        )
                    )
                continue
            if actor is None:
                continue
            target = await self.datasets.get(actor.tenant_id, target_id)
            if target is None or target.status == "archived":
                issues.append(
                    ValidationIssue(
                        f"field:{name}", "unknown_dataset", "El dataset destino no existe."
                    )
                )
                continue
            target_version = await self.versions.published(
                target.id
            ) or await self.versions.latest_draft(target.id)
            if target_version is None:
                issues.append(
                    ValidationIssue(
                        f"field:{name}",
                        "empty_target",
                        "El dataset destino no tiene esquema.",
                    )
                )
            elif str(relation.get("display_field")) not in field_names(target_version.schema):
                issues.append(
                    ValidationIssue(
                        f"field:{name}",
                        "missing_display",
                        "display_field no existe en el dataset destino.",
                    )
                )
        return issues

    async def _raise_issues(self, issues: list[ValidationIssue]) -> None:
        if issues:
            raise ValidationError(
                "El esquema no es válido.",
                errors=[issue.as_dict() for issue in issues],
            )

    async def _audit(
        self,
        actor: Actor,
        *,
        action: str,
        entity_type: str,
        entity_id: object,
        before: Mapping[str, Any] | None = None,
        after: Mapping[str, Any] | None = None,
        request_id: str | None,
        ip: str | None,
        user_agent: str | None,
    ) -> None:
        await self.audit.record(
            tenant_id=actor.tenant_id,
            actor_type="user",
            actor_id=actor.user_id,
            actor_label=actor.email,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            before=dict(before) if before is not None else None,
            after=dict(after) if after is not None else None,
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )


def _ensure_active(dataset: Dataset) -> None:
    if dataset.status != "active":
        raise ConflictError("El dataset está archivado.")


def _copy_schema(schema: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(schema))
