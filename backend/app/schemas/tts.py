from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class TTSSynthesisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=5000)
    voice: str | None = Field(default=None, max_length=64)
    style: str | None = Field(default=None, max_length=500)


class TTSSynthesisRead(BaseModel):
    media_id: str
    file_name: str
    duration_ms: int
    size_bytes: int
    voice: str
    model: str