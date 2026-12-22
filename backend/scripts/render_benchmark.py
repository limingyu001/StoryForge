#!/usr/bin/env python3
"""Fixed, read-only benchmarks for the single FFmpeg export engine.

The script loads existing project.json snapshots directly from local storage
and renders into a temporary/output directory. It never edits projects,
snapshots, or render history.

Sample classes
--------------
simple      Real single-track horizontal project (3 video items, 1920x1080).
rich        Real vertical project slice with two subtitle tracks, an art-text
            overlay, two audio tracks, custom filters, and text animation
            (project_fd51df1f38e7, 0-5000 ms).
rich-draft  Same rich slice exported as 540x960 draft.
complex     In-memory fixture derived from the rich project: adds a 500 ms
            centered cross_dissolve at the first cut and sets the second video
            clip speed to 1.25 (0-6000 ms).

Run with the backend virtualenv, for example:
    backend/.venv/Scripts/python.exe backend/scripts/render_benchmark.py --list
    backend/.venv/Scripts/python.exe backend/scripts/render_benchmark.py --cases rich,rich-draft
    backend/.venv/Scripts/python.exe backend/scripts/render_benchmark.py --repeat 3
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.editing.schema import EditingDocument, Transition  # noqa: E402
from app.effect_library.registry import (  # noqa: E402
    build_effect_library,
    set_effect_library,
)
from app.rendering.engine import render_video  # noqa: E402
from app.storage.local import LocalStorageService  # noqa: E402

SCHEMA = "storyforge.render_benchmark/3"


@dataclass(frozen=True)
class BenchmarkCase:
    name: str
    project_id: str
    start_ms: int
    end_ms: int
    width: int
    height: int
    fps: int
    bitrate_kbps: int
    fixture: str = ""
    description: str = ""


CASES: tuple[BenchmarkCase, ...] = (
    BenchmarkCase(
        name="simple",
        project_id="project_5de29b63b75c",
        start_ms=0,
        end_ms=5000,
        width=1920,
        height=1080,
        fps=30,
        bitrate_kbps=6000,
        description="Single video track, 3 real clips on a 1920x1080 timeline",
    ),
    BenchmarkCase(
        name="rich",
        project_id="project_fd51df1f38e7",
        start_ms=0,
        end_ms=5000,
        width=1080,
        height=1920,
        fps=30,
        bitrate_kbps=6000,
        description="Video+filters, art_text overlay, 2 subtitle tracks, 2 audio tracks",
    ),
    BenchmarkCase(
        name="rich-draft",
        project_id="project_fd51df1f38e7",
        start_ms=0,
        end_ms=5000,
        width=540,
        height=960,
        fps=30,
        bitrate_kbps=700,
        description="Same rich slice at draft resolution 540x960",
    ),
    BenchmarkCase(
        name="complex",
        project_id="project_fd51df1f38e7",
        start_ms=0,
        end_ms=6000,
        width=1080,
        height=1920,
        fps=30,
        bitrate_kbps=6000,
        fixture="complex",
        description="Rich fixture + 500ms centered cross_dissolve + second clip speed 1.25",
    ),
)
CASE_BY_NAME = {case.name: case for case in CASES}
COMPLEX_TRANSITION_ID = "trn_000000000001"
COMPLEX_FIXTURE_STAMP = "2026-12-21T00:00:00.000Z"


def build_config() -> SimpleNamespace:
    resvg = BACKEND_ROOT / "bin" / "resvg.exe"
    resvg_value = str(resvg) if resvg.is_file() else "resvg"
    return SimpleNamespace(
        app_version="0.1.0",
        ffmpeg_bin="ffmpeg",
        ffprobe_bin="ffprobe",
        resvg_bin=resvg_value,
        resolved_resvg_bin=resvg_value,
        resvg_timeout_seconds=20.0,
        editing_default_font_path="",
        resolved_editing_default_font_path=None,
        render_stats_enabled=False,
        render_video_encoder="libx264",
        render_video_preset="veryfast",
    )


def build_storage(storage_root: Path) -> LocalStorageService:
    image_extensions = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}
    audio_extensions = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}
    return LocalStorageService(
        root=storage_root,
        max_upload_size_bytes=2 * 1024 * 1024 * 1024,
        allowed_extensions={
            ".mp4",
            ".mov",
            ".avi",
            ".mkv",
            ".webm",
            ".m4v",
            *audio_extensions,
            *image_extensions,
        },
        audio_extensions=audio_extensions,
        image_extensions=image_extensions,
    )


def configure_effect_library(storage_root: Path) -> None:
    asset_library = storage_root.parent / "asset_library"
    set_effect_library(
        build_effect_library(asset_library if asset_library.is_dir() else None)
    )


def apply_complex_fixture(document: EditingDocument) -> list[str]:
    sequence = document.sequences[0]
    video_track = next(
        (track for track in sequence.tracks if track.type == "video"), None
    )
    if video_track is None or len(video_track.items) < 2:
        raise RuntimeError("complex fixture requires two video clips")
    first, second = video_track.items[0], video_track.items[1]
    sequence.transitions = [
        transition
        for transition in sequence.transitions
        if transition.id != COMPLEX_TRANSITION_ID
    ]
    sequence.transitions.append(
        Transition(
            id=COMPLEX_TRANSITION_ID,
            track_id=video_track.id,
            from_item_id=first.id,
            to_item_id=second.id,
            type="cross_dissolve",
            duration_ms=500,
            alignment="center",
            params={"curve": "linear"},
            created_at=COMPLEX_FIXTURE_STAMP,
        )
    )
    second.speed = 1.25
    return [
        f"cross_dissolve 500ms center {first.id} -> {second.id}",
        f"video clip {second.id} speed=1.25 (fixture only; stored project untouched)",
    ]


def load_document(storage_root: Path, case: BenchmarkCase) -> EditingDocument:
    path = storage_root / case.project_id / "editing" / "project.json"
    if not path.is_file():
        raise SystemExit(
            f"缺少样本工程：{path}。请确认在本仓库的 storage/projects 下运行。"
        )
    document = EditingDocument.model_validate(
        json.loads(path.read_text(encoding="utf-8"))
    )
    if case.fixture == "complex":
        apply_complex_fixture(document)
    return document


def run_case(
    case: BenchmarkCase,
    *,
    storage_root: Path,
    output_dir: Path,
    config: SimpleNamespace,
    repeat: int,
) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    document = load_document(storage_root, case)
    storage = build_storage(storage_root)
    runs = []
    for index in range(1, repeat + 1):
        output_path = output_dir / f"{case.name}_{index}.mp4"
        stats_path = output_dir / f"{case.name}_{index}.stats.json"
        started = time.perf_counter()
        result = render_video(
            document,
            project_id=case.project_id,
            storage=storage,
            config=config,
            output_path=output_path,
            width=case.width,
            height=case.height,
            fps=case.fps,
            video_bitrate_kbps=case.bitrate_kbps,
            start_ms=case.start_ms,
            end_ms=case.end_ms,
            cover_path=None,
            progress=lambda _value, _message: None,
            collect_stats=True,
            stats_path=stats_path,
        )
        wall_seconds = time.perf_counter() - started
        stats = (
            json.loads(stats_path.read_text(encoding="utf-8"))
            if stats_path.is_file()
            else {}
        )
        runs.append(
            {
                "engine": result.engine,
                "output_bytes": output_path.stat().st_size
                if output_path.is_file()
                else 0,
                "wall_seconds": round(wall_seconds, 3),
                "render_seconds": stats.get("render_seconds"),
                "ms_per_frame": stats.get("ms_per_frame"),
                "realtime_factor": stats.get("realtime_factor"),
                "stages": stats.get("stages", {}),
                "output_path": str(output_path),
                "stats_path": str(stats_path),
            }
        )
    render_values = [
        float(run["render_seconds"])
        for run in runs
        if run.get("render_seconds") is not None
    ]
    wall_values = [float(run["wall_seconds"]) for run in runs]
    ms_values = [
        float(run["ms_per_frame"])
        for run in runs
        if run.get("ms_per_frame") is not None
    ]
    return {
        "schema": SCHEMA,
        "case": case.name,
        "project_id": case.project_id,
        "description": case.description,
        "fixture": case.fixture or None,
        "spec": {
            "range_ms": [case.start_ms, case.end_ms],
            "width": case.width,
            "height": case.height,
            "fps": case.fps,
            "video_bitrate_kbps": case.bitrate_kbps,
        },
        "runs": runs,
        "run_count": len(runs),
        "render_seconds_p50": round(_percentile(render_values, 0.50), 3)
        if render_values
        else None,
        "render_seconds_p95": round(_percentile(render_values, 0.95), 3)
        if render_values
        else None,
        "wall_seconds_p50": round(_percentile(wall_values, 0.50), 3)
        if wall_values
        else None,
        "wall_seconds_p95": round(_percentile(wall_values, 0.95), 3)
        if wall_values
        else None,
        "ms_per_frame_p50": round(_percentile(ms_values, 0.50), 2)
        if ms_values
        else None,
    }


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * fraction
    low = int(math.floor(position))
    high = min(low + 1, len(ordered) - 1)
    weight = position - low
    return ordered[low] * (1 - weight) + ordered[high] * weight


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="list cases and exit")
    parser.add_argument("--cases", default="all", help="comma-separated case names")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--output-dir", default="")
    parser.add_argument("--storage-root", default=str(ROOT / "storage" / "projects"))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.list:
        for case in CASES:
            print(
                f"{case.name}: {case.project_id} "
                f"{case.width}x{case.height}@{case.fps} {case.bitrate_kbps}k "
                f"[{case.start_ms}-{case.end_ms}ms] {case.description}"
            )
        return 0
    names = (
        list(CASE_BY_NAME)
        if args.cases.strip().lower() == "all"
        else [name.strip() for name in args.cases.split(",") if name.strip()]
    )
    unknown = [name for name in names if name not in CASE_BY_NAME]
    if unknown:
        raise SystemExit(f"未知样本：{', '.join(unknown)}")
    storage_root = Path(args.storage_root).resolve()
    configure_effect_library(storage_root)
    config = build_config()
    output_dir = (
        Path(args.output_dir).resolve()
        if args.output_dir
        else Path(__file__).resolve().parent / "benchmark_output"
    )
    summaries = []
    for name in names:
        case = CASE_BY_NAME[name]
        summary = run_case(
            case,
            storage_root=storage_root,
            output_dir=output_dir,
            config=config,
            repeat=max(1, args.repeat),
        )
        summaries.append(summary)
        print(
            f"[benchmark] {case.name}: P50={summary['render_seconds_p50']}s "
            f"P95={summary['render_seconds_p95']}s "
            f"ms/frame={summary['ms_per_frame_p50']}"
        )
    report = {
        "schema": SCHEMA,
        "engine": "ffmpeg",
        "cases": summaries,
    }
    report_path = output_dir / "benchmark_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[benchmark] report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
