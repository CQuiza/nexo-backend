from __future__ import annotations

import copy

from nexo.catalog.domain.schema import (
    dcat_with_defaults,
    mask_value,
    public_record,
    public_schema,
    schema_hash,
    validate_dcat,
    validate_evolution,
    validate_schema,
    validate_style,
)

VALID_SCHEMA: dict = {
    "fields": [
        {
            "name": "codigo",
            "label": "Código",
            "type": "string",
            "required": True,
            "is_public": True,
        },
        {
            "name": "nombre",
            "label": "Nombre",
            "type": "text",
            "is_public": True,
            "masking": "none",
            "searchable": True,
        },
        {
            "name": "habitantes",
            "label": "Habitantes",
            "type": "integer",
            "is_public": False,
        },
        {
            "name": "categoria",
            "label": "Categoría",
            "type": "select",
            "options": [
                {"value": "urbano", "label": "Urbano"},
                {"value": "rural", "label": "Rural"},
            ],
            "is_public": True,
        },
        {
            "name": "fecha",
            "label": "Fecha",
            "type": "date",
            "is_public": True,
        },
    ],
    "unique_key": ["codigo"],
    "upsert_mode": "upsert",
    "evolution": {},
}


def test_valid_schema_has_no_issues() -> None:
    assert validate_schema(copy.deepcopy(VALID_SCHEMA)) == []


def test_invalid_schema_reports_issues() -> None:
    schema = copy.deepcopy(VALID_SCHEMA)
    schema["fields"][0]["name"] = "Código Inválido"
    schema["fields"][1]["type"] = "inventado"
    schema["fields"][3]["options"] = []
    names = {issue.code for issue in validate_schema(schema)}
    assert {"invalid_name", "invalid_type", "missing_options"} <= names


def test_unique_key_must_exist_and_be_required() -> None:
    schema = copy.deepcopy(VALID_SCHEMA)
    schema["unique_key"] = ["no_existe"]
    codes = {issue.code for issue in validate_schema(schema)}
    assert "unknown_field" in codes

    schema = copy.deepcopy(VALID_SCHEMA)
    schema["fields"][0]["required"] = False
    codes = {issue.code for issue in validate_schema(schema)}
    assert "optional" in codes


def test_add_required_field_without_default_is_blocked() -> None:
    new = copy.deepcopy(VALID_SCHEMA)
    new["fields"].append({"name": "nuevo", "label": "Nuevo", "type": "string", "required": True})
    codes = {issue.code for issue in validate_evolution(VALID_SCHEMA, new)}
    assert "required_without_default" in codes

    new["fields"][-1]["default"] = "x"
    assert validate_evolution(VALID_SCHEMA, new) == []


def test_removing_field_requires_strategy() -> None:
    new = copy.deepcopy(VALID_SCHEMA)
    new["fields"] = [field for field in new["fields"] if field["name"] != "fecha"]
    codes = {issue.code for issue in validate_evolution(VALID_SCHEMA, new)}
    assert "removed_without_strategy" in codes

    new["evolution"] = {"removed_fields": ["fecha"]}
    assert validate_evolution(VALID_SCHEMA, new) == []


def test_incompatible_type_change_is_blocked() -> None:
    new = copy.deepcopy(VALID_SCHEMA)
    new["fields"][2]["type"] = "boolean"
    codes = {issue.code for issue in validate_evolution(VALID_SCHEMA, new)}
    assert "incompatible_type" in codes

    compatible = copy.deepcopy(VALID_SCHEMA)
    compatible["fields"][2]["type"] = "number"
    assert "type_change_not_declared" in {
        issue.code for issue in validate_evolution(VALID_SCHEMA, compatible)
    }
    compatible["evolution"] = {"type_changes": {"habitantes": "number"}}
    assert validate_evolution(VALID_SCHEMA, compatible) == []


def test_public_schema_and_masking() -> None:
    schema = copy.deepcopy(VALID_SCHEMA)
    schema["fields"][1]["masking"] = "partial"
    public = public_schema(schema)
    names = [field["name"] for field in public["fields"]]
    assert "nombre" in names
    assert "habitantes" not in names

    record = public_record(
        {"codigo": "P-1", "nombre": "Predio Norte", "habitantes": 120},
        schema,
    )
    assert "habitantes" not in record
    assert record["nombre"] == "Pr***te"
    assert mask_value("redact", "secreto") == "***"
    assert mask_value("hash", "secreto") == mask_value("hash", "secreto")
    assert mask_value("hash", "secreto") != "secreto"


def test_style_requires_geo_dataset() -> None:
    assert validate_style({"color": "#ffffff"}, VALID_SCHEMA)
    geo_schema = copy.deepcopy(VALID_SCHEMA)
    geo_schema["fields"].append(
        {"name": "geom", "label": "Geometría", "type": "geo", "geo_role": "point"}
    )
    assert validate_style({"color": "#ffffff", "opacity": 0.5}, geo_schema) == []
    assert validate_style({"color": "rojo", "opacity": 2}, geo_schema)


def test_dcat_defaults_and_validation() -> None:
    assert validate_dcat({"frequency": "diario"})
    assert validate_dcat({"temporal_start": "2024-01-01", "temporal_end": "2023-01-01"})
    merged = dcat_with_defaults({"frequency": "monthly"}, license="CC-BY-4.0")
    assert merged["frequency"] == "monthly"
    assert merged["license"] == "CC-BY-4.0"
    assert merged["theme"] == ""


def test_schema_hash_is_stable() -> None:
    assert schema_hash(VALID_SCHEMA) == schema_hash(copy.deepcopy(VALID_SCHEMA))
    changed = copy.deepcopy(VALID_SCHEMA)
    changed["fields"][0]["label"] = "Otro"
    assert schema_hash(VALID_SCHEMA) != schema_hash(changed)


def test_geo_dimension_validation() -> None:
    schema = copy.deepcopy(VALID_SCHEMA)
    schema["fields"].append(
        {
            "name": "geom",
            "label": "Geometría",
            "type": "geo",
            "geo_role": "point",
            "dimension": "3d",
        }
    )
    assert validate_schema(schema) == []

    schema["fields"][-1]["dimension"] = "any"
    codes = {issue.code for issue in validate_schema(schema)}
    assert "invalid_geo_dimension" in codes

    schema["fields"][-1]["dimension"] = "2d"
    schema["fields"][0]["dimension"] = "2d"
    codes = {issue.code for issue in validate_schema(schema)}
    assert "unexpected_geo_dimension" in codes
