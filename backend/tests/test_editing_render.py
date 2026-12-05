from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from app.models.project import Project
from app.editing.schema import (
    ClipItem,
    EffectInstance,
    EffectParam,
    ItemTransform,
    TransformKeyframe,
)
from app.rendering.service import RenderService
from app.schemas.editing import AddItemRequest, TextVisualStyle


pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg is required for render tests",
)


def _make_video(path: Path) -> None:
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
            "testsrc=size=320x180:rate=30",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-t",
            "2",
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


def _call(service, session_factory, project_id, operation):
    with session_factory() as db:
        project = db.get(Project, project_id)
        return operation(db, project)


def test_render_short_timeline(
    sqlite_factory, storage, project_media, analysis_run, editing_service, editing_config
) -> None:
    project_id, _ = project_media
    source = storage.project_dir(project_id) / "source" / "video.mp4"
    _make_video(source)

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        document = loaded.document
        asset_id = document.assets.items[0].id
        sequence_id = document.sequences[0].id

    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_in_ms=0,
                source_out_ms=2000,
                link_audio=True,
                expected_revision=1,
            ),
        ),
    )
    assert added.created_item is not None
    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                kind="text",
                content="导出测试",
                role="title",
                duration_ms=1800,
                timeline_start_ms=100,
                text_style=TextVisualStyle(
                    font={
                        "family": "Arial",
                        "size_px": 96,
                        "weight": 700,
                        "italic": False,
                    },
                    fill={"color": "#FFFFFF", "opacity": 1},
                    stroke={"color": "#000000", "width_px": 4, "opacity": 1},
                    shadow={
                        "color": "#000000",
                        "opacity": 0.6,
                        "blur_px": 8,
                        "offset_x_px": 4,
                        "offset_y_px": 4,
                    },
                    background={"color": "#000000", "opacity": 0.3, "padding_px": 12},
                    position={"x_pct": 50, "y_pct": 50, "anchor": "center"},
                    alignment="center",
                    line_height=1.2,
                    max_chars_per_line=10,
                ),
                transform=ItemTransform(
                    x=80,
                    y=-40,
                    scale=1.1,
                    opacity=1.0,
                    keyframes={
                        "opacity": [
                            TransformKeyframe(at_ms=0, value=0.0),
                            TransformKeyframe(at_ms=800, value=1.0),
                        ]
                    },
                ),
                expected_revision=2,
            ),
        ),
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        document = loaded.document

    video_item = next(
        item
        for track in document.sequences[0].tracks
        if track.type == "video"
        for item in track.items
        if isinstance(item, ClipItem)
    )
    video_item.effects.append(
        EffectInstance(
            id="fx_0123456789ab",
            type="mono",
            enabled=True,
            params={"strength": EffectParam(mode="static", value=1.0)},
        )
    )

    cover_id = "cvr_0123456789ab"
    cover_image = storage.project_dir(project_id) / "cover-source.jpg"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x3366cc:size=640x360",
            "-frames:v",
            "1",
            str(cover_image),
        ],
        check=True,
    )
    storage.save_cover_image(project_id, cover_id, cover_image.read_bytes())

    service = RenderService(storage, editing_config)
    preview = service.preview_cover(project_id, document, 500)
    assert preview.startswith(b"\x89PNG")
    job = service.start(
        project_id,
        document,
        revision=document.meta.revision,
        cover={"mode": "image", "cover_id": cover_id},
        width=640,
        height=360,
        fps=24,
        video_bitrate_kbps=1800,
    )
    job_id = job["job_id"]

    deadline = time.monotonic() + 120
    status = job
    while time.monotonic() < deadline:
        status = service.jobs.read_status(project_id, job_id) or status
        if status.get("status") in {"completed", "failed"}:
            break
        time.sleep(0.2)
    assert status["status"] == "completed", status.get("traceback") or status.get("error") or status
    output = service.output_path(project_id, job_id)
    assert output.is_file() and output.stat().st_size > 0

    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,codec_name,width,height,avg_frame_rate:stream_disposition=attached_pic",
            "-of",
            "json",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(probe.stdout)
    video_streams = [
        stream for stream in payload["streams"] if stream["codec_type"] == "video"
    ]
    audio_streams = [
        stream for stream in payload["streams"] if stream["codec_type"] == "audio"
    ]
    assert len(video_streams) == 2
    main_video = next(
        stream
        for stream in video_streams
        if not stream.get("disposition", {}).get("attached_pic")
    )
    cover_stream = next(
        stream
        for stream in video_streams
        if stream.get("disposition", {}).get("attached_pic")
    )
    assert main_video["width"] == 640
    assert main_video["height"] == 360
    assert main_video["avg_frame_rate"] == "24/1"
    assert cover_stream["codec_name"] == "mjpeg"
    assert audio_streams
    assert float(payload["format"]["duration"]) >= 1.8
    assert status["cover"] == "cover.jpg"
    assert status["video_bitrate_kbps"] == 1800
    assert status["estimated_size_bytes"] > 0
    assert status["size_bytes"] == output.stat().st_size
    assert service.cover_output_path(project_id, job_id).is_file()

    frame_path = output.with_suffix(".frame.png")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-ss",
            "0.6",
            "-i",
            str(output),
            "-frames:v",
            "1",
            str(frame_path),
        ],
        check=True,
    )
    from PIL import Image

    with Image.open(frame_path) as frame:
        rgb = frame.convert("RGB")
        pixels = [
            rgb.getpixel((x, y))
            for x in range(0, rgb.width, 80)
            for y in range(0, rgb.height, 60)
        ]
    colored = [pixel for pixel in pixels if max(pixel) > 20]
    assert colored
    assert all(max(pixel) - min(pixel) <= 2 for pixel in colored)
    frame_path.unlink(missing_ok=True)