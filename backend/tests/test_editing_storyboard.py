from __future__ import annotations

import pytest

from app.core.exceptions import EditingValidationError
from app.editing.schema import CandidateRef
from app.models.project import Project
from app.schemas.editing import (
    AddItemRequest,
    AddShotRequest,
    ApproveStoryboardRequest,
    BindStoryboardRequest,
    CreateStoryboardRequest,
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
            document.meta.revision,
            document.sequences[0].revision,
        )


def test_storyboard_lifecycle_and_reconcile(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, meta_revision, sequence_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )

    created = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.create_storyboard(
            db,
            project,
            CreateStoryboardRequest(
                name="主故事板",
                brief="两个镜头",
                platform="bilibili",
                target_duration_ms=12000,
                duration_range_ms=[10000, 15000],
                expected_revision=meta_revision,
            ),
        ),
    )
    storyboard_id = created.payload["id"]
    assert created.payload["revision"] == 1
    assert created.document.meta.revision == meta_revision + 1

    shot_request = AddShotRequest(
        intent="开场",
        duration_target_ms=6000,
        duration_range_ms=[4000, 8000],
        candidate_refs=[
            CandidateRef(
                asset_id=asset_id, in_ms=0, out_ms=6000, score=0.9, reason="开场"
            )
        ],
        expected_revision=1,
    )
    first_shot = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_shot(
            db, project, storyboard_id, shot_request
        ),
    )
    shot_id = first_shot.payload["shot"]["id"]
    assert first_shot.payload["revision"] == 2

    second_shot = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_shot(
            db,
            project,
            storyboard_id,
            shot_request.model_copy(update={"expected_revision": 2}),
        ),
    )
    assert [shot["order"] for shot in second_shot.payload["shots"]] == [1, 2]

    approved = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.approve_storyboard(
            db,
            project,
            storyboard_id,
            ApproveStoryboardRequest(expected_revision=3),
        ),
    )
    assert approved.payload["status"] == "approved"
    assert approved.payload["approved_by"] == "user"

    bound = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.bind_sequence(
            db,
            project,
            sequence_id,
            BindStoryboardRequest(
                storyboard_id=storyboard_id,
                storyboard_revision=4,
                expected_revision=sequence_revision,
            ),
        ),
    )
    assert bound.sequence is not None
    assert bound.sequence.storyboard_ref.id == storyboard_id
    assert bound.sequence.revision == sequence_revision + 1

    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                kind="clip",
                asset_id=asset_id,
                source_in_ms=0,
                source_out_ms=6000,
                shot_id=shot_id,
                link_audio=False,
                expected_revision=sequence_revision + 1,
            ),
        ),
    )
    item_id = added.created_item.id

    reconcile = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.reconcile_sequence(
            db, project, sequence_id
        ),
    )
    by_id = {shot["shot_id"]: shot for shot in reconcile["shots"]}
    assert by_id[shot_id]["status"] == "landed"
    assert by_id[shot_id]["actual_duration_ms"] == 6000
    assert reconcile["orphan_item_ids"] == []

    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.delete_item(
            db,
            project,
            sequence_id,
            item_id,
            expected_revision=sequence_revision + 2,
            idempotency_key=None,
        ),
    )
    reconcile_after = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.reconcile_sequence(
            db, project, sequence_id
        ),
    )
    by_id_after = {
        shot["shot_id"]: shot for shot in reconcile_after["shots"]
    }
    assert by_id_after[shot_id]["status"] == "missing"


def test_storyboard_validate_flags_invalid_candidate(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, _, meta_revision, _ = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    created = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.create_storyboard(
            db,
            project,
            CreateStoryboardRequest(
                name="待校验",
                target_duration_ms=6000,
                duration_range_ms=[10000, 15000],
                expected_revision=meta_revision,
            ),
        ),
    )
    storyboard_id = created.payload["id"]

    with pytest.raises(EditingValidationError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.add_shot(
                db,
                project,
                storyboard_id,
                AddShotRequest(
                    intent="越界候选",
                    duration_target_ms=6000,
                    duration_range_ms=[4000, 8000],
                    candidate_refs=[
                        CandidateRef(asset_id=asset_id, in_ms=0, out_ms=70000)
                    ],
                    expected_revision=1,
                ),
            ),
        )

    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_shot(
            db,
            project,
            storyboard_id,
            AddShotRequest(
                intent="有效候选",
                duration_target_ms=6000,
                duration_range_ms=[4000, 8000],
                candidate_refs=[
                    CandidateRef(asset_id=asset_id, in_ms=0, out_ms=6000)
                ],
                expected_revision=1,
            ),
        ),
    )
    result = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.validate_storyboard(
            db, project, storyboard_id
        ),
    )
    assert result["valid"] is True
    assert any("总目标时长" in warning for warning in result["warnings"])