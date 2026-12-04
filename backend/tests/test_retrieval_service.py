from __future__ import annotations

import uuid

import pytest
from sqlalchemy import create_engine, delete, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
from app.core.config import get_settings
from app.db.session import Base
from app.models.analysis import AnalysisChunk, AnalysisRun, EngineStatus, IndexStatus
from app.models.media_file import MediaFile
from app.models.project import Project, ProjectStatus
from app.services.embedding_service import EmbeddingService
from app.services.retrieval_service import RetrievalService

DIM = 1024


def _vector(index: int) -> list[float]:
    vector = [0.0] * DIM
    vector[index] = 1.0
    return vector


class FixedProvider:
    def __init__(self, query_vector: list[float]) -> None:
        self.query_vector = query_vector

    def embed(self, texts: list[str], text_type: str) -> list[list[float]]:
        if text_type == "query":
            return [self.query_vector for _ in texts]
        return [_vector(0) for _ in texts]


@pytest.fixture
def postgres_factory():
    settings = get_settings()
    if not settings.database_url.startswith("postgresql"):
        pytest.skip("pgvector integration test requires PostgreSQL")
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            connection.execute(text("SELECT '[1]'::vector"))
        Base.metadata.create_all(engine)
    except SQLAlchemyError as error:
        engine.dispose()
        pytest.skip(f"pgvector unavailable: {error}")
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    try:
        yield factory
    finally:
        engine.dispose()


def test_pgvector_retrieval_filters_and_order(postgres_factory) -> None:
    suffix = uuid.uuid4().hex[:12]
    project_id = f"project_{suffix}"
    media_id = f"media_{suffix}"
    other_media = f"media_{uuid.uuid4().hex[:12]}"
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    session_factory = postgres_factory
    with session_factory() as db:
        db.add(Project(id=project_id, name="retrieval-test", status=ProjectStatus.ANALYZED.value))
        db.add_all(
            [
                MediaFile(
                    id=media_id,
                    project_id=project_id,
                    file_name="food.mp4",
                    file_path="source/food.mp4",
                    file_type="video",
                    file_size=1,
                ),
                MediaFile(
                    id=other_media,
                    project_id=project_id,
                    file_name="other.mp4",
                    file_path="source/other.mp4",
                    file_type="video",
                    file_size=1,
                ),
            ]
        )
        db.commit()
        # No ORM relationships between these models, so commit parents first.
        db.add(
            AnalysisRun(
                id=run_id,
                project_id=project_id,
                media_id=media_id,
                engine_status=EngineStatus.SUCCEEDED.value,
                index_status=IndexStatus.READY.value,
                progress=100,
                is_active=True,
                warnings=[],
            )
        )
        db.commit()
        chunk_specs = [
            ("overall", "scene", "/scenes/0", "食物展示场景", _vector(0), True, 0, 2000, media_id),
            ("frame", "frame", "/dimensions/visual/segments/0/frames/0", "无关画面", _vector(1), True, 0, 1000, media_id),
            ("other", "scene", "/scenes/0", "另一个视频", _vector(2), True, 0, 1000, other_media),
            ("inactive", "scene", "/scenes/1", "停用块", _vector(0), False, 0, 1000, media_id),
        ]
        for key, kind, ref, content, vector, active, start, end, chunk_media in chunk_specs:
            db.add(
                AnalysisChunk(
                    run_id=run_id,
                    project_id=project_id,
                    media_id=chunk_media,
                    chunk_key=key,
                    kind=kind,
                    ref=ref,
                    text=content,
                    text_sha256=uuid.uuid4().hex + uuid.uuid4().hex,
                    chunk_metadata={"source_video": "food.mp4", "file": "should-not-leak"},
                    embedding=vector,
                    embedding_model="test",
                    embedding_dim=DIM,
                    is_active=active,
                    start_ms=start,
                    end_ms=end,
                )
            )
        db.commit()

    embedding = EmbeddingService(
        provider=FixedProvider(_vector(0)),
        session_factory=session_factory,
        model="test",
        dim=DIM,
        batch_size=8,
        enable_cache=False,
    )
    service = RetrievalService(embedding_service=embedding)
    try:
        with session_factory() as db:
            results = service.search(db, project_id=project_id, query="食物", top_k=5)
            assert results
            assert results[0]["text"] == "食物展示场景"
            assert results[0]["score"] > 0.99
            assert any(item["media_id"] == media_id for item in results)
            assert all("file" not in item["metadata"] for item in results)

            frames = service.search(db, project_id=project_id, query="食物", kinds=["frame"])
            assert frames and all(item["kind"] == "frame" for item in frames)

            by_media = service.search(db, project_id=project_id, query="食物", media_id=other_media)
            assert by_media and all(item["media_id"] == other_media for item in by_media)

            by_time = service.search(
                db, project_id=project_id, query="食物", start_ms=1500, end_ms=2500
            )
            assert by_time and all(item["span"]["end_ms"] > 1500 for item in by_time)
            empty = service.search(
                db, project_id=project_id, query="食物", start_ms=5000, end_ms=6000
            )
            assert empty == []
    finally:
        with session_factory() as db:
            db.execute(delete(AnalysisChunk).where(AnalysisChunk.project_id == project_id))
            db.execute(
                delete(AnalysisRun).where(AnalysisRun.project_id == project_id)
            )
            db.execute(delete(MediaFile).where(MediaFile.project_id == project_id))
            db.execute(delete(Project).where(Project.id == project_id))
            db.commit()