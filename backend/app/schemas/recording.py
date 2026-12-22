from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.editing import EditingAssetRead


class RecordingRead(BaseModel):
    """Result of saving one browser recording as a project audio asset."""

    media_id: str
    file_name: str
    name: str
    duration_ms: int
    size_bytes: int
    sample_rate: int
    channels: int


class RecordingAssetRenameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    expected_revision: int | None = Field(default=None, ge=1)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("素材名称不能为空")
        if len(stripped) > 255:
            raise ValueError("素材名称不能超过 255 个字符")
        return stripped


class RecordingAssetRenameRead(EditingAssetRead):
    """Updated editing asset DTO plus the new document revision."""

    revision: int
