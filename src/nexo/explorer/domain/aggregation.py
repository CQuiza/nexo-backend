from __future__ import annotations

from nexo.explorer.domain.spec import SOURCE_OPS, SourceSpec

_OP_LABELS = {
    "sum": "Suma de",
    "avg": "Promedio de",
    "min": "Mínimo de",
    "max": "Máximo de",
}


def aggregation_ref(source: SourceSpec) -> str:
    if source.op == "count":
        return "agg:count"
    return f"agg:{source.op}:{source.field}"


def aggregation_label(source: SourceSpec, field_label: str | None = None) -> str:
    if source.op == "count":
        return "Conteo de puntos"
    return f"{_OP_LABELS.get(source.op, source.op)} {field_label or source.field}"


__all__ = ["SOURCE_OPS", "aggregation_label", "aggregation_ref"]
