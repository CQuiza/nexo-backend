from __future__ import annotations

import hashlib
import json
from typing import Any
from uuid import UUID

from nexo.analytics.domain.config import WidgetConfig


def cache_key(
    *,
    tenant_id: UUID,
    dataset_id: UUID,
    version_id: UUID,
    widget_type: str,
    config: WidgetConfig,
    title: str = "",
    filters: list[str] | None = None,
) -> str:
    payload = {
        "tenant": str(tenant_id),
        "dataset": str(dataset_id),
        "version": str(version_id),
        "type": widget_type,
        "title": title,
        "config": config.to_dict(),
        "filters": sorted(filters or []),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def normalize_filters(raw: list[Any] | None) -> list[str]:
    if not raw:
        return []
    return sorted({str(item) for item in raw if isinstance(item, str)})
