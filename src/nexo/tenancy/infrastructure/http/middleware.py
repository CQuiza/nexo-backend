from __future__ import annotations

from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from nexo.bootstrap.container import get_container
from nexo.bootstrap.logging import get_logger, get_request_id
from nexo.shared.application.context import RequestContext

logger = get_logger(__name__)

SKIP_PREFIXES = (
    "/health",
    "/api/v1/platform",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/_debug",
)


class TenantContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        path = request.url.path
        if request.method == "OPTIONS" or path == "/" or path.startswith(SKIP_PREFIXES):
            return await call_next(request)

        container = get_container(request)
        resolver = container.tenancy.resolver
        request.state.tenant = None
        request.state.tenant_error = None

        try:
            impersonation_token = request.headers.get("X-Impersonation-Token", "")
            if impersonation_token:
                tenant = await resolver.resolve_impersonation(impersonation_token)
                if tenant is None:
                    request.state.tenant_error = "invalid_impersonation"
            else:
                tenant = await resolver.resolve_host(request.headers.get("host", ""))
                if tenant is None:
                    request.state.tenant_error = "tenant_not_found"
            if tenant is not None:
                request.state.tenant = tenant
                request.state.context = RequestContext(
                    tenant_id=tenant.id,
                    impersonation_id=tenant.impersonation_id,
                    actor_label=tenant.impersonated_by,
                    request_id=get_request_id(),
                )
        except Exception:
            logger.exception("tenant_resolution_failed", path=path)
            request.state.tenant_error = "resolution_failed"

        return await call_next(request)
