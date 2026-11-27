from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.connectors.domain.models import Connector, ConnectorRun
from nexo.connectors.infrastructure.models import ConnectorModel, ConnectorRunModel
from nexo.shared.domain.ids import uuid7


def _connector(row: ConnectorModel) -> Connector:
    return Connector(
        id=row.id,
        tenant_id=row.tenant_id,
        dataset_id=row.dataset_id,
        name=row.name,
        type=row.type,
        config=dict(row.config or {}),
        secrets_encrypted=row.secrets_encrypted,
        mapping=dict(row.mapping or {}),
        schedule_cron=row.schedule_cron,
        timezone=row.timezone,
        enabled=row.enabled,
        full_refresh=row.full_refresh,
        incremental_field=row.incremental_field,
        max_failures=row.max_failures,
        failure_count=row.failure_count,
        watermark=dict(row.watermark or {}),
        last_run_at=row.last_run_at,
        next_run_at=row.next_run_at,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _run(row: ConnectorRunModel) -> ConnectorRun:
    return ConnectorRun(
        id=row.id,
        tenant_id=row.tenant_id,
        connector_id=row.connector_id,
        status=row.status,
        trigger=row.trigger,
        started_at=row.started_at,
        finished_at=row.finished_at,
        stats=dict(row.stats or {}),
        error=row.error,
        changeset_id=row.changeset_id,
    )


class ConnectorRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, connector: Connector) -> Connector:
        row = ConnectorModel(
            id=connector.id,
            tenant_id=connector.tenant_id,
            dataset_id=connector.dataset_id,
            name=connector.name,
            type=connector.type,
            config=connector.config,
            secrets_encrypted=connector.secrets_encrypted,
            mapping=connector.mapping,
            schedule_cron=connector.schedule_cron,
            timezone=connector.timezone,
            enabled=connector.enabled,
            full_refresh=connector.full_refresh,
            incremental_field=connector.incremental_field,
            max_failures=connector.max_failures,
            failure_count=connector.failure_count,
            watermark=connector.watermark,
            last_run_at=connector.last_run_at,
            next_run_at=connector.next_run_at,
            created_by=connector.created_by,
        )
        self.session.add(row)
        await self.session.flush()
        return _connector(row)

    async def get(self, tenant_id: UUID, connector_id: UUID) -> Connector | None:
        row = await self.session.get(ConnectorModel, connector_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return _connector(row)

    async def get_model(self, connector_id: UUID) -> ConnectorModel | None:
        return await self.session.get(ConnectorModel, connector_id)

    async def get_by_name(self, tenant_id: UUID, name: str) -> Connector | None:
        row = (
            await self.session.execute(
                select(ConnectorModel).where(
                    ConnectorModel.tenant_id == tenant_id, ConnectorModel.name == name
                )
            )
        ).scalar_one_or_none()
        return _connector(row) if row else None

    async def list_all(self, tenant_id: UUID) -> list[Connector]:
        rows = (
            await self.session.scalars(
                select(ConnectorModel)
                .where(ConnectorModel.tenant_id == tenant_id)
                .order_by(ConnectorModel.created_at.desc())
            )
        ).all()
        return [_connector(row) for row in rows]

    async def update(self, connector: Connector) -> Connector:
        row = await self.session.get(ConnectorModel, connector.id)
        if row is None:
            return connector
        row.name = connector.name
        row.config = connector.config
        row.secrets_encrypted = connector.secrets_encrypted
        row.mapping = connector.mapping
        row.schedule_cron = connector.schedule_cron
        row.timezone = connector.timezone
        row.enabled = connector.enabled
        row.full_refresh = connector.full_refresh
        row.incremental_field = connector.incremental_field
        row.max_failures = connector.max_failures
        row.failure_count = connector.failure_count
        row.watermark = connector.watermark
        row.last_run_at = connector.last_run_at
        row.next_run_at = connector.next_run_at
        row.updated_at = datetime.now(UTC)
        await self.session.flush()
        return _connector(row)

    async def delete(self, connector: Connector) -> None:
        row = await self.session.get(ConnectorModel, connector.id)
        if row is not None:
            await self.session.delete(row)
            await self.session.flush()

    async def due(self, now: datetime, *, limit: int = 50) -> list[Connector]:
        running = select(ConnectorRunModel.connector_id).where(
            ConnectorRunModel.status == "running"
        )
        rows = (
            await self.session.scalars(
                select(ConnectorModel)
                .where(
                    ConnectorModel.enabled.is_(True),
                    ConnectorModel.schedule_cron != "",
                    ConnectorModel.next_run_at.is_not(None),
                    ConnectorModel.next_run_at <= now,
                    ~ConnectorModel.id.in_(running),
                )
                .order_by(ConnectorModel.next_run_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        return [_connector(row) for row in rows]


class ConnectorRunRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(
        self,
        *,
        tenant_id: UUID,
        connector_id: UUID,
        trigger: str,
    ) -> ConnectorRun:
        row = ConnectorRunModel(
            id=uuid7(),
            tenant_id=tenant_id,
            connector_id=connector_id,
            status="running",
            trigger=trigger,
            started_at=datetime.now(UTC),
            stats={},
        )
        self.session.add(row)
        await self.session.flush()
        return _run(row)

    async def get(self, tenant_id: UUID, run_id: UUID) -> ConnectorRun | None:
        row = await self.session.get(ConnectorRunModel, run_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return _run(row)

    async def list_for_connector(
        self, tenant_id: UUID, connector_id: UUID, *, limit: int = 50
    ) -> list[ConnectorRun]:
        rows = (
            await self.session.scalars(
                select(ConnectorRunModel)
                .where(
                    ConnectorRunModel.tenant_id == tenant_id,
                    ConnectorRunModel.connector_id == connector_id,
                )
                .order_by(ConnectorRunModel.started_at.desc())
                .limit(limit)
            )
        ).all()
        return [_run(row) for row in rows]

    async def latest_map(self, connector_ids: list[UUID]) -> dict[UUID, ConnectorRun]:
        if not connector_ids:
            return {}
        rows = (
            await self.session.scalars(
                select(ConnectorRunModel)
                .where(ConnectorRunModel.connector_id.in_(connector_ids))
                .order_by(ConnectorRunModel.started_at.desc())
            )
        ).all()
        result: dict[UUID, ConnectorRun] = {}
        for row in rows:
            result.setdefault(row.connector_id, _run(row))
        return result

    async def has_running(self, connector_id: UUID) -> bool:
        found = (
            await self.session.execute(
                select(ConnectorRunModel.id)
                .where(
                    ConnectorRunModel.connector_id == connector_id,
                    ConnectorRunModel.status == "running",
                )
                .limit(1)
            )
        ).first()
        return found is not None

    async def finish(
        self,
        run_id: UUID,
        *,
        status: str,
        stats: dict[str, Any],
        error: str | None,
        changeset_id: UUID | None,
    ) -> ConnectorRun:
        row = await self.session.get(ConnectorRunModel, run_id)
        if row is None:
            raise ValueError("run missing")
        row.status = status
        row.stats = stats
        row.error = error
        row.changeset_id = changeset_id
        row.finished_at = datetime.now(UTC)
        await self.session.flush()
        return _run(row)
