from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import UUID

import shapefile
from pyproj import CRS
from sqlalchemy import Text, cast, func, literal_column, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.application.service import AuthorizationService
from nexo.authorization.domain.models import Actor, Resource
from nexo.bootstrap.settings import Settings
from nexo.catalog.domain.models import Dataset, DatasetField, DatasetVersion
from nexo.catalog.domain.schema import public_record
from nexo.catalog.infrastructure.repositories import (
    DatasetRepository,
    FieldRepository,
    VersionRepository,
)
from nexo.connectors.infrastructure.remote import safe_get, validate_public_url
from nexo.gis.domain.style import (
    build_style,
    geo_field,
    public_fields,
    public_schema,
    tile_fields,
)
from nexo.gis.domain.token import issue_tile_token, verify_tile_token
from nexo.records.infrastructure.models import RecordModel
from nexo.records.infrastructure.query import (
    apply_bbox,
    apply_filters,
    parse_bbox,
    parse_filters,
)
from nexo.records.infrastructure.repositories import RecordRepository
from nexo.shared.domain.errors import (
    ForbiddenError,
    NexoError,
    NotFoundError,
    UpstreamError,
    ValidationError,
)
from nexo.shared.domain.pagination import PageParams


class GISService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        authz: AuthorizationService,
        datasets: DatasetRepository,
        versions: VersionRepository,
        fields: FieldRepository,
        records: RecordRepository,
        settings: Settings,
    ) -> None:
        self.session = session
        self.authz = authz
        self.datasets = datasets
        self.versions = versions
        self.fields = fields
        self.records = records
        self.settings = settings

    # Capas y estilos ----------------------------------------------------

    async def list_layers(self, actor: Actor) -> list[dict[str, Any]]:
        datasets, _ = await self.datasets.list_all(
            actor.tenant_id, PageParams(limit=200), status="active"
        )
        layers: list[dict[str, Any]] = []
        for dataset in datasets:
            if not await self.authz.can(
                actor,
                "dataset:read",
                Resource(type="dataset", id=dataset.id, dependency_id=dataset.dependency_id),
            ):
                continue
            try:
                version, fields, _geo = await self._geo_version(actor.tenant_id, dataset.id)
            except NotFoundError:
                continue
            token = self._token(dataset) if dataset.visibility != "public" else None
            layers.append(
                build_style(
                    dataset=dataset,
                    version=version,
                    fields=fields,
                    tiles_url=self._tiles_url(dataset.id, token),
                    token=token,
                    bbox=await self.records.geometry_extent(actor.tenant_id, dataset.id),
                )
            )
        return layers

    async def public_layers(self, tenant_id: UUID) -> list[dict[str, Any]]:
        datasets, _ = await self.datasets.list_all(
            tenant_id,
            PageParams(limit=200),
            status="active",
            visibility="public",
        )
        layers: list[dict[str, Any]] = []
        for dataset in datasets:
            try:
                version, fields, _geo = await self._geo_version(tenant_id, dataset.id)
            except NotFoundError:
                continue
            layers.append(
                build_style(
                    dataset=dataset,
                    version=version,
                    fields=fields,
                    tiles_url=self._tiles_url(dataset.id, None),
                    token=None,
                    bbox=await self.records.geometry_extent(tenant_id, dataset.id),
                )
            )
        return layers

    async def style(
        self,
        tenant_id: UUID,
        dataset_id: UUID,
        *,
        token: str | None,
    ) -> dict[str, Any]:
        dataset = await self._tile_dataset(tenant_id, dataset_id, token)
        version, fields, _geo = await self._geo_version(tenant_id, dataset.id)
        layer_token = token or (self._token(dataset) if dataset.visibility != "public" else None)
        return build_style(
            dataset=dataset,
            version=version,
            fields=fields,
            tiles_url=self._tiles_url(dataset.id, layer_token),
            token=layer_token,
            bbox=await self.records.geometry_extent(tenant_id, dataset.id),
        )

    async def issue_token(self, actor: Actor, dataset_id: UUID) -> dict[str, Any]:
        dataset = await self.datasets.get(actor.tenant_id, dataset_id)
        if dataset is None:
            raise NotFoundError("Dataset no encontrado.")
        if not await self.authz.can(
            actor,
            "dataset:read",
            Resource(type="dataset", id=dataset.id, dependency_id=dataset.dependency_id),
        ):
            raise NotFoundError("Dataset no encontrado.")
        await self._geo_version(actor.tenant_id, dataset.id)
        return {
            "token": self._token(dataset),
            "expires_in": self.settings.gis_tile_token_ttl_minutes * 60,
        }

    def _token(self, dataset: Dataset) -> str:
        return issue_tile_token(
            self.settings.secret_key.get_secret_value(),
            dataset_id=dataset.id,
            tenant_id=dataset.tenant_id,
            ttl_seconds=self.settings.gis_tile_token_ttl_minutes * 60,
        )

    def _tiles_url(self, dataset_id: UUID, token: str | None) -> str:
        url = f"/api/v1/gis/datasets/{dataset_id}/tiles/{{z}}/{{x}}/{{y}}"
        return f"{url}?token={token}" if token else url

    # Teselas ------------------------------------------------------------

    async def tile(
        self,
        tenant_id: UUID,
        dataset_id: UUID,
        *,
        z: int,
        x: int,
        y: int,
        token: str | None,
        filters: list[str] | None = None,
        bbox: str | None = None,
        if_none_match: str | None = None,
    ) -> tuple[bytes | None, str]:
        if z < 0 or z > 20:
            raise ValidationError("Zoom fuera de rango.")
        limit = 2**z
        if not (0 <= x < limit and 0 <= y < limit):
            raise ValidationError("Coordenadas de tesela inválidas.")
        dataset = await self._tile_dataset(tenant_id, dataset_id, token)
        version, fields, _geo = await self._geo_version(tenant_id, dataset.id)
        await self._timeout()
        public = tile_fields(fields)
        specs = parse_filters(filters, public_schema(version.schema))
        bbox_value = parse_bbox(bbox)
        query_hash = hashlib.sha256(f"{sorted(filters or [])}|{bbox or ''}".encode()).hexdigest()[
            :12
        ]
        etag = f'"{version.id}-{version.schema_hash[:12]}-{z}-{x}-{y}-{query_hash}"'
        if if_none_match and if_none_match == etag:
            return None, etag
        tolerance = 0.01 if z < 8 else 0.002 if z < 12 else 0.0005 if z < 14 else 0
        columns: list[Any] = [cast(RecordModel.id, Text).label("__id")]
        for field in public:
            columns.append(RecordModel.attributes[field.name].astext.label(field.name))
        columns.append(
            func.ST_AsMVTGeom(
                func.ST_Transform(
                    func.ST_SimplifyPreserveTopology(
                        func.ST_Force2D(RecordModel.geometry), tolerance
                    ),
                    3857,
                ),
                func.ST_TileEnvelope(z, x, y),
                4096,
                64,
                True,
            ).label("geom")
        )
        stmt = select(*columns).where(
            RecordModel.tenant_id == tenant_id,
            RecordModel.dataset_id == dataset.id,
            RecordModel.is_deleted.is_(False),
            RecordModel.geometry.is_not(None),
            RecordModel.geometry.op("&&")(func.ST_Transform(func.ST_TileEnvelope(z, x, y), 4326)),
        )
        stmt = apply_filters(stmt, version.schema, specs)
        stmt = apply_bbox(stmt, bbox_value)
        tile = stmt.order_by(RecordModel.id).limit(self.settings.gis_tile_max_features).cte("tile")
        payload = await self.session.scalar(
            select(func.ST_AsMVT(literal_column("tile"), "layer", 4096, "geom")).select_from(tile)
        )
        return (bytes(payload) if payload else b""), etag

    async def _tile_dataset(self, tenant_id: UUID, dataset_id: UUID, token: str | None) -> Dataset:
        dataset = await self.datasets.get(tenant_id, dataset_id)
        if dataset is None or dataset.status != "active":
            raise NotFoundError("Dataset no encontrado.")
        if dataset.visibility != "public":
            if not token:
                raise NotFoundError("Dataset no encontrado.")
            try:
                verify_tile_token(
                    self.settings.secret_key.get_secret_value(),
                    token,
                    dataset_id=dataset.id,
                    tenant_id=tenant_id,
                )
            except ForbiddenError as exc:
                # No revelar la existencia de capas privadas a quien no tiene token.
                raise NotFoundError("Dataset no encontrado.") from exc
        return dataset

    async def _geo_version(
        self, tenant_id: UUID, dataset_id: UUID
    ) -> tuple[DatasetVersion, list[DatasetField], DatasetField]:
        version = await self.versions.published(dataset_id)
        if version is None:
            raise NotFoundError("Dataset sin versión publicada.")
        fields = await self.fields.list_for_version(version.id)
        geo = geo_field(fields)
        if geo is None or not geo.is_public:
            raise NotFoundError("El dataset no tiene geometría pública.")
        return version, fields, geo

    # Análisis -----------------------------------------------------------

    async def area(self, geometry: dict[str, Any], *, crs: str | None = None) -> dict[str, Any]:
        srid = _srid(crs or self.settings.gis_measurement_crs)
        await self._timeout()
        try:
            row = (
                await self.session.execute(
                    select(
                        func.ST_Area(
                            func.ST_Transform(
                                func.ST_SetSRID(
                                    func.ST_GeomFromGeoJSON(json.dumps(geometry)), 4326
                                ),
                                srid,
                            )
                        ),
                        func.ST_Perimeter(
                            func.ST_Transform(
                                func.ST_SetSRID(
                                    func.ST_GeomFromGeoJSON(json.dumps(geometry)), 4326
                                ),
                                srid,
                            )
                        ),
                    )
                )
            ).one()
        except DBAPIError as exc:
            raise _gis_error(exc) from exc
        return {
            "area": float(row[0] or 0),
            "perimeter": float(row[1] or 0),
            "crs": f"EPSG:{srid}",
        }

    async def buffer(
        self,
        actor: Actor,
        dataset_id: UUID,
        *,
        geometry: dict[str, Any],
        distance_m: float,
        limit: int = 500,
    ) -> dict[str, Any]:
        if distance_m <= 0 or distance_m > 100_000:
            raise ValidationError("La distancia debe estar entre 0 y 100 000 metros.")
        dataset = await self._read_dataset(actor, dataset_id)
        _version, _fields, _geo = await self._geo_version(actor.tenant_id, dataset.id)
        await self._timeout()
        sql = text(
            """
            SELECT count(*) FROM public.records
            WHERE tenant_id = :tenant_id AND dataset_id = :dataset_id
              AND is_deleted = false AND geometry IS NOT NULL
              AND ST_Intersects(
                geometry,
                ST_Buffer(
                  ST_GeomFromGeoJSON(:geometry)::geography,
                  :distance
                )::geometry
              )
            """
        )
        params = {
            "tenant_id": actor.tenant_id,
            "dataset_id": dataset.id,
            "geometry": json.dumps(geometry),
            "distance": distance_m,
        }
        try:
            total = int((await self.session.execute(sql, params)).scalar_one())
        except DBAPIError as exc:
            raise _gis_error(exc) from exc
        return {"count": total, "limit": min(max(limit, 1), 1000)}

    async def within(
        self,
        actor: Actor,
        dataset_id: UUID,
        *,
        geometry: dict[str, Any],
        limit: int = 500,
    ) -> dict[str, Any]:
        dataset = await self._read_dataset(actor, dataset_id)
        version, fields, _geo = await self._geo_version(actor.tenant_id, dataset.id)
        await self._timeout()
        sql = text(
            """
            SELECT id, attributes, ST_AsGeoJSON(geometry) AS geojson
            FROM public.records
            WHERE tenant_id = :tenant_id AND dataset_id = :dataset_id
              AND is_deleted = false AND geometry IS NOT NULL
              AND ST_Intersects(geometry, ST_GeomFromGeoJSON(:geometry))
            LIMIT :limit
            """
        )
        try:
            rows = (
                await self.session.execute(
                    sql,
                    {
                        "tenant_id": actor.tenant_id,
                        "dataset_id": dataset.id,
                        "geometry": json.dumps(geometry),
                        "limit": min(max(limit, 1), 1000),
                    },
                )
            ).all()
        except DBAPIError as exc:
            raise _gis_error(exc) from exc
        public = public_fields(fields)
        return {
            "count": len(rows),
            "items": [
                {
                    "id": str(row.id),
                    "attributes": public_record(row.attributes, version.schema),
                    "geometry": json.loads(row.geojson) if row.geojson else None,
                }
                for row in rows
            ],
            "popup_fields": [field.name for field in public],
        }

    async def nearest(
        self,
        actor: Actor,
        dataset_id: UUID,
        *,
        lon: float,
        lat: float,
        limit: int = 10,
    ) -> dict[str, Any]:
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise ValidationError("Coordenadas inválidas.")
        dataset = await self._read_dataset(actor, dataset_id)
        version, _fields, _geo = await self._geo_version(actor.tenant_id, dataset.id)
        await self._timeout()
        sql = text(
            """
            SELECT id, attributes, ST_AsGeoJSON(geometry) AS geojson,
                   ST_Distance(
                     geometry::geography,
                     ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography
                   ) AS distance
            FROM public.records
            WHERE tenant_id = :tenant_id AND dataset_id = :dataset_id
              AND is_deleted = false AND geometry IS NOT NULL
            ORDER BY geometry::geography <->
              ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography
            LIMIT :limit
            """
        )
        try:
            rows = (
                await self.session.execute(
                    sql,
                    {
                        "tenant_id": actor.tenant_id,
                        "dataset_id": dataset.id,
                        "lon": lon,
                        "lat": lat,
                        "limit": min(max(limit, 1), 50),
                    },
                )
            ).all()
        except DBAPIError as exc:
            raise _gis_error(exc) from exc
        return {
            "count": len(rows),
            "items": [
                {
                    "id": str(row.id),
                    "attributes": public_record(row.attributes, version.schema),
                    "geometry": json.loads(row.geojson) if row.geojson else None,
                    "distance_m": float(row.distance or 0),
                }
                for row in rows
            ],
        }

    # Exportación --------------------------------------------------------

    async def export_layer(
        self,
        actor: Actor,
        dataset_id: UUID,
        *,
        fmt: str,
        filters: list[str] | None = None,
        bbox: str | None = None,
    ) -> tuple[str, str, bytes]:
        dataset = await self._read_dataset(actor, dataset_id)
        version, fields, _geo = await self._geo_version(actor.tenant_id, dataset.id)
        return await self._export_dataset(
            tenant_id=actor.tenant_id,
            dataset=dataset,
            version=version,
            fields=fields,
            fmt=fmt,
            filters=filters,
            bbox=bbox,
        )

    async def public_export(
        self,
        tenant_id: UUID,
        dataset_id: UUID,
        *,
        fmt: str,
        filters: list[str] | None = None,
        bbox: str | None = None,
    ) -> tuple[str, str, bytes]:
        dataset = await self.datasets.get(tenant_id, dataset_id)
        if dataset is None or dataset.status != "active" or dataset.visibility != "public":
            raise NotFoundError("Dataset no encontrado.")
        version, fields, _geo = await self._geo_version(tenant_id, dataset.id)
        return await self._export_dataset(
            tenant_id=tenant_id,
            dataset=dataset,
            version=version,
            fields=fields,
            fmt=fmt,
            filters=filters,
            bbox=bbox,
        )

    async def _export_dataset(
        self,
        *,
        tenant_id: UUID,
        dataset: Dataset,
        version: DatasetVersion,
        fields: list[DatasetField],
        fmt: str,
        filters: list[str] | None,
        bbox: str | None,
    ) -> tuple[str, str, bytes]:
        specs = parse_filters(filters, public_schema(version.schema))
        records, _next, _total = await self.records.list_records(
            tenant_id=tenant_id,
            dataset_id=dataset.id,
            schema=version.schema,
            filters=specs,
            query=None,
            bbox=parse_bbox(bbox),
            sort_field="updated_at",
            direction="desc",
            cursor=None,
            limit=50_000,
        )
        public = public_fields(fields)
        if fmt == "geojson":
            content = _geojson(records, version.schema, public)
            return "application/geo+json", f"{dataset.slug}.geojson", content
        if fmt == "kml":
            content = _kml(records, version.schema)
            return "application/vnd.google-earth.kml+xml", f"{dataset.slug}.kml", content
        if fmt == "shapefile":
            content = _shapefile(records, version.schema, public)
            return "application/zip", f"{dataset.slug}.zip", content
        raise ValidationError("Formato de exportación no soportado.")

    # WMS ----------------------------------------------------------------

    async def wms_capabilities(self, url: str) -> tuple[str, bytes]:
        await self._validate_wms(url)
        _url, content, content_type = await self._wms_get(
            url, max_bytes=5 * 1024**2, timeout=15
        )
        return content_type or "application/xml", content

    async def wms_proxy(self, url: str) -> tuple[str, bytes]:
        await self._validate_wms(url)
        _url, content, content_type = await self._wms_get(
            url, max_bytes=20 * 1024**2, timeout=20
        )
        return content_type or "application/octet-stream", content

    async def _wms_get(
        self, url: str, *, max_bytes: int, timeout: float
    ) -> tuple[str, bytes, str]:
        try:
            return await safe_get(url, max_bytes=max_bytes, timeout=timeout)
        except ValidationError as exc:
            if str(exc).startswith("El origen respondió"):
                raise UpstreamError(str(exc)) from exc
            raise

    async def _validate_wms(self, url: str) -> None:
        await validate_public_url(url)
        host = (urlsplit_host(url) or "").lower()
        allowlist = [item.lower() for item in self.settings.gis_wms_allowlist_list]
        if not allowlist:
            raise ForbiddenError("El proxy WMS no tiene hosts permitidos configurados.")
        if not any(
            host == allowed or (allowed.startswith("*.") and host.endswith(allowed[1:]))
            for allowed in allowlist
        ):
            raise ForbiddenError("El host WMS no está en la allowlist.")

    async def _read_dataset(self, actor: Actor, dataset_id: UUID) -> Dataset:
        dataset = await self.datasets.get(actor.tenant_id, dataset_id)
        if dataset is None:
            raise NotFoundError("Dataset no encontrado.")
        if not await self.authz.can(
            actor,
            "dataset:read",
            Resource(type="dataset", id=dataset.id, dependency_id=dataset.dependency_id),
        ):
            raise NotFoundError("Dataset no encontrado.")
        return dataset

    async def _timeout(self) -> None:
        await self.session.execute(text("SET LOCAL statement_timeout = '5000ms'"))


