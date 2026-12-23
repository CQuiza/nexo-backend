from __future__ import annotations

import math
from typing import Any

from nexo.explorer.domain.spec import SpecError, field_role, parse_spec
from nexo.gis.domain.style import public_schema
from nexo.records.infrastructure.query import parse_filters
from nexo.shared.domain.errors import ValidationError

MAP_WIDGET_VERSION = 1
BASEMAPS = ("osm", "satellite")
ASPECTS = ("auto", "4:3", "16:9")
_DEFAULT_VIEW = {"basemap": "osm", "aspect": "16:9", "legend": True, "grid_m": 500.0}
_ALLOWED_ROOT_KEYS = frozenset({"v", "theme", "view"})
_ALLOWED_VIEW_KEYS = frozenset({"bbox", "basemap", "aspect", "legend", "grid_m"})
GRID_MIN_M = 10.0
GRID_MAX_M = 100000.0


def themable_field_types(schema: dict[str, Any]) -> dict[str, str]:
    result: dict[str, str] = {}
    for field in schema.get("fields", []):
        if not isinstance(field, dict) or not field.get("is_public"):
            continue
        if str(field.get("masking") or "none") != "none":
            continue
        field_type = str(field.get("type") or "")
        if field_role(field_type) is not None:
            result[str(field["name"])] = field_type
    return result


def _is_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _validate_view(raw: object) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValidationError("La vista del widget de mapa es obligatoria.")
    unknown = set(raw) - _ALLOWED_VIEW_KEYS
    if unknown:
        raise ValidationError(
            f"La vista del widget contiene claves no permitidas: {', '.join(sorted(unknown))}."
        )
    bbox = raw.get("bbox")
    if (
        not isinstance(bbox, (list, tuple))
        or len(bbox) != 4
        or not all(_is_number(item) for item in bbox)
    ):
        raise ValidationError("La vista requiere un bbox de cuatro números.")
    minx, miny, maxx, maxy = (float(item) for item in bbox)
    if not (-180 <= minx < maxx <= 180 and -90 <= miny < maxy <= 90):
        raise ValidationError("El bbox de la vista no es válido.")
    basemap = raw.get("basemap", _DEFAULT_VIEW["basemap"])
    if basemap not in BASEMAPS:
        raise ValidationError("El mapa base debe ser osm o satellite.")
    aspect = raw.get("aspect", _DEFAULT_VIEW["aspect"])
    if aspect not in ASPECTS:
        raise ValidationError("La proporción debe ser auto, 4:3 o 16:9.")
    legend = raw.get("legend", _DEFAULT_VIEW["legend"])
    if not isinstance(legend, bool):
        raise ValidationError("El campo legend debe ser booleano.")
    if not legend:
        raise ValidationError("La leyenda es obligatoria en el widget de mapa.")
    grid_raw = raw.get("grid_m", _DEFAULT_VIEW["grid_m"])
    if (
        not _is_number(grid_raw)
        or not GRID_MIN_M <= float(grid_raw) <= GRID_MAX_M
    ):
        raise ValidationError(
            f"La distancia de grilla debe estar entre {int(GRID_MIN_M)} y "
            f"{int(GRID_MAX_M)} metros."
        )
    return {
        "bbox": [minx, miny, maxx, maxy],
        "basemap": str(basemap),
        "aspect": str(aspect),
        "legend": True,
        "grid_m": float(grid_raw),
    }


def validate_map_widget_config(
    raw: object, *, schema: dict[str, Any], geometry_role: str | None = None
) -> dict[str, Any]:
    """Valida y normaliza la configuración de un widget de mapa (fase 2)."""
    if not isinstance(raw, dict):
        raise ValidationError("La configuración del widget de mapa debe ser un objeto.")
    unknown = set(raw) - _ALLOWED_ROOT_KEYS
    if unknown:
        raise ValidationError(
            "La configuración del widget de mapa contiene claves no permitidas: "
            f"{', '.join(sorted(unknown))}."
        )
    if raw.get("v") != MAP_WIDGET_VERSION:
        raise ValidationError("Versión de configuración de mapa no soportada.")
    public = public_schema(schema)
    try:
        spec = parse_spec(
            raw.get("theme"),
            field_types=themable_field_types(schema),
            schema=public,
            parse_filters=parse_filters,
            geometry_role=geometry_role,
        )
    except SpecError as exc:
        raise ValidationError(str(exc)) from exc
    return {
        "v": MAP_WIDGET_VERSION,
        "theme": spec.to_dict(),
        "view": _validate_view(raw.get("view")),
    }
