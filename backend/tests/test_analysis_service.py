from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.exceptions import AnalysisConflictError
from app.models.analysis import (
    AnalysisChunk,
    AnalysisDocument,
    AnalysisRun,
    EngineStatus,
    IndexStatus,
)
from app.models.media_file import MediaFile
from app.models.project import Project, ProjectStatus
from app.services.analysis_engine import AnalysisEngineError, EngineRunResult
from app.services.analysis_ingest import AnalysisIngestService
from app.services.analysis_service import AnalysisService
from app.services.embedding_service import (
    EmbeddingError,
    EmbeddingService,
    FakeEmbeddingProvider,
)


class RecordingExecutor:
    def __init__(self) -> None:
        self.tasks: list = []

    def submit(self, function, *args, **kwargs):  # noqa: ANN001
        self.tasks.append((function, args, kwargs))
        return None

    def run_all(self) -> None:
        while self.tasks:
            function, args, kwargs = self.tasks.pop(0)
            function(*args, **kwargs)


class FakeRunner:
    def __init__(self, fixtures_dir: Path, *, mode: str = "ok", partial: bool = False) -> None:
        self.fixtures_dir = fixtures_dir
        self.mode = mode
        self.partial = partial
        self.calls: list[str] = []

    def run(
        self,
        *,
        project_id: str,
        run_id: str,
        source_path: Path,
        output_dir: Path,
        progress_path: Path,
        on_tick=None,
    ) -> EngineRunResult:
        self.calls.append(run_id)
        if self.mode == "error":
            raise AnalysisEngineError("fake engine failure", exit_code=2)
        output_dir.mkdir(parents=True, exist_ok=True)
        progress_path.parent.mkdir(parents=True, exist_ok=True)
        events = [
            ("probe_media", "stage_end"),
            ("split_tracks", "stage_end"),
            ("visual", "stage_end"),
            ("audio", "stage_end"),
            ("aggregation", "stage_end"),
            ("write_results", "stage_end"),
        ]
        with progress_path.open("w", encoding="utf-8") as handle:
            for stage, event in events:
                handle.write(
                    json.dumps(
                        {
                            "event": event,
                            "stage": stage,
                            "status": "success",
                            "elapsed_seconds": 0.1,
                            "timestamp": "test",
                        }
                    )
                    + "\n"
                )
        source = self.fixtures_dir / "gqq视频3"
        shutil.copy2(source / "search_index.json", output_dir / "search_index.json")
        detail = json.loads((source / "analysis_detail.json").read_text(encoding="utf-8-sig"))
        if self.partial:
            detail["meta"]["status"] = "partial"
            detail["meta"]["warnings"] = [
                {"code": "test_partial", "message": "partial result"}
            ]
        (output_dir / "analysis_detail.json").write_text(
            json.dumps(detail, ensure_ascii=False), encoding="utf-8"
        )
        if on_tick:
            on_tick(0.2)
        return EngineRunResult(
            exit_code=0, log_path=output_dir / "fake.log", elapsed_seconds=0.2
        )


class ToggleProvider:
    def __init__(self, dim: int) -> None:
        self.dim = dim
        self.fail = True
        self.inner = FakeEmbeddingProvider(dim=dim)

    def embed(self, texts: list[str], text_type: str) -> list[list[float]]:
        if self.fail:
            raise EmbeddingError("forced embedding failure")
        return self.inner.embed(texts, text_type)


def _build_service(
    fixtures_dir: Path,
    sqlite_factory,
    storage,
    *,
    mode="ok",
    partial=False,
    provider=None,
):
    settings = get_settings().model_copy(
        update={"analysis_keep_runs": 2, "analysis_max_concurrency": 1}
    )
    embedding = EmbeddingService(
        provider=provider or FakeEmbeddingProvider(dim=settings.embedding_dim),
        session_factory=sqlite_factory,
        model="fake-embedding",
        dim=settings.embedding_dim,
        batch_size=16,
    )
    ingest = AnalysisIngestService(
        embedding_service=embedding,
        max_frame_chunks=settings.embed_max_frame_chunks_per_run,
    )
    executor = RecordingExecutor()
    runner = FakeRunner(fixtures_dir, mode=mode, partial=partial)
    service = AnalysisService(
        settings=settings,
        storage=storage,
        runner=runner,
        ingest_service=ingest,
        session_factory=sqlite_factory,
        executor=executor,
    )
    return service, executor, runner


def _start(service, sqlite_factory, project_media, *, force=False):
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        media = db.get(MediaFile, media_id)
        run = service.start_analysis(db, project=project, media=media, force=force)
        return run.id


