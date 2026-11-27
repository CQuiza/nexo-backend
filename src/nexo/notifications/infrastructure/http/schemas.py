from __future__ import annotations

from pydantic import BaseModel, Field


class PreferenceItem(BaseModel):
    type: str
    in_app: bool
    email: bool


class PreferencesUpdate(BaseModel):
    items: list[PreferenceItem] = Field(default_factory=list, max_length=50)
