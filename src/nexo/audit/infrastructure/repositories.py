from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.audit.infrastructure.models import AuditEventModel


class AuditQueryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_events(
        self,
        *,
        tenant_id: UUID | None,
        actor: str | None = None,
        action: str | None = None,
        entity_type: str | None = None,
        entity_id: str | None = None,
        request_id: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AuditEventModel], int]:
        conditions = []
        if tenant_id is not None:
            conditions.append(AuditEventModel.tenant_id == tenant_id)
        if actor:
            conditions.append(AuditEventModel.actor_label.ilike(f"%{actor}%"))
        if action:
            conditions.append(AuditEventModel.action.ilike(f"%{action}%"))
        if entity_type:
            conditions.append(AuditEventModel.entity_type == entity_type)
        if entity_id:
            conditions.append(AuditEventModel.entity_id == entity_id)
        if request_id:
            conditions.append(AuditEventModel.request_id == request_id)
        if date_from:
            conditions.append(AuditEventModel.created_at >= date_from)
        if date_to:
            conditions.append(AuditEventModel.created_at <= date_to)
        total = int(
            (
                await self.session.execute(
                    select(func.count()).select_from(AuditEventModel).where(*conditions)
                )
            ).scalar_one()
        )
        rows = (
            await self.session.scalars(
                select(AuditEventModel)
                .where(*conditions)
                .order_by(AuditEventModel.created_at.desc(), AuditEventModel.id.desc())
                .limit(min(max(limit, 1), 200))
                .offset(max(offset, 0))
            )
        ).all()
        return list(rows), total

    async def export_events(
        self,
        *,
        tenant_id: UUID | None,
        actor: str | None = None,
        action: str | None = None,
        entity_type: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        limit: int = 50_000,
    ) -> list[AuditEventModel]:
        conditions = []
        if tenant_id is not None:
            conditions.append(AuditEventModel.tenant_id == tenant_id)
        if actor:
            conditions.append(AuditEventModel.actor_label.ilike(f"%{actor}%"))
        if action:
            conditions.append(AuditEventModel.action.ilike(f"%{action}%"))
        if entity_type:
            conditions.append(AuditEventModel.entity_type == entity_type)
        if date_from:
            conditions.append(AuditEventModel.created_at >= date_from)
        if date_to:
            conditions.append(AuditEventModel.created_at <= date_to)
        return list(
            (
                await self.session.scalars(
                    select(AuditEventModel)
                    .where(*conditions)
                    .order_by(AuditEventModel.created_at.desc(), AuditEventModel.id.desc())
                    .limit(min(max(limit, 1), 50_000))
                )
            ).all()
        )
