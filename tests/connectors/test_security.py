from __future__ import annotations

import pytest

from nexo.connectors.domain.validation import (
    is_read_only_query,
    validate_connector,
)
from nexo.connectors.infrastructure.remote import _extract_path, validate_public_url
from nexo.shared.domain.errors import ValidationError


async def test_private_and_metadata_hosts_are_blocked() -> None:
    for url in (
        "http://127.0.0.1/data.csv",
        "http://10.0.0.5/data.csv",
        "http://192.168.1.1/data.csv",
        "http://169.254.169.254/latest/meta-data",
        "http://localhost/data.csv",
        "file:///etc/passwd",
    ):
        with pytest.raises(ValidationError):
            await validate_public_url(url)


async def test_public_ip_is_allowed() -> None:
    await validate_public_url("https://8.8.8.8/data.json")


def test_sql_queries_are_read_only() -> None:
    assert is_read_only_query("SELECT * FROM tabla")
    assert is_read_only_query("WITH x AS (SELECT 1) SELECT * FROM x")
    for query in (
        "DELETE FROM tabla",
        "UPDATE tabla SET a = 1",
        "SELECT 1; DROP TABLE tabla",
        "DROP TABLE tabla",
        "CREATE TABLE x (a int)",
    ):
        assert not is_read_only_query(query)


def test_config_rejects_plaintext_secrets() -> None:
    with pytest.raises(ValidationError):
        validate_connector(
            connector_type="rest",
            config={"url": "https://api.example.com", "token": "abc"},
            secrets={},
            schedule_cron="",
            timezone="UTC",
            incremental_field=None,
        )
    with pytest.raises(ValidationError):
        validate_connector(
            connector_type="rest",
            config={"url": "https://api.example.com", "headers": {"Authorization": "x"}},
            secrets={},
            schedule_cron="",
            timezone="UTC",
            incremental_field=None,
        )


def test_cron_and_timezone_are_validated() -> None:
    validate_connector(
        connector_type="url",
        config={"url": "https://example.com/data.csv"},
        secrets={},
        schedule_cron="0 3 * * *",
        timezone="America/Bogota",
        incremental_field=None,
    )
    with pytest.raises(ValidationError):
        validate_connector(
            connector_type="url",
            config={"url": "https://example.com/data.csv"},
            secrets={},
            schedule_cron="no es cron",
            timezone="UTC",
            incremental_field=None,
        )
    with pytest.raises(ValidationError):
        validate_connector(
            connector_type="url",
            config={"url": "https://example.com/data.csv"},
            secrets={},
            schedule_cron="",
            timezone="Marte/Olympus",
            incremental_field=None,
        )


def test_jsonpath_extraction() -> None:
    payload = {"data": {"items": [{"id": 1}, {"id": 2}]}}
    assert _extract_path(payload, "data.items") == [{"id": 1}, {"id": 2}]
    assert _extract_path(payload, "data.items.0.id") == 1
    assert _extract_path(payload, "no.existe") is None
