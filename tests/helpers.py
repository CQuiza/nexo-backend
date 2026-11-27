from __future__ import annotations

from nexo.bootstrap.settings import Settings


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "secret_key": "x" * 32,
        "database_url": "postgresql+asyncpg://nexo_app:secret@127.0.0.1:5432/nexo_test",
        "rabbitmq_url": "amqp://guest:guest@127.0.0.1:5672/",
        "minio_endpoint": "127.0.0.1:9000",
        "minio_access_key": "test",
        "minio_secret_key": "test-secret",
        "debug": True,
        "log_format": "text",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]
