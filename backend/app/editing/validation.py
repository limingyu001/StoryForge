from __future__ import annotations

import math
from pathlib import Path
from typing import Iterable

from app.core.exceptions import (
    EditingUnsupportedSchemaError,
    EditingValidationError,
    StorageError,
)
from app.editing.effect_catalog import (
    effect_specs,
    target_kind_for,
    validate_effect_instance,
)
from app.editing.transition_catalog import (
    get_spec,
    validate_transition_duration,
    validate_transition_params,
)
from app.editing.schema import (
    TRANSFORM_KEYFRAME_LIMITS,
    ClipItem,
    EditingAsset,
    EditingDocument,
    EditingSequence,
    EditingTrack,
    ItemTransform,
    OverlayItem,
    TextItem,
    item_timeline_duration_ms,
    item_timeline_end_ms,
)
from app.storage.local import LocalStorageService

DEFAULT_MAX_CPS = 9.0


def _asset_duration_ms(asset: EditingAsset) -> int | None:
    if asset.analysis.duration_ms is not None:
        return asset.analysis.duration_ms
    if asset.source.probe is not None and asset.source.probe.duration_ms is not None:
        return asset.source.probe.duration_ms
    return None


def _is_safe_relative_path(relative_path: str | None) -> bool:
    if not relative_path:
        return False
    if "\\" in relative_path:
        return False
    candidate = Path(relative_path)
    if candidate.is_absolute():
        return False
    return ".." not in candidate.parts


def _is_on_frame_grid(value_ms: int, fps: int) -> bool:
    if fps <= 0:
        return True
    frame = round(value_ms * fps / 1000)
    expected_ms = frame * 1000 / fps
    return abs(expected_ms - value_ms) <= 0.5


def _iter_items(sequence: EditingSequence) -> Iterable[tuple[EditingTrack, object]]:
    for track in sequence.tracks:
        for item in track.items:
            yield track, item


def _validate_transform(
    transform: ItemTransform,
    duration_ms: int,
    item_id: str,
) -> list[str]:
    errors: list[str] = []
    for prop, frames in transform.keyframes.items():
        if prop not in TRANSFORM_KEYFRAME_LIMITS:
            errors.append(f"未知的变换关键帧属性：{item_id}/{prop}")
            continue
        low, high = TRANSFORM_KEYFRAME_LIMITS[prop]
        if len(frames) > 200:
            errors.append(f"变换关键帧过多：{item_id}/{prop}")
        previous: int | None = None
        for frame in frames:
            if previous is not None and frame.at_ms <= previous:
                errors.append(f"变换关键帧必须严格递增：{item_id}/{prop}")
            if frame.at_ms > duration_ms:
                errors.append(f"变换关键帧超出片段时长：{item_id}/{prop}")
            if frame.value < low or frame.value > high:
                errors.append(f"变换关键帧值越界：{item_id}/{prop}")
            previous = frame.at_ms
    return errors


def _validate_audio_controls(
    item: ClipItem,
    *,
    track_type: str,
    duration_ms: int,
) -> list[str]:
    """Validate fade and envelope fields against the owning audio track."""
    errors: list[str] = []
    has_controls = (
        item.fade_in_ms != 0
        or item.fade_out_ms != 0
        or item.audio_envelope is not None
    )
    if has_controls and track_type != "audio":
        errors.append(
            f"片段 {item.id} 的 fade_in_ms / fade_out_ms / audio_envelope "
            f"只能用于音频轨"
        )
        return errors

    if item.fade_in_ms < 0:
        errors.append(f"片段 {item.id} 的 fade_in_ms 不能为负")
    if item.fade_out_ms < 0:
        errors.append(f"片段 {item.id} 的 fade_out_ms 不能为负")
    if item.fade_in_ms + item.fade_out_ms > duration_ms:
        errors.append(
            f"片段 {item.id} 的 fade_in_ms + fade_out_ms 超出片段时长"
        )

    points = item.audio_envelope
    if points is None:
        return errors
    if len(points) < 2 or len(points) > 64:
        errors.append(f"片段 {item.id} 的 audio_envelope 必须有 2–64 个点")
    previous: int | None = None
    for point in points:
        if point.at_ms > duration_ms:
            errors.append(
                f"片段 {item.id} 的 audio_envelope.at_ms 超出片段时长"
            )
        if point.gain_db < -60 or point.gain_db > 0:
            errors.append(
                f"片段 {item.id} 的 audio_envelope.gain_db 必须在 -60..0"
            )
        if previous is not None and point.at_ms <= previous:
            errors.append(
                f"片段 {item.id} 的 audio_envelope.at_ms 必须严格递增"
            )
        previous = point.at_ms
    return errors


