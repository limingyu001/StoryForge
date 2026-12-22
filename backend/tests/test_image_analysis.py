from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select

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
from app.services.analysis_engine import EngineRunResult
from app.services.analysis_ingest import AnalysisIngestService
from app.services.analysis_service import AnalysisService, compute_progress
from app.services.chunk_builder import build_chunks
from app.services.embedding_service import (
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


class ImageFakeRunner:
    def __init__(self, detail: dict, index: dict) -> None:
        self.detail = detail
        self.index = index
        self.calls: list[dict] = []

    def run(
        self,
        *,
        project_id: str,
        run_id: str,
        source_path: Path,
        output_dir: Path,
        progress_path: Path,
        media_type: str = "video",
        on_tick=None,
    ) -> EngineRunResult:
        self.calls.append({"run_id": run_id, "media_type": media_type})
        output_dir.mkdir(parents=True, exist_ok=True)
        progress_path.parent.mkdir(parents=True, exist_ok=True)
        events = [
            ("image", "stage_start"),
            ("image", "stage_end"),
            ("write_results", "stage_start"),
            ("write_results", "stage_end"),
        ]
        with progress_path.open("w", encoding="utf-8") as handle:
            for stage, event in events:
                handle.write(
                    json.dumps(
                        {
                            "event": event,
                            "stage": stage,
                            "status": "success" if event == "stage_end" else "started",
                            "elapsed_seconds": 0.1,
                            "timestamp": "test",
                        }
                    )
                    + "\n"
                )
        (output_dir / "analysis_detail.json").write_text(
            json.dumps(self.detail, ensure_ascii=False), encoding="utf-8"
        )
        (output_dir / "search_index.json").write_text(
            json.dumps(self.index, ensure_ascii=False), encoding="utf-8"
        )
        if on_tick:
            on_tick(0.2)
        return EngineRunResult(
            exit_code=0, log_path=output_dir / "fake.log", elapsed_seconds=0.2
        )


def _image_documents() -> tuple[dict, dict]:
    overall = {
        "source": "model",
        "title": "海边日落",
        "one_line_summary": "夕阳落在海面，远处有礁石与归鸟",
        "summary": "画面为傍晚海面，橙红色太阳靠近海平线，海面有反光，远处礁石与飞鸟构成前景。",
        "content_type": "风景",
        "tone": ["宁静", "温暖"],
        "narrative_structure": [],
        "main_subjects": [{"name": "太阳", "description": "靠近海平线", "scene_ids": []}],
        "locations": [{"name": "海面", "description": "有反光的海面", "scene_ids": []}],
        "keywords": ["日落", "海边", "夕阳"],
        "cross_modal_insights": [],
        "evidence": {
            "scene_ids": [],
            "change_ids": [],
            "audio_event_ids": [],
            "utterance_ids": [],
        },
        "editing_suggestions": [],
    }
    detail = {
        "schema_version": "2.0",
        "time_unit": "ms",
        "meta": {
            "media_type": "image",
            "source_video": "sunset.png",
            "processing_mode": "image_analysis",
            "duration_ms": None,
            "has_audio": False,
            "status": "ok",
            "analyzed_at_utc": "2026-12-21T00:00:00+00:00",
            "models": {"vision": "qwen3.8-flash"},
            "time_basis": {},
            "settings": {"search_index_max_bytes": 8192},
            "warnings": [],
        },
        "overall": overall,
        "scenes": [],
        "dimensions": {
            "visual": {
                "segments": [],
                "changes": [],
                "change_signals": [],
                "sampling": {
                    "frames_total": 0,
                    "frames_anchor": 0,
                    "frames_change": 0,
                    "frames_representative": 0,
                    "signals_total": 0,
                    "signals_pair_complete": 0,
                    "signals_single_frame": 0,
                    "signals_without_frames": 0,
                },
                "excluded_ranges": [],
            },
            "audio": {
                "status": "unavailable",
                "events": [],
                "speech_ranges": [],
                "clips": [],
                "warnings": [],
            },
            "speech": {
                "status": "unavailable",
                "language_requested": "",
                "utterances": [],
                "transcript": {"language": "", "text": "", "utterance_ids": []},
                "warnings": [],
            },
        },
        "key_moments": [],
        "timeline": [],
    }
    index = {
        "schema_version": "1.0",
        "time_unit": "ms",
        "detail_file": "analysis_detail.json",
        "detail_ref_format": "json_pointer",
        "lookup_hint": "python -m storyforge.lookup --index <this file> --scene <scene_id>",
        "source_video": "sunset.png",
        "duration_ms": None,
        "media_type": "image",
        "status": "ok",
        "generated_at_utc": "2026-12-21T00:00:00+00:00",
        "warnings": [],
        "truncated": {
            "scenes": False,
            "transcript": False,
            "facets": False,
            "overall": False,
            "key_moments": False,
        },
        "overall": {
            "title": overall["title"],
            "one_line_summary": overall["one_line_summary"],
            "content_type": overall["content_type"],
            "tone": overall["tone"],
            "keywords": overall["keywords"],
            "main_subjects": [{"name": "太阳", "scene_ids": []}],
            "locations": [{"name": "海面", "scene_ids": []}],
            "summary": overall["summary"],
        },
        "scenes": [],
        "key_moments": [],
        "facets": {},
        "transcript_outline": [],
        "stats": {
            "scene_count": 0,
            "utterance_count": 0,
            "audio_event_count": 0,
            "key_moment_count": 0,
        },
    }
    return detail, index


def _create_project_media(
    sqlite_factory,
    storage,
    specs: list[dict],
    *,
    project_id: str = "project_" + "d" * 12,
) -> list[tuple[str, str]]:
    storage.create_project_structure(project_id)
    pairs: list[tuple[str, str]] = []
    with sqlite_factory() as db:
        project = Project(
            id=project_id,
            name="图片分析测试项目",
            status=ProjectStatus.UPLOADED.value,
        )
        db.add(project)
        for spec in specs:
            media_id = spec["id"]
            rel_path = f"source/{spec['file_name']}"
            target = storage.project_dir(project_id) / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(spec.get("content", b"image-bytes"))
            db.add(
                MediaFile(
                    id=media_id,
                    project_id=project_id,
                    file_name=spec["file_name"],
                    file_path=rel_path,
                    file_type=spec["file_type"],
                    file_size=target.stat().st_size,
                    content_sha256=spec.get("content_sha256"),
                )
            )
            pairs.append((project_id, media_id))
        db.commit()
    return pairs


def _build_service(
    sqlite_factory,
    storage,
    runner,
    *,
    enable_image_analysis: bool,
):
    settings = get_settings().model_copy(
        update={
            "analysis_keep_runs": 2,
            "analysis_max_concurrency": 1,
            "enable_image_analysis": enable_image_analysis,
        }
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
    service = AnalysisService(
        settings=settings,
        storage=storage,
        runner=runner,
        ingest_service=ingest,
        session_factory=sqlite_factory,
        executor=executor,
    )
    return service, executor


def test_image_analysis_is_rejected_when_feature_flag_is_off(
    sqlite_factory, storage
) -> None:
    detail, index = _image_documents()
    service, _executor = _build_service(
        sqlite_factory,
        storage,
        ImageFakeRunner(detail, index),
        enable_image_analysis=False,
    )
    [(project_id, media_id)] = _create_project_media(
        sqlite_factory,
        storage,
        [{"id": "media_" + "e" * 12, "file_name": "sunset.png", "file_type": "image"}],
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        media = db.get(MediaFile, media_id)
        with pytest.raises(AnalysisConflictError, match="图片分析功能未开启"):
            service.start_analysis(db, project=project, media=media)


def test_image_analysis_runs_once_and_ingests_overall_chunk(
    sqlite_factory, storage
) -> None:
    detail, index = _image_documents()
    runner = ImageFakeRunner(detail, index)
    service, executor = _build_service(
        sqlite_factory,
        storage,
        runner,
        enable_image_analysis=True,
    )
    [(project_id, media_id)] = _create_project_media(
        sqlite_factory,
        storage,
        [
            {
                "id": "media_" + "e" * 12,
                "file_name": "sunset.png",
                "file_type": "image",
                "content_sha256": "a" * 64,
            }
        ],
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        media = db.get(MediaFile, media_id)
        run = service.start_analysis(db, project=project, media=media)
        assert run.pipeline_signature == service.image_pipeline_signature
        assert service.image_pipeline_signature != service.pipeline_signature
        run_id = run.id

    executor.run_all()

    with sqlite_factory() as db:
        run = db.get(AnalysisRun, run_id)
        assert run.engine_status == EngineStatus.SUCCEEDED.value
        assert run.index_status == IndexStatus.READY.value
        assert run.is_active is True
        assert run.duration_ms is None
        assert run.has_audio is False
        documents = db.scalars(
            select(AnalysisDocument).where(AnalysisDocument.run_id == run_id)
        ).all()
        assert {item.kind for item in documents} == {"overall", "detail"}
        detail_doc = next(item for item in documents if item.kind == "detail")
        assert detail_doc.payload["meta"]["media_type"] == "image"
        assert detail_doc.payload["meta"]["duration_ms"] is None
        chunks = db.scalars(
            select(AnalysisChunk).where(AnalysisChunk.run_id == run_id)
        ).all()
        assert len(chunks) == 1
        chunk = chunks[0]
        assert chunk.kind == "overall"
        assert chunk.chunk_key == "overall"
        assert chunk.ref == "/overall"
        assert chunk.start_ms is None and chunk.end_ms is None
        assert chunk.chunk_metadata["media_type"] == "image"
        assert "日落" in chunk.text and "海边" in chunk.text
        assert chunk.is_active is True
        assert chunk.embedding is not None

    assert runner.calls == [{"run_id": run_id, "media_type": "image"}]


def test_start_all_analysis_includes_images_only_when_enabled(
    sqlite_factory, storage
) -> None:
    detail, index = _image_documents()

    def setup(db, storage_root):
        return _create_project_media(
            db,
            storage_root,
            [
                {"id": "media_" + "1" * 12, "file_name": "clip.mp4", "file_type": "video"},
                {"id": "media_" + "2" * 12, "file_name": "photo.png", "file_type": "image"},
            ],
        )

    service_off, _ = _build_service(
        sqlite_factory, storage, ImageFakeRunner(detail, index), enable_image_analysis=False
    )
    setup(sqlite_factory, storage)
    with sqlite_factory() as db:
        project = db.get(Project, "project_" + "d" * 12)
        result_off = service_off.start_all_analysis(db, project=project)
    assert [item["media_id"] for item in result_off] == ["media_" + "1" * 12]

    # Fresh database/project ids for the enabled case.
    service_on, _ = _build_service(
        sqlite_factory, storage, ImageFakeRunner(detail, index), enable_image_analysis=True
    )
    pairs_on = _create_project_media(
        sqlite_factory,
        storage,
        [
            {"id": "media_" + "3" * 12, "file_name": "clip2.mp4", "file_type": "video"},
            {"id": "media_" + "4" * 12, "file_name": "photo2.png", "file_type": "image"},
        ],
        project_id="project_" + "f" * 12,
    )
    project_id_on = pairs_on[0][0]
    with sqlite_factory() as db:
        project_on = db.get(Project, project_id_on)
        result_on = service_on.start_all_analysis(db, project=project_on)
    assert {item["media_id"] for item in result_on} == {
        "media_" + "3" * 12,
        "media_" + "4" * 12,
    }
    assert all(item["action"] == "started" for item in result_on)


def test_find_reusable_run_filters_by_file_type(sqlite_factory, storage) -> None:
    detail, index = _image_documents()
    service, _executor = _build_service(
        sqlite_factory, storage, ImageFakeRunner(detail, index), enable_image_analysis=True
    )
    pairs = _create_project_media(
        sqlite_factory,
        storage,
        [
            {
                "id": "media_" + "5" * 12,
                "file_name": "clip3.mp4",
                "file_type": "video",
                "content_sha256": "b" * 64,
            },
            {
                "id": "media_" + "6" * 12,
                "file_name": "photo3.png",
                "file_type": "image",
                "content_sha256": "b" * 64,
            },
        ],
        project_id="project_" + "7" * 12,
    )
    project_id = pairs[0][0]
    with sqlite_factory() as db:
        video_run = AnalysisRun(
            id="run_" + "1" * 12,
            project_id=project_id,
            media_id="media_" + "5" * 12,
            engine_status=EngineStatus.SUCCEEDED.value,
            index_status=IndexStatus.READY.value,
            is_active=True,
            pipeline_signature=service.image_pipeline_signature,
        )
        db.add(video_run)
        db.commit()

        assert (
            service._find_reusable_run(
                db,
                content_sha256="b" * 64,
                pipeline_signature=service.image_pipeline_signature,
                exclude_run_id="run_" + "9" * 12,
                file_type="image",
            )
            is None
        )

        image_run = AnalysisRun(
            id="run_" + "2" * 12,
            project_id=project_id,
            media_id="media_" + "6" * 12,
            engine_status=EngineStatus.SUCCEEDED.value,
            index_status=IndexStatus.READY.value,
            is_active=True,
            pipeline_signature=service.image_pipeline_signature,
        )
        db.add(image_run)
        db.commit()
        found = service._find_reusable_run(
            db,
            content_sha256="b" * 64,
            pipeline_signature=service.image_pipeline_signature,
            exclude_run_id="run_" + "9" * 12,
            file_type="image",
        )
        assert found is not None and found.id == "run_" + "2" * 12


def test_build_chunks_keeps_video_overall_span_and_adds_image_media_type() -> None:
    detail, index = _image_documents()
    image_chunks = build_chunks(detail, index)
    assert len(image_chunks.chunks) == 1
    overall = image_chunks.chunks[0]
    assert overall.kind == "overall"
    assert overall.start_ms is None and overall.end_ms is None
    assert overall.metadata["media_type"] == "image"

    video_detail = json.loads(json.dumps(detail))
    video_detail["meta"].pop("media_type")
    video_detail["meta"]["duration_ms"] = 60000
    video_detail["meta"]["has_audio"] = False
    video_index = json.loads(json.dumps(index))
    video_index.pop("media_type")
    video_index["duration_ms"] = 60000
    video_chunks = build_chunks(video_detail, video_index)
    video_overall = video_chunks.chunks[0]
    assert video_overall.start_ms == 0 and video_overall.end_ms == 60000
    assert "media_type" not in video_overall.metadata


def test_compute_progress_understands_image_stage() -> None:
    start = [
        {"event": "stage_start", "stage": "config"},
        {"event": "stage_end", "stage": "config"},
        {"event": "stage_start", "stage": "image"},
    ]
    stage, progress, message = compute_progress(start)
    assert stage == "image" and progress == 15 and message == "图片内容识别中"

    finished = start + [{"event": "stage_end", "stage": "image"}]
    stage, progress, message = compute_progress(finished)
    assert stage == "image" and progress == 60 and message == "图片内容识别中完成"
