from __future__ import annotations

import json
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from nexo.connectors.infrastructure import remote
from nexo.connectors.infrastructure.remote import (
    fetch_ckan,
    fetch_rest,
    fetch_socrata,
    fetch_sql,
    fetch_url,
)
from tests.tenancy.env import get_test_env


def _params(url: str) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


async def test_fetch_ckan_paginates(monkeypatch) -> None:
    records = [{"codigo": "A"}, {"codigo": "B"}, {"codigo": "C"}]

    async def fake_get(url, *, headers=None, max_bytes=0, timeout=0):
        params = _params(url)
        offset = int(params.get("offset", 0))
        limit = int(params.get("limit", 1000))
        page = records[offset : offset + limit]
        return url, json.dumps({"result": {"records": page, "total": len(records)}}).encode(), ""

    monkeypatch.setattr(remote, "safe_get", fake_get)
    result = await fetch_ckan(
        {"base_url": "https://ckan.example.com", "resource_id": "abc", "page_size": 2},
        {},
        max_rows=100,
    )
    assert result.source_total == 3
    assert [row.values["codigo"] for row in result.rows] == ["A", "B", "C"]


async def test_fetch_socrata_paginates(monkeypatch) -> None:
    records = [{"codigo": "S-1"}, {"codigo": "S-2"}, {"codigo": "S-3"}]

    async def fake_get(url, *, headers=None, max_bytes=0, timeout=0):
        params = _params(url)
        offset = int(params.get("$offset", 0))
        limit = int(params.get("$limit", 1000))
        return url, json.dumps(records[offset : offset + limit]).encode(), ""

    monkeypatch.setattr(remote, "safe_get", fake_get)
    result = await fetch_socrata(
        {"base_url": "https://socrata.example.com", "dataset_id": "abcd-1234", "page_size": 2},
        {},
        max_rows=100,
    )
    assert [row.values["codigo"] for row in result.rows] == ["S-1", "S-2", "S-3"]


async def test_fetch_rest_extracts_jsonpath(monkeypatch) -> None:
    pages = [
        {"data": [{"codigo": "R-1"}, {"codigo": "R-2"}]},
        {"data": [{"codigo": "R-3"}]},
    ]

    async def fake_get(url, *, headers=None, max_bytes=0, timeout=0):
        params = _params(url)
        offset = int(params.get("offset", 0))
        per_page = int(params.get("limit", 2))
        page = pages[offset // per_page] if offset // per_page < len(pages) else {"data": []}
        return url, json.dumps(page).encode(), ""

    monkeypatch.setattr(remote, "safe_get", fake_get)
    result = await fetch_rest(
        {
            "url": "https://api.example.com/items",
            "records_path": "data",
            "pagination": {
                "type": "offset",
                "param": "offset",
                "size_param": "limit",
                "size": 2,
                "max_pages": 5,
            },
        },
        {},
        max_rows=100,
    )
    assert [row.values["codigo"] for row in result.rows] == ["R-1", "R-2", "R-3"]


async def test_fetch_url_uses_parser(monkeypatch) -> None:
    async def fake_get(url, *, headers=None, max_bytes=0, timeout=0):
        assert headers["Authorization"] == "Bearer abc"
        return url, b"codigo,nombre\nC-1,Bogota\n", "text/csv"

    monkeypatch.setattr(remote, "safe_get", fake_get)
    result = await fetch_url(
        {"url": "https://example.com/datos.csv", "auth_type": "bearer"},
        {"token": "abc"},
        max_rows=100,
    )
    assert result.rows[0].values["codigo"] == "C-1"


async def test_fetch_url_ignores_token_when_auth_none(monkeypatch) -> None:
    captured: dict[str, str] = {}

    async def fake_get(url, *, headers=None, max_bytes=0, timeout=0):
        captured.update(headers or {})
        return url, b"codigo,nombre\nC-1,Bogota\n", "text/csv"

    monkeypatch.setattr(remote, "safe_get", fake_get)
    result = await fetch_url(
        {"url": "https://example.com/datos.csv", "auth_type": "none"},
        {"token": "stale-token"},
        max_rows=100,
    )
    assert result.rows[0].values["codigo"] == "C-1"
    assert "Authorization" not in captured


async def test_fetch_sql_postgres() -> None:
    url = get_test_env("TEST_DATABASE_URL").replace("postgresql+asyncpg://", "postgresql://")
    if not url:
        pytest.skip("TEST_DATABASE_URL no configurado")
    parts = urlsplit(url)
    result = await fetch_sql(
        {
            "driver": "postgresql",
            "host": parts.hostname,
            "port": parts.port or 5432,
            "database": parts.path.lstrip("/"),
            "user": unquote(parts.username or ""),
            "query": "SELECT 1 AS value, 'ok' AS estado",
        },
        {"password": unquote(parts.password or "")},
        max_rows=10,
    )
    assert result.rows[0].values["value"] == 1
    assert result.rows[0].values["estado"] == "ok"
