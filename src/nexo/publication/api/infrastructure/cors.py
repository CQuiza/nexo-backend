from __future__ import annotations

from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

PUBLIC_API_PREFIX = "/api/v1/public-api"
ALLOWED_METHODS = "GET, OPTIONS"
ALLOWED_HEADERS = "X-API-Key, Content-Type, If-None-Match"
EXPOSE_HEADERS = (
    "ETag, Last-Modified, X-RateLimit-Limit, X-RateLimit-Remaining, X-RateLimit-Reset, Retry-After"
)


class PublicApiCorsMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if not request.url.path.startswith(PUBLIC_API_PREFIX):
            return await call_next(request)
        origin = request.headers.get("origin")
        if not origin:
            return await call_next(request)
        container = request.app.state.container
        tenant = await container.tenancy.resolver.resolve_host(request.headers.get("host", ""))
        allowed: list[str] = []
        if tenant is not None:
            raw = (tenant.settings or {}).get("api_cors_origins", [])
            if isinstance(raw, str):
                allowed = [item.strip() for item in raw.split(",") if item.strip()]
            elif isinstance(raw, list):
                allowed = [str(item).strip() for item in raw if str(item).strip()]

        scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
        host = request.headers.get("host", "")
        same_origin = f"{scheme}://{host}"
        if origin != same_origin and origin not in allowed:
            if request.method == "OPTIONS":
                return Response(status_code=403)
            return Response(status_code=403, content="Origen no permitido.")

        if request.method == "OPTIONS":
            return Response(
                status_code=204,
                headers={
                    "Access-Control-Allow-Origin": origin,
                    "Access-Control-Allow-Methods": ALLOWED_METHODS,
                    "Access-Control-Allow-Headers": ALLOWED_HEADERS,
                    "Access-Control-Max-Age": "600",
                    "Vary": "Origin",
                },
            )
        response = await call_next(request)
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Expose-Headers"] = EXPOSE_HEADERS
        response.headers["Vary"] = "Origin"
        return response
