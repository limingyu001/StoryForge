from __future__ import annotations

import json

from app.models.project import Project


def _editing_url(project_id: str) -> str:
    return f"/api/projects/{project_id}/editing"


def _status(sqlite_factory, project_id: str) -> str:
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        assert project is not None
        return project.status


def test_get_creates_document_and_hides_server_paths(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    response = api_client.get(_editing_url(project_id))
    assert response.status_code == 200

    payload = response.json()
    assert payload["project_id"] == project_id
    assert payload["revision"] == 1
    assert len(payload["assets"]) == 1
    assert payload["assets"][0]["duration_ms"] == 60000
    assert payload["assets"][0]["analysis_status"] == "ready"
    assert payload["assets"][0]["availability"] == "online"
    assert len(payload["sequences"]) == 1
    assert [track["name"] for track in payload["sequences"][0]["tracks"]] == [
        "V1",
        "A1",
        "S1",
    ]

    serialized = json.dumps(payload, ensure_ascii=False)
    assert "relative_path" not in serialized
    assert "provenance" not in serialized
    assert "last_write" not in serialized


def test_mutation_happy_path(api_client, project_media, analysis_run, sqlite_factory) -> None:
    project_id, _ = project_media
    initial = api_client.get(_editing_url(project_id)).json()
    asset_id = initial["assets"][0]["id"]
    sequence_id = initial["sequences"][0]["id"]
    base = f"{_editing_url(project_id)}/sequences/{sequence_id}/items"

    added = api_client.post(
        base,
        json={
            "asset_id": asset_id,
            "expected_revision": 1,
            "idempotency_key": "ui-add-01",
        },
    )
    assert added.status_code == 201
    added_payload = added.json()
    assert added_payload["created_item"]["timeline_start_ms"] == 0
    assert added_payload["sequence"]["revision"] == 2
    assert added_payload["revision"] == 2
    item_id = added_payload["created_item"]["id"]
    assert _status(sqlite_factory, project_id) == "editing"

    moved = api_client.patch(
        f"{base}/{item_id}",
        json={
            "timeline_start_ms": 1000,
            "expected_revision": 2,
            "idempotency_key": "ui-move-01",
        },
    )
    assert moved.status_code == 200
    assert moved.json()["updated_items"][0]["timeline_start_ms"] == 1000
    assert moved.json()["sequence"]["revision"] == 3

    split = api_client.post(
        f"{base}/{item_id}/split",
        json={
            "at_ms": 30000,
            "expected_revision": 3,
            "idempotency_key": "ui-split-01",
        },
    )
    assert split.status_code == 200
    split_payload = split.json()
    assert split_payload["created_item"]["timeline_start_ms"] == 30000
    right_id = split_payload["created_item"]["id"]

    deleted = api_client.delete(
        f"{base}/{right_id}",
        params={"expected_revision": 4, "idempotency_key": "ui-delete-01"},
    )
    assert deleted.status_code == 200
    assert deleted.json()["deleted_item_id"] == right_id
    assert deleted.json()["sequence"]["revision"] == 5


def test_error_structures(api_client, project_media, analysis_run) -> None:
    project_id, _ = project_media
    initial = api_client.get(_editing_url(project_id)).json()
    asset_id = initial["assets"][0]["id"]
    sequence_id = initial["sequences"][0]["id"]
    video_track_id = next(
        track["id"]
        for track in initial["sequences"][0]["tracks"]
        if track["type"] == "video"
    )
    base = f"{_editing_url(project_id)}/sequences/{sequence_id}/items"

    missing_sequence = api_client.post(
        f"{_editing_url(project_id)}/sequences/seq_000000000000/items",
        json={"asset_id": asset_id, "expected_revision": 1},
    )
    assert missing_sequence.status_code == 404
    assert (
        missing_sequence.json()["detail"]["code"] == "EDITING_SEQUENCE_NOT_FOUND"
    )

    conflict = api_client.post(
        base,
        json={"asset_id": asset_id, "expected_revision": 99},
    )
    assert conflict.status_code == 409
    detail = conflict.json()["detail"]
    assert detail["code"] == "EDITING_REVISION_CONFLICT"
    assert detail["expected_revision"] == 99
    assert detail["current_revision"] == 1

    first = api_client.post(
        base,
        json={
            "asset_id": asset_id,
            "track_id": video_track_id,
            "source_out_ms": 10000,
            "expected_revision": 1,
        },
    )
    assert first.status_code == 201

    overlap = api_client.post(
        base,
        json={
            "asset_id": asset_id,
            "track_id": video_track_id,
            "timeline_start_ms": 5000,
            "source_out_ms": 2000,
            "expected_revision": 2,
        },
    )
    assert overlap.status_code == 422
    assert overlap.json()["detail"]["code"] == "EDITING_ITEM_OVERLAP"

    missing_asset = api_client.post(
        base,
        json={
            "asset_id": "ast_000000000000",
            "expected_revision": 2,
        },
    )
    assert missing_asset.status_code == 404
    assert missing_asset.json()["detail"]["code"] == "EDITING_ASSET_NOT_FOUND"


def test_analyzing_status_is_not_overwritten(
    api_client, project_media, analysis_run, sqlite_factory
) -> None:
    project_id, _ = project_media
    initial = api_client.get(_editing_url(project_id)).json()
    asset_id = initial["assets"][0]["id"]
    sequence_id = initial["sequences"][0]["id"]

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        assert project is not None
        project.status = "analyzing"
        db.commit()

    response = api_client.post(
        f"{_editing_url(project_id)}/sequences/{sequence_id}/items",
        json={"asset_id": asset_id, "expected_revision": 1},
    )
    assert response.status_code == 201
    assert _status(sqlite_factory, project_id) == "analyzing"

def test_clip_speed_update_and_linked_audio_sync(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    initial = api_client.get(_editing_url(project_id)).json()
    asset_id = initial["assets"][0]["id"]
    sequence_id = initial["sequences"][0]["id"]
    base = f"{_editing_url(project_id)}/sequences/{sequence_id}/items"

    added = api_client.post(
        base,
        json={
            "asset_id": asset_id,
            "link_audio": True,
            "expected_revision": 1,
            "idempotency_key": "speed-add-01",
        },
    )
    assert added.status_code == 201
    added_payload = added.json()
    item_id = added_payload["created_item"]["id"]
    assert added_payload["created_item"]["speed"] == 1.0
    assert added_payload["created_item"]["linked_group_id"]

    patched = api_client.patch(
        f"{base}/{item_id}",
        json={
            "speed": 2.0,
            "expected_revision": 2,
            "idempotency_key": "speed-update-01",
        },
    )
    assert patched.status_code == 200, patched.text
    updated = patched.json()["updated_items"]
    assert len(updated) == 2
    assert all(item["speed"] == 2.0 for item in updated)
    # Source duration is unchanged; the timeline duration halves.
    for item in updated:
        assert item["duration_ms"] == 30000
        assert item["timeline_end_ms"] == 30000


def test_clip_speed_out_of_range_is_rejected(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    initial = api_client.get(_editing_url(project_id)).json()
    asset_id = initial["assets"][0]["id"]
    sequence_id = initial["sequences"][0]["id"]
    base = f"{_editing_url(project_id)}/sequences/{sequence_id}/items"

    added = api_client.post(
        base,
        json={
            "asset_id": asset_id,
            "link_audio": False,
            "expected_revision": 1,
        },
    )
    item_id = added.json()["created_item"]["id"]
    rejected = api_client.patch(
        f"{base}/{item_id}",
        json={"speed": 0.1, "expected_revision": 2},
    )
    assert rejected.status_code == 422
