from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.notifications.infrastructure.models import (
    NotificationModel,
    NotificationPreferenceModel,
    NotificationTemplateModel,
)
from nexo.shared.domain.ids import uuid7
from nexo.shared.infrastructure.models import OutboxEventModel

HANDLED_EVENTS = (
    "changeset.submitted",
    "changeset.approved",
    "changeset.rejected",
    "dataset.published",
    "analytics.export_ready",
    "notification.deliver",
)


class NotificationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(
        self,
        *,
        tenant_id: UUID,
        user_id: UUID,
        notification_type: str,
        title: str,
        body: str,
        payload: dict[str, Any],
        source_event_id: UUID | None = None,
        expires_in_days: int = 90,
    ) -> NotificationModel:
        row = NotificationModel(
            id=uuid7(),
            tenant_id=tenant_id,
            user_id=user_id,
            type=notification_type,
            title=title[:300],
            body=body,
            payload=payload,
            source_event_id=source_event_id,
            expires_at=datetime.now(UTC) + timedelta(days=expires_in_days),
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def exists(self, source_event_id: UUID, user_id: UUID) -> bool:
        return bool(
            (
                await self.session.execute(
                    select(func.count())
                    .select_from(NotificationModel)
                    .where(
                        NotificationModel.source_event_id == source_event_id,
                        NotificationModel.user_id == user_id,
                    )
                )
            ).scalar_one()
        )

    async def list(
        self,
        tenant_id: UUID,
        user_id: UUID,
        *,
        limit: int,
        offset: int,
        unread_only: bool = False,
    ) -> tuple[list[NotificationModel], int, int]:
        base = (
            NotificationModel.tenant_id == tenant_id,
            NotificationModel.user_id == user_id,
        )
        stmt = select(NotificationModel).where(*base)
        if unread_only:
            stmt = stmt.where(NotificationModel.read_at.is_(None))
        total = int(
            (
                await self.session.execute(
                    select(func.count()).select_from(NotificationModel).where(*base)
                )
            ).scalar_one()
        )
        unread = int(
            (
                await self.session.execute(
                    select(func.count())
                    .select_from(NotificationModel)
                    .where(*base, NotificationModel.read_at.is_(None))
                )
            ).scalar_one()
        )
        rows = (
            await self.session.scalars(
                stmt.order_by(NotificationModel.created_at.desc()).limit(limit).offset(offset)
            )
        ).all()
        return list(rows), total, unread

    async def unread_count(self, tenant_id: UUID, user_id: UUID) -> int:
        return int(
            (
                await self.session.execute(
                    select(func.count())
                    .select_from(NotificationModel)
                    .where(
                        NotificationModel.tenant_id == tenant_id,
                        NotificationModel.user_id == user_id,
                        NotificationModel.read_at.is_(None),
                    )
                )
            ).scalar_one()
        )

    async def mark_read(self, tenant_id: UUID, user_id: UUID, notification_id: UUID) -> bool:
        result = await self.session.execute(
            update(NotificationModel)
            .where(
                NotificationModel.id == notification_id,
                NotificationModel.tenant_id == tenant_id,
                NotificationModel.user_id == user_id,
                NotificationModel.read_at.is_(None),
            )
            .values(read_at=datetime.now(UTC))
        )
        return bool(getattr(result, "rowcount", 0))

    async def mark_all(self, tenant_id: UUID, user_id: UUID) -> int:
        result = await self.session.execute(
            update(NotificationModel)
            .where(
                NotificationModel.tenant_id == tenant_id,
                NotificationModel.user_id == user_id,
                NotificationModel.read_at.is_(None),
            )
            .values(read_at=datetime.now(UTC))
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def cleanup(self, now: datetime | None = None) -> int:
        result = await self.session.execute(
            __import__("sqlalchemy")
            .delete(NotificationModel)
            .where(
                NotificationModel.expires_at.is_not(None),
                NotificationModel.expires_at < (now or datetime.now(UTC)),
            )
        )
        return int(getattr(result, "rowcount", 0) or 0)


class PreferenceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(
        self, tenant_id: UUID, user_id: UUID, key: str
    ) -> NotificationPreferenceModel | None:
        return (
            await self.session.execute(
                select(NotificationPreferenceModel).where(
                    NotificationPreferenceModel.tenant_id == tenant_id,
                    NotificationPreferenceModel.user_id == user_id,
                    NotificationPreferenceModel.type == key,
                )
            )
        ).scalar_one_or_none()

    async def list(self, tenant_id: UUID, user_id: UUID) -> list[NotificationPreferenceModel]:
        return list(
            (
                await self.session.scalars(
                    select(NotificationPreferenceModel).where(
                        NotificationPreferenceModel.tenant_id == tenant_id,
                        NotificationPreferenceModel.user_id == user_id,
                    )
                )
            ).all()
        )

    async def set(
        self,
        tenant_id: UUID,
        user_id: UUID,
        key: str,
        *,
        in_app: bool,
        email: bool,
    ) -> NotificationPreferenceModel:
        row = await self.get(tenant_id, user_id, key)
        if row is None:
            row = NotificationPreferenceModel(
                id=__import__("uuid").uuid4(),
                tenant_id=tenant_id,
                user_id=user_id,
                type=key,
                in_app=in_app,
                email=email,
            )
            self.session.add(row)
        else:
            row.in_app = in_app
            row.email = email
            row.updated_at = datetime.now(UTC)
        await self.session.flush()
        return row

    async def template(self, tenant_id: UUID, key: str) -> NotificationTemplateModel | None:
        return (
            await self.session.execute(
                select(NotificationTemplateModel).where(
                    NotificationTemplateModel.tenant_id == tenant_id,
                    NotificationTemplateModel.key == key,
                )
            )
        ).scalar_one_or_none()


class NotificationOutboxRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def claim(self, *, limit: int, now: datetime) -> list[OutboxEventModel]:
        rows = (
            await self.session.scalars(
                select(OutboxEventModel)
                .where(
                    OutboxEventModel.event_type.in_(HANDLED_EVENTS),
                    OutboxEventModel.status.in_(("pending", "processing")),
                    OutboxEventModel.available_at <= now,
                )
                .order_by(OutboxEventModel.created_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for row in rows:
            row.status = "processing"
            row.available_at = now + timedelta(minutes=5)
        await self.session.flush()
        return list(rows)

    async def done(self, event: OutboxEventModel) -> None:
        event.status = "done"
        event.processed_at = datetime.now(UTC)
        event.last_error = None
        await self.session.flush()

    async def failed(self, event: OutboxEventModel, error: str, *, max_attempts: int = 8) -> None:
        event.attempts += 1
        event.last_error = error[:500]
        if event.attempts >= max_attempts:
            event.status = "failed"
        else:
            event.status = "pending"
        event.available_at = datetime.now(UTC) + timedelta(
            seconds=min(3600, 30 * (2 ** max(0, event.attempts - 1)))
        )
        await self.session.flush()
