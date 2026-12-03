from __future__ import annotations

from pathlib import Path

from app.core.exceptions import (
    EditingUnsupportedSchemaError,
    EditingValidationError,
    StorageError,
)
from app.editing.schema import (
    EditingAsset,
    EditingDocument,
    EditingSequence,
    item_timeline_duration_ms,
    item_timeline_end_ms,
)
from app.storage.local import LocalStorageService


def _asset_duration_ms(asset: EditingAsset) -> int | None:
    if asset.analysis.duration_ms is not None:
        return asset.analysis.duration_ms
    if asset.source.probe is not None and asset.source.probe.duration_ms is not None:
        return asset.source.probe.duration_ms
    return None


def _is_safe_relative_path(relative_path: str | None) -> bool:
    if not relative_path:
        return False
    # Storage paths always use forward slashes; a backslash here indicates a
    # Windows-style absolute path or an attempt to escape the project dir.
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
        errors.append("P0 不支持 collections，必须为空数组")
    if document.text_styles:
        errors.append("P0 不支持 text_styles，必须为空数组")
    if document.transcripts:
        errors.append("P0 不支持 transcripts，必须为空数组")
    if document.storyboards:
        errors.append("P0 不支持 storyboards，必须为空数组")

    asset_map: dict[str, EditingAsset] = {}
    for asset in document.assets.items:
        register(asset.id, "素材")
        if asset.type != "video":
            errors.append(f"P0 只支持视频素材：{asset.id}")
        if not asset.source.media_id:
            errors.append(f"视频素材缺少 media_id：{asset.id}")
        if not _is_safe_relative_path(asset.source.relative_path):
            errors.append(f"素材路径必须是项目内相对路径：{asset.id}")
        if asset.type == "video":
            asset_map[asset.id] = asset

    for sequence in document.sequences:
        register(sequence.id, "序列")
        if sequence.revision < 1:
            errors.append(f"序列 revision 必须大于等于 1：{sequence.id}")
        if sequence.storyboard_ref is not None:
            errors.append(f"P0 不支持 storyboard_ref：{sequence.id}")
        for field_name in ("transitions", "linked_groups", "markers", "effects"):
            if getattr(sequence, field_name):
                errors.append(f"P0 不支持序列 {field_name}：{sequence.id}")

        track_ids: set[str] = set()
        index_by_type: dict[str, set[int]] = {"video": set(), "audio": set(), "subtitle": set()}

        for track in sequence.tracks:
            register(track.id, "轨道")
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
                errors.append(f"P0 不支持轨道效果：{track.id}")
            if track.type != "video" and track.items:
                errors.append(f"P0 只有视频轨可以包含片段：{track.id}")

            previous_end: int | None = None
            previous_start: int | None = None
            for item in track.items:
                register(item.id, "片段")
                if item.kind != "clip":
                    errors.append(f"P0 只支持 clip 片段：{item.id}")
                if item.source.in_ms < 0:
                    errors.append(f"片段素材入点不能为负：{item.id}")
                if item.source.out_ms <= item.source.in_ms:
                    errors.append(f"片段素材出点必须大于入点：{item.id}")
                if item.timeline_start_ms < 0:
                    errors.append(f"片段时间线起点不能为负：{item.id}")
                if item.speed <= 0:
                    errors.append(f"片段速度必须大于 0：{item.id}")
                if item.linked_group_id is not None:
                    errors.append(f"P0 不支持联动组：{item.id}")
                if item.shot_id is not None:
                    errors.append(f"P0 不支持镜头引用：{item.id}")
                if item.effects:
                    errors.append(f"P0 不支持片段效果：{item.id}")
                if item.source.asset_id not in asset_map:
                    errors.append(f"片段引用的素材不存在：{item.id}")
                if previous_start is not None and item.timeline_start_ms < previous_start:
                    errors.append(f"同轨片段必须按 timeline_start_ms 升序：{track.id}")
                if previous_end is not None and item.timeline_start_ms < previous_end:
                    errors.append(f"同轨片段重叠：{track.id}")
                previous_start = item.timeline_start_ms
                previous_end = item_timeline_end_ms(item)

    return errors


def _collect_warnings(
    document: EditingDocument,
    *,
    storage: LocalStorageService | None,
) -> list[str]:
    warnings: list[str] = []
    asset_map = {asset.id: asset for asset in document.assets.items}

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

        if _asset_duration_ms(asset) is None:
            warnings.append(f"素材「{asset.name}」时长未知，默认按 5 秒加入")

    for sequence in document.sequences:
        item_count = sum(len(track.items) for track in sequence.tracks)
        if item_count == 0:
            warnings.append(f"序列「{sequence.name}」还是空的")

        fps = sequence.format.fps
        for track in sequence.tracks:
            for item in track.items:
                if not _is_on_frame_grid(item.timeline_start_ms, fps):
                    warnings.append(f"片段 {item.id} 的起点不在帧网格上")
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

    return warnings


def validate_document(
    document: EditingDocument,
    *,
    storage: LocalStorageService | None = None,
    expected_project_id: str | None = None,
) -> list[str]:
    """Raise on structural errors; return readable warnings otherwise."""
    errors = _collect_errors(
        document, expected_project_id=expected_project_id
    )
    if errors:
        raise EditingValidationError(errors)
    return _collect_warnings(document, storage=storage)


def collect_warnings(
    document: EditingDocument,
    *,
    storage: LocalStorageService | None = None,
) -> list[str]:
    return _collect_warnings(document, storage=storage)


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