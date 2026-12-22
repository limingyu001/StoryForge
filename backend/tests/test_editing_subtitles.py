"""Timeline subtitle generation over the edited audio."""

from __future__ import annotations

import pytest

from app.core.exceptions import EditingRevisionConflictError, EditingValidationError
from app.models.project import Project
from app.schemas.editing import (
    AddItemRequest,
    GenerateSubtitlesRequest,
    UpdateItemRequest,
    UpdateTextStyleRequest,
)
from app.services.timeline_subtitles import (
    TimelineSubtitleCue,
    TimelineSubtitleResult,
    TimelineSubtitleService,
)


def _call(service, session_factory, project_id, operation):
    with session_factory() as db:
        project = db.get(Project, project_id)
        return operation(db, project)


def _bootstrap(service, session_factory, project_id):
    with session_factory() as db:
        project = db.get(Project, project_id)
        loaded = service.ensure_document(db, project)
        document = loaded.document
        sequence = document.sequences[0]
        return {
            "asset_id": document.assets.items[0].id,
            "sequence_id": sequence.id,
            "meta_revision": document.meta.revision,
            "seq_revision": sequence.revision,
            "style_id": document.settings.default_text_style_id,
            "language": document.settings.language,
            "width": sequence.format.width,
            "height": sequence.format.height,
        }


def _recognition(
    cues,
    *,
    duration_ms: int = 5000,
    status: str = "ok",
    language: str = "zh-CN",
    warnings=None,
) -> TimelineSubtitleResult:
    return TimelineSubtitleResult(
        cues=[
            TimelineSubtitleCue(start_ms=start, end_ms=end, text=text)
            for start, end, text in cues
        ],
        duration_ms=duration_ms,
        status=status,
        language=language,
        warnings=list(warnings or []),
    )


def _generate(
    service,
    session_factory,
    project_id,
    sequence_id,
    recognition,
    *,
    expected_revision,
    idempotency_key=None,
):
    return _call(
        service,
        session_factory,
        project_id,
        lambda db, project: service.generate_timeline_subtitles(
            db,
            project,
            sequence_id,
            GenerateSubtitlesRequest(
                expected_revision=expected_revision,
                idempotency_key=idempotency_key,
            ),
            recognition,
        ),
    )


def _subtitle_items(document):
    return [
        item
        for sequence in document.sequences
        for track in sequence.tracks
        if track.type == "subtitle"
        for item in track.items
        if item.kind == "text" and item.text.role == "subtitle"
    ]


def test_generate_timeline_subtitles_export_edit_and_style(
    sqlite_factory, storage, project_media, editing_service
) -> None:
    project_id, _ = project_media
    info = _bootstrap(editing_service, sqlite_factory, project_id)
    sequence_id = info["sequence_id"]

    generated = _generate(
        editing_service,
        sqlite_factory,
        project_id,
        sequence_id,
        _recognition([(0, 1500, "第一句。"), (1600, 3000, "第二句。")]),
        expected_revision=info["seq_revision"],
    )
    assert generated.document.meta.revision == info["meta_revision"] + 1
    assert generated.sequence is not None
    assert generated.sequence.revision == info["seq_revision"] + 1
    assert generated.idempotent_replay is False
    assert len(generated.created_items) == 2
    assert generated.deleted_item_ids == []

    for item, (start, end, text) in zip(
        generated.created_items,
        [(0, 1500, "第一句。"), (1600, 3000, "第二句。")],
    ):
        assert item.kind == "text"
        assert item.timeline_start_ms == start
        assert item.duration_ms == end - start
        assert item.text.content == text
        assert item.text.role == "subtitle"
        assert item.text.style_id == info["style_id"]
        assert item.text.source_ref is None
        assert item.text.language == "zh-CN"
        assert item.transform.y == pytest.approx(0.32 * info["height"])
        assert item.provenance.rationale == "时间线音频 VAD/ASR 字幕"

    subtitle_tracks = [
        track
        for track in generated.sequence.tracks
        if track.type == "subtitle" and track.items
    ]
    assert len(subtitle_tracks) == 1
    assert [item.timeline_start_ms for item in subtitle_tracks[0].items] == [0, 1600]

    exported = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.export_srt(db, project, sequence_id),
    )
    assert exported["content"].strip().startswith("1")
    assert "-->" in exported["content"]
    assert "第一句。" in exported["content"]
    assert "第二句。" in exported["content"]

    text_item = generated.created_items[0]
    edited_text = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_item(
            db,
            project,
            sequence_id,
            text_item.id,
            UpdateItemRequest(
                content="手改字幕",
                timeline_start_ms=text_item.timeline_start_ms,
                duration_ms=text_item.duration_ms,
                expected_revision=generated.sequence.revision,
            ),
        ),
    )
    assert edited_text.updated_items[0].text.content == "手改字幕"

    exported_after_edit = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.export_srt(db, project, sequence_id),
    )
    assert "手改字幕" in exported_after_edit["content"]

    style_update = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_text_style(
            db,
            project,
            info["style_id"],
            UpdateTextStyleRequest(max_chars_per_line=3),
        ),
    )
    assert style_update.payload["max_chars_per_line"] == 3


