from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field


class DashboardCreate(BaseModel):
    slug: str = Field(min_length=3, max_length=80, pattern=r"^[a-z][a-z0-9-]*$")
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    visibility: Literal["private", "internal", "public"] = "private"
    layout: dict[str, Any] = Field(default_factory=dict)
    filters: list[str] = Field(default_factory=list, max_length=10)


class DashboardUpdate(BaseModel):
    slug: str | None = Field(default=None, min_length=3, max_length=80)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    visibility: Literal["private", "internal", "public"] | None = None
    layout: dict[str, Any] | None = None
    filters: list[str] | None = Field(default=None, max_length=10)


class WidgetCreate(BaseModel):
    type: Literal["kpi", "bar", "line", "pie", "table", "map"]
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=1000)
    dataset_id: UUID
    config: dict[str, Any] = Field(default_factory=dict)
    width: int = Field(default=6, ge=3, le=12)


class WidgetUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    config: dict[str, Any] | None = None
    width: int | None = Field(default=None, ge=3, le=12)


class PreviewRequest(BaseModel):
    dataset_id: UUID
    type: Literal["kpi", "bar", "line", "pie", "table", "map"]
    config: dict[str, Any] = Field(default_factory=dict)
    filters: list[str] = Field(default_factory=list, max_length=10)


class ExportRequest(BaseModel):
    format: Literal["csv", "pdf"]
    widget_id: UUID | None = None
    filters: list[str] = Field(default_factory=list, max_length=10)
