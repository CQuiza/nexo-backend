from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from nexo.bootstrap.logging import get_logger
from nexo.identity.application.links import tenant_link
from nexo.identity.application.ports import (
    ApiKeyRepositoryPort,
    AuditPort,
    EmailPort,
    InvitationRepositoryPort,
    MembershipRepositoryPort,
    PasswordResetRepositoryPort,
    SessionRepositoryPort,
    ThrottlePort,
    UserRepositoryPort,
)
from nexo.identity.domain import security
from nexo.identity.domain.models import (
    ApiKey,
    Invitation,
    LoginSuccess,
    Membership,
    MembershipStatus,
    MfaRequired,
    PasswordReset,
    Principal,
    Session,
    TotpSetupRequired,
    User,
    UserStatus,
)
from nexo.shared.domain.clock import Clock
from nexo.shared.domain.errors import (
    ConflictError,
    ForbiddenError,
    InvalidCredentialsError,
    NotFoundError,
    RateLimitError,
    ValidationError,
)
from nexo.shared.domain.ids import uuid7

logger = get_logger(__name__)


@dataclass(frozen=True)
class TotpSetup:
    secret: str
    otpauth_uri: str
    qr_data_uri: str


@dataclass(frozen=True)
class TotpVerification:
    login: LoginSuccess
    recovery_codes: list[str]


@dataclass(frozen=True)
class InvitationCreated:
    invitation: Invitation
    dev_token: str | None


@dataclass(frozen=True)
class PasswordResetRequested:
    dev_token: str | None


@dataclass(frozen=True)
class ApiKeyCreated:
    api_key: ApiKey
    token: str


