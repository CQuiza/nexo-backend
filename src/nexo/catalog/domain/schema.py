from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from nexo.shared.domain.geometry import GEO_DIMENSIONS

FIELD_TYPES: frozenset[str] = frozenset(
    {
        "string",
        "text",
        "integer",
        "number",
        "boolean",
        "date",
        "datetime",
        "select",
        "multiselect",
        "relation",
        "geo",
        "file",
    }
)
SCALAR_TYPES: frozenset[str] = frozenset(
    {"string", "integer", "number", "boolean", "date", "datetime", "select", "relation"}
)
MASKINGS: frozenset[str] = frozenset({"none", "redact", "partial", "hash"})
GEO_ROLES: frozenset[str] = frozenset({"point", "line", "polygon", "multipolygon"})
UPSERT_MODES: frozenset[str] = frozenset({"insert_only", "upsert"})
VALIDATION_KEYS: frozenset[str] = frozenset(
    {
        "min",
        "max",
        "min_length",
        "max_length",
        "regex",
        "enum",
        "date_min",
        "date_max",
        "required_if",
        "min_field",
        "max_field",
    }
)
RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "id",
        "tenant_id",
        "dataset_id",
        "version_id",
        "record_key",
        "attributes",
        "geometry",
        "search",
        "created_at",
        "updated_at",
        "deleted_at",
    }
)
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
DCAT_KEYS: frozenset[str] = frozenset(
    {
        "theme",
        "spatial",
        "temporal_start",
        "temporal_end",
        "frequency",
        "contact",
        "conforms_to",
        "publisher",
        "keywords",
        "license",
    }
)
DCAT_FREQUENCIES: frozenset[str] = frozenset(
    {"continual", "daily", "weekly", "monthly", "quarterly", "annual", "irregular"}
)
DCAT_DEFAULTS: dict[str, Any] = {
    "theme": "",
    "spatial": "",
    "temporal_start": None,
    "temporal_end": None,
    "frequency": "irregular",
    "contact": "",
    "conforms_to": [],
    "publisher": "",
    "keywords": [],
}
COMPATIBLE_TYPE_CHANGES: set[tuple[str, str]] = {
    ("integer", "number"),
    ("string", "text"),
    ("date", "datetime"),
    ("select", "text"),
    ("select", "string"),
}


@dataclass(frozen=True)
class ValidationIssue:
    field: str
    code: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"field": self.field, "code": self.code, "message": self.message}


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def schema_hash(schema: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(schema).encode("utf-8")).hexdigest()


def empty_schema() -> dict[str, Any]:
    return {"fields": [], "unique_key": [], "upsert_mode": "insert_only", "evolution": {}}


def field_names(schema: dict[str, Any]) -> list[str]:
    return [str(field.get("name", "")) for field in schema.get("fields", [])]


def field_map(schema: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(field["name"]): field for field in schema.get("fields", [])}


