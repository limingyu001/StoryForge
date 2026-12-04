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

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

TMP_DIR = Path(tempfile.mkdtemp(prefix="storyforge-director-tests-"))
os.environ.setdefault("DATABASE_URL", f"sqlite+pysqlite:///{TMP_DIR / 'test.db'}")
os.environ.setdefault("STORAGE_ROOT", str(TMP_DIR / "storage"))
os.environ.setdefault("AUTO_CREATE_TABLES", "false")
os.environ.setdefault("DIRECTOR_LLM_BACKEND", "stub")

import pytest  # noqa: E402

from app.agents.director.contracts import DirectorInput  # noqa: E402
from app.db.session import Base, SessionLocal, engine  # noqa: E402
from app.models import (  # noqa: E402
    DirectorEventRecord,
    DirectorJob,
    MediaFile,
    Project,
)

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
        for model in (DirectorEventRecord, DirectorJob, MediaFile, Project):
            session.query(model).delete()
        session.commit()
        yield session
        session.rollback()


@pytest.fixture
def project(db_session) -> str:
    db_session.add(Project(id=PROJECT_ID, name="导演单测项目"))
    db_session.commit()
    return PROJECT_ID
