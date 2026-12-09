"""Compile a resolved director plan into one PlanApplyRequest.

The compiler is deterministic: it lays shots end to end, creates linked native
audio, maps subtitles/music, and writes the director shot map. It does not call
the editing service; the caller hands the request to ``apply_plan``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.agents.director.contracts import DirectorPlan
from app.agents.editor.audio_plan import (
    build_duck_envelope,
    duck_db_for_resolved,
)
from app.agents.editor.plan_resolver import ResolvedPlan, ResolvedShot
from app.core.exceptions import EditingValidationError
from app.editing.schema import (
    EffectParam,
    ItemTransform,
    TextVisualStyle,
    TransformKeyframe,
)
from app.schemas.editing import EffectSeed
from app.schemas.plan import (
    PlanApplyRequest,
    PlanClipSpec,
    PlanDirectorBinding,
    PlanDirectorShotBinding,
    PlanLinkedGroupSpec,
    PlanTextSpec,
    PlanTransitionSpec,
    PlanTrackSpec,
)

_POSITION_Y = {"bottom": 82.0, "center": 50.0, "top": 18.0}


@dataclass
class CompiledFirstCut:
    request: PlanApplyRequest
    warnings: list[str] = field(default_factory=list)
    speech_intervals: list[tuple[int, int]] = field(default_factory=list)


def compile_first_cut(
    document,
    plan: DirectorPlan,
    resolved: ResolvedPlan,
    *,
    expected_revision: int,
    mode: str = "replace",
    preserve_item_ids: list[str] | None = None,
    subtitle_source: str = "plan",
    duck_music: bool = True,
    idempotency_key: str | None = None,
    dry_run: bool = False,
) -> CompiledFirstCut:
    if resolved.issues:
        raise EditingValidationError(list(resolved.issues))
    if not resolved.shots:
        raise EditingValidationError(["导演方案没有可执行的镜头"])

    warnings = list(resolved.warnings)
    clips: list[PlanClipSpec] = []
    texts: list[PlanTextSpec] = []
    transitions: list[PlanTransitionSpec] = []
    linked_groups: list[PlanLinkedGroupSpec] = []
    shot_map: dict[str, PlanDirectorShotBinding] = {}
    speech_intervals: list[tuple[int, int]] = []

    previous_video_local: str | None = None
    cursor = 0

    for shot in resolved.shots:
        if shot.asset_id is None:
            raise EditingValidationError(
                [f"镜头 {shot.shot_key} 没有可用的项目素材"]
            )
        video_local = f"clip_{shot.shot_key}"
        clips.append(
            PlanClipSpec(
                local_id=video_local,
                track="v1",
                timeline_start_ms=cursor,
                asset_id=shot.asset_id,
                source_in_ms=shot.source_in_ms,
                source_out_ms=shot.source_out_ms,
                speed=shot.speed,
                transform=_framing_transform(shot),
                name=shot.shot_key,
            )
        )
        text_refs: list[str] = []
        if (
            subtitle_source == "plan"
            and not plan.text_plan.subtitles
            and shot.subtitle is not None
            and shot.subtitle.duration_ms > 0
        ):
            text_local = f"sub_{shot.shot_key}"
            texts.append(
                _text_spec(
                    document,
                    local_id=text_local,
                    track="s1",
                    timeline_start_ms=cursor + shot.subtitle.in_offset_ms,
                    duration_ms=shot.subtitle.duration_ms,
                    content=shot.subtitle.text,
                    role="subtitle",
                    style_id=shot.subtitle.style_id,
                    position=shot.subtitle.position,
                )
            )
            text_refs.append(text_local)
            speech_intervals.append(
                (cursor + shot.subtitle.in_offset_ms,
                 cursor + shot.subtitle.in_offset_ms + shot.subtitle.duration_ms)
            )

        if shot.audio.keep_native and shot.has_audio:
            audio_local = f"native_{shot.shot_key}"
            effects = []
            if shot.audio.native_gain_db:
                effects.append(
                    EffectSeed(
                        type="audio_gain",
                        params={
                            "gain_db": EffectParam(
                                mode="static", value=shot.audio.native_gain_db
                            )
                        },
                    )
                )
            clips.append(
                PlanClipSpec(
                    local_id=audio_local,
                    track="a1",
                    timeline_start_ms=cursor,
                    asset_id=shot.asset_id,
                    source_in_ms=shot.source_in_ms,
                    source_out_ms=shot.source_out_ms,
                    speed=shot.speed,
                    effects=effects,
                    name=f"native_{shot.shot_key}",
                )
            )
            linked_groups.append(PlanLinkedGroupSpec(local_ids=[video_local, audio_local]))

        if previous_video_local and shot.transition_type:
            transitions.append(
                PlanTransitionSpec(
                    from_ref=previous_video_local,
                    to_ref=video_local,
                    type=shot.transition_type,
                    duration_ms=shot.transition_ms,
                )
            )

        shot_map[shot.shot_key] = PlanDirectorShotBinding(
            act_id=shot.act_id,
            clip_refs=[video_local],
            text_refs=text_refs,
            item_refs=[],
            status="landed",
        )
        previous_video_local = video_local
        cursor += shot.screen_ms

    # Text plan subtitles take precedence over per-shot subtitle text; they
    # reference the director shot_id rather than the stable shot_key.
    if plan.text_plan.subtitles:
        by_plan_shot_id = {
            shot.plan_shot_id: shot for shot in resolved.shots
        }
        starts = _shot_starts(resolved)
        for index, cue in enumerate(plan.text_plan.subtitles):
            shot = by_plan_shot_id.get(cue.shot_id)
            if shot is None:
                warnings.append(
                    f"text_plan 字幕 {index} 引用了不存在的镜头 {cue.shot_id}，已跳过"
                )
                continue
            start = starts.get(shot.shot_key, 0) + max(0, cue.in_offset_ms)
            duration = (
                shot.screen_ms
                - max(0, cue.in_offset_ms)
                - max(0, cue.out_offset_ms)
            )
            if duration <= 0 or not cue.text.strip():
                warnings.append(f"text_plan 字幕 {index} 时长/内容为空，已跳过")
                continue
            style_id = _resolve_style_id(document, cue.style)
            local_id = f"cue_{index}"
            texts.append(
                _text_spec(
                    document,
                    local_id=local_id,
                    track="s1",
                    timeline_start_ms=start,
                    duration_ms=duration,
                    content=cue.text.strip(),
                    role="subtitle",
                    style_id=style_id,
                    position="bottom",
                )
            )
            speech_intervals.append((start, start + duration))
            binding = shot_map.get(shot.shot_key)
            if binding is not None:
                binding.text_refs = [*binding.text_refs, local_id]

    total_ms = sum(shot.screen_ms for shot in resolved.shots)

    # Chapter cards / lower thirds / title are absolute-time text items.
    for index, card in enumerate(plan.text_plan.chapter_cards):
        if card.out_ms <= card.in_ms or not card.text.strip():
            warnings.append(f"章节卡 {index} 时间/内容为空，已跳过")
            continue
        texts.append(
            _text_spec(
                document,
                local_id=f"chapter_{index}",
                track="s3",
                timeline_start_ms=card.in_ms,
                duration_ms=card.out_ms - card.in_ms,
                content=card.text.strip(),
                role="caption",
                style_id=_default_style_id(document),
                position="center",
            )
        )
    for index, lower in enumerate(plan.text_plan.lower_thirds):
        if lower.out_ms <= lower.in_ms or not lower.text.strip():
            warnings.append(f"下三分之一 {index} 时间/内容为空，已跳过")
            continue
        texts.append(
            _text_spec(
                document,
                local_id=f"lower_{index}",
                track="s4",
                timeline_start_ms=lower.in_ms,
                duration_ms=lower.out_ms - lower.in_ms,
                content=lower.text.strip(),
                role="lower_third",
                style_id=_default_style_id(document),
                position="bottom",
            )
        )
    if plan.text_plan.title.strip() and total_ms > 0:
        texts.append(
            _text_spec(
                document,
                local_id="title_0",
                track="s2",
                timeline_start_ms=0,
                duration_ms=min(3000, total_ms),
                content=plan.text_plan.title.strip(),
                role="title",
                style_id=_default_style_id(document),
                position="center",
            )
        )

    # Music cues.
    music_clips: list[PlanClipSpec] = []
    if plan.audio_plan.mode in {"music_over", "music_only", "ducked_mix"}:
        for cue in resolved.music_cues:
            if not cue.available or cue.asset_id is None:
                warnings.extend(cue.warnings)
                continue
            if cue.out_ms <= cue.in_ms:
                continue
            asset = next(
                (a for a in document.assets.items if a.id == cue.asset_id), None
            )
            if asset is None:
                warnings.append(f"音乐 cue {cue.cue_id} 的素材不存在，已跳过")
                continue
            source_in = 0
            source_out = cue.out_ms - cue.in_ms
            duration = _asset_duration_ms(asset)
            if duration is not None and source_out > duration:
                source_out = duration
                warnings.append(
                    f"音乐 cue {cue.cue_id} 超出素材时长，已裁剪"
                )
            if source_out <= source_in:
                continue
            effects = []
            if cue.gain_db:
                effects.append(
                    EffectSeed(
                        type="audio_gain",
                        params={
                            "gain_db": EffectParam(
                                mode="static", value=cue.gain_db
                            )
                        },
                    )
                )
            envelope = None
            if duck_music and plan.audio_plan.mode == "ducked_mix":
                envelope, duck_warnings = build_duck_envelope(
                    cue.in_ms,
                    source_out - source_in,
                    speech_intervals,
                    duck_db_for_resolved(resolved),
                )
                warnings.extend(duck_warnings)
            music_clips.append(
                PlanClipSpec(
                    local_id=f"music_{cue.cue_id}",
                    track="a2",
                    timeline_start_ms=cue.in_ms,
                    asset_id=cue.asset_id,
                    source_in_ms=source_in,
                    source_out_ms=source_out,
                    effects=effects,
                    fade_in_ms=cue.fade_in_ms,
                    fade_out_ms=cue.fade_out_ms,
                    audio_envelope=envelope,
                    name=f"music_{cue.cue_id}",
                )
            )
        clips.extend(music_clips)

    # music_only / muted original / keep_dialogue=false disable native audio.
    if (
        plan.audio_plan.mode == "music_only"
        or plan.audio_plan.native_policy.mute_original
        or not plan.audio_plan.native_policy.keep_dialogue
    ):
        clips = [
            clip for clip in clips
            if not clip.local_id.startswith("native_")
        ]
        linked_groups = []

    used_track_keys = {clip.track for clip in clips} | {
        text.track for text in texts
    }
    track_specs = _track_specs(document, used_track_keys)
    request = PlanApplyRequest(
        mode=mode,
        preserve_item_ids=list(preserve_item_ids or []),
        tracks=track_specs,
        clips=clips,
        texts=texts,
        transitions=transitions,
        linked_groups=linked_groups,
        director_binding=PlanDirectorBinding(
            session_id=plan.session_id,
            plan_job_id=plan.job_id,
            plan_revision=plan.plan_revision,
            first_cut_at=None,
            shot_map=shot_map,
            applied_detail_instruction_ids=[],
        ),
        expected_revision=expected_revision,
        idempotency_key=idempotency_key,
        dry_run=dry_run,
    )
    return CompiledFirstCut(
        request=request,
        warnings=warnings,
        speech_intervals=speech_intervals,
    )


def _track_specs(document, used_keys: set[str]) -> list[PlanTrackSpec]:
    sequence = document.sequences[0]
    candidates = [
        ("v1", "video", 0),
        ("a1", "audio", 0),
        ("a2", "audio", 1),
        ("s1", "subtitle", 0),
        ("s2", "subtitle", 1),
        ("s3", "subtitle", 2),
        ("s4", "subtitle", 3),
    ]
    specs = [
        _track_spec(sequence, key, track_type, index)
        for key, track_type, index in candidates
        if key in used_keys
    ]
    return [spec for spec in specs if spec is not None]


def _track_spec(sequence, key: str, track_type: str, index: int):
    track = next(
        (
            candidate
            for candidate in sequence.tracks
            if candidate.type == track_type and candidate.index == index
        ),
        None,
    )
    return PlanTrackSpec(
        key=key,
        type=track_type,
        index=index,
        track_id=track.id if track is not None else None,
    )


def _framing_transform(shot: ResolvedShot) -> ItemTransform | None:
    if shot.framing.mode == "original":
        return None
    scale = max(1.0, min(10.0, shot.framing.scale))
    if shot.framing.mode == "crop_center":
        return ItemTransform(scale=scale)
    return ItemTransform(
        keyframes={
            "scale": [
                TransformKeyframe(at_ms=0, value=1.0, easing="linear"),
                TransformKeyframe(
                    at_ms=max(1, shot.screen_ms), value=scale, easing="linear"
                ),
            ]
        }
    )


def _text_spec(
    document,
    *,
    local_id: str,
    track: str,
    timeline_start_ms: int,
    duration_ms: int,
    content: str,
    role: str,
    style_id: str | None,
    position: str,
) -> PlanTextSpec:
    resolved_style_id = style_id or _default_style_id(document)
    if resolved_style_id is None:
        raise EditingValidationError(["工程没有默认文本样式"])
    style = None
    if position in _POSITION_Y and position != "bottom":
        base = next(
            (entry for entry in document.text_styles if entry.id == resolved_style_id),
            None,
        )
        if base is not None:
            data = {
                name: getattr(base, name)
                for name in TextVisualStyle.model_fields
            }
            style = TextVisualStyle.model_validate(data)
            style.position.y_pct = _POSITION_Y[position]
    return PlanTextSpec(
        local_id=local_id,
        track=track,
        timeline_start_ms=timeline_start_ms,
        duration_ms=duration_ms,
        content=content,
        role=role,
        style_id=resolved_style_id,
        style=style,
    )


def _default_style_id(document) -> str | None:
    return document.settings.default_text_style_id


def _resolve_style_id(document, name: str) -> str | None:
    if name:
        for style in document.text_styles:
            if style.id == name or style.name == name:
                return style.id
    return _default_style_id(document)


def _shot_starts(resolved: ResolvedPlan) -> dict[str, int]:
    starts: dict[str, int] = {}
    cursor = 0
    for shot in resolved.shots:
        starts[shot.shot_key] = cursor
        cursor += shot.screen_ms
    return starts


def _asset_duration_ms(asset) -> int | None:
    if asset.analysis.duration_ms is not None:
        return asset.analysis.duration_ms
    if asset.source.probe is not None:
        return asset.source.probe.duration_ms
    return None