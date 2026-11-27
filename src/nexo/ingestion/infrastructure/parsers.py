from __future__ import annotations

import csv
import json
import sqlite3
import zipfile
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from xml.etree import ElementTree

import numpy as np
import shapefile
from openpyxl import load_workbook
from pyproj import CRS, Transformer
from shapely import transform as shapely_apply
from shapely import wkb
from shapely.geometry import mapping, shape

from nexo.ingestion.domain.models import ColumnInfo, ParsedRow, ParseResult
from nexo.shared.domain.errors import ValidationError

SAMPLE_SIZE = 50


def _infer_type(values: list[Any]) -> str:
    sample = [value for value in values if value not in (None, "")][:SAMPLE_SIZE]
    if not sample:
        return "string"
    if any(isinstance(value, (dict, list)) for value in sample):
        return "geometry"
    if all(isinstance(value, bool) for value in sample):
        return "boolean"
    if all(isinstance(value, int) and not isinstance(value, bool) for value in sample):
        return "integer"
    if all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in sample):
        return "number"
    if all(isinstance(value, (datetime, date)) for value in sample):
        return "datetime"
    text = [str(value) for value in sample]
    try:
        for value in text:
            int(value)
        return "integer"
    except ValueError:
        pass
    try:
        for value in text:
            float(value)
        return "number"
    except ValueError:
        pass
    if all(value.lower() in {"true", "false", "si", "sí", "no", "0", "1"} for value in text):
        return "boolean"
    return "string"


def _columns(values: list[dict[str, Any]], names: list[str]) -> list[ColumnInfo]:
    return [
        ColumnInfo(name=name, sample_type=_infer_type([row.get(name) for row in values]))
        for name in names
    ]