def _srid(value: str) -> int:
    text_value = value.upper().replace("EPSG:", "").strip()
    try:
        srid = int(text_value)
    except ValueError as exc:
        raise ValidationError("CRS de medición inválido.") from exc
    if srid <= 0:
        raise ValidationError("CRS de medición inválido.")
    return srid


def _gis_error(exc: DBAPIError) -> NexoError:
    message = str(exc).lower()
    if "timeout" in message or "canceling statement" in message:
        return NexoError(
            "La consulta espacial excedió el tiempo máximo. Acota el área o los filtros.",
            code="gis-timeout",
            status_code=504,
            title="Consulta espacial agotó el tiempo",
        )
    return ValidationError(
        "No se pudo ejecutar la consulta espacial.",
        errors=[{"field": "gis", "code": "error", "message": str(exc)[:200]}],
    )


def urlsplit_host(url: str) -> str | None:
    from urllib.parse import urlsplit

    return urlsplit(url).hostname


def _public_attributes(schema: dict[str, Any], record: Any) -> dict[str, Any]:
    return public_record(record.attributes, schema)


def _geojson(records: list[Any], schema: dict[str, Any], fields: list[DatasetField]) -> bytes:
    features = [
        {
            "type": "Feature",
            "id": str(record.id),
            "geometry": record.geometry,
            "properties": _public_attributes(schema, record),
        }
        for record in records
        if record.geometry
    ]
    return json.dumps(
        {"type": "FeatureCollection", "features": features}, ensure_ascii=False, default=str
    ).encode("utf-8")


