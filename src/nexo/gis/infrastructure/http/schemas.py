from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class TokenResponse(BaseModel):
    token: str
    expires_in: int


class AreaRequest(BaseModel):
    geometry: dict[str, Any]
    crs: str | None = None


class BufferRequest(BaseModel):
    geometry: dict[str, Any]
    distance_m: float = Field(gt=0, le=100_000)
    limit: int = Field(default=200, ge=1, le=1000)


class WithinRequest(BaseModel):
    geometry: dict[str, Any]
    limit: int = Field(default=200, ge=1, le=1000)
