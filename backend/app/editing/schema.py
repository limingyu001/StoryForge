from __future__ import annotations

from typing import Annotated, Any, Literal, Union

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.editing.ids import (
    ASSET_ID_PATTERN,
    BEAT_ID_PATTERN,
    CHECKPOINT_ID_PATTERN,
    EFFECT_ID_PATTERN,
    FONT_ID_PATTERN,
    ITEM_ID_PATTERN,
    LINKED_GROUP_ID_PATTERN,
    MARKER_ID_PATTERN,
    SEQUENCE_ID_PATTERN,
    SHOT_ID_PATTERN,
    STORYBOARD_ID_PATTERN,
    TEXT_STYLE_ID_PATTERN,
    TRACK_ID_PATTERN,
    TRANSACTION_ID_PATTERN,
    TRANSCRIPT_ID_PATTERN,
    TRANSCRIPT_SEGMENT_ID_PATTERN,
    TRANSITION_ID_PATTERN,
    VERSION_ID_PATTERN,
    new_id,
)

CURRENT_SCHEMA_VERSION = "1.7"

AssetId = Annotated[str, StringConstraints(pattern=ASSET_ID_PATTERN)]
SequenceId = Annotated[str, StringConstraints(pattern=SEQUENCE_ID_PATTERN)]
TrackId = Annotated[str, StringConstraints(pattern=TRACK_ID_PATTERN)]
ItemId = Annotated[str, StringConstraints(pattern=ITEM_ID_PATTERN)]
TransactionId = Annotated[str, StringConstraints(pattern=TRANSACTION_ID_PATTERN)]
StoryboardId = Annotated[str, StringConstraints(pattern=STORYBOARD_ID_PATTERN)]
ShotId = Annotated[str, StringConstraints(pattern=SHOT_ID_PATTERN)]
BeatId = Annotated[str, StringConstraints(pattern=BEAT_ID_PATTERN)]
TextStyleId = Annotated[str, StringConstraints(pattern=TEXT_STYLE_ID_PATTERN)]
TranscriptId = Annotated[str, StringConstraints(pattern=TRANSCRIPT_ID_PATTERN)]
SegmentId = Annotated[str, StringConstraints(pattern=TRANSCRIPT_SEGMENT_ID_PATTERN)]
EffectId = Annotated[str, StringConstraints(pattern=EFFECT_ID_PATTERN)]
TransitionId = Annotated[str, StringConstraints(pattern=TRANSITION_ID_PATTERN)]
LinkedGroupId = Annotated[str, StringConstraints(pattern=LINKED_GROUP_ID_PATTERN)]
MarkerId = Annotated[str, StringConstraints(pattern=MARKER_ID_PATTERN)]
VersionId = Annotated[str, StringConstraints(pattern=VERSION_ID_PATTERN)]
CheckpointId = Annotated[str, StringConstraints(pattern=CHECKPOINT_ID_PATTERN)]
FontId = Annotated[str, StringConstraints(pattern=FONT_ID_PATTERN)]

ProjectId = Annotated[str, StringConstraints(pattern=r"^project_[a-f0-9]{12}$")]
MediaId = Annotated[str, StringConstraints(pattern=r"^media_[a-f0-9]{12}$")]
RunId = Annotated[str, StringConstraints(pattern=r"^run_[a-f0-9]{12}$")]

AnalysisStatus = Literal["missing", "queued", "running", "ready", "failed"]
TrackType = Literal["video", "audio", "subtitle", "overlay"]
AssetType = Literal["video", "audio", "image", "art_text"]
SourceKind = Literal["uploaded", "generated", "linked", "library"]
TextRole = Literal["subtitle", "title", "lower_third", "caption", "note"]
StoryboardStatus = Literal["draft", "approved", "rejected", "archived"]
ShotStatus = Literal["draft", "approved", "rejected"]
StoryboardMode = Literal["beats", "shots"]
NarrativeRole = Literal["hook", "build", "turn", "payoff", "outro"]
TransitionAlignment = Literal["center", "start", "end"]
MarkerColor = Literal["yellow", "green", "blue", "red", "purple"]
EffectParamMode = Literal["static", "keyframes"]
TransformProperty = Literal["x", "y", "scale", "rotation", "opacity"]
KeyframeEasing = Literal["linear", "ease_in", "ease_out", "ease_in_out"]
AnchorPoint = Literal["center", "top_left", "top_right", "bottom_left", "bottom_right"]
BlendMode = Literal[
    "normal",
    "multiply",
    "screen",
    "overlay",
    "darken",
    "lighten",
    "color-dodge",
    "color-burn",
    "hard-light",
    "soft-light",
    "difference",
    "exclusion",
]

