from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from typing import Any


@dataclass(frozen=True)
class Palette:
    id: str
    label: str
    type: str  # sequential | diverging | categorical | bivariate | heat
    stops: tuple[tuple[float, str], ...] = ()
    size: int | None = None

    def to_catalog_entry(self) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "id": self.id,
            "label": self.label,
            "type": self.type,
        }
        if self.type in {"categorical", "bivariate"}:
            entry["colors"] = [color for _offset, color in self.stops]
        else:
            entry["stops"] = [{"offset": offset, "color": color} for offset, color in self.stops]
        if self.size is not None:
            entry["size"] = self.size
        return entry


def _ramp(colors: list[str]) -> tuple[tuple[float, str], ...]:
    if len(colors) == 1:
        return ((0.0, colors[0]),)
    return tuple((index / (len(colors) - 1), color) for index, color in enumerate(colors))


def _palette(
    id: str, label: str, kind: str, colors: list[str], *, size: int | None = None
) -> Palette:
    return Palette(id=id, label=label, type=kind, stops=_ramp(colors), size=size)


_BIVARIATE_BLUE_RED = [
    "#e8e8e8",
    "#ace4e4",
    "#5ac8c8",
    "#dfb0d6",
    "#a5add3",
    "#5698b9",
    "#be64ac",
    "#8c62aa",
    "#3b4994",
]


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    clean = value.lstrip("#")
    return int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16)


def _rgb_to_hex(red: int, green: int, blue: int) -> str:
    return f"#{red:02x}{green:02x}{blue:02x}"


def _lerp_hex(start: str, end: str, factor: float) -> str:
    sr, sg, sb = _hex_to_rgb(start)
    er, eg, eb = _hex_to_rgb(end)
    return _rgb_to_hex(
        round(sr + (er - sr) * factor),
        round(sg + (eg - sg) * factor),
        round(sb + (eb - sb) * factor),
    )


def _bivariate_grid(size: int) -> list[str]:
    """Matriz bilineal de 4 esquinas; orden iy (y) externo, ix (x) interno."""
    low_low = "#e8e8e8"
    high_x_low_y = "#5ac8c8"
    low_x_high_y = "#be64ac"
    high_both = "#3b4994"
    colors: list[str] = []
    for iy in range(size):
        ty = iy / (size - 1) if size > 1 else 0.0
        left = _lerp_hex(low_low, low_x_high_y, ty)
        right = _lerp_hex(high_x_low_y, high_both, ty)
        for ix in range(size):
            tx = ix / (size - 1) if size > 1 else 0.0
            colors.append(_lerp_hex(left, right, tx))
    return colors


