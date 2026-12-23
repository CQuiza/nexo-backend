from __future__ import annotations

import pytest

from nexo.explorer.domain import aggregation
from nexo.explorer.domain.spec import (
    SourceSpec,
    SpecError,
    decode_spec_token,
    encode_spec_token,
    parse_spec,
)
from nexo.records.infrastructure.query import parse_filters

SCHEMA = {
    "fields": [
        {"name": "poblacion", "type": "integer", "is_public": True},
        {"name": "categoria", "type": "select", "is_public": True},
    ]
}
FIELD_TYPES = {"poblacion": "integer", "categoria": "select"}
SOURCE_ID = "11111111-1111-1111-1111-111111111111"


def parse(raw: dict, geometry_role: str = "polygon") -> object:
    return parse_spec(
        raw,
        field_types=FIELD_TYPES,
        schema=SCHEMA,
        parse_filters=parse_filters,
        geometry_role=geometry_role,
    )


def test_parse_source_aggregation() -> None:
    spec = parse(
        {
            "v": 1,
            "kind": "graduated",
            "method": "quantile",
            "classes": 5,
            "source": {
                "dataset_id": SOURCE_ID,
                "op": "count",
                "filters": ["categoria:eq:urbano", "categoria:eq:urbano"],
            },
        }
    )
    assert spec.field is None
    assert spec.source == SourceSpec(
        dataset_id=SOURCE_ID,
        op="count",
        field=None,
        filters=("categoria:eq:urbano",),
    )
    payload = spec.to_dict()
    assert payload["source"] == {
        "dataset_id": SOURCE_ID,
        "op": "count",
        "filters": ["categoria:eq:urbano"],
    }
    assert "field" not in payload
    assert decode_spec_token(encode_spec_token(payload)) == payload

    summed = parse(
        {
            "v": 1,
            "kind": "graduated",
            "source": {
                "dataset_id": SOURCE_ID,
                "op": "sum",
                "field": "poblacion",
            },
        }
    )
    assert summed.source is not None
    assert summed.source.field == "poblacion"
    assert aggregation.aggregation_ref(summed.source) == "agg:sum:poblacion"
    assert aggregation.aggregation_label(summed.source, "Población") == "Suma de Población"
    count_source = SourceSpec(dataset_id=SOURCE_ID, op="count")
    assert aggregation.aggregation_ref(count_source) == "agg:count"
    assert aggregation.aggregation_label(count_source) == "Conteo de puntos"


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (
            {
                "v": 1,
                "kind": "graduated",
                "field": "poblacion",
                "source": {"dataset_id": SOURCE_ID, "op": "count"},
            },
            "no admite field",
        ),
        (
            {
                "v": 1,
                "kind": "graduated",
                "source": {"dataset_id": SOURCE_ID, "op": "count", "field": "poblacion"},
            },
            "no admite campo",
        ),
        (
            {
                "v": 1,
                "kind": "graduated",
                "source": {"dataset_id": SOURCE_ID, "op": "sum"},
            },
            "requiere un campo",
        ),
        (
            {
                "v": 1,
                "kind": "graduated",
                "source": {"dataset_id": SOURCE_ID, "op": "median", "field": "poblacion"},
            },
            "no soportada",
        ),
        (
            {
                "v": 1,
                "kind": "graduated",
                "source": {"dataset_id": "no-es-uuid", "op": "count"},
            },
            "no es válido",
        ),
        (
            {
                "v": 1,
                "kind": "graduated",
                "source": {"dataset_id": SOURCE_ID, "op": "count", "extra": True},
            },
            "no permitidas",
        ),
        (
            {
                "v": 1,
                "kind": "categorical",
                "field": "categoria",
                "source": {"dataset_id": SOURCE_ID, "op": "count"},
            },
            "solo el mapa graduado",
        ),
        (
            {
                "v": 1,
                "kind": "graduated",
                "source": {"dataset_id": SOURCE_ID, "op": "count"},
            },
            "polígonos",
        ),
    ],
)
def test_parse_source_rejections(raw: dict, message: str) -> None:
    role = "point" if message == "polígonos" else "polygon"
    with pytest.raises(SpecError) as error:
        parse(raw, geometry_role=role)
    assert message.lower() in str(error.value).lower()
