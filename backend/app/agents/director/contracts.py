"""IN/OUT contracts for the director agent.

Implements sections 3 (DirectorInput) and 4 (DirectorPlan) of
``docs/director-agent.md``. These models are the only place where the wire
format is defined: the validator, fallback generator and orchestrator all
consume these types, so a schema change only needs to be made once.

All timestamps are integer milliseconds, left-closed/right-open, matching the
material-understanding index. ``shots[].source.in_ms/out_ms`` are local to a
source media; ``music_cues[]`` / ``lower_thirds[]`` / ``render_spec`` use the
finished-film global timeline.
"""

from __future__ import annotations

import hashlib
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

INPUT_SCHEMA_VERSION = "1.0"
PLAN_SCHEMA_VERSION = "1.0"

_ROLES = ("hook", "build", "turn", "payoff", "outro")
_TRANSITIONS = ("cut", "fade", "dissolve", "whip")
_STRUCTURES = ("chaptered", "chronological", "three_act", "hook_first", "montage")
_AUDIO_MODES = ("native_only", "music_over", "music_only", "ducked_mix")


class _Strict(BaseModel):
    """Reject unexpected keys so typos surface as E010 rather than silent drops."""

    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# IN
# ---------------------------------------------------------------------------


class Intent(_Strict):
    raw_text: str = ""
    target_duration_ms: int = 600_000
    must_keep: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)
    platform: Literal["bilibili", "youtube", "generic", "douyin"] = "generic"
    aspect_ratio: Literal["16:9", "9:16", "1:1"] = "16:9"
    language: str = "zh"
    style_hint: list[str] = Field(default_factory=list)
    music: Literal["auto", "none", "library"] = "auto"

    @field_validator("target_duration_ms")
    @classmethod
    def positive_duration(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("target_duration_ms 必须为正整数")
        return value

    @field_validator("style_hint", "must_keep", "must_avoid", mode="after")
    @classmethod
    def dedupe(cls, value: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for item in value:
            text = item.strip()
            if text and text not in seen:
                seen.add(text)
                result.append(text)
        return result


class Constraints(_Strict):
    """Engineering limits supplied by the backend; never shown to end users."""

    min_shot_ms: int = 2_000
    max_shot_ms: int = 30_000
    max_shots: int = 150
    target_acts: int = 5
    max_shots_per_act: int = 40
    max_subtitle_chars: int = 24
    allow_speed_change: bool = True
    allow_reframe: bool = True
    max_cost_usd: float = 1.20
    max_repair_attempts: int = 2

    @model_validator(mode="after")
    def coherent(self) -> Constraints:
        if self.min_shot_ms <= 0 or self.min_shot_ms > self.max_shot_ms:
            raise ValueError("min_shot_ms 必须为正且不大于 max_shot_ms")
        if not 1 <= self.target_acts <= 12:
            raise ValueError("target_acts 必须落在 [1, 12]")
        if self.max_cost_usd <= 0:
            raise ValueError("max_cost_usd 必须为正")
        return self


class Policy(_Strict):
    hitl: bool = False
    dry_run: bool = False
    narrative_preset: Literal[
        "auto", "three_act", "chronological", "chaptered", "hook_first"
    ] = "chronological"
    short_source_action: Literal["fail_fast", "clamp_to_source"] = "fail_fast"
    review_timeout_action: str = "auto_approve"


class DirectorInput(_Strict):
    """The only thing handed to the director: one index + intent + limits."""

    schema_version: Literal["1.0"] = INPUT_SCHEMA_VERSION
    job_id: str = Field(min_length=1, max_length=64)
    project_id: str = Field(min_length=1, max_length=64)
    index: dict[str, Any]
    intent: Intent = Field(default_factory=Intent)
    constraints: Constraints = Field(default_factory=Constraints)
    policy: Policy = Field(default_factory=Policy)

    @field_validator("index")
    @classmethod
    def index_not_empty(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not value:
            raise ValueError("index 不能为空")
        return value


# ---------------------------------------------------------------------------
# OUT
# ---------------------------------------------------------------------------


class Brief(Intent):
    """Normalised intent plus an audit trail of every default we filled in."""

    assumptions: list[str] = Field(default_factory=list)


class Act(_Strict):
    act_id: str = Field(min_length=1)
    purpose: str = ""
    target_ms: int = Field(gt=0)
    media_ids: list[str] = Field(default_factory=list)
    scene_ids: list[str] = Field(default_factory=list)


class Story(_Strict):
    structure: Literal["chaptered", "chronological", "three_act", "hook_first", "montage"] = (
        "chaptered"
    )
    logline: str = ""
    acts: list[Act] = Field(default_factory=list)


class Source(_Strict):
    media_id: str = Field(min_length=1)
    in_ms: int = Field(ge=0)
    out_ms: int = Field(ge=0)

    @model_validator(mode="after")
    def ordered(self) -> Source:
        if self.in_ms >= self.out_ms:
            raise ValueError("in_ms 必须小于 out_ms")
        return self


class EvidenceRefs(_Strict):
    scene_ids: list[str] = Field(default_factory=list)
    moment_ids: list[str] = Field(default_factory=list)
    utterance_ids: list[str] = Field(default_factory=list)

    def empty(self) -> bool:
        return not (self.scene_ids or self.moment_ids or self.utterance_ids)

    def all_ids(self) -> list[str]:
        return [*self.scene_ids, *self.moment_ids, *self.utterance_ids]


class Framing(_Strict):
    mode: Literal["original", "crop_center", "kenburns"] = "original"
    scale: float = 1.0


class Subtitle(_Strict):
    text: str = ""
    style: str = "caption_bottom"
    position: str = "bottom"
    in_offset_ms: int = 0
    out_offset_ms: int = 0


class AudioDecision(_Strict):
    keep_native: bool = True
    native_gain_db: float = 0.0
    music_cue_id: str | None = None
    duck_db: float = -8.0


class Shot(_Strict):
    shot_id: str
    # Stable identity across plan revisions. ``shot_id`` is display order and
    # may be renumbered when acts are regenerated; ``shot_key`` must not.
    shot_key: str = ""
    act_id: str
    source: Source
    role: Literal["hook", "build", "turn", "payoff", "outro"] = "build"
    purpose: str = ""
    evidence_refs: EvidenceRefs
    speed: float = 1.0
    transition_in: Literal["cut", "fade", "dissolve", "whip"] = "cut"
    transition_ms: int = 0
    framing: Framing = Field(default_factory=Framing)
    subtitle: Subtitle | None = None
    audio: AudioDecision = Field(default_factory=AudioDecision)
    confidence: float = 1.0
    uncertain_reason: str | None = None

    @field_validator("speed")
    @classmethod
    def speed_range(cls, value: float) -> float:
        if not 0.5 <= value <= 2.0:
            raise ValueError("speed 必须落在 [0.5, 2.0]")
        return value

    @field_validator("confidence")
    @classmethod
    def confidence_range(cls, value: float) -> float:
        if not 0.0 <= value <= 1.0:
            raise ValueError("confidence 必须落在 [0, 1]")
        return value

    @property
    def source_ms(self) -> int:
        """Duration of the source slice, before speed is applied."""

        return self.source.out_ms - self.source.in_ms

    @property
    def screen_ms(self) -> float:
        """Duration this shot occupies on the finished-film timeline."""

        return self.source_ms / self.speed


class MusicCue(_Strict):
    cue_id: str
    asset_id: str | None = None
    act_id: str | None = None
    in_ms: int = Field(ge=0)
    out_ms: int = Field(ge=0)
    gain_db: float = 0.0
    fade_in_ms: int = 0
    fade_out_ms: int = 0
    mood: str = ""


class NativePolicy(_Strict):
    keep_dialogue: bool = True
    mute_original: bool = False
    normalize_lufs: float = -16.0


class SilenceRange(_Strict):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    reason: str = ""


class AudioPlan(_Strict):
    mode: Literal["native_only", "music_over", "music_only", "ducked_mix"] = "music_over"
    music_cues: list[MusicCue] = Field(default_factory=list)
    native_policy: NativePolicy = Field(default_factory=NativePolicy)
    silence_ranges: list[SilenceRange] = Field(default_factory=list)


class ChapterCard(_Strict):
    act_id: str
    text: str = ""
    in_ms: int = Field(ge=0)
    out_ms: int = Field(ge=0)


class SubtitleCue(_Strict):
    text: str = ""
    shot_id: str
    in_offset_ms: int = 0
    out_offset_ms: int = 0
    style: str = "caption_bottom"


class LowerThird(_Strict):
    text: str = ""
    in_ms: int = Field(ge=0)
    out_ms: int = Field(ge=0)


class TextPlan(_Strict):
    title: str = ""
    chapter_cards: list[ChapterCard] = Field(default_factory=list)
    subtitles: list[SubtitleCue] = Field(default_factory=list)
    lower_thirds: list[LowerThird] = Field(default_factory=list)
    hashtags: list[str] = Field(default_factory=list)


class RenderSpec(_Strict):
    width: int = 1920
    height: int = 1080
    fps: int = 30
    video_codec: str = "h264"
    audio_codec: str = "aac"
    bitrate_kbps: int = 10_000
    total_duration_ms: int = 600_000
    aspect_ratio: str = "16:9"


class SelfCheck(_Strict):
    coverage: float = 0.0
    media_balance: dict[str, float] = Field(default_factory=dict)
    highlights_used: float = 0.0
    act_balance: dict[str, float] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    unused_top: list[str] = Field(default_factory=list)


class Provenance(_Strict):
    model: str = "stub"
    prompt_version: str = "director-v1"
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    elapsed_ms: int = 0
    attempts: int = 0
    repair_attempts: int = 0
    input_hash: str = ""
    index_hash: str = ""


def _stable_shot_key(shot: Shot) -> str:
    """Content-derived key used when a plan predates ``shot_key``.

    It is deterministic for the same source slice and role, so re-running a
    plan does not reshuffle identities. Revision code must preserve existing
    keys explicitly when it edits a shot in place.
    """

    material = "|".join(
        [
            shot.act_id,
            shot.source.media_id,
            str(shot.source.in_ms),
            str(shot.source.out_ms),
            shot.role,
        ]
    )
    return "shk_" + hashlib.sha1(material.encode("utf-8")).hexdigest()[:10]


class DirectorPlan(_Strict):
    schema_version: str = PLAN_SCHEMA_VERSION
    job_id: str
    project_id: str
    session_id: str = ""
    plan_revision: int = Field(default=1, ge=1)
    parent_plan_revision: int | None = Field(default=None, ge=1)
    revision_reason: str = ""
    status: Literal["ok", "degraded"] = "ok"
    degraded_reason: str | None = None
    brief: Brief
    story: Story
    shots: list[Shot] = Field(default_factory=list)
    audio_plan: AudioPlan = Field(default_factory=AudioPlan)
    text_plan: TextPlan = Field(default_factory=TextPlan)
    render_spec: RenderSpec = Field(default_factory=RenderSpec)
    self_check: SelfCheck = Field(default_factory=SelfCheck)
    provenance: Provenance = Field(default_factory=Provenance)

    @model_validator(mode="after")
    def degraded_must_explain(self) -> DirectorPlan:
        if self.status == "degraded" and not self.degraded_reason:
            raise ValueError("status=degraded 时必须给出 degraded_reason")
        return self

    @model_validator(mode="after")
    def ensure_shot_keys(self) -> DirectorPlan:
        """Backfill stable keys for old plans and de-duplicate collisions."""

        used: dict[str, int] = {}
        for shot in self.shots:
            key = shot.shot_key.strip() or _stable_shot_key(shot)
            count = used.get(key, 0) + 1
            used[key] = count
            if count > 1:
                key = f"{key}_{count}"
            shot.shot_key = key
        return self

    @property
    def computed_duration_ms(self) -> float:
        """Σ shot screen time minus Σ transition overlap (see R07 / 4.6)."""

        return sum(shot.screen_ms for shot in self.shots) - sum(
            shot.transition_ms for shot in self.shots
        )


# Exported for validators that need the canonical key sets.
INPUT_TOP_LEVEL_KEYS = frozenset(DirectorInput.model_fields)
PLAN_TOP_LEVEL_KEYS = frozenset(DirectorPlan.model_fields)
ROLES = frozenset(_ROLES)
TRANSITIONS = frozenset(_TRANSITIONS)
STRUCTURES = frozenset(_STRUCTURES)
AUDIO_MODES = frozenset(_AUDIO_MODES)
