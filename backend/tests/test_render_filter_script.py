from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import PROJECT_ROOT
from app.rendering.engine import EnginePlan, execute_plan


def _find_ffmpeg() -> Path | None:
    env = os.environ.get("FFMPEG_BIN")
    if env and Path(env).is_file():
        return Path(env)
    bundled = PROJECT_ROOT / "build" / "phase4" / "stage" / "bin" / (
        "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    )
    if bundled.is_file():
        return bundled
    found = shutil.which("ffmpeg")
    return Path(found) if found else None


def test_execute_plan_passes_long_filter_graph_via_file(tmp_path: Path) -> None:
    ffmpeg = _find_ffmpeg()
    if ffmpeg is None:
        pytest.skip("ffmpeg is required for render filter script test")
    encoders = subprocess.run(
        [str(ffmpeg), "-hide_banner", "-encoders"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    ).stdout
    encoder = "libopenh264" if "libopenh264" in encoders else "libx264"

    # >32k characters would exceed Windows CreateProcess command-line limits.
    steps = 2200
    filters = ["[0:v]format=yuv420p[v0]"]
    for index in range(steps):
        filters.append(f"[v{index}]null[v{index + 1}]")
    filter_complex = ";".join(filters)
    assert len(filter_complex) > 32767

    workdir = tempfile.TemporaryDirectory(prefix="sf-filter-script-", ignore_cleanup_errors=True)
    plan = EnginePlan(
        inputs=[("-f", "lavfi", "-i", "testsrc=size=64x64:rate=10:duration=0.2")],
        filter_complex=filter_complex,
        video_label=f"v{steps}",
        duration_ms=200,
        width=64,
        height=64,
        fps=10,
        total_frames=2,
        cwd=Path(workdir.name),
        workdir=workdir,
    )
    output = tmp_path / "long_filter_out.mp4"
    try:
        execute_plan(
            plan,
            output_path=output,
            config=SimpleNamespace(
                ffmpeg_bin=str(ffmpeg),
                render_video_encoder=encoder,
                render_video_preset="veryfast",
            ),
            audio_path=None,
            cover_path=None,
            video_bitrate_kbps=300,
            progress=None,
        )
        assert output.is_file() and output.stat().st_size > 0
        script_path = Path(workdir.name) / "filter_complex.txt"
        assert script_path.is_file()
        assert script_path.read_text(encoding="utf-8") == filter_complex
    finally:
        plan.cleanup()
