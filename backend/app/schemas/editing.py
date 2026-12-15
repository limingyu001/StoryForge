from __future__ import annotations

from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, Field, model_validator

from app.editing.ids import COVER_ID_PATTERN
from app.editing.schema import (
    AudioEnvelopePoint,
    BlendMode,
    CandidateRef,
    EffectParam,
    ItemTransform,
    NarrativeRole,
    SpeedCurve,
    StoryboardMode,
    TextRole,
    TextStyleBackground,
    TextStyleFill,
    TextStyleFont,
    TextStylePosition,
    TextStyleSafeArea,
    TextStyleShadow,
    TextStyleStroke,
    TextAnimation,
    TextVisualStyle,
    TrackState,
)

AnalysisStatus = Literal["missing", "queued", "running", "ready", "failed"]
TrackType = Literal["video", "audio", "subtitle", "overlay"]
Availability = Literal["online", "offline"]
RecoveredFrom = Literal["backup", "snapshot"]
RippleMode = Literal["lift", "ripple"]
RippleScope = Literal["linked", "track", "all_tracks"]


# --- Timeline requests ----------------------------------------------------


class EffectSeed(BaseModel):
    """Effect payload used when copying/duplicating items.

    The server always assigns fresh effect IDs; callers may send the source
    IDs and they are ignored.
    """

    type: str = Field(min_length=1, max_length=40)
    enabled: bool = True
    params: dict[str, EffectParam] = Field(default_factory=dict)


class AddItemRequest(BaseModel):
    kind: Literal["clip", "text", "overlay"] = "clip"
    asset_id: str | None = Field(default=None, max_length=40)
    track_id: str | None = Field(default=None, max_length=40)
    timeline_start_ms: int | None = Field(default=None, ge=0)
    source_in_ms: int | None = Field(default=None, ge=0)
    source_out_ms: int | None = Field(default=None, gt=0)
    link_audio: bool = True
    shot_id: str | None = Field(default=None, max_length=40)
    beat_id: str | None = Field(default=None, max_length=40)
    content: str | None = None
    role: TextRole = "subtitle"
    style_id: str | None = Field(default=None, max_length=40)
    text_style: TextVisualStyle | None = None
    art_text: dict[str, Any] | None = None
    fit: Literal["contain", "cover", "original"] = "contain"
    transform: ItemTransform | None = None
    speed_curve: SpeedCurve | None = None
    speed: float | None = Field(default=None, ge=0.25, le=4.0)
    blend_mode: BlendMode | None = None
    duration_ms: int | None = Field(default=None, gt=0)
    language: str | None = None
    speaker: str | None = None
    name: str | None = Field(default=None, max_length=255)
    enabled: bool = True
    effects: list[EffectSeed] | None = None
    fade_in_ms: int = Field(default=0, ge=0)
    fade_out_ms: int = Field(default=0, ge=0)
    audio_envelope: list[AudioEnvelopePoint] | None = None
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def check_kind_fields(self) -> "AddItemRequest":
        if self.kind == "clip" and not self.asset_id:
            raise ValueError("clip 片段必须提供 asset_id")
        if self.kind == "text":
            if not self.content or not self.content.strip():
                raise ValueError("text 片段必须提供 content")
        if self.kind == "overlay" and not self.asset_id and not self.art_text:
            raise ValueError("overlay 片段必须提供 asset_id 或 art_text")
        return self


# P0 callers import AddClipRequest; keep the old name as an alias.
AddClipRequest = AddItemRequest


class BatchMoveItem(BaseModel):
    item_id: str = Field(min_length=1, max_length=40)
    timeline_start_ms: int = Field(ge=0)


class BatchMoveRequest(BaseModel):
    moves: list[BatchMoveItem] = Field(min_length=1, max_length=200)
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class BatchDeleteRequest(BaseModel):
    item_ids: list[str] = Field(min_length=1, max_length=200)
    mode: Literal["lift", "ripple"] = "lift"
    ripple_scope: Literal["linked", "track", "all_tracks"] = "linked"
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


_UPDATE_NULLABLE_FIELDS = {
    "speed_curve",
    "text_style",
    "art_text",
    "style_id",
    "speaker",
    "shot_id",
    "beat_id",
    "rationale",
    "deviation_reason",
    "audio_envelope",
}


