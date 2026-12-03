from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

AnalysisStatus = Literal["missing", "queued", "running", "ready", "failed"]
TrackType = Literal["video", "audio", "subtitle"]
Availability = Literal["online", "offline"]


# --- Requests -------------------------------------------------------------


class AddClipRequest(BaseModel):
    asset_id: str = Field(min_length=1, max_length=40)
    track_id: str | None = Field(default=None, max_length=40)
    timeline_start_ms: int | None = Field(default=None, ge=0)
    source_in_ms: int = Field(default=0, ge=0)
    source_out_ms: int | None = Field(default=None, gt=0)
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class UpdateClipRequest(BaseModel):
    timeline_start_ms: int | None = Field(default=None, ge=0)
    source_in_ms: int | None = Field(default=None, ge=0)
    source_out_ms: int | None = None
    enabled: bool | None = None
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def check_has_change(self) -> "UpdateClipRequest":
        if (
            self.timeline_start_ms is None
            and self.source_in_ms is None
            and self.source_out_ms is None
            and self.enabled is None
        ):
            raise ValueError("至少需要提供一个要修改的字段")
        return self


class SplitClipRequest(BaseModel):
    at_ms: int = Field(ge=0)
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


# --- Responses ------------------------------------------------------------


class EditingResolutionRead(BaseModel):
    width: int
    height: int


class EditingSettingsRead(BaseModel):
    default_fps: int
    default_resolution: EditingResolutionRead
    audio_sample_rate: int
    color_space: str
    language: str
    frame_snap: bool


class EditingAssetRead(BaseModel):
    id: str
    type: Literal["video"]
    name: str
    media_id: str | None = None
    size_bytes: int | None = None
    duration_ms: int | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    has_audio: bool | None = None
    availability: Availability
    analysis_status: AnalysisStatus
    tags: list[str] = Field(default_factory=list)
    rating: int | None = None


class EditingClipSourceRead(BaseModel):
    asset_id: str
    in_ms: int
    out_ms: int


class EditingItemRead(BaseModel):
    id: str
    kind: Literal["clip"]
    name: str | None = None
    timeline_start_ms: int
    timeline_end_ms: int
    duration_ms: int
    speed: float
    enabled: bool
    source: EditingClipSourceRead


class EditingTrackStateRead(BaseModel):
    locked: bool
    muted: bool
    solo: bool
    hidden: bool


class EditingTrackRead(BaseModel):
    id: str
    type: TrackType
    name: str
    index: int
    state: EditingTrackStateRead
    items: list[EditingItemRead] = Field(default_factory=list)


class EditingSequenceFormatRead(BaseModel):
    fps: int
    width: int
    height: int
    sample_rate: int
    color_space: str


class EditingSequenceRead(BaseModel):
    id: str
    name: str
    revision: int
    locked: bool
    duration_ms: int
    format: EditingSequenceFormatRead
    tracks: list[EditingTrackRead] = Field(default_factory=list)
    transitions: list[Any] = Field(default_factory=list)
    markers: list[Any] = Field(default_factory=list)


class EditingProjectRead(BaseModel):
    project_id: str
    project_name: str
    revision: int
    recovered_from: Literal["backup"] | None = None
    settings: EditingSettingsRead
    assets: list[EditingAssetRead] = Field(default_factory=list)
    sequences: list[EditingSequenceRead] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class EditingMutationRead(BaseModel):
    revision: int
    sequence: EditingSequenceRead
    created_item: EditingItemRead | None = None
    updated_items: list[EditingItemRead] = Field(default_factory=list)
    deleted_item_id: str | None = None
    warnings: list[str] = Field(default_factory=list)
    recovered_from: Literal["backup"] | None = None
    idempotent_replay: bool = False