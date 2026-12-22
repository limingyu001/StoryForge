from __future__ import annotations

import json
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


class RenderStats:
    """Optional per-stage wall-clock timings for one render.

    Disabled by default. When enabled, timings are accumulated with
    perf_counter and written as render_stats.json next to the output.
    Nested stages (for example decode inside compose) are reported
    independently; their percentages can therefore add up to more than 100%.
    """

    SCHEMA = "storyforge.render_stats/1"

    def __init__(self) -> None:
        self._stages: dict[str, dict[str, float | int]] = {}
        self._started = time.perf_counter()

    def reset(self) -> None:
        self._stages.clear()
        self._started = time.perf_counter()

    def add(self, name: str, seconds: float) -> None:
        entry = self._stages.get(name)
        if entry is None:
            self._stages[name] = {"seconds": float(seconds), "calls": 1}
            return
        entry["seconds"] = float(entry["seconds"]) + float(seconds)
        entry["calls"] = int(entry["calls"]) + 1

    @contextmanager
    def timer(self, name: str) -> Iterator[None]:
        started = time.perf_counter()
        try:
            yield
        finally:
            self.add(name, time.perf_counter() - started)

    def to_dict(
        self,
        *,
        width: int,
        height: int,
        fps: int,
        frames: int,
        duration_ms: int,
        render_seconds: float,
    ) -> dict[str, Any]:
        total = max(0.0, float(render_seconds))
        stages: dict[str, dict[str, float | int]] = {}
        for name, entry in sorted(self._stages.items()):
            seconds = float(entry["seconds"])
            stages[name] = {
                "seconds": round(seconds, 6),
                "calls": int(entry["calls"]),
                "pct_of_total": round(seconds / total * 100.0, 2)
                if total > 0
                else 0.0,
            }
        return {
            "schema": self.SCHEMA,
            "width": int(width),
            "height": int(height),
            "fps": int(fps),
            "frames": int(frames),
            "duration_ms": int(duration_ms),
            "render_seconds": round(total, 6),
            "ms_per_frame": round(total / frames * 1000.0, 3)
            if frames > 0
            else None,
            "realtime_factor": round(total / (duration_ms / 1000.0), 3)
            if duration_ms > 0
            else None,
            "stages": stages,
        }

    def write(
        self,
        path: Path,
        *,
        width: int,
        height: int,
        fps: int,
        frames: int,
        duration_ms: int,
        render_seconds: float,
    ) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = self.to_dict(
            width=width,
            height=height,
            fps=fps,
            frames=frames,
            duration_ms=duration_ms,
            render_seconds=render_seconds,
        )
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return path
