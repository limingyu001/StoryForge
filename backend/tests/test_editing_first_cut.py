"""Phase D: StoryboardRevision -> first cut on the editing workbench."""

from __future__ import annotations

from app.agents.director.artifact_store import DirectorArtifactStore
from app.agents.director.checkpoints import editing_root
from app.agents.director.contracts import DirectorPlan
from app.agents.director.revision_contracts import (
    ApplyPolicy,
    PlanBase,
    RevisionIntent,
    StoryboardRevision,
)
from app.agents.editor.service import EditingAgentService
from app.models.director_job import DirectorJob
from app.models.project import Project
from editing_agent_helpers import make_director_plan
from editing_helpers import make_item


def _write_plans(storage, project_id: str, plan: DirectorPlan) -> DirectorPlan:
    store = DirectorArtifactStore(editing_root(storage.root, project_id))
    store.write_plan_revision(plan)
    revised = plan.model_copy(update={"plan_revision": 2})
    store.write_plan_revision(revised)
    return revised


def _make_job(db, project_id: str, plan: DirectorPlan) -> None:
    db.add(
        DirectorJob(
            id=plan.job_id,
            project_id=project_id,
            status="completed",
            input_hash="hash-first-cut",
            input_json="{}",
            brief_json=plan.brief.model_dump_json(),
            plan_json=plan.model_dump_json(),
        )
    )
    db.commit()


def _artifact(
    project_id: str,
    plan: DirectorPlan,
    *,
    plan_revision: int | None = 2,
    editing_revision: int = 0,
    policy: ApplyPolicy | None = None,
    revision_id: str = "rev_firstcut",
) -> StoryboardRevision:
    return StoryboardRevision(
        revision_id=revision_id,
        session_id="dsn_firstcut",
        project_id=project_id,
        base=PlanBase(
            plan_job_id=plan.job_id,
            plan_revision=1,
            editing_revision=editing_revision,
        ),
        plan_revision=plan_revision,
        intent=RevisionIntent(
            raw_text="按这个镜头表铺首剪",
            summary="铺设首剪",
            category="structure",
            scope="framework",
        ),
        story=plan.story,
        shots=plan.shots,
        affected_shot_keys=[shot.shot_key for shot in plan.shots],
        apply=policy or ApplyPolicy(),
        human_summary="铺设首剪",
    )


def _prepare(
    sqlite_factory, storage, editing_service, project_media
):
    project_id, media_id = project_media
    plan = make_director_plan(project_id, media_id)
    revised = _write_plans(storage, project_id, plan)
    with sqlite_factory() as db:
        _make_job(db, project_id, plan)
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
        meta_revision = document.meta.revision
    return project_id, plan, revised, meta_revision


def _document(sqlite_factory, editing_service, project_id: str):
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        return editing_service.ensure_document(db, project).document


def _service(editing_service, sqlite_factory) -> EditingAgentService:
    return EditingAgentService(
        editing_service=editing_service,
        session_factory=sqlite_factory,
    )