def _transition_handles(
    from_item: ClipItem,
    to_item: ClipItem,
    from_asset_duration: int | None,
    to_asset_duration: int | None,
    duration_ms: int,
    alignment: str,
) -> list[str]:
    if from_asset_duration is None or to_asset_duration is None:
        return []
    from_right = from_asset_duration - from_item.source.out_ms
    to_left = to_item.source.in_ms
    issues: list[str] = []
    if alignment == "center":
        need = math.ceil(duration_ms / 2)
        if from_right < need:
            issues.append(f"转场需要 {need}ms 右侧余量，素材不足")
        if to_left < need:
            issues.append(f"转场需要 {need}ms 左侧余量，素材不足")
    elif alignment == "start":
        if from_right < duration_ms:
            issues.append(f"转场需要 {duration_ms}ms 右侧余量，素材不足")
    else:
        if to_left < duration_ms:
            issues.append(f"转场需要 {duration_ms}ms 左侧余量，素材不足")
    return issues


def _collect_errors(
    document: EditingDocument,
    *,
    expected_project_id: str | None,
) -> list[str]:
    errors: list[str] = []

    major = document.schema_version.split(".", 1)[0]
    if major != "1":
        raise EditingUnsupportedSchemaError(document.schema_version)

    if expected_project_id is not None and document.project_id != expected_project_id:
        errors.append("project_id 与请求或目录不一致")

    all_ids: set[str] = set()

    def register(entity_id: str, label: str) -> None:
        if entity_id in all_ids:
            errors.append(f"{label} ID 重复：{entity_id}")
        all_ids.add(entity_id)

    if not document.sequences:
        errors.append("文档至少需要一条序列")
    if document.meta.revision < 1:
        errors.append("meta.revision 必须大于等于 1")
    if document.assets.revision < 1:
        errors.append("assets.revision 必须大于等于 1")
    if document.collections:
        errors.append("P1 不支持 collections，必须为空数组")

    # --- Assets ---------------------------------------------------------
    asset_map: dict[str, EditingAsset] = {}
    for asset in document.assets.items:
        register(asset.id, "素材")
        if asset.type not in {"video", "audio", "image", "art_text"}:
            errors.append(f"不支持的素材类型：{asset.id}")
        if not asset.source.media_id:
            errors.append(f"素材缺少 media_id：{asset.id}")
        if not _is_safe_relative_path(asset.source.relative_path):
            errors.append(f"素材路径必须是项目内相对路径：{asset.id}")
        if asset.source.kind == "library":
            if asset.source.library is None:
                errors.append(f"素材库素材缺少来源信息：{asset.id}")
            elif not asset.source.library.asset_id:
                errors.append(f"素材库素材缺少 library asset_id：{asset.id}")
        asset_map[asset.id] = asset

    # --- Fonts ----------------------------------------------------------
    font_map = {}
    for font in document.fonts:
        register(font.id, "字体")
        font_map[font.id] = font
        if not _is_safe_relative_path(font.relative_path):
            errors.append(f"字体路径必须是项目内相对路径：{font.id}")

    # --- Text styles ----------------------------------------------------
    style_map = {}
    for style in document.text_styles:
        register(style.id, "文本样式")
        style_map[style.id] = style
        if style.font.asset_id is not None and style.font.asset_id not in font_map:
            errors.append(f"文本样式引用的字体不存在：{style.id}")
    if document.settings.default_text_style_id:
        if document.settings.default_text_style_id not in style_map:
            errors.append("settings.default_text_style_id 指向不存在的样式")

    # --- Storyboards ----------------------------------------------------
    storyboard_map = {}
    shot_map = {}
    beat_map = {}
    for storyboard in document.storyboards:
        register(storyboard.id, "故事板")
        storyboard_map[storyboard.id] = storyboard
        if storyboard.status == "approved" and (
            not storyboard.approved_by or not storyboard.approved_at
        ):
            errors.append(f"已批准故事板缺少批准信息：{storyboard.id}")

        if storyboard.mode == "beats":
            if not storyboard.beats:
                errors.append(f"beats 模式故事板缺少 beat：{storyboard.id}")
            if storyboard.shots:
                errors.append(f"beats 模式故事板不能包含 shots：{storyboard.id}")
            orders = [beat.order for beat in storyboard.beats]
            if sorted(orders) != list(range(1, len(orders) + 1)):
                errors.append(f"beat order 必须从 1 连续排列：{storyboard.id}")
            beat_ids = [beat.id for beat in storyboard.beats]
            if len(set(beat_ids)) != len(beat_ids):
                errors.append(f"beat id 重复：{storyboard.id}")
            total_min = 0
            total_max = 0
            for beat in storyboard.beats:
                register(beat.id, "beat")
                beat_map[beat.id] = beat
                if len(beat.duration_range_ms) != 2:
                    errors.append(f"beat 时长范围必须包含两个值：{beat.id}")
                else:
                    low, high = beat.duration_range_ms
                    if low <= 0 or high < low:
                        errors.append(f"beat 时长范围非法：{beat.id}")
                    else:
                        total_min += low
                        total_max += high
                for asset_id in [
                    *beat.preferred_asset_ids,
                    *beat.locked_asset_ids,
                ]:
                    if asset_id not in asset_map:
                        errors.append(f"beat 引用的素材不存在：{beat.id}")
            if (
                len(storyboard.duration_range_ms) == 2
                and storyboard.duration_range_ms[0] > 0
            ):
                low, high = storyboard.duration_range_ms
                if total_min > high or total_max < low:
                    errors.append(
                        f"各 beat 时长范围总和与故事板总范围不相交：{storyboard.id}"
                    )
        else:
            if storyboard.beats:
                errors.append(f"shots 模式故事板不能包含 beats：{storyboard.id}")
            shots = storyboard.shots
            orders = [shot.order for shot in shots]
            if sorted(orders) != list(range(1, len(orders) + 1)):
                errors.append(f"镜头 order 必须从 1 连续排列：{storyboard.id}")
            for shot in shots:
                register(shot.id, "镜头")
                shot_map[shot.id] = shot
                if shot.duration_range_ms and len(shot.duration_range_ms) == 2:
                    if shot.duration_range_ms[0] > shot.duration_range_ms[1]:
                        errors.append(f"镜头时长范围非法：{shot.id}")
                for candidate in shot.candidate_refs:
                    asset = asset_map.get(candidate.asset_id)
                    if asset is None:
                        errors.append(f"镜头候选素材不存在：{shot.id}")
                        continue
                    duration = _asset_duration_ms(asset)
                    if candidate.out_ms <= candidate.in_ms:
                        errors.append(f"镜头候选区间非法：{shot.id}")
                    if duration is not None and candidate.out_ms > duration:
                        errors.append(f"镜头候选区间超出素材时长：{shot.id}")

    # --- Transcripts ----------------------------------------------------
    transcript_map = {}
    for transcript in document.transcripts:
        register(transcript.id, "转录")
        transcript_map[transcript.id] = transcript
        if transcript.asset_id not in asset_map:
            errors.append(f"转录引用的素材不存在：{transcript.id}")
        previous_end: int | None = None
        previous_start: int | None = None
        for segment in transcript.segments:
            register(segment.id, "转录句段")
            if segment.end_ms <= segment.start_ms:
                errors.append(f"转录句段区间非法：{segment.id}")
            if previous_start is not None and segment.start_ms < previous_start:
                errors.append(f"转录句段必须按 start_ms 升序：{transcript.id}")
            if previous_end is not None and segment.start_ms < previous_end:
                errors.append(f"转录句段重叠：{transcript.id}")
            previous_start = segment.start_ms
            previous_end = segment.end_ms

    # --- Sequences ------------------------------------------------------
    for sequence in document.sequences:
        register(sequence.id, "序列")
        if sequence.revision < 1:
            errors.append(f"序列 revision 必须大于等于 1：{sequence.id}")
        if sequence.effects:
            errors.append(f"P1 不支持序列级效果：{sequence.id}")
        if sequence.storyboard_ref is not None:
            storyboard = storyboard_map.get(sequence.storyboard_ref.id)
            if storyboard is None:
                errors.append(f"序列绑定的故事板不存在：{sequence.id}")
            elif sequence.storyboard_ref.revision > storyboard.revision:
                errors.append(f"序列绑定的故事板 revision 不存在：{sequence.id}")

        track_ids: set[str] = set()
        index_by_type: dict[str, set[int]] = {
            "video": set(),
            "audio": set(),
            "subtitle": set(),
            "overlay": set(),
        }
        item_map: dict[str, tuple[EditingTrack, object]] = {}
        track_map: dict[str, EditingTrack] = {}
        effect_spec_map: dict[str, dict] | None = None

        for track in sequence.tracks:
            register(track.id, "轨道")
            track_map[track.id] = track
            if track.id in track_ids:
                errors.append(f"序列内轨道 ID 重复：{track.id}")
            track_ids.add(track.id)
            if track.type not in index_by_type:
                errors.append(f"轨道类型不合法：{track.type}")
            else:
                if track.index in index_by_type[track.type]:
                    errors.append(f"同类型轨道 index 重复：{track.type}/{track.index}")
                index_by_type[track.type].add(track.index)
            if track.effects:
                errors.append(f"P1 不支持轨道效果：{track.id}")

            previous_end: int | None = None
            previous_start: int | None = None
            previous_item_id: str | None = None
            for item in track.items:
                register(item.id, "片段")
                item_map[item.id] = (track, item)
                if item.timeline_start_ms < 0:
                    errors.append(f"片段时间线起点不能为负：{item.id}")
                if item.speed <= 0:
                    errors.append(f"片段速度必须大于 0：{item.id}")
                beat_id = getattr(item, "beat_id", None)
                if beat_id is not None and beat_id not in beat_map:
                    errors.append(f"片段引用的 beat 不存在：{item.id}")
                if previous_start is not None and item.timeline_start_ms < previous_start:
                    errors.append(f"同轨片段必须按 timeline_start_ms 升序：{track.id}")
                if previous_end is not None and item.timeline_start_ms < previous_end:
                    errors.append(
                        f"同轨片段重叠：{track.id} "
                        f"({previous_item_id} 与 {item.id})"
                    )
                previous_start = item.timeline_start_ms
                previous_end = item_timeline_end_ms(item)
                previous_item_id = item.id
                if isinstance(item, (ClipItem, TextItem, OverlayItem)):
                    errors.extend(
                        _validate_transform(
                            item.transform,
                            item_timeline_duration_ms(item),
                            item.id,
                        )
                    )

                target = target_kind_for(track.type, item.kind)
                for effect in item.effects:
                    register(effect.id, "效果")
                    if effect_spec_map is None:
                        effect_spec_map = effect_specs()
                    errors.extend(
                        validate_effect_instance(
                            effect, target=target, specs=effect_spec_map
                        )
                    )

                if item.kind == "clip":
                    if track.type in {"subtitle", "overlay"}:
                        errors.append(f"视频片段不能放在{track.type}轨：{item.id}")
                    if item.source.in_ms < 0:
                        errors.append(f"片段素材入点不能为负：{item.id}")
                    if item.source.out_ms <= item.source.in_ms:
                        errors.append(f"片段素材出点必须大于入点：{item.id}")
                    errors.extend(
                        _validate_audio_controls(
                            item,
                            track_type=track.type,
                            duration_ms=item_timeline_duration_ms(item),
                        )
                    )
                    asset = asset_map.get(item.source.asset_id)
                    if asset is None:
                        errors.append(f"片段引用的素材不存在：{item.id}")
                    else:
                        if track.type == "video" and asset.type == "audio":
                            errors.append(f"音频素材不能放在视频轨：{item.id}")
                    if item.shot_id is not None and item.shot_id not in shot_map:
                        errors.append(f"片段引用的镜头不存在：{item.id}")
                elif item.kind == "text":
                    if track.type != "subtitle":
                        errors.append(f"字幕片段只能放在字幕轨：{item.id}")
                    if item.linked_group_id is not None:
                        errors.append(f"字幕片段不能加入联动组：{item.id}")
                    if item.duration_ms <= 0:
                        errors.append(f"字幕片段时长必须大于 0：{item.id}")
                    if (
                        item.text.style_id is not None
                        and item.text.style_id not in style_map
                    ):
                        errors.append(f"字幕片段引用的样式不存在：{item.id}")
                elif item.kind == "overlay":
                    if track.type != "overlay":
                        errors.append(f"叠加片段只能放在叠加轨：{item.id}")
                    if item.duration_ms <= 0:
                        errors.append(f"叠加片段时长必须大于 0：{item.id}")
                    if item.art_text is not None:
                        template = asset_map.get(
                            item.art_text.template_asset_id
                        )
                        if template is None:
                            errors.append(
                                f"艺术字模板不存在：{item.id}"
                            )
                        elif template.type != "art_text":
                            errors.append(
                                f"艺术字模板类型不正确：{item.id}"
                            )
                    elif item.asset_id is not None:
                        asset = asset_map.get(item.asset_id)
                        if asset is None:
                            errors.append(
                                f"叠加素材不存在：{item.id}"
                            )
                        elif asset.type not in {"image", "video"}:
                            errors.append(
                                f"叠加素材类型不正确：{item.id}"
                            )
                    else:
                        errors.append(f"叠加片段缺少素材：{item.id}")

        # --- Linked groups ----------------------------------------------
        membership: dict[str, str] = {}
        for group in sequence.linked_groups:
            register(group.id, "联动组")
            if group.type != "av":
                errors.append(f"P1 只支持 av 联动组：{group.id}")
            if len(group.item_ids) != 2:
                errors.append(f"联动组必须恰好包含两个片段：{group.id}")
                continue
            members = []
            for item_id in group.item_ids:
                if item_id in membership:
                    errors.append(f"片段同时属于多个联动组：{item_id}")
                membership[item_id] = group.id
                located = item_map.get(item_id)
                if located is None:
                    errors.append(f"联动组引用的片段不存在：{item_id}")
                    continue
                members.append(located)
            if len(members) != 2:
                continue
            if not all(member[1].kind == "clip" for member in members):
                errors.append(f"联动组只能包含 clip 片段：{group.id}")
                continue
            video_members = [member for member in members if member[0].type == "video"]
            audio_members = [member for member in members if member[0].type == "audio"]
            if len(video_members) != 1 or len(audio_members) != 1:
                errors.append(f"联动组必须包含一个视频片段和一个音频片段：{group.id}")
                continue
            video_item = video_members[0][1]
            audio_item = audio_members[0][1]
            if video_item.source.asset_id != audio_item.source.asset_id:
                errors.append(f"联动组片段必须来自同一素材：{group.id}")
            if (
                video_item.source.in_ms != audio_item.source.in_ms
                or video_item.source.out_ms != audio_item.source.out_ms
            ):
                errors.append(f"联动组片段必须使用同一素材区间：{group.id}")
            if (
                video_item.linked_group_id != group.id
                or audio_item.linked_group_id != group.id
            ):
                errors.append(f"联动组与片段 linked_group_id 不一致：{group.id}")

        for item_id, (_, item) in item_map.items():
            if item.linked_group_id is not None and item_id not in membership:
                errors.append(f"片段引用的联动组不存在：{item_id}")

        # --- Transitions -------------------------------------------------
        transition_pairs: set[tuple[str, str]] = set()
        for transition in sequence.transitions:
            register(transition.id, "转场")
            track = track_map.get(transition.track_id)
            if track is None:
                errors.append(f"转场引用的轨道不存在：{transition.id}")
                continue
            from_located = item_map.get(transition.from_item_id)
            to_located = item_map.get(transition.to_item_id)
            if from_located is None or to_located is None:
                errors.append(f"转场引用的片段不存在：{transition.id}")
                continue
            from_track, from_item = from_located
            to_track, to_item = to_located
            if from_track.id != track.id or to_track.id != track.id:
                errors.append(f"转场两端必须在同一轨道：{transition.id}")
            if item_timeline_end_ms(from_item) != to_item.timeline_start_ms:
                gap_ms = to_item.timeline_start_ms - item_timeline_end_ms(from_item)
                relation = (
                    f"空隙 {gap_ms}ms"
                    if gap_ms > 0
                    else f"重叠 {abs(gap_ms)}ms"
                )
                errors.append(
                    f"转场两端必须首尾相接：{transition.id} 连接的 "
                    f"{from_item.id}（结束于 {item_timeline_end_ms(from_item)}ms）"
                    f"与 {to_item.id}（起始于 {to_item.timeline_start_ms}ms）"
                    f"之间有{relation}"
                )
            spec = get_spec(transition.type)
            if spec is None:
                errors.append(f"不支持的转场类型：{transition.type}")
            else:
                if track.type not in spec["track_types"]:
                    errors.append(
                        f"转场 {transition.type} 不能用在 {track.type} 轨：{transition.id}"
                    )
                if transition.alignment not in spec["alignments"]:
                    errors.append(f"转场对齐方式不合法：{transition.id}")
                errors.extend(
                    validate_transition_duration(
                        transition.type, transition.duration_ms
                    )
                )
                errors.extend(
                    validate_transition_params(
                        transition.type, transition.params
                    )
                )
            if from_item.kind != "clip" or to_item.kind != "clip":
                errors.append(f"转场两端必须是片段：{transition.id}")
            if (
                transition.duration_ms > item_timeline_duration_ms(from_item)
                or transition.duration_ms > item_timeline_duration_ms(to_item)
            ):
                errors.append(f"转场时长不能超过相邻片段时长：{transition.id}")
            pair = (transition.from_item_id, transition.to_item_id)
            if pair in transition_pairs:
                errors.append(f"同一对切点只能有一个转场：{transition.id}")
            transition_pairs.add(pair)

        # --- Markers -----------------------------------------------------
        for marker in sequence.markers:
            register(marker.id, "标记")
            if marker.time_ms < 0:
                errors.append(f"标记时间不能为负：{marker.id}")

    return errors