def test_generate_replaces_subtitles_and_preserves_other_text(
    sqlite_factory, storage, project_media, editing_service
) -> None:
    project_id, _ = project_media
    info = _bootstrap(editing_service, sqlite_factory, project_id)
    sequence_id = info["sequence_id"]

    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                kind="text",
                content="片头标题",
                role="title",
                duration_ms=1000,
                timeline_start_ms=4000,
                expected_revision=info["seq_revision"],
            ),
        ),
    )
    assert added.created_item is not None
    title_id = added.created_item.id

    first = _generate(
        editing_service,
        sqlite_factory,
        project_id,
        sequence_id,
        _recognition([(100, 900, "旧字幕")]),
        expected_revision=added.sequence.revision,
    )
    old_subtitle_id = first.created_items[0].id
    assert first.deleted_item_ids == []

    second = _generate(
        editing_service,
        sqlite_factory,
        project_id,
        sequence_id,
        _recognition([(100, 800, "新字幕一"), (1000, 1900, "新字幕二")]),
        expected_revision=first.sequence.revision,
    )
    assert second.deleted_item_ids == [old_subtitle_id]
    assert [item.text.content for item in second.created_items] == [
        "新字幕一",
        "新字幕二",
    ]

    all_text_items = [
        (item.id, item.text.role, item.text.content)
        for track in second.sequence.tracks
        if track.type == "subtitle"
        for item in track.items
        if item.kind == "text"
    ]
    assert (title_id, "title", "片头标题") in all_text_items
    assert all(item_id != old_subtitle_id for item_id, _, _ in all_text_items)
    assert [
        content for _, role, content in all_text_items if role == "subtitle"
    ] == ["新字幕一", "新字幕二"]


def test_generate_is_one_undo_step(
    sqlite_factory, storage, project_media, editing_service
) -> None:
    project_id, _ = project_media
    info = _bootstrap(editing_service, sqlite_factory, project_id)
    sequence_id = info["sequence_id"]

    generated = _generate(
        editing_service,
        sqlite_factory,
        project_id,
        sequence_id,
        _recognition([(0, 1000, "可撤销字幕")]),
        expected_revision=info["seq_revision"],
    )
    assert len(_subtitle_items(generated.document)) == 1

    restored, warnings = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.undo(db, project),
    )
    assert isinstance(warnings, list)
    assert restored.meta.revision == generated.document.meta.revision + 1
    assert restored.sequences[0].revision == generated.sequence.revision + 1
    assert _subtitle_items(restored) == []

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        reloaded = editing_service.ensure_document(db, project).document
    assert _subtitle_items(reloaded) == []


def test_empty_recognition_keeps_existing_subtitles_without_writing(
    sqlite_factory, storage, project_media, editing_service
) -> None:
    project_id, _ = project_media
    info = _bootstrap(editing_service, sqlite_factory, project_id)
    sequence_id = info["sequence_id"]

    generated = _generate(
        editing_service,
        sqlite_factory,
        project_id,
        sequence_id,
        _recognition([(0, 1000, "保留字幕")]),
        expected_revision=info["seq_revision"],
    )
    meta_revision = generated.document.meta.revision
    seq_revision = generated.sequence.revision

    empty = _generate(
        editing_service,
        sqlite_factory,
        project_id,
        sequence_id,
        _recognition([], warnings=[]),
        expected_revision=seq_revision,
    )
    assert empty.idempotent_replay is False
    assert empty.created_items == []
    assert empty.updated_items == []
    assert empty.deleted_item_ids == []
    assert empty.warnings == ["未识别到可用字幕，保留原字幕"]
    assert empty.document.meta.revision == meta_revision
    assert empty.sequence.revision == seq_revision

    empty_with_warning = _generate(
        editing_service,
        sqlite_factory,
        project_id,
        sequence_id,
        _recognition([], warnings=["在剪后原声中没有检测到语音"]),
        expected_revision=seq_revision,
    )
    assert empty_with_warning.document.meta.revision == meta_revision
    assert empty_with_warning.warnings == ["在剪后原声中没有检测到语音"]

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        reloaded = editing_service.ensure_document(db, project).document
    assert [item.text.content for item in _subtitle_items(reloaded)] == ["保留字幕"]

    # The empty recognition did not push an undo snapshot: undo goes back to
    # before the first generation.
    restored, _ = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.undo(db, project),
    )
    assert _subtitle_items(restored) == []


def test_generate_rejects_stale_revision(
    sqlite_factory, storage, project_media, editing_service
) -> None:
    project_id, _ = project_media
    info = _bootstrap(editing_service, sqlite_factory, project_id)
    sequence_id = info["sequence_id"]

    generated = _generate(
        editing_service,
        sqlite_factory,
        project_id,
        sequence_id,
        _recognition([(0, 1000, "第一版")]),
        expected_revision=info["seq_revision"],
    )
    with pytest.raises(EditingRevisionConflictError):
        _generate(
            editing_service,
            sqlite_factory,
            project_id,
            sequence_id,
            _recognition([(0, 1000, "第二版")]),
            expected_revision=info["seq_revision"],
        )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        reloaded = editing_service.ensure_document(db, project).document
    assert reloaded.meta.revision == generated.document.meta.revision
    assert [item.text.content for item in _subtitle_items(reloaded)] == ["第一版"]


