"""Backfill existing analysis outputs into a demo project without re-running.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/import_analysis.py
    .venv/Scripts/python.exe scripts/import_analysis.py --fake-embedding
    .venv/Scripts/python.exe scripts/import_analysis.py --only "gqq视频1"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select, update  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db.init_db import init_db  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.analysis import (  # noqa: E402
    AnalysisChunk,
    AnalysisRun,
    EngineStatus,
    IndexStatus,
    generate_run_id,
)
from app.models.media_file import MediaFile  # noqa: E402
from app.models.project import Project, ProjectStatus, generate_project_id  # noqa: E402
from app.services.analysis_ingest import AnalysisIngestService  # noqa: E402
from app.services.embedding_service import (  # noqa: E402
    EmbeddingService,
    FakeEmbeddingProvider,
    create_embedding_service,
)
from app.storage.local import LocalStorageService  # noqa: E402


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _storage(settings) -> LocalStorageService:  # noqa: ANN001
    return LocalStorageService(
        root=settings.storage_root,
        max_upload_size_bytes=settings.max_upload_size_bytes,
        allowed_extensions=settings.allowed_video_extension_set,
    )


def _get_or_create_project(db, storage: LocalStorageService, name: str) -> Project:  # noqa: ANN001
    project = db.scalar(select(Project).where(Project.name == name))
    if project is not None:
        return project
    project_id = generate_project_id()
    storage.create_project_structure(project_id)
    project = Project(id=project_id, name=name, status=ProjectStatus.UPLOADED.value)
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _get_or_create_media(
    db,
    storage: LocalStorageService,
    project: Project,
    video_root: Path,
    source_name: str,
) -> MediaFile:
    media = db.scalar(
        select(MediaFile).where(
            MediaFile.project_id == project.id,
            MediaFile.file_name == source_name,
        )
    )
    if media is not None:
        return media

    project_dir = storage.ensure_project_directory(project.id)
    source_dir = project_dir / "source"
    source_dir.mkdir(parents=True, exist_ok=True)
    destination = source_dir / source_name
    origin = video_root / source_name
    size = 0
    if destination.exists():
        size = destination.stat().st_size
    elif origin.is_file():
        shutil.copy2(origin, destination)
        size = destination.stat().st_size
    media = MediaFile(
        id=f"media_{uuid.uuid4().hex[:12]}",
        project_id=project.id,
        file_name=source_name,
        file_path=f"source/{source_name}",
        file_type="video",
        file_size=size,
    )
    db.add(media)
    db.commit()
    db.refresh(media)
    return media


def _deactivate_previous(db, media_id: str, run_id: str) -> None:
    previous = db.scalars(
        select(AnalysisRun).where(
            AnalysisRun.media_id == media_id,
            AnalysisRun.id != run_id,
            AnalysisRun.is_active.is_(True),
        )
    ).all()
    ids = [item.id for item in previous]
    for item in previous:
        item.is_active = False
    if ids:
        db.execute(
            update(AnalysisChunk)
            .where(AnalysisChunk.run_id.in_(ids))
            .values(is_active=False)
        )
    db.flush()


def import_sample(
    *,
    db,
    storage: LocalStorageService,
    ingest: AnalysisIngestService,
    project: Project,
    video_root: Path,
    sample_dir: Path,
) -> bool:
    detail_path = sample_dir / "analysis_detail.json"
    index_path = sample_dir / "search_index.json"
    if not detail_path.is_file() or not index_path.is_file():
        print(f"  skip {sample_dir.name}: missing JSON")
        return False
    detail_bytes = detail_path.read_bytes()
    index_bytes = index_path.read_bytes()
    detail_sha = _hash(detail_bytes)
    index_sha = _hash(index_bytes)
    detail = json.loads(detail_bytes.decode("utf-8-sig"))
    index = json.loads(index_bytes.decode("utf-8-sig"))
    meta = detail.get("meta") if isinstance(detail.get("meta"), dict) else {}
    source_name = str(meta.get("source_video") or f"{sample_dir.name}.mp4")

    media = _get_or_create_media(db, storage, project, video_root, source_name)
    existing = db.scalar(
        select(AnalysisRun).where(
            AnalysisRun.media_id == media.id,
            AnalysisRun.detail_sha256 == detail_sha,
            AnalysisRun.index_sha256 == index_sha,
            AnalysisRun.index_status == IndexStatus.READY.value,
        )
    )
    if existing is not None:
        print(f"  skip {source_name}: already imported as {existing.id}")
        return False

    run_id = generate_run_id()
    work_dir = f"analysis/{media.id}/{run_id}"
    run_dir = storage.ensure_analysis_run_dir(project.id, media.id, run_id)
    (run_dir / "analysis_detail.json").write_bytes(detail_bytes)
    (run_dir / "search_index.json").write_bytes(index_bytes)

    engine_status = (
        EngineStatus.PARTIAL.value
        if str(meta.get("status") or "") == "partial"
        else EngineStatus.SUCCEEDED.value
    )
    warnings = meta.get("warnings") if isinstance(meta.get("warnings"), list) else []
    run = AnalysisRun(
        id=run_id,
        project_id=project.id,
        media_id=media.id,
        engine_status=engine_status,
        index_status=IndexStatus.INDEXING.value,
        stage="ingest",
        progress=92,
        message="回填写入索引",
        work_dir=work_dir,
        detail_path=f"{work_dir}/analysis_detail.json",
        index_path=f"{work_dir}/search_index.json",
        detail_sha256=detail_sha,
        index_sha256=index_sha,
        duration_ms=meta.get("duration_ms") if isinstance(meta.get("duration_ms"), int) else None,
        has_audio=meta.get("has_audio") if isinstance(meta.get("has_audio"), bool) else None,
        warnings=warnings,
        started_at=datetime.now(timezone.utc),
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    print(f"  ingesting {source_name} -> {run.id}")
    result = ingest.ingest_run(
        db,
        run=run,
        media=media,
        detail=detail,
        index=index,
        detail_path=run.detail_path,
        index_path=run.index_path,
        detail_sha256=detail_sha,
        index_sha256=index_sha,
        progress=lambda stage, progress, message: print(
            f"    [{progress:3d}%] {stage}: {message}"
        ),
    )
    run = db.get(AnalysisRun, run_id)
    run.index_status = IndexStatus.READY.value
    run.stage = "done"
    run.progress = 100
    run.message = "回填完成"
    run.finished_at = datetime.now(timezone.utc)
    run.warnings = list(run.warnings or []) + list(result.warnings)
    _deactivate_previous(db, media.id, run_id)
    run.is_active = True
    db.execute(
        update(AnalysisChunk)
        .where(AnalysisChunk.run_id == run.id)
        .values(is_active=True)
    )
    project.status = ProjectStatus.ANALYZED.value
    db.commit()
    print(f"    chunks={result.chunk_count} cache_hits={result.cache_hits} calls={result.embedding_calls}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="把已有分析 JSON 回填到演示项目")
    parser.add_argument(
        "--outputs-root",
        type=Path,
        default=BACKEND_DIR / "analysis_engine" / "outputs",
    )
    parser.add_argument(
        "--video-root",
        type=Path,
        default=BACKEND_DIR / "analysis_engine" / "vedio",
    )
    parser.add_argument("--project-name", default="演示项目")
    parser.add_argument("--only", action="append", default=None, help="只回填指定样例目录名")
    parser.add_argument(
        "--fake-embedding",
        action="store_true",
        help="不调用真实 Embedding，仅用于离线结构验证（检索分数无意义）",
    )
    args = parser.parse_args()

    settings = get_settings()
    init_db()
    storage = _storage(settings)
    if args.fake_embedding:
        embedding = EmbeddingService(
            provider=FakeEmbeddingProvider(dim=settings.embedding_dim),
            session_factory=SessionLocal,
            model=settings.embedding_model,
            dim=settings.embedding_dim,
            batch_size=settings.embedding_batch_size,
        )
    else:
        embedding = create_embedding_service(settings, SessionLocal)
    ingest = AnalysisIngestService(
        embedding_service=embedding,
        max_frame_chunks=settings.embed_max_frame_chunks_per_run,
    )

    samples = [
        path
        for path in sorted(args.outputs_root.iterdir())
        if path.is_dir() and (path / "analysis_detail.json").is_file()
    ]
    if args.only:
        wanted = set(args.only)
        samples = [path for path in samples if path.name in wanted]
    if not samples:
        print(f"no sample outputs under {args.outputs_root}")
        return 1

    imported = 0
    with SessionLocal() as db:
        project = _get_or_create_project(db, storage, args.project_name)
        print(f"project {project.id} ({project.name})")
        for sample in samples:
            try:
                if import_sample(
                    db=db,
                    storage=storage,
                    ingest=ingest,
                    project=project,
                    video_root=args.video_root,
                    sample_dir=sample,
                ):
                    imported += 1
            except Exception as error:  # noqa: BLE001
                db.rollback()
                print(f"  FAILED {sample.name}: {error}")
        project = db.get(Project, project.id)
        if project is not None:
            project.status = ProjectStatus.ANALYZED.value
            db.commit()
    print(f"done: imported {imported}, skipped {len(samples) - imported}")
    return 0 if imported else 1


if __name__ == "__main__":
    raise SystemExit(main())