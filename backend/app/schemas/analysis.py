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