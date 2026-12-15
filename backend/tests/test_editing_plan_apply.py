from __future__ import annotations

import pytest

from app.core.exceptions import EditingTimeRangeError
from app.models.project import Project
from app.schemas.editing import AddClipRequest
from app.schemas.plan import (
    PlanApplyRequest,
    PlanClipSpec,
    PlanDirectorBinding,
    PlanDirectorShotBinding,
    PlanLinkedGroupSpec,
    PlanTextSpec,
    PlanTrackSpec,
    PlanTransitionSpec,
)


def _bootstrap(service, session_factory, project_id: str):
    with session_factory() as db:
        project = db.get(Project, project_id)
        assert project is not None
        document = service.ensure_document(db, project).document
        sequence = document.sequences[0]
        return (
            document.assets.items[0].id,
            sequence.id,
            sequence.revision,
            next(t.id for t in sequence.tracks if t.type == "video"),
            next(t.id for t in sequence.tracks if t.type == "audio"),
            next(t.id for t in sequence.tracks if t.type == "subtitle"),
        )


def _request(
    *,
    asset_id: str,
    video_track_id: str,
    audio_track_id: str,
    subtitle_track_id: str,
    revision: int,
    dry_run: bool = False,
) -> PlanApplyRequest:
    return PlanApplyRequest(
        mode="replace",
        tracks=[
            PlanTrackSpec(key="v", type="video", track_id=video_track_id),
            PlanTrackSpec(key="a", type="audio", track_id=audio_track_id),
            PlanTrackSpec(key="s", type="subtitle", track_id=subtitle_track_id),
        ],
        clips=[
            PlanClipSpec(
                local_id="v1",
                track="v",
                timeline_start_ms=0,
                asset_id=asset_id,
                source_in_ms=0,
                source_out_ms=3000,
            ),
            PlanClipSpec(
                local_id="v2",
                track="v",
                timeline_start_ms=3000,
                asset_id=asset_id,
                source_in_ms=3000,
                source_out_ms=6000,
            ),
            PlanClipSpec(
                local_id="a1",
                track="a",
                timeline_start_ms=0,
                asset_id=asset_id,
                source_in_ms=0,
                source_out_ms=3000,
            ),
        ],
        texts=[
            PlanTextSpec(
                local_id="t1",
                track="s",
                timeline_start_ms=0,
                duration_ms=2000,
                content="第一句字幕",
            )
        ],
        transitions=[
            PlanTransitionSpec(
                from_ref="v1",
                to_ref="v2",
                type="cross_dissolve",
                duration_ms=500,
            )
        ],
        linked_groups=[PlanLinkedGroupSpec(local_ids=["v1", "a1"])],
        director_binding=PlanDirectorBinding(
            session_id="dsn_test",
            plan_job_id="job_test",
            plan_revision=1,
            shot_map={
                "shk_a1": PlanDirectorShotBinding(
                    act_id="act_1",
                    clip_refs=["v1"],
                    text_refs=["t1"],
                    status="landed",
                )
            },
        ),
        expected_revision=revision,
        idempotency_key="plan-apply-1",
        dry_run=dry_run,
    )


