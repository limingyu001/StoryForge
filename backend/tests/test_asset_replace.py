from __future__ import annotations

import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from app.models.media_file import MediaFile

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg is required for asset replacement tests",
)


def _make_video(path: Path, seconds: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=160x90:rate=10:duration={seconds}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(path),
        ],
        check=True,
    )


def _make_wav(path: Path, seconds: float = 1.0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rate = 48000
    count = int(rate * seconds)
    samples = (0.2 * np.sin(2 * np.pi * 440 * np.arange(count) / rate)).astype(
        np.float32
    )
    stereo = np.stack([samples, samples], axis=1)
    pcm = (stereo * 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm.tobytes())


def _video_bytes(path: Path) -> bytes:
    return path.read_bytes()


def _replace(
    client,
    project_id: str,
    asset_id: str,
    *,
    file_name: str,
    data: bytes,
    content_type: str = "video/mp4",
    clamp: bool = False,
    expected_revision: int | None = None,
):
    params: dict[str, str] = {}
    if clamp:
        params["clamp"] = "true"
    if expected_revision is not None:
        params["expected_revision"] = str(expected_revision)
    return client.put(
        f"/api/projects/{project_id}/assets/{asset_id}/content",
        params=params,
        files={"file": (file_name, data, content_type)},
    )


def _document(client, project_id: str) -> dict:
    response = client.get(f"/api/projects/{project_id}/editing")
    assert response.status_code == 200
    return response.json()


def _media(db, media_id: str) -> MediaFile:
    media = db.get(MediaFile, media_id)
    assert media is not None
    return media


def _first_clip(document: dict) -> dict:
    return next(
        item
        for track in document["sequences"][0]["tracks"]
        if track["type"] == "video"
        for item in track["items"]
    )


def _setup_two_second_clip(
    api_client, project_id, storage, tmp_path
) -> tuple[dict, dict, dict]:
    source = storage.project_dir(project_id) / "source" / "video.mp4"
    _make_video(source, 2)
    document = _document(api_client, project_id)
    asset = document["assets"][0]
    sequence_id = document["sequences"][0]["id"]
    added = api_client.post(
        f"/api/projects/{project_id}/editing/sequences/{sequence_id}/items",
        json={
            "asset_id": asset["id"],
            "source_in_ms": 0,
            "source_out_ms": 2000,
            "timeline_start_ms": 0,
            "link_audio": False,
            "expected_revision": document["sequences"][0]["revision"],
        },
    )
    assert added.status_code == 201, added.text
    return asset, added.json(), _document(api_client, project_id)


def test_replace_asset_keeps_ids_and_timeline(
    api_client, project_media, storage, sqlite_factory, tmp_path
) -> None:
    project_id, _ = project_media
    asset, mutation, document = _setup_two_second_clip(
        api_client, project_id, storage, tmp_path
    )
    clip_before = _first_clip(document)
    with sqlite_factory() as db:
        old_media = _media(db, asset["media_id"])
        old_path = old_media.file_path
        old_size = old_media.file_size
    assert old_size > 0

    new_file = tmp_path / "replacement.mp4"
    _make_video(new_file, 3)
    response = _replace(
        api_client,
        project_id,
        asset["id"],
        file_name="replacement.mp4",
        data=_video_bytes(new_file),
        expected_revision=mutation["revision"],
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["asset"]["id"] == asset["id"]
    assert payload["asset"]["media_id"] == asset["media_id"]
    assert payload["asset"]["duration_ms"] >= 2900
    assert payload["affected_item_ids"] == []
    assert payload["clamped"] is False

    after = _document(api_client, project_id)
    clip_after = _first_clip(after)
    assert clip_after["id"] == clip_before["id"]
    assert clip_after["source"]["in_ms"] == 0
    assert clip_after["source"]["out_ms"] == 2000

    with sqlite_factory() as db:
        media = _media(db, asset["media_id"])
        assert media.file_path != old_path
        assert media.file_name == "replacement.mp4"
        assert media.file_type == "video"
        new_path = media.file_path
    project_dir = storage.project_dir(project_id)
    assert (project_dir / new_path).is_file()
    assert not (project_dir / old_path).exists()


def test_short_replacement_rejected_without_clamp(
    api_client, project_media, storage, sqlite_factory, tmp_path
) -> None:
    project_id, _ = project_media
    asset, mutation, document = _setup_two_second_clip(
        api_client, project_id, storage, tmp_path
    )
    with sqlite_factory() as db:
        old_media = _media(db, asset["media_id"])
        old_path = old_media.file_path

    new_file = tmp_path / "short.mp4"
    _make_video(new_file, 1)
    response = _replace(
        api_client,
        project_id,
        asset["id"],
        file_name="short.mp4",
        data=_video_bytes(new_file),
        expected_revision=mutation["revision"],
    )
    assert response.status_code == 422
    assert "clamp" in response.text

    after = _document(api_client, project_id)
    assert after["assets"][0]["duration_ms"] >= 1900
    assert _first_clip(after)["source"]["out_ms"] == 2000
    with sqlite_factory() as db:
        assert _media(db, asset["media_id"]).file_path == old_path
    assert (storage.project_dir(project_id) / old_path).is_file()


def test_short_replacement_clamps_out_points(
    api_client, project_media, storage, tmp_path
) -> None:
    project_id, _ = project_media
    asset, mutation, document = _setup_two_second_clip(
        api_client, project_id, storage, tmp_path
    )
    clip_id = _first_clip(document)["id"]
    new_file = tmp_path / "short.mp4"
    _make_video(new_file, 1)
    response = _replace(
        api_client,
        project_id,
        asset["id"],
        file_name="short.mp4",
        data=_video_bytes(new_file),
        clamp=True,
        expected_revision=mutation["revision"],
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["clamped"] is True
    assert payload["affected_item_ids"] == [clip_id]
    assert payload["warnings"]

    after = _document(api_client, project_id)
    assert after["assets"][0]["duration_ms"] >= 900
    assert _first_clip(after)["source"]["out_ms"] == 1000


def test_replace_rejects_type_mismatch_and_keeps_old_content(
    api_client, project_media, storage, sqlite_factory, tmp_path
) -> None:
    project_id, _ = project_media
    asset, mutation, _document_before = _setup_two_second_clip(
        api_client, project_id, storage, tmp_path
    )
    with sqlite_factory() as db:
        old_path = _media(db, asset["media_id"]).file_path

    wav = tmp_path / "voice.wav"
    _make_wav(wav)
    response = _replace(
        api_client,
        project_id,
        asset["id"],
        file_name="voice.wav",
        data=wav.read_bytes(),
        content_type="audio/wav",
        expected_revision=mutation["revision"],
    )
    assert response.status_code == 422

    with sqlite_factory() as db:
        assert _media(db, asset["media_id"]).file_path == old_path
    assert (storage.project_dir(project_id) / old_path).is_file()
    assert _document(api_client, project_id)["assets"][0]["duration_ms"] >= 1900


def test_replace_revision_conflict_restores_old_state(
    api_client, project_media, storage, sqlite_factory, tmp_path
) -> None:
    project_id, _ = project_media
    asset, _mutation, _document_before = _setup_two_second_clip(
        api_client, project_id, storage, tmp_path
    )
    with sqlite_factory() as db:
        old_path = _media(db, asset["media_id"]).file_path

    new_file = tmp_path / "replacement.mp4"
    _make_video(new_file, 3)
    source_dir = storage.project_dir(project_id) / "source"
    before_files = sorted(path.name for path in source_dir.iterdir())
    response = _replace(
        api_client,
        project_id,
        asset["id"],
        file_name="replacement.mp4",
        data=_video_bytes(new_file),
        expected_revision=999,
    )
    assert response.status_code == 409

    with sqlite_factory() as db:
        assert _media(db, asset["media_id"]).file_path == old_path
    assert sorted(path.name for path in source_dir.iterdir()) == before_files
    assert (storage.project_dir(project_id) / old_path).is_file()


def test_replace_rejects_invalid_content(
    api_client, project_media, storage, sqlite_factory, tmp_path
) -> None:
    project_id, _ = project_media
    asset, mutation, _ = _setup_two_second_clip(
        api_client, project_id, storage, tmp_path
    )
    with sqlite_factory() as db:
        old_path = _media(db, asset["media_id"]).file_path
    response = _replace(
        api_client,
        project_id,
        asset["id"],
        file_name="broken.mp4",
        data=b"this is not a video",
        expected_revision=mutation["revision"],
    )
    assert response.status_code == 415
    with sqlite_factory() as db:
        assert _media(db, asset["media_id"]).file_path == old_path
    assert (storage.project_dir(project_id) / old_path).is_file()