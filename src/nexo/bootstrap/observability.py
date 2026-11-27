from __future__ import annotations

import sentry_sdk
from sentry_sdk.integrations.celery import CeleryIntegration
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration
from sentry_sdk.types import Event, Hint

from nexo import __version__
from nexo.bootstrap.settings import Settings

SENSITIVE_KEYS = ("password", "secret", "token", "authorization", "cookie", "api_key")


def _scrub_event(event: Event, _hint: Hint) -> Event | None:
    breadcrumbs = event.get("breadcrumbs")
    values = breadcrumbs.get("values", []) if isinstance(breadcrumbs, dict) else []
    for breadcrumb in values:
        data = breadcrumb.get("data") if isinstance(breadcrumb, dict) else None
        if isinstance(data, dict):
            for key in list(data):
                if any(sensitive in key.lower() for sensitive in SENSITIVE_KEYS):
                    data.pop(key, None)
    request = event.get("request")
    if isinstance(request, dict):
        request.pop("data", None)
        request.pop("cookies", None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            request["headers"] = {
                key: value
                for key, value in headers.items()
                if key.lower() in {"user-agent", "x-request-id"}
            }
    extra = event.get("extra")
    if isinstance(extra, dict):
        for key in list(extra):
            if any(sensitive in key.lower() for sensitive in SENSITIVE_KEYS):
                extra.pop(key, None)
    return event


def init_sentry(settings: Settings) -> None:
    if not settings.sentry_dsn:
        return
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.sentry_environment or settings.environment,
        release=settings.sentry_release or f"nexo-backend@{__version__}",
        traces_sample_rate=settings.sentry_traces_sample_rate,
        profiles_sample_rate=settings.sentry_profiles_sample_rate,
        max_breadcrumbs=50,
        send_default_pii=False,
        attach_stacktrace=True,
        before_send=_scrub_event,
        integrations=[
            FastApiIntegration(),
            SqlalchemyIntegration(),
            CeleryIntegration(),
        ],
    )
