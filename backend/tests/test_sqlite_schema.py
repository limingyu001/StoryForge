from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.db.init_db import SCHEMA_VERSION, init_db
from app.db.session import Base, build_sqlite_engine
from app.models.analysis import AnalysisRun, EngineStatus, IndexStatus
from app.models.media_file import MediaFile
from app.models.project import Project, ProjectStatus


def _engine(tmp_path: Path):
    engine = build_sqlite_engine(f"sqlite+pysqlite:///{(tmp_path / 'schema.db').as_posix()}")
    init_db(engine)
    return engine


def test_sqlite_schema_indexes_version_and_idempotence(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    init_db(engine)  # idempotent second call
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA journal_mode").scalar().lower() == "wal"
        assert connection.exec_driver_sql("PRAGMA user_version").scalar() == SCHEMA_VERSION
        index_names = {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        }
        assert "uq_active_run_per_media" in index_names
        assert "ix_chunks_project_active" in index_names
        assert "ix_chunks_media_kind" in index_names
        assert "ix_chunks_embedding" not in index_names
        sql = connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE name = 'uq_active_run_per_media'"
        ).scalar()
        assert "WHERE is_active" in sql
        assert "hnsw" not in " ".join(
            str(row[0] or "").lower()
            for row in connection.exec_driver_sql("SELECT sql FROM sqlite_master").fetchall()
        )
    engine.dispose()


def test_partial_unique_index_allows_one_active_run_per_media(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    suffix = uuid.uuid4().hex[:10]
    project_id = f"project_{suffix}"
    media_id = f"media_{suffix}"
    with engine.begin() as connection:
        connection.execute(
            Project.__table__.insert(),
            [{"id": project_id, "name": "p", "status": ProjectStatus.ANALYZED.value}],
        )
        connection.execute(
            MediaFile.__table__.insert(),
            [
                {
                    "id": media_id,
                    "project_id": project_id,
                    "file_name": "a.mp4",
                    "file_path": "source/a.mp4",
                    "file_type": "video",
                    "file_size": 1,
                }
            ],
        )

    def run_row(run_id: str, active: bool) -> dict:
        return {
            "id": run_id,
            "project_id": project_id,
            "media_id": media_id,
            "engine_status": EngineStatus.SUCCEEDED.value,
            "index_status": IndexStatus.READY.value,
            "progress": 100,
            "is_active": active,
            "warnings": [],
        }

    with engine.begin() as connection:
        connection.execute(
            AnalysisRun.__table__.insert(),
            [run_row(f"run_inactive_{suffix}", False), run_row(f"run_inactive2_{suffix}", False)],
        )
        connection.execute(
            AnalysisRun.__table__.insert(), [run_row(f"run_active_{suffix}", True)]
        )
    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(
                AnalysisRun.__table__.insert(),
                [run_row(f"run_active2_{suffix}", True)],
            )
    engine.dispose()


def test_build_sqlite_engine_rejects_non_sqlite_url() -> None:
    with pytest.raises(RuntimeError):
        build_sqlite_engine("postgresql://user:pass@localhost/db")