PALETTES: tuple[Palette, ...] = (
    _palette(
        "seq:blues",
        "Azules",
        "sequential",
        [
            "#f7fbff",
            "#deebf7",
            "#c6dbef",
            "#9ecae1",
            "#6baed6",
            "#4292c6",
            "#2171b5",
            "#08519c",
            "#08306b",
        ],
    ),
    _palette(
        "seq:greens",
        "Verdes",
        "sequential",
        [
            "#f7fcf5",
            "#e5f5e0",
            "#c7e9c0",
            "#a1d99b",
            "#74c476",
            "#41ab5d",
            "#238b45",
            "#006d2c",
            "#00441b",
        ],
    ),
    _palette(
        "seq:oranges",
        "Naranjas",
        "sequential",
        [
            "#fff5eb",
            "#fee6ce",
            "#fdd0a2",
            "#fdae6b",
            "#fd8d3c",
            "#f16913",
            "#d94801",
            "#a63603",
            "#7f2704",
        ],
    ),
    _palette(
        "seq:purples",
        "Morados",
        "sequential",
        [
            "#fcfbfd",
            "#efedf5",
            "#dadaeb",
            "#bcbddc",
            "#9e9ac8",
            "#807dba",
            "#6a51a3",
            "#54278f",
            "#3f007d",
        ],
    ),
    _palette(
        "seq:reds",
        "Rojos",
        "sequential",
        [
            "#fff5f0",
            "#fee0d2",
            "#fcbba1",
            "#fc9272",
            "#fb6a4a",
            "#ef3b2c",
            "#cb181d",
            "#a50f15",
            "#67000d",
        ],
    ),
    _palette(
        "seq:viridis",
        "Viridis",
        "sequential",
        [
            "#440154",
            "#482878",
            "#3e4989",
            "#31688e",
            "#26828e",
            "#1f9e89",
            "#35b779",
            "#6ece58",
            "#b5de2b",
            "#fde725",
        ],
    ),
    _palette(
        "div:rdylbu",
        "Rojo-Amarillo-Azul",
        "diverging",
        [
            "#b2182b",
            "#d6604d",
            "#f4a582",
            "#fddbc7",
            "#f7f7f7",
            "#d1e5f0",
            "#92c5de",
            "#4393c3",
            "#2166ac",
        ],
    ),
    _palette(
        "div:brbg",
        "Marrón-Azul verdoso",
        "diverging",
        ["#a6611a", "#dfc27d", "#f5f5f5", "#80cdc1", "#018571"],
    ),
    _palette(
        "cat:default",
        "Categórica",
        "categorical",
        [
            "#4B6688",
            "#A9803A",
            "#2E7D6B",
            "#9A4B2F",
            "#6B5B95",
            "#B8912F",
            "#3F7CAC",
            "#5D8C6B",
            "#7A5195",
            "#8A6D3B",
        ],
    ),
    _palette(
        "biv:blue_red",
        "Bivariada Azul-Rojo (3x3)",
        "bivariate",
        _BIVARIATE_BLUE_RED,
        size=3,
    ),
    _palette(
        "biv:blue_red_4",
        "Bivariada Azul-Rojo (4x4)",
        "bivariate",
        _bivariate_grid(4),
        size=4,
    ),
    _palette(
        "heat:default",
        "Calor",
        "heat",
        ["#000004", "#420a68", "#932667", "#dd513a", "#fca50a", "#fcffa4"],
    ),
)

PALETTES_BY_ID: dict[str, Palette] = {palette.id: palette for palette in PALETTES}

DEFAULT_SEQUENTIAL = "seq:blues"
DEFAULT_CATEGORICAL = "cat:default"
DEFAULT_BIVARIATE = "biv:blue_red"
DEFAULT_HEAT = "heat:default"


def get_palette(palette_id: str) -> Palette | None:
    return PALETTES_BY_ID.get(palette_id)


def palette_catalog() -> list[dict[str, Any]]:
    return [palette.to_catalog_entry() for palette in PALETTES]


def palette_colors(palette: Palette) -> list[str]:
    return [color for _offset, color in palette.stops]


def color_at(palette: Palette, offset: float) -> str:
    """Interpola la paleta en un offset [0, 1]."""
    clamped = max(0.0, min(1.0, offset))
    stops = palette.stops
    if not stops:
        return "#9ca3af"
    if clamped <= stops[0][0]:
        return stops[0][1]
    for (left_offset, left_color), (right_offset, right_color) in pairwise(stops):
        if left_offset <= clamped <= right_offset:
            span = right_offset - left_offset
            factor = 0.0 if span == 0 else (clamped - left_offset) / span
            return _lerp_hex(left_color, right_color, factor)
    return stops[-1][1]


def sample_colors(palette: Palette, count: int, *, invert: bool = False) -> list[str]:
    """Devuelve `count` colores representativos de la paleta."""
    if count <= 0:
        return []
    if palette.type == "categorical":
        colors = palette_colors(palette)
        return [colors[index % len(colors)] for index in range(count)]
    if count == 1:
        return [color_at(palette, 0.5)]
    colors = [color_at(palette, index / (count - 1)) for index in range(count)]
    return list(reversed(colors)) if invert else colors


def palette_stops(palette: Palette, *, invert: bool = False) -> list[dict[str, Any]]:
    stops = [
        {"offset": 1.0 - offset if invert else offset, "color": color}
        for offset, color in palette.stops
    ]
    return sorted(stops, key=lambda item: item["offset"])
