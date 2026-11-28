from __future__ import annotations

from typing import Any

GEO_DIMENSIONS = ("2d", "3d")


def geometry_dimension(geometry: dict[str, Any] | None) -> int:
    """Devuelve 2 o 3 según la dimensión de una geometría GeoJSON.

    El parser de ingesta normaliza WKT y GeoJSON a la misma estructura, por lo
    que esta función se usa tanto en validación de datos como en publicación.
    """
    if not isinstance(geometry, dict):
        return 0
    if geometry.get("type") == "Feature":
        return geometry_dimension(geometry.get("geometry"))
    if geometry.get("type") == "GeometryCollection":
        dimensions = [
            geometry_dimension(item)
            for item in geometry.get("geometries") or []
            if isinstance(item, dict)
        ]
        return max(dimensions, default=0)
    coordinates = geometry.get("coordinates")
    if not coordinates:
        return 0
    position = coordinates
    while isinstance(position, (list, tuple)) and position and not isinstance(
        position[0], (int, float)
    ):
        position = position[0]
    if isinstance(position, (list, tuple)):
        return len(position)
    return 0


def schema_geometry_dimension(schema: dict[str, Any]) -> int:
    """Dimensión declarada por el primer campo geo del esquema."""
    field = next(
        (item for item in schema.get("fields", []) if item.get("type") == "geo"),
        None,
    )
    if not field:
        return 2
    return 3 if str(field.get("dimension") or "2d").lower() == "3d" else 2
