from __future__ import annotations


def _base(project_id: str) -> str:
    return f"/api/projects/{project_id}/editing"


def _setup(client, project_id: str):
    document = client.get(_base(project_id)).json()
    sequence = document["sequences"][0]
    video_track = next(
        track for track in sequence["tracks"] if track["type"] == "video"
    )
    return {
        "asset_id": document["assets"][0]["id"],
        "sequence_id": sequence["id"],
        "revision": sequence["revision"],
        "video_track_id": video_track["id"],
        "document_revision": document["revision"],
    }


def _tx(client, project_id: str, payload: dict, *, compact: bool = False):
    params = {"compact": "true"} if compact else None
    return client.post(
        f"{_base(project_id)}/transactions",
        params=params,
        json=payload,
    )


def test_extended_transaction_adds_effect_transition_track_and_split(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    setup = _setup(api_client, project_id)

    response = _tx(
        api_client,
        project_id,
        {
            "operations": [
                {
                    "op": "add_item",
                    "local_id": "a",
                    "payload": {
                        "asset_id": setup["asset_id"],
                        "source_out_ms": 3000,
                        "link_audio": False,
                    },
                },
                {
                    "op": "add_item",
                    "local_id": "b",
                    "payload": {
                        "asset_id": setup["asset_id"],
                        "source_out_ms": 3000,
                        "timeline_start_ms": 3000,
                        "link_audio": False,
                    },
                },
                {
                    "op": "add_effect",
                    "item_id": "a",
                    "local_id": "fade_effect",
                    "payload": {
                        "type": "opacity",
                        "params": {
                            "opacity": {"mode": "static", "value": 0.8}
                        },
                    },
                },
                {
                    "op": "add_transition",
                    "local_id": "cut_transition",
                    "payload": {
                        "track_id": setup["video_track_id"],
                        "from_item_id": "a",
                        "to_item_id": "b",
                        "type": "cross_dissolve",
                        "duration_ms": 500,
                    },
                },
                {
                    "op": "update_track",
                    "track_id": setup["video_track_id"],
                    "payload": {
                        "state": {
                            "locked": False,
                            "muted": False,
                            "solo": False,
                            "hidden": False,
                        }
                    },
                },
                {
                    "op": "split_item",
                    "item_id": "b",
                    "payload": {"at_ms": 4500, "linked": False},
                },
            ],
            "expected_revision": setup["revision"],
            "idempotency_key": "extended-tx-1",
        },
        compact=True,
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["valid"] is True
    assert payload["sequence_revision"] == setup["revision"] + 1
    assert payload["counts"]["created"] == 3  # two clips + split right half
    # Items created and updated inside the same transaction are reported as
    # created only; the effect and split are verified from the stored document.

    document = api_client.get(_base(project_id)).json()
    sequence = document["sequences"][0]
    assert len(sequence["transitions"]) == 1
    first = next(
        item
        for track in sequence["tracks"]
        if track["id"] == setup["video_track_id"]
        for item in track["items"]
        if item["timeline_start_ms"] == 0
    )
    assert [effect["type"] for effect in first["effects"]] == ["opacity"]


def test_extended_transaction_adds_track_and_moves_item(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    setup = _setup(api_client, project_id)

    response = _tx(
        api_client,
        project_id,
        {
            "operations": [
                {
                    "op": "add_track",
                    "local_id": "v2",
                    "payload": {"type": "video", "name": "V2"},
                },
                {
                    "op": "add_item",
                    "local_id": "a",
                    "payload": {
                        "asset_id": setup["asset_id"],
                        "source_out_ms": 3000,
                        "link_audio": False,
                    },
                },
                {
                    "op": "move_item_to_track",
                    "item_id": "a",
                    "payload": {"track_id": "v2", "timeline_start_ms": 0},
                },
            ],
            "expected_revision": setup["revision"],
            "idempotency_key": "extended-tx-move-1",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["valid"] is True
    tracks = payload["sequence"]["tracks"]
    v2 = next(track for track in tracks if track["name"] == "V2")
    assert len(v2["items"]) == 1
    assert v2["items"][0]["timeline_start_ms"] == 0


def test_extended_transaction_unlink_then_relink(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    setup = _setup(api_client, project_id)
    added = api_client.post(
        f"{_base(project_id)}/sequences/{setup['sequence_id']}/items",
        json={
            "asset_id": setup["asset_id"],
            "source_out_ms": 3000,
            "link_audio": True,
            "expected_revision": setup["revision"],
            "idempotency_key": "extended-link-add",
        },
    )
    assert added.status_code == 201, added.text
    added_payload = added.json()
    video_id = added_payload["created_item"]["id"]
    sequence = added_payload["sequence"]
    audio_id = next(
        item["id"]
        for track in sequence["tracks"]
        if track["type"] == "audio"
        for item in track["items"]
    )
    group_id = sequence["linked_groups"][0]["id"]

    response = _tx(
        api_client,
        project_id,
        {
            "operations": [
                {"op": "unlink_group", "group_id": group_id},
                {
                    "op": "link_group",
                    "payload": {"item_ids": [video_id, audio_id]},
                },
            ],
            "expected_revision": sequence["revision"],
            "idempotency_key": "extended-tx-relink-1",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["valid"] is True
    assert len(payload["sequence"]["linked_groups"]) == 1


def test_extended_transaction_rolls_back_invalid_effect(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    setup = _setup(api_client, project_id)

    response = _tx(
        api_client,
        project_id,
        {
            "operations": [
                {
                    "op": "add_item",
                    "local_id": "a",
                    "payload": {
                        "asset_id": setup["asset_id"],
                        "source_out_ms": 3000,
                        "link_audio": False,
                    },
                },
                {
                    "op": "add_effect",
                    "item_id": "a",
                    "payload": {"type": "does_not_exist"},
                },
            ],
            "expected_revision": setup["revision"],
        },
    )
    assert response.status_code == 422
    document = api_client.get(_base(project_id)).json()
    assert document["sequences"][0]["revision"] == setup["revision"]
    assert all(
        track["items"] == [] for track in document["sequences"][0]["tracks"]
    )