from __future__ import annotations

import pytest

from app.core.exceptions import EditingNotFoundError, EditingValidationError
from app.models.project import Project
from app.schemas.editing import (
    AddItemRequest,
    BeatInput,
    CreateStoryboardRequest,
    UpdateStoryboardRequest,
)
from app.schemas.plan import PlanApplyRequest, PlanClipSpec, PlanTrackSpec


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


def _beats(asset_id: str) -> list[BeatInput]:
    return [
        BeatInput(
            order=1,
            purpose="建立地点",
            narrative_role="hook",
            duration_target_ms=5000,
            duration_range_ms=[4000, 6000],
            preferred_asset_ids=[asset_id],
            must_include=["开场"],
        ),
        BeatInput(
            order=2,
            purpose="发展",
            narrative_role="build",
            duration_target_ms=6000,
            duration_range_ms=[5000, 8000],
            must_avoid=["logo"],
        ),
    ]


def _create_beat_storyboard(
    editing_service, sqlite_factory, project_id, asset_id, meta_revision
):
    return _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.create_storyboard(
            db,
            project,
            CreateStoryboardRequest(
                name="beat 故事板",
                mode="beats",
                brief="两个段落",
                target_duration_ms=11000,
                duration_range_ms=[10000, 15000],
                beats=_beats(asset_id),
                expected_revision=meta_revision,
            ),
        ),
    )


def test_beat_storyboard_and_reconcile(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, meta_revision, sequence_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    created = _create_beat_storyboard(
        editing_service,
        sqlite_factory,
        project_id,
        asset_id,
        meta_revision,
    )
    storyboard = created.payload
    assert storyboard["mode"] == "beats"
    assert [beat["order"] for beat in storyboard["beats"]] == [1, 2]
    assert storyboard["beats"][0]["id"].startswith("bt_")
    assert storyboard["shots"] == []
    beat_id = storyboard["beats"][0]["id"]

    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_out_ms=5000,
                timeline_start_ms=0,
                link_audio=False,
                beat_id=beat_id,
                expected_revision=sequence_revision,
            ),
        ),
    )
    item = added.created_items[0]
    assert item.beat_id == beat_id
    assert added.sequence is not None

    reconciled = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.reconcile_sequence(
            db, project, sequence_id
        ),
    )
    assert reconciled["mode"] == "beats"
    assert reconciled["shots"] == []
    by_id = {beat["beat_id"]: beat for beat in reconciled["beats"]}
    assert by_id[beat_id]["status"] == "landed"
    assert by_id[beat_id]["actual_duration_ms"] == 5000
    assert item.id in by_id[beat_id]["item_ids"]
    missing = [beat for beat in reconciled["beats"] if beat["status"] == "missing"]
    assert len(missing) == 1


def test_missing_beat_reference_is_rejected(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, _, sequence_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    with pytest.raises(EditingNotFoundError) as excinfo:
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.add_item(
                db,
                project,
                sequence_id,
                AddItemRequest(
                    asset_id=asset_id,
                    source_out_ms=3000,
                    link_audio=False,
                    beat_id="bt_" + "1" * 12,
                    expected_revision=sequence_revision,
                ),
            ),
        )
    assert excinfo.value.code == "EDITING_BEAT_NOT_FOUND"


def test_infeasible_beat_storyboard_is_rejected(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, _, meta_revision, _ = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    with pytest.raises(EditingValidationError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.create_storyboard(
                db,
                project,
                CreateStoryboardRequest(
                    name="不可行",
                    mode="beats",
                    target_duration_ms=8000,
                    duration_range_ms=[8000, 9000],
                    beats=[
                        BeatInput(
                            order=1,
                            purpose="太长",
                            duration_range_ms=[7000, 8000],
                        ),
                        BeatInput(
                            order=2,
                            purpose="也长",
                            duration_range_ms=[7000, 8000],
                        ),
                    ],
                    expected_revision=meta_revision,
                ),
            ),
        )


def test_plan_apply_sets_beat_id(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, meta_revision, sequence_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    created = _create_beat_storyboard(
        editing_service,
        sqlite_factory,
        project_id,
        asset_id,
        meta_revision,
    )
    beat_id = created.payload["beats"][0]["id"]

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = editing_service.apply_plan(
            db,
            project,
            PlanApplyRequest(
                sequence_id=sequence_id,
                mode="replace",
                tracks=[PlanTrackSpec(key="v", type="video")],
                clips=[
                    PlanClipSpec(
                        local_id="c1",
                        track="v",
                        timeline_start_ms=0,
                        asset_id=asset_id,
                        source_in_ms=0,
                        source_out_ms=5000,
                        beat_id=beat_id,
                    )
                ],
                expected_revision=sequence_revision,
            ),
        )
    assert result.created_items[0].beat_id == beat_id


def test_director_binding_beat_map(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, meta_revision, sequence_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    created = _create_beat_storyboard(
        editing_service,
        sqlite_factory,
        project_id,
        asset_id,
        meta_revision,
    )
    storyboard_id = created.payload["id"]
    beat_id = created.payload["beats"][0]["id"]
    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_out_ms=5000,
                link_audio=False,
                beat_id=beat_id,
                expected_revision=sequence_revision,
            ),
        ),
    )
    item_id = added.created_items[0].id

    binding = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.write_director_binding(
            db,
            project,
            {
                "beat_map": {
                    beat_id: {
                        "storyboard_id": storyboard_id,
                        "beat_id": beat_id,
                        "item_ids": [item_id],
                        "status": "landed",
                    }
                }
            },
            expected_revision=added.document.meta.revision,
        ),
    )
    assert binding.payload["binding"]["beat_map"][beat_id]["item_ids"] == [
        item_id
    ]
    assert binding.document.extensions["director"]["beat_map"][beat_id][
        "beat_id"
    ] == beat_id


def test_removing_referenced_beat_is_rejected(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, meta_revision, sequence_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    created = _create_beat_storyboard(
        editing_service,
        sqlite_factory,
        project_id,
        asset_id,
        meta_revision,
    )
    storyboard_id = created.payload["id"]
    first_beat = created.payload["beats"][0]
    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_out_ms=5000,
                link_audio=False,
                beat_id=first_beat["id"],
                expected_revision=sequence_revision,
            ),
        ),
    )
    with pytest.raises(EditingValidationError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.update_storyboard(
                db,
                project,
                storyboard_id,
                UpdateStoryboardRequest(
                    beats=[
                        BeatInput(
                            id=created.payload["beats"][1]["id"],
                            order=1,
                            purpose="只剩第二段",
                            duration_range_ms=[4000, 6000],
                        )
                    ],
                    expected_revision=created.payload["revision"],
                ),
            ),
        )