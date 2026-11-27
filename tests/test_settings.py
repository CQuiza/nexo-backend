from __future__ import annotations

import pytest
from pydantic import ValidationError

from nexo.bootstrap.settings import Settings
from tests.helpers import make_settings


def test_settings_parses_lists() -> None:
    settings = make_settings(cors_origins="http://a.test, http://b.test")
    assert settings.cors_origins_list == ["http://a.test", "http://b.test"]
    assert settings.rabbitmq_queue_list[0] == "nexo.ingestion"


def test_settings_requires_secret() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            secret_key="",
            database_url="postgresql+asyncpg://u:p@localhost/db",
            rabbitmq_url="amqp://guest:guest@localhost/",
            minio_endpoint="localhost:9000",
            minio_access_key="a",
            minio_secret_key="b",
        )
