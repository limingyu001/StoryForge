"""Re-cut: apply a new StoryboardRevision to an existing director timeline."""

from __future__ import annotations

from app.agents.director.artifact_store import DirectorArtifactStore
from app.agents.director.checkpoints import editing_root
from app.agents.director.contracts import DirectorPlan
from app.agents.director.revision_contracts import (
    PlanBase,
    RevisionIntent,
    StoryboardRevision,
)
from app.agents.editor.service import EditingAgentService
from app.models.director_job import DirectorJob
from app.models.project import Project
from app.schemas.editing import AddItemRequest
from editing_agent_helpers import make_director_plan


def _store(storage, project_id: str) -> DirectorArtifactStore:
    return DirectorArtifactStore(editing_root(storage.root, project_id))


def _write_plans(storage, project_id: str, plan: DirectorPlan) -> DirectorPlan:
    store = _store(storage, project_id)
    store.write_plan_revision(plan)
    v2 = plan.model_copy(update={"plan_revision": 2, "shots": plan.shots[:2]})
    store.write_plan_revision(v2)
    return v2


def _make_job(db, project_id: str, plan: DirectorPlan) -> None:
    from app.agents.director.contracts import DirectorInput

    inp = DirectorInput(
        job_id=plan.job_id,
        project_id=project_id,
        index={"media": []},
        intent={"raw_text": "重剪测试"},
    )
    db.add(
        DirectorJob(
            id=plan.job_id,
            project_id=project_id,
            status="completed",
            input_hash="hash-recut",
            input_json=inp.model_dump_json(),
            brief_json=plan.brief.model_dump_json(),
            plan_json=plan.model_dump_json(),
        )
    )
    db.commit()


def _artifact(
    project_id: str,
    plan: DirectorPlan,
    *,
    plan_revision: int,
    editing_revision: int,
    revision_id: str,
) -> StoryboardRevision:
    shots = (
        plan.shots
        if plan_revision == plan.plan_revision
        else plan.shots[:2]
    )
    return StoryboardRevision(
        revision_id=revision_id,
        session_id="dsn_recut",
        project_id=project_id,
        base=PlanBase(
            plan_job_id=plan.job_id,
            plan_revision=1,
            editing_revision=editing_revision,
        ),
        plan_revision=plan_revision,
        intent=RevisionIntent(
            raw_text="重剪镜头列表",
            summary="重剪镜头列表",
            category="structure",
            scope="framework",
        ),
        story=plan.story,
        shots=shots,
        affected_shot_keys=[shot.shot_key for shot in shots],
        human_summary="重剪镜头列表",
    )


def _document(sqlite_factory, editing_service, project_id: str):
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        return editing_service.ensure_document(db, project).document


def _service(editing_service, sqlite_factory) -> EditingAgentService:
    return EditingAgentService(
        editing_service=editing_service, session_factory=sqlite_factory
    )


def _first_cut(
    sqlite_factory, storage, editing_service, project_media
):
    project_id, media_id = project_media
    plan = make_director_plan(project_id, media_id)
    v2 = _write_plans(storage, project_id, plan)
    with sqlite_factory() as db:
        _make_job(db, project_id, plan)
        project = db.get(Project, project_id)
        meta = editing_service.ensure_document(db, project).document.meta.revision
    service = _service(editing_service, sqlite_factory)
    first = service.apply(
        _artifact(
            project_id,
            plan,
            plan_revision=1,
            editing_revision=meta,
            revision_id="rev_recut_first",
        ),
        editing_revision=meta,
    )
    assert first.status == "applied", first
    return project_id, plan, v2, first.new_revision


