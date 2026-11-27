from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.catalog.infrastructure.models import AttachmentModel, DatasetModel
from nexo.identity.infrastructure.models import MembershipModel
from nexo.records.infrastructure.models import RecordModel


async def tenant_usage_counts(session: AsyncSession, tenant_id: UUID) -> dict[str, int]:
    datasets = int(
        (
            await session.execute(
                select(func.count())
                .select_from(DatasetModel)
                .where(DatasetModel.tenant_id == tenant_id)
            )
        ).scalar_one()
    )
    records = int(
        (
            await session.execute(
                select(func.count())
                .select_from(RecordModel)
                .where(
                    RecordModel.tenant_id == tenant_id,
                    RecordModel.is_deleted.is_(False),
                )
            )
        ).scalar_one()
    )
    users = int(
        (
            await session.execute(
                select(func.count())
                .select_from(MembershipModel)
                .where(
                    MembershipModel.tenant_id == tenant_id,
                    MembershipModel.status == "active",
                )
            )
        ).scalar_one()
    )
    storage = int(
        (
            await session.execute(
                select(func.coalesce(func.sum(AttachmentModel.size_bytes), 0)).where(
                    AttachmentModel.tenant_id == tenant_id
                )
            )
        ).scalar_one()
    )
    return {
        "datasets": datasets,
        "records": records,
        "storage_bytes": storage,
        "users": users,
        "api_rpm": 0,
    }
