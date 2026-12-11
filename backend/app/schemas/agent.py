"""API DTOs for the director/editor agent."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class AgentSelection(BaseModel):
    item_ids: list[str] = Field(default_factory=list)
    asset_ids: list[str] = Field(default_factory=list)
    time_range: dict[str, int] | None = None


class AgentSessionRead(BaseModel):
    session_id: str
    project_id: str
    status: str
    active_draft_id: str | None = None
    current_turn_id: str | None = None
    state: dict[str, Any] = Field(default_factory=dict)
    created_at: str | None = None
    updated_at: str | None = None


class AgentMessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    client_message_id: str | None = Field(default=None, max_length=64)
    selection: AgentSelection | None = None
    playhead_ms: int | None = Field(default=None, ge=0)
    mode_hint: Literal["storyboard", "shots_list", "instruction"] | None = None


class AgentTurnAccepted(BaseModel):
    turn_id: str
    session_id: str
    status: str
    duplicate: bool = False


class AgentTurnRead(BaseModel):
    turn_id: str
    project_id: str
    session_id: str | None = None
    status: str
    stage: str | None = None
    draft_id: str | None = None
    input: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None
    error_message: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    model: str = ""
    prompt_version: str = ""
    started_at: str | None = None
    finished_at: str | None = None
    updated_at: str | None = None


class AgentEventRead(BaseModel):
    seq: int
    turn_id: str
    event: str
    from_state: str = ""
    to_state: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    at: str | None = None


class AgentEventsRead(BaseModel):
    turn_id: str
    status: str
    events: list[AgentEventRead] = Field(default_factory=list)


class AgentAnswerRequest(BaseModel):
    answer: str = Field(min_length=1, max_length=4000)
    question_id: str | None = Field(default=None, max_length=64)


class AgentArtifactRead(BaseModel):
    artifact_id: str
    session_id: str
    project_id: str
    kind: str
    status: str
    base_editing_revision: int = 0
    base_sequence_revision: int | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    report: dict[str, Any] = Field(default_factory=dict)
    human_summary: str = ""
    created_at: str | None = None
    updated_at: str | None = None
    applied_at: str | None = None