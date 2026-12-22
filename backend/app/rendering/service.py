from __future__ import annotations

import logging
import queue
import re
import threading
import time
import traceback
from io import BytesIO
from pathlib import Path
from typing import Any

from app.editing.ids import COVER_ID_PATTERN, new_id
from app.editing.schema import EditingDocument, sequence_duration_ms
from app.editing.time import utc_now_iso
from app.rendering.covers import fit_cover
from app.rendering.engine import render_frame, render_video
from app.rendering.jobs import RenderJobStore
from app.storage.local import LocalStorageService

AUDIO_BITRATE_KBPS = 192
ASPECT_RATIO_TOLERANCE = 0.005
logger = logging.getLogger(__name__)


def default_video_bitrate_kbps(width: int, height: int, fps: int) -> int:
    """A practical default that keeps 1080p30 around 6-7 Mbps."""
    pixels_per_second = max(1, width) * max(1, height) * max(1, fps)
    bitrate = round(pixels_per_second * 0.10 / 1000 / 500) * 500
    return max(2000, min(40_000, int(bitrate)))


def _draft_dimension(value: int) -> int:
    halved = max(16, int(value) // 2)
    return halved if halved % 2 == 0 else max(16, halved - 1)


def estimate_size_bytes(
    duration_ms: int, video_bitrate_kbps: int, audio_bitrate_kbps: int
) -> int:
    seconds = max(0, duration_ms) / 1000
    bits = (video_bitrate_kbps + audio_bitrate_kbps) * 1000 * seconds
    return int(bits / 8 * 1.03)


def aspect_ratio_matches(
    project_width: int,
    project_height: int,
    out_width: int,
    out_height: int,
    tolerance: float = ASPECT_RATIO_TOLERANCE,
) -> bool:
    """Return True when output keeps the project's aspect ratio.

    Authoring geometry lives in the project frame; exporting a different
    aspect ratio would stretch text and shift every off-centre element.
    Presets such as 854x480 (0.08% off 16:9) stay accepted via tolerance.
    """
    if min(project_width, project_height, out_width, out_height) <= 0:
        return False
    project_ratio = project_width / project_height
    out_ratio = out_width / out_height
    return abs(out_ratio - project_ratio) / project_ratio <= tolerance


class RenderService:
    """Filesystem-backed render jobs, executed in a daemon thread."""

    def __init__(self, storage: LocalStorageService, config: Any) -> None:
        self.storage = storage
        self.config = config
        self.jobs = RenderJobStore(storage)
        self.active: set[str] = set()
        # Rendering is CPU/memory heavy. A single worker serializes jobs so a
        # double-click or several projects cannot start multiple 1080p
        # renders at once; queued jobs still report as ``queued``.
        self._queue: queue.Queue = queue.Queue()
        self._queued: set[str] = set()
        self._worker: threading.Thread | None = None
        self.lock = threading.Lock()

    def start(
        self,
        project_id: str,
        document: EditingDocument,
        *,
        revision: int,
        cover: dict[str, Any] | None = None,
        width: int | None = None,
        height: int | None = None,
        fps: int | None = None,
        video_bitrate_kbps: int | None = None,
        quality: str = "standard",
        start_ms: int | None = None,
        end_ms: int | None = None,
    ) -> dict[str, Any]:
        if not document.sequences:
            raise ValueError("工程没有可导出的序列")
        sequence = document.sequences[0]
        timeline_duration = sequence_duration_ms(sequence)
        if timeline_duration <= 0:
            raise ValueError("时间线为空，无法导出")
        if quality not in {"draft", "standard", "high"}:
            raise ValueError("不支持的导出画质")
        range_start = max(0, int(start_ms or 0))
        range_end = (
            timeline_duration
            if end_ms is None
            else min(timeline_duration, int(end_ms))
        )
        if range_end > timeline_duration:
            range_end = timeline_duration
        if range_end <= range_start:
            raise ValueError("导出区间为空或超出时间线")
        duration = range_end - range_start

        out_width = int(width or sequence.format.width)
        out_height = int(height or sequence.format.height)
        if quality == "draft" and width is None and height is None:
            out_width = _draft_dimension(out_width)
            out_height = _draft_dimension(out_height)
        out_fps = int(fps or sequence.format.fps)
        if out_width < 16 or out_height < 16 or out_width > 8192 or out_height > 8192:
            raise ValueError("导出分辨率需要在 16-8192 像素之间")
        if out_width % 2 or out_height % 2:
            raise ValueError("导出宽高必须是偶数")
        if not aspect_ratio_matches(
            int(sequence.format.width),
            int(sequence.format.height),
            out_width,
            out_height,
        ):
            raise ValueError("导出宽高比需要与工程比例一致")
        if out_fps < 1 or out_fps > 120:
            raise ValueError("导出帧率需要在 1-120 fps 之间")
        default_bitrate = default_video_bitrate_kbps(
            out_width, out_height, out_fps
        )
        if quality == "draft":
            default_bitrate = max(100, int(default_bitrate * 0.35))
        elif quality == "high":
            default_bitrate = int(default_bitrate * 1.25)
        out_bitrate = int(video_bitrate_kbps or default_bitrate)
        if out_bitrate < 100 or out_bitrate > 100_000:
            raise ValueError("导出码率需要在 100-100000 kbps 之间")
        if cover is not None:
            if cover.get("mode") == "image":
                cover_id = str(cover.get("cover_id", ""))
                if not re.fullmatch(COVER_ID_PATTERN, cover_id):
                    raise ValueError("封面图片编号无效")
                cover_path = self.storage.cover_image_path(
                    project_id, cover_id
                )
                if not cover_path.is_file():
                    raise ValueError("封面图片不存在，请重新上传")
            elif cover.get("mode") != "frame":
                raise ValueError("不支持的封面类型")
        job_id = new_id("rnd")
        now = utc_now_iso()
        status: dict[str, Any] = {
            "job_id": job_id,
            "status": "queued",
            "progress": 0.0,
            "message": "等待渲染",
            "error": None,
            "output": None,
            "render_engine": None,
            "cover": None,
            "cover_mode": cover.get("mode") if cover else None,
            "revision": revision,
            "width": out_width,
            "height": out_height,
            "fps": out_fps,
            "video_bitrate_kbps": out_bitrate,
            "audio_bitrate_kbps": AUDIO_BITRATE_KBPS,
            "estimated_size_bytes": estimate_size_bytes(
                duration, out_bitrate, AUDIO_BITRATE_KBPS
            ),
            "size_bytes": None,
            "duration_ms": duration,
            "timeline_duration_ms": timeline_duration,
            "start_ms": range_start,
            "end_ms": range_end,
            "quality": quality,
            "created_at": now,
            "updated_at": now,
        }
        self.jobs.write_snapshot(
            project_id, job_id, document.model_dump(mode="json")
        )
        self.jobs.write_status(project_id, status)
        output_spec = {
            "width": out_width,
            "height": out_height,
            "fps": out_fps,
            "video_bitrate_kbps": out_bitrate,
            "start_ms": range_start,
            "end_ms": range_end,
        }
        with self.lock:
            self._queued.add(job_id)
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(
                    target=self._worker_loop,
                    name="render-worker",
                    daemon=True,
                )
                self._worker.start()
        self._queue.put(
            (project_id, job_id, document, status, cover, output_spec)
        )
        return status

    def _worker_loop(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                project_id, job_id, document, status, cover, output_spec = item
                with self.lock:
                    self._queued.discard(job_id)
                    self.active.add(job_id)
                self._run(
                    project_id,
                    job_id,
                    document,
                    status,
                    cover,
                    output_spec,
                )
            except Exception:
                logger.exception("Render worker failed")
            finally:
                self._queue.task_done()

    def _run(
        self,
        project_id: str,
        job_id: str,
        document: EditingDocument,
        status: dict[str, Any],
        cover: dict[str, Any] | None,
        output_spec: dict[str, int],
    ) -> None:
        last_progress = -1.0
        last_progress_write = 0.0
        progress_lock = threading.Lock()
        status["status"] = "running"
        status["message"] = "开始准备导出"
        self.jobs.write_status(project_id, status)

        def progress(value: float, message: str) -> None:
            nonlocal last_progress, last_progress_write
            with progress_lock:
                rounded = round(max(0.0, min(1.0, value)), 4)
                if rounded - last_progress < 0.002 and rounded < 1.0:
                    return
                now = time.monotonic()
                # Throttle status.json rewrites while keeping the preparation
                # stage visibly responsive to the 300 ms frontend poll.
                if rounded < 1.0 and now - last_progress_write < 0.12:
                    return
                last_progress = rounded
                last_progress_write = now
                status["progress"] = rounded
                status["message"] = message
                self.jobs.write_status(project_id, status)

        progress(0.003, "开始准备导出")
        try:
            output = self.jobs.output_path(project_id, job_id)
            if cover is not None:
                progress(0.006, "准备封面")
            cover_path = self._prepare_cover(
                project_id,
                job_id,
                document,
                cover,
                width=output_spec["width"],
                height=output_spec["height"],
                start_ms=output_spec["start_ms"],
                end_ms=output_spec["end_ms"],
            )
            if cover_path is not None:
                status["cover"] = cover_path.name
                self.jobs.write_status(project_id, status)
            stats_path = (
                output.with_name("render_stats.json")
                if getattr(self.config, "render_stats_enabled", False)
                else None
            )
            engine_result = render_video(
                document,
                project_id=project_id,
                storage=self.storage,
                config=self.config,
                output_path=output,
                width=output_spec["width"],
                height=output_spec["height"],
                fps=output_spec["fps"],
                video_bitrate_kbps=output_spec["video_bitrate_kbps"],
                start_ms=output_spec["start_ms"],
                end_ms=output_spec["end_ms"],
                cover_path=cover_path,
                progress=progress,
                collect_stats=stats_path is not None,
                stats_path=stats_path,
            )
            status["render_engine"] = engine_result.engine
            status["status"] = "completed"
            status["progress"] = 1.0
            status["message"] = "导出完成"
            status["output"] = output.name
            status["size_bytes"] = output.stat().st_size if output.is_file() else None
            status["error"] = None
        except Exception as exc:  # noqa: BLE001 - surfaced to the editor
            status["status"] = "failed"
            status["message"] = "导出失败"
            status["error"] = f"{exc}"
            status["traceback"] = traceback.format_exc()
        finally:
            with self.lock:
                self.active.discard(job_id)
            self.jobs.write_status(project_id, status)

    def _prepare_cover(
        self,
        project_id: str,
        job_id: str,
        document: EditingDocument,
        cover: dict[str, Any] | None,
        *,
        width: int | None = None,
        height: int | None = None,
        start_ms: int = 0,
        end_ms: int | None = None,
    ) -> Path | None:
        if cover is None:
            return None
        sequence = document.sequences[0]
        target = self.jobs.job_dir(project_id, job_id, create=True) / "cover.jpg"
        if cover.get("mode") == "image":
            source = self.storage.cover_image_path(
                project_id, str(cover.get("cover_id", ""))
            )
            image = fit_cover(
                source,
                width or sequence.format.width,
                height or sequence.format.height,
            )
        else:
            time_ms = float(cover.get("time_ms", 0))
            if end_ms is not None and end_ms > start_ms:
                time_ms = max(
                    float(start_ms),
                    min(time_ms, float(max(start_ms, end_ms - 1))),
                )
            image = render_frame(
                document,
                project_id=project_id,
                storage=self.storage,
                config=self.config,
                time_ms=time_ms,
                width=width,
                height=height,
            )
        image.save(target, format="JPEG", quality=92, optimize=True)
        return target

    def preview_cover(
        self,
        project_id: str,
        document: EditingDocument,
        time_ms: int,
        *,
        width: int | None = None,
        height: int | None = None,
    ) -> bytes:
        image = render_frame(
            document,
            project_id=project_id,
            storage=self.storage,
            config=self.config,
            time_ms=float(time_ms),
            width=width,
            height=height,
        )
        output = BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()

    def cover_output_path(self, project_id: str, job_id: str) -> Path:
        return self.jobs.job_dir(project_id, job_id) / "cover.jpg"

    def list_jobs(self, project_id: str) -> list[dict[str, Any]]:
        statuses = self.jobs.list_statuses(project_id)
        with self.lock:
            active = set(self.active)
            queued = set(self._queued)
        changed = False
        for status in statuses:
            job_id = status.get("job_id", "")
            if (
                status.get("status") in {"queued", "running"}
                and job_id not in active
                and job_id not in queued
            ):
                status["status"] = "failed"
                status["message"] = "服务重启导致渲染中断"
                status["error"] = "render interrupted"
                self.jobs.write_status(project_id, status)
                changed = True
        return statuses

    def get_job(self, project_id: str, job_id: str) -> dict[str, Any] | None:
        status = self.jobs.read_status(project_id, job_id)
        with self.lock:
            pending = job_id in self.active or job_id in self._queued
        if (
            status is not None
            and status.get("status") in {"queued", "running"}
            and not pending
        ):
            status["status"] = "failed"
            status["message"] = "服务重启导致渲染中断"
            status["error"] = "render interrupted"
            self.jobs.write_status(project_id, status)
        return status

    def output_path(self, project_id: str, job_id: str) -> Path:
        return self.jobs.output_path(project_id, job_id)