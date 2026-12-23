from __future__ import annotations

import pytest

from nexo.explorer.domain.spec import SpecError, parse_spec
from nexo.records.infrastructure.query import parse_filters

SCHEMA = {
    "fields": [
        {"name": "habitantes", "type": "integer", "is_public": True},
        {"name": "poblacion", "type": "integer", "is_public": True},
        {"name": "categoria", "type": "select", "is_public": True},
        {"name": "fecha", "type": "date", "is_public": True},
    ]
}
FIELD_TYPES = {
    "habitantes": "integer",
    "poblacion": "integer",
    "categoria": "select",
}


def parse(raw: dict) -> object:
    return parse_spec(
        raw,
        field_types=FIELD_TYPES,
        schema=SCHEMA,
        parse_filters=parse_filters,
    )


def test_parse_graduated_defaults() -> None:
    spec = parse({"v": 1, "kind": "graduated", "field": "habitantes"})
    assert spec.to_dict() == {
        "v": 1,
        "kind": "graduated",
        "field": "habitantes",
        "method": "quantile",
        "classes": 5,
        "palette": "seq:blues",
        "opacity": 0.8,
        "filters": [],
    }


def test_parse_categorical_and_filters() -> None:
    spec = parse(
        {
            "v": 1,
            "kind": "categorical",
            "field": "categoria",
            "palette": "cat:default",
            "filters": ["habitantes:gte:10", "categoria:eq:urbano"],
        }
    )
    payload = spec.to_dict()
    assert payload["kind"] == "categorical"
    assert "method" not in payload
    assert payload["filters"] == ["categoria:eq:urbano", "habitantes:gte:10"]


def test_parse_manual_breaks() -> None:
    spec = parse(
        {
            "v": 1,
            "kind": "graduated",
            "field": "habitantes",
            "method": "manual",
            "classes": 3,
            "breaks": [10, 20],
            "palette": "seq:greens",
            "opacity": 0.5,
        }
    )
    assert spec.breaks == (10.0, 20.0)
    assert spec.classes == 3


def test_parse_continuous_ignores_classes() -> None:
    spec = parse(
        {
            "v": 1,
            "kind": "graduated",
            "field": "habitantes",
            "method": "continuous",
            "classes": 5,
        }
    )
    assert spec.classes is None
    assert spec.breaks is None


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"v": 2, "kind": "graduated", "field": "habitantes"}, "Versión"),
        ({"v": 1, "kind": "graduated", "field": "documento"}, "no existe"),
        ({"v": 1, "kind": "graduated", "field": "correo"}, "no existe"),
        ({"v": 1, "kind": "graduated", "field": "categoria"}, "numérico"),
        ({"v": 1, "kind": "categorical", "field": "habitantes"}, "categórico"),
        (
            {
                "v": 1,
                "kind": "graduated",
                "field": "habitantes",
                "method": "manual",
                "classes": 3,
                "breaks": [30, 10],
            },
            "crecientes",
        ),
        (
            {
                "v": 1,
                "kind": "graduated",
                "field": "habitantes",
                "method": "manual",
                "classes": 3,
                "breaks": [10],
            },
            "requieren",
        ),
        (
            {
                "v": 1,
                "kind": "graduated",
                "field": "habitantes",
                "palette": "cat:default",
            },
            "paleta",
        ),
        (
            {
                "v": 1,
                "kind": "graduated",
                "field": "habitantes",
                "opacity": 1.5,
            },
            "opacidad",
        ),
        (
            {
                "v": 1,
                "kind": "graduated",
                "field": "habitantes",
                "filters": ["documento:eq:x"],
            },
            "documento",
        ),
        (
            {
                "v": 1,
                "kind": "graduated",
                "field": "habitantes",
                "extra": True,
            },
            "no permitidas",
        ),
    ],
)
def test_parse_rejects_invalid_specs(raw: dict, message: str) -> None:
    with pytest.raises(SpecError) as error:
        parse(raw)
    assert message.lower() in str(error.value).lower()


def test_parse_invert_gradient_supported_kinds() -> None:
    for raw in (
        {"v": 1, "kind": "graduated", "field": "habitantes", "invert": True},
        {
            "v": 1,
            "kind": "proportional",
            "field": "habitantes",
            "palette": "seq:blues",
            "invert": True,
        },
        {
            "v": 1,
            "kind": "color_size",
            "field": "habitantes",
            "size_field": "poblacion",
            "palette": "seq:blues",
            "invert": True,
        },
        {"v": 1, "kind": "heatmap", "invert": True},
    ):
        spec = parse(raw)
        assert spec.to_dict()["invert"] is True
    default = parse({"v": 1, "kind": "graduated", "field": "habitantes"})
    assert "invert" not in default.to_dict()


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (
            {
                "v": 1,
                "kind": "categorical",
                "field": "categoria",
                "invert": True,
            },
            "inversión",
        ),
        (
            {
                "v": 1,
                "kind": "bivariate",
                "field_x": "habitantes",
                "field_y": "poblacion",
                "invert": True,
            },
            "inversión",
        ),
        (
            {
                "v": 1,
                "kind": "graduated",
                "field": "habitantes",
                "invert": "true",
            },
            "booleano",
        ),
    ],
)
def test_parse_rejects_invalid_invert(raw: dict, message: str) -> None:
    with pytest.raises(SpecError) as error:
        parse(raw)
    assert message.lower() in str(error.value).lower()
