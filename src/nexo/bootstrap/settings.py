from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    app_name: str = "NEXO"
    environment: Literal["development", "test", "staging", "production"] = "development"
    debug: bool = False
    log_level: str = "INFO"
    log_format: Literal["json", "text"] = "json"

    secret_key: SecretStr = Field(..., min_length=32)
    api_v1_prefix: str = "/api/v1"
    request_id_header: str = "X-Request-ID"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    database_url: str
    database_pool_size: int = 10
    database_max_overflow: int = 20
    database_pool_timeout_seconds: int = 30
    app_database_url: str | None = None
    test_database_url: str | None = None
    test_app_database_url: str | None = None

    rabbitmq_url: str
    redis_url: str | None = None
    redis_prefix: str = "nexo"
    rabbitmq_queues: str = "nexo.ingestion,nexo.notifications,nexo.exports,nexo.maintenance"

    minio_endpoint: str
    minio_public_endpoint: str | None = None
    minio_access_key: SecretStr
    minio_secret_key: SecretStr
    minio_bucket: str = "nexodev"
    minio_secure: bool = False
    minio_region: str = "us-east-1"
    storage_backend: Literal["s3", "memory"] = "s3"
    upload_expire_minutes: int = 60
    ingestion_expire_hours: int = 72
    ingestion_sync_processing: bool = False
    ingestion_max_rows: int = 200_000
    ingestion_max_bytes: int = 500 * 1024**2
    connector_sync_runs: bool = False

    gis_measurement_crs: str = "EPSG:3857"
    gis_tile_max_features: int = 8000
    gis_tile_token_ttl_minutes: int = 30
    gis_wms_allowlist: str = ""

    explorer_cache_ttl_seconds: int = 300
    explorer_jenks_exact_max_values: int = 10_000

    analytics_cache_ttl_seconds: int = 300
    analytics_sync_exports: bool = False
    analytics_export_expire_hours: int = 24

    sentry_dsn: str | None = None
    sentry_environment: str | None = None
    sentry_release: str | None = None
    sentry_traces_sample_rate: float = 0.0
    sentry_profiles_sample_rate: float = 0.0
    loki_url: str | None = None
    metrics_enabled: bool = True
    metrics_token: SecretStr | None = None

    public_root_domain: str = "localhost"
    frontend_url: str = "http://localhost:5173"
    default_tenant_slug: str | None = None

    platform_admin_email: str = "platform@nexo.example.org"
    platform_admin_password: SecretStr | None = None
    acme_admin_password: SecretStr | None = None
    impersonation_ttl_minutes: int = 60

    jwt_issuer: str = "nexo"
    jwt_audience: str = "nexo-api"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 30
    mfa_token_expire_minutes: int = 5
    totp_setup_expire_minutes: int = 10
    totp_issuer: str = "NEXO"
    totp_encryption_key: SecretStr | None = None
    mfa_rate_limit: int = 5
    mfa_rate_window_seconds: int = 300
    totp_reset_rate_limit: int = 5
    totp_reset_rate_window_seconds: int = 900
    password_min_length: int = 10
    login_rate_limit: int = 5
    login_rate_window_seconds: int = 900
    invitation_expire_hours: int = 72
    password_reset_expire_minutes: int = 30
    return_dev_tokens: bool = False

    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    refresh_cookie_name: str = "nexo_refresh"
    platform_refresh_cookie_name: str = "nexo_platform_refresh"
    csrf_cookie_name: str = "nexo_csrf"
    csrf_header_name: str = "X-CSRF-Token"

    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str | None = None
    smtp_tls: bool = True

    @property
    def gis_wms_allowlist_list(self) -> list[str]:
        return [item.strip() for item in self.gis_wms_allowlist.split(",") if item.strip()]

    @property
    def maintenance_database_url(self) -> str:
        if self.environment == "test" and self.test_database_url:
            return self.test_database_url
        return self.database_url

    @field_validator(
        "sentry_dsn",
        "sentry_environment",
        "sentry_release",
        "metrics_token",
        "loki_url",
        "smtp_host",
        "smtp_user",
        "smtp_from",
        "redis_url",
        "test_database_url",
        "test_app_database_url",
        "app_database_url",
        "default_tenant_slug",
        "platform_admin_password",
        "acme_admin_password",
        mode="before",
    )
    @classmethod
    def empty_to_none(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("smtp_port", mode="before")
    @classmethod
    def empty_port_to_none(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator(
        "database_url",
        "app_database_url",
        "test_database_url",
        "test_app_database_url",
        mode="after",
    )
    @classmethod
    def ensure_async_driver(cls, value: str | None) -> str | None:
        if value and value.startswith("postgresql://"):
            return value.replace("postgresql://", "postgresql+asyncpg://", 1)
        return value

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def rabbitmq_queue_list(self) -> list[str]:
        return [queue.strip() for queue in self.rabbitmq_queues.split(",") if queue.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
