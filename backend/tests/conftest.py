"""Isolated test environment.

Environment variables must be set *before* importing ``app`` because
``Settings`` is instantiated at module import time. SQLite is used so the whole
suite runs without PostgreSQL or network access.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

TMP_DIR = Path(tempfile.mkdtemp(prefix="storyforge-director-tests-"))
os.environ.setdefault("DATABASE_URL", f"sqlite+pysqlite:///{TMP_DIR / 'test.db'}")
os.environ.setdefault("STORAGE_ROOT", str(TMP_DIR / "storage"))
os.environ.setdefault("ASSET_LIBRARY_DIR", str(TMP_DIR / "asset_library"))
os.environ.setdefault("AUTO_CREATE_TABLES", "false")
os.environ.setdefault("DIRECTOR_LLM_BACKEND", "stub")

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.agents.director.contracts import DirectorInput  # noqa: E402
from app.db.session import Base, SessionLocal, engine  # noqa: E402
from app.editing.service import EditingService  # noqa: E402
from app.models import (  # noqa: E402
    DirectorArtifact,
    DirectorEventRecord,
    DirectorJob,
    DirectorMessage,
    DirectorSession,
    MediaFile,
    Project,
)
from app.models.analysis import AnalysisDocument, AnalysisRun  # noqa: E402
from app.models.project import ProjectStatus  # noqa: E402
from app.storage.local import LocalStorageService  # noqa: E402

PROJECT_ID = "project_abc123def456"


@pytest.fixture(scope="session", autouse=True)
def _tables() -> None:
    import app.models  # noqa: F401  (register all tables)

    Base.metadata.create_all(engine)


@pytest.fixture
def sample_index() -> dict:
    """Three 5-minute sources, 12 scenes, all IDs declared."""

    return {
        "schema_version": "1.0",
        "generated_at_utc": "2026-12-04T00:00:00Z",
        "truncated": False,
        "media": [
            {
                "media_id": f"media_{number:02d}",
                "duration_ms": 300_000,
                "width": 1920,
                "height": 1080,
                "fps": 30,
                "has_audio": True,
            }
            for number in range(1, 4)
        ],
        "scenes": [
            {
                "scene_id": f"scene_{i:04d}",
                "media_id": f"media_{(i - 1) // 4 + 1:02d}",
                "start_ms": ((i - 1) % 4) * 75_000,
                "end_ms": ((i - 1) % 4) * 75_000 + 75_000,
                "narrative_role": "build",
                "highlight": i in (3, 8),
            }
            for i in range(1, 13)
        ],
        "key_moments": [
            {"moment_id": "moment_0003", "media_id": "media_01"},
            {"moment_id": "moment_0008", "media_id": "media_02"},
        ],
        "transcript_outline": [
            {"utterance_id": "uttr_0001", "media_id": "media_01"},
        ],
    }


@pytest.fixture
def sample_input(sample_index: dict) -> DirectorInput:
    return DirectorInput(
        job_id="job_abc123def456",
        project_id=PROJECT_ID,
        index=sample_index,
        intent={"raw_text": "把这批夜市素材剪成 10 分钟横屏纪录片"},
    )


@pytest.fixture
def db_session():
    with SessionLocal() as session:
        for model in (
            DirectorArtifact,
            DirectorMessage,
            DirectorSession,
            DirectorEventRecord,
            DirectorJob,
            AnalysisDocument,
            AnalysisRun,
            MediaFile,
            Project,
        ):
            session.query(model).delete()
        session.commit()
        yield session
        session.rollback()


@pytest.fixture
def project(db_session) -> str:
    db_session.add(Project(id=PROJECT_ID, name="导演单测项目"))
    db_session.commit()
    return PROJECT_ID


@pytest.fixture
def fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures" / "analysis"


@pytest.fixture
def sqlite_factory(tmp_path: Path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'test.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    yield factory
    engine.dispose()


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorageService:
    return LocalStorageService(
        root=tmp_path / "storage",
        max_upload_size_bytes=64 * 1024 * 1024,
        allowed_extensions={".mp4", ".mov"},
        audio_extensions={".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"},
        image_extensions={".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"},
    )


@pytest.fixture
def project_media(sqlite_factory, storage):
    project_id = "project_" + "a" * 12
    media_id = "media_" + "b" * 12
    storage.create_project_structure(project_id)
    source = storage.project_dir(project_id) / "source" / "video.mp4"
    source.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    with sqlite_factory() as db:
        project = Project(
            id=project_id,
            name="测试项目",
            status=ProjectStatus.UPLOADED.value,
        )
        media = MediaFile(
            id=media_id,
            project_id=project_id,
            file_name="video.mp4",
            file_path="source/video.mp4",
            file_type="video",
            file_size=source.stat().st_size,
        )
        db.add_all([project, media])
        db.commit()
    return project_id, media_id


@pytest.fixture
def analysis_run(sqlite_factory, project_media):
    project_id, media_id = project_media
    run_id = "run_" + "c" * 12
    with sqlite_factory() as db:
        run = AnalysisRun(
            id=run_id,
            project_id=project_id,
            media_id=media_id,
            engine_status="succeeded",
            index_status="ready",
            duration_ms=60000,
            has_audio=True,
            is_active=True,
        )
        db.add(run)
        db.commit()
    return run_id


@pytest.fixture
def analysis_detail(sqlite_factory, analysis_run):
    payload = {
        "dimensions": {
            "speech": {
                "utterances": [
                    {
                        "utterance_id": "uttr_0001",
                        "span": {"start_ms": 1000, "end_ms": 3000},
                        "text": "这是第一句。",
                        "status": "ok",
                    },
                    {
                        "utterance_id": "uttr_0002",
                        "span": {"start_ms": 4000, "end_ms": 7000},
                        "text": "这是第二句，稍微长一点。",
                        "status": "ok",
                    },
                ]
            }
        }
    }
    with sqlite_factory() as db:
        db.add(
            AnalysisDocument(
                run_id=analysis_run,
                kind="detail",
                payload=payload,
            )
        )
        db.commit()
    return payload


@pytest.fixture
def second_media(sqlite_factory, storage, project_media):
    project_id, _ = project_media
    media_id = "media_" + "e" * 12
    source = storage.project_dir(project_id) / "source" / "second.mp4"
    source.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    with sqlite_factory() as db:
        db.add(
            MediaFile(
                id=media_id,
                project_id=project_id,
                file_name="second.mp4",
                file_path="source/second.mp4",
                file_type="video",
                file_size=source.stat().st_size,
            )
        )
        db.commit()
    return media_id


@pytest.fixture
def editing_config() -> SimpleNamespace:
    return SimpleNamespace(
        app_version="0.1.0",
        editing_default_fps=30,
        editing_default_width=1920,
        editing_default_height=1080,
        editing_default_sample_rate=48000,
        editing_default_color_space="sdr_rec709",
        editing_default_language="zh-CN",
    )


@pytest.fixture
def editing_service(storage, editing_config) -> EditingService:
    return EditingService(
        storage=storage,
        config=editing_config,
        lock_timeout_seconds=0.5,
        max_document_bytes=1024 * 1024,
    )


@pytest.fixture
def api_client(sqlite_factory, storage, editing_config):
    from fastapi.testclient import TestClient

    from app.api.deps import (
        get_editing_service,
        get_media_service,
        get_project_service,
        get_storage_service,
        get_tts_service,
    )
    from app.db.session import get_db
    from app.main import app
    from app.services.media_service import MediaService
    from app.services.project_service import ProjectService
    from app.services.tts_service import TTSService

    def override_db():
        db = sqlite_factory()
        try:
            yield db
        finally:
            db.close()

    project_service = ProjectService(storage=storage)
    editing_service = EditingService(
        storage=storage,
        config=editing_config,
        lock_timeout_seconds=0.5,
        max_document_bytes=1024 * 1024,
    )

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_project_service] = lambda: project_service
    app.dependency_overrides[get_storage_service] = lambda: storage
    app.dependency_overrides[get_editing_service] = lambda: editing_service
    app.dependency_overrides[get_media_service] = lambda: MediaService(storage=storage)
    tts_service = TTSService(
        settings=SimpleNamespace(
            tts_model="mimo-v2.5-tts",
            tts_voice="mimo_default",
            tts_timeout_seconds=30,
            tts_max_chars=2000,
            resolved_mimo_api_key="test-key",
            resolved_mimo_base_url="https://example.invalid/v1",
        ),
        storage=storage,
    )
    app.dependency_overrides[get_tts_service] = lambda: tts_service

    try:
        # Not used as a context manager, so lifespan (real DB/analysis) is not
        # executed; only the overridden dependencies run.
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
