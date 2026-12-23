from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Callable, Generator
from typing import TypeVar

from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

def build_sqlite_engine(
    database_url: str,
    *,
    timeout: float = 15.0,
    busy_timeout_ms: int = 5000,
):
    """Create an engine with the production SQLite settings.

    WAL + busy_timeout + DBAPI-level ``isolation_level = "IMMEDIATE"``: the
    sqlite3 module emits ``BEGIN IMMEDIATE`` before the first DML statement
    only, so pure SELECT connections stay outside a transaction and are never
    blocked by writers, while writers queue on ``busy_timeout`` instead of
    hitting SQLITE_BUSY on a deferred read-to-write upgrade.
    """
    if not database_url.startswith("sqlite"):
        raise RuntimeError(
            "StoryForge 仅支持 SQLite 数据库（DATABASE_URL 需以 sqlite 开头）；"
            "PostgreSQL/pgvector 支持已在 SQLite 迁移中移除。"
        )
    created = create_engine(
        database_url,
        pool_pre_ping=True,
        connect_args={"check_same_thread": False, "timeout": timeout},
    )

    @event.listens_for(created, "connect")
    def _configure_sqlite_connection(dbapi_connection, connection_record) -> None:
        dbapi_connection.isolation_level = "IMMEDIATE"
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        finally:
            cursor.close()

    return created


engine = build_sqlite_engine(settings.database_url)


SessionLocal = sessionmaker(
    bind=engine,
    class_=Session,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


T = TypeVar("T")


def is_database_locked(error: BaseException) -> bool:
    """True for SQLite "database is locked" family errors."""
    original = getattr(error, "orig", error)
    text = str(original).lower()
    return (
        "database is locked" in text
        or "database table is locked" in text
        or "database schema is locked" in text
    )


def run_write_with_retry(
    session_factory: sessionmaker[Session] | Callable[[], Session],
    operation: Callable[[Session], T],
    *,
    attempts: int = 6,
    base_delay: float = 0.05,
    max_delay: float = 0.8,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Run one write transaction, replaying the whole transaction on lock errors.

    The operation receives a fresh Session and must not call ``commit()`` itself:
    the wrapper commits once at the end. When SQLite reports "database is
    locked" (for example another connection holds the write lock longer than
    ``busy_timeout``), the failed transaction is rolled back first and the
    entire operation is replayed with a new session after exponential backoff.
    It never retries only ``commit()``, because the failed transaction's
    session state cannot be trusted after a rollback.
    """
    total = max(1, attempts)
    for attempt in range(1, total + 1):
        session = session_factory()
        try:
            result = operation(session)
            session.commit()
            return result
        except (OperationalError, sqlite3.OperationalError) as error:
            session.rollback()
            if not is_database_locked(error) or attempt >= total:
                raise
            delay = min(max_delay, base_delay * (2 ** (attempt - 1)))
            logger.warning(
                "SQLite write locked; rolled back and replaying transaction (attempt %s/%s, retry in %.3fs)",
                attempt,
                total,
                delay,
            )
            sleep(delay)
        except BaseException:
            session.rollback()
            raise
        finally:
            session.close()
    raise RuntimeError("unreachable")  # pragma: no cover