def validate_schema(
    schema: dict[str, Any], *, require_fields: bool = True
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    if not isinstance(schema, dict):
        return [ValidationIssue("schema", "invalid", "El esquema debe ser un objeto.")]
    fields = schema.get("fields")
    if not isinstance(fields, list):
        return [
            ValidationIssue("schema", "invalid", "El esquema debe incluir una lista de campos.")
        ]
    if require_fields and not fields:
        issues.append(
            ValidationIssue("fields", "empty", "El esquema debe tener al menos un campo.")
        )
    if len(fields) > 200:
        issues.append(ValidationIssue("fields", "too_many", "Máximo 200 campos por dataset."))

    seen: set[str] = set()
    geo_count = 0
    for index, field in enumerate(fields):
        path = f"fields[{index}]"
        if not isinstance(field, dict):
            issues.append(ValidationIssue(path, "invalid", "El campo debe ser un objeto."))
            continue
        name = str(field.get("name", "")).strip()
        if not name:
            issues.append(ValidationIssue(path, "missing_name", "El campo no tiene nombre."))
            continue
        if not NAME_RE.match(name):
            issues.append(
                ValidationIssue(
                    path,
                    "invalid_name",
                    "El nombre debe ser snake_case, iniciar con letra y usar minúsculas.",
                )
            )
        if name in RESERVED_NAMES:
            issues.append(
                ValidationIssue(path, "reserved_name", f"'{name}' es un nombre reservado.")
            )
        if name in seen:
            issues.append(
                ValidationIssue(path, "duplicate_name", f"El campo '{name}' está repetido.")
            )
        seen.add(name)

        field_type = str(field.get("type", ""))
        if field_type not in FIELD_TYPES:
            issues.append(
                ValidationIssue(path, "invalid_type", f"Tipo de campo desconocido: {field_type}.")
            )
            continue
        if field_type == "geo":
            geo_count += 1
            if str(field.get("geo_role") or "") not in GEO_ROLES:
                issues.append(
                    ValidationIssue(
                        path, "invalid_geo_role", "Un campo geo requiere geo_role válido."
                    )
                )
            dimension = str(field.get("dimension") or "2d").lower()
            if dimension not in GEO_DIMENSIONS:
                issues.append(
                    ValidationIssue(
                        path,
                        "invalid_geo_dimension",
                        "La dimensión de un campo geo debe ser 2d o 3d.",
                    )
                )
        elif field.get("dimension") not in (None, ""):
            issues.append(
                ValidationIssue(
                    path,
                    "unexpected_geo_dimension",
                    "Solo un campo geo puede definir dimensión.",
                )
            )

        is_public = bool(field.get("is_public", False))
        masking = str(field.get("masking") or "none")
        if masking not in MASKINGS:
            issues.append(
                ValidationIssue(path, "invalid_masking", f"Masking desconocido: {masking}.")
            )
        if not is_public and masking != "none":
            issues.append(
                ValidationIssue(
                    path,
                    "masking_on_private",
                    "Solo los campos públicos pueden definir masking.",
                )
            )

        if field_type in {"select", "multiselect"}:
            options = field.get("options") or []
            values: list[str] = []
            if not isinstance(options, list) or not options:
                issues.append(
                    ValidationIssue(
                        path, "missing_options", "Select y multiselect requieren opciones."
                    )
                )
            else:
                for option in options:
                    value = str(option.get("value") if isinstance(option, dict) else option)
                    if not value:
                        issues.append(
                            ValidationIssue(path, "invalid_option", "Cada opción debe tener valor.")
                        )
                    if value in values:
                        issues.append(
                            ValidationIssue(path, "duplicate_option", f"Opción repetida: {value}.")
                        )
                    values.append(value)
            default = field.get("default")
            if default not in (None, "") and values and str(default) not in values:
                issues.append(
                    ValidationIssue(
                        path, "invalid_default", "El valor por defecto no está en opciones."
                    )
                )

        validation = field.get("validation") or {}
        if not isinstance(validation, dict):
            issues.append(
                ValidationIssue(path, "invalid_validation", "validation debe ser objeto.")
            )
        else:
            unknown = set(validation) - VALIDATION_KEYS
            if unknown:
                issues.append(
                    ValidationIssue(
                        path,
                        "unknown_rule",
                        f"Reglas desconocidas: {', '.join(sorted(unknown))}.",
                    )
                )
            regex = validation.get("regex")
            if regex:
                try:
                    re.compile(str(regex))
                except re.error:
                    issues.append(
                        ValidationIssue(path, "invalid_regex", "La expresión regular no compila.")
                    )
            for key in ("min", "max"):
                rule_value = validation.get(key)
                if rule_value is not None and not isinstance(rule_value, (int, float)):
                    issues.append(
                        ValidationIssue(path, "invalid_rule", f"'{key}' debe ser numérico.")
                    )
            for key in ("min_length", "max_length"):
                limit_value = validation.get(key)
                if limit_value is not None and (
                    not isinstance(limit_value, int) or limit_value < 0
                ):
                    issues.append(
                        ValidationIssue(
                            path, "invalid_rule", f"'{key}' debe ser entero no negativo."
                        )
                    )
            if (
                isinstance(validation.get("min_length"), int)
                and isinstance(validation.get("max_length"), int)
                and validation["min_length"] > validation["max_length"]
            ):
                issues.append(
                    ValidationIssue(path, "invalid_rule", "min_length no puede superar max_length.")
                )
            required_if = validation.get("required_if")
            if required_if is not None and not (
                isinstance(required_if, dict) and "field" in required_if
            ):
                issues.append(
                    ValidationIssue(path, "invalid_rule", "required_if requiere {field, equals}.")
                )
            for key in ("min_field", "max_field"):
                reference = validation.get(key)
                if reference is not None and str(reference) not in seen:
                    issues.append(
                        ValidationIssue(
                            path,
                            "unknown_reference",
                            f"'{key}' apunta a un campo inexistente o posterior.",
                        )
                    )

        relation = field.get("relation")
        if field_type == "relation":
            if not isinstance(relation, dict) or not relation.get("dataset_id"):
                issues.append(
                    ValidationIssue(
                        path, "missing_relation", "El campo relación requiere dataset_id."
                    )
                )
            elif not str(relation.get("display_field") or "").strip():
                issues.append(
                    ValidationIssue(path, "missing_display", "La relación requiere display_field.")
                )
        elif relation is not None:
            issues.append(
                ValidationIssue(
                    path, "unexpected_relation", "Solo los campos relation usan relation."
                )
            )

        geo_role = field.get("geo_role")
        if field_type != "geo" and geo_role is not None:
            issues.append(
                ValidationIssue(path, "unexpected_geo", "geo_role solo aplica a campos geo.")
            )

    if geo_count > 1:
        issues.append(
            ValidationIssue("fields", "multiple_geo", "Solo se permite un campo de geometría.")
        )

    unique_key = schema.get("unique_key")
    if unique_key is None:
        unique_key = []
    if not isinstance(unique_key, list):
        issues.append(ValidationIssue("unique_key", "invalid", "unique_key debe ser una lista."))
        unique_key = []
    else:
        unique_key = [str(item) for item in unique_key]
        if len(set(unique_key)) != len(unique_key):
            issues.append(
                ValidationIssue("unique_key", "duplicate", "La clave tiene campos repetidos.")
            )
        for name in unique_key:
            field = next((item for item in fields if str(item.get("name")) == name), None)
            if field is None:
                issues.append(
                    ValidationIssue(
                        "unique_key", "unknown_field", f"'{name}' no existe en el esquema."
                    )
                )
                continue
            if str(field.get("type")) not in SCALAR_TYPES:
                issues.append(
                    ValidationIssue(
                        "unique_key",
                        "invalid_type",
                        f"'{name}' no puede ser parte de la clave por su tipo.",
                    )
                )
            if not field.get("required", False):
                issues.append(
                    ValidationIssue(
                        "unique_key", "optional", f"'{name}' debe ser requerido para ser clave."
                    )
                )

    upsert_mode = str(schema.get("upsert_mode") or "insert_only")
    if upsert_mode not in UPSERT_MODES:
        issues.append(ValidationIssue("upsert_mode", "invalid", "Modo de upsert desconocido."))
    if upsert_mode == "upsert" and not unique_key:
        issues.append(
            ValidationIssue("upsert_mode", "missing_key", "Upsert requiere una clave única.")
        )

    evolution = schema.get("evolution") or {}
    if evolution is not None and not isinstance(evolution, dict):
        issues.append(ValidationIssue("evolution", "invalid", "evolution debe ser un objeto."))

    return issues


def validate_evolution(base: dict[str, Any] | None, new: dict[str, Any]) -> list[ValidationIssue]:
    if base is None:
        return []
    issues: list[ValidationIssue] = []
    base_fields = field_map(base)
    new_fields = field_map(new)
    evolution = new.get("evolution") or {}
    removed = {str(item) for item in evolution.get("removed_fields", [])}
    type_changes = evolution.get("type_changes") or {}

    for name, field in base_fields.items():
        if name not in new_fields:
            if name not in removed:
                issues.append(
                    ValidationIssue(
                        "evolution",
                        "removed_without_strategy",
                        f"Eliminar '{name}' exige declararlo en evolution.removed_fields.",
                    )
                )
            continue
        new_field = new_fields[name]
        old_type = str(field.get("type"))
        new_type = str(new_field.get("type"))
        if old_type != new_type:
            if (old_type, new_type) not in COMPATIBLE_TYPE_CHANGES:
                issues.append(
                    ValidationIssue(
                        "evolution",
                        "incompatible_type",
                        f"Cambiar '{name}' de {old_type} a {new_type} no es compatible; "
                        "crea un campo nuevo y migra.",
                    )
                )
            elif name not in type_changes:
                issues.append(
                    ValidationIssue(
                        "evolution",
                        "type_change_not_declared",
                        f"Declara el cambio de tipo de '{name}' en evolution.type_changes.",
                    )
                )
    for name, field in new_fields.items():
        if name in base_fields:
            continue
        if field.get("required") and field.get("default") in (None, ""):
            issues.append(
                ValidationIssue(
                    "evolution",
                    "required_without_default",
                    f"El campo nuevo requerido '{name}' necesita un valor por defecto.",
                )
            )

    base_key = sorted(str(item) for item in base.get("unique_key", []))
    new_key = sorted(str(item) for item in new.get("unique_key", []))
    if base_key != new_key and not evolution.get("key_change_acknowledged"):
        issues.append(
            ValidationIssue(
                "evolution",
                "key_change_not_acknowledged",
                "Cambiar la clave única requiere evolution.key_change_acknowledged.",
            )
        )
    return issues


def validate_style(style: dict[str, Any] | None, schema: dict[str, Any]) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    geo_fields = [field for field in schema.get("fields", []) if field.get("type") == "geo"]
    if not style:
        return issues
    if not isinstance(style, dict):
        return [ValidationIssue("style", "invalid", "style debe ser un objeto.")]
    if not geo_fields:
        return [
            ValidationIssue("style", "not_geo", "Solo un dataset con geometría puede tener estilo.")
        ]
    names = set(field_names(schema))
    color = style.get("color")
    if color is not None and not HEX_COLOR_RE.match(str(color)):
        issues.append(ValidationIssue("style", "invalid_color", "color debe ser #RRGGBB."))
    opacity = style.get("opacity")
    if opacity is not None and not (isinstance(opacity, (int, float)) and 0 <= float(opacity) <= 1):
        issues.append(
            ValidationIssue("style", "invalid_opacity", "opacity debe estar entre 0 y 1.")
        )
    label_field = style.get("label_field")
    if label_field and str(label_field) not in names:
        issues.append(
            ValidationIssue("style", "unknown_label", f"'{label_field}' no existe en el esquema.")
        )
    category_colors = style.get("category_colors")
    if category_colors is not None:
        if not isinstance(category_colors, dict):
            issues.append(
                ValidationIssue("style", "invalid_categories", "category_colors debe ser objeto.")
            )
        else:
            for key, value in category_colors.items():
                if not HEX_COLOR_RE.match(str(value)):
                    issues.append(
                        ValidationIssue("style", "invalid_color", f"Color inválido para '{key}'.")
                    )
    ranges = style.get("ranges")
    if ranges is not None:
        if not isinstance(ranges, list):
            issues.append(ValidationIssue("style", "invalid_ranges", "ranges debe ser una lista."))
        else:
            for item in ranges:
                if not isinstance(item, dict) or "color" not in item:
                    issues.append(
                        ValidationIssue(
                            "style", "invalid_range", "Cada rango requiere min, max y color."
                        )
                    )
                elif not HEX_COLOR_RE.match(str(item["color"])):
                    issues.append(
                        ValidationIssue("style", "invalid_color", "Color de rango inválido.")
                    )
    return issues


def validate_dcat(dcat: dict[str, Any] | None) -> list[ValidationIssue]:
    if not dcat:
        return []
    if not isinstance(dcat, dict):
        return [ValidationIssue("dcat", "invalid", "dcat debe ser un objeto.")]
    issues: list[ValidationIssue] = []
    unknown = set(dcat) - DCAT_KEYS
    if unknown:
        issues.append(
            ValidationIssue(
                "dcat", "unknown_key", f"Claves DCAT desconocidas: {', '.join(sorted(unknown))}."
            )
        )
    frequency = dcat.get("frequency")
    if frequency is not None and str(frequency) not in DCAT_FREQUENCIES:
        issues.append(
            ValidationIssue("dcat", "invalid_frequency", f"Periodicidad inválida: {frequency}.")
        )
    for key in ("temporal_start", "temporal_end"):
        value = dcat.get(key)
        if value:
            try:
                datetime.fromisoformat(str(value))
            except ValueError:
                issues.append(ValidationIssue("dcat", "invalid_date", f"{key} debe ser ISO 8601."))
    start = dcat.get("temporal_start")
    end = dcat.get("temporal_end")
    if start and end and str(start) > str(end):
        issues.append(
            ValidationIssue("dcat", "invalid_range", "El inicio temporal no puede ser posterior.")
        )
    return issues


def dcat_with_defaults(dcat: dict[str, Any] | None, *, license: str | None) -> dict[str, Any]:
    merged = {**DCAT_DEFAULTS, **(dcat or {})}
    merged["license"] = license or ""
    return merged


def mask_value(masking: str, value: Any) -> Any:
    if value is None:
        return None
    if masking == "redact":
        return "***"
    if masking == "partial":
        text = str(value)
        if len(text) <= 4:
            return "***"
        return f"{text[:2]}***{text[-2:]}"
    if masking == "hash":
        return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:12]
    return value


