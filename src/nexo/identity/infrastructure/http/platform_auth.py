from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.bootstrap.container import get_container, get_platform_session
from nexo.bootstrap.logging import get_request_id
from nexo.identity.application.auth_service import MfaRequired, TotpSetupRequired, TotpVerification
from nexo.identity.domain.models import Principal
from nexo.identity.infrastructure.http.cookies import (
    clear_auth_cookies,
    read_refresh_cookie,
    set_auth_cookies,
)
from nexo.identity.infrastructure.http.dependencies import (
    require_csrf,
    require_platform_principal,
)
from nexo.identity.infrastructure.http.schemas import (
    LoginRequest,
    LoginResponse,
    MeResponse,
    MessageResponse,
    MfaLoginRequest,
    SessionListResponse,
    SessionResponse,
    TotpSetupRequest,
    TotpSetupResponse,
    TotpVerifyRequest,
    TotpVerifyResponse,
)
from nexo.shared.domain.errors import UnauthenticatedError

router = APIRouter(prefix="/api/v1/platform/auth", tags=["platform-auth"])


@router.post("/login", response_model=LoginResponse, summary="Login de plataforma")
async def platform_login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_platform_session),
) -> LoginResponse:
    container = get_container(request)
    service = container.identity.auth(session)
    ip = request.client.host if request.client else None
    result = await service.login_platform(
        email=str(payload.email),
        password=payload.password,
        ip=ip,
        user_agent=request.headers.get("user-agent"),
        request_id=get_request_id(),
    )
    if isinstance(result, MfaRequired):
        response.status_code = status.HTTP_202_ACCEPTED
        return LoginResponse(
            mfa_required=True, mfa_token=result.mfa_token, expires_in=result.expires_in
        )
    if isinstance(result, TotpSetupRequired):
        response.status_code = status.HTTP_202_ACCEPTED
        return LoginResponse(
            totp_setup_required=True,
            setup_token=result.setup_token,
            expires_in=result.expires_in,
        )
    set_auth_cookies(
        response,
        container.settings,
        refresh_token=result.refresh_token,
        csrf_token=result.csrf_token,
        platform=True,
    )
    return LoginResponse.from_success(result)


@router.post("/login/mfa", response_model=LoginResponse)
async def platform_login_mfa(
    payload: MfaLoginRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_platform_session),
) -> LoginResponse:
    container = get_container(request)
    result = await container.identity.auth(session).complete_mfa(
        mfa_token=payload.mfa_token,
        code=payload.code,
        tenant_id=None,
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        request_id=get_request_id(),
    )
    if isinstance(result, TotpSetupRequired):
        response.status_code = status.HTTP_202_ACCEPTED
        return LoginResponse(
            totp_setup_required=True,
            setup_token=result.setup_token,
            expires_in=result.expires_in,
        )
    set_auth_cookies(
        response,
        container.settings,
        refresh_token=result.refresh_token,
        csrf_token=result.csrf_token,
        platform=True,
    )
    return LoginResponse.from_success(result)


@router.post("/totp/setup", response_model=TotpSetupResponse)
async def platform_totp_setup(
    payload: TotpSetupRequest,
    request: Request,
    session: AsyncSession = Depends(get_platform_session),
) -> TotpSetupResponse:
    container = get_container(request)
    setup = await container.identity.auth(session).begin_totp_setup(setup_token=payload.setup_token)
    return TotpSetupResponse(
        secret=setup.secret,
        otpauth_uri=setup.otpauth_uri,
        qr_data_uri=setup.qr_data_uri,
    )


@router.post("/totp/verify", response_model=TotpVerifyResponse)
async def platform_totp_verify(
    payload: TotpVerifyRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_platform_session),
) -> TotpVerifyResponse:
    container = get_container(request)
    result: TotpVerification = await container.identity.auth(session).verify_totp_setup(
        setup_token=payload.setup_token,
        code=payload.code,
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        request_id=get_request_id(),
    )
    set_auth_cookies(
        response,
        container.settings,
        refresh_token=result.login.refresh_token,
        csrf_token=result.login.csrf_token,
        platform=True,
    )
    return TotpVerifyResponse(
        login=LoginResponse.from_success(result.login),
        recovery_codes=result.recovery_codes,
    )


@router.post(
    "/refresh",
    response_model=LoginResponse,
    dependencies=[Depends(require_csrf)],
)
async def platform_refresh(
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_platform_session),
) -> LoginResponse:
    container = get_container(request)
    refresh_token = read_refresh_cookie(request, container.settings, platform=True)
    if not refresh_token:
        raise UnauthenticatedError("No hay refresh token.")
    result = await container.identity.auth(session).refresh(
        refresh_token=refresh_token,
        tenant_id=None,
        platform=True,
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        request_id=get_request_id(),
    )
    set_auth_cookies(
        response,
        container.settings,
        refresh_token=result.refresh_token,
        csrf_token=result.csrf_token,
        platform=True,
    )
    return LoginResponse.from_success(result)


@router.post(
    "/logout",
    response_model=MessageResponse,
    dependencies=[Depends(require_csrf)],
)
async def platform_logout(
    request: Request,
    response: Response,
    principal: Principal = Depends(require_platform_principal),
    session: AsyncSession = Depends(get_platform_session),
) -> MessageResponse:
    if principal.session_id is None:
        raise UnauthenticatedError("Sesión inválida.")
    container = get_container(request)
    await container.identity.auth(session).logout(
        session_id=principal.session_id,
        tenant_id=None,
        actor_id=principal.user.id,
        actor_label=principal.user.email,
        request_id=get_request_id(),
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    clear_auth_cookies(response, container.settings, platform=True)
    return MessageResponse(message="Sesión de plataforma cerrada.")


@router.get("/me", response_model=MeResponse)
async def platform_me(
    principal: Principal = Depends(require_platform_principal),
) -> MeResponse:
    return MeResponse.from_principal(principal, ["*"])


@router.get("/sessions", response_model=SessionListResponse)
async def platform_sessions(
    request: Request,
    principal: Principal = Depends(require_platform_principal),
    session: AsyncSession = Depends(get_platform_session),
) -> SessionListResponse:
    container = get_container(request)
    items = await container.identity.auth(session).list_sessions(principal.user.id)
    return SessionListResponse(
        items=[SessionResponse.from_session(item) for item in items],
        current_session_id=principal.session_id,
    )


@router.delete(
    "/sessions/{session_id}",
    response_model=MessageResponse,
    dependencies=[Depends(require_csrf)],
)
async def platform_revoke_session(
    session_id: UUID,
    request: Request,
    principal: Principal = Depends(require_platform_principal),
    session: AsyncSession = Depends(get_platform_session),
) -> MessageResponse:
    container = get_container(request)
    await container.identity.auth(session).revoke_session(
        session_id=session_id, user_id=principal.user.id
    )
    return MessageResponse(message="Sesión revocada.")
