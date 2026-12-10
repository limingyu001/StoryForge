"""Turn the director's narrative plan into a StorylineBrief.

Phase 5 v1 is deliberately deterministic: the director still produces a shot
plan internally, but the editor only receives acts, beats, mood, durations,
style and constraints. Shots are grouped into contiguous role runs, so a beat
is a narrative unit rather than a one-to-one copy of the shot list. Media ids
appear only as soft ``preferred_media_ids``; source in/out points and shot
order are never copied.

The deterministic builder is the compatibility bridge. A model-authored brief
prompt/validator can replace it later without changing the artifact flow.
"""

from __future__ import annotations

import uuid
from typing import Any

from app.agents.director.contracts import DirectorPlan, Shot
from app.agents.editor.brief.contracts import (
    ActBrief,
    ApplyPolicy,
    Beat,
    StorylineBrief,
    StyleSpec,
)

_ROLE_LABELS = {
    "hook": "钩子",
    "build": "铺陈",
    "turn": "转折",
    "payoff": "释放",
    "outro": "收束",
}
_ROLE_MOODS = {
    "hook": "抓人",
    "build": "铺陈",
    "turn": "转折",
    "payoff": "释放",
    "outro": "收束",
}


def new_brief_id() -> str:
    return f"brf_{uuid.uuid4().hex[:12]}"


def build_brief_from_plan(
    plan: DirectorPlan,
    *,
    session_id: str,
    project_id: str,
    base_editing_revision: int,
    scope: str = "build",
    notes: str = "",
    brief_id: str | None = None,
    include_duration: bool = True,
    human_summary: str | None = None,
) -> StorylineBrief:
    acts: list[ActBrief] = []
    for act in plan.story.acts:
        shots = [shot for shot in plan.shots if shot.act_id == act.act_id]
        beats = _beats_for_act(act.act_id, shots)
        target = int(act.target_ms or sum(
            max(1, int(round(shot.screen_ms))) for shot in shots
        ))
        acts.append(
            ActBrief(
                act_id=act.act_id,
                purpose=act.purpose,
                target_duration_ms=max(1, target),
                beats=beats,
            )
        )

    total_duration: int | None = None
    if include_duration:
        total_duration = int(
            plan.render_spec.total_duration_ms
            or sum(act.target_duration_ms for act in acts)
        )
        if total_duration <= 0:
            total_duration = None

    beat_count = sum(len(act.beats) for act in acts)
    summary = human_summary or (
        f"{len(acts)} 幕 / {beat_count} 个节拍"
        + ("（按现有时间线修订）" if scope == "revise" else "")
    )
    return StorylineBrief(
        brief_id=brief_id or new_brief_id(),
        session_id=session_id,
        project_id=project_id,
        base_editing_revision=max(0, int(base_editing_revision or 0)),
        base_plan_revision=plan.plan_revision,
        plan_revision=plan.plan_revision,
        scope="revise" if scope == "revise" else "build",
        acts=acts,
        style=_style_from_plan(plan),
        total_duration_ms=total_duration,
        must_keep=list(plan.brief.must_keep),
        must_avoid=list(plan.brief.must_avoid),
        notes=notes.strip(),
        apply=ApplyPolicy(
            mode="atomic",
            on_conflict="abort_and_report",
            dry_run=False,
            confirm_required=True,
        ),
        human_summary=summary,
    )


def validate_brief(brief: StorylineBrief) -> list[str]:
    """Semantic checks that the strict contract cannot express."""

    issues: list[str] = []
    if not brief.acts:
        issues.append("brief 至少需要一幕")
    for act in brief.acts:
        if not act.beats:
            issues.append(f"幕 {act.act_id} 没有节拍")
        if act.target_duration_ms <= 0:
            issues.append(f"幕 {act.act_id} 的目标时长必须大于 0")
        for beat in act.beats:
            if (
                beat.target_duration_ms is not None
                and beat.target_duration_ms <= 0
            ):
                issues.append(f"节拍 {beat.beat_id} 的目标时长必须大于 0")
    return issues


def _beats_for_act(act_id: str, shots: list[Shot]) -> list[Beat]:
    beats: list[Beat] = []
    run: list[Shot] = []
    for shot in shots:
        if run and run[-1].role != shot.role:
            beats.append(_beat_from_run(act_id, len(beats) + 1, run))
            run = []
        run.append(shot)
    if run:
        beats.append(_beat_from_run(act_id, len(beats) + 1, run))
    return beats


def _beat_from_run(act_id: str, index: int, shots: list[Shot]) -> Beat:
    role = shots[0].role
    purposes: list[str] = []
    media_ids: list[str] = []
    for shot in shots:
        purpose = (shot.purpose or "").strip()
        if purpose and purpose not in purposes:
            purposes.append(purpose)
        media_id = shot.source.media_id
        if media_id and media_id not in media_ids:
            media_ids.append(media_id)
    target_ms = sum(max(1, int(round(shot.screen_ms))) for shot in shots)
    label = _ROLE_LABELS.get(role, role)
    description = "；".join(purposes[:5])
    if len(purposes) > 5:
        description += f"；等 {len(purposes)} 个意图"
    return Beat(
        beat_id=f"{act_id}_beat_{index}",
        purpose=f"{label}：{purposes[0]}" if purposes else label,
        description=description,
        target_duration_ms=max(1, target_ms),
        mood=_ROLE_MOODS.get(role, ""),
        preferred_media_ids=media_ids,
        notes="",
    )


def _style_from_plan(plan: DirectorPlan) -> StyleSpec:
    shots = plan.shots
    pace = "medium"
    if shots:
        average = sum(shot.screen_ms for shot in shots) / len(shots)
        if average < 1_800:
            pace = "fast"
        elif average > 5_000:
            pace = "slow"
    music_mood = ""
    for cue in plan.audio_plan.music_cues:
        if cue.mood:
            music_mood = cue.mood
            break
    return StyleSpec(
        pace=pace,
        color="",
        music_mood=music_mood,
        text_style="",
        references=list(plan.brief.style_hint),
    )


__all__ = [
    "build_brief_from_plan",
    "new_brief_id",
    "validate_brief",
]