class UpdateItemRequest(BaseModel):
    timeline_start_ms: int | None = Field(default=None, ge=0)
    source_in_ms: int | None = Field(default=None, ge=0)
    source_out_ms: int | None = None
    # Editor speed control. The renderer and preview already read ClipItem.speed;
    # accepting it here makes the numeric input in the clip inspector real.
    speed: float | None = Field(default=None, ge=0.25, le=4.0)
    speed_curve: SpeedCurve | None = None
    blend_mode: BlendMode | None = None
    enabled: bool | None = None
    content: str | None = None
    role: TextRole | None = None
    style_id: str | None = None
    text_style: TextVisualStyle | None = None
    art_text: dict[str, Any] | None = None
    fit: Literal["contain", "cover", "original"] | None = None
    transform: ItemTransform | None = None
    duration_ms: int | None = Field(default=None, gt=0)
    speaker: str | None = None
    shot_id: str | None = None
    beat_id: str | None = None
    rationale: str | None = None
    deviation_reason: str | None = None
    fade_in_ms: int | None = Field(default=None, ge=0)
    fade_out_ms: int | None = Field(default=None, ge=0)
    audio_envelope: list[AudioEnvelopePoint] | None = None
    linked: bool = True
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def check_has_change(self) -> "UpdateItemRequest":
        fields = (
            "timeline_start_ms",
            "source_in_ms",
            "source_out_ms",
            "speed",
            "blend_mode",
            "enabled",
            "content",
            "role",
            "style_id",
            "text_style",
            "art_text",
            "fit",
            "transform",
            "duration_ms",
            "speaker",
            "shot_id",
            "beat_id",
            "rationale",
            "deviation_reason",
            "fade_in_ms",
            "fade_out_ms",
        )
        # These fields are meaningfully nullable: ``text_style: null`` clears
        # an independent style, ``style_id: null`` falls back to the default
        # style, ``speed_curve: null`` turns the curve off. Their presence in
        # the request counts even when the value is None.
        nullable_present = any(
            name in self.model_fields_set for name in _UPDATE_NULLABLE_FIELDS
        )
        if not nullable_present and all(
            getattr(self, name) is None for name in fields
        ):
            raise ValueError("至少需要提供一个要修改的字段")
        return self


UpdateClipRequest = UpdateItemRequest


class ReplaceClipSourceRequest(BaseModel):
    asset_id: str | None = Field(default=None, min_length=1, max_length=40)
    source_in_ms: int | None = Field(default=None, ge=0)
    source_out_ms: int | None = Field(default=None, gt=0)
    timeline_start_ms: int | None = Field(default=None, ge=0)
    speed: float | None = Field(default=None, ge=0.25, le=4.0)
    link_audio: bool | None = None
    preserve_effects: bool = True
    preserve_transform: bool = True


TransactionOp = Literal[
    "add_item",
    "replace_clip_source",
    "update_item",
    "delete_item",
    "add_effect",
    "update_effect",
    "remove_effect",
    "add_transition",
    "update_transition",
    "remove_transition",
    "update_track",
    "add_track",
    "delete_track",
    "move_item_to_track",
    "link_group",
    "unlink_group",
    "split_item",
]


class TransactionOperation(BaseModel):
    op: TransactionOp
    # Alias for items/tracks created earlier in the same transaction. Later
    # operations may pass this alias in any id field.
    local_id: str | None = Field(default=None, max_length=64)
    item_id: str | None = Field(default=None, max_length=64)
    effect_id: str | None = Field(default=None, max_length=40)
    transition_id: str | None = Field(default=None, max_length=40)
    track_id: str | None = Field(default=None, max_length=40)
    group_id: str | None = Field(default=None, max_length=40)
    payload: dict[str, Any] = Field(default_factory=dict)


class TransactionRequest(BaseModel):
    operations: list[TransactionOperation] = Field(min_length=1, max_length=200)
    dry_run: bool = False
    sequence_id: str | None = Field(default=None, max_length=40)
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class SplitClipRequest(BaseModel):
    at_ms: int = Field(ge=0)
    linked: bool = True
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class LinkGroupRequest(BaseModel):
    item_ids: list[str] = Field(min_length=2, max_length=2)
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class UpdateTrackRequest(BaseModel):
    state: TrackState
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class AddTrackRequest(BaseModel):
    type: TrackType
    name: str | None = Field(default=None, min_length=1, max_length=80)
    index: int | None = Field(default=None, ge=0)
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class MoveToTrackRequest(BaseModel):
    track_id: str = Field(min_length=1, max_length=40)
    timeline_start_ms: int | None = Field(default=None, ge=0)
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