def test_storyboard_revision_lays_the_first_cut(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, plan, revised, meta_revision = _prepare(
        sqlite_factory, storage, editing_service, project_media
    )
    service = _service(editing_service, sqlite_factory)
    report = service.apply(
        _artifact(project_id, plan, editing_revision=meta_revision),
        editing_revision=meta_revision,
    )

    assert report.status == "applied", report
    assert report.shot_list_changed is True
    assert report.applied_operations[0].type == "assemble_first_cut"
    assert set(report.shot_list_diff.added) == {
        "shk_a1",
        "shk_b2",
        "shk_c3",
    }
    assert report.total_duration_ms == 9000
    assert report.new_revision == meta_revision + 1

    document = _document(sqlite_factory, editing_service, project_id)
    binding = document.extensions["director"]
    assert binding["plan_job_id"] == plan.job_id
    assert binding["plan_revision"] == revised.plan_revision
    assert set(binding["shot_map"]) == {"shk_a1", "shk_b2", "shk_c3"}
    item_count = sum(
        len(track.items) for track in document.sequences[0].tracks
    )
    assert item_count == 9


def test_first_cut_dry_run_does_not_write(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, plan, _revised, meta_revision = _prepare(
        sqlite_factory, storage, editing_service, project_media
    )
    service = _service(editing_service, sqlite_factory)
    preview = service.dry_run(
        _artifact(project_id, plan, editing_revision=meta_revision),
        editing_revision=meta_revision,
    )

    assert preview.shot_list_changed is True
    assert preview.shot_list_diff.added
    assert preview.estimated_changes[0]["kind"] == "first_cut"
    assert preview.total_duration_ms == 9000

    document = _document(sqlite_factory, editing_service, project_id)
    assert document.meta.revision == meta_revision
    assert all(
        not track.items for track in document.sequences[0].tracks
    )


def test_first_cut_rejects_a_non_empty_timeline(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, plan, _revised, meta_revision = _prepare(
        sqlite_factory, storage, editing_service, project_media
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
        asset_id = document.assets.items[0].id
        document.sequences[0].tracks[0].items.append(
            make_item(item_id="itm_" + "a" * 12, asset_id=asset_id)
        )
        editing_service.store.write(document, backup_current=False)
        meta_revision = document.meta.revision

    service = _service(editing_service, sqlite_factory)
    report = service.apply(
        _artifact(project_id, plan, editing_revision=meta_revision),
        editing_revision=meta_revision,
    )
    assert report.status == "conflict"
    assert "首剪只允许在空时间线" in report.interpreted_as

    document = _document(sqlite_factory, editing_service, project_id)
    assert document.meta.revision == meta_revision


def test_second_storyboard_revision_recuts_the_timeline(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    from app.agents.director.artifact_store import DirectorArtifactStore
    from app.agents.director.checkpoints import editing_root

    project_id, plan, _revised, meta_revision = _prepare(
        sqlite_factory, storage, editing_service, project_media
    )
    service = _service(editing_service, sqlite_factory)
    first = service.apply(
        _artifact(project_id, plan, editing_revision=meta_revision),
        editing_revision=meta_revision,
    )
    assert first.status == "applied"

    # A new plan revision with one shot removed is a re-cut, not a first cut.
    store = DirectorArtifactStore(editing_root(storage.root, project_id))
    v3 = plan.model_copy(
        update={"plan_revision": 3, "shots": plan.shots[:2]}
    )
    store.write_plan_revision(v3)

    revision = first.new_revision
    second = service.apply(
        _artifact(
            project_id,
            plan,
            editing_revision=revision,
            plan_revision=3,
            revision_id="rev_firstcut_2",
        ),
        editing_revision=revision,
    )
    assert second.status == "applied", second
    assert second.shot_list_changed is True
    assert second.shot_list_diff.removed == ["shk_c3"]

    document = _document(sqlite_factory, editing_service, project_id)
    assert document.extensions["director"]["plan_revision"] == 3
    assert set(document.extensions["director"]["shot_map"]) == {
        "shk_a1",
        "shk_b2",
    }


def test_missing_plan_revision_is_rejected_without_writing(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, plan, _revised, meta_revision = _prepare(
        sqlite_factory, storage, editing_service, project_media
    )
    service = _service(editing_service, sqlite_factory)
    report = service.apply(
        _artifact(
            project_id, plan, plan_revision=None, editing_revision=meta_revision
        ),
        editing_revision=meta_revision,
    )
    assert report.status == "rejected"
    assert "PLAN_REVISION_UNRESOLVED" in report.interpreted_as

    document = _document(sqlite_factory, editing_service, project_id)
    assert document.meta.revision == meta_revision


def test_unresolvable_plan_file_is_rejected(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, plan, _revised, meta_revision = _prepare(
        sqlite_factory, storage, editing_service, project_media
    )
    service = _service(editing_service, sqlite_factory)
    report = service.apply(
        _artifact(
            project_id, plan, plan_revision=99, editing_revision=meta_revision
        ),
        editing_revision=meta_revision,
    )
    assert report.status == "rejected"
    document = _document(sqlite_factory, editing_service, project_id)
    assert document.meta.revision == meta_revision


def test_best_effort_storyboard_policy_is_unsupported(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, plan, _revised, meta_revision = _prepare(
        sqlite_factory, storage, editing_service, project_media
    )
    service = _service(editing_service, sqlite_factory)
    report = service.apply(
        _artifact(
            project_id,
            plan,
            editing_revision=meta_revision,
            policy=ApplyPolicy(mode="best_effort"),
        ),
        editing_revision=meta_revision,
    )
    assert report.status == "unsupported"
    document = _document(sqlite_factory, editing_service, project_id)
    assert document.meta.revision == meta_revision


def test_first_cut_retry_replays_instead_of_relaying(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, plan, _revised, meta_revision = _prepare(
        sqlite_factory, storage, editing_service, project_media
    )
    service = _service(editing_service, sqlite_factory)
    artifact = _artifact(project_id, plan, editing_revision=meta_revision)

    first = service.apply(artifact, editing_revision=meta_revision)
    assert first.status == "applied"
    after_first = _document(sqlite_factory, editing_service, project_id)
    first_items = sum(
        len(track.items) for track in after_first.sequences[0].tracks
    )

    replay = service.apply(artifact, editing_revision=meta_revision)
    assert replay.status == "applied"
    assert replay.new_revision == first.new_revision
    after_replay = _document(sqlite_factory, editing_service, project_id)
    assert (
        sum(len(track.items) for track in after_replay.sequences[0].tracks)
        == first_items
    )