def _collect_warnings(
    document: EditingDocument,
    *,
    storage: LocalStorageService | None,
) -> list[str]:
    warnings: list[str] = []
    asset_map = {asset.id: asset for asset in document.assets.items}
    style_map = {style.id: style for style in document.text_styles}
    default_style = style_map.get(document.settings.default_text_style_id or "")
    font_map = {font.id: font for font in document.fonts}

    if not document.text_styles:
        warnings.append("工程里还没有文本样式，字幕会使用默认显示")

    for style in document.text_styles:
        font_id = style.font.asset_id
        if not font_id:
            continue
        font = font_map.get(font_id)
        if font is None:
            warnings.append(f"文本样式「{style.name}」引用的字体不存在，将回退到系统字体")
            continue
        try:
            font_path = storage.resolve_project_relative_path(
                document.project_id, font.relative_path
            ) if storage is not None else None
        except StorageError:
            font_path = None
        if font_path is None or not font_path.is_file():
            warnings.append(f"字体「{font.name}」文件离线，预览/导出可能不一致")

    online_assets: set[str] = set()
    for asset in document.assets.items:
        relative_path = asset.source.relative_path
        exists = False
        if storage is not None and relative_path:
            try:
                exists = storage.resolve_project_relative_path(
                    document.project_id, relative_path
                ).is_file()
            except StorageError:
                exists = False
        if exists:
            online_assets.add(asset.id)
        else:
            warnings.append(f"素材「{asset.name}」离线，暂时无法预览")

        if (
            asset.type in {"video", "audio"}
            and _asset_duration_ms(asset) is None
        ):
            warnings.append(f"素材「{asset.name}」时长未知，默认按 5 秒加入")

    for storyboard in document.storyboards:
        if storyboard.mode == "beats":
            if len(storyboard.beats) > 12:
                warnings.append(
                    f"故事板「{storyboard.name}」有 {len(storyboard.beats)} 个 beat，"
                    f"建议控制在 3–8 个"
                )
            total_target = sum(
                beat.duration_target_ms for beat in storyboard.beats
            )
            if (
                storyboard.duration_range_ms
                and len(storyboard.duration_range_ms) == 2
            ):
                low, high = storyboard.duration_range_ms
                if total_target < low or total_target > high:
                    warnings.append(
                        f"故事板「{storyboard.name}」beat 目标时长合计 "
                        f"{total_target}ms 超出范围"
                    )
            for beat in storyboard.beats:
                if (
                    beat.duration_target_ms > 0
                    and len(beat.duration_range_ms) == 2
                    and not (
                        beat.duration_range_ms[0]
                        <= beat.duration_target_ms
                        <= beat.duration_range_ms[1]
                    )
                ):
                    warnings.append(
                        f"beat「{beat.purpose or beat.id}」目标时长不在范围内"
                    )
                for asset_id in [
                    *beat.preferred_asset_ids,
                    *beat.locked_asset_ids,
                ]:
                    asset = asset_map.get(asset_id)
                    if (
                        asset is not None
                        and asset.type == "video"
                        and asset.analysis.status != "ready"
                    ):
                        warnings.append(
                            f"beat「{beat.purpose or beat.id}」引用了尚未分析"
                            f"完成的视频素材「{asset.name}」"
                        )
            continue

        total_target = sum(shot.duration_target_ms for shot in storyboard.shots)
        if storyboard.duration_range_ms and len(storyboard.duration_range_ms) == 2:
            low, high = storyboard.duration_range_ms
            if total_target < low or total_target > high:
                warnings.append(
                    f"故事板「{storyboard.name}」总目标时长 {total_target}ms 超出范围"
                )
        for shot in storyboard.shots:
            if not shot.candidate_refs:
                warnings.append(f"镜头「{shot.intent or shot.id}」还没有候选区间")
            for candidate in shot.candidate_refs:
                candidate_duration = candidate.out_ms - candidate.in_ms
                if shot.duration_target_ms > 0:
                    deviation = abs(candidate_duration - shot.duration_target_ms)
                    if deviation / shot.duration_target_ms > 0.2:
                        warnings.append(
                            f"镜头候选区间与目标时长偏差超过 20%：{shot.id}"
                        )
            if storyboard.status == "approved" and shot.status == "draft":
                warnings.append(f"已批准故事板仍有草稿镜头：{shot.id}")

    for sequence in document.sequences:
        item_count = sum(len(track.items) for track in sequence.tracks)
        if item_count == 0:
            warnings.append(f"序列「{sequence.name}」还是空的")

        if sequence.storyboard_ref is not None:
            storyboard = next(
                (
                    entry
                    for entry in document.storyboards
                    if entry.id == sequence.storyboard_ref.id
                ),
                None,
            )
            if storyboard is not None and storyboard.revision > sequence.storyboard_ref.revision:
                warnings.append(
                    f"故事板已更新，当前时间线仍基于第 {sequence.storyboard_ref.revision} 版"
                )

        fps = sequence.format.fps
        for track in sequence.tracks:
            for item in track.items:
                if not _is_on_frame_grid(item.timeline_start_ms, fps):
                    warnings.append(f"片段 {item.id} 的起点不在帧网格上")

                if item.kind == "clip":
                    if not _is_on_frame_grid(item.source.in_ms, fps) or not _is_on_frame_grid(
                        item.source.out_ms, fps
                    ):
                        warnings.append(f"片段 {item.id} 的素材入出点不在帧网格上")
                    asset = asset_map.get(item.source.asset_id)
                    if asset is None:
                        continue
                    duration = _asset_duration_ms(asset)
                    if (
                        duration is not None
                        and asset.id in online_assets
                        and item.source.out_ms > duration
                    ):
                        warnings.append(
                            f"片段「{asset.name}」的素材出点超出已知时长，可能使用了旧数据"
                        )
                elif item.kind == "text":
                    style = (
                        item.text.style
                        or style_map.get(item.text.style_id or "")
                        or default_style
                    )
                    if (
                        style is not None
                        and (
                            item.text.role == "subtitle"
                            or item.text.source_ref is not None
                        )
                    ):
                        if len(item.text.content) > style.max_chars_per_line:
                            warnings.append(
                                f"字幕 {item.id} 单行超过 {style.max_chars_per_line} 个字"
                            )
                        cps = len(item.text.content) / (item.duration_ms / 1000)
                        if cps > DEFAULT_MAX_CPS:
                            warnings.append(
                                f"字幕 {item.id} 阅读速度 {cps:.1f} CPS，超过 {DEFAULT_MAX_CPS:g} CPS"
                            )
                        if item.duration_ms < 800:
                            warnings.append(f"字幕 {item.id} 时长低于 0.8 秒")
                        half_safe_x = (100 - style.safe_area.width_pct) / 2
                        half_safe_y = (100 - style.safe_area.height_pct) / 2
                        position_x = (
                            50
                            + item.transform.x
                            / sequence.format.width
                            * 100
                        )
                        position_y = (
                            50
                            + item.transform.y
                            / sequence.format.height
                            * 100
                        )
                        if not (
                            half_safe_x <= position_x <= 100 - half_safe_x
                            and half_safe_y <= position_y <= 100 - half_safe_y
                        ):
                            warnings.append(f"字幕 {item.id} 超出安全区")

        located = {
            item.id: item
            for track in sequence.tracks
            for item in track.items
        }
        for transition in sequence.transitions:
            from_item = located.get(transition.from_item_id)
            to_item = located.get(transition.to_item_id)
            if (
                not isinstance(from_item, ClipItem)
                or not isinstance(to_item, ClipItem)
            ):
                continue
            from_asset = asset_map.get(from_item.source.asset_id)
            to_asset = asset_map.get(to_item.source.asset_id)
            issues = _transition_handles(
                from_item,
                to_item,
                _asset_duration_ms(from_asset) if from_asset else None,
                _asset_duration_ms(to_asset) if to_asset else None,
                transition.duration_ms,
                transition.alignment,
            )
            if issues:
                warnings.append(
                    f"转场 {transition.id} 的素材余量不足"
                    f"（{'；'.join(issues)}），预览/导出将冻结画面"
                )

        marker_duration = max(
            (item_timeline_end_ms(item) for _, item in _iter_items(sequence)),
            default=0,
        )
        for marker in sequence.markers:
            if marker.time_ms > marker_duration:
                warnings.append(f"标记「{marker.name}」超出序列时长")

    return warnings


