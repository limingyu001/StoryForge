"""Debug/internal vector retrieval over active analysis chunks.

This is deliberately not an Agent tool definition: it is a thin search API
used by acceptance checks and later Agent integration.
"""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.analysis import AnalysisChunk
from app.models.media_file import MediaFile
from app.services.embedding_service import EmbeddingService


class RetrievalService:
    def __init__(self, *, embedding_service: EmbeddingService) -> None:
        self.embedding_service = embedding_service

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

        distance = AnalysisChunk.embedding.cosine_distance(vector).label("distance")
        statement = (
            select(AnalysisChunk, MediaFile.file_name, distance)
            .join(MediaFile, MediaFile.id == AnalysisChunk.media_id)
            .where(
                AnalysisChunk.project_id == project_id,
                AnalysisChunk.is_active.is_(True),
                AnalysisChunk.embedding.is_not(None),
            )
        )
        if media_id:
            statement = statement.where(AnalysisChunk.media_id == media_id)
        cleaned_kinds = [kind for kind in (kinds or []) if isinstance(kind, str)]
        if cleaned_kinds:
            statement = statement.where(AnalysisChunk.kind.in_(cleaned_kinds))
        if start_ms is not None:
            statement = statement.where(
                AnalysisChunk.end_ms.is_not(None), AnalysisChunk.end_ms > start_ms
            )
        if end_ms is not None:
            statement = statement.where(
                AnalysisChunk.start_ms.is_not(None), AnalysisChunk.start_ms < end_ms
            )
        statement = statement.order_by(distance).limit(max(top_k * 5, top_k))

        rows = db.execute(statement).all()
        candidates: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for chunk, file_name, distance_value in rows:
            key = (chunk.run_id, chunk.chunk_key)
            if key in seen:
                continue
            seen.add(key)
            score = 1.0 - float(distance_value) if distance_value is not None else 0.0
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
                    "score": round(max(-1.0, min(1.0, score)), 4),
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