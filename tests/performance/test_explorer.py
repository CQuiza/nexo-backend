from __future__ import annotations

import random
import time

import pytest
from httpx import AsyncClient
from tests.explorer.test_explorer_aggregation_api import (
    agg_theme,
    seed_source,
    seed_target,
    source_config,
)
from tests.organization.helpers import create_admin, tenant_headers

from nexo.explorer.domain import classification
from nexo.explorer.domain.spec import encode_spec_token

pytestmark = pytest.mark.performance


def test_jenks_breaks_scale_budget() -> None:
    generator = random.Random(42)
    values = [generator.random() * 1000 for _ in range(20_000)]
    started = time.perf_counter()
    breaks = classification.jenks_breaks(values, 5)
    elapsed = time.perf_counter() - started
    assert len(breaks) <= 4
    assert breaks == sorted(breaks)
    assert elapsed < 5.0, f"Jenks tardó {elapsed:.2f}s sobre 20k valores"


def test_classification_math_scale_budget() -> None:
    generator = random.Random(7)
    values = [generator.gauss(500, 120) for _ in range(100_000)]
    started = time.perf_counter()
    breaks = classification.equal_breaks(min(values), max(values), 5)
    counts = classification.count_by_breaks(values, breaks)
    histogram = classification.histogram_counts(values, min(values), max(values), 20)
    elapsed = time.perf_counter() - started
    assert sum(counts) == len(values)
    assert sum(histogram) == len(values)
    assert elapsed < 1.5, f"Conteos/histograma tardaron {elapsed:.2f}s sobre 100k valores"


async def test_explorer_aggregation_analysis_and_tiles_budget(
    api: AsyncClient, owner_db, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    target = await seed_target(api, token, slug="perf-agg-target")
    source = await seed_source(api, token, slug="perf-agg-source")
    theme = agg_theme(source_config(source["id"], "sum", field="casos"))
    headers = tenant_headers(token)

    samples: list[float] = []
    for _ in range(5):
        started = time.perf_counter()
        response = await api.post(
            f"/api/v1/explorer/datasets/{target['id']}/thematic/analyze",
            headers=headers,
            json=theme,
        )
        samples.append(time.perf_counter() - started)
        assert response.status_code == 200, response.text
    assert max(samples) < 2.5, f"analyze de agregación tardó {max(samples):.2f}s"

    token_spec = encode_spec_token(theme)
    started = time.perf_counter()
    tile = await api.get(
        f"/api/v1/explorer/datasets/{target['id']}/tiles/8/75/124?spec={token_spec}",
        headers=headers,
    )
    elapsed = time.perf_counter() - started
    assert tile.status_code == 200, tile.text
    assert b"__agg" in tile.content
    assert elapsed < 1.5, f"tesela de agregación tardó {elapsed:.2f}s"
