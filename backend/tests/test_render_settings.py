from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.rendering.service import (
    default_video_bitrate_kbps,
    estimate_size_bytes,
)
from app.schemas.editing import RenderCreateRequest
from app.schemas.project import ProjectCreate


def test_render_request_accepts_custom_output() -> None:
    request = RenderCreateRequest(
        width=1080,
        height=1920,
        fps=25,
        video_bitrate_kbps=4500,
    )
    assert request.width == 1080
    assert request.height == 1920
    assert request.fps == 25
    assert request.video_bitrate_kbps == 4500


@pytest.mark.parametrize(
    "payload",
    [
        {"width": 1080},
        {"height": 1920},
        {"width": 1081, "height": 1920},
        {"width": 1080, "height": 1919},
        {"width": 8194, "height": 1080},
        {"width": 1080, "height": 1920, "fps": 0},
        {"width": 1080, "height": 1920, "video_bitrate_kbps": 50},
    ],
)
def test_render_request_rejects_invalid_output(payload: dict) -> None:
    with pytest.raises(ValidationError):
        RenderCreateRequest(**payload)


def test_render_request_accepts_range_and_quality() -> None:
    request = RenderCreateRequest(
        quality="draft", start_ms=1000, end_ms=2500
    )
    assert request.quality == "draft"
    assert request.start_ms == 1000
    assert request.end_ms == 2500


@pytest.mark.parametrize(
    "payload",
    [
        {"quality": "ultra"},
        {"start_ms": 2000, "end_ms": 2000},
        {"start_ms": 3000, "end_ms": 1000},
        {"start_ms": -1},
    ],
)
def test_render_request_rejects_invalid_range_or_quality(
    payload: dict,
) -> None:
    with pytest.raises(ValidationError):
        RenderCreateRequest(**payload)


def test_project_create_requires_orientation() -> None:
    with pytest.raises(ValidationError):
        ProjectCreate(name="没有方向")
    with pytest.raises(ValidationError):
        ProjectCreate(name="方向非法", orientation="wide")
    project = ProjectCreate(name="竖屏项目", orientation="portrait")
    assert project.orientation == "portrait"


def test_size_estimate_uses_video_and_audio_bitrate() -> None:
    # 10 s at 8 Mbps video + 192 kbps audio = 10.24 MB before overhead.
    estimated = estimate_size_bytes(10_000, 8000, 192)
    assert 10_500_000 < estimated < 10_900_000


def test_default_bitrate_scales_with_pixels_and_fps() -> None:
    assert default_video_bitrate_kbps(1920, 1080, 30) == 6000
    assert default_video_bitrate_kbps(1920, 1080, 60) == 12_500
    assert default_video_bitrate_kbps(640, 360, 24) == 2000