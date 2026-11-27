from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.ingestion.domain.models import StagedRow
from nexo.ingestion.infrastructure.models import (
    ChangesetRowModel,
    DatasetChangesetModel,
    IngestionJobModel,
)
from nexo.shared.domain.ids import uuid7


class JobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(
        self,
        *,
        tenant_id: UUID,
        dataset_id: UUID,
        fmt: str,
        filename: str,
        object_key: str,
        content_type: str,
        size_bytes: int,
        created_by: UUID | None,
        expires_at: datetime,
    ) -> IngestionJobModel:
        row = IngestionJobModel(
            id=uuid7(),
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            status="queued",
            format=fmt,
            filename=filename,
            object_key=object_key,
            content_type=content_type,
            size_bytes=size_bytes,
            columns=[],
            mapping={},
            preview=[],
            stats={},
            created_by=created_by,
            expires_at=expires_at,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def get(self, tenant_id: UUID, job_id: UUID) -> IngestionJobModel | None:
        row = await self.session.get(IngestionJobModel, job_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return row

    async def get_by_id(self, job_id: UUID) -> IngestionJobModel | None:
        return await self.session.get(IngestionJobModel, job_id)

    async def list_for_dataset(
        self, tenant_id: UUID, dataset_id: UUID | None = None, *, limit: int = 50
    ) -> list[IngestionJobModel]:
        stmt = select(IngestionJobModel).where(IngestionJobModel.tenant_id == tenant_id)
        if dataset_id is not None:
            stmt = stmt.where(IngestionJobModel.dataset_id == dataset_id)
        rows = await self.session.scalars(
            stmt.order_by(IngestionJobModel.created_at.desc()).limit(limit)
        )
        return list(rows.all())

    async def list_expired(self, now: datetime, *, limit: int = 100) -> list[IngestionJobModel]:
        rows = await self.session.scalars(
            select(IngestionJobModel)
            .where(
                IngestionJobModel.expires_at <= now,
                ~IngestionJobModel.status.in_(["expired", "cancelled"]),
            )
            .limit(limit)
        )
        return list(rows.all())

    async def update(self, row: IngestionJobModel, **values: Any) -> IngestionJobModel:
        for key, value in values.items():
            setattr(row, key, value)
        row.updated_at = datetime.now(UTC)
        await self.session.flush()
        return row


class ChangesetRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(
        self,
        *,
        tenant_id: UUID,
        dataset_id: UUID,
        base_version_id: UUID | None,
        title: str,
        created_by: UUID | None,
        source: str = "ingestion",
    ) -> DatasetChangesetModel:
        row = DatasetChangesetModel(
            id=uuid7(),
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            base_version_id=base_version_id,
            status="draft",
            source=source,
            title=title,
            created_by=created_by,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def get(self, tenant_id: UUID, changeset_id: UUID) -> DatasetChangesetModel | None:
        row = await self.session.get(DatasetChangesetModel, changeset_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return row

    async def replace_rows(
        self,
        *,
        tenant_id: UUID,
        dataset_id: UUID,
        changeset_id: UUID,
        rows: list[StagedRow],
    ) -> None:
        await self.session.execute(
            delete(ChangesetRowModel).where(ChangesetRowModel.changeset_id == changeset_id)
        )
        if rows:
            await self.session.execute(
                insert(ChangesetRowModel),
                [
                    {
                        "tenant_id": tenant_id,
                        "dataset_id": dataset_id,
                        "changeset_id": changeset_id,
                        "row_number": row.row_number,
                        "operation": row.operation,
                        "record_key": row.record_key,
                        "attributes": row.attributes,
                        "geometry": row.geometry,
                        "errors": row.errors,
                        "status": row.status,
                    }
                    for row in rows
                ],
            )
        await self.session.flush()

    async def preview(self, changeset_id: UUID, *, limit: int = 20) -> list[ChangesetRowModel]:
        rows = await self.session.scalars(
            select(ChangesetRowModel)
            .where(ChangesetRowModel.changeset_id == changeset_id)
            .order_by(ChangesetRowModel.row_number)
            .limit(limit)
        )
        return list(rows.all())

    async def delete(self, tenant_id: UUID, changeset_id: UUID) -> None:
        row = await self.get(tenant_id, changeset_id)
        if row is None:
            return
        await self.session.execute(
            delete(ChangesetRowModel).where(ChangesetRowModel.changeset_id == changeset_id)
        )
        await self.session.delete(row)
        await self.session.flush()

    async def error_rows(self, changeset_id: UUID) -> list[ChangesetRowModel]:
        rows = await self.session.scalars(
            select(ChangesetRowModel)
            .where(
                ChangesetRowModel.changeset_id == changeset_id,
                ChangesetRowModel.status == "invalid",
            )
            .order_by(ChangesetRowModel.row_number)
        )
        return list(rows.all())

    async def counts(self, changeset_id: UUID) -> dict[str, int]:
        rows = (
            await self.session.execute(
                select(ChangesetRowModel.status, func.count())
                .where(ChangesetRowModel.changeset_id == changeset_id)
                .group_by(ChangesetRowModel.status)
            )
        ).all()
        counts = {str(status): int(total) for status, total in rows}
        counts["total"] = sum(counts.values())
        return counts
