from __future__ import annotations

from typing import Any
from urllib.parse import urlencode
from uuid import UUID

from nexo.explorer.application.service import ExplorerService
from nexo.explorer.domain.spec import encode_spec_token
from nexo.explorer.domain.widget import MAP_WIDGET_VERSION, validate_map_widget_config
from nexo.gis.domain.style import geo_field
from nexo.shared.domain.errors import NotFoundError, ValidationError


def _tiles_url(dataset_id: UUID, filters: list[str]) -> str:
    url = f"/api/v1/gis/datasets/{dataset_id}/tiles/{{z}}/{{x}}/{{y}}"
    if not filters:
        return url
    query = urlencode([("filter", item) for item in filters])
    return f"{url}?{query}"


async def build_map_widget_payload(
    explorer: ExplorerService,
    *,
    tenant_id: UUID,
    dataset_id: UUID,
    config: dict[str, Any],
) -> dict[str, Any]:
    """Construye el payload autocontenido de un widget de mapa público."""
    dataset = await explorer.datasets.get(tenant_id, dataset_id)
    if dataset is None or dataset.status != "active":
        raise NotFoundError("Dataset no disponible.")
    if dataset.visibility != "public":
        raise ValidationError("El widget de mapa requiere un dataset público.")
    version = await explorer.versions.published(dataset.id)
    if version is None:
        raise NotFoundError("Dataset sin versión publicada.")
    fields = await explorer.fields.list_for_version(version.id)
    geo = geo_field(fields)
    if geo is None or not geo.is_public:
        raise NotFoundError("El dataset no tiene geometría pública.")

    normalized = validate_map_widget_config(
        config, schema=version.schema, geometry_role=geo.geo_role
    )
    analysis = await explorer.analyze_public(tenant_id, dataset.id, normalized["theme"])
    filters = list(normalized["theme"].get("filters") or [])
    needs_theme_tiles = bool(normalized["theme"].get("source")) or any(
        str(item.get("property", "")).startswith("__")
        for item in analysis.get("resolved", [])
    )
    if needs_theme_tiles:
        token = encode_spec_token(normalized["theme"])
        tiles_url = (
            f"/api/v1/public/explorer/datasets/{dataset.id}/tiles/{{z}}/{{x}}/{{y}}"
            f"?spec={token}"
        )
    else:
        tiles_url = _tiles_url(dataset.id, filters)
    map_payload = {
        "spec_version": MAP_WIDGET_VERSION,
        "dataset": {
            "id": str(dataset.id),
            "name": dataset.name,
            "slug": dataset.slug,
            "version": analysis["dataset"]["version"],
            "geometry_role": analysis["dataset"]["geometry_role"],
            "attribution": analysis["dataset"]["attribution"],
        },
        "tiles_url": tiles_url,
        "bbox": analysis["dataset"]["bbox"],
        "view": normalized["view"],
        "analysis": {**analysis, "cached": False},
    }
    return {
        "map": map_payload,
        "data": [],
        "value": None,
        "columns": [],
        "rows": [],
        "total": None,
    }