def test_generate_idempotency_replay_does_not_duplicate(
    sqlite_factory, storage, project_media, editing_service
) -> None:
    project_id, _ = project_media
    info = _bootstrap(editing_service, sqlite_factory, project_id)
    sequence_id = info["sequence_id"]

    first = _generate(
        editing_service,
        sqlite_factory,
        project_id,
        sequence_id,
        _recognition([(0, 1000, "只此一版")]),
        expected_revision=info["seq_revision"],
        idempotency_key="subtitle-key-1",
    )
    assert len(first.created_items) == 1

    replay = _generate(
        editing_service,
        sqlite_factory,
        project_id,
        sequence_id,
        _recognition([(0, 1000, "不应创建")]),
        expected_revision=first.sequence.revision,
        idempotency_key="subtitle-key-1",
    )
    assert replay.idempotent_replay is True
    assert replay.created_items == []
    assert replay.deleted_item_ids == []
    assert replay.document.meta.revision == first.document.meta.revision
    assert replay.sequence.revision == first.sequence.revision

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        reloaded = editing_service.ensure_document(db, project).document
    assert [item.text.content for item in _subtitle_items(reloaded)] == ["只此一版"]


def test_generate_rejects_invalid_or_overlapping_cues_without_writing(
    sqlite_factory, storage, project_media, editing_service
) -> None:
    project_id, _ = project_media
    info = _bootstrap(editing_service, sqlite_factory, project_id)
    sequence_id = info["sequence_id"]

    with pytest.raises(EditingValidationError) as too_long:
        _generate(
            editing_service,
            sqlite_factory,
            project_id,
            sequence_id,
            _recognition([(0, 6000, "超出音轨")], duration_ms=5000),
            expected_revision=info["seq_revision"],
        )
    assert too_long.value.issues == ["剪后字幕超出音轨时长"]

    with pytest.raises(EditingValidationError) as overlap:
        _generate(
            editing_service,
            sqlite_factory,
            project_id,
            sequence_id,
            _recognition([(1000, 2000, "甲"), (1500, 2500, "乙")]),
            expected_revision=info["seq_revision"],
        )
    assert overlap.value.issues == ["剪后字幕时间戳无效或重叠"]

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        reloaded = editing_service.ensure_document(db, project).document
    assert reloaded.meta.revision == info["meta_revision"]
    assert reloaded.sequences[0].revision == info["seq_revision"]
    assert _subtitle_items(reloaded) == []


def test_generate_uses_document_language_for_auto(
    sqlite_factory, storage, project_media, editing_service
) -> None:
    project_id, _ = project_media
    info = _bootstrap(editing_service, sqlite_factory, project_id)

    generated = _generate(
        editing_service,
        sqlite_factory,
        project_id,
        info["sequence_id"],
        _recognition([(0, 500, "自动语言")], language="auto"),
        expected_revision=info["seq_revision"],
    )
    assert generated.created_items[0].text.language == info["language"]


def test_parse_result_builds_cues_and_marks_partial() -> None:
    result = TimelineSubtitleService._parse_result(
        {
            "duration_ms": 2000,
            "status": "ok",
            "has_speech": True,
            "warnings": ["引擎提示"],
            "language": "zh-CN",
            "segments": [
                {"start_ms": 0, "end_ms": 500, "text": " 第一句 ", "status": "ok"},
                {"start_ms": 600, "end_ms": 900, "text": "失败句", "status": "failed"},
            ],
        },
        2000,
    )
    assert result.status == "partial"
    assert [(cue.start_ms, cue.end_ms, cue.text) for cue in result.cues] == [
        (0, 500, "第一句")
    ]
    assert result.warnings == ["引擎提示"]


def test_parse_result_handles_no_speech_and_invalid_payload() -> None:
    result = TimelineSubtitleService._parse_result(
        {
            "duration_ms": 1000,
            "status": "ok",
            "has_speech": False,
            "warnings": [],
            "language": "auto",
            "segments": [],
        },
        1000,
    )
    assert result.cues == []
    assert result.status == "ok"
    assert "在剪后原声中没有检测到语音" in result.warnings

    with pytest.raises(ValueError):
        TimelineSubtitleService._parse_result(
            {
                "duration_ms": 1000,
                "status": "broken",
                "has_speech": True,
                "warnings": [],
                "language": "zh-CN",
                "segments": [],
            },
            1000,
        )

    with pytest.raises(ValueError):
        TimelineSubtitleService._parse_result(
            {
                "duration_ms": 998,
                "status": "ok",
                "has_speech": True,
                "warnings": [],
                "language": "zh-CN",
                "segments": [],
            },
            1000,
        )
