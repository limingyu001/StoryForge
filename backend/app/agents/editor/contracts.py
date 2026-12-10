"""Contracts between the director and the future editing agent.

These models describe what the editing agent can do and what it reports after
executing a director artifact. They intentionally do not import director plan
models: the director passes its artifact payload as data.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ApplyStatus = Literal[
    "applied",
    "partial",
    "rejected",
    "unsupported",
    "needs_clarification",
    "conflict",
    "failed",
]


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EditingAgentCapabilities(_Contract):
    supported_detail_categories: list[str] = Field(default_factory=list)
    limits: dict[str, Any] = Field(default_factory=dict)
    text_animations: list[str] = Field(default_factory=list)
    transition_types: list[str] = Field(default_factory=list)
    supports_dry_run: bool = False
    supports_atomic_apply: bool = False

    @classmethod
    def default(cls) -> "EditingAgentCapabilities":
        return cls(
            supported_detail_categories=[
                "subtitle_text",
                "subtitle_style",
                "text_overlay",
                "color_grade",
                "transition",
                "audio_mix",
                "pacing",
                "framing",
                "style",
            ],
            limits={
                "speed_range": [0.25, 4.0],
                "max_text_chars": 60,
                "max_affected_shots_per_instruction": 150,
            },
            text_animations=[
                "none",
                "fade",
                "slide_up",
                "slide_down",
                "pop",
            ],
            transition_types=[
                "cross_dissolve",
                "slide",
                "wipe",
                "zoom_dissolve",
                "audio_crossfade",
            ],
            supports_dry_run=True,
            supports_atomic_apply=True,
        )


class ShotListDiff(_Contract):
    added: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    reordered: list[str] = Field(default_factory=list)
    source_changed: list[str] = Field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.added or self.removed or self.reordered or self.source_changed)


class AppliedOperation(_Contract):
    type: str
    target_item_ids: list[str] = Field(default_factory=list)
    target_shot_keys: list[str] = Field(default_factory=list)
    summary: str = ""


class Deviation(_Contract):
    op_id: str = ""
    target: str = ""
    requested: dict[str, Any] = Field(default_factory=dict)
    actual: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""


class DryRunResult(_Contract):
    artifact_id: str
    shot_list_changed: bool = False
    shot_list_diff: ShotListDiff = Field(default_factory=ShotListDiff)
    estimated_changes: list[dict[str, Any]] = Field(default_factory=list)
    total_duration_ms: int = 0
    conflicts: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ApplyRequest(_Contract):
    artifact_id: str
    base_editing_revision: int = Field(ge=0)
    dry_run: bool = False


class ApplyReport(_Contract):
    artifact_id: str
    status: ApplyStatus = "applied"
    base_revision: int = 0
    new_revision: int = 0
    interpreted_as: str = ""
    applied_operations: list[AppliedOperation] = Field(default_factory=list)
    shot_list_changed: bool = False
    shot_list_diff: ShotListDiff = Field(default_factory=ShotListDiff)
    deviations: list[Deviation] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    total_duration_ms: int = 0
    undo_version_id: str | None = None
    applied_at: str | None = None
    # Brief-mode proposal report (Phase 4/5). Optional so legacy reports are
    # unchanged and old artifacts stay parseable.
    candidate_id: str | None = None
    proposal_id: str | None = None
    acceptance: dict[str, Any] = Field(default_factory=dict)
    beat_coverage: dict[str, Any] = Field(default_factory=dict)
    duration_delta_ms: int | None = None
    duplicate_segments: list[dict[str, Any]] = Field(default_factory=list)