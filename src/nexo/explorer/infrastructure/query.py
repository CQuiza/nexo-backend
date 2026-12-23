from __future__ import annotations

from itertools import pairwise
from typing import Any
from uuid import UUID

from sqlalchemy import Float, Text, cast, func, select
from sqlalchemy.dialects.postgresql import array as pg_array
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select
from sqlalchemy.types import UserDefinedType

from nexo.explorer.domain.spec import MAX_CATEGORICAL_DISTINCT, ValueRef
from nexo.records.infrastructure.models import RecordModel
from nexo.records.infrastructure.query import (
    FilterSpec,
    apply_filters,
    attribute_column,
)
from nexo.shared.domain.errors import ValidationError


class _Geography(UserDefinedType[Any]):
    cache_ok = True

    def get_col_spec(self, **kw: Any) -> str:
        return "geography"


def value_expression(ref: ValueRef, schema_fields: dict[str, dict[str, Any]]) -> Any:
    """Expresión SQL numérica para un campo o indicador derivado."""
    if ref.kind is None:
        return attribute_column(schema_fields[str(ref.field)])
    a = cast(attribute_column(schema_fields[str(ref.a)]), Float)
    if ref.kind == "diff":
        b = cast(attribute_column(schema_fields[str(ref.b)]), Float)
        return a - b
    if ref.kind in {"ratio", "per_capita"}:
        b = cast(attribute_column(schema_fields[str(ref.b)]), Float)
        return a / func.nullif(b, 0.0)
    # per_area: m² geodésicos
    area = func.ST_Area(cast(RecordModel.geometry, _Geography()), True)
    return a / func.nullif(area, 0.0)


def _base(
    columns: list[Any],
    *,
    tenant_id: UUID,
    dataset_id: UUID,
    schema: dict[str, Any],
    specs: list[FilterSpec],
) -> Select[Any]:
    stmt = select(*columns).where(
        RecordModel.tenant_id == tenant_id,
        RecordModel.dataset_id == dataset_id,
        RecordModel.is_deleted.is_(False),
    )
    if specs:
        stmt = apply_filters(stmt, schema, specs)
    return stmt


async def count_records(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    dataset_id: UUID,
    schema: dict[str, Any],
    specs: list[FilterSpec],
) -> int:
    stmt = _base(
        [func.count()],
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        schema=schema,
        specs=specs,
    )
    return int(await session.scalar(stmt) or 0)


async def numeric_overview(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    dataset_id: UUID,
    schema: dict[str, Any],
    expression: Any,
    specs: list[FilterSpec],
) -> dict[str, Any]:
    column = expression
    stmt = _base(
        [
            func.count().label("total"),
            func.count(column).label("non_null"),
            func.min(column).label("min_value"),
            func.max(column).label("max_value"),
            func.avg(column).label("mean_value"),
            func.stddev_pop(column).label("stddev_value"),
        ],
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        schema=schema,
        specs=specs,
    )
    row = (await session.execute(stmt)).one()
    return {
        "total": int(row.total or 0),
        "non_null": int(row.non_null or 0),
        "min": float(row.min_value) if row.min_value is not None else None,
        "max": float(row.max_value) if row.max_value is not None else None,
        "mean": float(row.mean_value) if row.mean_value is not None else None,
        "stddev": float(row.stddev_value) if row.stddev_value is not None else None,
    }


async def quantile_values(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    dataset_id: UUID,
    schema: dict[str, Any],
    expression: Any,
    specs: list[FilterSpec],
    fractions: list[float],
) -> list[float]:
    fractions_expr = pg_array([float(item) for item in fractions], type_=Float)
    stmt = _base(
        [func.percentile_cont(fractions_expr).within_group(expression)],
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        schema=schema,
        specs=specs,
    )
    value = await session.scalar(stmt)
    if value is None:
        return []
    return [float(item) for item in value if item is not None]


def class_condition(expression: Any, breaks: list[float], index: int) -> Any:
    if not breaks:
        return expression.is_not(None)
    if index == 0:
        return expression < breaks[0]
    if index >= len(breaks):
        return expression >= breaks[-1]
    return (expression >= breaks[index - 1]) & (expression < breaks[index])


async def count_classes(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    dataset_id: UUID,
    schema: dict[str, Any],
    expression: Any,
    specs: list[FilterSpec],
    breaks: list[float],
) -> list[int]:
    if not breaks:
        columns: list[Any] = [func.count(expression)]
    else:
        columns = [func.count().filter(expression < breaks[0])]
        for lower, upper in pairwise(breaks):
            columns.append(func.count().filter(expression >= lower, expression < upper))
        columns.append(func.count().filter(expression >= breaks[-1]))
    stmt = _base(
        columns,
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        schema=schema,
        specs=specs,
    )
    row = (await session.execute(stmt)).one()
    return [int(value or 0) for value in row]


async def bivariate_matrix(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    dataset_id: UUID,
    schema: dict[str, Any],
    expressions: tuple[Any, Any],
    breaks_x: list[float],
    breaks_y: list[float],
    specs: list[FilterSpec],
) -> list[int]:
    x_expr, y_expr = expressions
    classes_x = len(breaks_x) + 1
    classes_y = len(breaks_y) + 1
    columns: list[Any] = []
    for iy in range(classes_y):
        y_cond = class_condition(y_expr, breaks_y, iy)
        for ix in range(classes_x):
            x_cond = class_condition(x_expr, breaks_x, ix)
            columns.append(func.count().filter(x_cond, y_cond))
    stmt = _base(
        columns,
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        schema=schema,
        specs=specs,
    )
    row = (await session.execute(stmt)).one()
    return [int(value or 0) for value in row]


async def histogram_counts(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    dataset_id: UUID,
    schema: dict[str, Any],
    expression: Any,
    specs: list[FilterSpec],
    minimum: float,
    maximum: float,
    bins: int,
) -> list[int]:
    if bins <= 0:
        return []
    span = maximum - minimum
    if span <= 0:
        stmt = _base(
            [func.count(expression)],
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            schema=schema,
            specs=specs,
        )
        count = int(await session.scalar(stmt) or 0)
        return [count] + [0] * (bins - 1)
    columns: list[Any] = []
    for index in range(bins):
        lower = minimum + span * index / bins
        if index == bins - 1:
            condition = expression >= lower
        else:
            upper = minimum + span * (index + 1) / bins
            condition = (expression >= lower) & (expression < upper)
        columns.append(func.count().filter(condition))
    stmt = _base(
        columns,
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        schema=schema,
        specs=specs,
    )
    row = (await session.execute(stmt)).one()
    return [int(value or 0) for value in row]


async def fetch_values(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    dataset_id: UUID,
    schema: dict[str, Any],
    expression: Any,
    specs: list[FilterSpec],
    limit: int | None = None,
) -> list[float]:
    stmt = (
        _base(
            [expression],
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            schema=schema,
            specs=specs,
        )
        .where(expression.is_not(None))
        .order_by(func.md5(cast(RecordModel.id, Text)))
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = await session.scalars(stmt)
    return [float(value) for value in rows if value is not None]


async def categorical_counts(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    dataset_id: UUID,
    schema: dict[str, Any],
    field: dict[str, Any],
    specs: list[FilterSpec],
) -> tuple[list[tuple[str, int]], int]:
    """Devuelve [(valor, conteo)] por conteo descendente y el total de nulos."""
    column = attribute_column(field)
    stmt = (
        _base(
            [column.label("value"), func.count().label("count")],
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            schema=schema,
            specs=specs,
        )
        .where(column.is_not(None))
        .group_by(column)
        .order_by(func.count().desc(), column.asc())
        .limit(MAX_CATEGORICAL_DISTINCT + 1)
    )
    rows = (await session.execute(stmt)).all()
    if len(rows) > MAX_CATEGORICAL_DISTINCT:
        raise ValidationError(
            f"El campo tiene más de {MAX_CATEGORICAL_DISTINCT} valores distintos; "
            "elige un campo con menos categorías."
        )
    counts: list[tuple[str, int]] = []
    for value, count in rows:
        label = ("true" if value else "false") if isinstance(value, bool) else str(value)
        counts.append((label, int(count or 0)))

    null_stmt = _base(
        [func.count()],
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        schema=schema,
        specs=specs,
    ).where(column.is_(None))
    nulls = int(await session.scalar(null_stmt) or 0)
    return counts, nulls
