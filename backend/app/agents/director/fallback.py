"""Deterministic fallback rough cut (docs section 2.4).

Used when the model cannot produce a valid plan after the repair budget is
exhausted. It never returns "nothing" and never silently pretends to be a
normal plan: ``status=degraded`` plus an explicit reason are always set.

The generated plan is deliberately built to satisfy R01-R14 where possible
(hard cuts, no subtitles, native_only audio, montage structure, legal evidence
refs), so the degraded artifact is still consumable by the editing agent.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.agents.director.contracts import (
    PLAN_SCHEMA_VERSION,
    Act,
    AudioDecision,
    AudioPlan,
    Brief,
    DirectorInput,
    DirectorPlan,
    EvidenceRefs,
    Framing,
    Provenance,
    RenderSpec,
    SelfCheck,
    Shot,
    Source,
    Story,
    TextPlan,
)
from app.agents.director.index_view import IndexView, SceneMeta


@dataclass(frozen=True)
class _Clip:
    scene: SceneMeta
    in_ms: int
    out_ms: int
    global_start: int


def _scene_global_start(scene: SceneMeta, view: IndexView) -> int:
    """Map a scene's local time onto the finished-film timeline by media order."""

    offset = 0
    for media_id, meta in view.media.items():
        if media_id == scene.media_id:
            return offset + scene.start_ms
        offset += meta.duration_ms
    return scene.start_ms


def _build_clip_pool(
    inp: DirectorInput, view: IndexView
) -> list[_Clip]:
    """Split every scene into legal-length clips, ranked by narrative role."""

    constraints = inp.constraints
    pool: list[_Clip] = []
    for scene in view.ranked_scenes():
        duration = view.duration_of(scene.media_id)
        if duration is None or duration <= 0:
            continue
        start = max(0, min(scene.start_ms, duration - 1))
        hard_end = min(scene.end_ms or duration, duration)
        if hard_end <= start:
            hard_end = min(duration, start + constraints.min_shot_ms)
        cursor = start
        while cursor < hard_end:
            remaining = hard_end - cursor
            take = min(remaining, constraints.max_shot_ms)
            # Extend a too-short tail rather than emitting an illegal shot.
            if take < constraints.min_shot_ms:
                extended_end = min(duration, cursor + constraints.min_shot_ms)
                take = extended_end - cursor
            if take < constraints.min_shot_ms:
                break
            pool.append(
                _Clip(
                    scene=scene,
                    in_ms=cursor,
                    out_ms=cursor + take,
                    global_start=_scene_global_start(scene, view) + (cursor - start),
                )
            )
            cursor += take
    pool.sort(key=lambda clip: (clip.global_start, clip.in_ms))
    return pool


