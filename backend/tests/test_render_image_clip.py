from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from app.core.config import PROJECT_ROOT
from app.editing.schema import Transition
from app.rendering.service import RenderService
from editing_helpers import (
    ASSET_ID,
    ITEM_ID,
    NOW,
    make_asset,
    make_document,
    make_item,
)


def _find_tools() -> tuple[Path, Path] | None:
    env_ffmpeg = os.environ.get("FFMPEG_BIN")
    env_ffprobe = os.environ.get("FFPROBE_BIN")
    if env_ffmpeg and env_ffprobe and Path(env_ffmpeg).is_file() and Path(env_ffprobe).is_file():
        return Path(env_ffmpeg), Path(env_ffprobe)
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


def test_render_export_contains_image_clip(project_media, storage, tmp_path) -> None:
    tools = _find_tools()
    if tools is None:
        pytest.skip("ffmpeg/ffprobe required for image clip export test")
    ffmpeg, ffprobe = tools
    encoders = subprocess.run(
        [str(ffmpeg), "-hide_banner", "-encoders"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    ).stdout
    encoder = "libopenh264" if "libopenh264" in encoders else "libx264"

    project_id, _media_id = project_media
    source_dir = storage.project_dir(project_id) / "source"
    source_dir.mkdir(parents=True, exist_ok=True)
    image_path = source_dir / "poster.png"
    Image.new("RGB", (320, 180), (220, 40, 40)).save(image_path)

    image_asset = make_asset(
        asset_id=ASSET_ID,
        name="poster.png",
        relative_path="source/poster.png",
        duration_ms=None,
    )
    image_asset.type = "image"
    clip = make_item(
        item_id=ITEM_ID,
        asset_id=image_asset.id,
        start_ms=0,
        in_ms=0,
        out_ms=2000,
    )
    document = make_document(
        project_id=project_id,
        items=[clip],
        assets=[image_asset],
    )
    config = SimpleNamespace(
        app_version="0.1.0",
        editing_default_fps=30,
        editing_default_width=1920,
        editing_default_height=1080,
        editing_default_sample_rate=48000,
        editing_default_color_space="sdr_rec709",
        editing_default_language="zh-CN",
        ffmpeg_bin=str(ffmpeg),
        ffprobe_bin=str(ffprobe),
        render_video_encoder=encoder,
        render_video_preset="veryfast",
    )
    service = RenderService(storage, config)
    job = service.start(
        project_id,
        document,
        revision=document.meta.revision,
        width=320,
        height=180,
        fps=10,
    )
    job_id = job["job_id"]
    deadline = time.monotonic() + 120
    status = job
    while time.monotonic() < deadline:
        status = service.jobs.read_status(project_id, job_id) or status
        if status.get("status") in {"completed", "failed"}:
            break
        time.sleep(0.1)
    assert status["status"] == "completed", status.get("traceback") or status.get("error") or status
    output = service.output_path(project_id, job_id)
    assert output.is_file() and output.stat().st_size > 0

    probe = json.loads(
        subprocess.check_output(
            [
                str(ffprobe), "-v", "error", "-print_format", "json",
                "-show_entries", "format=duration:stream=codec_type,codec_name,width,height",
                "-of", "json", str(output),
            ],
            text=True,
            encoding="utf-8",
        )
    )
    video = next(s for s in probe["streams"] if s["codec_type"] == "video")
    assert video["width"] == 320 and video["height"] == 180
    assert float(probe["format"]["duration"]) >= 1.8

    frame_path = tmp_path / "frame.png"
    subprocess.run(
        [
            str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error",
            "-ss", "1.0", "-i", str(output), "-frames:v", "1", str(frame_path),
        ],
        check=True,
    )
    with Image.open(frame_path) as frame:
        r, g, b = frame.convert("RGB").getpixel((160, 90))
    assert r > 150 and r > g * 2 and r > b * 2, (r, g, b)

def test_image_cross_dissolve_has_no_black_frames(project_media, storage, tmp_path) -> None:
    tools = _find_tools()
    if tools is None:
        pytest.skip("ffmpeg/ffprobe required for image transition export test")
    ffmpeg, ffprobe = tools
    encoders = subprocess.run(
        [str(ffmpeg), "-hide_banner", "-encoders"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    ).stdout
    encoder = "libopenh264" if "libopenh264" in encoders else "libx264"

    project_id, _media_id = project_media
    source_dir = storage.project_dir(project_id) / "source"
    source_dir.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (320, 180), (210, 50, 50)).save(source_dir / "a.png")
    Image.new("RGB", (320, 180), (50, 50, 210)).save(source_dir / "b.png")
    asset_a = make_asset(
        asset_id="ast_" + "1" * 12,
        media_id="media_" + "1" * 12,
        name="a.png",
        relative_path="source/a.png",
        duration_ms=None,
    )
    asset_a.type = "image"
    asset_b = make_asset(
        asset_id="ast_" + "2" * 12,
        media_id="media_" + "2" * 12,
        name="b.png",
        relative_path="source/b.png",
        duration_ms=None,
    )
    asset_b.type = "image"
    first = make_item(
        item_id="itm_" + "1" * 12,
        asset_id=asset_a.id,
        start_ms=0,
        in_ms=0,
        out_ms=1000,
    )
    second = make_item(
        item_id="itm_" + "2" * 12,
        asset_id=asset_b.id,
        start_ms=1000,
        in_ms=0,
        out_ms=1000,
    )
    document = make_document(
        project_id=project_id,
        items=[first, second],
        assets=[asset_a, asset_b],
    )
    document.sequences[0].transitions.append(
        Transition(
            id="trn_" + "1" * 12,
            track_id=document.sequences[0].tracks[0].id,
            from_item_id=first.id,
            to_item_id=second.id,
            type="cross_dissolve",
            duration_ms=300,
            alignment="center",
            params={"curve": "linear"},
            created_at=NOW,
        )
    )
    config = SimpleNamespace(
        app_version="0.1.0",
        editing_default_fps=30,
        editing_default_width=1920,
        editing_default_height=1080,
        editing_default_sample_rate=48000,
        editing_default_color_space="sdr_rec709",
        editing_default_language="zh-CN",
        ffmpeg_bin=str(ffmpeg),
        ffprobe_bin=str(ffprobe),
        render_video_encoder=encoder,
        render_video_preset="veryfast",
    )
    service = RenderService(storage, config)
    job = service.start(
        project_id,
        document,
        revision=document.meta.revision,
        width=320,
        height=180,
        fps=15,
    )
    job_id = job["job_id"]
    deadline = time.monotonic() + 120
    status = job
    while time.monotonic() < deadline:
        status = service.jobs.read_status(project_id, job_id) or status
        if status.get("status") in {"completed", "failed"}:
            break
        time.sleep(0.1)
    assert status["status"] == "completed", status.get("traceback") or status.get("error") or status
    output = service.output_path(project_id, job_id)
    raw = subprocess.check_output(
        [
            str(ffmpeg), "-v", "error", "-i", str(output),
            "-vf", "scale=32:18,format=rgb24", "-f", "rawvideo", "-",
        ]
    )
    frames = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 18, 32, 3).astype(np.float32)
    assert len(frames) >= 29
    means = frames.mean(axis=(1, 2, 3))
    assert float(means.min()) > 25.0, [round(float(v), 1) for v in means]

