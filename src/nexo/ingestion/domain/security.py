from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path, PurePosixPath

from nexo.shared.domain.errors import ValidationError

FORMAT_LIMITS: dict[str, int] = {
    "csv": 500 * 1024**2,
    "xlsx": 50 * 1024**2,
    "geojson": 500 * 1024**2,
    "shapefile": 500 * 1024**2,
    "kml": 100 * 1024**2,
    "kmz": 100 * 1024**2,
    "gpkg": 500 * 1024**2,
}
ZIP_FORMATS = {"xlsx", "shapefile", "kmz"}
TEXT_FORMATS = {"csv", "geojson", "kml"}
EXTENSION_FORMATS: dict[str, str] = {
    "csv": "csv",
    "txt": "csv",
    "xlsx": "xlsx",
    "geojson": "geojson",
    "json": "geojson",
    "shp": "shapefile",
    "zip": "shapefile",
    "kml": "kml",
    "kmz": "kmz",
    "gpkg": "gpkg",
}
MAX_ZIP_ENTRIES = 2000
MAX_UNCOMPRESSED = {
    "xlsx": 200 * 1024**2,
    "shapefile": 1_000 * 1024**2,
    "kmz": 200 * 1024**2,
    "gpkg": 1_000 * 1024**2,
}
MAX_RATIO = 100
ALLOWED_CONTENT_TYPES = {
    "csv": {"text/csv", "application/csv", "text/plain", "application/vnd.ms-excel", ""},
    "xlsx": {
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/octet-stream",
        "",
    },
    "geojson": {"application/geo+json", "application/json", "text/plain", ""},
    "shapefile": {
        "application/zip",
        "application/x-zip-compressed",
        "application/octet-stream",
        "",
    },
    "kml": {"application/vnd.google-earth.kml+xml", "application/xml", "text/xml", ""},
    "kmz": {"application/vnd.google-earth.kmz", "application/zip", "application/octet-stream", ""},
    "gpkg": {"application/geopackage+sqlite3", "application/octet-stream", ""},
}


def detect_format(filename: str) -> str:
    suffix = Path(filename).suffix.lower().lstrip(".")
    fmt = EXTENSION_FORMATS.get(suffix)
    if fmt is None:
        raise ValidationError(f"Extensión no soportada: .{suffix or 'sin extensión'}.")
    return fmt


def sanitize_filename(filename: str) -> str:
    name = Path(filename.replace("\\", "/")).name
    cleaned = "".join(char for char in name if char.isalnum() or char in "._- ")
    cleaned = cleaned.strip().strip(".")
    if not cleaned:
        raise ValidationError("Nombre de archivo inválido.")
    return cleaned[:300]


def validate_upload_request(
    *, filename: str, size_bytes: int, content_type: str, max_bytes: int
) -> str:
    fmt = detect_format(filename)
    limit = min(FORMAT_LIMITS[fmt], max_bytes)
    if size_bytes <= 0:
        raise ValidationError("El archivo está vacío.")
    if size_bytes > limit:
        raise ValidationError(f"El archivo supera el límite de {limit // (1024**2)} MB para {fmt}.")
    allowed = ALLOWED_CONTENT_TYPES.get(fmt)
    if allowed is not None and content_type and content_type not in allowed:
        raise ValidationError(f"Tipo de contenido no permitido para {fmt}: {content_type}.")
    return fmt


def validate_content(path: Path, fmt: str) -> None:
    if fmt in ZIP_FORMATS:
        _inspect_zip(path, fmt)
        return
    head = path.read_bytes()[:2048]
    if fmt == "geojson":
        stripped = head.lstrip()
        if not stripped.startswith((b"{", b"[")):
            raise ValidationError("El archivo no parece GeoJSON.")
        return
    if fmt == "kml":
        stripped = head.lstrip()
        if not stripped.startswith(b"<"):
            raise ValidationError("El archivo no parece KML/XML.")
        return
    if fmt == "csv":
        if b"\x00" in head:
            raise ValidationError("El CSV contiene bytes nulos; se rechaza por seguridad.")
        return
    if fmt == "gpkg":
        if not head.startswith(b"SQLite format 3\x00"):
            raise ValidationError("El archivo no es un GeoPackage válido.")
        return


def _inspect_zip(path: Path, fmt: str) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise ValidationError("El ZIP contiene demasiados archivos.")
            total = 0
            for info in infos:
                member = PurePosixPath(info.filename)
                if info.filename.startswith(("/", "\\")) or ".." in member.parts:
                    raise ValidationError("El ZIP contiene rutas no permitidas.")
                if member.is_absolute():
                    raise ValidationError("El ZIP contiene rutas absolutas.")
                if fmt == "xlsx" and (
                    "vbaproject.bin" in info.filename.lower()
                    or info.filename.lower().startswith("xl/macrosheets")
                ):
                    raise ValidationError("El XLSX contiene macros y no se acepta.")
                if member.suffix.lower() == ".shp" and fmt == "shapefile":
                    pass
                total += info.file_size
                if total > MAX_UNCOMPRESSED[fmt]:
                    raise ValidationError("El contenido descomprimido del ZIP es demasiado grande.")
            if total > 0 and total / max(path.stat().st_size, 1) > MAX_RATIO:
                raise ValidationError("El ZIP tiene una ratio de compresión sospechosa.")
            names = {PurePosixPath(info.filename).name.lower() for info in infos}
            if fmt == "shapefile":
                if not any(name.endswith(".shp") for name in names):
                    raise ValidationError("El ZIP no contiene un archivo .shp.")
                if not any(name.endswith(".dbf") for name in names):
                    raise ValidationError("El ZIP no contiene un archivo .dbf.")
            if fmt == "kmz" and not any(name.endswith(".kml") for name in names):
                raise ValidationError("El KMZ no contiene un archivo KML.")
            if fmt == "gpkg" and not any(name.endswith(".gpkg") for name in names):
                raise ValidationError("El archivo no contiene un GeoPackage.")
    except zipfile.BadZipFile as exc:
        raise ValidationError("El archivo ZIP está corrupto.") from exc


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
