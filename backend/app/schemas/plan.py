"""Build-plan DTOs used by the plan applier.

A plan is a fully resolved, local-id based description of one timeline build.
The applier creates server IDs, validates the whole candidate document and
writes once. Director-plan compilation is a separate layer; this module stays
close to the editing primitives.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.editing.schema import (
    AudioEnvelopePoint,
    BlendMode,
    ItemTransform,
    SpeedCurve,
    TextRole,
    TextVisualStyle,
    TransitionAlignment,
)
from app.schemas.editing import EffectSeed

PlanTrackType = Literal["video", "audio", "subtitle", "overlay"]
PlanMode = Literal["replace", "append", "merge"]
BindingStatus = Literal["landed", "missing", "partial", "unbound"]


class PlanTrackSpec(BaseModel):
    key: str = Field(min_length=1, max_length=64)
    type: PlanTrackType
    name: str | None = Field(default=None, min_length=1, max_length=80)
    index: int | None = Field(default=None, ge=0)
    # When set, reuse this existing track instead of creating a new one.
    track_id: str | None = Field(default=None, max_length=40)


class PlanClipSpec(BaseModel):
    local_id: str = Field(min_length=1, max_length=64)
    track: str = Field(min_length=1, max_length=64)
    timeline_start_ms: int = Field(ge=0)
    asset_id: str = Field(min_length=1, max_length=40)
    source_in_ms: int = Field(default=0, ge=0)
    source_out_ms: int = Field(gt=0)
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    speed_curve: SpeedCurve | None = None
    blend_mode: BlendMode = "normal"
    enabled: bool = True
    transform: ItemTransform | None = None
    effects: list[EffectSeed] = Field(default_factory=list)
    name: str | None = Field(default=None, max_length=255)
    shot_id: str | None = Field(default=None, max_length=40)
    beat_id: str | None = Field(default=None, max_length=40)
    rationale: str | None = Field(default=None, max_length=500)
    fade_in_ms: int = Field(default=0, ge=0)
    fade_out_ms: int = Field(default=0, ge=0)
    audio_envelope: list[AudioEnvelopePoint] | None = None


class PlanTextSpec(BaseModel):
    local_id: str = Field(min_length=1, max_length=64)
    track: str = Field(min_length=1, max_length=64)
    timeline_start_ms: int = Field(ge=0)
    duration_ms: int = Field(gt=0)
    content: str = Field(min_length=1)
    role: TextRole = "subtitle"
    style_id: str | None = Field(default=None, max_length=40)
    style: TextVisualStyle | None = None
    transform: ItemTransform | None = None
    effects: list[EffectSeed] = Field(default_factory=list)
    name: str | None = Field(default=None, max_length=255)
    beat_id: str | None = Field(default=None, max_length=40)
    rationale: str | None = Field(default=None, max_length=500)
    enabled: bool = True


class PlanOverlaySpec(BaseModel):
    local_id: str = Field(min_length=1, max_length=64)
    track: str = Field(min_length=1, max_length=64)
    timeline_start_ms: int = Field(ge=0)
    duration_ms: int = Field(gt=0)
    asset_id: str | None = Field(default=None, max_length=40)
    art_text: dict[str, Any] | None = None
    fit: Literal["contain", "cover", "original"] = "contain"
    blend_mode: BlendMode = "normal"
    transform: ItemTransform | None = None
    effects: list[EffectSeed] = Field(default_factory=list)
    name: str | None = Field(default=None, max_length=255)
    beat_id: str | None = Field(default=None, max_length=40)
    rationale: str | None = Field(default=None, max_length=500)
    enabled: bool = True

    @model_validator(mode="after")
    def check_source(self) -> "PlanOverlaySpec":
        if (self.asset_id is None) == (self.art_text is None):
            raise ValueError("overlay 必须且只能提供 asset_id 或 art_text")
        return self


class PlanTransitionSpec(BaseModel):
    from_ref: str = Field(min_length=1, max_length=64)
    to_ref: str = Field(min_length=1, max_length=64)
    type: str = Field(min_length=1, max_length=64)
    duration_ms: int = Field(gt=0)
    alignment: TransitionAlignment = "center"
    params: dict[str, Any] = Field(default_factory=dict)


class PlanLinkedGroupSpec(BaseModel):
    local_ids: list[str] = Field(min_length=2, max_length=2)


class PlanDirectorShotBinding(BaseModel):
    act_id: str | None = Field(default=None, max_length=64)
    storyboard_id: str | None = Field(default=None, max_length=40)
    storyboard_shot_id: str | None = Field(default=None, max_length=40)
    # Refs may be local ids from this plan or already-existing item ids.
    clip_refs: list[str] = Field(default_factory=list)
    text_refs: list[str] = Field(default_factory=list)
    item_refs: list[str] = Field(default_factory=list)
    status: BindingStatus = "landed"


class PlanDirectorBeatBinding(BaseModel):
    storyboard_id: str | None = Field(default=None, max_length=40)
    storyboard_beat_id: str | None = Field(default=None, max_length=40)
    clip_refs: list[str] = Field(default_factory=list)
    text_refs: list[str] = Field(default_factory=list)
    item_refs: list[str] = Field(default_factory=list)
    status: BindingStatus = "landed"


class PlanDirectorBinding(BaseModel):
    session_id: str | None = Field(default=None, max_length=64)
    plan_job_id: str | None = Field(default=None, max_length=64)
    plan_revision: int | None = Field(default=None, ge=1)
    first_cut_at: str | None = None
    shot_map: dict[str, PlanDirectorShotBinding] = Field(default_factory=dict)
    beat_map: dict[str, PlanDirectorBeatBinding] = Field(default_factory=dict)
    applied_detail_instruction_ids: list[str] = Field(default_factory=list)
    # Set when the timeline was built from a shotsList contract. The payload
    # itself lives in ``director_artifacts``; this is only a pointer.
    last_shot_list_id: str | None = Field(default=None, max_length=40)


class PlanApplyRequest(BaseModel):
    sequence_id: str | None = Field(default=None, max_length=40)
    mode: PlanMode = "replace"
    # Items kept even in replace mode (typically user-created orphans).
    preserve_item_ids: list[str] = Field(default_factory=list)
    tracks: list[PlanTrackSpec] = Field(default_factory=list)
    clips: list[PlanClipSpec] = Field(default_factory=list)
    texts: list[PlanTextSpec] = Field(default_factory=list)
    overlays: list[PlanOverlaySpec] = Field(default_factory=list)
    transitions: list[PlanTransitionSpec] = Field(default_factory=list)
    linked_groups: list[PlanLinkedGroupSpec] = Field(default_factory=list)
    director_binding: PlanDirectorBinding | None = None
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)
    dry_run: bool = False

    @model_validator(mode="after")
    def check_unique_ids(self) -> "PlanApplyRequest":
        track_keys = [track.key for track in self.tracks]
        if len(set(track_keys)) != len(track_keys):
            raise ValueError("tracks.key 不能重复")
        local_ids = [
            item.local_id
            for item in [*self.clips, *self.texts, *self.overlays]
        ]
        if len(set(local_ids)) != len(local_ids):
            raise ValueError("片段 local_id 不能重复")
        return self