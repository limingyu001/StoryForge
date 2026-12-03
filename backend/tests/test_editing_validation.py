from __future__ import annotations

import pytest

from app.core.exceptions import EditingValidationError
from app.editing.schema import EditingTrack, TrackState
from app.editing.validation import collect_warnings, validate_document
from editing_helpers import (
    ASSET_ID,
    PROJECT_ID,
    VIDEO_TRACK_ID,
    make_asset,
    make_document,
    make_item,
)


def test_missing_asset_reference_is_rejected(storage) -> None:
    item = make_item(asset_id="ast_" + "9" * 12)
    document = make_document(items=[item])
    with pytest.raises(EditingValidationError) as exc_info:
        validate_document(document, storage=storage, expected_project_id=PROJECT_ID)
    assert any("素材不存在" in issue for issue in exc_info.value.issues)


def test_duplicate_entity_ids_are_rejected(storage) -> None:
    first = make_item(out_ms=1000)
    second = make_item(start_ms=2000, in_ms=0, out_ms=1000)
    document = make_document(items=[first, second])
    with pytest.raises(EditingValidationError) as exc_info:
        validate_document(document, storage=storage, expected_project_id=PROJECT_ID)
    assert any("ID 重复" in issue for issue in exc_info.value.issues)


def test_negative_time_is_rejected(storage) -> None:
    item = make_item().model_copy(update={"timeline_start_ms": -1})
    document = make_document(items=[item])
    with pytest.raises(EditingValidationError) as exc_info:
        validate_document(document, storage=storage, expected_project_id=PROJECT_ID)
    assert any("不能为负" in issue for issue in exc_info.value.issues)


def test_invalid_track_type_is_rejected(storage) -> None:
    document = make_document()
    bad_track = EditingTrack.model_construct(
        id=VIDEO_TRACK_ID,
        type="text",
        name="T1",
        index=0,
        state=TrackState(),
        effects=[],
        items=[],
    )
    document.sequences[0].tracks.append(bad_track)
    with pytest.raises(EditingValidationError) as exc_info:
        validate_document(document, storage=storage, expected_project_id=PROJECT_ID)
    assert any("轨道类型不合法" in issue for issue in exc_info.value.issues)


def test_cross_project_id_is_rejected(storage) -> None:
    document = make_document()
    with pytest.raises(EditingValidationError):
        validate_document(
            document,
            storage=storage,
            expected_project_id="project_" + "f" * 12,
        )


def test_empty_sequence_and_unknown_duration_warnings(storage) -> None:
    document = make_document(assets=[make_asset(duration_ms=None)])
    warnings = collect_warnings(document, storage=storage)
    assert any("还是空的" in warning for warning in warnings)
    assert any("时长未知" in warning for warning in warnings)


def test_offline_asset_warning(storage) -> None:
    storage.create_project_structure(PROJECT_ID)
    document = make_document(
        assets=[make_asset(relative_path="source/missing.mp4")]
    )
    warnings = collect_warnings(document, storage=storage)
    assert any("离线" in warning for warning in warnings)


def test_frame_grid_warning(storage) -> None:
    storage.create_project_structure(PROJECT_ID)
    (storage.project_dir(PROJECT_ID) / "source").mkdir(parents=True, exist_ok=True)
    (storage.project_dir(PROJECT_ID) / "source" / "video.mp4").write_bytes(b"video")
    document = make_document(items=[make_item(start_ms=1001, out_ms=2000)])
    warnings = collect_warnings(document, storage=storage)
    assert any("帧网格" in warning for warning in warnings)


def test_source_out_of_range_warning(storage) -> None:
    storage.create_project_structure(PROJECT_ID)
    (storage.project_dir(PROJECT_ID) / "source").mkdir(parents=True, exist_ok=True)
    (storage.project_dir(PROJECT_ID) / "source" / "video.mp4").write_bytes(b"video")
    document = make_document(items=[make_item(out_ms=70000)])
    warnings = collect_warnings(document, storage=storage)
    assert any("超出已知时长" in warning for warning in warnings)


def test_valid_document_has_no_errors(storage) -> None:
    storage.create_project_structure(PROJECT_ID)
    (storage.project_dir(PROJECT_ID) / "source").mkdir(parents=True, exist_ok=True)
    (storage.project_dir(PROJECT_ID) / "source" / "video.mp4").write_bytes(b"video")
    document = make_document(items=[make_item(out_ms=10000)])
    warnings = validate_document(
        document, storage=storage, expected_project_id=PROJECT_ID
    )
    assert not any("帧网格" in warning for warning in warnings)