def _kml(records: list[Any], schema: dict[str, Any]) -> bytes:
    placemarks: list[str] = []
    for record in records:
        geometry = record.geometry
        if not geometry:
            continue
        kind = geometry.get("type")
        coordinates = geometry.get("coordinates") or []
        if kind == "Point":
            body = f"<Point><coordinates>{coordinates[0]},{coordinates[1]},0</coordinates></Point>"
        elif kind == "LineString":
            body = (
                "<LineString><coordinates>"
                + " ".join(f"{item[0]},{item[1]},0" for item in coordinates)
                + "</coordinates></LineString>"
            )
        elif kind == "Polygon":

            def ring_coordinates(ring: list[Any]) -> str:
                return (
                    "<LinearRing><coordinates>"
                    + " ".join(f"{item[0]},{item[1]},0" for item in ring)
                    + "</coordinates></LinearRing>"
                )

            outer = coordinates[0] if coordinates else []
            holes = "".join(
                f"<innerBoundaryIs>{ring_coordinates(ring)}</innerBoundaryIs>"
                for ring in coordinates[1:]
            )
            body = (
                f"<Polygon><outerBoundaryIs>{ring_coordinates(outer)}"
                f"</outerBoundaryIs>{holes}</Polygon>"
            )
        else:
            continue
        attributes = _public_attributes(schema, record)
        label = str(attributes.get("nombre") or attributes.get("codigo") or record.id)
        placemarks.append(f"<Placemark><name>{_xml(label)}</name>{body}</Placemark>")
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
        + "".join(placemarks)
        + "</Document></kml>"
    )
    return document.encode("utf-8")


