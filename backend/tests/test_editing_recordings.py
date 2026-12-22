"""Recording upload and editing-asset rename endpoints."""

from __future__ import annotations

import io
import json
import re
import wave
from types import SimpleNamespace

import pytest

from app.api.deps import get_recording_service
from app.models.media_file import MediaFile
from app.services.recording_service import RecordingService


def _wav_bytes(
    duration_ms: int = 1000,
    *,
    rate: int = 48000,
    channels: int = 1,
    sampwidth: int = 2,
) -> bytes:
    buffer = io.BytesIO()
    frames = int(round(rate * duration_ms / 1000))
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(sampwidth)
        handle.setframerate(rate)
        handle.writeframes(b"\x00" * (frames * channels * sampwidth))
    return buffer.getvalue()


@pytest.fixture
def recording_api(api_client, storage):
    """Override get_recording_service with the test storage and configurable caps."""

    def configure(**overrides):
        values = {
            "max_recording_duration_ms": 600_000,
            "max_recording_bytes": 10 * 1024 * 1024,
        }
        values.update(overrides)
        service = RecordingService(
            settings=SimpleNamespace(**values),
            storage=storage,
        )
        api_client.app.dependency_overrides[get_recording_service] = lambda: service
        return service

    configure()
    try:
        yield api_client, configure
    finally:
        api_client.app.dependency_overrides.pop(get_recording_service, None)


def _get_document(client, project_id: str) -> dict:
    response = client.get(f"/api/projects/{project_id}/editing")
    assert response.status_code == 200, response.text
    return response.json()


def _audio_tracks(document: dict) -> list[dict]:
    return [
        track
        for track in document["sequences"][0]["tracks"]
        if track["type"] == "audio"
    ]


def _post_transaction(
    client,
    project_id: str,
    *,
    operations: list[dict],
    expected_revision: int,
    idempotency_key: str | None = None,
):
    payload: dict = {
        "operations": operations,
        "expected_revision": expected_revision,
    }
    if idempotency_key is not None:
        payload["idempotency_key"] = idempotency_key
    return client.post(
        f"/api/projects/{project_id}/editing/transactions",
        json=payload,
    )


def _clip_operation(asset_id: str, *, duration_ms: int, name: str) -> list[dict]:
    return [
        {
            "op": "add_item",
            "payload": {
                "kind": "clip",
                "asset_id": asset_id,
                "track_id": None,
                "timeline_start_ms": 1000,
                "source_in_ms": 0,
                "source_out_ms": duration_ms,
                "link_audio": False,
                "name": name,
            },
        }
    ]


