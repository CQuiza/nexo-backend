from __future__ import annotations

import asyncio
import ipaddress
import json
import socket
import tempfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urljoin, urlsplit

import asyncpg
import httpx

from nexo.connectors.domain.validation import is_read_only_query
from nexo.ingestion.domain.models import ColumnInfo, ParsedRow
from nexo.ingestion.domain.security import detect_format
from nexo.ingestion.infrastructure.parsers import parse_file
from nexo.shared.domain.errors import ValidationError

DEFAULT_MAX_BYTES = 500 * 1024**2
DEFAULT_TIMEOUT = 30.0
MAX_REDIRECTS = 3
BLOCKED_HOSTS = {"localhost", "metadata.google.internal"}


@dataclass
class FetchResult:
    rows: list[ParsedRow]
    columns: list[ColumnInfo]
    source_total: int
    warnings: list[str]


async def validate_public_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"}:
        raise ValidationError("Solo se permiten URLs http(s).")
    hostname = (parts.hostname or "").lower()
    if not hostname:
        raise ValidationError("La URL no tiene host.")
    if hostname in BLOCKED_HOSTS or hostname.endswith(".local"):
        raise ValidationError("El host no está permitido.")
    try:
        address = ipaddress.ip_address(hostname)
        if _blocked_address(address):
            raise ValidationError("La IP no está permitida.")
        return
    except ValueError:
        pass
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, hostname, None)
    except socket.gaierror as exc:
        raise ValidationError("No se pudo resolver el host.") from exc
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if _blocked_address(address):
            raise ValidationError("El host resuelve a una IP no permitida.")


def _blocked_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return not address.is_global


async def safe_get(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    timeout: float = DEFAULT_TIMEOUT,
) -> tuple[str, bytes, str]:
    current = url
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        for _ in range(MAX_REDIRECTS + 1):
            await validate_public_url(current)
            async with client.stream("GET", current, headers=headers) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location:
                        raise ValidationError("Redirección sin destino.")
                    current = urljoin(current, location)
                    continue
                if response.status_code >= 400:
                    raise ValidationError(f"El origen respondió {response.status_code}.")
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > max_bytes:
                        raise ValidationError("La respuesta supera el tamaño máximo permitido.")
                content_type = response.headers.get("content-type", "")
                return current, bytes(content), content_type
    raise ValidationError("Demasiadas redirecciones.")


def _auth_headers(
    config: dict[str, Any], secrets: dict[str, Any], *, default_header: str = "Authorization"
) -> dict[str, str]:
    headers = {str(key): str(value) for key, value in (config.get("headers") or {}).items()}
    auth_type = str(config.get("auth_type") or "none")
    if auth_type == "bearer" and secrets.get("token"):
        headers[default_header] = f"Bearer {secrets['token']}"
    elif auth_type == "basic" and secrets.get("username") is not None:
        import base64

        raw = f"{secrets.get('username', '')}:{secrets.get('password', '')}".encode()
        headers["Authorization"] = "Basic " + base64.b64encode(raw).decode("ascii")
    elif auth_type == "api_key" and secrets.get("api_key"):
        header = str(config.get("api_key_header") or "X-API-Key")
        headers[header] = str(secrets["api_key"])
    return headers