# --- Effects / transitions / markers --------------------------------------


class AddEffectRequest(BaseModel):
    type: str = Field(min_length=1, max_length=40)
    params: dict[str, EffectParam] = Field(default_factory=dict)
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class UpdateEffectRequest(BaseModel):
    enabled: bool | None = None
    params: dict[str, EffectParam] | None = None
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def check_has_change(self) -> "UpdateEffectRequest":
        if self.enabled is None and self.params is None:
            raise ValueError("至少需要提供一个要修改的字段")
        return self


class AddTransitionRequest(BaseModel):
    track_id: str
    from_item_id: str
    to_item_id: str
    type: str | None = Field(default=None, min_length=1, max_length=64)
    duration_ms: int | None = Field(default=None, gt=0)
    alignment: Literal["center", "start", "end"] | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class UpdateTransitionRequest(BaseModel):
    type: str | None = Field(default=None, min_length=1, max_length=64)
    duration_ms: int | None = Field(default=None, gt=0)
    alignment: Literal["center", "start", "end"] | None = None
    params: dict[str, Any] | None = None
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def check_has_change(self) -> "UpdateTransitionRequest":
        if (
            self.type is None
            and self.duration_ms is None
            and self.alignment is None
            and self.params is None
        ):
            raise ValueError("至少需要提供一个要修改的字段")
        return self


class AddMarkerRequest(BaseModel):
    time_ms: int = Field(ge=0)
    name: str = Field(min_length=1, max_length=80)
    color: Literal["yellow", "green", "blue", "red", "purple"] = "yellow"
    note: str | None = None
    item_id: str | None = None
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class UpdateMarkerRequest(BaseModel):
    time_ms: int | None = Field(default=None, ge=0)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    color: Literal["yellow", "green", "blue", "red", "purple"] | None = None
    note: str | None = None
    item_id: str | None = None
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def check_has_change(self) -> "UpdateMarkerRequest":
        editable = (
            self.time_ms,
            self.name,
            self.color,
            self.note,
            self.item_id,
        )
        if all(value is None for value in editable):
            raise ValueError("至少需要提供一个要修改的字段")
        return self


# --- Storyboard requests --------------------------------------------------


class BeatInput(BaseModel):
    """Beat payload for a whole-list storyboard write.

    ``id`` is optional: existing beats keep their id when the list is replaced;
    new beats get a server-generated ``bt_`` id.
    """

    id: str | None = Field(default=None, max_length=40)
    order: int = Field(ge=1)
    purpose: str = Field(min_length=1)
    narrative_role: NarrativeRole | None = None
    duration_target_ms: int = Field(default=0, ge=0)
    duration_range_ms: list[int] = Field(default_factory=lambda: [0, 0])
    preferred_asset_ids: list[str] = Field(default_factory=list)
    locked_asset_ids: list[str] = Field(default_factory=list)
    must_include: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)
    notes: str | None = None

    @model_validator(mode="after")
    def check_duration_range(self) -> "BeatInput":
        if len(self.duration_range_ms) != 2:
            raise ValueError("duration_range_ms 必须包含两个值")
        low, high = self.duration_range_ms
        if low <= 0 or high < low:
            raise ValueError("beat duration_range_ms 非法")
        return self


class CreateStoryboardRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    brief: str = ""
    platform: str = ""
    mode: StoryboardMode = "shots"
    target_duration_ms: int = Field(default=0, ge=0)
    duration_range_ms: list[int] = Field(default_factory=lambda: [0, 0])
    constraints: dict[str, Any] = Field(default_factory=dict)
    beats: list[BeatInput] = Field(default_factory=list)
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class UpdateStoryboardRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    brief: str | None = None
    platform: str | None = None
    mode: StoryboardMode | None = None
    target_duration_ms: int | None = Field(default=None, ge=0)
    duration_range_ms: list[int] | None = None
    constraints: dict[str, Any] | None = None
    beats: list[BeatInput] | None = None
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class AddShotRequest(BaseModel):
    intent: str = ""
    duration_target_ms: int = Field(gt=0)
    duration_range_ms: list[int] = Field(default_factory=lambda: [0, 0])
    must_include: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)
    candidate_refs: list[CandidateRef] = Field(default_factory=list)
    status: Literal["draft", "approved", "rejected"] = "draft"
    notes: str | None = None
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class UpdateShotRequest(BaseModel):
    intent: str | None = None
    duration_target_ms: int | None = Field(default=None, gt=0)
    duration_range_ms: list[int] | None = None
    must_include: list[str] | None = None
    must_avoid: list[str] | None = None
    candidate_refs: list[CandidateRef] | None = None
    status: Literal["draft", "approved", "rejected"] | None = None
    notes: str | None = None
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class ApproveStoryboardRequest(BaseModel):
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class BindStoryboardRequest(BaseModel):
    storyboard_id: str
    storyboard_revision: int | None = Field(default=None, ge=1)
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


# --- Subtitle requests ----------------------------------------------------


class ImportTranscriptRequest(BaseModel):
    force: bool = False
    expected_revision: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class UpdateSegmentRequest(BaseModel):
    text: str | None = None
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = None
    speaker: str | None = None
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class GenerateSubtitlesRequest(BaseModel):
    transcript_id: str
    track_id: str | None = None
    max_chars: int = Field(default=18, ge=1)
    max_cps: float = Field(default=9.0, gt=0)
    min_duration_ms: int = Field(default=800, ge=1)
    max_duration_ms: int = Field(default=6000, ge=1)
    gap_ms: int = Field(default=80, ge=0)
    replace: bool = False
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class ArtTextRenderRequest(BaseModel):
    template_asset_id: str = Field(min_length=1, max_length=40)
    slots: dict[str, str] = Field(default_factory=dict)
    width: int = Field(default=1920, ge=320, le=3840)


class UpdateTextStyleRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    font: TextStyleFont | None = None
    fill: TextStyleFill | None = None
    stroke: TextStyleStroke | None = None
    shadow: TextStyleShadow | None = None
    background: TextStyleBackground | None = None
    position: TextStylePosition | None = None
    alignment: str | None = None
    line_height: float | None = Field(default=None, gt=0)
    max_chars_per_line: int | None = Field(default=None, ge=1)
    safe_area: TextStyleSafeArea | None = None
    animation: TextAnimation | None = None
    expected_revision: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


# --- Version requests -----------------------------------------------------


class CreateVersionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = None
    expected_index_revision: int | None = Field(default=None, ge=1)


class CreateCheckpointRequest(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    session_id: str | None = Field(default=None, max_length=64)
    expected_index_revision: int | None = Field(default=None, ge=1)


class SaveWorkspaceRequest(BaseModel):
    client_id: str = Field(min_length=1, max_length=64)
    state: dict[str, Any]


class DirectorBindingWriteRequest(BaseModel):
    """Director shot/beat-map payload plus the usual revision/idempotency fields."""

    session_id: str | None = Field(default=None, max_length=64)
    plan_job_id: str | None = Field(default=None, max_length=64)
    plan_revision: int | None = Field(default=None, ge=1)
    first_cut_at: str | None = None
    shot_map: dict[str, dict[str, Any]] = Field(default_factory=dict)
    beat_map: dict[str, dict[str, Any]] = Field(default_factory=dict)
    applied_detail_instruction_ids: list[str] = Field(default_factory=list)
    expected_revision: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)

    def binding_payload(self) -> dict[str, Any]:
        return self.model_dump(
            mode="json",
            exclude={"expected_revision", "idempotency_key"},
            exclude_none=True,
        )


# --- Response DTOs --------------------------------------------------------


class TransitionCatalogRead(BaseModel):
    version: str
    types: list[dict[str, Any]] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class CoverFrameSelection(BaseModel):
    mode: Literal["frame"] = "frame"
    time_ms: int = Field(ge=0)


class CoverImageSelection(BaseModel):
    mode: Literal["image"] = "image"
    cover_id: str = Field(pattern=COVER_ID_PATTERN)


CoverSelection = Annotated[
    Union[CoverFrameSelection, CoverImageSelection],
    Field(discriminator="mode"),
]


