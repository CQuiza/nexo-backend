from __future__ import annotations

from typing import Any

from nexo.explorer.domain.spec import ThematicSpec, ValueRef, value_slots


def ref_label(ref: ValueRef, labels: dict[str, str]) -> str:
    if ref.kind is None:
        return labels.get(str(ref.field), str(ref.field))
    a = labels.get(str(ref.a), str(ref.a))
    b = labels.get(str(ref.b), str(ref.b)) if ref.b else None
    if ref.kind in {"ratio", "per_capita"}:
        return f"{a} / {b}"
    if ref.kind == "diff":
        return f"{a} - {b}"
    return f"{a} por m²"


def derived_refs(spec: ThematicSpec) -> list[tuple[ValueRef, str]]:
    """Indicadores derivados únicos con su nombre de propiedad MVT (__d0, __d1…)."""
    seen: set[str] = set()
    result: list[tuple[ValueRef, str]] = []
    for _slot, ref in value_slots(spec):
        if ref.kind is None:
            continue
        key = ref.canonical()
        if key in seen:
            continue
        seen.add(key)
        result.append((ref, f"__d{len(result)}"))
    return result


def resolved_fields(
    spec: ThematicSpec,
    *,
    labels: dict[str, str],
    field_types: dict[str, str],
) -> list[dict[str, Any]]:
    derived_names = {ref.canonical(): name for ref, name in derived_refs(spec)}
    entries: list[dict[str, Any]] = []
    for slot, ref in value_slots(spec):
        key = ref.canonical()
        if ref.kind is None:
            property_name = str(ref.field)
            ref_type = field_types.get(property_name, "number")
        else:
            property_name = derived_names[key]
            ref_type = "number"
        entries.append(
            {
                "slot": slot,
                "ref": key,
                "label": ref_label(ref, labels),
                "type": ref_type,
                "property": property_name,
            }
        )
    return entries
