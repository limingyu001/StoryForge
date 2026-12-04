from __future__ import annotations


def _editing_url(project_id: str) -> str:
    return f"/api/projects/{project_id}/editing"


def _items_by_track(payload: dict) -> dict[str, list[dict]]:
    sequence = payload.get("sequence") or payload["sequences"][0]
    return {track["name"]: track["items"] for track in sequence["tracks"]}


def test_undo_without_history_returns_409(api_client, project_media, analysis_run) -> None:
    project_id, _ = project_media
    api_client.get(_editing_url(project_id))

    response = api_client.post(f"{_editing_url(project_id)}/undo")

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "EDITING_UNDO_UNAVAILABLE"


def test_undo_add_move_and_split(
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
            "expected_revision": 1,
            "idempotency_key": "undo-add",
        },
    )
    assert added.status_code == 201
    item_id = added.json()["created_item"]["id"]
    tracks = _items_by_track(added.json())
    assert len(tracks["V1"]) == 1
    # link_audio defaults to true, so A1 gets the companion item.
    assert len(tracks["A1"]) == 1

    moved = api_client.patch(
        f"{base}/{item_id}",
        json={
            "timeline_start_ms": 1000,
            "expected_revision": 2,
            "idempotency_key": "undo-move",
        },
    )
    assert moved.status_code == 200
    assert moved.json()["sequence"]["revision"] == 3

    undo_move = api_client.post(f"{_editing_url(project_id)}/undo")
    assert undo_move.status_code == 200
    undo_payload = undo_move.json()
    tracks = _items_by_track(undo_payload)
    assert tracks["V1"][0]["timeline_start_ms"] == 0
    assert tracks["A1"][0]["timeline_start_ms"] == 0
    assert undo_payload["revision"] > moved.json()["revision"]

    split = api_client.post(
        f"{base}/{item_id}/split",
        json={
            "at_ms": 30000,
            "expected_revision": undo_payload["sequences"][0]["revision"],
            "idempotency_key": "undo-split",
        },
    )
    assert split.status_code == 200
    assert len(_items_by_track(split.json())["V1"]) == 2

    undo_split = api_client.post(f"{_editing_url(project_id)}/undo")
    assert undo_split.status_code == 200
    tracks = _items_by_track(undo_split.json())
    assert len(tracks["V1"]) == 1
    assert len(tracks["A1"]) == 1

    undo_add = api_client.post(f"{_editing_url(project_id)}/undo")
    assert undo_add.status_code == 200
    tracks = _items_by_track(undo_add.json())
    assert tracks["V1"] == []
    assert tracks["A1"] == []

    empty = api_client.post(f"{_editing_url(project_id)}/undo")
    assert empty.status_code == 409