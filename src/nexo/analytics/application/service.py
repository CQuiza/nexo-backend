from __future__ import annotations

import csv
import io
import re
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.analytics.domain.cache import cache_key, normalize_filters
from nexo.analytics.domain.config import (
    validate_widget_config,
    with_filters,
)
from nexo.analytics.domain.pdf import render_dashboard_pdf
from nexo.analytics.domain.query import WidgetResult, run_widget_query
from nexo.analytics.infrastructure.models import (
    AnalyticsExportModel,
    DashboardModel,
    DashboardWidgetModel,
)
from nexo.analytics.infrastructure.repositories import AnalyticsRepository
from nexo.audit.infrastructure.service import AuditService
from nexo.authorization.application.service import AuthorizationService
from nexo.authorization.domain.models import Actor, Resource
from nexo.bootstrap.metrics import EXPORT_JOBS
from nexo.bootstrap.settings import Settings
from nexo.catalog.domain.models import Dataset, DatasetVersion
from nexo.catalog.infrastructure.repositories import DatasetRepository, VersionRepository
from nexo.explorer.application.service import ExplorerService
from nexo.explorer.application.widget_service import build_map_widget_payload
from nexo.explorer.domain.widget import validate_map_widget_config
from nexo.gis.domain.style import public_schema
from nexo.shared.domain.errors import ConflictError, NotFoundError, ValidationError
from nexo.shared.infrastructure.outbox import OutboxRepository
from nexo.shared.infrastructure.rate_limit import RedisCache
from nexo.shared.infrastructure.storage import ObjectStorage

ANALYTICS_READ = "analytics:read"
ANALYTICS_WRITE = "analytics:write"
ANALYTICS_PUBLISH = "analytics:publish"
ANALYTICS_EXPORT = "analytics:export"
SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{2,80}$")
VISIBILITIES = frozenset({"private", "internal", "public"})


