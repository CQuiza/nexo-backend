from __future__ import annotations

import asyncio

from nexo.bootstrap.settings import get_settings
from nexo.notifications.application.dispatch import NotificationDispatcher
from nexo.notifications.infrastructure.services import NotificationServices
from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database
from nexo.workers.celery_app import celery_app


async def _dispatch() -> int:
    settings = get_settings()
    database = Database(settings.app_database_url or settings.database_url)
    try:
        async with database.session(
            RequestContext(is_platform_admin=True, actor_label="notification-dispatcher")
        ) as session:
            service = NotificationServices.build(settings).service(session)
            return await NotificationDispatcher(session, settings).process(service)
    finally:
        await database.dispose()


async def _cleanup() -> int:
    settings = get_settings()
    database = Database(settings.app_database_url or settings.database_url)
    try:
        async with database.session(
            RequestContext(is_platform_admin=True, actor_label="notification-cleanup")
        ) as session:
            return await NotificationServices.build(settings).service(session).cleanup()
    finally:
        await database.dispose()


@celery_app.task(name="nexo.notifications.dispatch")
def dispatch_notifications() -> int:
    return asyncio.run(_dispatch())


@celery_app.task(name="nexo.notifications.cleanup")
def cleanup_notifications() -> int:
    return asyncio.run(_cleanup())
