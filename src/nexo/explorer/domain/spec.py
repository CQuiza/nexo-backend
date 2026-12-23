from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise
from typing import Any, TypeGuard
from uuid import UUID

from nexo.explorer.domain import palettes

SPEC_VERSION = 1
KINDS = (
    "categorical",
    "graduated",
    "bivariate",
    "proportional",
    "color_size",
    "heatmap",
)
METHODS = ("equal", "quantile", "jenks", "stddev", "manual", "continuous")
CLASSIFICATION_METHODS = ("equal", "quantile", "jenks", "stddev", "manual")
DERIVED_KINDS = ("ratio", "diff", "per_area", "per_capita")
SOURCE_OPS = ("count", "sum", "avg", "min", "max")
NUMERIC_TYPES = frozenset({"integer", "number"})
CATEGORICAL_TYPES = frozenset({"string", "text", "select", "boolean"})
MAX_FILTERS = 10
MAX_CLASSES = 10
MIN_CLASSES = 2
HISTOGRAM_BINS = 20
MAX_CATEGORICAL_DISTINCT = 100
MAX_SPEC_BYTES = 4096
MAX_DATASETS = 8
DEFAULT_SIZE_PX = (4, 18)

_ALLOWED_KEYS = frozenset(
    {
        "v",
        "kind",
        "field",
        "field_x",
        "field_y",
        "size_field",
        "method",
        "classes",
        "breaks",
        "breaks_x",
        "breaks_y",
        "palette",
        "size",
        "opacity",
        "filters",
        "source",
        "invert",
    }
)


class SpecError(ValueError):
    """Error de validación de la spec temática (se traduce a 422)."""


@dataclass(frozen=True)
class ValueRef:
    field: str | None = None
    kind: str | None = None
    a: str | None = None
    b: str | None = None

    def to_json(self) -> str | dict[str, Any]:
        if self.kind is None:
            return str(self.field)
        payload: dict[str, Any] = {"k": self.kind, "a": self.a}
        if self.b is not None:
            payload["b"] = self.b
        return payload

    def canonical(self) -> str:
        if self.kind is None:
            return str(self.field)
        if self.b is not None:
            return f"{self.kind}({self.a},{self.b})"
        return f"{self.kind}({self.a})"


@dataclass(frozen=True)
class SourceSpec:
    dataset_id: str
    op: str
    field: str | None = None
    filters: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"dataset_id": self.dataset_id, "op": self.op}
        if self.field is not None:
            payload["field"] = self.field
        if self.filters:
            payload["filters"] = list(self.filters)
        return payload


@dataclass(frozen=True)
class ThematicSpec:
    kind: str
    field: ValueRef | None = None
    field_x: ValueRef | None = None
    field_y: ValueRef | None = None
    size_field: ValueRef | None = None
    method: str | None = None
    classes: int | None = None
    breaks: tuple[float, ...] | None = None
    breaks_x: tuple[float, ...] | None = None
    breaks_y: tuple[float, ...] | None = None
    palette: str = palettes.DEFAULT_SEQUENTIAL
    size: tuple[int, int] | None = None
    opacity: float = 0.8
    filters: tuple[str, ...] = ()
    source: SourceSpec | None = None
    invert: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"v": SPEC_VERSION, "kind": self.kind}
        if self.field is not None:
            payload["field"] = self.field.to_json()
        if self.field_x is not None:
            payload["field_x"] = self.field_x.to_json()
        if self.field_y is not None:
            payload["field_y"] = self.field_y.to_json()
        if self.size_field is not None:
            payload["size_field"] = self.size_field.to_json()
        if self.method is not None:
            payload["method"] = self.method
        if self.classes is not None:
            payload["classes"] = self.classes
        if self.breaks is not None:
            payload["breaks"] = list(self.breaks)
        if self.breaks_x is not None:
            payload["breaks_x"] = list(self.breaks_x)
        if self.breaks_y is not None:
            payload["breaks_y"] = list(self.breaks_y)
        if self.size is not None:
            payload["size"] = {"min_px": self.size[0], "max_px": self.size[1]}
        payload["palette"] = self.palette
        if self.source is not None:
            payload["source"] = self.source.to_json()
        if self.invert:
            payload["invert"] = True
        payload["opacity"] = self.opacity
        payload["filters"] = list(self.filters)
        return payload

    def canonical(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))


