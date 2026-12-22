from __future__ import annotations

import json
import shutil
import subprocess
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from app.editing.schema import (
    AssetAnalysis,
    AssetProbe,
    AssetSource,
    ClipItem,
    ClipSource,
    EditingAsset,
)
from app.models.media_file import MediaFile
from app.models.project import Project
from app.rendering.audio_mix import render_audio_mix
from app.rendering.service import RenderService
from app.services.timeline_subtitles import TimelineSubtitleService
from app.schemas.editing import AddItemRequest
from editing_helpers import (
    NOW,
    PROJECT_ID,
    make_document,
)

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg is required for render tests",
)


def _make_video(path: Path, seconds: float = 2.0) -> None:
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
            f"testsrc=size=320x180:rate=30:duration={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=48000:duration={seconds}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
    )


def _make_split_silence_wav(path: Path, seconds: float = 2.0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rate = 48000
    count = int(rate * seconds)
    times = np.arange(count) / rate
    mono = np.where(
        times < seconds / 2,
        0.0,
        0.5 * np.sin(2 * np.pi * 440 * times),
    ).astype(np.float32)
    stereo = np.stack([mono, mono], axis=1)
    pcm = (stereo * 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm.tobytes())


def _rms(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        data = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2")
    samples = data.astype(np.float32) / 32767.0
    return float(np.sqrt(np.mean(samples * samples)))


def test_render_audio_range_offsets_samples(storage, editing_config) -> None:
    project_id = PROJECT_ID
    storage.create_project_structure(project_id)
    _make_split_silence_wav(
        storage.project_dir(project_id) / "source" / "audio.wav"
    )
    asset = EditingAsset(
        id="ast_" + "1" * 12,
        type="audio",
        name="audio.wav",
        source=AssetSource(
            kind="uploaded",
            media_id="media_" + "b" * 12,
            relative_path="source/audio.wav",
            size_bytes=1024,
            probe=AssetProbe(duration_ms=2000, has_audio=True),
        ),
        analysis=AssetAnalysis(status="missing"),
        created_at=NOW,
        updated_at=NOW,
    )
    document = make_document(assets=[asset], items=[])
    sequence = document.sequences[0]
    audio_track = next(track for track in sequence.tracks if track.type == "audio")
    audio_track.items = [
        ClipItem(
            id="itm_" + "2" * 12,
            timeline_start_ms=0,
            source=ClipSource(
                asset_id=asset.id, in_ms=0, out_ms=2000
            ),
            created_at=NOW,
            updated_at=NOW,
        )
    ]
    silence = Path(storage.project_dir(project_id)) / "silence.wav"
    speech = Path(storage.project_dir(project_id)) / "speech.wav"
    assert (
        render_audio_mix(
            document,
            project_id=project_id,
            storage=storage,
            config=editing_config,
            output_path=silence,
            duration_ms=1000,
            start_ms=0,
        )
        is True
    )
    assert (
        render_audio_mix(
            document,
            project_id=project_id,
            storage=storage,
            config=editing_config,
            output_path=speech,
            duration_ms=1000,
            start_ms=1000,
        )
        is True
    )
    assert _rms(silence) < 0.02
    assert _rms(speech) > 0.1


def test_timeline_subtitle_service_recognizes_rendered_audio_and_cut_points(
    storage, editing_config, monkeypatch, tmp_path
) -> None:
    storage.create_project_structure(PROJECT_ID)
    _make_split_silence_wav(storage.project_dir(PROJECT_ID) / "source" / "audio.wav")
    asset = EditingAsset(
        id="ast_" + "1" * 12, type="audio", name="audio.wav",
        source=AssetSource(
            kind="uploaded", relative_path="source/audio.wav",
            probe=AssetProbe(duration_ms=2000, has_audio=True),
        ),
        created_at=NOW, updated_at=NOW,
    )
    document = make_document(assets=[asset], items=[])
    sequence = document.sequences[0]
    track = next(track for track in sequence.tracks if track.type == "audio")
    # Reorder the tone and silence. Recognition must receive the edited order.
    track.items = [
        ClipItem(id="itm_" + "2" * 12, timeline_start_ms=0,
                 source=ClipSource(asset_id=asset.id, in_ms=1000, out_ms=2000), created_at=NOW, updated_at=NOW),
        ClipItem(id="itm_" + "3" * 12, timeline_start_ms=1000,
                 source=ClipSource(asset_id=asset.id, in_ms=0, out_ms=1000), created_at=NOW, updated_at=NOW),
    ]
    config = SimpleNamespace(**vars(editing_config), analysis_python=tmp_path / "python",
                             analysis_engine_root=tmp_path, analysis_config=tmp_path / "config.json",
                             analysis_timeout_seconds=30)
    service = TimelineSubtitleService(storage, config)
    original_run = service._run

    def run(command, *, cancelled, error):
        if "--timeline-audio" not in command:
            return original_run(command, cancelled=cancelled, error=error)
        wav_path = Path(command[command.index("--timeline-audio") + 1])
        cuts_path = Path(command[command.index("--cut-points") + 1])
        assert json.loads(cuts_path.read_text(encoding="utf-8")) == [1000]
        with wave.open(str(wav_path), "rb") as handle:
            assert handle.getframerate() == 16000 and handle.getnchannels() == 1
            samples = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2").astype(float)
        assert np.std(samples[:14000]) > 1000
        assert np.std(samples[18000:]) < 20
        (wav_path.parent / "timeline_subtitles.json").write_text(json.dumps({
            "duration_ms": 2000, "status": "ok", "has_speech": True, "warnings": [], "language": "zh-CN",
            "segments": [{"start_ms": 50, "end_ms": 950, "text": "剪后音轨", "status": "ok"}],
        }), encoding="utf-8")

    monkeypatch.setattr(service, "_run", run)
    result = service.transcribe(document, sequence.id, cancelled=lambda: False)
    assert result.status == "ok"
    assert [(cue.start_ms, cue.end_ms, cue.text) for cue in result.cues] == [(50, 950, "剪后音轨")]


def test_range_draft_render_produces_short_small_output(
    sqlite_factory, storage, project_media, editing_service, editing_config
) -> None:
    project_id, _ = project_media
    source = storage.project_dir(project_id) / "source" / "video.mp4"
    _make_video(source, 2)

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        document = loaded.document
        asset_id = document.assets.items[0].id
        sequence_id = document.sequences[0].id

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
        sequence_id = document.sequences[0].id
        added = editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_in_ms=0,
                source_out_ms=2000,
                timeline_start_ms=0,
                link_audio=True,
                expected_revision=document.sequences[0].revision,
            ),
        )
        assert added.sequence is not None
        document = added.document

    service = RenderService(storage, editing_config)
    job = service.start(
        project_id,
        document,
        revision=document.meta.revision,
        quality="draft",
        start_ms=500,
        end_ms=1500,
    )
    assert job["duration_ms"] == 1000
    assert job["start_ms"] == 500
    assert job["end_ms"] == 1500
    assert job["timeline_duration_ms"] == 2000
    assert job["quality"] == "draft"
    assert job["width"] == 960
    assert job["height"] == 540
    assert job["video_bitrate_kbps"] < 2000

    deadline = time.monotonic() + 120
    status = job
    while time.monotonic() < deadline:
        status = service.jobs.read_status(project_id, job["job_id"]) or status
        if status.get("status") in {"completed", "failed"}:
            break
        time.sleep(0.2)
    assert status["status"] == "completed", status.get("traceback") or status

    output = service.output_path(project_id, job["job_id"])
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,width,height",
            "-of",
            "json",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(probe.stdout)
    video = next(
        stream for stream in payload["streams"] if stream["codec_type"] == "video"
    )
    assert video["width"] == 960
    assert video["height"] == 540
    assert 0.7 <= float(payload["format"]["duration"]) <= 1.3
    assert any(
        stream["codec_type"] == "audio" for stream in payload["streams"]
    )