def test_state_machine_success(fixtures_dir, sqlite_factory, storage, project_media) -> None:
    service, executor, _runner = _build_service(fixtures_dir, sqlite_factory, storage)
    run_id = _start(service, sqlite_factory, project_media)
    with sqlite_factory() as db:
        run = db.get(AnalysisRun, run_id)
        assert run.engine_status == EngineStatus.QUEUED.value
        assert db.get(Project, project_media[0]).status == ProjectStatus.ANALYZING.value

    executor.run_all()

    with sqlite_factory() as db:
        run = db.get(AnalysisRun, run_id)
        assert run.engine_status in (EngineStatus.SUCCEEDED.value, EngineStatus.PARTIAL.value)
        assert run.index_status == IndexStatus.READY.value
        assert run.is_active is True
        assert run.progress == 100
        assert db.get(Project, project_media[0]).status == ProjectStatus.ANALYZED.value
        documents = db.scalars(
            select(AnalysisDocument).where(AnalysisDocument.run_id == run_id)
        ).all()
        assert {item.kind for item in documents} == {"overall", "detail"}
        chunks = db.scalars(
            select(AnalysisChunk).where(AnalysisChunk.run_id == run_id)
        ).all()
        assert chunks
        assert {chunk.kind for chunk in chunks} == {
            "overall",
            "scene",
            "utterance",
            "moment",
            "frame",
            "audio_event",
            "change",
        }
        assert all(len(chunk.embedding) == 1024 for chunk in chunks)
        assert all(chunk.is_active for chunk in chunks)


def test_conflict_and_reanalysis(fixtures_dir, sqlite_factory, storage, project_media) -> None:
    service, executor, _runner = _build_service(fixtures_dir, sqlite_factory, storage)
    first_id = _start(service, sqlite_factory, project_media)
    with pytest.raises(AnalysisConflictError):
        _start(service, sqlite_factory, project_media)
    executor.run_all()

    with pytest.raises(AnalysisConflictError):
        _start(service, sqlite_factory, project_media)

    second_id = _start(service, sqlite_factory, project_media, force=True)
    executor.run_all()
    with sqlite_factory() as db:
        old = db.get(AnalysisRun, first_id)
        new = db.get(AnalysisRun, second_id)
        assert old.is_active is False
        assert new.is_active is True
        assert db.scalar(
            select(func.count())
            .select_from(AnalysisChunk)
            .where(AnalysisChunk.run_id == first_id, AnalysisChunk.is_active.is_(True))
        ) == 0
        assert db.scalar(
            select(func.count())
            .select_from(AnalysisChunk)
            .where(AnalysisChunk.run_id == second_id, AnalysisChunk.is_active.is_(True))
        ) > 0


def test_engine_failure_rolls_back_project_status(
    fixtures_dir, sqlite_factory, storage, project_media
) -> None:
    service, executor, _runner = _build_service(
        fixtures_dir, sqlite_factory, storage, mode="error"
    )
    run_id = _start(service, sqlite_factory, project_media)
    executor.run_all()
    with sqlite_factory() as db:
        run = db.get(AnalysisRun, run_id)
        assert run.engine_status == EngineStatus.FAILED.value
        assert run.index_status == IndexStatus.FAILED.value
        assert "fake engine failure" in (run.error or "")
        assert db.get(Project, project_media[0]).status == ProjectStatus.UPLOADED.value


def test_failed_reanalysis_keeps_old_active(
    fixtures_dir, sqlite_factory, storage, project_media
) -> None:
    service, executor, runner = _build_service(fixtures_dir, sqlite_factory, storage)
    first_id = _start(service, sqlite_factory, project_media)
    executor.run_all()

    runner.mode = "error"
    second_id = _start(service, sqlite_factory, project_media, force=True)
    executor.run_all()
    with sqlite_factory() as db:
        assert db.get(AnalysisRun, first_id).is_active is True
        assert db.get(AnalysisRun, second_id).is_active is False
        assert db.get(Project, project_media[0]).status == ProjectStatus.ANALYZED.value


def test_partial_result_is_ingested(
    fixtures_dir, sqlite_factory, storage, project_media
) -> None:
    service, executor, _runner = _build_service(
        fixtures_dir, sqlite_factory, storage, partial=True
    )
    run_id = _start(service, sqlite_factory, project_media)
    executor.run_all()
    with sqlite_factory() as db:
        run = db.get(AnalysisRun, run_id)
        assert run.engine_status == EngineStatus.PARTIAL.value
        assert run.index_status == IndexStatus.READY.value
        assert any(item.get("code") == "test_partial" for item in run.warnings)
        assert db.get(Project, project_media[0]).status == ProjectStatus.ANALYZED.value


