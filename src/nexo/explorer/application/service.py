from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.application.service import AuthorizationService
from nexo.authorization.domain.models import Actor, Resource
from nexo.bootstrap.settings import Settings
from nexo.catalog.domain.models import Dataset, DatasetField, DatasetVersion
from nexo.catalog.infrastructure.repositories import (
    DatasetRepository,
    FieldRepository,
    VersionRepository,
)
from nexo.explorer.domain import aggregation, classification, indicators, palettes
from nexo.explorer.domain.spec import (
    DERIVED_KINDS,
    HISTOGRAM_BINS,
    MAX_CATEGORICAL_DISTINCT,
    MAX_CLASSES,
    MAX_DATASETS,
    MAX_FILTERS,
    MAX_SPEC_BYTES,
    MIN_CLASSES,
    SPEC_VERSION,
    SpecError,
    ThematicSpec,
    ValueRef,
    decode_spec_token,
    field_role,
    parse_spec,
    value_slots,
)
from nexo.explorer.domain.widget import validate_map_widget_config
from nexo.explorer.infrastructure import query, tiles
from nexo.explorer.infrastructure.aggregation import aggregate_expression
from nexo.gis.domain.style import geo_field, public_schema, tile_fields
from nexo.records.infrastructure.query import FilterSpec, parse_filters
from nexo.records.infrastructure.repositories import RecordRepository
from nexo.shared.domain.errors import NotFoundError, ValidationError
from nexo.shared.infrastructure.rate_limit import RedisCache

NO_DATA_COLOR = "#9ca3af"

KINDS_CATALOG = [
    {
        "id": "graduated",
        "label": "Graduado",
        "palette_types": ["sequential", "diverging"],
        "geometry": ["point", "line", "polygon"],
    },
    {
        "id": "categorical",
        "label": "Categórico",
        "palette_types": ["categorical"],
        "geometry": ["point", "line", "polygon"],
    },
    {
        "id": "bivariate",
        "label": "Bivariado",
        "palette_types": ["bivariate"],
        "geometry": ["point", "line", "polygon"],
    },
    {
        "id": "proportional",
        "label": "Símbolos proporcionales",
        "palette_types": ["sequential", "diverging"],
        "geometry": ["point"],
    },
    {
        "id": "color_size",
        "label": "Color + tamaño",
        "palette_types": ["sequential", "diverging"],
        "geometry": ["point"],
    },
    {
        "id": "heatmap",
        "label": "Mapa de calor",
        "palette_types": ["heat"],
        "geometry": ["point"],
    },
]

METHODS_CATALOG = [
    {"id": "equal", "label": "Intervalos iguales"},
    {"id": "quantile", "label": "Cuantiles"},
    {"id": "jenks", "label": "Naturales (Jenks)"},
    {"id": "stddev", "label": "Desviación estándar"},
    {"id": "manual", "label": "Umbrales manuales"},
    {"id": "continuous", "label": "Gradiente continuo"},
]