def value_slots(spec: ThematicSpec) -> list[tuple[str, ValueRef]]:
    slots: list[tuple[str, ValueRef]] = []
    if spec.field is not None:
        slots.append(("field", spec.field))
    if spec.field_x is not None:
        slots.append(("field_x", spec.field_x))
    if spec.field_y is not None:
        slots.append(("field_y", spec.field_y))
    if spec.size_field is not None:
        slots.append(("size_field", spec.size_field))
    return slots


def _is_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def field_role(field_type: str) -> str | None:
    if field_type in NUMERIC_TYPES:
        return "numeric"
    if field_type in CATEGORICAL_TYPES:
        return "categorical"
    return None


def parse_value_ref(
    raw: object,
    field_types: dict[str, str],
    *,
    allow_derived: bool = True,
    required_role: str | None = None,
) -> ValueRef:
    if isinstance(raw, str):
        if not raw:
            raise SpecError("La spec requiere un campo.")
        if raw not in field_types:
            raise SpecError(f"El campo '{raw}' no existe o no se puede tematizar.")
        role = field_role(field_types[raw])
        if required_role == "numeric" and role != "numeric":
            raise SpecError("El mapa graduado requiere un campo numérico.")
        if required_role == "categorical" and role != "categorical":
            raise SpecError(
                "El mapa categórico requiere un campo de tipo texto, lista o booleano."
            )
        return ValueRef(field=raw)

    if not isinstance(raw, dict):
        raise SpecError("El campo debe ser un nombre o un indicador derivado.")
    if not allow_derived:
        raise SpecError("Este tipo de mapa no admite indicadores derivados.")
    unknown = set(raw) - {"k", "a", "b"}
    if unknown:
        raise SpecError(
            f"El indicador derivado contiene claves no permitidas: {', '.join(sorted(unknown))}."
        )
    kind = raw.get("k")
    if kind not in DERIVED_KINDS:
        raise SpecError("Indicador derivado no soportado.")
    a = raw.get("a")
    b = raw.get("b")
    if not isinstance(a, str) or not a:
        raise SpecError("El indicador derivado requiere el campo 'a'.")
    if a not in field_types or field_role(field_types[a]) != "numeric":
        raise SpecError(f"El campo '{a}' no existe o no es numérico.")
    if kind == "per_area":
        if b is not None:
            raise SpecError("El indicador per_area solo admite el campo 'a'.")
    else:
        if not isinstance(b, str) or not b:
            raise SpecError(f"El indicador {kind} requiere el campo 'b'.")
        if b not in field_types or field_role(field_types[b]) != "numeric":
            raise SpecError(f"El campo '{b}' no existe o no es numérico.")
        if kind in {"ratio", "diff", "per_capita"} and a == b:
            raise SpecError("El indicador derivado requiere operandos distintos.")
    return ValueRef(kind=str(kind), a=a, b=b if isinstance(b, str) else None)


def _parse_breaks_list(raw: object, classes: int, label: str) -> tuple[float, ...]:
    if not isinstance(raw, list) or len(raw) != classes - 1:
        raise SpecError(
            f"{label} requieren {classes - 1} valores para {classes} clases."
        )
    if not all(_is_number(item) for item in raw):
        raise SpecError(f"{label} deben ser números finitos.")
    values = [float(item) for item in raw]
    if any(left >= right for left, right in pairwise(values)):
        raise SpecError(f"{label} deben ser estrictamente crecientes.")
    return tuple(values)


def _parse_size(raw: object) -> tuple[int, int]:
    if raw is None:
        return DEFAULT_SIZE_PX
    if not isinstance(raw, dict):
        raise SpecError("El tamaño de símbolo debe ser un objeto {min_px, max_px}.")
    unknown = set(raw) - {"min_px", "max_px"}
    if unknown:
        raise SpecError("El tamaño de símbolo solo admite min_px y max_px.")
    min_px = raw.get("min_px", DEFAULT_SIZE_PX[0])
    max_px = raw.get("max_px", DEFAULT_SIZE_PX[1])
    if not _is_int(min_px) or not _is_int(max_px):
        raise SpecError("Los tamaños de símbolo deben ser enteros.")
    if not 1 <= min_px <= max_px <= 40:
        raise SpecError("Los tamaños de símbolo deben cumplir 1 <= min_px <= max_px <= 40.")
    return int(min_px), int(max_px)


def _palette_for(
    raw: dict[str, Any], *, default: str, allowed_types: set[str], label: str
) -> palettes.Palette:
    palette_id = raw.get("palette") or default
    palette = palettes.get_palette(str(palette_id))
    if palette is None or palette.type not in allowed_types:
        raise SpecError(f"La paleta '{palette_id}' no es {label} o no existe.")
    return palette


