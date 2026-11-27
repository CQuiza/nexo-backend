from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter  # type: ignore[import-untyped]

from nexo.shared.domain.errors import ValidationError

CONNECTOR_TYPES = {"url", "ckan", "socrata", "sql", "rest"}
SQL_DRIVERS = {"postgresql", "postgres", "mysql", "mariadb"}
READ_ONLY_QUERY = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)


def validate_connector(
    *,
    connector_type: str,
    config: dict[str, Any],
    secrets: dict[str, Any],
    schedule_cron: str,
    timezone: str,
    incremental_field: str | None,
) -> None:
    if connector_type not in CONNECTOR_TYPES:
        raise ValidationError("Tipo de conector inválido.")
    _reject_secret_keys(config)
    if schedule_cron and not croniter.is_valid(schedule_cron):
        raise ValidationError("La expresión cron no es válida.")
    try:
        ZoneInfo(timezone)
    except ZoneInfoNotFoundError as exc:
        raise ValidationError("La zona horaria no es válida.") from exc
    if connector_type == "url":
        _require_url(config.get("url"))
        if config.get("format") and str(config["format"]) not in {
            "csv",
            "geojson",
            "kml",
            "kmz",
            "xlsx",
            "shapefile",
            "gpkg",
        }:
            raise ValidationError("Formato de archivo no soportado.")
    elif connector_type == "ckan":
        _require_url(config.get("base_url"))
        if not config.get("dataset_id") and not config.get("resource_id"):
            raise ValidationError("CKAN requiere dataset_id o resource_id.")
    elif connector_type == "socrata":
        _require_url(config.get("base_url") or config.get("domain"))
        if not config.get("dataset_id"):
            raise ValidationError("Socrata requiere dataset_id.")
    elif connector_type == "rest":
        _require_url(config.get("url"))
        pagination = config.get("pagination") or {}
        if pagination and pagination.get("type") not in {
            "none",
            "page",
            "offset",
            "cursor",
        }:
            raise ValidationError("Tipo de paginación REST inválido.")
    elif connector_type == "sql":
        driver = str(config.get("driver") or "postgresql").lower()
        if driver not in SQL_DRIVERS:
            raise ValidationError("Driver SQL no soportado.")
        if not config.get("host") or not config.get("database") or not config.get("user"):
            raise ValidationError("La configuración SQL está incompleta.")
        if not config.get("table") and not config.get("query"):
            raise ValidationError("SQL requiere table o query.")
        if config.get("query") and not is_read_only_query(str(config["query"])):
            raise ValidationError("Solo se permiten consultas SELECT de solo lectura.")
        if not secrets.get("password"):
            raise ValidationError("La contraseña SQL es obligatoria.")
    if not incremental_field:
        return
    if not config.get("incremental_supported", True):
        raise ValidationError("El origen no soporta incremental.")


def is_read_only_query(query: str) -> bool:
    stripped = query.strip().rstrip(";")
    if ";" in stripped:
        return False
    if not READ_ONLY_QUERY.match(stripped):
        return False
    forbidden = re.compile(
        r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|copy|call|do)\b",
        re.IGNORECASE,
    )
    return forbidden.search(stripped) is None


def _reject_secret_keys(config: dict[str, Any]) -> None:
    forbidden = {"password", "secret", "token", "api_key", "authorization", "client_secret"}
    for key in config:
        if str(key).lower() in forbidden:
            raise ValidationError(
                f"'{key}' debe enviarse en secrets, no en la configuración pública."
            )
    headers = config.get("headers") or {}
    if isinstance(headers, dict):
        for key in headers:
            if str(key).lower() in {"authorization", "x-api-key", "x-ckan-api-key", "x-app-token"}:
                raise ValidationError("Los encabezados sensibles deben ir en secrets.")


def _require_url(value: Any) -> None:
    if not value:
        raise ValidationError("La URL es obligatoria.")
    parts = urlsplit(str(value))
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValidationError("La URL debe ser http(s) y tener host.")
