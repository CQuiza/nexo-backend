from __future__ import annotations

import pytest

from nexo.explorer.domain import indicators
from nexo.explorer.domain.spec import (
    SpecError,
    decode_spec_token,
    encode_spec_token,
    parse_spec,
    value_slots,
)
from nexo.records.infrastructure.query import parse_filters

SCHEMA = {
    "fields": [
        {"name": "casos", "type": "integer", "is_public": True},
        {"name": "poblacion", "type": "integer", "is_public": True},
        {"name": "categoria", "type": "select", "is_public": True},
    ]
}
FIELD_TYPES = {"casos": "integer", "poblacion": "integer", "categoria": "select"}


def parse(raw: dict, *, geometry_role: str = "polygon") -> object:
    return parse_spec(
        raw,
        field_types=FIELD_TYPES,
        schema=SCHEMA,
        parse_filters=parse_filters,
        geometry_role=geometry_role,
    )


def test_derived_value_ref_parse_and_label() -> None:
    spec = parse(
        {
            "v": 1,
            "kind": "graduated",
            "field": {"k": "ratio", "a": "casos", "b": "poblacion"},
            "method": "equal",
            "classes": 3,
        }
    )
    assert spec.to_dict()["field"] == {"k": "ratio", "a": "casos", "b": "poblacion"}
    resolved = indicators.resolved_fields(
        spec, labels={"casos": "Casos", "poblacion": "Población"}, field_types=FIELD_TYPES
    )
    assert resolved == [
        {
            "slot": "field",
            "ref": "ratio(casos,poblacion)",
            "label": "Casos / Población",
            "type": "number",
            "property": "__d0",
        }
    ]
    assert value_slots(spec)[0][1].canonical() == "ratio(casos,poblacion)"

    per_area = parse(
        {
            "v": 1,
            "kind": "graduated",
            "field": {"k": "per_area", "a": "casos"},
        }
    )
    per_area_resolved = indicators.resolved_fields(
        per_area, labels={"casos": "Casos"}, field_types=FIELD_TYPES
    )
    assert per_area_resolved[0]["label"] == "Casos por m²"


def test_derived_value_ref_validation() -> None:
    for raw, message in [
        ({"k": "ratio", "a": "casos"}, "requiere el campo 'b'"),
        ({"k": "ratio", "a": "casos", "b": "casos"}, "operandos distintos"),
        ({"k": "per_area", "a": "casos", "b": "poblacion"}, "solo admite el campo 'a'"),
        ({"k": "ratio", "a": "categoria", "b": "poblacion"}, "no es numérico"),
        ({"k": "desconocido", "a": "casos", "b": "poblacion"}, "no soportado"),
        ({"k": "ratio", "a": "casos", "b": "poblacion", "x": 1}, "no permitidas"),
    ]:
        with pytest.raises(SpecError) as error:
            parse({"v": 1, "kind": "graduated", "field": raw})
        assert message.lower() in str(error.value).lower()

    with pytest.raises(SpecError) as error:
        parse(
            {
                "v": 1,
                "kind": "categorical",
                "field": {"k": "ratio", "a": "casos", "b": "poblacion"},
            }
        )
    assert "derivados" in str(error.value).lower()


def test_bivariate_proportional_color_size_and_heatmap_specs() -> None:
    bivariate = parse(
        {
            "v": 1,
            "kind": "bivariate",
            "field_x": "casos",
            "field_y": {"k": "diff", "a": "casos", "b": "poblacion"},
            "method": "quantile",
        }
    )
    assert bivariate.classes == 3
    assert bivariate.palette == "biv:blue_red"
    assert [slot for slot, _ref in value_slots(bivariate)] == ["field_x", "field_y"]
    resolved = indicators.resolved_fields(
        bivariate, labels={"casos": "Casos", "poblacion": "Población"}, field_types=FIELD_TYPES
    )
    assert [(item["slot"], item["property"]) for item in resolved] == [
        ("field_x", "casos"),
        ("field_y", "__d0"),
    ]

    manual = parse(
        {
            "v": 1,
            "kind": "bivariate",
            "field_x": "casos",
            "field_y": "poblacion",
            "method": "manual",
            "palette": "biv:blue_red",
            "breaks_x": [15, 30],
            "breaks_y": [20, 60],
        },
        geometry_role="point",
    )
    assert manual.breaks_x == (15.0, 30.0)
    assert manual.breaks_y == (20.0, 60.0)

    with pytest.raises(SpecError) as error:
        parse(
            {
                "v": 1,
                "kind": "bivariate",
                "field_x": "casos",
                "field_y": "poblacion",
                "method": "continuous",
            }
        )
    assert "bivariado" in str(error.value)

    with pytest.raises(SpecError) as error:
        parse(
            {
                "v": 1,
                "kind": "bivariate",
                "field_x": "casos",
                "field_y": "poblacion",
                "palette": "biv:blue_red_4",
                "classes": 3,
            }
        )
    assert "requiere 4 clases" in str(error.value)

    proportional = parse(
        {
            "v": 1,
            "kind": "proportional",
            "field": {"k": "per_capita", "a": "casos", "b": "poblacion"},
            "size": {"min_px": 3, "max_px": 22},
        },
        geometry_role="point",
    )
    assert proportional.size == (3, 22)

    with pytest.raises(SpecError) as error:
        parse({"v": 1, "kind": "proportional", "field": "casos"}, geometry_role="polygon")
    assert "puntos" in str(error.value)

    color_size = parse(
        {
            "v": 1,
            "kind": "color_size",
            "field": "casos",
            "size_field": "poblacion",
            "method": "quantile",
            "classes": 4,
            "palette": "seq:greens",
        },
        geometry_role="point",
    )
    assert color_size.classes == 4
    assert [slot for slot, _ref in value_slots(color_size)] == ["field", "size_field"]

    heatmap = parse({"v": 1, "kind": "heatmap", "palette": "heat:default"}, geometry_role="point")
    assert heatmap.field is None
    weighted = parse(
        {"v": 1, "kind": "heatmap", "field": {"k": "ratio", "a": "casos", "b": "poblacion"}},
        geometry_role="point",
    )
    assert weighted.field is not None
    with pytest.raises(SpecError) as error:
        parse({"v": 1, "kind": "heatmap", "method": "quantile"}, geometry_role="point")
    assert "calor" in str(error.value)
    with pytest.raises(SpecError) as error:
        parse({"v": 1, "kind": "heatmap"}, geometry_role="polygon")
    assert "puntos" in str(error.value)


def test_spec_token_roundtrip() -> None:
    payload = {
        "v": 1,
        "kind": "graduated",
        "field": {"k": "ratio", "a": "casos", "b": "poblacion"},
        "method": "quantile",
        "classes": 5,
        "palette": "seq:blues",
        "opacity": 0.8,
        "filters": ["categoria:eq:urbano"],
    }
    token = encode_spec_token(payload)
    assert decode_spec_token(token) == payload
    with pytest.raises(SpecError):
        decode_spec_token("no-es-base64!!")
    with pytest.raises(SpecError):
        decode_spec_token("")