def build_fallback_plan(
    inp: DirectorInput,
    view: IndexView,
    *,
    story: Story | None = None,
    input_hash: str = "",
    reason: str = "模型方案在修复轮次内未通过校验",
) -> DirectorPlan:
    constraints = inp.constraints
    target = inp.intent.target_duration_ms
    acts = story.acts if story and story.acts else _default_acts(inp)

    pool = _build_clip_pool(inp, view)
    warnings: list[str] = ["由规则兜底生成，仅供预览"]
    if view.truncated:
        warnings.append("index 标注 truncated=true，证据可能不完整")
    if not pool:
        warnings.append("index 中没有可用的场景片段，无法生成兜底镜头")

    window_ms = max(1, target // len(acts))
    shots: list[Shot] = []
    used_media_by_act: dict[str, list[str]] = {act.act_id: [] for act in acts}
    used_scenes_by_act: dict[str, list[str]] = {act.act_id: [] for act in acts}

    for index, act in enumerate(acts):
        window_start = index * window_ms
        window_end = target if index == len(acts) - 1 else (index + 1) * window_ms
        remaining = window_end - window_start

        # Prefer clips whose timeline position falls in this act's window;
        # then keep filling from the rest in ranked order (2.4 step 4).
        in_window = [c for c in pool if window_start <= c.global_start < window_end]
        rest = [c for c in pool if c not in in_window]
        candidates = in_window + rest

        for clip in candidates:
            if remaining <= 0 or len(shots) >= constraints.max_shots:
                break
            available = clip.out_ms - clip.in_ms
            if available <= 0:
                continue
            if remaining < constraints.min_shot_ms:
                # A sub-minimum remainder would make an illegal shot. Fold it
                # into the previous shot of this act instead of duplicating a
                # clip (2.4 step 4 forbids padding by copying shots).
                if shots and shots[-1].act_id == act.act_id:
                    last = shots[-1]
                    media_duration = view.duration_of(last.source.media_id) or 0
                    cap = media_duration - last.source.out_ms
                    headroom = constraints.max_shot_ms - last.source_ms
                    extra = min(remaining, cap, headroom)
                    if extra > 0:
                        last.source.out_ms += int(extra)
                        remaining -= extra
                break
            take = min(available, remaining, constraints.max_shot_ms)
            if take < constraints.min_shot_ms:
                continue

            shot = Shot(
                shot_id=f"shot_{len(shots) + 1:04d}",
                act_id=act.act_id,
                source=Source(
                    media_id=clip.scene.media_id,
                    in_ms=clip.in_ms,
                    out_ms=clip.in_ms + int(take),
                ),
                role="build",
                purpose="规则兜底：按叙事角色与高光顺序拼接",
                evidence_refs=EvidenceRefs(scene_ids=[clip.scene.scene_id]),
                speed=1.0,
                transition_in="cut",
                transition_ms=0,
                framing=Framing(),
                subtitle=None,
                audio=AudioDecision(keep_native=True, music_cue_id=None),
                confidence=0.3,
                uncertain_reason="规则兜底生成，非模型决策",
            )
            shots.append(shot)
            remaining -= take
            if clip.scene.media_id not in used_media_by_act[act.act_id]:
                used_media_by_act[act.act_id].append(clip.scene.media_id)
            if clip.scene.scene_id not in used_scenes_by_act[act.act_id]:
                used_scenes_by_act[act.act_id].append(clip.scene.scene_id)

    actual_ms = sum(shot.source_ms for shot in shots)
    if actual_ms < target:
        if inp.policy.short_source_action == "clamp_to_source":
            warnings.append(
                f"素材可用片段仅 {actual_ms}ms，成片按 clamp_to_source 缩短"
            )
        else:
            warnings.append(
                f"素材可用片段仅 {actual_ms}ms，未达目标 {target}ms，禁止复制镜头凑时长"
            )

    story_out = Story(
        structure="montage",
        logline="由规则兜底生成的粗剪，按叙事角色与高光顺序拼接。",
        acts=[
            Act(
                act_id=act.act_id,
                purpose=act.purpose,
                target_ms=act.target_ms,
                media_ids=used_media_by_act.get(act.act_id, []) or act.media_ids,
                scene_ids=used_scenes_by_act.get(act.act_id, []) or act.scene_ids,
            )
            for act in acts
        ],
    )

    plan = DirectorPlan(
        schema_version=PLAN_SCHEMA_VERSION,
        job_id=inp.job_id,
        project_id=inp.project_id,
        status="degraded",
        degraded_reason=reason,
        brief=Brief(
            **inp.intent.model_dump(),
            assumptions=["由规则兜底生成，未使用模型归一化结果"],
        ),
        story=story_out,
        shots=shots,
        audio_plan=AudioPlan(mode="native_only", music_cues=[]),
        text_plan=TextPlan(),
        render_spec=RenderSpec(
            total_duration_ms=actual_ms,
            aspect_ratio=inp.intent.aspect_ratio,
        ),
        self_check=SelfCheck(warnings=warnings),
        provenance=Provenance(
            model="fallback",
            prompt_version="director-v1-fallback",
            input_hash=input_hash,
            index_hash=view.index_hash,
        ),
    )
    return plan


def _default_acts(inp: DirectorInput) -> list[Act]:
    count = max(1, inp.constraints.target_acts)
    per_act = max(1, inp.intent.target_duration_ms // count)
    return [
        Act(
            act_id=f"act_{i + 1}",
            purpose=f"兜底第 {i + 1} 段",
            target_ms=per_act,
        )
        for i in range(count)
    ]
