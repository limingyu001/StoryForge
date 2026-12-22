"""Schemas for the asset library settings API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

AssetLibrarySource = Literal["none", "env_migration", "settings"]


class AssetLibraryBaseUrlSettingsRead(BaseModel):
    configured: bool
    value: str
    source: AssetLibrarySource = "none"


class AssetLibraryAgentKeySettingsRead(BaseModel):
    configured: bool
    masked: str | None = None
    source: AssetLibrarySource = "none"


class AssetLibrarySettingsRead(BaseModel):
    base_url: AssetLibraryBaseUrlSettingsRead
    agent_key: AssetLibraryAgentKeySettingsRead
    legacy_migrated_at: str | None = None
    updated_at: str | None = None
    apply_mode: Literal["hot"] = "hot"
    restart_required: bool = False


class AssetLibrarySettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str | None = None
    agent_key: str | None = None
    clear_agent_key: bool = False


class AssetLibraryTestResult(BaseModel):
    ok: bool
    code: str | None = None
    message: str
    elapsed_ms: int = 0


__all__ = [
    "AssetLibraryAgentKeySettingsRead",
    "AssetLibraryBaseUrlSettingsRead",
    "AssetLibrarySettingsRead",
    "AssetLibrarySettingsUpdate",
    "AssetLibrarySource",
    "AssetLibraryTestResult",
]