def public_schema(schema: dict[str, Any]) -> dict[str, Any]:
    fields = []
    for field in schema.get("fields", []):
        if not field.get("is_public", False):
            continue
        fields.append(
            {
                "name": field["name"],
                "label": field.get("label") or field["name"],
                "type": field["type"],
                "masking": field.get("masking") or "none",
                "geo_role": field.get("geo_role"),
                "dimension": field.get("dimension") or "2d",
                "options": field.get("options") or [],
            }
        )
    return {"fields": fields}


def public_record(attributes: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for field in schema.get("fields", []):
        if not field.get("is_public", False):
            continue
        name = str(field["name"])
        if name in attributes:
            result[name] = mask_value(str(field.get("masking") or "none"), attributes[name])
    return result


def coerce_default(field: dict[str, Any]) -> Any:
    default = field.get("default")
    if default in (None, ""):
        return None
    field_type = field.get("type")
    try:
        if field_type == "integer":
            return int(str(default))
        if field_type == "number":
            return float(str(default))
        if field_type == "boolean":
            return str(default).strip().lower() in {"true", "1", "yes"}
        if field_type == "date":
            return date.fromisoformat(str(default)).isoformat()
        if field_type == "datetime":
            return datetime.fromisoformat(str(default)).isoformat()
    except (TypeError, ValueError):
        return default
    return default
