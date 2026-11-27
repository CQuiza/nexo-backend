from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.bootstrap.settings import Settings
from nexo.identity.infrastructure.email import EmailService
from nexo.identity.infrastructure.repositories import UserRepository
from nexo.notifications.infrastructure.models import NotificationModel
from nexo.notifications.infrastructure.repositories import (
    NotificationRepository,
    PreferenceRepository,
)
from nexo.shared.domain.errors import ValidationError
from nexo.shared.infrastructure.outbox import OutboxRepository
from nexo.tenancy.infrastructure.repositories import TenantRepository

CRITICAL_TYPES = frozenset(
    {
        "security.password_changed",
        "security.mfa_changed",
        "governance.rejected",
    }
)

DEFAULT_TYPES = (
    "security.password_changed",
    "security.mfa_changed",
    "governance.submitted",
    "governance.approved",
    "governance.rejected",
    "governance.published",
    "connector.failed",
    "export.ready",
    "role.changed",
)


@dataclass(frozen=True)
class PreferenceView:
    type: str
    in_app: bool
    email: bool
    critical: bool


class NotificationService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        notifications: NotificationRepository,
        preferences: PreferenceRepository,
        outbox: OutboxRepository,
        users: UserRepository,
        tenants: TenantRepository,
        email: EmailService,
    ) -> None:
        self.session = session
        self.settings = settings
        self.notifications = notifications
        self.preferences = preferences
        self.outbox = outbox
        self.users = users
        self.tenants = tenants
        self.email = email

    async def notify(
        self,
        *,
        tenant_id: UUID,
        user_id: UUID,
        notification_type: str,
        title: str,
        body: str = "",
        payload: dict[str, Any] | None = None,
        source_event_id: UUID | None = None,
        critical: bool = False,
    ) -> NotificationModel | None:
        critical = critical or notification_type in CRITICAL_TYPES
        pref = await self.preferences.get(tenant_id, user_id, notification_type)
        in_app = critical or (pref.in_app if pref else True)
        email = critical or (pref.email if pref else True)
        if source_event_id is not None and await self.notifications.exists(
            source_event_id, user_id
        ):
            return None
        row: NotificationModel | None = None
        if in_app:
            row = await self.notifications.add(
                tenant_id=tenant_id,
                user_id=user_id,
                notification_type=notification_type,
                title=title,
                body=body,
                payload=payload or {},
                source_event_id=source_event_id,
            )
        if email:
            user = await self.users.get(user_id)
            if user is not None:
                await self.outbox.append(
                    tenant_id,
                    "notification.deliver",
                    {
                        "notification_id": str(row.id) if row else None,
                        "user_id": str(user_id),
                        "email": user.email,
                        "type": notification_type,
                        "title": title,
                        "body": body,
                        "payload": payload or {},
                    },
                )
        return row

    async def list_notifications(
        self,
        tenant_id: UUID,
        user_id: UUID,
        *,
        limit: int = 20,
        offset: int = 0,
        unread_only: bool = False,
    ) -> tuple[list[NotificationModel], int, int]:
        return await self.notifications.list(
            tenant_id,
            user_id,
            limit=limit,
            offset=offset,
            unread_only=unread_only,
        )

    async def unread_count(self, tenant_id: UUID, user_id: UUID) -> int:
        return await self.notifications.unread_count(tenant_id, user_id)

    async def mark_read(self, tenant_id: UUID, user_id: UUID, notification_id: UUID) -> bool:
        return await self.notifications.mark_read(tenant_id, user_id, notification_id)

    async def mark_all(self, tenant_id: UUID, user_id: UUID) -> int:
        return await self.notifications.mark_all(tenant_id, user_id)

    async def preference_views(self, tenant_id: UUID, user_id: UUID) -> list[PreferenceView]:
        rows = {row.type: row for row in await self.preferences.list(tenant_id, user_id)}
        return [
            PreferenceView(
                type=key,
                in_app=True
                if key in CRITICAL_TYPES
                else (rows[key].in_app if key in rows else True),
                email=True if key in CRITICAL_TYPES else (rows[key].email if key in rows else True),
                critical=key in CRITICAL_TYPES,
            )
            for key in DEFAULT_TYPES
        ]

    async def set_preference(
        self, tenant_id: UUID, user_id: UUID, key: str, *, in_app: bool, email: bool
    ) -> PreferenceView:
        if key not in DEFAULT_TYPES:
            raise ValidationError("Tipo de notificación no soportado.")
        critical = key in CRITICAL_TYPES
        row = await self.preferences.set(
            tenant_id,
            user_id,
            key,
            in_app=True if critical else in_app,
            email=True if critical else email,
        )
        return PreferenceView(type=key, in_app=row.in_app, email=row.email, critical=critical)

    async def deliver_email(self, tenant_id: UUID, payload: dict[str, Any]) -> None:
        user_id = payload.get("user_id")
        if not user_id:
            return
        user = await self.users.get(UUID(str(user_id)))
        if user is None:
            return
        tenant = await self.tenants.get(tenant_id)
        tenant_name = tenant.branding.name if tenant else "NEXO"
        await self.email.send_notification(
            to=user.email,
            subject=str(payload.get("title") or "Notificación NEXO"),
            body=str(payload.get("body") or ""),
            tenant_name=tenant_name,
        )

    async def cleanup(self) -> int:
        return await self.notifications.cleanup(datetime.now(UTC))
