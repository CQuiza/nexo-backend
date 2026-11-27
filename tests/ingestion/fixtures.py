from __future__ import annotations

import sqlite3
import struct
import zipfile
from pathlib import Path
from typing import Any

import shapefile
from openpyxl import Workbook
from pyproj import CRS, Transformer
from shapely import wkb
from shapely.geometry import Point


def write_csv(path: Path, content: str | bytes, encoding: str = "utf-8") -> Path:
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding=encoding)
    return path


def write_xlsx(path: Path, rows: list[list[Any]]) -> Path:
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    workbook.save(path)
    workbook.close()
    return path


def write_geojson(path: Path, features: list[dict[str, Any]]) -> Path:
    import json

    path.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8"
    )
    return path


def write_kml(path: Path) -> Path:
    path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document>
  <Placemark>
    <name>Punto Uno</name>
    <ExtendedData><Data name="codigo"><value>K-1</value></Data></ExtendedData>
    <Point><coordinates>-74.1,4.6,0</coordinates></Point>
  </Placemark>
</Document></kml>""",
        encoding="utf-8",
    )
    return path


def write_shapefile_zip(path: Path, *, epsg: int = 4326, transform_from_4326: bool = False) -> Path:
    workdir = path.parent / f"shp-{path.stem}"
    workdir.mkdir(exist_ok=True)
    base = workdir / "cities"
    writer = shapefile.Writer(str(base), shapeType=shapefile.POINT)
    writer.field("codigo", "C", size=20)
    writer.field("nombre", "C", size=100)
    lon, lat = -74.1, 4.6
    if transform_from_4326:
        transformer = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
        lon, lat = transformer.transform(lon, lat)
    writer.point(lon, lat)
    writer.record("S-1", "Bogotá")
    writer.close()
    (workdir / "cities.prj").write_text(CRS.from_epsg(epsg).to_wkt(), encoding="utf-8")
    with zipfile.ZipFile(path, "w") as archive:
        for suffix in (".shp", ".dbf", ".shx", ".prj"):
            member = workdir / f"cities{suffix}"
            archive.write(member, member.name)
    return path


def write_gpkg(path: Path) -> Path:
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            CREATE TABLE gpkg_spatial_ref_sys (
                srs_id INTEGER PRIMARY KEY,
                srs_name TEXT,
                organization TEXT,
                organization_coordsys_id INTEGER,
                definition TEXT,
                description TEXT
            );
            CREATE TABLE gpkg_contents (
                table_name TEXT PRIMARY KEY,
                data_type TEXT,
                identifier TEXT,
                description TEXT,
                last_change TEXT,
                min_x REAL, min_y REAL, max_x REAL, max_y REAL,
                srs_id INTEGER
            );
            CREATE TABLE gpkg_geometry_columns (
                table_name TEXT,
                column_name TEXT,
                geometry_type_name TEXT,
                srs_id INTEGER,
                z INTEGER,
                m INTEGER
            );
            CREATE TABLE ciudades (
                fid INTEGER PRIMARY KEY AUTOINCREMENT,
                codigo TEXT,
                nombre TEXT,
                geom BLOB
            );
            """
        )
        definition = CRS.from_epsg(4326).to_wkt()
        connection.execute(
            "INSERT INTO gpkg_spatial_ref_sys VALUES (4326, 'WGS 84', 'EPSG', 4326, ?, '')",
            (definition,),
        )
        connection.execute(
            "INSERT INTO gpkg_contents (table_name, data_type, identifier, srs_id) "
            "VALUES ('ciudades', 'features', 'ciudades', 4326)"
        )
        connection.execute(
            "INSERT INTO gpkg_geometry_columns VALUES ('ciudades', 'geom', 'POINT', 4326, 0, 0)"
        )
        blob = b"GP" + bytes([0, 0]) + struct.pack("<i", 4326) + wkb.dumps(Point(-74.1, 4.6))
        connection.execute(
            "INSERT INTO ciudades (codigo, nombre, geom) VALUES (?, ?, ?)",
            ("G-1", "Bogotá", blob),
        )
        connection.commit()
    finally:
        connection.close()
    return path