def test_recut_rebuilds_the_timeline_and_updates_the_binding(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, plan, v2, revision = _first_cut(
        sqlite_factory, storage, editing_service, project_media
    )
    service = _service(editing_service, sqlite_factory)
    report = service.apply(
        _artifact(
            project_id,
            plan,
            plan_revision=2,
            editing_revision=revision,
            revision_id="rev_recut_v2",
        ),
        editing_revision=revision,
    )

    assert report.status == "applied", report
    assert report.applied_operations[0].type == "apply_storyboard_revision"
    assert report.shot_list_changed is True
    assert report.shot_list_diff.removed == ["shk_c3"]
    assert report.total_duration_ms == 6000
    assert any("重剪" in warning for warning in report.warnings)
    assert report.deviations

    document = _document(sqlite_factory, editing_service, project_id)
    binding = document.extensions["director"]
    assert binding["plan_revision"] == 2
    assert set(binding["shot_map"]) == {"shk_a1", "shk_b2"}
    item_count = sum(
        len(track.items) for track in document.sequences[0].tracks
    )
    assert item_count == 6


def test_recut_preserves_user_created_items(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, plan, v2, revision = _first_cut(
        sqlite_factory, storage, editing_service, project_media
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
        sequence = document.sequences[0]
        added = editing_service.add_item(
            db,
            project,
            sequence.id,
            AddItemRequest(
                kind="text",
                content="用户备注",
                timeline_start_ms=0,
                duration_ms=1000,
                role="note",
                expected_revision=sequence.revision,
            ),
        )
        user_item_id = added.created_item.id
        meta = added.document.meta.revision

    service = _service(editing_service, sqlite_factory)
    report = service.apply(
        _artifact(
            project_id,
            plan,
            plan_revision=2,
            editing_revision=meta,
            revision_id="rev_recut_keep_user",
        ),
        editing_revision=meta,
    )
    assert report.status == "applied", report

    document = _document(sqlite_factory, editing_service, project_id)
    items = {
        item.id: item
        for track in document.sequences[0].tracks
        for item in track.items
    }
    user_item = items.get(user_item_id)
    assert user_item is not None
    assert user_item.text.content == "用户备注"
    assert user_item.timeline_start_ms == 0


def test_recut_conflicts_on_user_edits_to_director_content(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, plan, v2, revision = _first_cut(
        sqlite_factory, storage, editing_service, project_media
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
        text = next(
            item
            for track in document.sequences[0].tracks
            if track.type == "subtitle"
            for item in track.items
        )
        text.provenance.updated_by = "user"
        editing_service.store.write(document, backup_current=False)
        meta = document.meta.revision

    service = _service(editing_service, sqlite_factory)
    report = service.apply(
        _artifact(
            project_id,
            plan,
            plan_revision=2,
            editing_revision=meta,
            revision_id="rev_recut_user_edit",
        ),
        editing_revision=meta,
    )
    assert report.status == "conflict"
    assert "用户修改" in report.interpreted_as

    document = _document(sqlite_factory, editing_service, project_id)
    assert document.meta.revision == meta
    assert document.extensions["director"]["plan_revision"] == 1


def test_recut_rejects_the_same_plan_revision(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, plan, _v2, revision = _first_cut(
        sqlite_factory, storage, editing_service, project_media
    )
    service = _service(editing_service, sqlite_factory)
    report = service.apply(
        _artifact(
            project_id,
            plan,
            plan_revision=1,
            editing_revision=revision,
            revision_id="rev_recut_same",
        ),
        editing_revision=revision,
    )
    assert report.status == "rejected"
    assert "没有变化" in report.interpreted_as


def test_recut_dry_run_does_not_write(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, plan, _v2, revision = _first_cut(
        sqlite_factory, storage, editing_service, project_media
    )
    service = _service(editing_service, sqlite_factory)
    preview = service.dry_run(
        _artifact(
            project_id,
            plan,
            plan_revision=2,
            editing_revision=revision,
            revision_id="rev_recut_dry",
        ),
        editing_revision=revision,
    )
    assert preview.shot_list_changed is True
    assert preview.shot_list_diff.removed == ["shk_c3"]
    assert preview.estimated_changes[0]["kind"] == "recut"
    assert preview.total_duration_ms == 6000

    document = _document(sqlite_factory, editing_service, project_id)
    assert document.meta.revision == revision
    assert document.extensions["director"]["plan_revision"] == 1