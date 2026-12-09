"""The semantic plan an LLM is allowed to produce.

The model may only name targets and semantic parameters (a style name, a
transition type, a gain in dB). Millisecond positions, keyframes, transform
numbers, source in/out points and envelope points are computed by the
compiler, never by the model.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from app.editing.schema import TextRole

PlanOutcome = Literal[
    "interpreted",
    "needs_clarification",
    "unsupported",
    "conflict",
]


class EditPlanOutcome(str, Enum):
    INTERPRETED = "interpreted"
    NEEDS_CLARIFICATION = "needs_clarification"
    UNSUPPORTED = "unsupported"
    CONFLICT = "conflict"


class _Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TargetSelector(_Plan):
    """Where an operation applies.

    Exactly the field matching ``type`` is required. ``match`` is interpreted
    by the compiler after kind filtering (text items for subtitles, audio
    items for gain/ducking, clips for color).
    """

    type: Literal["item", "shot", "time_range", "act", "global"]
    item_id: str | None = None
    shot_key: str | None = None
    time_range_ms: list[int] | None = None
    act_id: str | None = None
    match: Literal["first", "all"] = "first"

    @model_validator(mode="after")
    def check_selector(self) -> "TargetSelector":
        if self.type == "item" and not self.item_id:
            raise ValueError("item 目标需要 item_id")
        if self.type == "shot" and not self.shot_key:
            raise ValueError("shot 目标需要 shot_key")
        if self.type == "act" and not self.act_id:
            raise ValueError("act 目标需要 act_id")
        if self.type == "time_range":
            if not self.time_range_ms or len(self.time_range_ms) != 2:
                raise ValueError("time_range 目标需要 [start_ms, end_ms]")
            start, end = self.time_range_ms
            if start < 0 or end <= start:
                raise ValueError("time_range 必须是 start>=0 且 end>start")
        return self


class AcceptanceCheckPlan(_Plan):
    check: str
    target_ms: int | None = None
    tolerance_ms: int | None = None
    note: str = ""


class _SemanticOperation(_Plan):
    target: TargetSelector
    reason: str = Field(
        default="", description="为什么做这件事，一句话"
    )


class SetSubtitleText(_SemanticOperation):
    op: Literal["set_subtitle_text"] = "set_subtitle_text"
    content: str = Field(min_length=1, max_length=5000)
    match: Literal["first", "all"] | None = Field(
        default=None,
        description="覆盖 target.match；不填则沿用 target.match",
    )


class SetSubtitleStyle(_SemanticOperation):
    op: Literal["set_subtitle_style"] = "set_subtitle_style"
    style_id: str | None = None
    style_name: str | None = None

    @model_validator(mode="after")
    def one_style(self) -> "SetSubtitleStyle":
        if not self.style_id and not self.style_name:
            raise ValueError("需要 style_id 或 style_name")
        return self


# Semantic card positions map to the project style's ``position.y_pct``.
TextPosition = Literal["bottom", "center", "top"]


class AddTextOverlay(_SemanticOperation):
    op: Literal["add_text_overlay"] = "add_text_overlay"
    content: str = Field(min_length=1, max_length=5000)
    role: TextRole = "caption"
    position: TextPosition = "bottom"
    duration_ms: int = Field(default=3000, gt=0, le=60_000)
    style_name: str | None = None


class RemoveTextItems(_SemanticOperation):
    """Remove non-bound text items such as chapter cards / titles.

    Bound subtitles are shot content and cannot be deleted by a detail edit;
    those require a storyboard revision.
    """

    op: Literal["remove_text_items"] = "remove_text_items"
    role: TextRole | None = None
    content_contains: str | None = Field(default=None, max_length=500)
    match: Literal["first", "all"] = "all"


class SetColorGrade(_SemanticOperation):
    op: Literal["set_color_grade"] = "set_color_grade"
    effect_type: str = Field(min_length=1, max_length=64)
    strength: float = Field(default=1.0, ge=0.0, le=1.0)


class ReplaceTransition(_SemanticOperation):
    op: Literal["replace_transition"] = "replace_transition"
    transition_type: str = Field(min_length=1, max_length=64)
    duration_hint: Literal["short", "medium", "long"] = "medium"


class SetAudioGain(_SemanticOperation):
    op: Literal["set_audio_gain"] = "set_audio_gain"
    gain_db: float = Field(ge=-60.0, le=12.0)


class DuckMusic(_SemanticOperation):
    op: Literal["duck_music"] = "duck_music"
    amount_db: float = Field(default=-8.0, ge=-60.0, le=0.0)
    attack_ms: int = Field(default=200, ge=0, le=5000)
    release_ms: int = Field(default=400, ge=0, le=5000)


SemanticOperation = Annotated[
    Union[
        SetSubtitleText,
        SetSubtitleStyle,
        AddTextOverlay,
        RemoveTextItems,
        SetColorGrade,
        ReplaceTransition,
        SetAudioGain,
        DuckMusic,
    ],
    Field(discriminator="op"),
]


class EditPlan(_Plan):
    schema_version: Literal["1.0"] = "1.0"
    instruction_id: str = Field(min_length=1, max_length=64)
    outcome: EditPlanOutcome = EditPlanOutcome.INTERPRETED
    summary: str = ""
    interpretation: str = ""
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    needs_confirmation: bool = False
    clarification_question: str | None = None
    missing_capabilities: list[str] = Field(default_factory=list)
    operations: list[SemanticOperation] = Field(
        default_factory=list, max_length=200
    )
    acceptance: list[AcceptanceCheckPlan] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_outcome(self) -> "EditPlan":
        if self.outcome == EditPlanOutcome.INTERPRETED and not self.operations:
            raise ValueError("outcome=interpreted 时必须给出 operations")
        if (
            self.outcome == EditPlanOutcome.NEEDS_CLARIFICATION
            and not self.clarification_question
        ):
            raise ValueError("needs_clarification 时必须给出 clarification_question")
        return self


_PLAN_ADAPTER = TypeAdapter(EditPlan)


def parse_edit_plan(payload: dict[str, Any]) -> EditPlan:
    return _PLAN_ADAPTER.validate_python(payload)


__all__ = [
    "AcceptanceCheckPlan",
    "AddTextOverlay",
    "DuckMusic",
    "EditPlan",
    "EditPlanOutcome",
    "PlanOutcome",
    "RemoveTextItems",
    "ReplaceTransition",
    "SemanticOperation",
    "SetAudioGain",
    "SetColorGrade",
    "SetSubtitleStyle",
    "SetSubtitleText",
    "TargetSelector",
    "parse_edit_plan",
]