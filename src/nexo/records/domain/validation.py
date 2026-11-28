from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from nexo.shared.domain.geometry import geometry_dimension, schema_geometry_dimension


@dataclass(frozen=True)
class FieldIssue:
    field: str
    code: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"field": self.field, "code": self.code, "message": self.message}


def _coerce(field: dict[str, Any], value: Any) -> tuple[Any, list[FieldIssue]]:
    name = str(field["name"])
    field_type = str(field["type"])
    issues: list[FieldIssue] = []
    if value is None:
        return None, issues
    try:
        if field_type in {"string", "text", "select"}:
            text = value if isinstance(value, str) else str(value)
            return text, issues
        if field_type == "multiselect":
            if not isinstance(value, list):
                return None, [FieldIssue(name, "invalid_type", "Debe ser una lista.")]
            return [str(item) for item in value], issues
        if field_type == "integer":
            if isinstance(value, bool):
                raise ValueError
            return int(value), issues
        if field_type == "number":
            if isinstance(value, bool):
                raise ValueError
            return float(value), issues
        if field_type == "boolean":
            if isinstance(value, bool):
                return value, issues
            if isinstance(value, str) and value.lower() in {"true", "false"}:
                return value.lower() == "true", issues
            raise ValueError
        if field_type == "date":
            parsed = date.fromisoformat(str(value))
            return parsed.isoformat(), issues
        if field_type == "datetime":
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.astimezone(UTC).isoformat(), issues
        if field_type == "relation":
            return str(UUID(str(value))), issues
        if field_type in {"file", "geo"}:
            return value, issues
    except (ValueError, TypeError):
        return None, [
            FieldIssue(name, "invalid_type", f"Valor inválido para el tipo {field_type}.")
        ]
    return value, issues


def _validate_rules(
    field: dict[str, Any], value: Any, attributes: dict[str, Any]
) -> list[FieldIssue]:
    name = str(field["name"])
    rules = field.get("validation") or {}
    issues: list[FieldIssue] = []
    if value is None:
        return issues
    if field.get("type") in {"integer", "number"}:
        if isinstance(rules.get("min"), (int, float)) and value < rules["min"]:
            issues.append(FieldIssue(name, "min", f"Debe ser mayor o igual a {rules['min']}."))
        if isinstance(rules.get("max"), (int, float)) and value > rules["max"]:
            issues.append(FieldIssue(name, "max", f"Debe ser menor o igual a {rules['max']}."))
        for key, operator in (("min_field", "min"), ("max_field", "max")):
            reference = rules.get(key)
            if reference:
                other = attributes.get(str(reference))
                if isinstance(other, (int, float)):
                    if operator == "min" and value < other:
                        issues.append(
                            FieldIssue(name, key, f"Debe ser mayor o igual a '{reference}'.")
                        )
                    if operator == "max" and value > other:
                        issues.append(
                            FieldIssue(name, key, f"Debe ser menor o igual a '{reference}'.")
                        )
    if isinstance(value, str):
        if isinstance(rules.get("min_length"), int) and len(value) < rules["min_length"]:
            issues.append(
                FieldIssue(name, "min_length", f"Mínimo {rules['min_length']} caracteres.")
            )
        if isinstance(rules.get("max_length"), int) and len(value) > rules["max_length"]:
            issues.append(
                FieldIssue(name, "max_length", f"Máximo {rules['max_length']} caracteres.")
            )
        if rules.get("regex"):
            try:
                if not re.search(str(rules["regex"]), value):
                    issues.append(FieldIssue(name, "regex", "El valor no cumple el formato."))
            except re.error:
                pass
        if rules.get("enum") and value not in {str(item) for item in rules["enum"]}:
            issues.append(FieldIssue(name, "enum", "El valor no está permitido."))
        if field.get("type") == "date" and rules.get("date_min") and value < str(rules["date_min"]):
            issues.append(FieldIssue(name, "date_min", "La fecha es anterior al mínimo."))
        if field.get("type") == "date" and rules.get("date_max") and value > str(rules["date_max"]):
            issues.append(FieldIssue(name, "date_max", "La fecha supera el máximo."))
    return issues


