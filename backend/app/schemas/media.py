from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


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