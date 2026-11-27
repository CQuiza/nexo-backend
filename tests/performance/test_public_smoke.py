from __future__ import annotations

import os

import httpx
import pytest

pytestmark = pytest.mark.performance


def test_public_endpoints_are_available() -> None:
    base = os.environ.get("NEXO_PERF_BASE_URL", "").rstrip("/")
    if not base:
        pytest.skip("Define NEXO_PERF_BASE_URL para ejecutar la prueba de rendimiento.")
    headers = {}
    host = os.environ.get("NEXO_PERF_HOST")
    if host:
        headers["Host"] = host
    with httpx.Client(timeout=60, headers=headers) as client:
        catalog = client.get(f"{base}/api/v1/public/catalog/datasets?limit=5")
        assert catalog.status_code == 200
        items = catalog.json()["items"]
        assert items
        dataset_id = items[0]["id"]
        detail = client.get(f"{base}/api/v1/public/catalog/{dataset_id}")
        assert detail.status_code == 200
        dashboards = client.get(f"{base}/api/v1/public/analytics/dashboards")
        assert dashboards.status_code == 200
