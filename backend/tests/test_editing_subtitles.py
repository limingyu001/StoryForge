from __future__ import annotations

import pytest

from app.core.exceptions import EditingAnalysisNotReadyError
from app.models.project import Project
from app.schemas.editing import (
    AddItemRequest,
    GenerateSubtitlesRequest,
    ImportTranscriptRequest,
    UpdateItemRequest,
    UpdateSegmentRequest,
    UpdateTextStyleRequest,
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
        return (
            document.assets.items[0].id,
            document.sequences[0].id,
            document.sequences[0].tracks[2].id,
            document.meta.revision,
            document.sequences[0].revision,
        )


def test_import_transcript_generate_and_export(
    sqlite_factory,
    storage,
    project_media,
    analysis_run,
    analysis_detail,
    editing_service,
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, subtitle_track_id, meta_revision, seq_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )

    imported = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.import_transcript(
            db, project, asset_id, ImportTranscriptRequest()
        ),
    )
    transcript = imported.payload
    transcript_id = transcript["id"]
    assert transcript["analysis_run_id"] == analysis_run
    assert len(transcript["segments"]) == 2
    assert imported.document.meta.revision == meta_revision + 1

    segment_id = transcript["segments"][0]["id"]
    updated = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_segment(
            db,
            project,
            transcript_id,
            segment_id,
            UpdateSegmentRequest(
                text="改过的第一句。",
                expected_revision=1,
            ),
        ),
    )
    assert updated.payload["revision"] == 2
    assert updated.payload["segments"][0]["text"] == "改过的第一句。"

    generated = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.generate_subtitles(
            db,
            project,
            sequence_id,
            GenerateSubtitlesRequest(
                transcript_id=transcript_id,
                track_id=subtitle_track_id,
                max_chars=18,
                max_cps=9,
                min_duration_ms=800,
                max_duration_ms=6000,
                gap_ms=80,
                replace=True,
                expected_revision=seq_revision,
            ),
        ),
    )
    assert len(generated.created_items) >= 2
    assert all(item.kind == "text" for item in generated.created_items)
    assert all(
        item.text.source_ref.transcript_id == transcript_id
        for item in generated.created_items
    )
    assert all(
        item.transform.y
        == pytest.approx(0.32 * generated.sequence.format.height)
        for item in generated.created_items
    )
    assert generated.sequence is not None
    subtitle_track = next(
        track for track in generated.sequence.tracks if track.type == "subtitle"
    )
    assert len(subtitle_track.items) == len(generated.created_items)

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

    exported = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.export_srt(
            db, project, sequence_id
        ),
    )
    assert "-->" in exported["content"]
    assert "手改字幕" in exported["content"]
    assert exported["content"].strip().startswith("1")

    style_id = generated.document.settings.default_text_style_id
    style_update = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_text_style(
            db,
            project,
            style_id,
            UpdateTextStyleRequest(max_chars_per_line=3),
        ),
    )
    assert style_update.payload["max_chars_per_line"] == 3


def test_subtitles_skip_transcript_chunks_cut_out_of_the_timeline(
    sqlite_factory, project_media, analysis_run, analysis_detail, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, track_id, _, seq_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        imported = editing_service.import_transcript(
            db, project, asset_id, ImportTranscriptRequest()
        )
        first = editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_in_ms=1000,
                source_out_ms=3000,
                timeline_start_ms=0,
                link_audio=False,
                expected_revision=seq_revision,
            ),
        )
        second = editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_in_ms=5000,
                source_out_ms=5500,
                timeline_start_ms=2000,
                link_audio=False,
                expected_revision=first.sequence.revision,
            ),
        )
        generated = editing_service.generate_subtitles(
            db,
            project,
            sequence_id,
            GenerateSubtitlesRequest(
                transcript_id=imported.payload["id"],
                track_id=track_id,
                expected_revision=second.sequence.revision,
            ),
        )

    assert [
        (item.text.content, item.timeline_start_ms, item.duration_ms)
        for item in generated.created_items
    ] == [("这是第一句。", 0, 2000)]
    assert any("跳过 1 条" in warning for warning in generated.warnings)


def test_import_transcript_without_analysis_conflicts(
    sqlite_factory, storage, project_media, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, _, _, _, _ = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    with pytest.raises(EditingAnalysisNotReadyError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.import_transcript(
                db, project, asset_id, ImportTranscriptRequest()
            ),
        )
