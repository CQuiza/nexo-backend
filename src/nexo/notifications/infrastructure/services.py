from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.bootstrap.settings import Settings
from nexo.identity.infrastructure.email import EmailService
from nexo.identity.infrastructure.repositories import UserRepository
from nexo.notifications.application.service import NotificationService
from nexo.notifications.infrastructure.repositories import (
    NotificationRepository,
    PreferenceRepository,
)
from nexo.shared.infrastructure.outbox import OutboxRepository
from nexo.tenancy.infrastructure.repositories import TenantRepository


@dataclass
class NotificationServices:
    settings: Settings

    @classmethod
    def build(cls, settings: Settings) -> NotificationServices:
        return cls(settings=settings)

    def service(self, session: AsyncSession) -> NotificationService:
        return NotificationService(
            session=session,
            settings=self.settings,
            notifications=NotificationRepository(session),
            preferences=PreferenceRepository(session),
            outbox=OutboxRepository(session),
            users=UserRepository(session),
            tenants=TenantRepository(session),
            email=EmailService(self.settings),
        )
