from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MediaProxyStatus = Literal["direct", "queued", "generating", "ready", "failed"]


class MediaFileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    file_name: str
    file_type: str
    file_size: int
    created_at: datetime


class WaveformRead(BaseModel):
    media_id: str
    points: int
    duration_ms: int | None = None
    peaks: list[float] = Field(default_factory=list)
    cached: bool = False
    warnings: list[str] = Field(default_factory=list)


class MediaProxyStatusRead(BaseModel):
    media_id: str
    required: bool
    status: MediaProxyStatus
    error: str | None = None
    revision: str | None = None
    progress: float | None = None


class ProjectProxyStatusRead(BaseModel):
    project_id: str
    items: dict[str, MediaProxyStatusRead] = Field(default_factory=dict)