def _parse_source(raw: object) -> SourceSpec:
    if not isinstance(raw, dict):
        raise SpecError("La agregación espacial debe ser un objeto.")
    unknown = set(raw) - {"dataset_id", "op", "field", "filters"}
    if unknown:
        raise SpecError(
            f"La agregación espacial contiene claves no permitidas: {', '.join(sorted(unknown))}."
        )
    dataset_raw = raw.get("dataset_id")
    if not isinstance(dataset_raw, str) or not dataset_raw:
        raise SpecError("La agregación espacial requiere un dataset_id.")
    try:
        dataset_id = str(UUID(dataset_raw))
    except ValueError as exc:
        raise SpecError("El dataset_id de la agregación no es válido.") from exc
    op = raw.get("op")
    if op not in SOURCE_OPS:
        raise SpecError("Operación de agregación no soportada.")
    field = raw.get("field")
    if op == "count":
        if field is not None:
            raise SpecError("La operación count no admite campo.")
        field_value: str | None = None
    else:
        if not isinstance(field, str) or not field:
            raise SpecError(f"La operación {op} requiere un campo numérico.")
        field_value = field
    filters_raw = raw.get("filters", [])
    if filters_raw is None:
        filters_raw = []
    if (
        not isinstance(filters_raw, list)
        or not all(isinstance(item, str) for item in filters_raw)
    ):
        raise SpecError("Los filtros de la agregación deben ser una lista de textos.")
    if len(filters_raw) > MAX_FILTERS:
        raise SpecError(f"Máximo {MAX_FILTERS} filtros por consulta.")
    return SourceSpec(
        dataset_id=dataset_id,
        op=str(op),
        field=field_value,
        filters=tuple(sorted(set(filters_raw))),
    )


