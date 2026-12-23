"""Per-project normalized float32 matrix cache for NumPy cosine retrieval.

Rows come from active analysis_chunks that carry an embedding. The matrix is
built in chunk-id order so ties resolve deterministically (score desc, id asc).
Invalidation is explicit and generation-guarded: invalidating while another
thread is building prevents that stale build from being stored.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass

import numpy as np
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.analysis import EMBEDDING_DIM


@dataclass(slots=True)
class ProjectMatrix:
    project_id: str
    matrix: np.ndarray  # (N, EMBEDDING_DIM) float32, normalized rows
    ids: np.ndarray
    media_ids: np.ndarray
    kinds: np.ndarray
    starts: np.ndarray  # float64, NaN for SQL NULL
    ends: np.ndarray
    run_ids: np.ndarray
    chunk_keys: np.ndarray

    @property
    def row_count(self) -> int:
        return int(self.ids.shape[0])


def _empty_matrix(project_id: str) -> ProjectMatrix:
    return ProjectMatrix(
        project_id=project_id,
        matrix=np.zeros((0, EMBEDDING_DIM), dtype=np.float32),
        ids=np.zeros((0,), dtype=np.int64),
        media_ids=np.asarray([], dtype=str),
        kinds=np.asarray([], dtype=str),
        starts=np.zeros((0,), dtype=np.float64),
        ends=np.zeros((0,), dtype=np.float64),
        run_ids=np.asarray([], dtype=str),
        chunk_keys=np.asarray([], dtype=str),
    )


def build_project_matrix(db: Session, project_id: str) -> ProjectMatrix:
    """Load one project's active embedded chunks and stack their raw BLOB bytes."""
    rows = db.execute(
        text(
            "SELECT id, media_id, kind, start_ms, end_ms, run_id, chunk_key, embedding "
            "FROM analysis_chunks "
            "WHERE project_id = :project_id AND is_active = 1 AND embedding IS NOT NULL "
            "ORDER BY id ASC"
        ),
        {"project_id": project_id},
    ).all()
    if not rows:
        return _empty_matrix(project_id)
    matrix = np.empty((len(rows), EMBEDDING_DIM), dtype=np.float32)
    for index, row in enumerate(rows):
        blob = row[7]
        vector = np.frombuffer(blob, dtype="<f4")
        if vector.size != EMBEDDING_DIM:
            raise ValueError(
                f"analysis_chunks.id={row[0]} 向量维度不符：期望 {EMBEDDING_DIM}，实际 {vector.size}"
            )
        matrix[index] = vector
    return ProjectMatrix(
        project_id=project_id,
        matrix=matrix,
        ids=np.asarray([row[0] for row in rows], dtype=np.int64),
        media_ids=np.asarray([row[1] for row in rows], dtype=str),
        kinds=np.asarray([row[2] for row in rows], dtype=str),
        starts=np.asarray(
            [np.nan if row[3] is None else float(row[3]) for row in rows], dtype=np.float64
        ),
        ends=np.asarray(
            [np.nan if row[4] is None else float(row[4]) for row in rows], dtype=np.float64
        ),
        run_ids=np.asarray([row[5] for row in rows], dtype=str),
        chunk_keys=np.asarray([row[6] for row in rows], dtype=str),
    )


class VectorMatrixCache:
    """Thread-safe LRU cache keyed by project_id (default keeps one project)."""

    def __init__(self, max_projects: int = 1) -> None:
        self._max_projects = max(1, int(max_projects))
        self._lock = threading.RLock()
        self._entries: OrderedDict[str, ProjectMatrix] = OrderedDict()
        self._generations: dict[str, int] = {}
        self._epoch = 0
        self.hits = 0
        self.misses = 0
        self.invalidations = 0

    def _token(self, project_id: str) -> tuple[int, int]:
        return (self._epoch, self._generations.get(project_id, 0))

    def token(self, project_id: str) -> tuple[int, int]:
        with self._lock:
            return self._token(project_id)

    def peek(self, project_id: str) -> ProjectMatrix | None:
        with self._lock:
            return self._entries.get(project_id)

    def cached_projects(self) -> list[str]:
        with self._lock:
            return list(self._entries.keys())

    def get_or_build(
        self, project_id: str, db: Session, builder=build_project_matrix
    ) -> tuple[ProjectMatrix, bool]:
        """Return (matrix, hit). Builds outside the lock and replays if invalidated."""
        for _ in range(3):
            with self._lock:
                entry = self._entries.get(project_id)
                if entry is not None:
                    self._entries.move_to_end(project_id)
                    self.hits += 1
                    return entry, True
                token = self._token(project_id)
            with self._lock:
                self.misses += 1
            built = builder(db, project_id)
            with self._lock:
                if self._token(project_id) != token:
                    # Invalidated while building: discard and rebuild fresh.
                    continue
                self._store_locked(project_id, built)
                return built, False
        # Repeated invalidation during build: return a fresh uncached snapshot.
        return builder(db, project_id), False

    def put(self, project_id: str, entry: ProjectMatrix) -> None:
        with self._lock:
            self._store_locked(project_id, entry)

    def _store_locked(self, project_id: str, entry: ProjectMatrix) -> None:
        self._entries[project_id] = entry
        self._entries.move_to_end(project_id)
        while len(self._entries) > self._max_projects:
            evicted, _ = self._entries.popitem(last=False)
            self._generations[evicted] = self._generations.get(evicted, 0) + 1

    def invalidate(self, project_id: str) -> None:
        with self._lock:
            self._generations[project_id] = self._generations.get(project_id, 0) + 1
            self._entries.pop(project_id, None)
            self.invalidations += 1

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._epoch += 1
            self._generations.clear()


_default_lock = threading.Lock()
_default_cache: VectorMatrixCache | None = None


def get_vector_cache() -> VectorMatrixCache:
    global _default_cache
    if _default_cache is None:
        with _default_lock:
            if _default_cache is None:
                from app.core.config import get_settings

                settings = get_settings()
                _default_cache = VectorMatrixCache(
                    max_projects=settings.vector_cache_max_projects
                )
    return _default_cache


def invalidate_project(project_id: str) -> None:
    """Drop the cached matrix for a project after a committed mutation."""
    cache = _default_cache
    if cache is not None and project_id:
        cache.invalidate(project_id)


def reset_default_vector_cache() -> None:
    """Test helper: drop the singleton so the next call rebuilds from settings."""
    global _default_cache
    with _default_lock:
        _default_cache = None
