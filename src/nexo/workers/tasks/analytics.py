from __future__ import annotations

import asyncio
from uuid import UUID

from nexo.analytics.infrastructure.services import AnalyticsServices
from nexo.bootstrap.settings import get_settings
from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database
from nexo.workers.celery_app import celery_app


async def _export(export_id: str, tenant_id: str) -> None:
    settings = get_settings()
    database = Database(settings.app_database_url or settings.database_url)
    try:
        async with database.session_for_tenant(
            UUID(tenant_id), actor_label="analytics-export-worker"
        ) as session:
            services = AnalyticsServices.build(settings)
            await services.service(session).execute_export(UUID(export_id), UUID(tenant_id))
    finally:
        await database.dispose()


async def _cleanup() -> int:
    settings = get_settings()
    database = Database(settings.app_database_url or settings.database_url)
    try:
        async with database.session(
            RequestContext(is_platform_admin=True, actor_label="analytics-cleanup")
        ) as session:
            services = AnalyticsServices.build(settings)
            return await services.service(session).cleanup_expired()
    finally:
        await database.dispose()


@celery_app.task(name="nexo.analytics.export")
def run_analytics_export(export_id: str, tenant_id: str) -> str:
    asyncio.run(_export(export_id, tenant_id))
    return export_id


@celery_app.task(name="nexo.analytics.cleanup")
def cleanup_analytics_exports() -> int:
    return asyncio.run(_cleanup())
