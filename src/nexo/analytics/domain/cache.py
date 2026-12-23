from __future__ import annotations

import hashlib
import json
from typing import Any
from uuid import UUID


def cache_key(
    *,
    tenant_id: UUID,
    dataset_id: UUID,
    version_id: UUID,
    widget_type: str,
    config: Any,
    title: str = "",
    description: str = "",
    filters: list[str] | None = None,
    extra_versions: list[str] | None = None,
) -> str:
    config_payload = config.to_dict() if hasattr(config, "to_dict") else config
    payload = {
        "tenant": str(tenant_id),
        "dataset": str(dataset_id),
        "version": str(version_id),
        "type": widget_type,
        "title": title,
        "description": description,
        "config": config_payload,
        "filters": sorted(filters or []),
        "extra_versions": sorted(extra_versions or []),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def normalize_filters(raw: list[Any] | None) -> list[str]:
    if not raw:
        return []
    return sorted({str(item) for item in raw if isinstance(item, str)})