def _shapefile(records: list[Any], schema: dict[str, Any], fields: list[DatasetField]) -> bytes:
    with TemporaryDirectory(prefix="nexo-gis-") as temp:
        base = Path(temp) / "layer"
        shape_type = shapefile.POINT
        for record in records:
            if record.geometry:
                kind = record.geometry.get("type")
                if kind in {"LineString", "MultiLineString"}:
                    shape_type = shapefile.POLYLINE
                elif kind in {"Polygon", "MultiPolygon"}:
                    shape_type = shapefile.POLYGON
                break
        writer = shapefile.Writer(str(base), shapeType=shape_type)
        columns: list[tuple[str, DatasetField]] = []
        used: set[str] = set()
        for field in fields:
            base_name = re.sub(r"[^A-Za-z0-9_]", "_", field.name)[:10] or "campo"
            column = base_name
            counter = 1
            while column.lower() in used:
                column = f"{base_name[:8]}{counter}"[:10]
                counter += 1
            used.add(column.lower())
            columns.append((column, field))
            numeric = field.type in {"integer", "number"}
            writer.field(
                column,
                "N" if numeric else "C",
                size=20 if numeric else 254,
                decimal=4 if numeric else 0,
            )
        for record in records:
            if not record.geometry:
                continue
            kind = record.geometry.get("type")
            coordinates = record.geometry.get("coordinates") or []
            if kind == "Point":
                writer.point(coordinates[0], coordinates[1])
            elif kind == "LineString":
                writer.line([coordinates])
            elif kind == "Polygon":
                writer.poly([coordinates])
            elif kind == "MultiPolygon":
                writer.poly(coordinates)
            else:
                continue
            attrs = _public_attributes(schema, record)
            writer.record(
                *[
                    json.dumps(attrs.get(field.name), ensure_ascii=False)
                    if isinstance(attrs.get(field.name), (dict, list))
                    else attrs.get(field.name)
                    for _column, field in columns
                ]
            )
        writer.close()
        (Path(temp) / "layer.prj").write_text(CRS.from_epsg(4326).to_wkt(), encoding="utf-8")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for extension in (".shp", ".shx", ".dbf", ".prj"):
                file_path = Path(temp) / f"layer{extension}"
                if file_path.exists():
                    archive.write(file_path, f"layer{extension}")
        return buffer.getvalue()


def _xml(value: str) -> str:
    return (
        value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )
