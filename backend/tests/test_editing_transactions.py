from __future__ import annotations

from app.models.project import Project


def _document(client, project_id: str) -> dict:
    response = client.get(f"/api/projects/{project_id}/editing")
    assert response.status_code == 200
    return response.json()


def _tx_url(project_id: str) -> str:
    return f"/api/projects/{project_id}/editing/transactions"


def _text_ops(*specs: tuple[str, int, int]) -> list[dict]:
    return [
        {
            "op": "add_item",
            "payload": {
                "kind": "text",
                "content": content,
                "timeline_start_ms": start,
                "duration_ms": duration,
            },
        }
        for content, start, duration in specs
    ]


def test_transaction_applies_multiple_operations_once(
    api_client, project_media, analysis_run, sqlite_factory
) -> None:
    project_id, _ = project_media
    document = _document(api_client, project_id)
    sequence_revision = document["sequences"][0]["revision"]

    response = api_client.post(
        _tx_url(project_id),
        json={
            "operations": _text_ops(("第一句", 0, 1000), ("第二句", 1000, 1000)),
            "expected_revision": sequence_revision,
            "idempotency_key": "tx-multi-01",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["valid"] is True
    assert len(payload["created_items"]) == 2
    assert payload["idempotent_replay"] is False
    assert payload["sequence"]["revision"] == sequence_revision + 1
    assert payload["revision"] == document["revision"] + 1

    with sqlite_factory() as db:
        assert db.get(Project, project_id).status == "editing"

    stored = _document(api_client, project_id)
    assert stored["revision"] == payload["revision"]
    assert stored["sequences"][0]["revision"] == sequence_revision + 1
    subtitle_items = [
        item
        for track in stored["sequences"][0]["tracks"]
        if track["type"] == "subtitle"
        for item in track["items"]
    ]
    assert len(subtitle_items) == 2

    undo = api_client.post(f"/api/projects/{project_id}/editing/undo")
    assert undo.status_code == 200
    restored = _document(api_client, project_id)
    assert [
        item
        for track in restored["sequences"][0]["tracks"]
        if track["type"] == "subtitle"
        for item in track["items"]
    ] == []


def test_transaction_rolls_back_on_invalid_operation(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    document = _document(api_client, project_id)
    revision = document["revision"]
    sequence_revision = document["sequences"][0]["revision"]

    response = api_client.post(
        _tx_url(project_id),
        json={
            "operations": [
                *_text_ops(("会回滚", 0, 1000)),
                {
                    "op": "add_item",
                    "payload": {
                        "kind": "text",
                        "content": "",
                        "timeline_start_ms": 1000,
                        "duration_ms": 1000,
                    },
                },
            ],
            "expected_revision": sequence_revision,
        },
    )
    assert response.status_code == 422
    after = _document(api_client, project_id)
    assert after["revision"] == revision
    assert after["sequences"][0]["revision"] == sequence_revision
    assert [
        item
        for track in after["sequences"][0]["tracks"]
        if track["type"] == "subtitle"
        for item in track["items"]
    ] == []


def test_transaction_dry_run_never_writes(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    document = _document(api_client, project_id)
    sequence_revision = document["sequences"][0]["revision"]

    valid = api_client.post(
        _tx_url(project_id),
        json={
            "operations": _text_ops(("预演", 0, 1000)),
            "dry_run": True,
            "expected_revision": sequence_revision,
        },
    )
    assert valid.status_code == 200, valid.text
    assert valid.json()["valid"] is True
    assert valid.json()["issues"] == []
    assert valid.json()["sequence"] is None
    assert valid.json()["dry_run"] is True

    invalid = api_client.post(
        _tx_url(project_id),
        json={
            "operations": _text_ops(("", 0, 1000)),
            "dry_run": True,
            "expected_revision": sequence_revision,
        },
    )
    assert invalid.status_code == 200, invalid.text
    assert invalid.json()["valid"] is False
    assert invalid.json()["issues"]

    after = _document(api_client, project_id)
    assert after["revision"] == document["revision"]
    assert after["sequences"][0]["revision"] == sequence_revision


def test_transaction_is_idempotent(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    document = _document(api_client, project_id)
    body = {
        "operations": _text_ops(("幂等", 0, 1000)),
        "expected_revision": document["sequences"][0]["revision"],
        "idempotency_key": "tx-idem-01",
    }
    first = api_client.post(_tx_url(project_id), json=body)
    assert first.status_code == 200
    revision = first.json()["revision"]

    second = api_client.post(_tx_url(project_id), json=body)
    assert second.status_code == 200
    assert second.json()["idempotent_replay"] is True
    assert second.json()["revision"] == revision

    after = _document(api_client, project_id)
    assert after["revision"] == revision
    count = sum(
        1
        for track in after["sequences"][0]["tracks"]
        if track["type"] == "subtitle"
        for item in track["items"]
    )
    assert count == 1


def test_transaction_revision_conflict(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    response = api_client.post(
        _tx_url(project_id),
        json={
            "operations": _text_ops(("冲突", 0, 1000)),
            "expected_revision": 999,
        },
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "EDITING_REVISION_CONFLICT"


def test_transaction_update_and_delete_operations(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    document = _document(api_client, project_id)
    sequence_id = document["sequences"][0]["id"]
    added = api_client.post(
        f"/api/projects/{project_id}/editing/sequences/{sequence_id}/items",
        json={
            "kind": "text",
            "content": "原文",
            "timeline_start_ms": 0,
            "duration_ms": 1000,
            "expected_revision": document["sequences"][0]["revision"],
        },
    )
    assert added.status_code == 201, added.text
    item_id = added.json()["created_item"]["id"]
    second = api_client.post(
        f"/api/projects/{project_id}/editing/sequences/{sequence_id}/items",
        json={
            "kind": "text",
            "content": "删掉",
            "timeline_start_ms": 1000,
            "duration_ms": 1000,
            "expected_revision": added.json()["sequence"]["revision"],
        },
    )
    assert second.status_code == 201, second.text
    delete_id = second.json()["created_item"]["id"]

    response = api_client.post(
        _tx_url(project_id),
        json={
            "operations": [
                {
                    "op": "update_item",
                    "item_id": item_id,
                    "payload": {"content": "改过"},
                },
                {
                    "op": "delete_item",
                    "item_id": delete_id,
                    "payload": {"mode": "lift"},
                },
            ],
            "expected_revision": second.json()["sequence"]["revision"],
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["deleted_item_ids"] == [delete_id]
    assert payload["updated_items"][0]["text"]["content"] == "改过"
    remaining = [
        item
        for track in payload["sequence"]["tracks"]
        if track["type"] == "subtitle"
        for item in track["items"]
    ]
    assert [item["id"] for item in remaining] == [item_id]
    assert remaining[0]["text"]["content"] == "改过"


def test_transaction_add_copies_speed_and_effects_with_new_ids(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    document = _document(api_client, project_id)
    asset_id = document["assets"][0]["id"]
    response = api_client.post(
        _tx_url(project_id),
        json={
            "operations": [
                {
                    "op": "add_item",
                    "payload": {
                        "kind": "clip",
                        "asset_id": asset_id,
                        "source_in_ms": 0,
                        "source_out_ms": 4000,
                        "timeline_start_ms": 0,
                        "speed": 2.0,
                        "link_audio": False,
                        "effects": [
                            {
                                "id": "fx_000000000001",
                                "type": "mono",
                                "enabled": True,
                                "params": {
                                    "strength": {
                                        "mode": "static",
                                        "value": 1.0,
                                    }
                                },
                            }
                        ],
                    },
                }
            ],
            "expected_revision": document["sequences"][0]["revision"],
        },
    )
    assert response.status_code == 200, response.text
    item = response.json()["created_items"][0]
    assert item["speed"] == 2.0
    assert item["duration_ms"] == 2000
    assert len(item["effects"]) == 1
    assert item["effects"][0]["id"] != "fx_000000000001"
    assert item["effects"][0]["type"] == "mono"

def test_transaction_allows_temporary_overlap_resolved_later(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    document = _document(api_client, project_id)
    asset_id = document["assets"][0]["id"]
    sequence = document["sequences"][0]
    sequence_id = sequence["id"]
    base = f"/api/projects/{project_id}/editing/sequences/{sequence_id}/items"

    def add_clip(revision: int, start: int, out_ms: int, key: str) -> dict:
        response = api_client.post(
            base,
            json={
                "asset_id": asset_id,
                "timeline_start_ms": start,
                "source_out_ms": out_ms,
                "link_audio": False,
                "expected_revision": revision,
                "idempotency_key": key,
            },
        )
        assert response.status_code == 201, response.text
        return response.json()

    first = add_clip(sequence["revision"], 0, 5000, "temp-overlap-1")
    second = add_clip(first["revision"], 5000, 3000, "temp-overlap-2")
    first_id = first["created_item"]["id"]
    second_id = second["created_item"]["id"]

    response = api_client.post(
        _tx_url(project_id),
        json={
            "operations": [
                {
                    "op": "update_item",
                    "item_id": first_id,
                    "payload": {"source_out_ms": 7000},
                },
                {
                    "op": "update_item",
                    "item_id": second_id,
                    "payload": {"timeline_start_ms": 7000},
                },
            ],
            "expected_revision": second["revision"],
            "idempotency_key": "temp-overlap-tx",
        },
    )
    assert response.status_code == 200, response.text
    stored = _document(api_client, project_id)
    video = next(
        track
        for track in stored["sequences"][0]["tracks"]
        if track["type"] == "video"
    )
    items = {item["id"]: item for item in video["items"]}
    assert items[first_id]["timeline_end_ms"] == 7000
    assert items[second_id]["timeline_start_ms"] == 7000


def test_transaction_overlap_error_reports_conflict_range(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    document = _document(api_client, project_id)
    asset_id = document["assets"][0]["id"]
    sequence = document["sequences"][0]
    sequence_id = sequence["id"]
    base = f"/api/projects/{project_id}/editing/sequences/{sequence_id}/items"

    first = api_client.post(
        base,
        json={
            "asset_id": asset_id,
            "source_out_ms": 5000,
            "link_audio": False,
            "expected_revision": sequence["revision"],
        },
    ).json()
    second = api_client.post(
        base,
        json={
            "asset_id": asset_id,
            "timeline_start_ms": 5000,
            "source_out_ms": 3000,
            "link_audio": False,
            "expected_revision": first["revision"],
        },
    ).json()

    response = api_client.post(
        _tx_url(project_id),
        json={
            "operations": [
                {
                    "op": "update_item",
                    "item_id": first["created_item"]["id"],
                    "payload": {"source_out_ms": 7000},
                }
            ],
            "expected_revision": second["revision"],
        },
    )
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "EDITING_ITEM_OVERLAP"
    assert detail["conflict_item_id"] == second["created_item"]["id"]
    assert detail["conflict_start_ms"] == 5000
    assert detail["conflict_end_ms"] == 8000
    assert detail["candidate_start_ms"] == 0
    assert detail["candidate_end_ms"] == 7000
