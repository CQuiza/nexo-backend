from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.bootstrap.container import get_container, get_platform_session
from nexo.bootstrap.logging import get_request_id
from nexo.identity.application.auth_service import (
    InvitationCreated,
    MfaRequired,
    PasswordResetRequested,
    TotpSetupRequired,
    TotpVerification,
)
from nexo.identity.domain.models import Principal
from nexo.identity.infrastructure.http.cookies import (
    clear_auth_cookies,
    read_refresh_cookie,
    set_auth_cookies,
)
from nexo.identity.infrastructure.http.dependencies import (
    get_tenant_session,
    require_authenticated,
    require_csrf,
    require_org_admin,
)
from nexo.identity.infrastructure.http.schemas import (
    ApiKeyCreateRequest,
    ApiKeyListResponse,
    ApiKeyResponse,
    InvitationAcceptRequest,
    InvitationAcceptResponse,
    InvitationCreateRequest,
    InvitationResponse,
    LoginRequest,
    LoginResponse,
    MeResponse,
    MessageResponse,
    MfaLoginRequest,
    PasswordForgotRequest,
    PasswordForgotResponse,
    PasswordResetRequest,
    SessionListResponse,
    SessionResponse,
    TotpResetRequest,
    TotpSetupRequest,
    TotpSetupResponse,
    TotpVerifyRequest,
    TotpVerifyResponse,
)
from nexo.shared.domain.errors import UnauthenticatedError
from nexo.tenancy.domain.tenant import TenantContext
from nexo.tenancy.infrastructure.http.dependencies import client_meta, require_tenant
from nexo.tenancy.infrastructure.repositories import TenantDomainRepository

router = APIRouter(
    prefix="/api/v1/auth",
    tags=["auth"],
    dependencies=[Depends(require_tenant)],
)


@router.post("/login", response_model=LoginResponse, summary="Login de tenant")
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> LoginResponse:
    container = get_container(request)
    service = container.identity.auth(session)
    ip, user_agent = client_meta(request)
    result = await service.login_tenant(
        email=str(payload.email),
        password=payload.password,
        tenant_id=tenant.id,
        tenant_name=tenant.name,
        ip=ip,
        user_agent=user_agent,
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
        platform=False,
    )
    return LoginResponse.from_success(result)


@router.post("/login/mfa", response_model=LoginResponse, summary="Completar segundo factor")
async def login_mfa(
    payload: MfaLoginRequest,
    request: Request,
    response: Response,
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> LoginResponse:
    container = get_container(request)
    service = container.identity.auth(session)
    ip, user_agent = client_meta(request)
    result = await service.complete_mfa(
        mfa_token=payload.mfa_token,
        code=payload.code,
        tenant_id=tenant.id,
        ip=ip,
        user_agent=user_agent,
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
        platform=False,
    )
    return LoginResponse.from_success(result)


@router.post(
    "/totp/reset",
    response_model=MessageResponse,
    dependencies=[Depends(require_csrf)],
)
async def reset_totp(
    payload: TotpResetRequest,
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    principal: Principal = Depends(require_authenticated),
    session: AsyncSession = Depends(get_platform_session),
) -> MessageResponse:
    container = get_container(request)
    ip, user_agent = client_meta(request)
    target_user_id = payload.user_id or principal.user.id
    await container.identity.auth(session).reset_tenant_totp(
        actor=principal,
        tenant_id=tenant.id,
        target_user_id=target_user_id,
        password=payload.password,
        reason=payload.reason,
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return MessageResponse(
        message="TOTP restablecido. El usuario deberá configurarlo en su próximo acceso."
    )


@router.post("/totp/setup", response_model=TotpSetupResponse)
async def totp_setup(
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
async def totp_verify(
    payload: TotpVerifyRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_platform_session),
) -> TotpVerifyResponse:
    container = get_container(request)
    ip, user_agent = client_meta(request)
    result: TotpVerification = await container.identity.auth(session).verify_totp_setup(
        setup_token=payload.setup_token,
        code=payload.code,
        ip=ip,
        user_agent=user_agent,
        request_id=get_request_id(),
    )
    set_auth_cookies(
        response,
        container.settings,
        refresh_token=result.login.refresh_token,
        csrf_token=result.login.csrf_token,
        platform=False,
    )
    return TotpVerifyResponse(
        login=LoginResponse.from_success(result.login),
        recovery_codes=result.recovery_codes,
    )


@router.post(
    "/refresh",
    response_model=LoginResponse,
    dependencies=[Depends(require_csrf)],
    summary="Rotar refresh token",
)
async def refresh(
    request: Request,
    response: Response,
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> LoginResponse:
    container = get_container(request)
    refresh_token = read_refresh_cookie(request, container.settings, platform=False)
    if not refresh_token:
        raise UnauthenticatedError("No hay refresh token.")
    ip, user_agent = client_meta(request)
    result = await container.identity.auth(session).refresh(
        refresh_token=refresh_token,
        tenant_id=tenant.id,
        platform=False,
        ip=ip,
        user_agent=user_agent,
        request_id=get_request_id(),
    )
    set_auth_cookies(
        response,
        container.settings,
        refresh_token=result.refresh_token,
        csrf_token=result.csrf_token,
        platform=False,
    )
    return LoginResponse.from_success(result)


@router.post(
    "/logout",
    response_model=MessageResponse,
    dependencies=[Depends(require_csrf)],
    summary="Cerrar sesión",
)
async def logout(
    request: Request,
    response: Response,
    principal: Principal = Depends(require_authenticated),
    session: AsyncSession = Depends(get_platform_session),
) -> MessageResponse:
    if principal.session_id is None:
        raise UnauthenticatedError("Sesión inválida.")
    container = get_container(request)
    ip, user_agent = client_meta(request)
    await container.identity.auth(session).logout(
        session_id=principal.session_id,
        tenant_id=principal.tenant_id,
        actor_id=principal.user.id,
        actor_label=principal.user.email,
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    clear_auth_cookies(response, container.settings, platform=False)
    return MessageResponse(message="Sesión cerrada.")


@router.get("/me", response_model=MeResponse, summary="Usuario actual")
async def me(
    request: Request,
    principal: Principal = Depends(require_authenticated),
    session: AsyncSession = Depends(get_tenant_session),
) -> MeResponse:
    permissions = await get_container(request).authorization(session).permissions_for(principal)
    return MeResponse.from_principal(principal, permissions)


@router.get("/sessions", response_model=SessionListResponse, summary="Sesiones activas")
async def sessions(
    request: Request,
    principal: Principal = Depends(require_authenticated),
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
async def revoke_session(
    session_id: UUID,
    request: Request,
    principal: Principal = Depends(require_authenticated),
    session: AsyncSession = Depends(get_platform_session),
) -> MessageResponse:
    container = get_container(request)
    await container.identity.auth(session).revoke_session(
        session_id=session_id, user_id=principal.user.id
    )
    return MessageResponse(message="Sesión revocada.")


@router.post("/password/forgot", response_model=PasswordForgotResponse)
async def forgot_password(
    payload: PasswordForgotRequest,
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> PasswordForgotResponse:
    container = get_container(request)
    ip, user_agent = client_meta(request)
    domain = await TenantDomainRepository(session).get_primary(tenant.id)
    result: PasswordResetRequested = await container.identity.auth(session).request_password_reset(
        email=str(payload.email),
        tenant_slug=tenant.slug,
        tenant_domain=domain.domain if domain else None,
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return PasswordForgotResponse(
        message="Si el correo existe, recibirás un enlace de recuperación.",
        dev_token=result.dev_token,
    )


@router.post("/password/reset", response_model=MessageResponse)
async def reset_password(
    payload: PasswordResetRequest,
    request: Request,
    session: AsyncSession = Depends(get_platform_session),
) -> MessageResponse:
    container = get_container(request)
    await container.identity.auth(session).reset_password(
        token=payload.token,
        password=payload.password,
        request_id=get_request_id(),
    )
    return MessageResponse(message="Contraseña actualizada. Inicia sesión nuevamente.")


@router.post("/invitations/accept", response_model=InvitationAcceptResponse)
async def accept_invitation(
    payload: InvitationAcceptRequest,
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> InvitationAcceptResponse:
    container = get_container(request)
    user, _membership = await container.identity.auth(session).accept_invitation(
        token=payload.token,
        full_name=payload.full_name,
        password=payload.password,
        tenant_id=tenant.id,
        request_id=get_request_id(),
    )
    return InvitationAcceptResponse(
        message="Invitación aceptada. Inicia sesión.",
        email=user.email,
    )


@router.post(
    "/invitations",
    response_model=InvitationResponse,
    dependencies=[Depends(require_csrf)],
)
async def invite(
    payload: InvitationCreateRequest,
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    principal: Principal = Depends(require_org_admin),
    session: AsyncSession = Depends(get_platform_session),
) -> InvitationResponse:
    if principal.membership is None:
        raise UnauthenticatedError("Membresía inválida.")
    container = get_container(request)
    ip, user_agent = client_meta(request)
    domain = await TenantDomainRepository(session).get_primary(tenant.id)
    result: InvitationCreated = await container.identity.auth(session).invite(
        tenant_id=tenant.id,
        tenant_name=tenant.name,
        tenant_slug=tenant.slug,
        tenant_domain=domain.domain if domain else None,
        email=str(payload.email),
        is_org_admin=payload.is_org_admin,
        invited_by=principal.user.id,
        dependency_id=payload.dependency_id,
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return InvitationResponse.from_invitation(result.invitation, dev_token=result.dev_token)


@router.get("/invitations", response_model=list[InvitationResponse])
async def list_invitations(
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    principal: Principal = Depends(require_org_admin),
    session: AsyncSession = Depends(get_platform_session),
) -> list[InvitationResponse]:
    container = get_container(request)
    items = await container.identity.auth(session).list_invitations(tenant.id)
    return [InvitationResponse.from_invitation(item) for item in items]


@router.post(
    "/api-keys",
    response_model=ApiKeyResponse,
    dependencies=[Depends(require_csrf)],
)
async def create_api_key(
    payload: ApiKeyCreateRequest,
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    principal: Principal = Depends(require_org_admin),
    session: AsyncSession = Depends(get_platform_session),
) -> ApiKeyResponse:
    container = get_container(request)
    created = await container.identity.auth(session).create_api_key(
        tenant_id=tenant.id,
        name=payload.name,
        scopes=payload.scopes,
        rate_limit_per_min=payload.rate_limit_per_min,
        daily_quota=payload.daily_quota,
        monthly_quota=payload.monthly_quota,
        expires_at=payload.expires_at,
        created_by=principal.user.id,
        request_id=get_request_id(),
    )
    return ApiKeyResponse.from_key(created.api_key, token=created.token)


@router.get("/api-keys", response_model=ApiKeyListResponse)
async def list_api_keys(
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    principal: Principal = Depends(require_org_admin),
    session: AsyncSession = Depends(get_platform_session),
) -> ApiKeyListResponse:
    container = get_container(request)
    keys = await container.identity.auth(session).list_api_keys(tenant.id)
    return ApiKeyListResponse(items=[ApiKeyResponse.from_key(key) for key in keys])


@router.delete(
    "/api-keys/{api_key_id}",
    response_model=MessageResponse,
    dependencies=[Depends(require_csrf)],
)
async def revoke_api_key(
    api_key_id: UUID,
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    principal: Principal = Depends(require_org_admin),
    session: AsyncSession = Depends(get_platform_session),
) -> MessageResponse:
    container = get_container(request)
    await container.identity.auth(session).revoke_api_key(
        tenant_id=tenant.id, api_key_id=api_key_id
    )
    return MessageResponse(message="API key revocada.")
