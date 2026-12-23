from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import Date, DateTime, Float, cast, func, select
from sqlalchemy.orm import aliased

from nexo.explorer.domain.spec import SourceSpec
from nexo.records.infrastructure.models import RecordModel
from nexo.records.infrastructure.query import (
    FilterSpec,
    attribute_column,
    field_defs,
)


def _source_filter_conditions(
    schema: dict[str, Any],
    specs: list[FilterSpec],
    src: Any,
) -> list[Any]:
    definitions = field_defs(schema)
    conditions: list[Any] = []
    for spec in specs:
        field = definitions.get(spec.field)
        if field is None:
            continue
        column = attribute_column(field)
        if field.get("type") == "date":
            column = cast(column, Date)
        elif field.get("type") == "datetime":
            column = cast(column, DateTime(timezone=True))
        raw = src.attributes[spec.field]
        value = spec.value
        if spec.op == "eq":
            conditions.append(column == value)
        elif spec.op == "neq":
            conditions.append(column != value)
        elif spec.op == "gt":
            conditions.append(column > value)
        elif spec.op == "gte":
            conditions.append(column >= value)
        elif spec.op == "lt":
            conditions.append(column < value)
        elif spec.op == "lte":
            conditions.append(column <= value)
        elif spec.op == "in":
            conditions.append(column.in_(value))
        elif spec.op == "between":
            conditions.append(column.between(value[0], value[1]))
        elif spec.op == "contains":
            if field.get("type") == "multiselect":
                conditions.append(raw.contains([value]))
            else:
                conditions.append(column.ilike(f"%{value}%"))
        elif spec.op == "is_null":
            conditions.append(
                raw.astext.is_(None) if value else raw.astext.is_not(None)
            )
    return conditions


def aggregate_expression(
    *,
    tenant_id: UUID,
    source: SourceSpec,
    schema: dict[str, Any],
    field_def: dict[str, Any] | None,
    specs: list[FilterSpec],
) -> Any:
    """Subconsulta escalar correlacionada al polígono destino (RecordModel.geometry)."""
    src = aliased(RecordModel, name="agg_src")
    conditions: list[Any] = [
        src.tenant_id == tenant_id,
        src.dataset_id == UUID(source.dataset_id),
        src.is_deleted.is_(False),
        src.geometry.is_not(None),
        func.ST_Intersects(RecordModel.geometry, src.geometry),
    ]
    conditions.extend(_source_filter_conditions(schema, specs, src))

    if source.op == "count":
        value: Any = func.count()
    else:
        if field_def is None:
            raise ValueError("La agregación requiere un campo numérico.")
        attr = cast(attribute_column(field_def), Float)
        if source.op == "sum":
            value = func.coalesce(func.sum(attr), 0.0)
        elif source.op == "avg":
            value = func.avg(attr)
        elif source.op == "min":
            value = func.min(attr)
        else:
            value = func.max(attr)

    statement = select(value).select_from(src).where(*conditions).correlate_except(src)
    return statement.scalar_subquery()
