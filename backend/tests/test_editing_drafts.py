from __future__ import annotations

import pytest

from app.core.exceptions import (
    EditingDraftBusyError,
    EditingDraftConflictError,
    EditingDraftNotFoundError,
    EditingNotFoundError,
    EditingValidationError,
)
from app.models.project import Project
from app.schemas.editing import (
    AddItemRequest,
    BeatInput,
    CreateStoryboardRequest,
    TransactionOperation,
)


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


def _add_operation(asset_id: str, out_ms: int = 3000) -> TransactionOperation:
    return TransactionOperation(
        op="add_item",
        payload={
            "asset_id": asset_id,
            "source_out_ms": out_ms,
            "link_audio": False,
        },
    )


def _items(document):
    return [
        item
        for track in document.sequences[0].tracks
        for item in track.items
    ]


def test_draft_steps_only_advance_draft_revision(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, _, meta_revision, _ = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        draft = editing_service.create_draft(db, project)

    change_count = len(editing_service.change_log.all_records(project_id))
    result = editing_service.apply_draft_operations(
        project_id, draft.draft_id, [_add_operation(asset_id)]
    )
    assert result.draft_revision == 1
    item_id = result.created_items[0].id
    assert any(item.id == item_id for item in _items(draft.document))

    with sqlite_factory() as db:
        loaded = editing_service.ensure_document(
            db, db.get(Project, project_id)
        )
    assert loaded.document.meta.revision == meta_revision
    assert _items(loaded.document) == []
    assert not list(storage.editing_undo_dir(project_id).glob("*.json"))
    assert len(editing_service.change_log.all_records(project_id)) == change_count


def test_commit_creates_one_revision_and_one_undo_point(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, meta_revision, sequence_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    change_before = len(editing_service.change_log.all_records(project_id))
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        draft = editing_service.create_draft(db, project)
        step = editing_service.apply_draft_operations(
            project_id, draft.draft_id, [_add_operation(asset_id)]
        )
        item_id = step.created_items[0].id
        commit = editing_service.commit_draft(
            db,
            project,
            draft.draft_id,
            stage="first_cut",
            turn_id="turn_test",
        )

    assert commit.committed is True
    assert commit.revision == meta_revision + 1
    assert commit.sequence_revision == sequence_revision + 1
    assert item_id in commit.changed_item_ids
    assert len(list(storage.editing_undo_dir(project_id).glob("*.json"))) == 1
    assert len(editing_service.change_log.all_records(project_id)) == change_before + 1

    with sqlite_factory() as db:
        loaded = editing_service.ensure_document(
            db, db.get(Project, project_id)
        )
    assert loaded.document.meta.revision == meta_revision + 1
    assert loaded.document.sequences[0].revision == sequence_revision + 1
    assert [item.id for item in _items(loaded.document)] == [item_id]
    assert loaded.document.meta.last_write is not None
    assert loaded.document.meta.last_write.actor == "agent"
    assert (
        loaded.document.meta.last_write.idempotency_key
        == "checkpoint:turn_test:first_cut"
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        restored, _ = editing_service.undo(db, project)
    assert _items(restored) == []


def test_second_checkpoint_and_undo(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, _, meta_revision, sequence_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        draft = editing_service.create_draft(db, project)
        editing_service.apply_draft_operations(
            project_id, draft.draft_id, [_add_operation(asset_id)]
        )
        first = editing_service.commit_draft(
            db, project, draft.draft_id, stage="first_cut"
        )
        editing_service.apply_draft_operations(
            project_id,
            draft.draft_id,
            [_add_operation(asset_id, out_ms=2000)],
        )
        second = editing_service.commit_draft(
            db, project, draft.draft_id, stage="fine_cut"
        )
    assert first.revision == meta_revision + 1
    assert second.revision == meta_revision + 2
    assert second.sequence_revision == sequence_revision + 2
    assert len(list(storage.editing_undo_dir(project_id).glob("*.json"))) == 2

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        restored, _ = editing_service.undo(db, project)
    # Undo returns to the first checkpoint, which has exactly one item.
    assert len(_items(restored)) == 1


def test_empty_checkpoint_does_not_write(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    _, _, meta_revision, _ = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    change_before = len(editing_service.change_log.all_records(project_id))
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        draft = editing_service.create_draft(db, project)
        commit = editing_service.commit_draft(
            db, project, draft.draft_id, stage="first_cut"
        )
    assert commit.committed is False
    assert commit.revision == meta_revision
    assert not list(storage.editing_undo_dir(project_id).glob("*.json"))
    assert len(editing_service.change_log.all_records(project_id)) == change_before


def test_commit_is_idempotent(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, _, meta_revision, _ = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        draft = editing_service.create_draft(db, project)
        editing_service.apply_draft_operations(
            project_id, draft.draft_id, [_add_operation(asset_id)]
        )
        first = editing_service.commit_draft(
            db,
            project,
            draft.draft_id,
            stage="first_cut",
            turn_id="turn_idem",
        )
        replay = editing_service.commit_draft(
            db,
            project,
            draft.draft_id,
            stage="first_cut",
            turn_id="turn_idem",
        )
    assert first.committed is True
    assert replay.committed is False
    assert replay.idempotent_replay is True
    assert replay.revision == meta_revision + 1
    assert len(list(storage.editing_undo_dir(project_id).glob("*.json"))) == 1


def test_conflict_when_formal_document_changed(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, meta_revision, sequence_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        draft = editing_service.create_draft(db, project)
        editing_service.apply_draft_operations(
            project_id, draft.draft_id, [_add_operation(asset_id)]
        )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_out_ms=1000,
                link_audio=False,
                expected_revision=sequence_revision,
            ),
        )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        with pytest.raises(EditingDraftConflictError):
            editing_service.commit_draft(
                db, project, draft.draft_id, stage="first_cut"
            )
        loaded = editing_service.ensure_document(db, project)
    assert loaded.document.meta.revision == meta_revision + 1
    assert len(_items(loaded.document)) == 1
    # The draft is not discarded by a conflict.
    assert editing_service.get_draft(project_id, draft.draft_id).draft_revision == 1


def test_failed_draft_step_leaves_draft_unchanged(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    _, _, _, _ = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        draft = editing_service.create_draft(db, project)

    with pytest.raises(EditingNotFoundError):
        editing_service.apply_draft_operations(
            project_id,
            draft.draft_id,
            [_add_operation("ast_" + "f" * 12)],
        )
    assert draft.draft_revision == 0
    assert _items(draft.document) == []


def test_commit_validation_failure_keeps_formal_document(
    sqlite_factory, storage, project_media, analysis_run, editing_service, monkeypatch
) -> None:
    project_id, _ = project_media
    asset_id, _, meta_revision, _ = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        draft = editing_service.create_draft(db, project)
        editing_service.apply_draft_operations(
            project_id, draft.draft_id, [_add_operation(asset_id)]
        )

    def boom(*args, **kwargs):
        raise EditingValidationError(["checkpoint validation failed"])

    monkeypatch.setattr("app.editing.drafts.validate_document", boom)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        with pytest.raises(EditingValidationError):
            editing_service.commit_draft(
                db, project, draft.draft_id, stage="first_cut"
            )
    with sqlite_factory() as db:
        loaded = editing_service.ensure_document(
            db, db.get(Project, project_id)
        )
    assert loaded.document.meta.revision == meta_revision
    assert _items(loaded.document) == []


def test_one_active_draft_per_project(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    _bootstrap(editing_service, sqlite_factory, project_id)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        draft = editing_service.create_draft(db, project)
        with pytest.raises(EditingDraftBusyError):
            editing_service.create_draft(db, project)
        editing_service.discard_draft(project_id, draft.draft_id)
        with pytest.raises(EditingDraftNotFoundError):
            editing_service.get_draft(project_id, draft.draft_id)
        editing_service.create_draft(db, project)


def test_beat_storyboard_draft_commit(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, _, meta_revision, sequence_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        draft = editing_service.create_draft(db, project)
        step = editing_service.create_draft_storyboard(
            project_id,
            draft.draft_id,
            # expected_revision is irrelevant for a draft mutation; the same
            # DTO is used so the director can reuse it later.
            CreateStoryboardRequest(
                name="草稿故事板",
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
            ),
        )
        storyboard_id = step.payload["storyboard"]["id"]
        commit = editing_service.commit_draft(
            db, project, draft.draft_id, stage="first_cut"
        )

    assert commit.committed is True
    assert commit.storyboard_revision == 1
    assert commit.revision == meta_revision + 1
    with sqlite_factory() as db:
        loaded = editing_service.ensure_document(
            db, db.get(Project, project_id)
        )
    assert loaded.document.sequences[0].revision == sequence_revision
    storyboard = next(
        item for item in loaded.document.storyboards if item.id == storyboard_id
    )
    assert storyboard.mode == "beats"
    assert storyboard.revision == 1
    assert storyboard.beats[0].preferred_asset_ids == [asset_id]


def test_draft_api_reads_and_discard(
    api_client, sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    # Bootstrap the formal document through the same storage the API uses.
    full = api_client.get(f"/api/projects/{project_id}/editing")
    assert full.status_code == 200, full.text
    asset_id = full.json()["assets"][0]["id"]
    sequence_id = full.json()["sequences"][0]["id"]

    service = api_client.editing_service
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        draft = service.create_draft(db, project)
    step = service.apply_draft_operations(
        project_id, draft.draft_id, [_add_operation(asset_id)]
    )
    item_id = step.created_items[0].id

    brief = api_client.get(
        f"/api/projects/{project_id}/agent/drafts/{draft.draft_id}/brief"
    )
    assert brief.status_code == 200, brief.text
    assert brief.json()["draft_revision"] == 1

    timeline = api_client.get(
        f"/api/projects/{project_id}/agent/drafts/{draft.draft_id}/timeline"
    )
    assert timeline.status_code == 200, timeline.text
    payload = timeline.json()
    assert payload["draft_revision"] == 1
    assert payload["tracks"][0]["items"][0]["id"] == item_id

    editing_timeline = api_client.get(
        f"/api/projects/{project_id}/editing/sequences/{sequence_id}/timeline",
        params={"draft_id": draft.draft_id},
    )
    assert editing_timeline.status_code == 200, editing_timeline.text
    assert editing_timeline.json()["draft_revision"] == 1

    formal_timeline = api_client.get(
        f"/api/projects/{project_id}/editing/sequences/{sequence_id}/timeline"
    )
    assert formal_timeline.status_code == 200, formal_timeline.text
    assert formal_timeline.json()["total"] == 0

    discarded = api_client.post(
        f"/api/projects/{project_id}/agent/drafts/{draft.draft_id}/discard"
    )
    assert discarded.status_code == 200, discarded.text
    missing = api_client.get(
        f"/api/projects/{project_id}/agent/drafts/{draft.draft_id}/timeline"
    )
    assert missing.status_code == 404


def test_keep_draft_applies_unvalidated_draft_and_records_undo(
    sqlite_factory, storage, project_media, analysis_run, editing_service, monkeypatch
) -> None:
    project_id, _ = project_media
    asset_id, _, meta_revision, _ = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        draft = editing_service.create_draft(db, project)
        editing_service.apply_draft_operations(
            project_id, draft.draft_id, [_add_operation(asset_id)]
        )

    def boom(*args, **kwargs):
        raise EditingValidationError(["校验未通过：示例问题"])

    monkeypatch.setattr("app.editing.drafts.validate_document", boom)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        commit = editing_service.keep_draft(db, project, draft.draft_id)
        loaded = editing_service.ensure_document(db, project)
    assert commit.committed is True
    assert commit.revision == meta_revision + 1
    assert commit.issues == ["校验未通过：示例问题"]
    assert len(_items(loaded.document)) == 1
    assert loaded.document.meta.last_write.actor == "user"
    assert loaded.document.meta.last_write.result["operation"] == "keep_draft"
    assert list(storage.editing_undo_dir(project_id).glob("*.json"))


def test_keep_draft_still_rejects_revision_conflict(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, _, sequence_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        draft = editing_service.create_draft(db, project)
        editing_service.apply_draft_operations(
            project_id, draft.draft_id, [_add_operation(asset_id)]
        )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_out_ms=1000,
                link_audio=False,
                expected_revision=sequence_revision,
            ),
        )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        with pytest.raises(EditingDraftConflictError):
            editing_service.keep_draft(db, project, draft.draft_id)
    assert editing_service.get_draft(project_id, draft.draft_id).draft_revision == 1


def test_draft_api_keep_applies_draft_and_clears_session(
    api_client, sqlite_factory, project_media, analysis_run
) -> None:
    from app.agent.models import DirectorSession
    from app.agent.store import AgentStore

    project_id, _ = project_media
    full = api_client.get(f"/api/projects/{project_id}/editing")
    assert full.status_code == 200, full.text
    asset_id = full.json()["assets"][0]["id"]
    sequence_id = full.json()["sequences"][0]["id"]

    base = f"/api/projects/{project_id}/agent"
    session_response = api_client.post(f"{base}/sessions")
    assert session_response.status_code == 200, session_response.text
    session_id = session_response.json()["session_id"]

    service = api_client.editing_service
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        draft = service.create_draft(db, project, session_id=session_id)
    step = service.apply_draft_operations(
        project_id, draft.draft_id, [_add_operation(asset_id)]
    )
    item_id = step.created_items[0].id
    with sqlite_factory() as db:
        session = db.get(DirectorSession, session_id)
        AgentStore().update_session_state(
            db, session, active_draft_id=draft.draft_id
        )

    kept = api_client.post(f"{base}/drafts/{draft.draft_id}/keep")
    assert kept.status_code == 200, kept.text
    payload = kept.json()
    assert payload["kept"] is True
    assert payload["committed"] is True
    assert payload["issues"] == []

    timeline = api_client.get(
        f"/api/projects/{project_id}/editing/sequences/{sequence_id}/timeline"
    )
    assert timeline.status_code == 200, timeline.text
    items = [
        item
        for track in timeline.json()["tracks"]
        for item in track["items"]
    ]
    assert any(item["id"] == item_id for item in items)
    assert (
        api_client.get(f"{base}/drafts/{draft.draft_id}/timeline").status_code
        == 404
    )
    session_after = api_client.get(f"{base}/sessions/{session_id}")
    assert session_after.status_code == 200
    assert session_after.json()["active_draft_id"] is None