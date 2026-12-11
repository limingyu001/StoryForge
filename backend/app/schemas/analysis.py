from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class AnalysisRunRead(BaseModel):
    run_id: str
    media_id: str
    media_file_name: str
    engine_status: str
    index_status: str
    stage: str | None = None
    progress: int = 0
    message: str | None = None
    elapsed_seconds: int = 0
    warnings: list[Any] = Field(default_factory=list)
    error: str | None = None
    is_active: bool = False
    reused_from_run_id: str | None = None
    detail_available: bool = False
    index_available: bool = False
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class AnalysisBatchItem(BaseModel):
    media_id: str
    media_file_name: str
    action: Literal["started", "reindexed", "skipped", "failed"]
    message: str | None = None


class AnalysisBatchResponse(BaseModel):
    total: int = 0
    started: int = 0
    reindexed: int = 0
    skipped: int = 0
    failed: int = 0
    items: list[AnalysisBatchItem] = Field(default_factory=list)


class AnalysisSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    media_id: str | None = None
    kinds: list[str] | None = None
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, ge=0)
    top_k: int = Field(default=8, ge=1, le=50)

    @model_validator(mode="after")
    def check_span(self) -> "AnalysisSearchRequest":
        if (
            self.start_ms is not None
            and self.end_ms is not None
            and self.start_ms >= self.end_ms
        ):
            raise ValueError("start_ms 必须小于 end_ms")
        return self


class RetrievalSpan(BaseModel):
    start_ms: int | None = None
    end_ms: int | None = None


class RetrievalItem(BaseModel):
    run_id: str
    media_id: str
    media_file_name: str
    kind: str
    ref: str
    scene_id: str | None = None
    span: RetrievalSpan
    score: float
    text: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class RetrievalResponse(BaseModel):
    query: str
    results: list[RetrievalItem] = Field(default_factory=list)


# --- Asset cards / analysis windows (agent read surface) ------------------


class AnalysisSpanRead(BaseModel):
    start_ms: int
    end_ms: int


class AssetCardStructureRead(BaseModel):
    role: str | None = None
    span: AnalysisSpanRead
    summary: str = ""


class AssetCardHighlightRead(BaseModel):
    span: AnalysisSpanRead
    title: str
    reason: str | None = None


class AssetCardStatsRead(BaseModel):
    scene_count: int = 0
    utterance_count: int = 0
    key_moment_count: int = 0
    audio_event_count: int = 0


class AssetCardRead(BaseModel):
    asset_id: str
    name: str
    duration_ms: int | None = None
    analysis_status: str = "missing"
    title: str = ""
    one_line: str = ""
    content_type: str = ""
    tone: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    structure: list[AssetCardStructureRead] = Field(default_factory=list)
    highlights: list[AssetCardHighlightRead] = Field(default_factory=list)
    stats: AssetCardStatsRead = Field(default_factory=AssetCardStatsRead)


class AssetCardsRead(BaseModel):
    cards: list[AssetCardRead] = Field(default_factory=list)
    omitted: int = 0
    truncated: bool = False


class AnalysisWindowSceneRead(BaseModel):
    scene_id: str | None = None
    ref: str
    span: AnalysisSpanRead
    summary: str = ""
    narrative_role: str | None = None
    tags: list[str] = Field(default_factory=list)
    usable_ranges: list[AnalysisSpanRead] = Field(default_factory=list)


class AnalysisWindowMomentRead(BaseModel):
    moment_id: str | None = None
    ref: str
    span: AnalysisSpanRead
    title: str = ""
    reason: str | None = None


class AnalysisWindowUtteranceRead(BaseModel):
    utterance_id: str | None = None
    ref: str
    span: AnalysisSpanRead
    text: str = ""


class AnalysisWindowAudioEventRead(BaseModel):
    event_id: str | None = None
    ref: str
    span: AnalysisSpanRead
    label: str = ""


class AnalysisWindowFrameRead(BaseModel):
    timestamp_ms: int
    ref: str
    description: str = ""
    reason: str | None = None


class AnalysisWindowChangeRead(BaseModel):
    change_id: str | None = None
    ref: str
    span: AnalysisSpanRead
    description: str = ""


class AnalysisWindowRead(BaseModel):
    asset_id: str
    run_id: str
    window: AnalysisSpanRead
    scenes: list[AnalysisWindowSceneRead] = Field(default_factory=list)
    moments: list[AnalysisWindowMomentRead] = Field(default_factory=list)
    utterances: list[AnalysisWindowUtteranceRead] = Field(default_factory=list)
    audio_events: list[AnalysisWindowAudioEventRead] = Field(default_factory=list)
    frames: list[AnalysisWindowFrameRead] = Field(default_factory=list)
    changes: list[AnalysisWindowChangeRead] = Field(default_factory=list)
    usable_ranges: list[AnalysisSpanRead] = Field(default_factory=list)
    truncated: bool = False