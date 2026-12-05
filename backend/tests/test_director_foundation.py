"""Milestone 0: stable shot keys, editing digests, artifact storage and
side-effect-free reads."""

from __future__ import annotations

import json

import pytest

from app.agents.director.artifact_store import DirectorArtifactStore
from app.agents.director.contracts import (
    Brief,
    DirectorPlan,
    EvidenceRefs,
    Shot,
    Source,
    Story,
)
from app.agents.director.editing_view import EditingView
from app.core.exceptions import StorageError
from app.models.project import Project
from editing_helpers import ITEM_ID, MEDIA_ID, make_document, make_item

PROJECT_ID = "project_" + "a" * 12
JOB_ID = "job_abc123def456"


def _plan(*, shot_keys: list[str] | None = None, job_id: str = JOB_ID) -> DirectorPlan:
    keys = shot_keys or [""]
    return DirectorPlan(
        job_id=job_id,
        project_id=PROJECT_ID,
        brief=Brief(),
        story=Story(),
        shots=[
            Shot(
                shot_id=f"shot_{index:04d}",
                shot_key=key,
                act_id="act_1",
                source=Source(media_id=MEDIA_ID, in_ms=0, out_ms=3000),
                role="build",
                evidence_refs=EvidenceRefs(scene_ids=["media:scene_0001"]),
            )
            for index, key in enumerate(keys, start=1)
        ],
    )


def test_plan_backfills_stable_shot_keys() -> None:
    plan = _plan()
    key = plan.shots[0].shot_key
    assert key.startswith("shk_")

    payload = plan.model_dump(mode="json")
    payload["shots"][0]["shot_key"] = ""
    reparsed = DirectorPlan.model_validate(payload)
    assert reparsed.shots[0].shot_key == key


def test_duplicate_content_shots_get_distinct_keys() -> None:
    plan = _plan(shot_keys=["", ""])
    first, second = (shot.shot_key for shot in plan.shots)
    assert first != second
    assert second.startswith(first)


def test_editing_view_uses_binding_and_marks_user_edits() -> None:
    document = make_document(items=[make_item()]).model_dump(mode="json")
    document["extensions"] = {
        "director": {
            "session_id": "dsn_abc123def456",
            "plan_job_id": JOB_ID,
            "plan_revision": 1,
            "shot_map": {
                "shk_test": {
                    "storyboard_shot_id": "sht_" + "9" * 12,
                    "clip_item_ids": [ITEM_ID],
                    "status": "landed",
                }
            },
        }
    }
    plan = _plan(shot_keys=["shk_test"])

    view = EditingView.from_context(document, plan)

    assert view.binding_ready is True
    shot = view.find_shot("shk_test")
    assert shot is not None
    assert shot.status == "landed"
    assert shot.actual_duration_ms == 6000
    assert shot.user_modified is True
    assert view.total_duration_ms == 6000


def test_editing_view_without_binding_is_unbound() -> None:
    document = make_document(items=[make_item()]).model_dump(mode="json")
    plan = _plan(shot_keys=["shk_test"])

    view = EditingView.from_context(document, plan)

    assert view.binding_ready is False
    shot = view.find_shot("shk_test")
    assert shot is not None
    assert shot.status == "unbound"
    assert view.warnings


def test_artifact_store_roundtrip_and_path_safety(tmp_path) -> None:
    store = DirectorArtifactStore(tmp_path)
    first = _plan(job_id=JOB_ID)
    path = store.write_plan_revision(first)
    assert path.is_file()
    assert store.next_plan_revision(JOB_ID) == 2
    assert store.read_plan_revision(JOB_ID, 1) is not None

    second = first.model_copy(deep=True)
    second.plan_revision = 2
    second.revision_reason = "测试修订"
    store.write_plan_revision(second)
    assert store.list_plan_revisions(JOB_ID) == [1, 2]

    current = store.write_current_plan(second)
    payload = json.loads(current.read_text(encoding="utf-8"))
    assert payload["plan_revision"] == 2

    with pytest.raises(StorageError):
        store.read_plan_revision("../escape", 1)
    with pytest.raises(StorageError):
        store.write_instruction("../escape", {})


def test_read_document_for_view_does_not_bootstrap(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    path = storage.editing_document_path(project_id)
    assert not path.exists()

    assert editing_service.read_document_for_view(project_id) is None
    assert not path.exists()

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        revision = loaded.document.meta.revision

    document = editing_service.read_document_for_view(project_id)
    assert document is not None
    assert document.meta.revision == revision
    assert path.exists()


def test_restore_preserves_binding_when_snapshot_lacks_it(editing_service) -> None:
    current = make_document()
    current.extensions["director"] = {
        "session_id": "dsn_abc123def456",
        "plan_job_id": JOB_ID,
        "plan_revision": 2,
        "applied_detail_instruction_ids": ["ins_current"],
    }
    snapshot = make_document()

    restored = editing_service._merge_restored(current, snapshot)

    binding = restored.extensions["director"]
    assert binding["session_id"] == "dsn_abc123def456"
    assert binding["plan_job_id"] == JOB_ID
    assert binding["needs_reconcile"] is True
    assert binding["applied_detail_instruction_ids"] == []


def test_restore_uses_snapshot_binding_list_when_present(editing_service) -> None:
    current = make_document()
    current.extensions["director"] = {
        "session_id": "dsn_abc123def456",
        "plan_job_id": JOB_ID,
        "plan_revision": 3,
        "applied_detail_instruction_ids": ["ins_current"],
    }
    snapshot = make_document()
    snapshot.extensions["director"] = {
        "session_id": "dsn_abc123def456",
        "plan_job_id": JOB_ID,
        "plan_revision": 1,
        "applied_detail_instruction_ids": ["ins_old"],
    }

    restored = editing_service._merge_restored(current, snapshot)

    binding = restored.extensions["director"]
    assert binding["plan_revision"] == 1
    assert binding["applied_detail_instruction_ids"] == ["ins_old"]