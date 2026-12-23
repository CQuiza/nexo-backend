from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.audit.infrastructure.service import AuditService
from nexo.bootstrap.settings import Settings
from nexo.identity.application.auth_service import AuthService
from nexo.identity.domain.security import SecurityConfig
from nexo.identity.infrastructure.email import EmailService
from nexo.identity.infrastructure.repositories import (
    ApiKeyRepository,
    InvitationRepository,
    MembershipRepository,
    PasswordResetRepository,
    SessionRepository,
    ThrottleRepository,
    UserRepository,
)
from nexo.shared.domain.clock import SystemClock
from nexo.shared.infrastructure.rate_limit import RedisRateLimiter


def security_config(settings: Settings) -> SecurityConfig:
    return SecurityConfig(
        secret_key=settings.secret_key.get_secret_value(),
        jwt_issuer=settings.jwt_issuer,
        jwt_audience=settings.jwt_audience,
        access_token_minutes=settings.access_token_expire_minutes,
        mfa_token_minutes=settings.mfa_token_expire_minutes,
        totp_setup_minutes=settings.totp_setup_expire_minutes,
        totp_issuer=settings.totp_issuer,
        totp_encryption_key=(
            settings.totp_encryption_key.get_secret_value()
            if settings.totp_encryption_key
            else None
        ),
        password_min_length=settings.password_min_length,
        refresh_token_days=settings.refresh_token_expire_days,
        invitation_hours=settings.invitation_expire_hours,
        password_reset_minutes=settings.password_reset_expire_minutes,
        login_rate_limit=settings.login_rate_limit,
        login_rate_window_seconds=settings.login_rate_window_seconds,
        mfa_rate_limit=settings.mfa_rate_limit,
        mfa_rate_window_seconds=settings.mfa_rate_window_seconds,
        totp_reset_rate_limit=settings.totp_reset_rate_limit,
        totp_reset_rate_window_seconds=settings.totp_reset_rate_window_seconds,
    )


@dataclass
class IdentityServices:
    settings: Settings
    config: SecurityConfig
    email: EmailService
    rate_limiter: RedisRateLimiter | None = None

    @classmethod
    def build(
        cls, settings: Settings, *, rate_limiter: RedisRateLimiter | None = None
    ) -> IdentityServices:
        return cls(
            settings=settings,
            config=security_config(settings),
            email=EmailService(settings),
            rate_limiter=rate_limiter,
        )

    def auth(self, session: AsyncSession) -> AuthService:
        return AuthService(
            users=UserRepository(session),
            memberships=MembershipRepository(session),
            sessions=SessionRepository(session),
            invitations=InvitationRepository(session),
            password_resets=PasswordResetRepository(session),
            api_keys=ApiKeyRepository(session),
            throttle=self.rate_limiter or ThrottleRepository(session),
            audit=AuditService(session),
            email=self.email,
            clock=SystemClock(),
            config=self.config,
            frontend_url=self.settings.frontend_url,
            public_root_domain=self.settings.public_root_domain,
            return_dev_tokens=self.settings.return_dev_tokens,
        )
