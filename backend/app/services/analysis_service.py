"""Analysis task orchestration: queue, subprocess, progress, ingest, activation."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from concurrent.futures import Executor, ThreadPoolExecutor
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.exceptions import (
    AnalysisConflictError,
    AnalysisNotFoundError,
    StorageError,
)
from app.db.session import SessionLocal
from app.models.analysis import (
    AnalysisChunk,
    AnalysisDocument,
    AnalysisRun,
    EngineStatus,
    IndexStatus,
    generate_run_id,
)
from app.models.media_file import MediaFile
from app.models.project import Project, ProjectStatus
from app.services.analysis_engine import (
    AnalysisEngineError,
    AnalysisEngineRunner,
    AnalysisEngineTimeout,
)
from app.services.analysis_ingest import AnalysisIngestService, AnalysisValidationError
from app.services.vector_cache import invalidate_project
from app.storage.local import LocalStorageService

logger = logging.getLogger(__name__)

STAGE_MESSAGES = {
    "queued": "排队中",
    "config": "加载分析配置",
    "probe_media": "媒体探测中",
    "split_tracks": "音画分离中",
    "visual": "画面分析中",
    "audio": "声音与语言分析中",
    "image": "图片内容识别中",
    "aggregation": "跨模态汇总中",
    "write_results": "写入分析结果",
    "frames": "抽帧中",
    "ingest": "文档入库与切块",
    "embedding": "向量化",
    "reuse": "复用已有分析结果",
    "done": "分析完成",
    "failed": "分析失败",
}

# Bump when the engine code, prompts or output schema change in a way that
# invalidates previously produced documents. The engine config file is hashed
# separately, so model/threshold changes are picked up automatically.
ANALYSIS_PIPELINE_VERSION = "analysis-pipeline-1"
ANALYSIS_IMAGE_PIPELINE_VERSION = "analysis-image-pipeline-1"


@lru_cache(maxsize=4)
def compute_pipeline_signature(config_path: str, pipeline_version: str) -> str:
    """Fingerprint of everything that determines analysis document content."""
    digest = hashlib.sha256()
    digest.update(pipeline_version.encode("utf-8"))
    digest.update(b"\0")
    try:
        raw = Path(config_path).read_bytes()
    except OSError:
        raw = b""
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
        canonical = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    except (UnicodeError, ValueError):
        canonical = raw
    digest.update(canonical)
    return digest.hexdigest()


def _as_aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def run_elapsed_seconds(run: AnalysisRun) -> int:
    start = _as_aware(run.started_at or run.created_at)
    end = _as_aware(run.finished_at) or datetime.now(timezone.utc)
    if start is None:
        return 0
    return max(0, int((end - start).total_seconds()))


def _batch_item(
    media: MediaFile, action: str, message: str | None = None
) -> dict[str, Any]:
    return {
        "media_id": media.id,
        "media_file_name": media.file_name,
        "action": action,
        "message": message,
    }


def read_progress_events(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    events: list[dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            events.append(item)
    return events


def compute_progress(events: list[dict[str, Any]]) -> tuple[str | None, int, str]:
    """Map engine stage events onto the documented 0-90% progress range.

    Nested stages (``visual.summarize_segment`` etc.) only prove that a branch
    is still active; they must not mark the branch as finished.
    """
    started: set[str] = set()
    ended: set[str] = set()
    active: set[str] = set()
    last_stage: str | None = None
    for event in events:
        stage = event.get("stage")
        if not isinstance(stage, str) or stage in (
            "run",
            "demo",
            "analysis",
            "frames_only",
            "image_analysis",
        ):
            continue
        base = stage.split(".", 1)[0]
        if "." not in stage:
            last_stage = stage
        if event.get("event") == "stage_start":
            started.add(base)
            active.add(base)
        elif event.get("event") == "stage_end":
            if "." not in stage:
                ended.add(stage)
                active.discard(base)

    progress = 0
    if "config" in ended:
        progress = 2
    if "probe_media" in ended:
        progress = max(progress, 5)
    if "split_tracks" in ended:
        progress = max(progress, 10)
    if "visual" in started or "audio" in started or "frames" in started or "image" in started:
        progress = max(progress, 15)
    if "frames" in ended:
        progress = max(progress, 20)
    if "visual" in ended:
        progress = max(progress, 35)
    if "audio" in ended:
        progress = max(progress, 55)
    if "image" in ended:
        progress = max(progress, 60)
    if "visual" in ended and "audio" in ended:
        progress = max(progress, 60)
    if "aggregation" in started:
        progress = max(progress, 62)
    if "aggregation" in ended:
        progress = max(progress, 85)
    if "write_results" in started:
        progress = max(progress, 88)
    if "write_results" in ended:
        progress = max(progress, 90)

    branch_active = active & {"visual", "audio", "frames", "image"}
    if "image" in branch_active:
        return "image", progress, "图片内容识别中"
    if branch_active == {"visual", "audio"}:
        return "visual", progress, "画面与声音分析中"
    if "visual" in branch_active:
        return "visual", progress, "画面分析中"
    if "audio" in branch_active:
        return "audio", progress, "声音与语言分析中"
    if "frames" in branch_active:
        return "frames", progress, "抽帧中"
    if last_stage:
        message = STAGE_MESSAGES.get(last_stage, "")
        if last_stage in ended and message:
            message = f"{message}完成"
        return last_stage, progress, message
    return None, progress, ""


class AnalysisService:
    def __init__(
        self,
        *,
        settings: Settings,
        storage: LocalStorageService,
        runner: AnalysisEngineRunner,
        ingest_service: AnalysisIngestService,
        session_factory: sessionmaker[Session] = SessionLocal,
        executor: Executor | None = None,
    ) -> None:
        self.settings = settings
        self.storage = storage
        self.runner = runner
        self.ingest_service = ingest_service
        self.session_factory = session_factory
        self._owns_executor = executor is None
        self._executor: Executor = executor or ThreadPoolExecutor(
            max_workers=settings.analysis_max_concurrency,
            thread_name_prefix="storyforge-analysis",
        )
        self._start_lock = threading.Lock()
        self.pipeline_signature = compute_pipeline_signature(
            str(settings.analysis_config), ANALYSIS_PIPELINE_VERSION
        )
        self.enable_image_analysis = bool(settings.enable_image_analysis)
        self.image_pipeline_signature = compute_pipeline_signature(
            str(settings.analysis_config), ANALYSIS_IMAGE_PIPELINE_VERSION
        )

    # --- public queries ---------------------------------------------------

    def get_run(self, db: Session, run_id: str) -> AnalysisRun:
        run = db.get(AnalysisRun, run_id)
        if run is None:
            raise AnalysisNotFoundError(run_id)
        return run

    def list_project_runs(self, db: Session, project_id: str) -> list[tuple[AnalysisRun, str]]:
        rows = db.execute(
            select(AnalysisRun, MediaFile.file_name)
            .join(MediaFile, MediaFile.id == AnalysisRun.media_id)
            .where(AnalysisRun.project_id == project_id)
            .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
        ).all()
        latest: dict[str, tuple[AnalysisRun, str]] = {}
        for run, file_name in rows:
            latest.setdefault(run.media_id, (run, file_name))
        return list(latest.values())

    def start_all_analysis(
        self, db: Session, *, project: Project
    ) -> list[dict[str, Any]]:
        """Queue every project video that still needs content analysis.

        Already analysed videos are skipped rather than re-run (re-analysis is
        an explicit per-video action), while failed videos are retried and
        successful runs with a broken index are re-indexed. The result is one
        per-video record the API can summarise.
        """

        media_types = ["video", "image"] if self.enable_image_analysis else ["video"]
        media_files = list(
            db.scalars(
                select(MediaFile)
                .where(
                    MediaFile.project_id == project.id,
                    MediaFile.file_type.in_(media_types),
                )
                .order_by(MediaFile.created_at.asc(), MediaFile.id.asc())
            ).all()
        )

        latest: dict[str, AnalysisRun] = {}
        runs = db.scalars(
            select(AnalysisRun)
            .where(AnalysisRun.project_id == project.id)
            .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
        ).all()
        for run in runs:
            latest.setdefault(run.media_id, run)

        results: list[dict[str, Any]] = []
        for media in media_files:
            run = latest.get(media.id)
            try:
                if run is not None and (
                    run.engine_status
                    in (EngineStatus.QUEUED.value, EngineStatus.RUNNING.value)
                    or run.index_status == IndexStatus.INDEXING.value
                ):
                    results.append(
                        _batch_item(media, "skipped", "已有分析任务进行中")
                    )
                    continue
                if (
                    run is not None
                    and run.engine_status
                    in (EngineStatus.SUCCEEDED.value, EngineStatus.PARTIAL.value)
                    and run.index_status == IndexStatus.READY.value
                ):
                    results.append(
                        _batch_item(media, "skipped", "已经分析完成")
                    )
                    continue
                if (
                    run is not None
                    and run.engine_status
                    in (EngineStatus.SUCCEEDED.value, EngineStatus.PARTIAL.value)
                ):
                    self.reindex(db, run.id)
                    results.append(
                        _batch_item(media, "reindexed", "重新整理分析索引")
                    )
                    continue

                self.start_analysis(
                    db,
                    project=project,
                    media=media,
                    force=run is not None,
                    allow_reuse=True,
                )
                results.append(
                    _batch_item(
                        media,
                        "started",
                        "重新分析" if run is not None else "加入分析队列",
                    )
                )
            except AnalysisConflictError as exc:
                db.rollback()
                results.append(_batch_item(media, "failed", str(exc)))
            except StorageError as exc:
                db.rollback()
                results.append(_batch_item(media, "failed", str(exc)))
            except Exception:  # pragma: no cover - defensive per-video isolation
                db.rollback()
                logger.exception("Failed to queue analysis for %s", media.id)
                results.append(_batch_item(media, "failed", "无法启动分析"))
        return results

    def get_document_payload(self, db: Session, run_id: str, kind: str) -> dict[str, Any] | None:
        self.get_run(db, run_id)
        document = db.scalar(
            select(AnalysisDocument).where(
                AnalysisDocument.run_id == run_id,
                AnalysisDocument.kind == kind,
            )
        )
        return document.payload if document is not None else None

    def get_document_payloads(
        self, db: Session, run_ids: set[str], kind: str
    ) -> dict[str, dict[str, Any]]:
        """Batch variant of :meth:`get_document_payload` for card lists."""
        if not run_ids:
            return {}
        rows = db.scalars(
            select(AnalysisDocument).where(
                AnalysisDocument.run_id.in_(run_ids),
                AnalysisDocument.kind == kind,
            )
        ).all()
        return {
            row.run_id: row.payload
            for row in rows
            if isinstance(row.payload, dict)
        }

    # --- start / reindex --------------------------------------------------

    def start_analysis(
        self,
        db: Session,
        *,
        project: Project,
        media: MediaFile,
        force: bool = False,
        allow_reuse: bool | None = None,
    ) -> AnalysisRun:
        # An explicit "重新分析" must run the engine; the batch path can opt in
        # to reuse even when it is replacing a failed run.
        if allow_reuse is None:
            allow_reuse = not force
        if media.file_type == "audio":
            raise AnalysisConflictError("音频素材不支持内容分析")
        if media.file_type == "image":
            if not self.enable_image_analysis:
                raise AnalysisConflictError("图片分析功能未开启")
            if media.file_name.lower().endswith(".svg"):
                raise AnalysisConflictError("SVG 图片暂不支持内容分析，请使用 PNG/JPG/WebP 等位图")
            pipeline_signature = self.image_pipeline_signature
        elif media.file_type == "video":
            pipeline_signature = self.pipeline_signature
        else:
            raise AnalysisConflictError("该素材类型不支持内容分析")
        with self._start_lock:
            in_progress = db.scalar(
                select(AnalysisRun)
                .where(
                    AnalysisRun.media_id == media.id,
                    AnalysisRun.engine_status.in_(
                        [EngineStatus.QUEUED.value, EngineStatus.RUNNING.value]
                    ),
                )
                .limit(1)
            )
            if in_progress is not None:
                raise AnalysisConflictError("该素材已有分析任务进行中，请等待完成")

            active = db.scalar(
                select(AnalysisRun)
                .where(
                    AnalysisRun.media_id == media.id,
                    AnalysisRun.is_active.is_(True),
                )
                .limit(1)
            )
            if active is not None and not force:
                raise AnalysisConflictError("该素材已有分析结果，如需更新请选择重新分析")

            run_id = generate_run_id()
            work_dir = f"analysis/{media.id}/{run_id}"
            try:
                self.storage.ensure_analysis_run_dir(project.id, media.id, run_id)
            except StorageError as error:
                raise AnalysisConflictError("无法创建分析目录") from error

            run = AnalysisRun(
                id=run_id,
                project_id=project.id,
                media_id=media.id,
                engine_status=EngineStatus.QUEUED.value,
                index_status=IndexStatus.PENDING.value,
                stage="queued",
                progress=0,
                message=STAGE_MESSAGES["queued"],
                work_dir=work_dir,
                warnings=[],
                pipeline_signature=pipeline_signature,
                reuse_allowed=allow_reuse,
            )
            project.status = ProjectStatus.ANALYZING.value
            db.add(run)
            db.commit()
            db.refresh(run)

        self._submit(self._execute_run_guarded, run_id)
        return run

    def reindex(self, db: Session, run_id: str) -> AnalysisRun:
        run = self.get_run(db, run_id)
        if run.engine_status not in (EngineStatus.SUCCEEDED.value, EngineStatus.PARTIAL.value):
            raise AnalysisConflictError("分析尚未成功完成，无法重建索引")
        if run.index_status == IndexStatus.INDEXING.value:
            raise AnalysisConflictError("索引正在重建中")
        run.index_status = IndexStatus.INDEXING.value
        run.stage = "ingest"
        run.progress = max(run.progress or 0, 92)
        run.message = "重建索引中"
        run.error = None
        run.finished_at = None
        db.commit()
        db.refresh(run)
        self._submit(self._reindex_guarded, run_id)
        return run

    def _submit(self, function: Callable[..., None], run_id: str) -> None:
        self._executor.submit(function, run_id)

    # --- worker: engine run ----------------------------------------------

    def _execute_run_guarded(self, run_id: str) -> None:
        try:
            with self.session_factory() as db:
                self._execute_run(db, run_id)
        except Exception:
            logger.exception("Unhandled analysis worker error for %s", run_id)
            self._mark_engine_failed(run_id, "分析任务异常终止")

    def _execute_run(self, db: Session, run_id: str) -> None:
        run = db.get(AnalysisRun, run_id)
        if run is None or run.engine_status != EngineStatus.QUEUED.value:
            return
        project = db.get(Project, run.project_id)
        media = db.get(MediaFile, run.media_id)
        if project is None or media is None:
            self._mark_engine_failed(run_id, "项目或素材记录不存在")
            return

        run.engine_status = EngineStatus.RUNNING.value
        run.started_at = datetime.now(timezone.utc)
        run.stage = "probe_media"
        run.progress = 5
        run.message = STAGE_MESSAGES["probe_media"]
        run.error = None
        db.commit()

        try:
            source_path = self.storage.get_media_path(project.id, media.file_path)
        except StorageError as error:
            self._mark_engine_failed(run_id, f"源视频文件不可用：{error}")
            return
        try:
            output_dir = self.storage.resolve_analysis_path(project.id, run.work_dir or "")
        except StorageError as error:
            self._mark_engine_failed(run_id, f"分析目录无效：{error}")
            return
        progress_path = output_dir / "debug" / "progress.jsonl"

        # Same video already analysed in another project: copy its documents
        # and re-ingest instead of paying for the engine + model calls again.
        if run.reuse_allowed and self._try_reuse(db, run, media, output_dir):
            return

        last_update = [0.0]

        def on_tick(elapsed: float) -> None:
            if elapsed - last_update[0] < 0.8:
                return
            last_update[0] = elapsed
            events = read_progress_events(progress_path)
            stage, progress, message = compute_progress(events)
            if stage:
                self._update_progress(run_id, stage, progress, message)

        try:
            run_kwargs = dict(
                project_id=project.id,
                run_id=run.id,
                source_path=source_path,
                output_dir=output_dir,
                progress_path=progress_path,
                on_tick=on_tick,
            )
            if media.file_type != "video":
                run_kwargs["media_type"] = media.file_type
            result = self.runner.run(**run_kwargs)
        except AnalysisEngineTimeout as error:
            self._mark_engine_failed(run_id, str(error))
            return
        except AnalysisEngineError as error:
            self._mark_engine_failed(run_id, str(error))
            return
        except Exception as error:  # pragma: no cover - defensive
            logger.exception("analysis engine invocation failed")
            self._mark_engine_failed(run_id, f"分析引擎调用失败：{error}")
            return

        events = read_progress_events(progress_path)
        stage, progress, message = compute_progress(events)
        self._update_progress(run_id, stage or "write_results", max(progress, 90), "分析引擎完成")

        detail_path = output_dir / "analysis_detail.json"
        index_path = output_dir / "search_index.json"
        if not detail_path.is_file() or not index_path.is_file():
            self._mark_engine_failed(run_id, "分析引擎未生成两份 JSON 产物")
            return
        try:
            detail_bytes = detail_path.read_bytes()
            index_bytes = index_path.read_bytes()
            detail = json.loads(detail_bytes.decode("utf-8-sig"))
            index = json.loads(index_bytes.decode("utf-8-sig"))
            if not isinstance(detail, dict) or not isinstance(index, dict):
                raise ValueError("分析 JSON 顶层不是对象")
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as error:
            self._mark_engine_failed(run_id, f"分析结果无法解析：{error}")
            return

        meta = detail.get("meta") if isinstance(detail.get("meta"), dict) else {}
        warnings = meta.get("warnings") if isinstance(meta.get("warnings"), list) else []
        engine_status = (
            EngineStatus.PARTIAL.value
            if str(meta.get("status") or "") == "partial"
            else EngineStatus.SUCCEEDED.value
        )

        run = db.get(AnalysisRun, run_id)
        if run is None:
            return
        run.engine_status = engine_status
        run.index_status = IndexStatus.INDEXING.value
        run.stage = "ingest"
        run.progress = 92
        run.message = "校验分析结果"
        run.detail_path = f"{(run.work_dir or '').rstrip('/')}/analysis_detail.json"
        run.index_path = f"{(run.work_dir or '').rstrip('/')}/search_index.json"
        run.detail_sha256 = hashlib.sha256(detail_bytes).hexdigest()
        run.index_sha256 = hashlib.sha256(index_bytes).hexdigest()
        run.duration_ms = meta.get("duration_ms") if isinstance(meta.get("duration_ms"), int) else None
        run.has_audio = meta.get("has_audio") if isinstance(meta.get("has_audio"), bool) else None
        run.warnings = warnings
        db.commit()

        try:
            ingest_result = self.ingest_service.ingest_run(
                db,
                run=run,
                media=media,
                detail=detail,
                index=index,
                detail_path=run.detail_path,
                index_path=run.index_path,
                detail_sha256=run.detail_sha256,
                index_sha256=run.index_sha256,
                progress=lambda stage, progress, message: self._update_progress(
                    run_id, stage, progress, message, allow_indexing=True
                ),
            )
        except Exception as error:
            logger.exception("analysis ingest failed for %s", run_id)
            self._mark_index_failed(run_id, f"索引失败：{error}")
            return

        try:
            run = db.get(AnalysisRun, run_id)
            if run is None:
                return
            run.index_status = IndexStatus.READY.value
            run.stage = "done"
            run.progress = 100
            run.message = STAGE_MESSAGES["done"]
            run.finished_at = datetime.now(timezone.utc)
            run.warnings = _merge_warnings(run.warnings or [], ingest_result.warnings)
            run.error = None
            self._activate_run(db, run)
            project = db.get(Project, run.project_id)
            if project is not None:
                project.status = self._desired_project_status(db, run.project_id)
            db.commit()
            invalidate_project(run.project_id)
        except Exception as error:
            logger.exception("failed to finalize analysis run %s", run_id)
            self._mark_index_failed(run_id, f"索引收尾失败：{error}")
            return

        self._cleanup_old_runs(run)

    # --- reuse across projects -------------------------------------------

    def _try_reuse(
        self,
        db: Session,
        run: AnalysisRun,
        media: MediaFile,
        output_dir: Path,
    ) -> bool:
        """Fill ``run`` from an identical video's finished analysis.

        Returns True when the run was handled (successfully or with a recorded
        ingest failure). False means the caller should run the engine.
        """
        if not run.pipeline_signature:
            return False
        content_sha256 = self._ensure_content_sha256(db, media)
        if not content_sha256:
            return False
        source = self._find_reusable_run(
            db,
            content_sha256=content_sha256,
            pipeline_signature=run.pipeline_signature,
            exclude_run_id=run.id,
            file_type=media.file_type,
        )
        if source is None:
            db.rollback()
            return False

        try:
            detail, index, detail_bytes, index_bytes = self._load_reusable_documents(
                db, source
            )
        except Exception:
            db.rollback()
            logger.warning(
                "Reusable analysis %s could not be loaded; running the engine",
                source.id,
                exc_info=True,
            )
            return False

        try:
            output_dir.mkdir(parents=True, exist_ok=True)
            (output_dir / "analysis_detail.json").write_bytes(detail_bytes)
            (output_dir / "search_index.json").write_bytes(index_bytes)
        except OSError as error:
            db.rollback()
            logger.warning(
                "Could not copy reusable analysis %s for run %s: %s",
                source.id,
                run.id,
                error,
            )
            return False

        run = db.get(AnalysisRun, run.id)
        if run is None:
            db.rollback()
            return False
        run.engine_status = (
            source.engine_status
            if source.engine_status
            in (EngineStatus.SUCCEEDED.value, EngineStatus.PARTIAL.value)
            else EngineStatus.SUCCEEDED.value
        )
        run.index_status = IndexStatus.INDEXING.value
        run.stage = "reuse"
        run.progress = 92
        run.message = STAGE_MESSAGES["reuse"]
        run.detail_path = f"{(run.work_dir or '').rstrip('/')}/analysis_detail.json"
        run.index_path = f"{(run.work_dir or '').rstrip('/')}/search_index.json"
        run.detail_sha256 = hashlib.sha256(detail_bytes).hexdigest()
        run.index_sha256 = hashlib.sha256(index_bytes).hexdigest()
        run.duration_ms = source.duration_ms
        run.has_audio = source.has_audio
        run.warnings = list(source.warnings or [])
        run.reused_from_run_id = source.id
        db.commit()

        try:
            ingest_result = self.ingest_service.ingest_run(
                db,
                run=run,
                media=media,
                detail=detail,
                index=index,
                detail_path=run.detail_path,
                index_path=run.index_path,
                detail_sha256=run.detail_sha256,
                index_sha256=run.index_sha256,
                progress=lambda stage, progress, message: self._update_progress(
                    run.id, stage, progress, message, allow_indexing=True
                ),
            )
        except Exception as error:
            logger.exception("reused analysis ingest failed for %s", run.id)
            self._mark_index_failed(run.id, f"索引失败：{error}")
            return True

        try:
            run = db.get(AnalysisRun, run.id)
            if run is None:
                return True
            run.index_status = IndexStatus.READY.value
            run.stage = "done"
            run.progress = 100
            run.message = "已复用相同视频的分析结果"
            run.finished_at = datetime.now(timezone.utc)
            run.warnings = _merge_warnings(run.warnings or [], ingest_result.warnings)
            run.error = None
            self._activate_run(db, run)
            project = db.get(Project, run.project_id)
            if project is not None:
                project.status = self._desired_project_status(db, run.project_id)
            db.commit()
            invalidate_project(run.project_id)
        except Exception as error:
            logger.exception("failed to finalize reused analysis run %s", run.id)
            self._mark_index_failed(run.id, f"索引收尾失败：{error}")
            return True

        self._cleanup_old_runs(run)
        return True

    def _find_reusable_run(
        self,
        db: Session,
        *,
        content_sha256: str,
        pipeline_signature: str,
        exclude_run_id: str,
        file_type: str = "video",
    ) -> AnalysisRun | None:
        statement = (
            select(AnalysisRun)
            .join(MediaFile, MediaFile.id == AnalysisRun.media_id)
            .where(
                MediaFile.content_sha256 == content_sha256,
                MediaFile.file_type == file_type,
                AnalysisRun.pipeline_signature == pipeline_signature,
                AnalysisRun.engine_status.in_(
                    [EngineStatus.SUCCEEDED.value, EngineStatus.PARTIAL.value]
                ),
                AnalysisRun.index_status == IndexStatus.READY.value,
                AnalysisRun.is_active.is_(True),
                AnalysisRun.id != exclude_run_id,
            )
            .order_by(
                AnalysisRun.finished_at.desc().nullslast(),
                AnalysisRun.created_at.desc(),
                AnalysisRun.id.desc(),
            )
            .limit(1)
        )
        return db.scalar(statement)

    def preserve_before_project_delete(
        self, db: Session, project_id: str
    ) -> list[dict[str, Any]]:
        """Hand reusable analysis results to surviving projects before deletion.

        Analysis documents live under the owning project's directory and rows.
        Deleting the only analysed copy of a video would also destroy the only
        result other projects could reuse. When another project still holds the
        same video bytes, materialise a reused run there first.
        """

        preserved: list[dict[str, Any]] = []
        source_runs = list(
            db.scalars(
                select(AnalysisRun)
                .join(MediaFile, MediaFile.id == AnalysisRun.media_id)
                .where(
                    AnalysisRun.project_id == project_id,
                    AnalysisRun.is_active.is_(True),
                    AnalysisRun.engine_status.in_(
                        [EngineStatus.SUCCEEDED.value, EngineStatus.PARTIAL.value]
                    ),
                    AnalysisRun.index_status == IndexStatus.READY.value,
                )
                .order_by(
                    AnalysisRun.finished_at.desc().nullslast(),
                    AnalysisRun.created_at.desc(),
                    AnalysisRun.id.desc(),
                )
            ).unique().all()
        )
        for source in source_runs:
            if not source.pipeline_signature:
                continue
            media = db.get(MediaFile, source.media_id)
            if media is None or media.file_type not in ("video", "image"):
                continue
            digest = media.content_sha256 or self._ensure_content_sha256(db, media)
            if not digest:
                continue
            candidates = self._other_media_with_same_bytes(
                db,
                digest=digest,
                file_type=media.file_type,
                file_size=media.file_size,
                exclude_project_id=project_id,
            )
            if not candidates:
                continue
            existing = self._find_reusable_run(
                db,
                content_sha256=digest,
                pipeline_signature=source.pipeline_signature,
                exclude_run_id=source.id,
                file_type=media.file_type,
            )
            if existing is not None and existing.project_id != project_id:
                # Another project already keeps a matching completed result.
                continue
            target = next(
                (
                    item
                    for item in candidates
                    if not self._media_analysis_occupied(db, item)
                ),
                None,
            )
            if target is None:
                continue
            created = self._materialize_preserved_run(db, source, target)
            if created is not None:
                preserved.append(created)
        return preserved

    def _other_media_with_same_bytes(
        self,
        db: Session,
        *,
        digest: str,
        file_type: str,
        file_size: int,
        exclude_project_id: str,
    ) -> list[MediaFile]:
        found = list(
            db.scalars(
                select(MediaFile)
                .where(
                    MediaFile.project_id != exclude_project_id,
                    MediaFile.content_sha256 == digest,
                    MediaFile.file_type == file_type,
                )
                .order_by(MediaFile.created_at.asc(), MediaFile.id.asc())
            ).all()
        )
        # Legacy rows can predate content_sha256; hash same-size candidates.
        pending = list(
            db.scalars(
                select(MediaFile).where(
                    MediaFile.project_id != exclude_project_id,
                    MediaFile.content_sha256.is_(None),
                    MediaFile.file_type == file_type,
                    MediaFile.file_size == file_size,
                )
            ).all()
        )
        for candidate in pending:
            if self._ensure_content_sha256(db, candidate) == digest:
                found.append(candidate)
        return found

    @staticmethod
    def _media_analysis_occupied(db: Session, media: MediaFile) -> bool:
        occupied = db.scalar(
            select(AnalysisRun.id)
            .where(
                AnalysisRun.media_id == media.id,
                or_(
                    AnalysisRun.engine_status.in_(
                        [EngineStatus.QUEUED.value, EngineStatus.RUNNING.value]
                    ),
                    AnalysisRun.index_status == IndexStatus.INDEXING.value,
                    and_(
                        AnalysisRun.is_active.is_(True),
                        AnalysisRun.engine_status.in_(
                            [EngineStatus.SUCCEEDED.value, EngineStatus.PARTIAL.value]
                        ),
                        AnalysisRun.index_status == IndexStatus.READY.value,
                    ),
                ),
            )
            .limit(1)
        )
        return occupied is not None

    def _materialize_preserved_run(
        self, db: Session, source: AnalysisRun, target: MediaFile
    ) -> dict[str, Any] | None:
        run_id = generate_run_id()
        work_dir = f"analysis/{target.id}/{run_id}"
        try:
            self.storage.ensure_analysis_run_dir(target.project_id, target.id, run_id)
        except StorageError:
            logger.exception(
                "Could not prepare directory to preserve analysis %s for project %s",
                source.id,
                target.project_id,
            )
            return None
        run = AnalysisRun(
            id=run_id,
            project_id=target.project_id,
            media_id=target.id,
            engine_status=EngineStatus.QUEUED.value,
            index_status=IndexStatus.PENDING.value,
            stage="queued",
            progress=0,
            message=STAGE_MESSAGES["queued"],
            work_dir=work_dir,
            warnings=[],
            pipeline_signature=source.pipeline_signature,
            reuse_allowed=True,
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        output_dir = self.storage.resolve_analysis_path(target.project_id, work_dir)
        try:
            handled = self._try_reuse(db, run, target, output_dir)
        except Exception:
            logger.exception(
                "Failed to preserve analysis %s for project %s",
                source.id,
                target.project_id,
            )
            handled = False
        db.expire_all()
        final = db.get(AnalysisRun, run_id)
        if (
            handled
            and final is not None
            and final.index_status == IndexStatus.READY.value
        ):
            return {
                "source_run_id": source.id,
                "target_project_id": target.project_id,
                "target_media_id": target.id,
                "run_id": run_id,
            }
        if final is not None and final.index_status != IndexStatus.READY.value:
            final.engine_status = EngineStatus.FAILED.value
            final.index_status = IndexStatus.FAILED.value
            final.stage = "failed"
            final.message = "保留分析结果失败"
            final.error = "删除项目前复制分析结果失败"
            final.finished_at = datetime.now(timezone.utc)
            self._refresh_project_status(db, target.project_id)
            db.commit()
        return None

    def _ensure_content_sha256(self, db: Session, media: MediaFile) -> str | None:
        if media.content_sha256:
            return media.content_sha256
        try:
            digest = self.storage.hash_relative_file(
                media.project_id, media.file_path
            )
        except (StorageError, OSError):
            logger.debug(
                "Could not hash media %s for analysis reuse", media.id, exc_info=True
            )
            return None
        media.content_sha256 = digest
        # Commit immediately so the worker never holds a write transaction
        # while the engine runs (failure bookkeeping uses a second session).
        db.commit()
        return digest

    def _load_reusable_documents(
        self, db: Session, source: AnalysisRun
    ) -> tuple[dict[str, Any], dict[str, Any], bytes, bytes]:
        """Read the source run's two documents, preferring the on-disk copies."""
        if source.detail_path and source.index_path:
            try:
                detail_file = self.storage.resolve_analysis_path(
                    source.project_id, source.detail_path
                )
                index_file = self.storage.resolve_analysis_path(
                    source.project_id, source.index_path
                )
                detail_bytes = detail_file.read_bytes()
                index_bytes = index_file.read_bytes()
                detail = json.loads(detail_bytes.decode("utf-8-sig"))
                index = json.loads(index_bytes.decode("utf-8-sig"))
                if isinstance(detail, dict) and isinstance(index, dict):
                    return detail, index, detail_bytes, index_bytes
            except (StorageError, OSError, UnicodeError, json.JSONDecodeError):
                logger.debug(
                    "Reusable analysis files unavailable for %s; using database payload",
                    source.id,
                    exc_info=True,
                )

        detail, index = self.ingest_service.load_documents_from_db(db, source)
        detail_bytes = json.dumps(detail, ensure_ascii=False, indent=2).encode("utf-8")
        index_bytes = json.dumps(index, ensure_ascii=False, indent=2).encode("utf-8")
        return detail, index, detail_bytes, index_bytes

    # --- worker: reindex --------------------------------------------------

    def _reindex_guarded(self, run_id: str) -> None:
        try:
            with self.session_factory() as db:
                self._execute_reindex(db, run_id)
        except Exception:
            logger.exception("Unhandled reindex worker error for %s", run_id)
            self._mark_index_failed(run_id, "重建索引异常终止")

    def _execute_reindex(self, db: Session, run_id: str) -> None:
        run = db.get(AnalysisRun, run_id)
        if run is None:
            return
        media = db.get(MediaFile, run.media_id)
        if media is None:
            self._mark_index_failed(run_id, "素材记录不存在")
            return
        try:
            detail, index = self.ingest_service.load_documents_from_db(db, run)
        except AnalysisValidationError:
            # A failed initial ingest committed nothing, but the engine's two
            # JSON files are still on disk. Reindex must recover from them.
            try:
                detail, index = self._load_documents_from_files(run)
            except AnalysisValidationError as error:
                self._mark_index_failed(run_id, str(error))
                return
        try:
            ingest_result = self.ingest_service.ingest_run(
                db,
                run=run,
                media=media,
                detail=detail,
                index=index,
                detail_path=run.detail_path,
                index_path=run.index_path,
                detail_sha256=run.detail_sha256,
                index_sha256=run.index_sha256,
                progress=lambda stage, progress, message: self._update_progress(
                    run_id, stage, progress, message, allow_indexing=True
                ),
            )
        except Exception as error:
            logger.exception("reindex failed for %s", run_id)
            self._mark_index_failed(run_id, f"重建索引失败：{error}")
            return

        try:
            run = db.get(AnalysisRun, run_id)
            if run is None:
                return
            run.index_status = IndexStatus.READY.value
            run.stage = "done"
            run.progress = 100
            run.message = "索引重建完成"
            run.finished_at = datetime.now(timezone.utc)
            run.warnings = _merge_warnings(run.warnings or [], ingest_result.warnings)
            run.error = None
            self._activate_run(db, run)
            project = db.get(Project, run.project_id)
            if project is not None:
                project.status = self._desired_project_status(db, run.project_id)
            db.commit()
            invalidate_project(run.project_id)
        except Exception as error:
            logger.exception("failed to finalize reindex %s", run_id)
            self._mark_index_failed(run_id, f"索引收尾失败：{error}")

    # --- status helpers ---------------------------------------------------

    def _load_documents_from_files(self, run: AnalysisRun) -> tuple[dict[str, Any], dict[str, Any]]:
        if not run.detail_path or not run.index_path:
            raise AnalysisValidationError("任务缺少分析产物路径，无法重建索引")
        try:
            detail_file = self.storage.resolve_analysis_path(run.project_id, run.detail_path)
            index_file = self.storage.resolve_analysis_path(run.project_id, run.index_path)
            detail = json.loads(detail_file.read_text(encoding="utf-8-sig"))
            index = json.loads(index_file.read_text(encoding="utf-8-sig"))
        except (StorageError, OSError, UnicodeError, json.JSONDecodeError) as error:
            raise AnalysisValidationError(f"无法读取分析产物：{error}") from error
        if not isinstance(detail, dict) or not isinstance(index, dict):
            raise AnalysisValidationError("分析产物顶层不是 JSON 对象")
        return detail, index

    def _update_progress(
        self,
        run_id: str,
        stage: str,
        progress: int,
        message: str,
        *,
        allow_indexing: bool = False,
    ) -> None:
        try:
            with self.session_factory() as db:
                run = db.get(AnalysisRun, run_id)
                if run is None:
                    return
                active_status = run.engine_status == EngineStatus.RUNNING.value or (
                    allow_indexing and run.index_status == IndexStatus.INDEXING.value
                )
                if not active_status:
                    return
                run.stage = stage
                run.progress = max(run.progress or 0, min(100, progress))
                run.message = message
                db.commit()
        except Exception:
            logger.debug("progress update skipped", exc_info=True)

    def _activate_run(self, db: Session, run: AnalysisRun) -> None:
        previous = db.scalars(
            select(AnalysisRun).where(
                AnalysisRun.media_id == run.media_id,
                AnalysisRun.id != run.id,
                AnalysisRun.is_active.is_(True),
            )
        ).all()
        previous_ids = [item.id for item in previous]
        for item in previous:
            item.is_active = False
        if previous_ids:
            db.execute(
                update(AnalysisChunk)
                .where(AnalysisChunk.run_id.in_(previous_ids))
                .values(is_active=False)
            )
        db.flush()
        run.is_active = True
        db.execute(
            update(AnalysisChunk)
            .where(AnalysisChunk.run_id == run.id)
            .values(is_active=True)
        )

    def _desired_project_status(self, db: Session, project_id: str) -> str:
        # SessionLocal disables autoflush; make pending run changes visible.
        db.flush()
        statuses = db.scalars(
            select(AnalysisRun.engine_status).where(AnalysisRun.project_id == project_id)
        ).all()
        if any(
            status in (EngineStatus.QUEUED.value, EngineStatus.RUNNING.value)
            for status in statuses
        ):
            return ProjectStatus.ANALYZING.value
        active = db.scalar(
            select(AnalysisRun.id)
            .where(
                AnalysisRun.project_id == project_id,
                AnalysisRun.is_active.is_(True),
            )
            .limit(1)
        )
        if active is not None:
            return ProjectStatus.ANALYZED.value
        has_media = db.scalar(
            select(MediaFile.id).where(MediaFile.project_id == project_id).limit(1)
        )
        return ProjectStatus.UPLOADED.value if has_media is not None else ProjectStatus.CREATED.value

    def _refresh_project_status(self, db: Session, project_id: str) -> None:
        project = db.get(Project, project_id)
        if project is None:
            return
        if project.status not in (
            ProjectStatus.CREATED.value,
            ProjectStatus.UPLOADED.value,
            ProjectStatus.ANALYZING.value,
            ProjectStatus.ANALYZED.value,
        ):
            return
        desired = self._desired_project_status(db, project_id)
        if project.status != desired:
            project.status = desired

    def _mark_engine_failed(self, run_id: str, message: str) -> None:
        try:
            with self.session_factory() as db:
                run = db.get(AnalysisRun, run_id)
                if run is None:
                    return
                run.engine_status = EngineStatus.FAILED.value
                run.index_status = IndexStatus.FAILED.value
                run.stage = "failed"
                run.message = "分析失败"
                run.error = message[:4000]
                run.finished_at = datetime.now(timezone.utc)
                self._refresh_project_status(db, run.project_id)
                db.commit()
        except Exception:
            logger.exception("failed to mark analysis run %s failed", run_id)

    def _mark_index_failed(self, run_id: str, message: str) -> None:
        try:
            with self.session_factory() as db:
                run = db.get(AnalysisRun, run_id)
                if run is None:
                    return
                run.index_status = IndexStatus.FAILED.value
                run.stage = "ingest_failed"
                run.message = "索引失败，可重试"
                run.error = message[:4000]
                run.finished_at = datetime.now(timezone.utc)
                self._refresh_project_status(db, run.project_id)
                db.commit()
        except Exception:
            logger.exception("failed to mark reindex failure for %s", run_id)

    def _cleanup_old_runs(self, run: AnalysisRun) -> None:
        try:
            with self.session_factory() as db:
                runs = db.scalars(
                    select(AnalysisRun)
                    .where(
                        AnalysisRun.media_id == run.media_id,
                        AnalysisRun.work_dir.is_not(None),
                    )
                    .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
                ).all()
                keep = max(1, self.settings.analysis_keep_runs)
                for old in runs[keep:]:
                    try:
                        self.storage.remove_analysis_intermediates(
                            old.project_id, old.media_id, old.id
                        )
                    except Exception:
                        logger.debug("failed to clean analysis run %s", old.id, exc_info=True)
        except Exception:
            logger.debug("analysis artifact cleanup skipped", exc_info=True)

    # --- lifecycle --------------------------------------------------------

    def recover_on_startup(self) -> None:
        try:
            with self.session_factory() as db:
                running = db.scalars(
                    select(AnalysisRun).where(
                        AnalysisRun.engine_status == EngineStatus.RUNNING.value
                    )
                ).all()
                affected: set[str] = set()
                for run in running:
                    run.engine_status = EngineStatus.FAILED.value
                    run.index_status = IndexStatus.FAILED.value
                    run.stage = "failed"
                    run.message = "服务重启，任务中断"
                    run.error = "后端服务重启，运行中的分析任务被标记为失败"
                    run.finished_at = datetime.now(timezone.utc)
                    affected.add(run.project_id)
                queued = db.scalars(
                    select(AnalysisRun).where(
                        AnalysisRun.engine_status == EngineStatus.QUEUED.value
                    )
                ).all()
                queued_ids = [run.id for run in queued]
                for project_id in affected:
                    project = db.get(Project, project_id)
                    if project is not None:
                        project.status = self._desired_project_status(db, project_id)
                # Runs produced before signatures existed are assumed to have
                # used the current pipeline. This makes existing projects
                # immediately reusable; a later config change naturally stops
                # matching because the signature is recomputed.
                db.execute(
                    update(AnalysisRun)
                    .where(
                        AnalysisRun.pipeline_signature.is_(None),
                        AnalysisRun.engine_status.in_(
                            [
                                EngineStatus.SUCCEEDED.value,
                                EngineStatus.PARTIAL.value,
                            ]
                        ),
                        AnalysisRun.index_status == IndexStatus.READY.value,
                        AnalysisRun.is_active.is_(True),
                    )
                    .values(pipeline_signature=self.pipeline_signature)
                )
                db.commit()
            for run_id in queued_ids:
                self._submit(self._execute_run_guarded, run_id)
            if running or queued_ids:
                logger.info(
                    "analysis recovery: %d running marked failed, %d queued re-enqueued",
                    len(running),
                    len(queued_ids),
                )
        except OperationalError:
            logger.warning("analysis tables are not available; startup recovery skipped")

    def shutdown(self) -> None:
        if self._owns_executor:
            try:
                self._executor.shutdown(wait=False, cancel_futures=True)  # type: ignore[call-arg]
            except TypeError:
                self._executor.shutdown(wait=False)


def _merge_warnings(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for group in groups:
        for item in group:
            if isinstance(item, dict) and item not in merged:
                merged.append(item)
            elif isinstance(item, str) and {"code": "warning", "message": item} not in merged:
                merged.append({"code": "warning", "message": item})
    return merged