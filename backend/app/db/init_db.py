import logging

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import Base, engine

logger = logging.getLogger(__name__)


def _ensure_pgvector() -> None:
    with engine.begin() as connection:
        try:
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        except SQLAlchemyError as error:
            raise RuntimeError(
                "PostgreSQL 缺少 pgvector 扩展。请由 postgres 超级用户执行："
                'CREATE EXTENSION vector; 然后重启后端。'
            ) from error


def _create_vector_indexes() -> None:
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
            "ix_chunks_embedding",
            "CREATE INDEX IF NOT EXISTS ix_chunks_embedding ON analysis_chunks "
            "USING hnsw (embedding vector_cosine_ops) WHERE is_active",
        ),
    ]
    with engine.begin() as connection:
        for name, statement in statements:
            try:
                connection.execute(text(statement))
            except SQLAlchemyError as error:
                raise RuntimeError(f"创建索引 {name} 失败：{error}") from error


def _ensure_project_columns() -> None:
    """Add columns introduced after the initial create_all() rollout."""
    with engine.begin() as connection:
        if engine.dialect.name == "postgresql":
            connection.execute(
                text(
                    "ALTER TABLE projects ADD COLUMN IF NOT EXISTS "
                    "orientation VARCHAR(16) NOT NULL DEFAULT 'landscape'"
                )
            )
            connection.execute(
                text(
                    "ALTER TABLE projects ADD COLUMN IF NOT EXISTS "
                    "agent_mode VARCHAR(16)"
                )
            )
            return
        if engine.dialect.name == "sqlite":
            columns = {
                row[1]
                for row in connection.execute(
                    text("PRAGMA table_info(projects)")
                ).fetchall()
            }
            if "orientation" not in columns:
                connection.execute(
                    text(
                        "ALTER TABLE projects ADD COLUMN orientation "
                        "VARCHAR(16) NOT NULL DEFAULT 'landscape'"
                    )
                )
            if "agent_mode" not in columns:
                connection.execute(
                    text(
                        "ALTER TABLE projects ADD COLUMN agent_mode "
                        "VARCHAR(16)"
                    )
                )


def _ensure_analysis_columns() -> None:
    """Add analysis-reuse columns introduced after the initial rollout."""
    with engine.begin() as connection:
        if engine.dialect.name == "postgresql":
            connection.execute(
                text(
                    "ALTER TABLE media_files ADD COLUMN IF NOT EXISTS "
                    "content_sha256 CHAR(64)"
                )
            )
            connection.execute(
                text(
                    "ALTER TABLE analysis_runs ADD COLUMN IF NOT EXISTS "
                    "pipeline_signature VARCHAR(64)"
                )
            )
            connection.execute(
                text(
                    "ALTER TABLE analysis_runs ADD COLUMN IF NOT EXISTS "
                    "reused_from_run_id VARCHAR(40)"
                )
            )
            connection.execute(
                text(
                    "ALTER TABLE analysis_runs ADD COLUMN IF NOT EXISTS "
                    "reuse_allowed BOOLEAN NOT NULL DEFAULT true"
                )
            )
            connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_media_files_content_sha256 "
                    "ON media_files(content_sha256)"
                )
            )
            connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_analysis_runs_pipeline_signature "
                    "ON analysis_runs(pipeline_signature)"
                )
            )
            return

        if engine.dialect.name == "sqlite":
            media_columns = {
                row[1]
                for row in connection.execute(
                    text("PRAGMA table_info(media_files)")
                ).fetchall()
            }
            if "content_sha256" not in media_columns:
                connection.execute(
                    text("ALTER TABLE media_files ADD COLUMN content_sha256 CHAR(64)")
                )
            run_columns = {
                row[1]
                for row in connection.execute(
                    text("PRAGMA table_info(analysis_runs)")
                ).fetchall()
            }
            if "pipeline_signature" not in run_columns:
                connection.execute(
                    text(
                        "ALTER TABLE analysis_runs ADD COLUMN "
                        "pipeline_signature VARCHAR(64)"
                    )
                )
            if "reused_from_run_id" not in run_columns:
                connection.execute(
                    text(
                        "ALTER TABLE analysis_runs ADD COLUMN "
                        "reused_from_run_id VARCHAR(40)"
                    )
                )
            if "reuse_allowed" not in run_columns:
                connection.execute(
                    text(
                        "ALTER TABLE analysis_runs ADD COLUMN "
                        "reuse_allowed BOOLEAN NOT NULL DEFAULT 1"
                    )
                )


def _ensure_director_columns() -> None:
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
            (
                "cancel_requested",
                "BOOLEAN NOT NULL DEFAULT false",
            ),
        ],
    }
    with engine.begin() as connection:
        is_postgres = engine.dialect.name == "postgresql"
        for table, columns in additions.items():
            if is_postgres:
                for name, definition in columns:
                    connection.execute(
                        text(
                            f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS "
                            f"{name} {definition}"
                        )
                    )
                continue
            existing = {
                row[1]
                for row in connection.execute(
                    text(f"PRAGMA table_info({table})")
                ).fetchall()
            }
            for name, definition in columns:
                if name in existing:
                    continue
                sqlite_definition = definition.replace(
                    "DEFAULT false", "DEFAULT 0"
                )
                connection.execute(
                    text(
                        f"ALTER TABLE {table} ADD COLUMN "
                        f"{name} {sqlite_definition}"
                    )
                )

        if is_postgres:
            # A session can exist before its first turn, so it may not have a
            # plan job yet. Older databases declared this NOT NULL and then
            # failed the FK on the empty-string placeholder.
            connection.execute(
                text(
                    "ALTER TABLE director_sessions "
                    "ALTER COLUMN plan_job_id DROP NOT NULL"
                )
            )
            # Legacy columns were too narrow for structured agent errors.
            for statement in (
                "ALTER TABLE director_jobs "
                "ALTER COLUMN error_code TYPE VARCHAR(64)",
                "ALTER TABLE director_jobs "
                "ALTER COLUMN error_message TYPE TEXT",
            ):
                connection.execute(text(statement))
            # The old one-shot director deduplicated completed jobs by
            # ``input_hash``. The new agent creates a job per user turn and
            # leaves input_hash empty, so this partial unique index allows only
            # one completed turn ever. Agent idempotency is handled by
            # client_message_id instead; drop the obsolete index.
            try:
                connection.execute(
                    text("DROP INDEX IF EXISTS uq_director_completed_hash")
                )
            except SQLAlchemyError as error:
                logger.warning(
                    "Could not drop legacy completed-hash index: %s", error
                )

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


def init_db() -> None:
    """Create missing tables, pgvector extension and vector indexes.

    This keeps the first version easy to run. Once schema changes become
    routine, replace this with Alembic migrations.
    """
    if engine.dialect.name == "postgresql":
        _ensure_pgvector()

    # Importing the models package registers every table on Base.metadata.
    import app.models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _ensure_project_columns()
    _ensure_analysis_columns()
    _ensure_director_columns()

    if engine.dialect.name == "postgresql":
        _create_vector_indexes()

    logger.info("Database tables are ready")