async def fetch_url(
    config: dict[str, Any],
    secrets: dict[str, Any],
    *,
    max_rows: int,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> FetchResult:
    url = str(config["url"])
    headers = _auth_headers(config, secrets)
    if secrets.get("token") and "Authorization" not in headers:
        headers["Authorization"] = f"Bearer {secrets['token']}"
    _final, content, content_type = await safe_get(url, headers=headers, max_bytes=max_bytes)
    filename = str(config.get("filename") or Path(urlsplit(url).path).name or "archivo.dat")
    fmt = str(config.get("format") or "")
    if not fmt:
        try:
            fmt = detect_format(filename)
        except ValidationError:
            if "json" in content_type:
                fmt = "geojson"
            elif "csv" in content_type:
                fmt = "csv"
            else:
                raise ValidationError("No se pudo determinar el formato del archivo.") from None
    with tempfile.TemporaryDirectory(prefix="nexo-connector-") as temp:
        path = Path(temp) / f"source.{_suffix(fmt)}"
        path.write_bytes(content)
        parsed = parse_file(path, fmt, max_rows=max_rows)
    return FetchResult(
        rows=parsed.rows,
        columns=parsed.columns,
        source_total=parsed.total_rows,
        warnings=parsed.warnings,
    )


async def fetch_ckan(
    config: dict[str, Any],
    secrets: dict[str, Any],
    *,
    max_rows: int,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> FetchResult:
    base = str(config.get("base_url") or config.get("url")).rstrip("/")
    headers = {"Accept": "application/json"}
    if secrets.get("api_key"):
        headers["X-CKAN-API-Key"] = str(secrets["api_key"])
    resource_id = config.get("resource_id")
    if not resource_id:
        package_url = f"{base}/api/3/action/package_show?id={quote(str(config['dataset_id']))}"
        _url, body, _ = await safe_get(package_url, headers=headers, max_bytes=10 * 1024**2)
        package = json.loads(body)
        resources = package.get("result", {}).get("resources", [])
        datastore = [item for item in resources if item.get("datastore_active")]
        if not datastore:
            raise ValidationError("El paquete CKAN no tiene recursos en datastore.")
        resource_id = datastore[0]["id"]
    rows: list[dict[str, Any]] = []
    offset = 0
    page_size = min(int(config.get("page_size") or 1000), 32000)
    total = 0
    while len(rows) < max_rows:
        params = {
            "resource_id": resource_id,
            "limit": page_size,
            "offset": offset,
        }
        query = config.get("filters")
        if query:
            params["filters"] = json.dumps(query)
        url = f"{base}/api/3/action/datastore_search?{urlencode(params)}"
        _url, body, _ = await safe_get(url, headers=headers, max_bytes=max_bytes)
        payload = json.loads(body)
        result = payload.get("result") or {}
        records = result.get("records") or []
        total = int(result.get("total") or len(records))
        rows.extend(records)
        if not records or len(rows) >= total:
            break
        offset += page_size
    return _from_rows(rows[:max_rows], total)


async def fetch_socrata(
    config: dict[str, Any],
    secrets: dict[str, Any],
    *,
    max_rows: int,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> FetchResult:
    base = str(config.get("base_url") or config.get("domain")).rstrip("/")
    dataset_id = str(config["dataset_id"])
    headers = {"Accept": "application/json"}
    if secrets.get("app_token"):
        headers["X-App-Token"] = str(secrets["app_token"])
    rows: list[dict[str, Any]] = []
    offset = 0
    page_size = min(int(config.get("page_size") or 1000), 50000)
    total = 0
    while len(rows) < max_rows:
        params: dict[str, Any] = {"$limit": page_size, "$offset": offset}
        if config.get("where"):
            params["$where"] = config["where"]
        if config.get("order"):
            params["$order"] = config["order"]
        url = f"{base}/resource/{dataset_id}.json?{urlencode(params)}"
        _url, body, _ = await safe_get(url, headers=headers, max_bytes=max_bytes)
        page = json.loads(body)
        if not isinstance(page, list):
            raise ValidationError("Respuesta Socrata inválida.")
        rows.extend(page)
        if len(page) < page_size:
            total = len(rows)
            break
        offset += page_size
        total = max(total, len(rows))
    return _from_rows(rows[:max_rows], total)


async def fetch_rest(
    config: dict[str, Any],
    secrets: dict[str, Any],
    *,
    max_rows: int,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> FetchResult:
    headers = _auth_headers(config, secrets)
    headers.setdefault("Accept", "application/json")
    pagination = config.get("pagination") or {}
    mode = str(pagination.get("type") or "none")
    page_size = int(pagination.get("size") or config.get("page_size") or 100)
    max_pages = int(pagination.get("max_pages") or 50)
    rows: list[dict[str, Any]] = []
    cursor: Any = None
    for page_index in range(max_pages):
        params = dict(config.get("params") or {})
        if mode == "page":
            params[str(pagination.get("param") or "page")] = page_index + 1
            params[str(pagination.get("size_param") or "per_page")] = page_size
        elif mode == "offset":
            params[str(pagination.get("param") or "offset")] = page_index * page_size
            params[str(pagination.get("size_param") or "limit")] = page_size
        elif mode == "cursor" and cursor:
            params[str(pagination.get("param") or "cursor")] = cursor
        url = str(config["url"])
        if params:
            url = f"{url}{'&' if '?' in url else '?'}{urlencode(params)}"
        _url, body, _ = await safe_get(url, headers=headers, max_bytes=max_bytes)
        payload = json.loads(body)
        records = _extract_path(payload, str(config.get("records_path") or ""))
        if records is None:
            raise ValidationError("La ruta de registros REST no existe.")
        if isinstance(records, dict):
            records = [records]
        if not isinstance(records, list):
            raise ValidationError("La respuesta REST no contiene una lista de registros.")
        rows.extend(item for item in records if isinstance(item, dict))
        if mode in {"none", "cursor"}:
            if mode == "cursor" and pagination.get("next_path"):
                cursor = _extract_path(payload, str(pagination["next_path"]))
                if not cursor:
                    break
            else:
                break
        elif len(records) < page_size:
            break
    return _from_rows(rows[:max_rows], len(rows))


async def fetch_sql(
    config: dict[str, Any],
    secrets: dict[str, Any],
    *,
    max_rows: int,
) -> FetchResult:
    driver = str(config.get("driver") or "postgresql").lower()
    query = str(config.get("query") or "")
    if query and not is_read_only_query(query):
        raise ValidationError("Solo se permiten consultas SELECT.")
    if not query:
        table = str(config["table"])
        if not _safe_identifier(table):
            raise ValidationError("Nombre de tabla inválido.")
        columns = str(config.get("columns") or "*")
        if columns != "*" and not all(
            _safe_identifier(part.strip()) for part in columns.split(",")
        ):
            raise ValidationError("Columnas inválidas.")
        query = f"SELECT {columns} FROM {table} LIMIT {int(max_rows)}"
    elif "limit" not in query.lower():
        query = f"SELECT * FROM ({query.rstrip(';')}) AS nexo_source LIMIT {int(max_rows)}"
    if driver in {"postgresql", "postgres"}:
        return await _fetch_postgres(config, secrets, query=query, max_rows=max_rows)
    if driver in {"mysql", "mariadb"}:
        return await _fetch_mysql(config, secrets, query=query, max_rows=max_rows)
    raise ValidationError("Driver SQL no soportado.")


async def _fetch_postgres(
    config: dict[str, Any],
    secrets: dict[str, Any],
    *,
    query: str,
    max_rows: int,
) -> FetchResult:
    dsn = (
        f"postgresql://{quote(str(config['user']))}:{quote(str(secrets['password']))}"
        f"@{config.get('host')}:{int(config.get('port') or 5432)}/{config['database']}"
    )
    connection = await asyncpg.connect(
        dsn=dsn,
        timeout=float(config.get("timeout") or DEFAULT_TIMEOUT),
    )
    try:
        await connection.execute("SET statement_timeout = '30s'")
        await connection.execute("SET default_transaction_read_only = on")
        records = await connection.fetch(query)
        rows = [
            {key: _normalize(value) for key, value in dict(record).items()}
            for record in records[:max_rows]
        ]
    finally:
        await connection.close()
    return _from_rows(rows, len(rows))


async def _fetch_mysql(
    config: dict[str, Any],
    secrets: dict[str, Any],
    *,
    query: str,
    max_rows: int,
) -> FetchResult:
    try:
        import asyncmy
    except ImportError as exc:
        raise ValidationError("El driver MySQL no está instalado en este entorno.") from exc
    connection = await asyncmy.connect(
        host=str(config["host"]),
        port=int(config.get("port") or 3306),
        user=str(config["user"]),
        password=str(secrets["password"]),
        db=str(config["database"]),
        connect_timeout=int(config.get("timeout") or DEFAULT_TIMEOUT),
    )
    try:
        async with connection.cursor() as cursor:
            await cursor.execute("SET SESSION MAX_EXECUTION_TIME=30000")
            await cursor.execute(query)
            names = [item[0] for item in cursor.description or []]
            records = await cursor.fetchmany(max_rows)
        rows = [
            {name: _normalize(value) for name, value in zip(names, record, strict=False)}
            for record in records
        ]
    finally:
        connection.close()
    return _from_rows(rows, len(rows))


def _from_rows(rows: list[dict[str, Any]], total: int) -> FetchResult:
    names: list[str] = []
    for row in rows:
        for key in row:
            if key not in names:
                names.append(str(key))
    columns = [
        ColumnInfo(name=name, sample_type=_infer_type([row.get(name) for row in rows]))
        for name in names
    ]
    parsed = [ParsedRow(row_number=index + 1, values=row) for index, row in enumerate(rows)]
    return FetchResult(rows=parsed, columns=columns, source_total=total, warnings=[])


def _infer_type(values: list[Any]) -> str:
    sample = [value for value in values if value not in (None, "")][:50]
    if not sample:
        return "string"
    if all(isinstance(value, bool) for value in sample):
        return "boolean"
    if all(isinstance(value, int) and not isinstance(value, bool) for value in sample):
        return "integer"
    if all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in sample):
        return "number"
    if all(isinstance(value, (datetime, date)) for value in sample):
        return "datetime"
    return "string"


def _normalize(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    return value


def _extract_path(payload: Any, path: str) -> Any:
    if not path:
        return payload
    current = payload
    for part in path.replace("[", ".").replace("]", "").split("."):
        if not part:
            continue
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if index < len(current) else None
        else:
            return None
        if current is None:
            return None
    return current


def _safe_identifier(value: str) -> bool:
    return all(
        part.replace("_", "").isalnum() and not part.startswith("_")
        for part in value.split(".")
        if part
    )


def _suffix(fmt: str) -> str:
    return "zip" if fmt == "shapefile" else fmt