class AnalyticsService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        authz: AuthorizationService,
        repository: AnalyticsRepository,
        datasets: DatasetRepository,
        versions: VersionRepository,
        audit: AuditService,
        storage: ObjectStorage,
        outbox: OutboxRepository,
        settings: Settings,
        cache: RedisCache | None = None,
        explorer: ExplorerService | None = None,
    ) -> None:
        self.session = session
        self.authz = authz
        self.repository = repository
        self.datasets = datasets
        self.versions = versions
        self.audit = audit
        self.storage = storage
        self.outbox = outbox
        self.settings = settings
        self.cache = cache
        self.explorer = explorer

    # Dashboards ---------------------------------------------------------

    async def list_dashboards(self, actor: Actor) -> list[dict[str, Any]]:
        await self.authz.ensure(actor, ANALYTICS_READ)
        rows = await self.repository.list_dashboards(actor.tenant_id)
        return [_dashboard_dict(row, count) for row, count in rows]

    async def create(
        self,
        actor: Actor,
        *,
        slug: str,
        title: str,
        description: str = "",
        visibility: str = "private",
        layout: dict[str, Any] | None = None,
        filters: list[str] | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        await self.authz.ensure(actor, ANALYTICS_WRITE)
        slug = slug.strip().lower()
        if not SLUG_RE.match(slug):
            raise ValidationError("El slug debe usar minúsculas, números y guiones.")
        if visibility not in VISIBILITIES:
            raise ValidationError("Visibilidad inválida.")
        if await self.repository.slug_exists(actor.tenant_id, slug):
            raise ConflictError("Ya existe un tablero con ese slug.")
        dashboard = await self.repository.add_dashboard(
            tenant_id=actor.tenant_id,
            slug=slug,
            title=title.strip() or slug,
            description=description.strip(),
            visibility=visibility,
            layout=layout or {},
            filters=filters or [],
            created_by=actor.user_id,
        )
        await self.audit.record(
            tenant_id=actor.tenant_id,
            action="analytics.dashboard_created",
            entity_type="dashboard",
            actor_type="user",
            actor_id=actor.user_id,
            actor_label=actor.email,
            entity_id=str(dashboard.id),
            after={"slug": slug, "visibility": visibility},
            request_id=request_id,
        )
        return _dashboard_dict(dashboard, 0)

    async def public_list(self, tenant_id: UUID) -> list[dict[str, Any]]:
        rows = await self.repository.list_dashboards(tenant_id, public_only=True)
        return [_dashboard_dict(row, count) for row, count in rows]

    async def detail(self, actor: Actor, dashboard_id: UUID) -> dict[str, Any]:
        dashboard = await self._dashboard(actor, dashboard_id)
        widgets = await self.repository.widgets(dashboard.id)
        return {
            "dashboard": _dashboard_dict(dashboard, len(widgets)),
            "widgets": [_widget_dict(widget) for widget in widgets],
        }

    async def update(
        self,
        actor: Actor,
        dashboard_id: UUID,
        *,
        slug: str | None = None,
        title: str | None = None,
        description: str | None = None,
        visibility: str | None = None,
        layout: dict[str, Any] | None = None,
        filters: list[str] | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        await self.authz.ensure(actor, ANALYTICS_WRITE)
        dashboard = await self._dashboard(actor, dashboard_id, require_write=True)
        before = _dashboard_dict(dashboard, 0)
        if slug is not None:
            slug = slug.strip().lower()
            if not SLUG_RE.match(slug):
                raise ValidationError("El slug debe usar minúsculas, números y guiones.")
            if await self.repository.slug_exists(actor.tenant_id, slug, exclude=dashboard.id):
                raise ConflictError("Ya existe un tablero con ese slug.")
            dashboard.slug = slug
        if title is not None:
            dashboard.title = title.strip() or dashboard.slug
        if description is not None:
            dashboard.description = description.strip()
        if visibility is not None:
            if visibility not in VISIBILITIES:
                raise ValidationError("Visibilidad inválida.")
            dashboard.visibility = visibility
        if layout is not None:
            dashboard.layout = layout
        if filters is not None:
            dashboard.filters = filters
        if dashboard.status == "published":
            dashboard.status = "draft"
        await self.repository.save_dashboard(dashboard)
        await self.audit.record(
            tenant_id=actor.tenant_id,
            action="analytics.dashboard_updated",
            entity_type="dashboard",
            actor_type="user",
            actor_id=actor.user_id,
            actor_label=actor.email,
            entity_id=str(dashboard.id),
            before=before,
            after=_dashboard_dict(dashboard, 0),
            request_id=request_id,
        )
        return _dashboard_dict(dashboard, len(await self.repository.widgets(dashboard.id)))

    async def add_widget(
        self,
        actor: Actor,
        dashboard_id: UUID,
        *,
        widget_type: str,
        title: str,
        dataset_id: UUID,
        config: dict[str, Any],
        description: str = "",
        width: int = 6,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        await self.authz.ensure(actor, ANALYTICS_WRITE)
        dashboard = await self._dashboard(actor, dashboard_id, require_write=True)
        dataset, version = await self._dataset_for(actor, dataset_id)
        normalized = await self._validate_widget(widget_type, config, dataset, version)
        if widget_type == "map":
            width = 12
        elif width < 3 or width > 12:
            raise ValidationError("El ancho debe estar entre 3 y 12.")
        widget = await self.repository.add_widget(
            tenant_id=actor.tenant_id,
            dashboard_id=dashboard.id,
            dataset_id=dataset.id,
            widget_type=widget_type,
            title=title.strip() or widget_type.upper(),
            description=description.strip(),
            config=normalized.to_dict() if hasattr(normalized, "to_dict") else normalized,
            position=await self.repository.next_position(dashboard.id),
            width=width,
        )
        dashboard.status = "draft"
        await self.repository.save_dashboard(dashboard)
        await self.audit.record(
            tenant_id=actor.tenant_id,
            action="analytics.widget_created",
            entity_type="dashboard_widget",
            actor_type="user",
            actor_id=actor.user_id,
            actor_label=actor.email,
            entity_id=str(widget.id),
            after={"dashboard_id": str(dashboard.id), "type": widget_type},
            request_id=request_id,
        )
        return _widget_dict(widget)

    async def update_widget(
        self,
        actor: Actor,
        widget_id: UUID,
        *,
        title: str | None = None,
        description: str | None = None,
        config: dict[str, Any] | None = None,
        width: int | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        await self.authz.ensure(actor, ANALYTICS_WRITE)
        widget = await self.repository.get_widget(actor.tenant_id, widget_id)
        if widget is None:
            raise NotFoundError("Widget no encontrado.")
        dashboard = await self._dashboard(actor, widget.dashboard_id, require_write=True)
        if config is not None:
            dataset, version = await self._dataset_for(actor, widget.dataset_id)
            normalized = await self._validate_widget(widget.type, config, dataset, version)
            widget.config = (
                normalized.to_dict() if hasattr(normalized, "to_dict") else normalized
            )
        if title is not None:
            widget.title = title.strip() or widget.title
        if description is not None:
            widget.description = description.strip()
        if widget.type == "map":
            widget.width = 12
        elif width is not None:
            if width < 3 or width > 12:
                raise ValidationError("El ancho debe estar entre 3 y 12.")
            widget.width = width
        await self.repository.save_widget(widget)
        dashboard.status = "draft"
        await self.repository.save_dashboard(dashboard)
        await self.audit.record(
            tenant_id=actor.tenant_id,
            action="analytics.widget_updated",
            entity_type="dashboard_widget",
            actor_type="user",
            actor_id=actor.user_id,
            actor_label=actor.email,
            entity_id=str(widget.id),
            request_id=request_id,
        )
        return _widget_dict(widget)

    async def delete_widget(
        self, actor: Actor, widget_id: UUID, *, request_id: str | None = None
    ) -> None:
        await self.authz.ensure(actor, ANALYTICS_WRITE)
        widget = await self.repository.get_widget(actor.tenant_id, widget_id)
        if widget is None:
            raise NotFoundError("Widget no encontrado.")
        dashboard = await self._dashboard(actor, widget.dashboard_id, require_write=True)
        await self.repository.delete_widget(widget)
        dashboard.status = "draft"
        await self.repository.save_dashboard(dashboard)
        await self.audit.record(
            tenant_id=actor.tenant_id,
            action="analytics.widget_deleted",
            entity_type="dashboard_widget",
            actor_type="user",
            actor_id=actor.user_id,
            actor_label=actor.email,
            entity_id=str(widget_id),
            request_id=request_id,
        )

    async def publish(
        self, actor: Actor, dashboard_id: UUID, *, request_id: str | None = None
    ) -> dict[str, Any]:
        await self.authz.ensure(actor, ANALYTICS_PUBLISH)
        dashboard = await self._dashboard(actor, dashboard_id)
        widgets = await self.repository.widgets(dashboard.id)
        if not widgets:
            raise ConflictError("El tablero necesita al menos un widget.")
        issues: list[str] = []
        for widget in widgets:
            try:
                dataset, version = await self._dataset_for(actor, widget.dataset_id)
            except (NotFoundError, ConflictError) as exc:
                issues.append(f"{widget.title}: {exc.detail}")
                continue
            try:
                await self._validate_widget(widget.type, widget.config, dataset, version)
            except ValidationError as exc:
                issues.append(f"{widget.title}: {exc.detail}")
            if (
                dataset.visibility != "public"
                and dashboard.visibility == "public"
                and widget.type != "map"
            ):
                issues.append(f"{widget.title}: el dataset debe ser público.")
        if issues:
            raise ConflictError(
                "No se puede publicar el tablero.",
                errors=[
                    {"field": "widgets", "code": "publish-blocked", "message": message}
                    for message in issues
                ],
            )
        dashboard.status = "published"
        dashboard.version += 1
        dashboard.published_at = datetime.now(UTC)
        dashboard.published_by = actor.user_id
        await self.repository.save_dashboard(dashboard)
        await self.audit.record(
            tenant_id=actor.tenant_id,
            action="analytics.dashboard_published",
            entity_type="dashboard",
            actor_type="user",
            actor_id=actor.user_id,
            actor_label=actor.email,
            entity_id=str(dashboard.id),
            after={"version": dashboard.version, "visibility": dashboard.visibility},
            request_id=request_id,
        )
        return _dashboard_dict(dashboard, len(widgets))

    async def archive(
        self, actor: Actor, dashboard_id: UUID, *, request_id: str | None = None
    ) -> dict[str, Any]:
        await self.authz.ensure(actor, ANALYTICS_PUBLISH)
        dashboard = await self._dashboard(actor, dashboard_id)
        dashboard.status = "archived"
        await self.repository.save_dashboard(dashboard)
        await self.audit.record(
            tenant_id=actor.tenant_id,
            action="analytics.dashboard_archived",
            entity_type="dashboard",
            actor_type="user",
            actor_id=actor.user_id,
            actor_label=actor.email,
            entity_id=str(dashboard.id),
            request_id=request_id,
        )
        return _dashboard_dict(dashboard, len(await self.repository.widgets(dashboard.id)))

    # Data ---------------------------------------------------------------

    async def preview(
        self,
        actor: Actor,
        *,
        dataset_id: UUID,
        widget_type: str,
        config: dict[str, Any],
        filters: list[str] | None = None,
    ) -> dict[str, Any]:
        await self.authz.ensure(actor, ANALYTICS_READ)
        dataset, version = await self._dataset_for(actor, dataset_id)
        normalized = await self._validate_widget(widget_type, config, dataset, version)
        if widget_type == "map":
            normalized = self._map_config_with_filters(
                normalized, normalize_filters(filters), version.schema
            )
            if self.explorer is None:
                raise NotFoundError("Servicio de exploración no disponible.")
            payload = await build_map_widget_payload(
                self.explorer,
                tenant_id=actor.tenant_id,
                dataset_id=dataset.id,
                config=normalized,
            )
            return {
                "widget_id": None,
                "type": "map",
                "title": "Vista previa",
                "cached": False,
                "width": 12,
                **payload,
            }
        normalized = with_filters(normalized, normalize_filters(filters))
        result = await run_widget_query(
            self.session,
            tenant_id=actor.tenant_id,
            dataset_id=dataset.id,
            schema=version.schema,
            widget_type=widget_type,
            config=normalized,
            version_id=version.id,
        )
        return {
            "widget_id": None,
            "type": widget_type,
            "title": "Vista previa",
            "cached": False,
            **_result_dict(result),
        }

    async def data(
        self,
        actor: Actor,
        dashboard_id: UUID,
        *,
        filters: list[str] | None = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        dashboard = await self._dashboard(actor, dashboard_id)
        widgets = await self.repository.widgets(dashboard.id)
        return await self._dashboard_data(
            actor.tenant_id,
            dashboard,
            widgets,
            filters=filters,
            refresh=refresh,
            actor=actor,
        )

    async def public_data(self, tenant_id: UUID, slug: str) -> dict[str, Any]:
        dashboard = await self.repository.get_dashboard_by_slug(tenant_id, slug)
        if dashboard is None or dashboard.status != "published" or dashboard.visibility != "public":
            raise NotFoundError("Tablero no encontrado.")
        widgets = await self.repository.widgets(dashboard.id)
        for widget in widgets:
            dataset = await self.datasets.get(tenant_id, widget.dataset_id)
            if dataset is None or dataset.visibility != "public":
                raise NotFoundError("Tablero no encontrado.")
        return await self._dashboard_data(tenant_id, dashboard, widgets, filters=None)

    async def _dashboard_data(
        self,
        tenant_id: UUID,
        dashboard: DashboardModel,
        widgets: list[DashboardWidgetModel],
        *,
        filters: list[str] | None,
        refresh: bool = False,
        actor: Actor | None = None,
    ) -> dict[str, Any]:
        global_filters = normalize_filters([*(dashboard.filters or []), *(filters or [])])
        payloads: list[dict[str, Any]] = []
        for widget in widgets:
            try:
                payloads.append(
                    await self._widget_result(tenant_id, widget, global_filters, refresh=refresh)
                )
            except (ValidationError, NotFoundError) as exc:
                payloads.append(
                    {
                        "widget_id": str(widget.id),
                        "type": widget.type,
                        "title": widget.title,
                        "description": widget.description or "",
                        "error": exc.detail,
                        "data": [],
                        "rows": [],
                        "columns": [],
                        "value": None,
                        "total": None,
                        "cached": False,
                        "width": 12 if widget.type == "map" else None,
                    }
                )
        return {
            "dashboard": _dashboard_dict(dashboard, len(widgets)),
            "widgets": payloads,
            "filters": global_filters,
        }

    async def _widget_result(
        self,
        tenant_id: UUID,
        widget: DashboardWidgetModel,
        filters: list[str],
        *,
        refresh: bool,
        actor: Actor | None = None,
    ) -> dict[str, Any]:
        dataset = await self.datasets.get(tenant_id, widget.dataset_id)
        if dataset is None or dataset.status != "active":
            raise NotFoundError("Dataset no disponible.")
        if actor is not None and not await self.authz.can(
            actor,
            "dataset:read",
            Resource(
                type="dataset",
                id=dataset.id,
                dependency_id=dataset.dependency_id,
            ),
        ):
            raise NotFoundError("Dataset no disponible.")
        version = await self.versions.published(dataset.id)
        if version is None:
            raise NotFoundError("Dataset sin versión publicada.")
        if widget.type == "map":
            return await self._map_widget_result(
                tenant_id, dataset, version, widget, filters, refresh=refresh
            )
        config = validate_widget_config(widget.type, widget.config, version.schema)
        allowed_names = {str(field["name"]) for field in version.schema.get("fields", [])}
        applicable = [item for item in filters if item.split(":", 1)[0] in allowed_names]
        config = with_filters(config, applicable)
        key = cache_key(
            tenant_id=tenant_id,
            dataset_id=dataset.id,
            version_id=version.id,
            widget_type=widget.type,
            config=config,
            title=widget.title,
        )
        cache_key_redis = f"analytics:{tenant_id}:{dataset.id}:{key}"
        if not refresh and self.cache is not None:
            cached = await self.cache.get_json(cache_key_redis)
            if cached is not None:
                return {**cached, "widget_id": str(widget.id), "cached": True}
        if not refresh:
            cached = await self.repository.cached(key)
            if cached is not None:
                return {**cached, "widget_id": str(widget.id), "cached": True}
        result = await run_widget_query(
            self.session,
            tenant_id=tenant_id,
            dataset_id=dataset.id,
            schema=version.schema,
            widget_type=widget.type,
            config=config,
            version_id=version.id,
        )
        payload = {
            "widget_id": str(widget.id),
            "type": widget.type,
            "title": widget.title,
            "cached": False,
            **_result_dict(result),
        }
        await self.repository.store_cache(
            tenant_id=tenant_id,
            dataset_id=dataset.id,
            key=key,
            payload=payload,
            ttl_seconds=self.settings.analytics_cache_ttl_seconds,
        )
        if self.cache is not None:
            await self.cache.set_json(
                cache_key_redis,
                payload,
                self.settings.analytics_cache_ttl_seconds,
            )
        return payload

    async def _validate_widget(
        self,
        widget_type: str,
        config: Any,
        dataset: Dataset,
        version: DatasetVersion,
    ) -> Any:
        if widget_type == "map":
            if dataset.visibility != "public":
                raise ValidationError("El widget de mapa requiere un dataset público.")
            if self.explorer is None:
                raise NotFoundError("Servicio de exploración no disponible.")
            return await self.explorer.validate_map_widget_public(
                dataset.tenant_id, dataset.id, config
            )
        return validate_widget_config(widget_type, config, version.schema)

    @staticmethod
    def _map_config_with_filters(
        config: dict[str, Any], filters: list[str], schema: dict[str, Any]
    ) -> dict[str, Any]:
        if not filters:
            return config
        allowed = {str(field["name"]) for field in public_schema(schema)["fields"]}
        applicable = [item for item in filters if item.split(":", 1)[0] in allowed]
        if not applicable:
            return config
        merged_theme = {
            **config["theme"],
            "filters": sorted(
                set([*config["theme"].get("filters", []), *applicable])
            ),
        }
        return validate_map_widget_config(
            {**config, "theme": merged_theme}, schema=schema
        )

    async def _map_source_versions(
        self, config: dict[str, Any], tenant_id: UUID
    ) -> list[str]:
        source = (config.get("theme") or {}).get("source")
        if not source:
            return []
        source_version = await self.versions.published(UUID(str(source["dataset_id"])))
        if source_version is None:
            raise ValidationError("El dataset origen no tiene versión publicada.")
        return [str(source_version.id)]

    async def _map_widget_result(
        self,
        tenant_id: UUID,
        dataset: Dataset,
        version: DatasetVersion,
        widget: DashboardWidgetModel,
        filters: list[str],
        *,
        refresh: bool,
    ) -> dict[str, Any]:
        config = await self._validate_widget("map", widget.config, dataset, version)
        config = self._map_config_with_filters(config, filters, version.schema)
        extra_versions = await self._map_source_versions(config, tenant_id)
        key = cache_key(
            tenant_id=tenant_id,
            dataset_id=dataset.id,
            version_id=version.id,
            widget_type="map",
            config=config,
            title=widget.title,
            description=widget.description or "",
            extra_versions=extra_versions,
        )
        cache_key_redis = f"analytics:{tenant_id}:{dataset.id}:{key}"
        if not refresh and self.cache is not None:
            cached = await self.cache.get_json(cache_key_redis)
            if cached is not None:
                return {
                    **cached,
                    "widget_id": str(widget.id),
                    "description": widget.description or "",
                    "cached": True,
                }
        if not refresh:
            cached = await self.repository.cached(key)
            if cached is not None:
                return {
                    **cached,
                    "widget_id": str(widget.id),
                    "description": widget.description or "",
                    "cached": True,
                }
        if self.explorer is None:
            raise NotFoundError("Servicio de exploración no disponible.")
        payload = {
            "widget_id": str(widget.id),
            "type": "map",
            "title": widget.title,
            "description": widget.description or "",
            "cached": False,
            "width": 12,
            **await build_map_widget_payload(
                self.explorer,
                tenant_id=tenant_id,
                dataset_id=dataset.id,
                config=config,
            ),
        }
        await self.repository.store_cache(
            tenant_id=tenant_id,
            dataset_id=dataset.id,
            key=key,
            payload=payload,
            ttl_seconds=self.settings.analytics_cache_ttl_seconds,
        )
        if self.cache is not None:
            await self.cache.set_json(
                cache_key_redis,
                payload,
                self.settings.analytics_cache_ttl_seconds,
            )
        return payload

    # Exports ------------------------------------------------------------

    async def request_export(
        self,
        actor: Actor,
        dashboard_id: UUID,
        *,
        fmt: str,
        widget_id: UUID | None = None,
        filters: list[str] | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        await self.authz.ensure(actor, ANALYTICS_EXPORT)
        dashboard = await self._dashboard(actor, dashboard_id)
        if fmt not in {"csv", "pdf"}:
            raise ValidationError("Formato de exportación no soportado.")
        widgets = await self.repository.widgets(dashboard.id)
        if widget_id is not None:
            widget = await self.repository.get_widget(actor.tenant_id, widget_id)
            if widget is None or widget.dashboard_id != dashboard.id:
                raise NotFoundError("Widget no encontrado.")
            widgets = [widget]
        for widget in widgets:
            await self._dataset_for(actor, widget.dataset_id)
        row = await self.repository.add_export(
            tenant_id=actor.tenant_id,
            dashboard_id=dashboard.id,
            widget_id=widget_id,
            fmt=fmt,
            filters=normalize_filters([*(dashboard.filters or []), *(filters or [])]),
            requested_by=actor.user_id,
            expires_hours=self.settings.analytics_export_expire_hours,
        )
        await self.audit.record(
            tenant_id=actor.tenant_id,
            action="analytics.export_requested",
            entity_type="analytics_export",
            actor_type="user",
            actor_id=actor.user_id,
            actor_label=actor.email,
            entity_id=str(row.id),
            after={"format": fmt, "dashboard_id": str(dashboard.id)},
            request_id=request_id,
        )
        if self.settings.analytics_sync_exports:
            await self.execute_export(row.id, actor.tenant_id)
        else:
            from nexo.workers.tasks.analytics import run_analytics_export

            run_analytics_export.delay(str(row.id), str(actor.tenant_id))
        refreshed = await self.repository.get_export(actor.tenant_id, row.id)
        if refreshed is None:
            raise NotFoundError("Exportación no encontrada.")
        return _export_dict(refreshed)

    async def execute_export(self, export_id: UUID, tenant_id: UUID) -> None:
        row = await self.repository.get_export_platform(export_id)
        if row is None or row.tenant_id != tenant_id:
            return
        row.status = "running"
        await self.repository.save_export(row)
        EXPORT_JOBS.labels(row.status, row.format).inc()
        try:
            dashboard = await self.repository.get_dashboard(tenant_id, row.dashboard_id)
            if dashboard is None:
                raise NotFoundError("Tablero no encontrado.")
            widgets = await self.repository.widgets(dashboard.id)
            if row.widget_id is not None:
                widgets = [widget for widget in widgets if widget.id == row.widget_id]
            payload = await self._dashboard_data(
                tenant_id, dashboard, widgets, filters=list(row.filters or [])
            )
            extension = "csv" if row.format == "csv" else "pdf"
            if row.format == "csv":
                content = _csv_payload(payload, single=row.widget_id is not None)
                content_type = "text/csv; charset=utf-8"
            else:
                content = render_dashboard_pdf(
                    title=dashboard.title,
                    widgets=payload["widgets"],
                    filters=list(row.filters or []),
                )
                content_type = "application/pdf"
            key = f"analytics/{tenant_id}/{dashboard.id}/{row.id}.{extension}"
            self.storage.put_bytes(key, content, content_type)
            row.object_key = key
            row.content_type = content_type
            row.size_bytes = len(content)
            row.status = "ready"
            row.error = None
            await self.outbox.append(
                tenant_id,
                "analytics.export_ready",
                {
                    "export_id": str(row.id),
                    "dashboard_id": str(dashboard.id),
                    "requested_by": str(row.requested_by) if row.requested_by else None,
                },
            )
        except Exception as exc:
            row.status = "failed"
            row.error = str(exc)[:500]
        await self.repository.save_export(row)
        EXPORT_JOBS.labels(row.status, row.format).inc()

    async def export_status(self, actor: Actor, export_id: UUID) -> dict[str, Any]:
        await self.authz.ensure(actor, ANALYTICS_EXPORT)
        row = await self.repository.get_export(actor.tenant_id, export_id)
        if row is None:
            raise NotFoundError("Exportación no encontrada.")
        return _export_dict(row)

    async def download(self, actor: Actor, export_id: UUID) -> tuple[str, str, bytes]:
        await self.authz.ensure(actor, ANALYTICS_EXPORT)
        row = await self.repository.get_export(actor.tenant_id, export_id)
        if row is None:
            raise NotFoundError("Exportación no encontrada.")
        if row.status == "queued" or row.status == "running":
            raise ConflictError("La exportación todavía se está generando.")
        if row.status != "ready" or not row.object_key:
            raise ConflictError(row.error or "La exportación no está disponible.")
        if row.expires_at <= datetime.now(UTC):
            raise ConflictError("La exportación expiró.")
        content = self.storage.get_bytes(row.object_key)
        extension = "csv" if row.format == "csv" else "pdf"
        return row.content_type or "application/octet-stream", f"tablero.{extension}", content

    async def cleanup_expired(self) -> int:
        cache = await self.repository.cleanup_expired_cache()
        exports = await self.repository.cleanup_expired_exports()
        return cache + exports

    # Helpers ------------------------------------------------------------

    async def _dashboard(
        self, actor: Actor, dashboard_id: UUID, *, require_write: bool = False
    ) -> DashboardModel:
        await self.authz.ensure(actor, ANALYTICS_WRITE if require_write else ANALYTICS_READ)
        dashboard = await self.repository.get_dashboard(actor.tenant_id, dashboard_id)
        if dashboard is None or dashboard.status == "archived":
            raise NotFoundError("Tablero no encontrado.")
        return dashboard

    async def _dataset_for(self, actor: Actor, dataset_id: UUID) -> tuple[Dataset, DatasetVersion]:
        dataset = await self.datasets.get(actor.tenant_id, dataset_id)
        if dataset is None or dataset.status != "active":
            raise NotFoundError("Dataset no encontrado.")
        if not await self.authz.can(
            actor,
            "dataset:read",
            Resource(type="dataset", id=dataset.id, dependency_id=dataset.dependency_id),
        ):
            raise NotFoundError("Dataset no encontrado.")
        version = await self.versions.published(dataset.id)
        if version is None:
            raise ConflictError("El dataset no tiene versión publicada.")
        return dataset, version


def _result_dict(result: WidgetResult) -> dict[str, Any]:
    return {
        "data": result.data,
        "value": result.value,
        "columns": result.columns,
        "rows": result.rows,
        "total": result.total,
        "dataset_version_id": result.dataset_version_id,
    }


def _dashboard_dict(dashboard: DashboardModel, widget_count: int) -> dict[str, Any]:
    return {
        "id": str(dashboard.id),
        "slug": dashboard.slug,
        "title": dashboard.title,
        "description": dashboard.description,
        "visibility": dashboard.visibility,
        "status": dashboard.status,
        "layout": dashboard.layout or {},
        "filters": dashboard.filters or [],
        "version": dashboard.version,
        "widget_count": widget_count,
        "published_at": dashboard.published_at.isoformat() if dashboard.published_at else None,
        "created_at": dashboard.created_at.isoformat() if dashboard.created_at else None,
        "updated_at": dashboard.updated_at.isoformat() if dashboard.updated_at else None,
    }


def _widget_dict(widget: DashboardWidgetModel) -> dict[str, Any]:
    return {
        "id": str(widget.id),
        "dashboard_id": str(widget.dashboard_id),
        "dataset_id": str(widget.dataset_id),
        "type": widget.type,
        "title": widget.title,
        "description": widget.description or "",
        "config": widget.config or {},
        "position": widget.position,
        "width": widget.width,
        "created_at": widget.created_at.isoformat() if widget.created_at else None,
        "updated_at": widget.updated_at.isoformat() if widget.updated_at else None,
    }


def _export_dict(row: AnalyticsExportModel) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "dashboard_id": str(row.dashboard_id),
        "widget_id": str(row.widget_id) if row.widget_id else None,
        "format": row.format,
        "status": row.status,
        "size_bytes": row.size_bytes,
        "error": row.error,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
    }


def _csv_payload(payload: dict[str, Any], *, single: bool) -> bytes:
    output = io.StringIO()
    writer = csv.writer(output)
    widgets = payload["widgets"]
    if single and len(widgets) == 1:
        widget = widgets[0]
        if widget.get("type") == "map":
            return output.getvalue().encode("utf-8")
        if widget.get("type") == "table":
            columns = [str(column) for column in widget.get("columns") or []]
            writer.writerow(columns)
            for row in widget.get("rows") or []:
                writer.writerow([row.get(column, "") for column in columns])
        else:
            writer.writerow(["label", "value"])
            for item in widget.get("data") or []:
                writer.writerow([item.get("label", ""), item.get("value", "")])
            if widget.get("type") == "kpi":
                writer.writerow(["value", widget.get("value", "")])
    else:
        writer.writerow(["widget", "row", "label", "value"])
        for widget in widgets:
            title = widget.get("title", "")
            if widget.get("type") == "map":
                continue
            if widget.get("type") == "table":
                for index, row in enumerate(widget.get("rows") or [], start=1):
                    for column in widget.get("columns") or []:
                        writer.writerow([title, index, column, row.get(column, "")])
            elif widget.get("type") == "kpi":
                writer.writerow([title, "", "value", widget.get("value", "")])
            else:
                for item in widget.get("data") or []:
                    writer.writerow([title, "", item.get("label", ""), item.get("value", "")])
    return output.getvalue().encode("utf-8")
