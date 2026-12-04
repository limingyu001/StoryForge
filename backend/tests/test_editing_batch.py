from __future__ import annotations


def _editing_url(project_id: str) -> str:
    return f"/api/projects/{project_id}/editing"


def _sequence(payload: dict) -> dict:
    return payload.get("sequence") or payload["sequences"][0]


def _track(payload: dict, name: str) -> dict:
    return next(track for track in _sequence(payload)["tracks"] if track["name"] == name)


def _add_clip(
    api_client,
    base: str,
    asset_id: str,
    revision: int,
    key: str,
    *,
    out_ms: int = 5000,
    link_audio: bool = False,
) -> dict:
    response = api_client.post(
        base,
        json={
            "asset_id": asset_id,
            "source_out_ms": out_ms,
            "link_audio": link_audio,
            "expected_revision": revision,
            "idempotency_key": key,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _setup(api_client, project_id: str) -> tuple[str, str, int]:
    initial = api_client.get(_editing_url(project_id)).json()
    return (
        initial["assets"][0]["id"],
        initial["sequences"][0]["id"],
        initial["sequences"][0]["revision"],
    )


def test_batch_move_is_one_revision_and_one_undo(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, revision = _setup(api_client, project_id)
    base = f"{_editing_url(project_id)}/sequences/{sequence_id}/items"

    first = _add_clip(api_client, base, asset_id, revision, "batch-add-1")
    second = _add_clip(
        api_client, base, asset_id, first["revision"], "batch-add-2"
    )
    first_id = first["created_item"]["id"]
    second_id = second["created_item"]["id"]
    assert [item["timeline_start_ms"] for item in _track(second, "V1")["items"]] == [0, 5000]

    move = api_client.post(
        f"{base}/batch-move",
        json={
            "moves": [
                {"item_id": first_id, "timeline_start_ms": 1000},
                {"item_id": second_id, "timeline_start_ms": 6000},
            ],
            "expected_revision": second["revision"],
            "idempotency_key": "batch-move-1",
        },
    )
    assert move.status_code == 200, move.text
    moved = move.json()
    assert moved["revision"] == second["revision"] + 1
    assert [item["timeline_start_ms"] for item in _track(moved, "V1")["items"]] == [1000, 6000]

    undone = api_client.post(f"{_editing_url(project_id)}/undo")
    assert undone.status_code == 200
    assert [item["timeline_start_ms"] for item in _track(undone.json(), "V1")["items"]] == [0, 5000]


def test_batch_move_keeps_linked_audio_in_sync(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, revision = _setup(api_client, project_id)
    base = f"{_editing_url(project_id)}/sequences/{sequence_id}/items"

    added = _add_clip(
        api_client, base, asset_id, revision, "linked-add", link_audio=True
    )
    video_item = added["created_item"]
    audio_item = _track(added, "A1")["items"][0]
    assert video_item["linked_group_id"] == audio_item["linked_group_id"]

    moved = api_client.post(
        f"{base}/batch-move",
        json={
            "moves": [
                {
                    "item_id": video_item["id"],
                    "timeline_start_ms": 2000,
                }
            ],
            "expected_revision": added["revision"],
        },
    )
    assert moved.status_code == 200, moved.text
    payload = moved.json()
    assert _track(payload, "V1")["items"][0]["timeline_start_ms"] == 2000
    assert _track(payload, "A1")["items"][0]["timeline_start_ms"] == 2000


def test_batch_move_rejects_overlap(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, revision = _setup(api_client, project_id)
    base = f"{_editing_url(project_id)}/sequences/{sequence_id}/items"

    first = _add_clip(api_client, base, asset_id, revision, "overlap-add-1")
    second = _add_clip(
        api_client, base, asset_id, first["revision"], "overlap-add-2"
    )
    response = api_client.post(
        f"{base}/batch-move",
        json={
            "moves": [
                {"item_id": second["created_item"]["id"], "timeline_start_ms": 1000}
            ],
            "expected_revision": second["revision"],
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "EDITING_ITEM_OVERLAP"


def test_batch_delete_expands_linked_groups(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, revision = _setup(api_client, project_id)
    base = f"{_editing_url(project_id)}/sequences/{sequence_id}/items"

    added = _add_clip(
        api_client, base, asset_id, revision, "delete-add", link_audio=True
    )
    item_id = added["created_item"]["id"]

    deleted = api_client.post(
        f"{base}/batch-delete",
        json={
            "item_ids": [item_id],
            "mode": "lift",
            "expected_revision": added["revision"],
        },
    )
    assert deleted.status_code == 200, deleted.text
    payload = deleted.json()
    assert len(payload["deleted_item_ids"]) == 2
    assert _track(payload, "V1")["items"] == []
    assert _track(payload, "A1")["items"] == []

    undone = api_client.post(f"{_editing_url(project_id)}/undo")
    assert undone.status_code == 200
    restored = undone.json()
    assert len(_track(restored, "V1")["items"]) == 1
    assert len(_track(restored, "A1")["items"]) == 1
    assert (
        _track(restored, "V1")["items"][0]["linked_group_id"]
        == _track(restored, "A1")["items"][0]["linked_group_id"]
    )


def test_batch_delete_ripple_closes_multiple_gaps(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, revision = _setup(api_client, project_id)
    base = f"{_editing_url(project_id)}/sequences/{sequence_id}/items"

    added = []
    current_revision = revision
    for index in range(4):
        added.append(
            _add_clip(
                api_client,
                base,
                asset_id,
                current_revision,
                f"ripple-add-{index}",
            )
        )
        current_revision = added[-1]["revision"]

    ids = [entry["created_item"]["id"] for entry in added]
    assert [item["timeline_start_ms"] for item in _track(added[-1], "V1")["items"]] == [
        0,
        5000,
        10000,
        15000,
    ]

    deleted = api_client.post(
        f"{base}/batch-delete",
        json={
            "item_ids": [ids[0], ids[2]],
            "mode": "ripple",
            "ripple_scope": "track",
            "expected_revision": current_revision,
        },
    )
    assert deleted.status_code == 200, deleted.text
    remaining = _track(deleted.json(), "V1")["items"]
    assert [item["id"] for item in remaining] == [ids[1], ids[3]]
    assert [item["timeline_start_ms"] for item in remaining] == [0, 5000]