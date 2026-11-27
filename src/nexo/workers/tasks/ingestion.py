from __future__ import annotations

import asyncio
from uuid import UUID

from nexo.bootstrap.metrics import INGESTION_JOBS
from nexo.bootstrap.settings import get_settings
from nexo.ingestion.infrastructure.services import IngestionServices
from nexo.shared.infrastructure.db import Database
from nexo.workers.celery_app import celery_app


async def _parse(job_id: str, tenant_id: str) -> None:
    settings = get_settings()
    database = Database(settings.app_database_url or settings.database_url)
    try:
        async with database.session_for_tenant(
            UUID(tenant_id), actor_label="ingestion-worker"
        ) as session:
            services = IngestionServices.build(settings)
            await services.service(session).parse_job(UUID(job_id), tenant_id=UUID(tenant_id))
            INGESTION_JOBS.labels("success").inc()
    except Exception:
        INGESTION_JOBS.labels("failed").inc()
        raise
    finally:
        await database.dispose()


async def _cleanup() -> int:
    settings = get_settings()
    database = Database(settings.app_database_url or settings.database_url)
    cleaned = 0
    try:
        async with database.session() as session:
            services = IngestionServices.build(settings)
            cleaned = await services.service(session).cleanup_expired()
    finally:
        await database.dispose()
    return cleaned


@celery_app.task(name="nexo.ingestion.parse_job")
def parse_job_task(job_id: str, tenant_id: str) -> str:
    asyncio.run(_parse(job_id, tenant_id))
    return job_id


@celery_app.task(name="nexo.ingestion.cleanup")
def cleanup_task() -> int:
    return asyncio.run(_cleanup())
