from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

from sqlalchemy import Text, cast, func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.catalog.domain.models import Dataset, DatasetField, DatasetVersion
from nexo.explorer.domain.indicators import derived_refs
from nexo.explorer.domain.spec import ThematicSpec
from nexo.explorer.infrastructure.query import value_expression
from nexo.gis.domain.style import public_schema, tile_fields
from nexo.records.infrastructure.models import RecordModel
from nexo.records.infrastructure.query import apply_filters, parse_filters
from nexo.shared.domain.errors import ValidationError


async def build_tile(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    dataset: Dataset,
    version: DatasetVersion,
    fields: list[DatasetField],
    spec: ThematicSpec,
    z: int,
    x: int,
    y: int,
    max_features: int,
    if_none_match: str | None,
    aggregation_expression: Any | None = None,
    source_version_id: UUID | None = None,
) -> tuple[bytes | None, str]:
    if z < 0 or z > 20:
        raise ValidationError("Zoom fuera de rango.")
    limit = 2**z
    if not (0 <= x < limit and 0 <= y < limit):
        raise ValidationError("Coordenadas de tesela inválidas.")

    public = public_schema(version.schema)
    schema_fields = {str(item["name"]): item for item in public["fields"]}
    specs = parse_filters(list(spec.filters), public)
    spec_hash = hashlib.sha256(spec.canonical().encode()).hexdigest()[:12]
    source_suffix = f"-{source_version_id}" if source_version_id is not None else ""
    etag = (
        f'"{version.id}-{version.schema_hash[:12]}-{z}-{x}-{y}-'
        f'{spec_hash}{source_suffix}"'
    )
    if if_none_match and if_none_match == etag:
        return None, etag

    tolerance = 0.01 if z < 8 else 0.002 if z < 12 else 0.0005 if z < 14 else 0
    columns: list[Any] = [cast(RecordModel.id, Text).label("__id")]
    for field in tile_fields(fields):
        columns.append(RecordModel.attributes[field.name].astext.label(field.name))
    if aggregation_expression is not None:
        columns.append(aggregation_expression.label("__agg"))
    else:
        for ref, property_name in derived_refs(spec):
            columns.append(value_expression(ref, schema_fields).label(property_name))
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
        RecordModel.geometry.op("&&")(
            func.ST_Transform(func.ST_TileEnvelope(z, x, y), 4326)
        ),
    )
    stmt = apply_filters(stmt, public, specs)
    tile = stmt.order_by(RecordModel.id).limit(max_features).cte("tile")
    payload = await session.scalar(
        select(func.ST_AsMVT(literal_column("tile"), "layer", 4096, "geom")).select_from(
            tile
        )
    )
    return (bytes(payload) if payload else b""), etag
