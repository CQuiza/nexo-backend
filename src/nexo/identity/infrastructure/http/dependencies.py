from __future__ import annotations

import secrets
from collections.abc import AsyncIterator

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.bootstrap.container import get_container, get_platform_session
from nexo.bootstrap.logging import get_request_id
from nexo.identity.domain import security
from nexo.identity.domain.models import Membership, MembershipStatus, Principal, UserStatus
from nexo.shared.application.context import RequestContext
from nexo.shared.domain.errors import (
    ForbiddenError,
    PlatformAdminRequiredError,
    UnauthenticatedError,
)
from nexo.tenancy.domain.tenant import PlatformActor


def bearer_token(request: Request) -> str:
    authorization = request.headers.get("Authorization", "")
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    token = request.headers.get("X-Access-Token", "")
    if token:
        return token
    raise UnauthenticatedError("Falta el token de acceso.")


async def require_authenticated(
    request: Request,
    session: AsyncSession = Depends(get_platform_session),
) -> Principal:
    container = get_container(request)
    impersonation_token = request.headers.get("X-Impersonation-Token", "")
    if impersonation_token:
        tenant = getattr(request.state, "tenant", None)
        if tenant is None or tenant.impersonation_id is None:
            raise UnauthenticatedError("Impersonación inválida o expirada.")
        from nexo.identity.infrastructure.repositories import UserRepository

        email = tenant.impersonated_by or container.settings.platform_admin_email
        user = await UserRepository(session).get_by_email(email.lower())
        if user is None or user.status != UserStatus.ACTIVE:
            raise UnauthenticatedError("Impersonación inválida o expirada.")
        membership = Membership(
            id=tenant.impersonation_id,
            tenant_id=tenant.id,
            user_id=user.id,
            dependency_id=None,
            status=MembershipStatus.ACTIVE,
            is_org_admin=True,
        )
        principal = Principal(
            user=user,
            tenant_id=tenant.id,
            membership=membership,
            is_platform_admin=False,
            session_id=tenant.impersonation_id,
            amr=["impersonation"],
            roles=["org_admin"],
        )
        request.state.principal = principal
        request.state.context = RequestContext(
            tenant_id=tenant.id,
            user_id=user.id,
            impersonation_id=tenant.impersonation_id,
            actor_label=tenant.impersonated_by,
            request_id=get_request_id(),
        )
        return principal
    payload = security.decode_token(
        container.identity.config, bearer_token(request), expected_kind=security.ACCESS
    )
    if payload.is_platform_admin:
        raise UnauthenticatedError("Usa la consola de plataforma.")
    tenant = getattr(request.state, "tenant", None)
    if tenant is None or payload.tenant_id is None or payload.tenant_id != tenant.id:
        raise UnauthenticatedError("Token de otro tenant.")
    principal = await container.identity.auth(session).get_principal(payload)
    if principal.is_platform_admin:
        raise UnauthenticatedError("Token de plataforma en ruta de tenant.")
    request.state.principal = principal
    request.state.context = RequestContext(
        tenant_id=principal.tenant_id,
        user_id=principal.user.id,
        is_platform_admin=False,
        actor_label=principal.user.email,
        request_id=get_request_id(),
    )
    return principal


async def get_tenant_session(
    request: Request,
    principal: Principal = Depends(require_authenticated),
) -> AsyncIterator[AsyncSession]:
    """Sesión RLS con el tenant y usuario ya autenticados.

    Evita depender del orden de resolución de dependencias: el contexto se
    construye desde el principal verificado, nunca desde datos del cliente.
    """
    container = get_container(request)
    context = RequestContext(
        tenant_id=principal.tenant_id,
        user_id=principal.user.id,
        is_platform_admin=False,
        actor_label=principal.user.email,
        request_id=get_request_id(),
    )
    async with container.database.session(context) as session:
        yield session


async def require_org_admin(
    principal: Principal = Depends(require_authenticated),
) -> Principal:
    if principal.membership is None:
        raise ForbiddenError("No perteneces a este tenant.")
    if principal.membership.is_org_admin or "org_admin" in principal.roles:
        return principal
    raise ForbiddenError("Se requiere rol de administrador de organización.")


async def authenticate_platform_access(
    request: Request,
    session: AsyncSession,
) -> PlatformActor:
    container = get_container(request)
    payload = security.decode_token(
        container.identity.config, bearer_token(request), expected_kind=security.ACCESS
    )
    if not payload.is_platform_admin:
        raise PlatformAdminRequiredError("Credencial de plataforma inválida.")
    principal = await container.identity.auth(session).get_principal(payload)
    if not principal.is_platform_admin:
        raise PlatformAdminRequiredError("Credencial de plataforma inválida.")
    actor = PlatformActor(label=principal.user.email)
    request.state.platform_actor = actor
    request.state.principal = principal
    request.state.context = RequestContext(
        is_platform_admin=True,
        user_id=principal.user.id,
        actor_label=principal.user.email,
        request_id=get_request_id(),
    )
    return actor


async def require_platform_principal(
    request: Request,
    session: AsyncSession = Depends(get_platform_session),
) -> Principal:
    await authenticate_platform_access(request, session)
    principal: Principal = request.state.principal
    return principal


def require_csrf(request: Request) -> None:
    container = get_container(request)
    cookie = request.cookies.get(container.settings.csrf_cookie_name, "")
    header = request.headers.get(container.settings.csrf_header_name, "")
    if not cookie or not header or not secrets.compare_digest(cookie, header):
        raise ForbiddenError("Token CSRF inválido o ausente.")