class AuthService:
    def __init__(
        self,
        *,
        users: UserRepositoryPort,
        memberships: MembershipRepositoryPort,
        sessions: SessionRepositoryPort,
        invitations: InvitationRepositoryPort,
        password_resets: PasswordResetRepositoryPort,
        api_keys: ApiKeyRepositoryPort,
        throttle: ThrottlePort,
        audit: AuditPort,
        email: EmailPort,
        clock: Clock,
        config: security.SecurityConfig,
        frontend_url: str,
        return_dev_tokens: bool,
        public_root_domain: str = "",
    ) -> None:
        self.users = users
        self.memberships = memberships
        self.sessions = sessions
        self.invitations = invitations
        self.password_resets = password_resets
        self.api_keys = api_keys
        self.throttle = throttle
        self.audit = audit
        self.email = email
        self.clock = clock
        self.config = config
        self.frontend_url = frontend_url.rstrip("/")
        self.public_root_domain = public_root_domain
        self.return_dev_tokens = return_dev_tokens

    async def login_tenant(
        self,
        *,
        email: str,
        password: str,
        tenant_id: UUID,
        tenant_name: str,
        ip: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> LoginSuccess | MfaRequired | TotpSetupRequired:
        return await self._login(
            email=email,
            password=password,
            tenant_id=tenant_id,
            tenant_name=tenant_name,
            ip=ip,
            user_agent=user_agent,
            request_id=request_id,
            platform=False,
        )

    async def login_platform(
        self,
        *,
        email: str,
        password: str,
        ip: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> LoginSuccess | MfaRequired | TotpSetupRequired:
        return await self._login(
            email=email,
            password=password,
            tenant_id=None,
            tenant_name="NEXO",
            ip=ip,
            user_agent=user_agent,
            request_id=request_id,
            platform=True,
        )

    async def _login(
        self,
        *,
        email: str,
        password: str,
        tenant_id: UUID | None,
        tenant_name: str,
        ip: str | None,
        user_agent: str | None,
        request_id: str | None,
        platform: bool,
    ) -> LoginSuccess | MfaRequired | TotpSetupRequired:
        normalized = email.strip().lower()
        throttle_key = f"login:{tenant_id or 'platform'}:{normalized}"
        if not await self.throttle.allow(
            throttle_key,
            self.config.login_rate_limit,
            self.config.login_rate_window_seconds,
        ):
            raise RateLimitError("Demasiados intentos. Intenta más tarde.")
        user = await self.users.get_by_email(normalized)
        if user is None or user.status != UserStatus.ACTIVE:
            await self._audit_failure(tenant_id, normalized, request_id, ip, user_agent)
            raise InvalidCredentialsError("Credenciales inválidas.")
        if not security.verify_password(user.password_hash, password):
            await self._audit_failure(tenant_id, normalized, request_id, ip, user_agent)
            raise InvalidCredentialsError("Credenciales inválidas.")
        if platform:
            if not user.is_platform_admin:
                await self._audit_failure(tenant_id, normalized, request_id, ip, user_agent)
                raise InvalidCredentialsError("Credenciales inválidas.")
            membership = None
        else:
            if tenant_id is None:
                raise InvalidCredentialsError("Tenant no resuelto.")
            membership = await self.memberships.get_for_user(tenant_id, user.id)
            if membership is None or membership.status != MembershipStatus.ACTIVE:
                await self._audit_failure(tenant_id, normalized, request_id, ip, user_agent)
                raise InvalidCredentialsError("Credenciales inválidas.")
        if user.totp_enabled:
            token = security.issue_mfa_token(
                self.config,
                user_id=user.id,
                email=user.email,
                tenant_id=tenant_id,
                membership_id=membership.id if membership else None,
                is_org_admin=membership.is_org_admin if membership else False,
                is_platform_admin=platform,
            )
            return MfaRequired(
                mfa_token=token,
                expires_in=self.config.mfa_token_minutes * 60,
            )
        is_org_admin = membership is not None and (
            membership.is_org_admin or await self.memberships.has_role(membership.id, "org_admin")
        )
        if platform or is_org_admin:
            token = security.issue_totp_setup_token(
                self.config,
                user_id=user.id,
                email=user.email,
                tenant_id=tenant_id,
                membership_id=membership.id if membership else None,
                is_org_admin=membership.is_org_admin if membership else False,
                is_platform_admin=platform,
            )
            return TotpSetupRequired(
                setup_token=token,
                expires_in=self.config.totp_setup_minutes * 60,
            )
        return await self._create_session(
            user=user,
            tenant_id=tenant_id,
            membership=membership,
            amr=["pwd"],
            platform_scope=platform,
            ip=ip,
            user_agent=user_agent,
            request_id=request_id,
        )

    async def _create_session(
        self,
        *,
        user: User,
        tenant_id: UUID | None,
        membership: Membership | None,
        amr: list[str],
        platform_scope: bool,
        ip: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> LoginSuccess:
        now = self.clock.now()
        expires_at = now + timedelta(days=self.config.refresh_token_days)
        session = await self.sessions.create(
            user_id=user.id,
            tenant_id=tenant_id,
            membership_id=membership.id if membership else None,
            ip=ip,
            user_agent=user_agent,
            amr=amr,
            expires_at=expires_at,
        )
        refresh_raw = security.new_refresh_token()
        await self.sessions.add_refresh_token(
            session_id=session.id,
            tenant_id=tenant_id,
            user_id=user.id,
            token_hash=security.hash_token(refresh_raw),
            expires_at=expires_at,
        )
        access = security.issue_access_token(
            self.config,
            user_id=user.id,
            email=user.email,
            tenant_id=tenant_id,
            membership_id=membership.id if membership else None,
            is_org_admin=membership.is_org_admin if membership else False,
            is_platform_admin=platform_scope,
            session_id=session.id,
            amr=amr,
        )
        await self.audit.record(
            tenant_id=tenant_id,
            actor_type="platform_admin" if platform_scope else "user",
            actor_id=user.id,
            actor_label=user.email,
            action="auth.login",
            entity_type="session",
            entity_id=str(session.id),
            after={"amr": amr, "session_id": str(session.id)},
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return LoginSuccess(
            access_token=access,
            refresh_token=refresh_raw,
            csrf_token=security.new_csrf_token(),
            expires_in=self.config.access_token_minutes * 60,
            user=user,
            tenant_id=tenant_id,
            membership=membership,
        )

    async def complete_mfa(
        self,
        *,
        mfa_token: str,
        code: str,
        tenant_id: UUID | None,
        ip: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> LoginSuccess | TotpSetupRequired:
        payload = security.decode_token(self.config, mfa_token, expected_kind=security.MFA)
        if payload.tenant_id != tenant_id:
            raise InvalidCredentialsError("Token de segundo factor inválido.")
        user = await self.users.get(payload.user_id)
        if user is None or user.status != UserStatus.ACTIVE:
            raise InvalidCredentialsError("Credenciales inválidas.")
        if not user.totp_enabled or not user.totp_secret_encrypted:
            raise InvalidCredentialsError("Segundo factor no configurado.")
        throttle_key = f"mfa:{payload.tenant_id or 'platform'}:{user.id}"
        if not await self.throttle.allow(
            throttle_key,
            self.config.mfa_rate_limit,
            self.config.mfa_rate_window_seconds,
        ):
            raise RateLimitError("Demasiados intentos de segundo factor. Intenta más tarde.")
        secret = security.decrypt_secret(self.config, user.totp_secret_encrypted)
        amr = ["pwd", "totp"]
        step = security.verify_totp(
            secret,
            code,
            last_used_step=user.totp_last_used_step,
        )
        if step is None:
            remaining = security.consume_recovery_code(code, user.totp_recovery_hashes)
            if remaining is None:
                await self._audit_failure(payload.tenant_id, user.email, request_id, ip, user_agent)
                raise InvalidCredentialsError("Código de segundo factor inválido.")
            await self.sessions.revoke_all_for_user(user.id, self.clock.now())
            user.totp_enabled = False
            user.totp_secret_encrypted = None
            user.totp_recovery_hashes = []
            user.totp_last_used_step = None
            await self.users.update(user)
            await self.throttle.clear(throttle_key)
            await self._audit(
                actor_type="user",
                actor_id=user.id,
                actor_label=user.email,
                tenant_id=payload.tenant_id,
                action="auth.recovery_used",
                entity_type="user",
                entity_id=str(user.id),
                after={"reenroll_required": True},
                request_id=request_id,
                ip=ip,
                user_agent=user_agent,
            )
            await self._notify_security(
                user,
                "Se usó un código de recuperación",
                "Se cerraron tus sesiones y debes configurar un nuevo autenticador. "
                "Si no fuiste tú, contacta a soporte de inmediato.",
            )
            return TotpSetupRequired(
                setup_token=security.issue_totp_setup_token(
                    self.config,
                    user_id=user.id,
                    email=user.email,
                    tenant_id=payload.tenant_id,
                    membership_id=payload.membership_id,
                    is_org_admin=payload.is_org_admin,
                    is_platform_admin=payload.is_platform_admin,
                ),
                expires_in=self.config.totp_setup_minutes * 60,
            )
        user.totp_last_used_step = step
        await self.users.update(user)
        await self.throttle.clear(throttle_key)
        membership = (
            await self.memberships.get(payload.membership_id) if payload.membership_id else None
        )
        if payload.tenant_id is not None and (
            membership is None or membership.status != MembershipStatus.ACTIVE
        ):
            raise InvalidCredentialsError("Membresía inactiva.")
        return await self._create_session(
            user=user,
            tenant_id=payload.tenant_id,
            membership=membership,
            amr=amr,
            platform_scope=payload.is_platform_admin,
            ip=ip,
            user_agent=user_agent,
            request_id=request_id,
        )

    async def _deny_totp_reset(
        self,
        *,
        tenant_id: UUID | None,
        actor: Principal | None,
        target_user_id: UUID | None,
        code: str,
        reason: str,
        action: str = "auth.totp_reset_denied",
        request_id: str | None,
        ip: str | None,
        user_agent: str | None,
    ) -> None:
        await self.audit.record(
            tenant_id=tenant_id,
            actor_type="user" if actor is not None else "system",
            actor_id=actor.user.id if actor is not None else None,
            actor_label=actor.user.email if actor is not None else "cli",
            action=action,
            entity_type="user",
            entity_id=str(target_user_id) if target_user_id else None,
            after={"code": code, "reason": reason},
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        # El intento fallido debe persistir aunque la operación lance una excepción.
        await self.sessions.commit()

    async def reset_tenant_totp(
        self,
        *,
        actor: Principal,
        tenant_id: UUID,
        target_user_id: UUID,
        password: str,
        reason: str,
        request_id: str | None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> User:
        if actor.membership is None or not (
            actor.membership.is_org_admin or "org_admin" in actor.roles
        ):
            await self._deny_totp_reset(
                tenant_id=tenant_id,
                actor=actor,
                target_user_id=target_user_id,
                code="forbidden",
                reason=reason,
                request_id=request_id,
                ip=ip,
                user_agent=user_agent,
            )
            raise ForbiddenError("Solo un administrador de organización puede restablecer TOTP.")
        if not ({"totp", "recovery"} & set(actor.amr)):
            await self._deny_totp_reset(
                tenant_id=tenant_id,
                actor=actor,
                target_user_id=target_user_id,
                code="mfa_required",
                reason=reason,
                request_id=request_id,
                ip=ip,
                user_agent=user_agent,
            )
            raise ForbiddenError("Se requiere un segundo factor activo para esta acción.")
        throttle_key = f"totp-reset:{tenant_id}:{actor.user.id}"
        if not await self.throttle.allow(
            throttle_key,
            self.config.totp_reset_rate_limit,
            self.config.totp_reset_rate_window_seconds,
        ):
            await self._deny_totp_reset(
                tenant_id=tenant_id,
                actor=actor,
                target_user_id=target_user_id,
                code="rate_limited",
                reason=reason,
                request_id=request_id,
                ip=ip,
                user_agent=user_agent,
            )
            raise RateLimitError("Demasiados intentos de reset de TOTP. Intenta más tarde.")
        if not security.verify_password(actor.user.password_hash, password):
            await self._deny_totp_reset(
                tenant_id=tenant_id,
                actor=actor,
                target_user_id=target_user_id,
                code="invalid_password",
                reason=reason,
                request_id=request_id,
                ip=ip,
                user_agent=user_agent,
            )
            raise InvalidCredentialsError("Contraseña incorrecta.")
        target = await self.users.get(target_user_id)
        if target is None:
            await self._deny_totp_reset(
                tenant_id=tenant_id,
                actor=actor,
                target_user_id=target_user_id,
                code="target_not_found",
                reason=reason,
                request_id=request_id,
                ip=ip,
                user_agent=user_agent,
            )
            raise NotFoundError("Usuario no encontrado.")
        target_membership = await self.memberships.get_for_user(tenant_id, target.id)
        if target_membership is None or target_membership.status != MembershipStatus.ACTIVE:
            await self._deny_totp_reset(
                tenant_id=tenant_id,
                actor=actor,
                target_user_id=target.id,
                code="target_not_found",
                reason=reason,
                request_id=request_id,
                ip=ip,
                user_agent=user_agent,
            )
            raise NotFoundError("Usuario no encontrado.")
        target.totp_enabled = False
        target.totp_secret_encrypted = None
        target.totp_recovery_hashes = []
        target.totp_last_used_step = None
        await self.users.update(target)
        await self.sessions.revoke_all_for_user(target.id, self.clock.now())
        await self.throttle.clear(f"login:{tenant_id}:{target.email}")
        await self.throttle.clear(f"mfa:{tenant_id}:{target.id}")
        await self.throttle.clear(throttle_key)
        await self._audit(
            actor_type="user",
            actor_id=actor.user.id,
            actor_label=actor.user.email,
            tenant_id=tenant_id,
            action="auth.totp_reset",
            entity_type="user",
            entity_id=str(target.id),
            after={
                "target": target.email,
                "reason": reason,
                "is_self": target.id == actor.user.id,
                "sessions_revoked": True,
            },
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        await self._notify_security(
            target,
            "Segundo factor restablecido",
            "Un administrador restableció tu TOTP. Configúralo de nuevo al iniciar sesión. "
            "Si no lo esperabas, contacta a soporte.",
        )
        return target

    async def reset_tenant_totp_cli(
        self,
        *,
        tenant_id: UUID,
        email: str,
        reason: str,
        request_id: str | None,
        actor_label: str = "cli-tenant-break-glass",
    ) -> User:
        target = await self.users.get_by_email(email.lower())
        if target is None:
            raise NotFoundError("Usuario no encontrado.")
        membership = await self.memberships.get_for_user(tenant_id, target.id)
        if membership is None or membership.status != MembershipStatus.ACTIVE:
            raise NotFoundError("Usuario no encontrado.")
        target.totp_enabled = False
        target.totp_secret_encrypted = None
        target.totp_recovery_hashes = []
        target.totp_last_used_step = None
        await self.users.update(target)
        await self.sessions.revoke_all_for_user(target.id, self.clock.now())
        await self.throttle.clear(f"login:{tenant_id}:{target.email}")
        await self.throttle.clear(f"mfa:{tenant_id}:{target.id}")
        await self.audit.record(
            tenant_id=tenant_id,
            actor_type="system",
            actor_id=None,
            actor_label=actor_label,
            action="auth.totp_reset",
            entity_type="user",
            entity_id=str(target.id),
            after={"target": target.email, "reason": reason, "sessions_revoked": True},
            request_id=request_id,
        )
        await self.sessions.commit()
        await self._notify_security(
            target,
            "Segundo factor restablecido",
            "Soporte restableció tu TOTP. Configúralo de nuevo al iniciar sesión. "
            "Si no lo esperabas, contacta a soporte.",
        )
        return target

    async def reset_totp(
        self,
        *,
        email: str,
        reason: str,
        request_id: str | None,
        actor_label: str = "cli-break-glass",
    ) -> None:
        user = await self.users.get_by_email(email.lower())
        if user is None or not user.is_platform_admin:
            raise NotFoundError("Administrador de plataforma no encontrado.")
        user.totp_enabled = False
        user.totp_secret_encrypted = None
        user.totp_recovery_hashes = []
        user.totp_last_used_step = None
        await self.users.update(user)
        await self.sessions.revoke_all_for_user(user.id, self.clock.now())
        await self.throttle.clear(f"login:platform:{user.email}")
        await self.throttle.clear(f"mfa:platform:{user.id}")
        await self.audit.record(
            tenant_id=None,
            actor_type="system",
            actor_id=None,
            actor_label=actor_label,
            action="auth.totp_reset",
            entity_type="user",
            entity_id=str(user.id),
            after={"target": user.email, "reason": reason, "sessions_revoked": True},
            request_id=request_id,
        )
        await self.sessions.commit()
        await self._notify_security(
            user,
            "TOTP de plataforma restablecido",
            "El TOTP de la cuenta de plataforma fue restablecido por un procedimiento de "
            "emergencia. Configúralo de nuevo al iniciar sesión.",
        )

    async def begin_totp_setup(self, *, setup_token: str) -> TotpSetup:
        payload = security.decode_token(self.config, setup_token, expected_kind=security.TOTP_SETUP)
        user = await self.users.get(payload.user_id)
        if user is None or user.status != UserStatus.ACTIVE:
            raise InvalidCredentialsError("Usuario inválido.")
        secret = security.generate_totp_secret()
        user.totp_secret_encrypted = security.encrypt_secret(self.config, secret)
        user.totp_enabled = False
        await self.users.update(user)
        uri = security.totp_uri(self.config, secret, user.email)
        return TotpSetup(
            secret=secret,
            otpauth_uri=uri,
            qr_data_uri=security.totp_qr_data_uri(uri),
        )

    async def verify_totp_setup(
        self,
        *,
        setup_token: str,
        code: str,
        ip: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> TotpVerification:
        payload = security.decode_token(self.config, setup_token, expected_kind=security.TOTP_SETUP)
        user = await self.users.get(payload.user_id)
        if user is None or user.status != UserStatus.ACTIVE or not user.totp_secret_encrypted:
            raise InvalidCredentialsError("Configuración TOTP inválida.")
        secret = security.decrypt_secret(self.config, user.totp_secret_encrypted)
        step = security.verify_totp(secret, code)
        if step is None:
            raise InvalidCredentialsError("Código TOTP inválido.")
        recovery_codes = security.generate_recovery_codes()
        user.totp_enabled = True
        user.totp_recovery_hashes = [security.hash_recovery_code(item) for item in recovery_codes]
        user.totp_last_used_step = step
        await self.users.update(user)
        membership = (
            await self.memberships.get(payload.membership_id) if payload.membership_id else None
        )
        login = await self._create_session(
            user=user,
            tenant_id=payload.tenant_id,
            membership=membership,
            amr=["pwd", "totp"],
            platform_scope=payload.is_platform_admin,
            ip=ip,
            user_agent=user_agent,
            request_id=request_id,
        )
        await self.audit.record(
            tenant_id=payload.tenant_id,
            actor_type="user",
            actor_id=user.id,
            actor_label=user.email,
            action="auth.totp_enabled",
            entity_type="user",
            entity_id=str(user.id),
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        await self._notify_security(
            user,
            "Segundo factor activado",
            "Se activó TOTP para tu cuenta. Guarda tus códigos de recuperación en un lugar seguro.",
        )
        return TotpVerification(login=login, recovery_codes=recovery_codes)

    async def refresh(
        self,
        *,
        refresh_token: str,
        tenant_id: UUID | None,
        platform: bool,
        ip: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> LoginSuccess:
        token_hash = security.hash_token(refresh_token)
        stored = await self.sessions.get_refresh_token(token_hash)
        if stored is None:
            raise InvalidCredentialsError("Refresh token inválido.")
        now = self.clock.now()
        if stored.used_at is not None:
            session = await self.sessions.get(stored.session_id)
            if session is not None:
                await self.sessions.revoke_family(session.family_id, now)
                await self.audit.record(
                    tenant_id=session.tenant_id,
                    actor_type="system",
                    actor_label="refresh-reuse",
                    action="auth.refresh_reuse",
                    entity_type="session",
                    entity_id=str(session.id),
                    request_id=request_id,
                    ip=ip,
                    user_agent=user_agent,
                )
                await self.sessions.commit()
            raise InvalidCredentialsError("Refresh token reutilizado.")
        if stored.expires_at <= now:
            raise InvalidCredentialsError("Refresh token expirado.")
        session = await self.sessions.get(stored.session_id)
        if session is None or session.revoked_at is not None or session.expires_at <= now:
            raise InvalidCredentialsError("Sesión inválida.")
        if platform:
            if session.tenant_id is not None:
                raise InvalidCredentialsError("Sesión de plataforma inválida.")
        elif tenant_id is None or session.tenant_id != tenant_id:
            raise InvalidCredentialsError("Sesión de tenant inválida.")
        user = await self.users.get(session.user_id)
        if user is None or user.status != UserStatus.ACTIVE:
            raise InvalidCredentialsError("Usuario inválido.")
        membership = (
            await self.memberships.get(session.membership_id) if session.membership_id else None
        )
        if not platform and (membership is None or membership.status != MembershipStatus.ACTIVE):
            raise InvalidCredentialsError("Membresía inactiva.")
        await self.sessions.mark_refresh_used(stored.id, now)
        new_refresh = security.new_refresh_token()
        await self.sessions.add_refresh_token(
            session_id=session.id,
            tenant_id=session.tenant_id,
            user_id=user.id,
            token_hash=security.hash_token(new_refresh),
            expires_at=session.expires_at,
        )
        await self.sessions.touch(session.id, now)
        access = security.issue_access_token(
            self.config,
            user_id=user.id,
            email=user.email,
            tenant_id=session.tenant_id,
            membership_id=session.membership_id,
            is_org_admin=membership.is_org_admin if membership else False,
            is_platform_admin=session.tenant_id is None,
            session_id=session.id,
            amr=session.amr,
        )
        await self.audit.record(
            tenant_id=session.tenant_id,
            actor_type="user",
            actor_id=user.id,
            actor_label=user.email,
            action="auth.refresh",
            entity_type="session",
            entity_id=str(session.id),
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return LoginSuccess(
            access_token=access,
            refresh_token=new_refresh,
            csrf_token=security.new_csrf_token(),
            expires_in=self.config.access_token_minutes * 60,
            user=user,
            tenant_id=session.tenant_id,
            membership=membership,
        )

    async def logout(
        self,
        *,
        session_id: UUID,
        tenant_id: UUID | None,
        actor_id: UUID,
        actor_label: str,
        request_id: str | None,
        ip: str | None,
        user_agent: str | None,
    ) -> None:
        await self.sessions.revoke(session_id, self.clock.now())
        await self.audit.record(
            tenant_id=tenant_id,
            actor_type="user",
            actor_id=actor_id,
            actor_label=actor_label,
            action="auth.logout",
            entity_type="session",
            entity_id=str(session_id),
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )

    async def get_principal(self, payload: security.TokenPayload) -> Principal:
        user = await self.users.get(payload.user_id)
        if user is None or user.status != UserStatus.ACTIVE:
            raise InvalidCredentialsError("Usuario inválido.")
        if payload.session_id is None:
            raise InvalidCredentialsError("Sesión inválida.")
        session = await self.sessions.get(payload.session_id)
        now = self.clock.now()
        if session is None or session.revoked_at is not None or session.expires_at <= now:
            raise InvalidCredentialsError("Sesión expirada.")
        if payload.is_platform_admin:
            if not user.is_platform_admin:
                raise InvalidCredentialsError("Credencial de plataforma inválida.")
            return Principal(
                user=user,
                tenant_id=None,
                membership=None,
                is_platform_admin=True,
                session_id=session.id,
                amr=session.amr,
                roles=[],
            )
        if payload.tenant_id is None or payload.membership_id is None:
            raise InvalidCredentialsError("Contexto de tenant inválido.")
        membership = await self.memberships.get(payload.membership_id)
        if membership is None or membership.status != MembershipStatus.ACTIVE:
            raise InvalidCredentialsError("Membresía inactiva.")
        if membership.tenant_id != payload.tenant_id:
            raise InvalidCredentialsError("Membresía de otro tenant.")
        roles = await self.memberships.role_keys(membership.id)
        if membership.is_org_admin and "org_admin" not in roles:
            roles.insert(0, "org_admin")
        return Principal(
            user=user,
            tenant_id=payload.tenant_id,
            membership=membership,
            is_platform_admin=False,
            session_id=session.id,
            amr=session.amr,
            roles=roles,
        )

    async def list_sessions(self, user_id: UUID) -> list[Session]:
        return await self.sessions.list_for_user(user_id)

    async def revoke_session(self, *, session_id: UUID, user_id: UUID) -> None:
        session = await self.sessions.get(session_id)
        if session is None or session.user_id != user_id:
            raise NotFoundError("Sesión no encontrada.")
        await self.sessions.revoke(session_id, self.clock.now())

    async def invite(
        self,
        *,
        tenant_id: UUID,
        tenant_name: str,
        tenant_slug: str,
        tenant_domain: str | None = None,
        email: str,
        is_org_admin: bool,
        invited_by: UUID,
        dependency_id: UUID | None,
        request_id: str | None,
        ip: str | None,
        user_agent: str | None,
    ) -> InvitationCreated:
        normalized = email.strip().lower()
        existing_user = await self.users.get_by_email(normalized)
        if existing_user is not None:
            existing_membership = await self.memberships.get_for_user(tenant_id, existing_user.id)
            if (
                existing_membership is not None
                and existing_membership.status == MembershipStatus.ACTIVE
            ):
                raise ConflictError("El usuario ya pertenece a este tenant.")
        raw = security.new_refresh_token()
        invitation = Invitation(
            id=uuid7(),
            tenant_id=tenant_id,
            email=normalized,
            is_org_admin=is_org_admin,
            dependency_id=dependency_id,
            token_hash=security.hash_token(raw),
            expires_at=self.clock.now() + timedelta(hours=self.config.invitation_hours),
            invited_by=invited_by,
        )
        await self.invitations.add(invitation)
        url = tenant_link(
            frontend_url=self.frontend_url,
            public_root_domain=self.public_root_domain,
            tenant_slug=tenant_slug,
            tenant_domain=tenant_domain,
            path=f"invitaciones/{raw}",
        )
        await self.email.send_invitation(
            to=normalized,
            tenant_name=tenant_name,
            url=url,
            expires_hours=self.config.invitation_hours,
        )
        await self.audit.record(
            tenant_id=tenant_id,
            actor_type="user",
            actor_id=invited_by,
            action="auth.invitation_created",
            entity_type="invitation",
            entity_id=str(invitation.id),
            after={"email": normalized, "is_org_admin": is_org_admin},
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return InvitationCreated(
            invitation=invitation,
            dev_token=raw if self.return_dev_tokens else None,
        )

    async def accept_invitation(
        self,
        *,
        token: str,
        full_name: str,
        password: str,
        tenant_id: UUID | None,
        request_id: str | None,
    ) -> tuple[User, Membership]:
        invitation = await self.invitations.get_by_hash(security.hash_token(token))
        now = self.clock.now()
        if invitation is None or invitation.accepted_at is not None or invitation.expires_at <= now:
            raise ValidationError("La invitación es inválida o expiró.")
        if tenant_id is not None and invitation.tenant_id != tenant_id:
            raise ValidationError("La invitación pertenece a otro tenant.")
        security.validate_password(password, self.config)
        user = await self.users.get_by_email(invitation.email)
        if user is None:
            user = User(
                id=uuid7(),
                email=invitation.email,
                password_hash=security.hash_password(password),
                full_name=full_name.strip(),
                status=UserStatus.ACTIVE,
                email_verified_at=now,
            )
            await self.users.add(user)
        else:
            user.password_hash = security.hash_password(password)
            user.full_name = full_name.strip() or user.full_name
            user.status = UserStatus.ACTIVE
            await self.users.update(user)
        membership = await self.memberships.get_for_user(invitation.tenant_id, user.id)
        if membership is None:
            membership = Membership(
                id=uuid7(),
                tenant_id=invitation.tenant_id,
                user_id=user.id,
                dependency_id=invitation.dependency_id,
                status=MembershipStatus.ACTIVE,
                is_org_admin=invitation.is_org_admin,
            )
            await self.memberships.add(membership)
        else:
            membership.status = MembershipStatus.ACTIVE
            membership.is_org_admin = invitation.is_org_admin or membership.is_org_admin
            await self.memberships.update(membership)
        role_key = "org_admin" if membership.is_org_admin else "viewer"
        role_id = await self.memberships.role_id_by_key(invitation.tenant_id, role_key)
        if role_id is not None:
            await self.memberships.add_role(invitation.tenant_id, membership.id, role_id)
        if invitation.dependency_id is not None:
            await self.memberships.link_dependency(
                tenant_id=invitation.tenant_id,
                membership_id=membership.id,
                dependency_id=invitation.dependency_id,
            )
        await self.invitations.mark_accepted(invitation.id, now)
        await self.audit.record(
            tenant_id=invitation.tenant_id,
            actor_type="user",
            actor_id=user.id,
            actor_label=user.email,
            action="auth.invitation_accepted",
            entity_type="invitation",
            entity_id=str(invitation.id),
            request_id=request_id,
        )
        return user, membership

    async def request_password_reset(
        self,
        *,
        email: str,
        tenant_slug: str | None = None,
        tenant_domain: str | None = None,
        request_id: str | None,
        ip: str | None,
        user_agent: str | None,
    ) -> PasswordResetRequested:
        user = await self.users.get_by_email(email.strip().lower())
        if user is None or user.status != UserStatus.ACTIVE:
            return PasswordResetRequested(dev_token=None)
        raw = security.new_refresh_token()
        reset = PasswordReset(
            id=uuid7(),
            user_id=user.id,
            token_hash=security.hash_token(raw),
            expires_at=self.clock.now() + timedelta(minutes=self.config.password_reset_minutes),
        )
        await self.password_resets.add(reset)
        url = tenant_link(
            frontend_url=self.frontend_url,
            public_root_domain=self.public_root_domain,
            tenant_slug=tenant_slug,
            tenant_domain=tenant_domain,
            path=f"recuperar/{raw}",
        )
        await self.email.send_password_reset(
            to=user.email,
            url=url,
            expires_minutes=self.config.password_reset_minutes,
        )
        await self.audit.record(
            tenant_id=None,
            actor_type="system",
            action="auth.password_reset_requested",
            entity_type="user",
            entity_id=str(user.id),
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        return PasswordResetRequested(dev_token=raw if self.return_dev_tokens else None)

    async def reset_password(
        self,
        *,
        token: str,
        password: str,
        request_id: str | None,
    ) -> None:
        reset = await self.password_resets.get_by_hash(security.hash_token(token))
        now = self.clock.now()
        if reset is None or reset.used_at is not None or reset.expires_at <= now:
            raise ValidationError("El enlace de recuperación es inválido o expiró.")
        security.validate_password(password, self.config)
        user = await self.users.get(reset.user_id)
        if user is None:
            raise ValidationError("El usuario no existe.")
        user.password_hash = security.hash_password(password)
        await self.users.update(user)
        await self.password_resets.mark_used(reset.id, now)
        await self.sessions.revoke_all_for_user(user.id, now)
        await self.audit.record(
            tenant_id=None,
            actor_type="user",
            actor_id=user.id,
            actor_label=user.email,
            action="auth.password_reset",
            entity_type="user",
            entity_id=str(user.id),
            request_id=request_id,
        )

    async def list_invitations(self, tenant_id: UUID) -> list[Invitation]:
        return await self.invitations.list_for_tenant(tenant_id)

    async def create_api_key(
        self,
        *,
        tenant_id: UUID,
        name: str,
        scopes: list[str],
        rate_limit_per_min: int,
        expires_at: datetime | None,
        created_by: UUID,
        request_id: str | None,
        daily_quota: int = 10_000,
        monthly_quota: int = 200_000,
    ) -> ApiKeyCreated:
        unknown = set(scopes) - security.API_KEY_SCOPES
        if not scopes or unknown:
            raise ValidationError(
                "Los scopes de la API key no son válidos.",
                errors=[
                    {
                        "field": "scopes",
                        "code": "invalid_scope",
                        "message": (
                            f"Scopes permitidos: {', '.join(sorted(security.API_KEY_SCOPES))}."
                        ),
                    }
                ],
            )
        raw, prefix, key_hash = security.generate_api_key()
        api_key = ApiKey(
            id=uuid7(),
            tenant_id=tenant_id,
            name=name.strip(),
            prefix=prefix,
            key_hash=key_hash,
            scopes=scopes,
            rate_limit_per_min=rate_limit_per_min,
            daily_quota=daily_quota,
            monthly_quota=monthly_quota,
            expires_at=expires_at,
            last_used_at=None,
            revoked_at=None,
            created_by=created_by,
        )
        await self.api_keys.add(api_key)
        await self.audit.record(
            tenant_id=tenant_id,
            actor_type="user",
            actor_id=created_by,
            action="auth.api_key_created",
            entity_type="api_key",
            entity_id=str(api_key.id),
            after={"name": api_key.name, "prefix": prefix, "scopes": scopes},
            request_id=request_id,
        )
        return ApiKeyCreated(api_key=api_key, token=raw)

    async def list_api_keys(self, tenant_id: UUID) -> list[ApiKey]:
        return await self.api_keys.list_for_tenant(tenant_id)

    async def revoke_api_key(self, *, tenant_id: UUID, api_key_id: UUID) -> None:
        api_key = await self.api_keys.get(api_key_id)
        if api_key is None or api_key.tenant_id != tenant_id:
            raise NotFoundError("API key no encontrada.")
        await self.api_keys.revoke(api_key_id, self.clock.now())

    async def _audit(
        self,
        *,
        tenant_id: UUID | None,
        action: str,
        entity_type: str,
        actor_type: str,
        actor_id: UUID | None = None,
        actor_label: str | None = None,
        entity_id: str | None = None,
        after: dict[str, Any] | None = None,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        await self.audit.record(
            tenant_id=tenant_id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_label=actor_label,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            after=after,
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )

    async def _notify_security(self, user: User, subject: str, body: str) -> None:
        try:
            await self.email.send_notification(
                to=user.email,
                subject=f"Seguridad NEXO — {subject}",
                body=body,
                tenant_name="NEXO",
            )
        except Exception:
            # La notificación es evidencia secundaria; nunca debe revertir un reset,
            # recovery o enrolamiento ya aplicado.
            logger.warning("security_email_failed", user_id=str(user.id), subject=subject)

    async def _audit_failure(
        self,
        tenant_id: UUID | None,
        email: str,
        request_id: str | None,
        ip: str | None,
        user_agent: str | None,
    ) -> None:
        await self.audit.record(
            tenant_id=tenant_id,
            actor_type="anonymous",
            actor_label=email,
            action="auth.login_failed",
            entity_type="user",
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        await self.sessions.commit()
