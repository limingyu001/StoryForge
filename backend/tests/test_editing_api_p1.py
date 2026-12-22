from __future__ import annotations

import json


def _base(project_id: str) -> str:
    return f"/api/projects/{project_id}/editing"


def _get(client, project_id: str) -> dict:
    response = client.get(_base(project_id))
    assert response.status_code == 200
    return response.json()


def test_p1_editing_end_to_end(
    api_client, project_media, analysis_run, analysis_detail
) -> None:
    project_id, _ = project_media
    document = _get(api_client, project_id)
    assert document["schema_version"] == "1.7"
    assert len(document["text_styles"]) == 1
    assert document["storyboards"] == []
    assert document["transcripts"] == []
    serialized = json.dumps(document, ensure_ascii=False)
    assert "relative_path" not in serialized
    assert "provenance" not in serialized

    asset_id = document["assets"][0]["id"]
    sequence_id = document["sequences"][0]["id"]
    sequence = document["sequences"][0]
    video_track_id = next(
        track["id"] for track in sequence["tracks"] if track["type"] == "video"
    )

    added = api_client.post(
        f"{_base(project_id)}/sequences/{sequence_id}/items",
        json={
            "kind": "clip",
            "asset_id": asset_id,
            "source_out_ms": 6000,
            "link_audio": True,
            "expected_revision": sequence["revision"],
        },
    )
    assert added.status_code == 201
    added_payload = added.json()
    assert len(added_payload["created_items"]) == 2
    assert len(added_payload["sequence"]["linked_groups"]) == 1
    video_item_id = added_payload["created_item"]["id"]
    sequence_revision = added_payload["sequence"]["revision"]
    meta_revision = added_payload["revision"]

    track = api_client.patch(
        f"{_base(project_id)}/sequences/{sequence_id}/tracks/{video_track_id}",
        json={
            "state": {
                "locked": False,
                "muted": True,
                "solo": False,
                "hidden": False,
            },
            "expected_revision": sequence_revision,
        },
    )
    assert track.status_code == 200
    sequence_revision = track.json()["sequence"]["revision"]
    meta_revision = track.json()["revision"]

    marker = api_client.post(
        f"{_base(project_id)}/sequences/{sequence_id}/markers",
        json={
            "time_ms": 6000,
            "name": "第二个镜头",
            "color": "yellow",
            "expected_revision": sequence_revision,
        },
    )
    assert marker.status_code == 201
    sequence_revision = marker.json()["sequence"]["revision"]
    meta_revision = marker.json()["revision"]

    storyboard = api_client.post(
        f"{_base(project_id)}/storyboards",
        json={
            "name": "主故事板",
            "target_duration_ms": 6000,
            "duration_range_ms": [4000, 8000],
            "expected_revision": meta_revision,
        },
    )
    assert storyboard.status_code == 201
    storyboard_payload = storyboard.json()
    storyboard_id = storyboard_payload["storyboard"]["id"]
    assert storyboard_payload["storyboard_revision"] == 1
    meta_revision = storyboard_payload["revision"]

    shot = api_client.post(
        f"{_base(project_id)}/storyboards/{storyboard_id}/shots",
        json={
            "intent": "开场",
            "duration_target_ms": 6000,
            "duration_range_ms": [4000, 8000],
            "expected_revision": 1,
        },
    )
    assert shot.status_code == 201
    shot_payload = shot.json()
    shot_id = shot_payload["storyboard"]["shots"][0]["id"]
    assert shot_payload["storyboard_revision"] == 2
    meta_revision = shot_payload["revision"]

    approved = api_client.post(
        f"{_base(project_id)}/storyboards/{storyboard_id}/approve",
        json={"expected_revision": 2},
    )
    assert approved.status_code == 200
    assert approved.json()["storyboard"]["status"] == "approved"
    meta_revision = approved.json()["revision"]

    bound = api_client.post(
        f"{_base(project_id)}/sequences/{sequence_id}/storyboard",
        json={
            "storyboard_id": storyboard_id,
            "storyboard_revision": 3,
            "expected_revision": sequence_revision,
        },
    )
    assert bound.status_code == 200
    sequence_revision = bound.json()["sequence"]["revision"]
    meta_revision = bound.json()["revision"]

    with_shot = api_client.post(
        f"{_base(project_id)}/sequences/{sequence_id}/items",
        json={
            "kind": "clip",
            "asset_id": asset_id,
            "source_in_ms": 0,
            "source_out_ms": 6000,
            "timeline_start_ms": 6000,
            "link_audio": False,
            "shot_id": shot_id,
            "expected_revision": sequence_revision,
        },
    )
    assert with_shot.status_code == 201
    sequence_revision = with_shot.json()["sequence"]["revision"]
    meta_revision = with_shot.json()["revision"]

    reconcile = api_client.get(
        f"{_base(project_id)}/sequences/{sequence_id}/storyboard-reconcile"
    )
    assert reconcile.status_code == 200
    assert reconcile.json()["shots"][0]["status"] == "landed"

    from app.api.deps import get_timeline_subtitle_service
    from app.main import app
    from app.services.timeline_subtitles import (
        TimelineSubtitleCue,
        TimelineSubtitleResult,
    )

    class _StubTimelineSubtitleService:
        def transcribe(self, document, sequence_id, *, cancelled):
            assert sequence_id == document.sequences[0].id
            return TimelineSubtitleResult(
                cues=[
                    TimelineSubtitleCue(0, 1500, "改过的第一句。"),
                    TimelineSubtitleCue(7000, 8500, "第二句。"),
                ],
                duration_ms=12000,
                status="ok",
                language="zh-CN",
                warnings=[],
            )

    app.dependency_overrides[get_timeline_subtitle_service] = (
        lambda: _StubTimelineSubtitleService()
    )
    try:
        removed_import = api_client.post(
            f"{_base(project_id)}/assets/{asset_id}/transcript/import",
            json={"force": False},
        )
        assert removed_import.status_code == 404

        generated = api_client.post(
            f"{_base(project_id)}/sequences/{sequence_id}/subtitles/generate",
            json={"expected_revision": sequence_revision},
        )
        assert generated.status_code == 200
        generated_payload = generated.json()
        assert [item["text"]["content"] for item in generated_payload["created_items"]] == [
            "改过的第一句。",
            "第二句。",
        ]
        assert generated_payload["created_items"][0]["timeline_start_ms"] == 0
        assert generated_payload["created_items"][0]["duration_ms"] == 1500
        assert generated_payload["created_items"][1]["timeline_start_ms"] == 7000
        assert all(
            item["text"]["source_ref"] is None
            for item in generated_payload["created_items"]
        )
        sequence_revision += 1
        meta_revision = generated_payload["revision"]
    finally:
        app.dependency_overrides.pop(get_timeline_subtitle_service, None)

    exported = api_client.get(
        f"{_base(project_id)}/sequences/{sequence_id}/subtitles/export"
    )
    assert exported.status_code == 200
    assert "-->" in exported.text
    assert "改过的第一句" in exported.text

    style_id = document["settings"]["default_text_style_id"]
    style = api_client.patch(
        f"{_base(project_id)}/text-styles/{style_id}",
        json={"max_chars_per_line": 12},
    )
    assert style.status_code == 200
    assert style.json()["text_style"]["max_chars_per_line"] == 12

    catalog = api_client.get(f"{_base(project_id)}/effects/catalog")
    assert catalog.status_code == 200
    assert len(catalog.json()["types"]) >= 3

    effect = api_client.post(
        f"{_base(project_id)}/sequences/{sequence_id}/items/{video_item_id}/effects",
        json={
            "type": "opacity",
            "params": {"opacity": {"mode": "static", "value": 0.8}},
            "expected_revision": sequence_revision,
        },
    )
    assert effect.status_code == 201
    sequence_revision = effect.json()["sequence"]["revision"]

    keyframes = api_client.post(
        f"{_base(project_id)}/sequences/{sequence_id}/items/{video_item_id}/effects",
        json={
            "type": "opacity",
            "params": {
                "opacity": {
                    "mode": "keyframes",
                    "keyframes": [{"at_ms": 0, "value": 1}],
                }
            },
            "expected_revision": sequence_revision,
        },
    )
    assert keyframes.status_code == 422
    assert keyframes.json()["detail"]["code"] == "EDITING_KEYFRAMES_NOT_SUPPORTED"

    version = api_client.post(
        f"{_base(project_id)}/versions", json={"name": "粗剪 v1"}
    )
    assert version.status_code == 201
    version_id = version.json()["version"]["id"]
    versions = api_client.get(f"{_base(project_id)}/versions")
    assert versions.status_code == 200
    assert len(versions.json()) == 1

    restored = api_client.post(
        f"{_base(project_id)}/versions/{version_id}/restore"
    )
    assert restored.status_code == 200
    assert restored.json()["restored_from"]["type"] == "version"

    workspace = api_client.put(
        f"{_base(project_id)}/workspace",
        json={
            "client_id": "desktop_test",
            "state": {"playhead": {"time_ms": 1200}},
        },
    )
    assert workspace.status_code == 200
    fetched = api_client.get(
        f"{_base(project_id)}/workspace",
        params={"client_id": "desktop_test"},
    )
    assert fetched.json()["state"]["playhead"]["time_ms"] == 1200

    changes = api_client.get(
        f"{_base(project_id)}/changes", params={"since_revision": 1}
    )
    assert changes.status_code == 200
    assert changes.json()["changes"]

    conflict = api_client.post(
        f"{_base(project_id)}/sequences/{sequence_id}/items",
        json={
            "kind": "clip",
            "asset_id": asset_id,
            "source_out_ms": 1000,
            "link_audio": False,
            "expected_revision": 1,
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["changed"]