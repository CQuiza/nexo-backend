from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from uuid import UUID


class UserStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"
    INVITED = "invited"


class MembershipStatus(StrEnum):
    ACTIVE = "active"
    INVITED = "invited"
    SUSPENDED = "suspended"


@dataclass
class User:
    id: UUID
    email: str
    password_hash: str
    full_name: str
    status: UserStatus
    is_platform_admin: bool = False
    email_verified_at: datetime | None = None
    totp_secret_encrypted: str | None = None
    totp_enabled: bool = False
    totp_recovery_hashes: list[str] = field(default_factory=list)
    totp_last_used_step: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass
class Membership:
    id: UUID
    tenant_id: UUID
    user_id: UUID
    dependency_id: UUID | None
    status: MembershipStatus
    is_org_admin: bool
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass
class Session:
    id: UUID
    user_id: UUID
    tenant_id: UUID | None
    membership_id: UUID | None
    family_id: UUID
    ip: str | None
    user_agent: str | None
    amr: list[str]
    expires_at: datetime
    revoked_at: datetime | None = None
    created_at: datetime | None = None
    last_used_at: datetime | None = None


@dataclass
class SessionRefreshToken:
    id: UUID
    session_id: UUID
    tenant_id: UUID | None
    user_id: UUID
    token_hash: str
    expires_at: datetime
    used_at: datetime | None = None
    created_at: datetime | None = None


@dataclass
class Invitation:
    id: UUID
    tenant_id: UUID
    email: str
    is_org_admin: bool
    dependency_id: UUID | None
    token_hash: str
    expires_at: datetime
    accepted_at: datetime | None = None
    invited_by: UUID | None = None
    created_at: datetime | None = None


@dataclass
class PasswordReset:
    id: UUID
    user_id: UUID
    token_hash: str
    expires_at: datetime
    used_at: datetime | None = None
    created_at: datetime | None = None


@dataclass
class ApiKey:
    id: UUID
    tenant_id: UUID
    name: str
    prefix: str
    key_hash: str
    scopes: list[str]
    rate_limit_per_min: int
    daily_quota: int = 10_000
    monthly_quota: int = 200_000
    daily_used: int = 0
    monthly_used: int = 0
    usage_date: date | None = None
    usage_month: str | None = None
    expires_at: datetime | None = None
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None
    created_by: UUID | None = None
    created_at: datetime | None = None


@dataclass
class LoginSuccess:
    access_token: str
    refresh_token: str
    csrf_token: str
    expires_in: int
    user: User
    tenant_id: UUID | None
    membership: Membership | None


@dataclass
class MfaRequired:
    mfa_token: str
    expires_in: int


@dataclass
class TotpSetupRequired:
    setup_token: str
    expires_in: int


@dataclass
class Principal:
    user: User
    tenant_id: UUID | None
    membership: Membership | None
    is_platform_admin: bool
    session_id: UUID | None
    amr: list[str]
    roles: list[str]