def test_zero_duration_clip_rejected_for_add_and_plan(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, revision, video_id, _, _ = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    fields = dict(asset_id=asset_id, timeline_start_ms=0, source_out_ms=1, speed=4.0)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        with pytest.raises(EditingTimeRangeError):
            editing_service.add_item(
                db, project, sequence_id, AddClipRequest(**fields, expected_revision=revision)
            )
        request = PlanApplyRequest(
            tracks=[PlanTrackSpec(key="v", type="video", track_id=video_id)],
            clips=[PlanClipSpec(local_id="tiny", track="v", **fields)],
            expected_revision=revision,
            dry_run=True,
        )
        result = editing_service.apply_plan(db, project, request)
        assert result.payload["valid"] is False
        assert any("时长" in issue for issue in result.payload["issues"])
        assert editing_service.ensure_document(db, project).document.sequences[0].revision == revision


def test_apply_plan_is_one_revision_and_one_undo(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, revision, video_id, audio_id, subtitle_id = _bootstrap(
        editing_service, sqlite_factory, project_id
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        with editing_service.write_as("agent"):
            result = editing_service.apply_plan(
                db,
                project,
                _request(
                    asset_id=asset_id,
                    video_track_id=video_id,
                    audio_track_id=audio_id,
                    subtitle_track_id=subtitle_id,
                    revision=revision,
                ),
            )

    assert result.sequence is not None
    assert result.sequence.revision == revision + 1
    assert result.document.meta.revision == revision + 1
    assert len(result.created_items) == 4
    assert all(
        item.provenance.created_by == "agent" for item in result.created_items
    )
    assert len(result.sequence.transitions) == 1
    assert len(result.sequence.linked_groups) == 1
    binding = result.document.extensions["director"]
    assert binding["shot_map"]["shk_a1"]["clip_item_ids"]
    assert binding["shot_map"]["shk_a1"]["text_item_ids"]

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        restored, warnings = editing_service.undo(db, project)
    assert warnings == []
    all_items = [
        item
        for track in restored.sequences[0].tracks
        for item in track.items
    ]
    assert all_items == []
    assert restored.extensions["director"]["shot_map"] == {}
    assert restored.extensions["director"]["needs_reconcile"] is True


def test_apply_plan_replace_removes_existing_items(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, revision, video_id, audio_id, subtitle_id = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        added = editing_service.add_item(
            db,
            project,
            sequence_id,
            AddClipRequest(
                asset_id=asset_id,
                source_out_ms=3000,
                link_audio=False,
                expected_revision=revision,
                idempotency_key="replace-old-1",
            ),
        )
    old_id = added.created_item.id
    current_revision = added.sequence.revision

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = editing_service.apply_plan(
            db,
            project,
            _request(
                asset_id=asset_id,
                video_track_id=video_id,
                audio_track_id=audio_id,
                subtitle_track_id=subtitle_id,
                revision=current_revision,
            ),
        )

    assert old_id in result.deleted_item_ids
    remaining = {
        item.id for track in result.sequence.tracks for item in track.items
    }
    assert old_id not in remaining


def test_apply_plan_dry_run_does_not_write(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, revision, video_id, audio_id, subtitle_id = _bootstrap(
        editing_service, sqlite_factory, project_id
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = editing_service.apply_plan(
            db,
            project,
            _request(
                asset_id=asset_id,
                video_track_id=video_id,
                audio_track_id=audio_id,
                subtitle_track_id=subtitle_id,
                revision=revision,
                dry_run=True,
            ),
        )

    assert result.payload["dry_run"] is True
    assert result.payload["valid"] is True
    assert result.payload["issues"] == []

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
    assert document.sequences[0].revision == revision
    assert all(track.items == [] for track in document.sequences[0].tracks)


def test_apply_plan_reports_overlap_in_dry_run(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, revision, video_id, audio_id, subtitle_id = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    request = _request(
        asset_id=asset_id,
        video_track_id=video_id,
        audio_track_id=audio_id,
        subtitle_track_id=subtitle_id,
        revision=revision,
        dry_run=True,
    )
    request.clips[1].timeline_start_ms = 1000

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = editing_service.apply_plan(db, project, request)

    assert result.payload["dry_run"] is True
    assert result.payload["valid"] is False
    assert result.payload["issues"]


def test_plan_endpoint_returns_compact_dry_run(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    base = f"/api/projects/{project_id}/editing"
    document = api_client.get(base).json()
    sequence = document["sequences"][0]
    asset_id = document["assets"][0]["id"]
    video_track_id = next(
        track["id"] for track in sequence["tracks"] if track["type"] == "video"
    )

    response = api_client.post(
        f"{base}/plan",
        json={
            "mode": "replace",
            "tracks": [
                {"key": "v", "type": "video", "track_id": video_track_id}
            ],
            "clips": [
                {
                    "local_id": "v1",
                    "track": "v",
                    "timeline_start_ms": 0,
                    "asset_id": asset_id,
                    "source_in_ms": 0,
                    "source_out_ms": 3000,
                }
            ],
            "expected_revision": sequence["revision"],
            "dry_run": True,
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["dry_run"] is True
    assert payload["valid"] is True
    assert payload["issues"] == []
    assert payload["counts"]["created"] == 0