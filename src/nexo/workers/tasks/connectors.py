from __future__ import annotations

import asyncio
from uuid import UUID

from nexo.bootstrap.settings import get_settings
from nexo.connectors.infrastructure.services import ConnectorsServices
from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database
from nexo.workers.celery_app import celery_app


async def _run(run_id: str, connector_id: str, tenant_id: str) -> None:
    settings = get_settings()
    database = Database(settings.app_database_url or settings.database_url)
    try:
        async with database.session_for_tenant(
            UUID(tenant_id), actor_label="connector-worker"
        ) as session:
            services = ConnectorsServices.build(settings)
            await services.service(session).execute_run(
                UUID(run_id), UUID(connector_id), UUID(tenant_id)
            )
    finally:
        await database.dispose()


async def _tick() -> int:
    settings = get_settings()
    database = Database(settings.app_database_url or settings.database_url)
    scheduled: list[tuple[UUID, UUID, UUID]] = []
    try:
        async with database.session(
            RequestContext(is_platform_admin=True, actor_label="connector-scheduler")
        ) as session:
            services = ConnectorsServices.build(settings)
            scheduled = await services.service(session).schedule_due()
    finally:
        await database.dispose()
    for run_id, connector_id, tenant_id in scheduled:
        run_connector_task.delay(str(run_id), str(connector_id), str(tenant_id))
    return len(scheduled)


@celery_app.task(name="nexo.connectors.run")
def run_connector_task(run_id: str, connector_id: str, tenant_id: str) -> str:
    asyncio.run(_run(run_id, connector_id, tenant_id))
    return run_id


@celery_app.task(name="nexo.connectors.tick")
def connectors_tick_task() -> int:
    return asyncio.run(_tick())
