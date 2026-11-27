from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

CONNECTOR_TYPES = {"url", "ckan", "socrata", "sql", "rest"}
RUN_STATUSES = {"running", "success", "failed", "cancelled"}


@dataclass
class Connector:
    id: UUID
    tenant_id: UUID
    dataset_id: UUID
    name: str
    type: str
    config: dict[str, Any] = field(default_factory=dict)
    secrets_encrypted: str = ""
    mapping: dict[str, Any] = field(default_factory=dict)
    schedule_cron: str = ""
    timezone: str = "UTC"
    enabled: bool = True
    full_refresh: bool = True
    incremental_field: str | None = None
    max_failures: int = 3
    failure_count: int = 0
    watermark: dict[str, Any] = field(default_factory=dict)
    last_run_at: datetime | None = None
    next_run_at: datetime | None = None
    created_by: UUID | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass
class ConnectorRun:
    id: UUID
    tenant_id: UUID
    connector_id: UUID
    status: str = "running"
    trigger: str = "manual"
    started_at: datetime | None = None
    finished_at: datetime | None = None
    stats: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    changeset_id: UUID | None = None
