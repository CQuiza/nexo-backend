from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from nexo.connectors.domain.models import Connector, ConnectorRun


class ConnectorRunResponse(BaseModel):
    id: UUID
    connector_id: UUID
    status: str
    trigger: str
    started_at: datetime | None
    finished_at: datetime | None
    stats: dict[str, Any]
    error: str | None
    changeset_id: UUID | None

    @classmethod
    def from_domain(cls, run: ConnectorRun) -> ConnectorRunResponse:
        return cls(
            id=run.id,
            connector_id=run.connector_id,
            status=run.status,
            trigger=run.trigger,
            started_at=run.started_at,
            finished_at=run.finished_at,
            stats=run.stats,
            error=run.error,
            changeset_id=run.changeset_id,
        )


class ConnectorResponse(BaseModel):
    id: UUID
    dataset_id: UUID
    name: str
    type: str
    config: dict[str, Any]
    mapping: dict[str, Any]
    schedule_cron: str
    timezone: str
    enabled: bool
    full_refresh: bool
    incremental_field: str | None
    max_failures: int
    failure_count: int
    watermark: dict[str, Any]
    last_run_at: datetime | None
    next_run_at: datetime | None
    created_at: datetime | None
    last_run: ConnectorRunResponse | None = None

    @classmethod
    def from_domain(
        cls, connector: Connector, run: ConnectorRun | None = None
    ) -> ConnectorResponse:
        return cls(
            id=connector.id,
            dataset_id=connector.dataset_id,
            name=connector.name,
            type=connector.type,
            config=connector.config,
            mapping=connector.mapping,
            schedule_cron=connector.schedule_cron,
            timezone=connector.timezone,
            enabled=connector.enabled,
            full_refresh=connector.full_refresh,
            incremental_field=connector.incremental_field,
            max_failures=connector.max_failures,
            failure_count=connector.failure_count,
            watermark=connector.watermark,
            last_run_at=connector.last_run_at,
            next_run_at=connector.next_run_at,
            created_at=connector.created_at,
            last_run=ConnectorRunResponse.from_domain(run) if run else None,
        )


class ConnectorCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    dataset_id: UUID
    type: str = Field(pattern="^(url|ckan|socrata|sql|rest)$")
    config: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, Any] = Field(default_factory=dict)
    mapping: dict[str, Any] = Field(default_factory=dict)
    schedule_cron: str = ""
    timezone: str = "UTC"
    enabled: bool = True
    full_refresh: bool = True
    incremental_field: str | None = None
    max_failures: int = Field(default=3, ge=1, le=20)


class ConnectorUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    config: dict[str, Any] | None = None
    secrets: dict[str, Any] | None = None
    mapping: dict[str, Any] | None = None
    schedule_cron: str | None = None
    timezone: str | None = None
    enabled: bool | None = None
    full_refresh: bool | None = None
    incremental_field: str | None = None
    max_failures: int | None = Field(default=None, ge=1, le=20)


class ConnectorTestRequest(BaseModel):
    type: str = Field(pattern="^(url|ckan|socrata|sql|rest)$")
    config: dict[str, Any]
    secrets: dict[str, Any] = Field(default_factory=dict)


class ConnectorTestResponse(BaseModel):
    columns: list[dict[str, Any]]
    rows: list[dict[str, Any]]
    mapping: dict[str, Any]
    source_total: int


class ConnectorPreviewResponse(BaseModel):
    columns: list[dict[str, Any]]
    rows: list[dict[str, Any]]
    source_total: int
