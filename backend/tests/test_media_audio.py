from __future__ import annotations

import io
import wave


def _wav_bytes(duration_ms: int = 1000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(48000)
        handle.writeframes(b"\x00\x00" * 2 * int(48000 * duration_ms / 1000))
    return buffer.getvalue()


def test_audio_upload_asset_and_timeline_placement(api_client, project_media) -> None:
    project_id, _ = project_media
    base = f"/api/projects/{project_id}"

    uploaded = api_client.post(
        f"{base}/upload",
        files={"file": ("music.wav", _wav_bytes(), "audio/wav")},
    )
    assert uploaded.status_code == 201, uploaded.text
    media = uploaded.json()
    assert media["file_type"] == "audio"

    response = api_client.get(f"{base}/editing")
    assert response.status_code == 200, response.text
    document = response.json()
    asset = next(
        entry for entry in document["assets"] if entry["media_id"] == media["id"]
    )
    assert asset["type"] == "audio"
    assert asset["duration_ms"] is not None

    sequence = document["sequences"][0]
    audio_track = next(
        track for track in sequence["tracks"] if track["type"] == "audio"
    )
    created = api_client.post(
        f"{base}/editing/sequences/{sequence['id']}/items",
        json={
            "kind": "clip",
            "asset_id": asset["id"],
            "link_audio": False,
            "expected_revision": document["revision"],
        },
    )
    assert created.status_code == 201, created.text
    payload = created.json()
    sequence_after = payload["sequence"]
    audio_after = next(
        track for track in sequence_after["tracks"] if track["id"] == audio_track["id"]
    )
    assert any(
        item["source"]["asset_id"] == asset["id"] for item in audio_after["items"]
    )
    video_after = next(
        track for track in sequence_after["tracks"] if track["type"] == "video"
    )
    assert not any(
        item.get("source", {}).get("asset_id") == asset["id"]
        for item in video_after["items"]
    )


def test_image_upload_asset_and_overlay(api_client, project_media) -> None:
    from PIL import Image

    project_id, _ = project_media
    base = f"/api/projects/{project_id}"
    buffer = io.BytesIO()
    Image.new("RGBA", (4, 3), (255, 0, 0, 255)).save(
        buffer, format="PNG"
    )

    uploaded = api_client.post(
        f"{base}/upload",
        files={"file": ("sticker.png", buffer.getvalue(), "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text
    media = uploaded.json()
    assert media["file_type"] == "image"

    document = api_client.get(f"{base}/editing").json()
    asset = next(
        entry for entry in document["assets"] if entry["media_id"] == media["id"]
    )
    assert asset["type"] == "image"
    assert asset["width"] == 4
    assert asset["height"] == 3
    assert asset["duration_ms"] is None

    sequence = document["sequences"][0]
    created = api_client.post(
        f"{base}/editing/sequences/{sequence['id']}/items",
        json={
            "kind": "overlay",
            "asset_id": asset["id"],
            "duration_ms": 2000,
            "expected_revision": sequence["revision"],
        },
    )
    assert created.status_code == 201, created.text
    item = created.json()["created_item"]
    assert item["kind"] == "overlay"
    assert item["overlay"]["asset_id"] == asset["id"]


def test_video_upload_still_supported(api_client, project_media) -> None:
    project_id, _ = project_media
    uploaded = api_client.post(
        f"/api/projects/{project_id}/upload",
        files={"file": ("clip.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64, "video/mp4")},
    )
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["file_type"] == "video"