from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum

import numpy as np
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CHAR,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text as sa_text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from app.db.session import Base

JSONValue = JSON()
BigIntPK = BigInteger().with_variant(Integer, "sqlite")

#: Locked embedding dimension: every chunk/cache vector is 1024 x float32.
EMBEDDING_DIM = 1024
#: 1024 float32 values stored little-endian as raw bytes (4096 bytes).
EMBEDDING_BYTES = EMBEDDING_DIM * np.dtype("<f4").itemsize


def embedding_to_bytes(value) -> bytes:
    """Validate and pack one embedding as little-endian float32 raw bytes."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        if len(raw) != EMBEDDING_BYTES:
            raise ValueError(
                f"Embedding 字节长度不符：期望 {EMBEDDING_BYTES}，实际 {len(raw)}"
            )
        array = np.frombuffer(raw, dtype="<f4")
        if not np.all(np.isfinite(array)):
            raise ValueError("Embedding 含非有限数值")
        return raw
    array = np.asarray(value, dtype=np.float32)
    if array.ndim != 1 or array.size != EMBEDDING_DIM:
        raise ValueError(
            f"Embedding 维度不符：期望 {EMBEDDING_DIM}，实际 shape={array.shape}"
        )
    if not np.all(np.isfinite(array)):
        raise ValueError("Embedding 含非有限数值")
    return np.ascontiguousarray(array, dtype="<f4").tobytes()


def embedding_from_bytes(blob: bytes | bytearray | memoryview | None) -> list[float] | None:
    """Unpack stored bytes into the historical list[float] ORM value."""
    if blob is None:
        return None
    raw = bytes(blob)
    if len(raw) != EMBEDDING_BYTES:
        raise ValueError(
            f"Embedding 字节长度不符：期望 {EMBEDDING_BYTES}，实际 {len(raw)}"
        )
    return np.frombuffer(raw, dtype="<f4").astype(np.float32, copy=False).tolist()


class EmbeddingBlob(TypeDecorator):
    """Portable vector column: float32 little-endian bytes in a BLOB.

    ORM reads return ``list[float]`` (the shape existing call sites and JSON
    serialization expect); the retrieval cache reads raw bytes via SQL and
    builds its NumPy matrix directly.
    """

    impl = LargeBinary
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return embedding_to_bytes(value)

    def process_result_value(self, value, dialect):
        return embedding_from_bytes(value)


class EngineStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELED = "canceled"


class IndexStatus(str, Enum):
    PENDING = "pending"
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"


def generate_run_id() -> str:
    return f"run_{uuid.uuid4().hex[:12]}"


class AnalysisRun(Base):
    __tablename__ = "analysis_runs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=generate_run_id)
    project_id: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    media_id: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("media_files.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    engine_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=EngineStatus.QUEUED.value, index=True
    )
    index_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=IndexStatus.PENDING.value
    )
    stage: Mapped[str | None] = mapped_column(String(40))
    progress: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    message: Mapped[str | None] = mapped_column(Text)
    # Paths are relative to storage/projects/{project_id}/ and never leave the API.
    work_dir: Mapped[str | None] = mapped_column(String(500))
    detail_path: Mapped[str | None] = mapped_column(String(500))
    index_path: Mapped[str | None] = mapped_column(String(500))
    detail_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    index_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    has_audio: Mapped[bool | None] = mapped_column(Boolean)
    warnings: Mapped[list] = mapped_column(
        JSONValue, nullable=False, default=list, server_default=sa_text("'[]'")
    )
    error: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    # Fingerprint of the analysis pipeline (engine config + pipeline version).
    # Results are only reused across projects when the fingerprint matches.
    pipeline_signature: Mapped[str | None] = mapped_column(String(64), index=True)
    # Set when this run was filled by copying another run's documents instead
    # of invoking the analysis engine.
    reused_from_run_id: Mapped[str | None] = mapped_column(String(40))
    # False when the caller explicitly asked for a fresh analysis ("重新分析").
    reuse_allowed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_text("true")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    documents: Mapped[list[AnalysisDocument]] = relationship(
        back_populates="run", cascade="all, delete-orphan", lazy="selectin"
    )
    chunks: Mapped[list[AnalysisChunk]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )


class AnalysisDocument(Base):
    __tablename__ = "analysis_documents"
    __table_args__ = (UniqueConstraint("run_id", "kind", name="uq_document_run_kind"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("analysis_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    schema_version: Mapped[str | None] = mapped_column(String(16))
    file_path: Mapped[str | None] = mapped_column(String(500))
    sha256: Mapped[str | None] = mapped_column(CHAR(64))
    payload: Mapped[dict] = mapped_column(JSONValue, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    run: Mapped[AnalysisRun] = relationship(back_populates="documents")


class AnalysisChunk(Base):
    __tablename__ = "analysis_chunks"
    __table_args__ = (UniqueConstraint("run_id", "chunk_key", name="uq_chunk_run_key"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("analysis_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    media_id: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    chunk_key: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    ref: Mapped[str] = mapped_column(String(200), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String(40))
    scene_id: Mapped[str | None] = mapped_column(String(40))
    start_ms: Mapped[int | None] = mapped_column(Integer)
    end_ms: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    text_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    # ``metadata`` is reserved on Declarative Base, so the attribute is named
    # chunk_metadata while the database column keeps the documented name.
    chunk_metadata: Mapped[dict] = mapped_column(
        "metadata", JSONValue, nullable=False, default=dict, server_default=sa_text("'{}'")
    )
    embedding: Mapped[list[float] | None] = mapped_column(EmbeddingBlob)
    embedding_model: Mapped[str | None] = mapped_column(String(80))
    embedding_dim: Mapped[int | None] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    run: Mapped[AnalysisRun] = relationship(back_populates="chunks")


class EmbeddingCache(Base):
    __tablename__ = "embedding_cache"

    text_sha256: Mapped[str] = mapped_column(CHAR(64), primary_key=True)
    model: Mapped[str] = mapped_column(String(80), primary_key=True)
    dim: Mapped[int] = mapped_column(Integer, primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(EmbeddingBlob, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )