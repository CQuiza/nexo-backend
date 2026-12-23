from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from nexo.records.infrastructure.query import parse_filters
from nexo.shared.domain.errors import ValidationError

WIDGET_TYPES = frozenset({"kpi", "bar", "line", "pie", "table", "map"})
AGGREGATIONS = frozenset({"count", "count_distinct", "sum", "avg", "min", "max"})
NUMERIC_AGGREGATIONS = frozenset({"sum", "avg"})
BUCKETS = frozenset({"day", "week", "month"})
SORTS = frozenset({"value_desc", "value_asc", "label_asc", "label_desc"})
PUBLIC_EXCLUDED_TYPES = frozenset({"geo", "file"})
MAX_GROUP_ROWS = 50
MAX_TABLE_ROWS = 200
MAX_TABLE_COLUMNS = 8


@dataclass(frozen=True)
class WidgetConfig:
    aggregation: str = "count"
    field: str | None = None
    group_by: str | None = None
    bucket: str | None = None
    filters: tuple[str, ...] = ()
    limit: int = 20
    sort: str = "value_desc"
    columns: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "aggregation": self.aggregation,
            "field": self.field,
            "group_by": self.group_by,
            "bucket": self.bucket,
            "filters": list(self.filters),
            "limit": self.limit,
            "sort": self.sort,
            "columns": list(self.columns),
        }


def analytics_fields(schema: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(field["name"]): field
        for field in schema.get("fields", [])
        if field.get("is_public")
        and (field.get("masking") or "none") == "none"
        and field.get("type") not in PUBLIC_EXCLUDED_TYPES
    }


def analytics_schema(schema: dict[str, Any]) -> dict[str, Any]:
    allowed = analytics_fields(schema)
    return {
        **schema,
        "fields": [field for field in schema.get("fields", []) if str(field["name"]) in allowed],
    }


def validate_widget_config(
    widget_type: str, raw: dict[str, Any], schema: dict[str, Any]
) -> WidgetConfig:
    if widget_type not in WIDGET_TYPES:
        raise ValidationError("Tipo de widget no soportado.")
    if not isinstance(raw, dict):
        raise ValidationError("La configuración del widget debe ser un objeto.")
    allowed = analytics_fields(schema)
    aggregation = str(raw.get("aggregation") or "count")
    if aggregation not in AGGREGATIONS:
        raise ValidationError("Agregación no permitida.")
    field = raw.get("field")
    group_by = raw.get("group_by")
    bucket = raw.get("bucket")
    sort = str(raw.get("sort") or ("label_asc" if widget_type == "line" else "value_desc"))
    if sort not in SORTS:
        raise ValidationError("Orden no permitido.")
    filters = raw.get("filters") or []
    if not isinstance(filters, list) or not all(isinstance(item, str) for item in filters):
        raise ValidationError("Los filtros deben ser una lista de textos field:op:value.")
    columns = raw.get("columns") or []
    if not isinstance(columns, list) or not all(isinstance(item, str) for item in columns):
        raise ValidationError("Las columnas deben ser una lista de campos.")

    if field is not None:
        field = str(field)
        definition = allowed.get(field)
        if definition is None:
            raise ValidationError(f"El campo '{field}' no es público o no existe.")
        field_type = str(definition.get("type"))
        if aggregation in NUMERIC_AGGREGATIONS and field_type not in {"integer", "number"}:
            raise ValidationError("sum y avg requieren un campo numérico.")
        if aggregation in {"min", "max"} and field_type not in {
            "integer",
            "number",
            "date",
            "datetime",
        }:
            raise ValidationError("min y max requieren un campo numérico o temporal.")
    elif aggregation != "count":
        raise ValidationError(f"La agregación '{aggregation}' requiere un campo.")

    if group_by is not None:
        group_by = str(group_by)
        if group_by not in allowed:
            raise ValidationError(f"El campo de agrupación '{group_by}' no es público.")
        group_type = str(allowed[group_by].get("type"))
        if group_type in {"multiselect", "file", "relation"}:
            raise ValidationError("Ese campo no se puede usar para agrupar.")
        if bucket is not None:
            if str(bucket) not in BUCKETS:
                raise ValidationError("El bucket debe ser day, week o month.")
            if group_type not in {"date", "datetime"}:
                raise ValidationError("El bucket solo aplica a campos de fecha.")
    elif bucket is not None:
        raise ValidationError("El bucket requiere un campo de agrupación.")

    if widget_type in {"kpi", "table"}:
        group_by = None
        bucket = None

    if widget_type in {"bar", "line", "pie"} and group_by is None:
        raise ValidationError("Este widget requiere un campo de agrupación.")
    if widget_type == "line" and group_by is not None:
        definition = allowed[group_by]
        if definition.get("type") not in {"date", "datetime"}:
            raise ValidationError("La línea requiere una fecha en el eje X.")

    if widget_type == "table":
        if not columns:
            columns = list(allowed)[:5]
        if len(columns) > MAX_TABLE_COLUMNS:
            raise ValidationError(f"Máximo {MAX_TABLE_COLUMNS} columnas por tabla.")
        for column in columns:
            if str(column) not in allowed:
                raise ValidationError(f"La columna '{column}' no es pública o no existe.")
    else:
        columns = []

    default_limit = (
        MAX_TABLE_ROWS if widget_type == "table" else (8 if widget_type == "pie" else 20)
    )
    try:
        limit = int(raw.get("limit") or default_limit)
    except (TypeError, ValueError) as exc:
        raise ValidationError("El límite debe ser un número.") from exc
    maximum = MAX_TABLE_ROWS if widget_type == "table" else MAX_GROUP_ROWS
    if limit < 1 or limit > maximum:
        raise ValidationError(f"El límite debe estar entre 1 y {maximum}.")

    parse_filters(filters, analytics_schema(schema))
    return WidgetConfig(
        aggregation=aggregation,
        field=field,
        group_by=group_by,
        bucket=str(bucket) if bucket is not None else None,
        filters=tuple(filters),
        limit=limit,
        sort=sort,
        columns=tuple(str(column) for column in columns),
    )


def with_filters(config: WidgetConfig, filters: list[str]) -> WidgetConfig:
    if not filters:
        return config
    return replace(config, filters=tuple(dict.fromkeys([*config.filters, *filters])))
