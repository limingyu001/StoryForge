"""API DTOs for director conversation sessions."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class DirectorSelection(BaseModel):
    item_ids: list[str] = Field(default_factory=list)
    storyboard_shot_ids: list[str] = Field(default_factory=list)
    time_range_ms: list[int] | None = None
    act_id: str | None = None
    description: str = ""


class DirectorSessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_job_id: str | None = None


class DirectorSessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    plan_job_id: str
    status: str
    active_plan_revision: int
    binding_ready: bool = False
    first_cut_ready: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None


class DirectorMessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=2000)
    selection: DirectorSelection | None = None
    mode: Literal["auto", "preview_only", "apply_directly"] = "auto"
    client_message_id: str | None = Field(default=None, max_length=64)


class BriefRegenerateRequest(BaseModel):
    """Explicit "regenerate brief" action; never goes through intent parsing."""

    model_config = ConfigDict(extra="forbid")

    notes: str = Field(default="", max_length=2000)
    client_message_id: str | None = Field(default=None, max_length=64)


class DirectorMessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_id: str
    role: str
    text: str
    artifact_ids: list[str] = Field(default_factory=list)
    created_at: datetime | None = None


class DirectorArtifactRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_id: str
    kind: str
    status: str
    base_plan_revision: int
    base_editing_revision: int
    # The immutable plan revision this storyboard artifact produces. ``None``
    # for detail edits and legacy artifacts.
    plan_revision: int | None = None
    human_summary: str
    payload: dict[str, Any] = Field(default_factory=dict)
    report: dict[str, Any] | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    applied_at: datetime | None = None


class DirectorTurnRead(BaseModel):
    message: DirectorMessageRead
    artifacts: list[DirectorArtifactRead] = Field(default_factory=list)
    needs_clarification: bool = False
    clarification_question: str | None = None
    status: str = "draft"


class DirectorTurnProgressRead(BaseModel):
    """Action-level progress of one director turn (not model reasoning)."""

    session_id: str
    client_message_id: str | None = None
    stage: str = "idle"
    message: str = ""
    elapsed_ms: int = 0
    done: bool = False
    error: str | None = None


class DirectorArtifactConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_editing_revision: int | None = Field(default=None, ge=0)


class EditingAgentDryRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact: dict[str, Any]
    editing_revision: int = Field(default=0, ge=0)


class EditingAgentApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact: dict[str, Any]
    editing_revision: int = Field(default=0, ge=0)