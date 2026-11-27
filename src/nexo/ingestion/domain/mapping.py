from __future__ import annotations

import json
from difflib import SequenceMatcher
from typing import Any

from shapely import wkt
from shapely.geometry import mapping

from nexo.ingestion.domain.models import ColumnInfo, ParsedRow
from nexo.shared.domain.errors import ValidationError


def normalize_name(value: str) -> str:
    return "".join(char for char in value.lower() if char.isalnum())


def _compatible(column_type: str, field_type: str) -> bool:
    if field_type in {"string", "text", "select", "multiselect", "relation", "file"}:
        return True
    if field_type in {"integer", "number"}:
        return column_type in {"integer", "number", "string"}
    if field_type == "boolean":
        return column_type in {"boolean", "string"}
    if field_type in {"date", "datetime"}:
        return column_type in {"date", "datetime", "string"}
    if field_type == "geo":
        return column_type in {"geometry", "string"}
    return True


def suggest_mapping(columns: list[ColumnInfo], schema: dict[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    used: set[str] = set()
    for field in schema.get("fields", []):
        if field.get("type") == "geo":
            continue
        target = normalize_name(str(field["name"]))
        best: tuple[float, ColumnInfo] | None = None
        for column in columns:
            if column.name in used:
                continue
            candidate = normalize_name(column.name)
            if not candidate:
                continue
            if candidate == target:
                score = 1.0
            elif target in candidate or candidate in target:
                score = 0.9
            else:
                score = SequenceMatcher(None, target, candidate).ratio()
            if (
                score >= 0.7
                and _compatible(column.sample_type, str(field["type"]))
                and (best is None or score > best[0])
            ):
                best = (score, column)
        if best is not None:
            used.add(best[1].name)
            fields[str(field["name"])] = {
                "source": best[1].name,
                "constant": None,
                "ignore": False,
            }
        else:
            fields[str(field["name"])] = {
                "source": None,
                "constant": None,
                "ignore": False,
            }
    geo_fields = [field for field in schema.get("fields", []) if field.get("type") == "geo"]
    geometry_column = None
    if geo_fields:
        candidates = [
            column
            for column in columns
            if column.sample_type == "geometry"
            or normalize_name(column.name) in {"geometry", "geom", "wkt", "thegeom"}
        ]
        if candidates:
            geometry_column = candidates[0].name
    return {
        "fields": fields,
        "geometry": geometry_column,
        "sheet": None,
    }


def validate_mapping(mapping: dict[str, Any], schema: dict[str, Any]) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    entries = mapping.get("fields") or {}
    known = {str(field["name"]) for field in schema.get("fields", [])}
    for name in entries:
        if name not in known:
            issues.append({"field": name, "code": "unknown", "message": "Campo desconocido."})
    for field in schema.get("fields", []):
        name = str(field["name"])
        entry = entries.get(name) or {}
        if field.get("type") == "geo":
            if field.get("required") and not mapping.get("geometry") and not entry.get("source"):
                issues.append({"field": name, "code": "required", "message": "Falta la geometría."})
            continue
        if entry.get("ignore"):
            if field.get("required"):
                issues.append(
                    {
                        "field": name,
                        "code": "required",
                        "message": "Un campo requerido no puede ignorarse.",
                    }
                )
            continue
        if (
            entry.get("source") is None
            and entry.get("constant") in (None, "")
            and field.get("required")
        ):
            issues.append(
                {
                    "field": name,
                    "code": "required",
                    "message": "El campo requerido no tiene origen.",
                }
            )
    return issues


def parse_geometry(value: Any) -> dict[str, Any] | None:
    if value is None or value == "":
        return None
    if isinstance(value, dict):
        return value
    text = str(value).strip()
    if not text:
        return None
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValidationError("Geometría GeoJSON inválida.") from exc
        if isinstance(parsed, dict) and parsed.get("type") == "Feature":
            parsed = parsed.get("geometry")
        return parsed if isinstance(parsed, dict) else None
    try:
        geometry = wkt.loads(text)
    except Exception as exc:
        raise ValidationError("Geometría WKT inválida.") from exc
    if geometry.is_empty:
        return None
    return mapping(geometry)


def apply_mapping(
    row: ParsedRow, mapping: dict[str, Any], schema: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any] | None, list[dict[str, str]]]:
    attributes: dict[str, Any] = {}
    errors: list[dict[str, str]] = []
    geometry = row.geometry
    entries = mapping.get("fields") or {}
    for field in schema.get("fields", []):
        name = str(field["name"])
        entry = entries.get(name) or {}
        if entry.get("ignore"):
            continue
        source = entry.get("source")
        value: Any = None
        if entry.get("constant") not in (None, ""):
            value = entry.get("constant")
        elif source:
            if source not in row.values:
                errors.append(
                    {
                        "field": name,
                        "code": "missing_column",
                        "message": f"La columna '{source}' no existe en el archivo.",
                    }
                )
                continue
            value = row.values.get(source)
        if field.get("type") == "geo":
            if value not in (None, ""):
                try:
                    geometry = parse_geometry(value)
                except ValidationError as exc:
                    errors.append({"field": name, "code": "geometry", "message": str(exc.detail)})
            continue
        if value not in (None, ""):
            attributes[name] = value
    geometry_source = mapping.get("geometry")
    if geometry_source and geometry_source in row.values:
        try:
            parsed = parse_geometry(row.values.get(geometry_source))
            if parsed is not None:
                geometry = parsed
        except ValidationError as exc:
            errors.append({"field": "geometry", "code": "geometry", "message": str(exc.detail)})
    return attributes, geometry, errors
