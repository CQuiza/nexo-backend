from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.identity.domain.models import (
    ApiKey,
    Invitation,
    Membership,
    MembershipStatus,
    PasswordReset,
    Session,
    SessionRefreshToken,
    User,
    UserStatus,
)
from nexo.identity.infrastructure.models import (
    ApiKeyModel,
    InvitationModel,
    LoginThrottleModel,
    MembershipModel,
    MembershipRoleModel,
    PasswordResetModel,
    SessionModel,
    SessionRefreshTokenModel,
    UserModel,
)
from nexo.shared.domain.ids import uuid7


def _user(row: UserModel) -> User:
    return User(
        id=row.id,
        email=row.email,
        password_hash=row.password_hash,
        full_name=row.full_name,
        status=UserStatus(row.status),
        is_platform_admin=row.is_platform_admin,
        email_verified_at=row.email_verified_at,
        totp_secret_encrypted=row.totp_secret_encrypted,
        totp_enabled=row.totp_enabled,
        totp_recovery_hashes=list(row.totp_recovery_hashes or []),
        totp_last_used_step=row.totp_last_used_step,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _membership(row: MembershipModel) -> Membership:
    return Membership(
        id=row.id,
        tenant_id=row.tenant_id,
        user_id=row.user_id,
        dependency_id=row.dependency_id,
        status=MembershipStatus(row.status),
        is_org_admin=row.is_org_admin,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _session(row: SessionModel) -> Session:
    return Session(
        id=row.id,
        user_id=row.user_id,
        tenant_id=row.tenant_id,
        membership_id=row.membership_id,
        family_id=row.family_id,
        ip=row.ip,
        user_agent=row.user_agent,
        amr=list(row.amr or []),
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        created_at=row.created_at,
        last_used_at=row.last_used_at,
    )


def _refresh_token(row: SessionRefreshTokenModel) -> SessionRefreshToken:
    return SessionRefreshToken(
        id=row.id,
        session_id=row.session_id,
        tenant_id=row.tenant_id,
        user_id=row.user_id,
        token_hash=row.token_hash,
        expires_at=row.expires_at,
        used_at=row.used_at,
        created_at=row.created_at,
    )


def _invitation(row: InvitationModel) -> Invitation:
    return Invitation(
        id=row.id,
        tenant_id=row.tenant_id,
        email=row.email,
        is_org_admin=row.is_org_admin,
        dependency_id=row.dependency_id,
        token_hash=row.token_hash,
        expires_at=row.expires_at,
        accepted_at=row.accepted_at,
        invited_by=row.invited_by,
        created_at=row.created_at,
    )


def _api_key(row: ApiKeyModel) -> ApiKey:
    return ApiKey(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        prefix=row.prefix,
        key_hash=row.key_hash,
        scopes=list(row.scopes or []),
        rate_limit_per_min=row.rate_limit_per_min,
        daily_quota=row.daily_quota,
        monthly_quota=row.monthly_quota,
        daily_used=row.daily_used,
        monthly_used=row.monthly_used,
        usage_date=row.usage_date,
        usage_month=row.usage_month,
        expires_at=row.expires_at,
        last_used_at=row.last_used_at,
        revoked_at=row.revoked_at,
        created_by=row.created_by,
        created_at=row.created_at,
    )


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, user_id: UUID) -> User | None:
        row = await self.session.get(UserModel, user_id)
        return _user(row) if row else None

    async def get_by_email(self, email: str) -> User | None:
        row = (
            await self.session.execute(select(UserModel).where(UserModel.email == email))
        ).scalar_one_or_none()
        return _user(row) if row else None

    async def add(self, user: User) -> User:
        row = UserModel(
            id=user.id,
            email=user.email,
            password_hash=user.password_hash,
            full_name=user.full_name,
            status=user.status.value,
            is_platform_admin=user.is_platform_admin,
            email_verified_at=user.email_verified_at,
            totp_secret_encrypted=user.totp_secret_encrypted,
            totp_enabled=user.totp_enabled,
            totp_recovery_hashes=user.totp_recovery_hashes,
            totp_last_used_step=user.totp_last_used_step,
        )
        self.session.add(row)
        await self.session.flush()
        return user

    async def update(self, user: User) -> User:
        row = await self.session.get(UserModel, user.id)
        if row is None:
            return user
        row.email = user.email
        row.password_hash = user.password_hash
        row.full_name = user.full_name
        row.status = user.status.value
        row.is_platform_admin = user.is_platform_admin
        row.email_verified_at = user.email_verified_at
        row.totp_secret_encrypted = user.totp_secret_encrypted
        row.totp_enabled = user.totp_enabled
        row.totp_recovery_hashes = user.totp_recovery_hashes
        row.totp_last_used_step = user.totp_last_used_step
        await self.session.flush()
        return user


class MembershipRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, membership_id: UUID) -> Membership | None:
        row = await self.session.get(MembershipModel, membership_id)
        return _membership(row) if row else None

    async def get_for_user(self, tenant_id: UUID, user_id: UUID) -> Membership | None:
        row = (
            await self.session.execute(
                select(MembershipModel).where(
                    MembershipModel.tenant_id == tenant_id,
                    MembershipModel.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        return _membership(row) if row else None

    async def list_for_user(self, user_id: UUID) -> list[Membership]:
        rows = (
            await self.session.scalars(
                select(MembershipModel).where(MembershipModel.user_id == user_id)
            )
        ).all()
        return [_membership(row) for row in rows]

    async def add(self, membership: Membership) -> Membership:
        row = MembershipModel(
            id=membership.id,
            tenant_id=membership.tenant_id,
            user_id=membership.user_id,
            dependency_id=membership.dependency_id,
            status=membership.status.value,
            is_org_admin=membership.is_org_admin,
        )
        self.session.add(row)
        await self.session.flush()
        return membership

    async def update(self, membership: Membership) -> Membership:
        row = await self.session.get(MembershipModel, membership.id)
        if row is None:
            return membership
        row.dependency_id = membership.dependency_id
        row.status = membership.status.value
        row.is_org_admin = membership.is_org_admin
        await self.session.flush()
        return membership

    async def add_role(
        self,
        tenant_id: UUID,
        membership_id: UUID,
        role_id: UUID,
        dependency_id: UUID | None = None,
    ) -> None:
        existing = (
            await self.session.execute(
                select(MembershipRoleModel).where(
                    MembershipRoleModel.membership_id == membership_id,
                    MembershipRoleModel.role_id == role_id,
                    MembershipRoleModel.dependency_id == dependency_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return
        self.session.add(
            MembershipRoleModel(
                id=uuid7(),
                tenant_id=tenant_id,
                membership_id=membership_id,
                role_id=role_id,
                dependency_id=dependency_id,
            )
        )
        await self.session.flush()

    async def has_role(self, membership_id: UUID, key: str) -> bool:
        from nexo.tenancy.infrastructure.models import RoleModel

        found = (
            await self.session.execute(
                select(MembershipRoleModel.id)
                .join(RoleModel, RoleModel.id == MembershipRoleModel.role_id)
                .where(
                    MembershipRoleModel.membership_id == membership_id,
                    RoleModel.key == key,
                )
            )
        ).first()
        return found is not None

    async def role_id_by_key(self, tenant_id: UUID, key: str) -> UUID | None:
        from nexo.tenancy.infrastructure.models import RoleModel

        return (
            await self.session.execute(
                select(RoleModel.id).where(RoleModel.tenant_id == tenant_id, RoleModel.key == key)
            )
        ).scalar_one_or_none()

    async def link_dependency(
        self, *, tenant_id: UUID, membership_id: UUID, dependency_id: UUID
    ) -> None:
        from nexo.identity.infrastructure.models import MembershipDependencyModel

        existing = (
            await self.session.execute(
                select(MembershipDependencyModel).where(
                    MembershipDependencyModel.membership_id == membership_id,
                    MembershipDependencyModel.dependency_id == dependency_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return
        self.session.add(
            MembershipDependencyModel(
                id=uuid7(),
                tenant_id=tenant_id,
                membership_id=membership_id,
                dependency_id=dependency_id,
            )
        )
        await self.session.flush()

    async def role_keys(self, membership_id: UUID) -> list[str]:
        from nexo.tenancy.infrastructure.models import RoleModel

        rows = (
            (
                await self.session.execute(
                    select(RoleModel.key)
                    .join(MembershipRoleModel, MembershipRoleModel.role_id == RoleModel.id)
                    .where(MembershipRoleModel.membership_id == membership_id)
                )
            )
            .scalars()
            .all()
        )
        return [str(row) for row in rows]


class SessionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        user_id: UUID,
        tenant_id: UUID | None,
        membership_id: UUID | None,
        ip: str | None,
        user_agent: str | None,
        amr: list[str],
        expires_at: datetime,
    ) -> Session:
        session_id = uuid7()
        family_id = uuid7()
        self.session.add(
            SessionModel(
                id=session_id,
                user_id=user_id,
                tenant_id=tenant_id,
                membership_id=membership_id,
                family_id=family_id,
                ip=ip,
                user_agent=user_agent,
                amr=amr,
                expires_at=expires_at,
            )
        )
        await self.session.flush()
        row = await self.session.get(SessionModel, session_id)
        assert row is not None
        return _session(row)

    async def add_refresh_token(
        self,
        *,
        session_id: UUID,
        tenant_id: UUID | None,
        user_id: UUID,
        token_hash: str,
        expires_at: datetime,
    ) -> UUID:
        token_id = uuid7()
        self.session.add(
            SessionRefreshTokenModel(
                id=token_id,
                session_id=session_id,
                tenant_id=tenant_id,
                user_id=user_id,
                token_hash=token_hash,
                expires_at=expires_at,
            )
        )
        await self.session.flush()
        return token_id

    async def get_refresh_token(self, token_hash: str) -> SessionRefreshToken | None:
        row = (
            await self.session.execute(
                select(SessionRefreshTokenModel).where(
                    SessionRefreshTokenModel.token_hash == token_hash
                )
            )
        ).scalar_one_or_none()
        return _refresh_token(row) if row else None

    async def mark_refresh_used(self, token_id: UUID, used_at: datetime) -> None:
        row = await self.session.get(SessionRefreshTokenModel, token_id)
        if row is not None:
            row.used_at = used_at
            await self.session.flush()

    async def get(self, session_id: UUID) -> Session | None:
        row = await self.session.get(SessionModel, session_id)
        return _session(row) if row else None

    async def touch(self, session_id: UUID, used_at: datetime) -> None:
        row = await self.session.get(SessionModel, session_id)
        if row is not None:
            row.last_used_at = used_at
            await self.session.flush()

    async def revoke(self, session_id: UUID, revoked_at: datetime) -> None:
        row = await self.session.get(SessionModel, session_id)
        if row is not None:
            row.revoked_at = revoked_at
            await self.session.flush()

    async def revoke_family(self, family_id: UUID, revoked_at: datetime) -> None:
        rows = (
            await self.session.scalars(
                select(SessionModel).where(
                    SessionModel.family_id == family_id,
                    SessionModel.revoked_at.is_(None),
                )
            )
        ).all()
        for row in rows:
            row.revoked_at = revoked_at
        await self.session.flush()

    async def revoke_all_for_user(self, user_id: UUID, revoked_at: datetime) -> None:
        rows = (
            await self.session.scalars(
                select(SessionModel).where(
                    SessionModel.user_id == user_id,
                    SessionModel.revoked_at.is_(None),
                )
            )
        ).all()
        for row in rows:
            row.revoked_at = revoked_at
        await self.session.flush()

    async def list_for_user(self, user_id: UUID) -> list[Session]:
        rows = (
            await self.session.scalars(
                select(SessionModel)
                .where(SessionModel.user_id == user_id)
                .order_by(SessionModel.created_at.desc())
            )
        ).all()
        return [_session(row) for row in rows]

    async def commit(self) -> None:
        await self.session.commit()


class InvitationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, invitation: Invitation) -> Invitation:
        self.session.add(
            InvitationModel(
                id=invitation.id,
                tenant_id=invitation.tenant_id,
                email=invitation.email,
                is_org_admin=invitation.is_org_admin,
                dependency_id=invitation.dependency_id,
                token_hash=invitation.token_hash,
                expires_at=invitation.expires_at,
                invited_by=invitation.invited_by,
            )
        )
        await self.session.flush()
        return invitation

    async def get_by_hash(self, token_hash: str) -> Invitation | None:
        row = (
            await self.session.execute(
                select(InvitationModel).where(InvitationModel.token_hash == token_hash)
            )
        ).scalar_one_or_none()
        return _invitation(row) if row else None

    async def mark_accepted(self, invitation_id: UUID, accepted_at: datetime) -> None:
        row = await self.session.get(InvitationModel, invitation_id)
        if row is not None:
            row.accepted_at = accepted_at
            await self.session.flush()

    async def list_for_tenant(self, tenant_id: UUID) -> list[Invitation]:
        rows = (
            await self.session.scalars(
                select(InvitationModel)
                .where(InvitationModel.tenant_id == tenant_id)
                .order_by(InvitationModel.created_at.desc())
            )
        ).all()
        return [_invitation(row) for row in rows]


class PasswordResetRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, reset: PasswordReset) -> PasswordReset:
        self.session.add(
            PasswordResetModel(
                id=reset.id,
                user_id=reset.user_id,
                token_hash=reset.token_hash,
                expires_at=reset.expires_at,
            )
        )
        await self.session.flush()
        return reset

    async def get_by_hash(self, token_hash: str) -> PasswordReset | None:
        row = (
            await self.session.execute(
                select(PasswordResetModel).where(PasswordResetModel.token_hash == token_hash)
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        return PasswordReset(
            id=row.id,
            user_id=row.user_id,
            token_hash=row.token_hash,
            expires_at=row.expires_at,
            used_at=row.used_at,
            created_at=row.created_at,
        )

    async def mark_used(self, reset_id: UUID, used_at: datetime) -> None:
        row = await self.session.get(PasswordResetModel, reset_id)
        if row is not None:
            row.used_at = used_at
            await self.session.flush()


class ApiKeyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, api_key: ApiKey) -> ApiKey:
        self.session.add(
            ApiKeyModel(
                id=api_key.id,
                tenant_id=api_key.tenant_id,
                name=api_key.name,
                prefix=api_key.prefix,
                key_hash=api_key.key_hash,
                scopes=api_key.scopes,
                rate_limit_per_min=api_key.rate_limit_per_min,
                daily_quota=api_key.daily_quota,
                monthly_quota=api_key.monthly_quota,
                daily_used=api_key.daily_used,
                monthly_used=api_key.monthly_used,
                usage_date=api_key.usage_date,
                usage_month=api_key.usage_month,
                expires_at=api_key.expires_at,
                created_by=api_key.created_by,
            )
        )
        await self.session.flush()
        return api_key

    async def list_for_tenant(self, tenant_id: UUID) -> list[ApiKey]:
        rows = (
            await self.session.scalars(
                select(ApiKeyModel)
                .where(ApiKeyModel.tenant_id == tenant_id)
                .order_by(ApiKeyModel.created_at.desc())
            )
        ).all()
        return [_api_key(row) for row in rows]

    async def get(self, api_key_id: UUID) -> ApiKey | None:
        row = await self.session.get(ApiKeyModel, api_key_id)
        return _api_key(row) if row else None

    async def find_by_hash(self, key_hash: str) -> ApiKey | None:
        row = (
            await self.session.execute(select(ApiKeyModel).where(ApiKeyModel.key_hash == key_hash))
        ).scalar_one_or_none()
        return _api_key(row) if row else None

    async def consume(
        self,
        api_key: ApiKey,
        *,
        quota_date: date,
        quota_month: str,
        now: datetime,
    ) -> bool:
        row = await self.session.get(ApiKeyModel, api_key.id, with_for_update=True)
        if row is None or row.revoked_at is not None:
            return False
        if row.usage_date != quota_date:
            row.usage_date = quota_date
            row.daily_used = 0
        if row.usage_month != quota_month:
            row.usage_month = quota_month
            row.monthly_used = 0
        if row.daily_used >= row.daily_quota or row.monthly_used >= row.monthly_quota:
            return False
        row.daily_used += 1
        row.monthly_used += 1
        row.last_used_at = now
        await self.session.flush()
        return True

    async def revoke(self, api_key_id: UUID, revoked_at: datetime) -> None:
        row = await self.session.get(ApiKeyModel, api_key_id)
        if row is not None:
            row.revoked_at = revoked_at
            await self.session.flush()


class ThrottleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def clear(self, key: str) -> None:
        row = await self.session.get(LoginThrottleModel, key)
        if row is not None:
            await self.session.delete(row)
            await self.session.flush()

    async def allow(self, key: str, limit: int, window_seconds: int) -> bool:
        now = datetime.now(UTC)
        row = await self.session.get(LoginThrottleModel, key, with_for_update=True)
        if row is None:
            self.session.add(LoginThrottleModel(key=key, window_start=now, count=1))
            await self.session.flush()
            return True
        if (now - row.window_start).total_seconds() > window_seconds:
            row.window_start = now
            row.count = 1
            await self.session.flush()
            return True
        if row.count >= limit:
            return False
        row.count += 1
        await self.session.flush()
        return True