def test_recording_upload_creates_audio_media_and_editing_asset(
    recording_api, project_media, storage, sqlite_factory
) -> None:
    client, _ = recording_api
    project_id, _ = project_media
    wav = _wav_bytes(1000)
    url = f"/api/projects/{project_id}/editing/recordings"

    response = client.post(
        url,
        files={"file": ("recording.wav", wav, "audio/wav")},
        data={"name": "我的录音", "duration_ms": "999"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["media_id"].startswith("media_")
    assert body["file_name"] == "我的录音.wav"
    assert body["name"] == "我的录音"
    # The server reads the WAV header; the client duration (999) is ignored.
    assert body["duration_ms"] == 1000
    assert body["size_bytes"] == len(wav)
    assert body["sample_rate"] == 48000
    assert body["channels"] == 1

    with sqlite_factory() as db:
        media = db.get(MediaFile, body["media_id"])
        assert media is not None
        assert media.file_type == "audio"
        assert media.file_name == "我的录音.wav"
        assert media.file_path.startswith("assets/audio/")
        assert media.file_size == len(wav)
        media_path = media.file_path
    assert (storage.project_dir(project_id) / media_path).is_file()

    document = _get_document(client, project_id)
    generated = next(
        asset
        for asset in document["assets"]
        if asset["media_id"] == body["media_id"]
    )
    assert generated["type"] == "audio"
    assert generated["name"] == "我的录音.wav"
    assert generated["availability"] == "online"
    # Without ffprobe the bootstrap cannot probe the duration; with ffprobe it
    # rounds to the same 1000 ms. Neither case may fail the test environment.
    assert generated["duration_ms"] in (None, 1000)


def test_recording_default_and_sanitized_names(recording_api, project_media) -> None:
    client, _ = recording_api
    project_id, _ = project_media
    url = f"/api/projects/{project_id}/editing/recordings"
    wav = _wav_bytes(500)

    defaulted = client.post(url, files={"file": ("blob.wav", wav, "audio/wav")})
    assert defaulted.status_code == 201, defaulted.text
    default_body = defaulted.json()
    assert re.fullmatch(r"录音-\d{8}-\d{6}\.wav", default_body["file_name"])
    assert default_body["name"] == default_body["file_name"][:-4]
    assert default_body["duration_ms"] == 500

    sanitized = client.post(
        url,
        files={"file": ("blob.wav", wav, "audio/wav")},
        data={"name": "../非法/录:音*?.wav"},
    )
    assert sanitized.status_code == 201, sanitized.text
    sanitized_body = sanitized.json()
    assert sanitized_body["file_name"] == "录_音__.wav"
    assert sanitized_body["name"] == "录_音__"


def test_recording_invalid_formats_are_rejected(recording_api, project_media) -> None:
    client, _ = recording_api
    project_id, _ = project_media
    url = f"/api/projects/{project_id}/editing/recordings"

    cases = [
        ("garbage.wav", b"not a wav file"),
        ("empty.wav", b""),
        ("rate44.wav", _wav_bytes(500, rate=44100)),
        ("8bit.wav", _wav_bytes(500, sampwidth=1)),
        ("6ch.wav", _wav_bytes(500, channels=6)),
        ("truncated.wav", _wav_bytes(500)[:20]),
    ]
    for filename, payload in cases:
        response = client.post(
            url, files={"file": (filename, payload, "audio/wav")}
        )
        assert response.status_code == 415, (filename, response.text)
        detail = response.json()["detail"]
        assert "录音必须为 48000Hz 16-bit PCM WAV" in detail


def test_recording_duration_and_size_limits(recording_api, project_media) -> None:
    client, configure = recording_api
    project_id, _ = project_media
    url = f"/api/projects/{project_id}/editing/recordings"

    configure(max_recording_duration_ms=500)
    too_long = client.post(
        url, files={"file": ("long.wav", _wav_bytes(1000), "audio/wav")}
    )
    assert too_long.status_code == 422, too_long.text
    assert "时长超过上限" in too_long.json()["detail"]

    configure(max_recording_bytes=256)
    too_big = client.post(
        url, files={"file": ("big.wav", _wav_bytes(1000), "audio/wav")}
    )
    assert too_big.status_code == 413, too_big.text
    assert "大小限制" in too_big.json()["detail"]

    configure()
    zero_frames = client.post(
        url, files={"file": ("zero.wav", _wav_bytes(0), "audio/wav")}
    )
    assert zero_frames.status_code == 422, zero_frames.text
    assert "录音内容为空" in zero_frames.json()["detail"]


def test_recording_custom_name_and_asset_rename(
    recording_api, project_media, storage
) -> None:
    client, _ = recording_api
    project_id, _ = project_media
    base = f"/api/projects/{project_id}/editing"

    uploaded = client.post(
        f"{base}/recordings",
        files={"file": ("raw.wav", _wav_bytes(1000), "audio/wav")},
        data={"name": "采访素材"},
    )
    assert uploaded.status_code == 201, uploaded.text
    uploaded_body = uploaded.json()
    assert uploaded_body["file_name"] == "采访素材.wav"
    assert uploaded_body["name"] == "采访素材"

    # The first load bootstraps the document; the next load normalizes the
    # audio asset's analysis cache and bumps the revision once. Settle first.
    _get_document(client, project_id)
    document = _get_document(client, project_id)
    asset = next(
        entry
        for entry in document["assets"]
        if entry["media_id"] == uploaded_body["media_id"]
    )
    assert asset["name"] == "采访素材.wav"
    revision_before = document["revision"]
    asset_url = f"{base}/assets/{asset['id']}"

    renamed = client.patch(
        asset_url,
        json={"name": "  改名后的素材  ", "expected_revision": revision_before},
    )
    assert renamed.status_code == 200, renamed.text
    renamed_body = renamed.json()
    assert renamed_body["id"] == asset["id"]
    assert renamed_body["name"] == "改名后的素材"
    assert renamed_body["media_id"] == uploaded_body["media_id"]
    assert renamed_body["revision"] == revision_before + 1

    after = _get_document(client, project_id)
    assert after["revision"] == renamed_body["revision"]
    asset_after = next(
        entry for entry in after["assets"] if entry["id"] == asset["id"]
    )
    assert asset_after["name"] == "改名后的素材"

    stored_payload = json.loads(
        storage.editing_document_path(project_id).read_text(encoding="utf-8-sig")
    )
    disk_asset = next(
        entry
        for entry in stored_payload["assets"]["items"]
        if entry["id"] == asset["id"]
    )
    assert disk_asset["name"] == "改名后的素材"

    conflict = client.patch(
        asset_url,
        json={"name": "又改名", "expected_revision": revision_before},
    )
    assert conflict.status_code == 409, conflict.text

    for blank in ("", "   "):
        rejected = client.patch(asset_url, json={"name": blank})
        assert rejected.status_code == 422, rejected.text

    missing = client.patch(
        f"{base}/assets/ast_ffffffffffff", json={"name": "不存在"}
    )
    assert missing.status_code == 404, missing.text


def test_recording_clip_auto_places_on_free_audio_track_and_undo(
    recording_api, project_media
) -> None:
    client, _ = recording_api
    project_id, _ = project_media

    uploaded = client.post(
        f"/api/projects/{project_id}/editing/recordings",
        files={"file": ("rec.wav", _wav_bytes(1000), "audio/wav")},
        data={"name": "录音片段"},
    )
    assert uploaded.status_code == 201, uploaded.text
    duration_ms = uploaded.json()["duration_ms"]
    assert duration_ms == 1000

    document = _get_document(client, project_id)
    asset = next(
        entry
        for entry in document["assets"]
        if entry["media_id"] == uploaded.json()["media_id"]
    )
    assert asset["type"] == "audio"
    tracks_before = _audio_tracks(document)
    assert len(tracks_before) == 1
    a1_id = tracks_before[0]["id"]

    ops = _clip_operation(asset["id"], duration_ms=duration_ms, name="录音1")
    first = _post_transaction(
        client,
        project_id,
        operations=ops,
        expected_revision=document["sequences"][0]["revision"],
        idempotency_key="recording:test-1",
    )
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["valid"] is True
    assert first_body["idempotent_replay"] is False
    assert len(first_body["created_items"]) == 1
    created1 = first_body["created_items"][0]
    assert created1["timeline_start_ms"] == 1000
    assert created1["timeline_end_ms"] == 1000 + duration_ms
    assert created1["duration_ms"] == duration_ms
    a1_after = next(
        track for track in first_body["sequence"]["tracks"] if track["id"] == a1_id
    )
    assert len(a1_after["items"]) == 1
    item1_id = a1_after["items"][0]["id"]
    sequence_revision = first_body["sequence"]["revision"]
    revision_after_first = first_body["revision"]

    replay = _post_transaction(
        client,
        project_id,
        operations=ops,
        expected_revision=document["sequences"][0]["revision"],
        idempotency_key="recording:test-1",
    )
    assert replay.status_code == 200, replay.text
    replay_body = replay.json()
    assert replay_body["idempotent_replay"] is True
    assert replay_body["created_items"] == []
    assert replay_body["revision"] == revision_after_first
    after_replay = _get_document(client, project_id)
    assert after_replay["revision"] == revision_after_first
    assert sum(len(track["items"]) for track in _audio_tracks(after_replay)) == 1

    second = _post_transaction(
        client,
        project_id,
        operations=_clip_operation(
            asset["id"], duration_ms=duration_ms, name="录音2"
        ),
        expected_revision=sequence_revision,
        idempotency_key="recording:test-2",
    )
    assert second.status_code == 200, second.text
    second_body = second.json()
    assert second_body["valid"] is True
    assert len(second_body["created_items"]) == 1
    created2 = second_body["created_items"][0]
    assert created2["id"] != item1_id
    assert created2["timeline_start_ms"] == 1000
    assert created2["timeline_end_ms"] == 1000 + duration_ms
    audio_after_second = [
        track
        for track in second_body["sequence"]["tracks"]
        if track["type"] == "audio"
    ]
    assert len(audio_after_second) == 2
    a1_still = next(track for track in audio_after_second if track["id"] == a1_id)
    assert [item["id"] for item in a1_still["items"]] == [item1_id]
    other_track = next(
        track for track in audio_after_second if track["id"] != a1_id
    )
    assert [item["id"] for item in other_track["items"]] == [created2["id"]]
    assert other_track["items"][0]["timeline_end_ms"] - other_track["items"][0][
        "timeline_start_ms"
    ] == duration_ms
    new_track_id = other_track["id"]

    undo = client.post(f"/api/projects/{project_id}/editing/undo")
    assert undo.status_code == 200, undo.text
    restored = undo.json()
    restored_audio = [
        track
        for track in restored["sequences"][0]["tracks"]
        if track["type"] == "audio"
    ]
    assert len(restored_audio) == 1
    assert restored_audio[0]["id"] == a1_id
    assert [item["id"] for item in restored_audio[0]["items"]] == [item1_id]
    assert all(
        track["id"] != new_track_id
        for track in restored["sequences"][0]["tracks"]
    )
    persisted = _get_document(client, project_id)
    persisted_audio = _audio_tracks(persisted)
    assert len(persisted_audio) == 1
    assert [item["id"] for item in persisted_audio[0]["items"]] == [item1_id]
