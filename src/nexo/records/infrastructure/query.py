from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, func, literal_column, or_
from sqlalchemy.sql import Select
from sqlalchemy.sql.elements import ColumnElement

from nexo.records.infrastructure.models import RecordModel
from nexo.shared.domain.errors import InvalidCursorError, ValidationError

OPERATORS = frozenset(
    {"eq", "neq", "gt", "gte", "lt", "lte", "in", "contains", "between", "is_null"}
)
NUMERIC_TYPES = {"integer", "number"}
DATE_TYPES = {"date", "datetime"}
MAX_FILTERS = 10
MAX_CURSOR_LENGTH = 2048
SYSTEM_SORTS = {"created_at", "updated_at"}


@dataclass(frozen=True)
class FilterSpec:
    field: str
    op: str
    value: Any


def field_defs(schema: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(field["name"]): field for field in schema.get("fields", [])}


def attribute_column(field: dict[str, Any]) -> ColumnElement[Any]:
    # Usa funciones LEAKPROOF con el nombre como literal para que PostgreSQL
    # reconozca los índices de expresión incluso con RLS activo. El nombre se
    # escapa; además los esquemas lo restringen a snake_case.
    name = str(field["name"]).replace("'", "''")
    field_type = str(field["type"])
    if field_type == "integer":
        return literal_column(f"nexo_attr_integer(attributes, '{name}')")
    if field_type == "number":
        return literal_column(f"nexo_attr_float(attributes, '{name}')")
    if field_type == "boolean":
        return literal_column(f"nexo_attr_boolean(attributes, '{name}')")
    return literal_column(f"nexo_attr_text(attributes, '{name}')")


def _coerce_value(field: dict[str, Any], value: str) -> Any:
    field_type = str(field["type"])
    try:
        if field_type == "integer":
            return int(value)
        if field_type == "number":
            # double precision permite que la comparación sea LEAKPROOF y el
            # índice funcione bajo RLS.
            return float(value)
        if field_type == "boolean":
            return value.lower() in {"true", "1", "yes"}
        if field_type == "date":
            return date.fromisoformat(value)
        if field_type == "datetime":
            return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError as exc:
        raise ValidationError(f"Valor inválido para el campo '{field['name']}'.") from exc
    return value


def parse_filters(raw: list[str] | None, schema: dict[str, Any]) -> list[FilterSpec]:
    if not raw:
        return []
    if len(raw) > MAX_FILTERS:
        raise ValidationError(f"Máximo {MAX_FILTERS} filtros por consulta.")
    fields = field_defs(schema)
    specs: list[FilterSpec] = []
    for item in raw:
        parts = item.split(":", 2)
        if len(parts) != 3:
            raise ValidationError(f"Filtro inválido: '{item}'. Usa field:op:value.")
        name, op, raw_value = parts
        field = fields.get(name)
        if field is None:
            raise ValidationError(f"El campo '{name}' no existe en el esquema.")
        if op not in OPERATORS:
            raise ValidationError(f"Operador no permitido: '{op}'.")
        skip_value = op == "is_null"
        if skip_value:
            value: Any = raw_value.lower() not in {"false", "0", "no"}
        elif op in {"in", "between"}:
            values = raw_value.split("|")
            if op == "between" and len(values) != 2:
                raise ValidationError("between requiere dos valores separados por '|'.")
            value = [_coerce_value(field, entry) for entry in values]
        else:
            value = _coerce_value(field, raw_value)
        if op in {"gt", "gte", "lt", "lte", "between"} and field["type"] not in (
            NUMERIC_TYPES | DATE_TYPES
        ):
            raise ValidationError(f"El operador '{op}' no aplica al campo '{name}'.")
        if op == "contains" and field["type"] not in {
            "string",
            "text",
            "select",
            "multiselect",
        }:
            raise ValidationError(f"El operador 'contains' no aplica al campo '{name}'.")
        specs.append(FilterSpec(field=name, op=op, value=value))
    return specs


def apply_filters(
    stmt: Select[Any], schema: dict[str, Any], specs: list[FilterSpec]
) -> Select[Any]:
    fields = field_defs(schema)
    for spec in specs:
        field = fields[spec.field]
        column = attribute_column(field)
        raw = RecordModel.attributes[spec.field]
        if spec.op == "eq":
            stmt = stmt.where(column == spec.value)
        elif spec.op == "neq":
            stmt = stmt.where(column != spec.value)
        elif spec.op == "gt":
            stmt = stmt.where(column > spec.value)
        elif spec.op == "gte":
            stmt = stmt.where(column >= spec.value)
        elif spec.op == "lt":
            stmt = stmt.where(column < spec.value)
        elif spec.op == "lte":
            stmt = stmt.where(column <= spec.value)
        elif spec.op == "in":
            stmt = stmt.where(column.in_(spec.value))
        elif spec.op == "between":
            stmt = stmt.where(column.between(spec.value[0], spec.value[1]))
        elif spec.op == "contains":
            if field["type"] == "multiselect":
                stmt = stmt.where(raw.contains([spec.value]))
            else:
                stmt = stmt.where(column.ilike(f"%{spec.value}%"))
        elif spec.op == "is_null":
            stmt = (
                stmt.where(raw.astext.is_(None))
                if spec.value
                else stmt.where(raw.astext.is_not(None))
            )
    return stmt


