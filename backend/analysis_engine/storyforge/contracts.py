"""Shared data contracts. Time is integer milliseconds from the original video start."""

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class TimeSpan:
    """Half-open interval [start_ms, end_ms)."""

    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class MediaInfo:
    source_video: Path
    duration_ms: int | None
    has_audio: bool
    media_type: str = "video"


@dataclass(frozen=True)
class Track:
    file: Path
    span: TimeSpan  # Track time in the original video timebase.


@dataclass(frozen=True)
class MediaTracks:
    video: Track
    audio: Track | None


@dataclass(frozen=True)
class Segment:
    segment_id: str
    span: TimeSpan


@dataclass(frozen=True)
class Frame:
    timestamp_ms: int
    file: str | None  # Relative to the output directory.
    description: str | None = None
    frame_id: str = ""
    reason: str = "sample"  # anchor / change / representative
    change_signal_id: str | None = None
    requested_ms: int | None = None
    extracted_ms: int | None = None
    approximate: bool = False
    near_duplicate_of: str | None = None


@dataclass(frozen=True)
class ChangeSignal:
    """A visual change candidate with before/after support points."""

    signal_id: str
    segment_id: str
    source: str  # diff_peak / scene_cut
    peak_ms: int
    span: TimeSpan
    strength: float
    before_ms: int | None = None
    after_ms: int | None = None
    selected_frame_ids: tuple[str, ...] = ()
    pair_complete: bool = True


@dataclass(frozen=True)
class VisualChange:
    """One visual change supported by at least two frames."""

    span: TimeSpan
    description: str
    frame_ids: list[str] = field(default_factory=list)
    confidence: float | None = None  # Model self-report, not calibrated probability.


@dataclass(frozen=True)
class VisualChangeRecord:
    change_id: str
    scene_id: str
    span: TimeSpan
    description: str
    frame_ids: list[str]
    confidence: float | None


@dataclass(frozen=True)
class VisualSegment:
    segment_id: str
    span: TimeSpan
    frames: list[Frame]
    summary: str
    changes: list[VisualChange] = field(default_factory=list)
    status: str = "ok"  # ok / no_usable_frames
    change_signals: list[ChangeSignal] = field(default_factory=list)


@dataclass(frozen=True)
class ExcludedVisualRange:
    span: TimeSpan
    reason: str
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class VisualResult:
    segments: list[VisualSegment]
    excluded_ranges: list[ExcludedVisualRange]
    change_signals: list[ChangeSignal] = field(default_factory=list)
    status: str = "ok"


@dataclass(frozen=True)
class SoundLabel:
    label: str
    score: float


@dataclass(frozen=True)
class SedWindow:
    span: TimeSpan
    rms: float
    labels: list[SoundLabel]


@dataclass(frozen=True)
class SoundEvent:
    event_id: str
    span: TimeSpan
    label: str
    score: float
    window_count: int
    alternatives: list[SoundLabel] = field(default_factory=list)


@dataclass(frozen=True)
class AudioClip:
    clip_id: str
    event_id: str
    trim_span: TimeSpan
    file: str | None


@dataclass(frozen=True)
class AudioResult:
    has_audio: bool
    events: list[SoundEvent]
    clips: list[AudioClip]
    status: str = "ok"  # ok / partial / unavailable
    warnings: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class Utterance:
    utterance_id: str
    span: TimeSpan  # VAD speech evidence.
    text: str
    language: str
    status: str  # ok / empty / failed / skipped
    source_vad_spans: list[TimeSpan] = field(default_factory=list)
    padding_ms: int = 0
    file: str | None = None
    asr_span: TimeSpan | None = None  # Padded audio actually sent.
    error: str | None = None


@dataclass(frozen=True)
class SpeechResult:
    has_speech: bool
    vad_ranges: list[TimeSpan]
    utterances: list[Utterance]
    transcript: str
    language_requested: str
    status: str  # ok / partial / unavailable
    warnings: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class SceneAnalysis:
    scene_id: str
    status: str
    summary: str
    tags: list[str]
    narrative_role: str
    cross_modal: list[str]
    highlight: bool


@dataclass(frozen=True)
class KeyMoment:
    moment_id: str
    span: TimeSpan
    title: str
    description: str
    reason: str
    scene_id: str | None
    modalities: list[str]


@dataclass(frozen=True)
class OverallAnalysis:
    source: str  # model / fallback / disabled
    title: str
    one_line_summary: str
    summary: str
    content_type: str
    tone: list[str]
    narrative_structure: list[dict]
    main_subjects: list[dict]
    locations: list[dict]
    keywords: list[str]
    cross_modal_insights: list[str]
    evidence: dict
    editing_suggestions: list[dict]


@dataclass(frozen=True)
class AggregationResult:
    overall: OverallAnalysis
    scene_summaries: list[SceneAnalysis]
    key_moments: list[KeyMoment]
    facets: dict
    warnings: list[dict] = field(default_factory=list)
    #: ok = model output (or legacy local-only fallback such as "no scenes");
    #: failed = the aggregation model call failed and the result is a fallback.
    #: A failed aggregation must never look like a successful one.
    status: str = "ok"


@dataclass(frozen=True)
class AnalysisResult:
    media: MediaInfo
    visual: VisualResult
    audio: AudioResult
    speech: SpeechResult
    aggregation: AggregationResult | None
    status: str  # ok / partial
    warnings: list[dict] = field(default_factory=list)