"""API-layer schemas for director jobs (separate from the agent's IN/OUT)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.agents.director.contracts import Constraints, Intent, Policy


class DirectorJobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Omit ``index`` to let the backend build one from the project's persisted
    # analysis runs. The frontend uses this path: the director first reads what
    # material exists, then plans the storyboard.
    index: dict[str, Any] | None = None
    intent: Intent = Field(default_factory=Intent)
    constraints: Constraints = Field(default_factory=Constraints)
    policy: Policy = Field(default_factory=Policy)
    # v1 runs synchronously when requested; set false to create a queued job
    # and drive it with POST /jobs/{id}/run (or a future worker).
    execute: bool = True
    # When true and execute is true, the model run happens on a worker thread
    # and the HTTP request returns immediately (status starts queued/loading).
    background: bool = False


class DirectorProgressRead(BaseModel):
    """Live, DB-derived progress for a running director job.

    Act-level numbers come from the checkpoint directory, so no schema
    migration is needed and polls stay cheap.
    """

    job_id: str
    status: str
    elapsed_seconds: int = 0
    media_count: int = 0
    scene_count: int = 0
    moment_count: int = 0
    utterance_count: int = 0
    source_duration_ms: int = 0
    structure_ready: bool = False
    acts_done: int = 0
    acts_total: int = 0
    shots_done: int = 0
    validation_ready: bool = False
    current_act: str | None = None
    updated_at: datetime | None = None


class DirectorReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool
    feedback: str | None = Field(default=None, max_length=2000)


class DirectorJobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    status: str
    degraded: bool = False
    error_code: str | None = None
    error_message: str | None = None
    attempts: int = 0
    repair_count: int = 0
    revision_count: int = 0
    cost_usd: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    model: str = "stub"
    input_hash: str = ""
    has_plan: bool = False
    started_at: datetime | None = None
    finished_at: datetime | None = None
    updated_at: datetime | None = None

    @classmethod
    def from_job(cls, job: Any) -> DirectorJobRead:
        data = {
            column: getattr(job, column)
            for column in cls.model_fields
            if hasattr(job, column)
        }
        data["has_plan"] = bool(job.plan_json)
        return cls.model_validate(data)
