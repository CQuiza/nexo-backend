from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.analytics.infrastructure.models import (
    AnalyticsExportModel,
    DashboardCacheModel,
    DashboardModel,
    DashboardWidgetModel,
)
from nexo.shared.domain.ids import uuid7


class AnalyticsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # Dashboards ---------------------------------------------------------

    async def list_dashboards(
        self, tenant_id: UUID, *, public_only: bool = False
    ) -> list[tuple[DashboardModel, int]]:
        counts = (
            select(
                DashboardWidgetModel.dashboard_id,
                func.count().label("widgets"),
            )
            .where(DashboardWidgetModel.tenant_id == tenant_id)
            .group_by(DashboardWidgetModel.dashboard_id)
            .subquery()
        )
        rows = (
            await self.session.execute(
                select(DashboardModel, func.coalesce(counts.c.widgets, 0))
                .outerjoin(counts, counts.c.dashboard_id == DashboardModel.id)
                .where(
                    DashboardModel.tenant_id == tenant_id,
                    DashboardModel.status != "archived",
                    *(
                        [
                            DashboardModel.status == "published",
                            DashboardModel.visibility == "public",
                        ]
                        if public_only
                        else []
                    ),
                )
                .order_by(DashboardModel.updated_at.desc())
            )
        ).all()
        return [(row[0], int(row[1])) for row in rows]

    async def get_dashboard(self, tenant_id: UUID, dashboard_id: UUID) -> DashboardModel | None:
        row = await self.session.get(DashboardModel, dashboard_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return row

    async def get_dashboard_by_slug(self, tenant_id: UUID, slug: str) -> DashboardModel | None:
        return (
            await self.session.execute(
                select(DashboardModel).where(
                    DashboardModel.tenant_id == tenant_id,
                    DashboardModel.slug == slug,
                )
            )
        ).scalar_one_or_none()

    async def slug_exists(self, tenant_id: UUID, slug: str, *, exclude: UUID | None = None) -> bool:
        stmt = (
            select(func.count())
            .select_from(DashboardModel)
            .where(DashboardModel.tenant_id == tenant_id, DashboardModel.slug == slug)
        )
        if exclude is not None:
            stmt = stmt.where(DashboardModel.id != exclude)
        return bool((await self.session.execute(stmt)).scalar_one())

    async def add_dashboard(
        self,
        *,
        tenant_id: UUID,
        slug: str,
        title: str,
        description: str,
        visibility: str,
        layout: dict,
        filters: list,
        created_by: UUID | None,
    ) -> DashboardModel:
        row = DashboardModel(
            id=uuid7(),
            tenant_id=tenant_id,
            slug=slug,
            title=title,
            description=description,
            visibility=visibility,
            status="draft",
            layout=layout,
            filters=filters,
            version=0,
            created_by=created_by,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def save_dashboard(self, dashboard: DashboardModel) -> DashboardModel:
        dashboard.updated_at = datetime.now(UTC)
        await self.session.flush()
        return dashboard

    # Widgets ------------------------------------------------------------

    async def widgets(self, dashboard_id: UUID) -> list[DashboardWidgetModel]:
        return list(
            (
                await self.session.scalars(
                    select(DashboardWidgetModel)
                    .where(DashboardWidgetModel.dashboard_id == dashboard_id)
                    .order_by(DashboardWidgetModel.position, DashboardWidgetModel.created_at)
                )
            ).all()
        )

    async def get_widget(self, tenant_id: UUID, widget_id: UUID) -> DashboardWidgetModel | None:
        row = await self.session.get(DashboardWidgetModel, widget_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return row

    async def next_position(self, dashboard_id: UUID) -> int:
        value = (
            await self.session.execute(
                select(func.coalesce(func.max(DashboardWidgetModel.position), -1)).where(
                    DashboardWidgetModel.dashboard_id == dashboard_id
                )
            )
        ).scalar_one()
        return int(value) + 1

    async def add_widget(
        self,
        *,
        tenant_id: UUID,
        dashboard_id: UUID,
        dataset_id: UUID,
        widget_type: str,
        title: str,
        config: dict,
        position: int,
        width: int,
        description: str = "",
    ) -> DashboardWidgetModel:
        row = DashboardWidgetModel(
            id=uuid7(),
            tenant_id=tenant_id,
            dashboard_id=dashboard_id,
            dataset_id=dataset_id,
            type=widget_type,
            title=title,
            description=description,
            config=config,
            position=position,
            width=width,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def save_widget(self, widget: DashboardWidgetModel) -> DashboardWidgetModel:
        widget.updated_at = datetime.now(UTC)
        await self.session.flush()
        return widget

    async def delete_widget(self, widget: DashboardWidgetModel) -> None:
        await self.session.delete(widget)
        await self.session.flush()

    # Cache --------------------------------------------------------------

    async def cached(self, cache_key: str) -> dict | None:
        row = (
            await self.session.execute(
                select(DashboardCacheModel).where(
                    DashboardCacheModel.cache_key == cache_key,
                    DashboardCacheModel.expires_at > datetime.now(UTC),
                )
            )
        ).scalar_one_or_none()
        return dict(row.payload) if row else None

    async def store_cache(
        self,
        *,
        tenant_id: UUID,
        dataset_id: UUID,
        key: str,
        payload: dict,
        ttl_seconds: int,
    ) -> None:
        row = (
            await self.session.execute(
                select(DashboardCacheModel).where(DashboardCacheModel.cache_key == key)
            )
        ).scalar_one_or_none()
        expiry = datetime.now(UTC) + timedelta(seconds=ttl_seconds)
        if row is None:
            self.session.add(
                DashboardCacheModel(
                    id=uuid7(),
                    tenant_id=tenant_id,
                    dataset_id=dataset_id,
                    cache_key=key,
                    payload=payload,
                    expires_at=expiry,
                )
            )
        else:
            row.payload = payload
            row.expires_at = expiry
        await self.session.flush()

    async def invalidate_dataset(self, tenant_id: UUID, dataset_id: UUID) -> None:
        await self.session.execute(
            delete(DashboardCacheModel).where(
                DashboardCacheModel.tenant_id == tenant_id,
                DashboardCacheModel.dataset_id == dataset_id,
            )
        )

    # Exports ------------------------------------------------------------

    async def add_export(
        self,
        *,
        tenant_id: UUID,
        dashboard_id: UUID,
        widget_id: UUID | None,
        fmt: str,
        filters: list[str],
        requested_by: UUID | None,
        expires_hours: int,
    ) -> AnalyticsExportModel:
        row = AnalyticsExportModel(
            id=uuid7(),
            tenant_id=tenant_id,
            dashboard_id=dashboard_id,
            widget_id=widget_id,
            format=fmt,
            status="queued",
            filters=filters,
            requested_by=requested_by,
            expires_at=datetime.now(UTC) + timedelta(hours=expires_hours),
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def get_export(self, tenant_id: UUID, export_id: UUID) -> AnalyticsExportModel | None:
        row = await self.session.get(AnalyticsExportModel, export_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return row

    async def get_export_platform(self, export_id: UUID) -> AnalyticsExportModel | None:
        return await self.session.get(AnalyticsExportModel, export_id)

    async def save_export(self, row: AnalyticsExportModel) -> AnalyticsExportModel:
        row.updated_at = datetime.now(UTC)
        await self.session.flush()
        return row

    async def cleanup_expired_cache(self) -> int:
        result = await self.session.execute(
            delete(DashboardCacheModel).where(DashboardCacheModel.expires_at < datetime.now(UTC))
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def cleanup_expired_exports(self) -> int:
        result = await self.session.execute(
            text(
                "UPDATE analytics_exports SET status = 'expired' "
                "WHERE status = 'ready' AND expires_at < now()"
            )
        )
        return int(getattr(result, "rowcount", 0) or 0)
