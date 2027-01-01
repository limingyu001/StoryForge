from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import PROJECT_ROOT
from app.services.media_proxy_service import (
    MediaProxyService,
    classify_probe,
)


def _find_tools() -> tuple[Path, Path] | None:
    env_ffmpeg = os.environ.get("FFMPEG_BIN")
    env_ffprobe = os.environ.get("FFPROBE_BIN")
    if env_ffmpeg and env_ffprobe:
        ffmpeg = Path(env_ffmpeg)
        ffprobe = Path(env_ffprobe)
        if ffmpeg.is_file() and ffprobe.is_file():
            return ffmpeg, ffprobe
    bundled = PROJECT_ROOT / "build" / "phase4" / "stage" / "bin"
    ffmpeg = bundled / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    ffprobe = bundled / ("ffprobe.exe" if os.name == "nt" else "ffprobe")
    if ffmpeg.is_file() and ffprobe.is_file():
        return ffmpeg, ffprobe
    which_ffmpeg = shutil.which("ffmpeg")
    which_ffprobe = shutil.which("ffprobe")
    if which_ffmpeg and which_ffprobe:
        return Path(which_ffmpeg), Path(which_ffprobe)
    return None


@pytest.fixture(scope="session")
def tools_bin() -> tuple[Path, Path]:
    found = _find_tools()
    if found is None:
        pytest.skip("bundled or system ffmpeg/ffprobe is required for proxy tests")
    return found