def test_waveform_endpoint_returns_normalized_peaks_and_cache(
    api_client, sqlite_factory, storage, project_media
) -> None:
    project_id, _ = project_media
    media_id = "media_" + "c" * 12
    path = storage.project_dir(project_id) / "source" / "audio.wav"
    _make_split_silence_wav(path, 2)
    with sqlite_factory() as db:
        db.add(
            MediaFile(
                id=media_id,
                project_id=project_id,
                file_name="audio.wav",
                file_path="source/audio.wav",
                file_type="audio",
                file_size=path.stat().st_size,
            )
        )
        db.commit()

    url = f"/api/projects/{project_id}/media/{media_id}/waveform"
    first = api_client.get(url, params={"points": 100})
    assert first.status_code == 200, first.text
    payload = first.json()
    assert payload["points"] == 100
    assert payload["cached"] is False
    assert len(payload["peaks"]) == 100
    assert max(payload["peaks"]) == pytest.approx(1.0)
    assert max(payload["peaks"][:45]) < 0.05
    assert max(payload["peaks"][-45:]) > 0.8
    assert 1900 <= payload["duration_ms"] <= 2100

    cache = (
        storage.project_dir(project_id)
        / "assets"
        / "waveforms"
        / f"{media_id}-100.json"
    )
    assert cache.is_file()

    second = api_client.get(url, params={"points": 100})
    assert second.status_code == 200
    assert second.json()["cached"] is True

    missing = api_client.get(
        f"/api/projects/{project_id}/media/media_{'d' * 12}/waveform"
    )
    assert missing.status_code == 404
