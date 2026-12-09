from __future__ import annotations

import pytest

from app.core.exceptions import EditingValidationError
from app.editing.projection import build_brief
from app.models.project import Project
from app.schemas.editing import AddClipRequest, UpdateClipRequest


def _bootstrap(service, session_factory, project_id: str):
    with session_factory() as db:
        project = db.get(Project, project_id)
        assert project is not None
        loaded = service.ensure_document(db, project)
        document = loaded.document
        sequence = document.sequences[0]
        video_track = next(track for track in sequence.tracks if track.type == "video")
        audio_track = next(track for track in sequence.tracks if track.type == "audio")
        subtitle_track = next(
            track for track in sequence.tracks if track.type == "subtitle"
        )
        return (
            document.assets.items[0].id,
            sequence.id,
            sequence.revision,
            video_track.id,
            audio_track.id,
            subtitle_track.id,
        )


def _call(service, session_factory, project_id: str, operation):
    with session_factory() as db:
        project = db.get(Project, project_id)
        assert project is not None
        return operation(db, project)


def test_agent_actor_is_propagated_to_provenance_and_change_log(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, revision, *_ = _bootstrap(
        editing_service, sqlite_factory, project_id
    )

    def add(db, project):
        with editing_service.write_as("agent"):
            return editing_service.add_item(
                db,
                project,
                sequence_id,
                AddClipRequest(
                    asset_id=asset_id,
                    source_out_ms=3000,
                    link_audio=False,
                    expected_revision=revision,
                    idempotency_key="actor-add-1",
                ),
            )

    result = _call(editing_service, sqlite_factory, project_id, add)
    assert result.created_item is not None
    assert result.created_item.provenance.created_by == "agent"
    assert result.document.meta.last_write is not None
    assert result.document.meta.last_write.actor == "agent"
    records = editing_service.change_log.all_records(project_id)
    assert records[-1]["actor"] == "agent"

    # Outside the context manager the workbench default is unchanged.
    second = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddClipRequest(
                asset_id=asset_id,
                source_out_ms=3000,
                link_audio=False,
                expected_revision=result.sequence.revision,
                idempotency_key="actor-add-2",
            ),
        ),
    )
    assert second.created_item is not None
    assert second.created_item.provenance.created_by == "user"

    def update(db, project):
        with editing_service.write_as("agent"):
            return editing_service.update_item(
                db,
                project,
                sequence_id,
                result.created_item.id,
                UpdateClipRequest(
                    source_out_ms=2000,
                    expected_revision=second.sequence.revision,
                    idempotency_key="actor-update-1",
                ),
            )

    updated = _call(editing_service, sqlite_factory, project_id, update)
    assert updated.updated_items[0].provenance.updated_by == "agent"


def test_director_binding_is_validated_and_projected(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, revision, *_ = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddClipRequest(
                asset_id=asset_id,
                source_out_ms=3000,
                link_audio=False,
                expected_revision=revision,
                idempotency_key="bind-add-1",
            ),
        ),
    )
    item_id = added.created_item.id
    assert added.created_item is not None

    binding = {
        "session_id": "dsn_test",
        "plan_job_id": "job_test",
        "plan_revision": 1,
        "shot_map": {
            "shk_a1": {
                "act_id": "act_1",
                "clip_item_ids": [item_id],
                "text_item_ids": [],
                "status": "landed",
            }
        },
    }
    written = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.write_director_binding(
            db,
            project,
            binding,
            expected_revision=added.document.meta.revision,
            idempotency_key="bind-write-1",
        ),
    )
    stored = written.document.extensions["director"]
    assert stored["shot_map"]["shk_a1"]["clip_item_ids"] == [item_id]
    assert stored["shot_map"]["shk_a1"]["status"] == "landed"
    assert stored["first_cut_at"]
    assert written.document.meta.revision == added.document.meta.revision + 1
    records = editing_service.change_log.all_records(project_id)
    assert records[-1]["op"] == "bind_director"

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        brief = build_brief(loaded.document, storage)
    assert brief.director_binding is not None
    assert brief.director_binding.ready is True
    assert brief.director_binding.bound_shots == 1

    with pytest.raises(EditingValidationError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.write_director_binding(
                db,
                project,
                {
                    "shot_map": {
                        "shk_missing": {
                            "clip_item_ids": ["itm_" + "f" * 12],
                            "status": "landed",
                        }
                    }
                },
                expected_revision=written.document.meta.revision,
            ),
        )