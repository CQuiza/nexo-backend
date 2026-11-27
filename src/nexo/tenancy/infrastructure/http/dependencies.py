from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.bootstrap.container import get_platform_session
from nexo.bootstrap.logging import get_request_id
from nexo.identity.infrastructure.http.dependencies import authenticate_platform_access
from nexo.shared.application.context import RequestContext
from nexo.shared.domain.errors import (
    ImpersonationError,
    NexoError,
    TenantArchivedError,
    TenantNotResolvedError,
    TenantSuspendedError,
)
from nexo.tenancy.domain.tenant import PlatformActor, TenantContext, TenantStatus


def require_tenant(request: Request) -> TenantContext:
    tenant: TenantContext | None = getattr(request.state, "tenant", None)
    if tenant is None:
        error = getattr(request.state, "tenant_error", None)
        if error == "invalid_impersonation":
            raise ImpersonationError("La impersonación es inválida o expiró.")
        if error == "resolution_failed":
            raise NexoError(
                "No se pudo resolver el tenant.",
                code="tenant-resolution-failed",
                status_code=503,
                title="Servicio no disponible",
            )
        raise TenantNotResolvedError("No se pudo resolver el tenant de la solicitud.")
    if tenant.status == TenantStatus.ARCHIVED:
        raise TenantArchivedError("El tenant está archivado.")
    if tenant.status == TenantStatus.SUSPENDED:
        raise TenantSuspendedError("El tenant está suspendido.")

    request.state.context = RequestContext(
        tenant_id=tenant.id,
        impersonation_id=tenant.impersonation_id,
        actor_label=tenant.impersonated_by,
        request_id=get_request_id(),
    )
    return tenant


async def require_platform_admin(
    request: Request,
    session: AsyncSession = Depends(get_platform_session),
) -> PlatformActor:
    return await authenticate_platform_access(request, session)


def get_platform_actor(request: Request) -> PlatformActor:
    actor: PlatformActor = request.state.platform_actor
    return actor


def client_meta(request: Request) -> tuple[str | None, str | None]:
    ip = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    return ip, user_agent