def _required_if(field: dict[str, Any], attributes: dict[str, Any]) -> bool:
    rules = field.get("validation") or {}
    condition = rules.get("required_if")
    if not isinstance(condition, dict):
        return False
    other = attributes.get(str(condition.get("field")))
    if "equals" in condition:
        return other == condition["equals"]
    return other not in (None, "", [], {})


def validate_record(
    schema: dict[str, Any],
    attributes: dict[str, Any],
    *,
    geometry: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[FieldIssue]]:
    issues: list[FieldIssue] = []
    normalized: dict[str, Any] = {}
    fields = schema.get("fields", [])
    known = {str(field["name"]) for field in fields}
    for key in attributes:
        if key not in known:
            issues.append(
                FieldIssue(str(key), "unknown_field", "El campo no existe en el esquema.")
            )

    geo_field = next((field for field in fields if field.get("type") == "geo"), None)
    for field in fields:
        name = str(field["name"])
        field_type = str(field["type"])
        if field_type == "geo":
            if field.get("required") and geometry is None:
                issues.append(FieldIssue(name, "required", "La geometría es obligatoria."))
            continue
        present = name in attributes and attributes[name] not in (None, "")
        if not present:
            if field.get("required") or _required_if(field, attributes):
                issues.append(FieldIssue(name, "required", "Este campo es obligatorio."))
            continue
        value, coercion = _coerce(field, attributes[name])
        issues.extend(coercion)
        if coercion:
            continue
        if field_type == "select":
            options = {
                str(option.get("value") if isinstance(option, dict) else option)
                for option in field.get("options") or []
            }
            if options and value not in options:
                issues.append(FieldIssue(name, "option", "El valor no está entre las opciones."))
        if field_type == "multiselect":
            options = {
                str(option.get("value") if isinstance(option, dict) else option)
                for option in field.get("options") or []
            }
            invalid = [item for item in value if options and item not in options]
            if invalid:
                issues.append(
                    FieldIssue(name, "option", f"Opciones inválidas: {', '.join(invalid)}.")
                )
        issues.extend(_validate_rules(field, value, attributes))
        normalized[name] = value

    if geometry is not None:
        if geo_field is None:
            issues.append(
                FieldIssue("geometry", "unexpected", "El dataset no tiene campo geometría.")
            )
        else:
            expected = schema_geometry_dimension(schema)
            actual = geometry_dimension(geometry)
            if actual and actual != expected:
                issues.append(
                    FieldIssue(
                        str(geo_field["name"]),
                        "geometry_dimension",
                        f"El esquema espera geometría {expected}D y el dato tiene {actual}D.",
                    )
                )
    return normalized, issues


def record_key(schema: dict[str, Any], attributes: dict[str, Any]) -> str:
    unique_key = [str(item) for item in schema.get("unique_key", [])]
    if not unique_key:
        return ""
    values = [attributes.get(name) for name in unique_key]
    canonical = json.dumps(values, sort_keys=True, separators=(",", ":"), default=str)
    if len(canonical) <= 512:
        return canonical
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def search_text(schema: dict[str, Any], attributes: dict[str, Any]) -> str:
    parts: list[str] = []
    for field in schema.get("fields", []):
        if not field.get("searchable"):
            continue
        value = attributes.get(str(field["name"]))
        if value is None or value == "":
            continue
        if isinstance(value, list):
            parts.extend(str(item) for item in value)
        else:
            parts.append(str(value))
    return " ".join(parts)


def mask_public_record(schema: dict[str, Any], attributes: dict[str, Any]) -> dict[str, Any]:
    from nexo.catalog.domain.schema import public_record

    return public_record(attributes, schema)
