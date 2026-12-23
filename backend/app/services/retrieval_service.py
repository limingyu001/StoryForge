"""Vector retrieval over active analysis chunks (SQLite BLOB + NumPy cosine).

The returned records, score rounding, (run_id, chunk_key) dedupe, modality
quotas and final ordering match the previous pgvector implementation. Small
projects use a per-project normalized float32 matrix cache; projects above the
configured chunk threshold are scored in id-ordered batches without building a
full resident matrix.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.analysis import EMBEDDING_DIM, AnalysisChunk
from app.models.media_file import MediaFile
from app.services.embedding_service import EmbeddingService
from app.services.vector_cache import (
    ProjectMatrix,
    VectorMatrixCache,
    get_vector_cache,
)

def _dot_scores(matrix: np.ndarray, query_vector: np.ndarray) -> np.ndarray:
    """Deterministic float32 cosine scores per row (independent of batch size).

    A 1-D float32 dot per row matches pgvector's float4 inner product (and its
    4-decimal rounding) while giving identical results for cached matrices and
    streamed batches regardless of how many rows each call processes.
    """
    count = int(matrix.shape[0])
    if count == 0:
        return np.zeros((0,), dtype=np.float32)
    return np.fromiter(
        (np.dot(row, query_vector) for row in matrix),
        dtype=np.float32,
        count=count,
    )


_ACTIVE_COUNT_SQL = text(
    "SELECT COUNT(*) FROM analysis_chunks "
    "WHERE project_id = :project_id AND is_active = 1 AND embedding IS NOT NULL"
)


class RetrievalService:
    def __init__(
        self,
        *,
        embedding_service: EmbeddingService,
        cache: VectorMatrixCache | None = None,
        chunk_threshold: int | None = None,
        batch_size: int | None = None,
    ) -> None:
        self.embedding_service = embedding_service
        settings = get_settings()
        self.cache = cache if cache is not None else get_vector_cache()
        self.chunk_threshold = max(
            1,
            int(
                settings.vector_cache_chunk_threshold
                if chunk_threshold is None
                else chunk_threshold
            ),
        )
        self.batch_size = max(
            1,
            int(
                settings.vector_cache_batch_size
                if batch_size is None
                else batch_size
            ),
        )

    def search(
        self,
        db: Session,
        *,
        project_id: str,
        query: str,
        media_id: str | None = None,
        kinds: list[str] | None = None,
        start_ms: int | None = None,
        end_ms: int | None = None,
        top_k: int = 8,
    ) -> list[dict[str, Any]]:
        query = (query or "").strip()
        if not query:
            return []
        top_k = max(1, min(int(top_k or 8), 50))
        vector = self.embedding_service.embed_texts([query], text_type="query").vectors[0]
        query_vector = np.asarray(vector, dtype=np.float32)
        if query_vector.ndim != 1 or query_vector.size != EMBEDDING_DIM:
            raise ValueError(
                f"查询向量的维度不符：期望 {EMBEDDING_DIM}，实际 shape={query_vector.shape}"
            )

        cleaned_kinds = [kind for kind in (kinds or []) if isinstance(kind, str)]
        limit = max(top_k * 5, top_k)
        active_count = int(
            db.execute(_ACTIVE_COUNT_SQL, {"project_id": project_id}).scalar() or 0
        )
        if active_count > self.chunk_threshold:
            ranked = self._stream_rank(
                db,
                project_id=project_id,
                query_vector=query_vector,
                media_id=media_id,
                cleaned_kinds=cleaned_kinds,
                start_ms=start_ms,
                end_ms=end_ms,
                limit=limit,
            )
        else:
            entry, _hit = self.cache.get_or_build(project_id, db)
            ranked = self._rank_matrix(
                entry,
                query_vector=query_vector,
                media_id=media_id,
                cleaned_kinds=cleaned_kinds,
                start_ms=start_ms,
                end_ms=end_ms,
                limit=limit,
            )

        return self._assemble(db, ranked, top_k, cleaned_kinds)

    # --- ranking -----------------------------------------------------------

    @staticmethod
    def _rank_matrix(
        entry: ProjectMatrix,
        *,
        query_vector: np.ndarray,
        media_id: str | None,
        cleaned_kinds: list[str],
        start_ms: int | None,
        end_ms: int | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        if entry.row_count == 0:
            return []
        # Mask semantics mirrored from the previous SQL WHERE clause:
        #   media_id == :media_id
        #   kind IN (:kinds)
        #   end_ms IS NOT NULL AND end_ms > :start_ms
        #   start_ms IS NOT NULL AND start_ms < :end_ms
        mask = np.ones(entry.row_count, dtype=bool)
        if media_id:
            mask &= entry.media_ids == media_id
        if cleaned_kinds:
            mask &= np.isin(entry.kinds, cleaned_kinds)
        if start_ms is not None:
            mask &= ~np.isnan(entry.ends) & (entry.ends > float(start_ms))
        if end_ms is not None:
            mask &= ~np.isnan(entry.starts) & (entry.starts < float(end_ms))
        indices = np.flatnonzero(mask)
        if indices.size == 0:
            return []
        # float32 dot (as stored by pgvector) keeps score rounding comparable to
        # the previous implementation; vectors are already normalized.
        scores = _dot_scores(entry.matrix[indices], query_vector)
        # Chunk ids are ascending in the matrix, so a stable sort keeps id asc
        # for equal scores (deterministic tie-break).
        order = np.argsort(-scores, kind="stable")[:limit]
        ranked: list[dict[str, Any]] = []
        for position in order:
            row = int(indices[int(position)])
            ranked.append(
                {
                    "chunk_id": int(entry.ids[row]),
                    "score": float(scores[int(position)]),
                    "run_id": str(entry.run_ids[row]),
                    "chunk_key": str(entry.chunk_keys[row]),
                    "kind": str(entry.kinds[row]),
                    "media_id": str(entry.media_ids[row]),
                }
            )
        return ranked

    def _stream_rank(
        self,
        db: Session,
        *,
        project_id: str,
        query_vector: np.ndarray,
        media_id: str | None,
        cleaned_kinds: list[str],
        start_ms: int | None,
        end_ms: int | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Score batches by ascending chunk id, merging into a global top-limit."""
        where = [
            "project_id = :project_id",
            "is_active = 1",
            "embedding IS NOT NULL",
        ]
        params: dict[str, Any] = {"project_id": project_id}
        if media_id:
            where.append("media_id = :media_id")
            params["media_id"] = media_id
        if cleaned_kinds:
            placeholders = []
            for index, kind in enumerate(cleaned_kinds):
                name = f"kind_{index}"
                placeholders.append(f":{name}")
                params[name] = kind
            where.append(f"kind IN ({', '.join(placeholders)})")
        if start_ms is not None:
            where.append("end_ms IS NOT NULL AND end_ms > :start_ms")
            params["start_ms"] = int(start_ms)
        if end_ms is not None:
            where.append("start_ms IS NOT NULL AND start_ms < :end_ms")
            params["end_ms"] = int(end_ms)
        base_sql = (
            "SELECT id, media_id, kind, start_ms, end_ms, run_id, chunk_key, embedding "
            "FROM analysis_chunks WHERE " + " AND ".join(where)
        )
        best: list[dict[str, Any]] = []
        last_id: int | None = None
        while True:
            batch_params = dict(params)
            batch_params["batch_limit"] = int(self.batch_size)
            sql = base_sql
            if last_id is not None:
                sql += " AND id > :last_id"
                batch_params["last_id"] = last_id
            sql += " ORDER BY id ASC LIMIT :batch_limit"
            rows = db.execute(text(sql), batch_params).all()
            if not rows:
                break
            last_id = int(rows[-1][0])
            matrix = np.empty((len(rows), EMBEDDING_DIM), dtype=np.float32)
            for index, row in enumerate(rows):
                blob = row[7]
                vector = np.frombuffer(blob, dtype="<f4")
                if vector.size != EMBEDDING_DIM:
                    raise ValueError(
                        f"analysis_chunks.id={row[0]} 向量维度不符：期望 {EMBEDDING_DIM}，实际 {vector.size}"
                    )
                matrix[index] = vector
            scores = _dot_scores(matrix, query_vector)
            local_order = np.argsort(-scores, kind="stable")[:limit]
            for position in local_order:
                row = rows[int(position)]
                best.append(
                    {
                        "chunk_id": int(row[0]),
                        "score": float(scores[int(position)]),
                        "run_id": str(row[5]),
                        "chunk_key": str(row[6]),
                        "kind": str(row[2]),
                        "media_id": str(row[1]),
                    }
                )
            best.sort(key=lambda item: (-item["score"], item["chunk_id"]))
            del best[limit:]
            if len(rows) < self.batch_size:
                break
        return best

    # --- result assembly (unchanged dedupe + quota semantics) --------------

    @staticmethod
    def _assemble(
        db: Session,
        ranked: list[dict[str, Any]],
        top_k: int,
        cleaned_kinds: list[str],
    ) -> list[dict[str, Any]]:
        deduped: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for item in ranked:
            key = (item["run_id"], item["chunk_key"])
            if key in seen:
                continue
            seen.add(key)
            deduped.append(item)
        if not deduped:
            return []

        chunk_ids = [item["chunk_id"] for item in deduped]
        rows = db.execute(
            select(AnalysisChunk, MediaFile.file_name)
            .join(MediaFile, MediaFile.id == AnalysisChunk.media_id)
            .where(AnalysisChunk.id.in_(chunk_ids))
        ).all()
        by_id = {chunk.id: (chunk, file_name) for chunk, file_name in rows}

        candidates: list[dict[str, Any]] = []
        for item in deduped:
            pair = by_id.get(item["chunk_id"])
            if pair is None:
                continue
            chunk, file_name = pair
            candidates.append(
                {
                    "run_id": chunk.run_id,
                    "media_id": chunk.media_id,
                    "media_file_name": file_name,
                    "kind": chunk.kind,
                    "ref": chunk.ref,
                    "chunk_key": chunk.chunk_key,
                    "entity_id": chunk.entity_id,
                    "scene_id": chunk.scene_id,
                    "span": {"start_ms": chunk.start_ms, "end_ms": chunk.end_ms},
                    "score": round(max(-1.0, min(1.0, item["score"])), 4),
                    "text": chunk.text,
                    "metadata": _public_metadata(chunk.chunk_metadata),
                    "_chunk_key": chunk.chunk_key,
                }
            )

        # Quotas keep one modality from swallowing the whole result list.
        effective_kinds = cleaned_kinds or sorted({item["kind"] for item in candidates})
        quota = max(1, math.ceil(top_k / max(1, len(effective_kinds))))
        counts: dict[str, int] = {}
        selected: list[dict[str, Any]] = []
        selected_keys: set[tuple[str, str]] = set()
        for item in candidates:
            if len(selected) >= top_k:
                break
            if counts.get(item["kind"], 0) >= quota:
                continue
            selected.append(item)
            selected_keys.add((item["run_id"], item["_chunk_key"]))
            counts[item["kind"]] = counts.get(item["kind"], 0) + 1
        if len(selected) < top_k:
            for item in candidates:
                key = (item["run_id"], item["_chunk_key"])
                if key in selected_keys:
                    continue
                selected.append(item)
                selected_keys.add(key)
                if len(selected) >= top_k:
                    break
        selected.sort(key=lambda item: item["score"], reverse=True)
        for item in selected:
            item.pop("_chunk_key", None)
        return selected


def _public_metadata(metadata: Any) -> dict[str, Any]:
    """Drop filesystem-ish fields before returning evidence to an API caller."""
    if not isinstance(metadata, dict):
        return {}
    blocked = {"file", "clip_file", "path", "detail_path", "index_path"}
    return {key: value for key, value in metadata.items() if key not in blocked}
