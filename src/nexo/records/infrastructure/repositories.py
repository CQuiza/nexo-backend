from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from nexo.records.domain.models import RecordData, RevisionData
from nexo.records.infrastructure.models import RecordModel, RecordRevisionModel
from nexo.records.infrastructure.query import (
    FilterSpec,
    apply_bbox,
    apply_cursor,
    apply_filters,
    apply_search,
    build_cursor,
    row_sort_value,
    sort_expression,
)
from nexo.shared.domain.ids import uuid7

RECORD_COLUMNS = (
    RecordModel.id,
    RecordModel.dataset_id,
    RecordModel.record_key,
    RecordModel.attributes,
    RecordModel.revision,
    RecordModel.is_deleted,
    RecordModel.created_at,
    RecordModel.updated_at,
    RecordModel.updated_version_id,
)


def _row_to_record(row: Any) -> RecordData:
    geojson = row.geojson
    geometry = json.loads(geojson) if isinstance(geojson, str) else geojson
    return RecordData(
        id=row.id,
        dataset_id=row.dataset_id,
        record_key=row.record_key,
        attributes=dict(row.attributes or {}),
        geometry=geometry,
        revision=row.revision,
        is_deleted=row.is_deleted,
        created_at=row.created_at,
        updated_at=row.updated_at,
        updated_version_id=row.updated_version_id,
    )


def _select_records() -> Select[Any]:
    return select(
        *RECORD_COLUMNS,
        func.ST_AsGeoJSON(RecordModel.geometry).label("geojson"),
    )


class RecordRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(
        self, tenant_id: UUID, record_id: UUID, *, include_deleted: bool = False
    ) -> RecordData | None:
        stmt = _select_records().where(
            RecordModel.tenant_id == tenant_id, RecordModel.id == record_id
        )
        if not include_deleted:
            stmt = stmt.where(RecordModel.is_deleted.is_(False))
        row = (await self.session.execute(stmt)).first()
        return _row_to_record(row) if row else None

    async def geometry_extent(
        self, tenant_id: UUID, dataset_id: UUID
    ) -> list[float] | None:
        row = (
            await self.session.execute(
                select(
                    func.ST_XMin(func.ST_Extent(RecordModel.geometry)).label("minx"),
                    func.ST_YMin(func.ST_Extent(RecordModel.geometry)).label("miny"),
                    func.ST_XMax(func.ST_Extent(RecordModel.geometry)).label("maxx"),
                    func.ST_YMax(func.ST_Extent(RecordModel.geometry)).label("maxy"),
                ).where(
                    RecordModel.tenant_id == tenant_id,
                    RecordModel.dataset_id == dataset_id,
                    RecordModel.is_deleted.is_(False),
                    RecordModel.geometry.is_not(None),
                )
            )
        ).one()
        if row.minx is None or row.miny is None or row.maxx is None or row.maxy is None:
            return None
        return [float(row.minx), float(row.miny), float(row.maxx), float(row.maxy)]

    async def find_by_key(self, tenant_id: UUID, dataset_id: UUID, key: str) -> RecordData | None:
        row = (
            await self.session.execute(
                _select_records().where(
                    RecordModel.tenant_id == tenant_id,
                    RecordModel.dataset_id == dataset_id,
                    RecordModel.record_key == key,
                    RecordModel.is_deleted.is_(False),
                )
            )
        ).first()
        return _row_to_record(row) if row else None

    async def insert(
        self,
        *,
        tenant_id: UUID,
        dataset_id: UUID,
        version_id: UUID,
        record_key: str,
        attributes: dict[str, Any],
        geometry: dict[str, Any] | None,
        search_text: str,
        actor_id: UUID,
        record_id: UUID | None = None,
    ) -> RecordData:
        new_id = record_id or uuid7()
        now = datetime.now(UTC)
        self.session.add(
            RecordModel(
                id=new_id,
                tenant_id=tenant_id,
                dataset_id=dataset_id,
                record_key=record_key or str(new_id),
                attributes=attributes,
                geometry=(
                    func.ST_SetSRID(func.ST_GeomFromGeoJSON(json.dumps(geometry)), 4326)
                    if geometry
                    else None
                ),
                search=func.to_tsvector("spanish", search_text) if search_text else None,
                created_version_id=version_id,
                updated_version_id=version_id,
                revision=1,
                created_by=actor_id,
                updated_by=actor_id,
                created_at=now,
                updated_at=now,
            )
        )
        await self.session.flush()
        record = await self.get(tenant_id, new_id, include_deleted=True)
        assert record is not None
        return record

    async def update_record(
        self,
        *,
        tenant_id: UUID,
        record_id: UUID,
        version_id: UUID,
        record_key: str,
        attributes: dict[str, Any],
        geometry: dict[str, Any] | None,
        search_text: str,
        actor_id: UUID,
        is_deleted: bool | None = None,
    ) -> RecordData:
        now = datetime.now(UTC)
        values: dict[str, Any] = {
            "record_key": record_key,
            "attributes": attributes,
            "geometry": (
                func.ST_SetSRID(func.ST_GeomFromGeoJSON(json.dumps(geometry)), 4326)
                if geometry
                else None
            ),
            "search": func.to_tsvector("spanish", search_text) if search_text else None,
            "updated_version_id": version_id,
            "updated_by": actor_id,
            "updated_at": now,
            "revision": RecordModel.revision + 1,
        }
        if is_deleted is not None:
            values["is_deleted"] = is_deleted
        await self.session.execute(
            update(RecordModel)
            .where(
                RecordModel.tenant_id == tenant_id,
                RecordModel.id == record_id,
            )
            .values(**values)
        )
        await self.session.flush()
        record = await self.get(tenant_id, record_id, include_deleted=True)
        assert record is not None
        return record

    async def soft_delete(
        self, *, tenant_id: UUID, record_id: UUID, version_id: UUID, actor_id: UUID
    ) -> RecordData:
        now = datetime.now(UTC)
        await self.session.execute(
            update(RecordModel)
            .where(
                RecordModel.tenant_id == tenant_id,
                RecordModel.id == record_id,
            )
            .values(
                is_deleted=True,
                updated_version_id=version_id,
                updated_by=actor_id,
                updated_at=now,
                revision=RecordModel.revision + 1,
            )
        )
        await self.session.flush()
        record = await self.get(tenant_id, record_id, include_deleted=True)
        assert record is not None
        return record

    def _base(
        self,
        tenant_id: UUID,
        dataset_id: UUID,
        *,
        include_deleted: bool = False,
    ) -> Select[Any]:
        stmt = _select_records().where(
            RecordModel.tenant_id == tenant_id,
            RecordModel.dataset_id == dataset_id,
        )
        if not include_deleted:
            stmt = stmt.where(RecordModel.is_deleted.is_(False))
        return stmt

    async def list_records(
        self,
        *,
        tenant_id: UUID,
        dataset_id: UUID,
        schema: dict[str, Any],
        filters: list[FilterSpec],
        query: str | None,
        bbox: tuple[float, float, float, float] | None,
        sort_field: str,
        direction: str,
        cursor: str | None,
        limit: int,
        include_total: bool = False,
    ) -> tuple[list[RecordData], str | None, int | None]:
        stmt = self._base(tenant_id, dataset_id)
        stmt = apply_filters(stmt, schema, filters)
        stmt = apply_search(stmt, query)
        stmt = apply_bbox(stmt, bbox)
        stmt = apply_cursor(
            stmt,
            sort_field=sort_field,
            direction=direction,
            schema=schema,
            cursor=cursor,
        )
        column = sort_expression(sort_field, schema)
        if direction == "asc":
            stmt = stmt.order_by(column.asc(), RecordModel.id.asc())
        else:
            stmt = stmt.order_by(column.desc(), RecordModel.id.desc())
        stmt = stmt.limit(limit + 1)
        rows = (await self.session.execute(stmt)).all()
        has_more = len(rows) > limit
        page = rows[:limit]
        records = [_row_to_record(row) for row in page]
        next_cursor = None
        if has_more and records:
            last = records[-1]
            next_cursor = build_cursor(row_sort_value(last, sort_field), last.id)
        total = None
        if include_total:
            count_stmt = apply_filters(
                select(func.count())
                .select_from(RecordModel)
                .where(
                    RecordModel.tenant_id == tenant_id,
                    RecordModel.dataset_id == dataset_id,
                    RecordModel.is_deleted.is_(False),
                ),
                schema,
                filters,
            )
            count_stmt = apply_search(count_stmt, query)
            count_stmt = apply_bbox(count_stmt, bbox)
            total = int((await self.session.execute(count_stmt)).scalar_one())
        return records, next_cursor, total

    async def all_for_export(
        self,
        *,
        tenant_id: UUID,
        dataset_id: UUID,
        schema: dict[str, Any],
        filters: list[FilterSpec],
        query: str | None,
        bbox: tuple[float, float, float, float] | None,
        sort_field: str,
        direction: str,
        limit: int,
    ) -> list[RecordData]:
        stmt = self._base(tenant_id, dataset_id)
        stmt = apply_filters(stmt, schema, filters)
        stmt = apply_search(stmt, query)
        stmt = apply_bbox(stmt, bbox)
        column = sort_expression(sort_field, schema)
        stmt = stmt.order_by(column.asc() if direction == "asc" else column.desc())
        rows = (await self.session.execute(stmt.limit(limit))).all()
        return [_row_to_record(row) for row in rows]


class RevisionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(
        self,
        *,
        tenant_id: UUID,
        dataset_id: UUID,
        record_id: UUID,
        version_id: UUID | None,
        operation: str,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
        actor_id: UUID | None,
        actor_label: str | None,
    ) -> None:
        self.session.add(
            RecordRevisionModel(
                tenant_id=tenant_id,
                dataset_id=dataset_id,
                record_id=record_id,
                version_id=version_id,
                operation=operation,
                before=before,
                after=after,
                actor_id=actor_id,
                actor_label=actor_label,
            )
        )
        await self.session.flush()

    async def list_for_record(
        self,
        *,
        tenant_id: UUID,
        record_id: UUID,
        limit: int = 50,
        before_id: int | None = None,
    ) -> list[RevisionData]:
        stmt = select(RecordRevisionModel).where(
            RecordRevisionModel.tenant_id == tenant_id,
            RecordRevisionModel.record_id == record_id,
        )
        if before_id is not None:
            stmt = stmt.where(RecordRevisionModel.id < before_id)
        rows = (
            await self.session.scalars(stmt.order_by(RecordRevisionModel.id.desc()).limit(limit))
        ).all()
        return [
            RevisionData(
                id=row.id,
                record_id=row.record_id,
                operation=row.operation,
                before=row.before,
                after=row.after,
                actor_label=row.actor_label,
                version_id=row.version_id,
                created_at=row.created_at,
            )
            for row in rows
        ]