class RenderCreateRequest(BaseModel):
    cover: CoverSelection | None = None
    width: int | None = Field(default=None, ge=16, le=8192)
    height: int | None = Field(default=None, ge=16, le=8192)
    fps: int | None = Field(default=None, ge=1, le=120)
    video_bitrate_kbps: int | None = Field(default=None, ge=100, le=100_000)
    quality: Literal["draft", "standard", "high"] = "standard"
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def validate_output(self) -> RenderCreateRequest:
        if (self.width is None) != (self.height is None):
            raise ValueError("导出分辨率需要同时提供宽和高")
        if self.width is not None and self.width % 2:
            raise ValueError("导出宽度必须是偶数")
        if self.height is not None and self.height % 2:
            raise ValueError("导出高度必须是偶数")
        if (
            self.start_ms is not None
            and self.end_ms is not None
            and self.end_ms <= self.start_ms
        ):
            raise ValueError("导出区间的结束时间必须大于开始时间")
        return self


class CoverPreviewRequest(BaseModel):
    time_ms: int = Field(ge=0)
    width: int | None = Field(default=None, ge=16, le=8192)
    height: int | None = Field(default=None, ge=16, le=8192)


class CoverUploadRead(BaseModel):
    cover_id: str


class RenderJobRead(BaseModel):
    job_id: str
    status: Literal["queued", "running", "completed", "failed"]
    progress: float = 0.0
    message: str = ""
    error: str | None = None
    output: str | None = None
    cover: str | None = None
    cover_mode: str | None = None
    revision: int
    width: int
    height: int
    fps: int
    video_bitrate_kbps: int = 0
    audio_bitrate_kbps: int = 192
    estimated_size_bytes: int | None = None
    size_bytes: int | None = None
    duration_ms: int
    timeline_duration_ms: int | None = None
    start_ms: int = 0
    end_ms: int | None = None
    quality: Literal["draft", "standard", "high"] = "standard"
    created_at: str
    updated_at: str


class RenderListRead(BaseModel):
    jobs: list[RenderJobRead] = Field(default_factory=list)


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
    default_text_style_id: str | None = None


class LibrarySourceRead(BaseModel):
    asset_id: str
    type: str
    version: str | None = None
    sha256: str | None = None
    license: str | None = None
    attribution: str | None = None


class EditingFontRead(BaseModel):
    id: str
    name: str
    family: str
    format: str
    size_bytes: int
    license: str | None = None
    attribution: str | None = None
    library: LibrarySourceRead | None = None
    content_url: str


class EditingAssetRead(BaseModel):
    id: str
    type: Literal["video", "audio", "image", "art_text"]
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
    library: LibrarySourceRead | None = None
    art_text: dict[str, Any] | None = None


class EditingClipSourceRead(BaseModel):
    asset_id: str
    in_ms: int
    out_ms: int


class EditingTextRead(BaseModel):
    content: str
    role: str
    style_id: str | None = None
    style: dict[str, Any] | None = None
    language: str = "zh-CN"
    speaker: str | None = None
    source_ref: dict[str, str] | None = None


class EditingEffectRead(BaseModel):
    id: str
    type: str
    enabled: bool
    params: dict[str, Any] = Field(default_factory=dict)


class EditingArtTextRead(BaseModel):
    template_asset_id: str
    slots: dict[str, str] = Field(default_factory=dict)


class EditingOverlayRead(BaseModel):
    asset_id: str | None = None
    art_text: EditingArtTextRead | None = None
    fit: Literal["contain", "cover", "original"] = "contain"


class EditingItemRead(BaseModel):
    id: str
    kind: Literal["clip", "text", "overlay"]
    name: str | None = None
    timeline_start_ms: int
    timeline_end_ms: int
    duration_ms: int
    speed: float
    enabled: bool
    source: EditingClipSourceRead | None = None
    text: EditingTextRead | None = None
    overlay: EditingOverlayRead | None = None
    shot_id: str | None = None
    beat_id: str | None = None
    linked_group_id: str | None = None
    effects: list[EditingEffectRead] = Field(default_factory=list)
    transform: dict[str, Any] = Field(default_factory=dict)
    blend_mode: str | None = None
    speed_curve: dict[str, Any] | None = None
    fade_in_ms: int = 0
    fade_out_ms: int = 0
    audio_envelope: list[dict[str, Any]] | None = None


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
    storyboard_ref: dict[str, Any] | None = None
    format: EditingSequenceFormatRead
    tracks: list[EditingTrackRead] = Field(default_factory=list)
    transitions: list[dict[str, Any]] = Field(default_factory=list)
    linked_groups: list[dict[str, Any]] = Field(default_factory=list)
    markers: list[dict[str, Any]] = Field(default_factory=list)