def apply_search(stmt: Select[Any], query: str | None) -> Select[Any]:
    if not query or not query.strip():
        return stmt
    tsquery = func.plainto_tsquery("spanish", query.strip())
    return stmt.where(RecordModel.search.op("@@")(tsquery))


def parse_bbox(raw: str | None) -> tuple[float, float, float, float] | None:
    if not raw:
        return None
    parts = raw.split(",")
    if len(parts) != 4:
        raise ValidationError("bbox debe ser minx,miny,maxx,maxy.")
    try:
        minx, miny, maxx, maxy = (float(value) for value in parts)
    except ValueError as exc:
        raise ValidationError("bbox contiene valores no numéricos.") from exc
    if minx >= maxx or miny >= maxy:
        raise ValidationError("bbox inválido: min debe ser menor que max.")
    if not (-180 <= minx <= 180 and -180 <= maxx <= 180):
        raise ValidationError("bbox fuera de longitud válida.")
    if not (-90 <= miny <= 90 and -90 <= maxy <= 90):
        raise ValidationError("bbox fuera de latitud válida.")
    return minx, miny, maxx, maxy


def apply_bbox(stmt: Select[Any], bbox: tuple[float, float, float, float] | None) -> Select[Any]:
    if bbox is None:
        return stmt
    minx, miny, maxx, maxy = bbox
    envelope = func.ST_MakeEnvelope(minx, miny, maxx, maxy, 4326)
    return stmt.where(func.ST_Intersects(RecordModel.geometry, envelope))


def parse_sort(raw: str | None, schema: dict[str, Any]) -> tuple[str, str]:
    if not raw:
        return "updated_at", "desc"
    field_name, _, direction = raw.partition(":")
    direction = direction.lower() or "asc"
    if direction not in {"asc", "desc"}:
        raise ValidationError("La dirección de orden debe ser asc o desc.")
    if field_name in SYSTEM_SORTS:
        return field_name, direction
    fields = field_defs(schema)
    field = fields.get(field_name)
    if field is None:
        raise ValidationError(f"El campo de orden '{field_name}' no existe.")
    if not field.get("sortable"):
        raise ValidationError(f"El campo '{field_name}' no es ordenable.")
    return field_name, direction


def sort_expression(field_name: str, schema: dict[str, Any]) -> ColumnElement[Any] | Any:
    if field_name == "created_at":
        return RecordModel.created_at
    if field_name == "updated_at":
        return RecordModel.updated_at
    return attribute_column(field_defs(schema)[field_name])


def build_cursor(value: Any, record_id: UUID) -> str:
    payload = {"v": value, "id": str(record_id)}
    return base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")


def decode_cursor(cursor: str) -> tuple[Any, UUID]:
    if len(cursor) > MAX_CURSOR_LENGTH:
        raise InvalidCursorError("Cursor inválido.")
    try:
        payload = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")))
        return payload["v"], UUID(str(payload["id"]))
    except (KeyError, ValueError, TypeError, binascii.Error, json.JSONDecodeError) as exc:
        raise InvalidCursorError("Cursor inválido.") from exc


def apply_cursor(
    stmt: Select[Any],
    *,
    sort_field: str,
    direction: str,
    schema: dict[str, Any],
    cursor: str | None,
) -> Select[Any]:
    if not cursor:
        return stmt
    raw_value, record_id = decode_cursor(cursor)
    column = sort_expression(sort_field, schema)
    field = field_defs(schema).get(sort_field)
    if field is not None and field.get("type") in {"date", "datetime"}:
        value: Any = str(raw_value)
    elif field is not None and raw_value is not None:
        value = _coerce_value(field, raw_value if isinstance(raw_value, str) else str(raw_value))
    elif sort_field in SYSTEM_SORTS and raw_value is not None:
        value = datetime.fromisoformat(str(raw_value).replace("Z", "+00:00"))
    else:
        value = raw_value
    if direction == "asc":
        return stmt.where(or_(column > value, and_(column == value, RecordModel.id > record_id)))
    return stmt.where(or_(column < value, and_(column == value, RecordModel.id < record_id)))


def row_sort_value(record: Any, sort_field: str) -> Any:
    if sort_field in SYSTEM_SORTS:
        value = getattr(record, sort_field)
        return value.astimezone(UTC).isoformat() if isinstance(value, datetime) else value
    return (record.attributes or {}).get(sort_field)
