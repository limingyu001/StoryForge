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

    if engine.dialect.name == "postgresql":
        _create_vector_indexes()

    logger.info("Database tables are ready")