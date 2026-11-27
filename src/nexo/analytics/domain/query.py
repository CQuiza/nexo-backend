from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, cast, distinct, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from nexo.analytics.domain.config import (
    MAX_GROUP_ROWS,
    MAX_TABLE_ROWS,
    WidgetConfig,
    analytics_fields,
    analytics_schema,
)
from nexo.records.infrastructure.models import RecordModel
from nexo.records.infrastructure.query import (
    FilterSpec,
    apply_filters,
    attribute_column,
    parse_filters,
)
from nexo.shared.domain.errors import ValidationError


@dataclass
class WidgetResult:
    data: list[dict[str, Any]]
    value: Any
    columns: list[str]
    rows: list[dict[str, Any]]
    total: int | None
    dataset_version_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "data": self.data,
            "value": self.value,
            "columns": self.columns,
            "rows": self.rows,
            "total": self.total,
            "dataset_version_id": self.dataset_version_id,
        }


def _json_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _metric(config: WidgetConfig, fields: dict[str, dict[str, Any]]) -> Any:
    if config.aggregation == "count":
        return func.count()
    if config.field is None:
        raise ValidationError("La agregación requiere un campo.")
    column = attribute_column(fields[config.field])
    if config.aggregation == "count_distinct":
        return func.count(distinct(column))
    if config.aggregation == "sum":
        return func.sum(column)
    if config.aggregation == "avg":
        return func.avg(column)
    if config.aggregation == "min":
        return func.min(column)
    if config.aggregation == "max":
        return func.max(column)
    raise ValidationError("Agregación no soportada.")


def _base(
    *,
    tenant_id: UUID,
    dataset_id: UUID,
    schema: dict[str, Any],
    config: WidgetConfig,
) -> tuple[Select[Any], dict[str, dict[str, Any]]]:
    fields = analytics_fields(schema)
    specs: list[FilterSpec] = parse_filters(list(config.filters), analytics_schema(schema))
    stmt = select().where(
        RecordModel.tenant_id == tenant_id,
        RecordModel.dataset_id == dataset_id,
        RecordModel.is_deleted.is_(False),
    )
    stmt = apply_filters(stmt, analytics_schema(schema), specs)
    return stmt, fields


async def run_widget_query(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    dataset_id: UUID,
    schema: dict[str, Any],
    widget_type: str,
    config: WidgetConfig,
    version_id: UUID,
) -> WidgetResult:
    await session.execute(text("SET LOCAL statement_timeout = '5000ms'"))
    stmt, fields = _base(tenant_id=tenant_id, dataset_id=dataset_id, schema=schema, config=config)
    if widget_type == "table":
        return await _run_table(
            session,
            stmt,
            config=config,
            fields=fields,
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            schema=schema,
            version_id=version_id,
        )
    metric = _metric(config, fields).label("value")
    if config.group_by is None:
        row = (await session.execute(stmt.add_columns(metric))).first()
        value = _json_value(row.value) if row else 0
        return WidgetResult(
            data=[],
            value=value,
            columns=[],
            rows=[],
            total=None,
            dataset_version_id=str(version_id),
        )

    group = fields[config.group_by]
    group_column = attribute_column(group)
    if config.bucket:
        label = func.date_trunc(config.bucket, cast(group_column, DateTime)).label("label")
    else:
        label = group_column.label("label")
    grouped = (
        stmt.add_columns(label, metric).group_by(label).limit(min(config.limit, MAX_GROUP_ROWS))
    )
    if config.sort in {"label_asc", "label_desc"}:
        grouped = grouped.order_by(label.asc() if config.sort == "label_asc" else label.desc())
    else:
        grouped = grouped.order_by(metric.desc() if config.sort == "value_desc" else metric.asc())
    rows = (await session.execute(grouped)).all()
    data = [{"label": _json_value(row.label), "value": _json_value(row.value)} for row in rows]
    return WidgetResult(
        data=data,
        value=None,
        columns=[],
        rows=[],
        total=len(data),
        dataset_version_id=str(version_id),
    )


async def _run_table(
    session: AsyncSession,
    stmt: Select[Any],
    *,
    config: WidgetConfig,
    fields: dict[str, dict[str, Any]],
    tenant_id: UUID,
    dataset_id: UUID,
    schema: dict[str, Any],
    version_id: UUID,
) -> WidgetResult:
    del tenant_id, dataset_id, schema
    columns = [str(column) for column in config.columns]
    selected = [
        attribute_column(fields[column]).label(column) for column in columns if column in fields
    ]
    if not selected:
        raise ValidationError("La tabla no tiene columnas válidas.")
    rows_stmt = (
        stmt.add_columns(*selected)
        .order_by(RecordModel.updated_at.desc(), RecordModel.id.desc())
        .limit(min(config.limit, MAX_TABLE_ROWS))
    )
    rows = (await session.execute(rows_stmt)).all()
    data = [{column: _json_value(getattr(row, column, None)) for column in columns} for row in rows]
    count_stmt = stmt.add_columns(func.count().label("total"))
    total_row = (await session.execute(count_stmt)).first()
    total = int(total_row.total) if total_row else 0
    return WidgetResult(
        data=[],
        value=None,
        columns=columns,
        rows=data,
        total=total,
        dataset_version_id=str(version_id),
    )
