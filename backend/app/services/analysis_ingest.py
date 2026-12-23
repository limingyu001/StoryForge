"""Validate analysis JSON, build chunks, embed and persist them atomically."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.json_pointer import JsonPointerError, resolve
from app.models.analysis import AnalysisChunk, AnalysisDocument, AnalysisRun
from app.models.media_file import MediaFile
from app.services.chunk_builder import BuiltChunk, build_chunks, text_sha256
from app.services.embedding_service import EmbeddingService
from app.services.vector_cache import invalidate_project

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[str, int, str], None]


class AnalysisValidationError(RuntimeError):
    """The engine produced JSON that cannot be ingested."""


@dataclass(slots=True)
class IngestResult:
    chunk_count: int = 0
    document_count: int = 0
    warnings: list[dict[str, Any]] = field(default_factory=list)
    embedding_calls: int = 0
    cache_hits: int = 0


def _require_dict(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise AnalysisValidationError(f"{label} 必须是 JSON 对象")
    return value


def _require_list(value: Any, label: str) -> list[Any]:
    if not isinstance(value, list):
        raise AnalysisValidationError(f"{label} 必须是数组")
    return value


def validate_documents(detail: dict[str, Any], index: dict[str, Any]) -> None:
    detail = _require_dict(detail, "analysis_detail.json")
    index = _require_dict(index, "search_index.json")
    for label, document in (("analysis_detail.json", detail), ("search_index.json", index)):
        if not isinstance(document.get("schema_version"), str) or not document["schema_version"]:
            raise AnalysisValidationError(f"{label} 缺少 schema_version")

    scenes = _require_list(detail.get("scenes"), "detail.scenes")
    scene_ids: set[str] = set()
    for position, scene in enumerate(scenes):
        scene = _require_dict(scene, f"detail.scenes[{position}]")
        scene_id = scene.get("scene_id")
        if not isinstance(scene_id, str) or not scene_id:
            raise AnalysisValidationError(f"detail.scenes[{position}] 缺少 scene_id")
        if scene_id in scene_ids:
            raise AnalysisValidationError(f"scene_id 重复：{scene_id}")
        scene_ids.add(scene_id)

    dimensions = _require_dict(detail.get("dimensions"), "detail.dimensions")
    visual = _require_dict(dimensions.get("visual"), "detail.dimensions.visual")
    audio = _require_dict(dimensions.get("audio"), "detail.dimensions.audio")
    speech = _require_dict(dimensions.get("speech"), "detail.dimensions.speech")
    _require_list(visual.get("segments"), "detail.dimensions.visual.segments")
    _require_list(visual.get("changes"), "detail.dimensions.visual.changes")
    _require_list(audio.get("events"), "detail.dimensions.audio.events")
    _require_list(speech.get("utterances"), "detail.dimensions.speech.utterances")

    seen_ids: set[str] = set()
    for collection, key in (
        (_require_list(visual.get("changes"), "changes"), "change_id"),
        (_require_list(audio.get("events"), "events"), "event_id"),
        (_require_list(speech.get("utterances"), "utterances"), "utterance_id"),
    ):
        for position, item in enumerate(collection):
            item = _require_dict(item, f"{key}[{position}]")
            identifier = item.get(key)
            if not isinstance(identifier, str) or not identifier:
                raise AnalysisValidationError(f"{key} 缺少标识")
            if identifier in seen_ids:
                raise AnalysisValidationError(f"分析 ID 重复：{identifier}")
            seen_ids.add(identifier)

    for position, moment in enumerate(_require_list(detail.get("key_moments"), "detail.key_moments")):
        moment = _require_dict(moment, f"detail.key_moments[{position}]")
        moment_id = moment.get("moment_id")
        if not isinstance(moment_id, str) or not moment_id:
            raise AnalysisValidationError(f"key_moments[{position}] 缺少 moment_id")
        if moment_id in seen_ids:
            raise AnalysisValidationError(f"分析 ID 重复：{moment_id}")
        seen_ids.add(moment_id)
        reference = moment.get("detail_ref")
        if reference:
            try:
                resolve(detail, reference)
            except JsonPointerError as error:
                raise AnalysisValidationError(
                    f"key_moments[{position}].detail_ref 无法解析：{reference}"
                ) from error

    for position, scene in enumerate(_require_list(index.get("scenes"), "index.scenes")):
        scene = _require_dict(scene, f"index.scenes[{position}]")
        reference = scene.get("detail_ref")
        if reference:
            try:
                resolve(detail, reference)
            except JsonPointerError as error:
                raise AnalysisValidationError(
                    f"index.scenes[{position}].detail_ref 无法解析：{reference}"
                ) from error


class AnalysisIngestService:
    def __init__(
        self,
        *,
        embedding_service: EmbeddingService,
        max_frame_chunks: int = 2000,
    ) -> None:
        self.embedding_service = embedding_service
        self.max_frame_chunks = max_frame_chunks

    def ingest_run(
        self,
        db: Session,
        *,
        run: AnalysisRun,
        media: MediaFile,
        detail: dict[str, Any],
        index: dict[str, Any],
        detail_path: str | None,
        index_path: str | None,
        detail_sha256: str | None,
        index_sha256: str | None,
        progress: ProgressCallback | None = None,
    ) -> IngestResult:
        if progress:
            progress("ingest", 92, "校验分析结果")
        validate_documents(detail, index)
        built = build_chunks(detail, index, max_frame_chunks=self.max_frame_chunks)
        if not built.chunks:
            raise AnalysisValidationError("分析结果没有可入库的语义块")
        for chunk in built.chunks:
            try:
                resolve(detail, chunk.ref)
            except JsonPointerError as error:
                raise AnalysisValidationError(
                    f"chunk {chunk.chunk_key} 的 ref 无法解析：{chunk.ref}"
                ) from error

        if progress:
            progress("ingest", 95, f"生成 {len(built.chunks)} 个语义块")
        embedding = self.embedding_service.embed_texts(
            [chunk.text for chunk in built.chunks], text_type="document"
        )
        if progress:
            progress("embedding", 98, f"向量化完成（{len(built.chunks)} 块）")

        warnings = list(built.warnings)
        if embedding.api_calls:
            warnings.append(
                {
                    "code": "embedding_batches",
                    "dimension": "embedding",
                    "message": f"本次调用 Embedding {embedding.api_calls} 批",
                    "count": embedding.api_calls,
                }
            )

        # Everything below is one transaction: readers never see a run with
        # documents but no chunks, or chunks without an embedding.
        try:
            db.execute(delete(AnalysisDocument).where(AnalysisDocument.run_id == run.id))
            db.execute(delete(AnalysisChunk).where(AnalysisChunk.run_id == run.id))
            db.add(
                AnalysisDocument(
                    run_id=run.id,
                    kind="overall",
                    schema_version=str(index.get("schema_version") or ""),
                    file_path=index_path,
                    sha256=index_sha256,
                    payload=index,
                )
            )
            db.add(
                AnalysisDocument(
                    run_id=run.id,
                    kind="detail",
                    schema_version=str(detail.get("schema_version") or ""),
                    file_path=detail_path,
                    sha256=detail_sha256,
                    payload=detail,
                )
            )
            for chunk, vector in zip(built.chunks, embedding.vectors):
                db.add(self._chunk_row(run, chunk, vector))
            db.commit()
        except Exception:
            db.rollback()
            raise
        invalidate_project(run.project_id)

        if progress:
            progress("ingest", 99, "索引写入完成")
        return IngestResult(
            chunk_count=len(built.chunks),
            document_count=2,
            warnings=warnings,
            embedding_calls=embedding.api_calls,
            cache_hits=embedding.cache_hits,
        )

    def _chunk_row(self, run: AnalysisRun, chunk: BuiltChunk, vector: list[float]) -> AnalysisChunk:
        return AnalysisChunk(
            run_id=run.id,
            project_id=run.project_id,
            media_id=run.media_id,
            chunk_key=chunk.chunk_key,
            kind=chunk.kind,
            ref=chunk.ref,
            entity_id=chunk.entity_id,
            scene_id=chunk.scene_id,
            start_ms=chunk.start_ms,
            end_ms=chunk.end_ms,
            text=chunk.text,
            text_sha256=text_sha256(chunk.text),
            chunk_metadata=chunk.metadata,
            embedding=vector,
            embedding_model=self.embedding_service.model,
            embedding_dim=self.embedding_service.dim,
            # A run only becomes searchable after _activate_run; a failed
            # finalization must not leak half-active chunks into retrieval.
            is_active=False,
        )

    def load_documents_from_db(self, db: Session, run: AnalysisRun) -> tuple[dict, dict]:
        rows = db.scalars(
            select(AnalysisDocument).where(AnalysisDocument.run_id == run.id)
        ).all()
        payloads = {row.kind: row.payload for row in rows}
        detail = payloads.get("detail")
        index = payloads.get("overall")
        if not isinstance(detail, dict) or not isinstance(index, dict):
            raise AnalysisValidationError("数据库中缺少 overall/detail 文档，无法重建索引")
        return detail, index