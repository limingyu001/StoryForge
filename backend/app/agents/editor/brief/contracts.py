"""Contracts for the brief-first (agentic editor) path.

Two sides of the same hand-off:

* :class:`StorylineBrief` — what the director owns: acts, beats, mood, pacing,
  style, must-keep/must-avoid and optional locked/preferred media. It must not
  contain shot order or exact source in/out points.
* :class:`EditProposal` — what the editing agent owns: concrete clip selection,
  in/out points, order, framing, effects, transitions, audio and text.

The contracts are deliberately independent of the legacy ``DirectorPlan`` /
``EditPlan`` models. Nothing here writes to a project; witness that by the fact
that ``base_editing_revision`` / ``base_sequence_revision`` are plain integers.

Design reference: ``docs/editing-agent-agentic-redesign.md`` §4.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Union

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    model_validator,
)

from app.agents.director.contracts import EvidenceRefs
from app.editing.schema import TextRole


class _Contract(BaseModel):
    """Reject typos instead of silently dropping unknown fields."""

    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Director side: StorylineBrief
# ---------------------------------------------------------------------------


class Beat(_Contract):
    """Smallest narrative unit. One beat may become one or many clips."""

    beat_id: str = Field(min_length=1, max_length=64)
    purpose: str = ""
    description: str = ""
    target_duration_ms: int | None = Field(default=None, gt=0)
    mood: str = ""
    must_keep: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)
    locked_media_ids: list[str] = Field(default_factory=list)
    preferred_media_ids: list[str] = Field(default_factory=list)
    notes: str = ""


class ActBrief(_Contract):
    act_id: str = Field(min_length=1, max_length=64)
    purpose: str = ""
    target_duration_ms: int = Field(gt=0)
    beats: list[Beat] = Field(default_factory=list)
    evidence_refs: EvidenceRefs = Field(default_factory=EvidenceRefs)


class StyleSpec(_Contract):
    pace: Literal["slow", "medium", "fast"] = "medium"
    color: str = ""
    music_mood: str = ""
    text_style: str = ""
    references: list[str] = Field(default_factory=list)


class ApplyPolicy(_Contract):
    """Same semantics as the legacy artifact policy.

    ``best_effort`` is intentionally not accepted; partial application is a
    silent-correctness trap. v1 only supports ``atomic``.
    """

    mode: Literal["atomic", "best_effort"] = "atomic"
    on_conflict: Literal["abort_and_report", "ask"] = "abort_and_report"
    dry_run: bool = False
    confirm_required: bool = True


class StorylineBrief(_Contract):
    # ``kind`` makes the brief part of the same artifact union as storyboard
    # revisions and detail instructions.
    kind: Literal["storyline_brief"] = "storyline_brief"
    schema_version: Literal["1.0"] = "1.0"
    brief_id: str = Field(min_length=1, max_length=64)
    session_id: str = Field(min_length=1, max_length=64)
    project_id: str = Field(min_length=1, max_length=64)
    base_editing_revision: int = Field(default=0, ge=0)
    base_plan_revision: int = Field(default=0, ge=0)
    # The director plan revision this brief describes. The conversation
    # service allocates it when it persists a new plan.
    plan_revision: int | None = Field(default=None, ge=1)
    # ``build`` starts from an empty timeline and must cover every beat;
    # ``revise`` edits an existing timeline and only checks the beats the
    # proposal actually touches.
    scope: Literal["build", "revise"] = "build"
    acts: list[ActBrief] = Field(default_factory=list)
    style: StyleSpec = Field(default_factory=StyleSpec)
    total_duration_ms: int | None = Field(default=None, gt=0)
    must_keep: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)
    # The user's request in their own words. The editor agent sees this and
    # can act on presentation-only requests without the director translating
    # them into a shot list.
    notes: str = ""
    apply: ApplyPolicy = Field(default_factory=ApplyPolicy)
    human_summary: str = ""

    @model_validator(mode="after")
    def unique_ids(self) -> "StorylineBrief":
        act_ids = [act.act_id for act in self.acts]
        if len(set(act_ids)) != len(act_ids):
            raise ValueError("act_id 不能重复")
        beat_ids: list[str] = []
        for act in self.acts:
            beat_ids.extend(beat.beat_id for beat in act.beats)
        duplicates = sorted(
            {beat_id for beat_id in beat_ids if beat_ids.count(beat_id) > 1}
        )
        if duplicates:
            raise ValueError(f"beat_id 不能重复：{', '.join(duplicates)}")
        return self

    @property
    def beat_count(self) -> int:
        return sum(len(act.beats) for act in self.acts)


# ---------------------------------------------------------------------------
# Material detail returned by the read/retrieval tools
# ---------------------------------------------------------------------------


class MaterialSegment(_Contract):
    """One retrievable piece of source material.

    ``segment_id`` is an opaque handle the editing agent passes back to
    ``read_material_segment`` and ``add_clip``. It encodes the analysis run and
    the chunk key; the compiler resolves it to a ``media_id`` + source range.
    """

    segment_id: str = Field(min_length=1, max_length=300)
    run_id: str = Field(min_length=1, max_length=64)
    media_id: str = Field(min_length=1, max_length=64)
    asset_id: str | None = Field(default=None, max_length=64)
    kind: str = Field(min_length=1, max_length=40)
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, ge=0)
    description: str = ""
    transcript: str | None = None
    tags: list[str] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)
    key_moments: list[dict[str, Any]] = Field(default_factory=list)
    score: float | None = None
    has_audio: bool | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def ordered_span(self) -> "MaterialSegment":
        if (
            self.start_ms is not None
            and self.end_ms is not None
            and self.end_ms < self.start_ms
        ):
            raise ValueError("end_ms 不能小于 start_ms")
        return self


# ---------------------------------------------------------------------------
# Editing-agent side: EditProposal
# ---------------------------------------------------------------------------


class ProposalTarget(_Contract):
    item_id: str | None = None
    beat_id: str | None = None
    shot_key: str | None = None
    time_range_ms: list[int] | None = None


class _ProposalOp(_Contract):
    target: ProposalTarget | None = None
    reason: str = ""
    evidence: list[str] = Field(default_factory=list)


class AddClip(_ProposalOp):
    op: Literal["add_clip"] = "add_clip"
    segment_id: str | None = Field(default=None, max_length=300)
    media_id: str | None = Field(default=None, max_length=64)
    source_in_ms: int | None = Field(default=None, ge=0)
    source_out_ms: int | None = Field(default=None, ge=0)
    target_beat_id: str | None = Field(default=None, max_length=64)
    target_track: Literal["v1", "v2", "a1", "a2"] = "v1"
    timeline_start_ms: int | None = Field(default=None, ge=0)
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    transition_in: str | None = Field(default=None, max_length=64)
    framing: dict[str, Any] | None = None

    @model_validator(mode="after")
    def has_source(self) -> "AddClip":
        if not self.segment_id and not self.media_id:
            raise ValueError("add_clip 需要 segment_id 或 media_id")
        if (
            self.source_in_ms is not None
            and self.source_out_ms is not None
            and self.source_out_ms <= self.source_in_ms
        ):
            raise ValueError("source_out_ms 必须大于 source_in_ms")
        return self


class ReplaceClipSource(_ProposalOp):
    op: Literal["replace_clip_source"] = "replace_clip_source"
    item_id: str = Field(min_length=1, max_length=64)
    segment_id: str | None = Field(default=None, max_length=300)
    media_id: str | None = Field(default=None, max_length=64)
    source_in_ms: int | None = Field(default=None, ge=0)
    source_out_ms: int | None = Field(default=None, ge=0)
    keep_effects: bool = True
    keep_transitions: bool = True

    @model_validator(mode="after")
    def has_source(self) -> "ReplaceClipSource":
        if not self.segment_id and not self.media_id:
            raise ValueError("replace_clip_source 需要 segment_id 或 media_id")
        if (
            self.source_in_ms is not None
            and self.source_out_ms is not None
            and self.source_out_ms <= self.source_in_ms
        ):
            raise ValueError("source_out_ms 必须大于 source_in_ms")
        return self


class TrimClip(_ProposalOp):
    op: Literal["trim_clip"] = "trim_clip"
    item_id: str = Field(min_length=1, max_length=64)
    source_in_ms: int | None = Field(default=None, ge=0)
    source_out_ms: int | None = Field(default=None, ge=0)
    ripple: bool = True

    @model_validator(mode="after")
    def has_edge(self) -> "TrimClip":
        if self.source_in_ms is None and self.source_out_ms is None:
            raise ValueError("trim_clip 至少需要 source_in_ms 或 source_out_ms")
        if (
            self.source_in_ms is not None
            and self.source_out_ms is not None
            and self.source_out_ms <= self.source_in_ms
        ):
            raise ValueError("source_out_ms 必须大于 source_in_ms")
        return self


class SetSpeed(_ProposalOp):
    op: Literal["set_speed"] = "set_speed"
    item_id: str = Field(min_length=1, max_length=64)
    speed: float = Field(ge=0.25, le=4.0)
    ripple: bool = True


class SplitClip(_ProposalOp):
    op: Literal["split_clip"] = "split_clip"
    item_id: str = Field(min_length=1, max_length=64)
    at_ms: int = Field(ge=0)


class MoveClip(_ProposalOp):
    op: Literal["move_clip"] = "move_clip"
    item_id: str = Field(min_length=1, max_length=64)
    track_id: str | None = Field(default=None, max_length=64)
    timeline_start_ms: int = Field(ge=0)


class SetFraming(_ProposalOp):
    op: Literal["set_framing"] = "set_framing"
    item_id: str = Field(min_length=1, max_length=64)
    mode: Literal["original", "crop_center", "kenburns"] = "original"
    scale: float = Field(default=1.0, ge=0.1, le=10.0)
    anchor: Literal["center", "top", "bottom", "left", "right"] = "center"


class AddPip(_ProposalOp):
    op: Literal["add_pip"] = "add_pip"
    item_id: str = Field(min_length=1, max_length=64)
    source_segment_id: str | None = Field(default=None, max_length=300)
    layout: Literal[
        "top_left", "top_right", "bottom_left", "bottom_right"
    ] = "bottom_right"
    scale: Literal["small", "medium", "large"] = "small"


class AddEffect(_ProposalOp):
    op: Literal["add_effect"] = "add_effect"
    item_id: str = Field(min_length=1, max_length=64)
    effect_type: str = Field(min_length=1, max_length=64)
    strength: float | None = Field(default=None, ge=0.0, le=1.0)


class AddTransition(_ProposalOp):
    op: Literal["add_transition"] = "add_transition"
    from_item_id: str = Field(min_length=1, max_length=64)
    to_item_id: str = Field(min_length=1, max_length=64)
    transition_type: str = Field(min_length=1, max_length=64)
    duration_hint: Literal["short", "medium", "long"] = "medium"


class SetAudio(_ProposalOp):
    op: Literal["set_audio"] = "set_audio"
    item_id: str = Field(min_length=1, max_length=64)
    gain_db: float | None = Field(default=None, ge=-60.0, le=12.0)
    duck: dict[str, Any] | None = None

    @model_validator(mode="after")
    def has_audio_edit(self) -> "SetAudio":
        if self.gain_db is None and self.duck is None:
            raise ValueError("set_audio 需要 gain_db 或 duck")
        return self


class AddText(_ProposalOp):
    op: Literal["add_text"] = "add_text"
    content: str = Field(min_length=1, max_length=5000)
    target_beat_id: str | None = Field(default=None, max_length=64)
    role: TextRole = "caption"
    position: Literal["bottom", "center", "top"] = "bottom"
    duration_ms: int = Field(default=3000, gt=0, le=60_000)
    timeline_start_ms: int | None = Field(default=None, ge=0)


class RemoveTextItems(_ProposalOp):
    op: Literal["remove_text_items"] = "remove_text_items"
    role: TextRole | None = None
    content_contains: str | None = Field(default=None, max_length=500)
    match: Literal["first", "all"] = "all"


ProposalOperation = Annotated[
    Union[
        AddClip,
        ReplaceClipSource,
        TrimClip,
        SetSpeed,
        SplitClip,
        MoveClip,
        SetFraming,
        AddPip,
        AddEffect,
        AddTransition,
        SetAudio,
        AddText,
        RemoveTextItems,
    ],
    Field(discriminator="op"),
]


class AcceptanceCheckPlan(_Contract):
    check: str = Field(min_length=1, max_length=64)
    target_ms: int | None = Field(default=None, ge=0)
    tolerance_ms: int | None = Field(default=None, ge=0)
    note: str = ""


class EditProposal(_Contract):
    kind: Literal["edit_proposal"] = "edit_proposal"
    schema_version: Literal["1.0"] = "1.0"
    proposal_id: str = Field(min_length=1, max_length=64)
    brief_id: str = Field(min_length=1, max_length=64)
    # Server-filled snapshot of the brief this proposal came from. Keeping it
    # on the proposal makes confirmation independent of how the brief artifact
    # was persisted.
    brief_snapshot: StorylineBrief | None = None
    session_id: str = Field(min_length=1, max_length=64)
    project_id: str = Field(min_length=1, max_length=64)
    base_editing_revision: int = Field(default=0, ge=0)
    base_sequence_revision: int = Field(default=0, ge=0)
    summary: str = ""
    operations: list[ProposalOperation] = Field(default_factory=list, max_length=200)
    acceptance: list[AcceptanceCheckPlan] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    needs_confirmation: bool = True
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def has_operations(self) -> "EditProposal":
        if not self.operations:
            raise ValueError("proposal 至少需要一个 operation")
        return self

    @property
    def operation_count(self) -> int:
        return len(self.operations)


_BRIEF_ADAPTER = TypeAdapter(StorylineBrief)
_PROPOSAL_ADAPTER = TypeAdapter(EditProposal)
_SEGMENT_ADAPTER = TypeAdapter(MaterialSegment)


def parse_storyline_brief(payload: dict[str, Any]) -> StorylineBrief:
    return _BRIEF_ADAPTER.validate_python(payload)


def parse_edit_proposal(payload: dict[str, Any]) -> EditProposal:
    return _PROPOSAL_ADAPTER.validate_python(payload)


def parse_material_segment(payload: dict[str, Any]) -> MaterialSegment:
    return _SEGMENT_ADAPTER.validate_python(payload)


__all__ = [
    "AcceptanceCheckPlan",
    "ActBrief",
    "AddClip",
    "AddEffect",
    "AddPip",
    "AddText",
    "AddTransition",
    "ApplyPolicy",
    "Beat",
    "EditProposal",
    "MaterialSegment",
    "MoveClip",
    "ProposalOperation",
    "ProposalTarget",
    "RemoveTextItems",
    "ReplaceClipSource",
    "SetAudio",
    "SetFraming",
    "SetSpeed",
    "SplitClip",
    "StorylineBrief",
    "StyleSpec",
    "TrimClip",
    "parse_edit_proposal",
    "parse_material_segment",
    "parse_storyline_brief",
]