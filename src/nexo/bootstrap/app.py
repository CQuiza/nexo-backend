from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.middleware.gzip import GZipMiddleware

from nexo import __version__
from nexo.analytics.infrastructure.http.analytics import (
    public_router as public_analytics_router,
)
from nexo.analytics.infrastructure.http.analytics import (
    router as analytics_router,
)
from nexo.audit.infrastructure.http.audit import (
    platform_router as platform_audit_router,
)
from nexo.audit.infrastructure.http.audit import router as audit_router
from nexo.bootstrap.container import Container
from nexo.bootstrap.errors import register_exception_handlers
from nexo.bootstrap.logging import configure_logging
from nexo.bootstrap.metrics import MetricsMiddleware, refresh_db_pool_metrics
from nexo.bootstrap.middleware import RequestIDMiddleware, SecurityHeadersMiddleware
from nexo.bootstrap.observability import init_sentry
from nexo.bootstrap.settings import Settings, get_settings
from nexo.catalog.infrastructure.http.catalog import public_router as public_catalog_router
from nexo.catalog.infrastructure.http.catalog import router as catalog_router
from nexo.connectors.infrastructure.http.connectors import router as connectors_router
from nexo.explorer.infrastructure.http.explorer import router as explorer_router
from nexo.explorer.infrastructure.http.public import (
    public_router as public_explorer_router,
)
from nexo.gis.infrastructure.http.gis import public_router as public_gis_router
from nexo.gis.infrastructure.http.gis import router as gis_router
from nexo.governance.infrastructure.http.governance import router as governance_router
from nexo.identity.infrastructure.http import auth_router, platform_auth_router
from nexo.ingestion.infrastructure.http.ingestion import router as ingestion_router
from nexo.notifications.infrastructure.http.notifications import router as notifications_router
from nexo.organization.infrastructure.http.organization import router as organization_router
from nexo.publication.api.infrastructure.cors import PublicApiCorsMiddleware
from nexo.publication.api.infrastructure.http.public_api import router as public_api_router
from nexo.publication.infrastructure.http.publication import (
    router as publication_router,
)
from nexo.publication.infrastructure.http.publication import (
    sitemap_router,
)
from nexo.records.infrastructure.http.records import router as records_router
from nexo.shared.domain.errors import NexoError
from nexo.shared.infrastructure.health import HealthCheck
from nexo.shared.infrastructure.http.health import router as health_router
from nexo.tenancy.infrastructure.http import platform_router, tenant_router
from nexo.tenancy.infrastructure.http.middleware import TenantContextMiddleware


def create_app(
    settings: Settings | None = None,
    *,
    health_checker: HealthCheck | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(
        level=settings.log_level,
        json_logs=settings.log_format == "json",
    )
    init_sentry(settings)

    container = Container.build(settings)
    if health_checker is not None:
        container.health = health_checker

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await container.dispose()

    app = FastAPI(
        title="NEXO API",
        summary="Plataforma multi-tenant de integración y publicación de datos territoriales.",
        version=__version__,
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url="/openapi.json",
    )
    app.state.container = container

    app.add_middleware(TenantContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[settings.request_id_header],
    )
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(GZipMiddleware, minimum_size=500)
    app.add_middleware(RequestIDMiddleware, header_name=settings.request_id_header)
    app.add_middleware(PublicApiCorsMiddleware)
    app.add_middleware(MetricsMiddleware)

    register_exception_handlers(app)

    app.include_router(health_router)
    app.include_router(tenant_router)
    app.include_router(platform_router)
    app.include_router(auth_router)
    app.include_router(platform_auth_router)
    app.include_router(organization_router)
    app.include_router(catalog_router)
    app.include_router(public_catalog_router)
    app.include_router(records_router)
    app.include_router(ingestion_router)
    app.include_router(connectors_router)
    app.include_router(governance_router)
    app.include_router(gis_router)
    app.include_router(public_gis_router)
    app.include_router(explorer_router)
    app.include_router(public_explorer_router)
    app.include_router(analytics_router)
    app.include_router(public_analytics_router)
    app.include_router(publication_router)
    app.include_router(sitemap_router)
    app.include_router(public_api_router)
    app.include_router(notifications_router)
    app.include_router(audit_router)
    app.include_router(platform_audit_router)

    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request) -> Response:
        if not container.settings.metrics_enabled:
            return Response(status_code=404)
        expected = container.settings.metrics_token
        if (
            expected is not None
            and request.headers.get("X-Metrics-Token") != expected.get_secret_value()
        ):
            return Response(status_code=404)
        refresh_db_pool_metrics(container.database)
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/", tags=["meta"], summary="Metadatos del servicio")
    async def meta() -> dict[str, str]:
        return {
            "name": settings.app_name,
            "version": __version__,
            "environment": settings.environment,
        }

    if settings.debug:

        @app.get("/_debug/error", include_in_schema=False)
        async def debug_error() -> None:
            raise NexoError(
                "Error de prueba para verificar RFC 7807.",
                code="debug-error",
                status_code=418,
                title="Error de prueba",
            )

        @app.get("/_debug/validate", include_in_schema=False)
        async def debug_validate(value: int) -> dict[str, int]:
            return {"value": value}

    return app