class EditingDirectorBindingRead(BaseModel):
    session_id: str | None = None
    plan_job_id: str | None = None
    plan_revision: int | None = None
    first_cut_at: str | None = None
    shot_map: dict[str, dict[str, Any]] = Field(default_factory=dict)
    beat_map: dict[str, dict[str, Any]] = Field(default_factory=dict)
    applied_detail_instruction_ids: list[str] = Field(default_factory=list)


class EditingProjectRead(BaseModel):
    schema_version: str
    project_id: str
    project_name: str
    revision: int
    recovered_from: RecoveredFrom | None = None
    settings: EditingSettingsRead
    assets: list[EditingAssetRead] = Field(default_factory=list)
    fonts: list[EditingFontRead] = Field(default_factory=list)
    sequences: list[EditingSequenceRead] = Field(default_factory=list)
    storyboards: list[dict[str, Any]] = Field(default_factory=list)
    text_styles: list[dict[str, Any]] = Field(default_factory=list)
    transcripts: list[dict[str, Any]] = Field(default_factory=list)
    director_binding: EditingDirectorBindingRead | None = None
    warnings: list[str] = Field(default_factory=list)


class AssetReplaceRead(BaseModel):
    asset: EditingAssetRead
    affected_item_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    clamped: bool = False


class EditingSequenceBriefRead(BaseModel):
    id: str
    name: str
    revision: int
    duration_ms: int
    locked: bool = False
    format: EditingSequenceFormatRead


class EditingTrackBriefRead(BaseModel):
    id: str
    type: TrackType
    name: str
    index: int
    state: EditingTrackStateRead
    item_count: int = 0


class EditingAssetCountsRead(BaseModel):
    total: int = 0
    video: int = 0
    audio: int = 0
    image: int = 0
    art_text: int = 0
    offline: int = 0
    unanalyzed_video: int = 0


class EditingDirectorBindingBriefRead(BaseModel):
    ready: bool = False
    plan_job_id: str | None = None
    plan_revision: int | None = None
    first_cut_at: str | None = None
    bound_shots: int = 0
    missing_shots: int = 0
    bound_beats: int = 0
    missing_beats: int = 0


class EditingBriefRead(BaseModel):
    project_id: str
    project_name: str
    revision: int
    schema_version: str
    sequence: EditingSequenceBriefRead
    tracks: list[EditingTrackBriefRead] = Field(default_factory=list)
    assets: EditingAssetCountsRead = Field(default_factory=EditingAssetCountsRead)
    director_binding: EditingDirectorBindingBriefRead | None = None
    warnings: list[str] = Field(default_factory=list)
    draft_revision: int | None = None


class TimelineItemCompactRead(BaseModel):
    id: str
    kind: Literal["clip", "text", "overlay"]
    track_id: str
    track_type: TrackType
    start_ms: int
    end_ms: int
    duration_ms: int
    speed: float = 1.0
    enabled: bool = True
    asset_id: str | None = None
    source_in_ms: int | None = None
    source_out_ms: int | None = None
    shot_id: str | None = None
    beat_id: str | None = None
    shot_key: str | None = None
    effect_types: list[str] = Field(default_factory=list)
    transition_in_id: str | None = None
    transition_out_id: str | None = None
    text_preview: str | None = None
    text_role: str | None = None
    created_by: str | None = None
    updated_by: str | None = None
    user_modified: bool = False


class TimelineTrackCompactRead(BaseModel):
    id: str
    type: TrackType
    name: str
    index: int
    state: EditingTrackStateRead
    items: list[TimelineItemCompactRead] = Field(default_factory=list)


class TimelinePageRead(BaseModel):
    sequence_id: str
    sequence_revision: int
    total_duration_ms: int
    page: int = 1
    page_size: int = 100
    total: int = 0
    has_more: bool = False
    tracks: list[TimelineTrackCompactRead] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    draft_revision: int | None = None


class CompactMutationRead(BaseModel):
    revision: int
    sequence_revision: int | None = None
    created_item_ids: list[str] = Field(default_factory=list)
    updated_item_ids: list[str] = Field(default_factory=list)
    deleted_item_ids: list[str] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    dry_run: bool = False
    valid: bool = True
    idempotent_replay: bool = False


