from __future__ import annotations

from app.editing.mutation_core import MutationCore
from app.models.project import Project
from app.schemas.editing import (
    BeatInput,
    CreateStoryboardRequest,
    TransactionOperation,
)
from app.schemas.plan import PlanApplyRequest, PlanClipSpec, PlanTrackSpec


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
            document.model_copy(deep=True),
        )


def _items(document):
    return [
        item
        for track in document.sequences[0].tracks
        for item in track.items
    ]


def test_core_operations_are_memory_only(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, meta_revision, sequence_revision, document = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    document_path = storage.editing_document_path(project_id)
    before_bytes = document_path.read_bytes()
    change_before = len(editing_service.change_log.all_records(project_id))

    candidate = document.model_copy(deep=True)
    outcome = MutationCore(editing_service, candidate, actor="agent").apply_operations(
        sequence_id,
        [
            TransactionOperation(
                op="add_item",
                payload={
                    "asset_id": asset_id,
                    "source_out_ms": 3000,
                    "link_audio": False,
                },
            )
        ],
    )

    assert len(outcome.created_items) == 1
    assert len(_items(candidate)) == 1
    assert outcome.created_items[0].provenance.created_by == "agent"
    assert outcome.ops

    # The formal document, file, change feed and revisions are untouched.
    with sqlite_factory() as db:
        loaded = editing_service.ensure_document(
            db, db.get(Project, project_id)
        )
    assert loaded.document.meta.revision == meta_revision
    assert loaded.document.sequences[0].revision == sequence_revision
    assert _items(loaded.document) == []
    assert document_path.read_bytes() == before_bytes
    assert len(editing_service.change_log.all_records(project_id)) == change_before
    assert not list(storage.editing_undo_dir(project_id).glob("*.json"))


def test_core_plan_and_storyboard_helpers(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, meta_revision, _, document = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    candidate = document.model_copy(deep=True)
    core = MutationCore(editing_service, candidate, actor="agent")

    storyboard = core.create_storyboard(
        CreateStoryboardRequest(
            name="核心故事板",
            mode="beats",
            target_duration_ms=6000,
            duration_range_ms=[5000, 8000],
            beats=[
                BeatInput(
                    order=1,
                    purpose="开场",
                    duration_range_ms=[4000, 6000],
                    preferred_asset_ids=[asset_id],
                )
            ],
            expected_revision=meta_revision,
        )
    )
    storyboard_id = storyboard.payload["storyboard"]["id"]
    beat_id = storyboard.payload["storyboard"]["beats"][0]["id"]

    plan = core.apply_plan(
        sequence_id,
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
            expected_revision=1,
        ),
    )
    assert plan.created_items[0].beat_id == beat_id
    assert plan.created_items[0].provenance.created_by == "agent"
    assert any(
        item.id == storyboard_id for item in candidate.storyboards
    )
    assert candidate.meta.revision == document.meta.revision