def parse_spec(
    raw: object,
    *,
    field_types: dict[str, str],
    schema: dict[str, Any],
    parse_filters: Callable[[list[str] | None, dict[str, Any]], list[Any]],
    geometry_role: str | None = None,
) -> ThematicSpec:
    """Valida y normaliza una spec temática v1 (fase 3)."""
    if not isinstance(raw, dict):
        raise SpecError("La spec temática debe ser un objeto.")
    unknown = set(raw) - _ALLOWED_KEYS
    if unknown:
        raise SpecError(f"La spec contiene claves no permitidas: {', '.join(sorted(unknown))}.")
    version = raw.get("v")
    if not _is_int(version) or version != SPEC_VERSION:
        raise SpecError("Versión de spec temática no soportada.")

    kind = raw.get("kind")
    if kind not in KINDS:
        raise SpecError("Tipo de mapa temático no soportado.")
    if raw.get("source") is not None and kind != "graduated":
        raise SpecError("Solo el mapa graduado admite agregación espacial.")
    invert_raw = raw.get("invert")
    if invert_raw is not None and not isinstance(invert_raw, bool):
        raise SpecError("El campo invert debe ser booleano.")
    if invert_raw is not None and kind not in {
        "graduated",
        "proportional",
        "color_size",
        "heatmap",
    }:
        raise SpecError(
            "La inversión de gradiente solo aplica a graduated, proportional, "
            "color_size o heatmap."
        )
    invert = bool(invert_raw)

    opacity_raw = raw.get("opacity", 0.8)
    if not _is_number(opacity_raw) or not 0.1 <= float(opacity_raw) <= 1.0:
        raise SpecError("La opacidad debe estar entre 0.1 y 1.")
    opacity = float(opacity_raw)

    filters_raw = raw.get("filters", [])
    if filters_raw is None:
        filters_raw = []
    if (
        not isinstance(filters_raw, list)
        or not all(isinstance(item, str) for item in filters_raw)
    ):
        raise SpecError("Los filtros deben ser una lista de textos field:op:value.")
    if len(filters_raw) > MAX_FILTERS:
        raise SpecError(f"Máximo {MAX_FILTERS} filtros por consulta.")
    if filters_raw:
        try:
            parse_filters(filters_raw, schema)
        except Exception as exc:  # se normaliza al error de dominio de la spec
            raise SpecError(str(exc)) from exc
    filters = tuple(sorted(set(filters_raw)))

    if kind == "categorical":
        if any(
            raw.get(key) is not None
            for key in ("method", "classes", "breaks", "size", "field_x", "field_y", "size_field")
        ):
            raise SpecError("El mapa categórico no admite método, clases ni cortes.")
        field = parse_value_ref(
            raw.get("field"),
            field_types,
            allow_derived=False,
            required_role="categorical",
        )
        palette = _palette_for(
            raw,
            default=palettes.DEFAULT_CATEGORICAL,
            allowed_types={"categorical"},
            label="categórica",
        )
        return ThematicSpec(
            kind=kind, field=field, palette=palette.id, opacity=opacity, filters=filters
        )

    if (
        kind in {"proportional", "color_size", "heatmap"}
        and geometry_role is not None
        and geometry_role != "point"
    ):
        raise SpecError("Este tipo de mapa temático solo aplica a capas de puntos.")

    if kind == "graduated":
        for key in ("field_x", "field_y", "size_field", "size", "breaks_x", "breaks_y"):
            if raw.get(key) is not None:
                raise SpecError("El mapa graduado no admite esa combinación de campos.")
        source = _parse_source(raw.get("source")) if raw.get("source") is not None else None
        if source is not None:
            if raw.get("field") is not None:
                raise SpecError(
                    "La agregación espacial no admite field en el nivel superior."
                )
            if geometry_role is not None and geometry_role != "polygon":
                raise SpecError("La agregación espacial requiere una capa de polígonos.")
            grad_field: ValueRef | None = None
        else:
            grad_field = parse_value_ref(
                raw.get("field"), field_types, required_role="numeric"
            )
        method = raw.get("method")
        method = "quantile" if method is None else method
        if method not in METHODS:
            raise SpecError("Método de clasificación no soportado.")
        palette = _palette_for(
            raw,
            default=palettes.DEFAULT_SEQUENTIAL,
            allowed_types={"sequential", "diverging"},
            label="secuencial/divergente",
        )
        if method == "continuous":
            if raw.get("breaks") is not None:
                raise SpecError("La clasificación continua no admite cortes manuales.")
            classes_raw = raw.get("classes")
            if classes_raw is not None and (
                not _is_int(classes_raw) or not MIN_CLASSES <= classes_raw <= MAX_CLASSES
            ):
                raise SpecError(
                    f"El número de clases debe estar entre {MIN_CLASSES} y {MAX_CLASSES}."
                )
            return ThematicSpec(
                kind=kind,
                field=grad_field,
                method=method,
                palette=palette.id,
                opacity=opacity,
                filters=filters,
                source=source,
                invert=invert,
            )
        grad_classes = _parse_classes(raw.get("classes"))
        grad_breaks: tuple[float, ...] | None = None
        if method == "manual":
            grad_breaks = _parse_breaks_list(
                raw.get("breaks"), grad_classes, "Los cortes manuales"
            )
        elif raw.get("breaks") is not None:
            raise SpecError("Solo el método manual admite cortes definidos por el usuario.")
        return ThematicSpec(
            kind=kind,
            field=grad_field,
            method=method,
            classes=grad_classes,
            breaks=grad_breaks,
            palette=palette.id,
            opacity=opacity,
            filters=filters,
            source=source,
            invert=invert,
        )

    if kind == "bivariate":
        for key in ("field", "size_field", "size"):
            if raw.get(key) is not None:
                raise SpecError("El mapa bivariado no admite field, size_field ni size.")
        field_x = parse_value_ref(raw.get("field_x"), field_types, required_role="numeric")
        field_y = parse_value_ref(raw.get("field_y"), field_types, required_role="numeric")
        if field_x.canonical() == field_y.canonical():
            raise SpecError("El mapa bivariado requiere dos variables distintas.")
        method = raw.get("method")
        method = "quantile" if method is None else method
        if method not in CLASSIFICATION_METHODS:
            raise SpecError("Método de clasificación no soportado para bivariado.")
        palette = _palette_for(
            raw,
            default="biv:blue_red",
            allowed_types={"bivariate"},
            label="bivariada",
        )
        palette_size = palette.size or 3
        biv_classes_raw = raw.get("classes")
        biv_classes = palette_size if biv_classes_raw is None else biv_classes_raw
        if not _is_int(biv_classes) or not MIN_CLASSES <= biv_classes <= 5:
            raise SpecError("El número de clases bivariadas debe estar entre 2 y 5.")
        if biv_classes != palette_size:
            raise SpecError(
                f"La paleta bivariada '{palette.id}' requiere {palette_size} clases."
            )
        biv_breaks_x: tuple[float, ...] | None = None
        biv_breaks_y: tuple[float, ...] | None = None
        if method == "manual":
            biv_breaks_x = _parse_breaks_list(
                raw.get("breaks_x"), biv_classes, "Los cortes X"
            )
            biv_breaks_y = _parse_breaks_list(
                raw.get("breaks_y"), biv_classes, "Los cortes Y"
            )
        elif raw.get("breaks_x") is not None or raw.get("breaks_y") is not None:
            raise SpecError("Solo el método manual admite cortes definidos por el usuario.")
        return ThematicSpec(
            kind=kind,
            field_x=field_x,
            field_y=field_y,
            method=method,
            classes=biv_classes,
            breaks_x=biv_breaks_x,
            breaks_y=biv_breaks_y,
            palette=palette.id,
            opacity=opacity,
            filters=filters,
        )

    if kind == "proportional":
        for key in ("method", "classes", "breaks", "field_x", "field_y", "size_field"):
            if raw.get(key) is not None:
                raise SpecError("El mapa proporcional no admite esa combinación de campos.")
        field = parse_value_ref(raw.get("field"), field_types, required_role="numeric")
        palette = _palette_for(
            raw,
            default=palettes.DEFAULT_SEQUENTIAL,
            allowed_types={"sequential", "diverging"},
            label="secuencial/divergente",
        )
        return ThematicSpec(
            kind=kind,
            field=field,
            palette=palette.id,
            size=_parse_size(raw.get("size")),
            opacity=opacity,
            filters=filters,
            invert=invert,
        )

    if kind == "color_size":
        for key in ("field_x", "field_y", "breaks_x", "breaks_y"):
            if raw.get(key) is not None:
                raise SpecError("El mapa color+tamaño no admite esa combinación de campos.")
        field = parse_value_ref(raw.get("field"), field_types, required_role="numeric")
        size_field = parse_value_ref(
            raw.get("size_field"), field_types, required_role="numeric"
        )
        if field.canonical() == size_field.canonical():
            raise SpecError("Color y tamaño deben usar variables distintas.")
        method = raw.get("method")
        method = "quantile" if method is None else method
        if method not in METHODS:
            raise SpecError("Método de clasificación no soportado.")
        palette = _palette_for(
            raw,
            default=palettes.DEFAULT_SEQUENTIAL,
            allowed_types={"sequential", "diverging"},
            label="secuencial/divergente",
        )
        cs_classes: int | None = None
        cs_breaks: tuple[float, ...] | None = None
        if method == "continuous":
            if raw.get("breaks") is not None:
                raise SpecError("La clasificación continua no admite cortes manuales.")
        else:
            cs_classes = _parse_classes(raw.get("classes"))
            if method == "manual":
                cs_breaks = _parse_breaks_list(
                    raw.get("breaks"), cs_classes, "Los cortes manuales"
                )
            elif raw.get("breaks") is not None:
                raise SpecError("Solo el método manual admite cortes definidos por el usuario.")
        return ThematicSpec(
            kind=kind,
            field=field,
            size_field=size_field,
            method=method,
            classes=cs_classes,
            breaks=cs_breaks,
            palette=palette.id,
            size=_parse_size(raw.get("size")),
            opacity=opacity,
            filters=filters,
            invert=invert,
        )

    # heatmap
    for key in ("method", "classes", "breaks", "field_x", "field_y", "size_field", "size"):
        if raw.get(key) is not None:
            raise SpecError("El mapa de calor no admite clasificación ni símbolos.")
    heat_field: ValueRef | None = (
        parse_value_ref(raw.get("field"), field_types, required_role="numeric")
        if raw.get("field") is not None
        else None
    )
    palette = _palette_for(
        raw, default="heat:default", allowed_types={"heat"}, label="de calor"
    )
    return ThematicSpec(
        kind=kind,
        field=heat_field,
        palette=palette.id,
        opacity=opacity,
        filters=filters,
        invert=invert,
    )


def _parse_classes(raw: object) -> int:
    if raw is None:
        return 5
    if not _is_int(raw) or not MIN_CLASSES <= raw <= MAX_CLASSES:
        raise SpecError(f"El número de clases debe estar entre {MIN_CLASSES} y {MAX_CLASSES}.")
    return raw



def encode_spec_token(raw: object) -> str:
    import base64

    payload = raw.to_dict() if isinstance(raw, ThematicSpec) else raw
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(encoded).decode("ascii").rstrip("=")


def decode_spec_token(token: str) -> Any:
    import base64
    import binascii

    if not isinstance(token, str) or not token:
        raise SpecError("La spec temática es obligatoria.")
    padded = token + "=" * (-len(token) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (binascii.Error, ValueError) as exc:
        raise SpecError("La spec temática no es un base64url válido.") from exc
    if len(decoded) > MAX_SPEC_BYTES:
        raise SpecError("La spec temática excede el tamaño permitido.")
    try:
        return json.loads(decoded.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SpecError("La spec temática no contiene JSON válido.") from exc
