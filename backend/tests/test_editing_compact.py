from __future__ import annotations


def _base(project_id: str) -> str:
    return f"/api/projects/{project_id}/editing"


def test_brief_and_timeline_are_compact(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    base = _base(project_id)

    brief_response = api_client.get(f"{base}/brief")
    assert brief_response.status_code == 200, brief_response.text
    brief = brief_response.json()
    assert brief["project_id"] == project_id
    assert brief["sequence"]["id"].startswith("seq_")
    assert len(brief["tracks"]) == 3
    assert brief["assets"]["total"] == 1
    assert "items" not in brief

    sequence_id = brief["sequence"]["id"]
    revision = brief["sequence"]["revision"]
    empty = api_client.get(f"{base}/sequences/{sequence_id}/timeline")
    assert empty.status_code == 200, empty.text
    assert empty.json()["total"] == 0

    # The compact brief intentionally has no asset list; fetch the id from the
    # full project only for this setup call.
    full = api_client.get(base).json()
    asset_id = full["assets"][0]["id"]
    created = api_client.post(
        f"{base}/sequences/{sequence_id}/items",
        json={
            "asset_id": asset_id,
            "source_out_ms": 3000,
            "link_audio": False,
            "expected_revision": revision,
            "idempotency_key": "compact-add-1",
        },
    )
    assert created.status_code == 201, created.text
    item_id = created.json()["created_item"]["id"]

    timeline = api_client.get(
        f"{base}/sequences/{sequence_id}/timeline",
        params={"page_size": 10},
    )
    assert timeline.status_code == 200, timeline.text
    payload = timeline.json()
    assert payload["total"] == 1
    assert payload["tracks"][0]["items"][0]["id"] == item_id
    assert "source" not in payload["tracks"][0]["items"][0]

    bound = api_client.put(
        f"{base}/director-binding",
        json={
            "session_id": "dsn_compact",
            "plan_job_id": "job_compact",
            "plan_revision": 1,
            "shot_map": {
                "shk_a1": {
                    "clip_item_ids": [item_id],
                    "status": "landed",
                }
            },
            "expected_revision": created.json()["revision"],
            "idempotency_key": "compact-bind-1",
        },
    )
    assert bound.status_code == 200, bound.text
    assert bound.json()["shot_map"]["shk_a1"]["clip_item_ids"] == [item_id]

    refreshed = api_client.get(f"{base}/brief").json()
    assert refreshed["director_binding"]["ready"] is True
    assert refreshed["director_binding"]["bound_shots"] == 1


def test_transaction_compact_response_has_no_full_sequence(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    base = _base(project_id)
    document = api_client.get(base).json()
    sequence = document["sequences"][0]

    response = api_client.post(
        f"{base}/transactions",
        params={"compact": "true"},
        json={
            "operations": [
                {
                    "op": "add_item",
                    "payload": {
                        "kind": "text",
                        "content": "紧凑返回",
                        "timeline_start_ms": 0,
                        "duration_ms": 1000,
                    },
                }
            ],
            "expected_revision": sequence["revision"],
            "idempotency_key": "compact-tx-1",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["created_item_ids"]
    assert payload["counts"]["created"] == 1
    assert payload["sequence_revision"] == sequence["revision"] + 1
    assert "sequence" not in payload
    assert "created_items" not in payload