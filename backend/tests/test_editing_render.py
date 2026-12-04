from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from app.models.project import Project
from app.editing.schema import ItemTransform, TransformKeyframe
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

    service = RenderService(storage, editing_config)
    job = service.start(project_id, document, revision=document.meta.revision)
    job_id = job["job_id"]

    deadline = time.monotonic() + 120
    status = job
    while time.monotonic() < deadline:
        status = service.jobs.read_status(project_id, job_id) or status
        if status.get("status") in {"completed", "failed"}:
            break
        time.sleep(0.2)
    assert status["status"] == "completed", status
    output = service.output_path(project_id, job_id)
    assert output.is_file() and output.stat().st_size > 0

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
    streams = {stream["codec_type"]: stream for stream in payload["streams"]}
    assert streams["video"]["width"] == 1920
    assert streams["video"]["height"] == 1080
    assert "audio" in streams
    assert float(payload["format"]["duration"]) >= 1.8