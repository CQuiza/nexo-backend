from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.catalog.infrastructure.models import DatasetModel
from nexo.ingestion.infrastructure.models import (
    ChangesetCommentModel,
    ChangesetRowModel,
    DatasetChangesetModel,
)
from nexo.records.infrastructure.models import RecordModel, RecordRevisionModel
from nexo.shared.domain.ids import uuid7


class GovernanceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, tenant_id: UUID, changeset_id: UUID) -> DatasetChangesetModel | None:
        row = await self.session.get(DatasetChangesetModel, changeset_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return row

    async def invalidate_analytics_cache(self, tenant_id: UUID, dataset_id: UUID) -> None:
        await self.session.execute(
            text(
                "DELETE FROM public.dashboard_cache "
                "WHERE tenant_id = :tenant_id AND dataset_id = :dataset_id"
            ),
            {"tenant_id": tenant_id, "dataset_id": dataset_id},
        )

    async def save(self, changeset: DatasetChangesetModel) -> DatasetChangesetModel:
        changeset.updated_at = datetime.now(UTC)
        await self.session.flush()
        return changeset

    async def dataset_name(self, tenant_id: UUID, dataset_id: UUID) -> str:
        name = (
            await self.session.execute(
                select(DatasetModel.name).where(
                    DatasetModel.tenant_id == tenant_id, DatasetModel.id == dataset_id
                )
            )
        ).scalar_one_or_none()
        return str(name or "")

    async def list_changesets(
        self,
        tenant_id: UUID,
        *,
        dataset_id: UUID | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[tuple[DatasetChangesetModel, str, dict[str, int]]], int]:
        stmt = select(DatasetChangesetModel).where(DatasetChangesetModel.tenant_id == tenant_id)
        if dataset_id is not None:
            stmt = stmt.where(DatasetChangesetModel.dataset_id == dataset_id)
        if status is not None:
            stmt = stmt.where(DatasetChangesetModel.status == status)
        total = int(
            (
                await self.session.execute(select(func.count()).select_from(stmt.subquery()))
            ).scalar_one()
        )
        rows = (
            await self.session.scalars(
                stmt.order_by(DatasetChangesetModel.updated_at.desc()).limit(limit).offset(offset)
            )
        ).all()
        ids = [row.id for row in rows]
        counts: dict[UUID, dict[str, int]] = {row.id: {} for row in rows}
        if ids:
            count_rows = (
                await self.session.execute(
                    select(
                        ChangesetRowModel.changeset_id,
                        ChangesetRowModel.status,
                        func.count(),
                    )
                    .where(ChangesetRowModel.changeset_id.in_(ids))
                    .group_by(ChangesetRowModel.changeset_id, ChangesetRowModel.status)
                )
            ).all()
            for changeset_id, row_status, count in count_rows:
                counts.setdefault(changeset_id, {})[str(row_status)] = int(count)
        datasets = {
            dataset_id: str(name)
            for dataset_id, name in (
                await self.session.execute(
                    select(DatasetModel.id, DatasetModel.name).where(
                        DatasetModel.id.in_({row.dataset_id for row in rows})
                    )
                )
            ).all()
        }
        return [
            (row, datasets.get(row.dataset_id, ""), counts.get(row.id, {})) for row in rows
        ], total

    async def rows_page(
        self,
        changeset_id: UUID,
        *,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
    ) -> list[ChangesetRowModel]:
        stmt = select(ChangesetRowModel).where(ChangesetRowModel.changeset_id == changeset_id)
        if status is not None:
            stmt = stmt.where(ChangesetRowModel.status == status)
        rows = (
            await self.session.scalars(
                stmt.order_by(ChangesetRowModel.row_number).limit(limit).offset(offset)
            )
        ).all()
        return list(rows)

    async def rows_chunk(
        self, changeset_id: UUID, *, after_id: int = 0, limit: int = 1000
    ) -> list[ChangesetRowModel]:
        rows = (
            await self.session.scalars(
                select(ChangesetRowModel)
                .where(
                    ChangesetRowModel.changeset_id == changeset_id,
                    ChangesetRowModel.id > after_id,
                )
                .order_by(ChangesetRowModel.id)
                .limit(limit)
            )
        ).all()
        return list(rows)

    async def row_counts(self, changeset_id: UUID) -> dict[str, int]:
        rows = (
            await self.session.execute(
                select(ChangesetRowModel.status, func.count())
                .where(ChangesetRowModel.changeset_id == changeset_id)
                .group_by(ChangesetRowModel.status)
            )
        ).all()
        return {str(status): int(count) for status, count in rows}

    async def records_by_keys(
        self, tenant_id: UUID, dataset_id: UUID, keys: list[str]
    ) -> dict[str, RecordModel]:
        if not keys:
            return {}
        rows = (
            await self.session.scalars(
                select(RecordModel).where(
                    RecordModel.tenant_id == tenant_id,
                    RecordModel.dataset_id == dataset_id,
                    RecordModel.record_key.in_(keys),
                )
            )
        ).all()
        return {row.record_key: row for row in rows}

    async def revisions_for_versions(
        self, dataset_id: UUID, version_ids: list[UUID]
    ) -> list[RecordRevisionModel]:
        if not version_ids:
            return []
        rows = (
            await self.session.scalars(
                select(RecordRevisionModel)
                .where(
                    RecordRevisionModel.dataset_id == dataset_id,
                    RecordRevisionModel.version_id.in_(version_ids),
                )
                .order_by(RecordRevisionModel.id.desc())
            )
        ).all()
        return list(rows)

    async def add_comment(
        self,
        *,
        tenant_id: UUID,
        changeset_id: UUID,
        author_id: UUID | None,
        author_label: str | None,
        body: str,
    ) -> ChangesetCommentModel:
        row = ChangesetCommentModel(
            id=uuid7(),
            tenant_id=tenant_id,
            changeset_id=changeset_id,
            author_id=author_id,
            author_label=author_label,
            body=body,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def comments(self, changeset_id: UUID) -> list[ChangesetCommentModel]:
        rows = (
            await self.session.scalars(
                select(ChangesetCommentModel)
                .where(ChangesetCommentModel.changeset_id == changeset_id)
                .order_by(ChangesetCommentModel.created_at)
            )
        ).all()
        return list(rows)


def status_counts_to_dict(counts: dict[str, int]) -> dict[str, int]:
    return counts
