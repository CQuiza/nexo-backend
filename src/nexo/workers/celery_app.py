from __future__ import annotations

from celery import Celery

from nexo.bootstrap.observability import init_sentry
from nexo.bootstrap.settings import get_settings
from nexo.workers.observability import register_worker_metrics

settings = get_settings()
init_sentry(settings)
register_worker_metrics()

celery_app = Celery(
    "nexo",
    broker=settings.rabbitmq_url,
    backend=None,
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_default_queue="nexo.maintenance",
    task_routes={
        "nexo.ingestion.*": {"queue": "nexo.ingestion"},
        "nexo.notifications.*": {"queue": "nexo.notifications"},
        "nexo.exports.*": {"queue": "nexo.exports"},
        "nexo.analytics.export": {"queue": "nexo.exports"},
        "nexo.maintenance.*": {"queue": "nexo.maintenance"},
    },
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "cleanup-ingestion": {
            "task": "nexo.ingestion.cleanup",
            "schedule": 3600.0,
        },
        "connectors-tick": {
            "task": "nexo.connectors.tick",
            "schedule": 60.0,
        },
        "analytics-export-cleanup": {
            "task": "nexo.analytics.cleanup",
            "schedule": 3600.0,
        },
        "notifications-dispatch": {
            "task": "nexo.notifications.dispatch",
            "schedule": 30.0,
        },
        "notifications-cleanup": {
            "task": "nexo.notifications.cleanup",
            "schedule": 3600.0,
        },
    },
)


@celery_app.task(name="nexo.maintenance.healthcheck")
def healthcheck() -> dict[str, str]:
    return {"status": "ok"}


from nexo.workers.tasks import analytics as _analytics_tasks  # noqa: E402,F401
from nexo.workers.tasks import connectors as _connector_tasks  # noqa: E402,F401
from nexo.workers.tasks import ingestion as _ingestion_tasks  # noqa: E402,F401
from nexo.workers.tasks import notifications as _notification_tasks  # noqa: E402,F401
