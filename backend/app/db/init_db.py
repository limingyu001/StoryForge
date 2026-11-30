import logging

from app.db.session import Base, engine

logger = logging.getLogger(__name__)


def init_db() -> None:
    """Create missing tables.

    This keeps the first version easy to run. Once schema changes become
    routine, replace this with Alembic migrations.
    """
    # Importing the models package registers every table on Base.metadata.
    import app.models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    logger.info("Database tables are ready")