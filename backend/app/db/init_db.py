"""SQLite schema bootstrap: create_all + additive columns + indexes + version."""

from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import Base, engine

logger = logging.getLogger(__name__)

#: Bumped when init_db adds a non-additive schema change. Stored in PRAGMA user_version.
SCHEMA_VERSION = 1


def _table_columns(connection, table: str) -> set[str]:
    return {
        row[1]
        for row in connection.execute(text(f"PRAGMA table_info({table})")).fetchall()
    }


def _add_missing_columns(connection, table: str, additions: list[tuple[str, str]]) -> None:
    existing = _table_columns(connection, table)
    for name, definition in additions:
        if name in existing:
            continue
        connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {definition}"))


def _ensure_project_columns(db_engine) -> None:
    """Add columns introduced after the initial create_all() rollout."""
    with db_engine.begin() as connection:
        _add_missing_columns(
            connection,
            "projects",
            [
                ("orientation", "VARCHAR(16) NOT NULL DEFAULT 'landscape'"),
                ("agent_mode", "VARCHAR(16)"),
            ],
        )


def _ensure_analysis_columns(db_engine) -> None:
    """Add analysis-reuse columns introduced after the initial rollout."""
    with db_engine.begin() as connection:
        _add_missing_columns(
            connection,
            "media_files",
            [("content_sha256", "CHAR(64)")],
        )
        _add_missing_columns(
            connection,
            "analysis_runs",
            [
                ("pipeline_signature", "VARCHAR(64)"),
                ("reused_from_run_id", "VARCHAR(40)"),
                ("reuse_allowed", "BOOLEAN NOT NULL DEFAULT 1"),
            ],
        )


def _ensure_director_columns(db_engine) -> None:
    """Add Phase 1 agent columns to the legacy ``director_*`` tables."""
    additions: dict[str, list[tuple[str, str]]] = {
        "director_sessions": [
            ("active_draft_id", "VARCHAR(64)"),
            ("current_turn_id", "VARCHAR(64)"),
        ],
        "director_artifacts": [
            ("base_sequence_revision", "INTEGER"),
        ],
        "director_jobs": [
            ("session_id", "VARCHAR(40)"),
            ("stage", "VARCHAR(32)"),
            ("draft_id", "VARCHAR(64)"),
            ("result_json", "TEXT"),
            ("cancel_requested", "BOOLEAN NOT NULL DEFAULT 0"),
        ],
    }
    with db_engine.begin() as connection:
        for table, columns in additions.items():
            _add_missing_columns(connection, table, columns)
        for statement in (
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_director_events_job_seq "
            "ON director_events(job_id, seq)",
            "CREATE INDEX IF NOT EXISTS ix_director_messages_client "
            "ON director_messages(session_id, client_message_id)",
        ):
            try:
                connection.execute(text(statement))
            except SQLAlchemyError as error:
                # Legacy rows may already violate the unique event index. Do
                # not block startup: append_event still retries on conflict.
                logger.warning("Director index skipped: %s", error)


def _create_indexes(db_engine) -> None:
    statements = [
        (
            "uq_active_run_per_media",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_active_run_per_media "
            "ON analysis_runs(media_id) WHERE is_active",
        ),
        (
            "ix_chunks_project_active",
            "CREATE INDEX IF NOT EXISTS ix_chunks_project_active "
            "ON analysis_chunks(project_id, is_active)",
        ),
        (
            "ix_chunks_media_kind",
            "CREATE INDEX IF NOT EXISTS ix_chunks_media_kind "
            "ON analysis_chunks(media_id, kind)",
        ),
        (
            "ix_media_files_content_sha256",
            "CREATE INDEX IF NOT EXISTS ix_media_files_content_sha256 "
            "ON media_files(content_sha256)",
        ),
        (
            "ix_analysis_runs_pipeline_signature",
            "CREATE INDEX IF NOT EXISTS ix_analysis_runs_pipeline_signature "
            "ON analysis_runs(pipeline_signature)",
        ),
    ]
    with db_engine.begin() as connection:
        for name, statement in statements:
            try:
                connection.execute(text(statement))
            except SQLAlchemyError as error:
                raise RuntimeError(f"创建索引 {name} 失败：{error}") from error


def _set_schema_version(db_engine) -> None:
    with db_engine.begin() as connection:
        current = int(connection.execute(text("PRAGMA user_version")).scalar() or 0)
        if current > SCHEMA_VERSION:
            raise RuntimeError(
                f"数据库 schema 版本 {current} 高于当前程序支持的 {SCHEMA_VERSION}"
            )
        connection.execute(text(f"PRAGMA user_version = {int(SCHEMA_VERSION)}"))


def init_db(target_engine=None) -> None:
    """Create missing tables, indexes and record the schema version (SQLite)."""
    db_engine = target_engine if target_engine is not None else engine
    if db_engine.dialect.name != "sqlite":
        raise RuntimeError(
            "StoryForge 仅支持 SQLite 数据库；PostgreSQL/pgvector 支持已移除。"
        )

    # Importing the models package registers every table on Base.metadata.
    import app.models  # noqa: F401

    Base.metadata.create_all(bind=db_engine)
    _ensure_project_columns(db_engine)
    _ensure_analysis_columns(db_engine)
    _ensure_director_columns(db_engine)
    _create_indexes(db_engine)
    _set_schema_version(db_engine)
    logger.info("Database tables are ready (SQLite, schema v%s)", SCHEMA_VERSION)