HexColor = Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")]

TRANSFORM_KEYFRAME_LIMITS: dict[str, tuple[float, float]] = {
    "x": (-100_000.0, 100_000.0),
    "y": (-100_000.0, 100_000.0),
    "scale": (0.01, 10.0),
    "rotation": (-3600.0, 3600.0),
    "opacity": (0.0, 1.0),
}


class EditingModel(BaseModel):
    """Known fields validate strictly; unknown fields survive a roundtrip.

    ``extra="allow"`` is deliberate: P2 adds fields without bumping the schema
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


class LibrarySource(EditingModel):
    """Provenance for an asset imported from the online asset library.

    ``asset_id`` is the upstream library ID (e.g. ``bgm_xxx``). It is kept only
    so imports can be de-duplicated and traced; rendering always uses the
    project-local copy.
    """

    asset_id: str = Field(min_length=1, max_length=80)
    type: str = Field(min_length=1, max_length=40)
    version: str | None = None
    sha256: str | None = None
    license: str | None = None
    attribution: str | None = None
    original_url: str | None = None


class AssetSource(EditingModel):
    kind: SourceKind = "uploaded"
    media_id: MediaId | None = None
    relative_path: str | None = None
    sha256: str | None = None
    size_bytes: int | None = Field(default=None, ge=0)
    probe: AssetProbe | None = None
    library: LibrarySource | None = None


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


class EditingFont(EditingModel):
    """A project-local font file imported from the online font library."""

    id: FontId
    name: str = Field(min_length=1, max_length=120)
    family: str = Field(min_length=1, max_length=120)
    relative_path: str
    format: str = Field(min_length=1, max_length=16)
    size_bytes: int = Field(ge=0)
    sha256: str
    license: str | None = None
    attribution: str | None = None
    library: LibrarySource | None = None
    created_at: str
    updated_at: str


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


class TextSourceRef(EditingModel):
    transcript_id: TranscriptId
    segment_id: SegmentId


class TransformKeyframe(EditingModel):
    at_ms: int = Field(ge=0)
    value: float
    easing: KeyframeEasing = "linear"


class ItemTransform(EditingModel):
    x: float = Field(default=0.0, ge=-100_000, le=100_000)
    y: float = Field(default=0.0, ge=-100_000, le=100_000)
    scale: float = Field(default=1.0, ge=0.01, le=10.0)
    rotation: float = Field(default=0.0, ge=-3600, le=3600)
    opacity: float = Field(default=1.0, ge=0.0, le=1.0)
    anchor: AnchorPoint = "center"
    keyframes: dict[TransformProperty, list[TransformKeyframe]] = Field(
        default_factory=dict
    )

    @model_validator(mode="after")
    def check_keyframes(self) -> "ItemTransform":
        for prop, frames in self.keyframes.items():
            if len(frames) > 200:
                raise ValueError(f"{prop} 关键帧不能超过 200 个")
            previous: int | None = None
            low, high = TRANSFORM_KEYFRAME_LIMITS[prop]
            for frame in frames:
                if previous is not None and frame.at_ms <= previous:
                    raise ValueError(f"{prop} 关键帧必须按 at_ms 严格递增")
                if frame.value < low or frame.value > high:
                    raise ValueError(f"{prop} 关键帧值超出范围")
                previous = frame.at_ms
        return self


class SpeedPoint(EditingModel):
    """One control point on a clip-local speed curve.

    ``at`` is normalized clip progress (0 = clip start, 1 = clip end), so the
    curve survives trimming and splitting. ``speed`` is an absolute multiplier
    on top of ``ClipItem.speed``: a clip whose curve averages 2× plays twice as
    fast overall, so the curve changes both pacing and the clip's timeline
    duration.
    """

    at: float = Field(ge=0.0, le=1.0)
    speed: float = Field(ge=0.1, le=10.0)
    easing: KeyframeEasing = "linear"


class SpeedCurve(EditingModel):
    points: list[SpeedPoint] = Field(min_length=2, max_length=32)

    @model_validator(mode="after")
    def check_points(self) -> "SpeedCurve":
        ordered = sorted(self.points, key=lambda point: point.at)
        if abs(ordered[0].at) > 1e-6 or abs(ordered[-1].at - 1.0) > 1e-6:
            raise ValueError("速度曲线必须从 0 开始、到 1 结束")
        previous = -1.0
        for point in ordered:
            if point.at <= previous + 1e-9:
                raise ValueError("速度曲线控制点必须严格递增")
            previous = point.at
        self.points = ordered
        return self


_SPEED_INTEGRATION_STEPS = 16


def _ease_speed(progress: float, easing: str) -> float:
    t = min(1.0, max(0.0, progress))
    if easing == "ease_in":
        return t * t * t
    if easing == "ease_out":
        return 1.0 - (1.0 - t) ** 3
    if easing == "ease_in_out":
        if t < 0.5:
            return 4.0 * t * t * t
        return 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0
    return t


def speed_curve_area(curve: SpeedCurve | None) -> float:
    """Average speed of a curve, integrated over normalized clip progress."""
    if curve is None or len(curve.points) < 2:
        return 1.0
    points = sorted(curve.points, key=lambda point: point.at)
    total = 0.0
    for index in range(len(points) - 1):
        left = points[index]
        right = points[index + 1]
        length = right.at - left.at
        if length <= 0:
            continue
        steps = _SPEED_INTEGRATION_STEPS
        step = length / steps
        segment = 0.0
        for sample in range(steps + 1):
            u = step * sample
            eased = _ease_speed(u / length, left.easing)
            value = left.speed + (right.speed - left.speed) * eased
            weight = (
                1 if sample in (0, steps) else (4 if sample % 2 else 2)
            )
            segment += weight * value
        total += segment * step / 3.0
    return total if total > 1e-9 else 1.0


class TextStyleFont(EditingModel):
    family: str = "Noto Sans SC"
    asset_id: FontId | None = None
    size_px: int = Field(default=54, ge=1)
    weight: int = Field(default=600, ge=100, le=900)
    italic: bool = False


def _color_or_default(value: Any, fallback: str) -> Any:
    """A cleared color picker sends ``null``; keep the document renderable."""

    if value is None or value == "":
        return fallback
    return value


class TextStyleFill(EditingModel):
    color: HexColor = "#FFFFFF"
    opacity: float = Field(default=1.0, ge=0, le=1)

    @field_validator("color", mode="before")
    @classmethod
    def default_color(cls, value: Any) -> Any:
        return _color_or_default(value, "#FFFFFF")


class TextStyleStroke(EditingModel):
    color: HexColor = "#000000"
    width_px: int = Field(default=4, ge=0)
    opacity: float = Field(default=0.9, ge=0, le=1)

    @field_validator("color", mode="before")
    @classmethod
    def default_color(cls, value: Any) -> Any:
        return _color_or_default(value, "#000000")


class TextStyleShadow(EditingModel):
    color: HexColor = "#000000"
    opacity: float = Field(default=0.0, ge=0, le=1)
    blur_px: float = Field(default=6.0, ge=0, le=64)
    offset_x_px: float = Field(default=0.0, ge=-64, le=64)
    offset_y_px: float = Field(default=2.0, ge=-64, le=64)

    @field_validator("color", mode="before")
    @classmethod
    def default_color(cls, value: Any) -> Any:
        return _color_or_default(value, "#000000")


class TextStyleBackground(EditingModel):
    color: HexColor = "#000000"
    opacity: float = Field(default=0.0, ge=0, le=1)
    padding_px: int = Field(default=0, ge=0)

    @field_validator("color", mode="before")
    @classmethod
    def default_color(cls, value: Any) -> Any:
        return _color_or_default(value, "#000000")


class TextStylePosition(EditingModel):
    # Legacy layout anchor. Text items are positioned by ItemTransform.x/y;
    # x_pct/y_pct stay neutral (50) and only `anchor` is still read.
    x_pct: float = Field(default=50, ge=0, le=100)
    y_pct: float = Field(default=50, ge=0, le=100)
    anchor: Literal["center", "left", "right"] = "center"


class TextStyleSafeArea(EditingModel):
    width_pct: float = Field(default=90, gt=0, le=100)
    height_pct: float = Field(default=90, gt=0, le=100)


TextAnimationPreset = Literal[
    "none",
    "fade",
    "slide_up",
    "slide_down",
    "pop",
]


class TextAnimation(EditingModel):
    """Entrance/exit animation for one text style.

    ``in_ms``/``out_ms`` are measured from the text item's timeline edges.
    Preview and export share the same evaluation formula; see
    ``rendering/text_render.py`` and ``frontend/src/utils/textAnimation.ts``.
    """

    preset: TextAnimationPreset = "none"
    in_ms: int = Field(default=300, ge=0, le=10000)
    out_ms: int = Field(default=300, ge=0, le=10000)
    distance_px: int = Field(default=40, ge=0, le=400)
    easing: KeyframeEasing = "ease_out"


class TextVisualStyle(EditingModel):
    font: TextStyleFont = Field(default_factory=TextStyleFont)
    fill: TextStyleFill = Field(default_factory=TextStyleFill)
    stroke: TextStyleStroke = Field(default_factory=TextStyleStroke)
    shadow: TextStyleShadow = Field(default_factory=TextStyleShadow)
    background: TextStyleBackground = Field(default_factory=TextStyleBackground)
    position: TextStylePosition = Field(default_factory=TextStylePosition)
    alignment: str = "center"
    line_height: float = Field(default=1.25, gt=0)
    max_chars_per_line: int = Field(default=18, ge=1)
    safe_area: TextStyleSafeArea = Field(default_factory=TextStyleSafeArea)
    animation: TextAnimation | None = None

    @field_validator("animation", mode="before")
    @classmethod
    def normalize_animation(cls, value: Any) -> Any:
        """Older documents may carry ``{}`` or unused dicts here."""
        if value is None or value == {}:
            return None
        if isinstance(value, dict):
            preset = value.get("preset")
            if preset not in {"none", "fade", "slide_up", "slide_down", "pop"}:
                value = {**value, "preset": "none"}
        return value


class TextStyle(TextVisualStyle):
    id: TextStyleId
    name: str = Field(min_length=1, max_length=80)


class TextItemText(EditingModel):
    content: str = Field(min_length=1)
    role: TextRole = "subtitle"
    style_id: TextStyleId | None = None
    style: TextVisualStyle | None = None
    language: str = "zh-CN"
    speaker: str | None = None
    source_ref: TextSourceRef | None = None


class EffectParam(EditingModel):
    mode: EffectParamMode = "static"
    value: Any = None
    keyframes: list[dict[str, Any]] | None = None
    extrapolation: str | None = None


class EffectInstance(EditingModel):
    id: EffectId
    type: str = Field(min_length=1, max_length=40)
    enabled: bool = True
    params: dict[str, EffectParam] = Field(default_factory=dict)


class AudioEnvelopePoint(EditingModel):
    """One gain automation point on an audio clip.

    ``at_ms`` is measured from the clip's timeline start (not from the source
    in-point), so trimming the right edge never moves earlier points.
    """

    at_ms: int = Field(ge=0)
    gain_db: float = Field(ge=-60, le=0)
    easing: KeyframeEasing = "linear"


class ClipItem(EditingModel):
    id: ItemId
    kind: Literal["clip"] = "clip"
    name: str | None = None
    timeline_start_ms: int = Field(ge=0)
    speed: float = Field(default=1.0, gt=0)
    speed_curve: SpeedCurve | None = None
    blend_mode: BlendMode = "normal"
    enabled: bool = True
    source: ClipSource
    transform: ItemTransform = Field(default_factory=ItemTransform)
    linked_group_id: LinkedGroupId | None = None
    shot_id: ShotId | None = None
    beat_id: BeatId | None = None
    effects: list[EffectInstance] = Field(default_factory=list)
    # Audio-only controls. Validation rejects them on non-audio tracks; video
    # clips reach the same behaviour through their linked audio clip.
    fade_in_ms: int = Field(default=0, ge=0)
    fade_out_ms: int = Field(default=0, ge=0)
    audio_envelope: list[AudioEnvelopePoint] | None = None
    provenance: Provenance = Field(default_factory=Provenance)
    created_at: str
    updated_at: str


class TextItem(EditingModel):
    id: ItemId
    kind: Literal["text"] = "text"
    name: str | None = None
    timeline_start_ms: int = Field(ge=0)
    duration_ms: int = Field(gt=0)
    speed: float = Field(default=1.0, gt=0)
    enabled: bool = True
    text: TextItemText
    transform: ItemTransform = Field(default_factory=ItemTransform)
    linked_group_id: LinkedGroupId | None = None
    shot_id: ShotId | None = None
    beat_id: BeatId | None = None
    effects: list[EffectInstance] = Field(default_factory=list)
    provenance: Provenance = Field(default_factory=Provenance)
    created_at: str
    updated_at: str


class ArtTextContent(EditingModel):
    template_asset_id: AssetId
    slots: dict[str, str] = Field(default_factory=dict)


class OverlayItem(EditingModel):
    id: ItemId
    kind: Literal["overlay"] = "overlay"
    name: str | None = None
    timeline_start_ms: int = Field(ge=0)
    duration_ms: int = Field(gt=0)
    speed: float = Field(default=1.0, gt=0)
    enabled: bool = True
    asset_id: AssetId | None = None
    art_text: ArtTextContent | None = None
    transform: ItemTransform = Field(default_factory=ItemTransform)
    blend_mode: BlendMode = "normal"
    fit: Literal["contain", "cover", "original"] = "contain"
    linked_group_id: LinkedGroupId | None = None
    shot_id: ShotId | None = None
    beat_id: BeatId | None = None
    effects: list[EffectInstance] = Field(default_factory=list)
    provenance: Provenance = Field(default_factory=Provenance)
    created_at: str
    updated_at: str

    @model_validator(mode="after")
    def check_source(self) -> "OverlayItem":
        if (self.asset_id is None) == (self.art_text is None):
            raise ValueError("叠加片段必须且只能提供 asset_id 或 art_text")
        return self


EditingItem = Annotated[
    Union[ClipItem, TextItem, OverlayItem], Field(discriminator="kind")
]


class EditingTrack(EditingModel):
    id: TrackId
    type: TrackType
    name: str
    index: int = Field(ge=0)
    state: TrackState = Field(default_factory=TrackState)
    effects: list[EffectInstance] = Field(default_factory=list)
    items: list[EditingItem] = Field(default_factory=list)


class SequenceFormat(EditingModel):
    fps: int = Field(ge=1, le=240)
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    sample_rate: int = Field(ge=1)
    color_space: str = "sdr_rec709"


class StoryboardRef(EditingModel):
    id: StoryboardId
    revision: int = Field(ge=1)


class Transition(EditingModel):
    id: TransitionId
    track_id: TrackId
    from_item_id: ItemId
    to_item_id: ItemId
    type: str = Field(min_length=1, max_length=64)
    duration_ms: int = Field(gt=0)
    alignment: TransitionAlignment = "center"
    params: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class LinkedGroup(EditingModel):
    id: LinkedGroupId
    type: Literal["av"] = "av"
    item_ids: list[ItemId] = Field(min_length=2)
    created_at: str


class Marker(EditingModel):
    id: MarkerId
    time_ms: int = Field(ge=0)
    name: str = Field(min_length=1, max_length=80)
    color: MarkerColor = "yellow"
    note: str | None = None
    item_id: ItemId | None = None
    created_at: str


class EditingSequence(EditingModel):
    id: SequenceId
    name: str = Field(min_length=1, max_length=120)
    revision: int = Field(ge=1)
    locked: bool = False
    storyboard_ref: StoryboardRef | None = None
    format: SequenceFormat
    tracks: list[EditingTrack] = Field(default_factory=list)
    transitions: list[Transition] = Field(default_factory=list)
    linked_groups: list[LinkedGroup] = Field(default_factory=list)
    markers: list[Marker] = Field(default_factory=list)
    effects: list[EffectInstance] = Field(default_factory=list)
    created_at: str
    updated_at: str


class CandidateRef(EditingModel):
    asset_id: AssetId
    in_ms: int = Field(ge=0)
    out_ms: int
    score: float | None = None
    reason: str | None = None

    @model_validator(mode="after")
    def check_range(self) -> "CandidateRef":
        if self.out_ms <= self.in_ms:
            raise ValueError("候选区间 out_ms 必须大于 in_ms")
        return self


class Shot(EditingModel):
    id: ShotId
    order: int = Field(ge=1)
    intent: str = ""
    duration_target_ms: int = Field(gt=0)
    duration_range_ms: list[int] = Field(default_factory=lambda: [0, 0])
    must_include: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)
    candidate_refs: list[CandidateRef] = Field(default_factory=list)
    status: ShotStatus = "draft"
    notes: str | None = None
    created_at: str
    updated_at: str

    @model_validator(mode="after")
    def check_duration_range(self) -> "Shot":
        if len(self.duration_range_ms) != 2:
            raise ValueError("duration_range_ms 必须包含两个值")
        if self.duration_range_ms[0] > self.duration_range_ms[1]:
            raise ValueError("duration_range_ms 起点不能大于终点")
        return self


class Beat(EditingModel):
    """One narrative beat in a beat-mode storyboard.

    A beat describes intent, a hard duration range and content constraints; it
    deliberately carries no source in/out points or timeline positions. The
    editor agent decides those when it lands the beat in the draft.
    """

    id: BeatId
    order: int = Field(ge=1)
    purpose: str = Field(min_length=1)
    narrative_role: NarrativeRole | None = None
    # Reference duration; only duration_range_ms participates in hard checks.
    duration_target_ms: int = Field(default=0, ge=0)
    duration_range_ms: list[int] = Field(default_factory=lambda: [0, 0])
    preferred_asset_ids: list[AssetId] = Field(default_factory=list)
    locked_asset_ids: list[AssetId] = Field(default_factory=list)
    must_include: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)
    notes: str | None = None

    @model_validator(mode="after")
    def check_duration_range(self) -> "Beat":
        if len(self.duration_range_ms) != 2:
            raise ValueError("duration_range_ms 必须包含两个值")
        low, high = self.duration_range_ms
        if low <= 0:
            raise ValueError("beat duration_range_ms 起点必须大于 0")
        if low > high:
            raise ValueError("beat duration_range_ms 起点不能大于终点")
        return self


class Storyboard(EditingModel):
    id: StoryboardId
    name: str = Field(min_length=1, max_length=120)
    revision: int = Field(ge=1)
    status: StoryboardStatus = "draft"
    mode: StoryboardMode = "shots"
    brief: str = ""
    platform: str = ""
    target_duration_ms: int = Field(ge=0)
    duration_range_ms: list[int] = Field(default_factory=lambda: [0, 0])
    constraints: dict[str, Any] = Field(default_factory=dict)
    beats: list[Beat] = Field(default_factory=list)
    shots: list[Shot] = Field(default_factory=list)
    approved_by: str | None = None
    approved_at: str | None = None
    created_at: str
    updated_at: str

    @model_validator(mode="after")
    def check_duration_range(self) -> "Storyboard":
        if len(self.duration_range_ms) != 2:
            raise ValueError("duration_range_ms 必须包含两个值")
        low, high = self.duration_range_ms
        if low > high:
            raise ValueError("duration_range_ms 起点不能大于终点")
        if self.mode == "beats":
            if not self.beats:
                raise ValueError("beats 模式的故事板必须至少包含一个 beat")
            if self.shots:
                raise ValueError("beats 模式的故事板不能同时包含 shots")
            if low <= 0:
                raise ValueError("beats 模式的故事板必须有有效的 duration_range_ms")
            orders = [beat.order for beat in self.beats]
            if sorted(orders) != list(range(1, len(orders) + 1)):
                raise ValueError("beat order 必须从 1 连续排列")
            beat_ids = [beat.id for beat in self.beats]
            if len(set(beat_ids)) != len(beat_ids):
                raise ValueError("beat id 不能重复")
            total_min = sum(beat.duration_range_ms[0] for beat in self.beats)
            total_max = sum(beat.duration_range_ms[1] for beat in self.beats)
            if total_min > high or total_max < low:
                raise ValueError(
                    "各 beat 的时长范围总和与故事板总范围不相交"
                )
        elif self.beats:
            raise ValueError("shots 模式的故事板不能包含 beats")
        return self


class TranscriptSegment(EditingModel):
    id: SegmentId
    start_ms: int = Field(ge=0)
    end_ms: int
    text: str
    speaker: str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    analysis_utterance_id: str | None = None

    @model_validator(mode="after")
    def check_range(self) -> "TranscriptSegment":
        if self.end_ms <= self.start_ms:
            raise ValueError("segment.end_ms 必须大于 start_ms")
        return self


class TranscriptTimebase(EditingModel):
    unit: Literal["ms"] = "ms"
    granularity: Literal["vad_segment"] = "vad_segment"


class Transcript(EditingModel):
    id: TranscriptId
    asset_id: AssetId
    language: str = "zh-CN"
    source: Literal["analysis", "asr"] = "analysis"
    analysis_run_id: RunId | None = None
    timebase: TranscriptTimebase = Field(default_factory=TranscriptTimebase)
    revision: int = Field(default=1, ge=1)
    segments: list[TranscriptSegment] = Field(default_factory=list)
    created_at: str
    updated_at: str


class EditingDocument(EditingModel):
    schema_version: str = CURRENT_SCHEMA_VERSION
    document_type: Literal["storyforge.editing_project"] = "storyforge.editing_project"
    project_id: ProjectId
    meta: EditingMeta
    settings: EditingSettings = Field(default_factory=EditingSettings)
    assets: AssetLibrary = Field(default_factory=AssetLibrary)
    collections: list[dict[str, Any]] = Field(default_factory=list)
    fonts: list[EditingFont] = Field(default_factory=list)
    text_styles: list[TextStyle] = Field(default_factory=list)
    transcripts: list[Transcript] = Field(default_factory=list)
    storyboards: list[Storyboard] = Field(default_factory=list)
    sequences: list[EditingSequence] = Field(default_factory=list)
    extensions: dict[str, Any] = Field(default_factory=dict)


# --- Defaults / derived values (never persisted except by bootstrap) -------


def build_default_text_style(style_id: str | None = None) -> TextStyle:
    return TextStyle(
        id=style_id or new_id("sty"),
        name="默认字幕",
        font=TextStyleFont(),
        fill=TextStyleFill(),
        stroke=TextStyleStroke(),
        shadow=TextStyleShadow(),
        background=TextStyleBackground(),
        position=TextStylePosition(),
        alignment="center",
        line_height=1.25,
        max_chars_per_line=18,
        safe_area=TextStyleSafeArea(),
        animation=None,
    )


def item_timeline_duration_ms(item: EditingItem) -> int:
    if item.kind in {"text", "overlay"}:
        return int(item.duration_ms)
    source_duration = item.source.out_ms - item.source.in_ms
    speed = item.speed if item.speed > 0 else 1.0
    area = speed_curve_area(item.speed_curve) if item.speed_curve else 1.0
    # Constant speed matches floor(duration / speed + 0.5); a curve also
    # changes the total duration through its integrated average speed.
    return int((source_duration / (speed * area)) + 0.5)


def item_timeline_end_ms(item: EditingItem) -> int:
    return item.timeline_start_ms + item_timeline_duration_ms(item)


def sequence_duration_ms(sequence: EditingSequence) -> int:
    ends = [
        item_timeline_end_ms(item)
        for track in sequence.tracks
        for item in track.items
    ]
    return max(ends) if ends else 0