class EditingMutationRead(BaseModel):
    revision: int
    sequence: EditingSequenceRead
    created_item: EditingItemRead | None = None
    created_items: list[EditingItemRead] = Field(default_factory=list)
    updated_items: list[EditingItemRead] = Field(default_factory=list)
    deleted_item_id: str | None = None
    deleted_item_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    recovered_from: RecoveredFrom | None = None
    idempotent_replay: bool = False


class TransactionRead(BaseModel):
    revision: int
    sequence: EditingSequenceRead | None = None
    created_items: list[EditingItemRead] = Field(default_factory=list)
    updated_items: list[EditingItemRead] = Field(default_factory=list)
    deleted_item_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    dry_run: bool = False
    valid: bool = True
    issues: list[str] = Field(default_factory=list)
    idempotent_replay: bool = False


class EffectCatalogRead(BaseModel):
    version: str = "1.0"
    types: list[dict[str, Any]]
    errors: list[str] = Field(default_factory=list)


class StoryboardMutationRead(BaseModel):
    revision: int
    storyboard_revision: int
    storyboard: dict[str, Any]
    warnings: list[str] = Field(default_factory=list)
    recovered_from: RecoveredFrom | None = None
    idempotent_replay: bool = False


class StoryboardValidateRead(BaseModel):
    valid: bool
    issues: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ReconcileShotRead(BaseModel):
    shot_id: str
    order: int
    status: Literal["landed", "missing", "deviation"]
    item_ids: list[str] = Field(default_factory=list)
    actual_duration_ms: int = 0
    target_duration_ms: int = 0
    deviation_ms: int = 0
    missing: bool = False


class ReconcileBeatRead(BaseModel):
    beat_id: str
    order: int
    status: Literal["landed", "missing", "deviation"]
    item_ids: list[str] = Field(default_factory=list)
    actual_duration_ms: int = 0
    target_duration_ms: int = 0
    range_ms: list[int] = Field(default_factory=list)
    deviation_ms: int = 0
    missing: bool = False


class StoryboardReconcileRead(BaseModel):
    storyboard_id: str
    storyboard_revision: int
    sequence_id: str
    mode: StoryboardMode = "shots"
    shots: list[ReconcileShotRead] = Field(default_factory=list)
    beats: list[ReconcileBeatRead] = Field(default_factory=list)
    orphan_item_ids: list[str] = Field(default_factory=list)


class TranscriptMutationRead(BaseModel):
    revision: int
    transcript: dict[str, Any]
    warnings: list[str] = Field(default_factory=list)
    idempotent_replay: bool = False


class SubtitleGenerateRead(BaseModel):
    revision: int
    created_items: list[EditingItemRead] = Field(default_factory=list)
    updated_items: list[EditingItemRead] = Field(default_factory=list)
    deleted_item_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    idempotent_replay: bool = False


class TextStyleMutationRead(BaseModel):
    revision: int
    text_style: dict[str, Any]
    warnings: list[str] = Field(default_factory=list)
    idempotent_replay: bool = False


class SequenceValidateRead(BaseModel):
    valid: bool
    issues: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class SpeechIntervalRead(BaseModel):
    start_ms: int
    end_ms: int


class SpeechIntervalsRead(BaseModel):
    source: Literal["subtitle"] = "subtitle"
    intervals: list[SpeechIntervalRead] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class VersionEntryRead(BaseModel):
    id: str
    name: str
    description: str | None = None
    revision: int
    sha256: str
    created_by: str
    created_at: str
    session_id: str | None = None
    expires_at: str | None = None


class VersionCreateRead(BaseModel):
    revision: int
    index_revision: int
    version: VersionEntryRead


class CheckpointCreateRead(BaseModel):
    revision: int
    index_revision: int
    checkpoint: VersionEntryRead


class RestoreRead(BaseModel):
    revision: int
    restored_from: dict[str, Any]
    warnings: list[str] = Field(default_factory=list)


class ChangeFeedRead(BaseModel):
    since_revision: int
    current_revision: int
    changes: list[dict[str, Any]] = Field(default_factory=list)


class WorkspaceRead(BaseModel):
    client_id: str
    state: dict[str, Any] = Field(default_factory=dict)
    updated_at: str | None = None