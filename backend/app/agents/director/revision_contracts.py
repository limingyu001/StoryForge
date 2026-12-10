"""Contracts for director conversation revisions.

Two artifacts can come out of a conversation turn:

* ``StoryboardRevision`` — the user's request changes the shot list;
* ``DetailEditInstruction`` — the shot list stays the same and the editing
  agent receives an intent-level instruction.

Both carry base revisions, targets, constraints and acceptance checks so the
editing agent can execute and report without re-interpreting the user's words.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from app.agents.director.contracts import Shot, Story
from app.agents.editor.brief.contracts import EditProposal, StorylineBrief
from app.agents.editor.contracts import ApplyReport

ChangeScope = Literal["framework", "detail", "mixed", "unclear"]
ChangeCategory = Literal[
    "structure",
    "asset",
    "pacing",
    "subtitle",
    "text_overlay",
    "color",
    "audio",
    "transition",
    "framing",
    "style",
    "other",
]
Persistence = Literal["this_turn", "session", "project"]
ArtifactKind = Literal[
    "storyboard_revision",
    "detail_edit",
    "storyline_brief",
    "edit_proposal",
]
ArtifactStatus = Literal[
    "draft",
    "awaiting_confirm",
    "awaiting_apply",
    "applying",
    "applied",
    "partial",
    "failed",
    "cancelled",
    "needs_clarification",
]
TargetType = Literal[
    "act",
    "shot",
    "item",
    "time_range",
    "global",
    "text_overlay",
]


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SelectionContext(_Contract):
    """What the user has selected in the editing workbench."""

    item_ids: list[str] = Field(default_factory=list)
    storyboard_shot_ids: list[str] = Field(default_factory=list)
    time_range_ms: list[int] | None = None
    act_id: str | None = None
    description: str = ""


class EditTarget(_Contract):
    type: TargetType = "global"
    # ``scope`` lets a mixed request label which targets need the shot list
    # regenerated and which are presentation-only. ``None`` means unknown.
    scope: ChangeScope | None = None
    act_id: str | None = None
    shot_key: str | None = None
    item_id: str | None = None
    media_id: str | None = None
    time_range_ms: list[int] | None = None
    description: str = ""


class DesiredOutcome(_Contract):
    description: str = ""
    content: str | None = None
    examples: list[str] = Field(default_factory=list)
    must_keep: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)


class InstructionConstraints(_Contract):
    preserve_shot_list: bool = True
    preserve_shot_order: bool = True
    preserve_total_duration: bool = True
    protect_user_edits: bool = True
    allowed_changes: list[str] = Field(default_factory=list)
    forbidden_changes: list[str] = Field(default_factory=list)
    max_affected_shots: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def detail_must_preserve_shots(self) -> "InstructionConstraints":
        if self.preserve_shot_list:
            required = {
                "add_remove_shots",
                "reorder_shots",
                "replace_source",
            }
            missing = required - set(self.forbidden_changes)
            if missing:
                # Keep the contract canonical even when the model omitted a
                # forbidden entry. This is a normalisation, not a rejection.
                self.forbidden_changes = sorted(
                    set(self.forbidden_changes) | required
                )
        return self


class AcceptanceCheck(_Contract):
    check: str
    target_ms: int | None = None
    tolerance_ms: int | None = None
    note: str = ""


class RevisionIntent(_Contract):
    raw_text: str
    summary: str = ""
    category: ChangeCategory = "other"
    scope: ChangeScope = "unclear"
    targets: list[EditTarget] = Field(default_factory=list)
    desired_outcome: DesiredOutcome = Field(default_factory=DesiredOutcome)
    requested_operations: list[str] = Field(default_factory=list)
    persistence: Persistence = "this_turn"
    assumptions: list[str] = Field(default_factory=list)
    needs_clarification: bool = False
    clarification_question: str | None = None
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)


class PlanBase(_Contract):
    plan_job_id: str
    plan_revision: int = Field(ge=1)
    editing_revision: int = Field(default=0, ge=0)


class RevisionPreserve(_Contract):
    user_edits: bool = True
    unaffected_shots: bool = True
    total_duration_ms: int | None = None


class ApplyPolicy(_Contract):
    mode: Literal["atomic", "best_effort"] = "atomic"
    on_conflict: Literal["abort_and_report", "ask"] = "abort_and_report"
    dry_run: bool = False
    confirm_required: bool = False


class StoryboardRevision(_Contract):
    kind: Literal["storyboard_revision"] = "storyboard_revision"
    schema_version: str = "1.0"
    revision_id: str
    session_id: str
    project_id: str
    base: PlanBase
    # The plan revision this artifact will apply. The artifact store allocates
    # it with ``next_plan_revision()`` when the artifact is persisted; readers
    # must use this value instead of guessing ``base.plan_revision + 1``.
    # ``None`` marks a legacy artifact whose plan revision cannot be resolved;
    # such an artifact must not be applied.
    plan_revision: int | None = Field(default=None, ge=1)
    intent: RevisionIntent
    story: Story
    shots: list[Shot] = Field(default_factory=list)
    affected_shot_keys: list[str] = Field(default_factory=list)
    preserve: RevisionPreserve = Field(default_factory=RevisionPreserve)
    apply: ApplyPolicy = Field(default_factory=ApplyPolicy)
    human_summary: str = ""
    warnings: list[str] = Field(default_factory=list)


class DetailEditInstruction(_Contract):
    kind: Literal["detail_edit"] = "detail_edit"
    schema_version: str = "1.0"
    instruction_id: str
    session_id: str
    project_id: str
    base: PlanBase
    # In a mixed turn the detail half is composed against the framework's new
    # plan but before that framework artifact is applied. If the user confirms
    # the two cards separately, the detail must be rebased onto the revision
    # produced by this framework artifact — but only if nothing else changed
    # in between. Persisted by the conversation service after id allocation.
    follows_artifact_id: str | None = Field(
        default=None, max_length=64
    )
    intent: RevisionIntent
    targets: list[EditTarget] = Field(default_factory=list)
    desired_outcome: DesiredOutcome = Field(default_factory=DesiredOutcome)
    constraints: InstructionConstraints = Field(
        default_factory=InstructionConstraints
    )
    acceptance: list[AcceptanceCheck] = Field(default_factory=list)
    apply: ApplyPolicy = Field(default_factory=ApplyPolicy)
    human_summary: str = ""


DirectorArtifact = Annotated[
    Union[
        StoryboardRevision,
        DetailEditInstruction,
        StorylineBrief,
        EditProposal,
    ],
    Field(discriminator="kind"),
]

_ARTIFACT_ADAPTER = TypeAdapter(DirectorArtifact)


class ChangeDecision(_Contract):
    scope: ChangeScope = "unclear"
    rationale: str = ""
    affected_act_ids: list[str] = Field(default_factory=list)
    affected_shot_keys: list[str] = Field(default_factory=list)
    requires_clarification: bool = False
    question: str | None = None
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)


class ResolvedTarget(_Contract):
    target: EditTarget
    shot_keys: list[str] = Field(default_factory=list)
    item_ids: list[str] = Field(default_factory=list)
    act_ids: list[str] = Field(default_factory=list)
    description: str = ""


class RevisionTurnResult(_Contract):
    message: str = ""
    artifacts: list[DirectorArtifact] = Field(default_factory=list)
    needs_clarification: bool = False
    clarification_question: str | None = None
    status: ArtifactStatus = "draft"
    warnings: list[str] = Field(default_factory=list)


def parse_artifact(payload: dict[str, Any]) -> DirectorArtifact:
    return _ARTIFACT_ADAPTER.validate_python(payload)


def artifact_id(artifact: DirectorArtifact) -> str:
    if artifact.kind == "storyboard_revision":
        return artifact.revision_id
    if artifact.kind == "detail_edit":
        return artifact.instruction_id
    if artifact.kind == "storyline_brief":
        return artifact.brief_id
    return artifact.proposal_id


def artifact_summary(artifact: DirectorArtifact) -> str:
    if artifact.kind == "edit_proposal":
        return artifact.summary
    return artifact.human_summary


def artifact_payload(artifact: DirectorArtifact) -> dict[str, Any]:
    return artifact.model_dump(mode="json")


__all__ = [
    "AcceptanceCheck",
    "ApplyPolicy",
    "ApplyReport",
    "ArtifactKind",
    "ArtifactStatus",
    "ChangeCategory",
    "ChangeDecision",
    "ChangeScope",
    "DesiredOutcome",
    "DetailEditInstruction",
    "DirectorArtifact",
    "EditTarget",
    "InstructionConstraints",
    "Persistence",
    "PlanBase",
    "ResolvedTarget",
    "RevisionIntent",
    "RevisionPreserve",
    "RevisionTurnResult",
    "SelectionContext",
    "StoryboardRevision",
    "TargetType",
    "artifact_id",
    "artifact_payload",
    "artifact_summary",
    "parse_artifact",
]