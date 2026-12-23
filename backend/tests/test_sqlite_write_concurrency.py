"""SQLite concurrency: multi-thread mixed writes + real lock conflict replay."""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.agent.models import DirectorEvent, DirectorMessage
from app.db.init_db import init_db
from app.db.session import build_sqlite_engine, run_write_with_retry
from app.models.analysis import (
    AnalysisChunk,
    AnalysisRun,
    EmbeddingCache,
    EngineStatus,
    IndexStatus,
)
from app.models.media_file import MediaFile
from app.models.project import Project, ProjectStatus


def _engine(tmp_path: Path, *, timeout: float = 15.0, busy_timeout_ms: int = 5000):
    url = f"sqlite+pysqlite:///{(tmp_path / 'stress.db').as_posix()}"
    engine = build_sqlite_engine(url, timeout=timeout, busy_timeout_ms=busy_timeout_ms)
    init_db(engine)
    return engine


def test_multithread_mixed_writes_no_database_locked(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    suffix = uuid.uuid4().hex[:10]
    project_id = f"project_{suffix}"
    vector_blob = np.ones(1024, dtype="<f4").tobytes()

    with factory() as db:
        db.add(Project(id=project_id, name="stress", status=ProjectStatus.ANALYZING.value))
        db.commit()

    errors: list[tuple[str, str]] = []
    errors_lock = threading.Lock()
    stop_readers = threading.Event()

    analysis_threads = 4
    ingest_iterations = 15
    chunks_per_batch = 10
    agent_threads = 2
    agent_iterations = 40
    status_threads = 2
    status_iterations = 40
    reader_threads = 2
    barrier = threading.Barrier(
        analysis_threads + agent_threads + status_threads + reader_threads
    )

    def record_error(name: str, error: BaseException) -> None:
        with errors_lock:
            errors.append((name, str(error)))

    def ingest_worker(index: int) -> None:
        tag = f"ingest{index}"
        media_id = f"media_{tag}_{suffix}"
        run_id = f"run_{tag}_{suffix}"
        try:
            with factory() as db:
                db.add(
                    MediaFile(
                        id=media_id,
                        project_id=project_id,
                        file_name=f"{tag}.mp4",
                        file_path=f"source/{tag}.mp4",
                        file_type="video",
                        file_size=1,
                    )
                )
                db.commit()
                db.add(
                    AnalysisRun(
                        id=run_id,
                        project_id=project_id,
                        media_id=media_id,
                        engine_status=EngineStatus.RUNNING.value,
                        index_status=IndexStatus.INDEXING.value,
                        progress=0,
                        is_active=True,
                        warnings=[],
                    )
                )
                db.commit()
            barrier.wait(timeout=30)
            for iteration in range(ingest_iterations):
                with factory() as db:
                    db.add_all(
                        [
                            AnalysisChunk(
                                run_id=run_id,
                                project_id=project_id,
                                media_id=media_id,
                                chunk_key=f"{tag}-{iteration:03d}-{item:02d}",
                                kind="scene" if item % 2 else "frame",
                                ref=f"/{iteration}/{item}",
                                text=f"文本 {iteration}-{item}",
                                text_sha256=uuid.uuid4().hex + uuid.uuid4().hex,
                                chunk_metadata={"iteration": iteration},
                                embedding=vector_blob,
                                embedding_model="stress",
                                embedding_dim=1024,
                                is_active=True,
                                start_ms=iteration * 1000,
                                end_ms=iteration * 1000 + 1000,
                            )
                            for item in range(chunks_per_batch)
                        ]
                    )
                    run = db.get(AnalysisRun, run_id)
                    run.progress = min(100, iteration + 1)
                    db.commit()
        except BaseException as error:  # noqa: BLE001
            record_error(tag, error)

    def agent_worker(index: int) -> None:
        tag = f"agent{index}"
        session_id = f"sess_{tag}_{suffix}"
        job_id = f"job_{tag}_{suffix}"
        try:
            barrier.wait(timeout=30)
            for iteration in range(agent_iterations):
                with factory() as db:
                    db.add(
                        DirectorMessage(
                            id=f"msg_{tag}_{iteration}_{suffix}",
                            session_id=session_id,
                            role="user",
                            text=f"消息 {iteration}",
                            client_message_id=f"client-{tag}-{iteration}",
                        )
                    )
                    db.add(
                        DirectorEvent(
                            job_id=job_id,
                            seq=iteration,
                            from_state="queued",
                            to_state="running",
                            event="turn.step",
                        )
                    )
                    db.commit()
        except BaseException as error:  # noqa: BLE001
            record_error(tag, error)

    def status_worker(index: int) -> None:
        tag = f"status{index}"
        try:
            barrier.wait(timeout=30)
            for iteration in range(status_iterations):
                digest = uuid.uuid4().hex + uuid.uuid4().hex
                with factory() as db:
                    db.add(
                        EmbeddingCache(
                            text_sha256=digest,
                            model="stress",
                            dim=1024,
                            embedding=vector_blob,
                        )
                    )
                    project = db.get(Project, project_id)
                    project.status = (
                        ProjectStatus.ANALYZING.value
                        if iteration % 2
                        else ProjectStatus.ANALYZED.value
                    )
                    db.commit()
        except BaseException as error:  # noqa: BLE001
            record_error(tag, error)

    def reader_worker(index: int) -> None:
        tag = f"reader{index}"
        try:
            barrier.wait(timeout=30)
            while not stop_readers.is_set():
                with factory() as db:
                    db.execute(
                        select(func.count(AnalysisChunk.id)).where(
                            AnalysisChunk.project_id == project_id
                        )
                    ).scalar()
                    db.execute(
                        select(func.count(DirectorEvent.id))
                    ).scalar()
                time.sleep(0.002)
        except BaseException as error:  # noqa: BLE001
            record_error(tag, error)

    threads = [
        *[
            threading.Thread(target=ingest_worker, args=(i,), name=f"ingest{i}")
            for i in range(analysis_threads)
        ],
        *[
            threading.Thread(target=agent_worker, args=(i,), name=f"agent{i}")
            for i in range(agent_threads)
        ],
        *[
            threading.Thread(target=status_worker, args=(i,), name=f"status{i}")
            for i in range(status_threads)
        ],
        *[
            threading.Thread(target=reader_worker, args=(i,), name=f"reader{i}")
            for i in range(reader_threads)
        ],
    ]
    for thread in threads:
        thread.start()
    writers = [t for t in threads if not t.name.startswith("reader")]
    for thread in writers:
        thread.join(timeout=120)
    stop_readers.set()
    for thread in threads:
        thread.join(timeout=30)

    assert not errors, errors
    assert not any("locked" in message.lower() for _name, message in errors)
    assert all(not thread.is_alive() for thread in threads)

    with factory() as db:
        assert db.scalar(select(func.count(AnalysisChunk.id))) == (
            analysis_threads * ingest_iterations * chunks_per_batch
        )
        assert db.scalar(select(func.count(DirectorMessage.id))) == (
            agent_threads * agent_iterations
        )
        assert db.scalar(select(func.count(DirectorEvent.id))) == (
            agent_threads * agent_iterations
        )
        assert db.scalar(select(func.count(EmbeddingCache.text_sha256))) == (
            status_threads * status_iterations
        )
        assert db.scalar(select(func.count(Project.id))) == 1
        assert db.execute(select(func.count(func.distinct(AnalysisChunk.run_id)))).scalar() == analysis_threads

    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA integrity_check").scalar() == "ok"
        assert str(connection.exec_driver_sql("PRAGMA journal_mode").scalar()).lower() == "wal"
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []
        assert connection.exec_driver_sql("PRAGMA busy_timeout").scalar() == 5000
    engine.dispose()


def test_real_lock_conflict_rolls_back_and_replays_whole_transaction(tmp_path: Path) -> None:
    # Short timeout/busy_timeout so the first attempt genuinely fails with
    # "database is locked" while another connection holds the write lock.
    engine = _engine(tmp_path, timeout=0.05, busy_timeout_ms=50)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    lock_holder = sqlite3.connect(
        str(tmp_path / "stress.db"),
        timeout=15,
        isolation_level="IMMEDIATE",
        check_same_thread=False,
    )
    lock_holder.execute("BEGIN IMMEDIATE")
    attempts: list[int] = []
    project_id = "project_lock_conflict"

    def release_later() -> None:
        time.sleep(0.25)
        lock_holder.rollback()

    releaser = threading.Thread(target=release_later)
    releaser.start()

    def operation(db):
        attempts.append(len(attempts) + 1)
        project = Project(
            id=project_id,
            name="lock-conflict",
            status=ProjectStatus.CREATED.value,
        )
        db.add(project)
        db.flush()  # first attempt hits "database is locked" here
        return project.id

    try:
        result = run_write_with_retry(
            factory,
            operation,
            attempts=10,
            base_delay=0.04,
            max_delay=0.08,
        )
        assert result == project_id
        assert len(attempts) >= 2, "expected a real lock failure before replay"
        with factory() as db:
            rows = db.scalars(select(Project).where(Project.id == project_id)).all()
            assert len(rows) == 1
            assert rows[0].name == "lock-conflict"
    finally:
        releaser.join(timeout=5)
        lock_holder.close()
        engine.dispose()


def test_lock_retry_exhaustion_rolls_back_without_partial_rows(tmp_path: Path) -> None:
    engine = _engine(tmp_path, timeout=0.05, busy_timeout_ms=50)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    lock_holder = sqlite3.connect(str(tmp_path / "stress.db"), timeout=15, isolation_level="IMMEDIATE")
    lock_holder.execute("BEGIN IMMEDIATE")
    calls: list[int] = []

    def operation(db):
        calls.append(1)
        db.add(Project(id="project_never", name="never", status=ProjectStatus.CREATED.value))

    try:
        with pytest.raises(OperationalError) as caught:
            run_write_with_retry(factory, operation, attempts=2, base_delay=0.01, max_delay=0.01)
        assert "locked" in str(caught.value).lower()
        assert len(calls) == 2
        lock_holder.rollback()
        with factory() as db:
            assert db.get(Project, "project_never") is None
    finally:
        lock_holder.close()
        engine.dispose()
