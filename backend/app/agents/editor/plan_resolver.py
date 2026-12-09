"""Resolve a director plan against the current editing document.

This module is read-only. It answers the questions the first-cut compiler needs:

* which project asset backs each ``media_id``;
* whether the source range is valid;
* how the director transition/framing/subtitle/audio semantics map onto the
  workbench;
* which shots or music cues cannot be executed.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.agents.director.contracts import DirectorPlan
from app.editing.schema import EditingAsset, EditingDocument
from app.editing.transition_catalog import get_spec as get_transition_spec


class ResolvedFraming(BaseModel):
    mode: Literal["original", "crop_center", "kenburns"] = "original"
    scale: float = 1.0


class ResolvedSubtitle(BaseModel):
    text: str
    style_id: str | None = None
    style_name: str = ""
    position: str = "bottom"
    in_offset_ms: int = 0
    out_offset_ms: int = 0
    duration_ms: int = 0
    warnings: list[str] = Field(default_factory=list)


class ResolvedAudio(BaseModel):
    keep_native: bool = True
    native_gain_db: float = 0.0
    music_cue_id: str | None = None
    duck_db: float = -8.0
    has_audio: bool = True


class ResolvedShot(BaseModel):
    shot_key: str
    plan_shot_id: str
    act_id: str
    media_id: str
    asset_id: str | None = None
    asset_available: bool = False
    has_audio: bool = True
    source_in_ms: int = 0
    source_out_ms: int = 0
    speed: float = 1.0
    screen_ms: int = 0
    transition_type: str | None = None
    transition_ms: int = 0
    framing: ResolvedFraming = Field(default_factory=ResolvedFraming)
    subtitle: ResolvedSubtitle | None = None
    audio: ResolvedAudio = Field(default_factory=ResolvedAudio)
    warnings: list[str] = Field(default_factory=list)


class ResolvedMusicCue(BaseModel):
    cue_id: str
    asset_id: str | None = None
    in_ms: int = 0
    out_ms: int = 0
    gain_db: float = 0.0
    fade_in_ms: int = 0
    fade_out_ms: int = 0
    available: bool = False
    warnings: list[str] = Field(default_factory=list)


class ResolvedPlan(BaseModel):
    plan_job_id: str
    plan_revision: int = 1
    session_id: str = ""
    status: Literal["ok", "degraded", "blocked"] = "ok"
    total_shots: int = 0
    estimated_duration_ms: int = 0
    shots: list[ResolvedShot] = Field(default_factory=list)
    music_cues: list[ResolvedMusicCue] = Field(default_factory=list)
    missing_asset_ids: list[str] = Field(default_factory=list)
    missing_style_names: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


_TRANSITION_MAP: dict[str, tuple[str | None, str | None]] = {
    "cut": (None, None),
    "dissolve": ("cross_dissolve", None),
    "fade": (
        "cross_dissolve",
        "fade 转场用 cross_dissolve 近似；需要黑场淡入淡出时再用透明度关键帧细化",
    ),
    "whip": (
        "slide",
        "whip 转场用 slide 近似；v1 不做甩镜特效",
    ),
}

_POSITION_Y = {"bottom": 82.0, "center": 50.0, "top": 18.0}


def resolve_director_plan(
    document: EditingDocument,
    plan: DirectorPlan,
    *,
    default_subtitle_style: str | None = None,
    storage=None,
) -> ResolvedPlan:
    assets_by_media = {
        asset.source.media_id: asset
        for asset in document.assets.items
        if asset.source.media_id
    }
    assets_by_id = {asset.id: asset for asset in document.assets.items}
    styles = {style.id: style for style in document.text_styles}
    styles_by_name = {style.name: style for style in document.text_styles}
    default_style_id = document.settings.default_text_style_id

    resolved = ResolvedPlan(
        plan_job_id=plan.job_id,
        plan_revision=plan.plan_revision,
        session_id=plan.session_id,
        total_shots=len(plan.shots),
    )
    if not plan.shots:
        resolved.issues.append("导演方案没有镜头")

    cursor = 0
    for index, shot in enumerate(plan.shots):
        item = ResolvedShot(
            shot_key=shot.shot_key,
            plan_shot_id=shot.shot_id,
            act_id=shot.act_id,
            media_id=shot.source.media_id,
            source_in_ms=shot.source.in_ms,
            source_out_ms=shot.source.out_ms,
            speed=shot.speed,
            framing=ResolvedFraming(
                mode=shot.framing.mode,
                scale=shot.framing.scale,
            ),
            audio=ResolvedAudio(
                keep_native=shot.audio.keep_native,
                native_gain_db=shot.audio.native_gain_db,
                music_cue_id=shot.audio.music_cue_id,
                duck_db=shot.audio.duck_db,
            ),
        )

        asset = assets_by_media.get(shot.source.media_id)
        if asset is None:
            resolved.issues.append(
                f"镜头 {shot.shot_key} 引用的素材不存在：{shot.source.media_id}"
            )
            resolved.missing_asset_ids.append(shot.source.media_id)
        else:
            item.asset_id = asset.id
            item.asset_available = _asset_available(document, asset, storage)
            item.has_audio = _asset_has_audio(asset)
            if not item.asset_available:
                resolved.issues.append(
                    f"镜头 {shot.shot_key} 的素材离线：{asset.name}"
                )
            duration = _asset_duration_ms(asset)
            if duration is not None and shot.source.out_ms > duration:
                resolved.issues.append(
                    f"镜头 {shot.shot_key} 的出点 {shot.source.out_ms}ms "
                    f"超出素材时长 {duration}ms"
                )
            if shot.source.out_ms <= shot.source.in_ms:
                resolved.issues.append(
                    f"镜头 {shot.shot_key} 的出点必须大于入点"
                )

        item.screen_ms = int(
            (shot.source.out_ms - shot.source.in_ms) / max(0.01, shot.speed)
            + 0.5
        )
        if item.screen_ms <= 0:
            resolved.issues.append(f"镜头 {shot.shot_key} 的屏幕时长必须大于 0")
            item.screen_ms = 0
        item.audio.has_audio = item.has_audio
        if not item.has_audio:
            item.audio.keep_native = False
            item.warnings.append("素材没有音轨，未创建联动音频")

        # Transition: the first shot has no incoming cut.
        if index > 0 and shot.transition_in != "cut":
            transition_type, approximation = _TRANSITION_MAP.get(
                shot.transition_in, (None, None)
            )
            if transition_type is None:
                item.warnings.append(
                    f"不支持的转场 {shot.transition_in}，按硬切处理"
                )
            else:
                spec = get_transition_spec(transition_type)
                if spec is None:
                    item.warnings.append(
                        f"转场 {transition_type} 不在工作台清单里，按硬切处理"
                    )
                else:
                    duration = shot.transition_ms or spec["default_duration_ms"]
                    duration = max(
                        spec["min_duration_ms"],
                        min(spec["max_duration_ms"], duration),
                    )
                    item.transition_type = transition_type
                    item.transition_ms = int(duration)
                    if approximation:
                        item.warnings.append(approximation)

        # Framing.
        if item.framing.mode == "crop_center":
            if item.framing.scale <= 1.0:
                item.warnings.append(
                    "crop_center 的 scale <= 1，按 original 处理"
                )
                item.framing.scale = 1.0
            else:
                item.framing.scale = min(10.0, item.framing.scale)
        elif item.framing.mode == "kenburns":
            item.framing.scale = max(1.0, min(10.0, item.framing.scale))

        # Subtitle.
        if shot.subtitle is not None and shot.subtitle.text.strip():
            style_id, style_name, style_warnings = _resolve_style(
                shot.subtitle.style,
                styles=styles,
                styles_by_name=styles_by_name,
                default_style_id=default_style_id,
                preferred=default_subtitle_style,
            )
            item.subtitle = ResolvedSubtitle(
                text=shot.subtitle.text.strip(),
                style_id=style_id,
                style_name=style_name,
                position=shot.subtitle.position,
                in_offset_ms=max(0, shot.subtitle.in_offset_ms),
                out_offset_ms=max(0, shot.subtitle.out_offset_ms),
                warnings=style_warnings,
            )
            item.subtitle.duration_ms = (
                item.screen_ms
                - item.subtitle.in_offset_ms
                - item.subtitle.out_offset_ms
            )
            if item.subtitle.duration_ms <= 0:
                item.warnings.append(
                    f"镜头 {shot.shot_key} 的字幕偏移超过镜头时长，已跳过"
                )
                item.subtitle = None
            if item.subtitle is not None and any(
                "找不到样式" in warning for warning in style_warnings
            ):
                resolved.missing_style_names.append(
                    shot.subtitle.style or "(unnamed)"
                )

        item.warnings.extend(item.subtitle.warnings if item.subtitle else [])
        resolved.shots.append(item)
        cursor += item.screen_ms

    resolved.estimated_duration_ms = cursor

    # Music cues.
    for cue in plan.audio_plan.music_cues:
        resolved_cue = ResolvedMusicCue(
            cue_id=cue.cue_id,
            asset_id=cue.asset_id,
            in_ms=cue.in_ms,
            out_ms=cue.out_ms,
            gain_db=cue.gain_db,
            fade_in_ms=cue.fade_in_ms,
            fade_out_ms=cue.fade_out_ms,
        )
        if cue.out_ms <= cue.in_ms:
            resolved_cue.warnings.append(
                f"音乐 cue {cue.cue_id} 的出点必须大于入点"
            )
        if cue.asset_id is None:
            resolved_cue.warnings.append(
                f"音乐 cue {cue.cue_id} 没有 asset_id，已跳过"
            )
        elif cue.asset_id in assets_by_id:
            resolved_cue.available = _asset_available(
                document, assets_by_id[cue.asset_id], storage
            )
            if not resolved_cue.available:
                resolved_cue.warnings.append(
                    f"音乐 cue {cue.cue_id} 的素材离线或不存在"
                )
        else:
            resolved_cue.warnings.append(
                f"音乐 cue {cue.cue_id} 的素材不在项目里；"
                "素材库音频需要先导入"
            )
        resolved.music_cues.append(resolved_cue)

    resolved.missing_style_names = sorted(set(resolved.missing_style_names))
    for shot in resolved.shots:
        resolved.warnings.extend(shot.warnings)
    for cue in resolved.music_cues:
        resolved.warnings.extend(cue.warnings)

    if resolved.issues:
        resolved.status = "blocked"
    elif resolved.warnings:
        resolved.status = "degraded"
    return resolved


def _resolve_style(
    name: str,
    *,
    styles: dict[str, Any],
    styles_by_name: dict[str, Any],
    default_style_id: str | None,
    preferred: str | None,
) -> tuple[str | None, str, list[str]]:
    if name:
        if name in styles:
            return name, name, []
        if name in styles_by_name:
            style = styles_by_name[name]
            return style.id, style.name, []
    if preferred:
        if preferred in styles:
            return preferred, preferred, []
        if preferred in styles_by_name:
            style = styles_by_name[preferred]
            return style.id, style.name, []
    if default_style_id and default_style_id in styles:
        style = styles[default_style_id]
        warnings = [f"找不到样式 {name or preferred}，使用默认样式"]
        return style.id, style.name, warnings
    return None, "默认样式", [f"找不到样式 {name or preferred}，且工程没有默认样式"]


def _asset_duration_ms(asset: EditingAsset) -> int | None:
    if asset.analysis.duration_ms is not None:
        return asset.analysis.duration_ms
    if asset.source.probe is not None:
        return asset.source.probe.duration_ms
    return None


def _asset_has_audio(asset: EditingAsset) -> bool:
    probe = asset.source.probe
    if probe is None or probe.has_audio is None:
        return True
    return bool(probe.has_audio)


def _asset_available(
    document: EditingDocument, asset: EditingAsset, storage=None
) -> bool:
    if not asset.source.relative_path:
        return False
    if storage is None:
        return True
    try:
        path = storage.resolve_project_relative_path(
            document.project_id, asset.source.relative_path
        )
    except Exception:
        return False
    return path.is_file()