def _config(ffmpeg: Path, ffprobe: Path, **overrides):
    values = {
        "media_proxy_enabled": True,
        "media_proxy_max_workers": 1,
        "media_proxy_max_long_edge": 1280,
        "media_proxy_max_bitrate_kbps": 3000,
        "media_proxy_min_bitrate_kbps": 600,
        "media_proxy_audio_bitrate_kbps": 128,
        "media_proxy_gop_seconds": 1.0,
        "ffmpeg_bin": str(ffmpeg),
        "ffprobe_bin": str(ffprobe),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.fixture
def service_factory(storage, tools_bin):
    services: list[MediaProxyService] = []

    def factory(**overrides):
        project_id = "project_" + uuid.uuid4().hex[:12]
        storage.create_project_structure(project_id)
        service = MediaProxyService(
            storage=storage,
            config=_config(*tools_bin, **overrides),
        )
        services.append(service)
        return service, project_id

    yield factory
    for service in services:
        service.shutdown()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _put_source(storage, project_id: str, source: Path, name: str = "video.mp4") -> tuple[Path, str]:
    destination = storage.project_dir(project_id) / "source" / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    return destination, _sha256(destination)


def _run_ffmpeg(ffmpeg: Path, args: list[str]) -> None:
    completed = subprocess.run(
        [str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
    )
    if completed.returncode != 0:
        pytest.skip(f"fixture ffmpeg command failed: {completed.stderr[-300:]}")


def _make_hevc(ffmpeg: Path, path: Path, *, seconds: float = 2.0, width: int = 320, height: int = 192) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg(
        ffmpeg,
        [
            "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate=30:duration={seconds}",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds}",
            "-c:v", "libkvazaar", "-b:v", "300k", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-shortest",
            str(path),
        ],
    )
    return path


def _make_h264_direct(ffmpeg: Path, path: Path, *, seconds: float = 1.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg(
        ffmpeg,
        [
            "-f", "lavfi", "-i", f"testsrc2=size=320x192:rate=30:duration={seconds}",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds}",
            "-c:v", "libopenh264", "-b:v", "300k", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-shortest",
            str(path),
        ],
    )
    return path


def _make_rotated_hevc(ffmpeg: Path, base: Path, path: Path) -> Path:
    _run_ffmpeg(ffmpeg, ["-display_rotation", "90", "-i", str(base), "-c", "copy", str(path)])
    return path


def _make_vfr_shifted_hevc(ffmpeg: Path, directory: Path, path: Path) -> Path:
    vfr_mkv = directory / "vfr_source.mkv"
    _run_ffmpeg(
        ffmpeg,
        [
            "-f", "lavfi", "-i", "testsrc2=size=320x192:rate=30:duration=3",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=5",
            "-vf", "settb=AVTB,setpts='if(lt(N,45), N*1000000/30, 1500000 + (N-45)*1000000/15)'",
            "-fps_mode", "vfr",
            "-c:v", "libkvazaar", "-b:v", "300k", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-t", "5",
            str(vfr_mkv),
        ],
    )
    _run_ffmpeg(
        ffmpeg,
        ["-i", str(vfr_mkv), "-c", "copy", "-output_ts_offset", "3.5", str(path)],
    )
    return path


def _ffprobe(ffprobe: Path, path: Path) -> dict:
    completed = subprocess.run(
        [str(ffprobe), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def _video_stream(probe: dict) -> dict:
    return next(s for s in probe["streams"] if s.get("codec_type") == "video")


def _audio_stream(probe: dict) -> dict | None:
    return next((s for s in probe["streams"] if s.get("codec_type") == "audio"), None)


def _keyframe_times(ffprobe: Path, path: Path) -> list[float]:
    completed = subprocess.run(
        [
            str(ffprobe), "-v", "error", "-select_streams", "v:0",
            "-skip_frame", "nokey", "-show_entries", "frame=best_effort_timestamp_time",
            "-of", "csv=p=0", str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    return [float(line.strip()) for line in completed.stdout.splitlines() if line.strip()]


def _wait_status(service, project_id, media_id, relative_path, sha, timeout=90.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = service.get_status(
            project_id,
            media_id,
            relative_path=relative_path,
            file_type="video",
            content_sha256=sha,
        )
        if last["status"] in {"direct", "ready", "failed"}:
            return last
        time.sleep(0.05)
    pytest.fail(f"timed out waiting for proxy status: {last}")


def _proxy_files(storage, project_id: str) -> list[Path]:
    directory = storage.project_dir(project_id) / "proxies"
    if not directory.is_dir():
        return []
    return sorted(directory.glob("*.mp4"))


def _base_probe() -> dict:
    return {
        "format": {
            "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
            "duration": "10.000000",
            "start_time": "0.000000",
        },
        "streams": [
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": "h264",
                "pix_fmt": "yuv420p",
                "profile": "High",
                "width": 1920,
                "height": 1080,
                "avg_frame_rate": "30/1",
                "r_frame_rate": "30/1",
                "start_time": "0.000000",
                "duration": "10.000000",
            },
            {
                "index": 1,
                "codec_type": "audio",
                "codec_name": "aac",
                "sample_rate": "48000",
                "channels": 2,
                "start_time": "0.000000",
                "duration": "10.000000",
            },
        ],
    }


def test_classify_probe_direct_and_unsupported_variants() -> None:
    direct = classify_probe(_base_probe(), ".mp4")
    assert direct.required is False
    assert direct.start_time == 0.0

    for mutate in (
        lambda p: p["streams"][0].update(codec_name="hevc"),
        lambda p: p["streams"][0].update(pix_fmt="yuv420p10le"),
        lambda p: p["streams"][0].update(pix_fmt="yuv422p"),
        lambda p: p["streams"][0].update(codec_name="prores"),
        lambda p: p["streams"][0].update(profile="High 10"),
        lambda p: p["streams"][0].update(color_transfer="smpte2084"),
        lambda p: p["streams"][1].update(codec_name="ac3"),
        lambda p: p["format"].update(format_name="matroska,webm"),
    ):
        probe = _base_probe()
        mutate(probe)
        decision = classify_probe(probe, ".mp4")
        assert decision.required is True, probe
    assert classify_probe(_base_probe(), ".mkv").required is True


def test_h264_direct_uses_original_without_proxy(storage, service_factory, tools_bin, tmp_path) -> None:
    ffmpeg, ffprobe = tools_bin
    source_file = _make_h264_direct(ffmpeg, tmp_path / "direct.mp4")
    service, project_id = service_factory()
    destination, sha = _put_source(storage, project_id, source_file)
    media_id = "media_" + uuid.uuid4().hex[:12]

    status = _wait_status(service, project_id, media_id, "source/video.mp4", sha)
    assert status["status"] == "direct", status
    assert status["required"] is False
    assert status["revision"].startswith("direct-")
    assert _proxy_files(storage, project_id) == []

    preview_path, preview_status = service.get_preview_file(
        project_id,
        media_id,
        relative_path="source/video.mp4",
        file_type="video",
        content_sha256=sha,
    )
    assert preview_status["status"] == "direct"
    assert preview_path == destination
    assert _sha256(preview_path) == sha


def test_hevc_sample_generates_proxy_1s_gop_and_h264_aac(
    storage, service_factory, tools_bin, tmp_path
) -> None:
    ffmpeg, ffprobe = tools_bin
    sample = PROJECT_ROOT / "backend" / "analysis_engine" / "vedio" / "gqq视频3.mp4"
    if not sample.is_file():
        pytest.skip("repository HEVC sample is missing")
    service, project_id = service_factory()
    destination, sha = _put_source(storage, project_id, sample)
    media_id = "media_" + uuid.uuid4().hex[:12]
    source_probe = _ffprobe(ffprobe, destination)
    source_duration = float(source_probe["format"]["duration"])

    first = service.schedule(
        project_id, media_id, relative_path="source/video.mp4", file_type="video", content_sha256=sha
    )
    assert first["status"] in {"queued", "generating", "ready"}
    status = _wait_status(service, project_id, media_id, "source/video.mp4", sha)
    assert status["status"] == "ready", status
    assert status["required"] is True
    assert status["error"] is None
    assert status["progress"] == 100.0
    assert service.params_version() in status["revision"]

    proxy_files = _proxy_files(storage, project_id)
    assert len(proxy_files) == 1
    proxy_path = proxy_files[0]
    assert sha in proxy_path.name
    assert service.params_version() in proxy_path.name
    assert _sha256(destination) == sha

    probe = _ffprobe(ffprobe, proxy_path)
    video = _video_stream(probe)
    audio = _audio_stream(probe)
    assert video["codec_name"] == "h264"
    assert video["pix_fmt"] == "yuv420p"
    assert int(video["width"]) == 960 and int(video["height"]) == 540
    assert video["avg_frame_rate"] == "30/1"
    assert audio is not None and audio["codec_name"] == "aac"
    proxy_duration = float(probe["format"]["duration"])
    assert abs(proxy_duration - source_duration) <= 0.15
    assert abs(float(probe["format"].get("start_time", 0))) <= 0.1

    keyframes = _keyframe_times(ffprobe, proxy_path)
    assert len(keyframes) >= int(source_duration) - 1
    assert keyframes[0] <= 0.05
    gaps = [b - a for a, b in zip(keyframes, keyframes[1:])]
    assert gaps and max(gaps) <= 1.05, keyframes

    # Second call reuses the cached file and does not create a second proxy.
    again = service.get_status(
        project_id, media_id, relative_path="source/video.mp4", file_type="video", content_sha256=sha
    )
    assert again["status"] == "ready"
    assert again["revision"] == status["revision"]
    assert _proxy_files(storage, project_id) == [proxy_path]

    preview_path, preview_status = service.get_preview_file(
        project_id, media_id, relative_path="source/video.mp4", file_type="video", content_sha256=sha
    )
    assert preview_status["status"] == "ready"
    assert preview_path == proxy_path


def test_proxy_preserves_rotation_metadata(storage, service_factory, tools_bin, tmp_path) -> None:
    ffmpeg, ffprobe = tools_bin
    base = _make_hevc(ffmpeg, tmp_path / "base.mp4")
    rotated = _make_rotated_hevc(ffmpeg, base, tmp_path / "rotated.mov")
    rotated_probe = _ffprobe(ffprobe, rotated)
    assert any(
        abs(float(item.get("rotation", 0))) == 90.0
        for item in _video_stream(rotated_probe).get("side_data_list") or []
    )

    service, project_id = service_factory()
    destination, sha = _put_source(storage, project_id, rotated)
    media_id = "media_" + uuid.uuid4().hex[:12]
    status = _wait_status(service, project_id, media_id, "source/video.mp4", sha)
    assert status["status"] == "ready", status
    proxy_probe = _ffprobe(ffprobe, _proxy_files(storage, project_id)[0])
    video = _video_stream(proxy_probe)
    rotations = [
        abs(float(item.get("rotation", 0)))
        for item in video.get("side_data_list") or []
    ]
    assert 90.0 in rotations, video
    assert int(video["width"]) == 320 and int(video["height"]) == 192




def test_full_range_yuvj420p_source_generates_limited_range_proxy(
    storage, service_factory, tools_bin, tmp_path
) -> None:
    ffmpeg, ffprobe = tools_bin
    source = tmp_path / "full_range.mp4"
    _run_ffmpeg(
        ffmpeg,
        [
            "-f", "lavfi", "-i", "testsrc2=size=320x192:rate=30:duration=1",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1",
            "-vf", "scale=in_range=tv:out_range=pc,format=yuvj420p",
            "-color_range", "pc",
            "-c:v", "libkvazaar", "-b:v", "300k", "-pix_fmt", "yuvj420p",
            "-c:a", "aac", "-b:a", "96k", "-shortest",
            str(source),
        ],
    )
    source_probe = _ffprobe(ffprobe, source)
    assert _video_stream(source_probe)["pix_fmt"] == "yuvj420p"

    service, project_id = service_factory()
    _destination, sha = _put_source(storage, project_id, source)
    media_id = "media_" + uuid.uuid4().hex[:12]
    status = _wait_status(service, project_id, media_id, "source/video.mp4", sha)
    assert status["status"] == "ready", status
    proxy_probe = _ffprobe(ffprobe, _proxy_files(storage, project_id)[0])
    proxy_video = _video_stream(proxy_probe)
    assert proxy_video["codec_name"] == "h264"
    assert proxy_video["pix_fmt"] == "yuv420p"
    # FFmpeg may omit color_range when it equals the limited-range default.
    assert proxy_video.get("color_range") != "pc"
    assert _audio_stream(proxy_probe) is not None


def test_vfr_nonzero_start_is_normalized_without_tail_truncation(
    storage, service_factory, tools_bin, tmp_path
) -> None:
    ffmpeg, ffprobe = tools_bin
    source = _make_vfr_shifted_hevc(ffmpeg, tmp_path, tmp_path / "vfr_shift.mp4")
    source_probe = _ffprobe(ffprobe, source)
    source_video = _video_stream(source_probe)
    source_audio = _audio_stream(source_probe)
    assert float(source_probe["format"]["start_time"]) > 3.0
    decision = classify_probe(source_probe, ".mp4")
    assert decision.required is True
    assert decision.vfr is True
    assert decision.start_time > 3.0

    service, project_id = service_factory()
    destination, sha = _put_source(storage, project_id, source)
    media_id = "media_" + uuid.uuid4().hex[:12]
    status = _wait_status(service, project_id, media_id, "source/video.mp4", sha)
    assert status["status"] == "ready", status
    proxy_probe = _ffprobe(ffprobe, _proxy_files(storage, project_id)[0])
    proxy_video = _video_stream(proxy_probe)
    proxy_audio = _audio_stream(proxy_probe)
    fmt = proxy_probe["format"]

    source_duration = float(source_probe["format"]["duration"])
    proxy_duration = float(fmt["duration"])
    assert abs(proxy_duration - source_duration) <= 0.25
    assert proxy_duration >= source_duration - 0.25
    assert abs(float(fmt.get("start_time", 0))) <= 0.15
    assert abs(float(proxy_video.get("start_time", 0))) <= 0.15
    assert proxy_audio is not None
    assert abs(float(proxy_audio.get("start_time", 0))) <= 0.15
    assert abs(float(proxy_audio["duration"]) - float(source_audio["duration"])) <= 0.25

    # The relative A/V start offset must be preserved after normalization.
    source_av_offset = float(source_video["start_time"]) - float(source_audio["start_time"])
    proxy_av_offset = float(proxy_video["start_time"]) - float(proxy_audio["start_time"])
    assert abs(proxy_av_offset - source_av_offset) <= 0.1

    # CFR conversion must not drop the tail: compare the decoded frame span
    # against the source frame span and check the last frame reaches the end.
    def _frame_timestamps(path: Path) -> list[float]:
        completed = subprocess.run(
            [
                str(ffprobe), "-v", "error", "-select_streams", "v:0",
                "-show_entries", "frame=best_effort_timestamp_time", "-of", "csv=p=0",
                str(path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        assert completed.returncode == 0, completed.stderr
        return sorted(float(x) for x in completed.stdout.splitlines() if x.strip())

    proxy_fps = float(proxy_video["avg_frame_rate"].split("/")[0]) / float(
        proxy_video["avg_frame_rate"].split("/")[1]
    )
    assert proxy_fps == pytest.approx(float(decision.fps), rel=0.02)
    source_timestamps = _frame_timestamps(source)
    proxy_timestamps = _frame_timestamps(_proxy_files(storage, project_id)[0])
    assert source_timestamps and proxy_timestamps
    source_span = source_timestamps[-1] - source_timestamps[0]
    proxy_span = proxy_timestamps[-1] - proxy_timestamps[0]
    assert abs(proxy_span - source_span) <= (2.0 / proxy_fps)
    assert proxy_timestamps[0] <= 0.15
    assert proxy_timestamps[-1] >= proxy_span - (1.5 / proxy_fps)


def test_param_version_invalidates_and_scales_long_edge(
    storage, service_factory, tools_bin, tmp_path
) -> None:
    ffmpeg, ffprobe = tools_bin
    source = _make_hevc(ffmpeg, tmp_path / "wide.mp4", width=640, height=360)
    service, project_id = service_factory(media_proxy_max_long_edge=1280)
    destination, sha = _put_source(storage, project_id, source)
    media_id = "media_" + uuid.uuid4().hex[:12]
    first = _wait_status(service, project_id, media_id, "source/video.mp4", sha)
    assert first["status"] == "ready"
    first_version = service.params_version()
    first_file = _proxy_files(storage, project_id)[0]

    second_service = MediaProxyService(
        storage=storage,
        config=_config(ffmpeg, ffprobe, media_proxy_max_long_edge=320),
    )
    try:
        assert second_service.params_version() != first_version
        second = _wait_status(second_service, project_id, media_id, "source/video.mp4", sha)
        assert second["status"] == "ready", second
        proxy_files = _proxy_files(storage, project_id)
        assert len(proxy_files) == 1
        assert proxy_files[0] != first_file
        assert not first_file.exists()
        probe = _ffprobe(ffprobe, proxy_files[0])
        video = _video_stream(probe)
        assert int(video["width"]) == 320 and int(video["height"]) == 180
    finally:
        second_service.shutdown()


def test_failure_marker_retry_and_cleanup(storage, service_factory, tools_bin, tmp_path) -> None:
    ffmpeg, ffprobe = tools_bin
    source = _make_hevc(ffmpeg, tmp_path / "fail.mp4")
    service, project_id = service_factory()
    _destination, sha = _put_source(storage, project_id, source)
    media_id = "media_" + uuid.uuid4().hex[:12]

    original_resolver = service._resolve_encoders
    calls = {"count": 0}

    def flaky_resolver():
        calls["count"] += 1
        if calls["count"] == 1:
            return []
        return original_resolver()

    service._resolve_encoders = flaky_resolver  # type: ignore[method-assign]
    failed = _wait_status(service, project_id, media_id, "source/video.mp4", sha)
    assert failed["status"] == "failed"
    assert failed["error"]
    proxies_dir = storage.project_dir(project_id) / "proxies"
    failed_markers = list(proxies_dir.glob("*.failed.json"))
    assert len(failed_markers) == 1

    retried = service.retry(
        project_id, media_id, relative_path="source/video.mp4", file_type="video", content_sha256=sha
    )
    assert retried["status"] in {"queued", "generating", "ready"}
    ready = _wait_status(service, project_id, media_id, "source/video.mp4", sha)
    assert ready["status"] == "ready", ready
    assert not failed_markers[0].exists()
    proxy_path = _proxy_files(storage, project_id)[0]
    assert calls["count"] >= 2

    service.remove_media(project_id, media_id, content_sha256=sha, keep_hashes={sha})
    assert proxy_path.is_file()
    service.remove_media(project_id, media_id, content_sha256=sha, keep_hashes=set())
    assert not proxy_path.exists()
    assert _proxy_files(storage, project_id) == []


def test_api_proxy_status_preview_and_original_content(
    api_client, project_media, storage, sqlite_factory, tools_bin, tmp_path
) -> None:
    from app.api.deps import get_media_proxy_service
    from app.main import app
    from app.models.media_file import MediaFile

    ffmpeg, ffprobe = tools_bin
    project_id, media_id = project_media
    source_path = storage.project_dir(project_id) / "source" / "video.mp4"
    original_bytes = source_path.read_bytes()

    service = MediaProxyService(storage=storage, config=_config(ffmpeg, ffprobe))
    app.dependency_overrides[get_media_proxy_service] = lambda: service
    try:
        # HEVC media must produce a proxy for preview only.
        hevc_source = _make_hevc(ffmpeg, tmp_path / "api_hevc.mp4")
        shutil.copyfile(hevc_source, source_path)
        hevc_bytes = source_path.read_bytes()
        sha = hashlib.sha256(hevc_bytes).hexdigest()
        with sqlite_factory() as db:
            media = db.get(MediaFile, media_id)
            assert media is not None
            media.file_size = len(hevc_bytes)
            media.content_sha256 = sha
            db.commit()

        response = api_client.get(f"/api/projects/{project_id}/media/{media_id}/proxy")
        assert response.status_code == 200, response.text
        payload = response.json()
        while payload["status"] in {"queued", "generating"}:
            time.sleep(0.1)
            payload = api_client.get(
                f"/api/projects/{project_id}/media/{media_id}/proxy"
            ).json()
        assert payload["status"] == "ready", payload

        preview = api_client.get(
            f"/api/projects/{project_id}/media/{media_id}/content",
            params={"preview": 1, "v": payload["revision"]},
        )
        assert preview.status_code == 200, preview.text
        assert preview.headers["content-type"].startswith("video/mp4")
        proxy_files = _proxy_files(storage, project_id)
        assert len(proxy_files) == 1
        assert preview.content == proxy_files[0].read_bytes()
        assert preview.content != hevc_bytes

        original = api_client.get(
            f"/api/projects/{project_id}/media/{media_id}/content"
        )
        assert original.status_code == 200
        assert original.content == hevc_bytes

        batch = api_client.get(f"/api/projects/{project_id}/proxy-status")
        assert batch.status_code == 200
        assert batch.json()["items"][media_id]["status"] == "ready"

        # Replace with a direct-play H.264 file: proxy cache becomes obsolete,
        # status turns direct and no proxy file is produced for it.
        h264_source = _make_h264_direct(ffmpeg, tmp_path / "api_h264.mp4")
        shutil.copyfile(h264_source, source_path)
        direct_bytes = source_path.read_bytes()
        direct_sha = hashlib.sha256(direct_bytes).hexdigest()
        with sqlite_factory() as db:
            media = db.get(MediaFile, media_id)
            assert media is not None
            media.file_size = len(direct_bytes)
            media.content_sha256 = direct_sha
            db.commit()
        service.replace_media(
            project_id,
            media_id,
            old_content_sha256=sha,
            relative_path="source/video.mp4",
            file_type="video",
            content_sha256=direct_sha,
        )
        payload = api_client.get(
            f"/api/projects/{project_id}/media/{media_id}/proxy"
        ).json()
        while payload["status"] in {"queued", "generating"}:
            time.sleep(0.05)
            payload = api_client.get(
                f"/api/projects/{project_id}/media/{media_id}/proxy"
            ).json()
        assert payload["status"] == "direct", payload
        assert _proxy_files(storage, project_id) == []
        direct_preview = api_client.get(
            f"/api/projects/{project_id}/media/{media_id}/content",
            params={"preview": 1},
        )
        assert direct_preview.status_code == 200
        assert direct_preview.content == direct_bytes
    finally:
        service.shutdown()


def test_export_and_analysis_paths_stay_on_original(storage, tools_bin, project_media, sqlite_factory, tmp_path) -> None:
    from app.models.media_file import MediaFile
    from app.rendering.resources import asset_file_path

    # The helper below only needs a real Path and the project-relative source.
    ffmpeg, ffprobe = tools_bin
    project_id, media_id = project_media
    source_path = storage.project_dir(project_id) / "source" / "video.mp4"
    shutil.copyfile(_make_hevc(ffmpeg, tmp_path / "export_src.mp4"), source_path)
    sha = _sha256(source_path)
    with sqlite_factory() as db:
        media = db.get(MediaFile, media_id)
        assert media is not None
        media.file_size = source_path.stat().st_size
        media.content_sha256 = sha
        db.commit()
        assert storage.get_media_path(project_id, media.file_path) == source_path

    service = MediaProxyService(storage=storage, config=_config(ffmpeg, ffprobe))
    try:
        status = _wait_status(service, project_id, media_id, "source/video.mp4", sha)
        assert status["status"] == "ready"
        proxies_dir = storage.project_dir(project_id) / "proxies"
        proxy_path = next(proxies_dir.glob("*.mp4"))
        assert proxy_path != source_path

        # The rendering resource resolver keeps pointing at the original source.
        from app.editing.schema import AssetSource, EditingAsset
        from app.editing.time import utc_now_iso

        now = utc_now_iso()
        asset = EditingAsset(
            id="ast_" + "a" * 12,
            type="video",
            name="video.mp4",
            source=AssetSource(
                kind="uploaded",
                media_id=media_id,
                relative_path="source/video.mp4",
                sha256=sha,
                size_bytes=source_path.stat().st_size,
            ),
            created_at=now,
            updated_at=now,
        )
        resolved = asset_file_path(storage, project_id, asset)
        assert resolved == source_path
        assert resolved != proxy_path
    finally:
        service.shutdown()


def test_api_delete_media_cleans_proxy_files(
    api_client, project_media, storage, sqlite_factory, tools_bin, tmp_path
) -> None:
    from app.api.deps import get_media_proxy_service
    from app.main import app
    from app.models.media_file import MediaFile

    ffmpeg, ffprobe = tools_bin
    project_id, media_id = project_media
    source_path = storage.project_dir(project_id) / "source" / "video.mp4"
    shutil.copyfile(_make_hevc(ffmpeg, tmp_path / "delete_hevc.mp4"), source_path)
    sha = _sha256(source_path)
    with sqlite_factory() as db:
        media = db.get(MediaFile, media_id)
        assert media is not None
        media.file_size = source_path.stat().st_size
        media.content_sha256 = None
        db.commit()

    service = MediaProxyService(storage=storage, config=_config(ffmpeg, ffprobe))
    app.dependency_overrides[get_media_proxy_service] = lambda: service
    try:
        api_client.get(f"/api/projects/{project_id}/editing")
        payload = api_client.get(
            f"/api/projects/{project_id}/media/{media_id}/proxy"
        ).json()
        while payload["status"] in {"queued", "generating"}:
            time.sleep(0.05)
            payload = api_client.get(
                f"/api/projects/{project_id}/media/{media_id}/proxy"
            ).json()
        assert payload["status"] == "ready", payload
        proxy_files = _proxy_files(storage, project_id)
        assert len(proxy_files) == 1
        assert _sha256(proxy_files[0])
        editing = api_client.get(f"/api/projects/{project_id}/editing").json()
        revision = editing["revision"]

        response = api_client.delete(
            f"/api/projects/{project_id}/media/{media_id}",
            params={"expected_revision": revision, "idempotency_key": "delete-proxy-media"},
        )
        assert response.status_code == 204, response.text
        assert not proxy_files[0].exists()
        assert _proxy_files(storage, project_id) == []
    finally:
        service.shutdown()