def test_reindex_recovers_from_files_after_failed_ingest(
    fixtures_dir, sqlite_factory, storage, project_media
) -> None:
    provider = ToggleProvider(1024)
    service, executor, _runner = _build_service(
        fixtures_dir, sqlite_factory, storage, provider=provider
    )
    run_id = _start(service, sqlite_factory, project_media)
    executor.run_all()
    with sqlite_factory() as db:
        run = db.get(AnalysisRun, run_id)
        assert run.engine_status in (
            EngineStatus.SUCCEEDED.value,
            EngineStatus.PARTIAL.value,
        )
        assert run.index_status == IndexStatus.FAILED.value
        assert db.scalar(
            select(func.count())
            .select_from(AnalysisDocument)
            .where(AnalysisDocument.run_id == run_id)
        ) == 0

    provider.fail = False
    with sqlite_factory() as db:
        service.reindex(db, run_id)
    executor.run_all()
    with sqlite_factory() as db:
        run = db.get(AnalysisRun, run_id)
        assert run.index_status == IndexStatus.READY.value
        assert run.is_active is True
        assert db.get(Project, project_media[0]).status == ProjectStatus.ANALYZED.value
        assert db.scalar(
            select(func.count())
            .select_from(AnalysisChunk)
            .where(AnalysisChunk.run_id == run_id)
        ) > 0


def test_recovery_marks_running_failed_and_queues(
    fixtures_dir, sqlite_factory, storage, project_media
) -> None:
    service, executor, _runner = _build_service(fixtures_dir, sqlite_factory, storage)
    queued_id = _start(service, sqlite_factory, project_media)
    project_id, media_id = project_media
    running_id = "run_" + "d" * 12
    with sqlite_factory() as db:
        db.add(
            AnalysisRun(
                id=running_id,
                project_id=project_id,
                media_id=media_id,
                engine_status=EngineStatus.RUNNING.value,
                index_status=IndexStatus.PENDING.value,
                stage="visual",
                progress=30,
                message="画面分析中",
                work_dir=f"analysis/{media_id}/{running_id}",
                warnings=[],
            )
        )
        db.commit()

    service.recover_on_startup()
    with sqlite_factory() as db:
        failed = db.get(AnalysisRun, running_id)
        assert failed.engine_status == EngineStatus.FAILED.value
    assert executor.tasks
    executor.run_all()
    with sqlite_factory() as db:
        recovered = db.get(AnalysisRun, queued_id)
        assert recovered.engine_status in (
            EngineStatus.SUCCEEDED.value,
            EngineStatus.PARTIAL.value,
        )
        assert recovered.is_active is True

def test_start_all_queues_every_video_once(
    fixtures_dir, sqlite_factory, storage, project_media, second_media
) -> None:
    service, executor, _runner = _build_service(fixtures_dir, sqlite_factory, storage)
    project_id, first_media = project_media

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        results = service.start_all_analysis(db, project=project)
    actions = {item["media_id"]: item["action"] for item in results}
    assert actions == {first_media: "started", second_media: "started"}

    with sqlite_factory() as db:
        runs = db.scalars(
            select(AnalysisRun).where(AnalysisRun.project_id == project_id)
        ).all()
        assert len(runs) == 2
        assert all(run.engine_status == EngineStatus.QUEUED.value for run in runs)

        # A second click while both are queued must not create duplicates.
        project = db.get(Project, project_id)
        again = service.start_all_analysis(db, project=project)
    assert all(item["action"] == "skipped" for item in again)
    assert all(item["message"] == "已有分析任务进行中" for item in again)

    executor.run_all()

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        finished = service.start_all_analysis(db, project=project)
    assert all(item["action"] == "skipped" for item in finished)
    assert all(item["message"] == "已经分析完成" for item in finished)


def test_analysis_finalize_invalidates_vector_cache(
    fixtures_dir, sqlite_factory, storage, project_media
) -> None:
    from app.services import vector_cache
    from app.services.vector_cache import build_project_matrix

    vector_cache.reset_default_vector_cache()
    try:
        project_id, _media_id = project_media
        default_cache = vector_cache.get_vector_cache()
        with sqlite_factory() as db:
            default_cache.put(project_id, build_project_matrix(db, project_id))
        assert default_cache.peek(project_id) is not None

        service, executor, _runner = _build_service(fixtures_dir, sqlite_factory, storage)
        _start(service, sqlite_factory, project_media)
        executor.run_all()
        assert default_cache.peek(project_id) is None
    finally:
        vector_cache.reset_default_vector_cache()
