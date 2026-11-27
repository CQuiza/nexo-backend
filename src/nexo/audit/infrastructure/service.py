from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.audit.infrastructure.models import AuditEventModel


class AuditService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def record(
        self,
        *,
        tenant_id: UUID | None,
        action: str,
        entity_type: str,
        actor_type: str = "system",
        actor_id: UUID | None = None,
        actor_label: str | None = None,
        entity_id: str | None = None,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        event = AuditEventModel(
            tenant_id=tenant_id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_label=actor_label,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            before=before,
            after=after,
            request_id=request_id,
            ip=ip,
            user_agent=user_agent,
        )
        self.session.add(event)
        await self.session.flush()
