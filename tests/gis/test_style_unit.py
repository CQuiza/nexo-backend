from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from nexo.catalog.domain.models import Dataset, DatasetField, DatasetVersion
from nexo.gis.domain.style import build_style, public_schema, tile_fields


def _models(style: dict) -> tuple[Dataset, DatasetVersion, list[DatasetField]]:
    tenant_id = uuid4()
    dataset_id = uuid4()
    version_id = uuid4()
    dataset = Dataset(
        id=dataset_id,
        tenant_id=tenant_id,
        slug="estilo",
        name="Estilo",
        visibility="public",
        style=style,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    version = DatasetVersion(
        id=version_id,
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        version_number=1,
        status="published",
        schema={"fields": []},
        schema_hash="a" * 64,
        created_at=datetime.now(UTC),
        published_at=datetime.now(UTC),
    )
    fields = [
        DatasetField(
            id=uuid4(),
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            version_id=version_id,
            name="nombre",
            label="Nombre",
            type="text",
            is_public=True,
        ),
        DatasetField(
            id=uuid4(),
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            version_id=version_id,
            name="tipo",
            label="Tipo",
            type="string",
            is_public=True,
        ),
        DatasetField(
            id=uuid4(),
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            version_id=version_id,
            name="documento",
            label="Documento",
            type="string",
            is_public=True,
            masking="partial",
        ),
        DatasetField(
            id=uuid4(),
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            version_id=version_id,
            name="geom",
            label="Geometría",
            type="geo",
            geo_role="point",
            is_public=True,
        ),
    ]
    return dataset, version, fields


def test_style_builds_symbol_labels_and_safe_defaults() -> None:
    dataset, version, fields = _models(
        {
            "label_field": "nombre",
            "category_field": "tipo",
            "category_colors": {"urbano": "#ff0000"},
            "opacity": "invalido",
            "radius": "invalido",
        }
    )
    payload = build_style(
        dataset=dataset,
        version=version,
        fields=fields,
        tiles_url="/tiles/{z}/{x}/{y}",
        token=None,
    )
    types = [layer["type"] for layer in payload["layers"]]
    assert types == ["circle", "symbol"]
    assert all(layer["source-layer"] == "layer" for layer in payload["layers"])
    assert payload["opacity"] == 0.8
    assert payload["legend"] == [{"label": "urbano", "color": "#ff0000"}]
    assert all(field["name"] != "documento" for field in payload["popup_fields"])
    assert all(field["name"] != "geom" for field in payload["popup_fields"])


def test_masked_fields_are_not_filterable_or_tiled() -> None:
    _dataset, _version, fields = _models({})
    assert [field.name for field in tile_fields(fields)] == ["nombre", "tipo"]
    schema = public_schema(
        {
            "fields": [
                {"name": "nombre", "is_public": True, "masking": "none"},
                {"name": "documento", "is_public": True, "masking": "partial"},
                {"name": "secreto", "is_public": False},
            ]
        }
    )
    assert [field["name"] for field in schema["fields"]] == ["nombre"]
