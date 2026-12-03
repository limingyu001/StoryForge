from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.editing.ids import (
    ASSET_ID_PATTERN,
    ITEM_ID_PATTERN,
    SEQUENCE_ID_PATTERN,
    TRACK_ID_PATTERN,
    TRANSACTION_ID_PATTERN,
)

AssetId = Annotated[str, StringConstraints(pattern=ASSET_ID_PATTERN)]
SequenceId = Annotated[str, StringConstraints(pattern=SEQUENCE_ID_PATTERN)]
TrackId = Annotated[str, StringConstraints(pattern=TRACK_ID_PATTERN)]
ItemId = Annotated[str, StringConstraints(pattern=ITEM_ID_PATTERN)]
TransactionId = Annotated[str, StringConstraints(pattern=TRANSACTION_ID_PATTERN)]

ProjectId = Annotated[str, StringConstraints(pattern=r"^project_[a-f0-9]{12}$")]
MediaId = Annotated[str, StringConstraints(pattern=r"^media_[a-f0-9]{12}$")]
RunId = Annotated[str, StringConstraints(pattern=r"^run_[a-f0-9]{12}$")]

AnalysisStatus = Literal["missing", "queued", "running", "ready", "failed"]
TrackType = Literal["video", "audio", "subtitle"]
AssetType = Literal["video"]
SourceKind = Literal["uploaded", "generated", "linked"]


class EditingModel(BaseModel):
    """Known fields validate strictly; unknown fields survive a roundtrip.

    ``extra="allow"`` is deliberate: P1 adds fields without bumping the schema
    major, and an older client must not be able to destroy them by opening and
    saving the document.
    """

    model_config = ConfigDict(extra="allow")


class EditingResolution(EditingModel):
    width: int = Field(ge=1)
    height: int = Field(ge=1)


class EditingSettings(EditingModel):
    default_fps: int = Field(default=30, ge=1, le=240)
    default_resolution: EditingResolution = Field(
        default_factory=lambda: EditingResolution(width=1920, height=1080)
    )
    audio_sample_rate: int = Field(default=48000, ge=1)
    color_space: str = "sdr_rec709"
    language: str = "zh-CN"
    frame_snap: bool = True
    default_text_style_id: str | None = None


class LastWrite(EditingModel):
    revision: int = Field(ge=1)
    transaction_id: TransactionId
    idempotency_key: str | None = None
    actor: str = "user"
    result: dict[str, Any] = Field(default_factory=dict)


class EditingMeta(EditingModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = None
    status: Literal["active", "archived"] = "active"
    revision: int = Field(ge=1)
    created_at: str
    updated_at: str
    created_by: str = "system"
    app_version: str = "0.1.0"
    last_write: LastWrite | None = None


class AssetProbe(EditingModel):
    duration_ms: int | None = Field(default=None, ge=0)
    fps: float | None = Field(default=None, gt=0)
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)
    rotation: int = 0
    has_audio: bool | None = None
    audio_sample_rate: int | None = Field(default=None, ge=1)
    audio_channels: int | None = Field(default=None, ge=1)
    vfr: bool = False
    color_space: str | None = None


class AssetSource(EditingModel):
    kind: SourceKind = "uploaded"
    media_id: MediaId | None = None
    relative_path: str | None = None
    sha256: str | None = None
    size_bytes: int | None = Field(default=None, ge=0)
    probe: AssetProbe | None = None


class AssetAnalysis(EditingModel):
    run_id: RunId | None = None
    status: AnalysisStatus = "missing"
    duration_ms: int | None = Field(default=None, ge=0)


class EditingAsset(EditingModel):
    id: AssetId
    type: AssetType = "video"
    name: str = Field(min_length=1, max_length=255)
    source: AssetSource
    analysis: AssetAnalysis = Field(default_factory=AssetAnalysis)
    text: dict[str, Any] | None = None
    tags: list[str] = Field(default_factory=list)
    rating: int | None = Field(default=None, ge=0, le=5)
    flag: Literal["pick", "reject"] | None = None
    notes: list[dict[str, Any]] = Field(default_factory=list)
    marked_ranges: list[dict[str, Any]] = Field(default_factory=list)
    created_at: str
    updated_at: str


