from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from nexo.ingestion.domain.mapping import (
    apply_mapping,
    suggest_mapping,
    validate_mapping,
)
from nexo.ingestion.domain.models import ColumnInfo, ParsedRow
from nexo.ingestion.domain.security import validate_content, validate_upload_request
from nexo.ingestion.domain.validation import validate_batch
from nexo.ingestion.infrastructure.parsers import parse_file
from nexo.shared.domain.errors import ValidationError
from tests.ingestion.fixtures import (
    write_csv,
    write_geojson,
    write_gpkg,
    write_kml,
    write_shapefile_zip,
    write_xlsx,
)

SCHEMA = {
    "fields": [
        {
            "name": "codigo",
            "label": "Código",
            "type": "string",
            "required": True,
            "is_public": True,
        },
        {"name": "nombre", "label": "Nombre", "type": "text"},
        {"name": "habitantes", "label": "Habitantes", "type": "integer"},
        {"name": "fecha", "label": "Fecha", "type": "date"},
        {"name": "geom", "label": "Geometría", "type": "geo", "geo_role": "point"},
    ],
    "unique_key": ["codigo"],
    "upsert_mode": "insert_only",
}


def test_csv_detects_delimiter_types_and_accents(tmp_path: Path) -> None:
    path = write_csv(
        tmp_path / "datos.csv",
        "codigo;nombre;habitantes;fecha\nC-1;Medellín;2500000;2024-01-01\nC-2;Bogotá;8000000;2024-01-02\n",
    )
    result = parse_file(path, "csv", max_rows=100)
    assert result.total_rows == 2
    assert [column.name for column in result.columns] == ["codigo", "nombre", "habitantes", "fecha"]
    assert result.columns[2].sample_type == "integer"
    assert result.rows[0].values["nombre"] == "Medellín"


def test_csv_latin1_encoding(tmp_path: Path) -> None:
    path = write_csv(
        tmp_path / "latin.csv",
        "codigo,nombre\nC-1,Bogotá\n".encode("latin-1"),
    )
    result = parse_file(path, "csv", max_rows=100)
    assert result.rows[0].values["nombre"] == "Bogotá"


def test_xlsx_reads_values(tmp_path: Path) -> None:
    path = write_xlsx(
        tmp_path / "datos.xlsx",
        [["codigo", "nombre", "habitantes"], ["X-1", "Cali", 2200000]],
    )
    result = parse_file(path, "xlsx", max_rows=100)
    assert result.total_rows == 1
    assert result.rows[0].values["habitantes"] == 2200000


def test_geojson_extracts_geometry(tmp_path: Path) -> None:
    path = write_geojson(
        tmp_path / "datos.geojson",
        [
            {
                "type": "Feature",
                "properties": {"codigo": "G-1", "nombre": "Bogotá"},
                "geometry": {"type": "Point", "coordinates": [-74.1, 4.6]},
            }
        ],
    )
    result = parse_file(path, "geojson", max_rows=100)
    assert result.rows[0].geometry == {"type": "Point", "coordinates": [-74.1, 4.6]}
    assert "geometry" in [column.name for column in result.columns]


def test_kml_extracts_placemarks(tmp_path: Path) -> None:
    path = write_kml(tmp_path / "datos.kml")
    result = parse_file(path, "kml", max_rows=100)
    assert result.total_rows == 1
    assert result.rows[0].values["name"] == "Punto Uno"
    assert result.rows[0].values["codigo"] == "K-1"
    assert result.rows[0].geometry == {"type": "Point", "coordinates": [-74.1, 4.6]}


def test_shapefile_zip_and_crs_reprojection(tmp_path: Path) -> None:
    path = write_shapefile_zip(tmp_path / "shp.zip", epsg=3857, transform_from_4326=True)
    result = parse_file(path, "shapefile", max_rows=100)
    assert result.rows[0].values["codigo"] == "S-1"
    coordinates = result.rows[0].geometry["coordinates"]
    assert -75 < coordinates[0] < -73
    assert 3 < coordinates[1] < 6


