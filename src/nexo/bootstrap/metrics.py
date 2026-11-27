from __future__ import annotations

import re
from typing import Any

from prometheus_client import Counter, Gauge, Histogram
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

REQUEST_COUNT = Counter(
    "nexo_http_requests_total",
    "Solicitudes HTTP",
    ["method", "route", "status"],
)
REQUEST_ERRORS = Counter(
    "nexo_http_errors_total",
    "Respuestas HTTP 5xx",
    ["method", "route", "status"],
)
REQUEST_LATENCY = Histogram(
    "nexo_http_request_duration_seconds",
    "Latencia de solicitudes HTTP",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
REQUEST_IN_PROGRESS = Gauge(
    "nexo_http_requests_in_progress",
    "Solicitudes HTTP en curso",
    ["method"],
)
CELERY_TASKS = Counter(
    "nexo_celery_tasks_total",
    "Tareas Celery",
    ["task", "status"],
)
CELERY_DURATION = Histogram(
    "nexo_celery_task_duration_seconds",
    "Duración de tareas Celery",
    ["task"],
    buckets=(0.1, 0.5, 1, 5, 15, 30, 60, 300, 900),
)
INGESTION_JOBS = Counter("nexo_ingestion_jobs_total", "Jobs de ingesta", ["status"])
EXPORT_JOBS = Counter("nexo_export_jobs_total", "Exportaciones", ["status", "format"])
TILE_REQUESTS = Counter("nexo_tile_requests_total", "Teselas MVT servidas", ["status"])
DB_POOL_CHECKED_OUT = Gauge("nexo_db_pool_checked_out", "Conexiones DB en uso")
DB_POOL_SIZE = Gauge("nexo_db_pool_size", "Tamaño del pool DB")

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
_NUMBER = re.compile(r"/\d+(?=/|$)")


def route_label(request: Request) -> str:
    route: Any = request.scope.get("route")
    path = getattr(route, "path", None) or request.url.path
    return _NUMBER.sub("/:id", _UUID.sub(":id", path))


class MetricsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Any) -> Response:
        if request.url.path in {"/metrics", "/health/live", "/health/ready"}:
            return await call_next(request)
        method = request.method
        REQUEST_IN_PROGRESS.labels(method).inc()
        try:
            with REQUEST_LATENCY.labels(method, route_label(request)).time():
                response = await call_next(request)
        finally:
            REQUEST_IN_PROGRESS.labels(method).dec()
        route = route_label(request)
        status = str(response.status_code)
        REQUEST_COUNT.labels(method, route, status).inc()
        if response.status_code >= 500:
            REQUEST_ERRORS.labels(method, route, status).inc()
        return response


def refresh_db_pool_metrics(database: Any) -> None:
    pool = getattr(database.engine, "pool", None)
    if pool is None:
        return
    try:
        DB_POOL_CHECKED_OUT.set(float(pool.checkedout()))
        DB_POOL_SIZE.set(float(pool.size()))
    except Exception:
        return
