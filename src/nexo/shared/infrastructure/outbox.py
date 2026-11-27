from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.shared.domain.ids import uuid7
from nexo.shared.infrastructure.models import OutboxEventModel


class OutboxRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def append(
        self,
        tenant_id: UUID,
        event_type: str,
        payload: dict[str, Any],
        *,
        available_at: datetime | None = None,
    ) -> OutboxEventModel:
        event = OutboxEventModel(
            id=uuid7(),
            tenant_id=tenant_id,
            event_type=event_type,
            payload=payload,
            available_at=available_at or datetime.now(UTC),
        )
        self.session.add(event)
        await self.session.flush()
        return event