class AssetLibrary(EditingModel):
    revision: int = Field(default=1, ge=1)
    items: list[EditingAsset] = Field(default_factory=list)


class TrackState(EditingModel):
    locked: bool = False
    muted: bool = False
    solo: bool = False
    hidden: bool = False


class ClipSource(EditingModel):
    asset_id: AssetId
    in_ms: int = Field(ge=0)
    out_ms: int

    @model_validator(mode="after")
    def check_range(self) -> "ClipSource":
        if self.out_ms <= self.in_ms:
            raise ValueError("source.out_ms 必须大于 source.in_ms")
        return self


class Provenance(EditingModel):
    created_by: str = "user"
    updated_by: str | None = None
    rationale: str | None = None
    deviation_reason: str | None = None


class ClipItem(EditingModel):
    id: ItemId
    kind: Literal["clip"] = "clip"
    name: str | None = None
    timeline_start_ms: int = Field(ge=0)
    speed: float = Field(default=1.0, gt=0)
    enabled: bool = True
    source: ClipSource
    linked_group_id: str | None = None
    shot_id: str | None = None
    effects: list[dict[str, Any]] = Field(default_factory=list)
    provenance: Provenance = Field(default_factory=Provenance)
    created_at: str
    updated_at: str


class EditingTrack(EditingModel):
    id: TrackId
    type: TrackType
    name: str
    index: int = Field(ge=0)
    state: TrackState = Field(default_factory=TrackState)
    effects: list[dict[str, Any]] = Field(default_factory=list)
    items: list[ClipItem] = Field(default_factory=list)


class SequenceFormat(EditingModel):
    fps: int = Field(ge=1, le=240)
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    sample_rate: int = Field(ge=1)
    color_space: str = "sdr_rec709"


class EditingSequence(EditingModel):
    id: SequenceId
    name: str = Field(min_length=1, max_length=120)
    revision: int = Field(ge=1)
    locked: bool = False
    storyboard_ref: dict[str, Any] | None = None
    format: SequenceFormat
    tracks: list[EditingTrack] = Field(default_factory=list)
    transitions: list[dict[str, Any]] = Field(default_factory=list)
    linked_groups: list[dict[str, Any]] = Field(default_factory=list)
    markers: list[dict[str, Any]] = Field(default_factory=list)
    effects: list[dict[str, Any]] = Field(default_factory=list)
    created_at: str
    updated_at: str


class EditingDocument(EditingModel):
    schema_version: str = "1.0"
    document_type: Literal["storyforge.editing_project"] = "storyforge.editing_project"
    project_id: ProjectId
    meta: EditingMeta
    settings: EditingSettings = Field(default_factory=EditingSettings)
    assets: AssetLibrary = Field(default_factory=AssetLibrary)
    collections: list[dict[str, Any]] = Field(default_factory=list)
    text_styles: list[dict[str, Any]] = Field(default_factory=list)
    transcripts: list[dict[str, Any]] = Field(default_factory=list)
    storyboards: list[dict[str, Any]] = Field(default_factory=list)
    sequences: list[EditingSequence] = Field(default_factory=list)
    extensions: dict[str, Any] = Field(default_factory=dict)


# --- Derived values (never persisted) -------------------------------------


def item_timeline_duration_ms(item: ClipItem) -> int:
    source_duration = item.source.out_ms - item.source.in_ms
    # Matches floor(duration / speed + 0.5) from the design document.
    return int((source_duration / item.speed) + 0.5)


def item_timeline_end_ms(item: ClipItem) -> int:
    return item.timeline_start_ms + item_timeline_duration_ms(item)


def sequence_duration_ms(sequence: EditingSequence) -> int:
    ends = [
        item_timeline_end_ms(item)
        for track in sequence.tracks
        for item in track.items
    ]
    return max(ends) if ends else 0