class ExplorerService:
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
        cache: RedisCache | None = None,
    ) -> None:
        self.session = session
        self.authz = authz
        self.datasets = datasets
        self.versions = versions
        self.fields = fields
        self.records = records
        self.settings = settings
        self.cache = cache

    # Catálogo y metadatos ------------------------------------------------

    def catalog(self) -> dict[str, Any]:
        return {
            "spec_version": SPEC_VERSION,
            "kinds": KINDS_CATALOG,
            "methods": METHODS_CATALOG,
            "derived_kinds": list(DERIVED_KINDS),
            "palettes": palettes.palette_catalog(),
            "limits": {
                "max_filters": MAX_FILTERS,
                "min_classes": MIN_CLASSES,
                "max_classes": MAX_CLASSES,
                "histogram_bins": HISTOGRAM_BINS,
                "max_categorical_distinct": MAX_CATEGORICAL_DISTINCT,
                "max_spec_bytes": MAX_SPEC_BYTES,
                "max_datasets": MAX_DATASETS,
                "jenks_exact_max_values": self.settings.explorer_jenks_exact_max_values,
            },
        }

    async def metadata(self, actor: Actor, dataset_id: UUID) -> dict[str, Any]:
        dataset, version, fields, geo = await self._load(actor, dataset_id)
        bbox = await self.records.geometry_extent(actor.tenant_id, dataset.id)
        themable = [
            field for field in tile_fields(fields) if field_role(field.type) is not None
        ]
        return {
            "dataset": self._dataset_payload(dataset, version, geo, bbox),
            "fields": [
                {
                    "name": field.name,
                    "label": field.label,
                    "type": field.type,
                    "role": field_role(field.type),
                }
                for field in themable
            ],
            "filter_fields": [
                {"name": field.name, "label": field.label, "type": field.type}
                for field in tile_fields(fields)
            ],
        }

    # Análisis temático ---------------------------------------------------

    async def analyze(
        self, actor: Actor, dataset_id: UUID, raw_spec: object
    ) -> dict[str, Any]:
        dataset, version, fields, geo = await self._load(actor, dataset_id)
        return await self._analyze(
            dataset, version, fields, geo, raw_spec, actor=actor, public_only=False
        )

    async def analyze_public(
        self, tenant_id: UUID, dataset_id: UUID, raw_spec: object
    ) -> dict[str, Any]:
        dataset, version, fields, geo = await self._load_public(tenant_id, dataset_id)
        return await self._analyze(
            dataset, version, fields, geo, raw_spec, actor=None, public_only=True
        )

    async def validate_map_widget_public(
        self, tenant_id: UUID, dataset_id: UUID, raw_config: object
    ) -> dict[str, Any]:
        dataset, version, fields, geo = await self._load_public(tenant_id, dataset_id)
        normalized = validate_map_widget_config(
            raw_config, schema=version.schema, geometry_role=geo.geo_role
        )
        spec, _public, _schema_fields, _resolved = self._resolve_spec(
            normalized["theme"], version, fields, geo
        )
        if spec.source is not None:
            try:
                await self._resolve_aggregation(
                    spec=spec,
                    target_dataset=dataset,
                    target_geo=geo,
                    tenant_id=tenant_id,
                    public_only=True,
                    actor=None,
                )
            except NotFoundError as exc:
                raise ValidationError(
                    "El dataset origen de la agregación debe ser público y estar disponible."
                ) from exc
        return normalized

    def _resolve_spec(
        self,
        raw_spec: object,
        version: DatasetVersion,
        fields: list[DatasetField],
        geo: DatasetField,
    ) -> tuple[ThematicSpec, dict[str, Any], dict[str, dict[str, Any]], list[dict[str, Any]]]:
        public = public_schema(version.schema)
        schema_fields = {str(item["name"]): item for item in public["fields"]}
        field_types = {
            field.name: field.type
            for field in tile_fields(fields)
            if field.name in schema_fields and field_role(field.type) is not None
        }
        labels = {field.name: field.label for field in fields}
        try:
            spec = parse_spec(
                raw_spec,
                field_types=field_types,
                schema=public,
                parse_filters=parse_filters,
                geometry_role=geo.geo_role,
            )
        except SpecError as exc:
            raise ValidationError(str(exc)) from exc
        resolved = indicators.resolved_fields(
            spec, labels=labels, field_types=field_types
        )
        return spec, public, schema_fields, resolved

    async def _analyze(
        self,
        dataset: Dataset,
        version: DatasetVersion,
        fields: list[DatasetField],
        geo: DatasetField,
        raw_spec: object,
        *,
        actor: Actor | None,
        public_only: bool,
    ) -> dict[str, Any]:
        spec, public, schema_fields, resolved = self._resolve_spec(
            raw_spec, version, fields, geo
        )
        slot_refs = dict(value_slots(spec))
        aggregation_expression: Any | None = None
        source_version_id: UUID | None = None
        if spec.source is not None:
            source_entry, aggregation_expression, source_version_id = (
                await self._resolve_aggregation(
                    spec=spec,
                    target_dataset=dataset,
                    target_geo=geo,
                    tenant_id=dataset.tenant_id,
                    public_only=public_only,
                    actor=actor,
                )
            )
            resolved = [source_entry]
        cache_key = (
            f"explorer:{dataset.tenant_id}:{dataset.id}:{version.id}:"
            f"{hashlib.sha256(spec.canonical().encode()).hexdigest()[:16]}"
        )
        if source_version_id is not None:
            cache_key += f":src:{source_version_id}"
        if self.cache is not None:
            cached = await self.cache.get_json(cache_key)
            if cached is not None:
                return {**cached, "cached": True}

        specs: list[FilterSpec] = parse_filters(list(spec.filters), public)
        palette = palettes.get_palette(spec.palette)
        if palette is None:
            raise ValidationError("La paleta seleccionada no existe.")
        bbox = await self.records.geometry_extent(dataset.tenant_id, dataset.id)
        context: dict[str, Any] = {
            "dataset": dataset,
            "version": version,
            "public": public,
            "schema_fields": schema_fields,
            "specs": specs,
        }

        size_payload: dict[str, Any] | None = None
        stats_y: dict[str, Any] | None = None
        histogram_y: dict[str, Any] | None = None
        no_data_count = 0

        if spec.kind == "categorical":
            field_ref = slot_refs["field"]
            counts, nulls = await query.categorical_counts(
                self.session,
                tenant_id=dataset.tenant_id,
                dataset_id=dataset.id,
                schema=public,
                field=schema_fields[str(field_ref.field)],
                specs=specs,
            )
            colors = palettes.sample_colors(palette, max(1, len(counts)))
            categories = [
                {
                    "value": value,
                    "label": value,
                    "count": count,
                    "color": colors[index % len(colors)],
                }
                for index, (value, count) in enumerate(counts)
            ]
            total = sum(count for _value, count in counts) + nulls
            stats: dict[str, Any] = {
                "count": total,
                "nulls": nulls,
                "min": None,
                "max": None,
                "mean": None,
                "stddev": None,
            }
            histogram = None
            classification_payload: dict[str, Any] = {
                "type": "categorical",
                "categories": categories,
                "sampled": False,
            }
            no_data_count = nulls

        elif spec.kind == "heatmap":
            stats, histogram, weight_total = await self._heatmap_stats(
                context, spec, slot_refs.get("field")
            )
            if weight_total is not None:
                no_data_count = stats["nulls"]
            classification_payload = {
                "type": "heatmap",
                "stops": palettes.palette_stops(palette, invert=spec.invert),
                "sampled": False,
            }

        elif spec.kind == "bivariate":
            x_ref = slot_refs["field_x"]
            y_ref = slot_refs["field_y"]
            x_result = await self._classify_quantitative(
                context,
                ref=x_ref,
                palette=palette,
                method=str(spec.method),
                classes=int(spec.classes or 3),
                manual_breaks=spec.breaks_x,
            )
            y_result = await self._classify_quantitative(
                context,
                ref=y_ref,
                palette=palette,
                method=str(spec.method),
                classes=int(spec.classes or 3),
                manual_breaks=spec.breaks_y,
            )
            x_classes = x_result["classification"]["classes"]
            y_classes = y_result["classification"]["classes"]
            breaks_x = [float(item["upper"]) for item in x_classes[:-1]]
            breaks_y = [float(item["upper"]) for item in y_classes[:-1]]
            matrix_counts = await query.bivariate_matrix(
                self.session,
                tenant_id=dataset.tenant_id,
                dataset_id=dataset.id,
                schema=public,
                expressions=(
                    query.value_expression(x_ref, schema_fields),
                    query.value_expression(y_ref, schema_fields),
                ),
                breaks_x=breaks_x,
                breaks_y=breaks_y,
                specs=specs,
            )
            palette_colors = palettes.palette_colors(palette)
            classes_x = len(breaks_x) + 1
            classes_y = len(breaks_y) + 1
            cells: list[dict[str, Any]] = []
            for iy in range(classes_y):
                for ix in range(classes_x):
                    color_index = iy * classes_x + ix
                    color = (
                        palette_colors[color_index]
                        if color_index < len(palette_colors)
                        else palette_colors[-1]
                    )
                    cells.append(
                        {
                            "ix": ix,
                            "iy": iy,
                            "count": matrix_counts[iy * classes_x + ix],
                            "color": color,
                        }
                    )
            classification_payload = {
                "type": "bivariate",
                "x": {"classes": x_classes},
                "y": {"classes": y_classes},
                "matrix": cells,
                "sampled": bool(
                    x_result["classification"].get("sampled")
                    or y_result["classification"].get("sampled")
                ),
            }
            stats = x_result["stats"]
            histogram = x_result["histogram"]
            stats_y = y_result["stats"]
            histogram_y = y_result["histogram"]
            no_data_count = max(0, int(stats["count"]) - sum(matrix_counts))

        elif spec.kind == "proportional":
            result = await self._classify_quantitative(
                context,
                ref=slot_refs["field"],
                palette=palette,
                method="continuous",
                classes=None,
                manual_breaks=None,
                invert=spec.invert,
            )
            stats = result["stats"]
            histogram = result["histogram"]
            no_data_count = stats["nulls"]
            minimum = float(result["minimum"])
            maximum = float(result["maximum"])
            min_px, max_px = spec.size or (4, 18)
            size_payload = {
                "min": minimum,
                "max": maximum,
                "min_px": min_px,
                "max_px": max_px,
            }
            classification_payload = {
                "type": "proportional",
                "min": minimum,
                "max": maximum,
                "stops": palettes.palette_stops(palette, invert=spec.invert),
                "sampled": False,
            }

        elif spec.kind == "color_size":
            result = await self._classify_quantitative(
                context,
                ref=slot_refs["field"],
                palette=palette,
                method=str(spec.method),
                classes=spec.classes,
                manual_breaks=spec.breaks,
                invert=spec.invert,
            )
            size_ref = slot_refs["size_field"]
            size_overview = await query.numeric_overview(
                self.session,
                tenant_id=dataset.tenant_id,
                dataset_id=dataset.id,
                schema=public,
                expression=query.value_expression(size_ref, schema_fields),
                specs=specs,
            )
            if int(size_overview["non_null"]) == 0:
                raise ValidationError(
                    "El campo de tamaño no tiene valores numéricos para clasificar."
                )
            stats = result["stats"]
            histogram = result["histogram"]
            classification_payload = result["classification"]
            no_data_count = stats["nulls"]
            min_px, max_px = spec.size or (4, 18)
            size_payload = {
                "min": float(size_overview["min"]),
                "max": float(size_overview["max"]),
                "min_px": min_px,
                "max_px": max_px,
            }

        else:
            result = await self._classify_quantitative(
                context,
                ref=slot_refs.get("field"),
                expression=aggregation_expression,
                palette=palette,
                method=str(spec.method),
                classes=spec.classes,
                manual_breaks=spec.breaks,
                invert=spec.invert,
            )
            stats = result["stats"]
            histogram = result["histogram"]
            classification_payload = result["classification"]
            no_data_count = stats["nulls"]

        fields_payload = [
            {"ref": item["ref"], "label": item["label"], "type": item["type"]}
            for item in resolved
        ]
        payload: dict[str, Any] = {
            "spec": spec.to_dict(),
            "dataset": self._dataset_payload(dataset, version, geo, bbox),
            "fields": fields_payload,
            "resolved": resolved,
            "stats": stats,
            "histogram": histogram,
            "classification": classification_payload,
            "no_data": {"count": no_data_count, "color": NO_DATA_COLOR},
            "palette": palette.to_catalog_entry(),
            "cached": False,
        }
        if size_payload is not None:
            payload["size"] = size_payload
        if stats_y is not None:
            payload["stats_y"] = stats_y
        if histogram_y is not None:
            payload["histogram_y"] = histogram_y
        if self.cache is not None:
            await self.cache.set_json(
                cache_key,
                payload,
                self.settings.explorer_cache_ttl_seconds,
            )
        return payload

    async def _resolve_aggregation(
        self,
        *,
        spec: ThematicSpec,
        target_dataset: Dataset,
        target_geo: DatasetField,
        tenant_id: UUID,
        public_only: bool,
        actor: Actor | None,
    ) -> tuple[dict[str, Any], Any, UUID]:
        source = spec.source
        if source is None:
            raise ValidationError("La spec no contiene agregación espacial.")
        if (target_geo.geo_role or "polygon") != "polygon":
            raise ValidationError(
                "La agregación espacial requiere una capa de polígonos como destino."
            )
        if source.dataset_id == str(target_dataset.id):
            raise ValidationError(
                "El dataset origen de la agregación debe ser distinto al destino."
            )
        try:
            source_id = UUID(source.dataset_id)
        except ValueError as exc:
            raise ValidationError("El dataset origen de la agregación no es válido.") from exc
        if public_only:
            (
                _source_dataset,
                source_version,
                source_fields,
                source_geo,
            ) = await self._load_public(tenant_id, source_id)
        else:
            if actor is None:
                raise NotFoundError("Dataset origen no disponible.")
            (
                _source_dataset,
                source_version,
                source_fields,
                source_geo,
            ) = await self._load(actor, source_id)
        if (source_geo.geo_role or "") != "point":
            raise ValidationError(
                "El dataset origen de la agregación debe ser de puntos."
            )
        source_public = public_schema(source_version.schema)
        source_schema_fields = {
            str(item["name"]): item for item in source_public["fields"]
        }
        numeric_field_types = {
            field.name: field.type
            for field in tile_fields(source_fields)
            if field.name in source_schema_fields
            and field_role(field.type) == "numeric"
        }
        field_def: dict[str, Any] | None = None
        field_label: str | None = None
        if source.op != "count":
            if source.field is None or source.field not in numeric_field_types:
                raise ValidationError(
                    f"El campo '{source.field}' no existe o no es numérico en el dataset origen."
                )
            field_def = source_schema_fields[source.field]
            field_meta = next(
                (field for field in source_fields if field.name == source.field), None
            )
            field_label = field_meta.label if field_meta else source.field
        source_specs = parse_filters(list(source.filters), source_public)
        expression = aggregate_expression(
            tenant_id=tenant_id,
            source=source,
            schema=source_public,
            field_def=field_def,
            specs=source_specs,
        )
        entry = {
            "slot": "field",
            "ref": aggregation.aggregation_ref(source),
            "label": aggregation.aggregation_label(source, field_label),
            "type": "number",
            "property": "__agg",
        }
        return entry, expression, source_version.id

    async def _heatmap_stats(
        self,
        context: dict[str, Any],
        spec: ThematicSpec,
        weight_ref: ValueRef | None,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, int | None]:
        dataset: Dataset = context["dataset"]
        public: dict[str, Any] = context["public"]
        specs: list[FilterSpec] = context["specs"]
        if weight_ref is None:
            total = await query.count_records(
                self.session,
                tenant_id=dataset.tenant_id,
                dataset_id=dataset.id,
                schema=public,
                specs=specs,
            )
            stats = {
                "count": total,
                "nulls": 0,
                "min": None,
                "max": None,
                "mean": None,
                "stddev": None,
            }
            return stats, None, None
        result = await self._classify_quantitative(
            context,
            ref=weight_ref,
            palette=palettes.get_palette("heat:default"),
            method="continuous",
            classes=None,
            manual_breaks=None,
        )
        return result["stats"], result["histogram"], int(result["total"])

    async def _breaks(
        self,
        *,
        context: dict[str, Any],
        expression: Any,
        method: str,
        classes: int,
        manual_breaks: tuple[float, ...] | None,
        overview: dict[str, Any],
        minimum: float,
        maximum: float,
        mean: float,
        stddev: float,
    ) -> tuple[list[float], bool]:
        dataset: Dataset = context["dataset"]
        public: dict[str, Any] = context["public"]
        specs: list[FilterSpec] = context["specs"]
        if method == "manual":
            try:
                classification.validate_manual_breaks(
                    manual_breaks or (), minimum, maximum
                )
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc
            return list(manual_breaks or ()), False
        if maximum <= minimum:
            return [], False
        if method == "equal":
            return classification.equal_breaks(minimum, maximum, classes), False
        if method == "quantile":
            fractions = [index / classes for index in range(1, classes)]
            values = await query.quantile_values(
                self.session,
                tenant_id=dataset.tenant_id,
                dataset_id=dataset.id,
                schema=public,
                expression=expression,
                specs=specs,
                fractions=fractions,
            )
            return classification.quantile_breaks(values, minimum, maximum), False
        if method == "stddev":
            return (
                classification.stddev_breaks(minimum, maximum, mean, stddev, classes),
                False,
            )
        # jenks
        non_null = int(overview["non_null"])
        cap = self.settings.explorer_jenks_exact_max_values
        sampled = non_null > cap
        values = await query.fetch_values(
            self.session,
            tenant_id=dataset.tenant_id,
            dataset_id=dataset.id,
            schema=public,
            expression=expression,
            specs=specs,
            limit=cap if sampled else None,
        )
        return classification.jenks_breaks(values, classes), sampled

    async def _classify_quantitative(
        self,
        context: dict[str, Any],
        *,
        ref: ValueRef | None = None,
        expression: Any | None = None,
        palette: palettes.Palette | None,
        method: str,
        classes: int | None,
        manual_breaks: tuple[float, ...] | None,
        invert: bool = False,
    ) -> dict[str, Any]:
        dataset: Dataset = context["dataset"]
        public: dict[str, Any] = context["public"]
        schema_fields: dict[str, dict[str, Any]] = context["schema_fields"]
        specs: list[FilterSpec] = context["specs"]
        if expression is None:
            if ref is None:
                raise ValidationError("La clasificación requiere un campo o una agregación.")
            expression = query.value_expression(ref, schema_fields)
        overview = await query.numeric_overview(
            self.session,
            tenant_id=dataset.tenant_id,
            dataset_id=dataset.id,
            schema=public,
            expression=expression,
            specs=specs,
        )
        non_null = int(overview["non_null"])
        if non_null == 0:
            raise ValidationError(
                "El campo seleccionado no tiene valores numéricos para clasificar."
            )
        minimum = float(overview["min"])
        maximum = float(overview["max"])
        mean = float(overview["mean"])
        stddev = float(overview["stddev"] or 0.0)
        total = int(overview["total"])
        stats = {
            "count": total,
            "nulls": total - non_null,
            "min": minimum,
            "max": maximum,
            "mean": mean,
            "stddev": stddev,
        }
        histogram_bins = await query.histogram_counts(
            self.session,
            tenant_id=dataset.tenant_id,
            dataset_id=dataset.id,
            schema=public,
            expression=expression,
            specs=specs,
            minimum=minimum,
            maximum=maximum,
            bins=HISTOGRAM_BINS,
        )
        histogram = {
            "bin_count": HISTOGRAM_BINS,
            "min": minimum,
            "max": maximum,
            "bins": histogram_bins,
        }
        if palette is None:
            raise ValidationError("La paleta seleccionada no existe.")
        if method == "continuous":
            classification_payload: dict[str, Any] = {
                "type": "continuous",
                "min": minimum,
                "max": maximum,
                "stops": palettes.palette_stops(palette, invert=invert),
                "sampled": False,
            }
        else:
            breaks, sampled = await self._breaks(
                context=context,
                expression=expression,
                method=method,
                classes=int(classes or 5),
                manual_breaks=manual_breaks,
                overview=overview,
                minimum=minimum,
                maximum=maximum,
                mean=mean,
                stddev=stddev,
            )
            class_counts = await query.count_classes(
                self.session,
                tenant_id=dataset.tenant_id,
                dataset_id=dataset.id,
                schema=public,
                expression=expression,
                specs=specs,
                breaks=breaks,
            )
            colors = palettes.sample_colors(palette, len(breaks) + 1, invert=invert)
            classes_payload = [
                {
                    "index": index,
                    "lower": breaks[index - 1] if index > 0 else None,
                    "upper": breaks[index] if index < len(breaks) else None,
                    "count": class_counts[index],
                    "color": colors[index],
                }
                for index in range(len(breaks) + 1)
            ]
            classification_payload = {
                "type": "stepped",
                "classes": classes_payload,
                "sampled": sampled,
            }
        return {
            "stats": stats,
            "histogram": histogram,
            "classification": classification_payload,
            "minimum": minimum,
            "maximum": maximum,
            "total": total,
        }

    # Teselas del explorador ---------------------------------------------

    async def tile(
        self,
        actor: Actor,
        dataset_id: UUID,
        *,
        z: int,
        x: int,
        y: int,
        spec_token: str,
        if_none_match: str | None = None,
    ) -> tuple[bytes | None, str]:
        dataset, version, fields, geo = await self._load(actor, dataset_id)
        return await self._tile(
            dataset,
            version,
            fields,
            geo,
            z=z,
            x=x,
            y=y,
            spec_token=spec_token,
            if_none_match=if_none_match,
            actor=actor,
            public_only=False,
        )

    async def tile_public(
        self,
        tenant_id: UUID,
        dataset_id: UUID,
        *,
        z: int,
        x: int,
        y: int,
        spec_token: str,
        if_none_match: str | None = None,
    ) -> tuple[bytes | None, str]:
        dataset, version, fields, geo = await self._load_public(tenant_id, dataset_id)
        return await self._tile(
            dataset,
            version,
            fields,
            geo,
            z=z,
            x=x,
            y=y,
            spec_token=spec_token,
            if_none_match=if_none_match,
            actor=None,
            public_only=True,
        )

    async def _tile(
        self,
        dataset: Dataset,
        version: DatasetVersion,
        fields: list[DatasetField],
        geo: DatasetField,
        *,
        z: int,
        x: int,
        y: int,
        spec_token: str,
        if_none_match: str | None,
        actor: Actor | None,
        public_only: bool,
    ) -> tuple[bytes | None, str]:
        try:
            raw_spec = decode_spec_token(spec_token)
        except SpecError as exc:
            raise ValidationError(str(exc)) from exc
        spec, _public, _schema_fields, _resolved = self._resolve_spec(
            raw_spec, version, fields, geo
        )
        aggregation_expression: Any | None = None
        source_version_id: UUID | None = None
        if spec.source is not None:
            _entry, aggregation_expression, source_version_id = (
                await self._resolve_aggregation(
                    spec=spec,
                    target_dataset=dataset,
                    target_geo=geo,
                    tenant_id=dataset.tenant_id,
                    public_only=public_only,
                    actor=actor,
                )
            )
        return await tiles.build_tile(
            self.session,
            tenant_id=dataset.tenant_id,
            dataset=dataset,
            version=version,
            fields=fields,
            spec=spec,
            z=z,
            x=x,
            y=y,
            max_features=self.settings.gis_tile_max_features,
            if_none_match=if_none_match,
            aggregation_expression=aggregation_expression,
            source_version_id=source_version_id,
        )

    # Internos ------------------------------------------------------------

    async def _load(
        self, actor: Actor, dataset_id: UUID
    ) -> tuple[Dataset, DatasetVersion, list[DatasetField], DatasetField]:
        dataset = await self.datasets.get(actor.tenant_id, dataset_id)
        if dataset is None or dataset.status != "active":
            raise NotFoundError("Dataset no encontrado.")
        if not await self.authz.can(
            actor,
            "dataset:read",
            Resource(type="dataset", id=dataset.id, dependency_id=dataset.dependency_id),
        ):
            raise NotFoundError("Dataset no encontrado.")
        return await self._version_fields(dataset)

    async def _load_public(
        self, tenant_id: UUID, dataset_id: UUID
    ) -> tuple[Dataset, DatasetVersion, list[DatasetField], DatasetField]:
        dataset = await self.datasets.get(tenant_id, dataset_id)
        if dataset is None or dataset.status != "active" or dataset.visibility != "public":
            raise NotFoundError("Dataset no disponible.")
        return await self._version_fields(dataset)

    async def _version_fields(
        self, dataset: Dataset
    ) -> tuple[Dataset, DatasetVersion, list[DatasetField], DatasetField]:
        version = await self.versions.published(dataset.id)
        if version is None:
            raise NotFoundError("Dataset sin versión publicada.")
        fields = await self.fields.list_for_version(version.id)
        geo = geo_field(fields)
        if geo is None or not geo.is_public:
            raise NotFoundError("El dataset no tiene geometría pública.")
        return dataset, version, fields, geo

    @staticmethod
    def _dataset_payload(
        dataset: Dataset,
        version: DatasetVersion,
        geo: DatasetField,
        bbox: list[float] | None,
    ) -> dict[str, Any]:
        return {
            "id": str(dataset.id),
            "name": dataset.name,
            "slug": dataset.slug,
            "version": version.version_number,
            "geometry_role": geo.geo_role or "polygon",
            "bbox": bbox,
            "attribution": dataset.license or "NEXO",
            "visibility": dataset.visibility,
        }
