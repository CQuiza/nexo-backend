from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field

from nexo.identity.domain.models import (
    ApiKey,
    Invitation,
    LoginSuccess,
    Membership,
    Principal,
    Session,
    User,
)


class UserResponse(BaseModel):
    id: UUID
    email: str
    full_name: str
    status: str
    is_platform_admin: bool
    totp_enabled: bool

    @classmethod
    def from_user(cls, user: User) -> UserResponse:
        return cls(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            status=user.status.value,
            is_platform_admin=user.is_platform_admin,
            totp_enabled=user.totp_enabled,
        )


class MembershipResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    status: str
    is_org_admin: bool

    @classmethod
    def from_membership(cls, membership: Membership) -> MembershipResponse:
        return cls(
            id=membership.id,
            tenant_id=membership.tenant_id,
            status=membership.status.value,
            is_org_admin=membership.is_org_admin,
        )


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class MfaLoginRequest(BaseModel):
    mfa_token: str
    code: str = Field(min_length=4, max_length=32)


class TotpSetupRequest(BaseModel):
    setup_token: str


class TotpVerifyRequest(BaseModel):
    setup_token: str
    code: str = Field(min_length=4, max_length=32)


class LoginResponse(BaseModel):
    access_token: str | None = None
    token_type: str = "bearer"
    expires_in: int | None = None
    csrf_token: str | None = None
    mfa_required: bool = False
    mfa_token: str | None = None
    totp_setup_required: bool = False
    setup_token: str | None = None
    user: UserResponse | None = None
    tenant_id: UUID | None = None
    membership: MembershipResponse | None = None

    @classmethod
    def from_success(cls, success: LoginSuccess) -> LoginResponse:
        return cls(
            access_token=success.access_token,
            expires_in=success.expires_in,
            csrf_token=success.csrf_token,
            user=UserResponse.from_user(success.user),
            tenant_id=success.tenant_id,
            membership=(
                MembershipResponse.from_membership(success.membership)
                if success.membership
                else None
            ),
        )


class MeResponse(BaseModel):
    user: UserResponse
    tenant_id: UUID | None
    membership: MembershipResponse | None
    is_platform_admin: bool
    roles: list[str]
    permissions: list[str]
    amr: list[str]
    session_id: UUID | None

    @classmethod
    def from_principal(
        cls, principal: Principal, permissions: list[str] | None = None
    ) -> MeResponse:
        return cls(
            user=UserResponse.from_user(principal.user),
            tenant_id=principal.tenant_id,
            membership=(
                MembershipResponse.from_membership(principal.membership)
                if principal.membership
                else None
            ),
            is_platform_admin=principal.is_platform_admin,
            roles=principal.roles,
            permissions=permissions or [],
            amr=principal.amr,
            session_id=principal.session_id,
        )


class SessionResponse(BaseModel):
    id: UUID
    ip: str | None
    user_agent: str | None
    created_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None

    @classmethod
    def from_session(cls, session: Session) -> SessionResponse:
        return cls(
            id=session.id,
            ip=session.ip,
            user_agent=session.user_agent,
            created_at=session.created_at,
            last_used_at=session.last_used_at,
            revoked_at=session.revoked_at,
        )


class InvitationCreateRequest(BaseModel):
    email: EmailStr
    is_org_admin: bool = False
    dependency_id: UUID | None = None


class InvitationResponse(BaseModel):
    id: UUID
    email: str
    is_org_admin: bool
    expires_at: datetime
    accepted_at: datetime | None
    dev_token: str | None = None

    @classmethod
    def from_invitation(
        cls, invitation: Invitation, *, dev_token: str | None = None
    ) -> InvitationResponse:
        return cls(
            id=invitation.id,
            email=invitation.email,
            is_org_admin=invitation.is_org_admin,
            expires_at=invitation.expires_at,
            accepted_at=invitation.accepted_at,
            dev_token=dev_token,
        )


class InvitationAcceptRequest(BaseModel):
    token: str
    full_name: str = Field(min_length=2, max_length=200)
    password: str = Field(min_length=10, max_length=256)


class PasswordForgotRequest(BaseModel):
    email: EmailStr


class PasswordForgotResponse(BaseModel):
    message: str
    dev_token: str | None = None


class PasswordResetRequest(BaseModel):
    token: str
    password: str = Field(min_length=10, max_length=256)


class TotpResetRequest(BaseModel):
    password: str = Field(min_length=1, max_length=256)
    reason: str = Field(min_length=10, max_length=500)
    user_id: UUID | None = None


class TotpSetupResponse(BaseModel):
    secret: str
    otpauth_uri: str
    qr_data_uri: str


class TotpVerifyResponse(BaseModel):
    login: LoginResponse
    recovery_codes: list[str]


class ApiKeyCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    scopes: list[str] = Field(default_factory=lambda: ["records:read"])
    rate_limit_per_min: int = Field(default=60, ge=1, le=3000)
    daily_quota: int = Field(default=10_000, ge=1, le=10_000_000)
    monthly_quota: int = Field(default=200_000, ge=1, le=100_000_000)
    expires_at: datetime | None = None


class MessageResponse(BaseModel):
    message: str


class InvitationAcceptResponse(BaseModel):
    message: str
    email: str


class SessionListResponse(BaseModel):
    items: list[SessionResponse]
    current_session_id: UUID | None


class ApiKeyResponse(BaseModel):
    id: UUID
    name: str
    prefix: str
    scopes: list[str]
    rate_limit_per_min: int
    daily_quota: int
    monthly_quota: int
    daily_used: int
    monthly_used: int
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    token: str | None = None

    @classmethod
    def from_key(cls, api_key: ApiKey, *, token: str | None = None) -> ApiKeyResponse:
        return cls(
            id=api_key.id,
            name=api_key.name,
            prefix=api_key.prefix,
            scopes=api_key.scopes,
            rate_limit_per_min=api_key.rate_limit_per_min,
            daily_quota=api_key.daily_quota,
            monthly_quota=api_key.monthly_quota,
            daily_used=api_key.daily_used,
            monthly_used=api_key.monthly_used,
            expires_at=api_key.expires_at,
            last_used_at=api_key.last_used_at,
            revoked_at=api_key.revoked_at,
            token=token,
        )


class ApiKeyListResponse(BaseModel):
    items: list[ApiKeyResponse]
