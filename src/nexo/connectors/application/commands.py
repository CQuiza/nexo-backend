from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID


@dataclass(frozen=True)
class ConnectorPayload:
    name: str
    dataset_id: UUID
    type: str
    config: dict[str, Any]
    secrets: dict[str, Any] = field(default_factory=dict)
    mapping: dict[str, Any] = field(default_factory=dict)
    schedule_cron: str = ""
    timezone: str = "UTC"
    enabled: bool = True
    full_refresh: bool = True
    incremental_field: str | None = None
    max_failures: int = 3


@dataclass(frozen=True)
class UpdateConnectorPayload:
    name: str | None = None
    config: dict[str, Any] | None = None
    secrets: dict[str, Any] | None = None
    mapping: dict[str, Any] | None = None
    schedule_cron: str | None = None
    timezone: str | None = None
    enabled: bool | None = None
    full_refresh: bool | None = None
    incremental_field: str | None = None
    max_failures: int | None = None
