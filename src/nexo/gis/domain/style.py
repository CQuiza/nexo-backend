from __future__ import annotations

from typing import Any

from nexo.catalog.domain.models import Dataset, DatasetField, DatasetVersion

DEFAULT_COLOR = "#1f8a70"


def geo_field(fields: list[DatasetField]) -> DatasetField | None:
    return next((field for field in fields if field.type == "geo"), None)


def public_fields(fields: list[DatasetField]) -> list[DatasetField]:
    return [field for field in fields if field.is_public]


def tile_fields(fields: list[DatasetField]) -> list[DatasetField]:
    return [
        field for field in public_fields(fields) if field.type != "geo" and field.masking == "none"
    ]


def public_schema(schema: dict[str, Any]) -> dict[str, Any]:
    return {
        **schema,
        "fields": [
            field
            for field in schema.get("fields", [])
            if field.get("is_public") and (field.get("masking") or "none") == "none"
        ],
    }


def _number(value: Any, default: float, *, minimum: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number >= minimum else default


def layer_kind(role: str | None) -> str:
    if role in {"point"}:
        return "circle"
    if role in {"line"}:
        return "line"
    return "fill"


def build_style(
    *,
    dataset: Dataset,
    version: DatasetVersion,
    fields: list[DatasetField],
    tiles_url: str,
    token: str | None,
    bbox: list[float] | None = None,
) -> dict[str, Any]:
    geo = geo_field(fields)
    kind = layer_kind(geo.geo_role if geo else None)
    style = dataset.style if isinstance(dataset.style, dict) else {}
    color = str(style.get("color") or DEFAULT_COLOR)
    opacity = min(1.0, _number(style.get("opacity"), 0.8))
    label_field = style.get("label_field")
    category_colors = (
        style.get("category_colors") if isinstance(style.get("category_colors"), dict) else {}
    )
    ranges = style.get("ranges") if isinstance(style.get("ranges"), list) else []
    available = {field.name for field in tile_fields(fields)}
    category_field = style.get("category_field")
    range_field = style.get("range_field")
    if category_field not in available:
        category_field = None
    if range_field not in available:
        range_field = None
    label = next(
        (field for field in fields if field.name == label_field and field.name in available),
        None,
    )

    color_expression: Any = color
    if category_field and category_colors:
        expression: list[Any] = ["match", ["get", str(category_field)]]
        for value, value_color in category_colors.items():
            expression.extend([str(value), str(value_color)])
        expression.append(color)
        color_expression = expression
    elif ranges and range_field:
        valid_ranges = [
            item
            for item in ranges
            if isinstance(item, dict)
            and isinstance(item.get("min"), (int, float))
            and isinstance(item.get("color"), str)
        ]
        if valid_ranges:
            expression = ["step", ["to-number", ["get", range_field]], color]
            for item in sorted(valid_ranges, key=lambda entry: float(entry["min"])):
                expression.extend([float(item["min"]), str(item["color"])])
            color_expression = expression

    layers: list[dict[str, Any]] = []
    source = "nexo"
    if kind == "circle":
        layers.append(
            {
                "id": f"{dataset.slug}-points",
                "type": "circle",
                "source": source,
                "source-layer": "layer",
                "paint": {
                    "circle-color": color_expression,
                    "circle-opacity": opacity,
                    "circle-radius": _number(style.get("radius"), 5.0, minimum=1.0),
                    "circle-stroke-color": "#ffffff",
                    "circle-stroke-width": 1,
                },
            }
        )
    elif kind == "line":
        layers.append(
            {
                "id": f"{dataset.slug}-line",
                "type": "line",
                "source": source,
                "source-layer": "layer",
                "paint": {
                    "line-color": color_expression,
                    "line-opacity": opacity,
                    "line-width": _number(style.get("width"), 2.0, minimum=0.5),
                },
            }
        )
    else:
        layers.append(
            {
                "id": f"{dataset.slug}-fill",
                "type": "fill",
                "source": source,
                "source-layer": "layer",
                "paint": {
                    "fill-color": color_expression,
                    "fill-opacity": opacity,
                },
            }
        )
        layers.append(
            {
                "id": f"{dataset.slug}-outline",
                "type": "line",
                "source": source,
                "source-layer": "layer",
                "paint": {"line-color": color, "line-opacity": 0.9, "line-width": 1},
            }
        )
    if label and label.is_public:
        layers.append(
            {
                "id": f"{dataset.slug}-labels",
                "type": "symbol",
                "source": source,
                "source-layer": "layer",
                "layout": {
                    "text-field": ["get", label.name],
                    "text-font": ["Open Sans Regular"],
                    "text-size": 12,
                    "text-offset": [0, 1.2],
                    "text-anchor": "top",
                },
                "paint": {
                    "text-color": "#0b1f3a",
                    "text-halo-color": "#ffffff",
                    "text-halo-width": 1,
                },
            }
        )
    legend: list[dict[str, Any]] = []
    if category_field and category_colors:
        legend = [
            {"label": str(key), "color": str(value)} for key, value in category_colors.items()
        ]
    elif range_field and ranges:
        legend = [
            {
                "label": f"{item.get('min')} - {item.get('max')}",
                "color": str(item.get("color") or color),
            }
            for item in ranges
            if isinstance(item, dict)
        ]
    else:
        legend = [{"label": dataset.name, "color": color}]
    return {
        "dataset_id": str(dataset.id),
        "name": dataset.name,
        "slug": dataset.slug,
        "version": version.version_number,
        "geometry_type": kind,
        "tiles_url": tiles_url,
        "token": token,
        "bbox": bbox,
        "layers": layers,
        "legend": legend,
        "popup_fields": [
            {
                "name": field.name,
                "label": field.label,
                "masking": "none",
            }
            for field in tile_fields(fields)
        ],
        "attribution": dataset.license or "NEXO",
        "opacity": opacity,
    }
