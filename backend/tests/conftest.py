from __future__ import annotations

import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import app.models  # noqa: E402,F401
from app.db.session import Base  # noqa: E402
from app.models.media_file import MediaFile  # noqa: E402
from app.models.project import Project, ProjectStatus  # noqa: E402
from app.storage.local import LocalStorageService  # noqa: E402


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