"""Cross-project reuse of analysis documents for identical video bytes."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.models.analysis import AnalysisChunk, AnalysisRun, EngineStatus, IndexStatus
from app.models.media_file import MediaFile
from app.models.project import Project, ProjectStatus
from app.services.analysis_engine import EngineRunResult
from app.services.analysis_ingest import AnalysisIngestService
from app.services.analysis_service import AnalysisService
from app.services.embedding_service import EmbeddingService, FakeEmbeddingProvider

PROJECT_A = "project_" + "1" * 12
MEDIA_A = "media_" + "1" * 12
PROJECT_B = "project_" + "2" * 12
MEDIA_B = "media_" + "2" * 12
VIDEO_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"same-video-content" * 64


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
    def __init__(self, fixtures_dir: Path) -> None:
        self.fixtures_dir = fixtures_dir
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
        output_dir.mkdir(parents=True, exist_ok=True)
        progress_path.parent.mkdir(parents=True, exist_ok=True)
        with progress_path.open("w", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "event": "stage_end",
                        "stage": "write_results",
                        "status": "success",
                        "elapsed_seconds": 0.1,
                        "timestamp": "test",
                    }
                )
                + "\n"
            )
        source = self.fixtures_dir / "gqq视频3"
        shutil.copy2(source / "search_index.json", output_dir / "search_index.json")
        shutil.copy2(source / "analysis_detail.json", output_dir / "analysis_detail.json")
        if on_tick:
            on_tick(0.2)
        return EngineRunResult(
            exit_code=0, log_path=output_dir / "fake.log", elapsed_seconds=0.2
        )


def _build_service(fixtures_dir: Path, sqlite_factory, storage):
    settings = get_settings().model_copy(
        update={"analysis_keep_runs": 2, "analysis_max_concurrency": 1}
    )
    embedding = EmbeddingService(
        provider=FakeEmbeddingProvider(dim=settings.embedding_dim),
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
    runner = FakeRunner(fixtures_dir)
    service = AnalysisService(
        settings=settings,
        storage=storage,
        runner=runner,
        ingest_service=ingest,
        session_factory=sqlite_factory,
        executor=executor,
    )
    return service, executor, runner


def _create_project_media(
    sqlite_factory,
    storage,
    *,
    project_id: str,
    media_id: str,
    content: bytes = VIDEO_BYTES,
    with_hash: bool = True,
) -> None:
    storage.create_project_structure(project_id)
    source = storage.project_dir(project_id) / "source" / f"{media_id}.mp4"
    source.write_bytes(content)
    with sqlite_factory() as db:
        db.add(
            Project(id=project_id, name=project_id, status=ProjectStatus.UPLOADED.value)
        )
        db.add(
            MediaFile(
                id=media_id,
                project_id=project_id,
                file_name=f"{media_id}.mp4",
                file_path=f"source/{media_id}.mp4",
                file_type="video",
                file_size=len(content),
                content_sha256=(
                    hashlib.sha256(content).hexdigest() if with_hash else None
                ),
            )
        )
        db.commit()


def _start(service, sqlite_factory, project_id, media_id, *, force=False) -> str:
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        media = db.get(MediaFile, media_id)
        run = service.start_analysis(db, project=project, media=media, force=force)
        return run.id


def _prepare_two_projects(fixtures_dir, sqlite_factory, storage):
    service, executor, runner = _build_service(fixtures_dir, sqlite_factory, storage)
    _create_project_media(
        sqlite_factory, storage, project_id=PROJECT_A, media_id=MEDIA_A
    )
    _create_project_media(
        sqlite_factory, storage, project_id=PROJECT_B, media_id=MEDIA_B
    )
    first_run_id = _start(service, sqlite_factory, PROJECT_A, MEDIA_A)
    executor.run_all()
    assert len(runner.calls) == 1
    return service, executor, runner, first_run_id


def test_reuses_analysis_from_another_project(
    fixtures_dir, sqlite_factory, storage
) -> None:
    service, executor, runner, first_run_id = _prepare_two_projects(
        fixtures_dir, sqlite_factory, storage
    )

    second_run_id = _start(service, sqlite_factory, PROJECT_B, MEDIA_B)
    executor.run_all()

    # The engine only ran for project A.
    assert len(runner.calls) == 1

    with sqlite_factory() as db:
        run = db.get(AnalysisRun, second_run_id)
        assert run.engine_status == EngineStatus.SUCCEEDED.value
        assert run.index_status == IndexStatus.READY.value
        assert run.is_active is True
        assert run.reused_from_run_id == first_run_id
        assert run.message == "已复用相同视频的分析结果"
        assert run.progress == 100

        chunks = db.scalars(
            select(AnalysisChunk).where(AnalysisChunk.project_id == PROJECT_B)
        ).all()
        assert chunks
        assert all(chunk.is_active for chunk in chunks)
        assert all(chunk.media_id == MEDIA_B for chunk in chunks)

        # Project A's own result is untouched.
        assert db.get(AnalysisRun, first_run_id).is_active is True

        # The copied documents live in project B's own analysis directory.
        detail_path = storage.resolve_analysis_path(PROJECT_B, run.detail_path)
        index_path = storage.resolve_analysis_path(PROJECT_B, run.index_path)
        assert detail_path.is_file()
        assert index_path.is_file()
        assert json.loads(detail_path.read_text(encoding="utf-8-sig"))["schema_version"]


def test_force_reanalysis_runs_the_engine(
    fixtures_dir, sqlite_factory, storage
) -> None:
    service, executor, runner, _ = _prepare_two_projects(
        fixtures_dir, sqlite_factory, storage
    )
    reused_run_id = _start(service, sqlite_factory, PROJECT_B, MEDIA_B)
    executor.run_all()
    assert len(runner.calls) == 1

    forced_run_id = _start(service, sqlite_factory, PROJECT_B, MEDIA_B, force=True)
    executor.run_all()
    assert len(runner.calls) == 2

    with sqlite_factory() as db:
        forced = db.get(AnalysisRun, forced_run_id)
        assert forced.reused_from_run_id is None
        assert forced.is_active is True
        assert db.get(AnalysisRun, reused_run_id).is_active is False


def test_different_pipeline_signature_runs_the_engine(
    fixtures_dir, sqlite_factory, storage
) -> None:
    service, executor, runner, _ = _prepare_two_projects(
        fixtures_dir, sqlite_factory, storage
    )
    service.pipeline_signature = "different-pipeline"

    second_run_id = _start(service, sqlite_factory, PROJECT_B, MEDIA_B)
    executor.run_all()

    assert len(runner.calls) == 2
    with sqlite_factory() as db:
        run = db.get(AnalysisRun, second_run_id)
        assert run.reused_from_run_id is None
        assert run.pipeline_signature == "different-pipeline"


def test_reuse_falls_back_to_database_documents(
    fixtures_dir, sqlite_factory, storage
) -> None:
    service, executor, runner, first_run_id = _prepare_two_projects(
        fixtures_dir, sqlite_factory, storage
    )
    with sqlite_factory() as db:
        source = db.get(AnalysisRun, first_run_id)
        for relative in (source.detail_path, source.index_path):
            path = storage.resolve_analysis_path(PROJECT_A, relative)
            path.unlink()

    second_run_id = _start(service, sqlite_factory, PROJECT_B, MEDIA_B)
    executor.run_all()

    assert len(runner.calls) == 1
    with sqlite_factory() as db:
        run = db.get(AnalysisRun, second_run_id)
        assert run.index_status == IndexStatus.READY.value
        assert run.reused_from_run_id == first_run_id
        assert db.scalar(
            select(AnalysisChunk.id).where(
                AnalysisChunk.project_id == PROJECT_B,
                AnalysisChunk.is_active.is_(True),
            )
        ) is not None


def test_legacy_media_without_hash_is_hashed_and_reused(
    fixtures_dir, sqlite_factory, storage
) -> None:
    service, executor, runner = _build_service(fixtures_dir, sqlite_factory, storage)
    _create_project_media(
        sqlite_factory, storage, project_id=PROJECT_A, media_id=MEDIA_A, with_hash=False
    )
    _create_project_media(
        sqlite_factory, storage, project_id=PROJECT_B, media_id=MEDIA_B, with_hash=False
    )

    first_run_id = _start(service, sqlite_factory, PROJECT_A, MEDIA_A)
    executor.run_all()
    with sqlite_factory() as db:
        media_a = db.get(MediaFile, MEDIA_A)
        assert media_a.content_sha256 == hashlib.sha256(VIDEO_BYTES).hexdigest()

    second_run_id = _start(service, sqlite_factory, PROJECT_B, MEDIA_B)
    executor.run_all()
    assert len(runner.calls) == 1

    with sqlite_factory() as db:
        media_b = db.get(MediaFile, MEDIA_B)
        assert media_b.content_sha256 == hashlib.sha256(VIDEO_BYTES).hexdigest()
        assert db.get(AnalysisRun, second_run_id).reused_from_run_id == first_run_id


def test_startup_backfills_signature_for_existing_runs(
    fixtures_dir, sqlite_factory, storage
) -> None:
    service, _executor, _runner = _build_service(fixtures_dir, sqlite_factory, storage)
    _create_project_media(
        sqlite_factory, storage, project_id=PROJECT_A, media_id=MEDIA_A
    )
    legacy_run_id = "run_" + "9" * 12
    with sqlite_factory() as db:
        db.add(
            AnalysisRun(
                id=legacy_run_id,
                project_id=PROJECT_A,
                media_id=MEDIA_A,
                engine_status=EngineStatus.SUCCEEDED.value,
                index_status=IndexStatus.READY.value,
                is_active=True,
                work_dir=f"analysis/{MEDIA_A}/{legacy_run_id}",
                warnings=[],
            )
        )
        db.commit()

    service.recover_on_startup()

    with sqlite_factory() as db:
        assert (
            db.get(AnalysisRun, legacy_run_id).pipeline_signature
            == service.pipeline_signature
        )


def test_different_video_is_not_reused(fixtures_dir, sqlite_factory, storage) -> None:
    service, executor, runner = _build_service(fixtures_dir, sqlite_factory, storage)
    _create_project_media(
        sqlite_factory, storage, project_id=PROJECT_A, media_id=MEDIA_A
    )
    _create_project_media(
        sqlite_factory,
        storage,
        project_id=PROJECT_B,
        media_id=MEDIA_B,
        content=VIDEO_BYTES + b"different",
    )

    _start(service, sqlite_factory, PROJECT_A, MEDIA_A)
    executor.run_all()
    second_run_id = _start(service, sqlite_factory, PROJECT_B, MEDIA_B)
    executor.run_all()

    assert len(runner.calls) == 2
    with sqlite_factory() as db:
        assert db.get(AnalysisRun, second_run_id).reused_from_run_id is None

def test_deleting_analysed_project_preserves_result_for_other_project(
    fixtures_dir, sqlite_factory, storage
) -> None:
    from app.services.project_service import ProjectService

    service, executor, runner = _build_service(fixtures_dir, sqlite_factory, storage)
    _create_project_media(
        sqlite_factory, storage, project_id=PROJECT_A, media_id=MEDIA_A
    )
    # Legacy target without a stored hash must still be recognised by bytes.
    _create_project_media(
        sqlite_factory,
        storage,
        project_id=PROJECT_B,
        media_id=MEDIA_B,
        with_hash=False,
    )
    first_run_id = _start(service, sqlite_factory, PROJECT_A, MEDIA_A)
    executor.run_all()
    assert len(runner.calls) == 1

    projects = ProjectService(storage=storage, analysis_service=service)
    with sqlite_factory() as db:
        projects.delete_project(db, PROJECT_A)

    with sqlite_factory() as db:
        assert db.get(Project, PROJECT_A) is None
        assert db.get(MediaFile, MEDIA_A) is None
        assert db.get(AnalysisRun, first_run_id) is None
        preserved = db.scalars(
            select(AnalysisRun).where(
                AnalysisRun.project_id == PROJECT_B,
                AnalysisRun.media_id == MEDIA_B,
            )
        ).all()
        assert len(preserved) == 1
        kept = preserved[0]
        kept_id = kept.id
        assert kept.is_active is True
        assert kept.index_status == IndexStatus.READY.value
        assert kept.reused_from_run_id == first_run_id
        assert db.get(MediaFile, MEDIA_B).content_sha256 == hashlib.sha256(
            VIDEO_BYTES
        ).hexdigest()
        assert db.get(Project, PROJECT_B).status == ProjectStatus.ANALYZED.value
        assert db.scalar(
            select(AnalysisChunk.id).where(
                AnalysisChunk.project_id == PROJECT_B,
                AnalysisChunk.is_active.is_(True),
            )
        ) is not None

    # The preserved copy keeps cross-project reuse working after the source
    # project is gone.
    project_c = "project_" + "3" * 12
    media_c = "media_" + "3" * 12
    _create_project_media(
        sqlite_factory, storage, project_id=project_c, media_id=media_c
    )
    third_run_id = _start(service, sqlite_factory, project_c, media_c)
    executor.run_all()
    assert len(runner.calls) == 1
    with sqlite_factory() as db:
        assert db.get(AnalysisRun, third_run_id).reused_from_run_id == kept_id


def test_deleting_project_does_not_duplicate_existing_result_in_other_project(
    fixtures_dir, sqlite_factory, storage
) -> None:
    from app.services.project_service import ProjectService

    service, executor, runner, first_run_id = _prepare_two_projects(
        fixtures_dir, sqlite_factory, storage
    )
    second_run_id = _start(service, sqlite_factory, PROJECT_B, MEDIA_B)
    executor.run_all()
    assert len(runner.calls) == 1

    with sqlite_factory() as db:
        ProjectService(storage=storage, analysis_service=service).delete_project(
            db, PROJECT_A
        )

    with sqlite_factory() as db:
        runs = db.scalars(
            select(AnalysisRun).where(AnalysisRun.project_id == PROJECT_B)
        ).all()
        assert [run.id for run in runs] == [second_run_id]
        assert db.get(AnalysisRun, first_run_id) is None
        assert runs[0].is_active is True
        assert runs[0].reused_from_run_id == first_run_id
