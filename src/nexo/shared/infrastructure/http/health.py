from __future__ import annotations

from fastapi import APIRouter, Request, Response

from nexo import __version__
from nexo.bootstrap.container import get_container

router = APIRouter(tags=["health"])


@router.get("/health/live", summary="Liveness probe")
async def live(request: Request) -> dict[str, str]:
    settings = get_container(request).settings
    return {
        "status": "ok",
        "service": settings.app_name,
        "version": __version__,
    }


@router.get("/health/ready", summary="Readiness probe")
async def ready(request: Request, response: Response) -> dict[str, object]:
    container = get_container(request)
    ok, checks = await container.health.check()
    if not ok:
        response.status_code = 503
    return {
        "status": "ok" if ok else "degraded",
        "service": container.settings.app_name,
        "version": __version__,
        "checks": {
            check.name: {
                "status": "ok" if check.ok else "error",
                "detail": check.detail,
            }
            for check in checks
        },
    }