def test_gpkg_reads_layer(tmp_path: Path) -> None:
    path = write_gpkg(tmp_path / "datos.gpkg")
    result = parse_file(path, "gpkg", max_rows=100)
    assert result.rows[0].values["codigo"] == "G-1"
    assert result.rows[0].geometry["type"] == "Point"


def test_zip_security_and_magic_bytes(tmp_path: Path) -> None:
    traversal = tmp_path / "evil.zip"
    with zipfile.ZipFile(traversal, "w") as archive:
        archive.writestr("../evil.shp", b"x")
        archive.writestr("../evil.dbf", b"x")
    with pytest.raises(ValidationError):
        validate_content(traversal, "shapefile")

    bomb = tmp_path / "bomb.zip"
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("cities.shp", b"\0" * (20 * 1024 * 1024))
        archive.writestr("cities.dbf", b"x")
    with pytest.raises(ValidationError):
        validate_content(bomb, "shapefile")

    macro = tmp_path / "macro.xlsx"
    with zipfile.ZipFile(macro, "w") as archive:
        archive.writestr("xl/vbaProject.bin", b"macro")
        archive.writestr("xl/workbook.xml", b"<x/>")
    with pytest.raises(ValidationError):
        validate_content(macro, "xlsx")

    fake = tmp_path / "fake.xlsx"
    fake.write_text("no soy un zip")
    with pytest.raises(ValidationError):
        validate_content(fake, "xlsx")


def test_upload_limits_and_extensions() -> None:
    assert (
        validate_upload_request(
            filename="datos.csv", size_bytes=1024, content_type="text/csv", max_bytes=10**9
        )
        == "csv"
    )
    with pytest.raises(ValidationError):
        validate_upload_request(
            filename="datos.csv",
            size_bytes=600 * 1024**2,
            content_type="text/csv",
            max_bytes=10**9,
        )
    with pytest.raises(ValidationError):
        validate_upload_request(
            filename="datos.exe",
            size_bytes=10,
            content_type="application/octet-stream",
            max_bytes=10**9,
        )


def test_mapping_suggestion_and_validation() -> None:
    columns = [
        ColumnInfo("codigo", "string"),
        ColumnInfo("nombre", "string"),
        ColumnInfo("habitantes", "integer"),
    ]
    mapping = suggest_mapping(columns, SCHEMA)
    assert mapping["fields"]["codigo"]["source"] == "codigo"
    assert mapping["fields"]["habitantes"]["source"] == "habitantes"
    assert validate_mapping(mapping, SCHEMA) == []

    broken = {"fields": {**mapping["fields"], "codigo": {"source": None}}, "geometry": None}
    codes = {issue["code"] for issue in validate_mapping(broken, SCHEMA)}
    assert "required" in codes


def test_batch_validation_marks_duplicate_keys() -> None:
    mapping = {
        "fields": {
            "codigo": {"source": "codigo"},
            "nombre": {"source": "nombre"},
            "habitantes": {"source": "habitantes"},
            "fecha": {"source": "fecha"},
        },
        "geometry": None,
    }
    rows = [
        ParsedRow(2, {"codigo": "A", "nombre": "Uno", "habitantes": "10", "fecha": "2024-01-01"}),
        ParsedRow(3, {"codigo": "A", "nombre": "Dos", "habitantes": "20", "fecha": "2024-01-02"}),
    ]
    staged, stats = validate_batch(rows, mapping, SCHEMA)
    assert stats["valid"] == 1
    assert stats["invalid"] == 1
    assert staged[1].errors[0]["code"] == "duplicate"

    attributes, geometry, errors = apply_mapping(
        ParsedRow(1, {"codigo": "A", "nombre": "Uno", "habitantes": "10", "fecha": "2024-01-01"}),
        mapping,
        SCHEMA,
    )
    assert attributes["habitantes"] == "10"
    assert geometry is None and errors == []
