from __future__ import annotations

import re
import threading
import traceback
from io import BytesIO
from pathlib import Path
from typing import Any

from app.editing.ids import COVER_ID_PATTERN, new_id
from app.editing.schema import EditingDocument, sequence_duration_ms
from app.editing.time import utc_now_iso
from app.rendering.compositor import TimelineRenderer
from app.rendering.covers import fit_cover
from app.rendering.jobs import RenderJobStore
from app.storage.local import LocalStorageService

AUDIO_BITRATE_KBPS = 192


def default_video_bitrate_kbps(width: int, height: int, fps: int) -> int:
    """A practical default that keeps 1080p30 around 6-7 Mbps."""
    pixels_per_second = max(1, width) * max(1, height) * max(1, fps)
    bitrate = round(pixels_per_second * 0.10 / 1000 / 500) * 500
    return max(2000, min(40_000, int(bitrate)))


def estimate_size_bytes(
    duration_ms: int, video_bitrate_kbps: int, audio_bitrate_kbps: int
) -> int:
    seconds = max(0, duration_ms) / 1000
    bits = (video_bitrate_kbps + audio_bitrate_kbps) * 1000 * seconds
    return int(bits / 8 * 1.03)


class RenderService:
    """Filesystem-backed render jobs, executed in a daemon thread."""

    def __init__(self, storage: LocalStorageService, config: Any) -> None:
        self.storage = storage
        self.config = config
        self.jobs = RenderJobStore(storage)
        self.active: set[str] = set()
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
    ) -> dict[str, Any]:
        if not document.sequences:
            raise ValueError("工程没有可导出的序列")
        sequence = document.sequences[0]
        duration = sequence_duration_ms(sequence)
        if duration <= 0:
            raise ValueError("时间线为空，无法导出")
        out_width = int(width or sequence.format.width)
        out_height = int(height or sequence.format.height)
        out_fps = int(fps or sequence.format.fps)
        if out_width < 16 or out_height < 16 or out_width > 8192 or out_height > 8192:
            raise ValueError("导出分辨率需要在 16-8192 像素之间")
        if out_width % 2 or out_height % 2:
            raise ValueError("导出宽高必须是偶数")
        if out_fps < 1 or out_fps > 120:
            raise ValueError("导出帧率需要在 1-120 fps 之间")
        out_bitrate = int(
            video_bitrate_kbps
            or default_video_bitrate_kbps(out_width, out_height, out_fps)
        )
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
            "created_at": now,
            "updated_at": now,
        }
        self.jobs.write_snapshot(
            project_id, job_id, document.model_dump(mode="json")
        )
        self.jobs.write_status(project_id, status)
        with self.lock:
            self.active.add(job_id)
        thread = threading.Thread(
            target=self._run,
            args=(
                project_id,
                job_id,
                document,
                status,
                cover,
                {
                    "width": out_width,
                    "height": out_height,
                    "fps": out_fps,
                    "video_bitrate_kbps": out_bitrate,
                },
            ),
            name=f"render-{job_id}",
            daemon=True,
        )
        thread.start()
        return status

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
        status["status"] = "running"
        status["message"] = "开始合成"
        self.jobs.write_status(project_id, status)

        def progress(value: float, message: str) -> None:
            nonlocal last_progress
            rounded = round(max(0.0, min(1.0, value)), 4)
            if rounded - last_progress < 0.01 and rounded < 1.0:
                return
            last_progress = rounded
            status["progress"] = rounded
            status["message"] = message
            self.jobs.write_status(project_id, status)

        try:
            output = self.jobs.output_path(project_id, job_id)
            cover_path = self._prepare_cover(
                project_id,
                job_id,
                document,
                cover,
                width=output_spec["width"],
                height=output_spec["height"],
            )
            if cover_path is not None:
                status["cover"] = cover_path.name
                self.jobs.write_status(project_id, status)
            renderer = TimelineRenderer(
                document,
                project_id=project_id,
                storage=self.storage,
                config=self.config,
                width=output_spec["width"],
                height=output_spec["height"],
                fps=output_spec["fps"],
            )
            renderer.render(
                output,
                progress,
                cover_path=cover_path,
                video_bitrate_kbps=output_spec["video_bitrate_kbps"],
            )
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
            renderer = TimelineRenderer(
                document,
                project_id=project_id,
                storage=self.storage,
                config=self.config,
                width=width,
                height=height,
            )
            try:
                image = renderer.render_cover_frame(
                    float(cover.get("time_ms", 0))
                )
            finally:
                renderer.close()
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
        renderer = TimelineRenderer(
            document,
            project_id=project_id,
            storage=self.storage,
            config=self.config,
            width=width,
            height=height,
        )
        try:
            image = renderer.render_cover_frame(float(time_ms))
        finally:
            renderer.close()
        output = BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()

    def cover_output_path(self, project_id: str, job_id: str) -> Path:
        return self.jobs.job_dir(project_id, job_id) / "cover.jpg"

    def list_jobs(self, project_id: str) -> list[dict[str, Any]]:
        statuses = self.jobs.list_statuses(project_id)
        changed = False
        for status in statuses:
            job_id = status.get("job_id", "")
            if status.get("status") in {"queued", "running"} and job_id not in self.active:
                status["status"] = "failed"
                status["message"] = "服务重启导致渲染中断"
                status["error"] = "render interrupted"
                self.jobs.write_status(project_id, status)
                changed = True
        return statuses

    def get_job(self, project_id: str, job_id: str) -> dict[str, Any] | None:
        status = self.jobs.read_status(project_id, job_id)
        if (
            status is not None
            and status.get("status") in {"queued", "running"}
            and job_id not in self.active
        ):
            status["status"] = "failed"
            status["message"] = "服务重启导致渲染中断"
            status["error"] = "render interrupted"
            self.jobs.write_status(project_id, status)
        return status

    def output_path(self, project_id: str, job_id: str) -> Path:
        return self.jobs.output_path(project_id, job_id)