def validate_document(
    document: EditingDocument,
    *,
    storage: LocalStorageService | None = None,
    expected_project_id: str | None = None,
    include_warnings: bool = True,
) -> list[str]:
    """Raise on structural errors; return readable warnings otherwise.

    Internal write/load paths pass ``include_warnings=False`` because they only
    need the error gate; the UI projection collects warnings once.
    """
    errors = _collect_errors(document, expected_project_id=expected_project_id)
    if errors:
        raise EditingValidationError(errors)
    if not include_warnings:
        return []
    return _collect_warnings(document, storage=storage)


def collect_warnings(
    document: EditingDocument,
    *,
    storage: LocalStorageService | None = None,
) -> list[str]:
    return _collect_warnings(document, storage=storage)


def transition_handle_issues(
    from_item: ClipItem,
    to_item: ClipItem,
    asset_duration: int | None,
    duration_ms: int,
    alignment: str,
) -> list[str]:
    return _transition_handles(
        from_item, to_item, asset_duration, duration_ms, alignment
    )


def check_item_overlap(
    sequence: EditingSequence, track_id: str, *, ignore_item_id: str | None = None
) -> str | None:
    """Return an error message when items on the same track overlap."""
    track = next((item for item in sequence.tracks if item.id == track_id), None)
    if track is None:
        return None
    ordered = sorted(track.items, key=lambda item: item.timeline_start_ms)
    previous = None
    for item in ordered:
        if ignore_item_id is not None and item.id == ignore_item_id:
            continue
        if previous is not None and item.timeline_start_ms < item_timeline_end_ms(previous):
            return f"片段 {item.id} 与 {previous.id} 重叠"
        previous = item
    return None


def item_duration_ms(item) -> int:
    return item_timeline_duration_ms(item)