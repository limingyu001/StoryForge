"""Schemas for the model settings API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class PurposeSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: str = Field(min_length=2, max_length=32)
    provider: str | None = Field(default=None, max_length=64)
    protocol: str | None = Field(default=None, max_length=32)
    base_url: str | None = Field(default=None, max_length=512)
    model: str | None = Field(default=None, max_length=200)
    custom_model: bool | None = None
    api_key: str | None = Field(default=None, max_length=512)
    clear_api_key: bool = False
    params: dict[str, Any] | None = None
    capability_overrides: dict[str, Any] | None = None

    @field_validator("api_key")
    @classmethod
    def reject_blank_api_key(cls, value: str | None) -> str | None:
        if value is not None and value == "":
            raise ValueError("清空 API Key 请使用 clear_api_key=true")
        return value


class ModelSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purposes: list[PurposeSettingsUpdate] = Field(min_length=1)


class PurposeSettingsTest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: str = Field(min_length=2, max_length=32)
    provider: str | None = None
    protocol: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    params: dict[str, Any] | None = None
    capability_overrides: dict[str, Any] | None = None


class PurposeCapabilityRead(BaseModel):
    model_config = ConfigDict(extra="allow")

    provider: str = ""
    model: str = ""
    known: bool = False
    context_window_tokens: int = 0
    max_output_tokens: int = 0
    temperature_supported: bool = True
    temperature_min: float = 0.0
    temperature_max: float = 1.0
    max_tokens_field: str = "max_tokens"
    json_modes: list[str] = Field(default_factory=list)
    tool_calling: bool = False
    vision_input: list[str] = Field(default_factory=list)
    max_images_per_request: int = 0
    image_max_edge_px: int = 0
    embedding_dim: int | None = None


class PurposeModelSettingsRead(BaseModel):
    model_config = ConfigDict(extra="allow")

    purpose: str
    label: str
    description: str | None = None
    provider: str
    protocol: str | None = None
    base_url: str
    model: str
    custom_model: bool = False
    api_key_set: bool = False
    api_key_masked: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    capability: dict[str, Any] = Field(default_factory=dict)
    capability_known: bool = False
    warnings: list[str] = Field(default_factory=list)
    capability_overrides: dict[str, Any] | None = None
    updated_at: str | None = None
    source: Literal["none", "env_migration", "settings"] = "none"


class ModelSettingsRead(BaseModel):
    purposes: list[PurposeModelSettingsRead]
    storage_path: str
    migrated_at: str | None = None


class ModelProbeError(BaseModel):
    code: str
    message: str
    details: dict[str, Any] | None = None


class ModelProbeRead(BaseModel):
    ok: bool
    kind: str
    elapsed_ms: int = 0
    echo_model: str = ""
    capability: dict[str, Any] = Field(default_factory=dict)
    capability_known: bool = False
    clamped: list[dict[str, Any]] = Field(default_factory=list)
    message: str = ""
    error: ModelProbeError | None = None