def detect_encoding(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            raw.decode(encoding)
            return encoding
        except UnicodeDecodeError:
            continue
    raise ValidationError("No se pudo determinar la codificación del archivo.")


def decode_text(raw: bytes) -> str:
    return raw.decode(detect_encoding(raw))


def parse_csv(path: Path, *, max_rows: int) -> ParseResult:
    with path.open("rb") as sample_handle:
        sample_bytes = sample_handle.read(65536)
    encoding = detect_encoding(sample_bytes)
    sample = sample_bytes.decode(encoding, errors="replace")[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ","
    with path.open("r", encoding=encoding, errors="replace", newline="") as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        try:
            header = next(reader)
        except StopIteration as exc:
            raise ValidationError("El CSV está vacío.") from exc
        names = _unique_names([name.strip() for name in header])
        rows: list[ParsedRow] = []
        total = 0
        for index, values in enumerate(reader, start=2):
            if not any(value.strip() for value in values):
                continue
            total += 1
            if len(rows) >= max_rows:
                continue
            rows.append(
                ParsedRow(
                    row_number=index,
                    values={
                        name: values[position].strip() if position < len(values) else ""
                        for position, name in enumerate(names)
                    },
                )
            )
    return ParseResult(
        format="csv",
        columns=_columns([row.values for row in rows], names),
        rows=rows,
        total_rows=total,
        truncated=total > len(rows),
    )


def parse_xlsx(path: Path, *, max_rows: int, sheet: str | None = None) -> ParseResult:
    workbook = load_workbook(path, read_only=True, data_only=True)
    worksheet = (
        workbook[sheet] if sheet and sheet in workbook.sheetnames else workbook.worksheets[0]
    )
    rows: list[ParsedRow] = []
    names: list[str] = []
    total = 0
    for index, raw in enumerate(worksheet.iter_rows(values_only=True), start=1):
        if not names:
            names = _unique_names([str(value).strip() for value in raw if value is not None])
            if not names:
                continue
            continue
        if raw is None or all(value is None or value == "" for value in raw):
            continue
        total += 1
        if len(rows) >= max_rows:
            continue
        values = {}
        for position, name in enumerate(names):
            value = raw[position] if position < len(raw) else None
            if isinstance(value, (datetime, date)):
                value = value.isoformat()
            values[name] = value
        rows.append(ParsedRow(row_number=index, values=values))
    workbook.close()
    return ParseResult(
        format="xlsx",
        columns=_columns([row.values for row in rows], names),
        rows=rows,
        total_rows=total,
        truncated=total > len(rows),
    )


def parse_geojson(path: Path, *, max_rows: int) -> ParseResult:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValidationError("GeoJSON inválido.") from exc
    crs = payload.get("crs") if isinstance(payload, dict) else None
    if crs:
        name = str(crs.get("properties", {}).get("name", "EPSG:4326"))
        if not name.upper().endswith("4326"):
            raise ValidationError("Reproyecta el GeoJSON a EPSG:4326 antes de cargarlo.")
    features = payload.get("features") if isinstance(payload, dict) else None
    if not isinstance(features, list):
        if isinstance(payload, dict) and payload.get("type") == "Feature":
            features = [payload]
        else:
            raise ValidationError("El GeoJSON debe ser una FeatureCollection.")
    names: list[str] = []
    rows: list[ParsedRow] = []
    total = 0
    for index, feature in enumerate(features, start=1):
        if not isinstance(feature, dict):
            continue
        total += 1
        properties = feature.get("properties") or {}
        for name in properties:
            if name not in names:
                names.append(str(name))
        if len(rows) >= max_rows:
            continue
        geometry = feature.get("geometry")
        rows.append(
            ParsedRow(
                row_number=index,
                values=dict(properties),
                geometry=geometry if isinstance(geometry, dict) else None,
            )
        )
    for row in rows:
        row.values.update({name: row.values.get(name) for name in names})
    return ParseResult(
        format="geojson",
        columns=_columns([row.values for row in rows], names)
        + (
            [ColumnInfo(name="geometry", sample_type="geometry")]
            if any(row.geometry for row in rows)
            else []
        ),
        rows=rows,
        total_rows=total,
        truncated=total > len(rows),
    )


def parse_kml(path: Path, *, max_rows: int) -> ParseResult:
    data = path.read_bytes()
    if path.suffix.lower() == ".kmz":
        with zipfile.ZipFile(path) as archive:
            kml_names = [name for name in archive.namelist() if name.lower().endswith(".kml")]
            if not kml_names:
                raise ValidationError("El KMZ no contiene KML.")
            data = archive.read(kml_names[0])
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as exc:
        raise ValidationError("KML inválido.") from exc
    names: list[str] = []
    rows: list[ParsedRow] = []
    total = 0
    for placemark in root.iter():
        if not placemark.tag.endswith("Placemark"):
            continue
        total += 1
        values: dict[str, Any] = {}
        geometry: dict[str, Any] | None = None
        for child in placemark:
            tag = child.tag.split("}")[-1]
            if tag == "name" and child.text:
                values.setdefault("name", child.text)
                if "name" not in names:
                    names.append("name")
            elif tag == "ExtendedData":
                for data_node in child.iter():
                    node_tag = data_node.tag.split("}")[-1]
                    if node_tag in {"SimpleData", "Data"}:
                        key = data_node.attrib.get("name") or data_node.attrib.get("key")
                        value = data_node.text
                        if node_tag == "Data":
                            value = next(
                                (item.text for item in data_node if item.tag.endswith("value")),
                                data_node.text,
                            )
                        if key:
                            values[key] = value
                            if key not in names:
                                names.append(key)
            elif tag in {"Point", "LineString", "Polygon", "MultiGeometry"}:
                geometry = _kml_geometry(child)
        if len(rows) < max_rows:
            rows.append(ParsedRow(row_number=total, values=values, geometry=geometry))
    for row in rows:
        row.values.update({name: row.values.get(name) for name in names})
    return ParseResult(
        format="kml",
        columns=_columns([row.values for row in rows], names)
        + (
            [ColumnInfo(name="geometry", sample_type="geometry")]
            if any(row.geometry for row in rows)
            else []
        ),
        rows=rows,
        total_rows=total,
        truncated=total > len(rows),
    )


def _kml_geometry(node: ElementTree.Element) -> dict[str, Any] | None:
    tag = node.tag.split("}")[-1]
    if tag == "Point":
        coordinates = _kml_coordinates(node)
        return {"type": "Point", "coordinates": coordinates[0]} if coordinates else None
    if tag == "LineString":
        coordinates = _kml_coordinates(node)
        return {"type": "LineString", "coordinates": coordinates} if coordinates else None
    if tag == "Polygon":
        rings: list[list[list[float]]] = []
        for boundary in node:
            if boundary.tag.split("}")[-1] == "outerBoundaryIs":
                for ring in boundary.iter():
                    if ring.tag.split("}")[-1] == "LinearRing":
                        rings.append(_kml_coordinates(ring))
        return {"type": "Polygon", "coordinates": rings} if rings else None
    if tag == "MultiGeometry":
        for child in node:
            geometry = _kml_geometry(child)
            if geometry:
                return geometry
    return None


def _kml_coordinates(node: ElementTree.Element) -> list[list[float]]:
    for child in node.iter():
        if child.tag.split("}")[-1] == "coordinates" and child.text:
            points = []
            for tuple_text in child.text.split():
                parts = tuple_text.split(",")
                if len(parts) >= 2:
                    points.append([float(parts[0]), float(parts[1])])
            return points
    return []


def parse_shapefile(path: Path, *, max_rows: int) -> ParseResult:
    with TemporaryDirectory(prefix="nexo-shp-") as temp:
        root = Path(temp)
        if path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as archive:
                for info in archive.infolist():
                    name = Path(info.filename).name
                    if name.lower().endswith((".shp", ".dbf", ".shx", ".prj", ".cpg")):
                        (root / name).write_bytes(archive.read(info))
        else:
            for suffix in (".shp", ".dbf", ".shx", ".prj", ".cpg"):
                candidate = path.with_suffix(suffix)
                if candidate.exists():
                    (root / candidate.name).write_bytes(candidate.read_bytes())
        shp_files = list(root.glob("*.shp"))
        if not shp_files:
            raise ValidationError("El Shapefile no contiene .shp.")
        reader = shapefile.Reader(
            str(shp_files[0].with_suffix("")), encoding="utf-8", encodingErrors="replace"
        )
        fields = [field[0] for field in reader.fields[1:]]
        transformer = _transformer_for_prj(shp_files[0].with_suffix(".prj"))
        rows: list[ParsedRow] = []
        total = 0
        for item in reader.iterShapeRecords():
            total += 1
            if len(rows) >= max_rows:
                continue
            values = {
                name: item.record[position]
                for position, name in enumerate(fields)
                if position < len(item.record)
            }
            geometry = None
            if item.shape.shapeType != shapefile.NULL:
                geometry = _to_geojson(item.shape.__geo_interface__, transformer)
            rows.append(ParsedRow(row_number=total, values=values, geometry=geometry))
        reader.close()
    return ParseResult(
        format="shapefile",
        columns=_columns([row.values for row in rows], fields)
        + (
            [ColumnInfo(name="geometry", sample_type="geometry")]
            if any(row.geometry for row in rows)
            else []
        ),
        rows=rows,
        total_rows=total,
        truncated=total > len(rows),
    )


def parse_gpkg(path: Path, *, max_rows: int, layer: str | None = None) -> ParseResult:
    connection = sqlite3.connect(path)
    try:
        tables = connection.execute(
            "SELECT table_name FROM gpkg_contents WHERE data_type='features' ORDER BY table_name"
        ).fetchall()
        if not tables:
            raise ValidationError("El GeoPackage no contiene capas de features.")
        table = layer if layer else tables[0][0]
        if table not in {row[0] for row in tables}:
            raise ValidationError("La capa solicitada no existe en el GeoPackage.")
        geometry_row = connection.execute(
            "SELECT column_name, srs_id FROM gpkg_geometry_columns WHERE table_name=?", (table,)
        ).fetchone()
        if geometry_row is None:
            raise ValidationError("La capa no declara geometría.")
        geometry_column, srs_id = geometry_row
        transformer = _transformer_for_srs(connection, int(srs_id))
        columns = [
            row[1]
            for row in connection.execute(f'PRAGMA table_info("{table}")').fetchall()
            if row[1] != geometry_column
        ]
        cursor = connection.execute(f'SELECT * FROM "{table}"')
        names = [description[0] for description in cursor.description]
        geometry_index = names.index(geometry_column)
        rows: list[ParsedRow] = []
        total = 0
        while True:
            batch = cursor.fetchmany(1000)
            if not batch:
                break
            for record in batch:
                total += 1
                if len(rows) >= max_rows:
                    continue
                values = {
                    name: record[position]
                    for position, name in enumerate(names)
                    if position != geometry_index
                }
                blob = record[geometry_index]
                geometry = _gpkg_geometry(blob, transformer) if blob else None
                rows.append(ParsedRow(row_number=total, values=values, geometry=geometry))
    finally:
        connection.close()
    return ParseResult(
        format="gpkg",
        columns=_columns([row.values for row in rows], columns)
        + (
            [ColumnInfo(name="geometry", sample_type="geometry")]
            if any(row.geometry for row in rows)
            else []
        ),
        rows=rows,
        total_rows=total,
        truncated=total > len(rows),
    )


def _gpkg_geometry(blob: bytes, transformer: Transformer | None) -> dict[str, Any] | None:
    if blob[:2] != b"GP":
        return None
    flags = blob[3]
    envelope_code = (flags >> 1) & 0x07
    envelope_size = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}.get(envelope_code, 0)
    offset = 8 + envelope_size
    try:
        geometry = wkb.loads(blob[offset:])
    except Exception as exc:
        raise ValidationError("Geometría GPKG inválida.") from exc
    return _to_geojson(mapping(geometry), transformer)


def _transformer_for_prj(path: Path) -> Transformer | None:
    if not path.exists():
        return None
    try:
        source = CRS.from_wkt(path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return None
    if source.to_epsg() == 4326:
        return None
    return Transformer.from_crs(source, "EPSG:4326", always_xy=True)


def _transformer_for_srs(connection: sqlite3.Connection, srs_id: int) -> Transformer | None:
    if srs_id == 4326 or srs_id == 0:
        return None
    row = connection.execute(
        "SELECT definition FROM gpkg_spatial_ref_sys WHERE srs_id=?", (srs_id,)
    ).fetchone()
    if not row or not row[0]:
        return None
    try:
        source = CRS.from_wkt(row[0])
    except Exception:
        return None
    return Transformer.from_crs(source, "EPSG:4326", always_xy=True)


def _to_geojson(geometry: dict[str, Any], transformer: Transformer | None) -> dict[str, Any]:
    if transformer is None:
        return json.loads(json.dumps(geometry))
    source = shape(geometry)

    def project(coordinates: np.ndarray) -> np.ndarray:
        x, y = transformer.transform(coordinates[:, 0], coordinates[:, 1])
        return np.column_stack([x, y])

    transformed = shapely_apply(source, project)
    return json.loads(json.dumps(mapping(transformed)))


def _unique_names(names: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    result: list[str] = []
    for raw in names:
        name = raw.strip() or "columna"
        count = seen.get(name, 0) + 1
        seen[name] = count
        result.append(name if count == 1 else f"{name}_{count}")
    return result


def parse_file(
    path: Path, fmt: str, *, max_rows: int, options: dict[str, Any] | None = None
) -> ParseResult:
    options = options or {}
    if fmt == "csv":
        return parse_csv(path, max_rows=max_rows)
    if fmt == "xlsx":
        return parse_xlsx(path, max_rows=max_rows, sheet=options.get("sheet"))
    if fmt == "geojson":
        return parse_geojson(path, max_rows=max_rows)
    if fmt in {"kml", "kmz"}:
        return parse_kml(path, max_rows=max_rows)
    if fmt == "shapefile":
        return parse_shapefile(path, max_rows=max_rows)
    if fmt == "gpkg":
        return parse_gpkg(path, max_rows=max_rows, layer=options.get("layer"))
    raise ValidationError(f"Formato no soportado: {fmt}.")
