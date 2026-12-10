"""Read-only material retrieval tools for the brief-mode editing agent.

These tools are deliberately *read only*. Importing a library asset is a
separate atomic write (Phase 4) and must never be mixed into a timeline
transaction. Every result is a compact :class:`MaterialSegment` or a summary;
the model decides what else to read by calling these tools in its own loop.

Design reference: ``docs/editing-agent-agentic-redesign.md`` §6.1 / §6.1.1.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, or_, select

from app.agents.editor.brief.contracts import MaterialSegment
from app.agents.editor.tools.common import ToolContext, ToolRegistry, ToolSpec
from app.core.exceptions import EditingValidationError
from app.editing.schema import EditingAsset
from app.models.analysis import AnalysisChunk
from app.models.media_file import MediaFile

_SEGMENT_PREFIX = "seg_"
_SEGMENT_SEPARATOR = ":"
_PREVIEW_CHARS = 220
_SEARCH_DESCRIPTION_CHARS = 240


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


class SearchMaterialInput(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    media_id: str | None = Field(default=None, max_length=64)
    kinds: list[str] = Field(
        default_factory=list,
        description="scene / utterance / moment / frame / audio_event / change",
    )
    time_range_ms: list[int] | None = None
    top_k: int = Field(default=8, ge=1, le=50)

    @model_validator(mode="after")
    def check_range(self) -> "SearchMaterialInput":
        if self.time_range_ms is not None:
            if len(self.time_range_ms) != 2:
                raise ValueError("time_range_ms 必须是 [start_ms, end_ms]")
            start, end = self.time_range_ms
            if start < 0 or end <= start:
                raise ValueError("time_range_ms 必须 start>=0 且 end>start")
        return self


class SearchTranscriptsInput(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    media_id: str | None = Field(default=None, max_length=64)
    top_k: int = Field(default=8, ge=1, le=50)


class ListMediaSegmentsInput(BaseModel):
    media_id: str = Field(min_length=1, max_length=64)
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, ge=0)
    kinds: list[str] = Field(default_factory=list)
    offset: int = Field(default=0, ge=0, le=100_000)
    limit: int = Field(default=20, ge=1, le=100)

    @model_validator(mode="after")
    def check_range(self) -> "ListMediaSegmentsInput":
        if (
            self.start_ms is not None
            and self.end_ms is not None
            and self.end_ms <= self.start_ms
        ):
            raise ValueError("end_ms 必须大于 start_ms")
        return self


class ReadMaterialSegmentInput(BaseModel):
    segment_id: str = Field(min_length=1, max_length=300)


class ListAssetsInput(BaseModel):
    include_library: bool = Field(
        default=False,
        description="是否附带在线素材库的类型摘要（不返回具体素材）",
    )


class SearchLibraryAssetsInput(BaseModel):
    query: str | None = Field(default=None, max_length=200)
    asset_type: str | None = Field(default=None, max_length=40)
    kind: str | None = Field(default=None, max_length=40)
    tag: str | None = Field(default=None, max_length=80)
    format: str | None = Field(default=None, max_length=20)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=10, ge=1, le=50)


# ---------------------------------------------------------------------------
# Segment identity
# ---------------------------------------------------------------------------


def make_segment_id(run_id: str, chunk_key: str) -> str:
    return f"{_SEGMENT_PREFIX}{run_id}{_SEGMENT_SEPARATOR}{chunk_key}"


def parse_segment_id(segment_id: str) -> tuple[str, str] | None:
    if not segment_id.startswith(_SEGMENT_PREFIX):
        return None
    rest = segment_id[len(_SEGMENT_PREFIX) :]
    run_id, separator, chunk_key = rest.partition(_SEGMENT_SEPARATOR)
    if not separator or not run_id or not chunk_key:
        return None
    return run_id, chunk_key


# ---------------------------------------------------------------------------
# Mapping helpers
# ---------------------------------------------------------------------------


def _document(context: ToolContext):
    return context.editing_service.ensure_document(
        context.db, context.project
    ).document


def _asset_index(document) -> dict[str, EditingAsset]:
    index: dict[str, EditingAsset] = {}
    for asset in document.assets.items:
        media_id = asset.source.media_id
        if media_id:
            index[str(media_id)] = asset
    return index


def _asset_duration_ms(asset: EditingAsset | None) -> int | None:
    if asset is None:
        return None
    if asset.analysis.duration_ms is not None:
        return asset.analysis.duration_ms
    if asset.source.probe is not None:
        return asset.source.probe.duration_ms
    return None


def _asset_has_audio(asset: EditingAsset | None) -> bool | None:
    if asset is None or asset.source.probe is None:
        return None
    return asset.source.probe.has_audio


def _media_names(context: ToolContext) -> dict[str, str]:
    rows = context.db.execute(
        select(MediaFile.id, MediaFile.file_name).where(
            MediaFile.project_id == context.project.id
        )
    ).all()
    return {str(media_id): str(name) for media_id, name in rows}


def _public_metadata(metadata: Any) -> dict[str, Any]:
    """Drop filesystem-ish fields before a model can copy them elsewhere."""

    if not isinstance(metadata, dict):
        return {}
    blocked = {
        "file",
        "clip_file",
        "path",
        "detail_path",
        "index_path",
        "source_path",
    }
    return {key: value for key, value in metadata.items() if key not in blocked}


def _key_moments(chunk: AnalysisChunk) -> list[dict[str, Any]]:
    metadata = chunk.chunk_metadata if isinstance(chunk.chunk_metadata, dict) else {}
    moments: list[dict[str, Any]] = []
    moment_ref = metadata.get("moment_ref")
    if isinstance(moment_ref, str) and moment_ref.strip():
        moments.append({"kind": "moment", "ref": moment_ref})
    frame_id = metadata.get("frame_id")
    if isinstance(frame_id, str) and frame_id.strip():
        moments.append(
            {
                "kind": "frame",
                "frame_id": frame_id,
                "timestamp_ms": metadata.get("timestamp_ms"),
            }
        )
    signal_id = metadata.get("change_signal_id")
    if isinstance(signal_id, str) and signal_id.strip():
        moments.append({"kind": "change_signal", "id": signal_id})
    return moments


def _transcript_of(chunk: AnalysisChunk) -> str | None:
    if chunk.kind != "utterance":
        return None
    first_line = chunk.text.split("\n", 1)[0]
    if "] " in first_line:
        return first_line.split("]", 1)[1].strip()
    return first_line.strip()


def _segment_from_chunk(
    chunk: AnalysisChunk,
    *,
    asset_index: dict[str, EditingAsset],
    names: dict[str, str],
    score: float | None = None,
    preview_chars: int | None = None,
) -> MaterialSegment:
    asset = asset_index.get(chunk.media_id)
    metadata = _public_metadata(chunk.chunk_metadata)
    metadata.update(
        {
            "ref": chunk.ref,
            "scene_id": chunk.scene_id,
            "media_file_name": names.get(chunk.media_id),
        }
    )
    raw_tags = metadata.get("tags")
    tags = (
        [str(tag) for tag in raw_tags if isinstance(tag, str)]
        if isinstance(raw_tags, list)
        else []
    )
    entities: list[str] = []
    if chunk.entity_id:
        entities.append(str(chunk.entity_id))
    if chunk.scene_id and str(chunk.scene_id) not in entities:
        entities.append(str(chunk.scene_id))

    description = chunk.text
    if preview_chars is not None and len(description) > preview_chars:
        description = description[:preview_chars] + "…"

    return MaterialSegment(
        segment_id=make_segment_id(chunk.run_id, chunk.chunk_key),
        run_id=chunk.run_id,
        media_id=chunk.media_id,
        asset_id=asset.id if asset is not None else None,
        kind=chunk.kind,
        start_ms=chunk.start_ms,
        end_ms=chunk.end_ms,
        description=description,
        transcript=_transcript_of(chunk),
        tags=tags,
        entities=entities,
        key_moments=_key_moments(chunk),
        score=score,
        has_audio=_asset_has_audio(asset),
        metadata={
            key: value for key, value in metadata.items() if value is not None
        },
    )


def _segment_from_search_item(
    item: dict[str, Any],
    *,
    asset_index: dict[str, EditingAsset],
    names: dict[str, str],
) -> MaterialSegment:
    """Map a ``RetrievalService.search`` row without re-reading the DB."""

    media_id = str(item.get("media_id") or "")
    asset = asset_index.get(media_id)
    span = item.get("span") or {}
    metadata = _public_metadata(item.get("metadata"))
    metadata["ref"] = item.get("ref")
    metadata["scene_id"] = item.get("scene_id")
    metadata["media_file_name"] = names.get(media_id) or item.get(
        "media_file_name"
    )
    raw_tags = metadata.get("tags")
    tags = (
        [str(tag) for tag in raw_tags if isinstance(tag, str)]
        if isinstance(raw_tags, list)
        else []
    )
    entities: list[str] = []
    if item.get("entity_id"):
        entities.append(str(item["entity_id"]))
    if item.get("scene_id") and str(item["scene_id"]) not in entities:
        entities.append(str(item["scene_id"]))

    kind = str(item.get("kind") or "")
    text = str(item.get("text") or "")
    description = (
        text[:_SEARCH_DESCRIPTION_CHARS] + "…"
        if len(text) > _SEARCH_DESCRIPTION_CHARS
        else text
    )
    transcript = None
    if kind == "utterance":
        first_line = text.split("\n", 1)[0]
        transcript = (
            first_line.split("]", 1)[1].strip()
            if "] " in first_line
            else first_line.strip()
        )

    return MaterialSegment(
        segment_id=make_segment_id(
            str(item.get("run_id") or ""), str(item.get("chunk_key") or "")
        ),
        run_id=str(item.get("run_id") or ""),
        media_id=media_id,
        asset_id=asset.id if asset is not None else None,
        kind=kind,
        start_ms=span.get("start_ms"),
        end_ms=span.get("end_ms"),
        description=description,
        transcript=(
            transcript[:_SEARCH_DESCRIPTION_CHARS] + "…"
            if transcript and len(transcript) > _SEARCH_DESCRIPTION_CHARS
            else transcript
        ),
        tags=tags,
        entities=entities,
        key_moments=[
            {"kind": "chunk", "ref": item.get("ref")}
        ]
        if item.get("ref")
        else [],
        score=item.get("score"),
        has_audio=_asset_has_audio(asset),
        metadata={key: value for key, value in metadata.items() if value is not None},
    )


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------


def _search_material(context: ToolContext, payload: SearchMaterialInput) -> Any:
    if context.retrieval_service is None:
        return {
            "configured": False,
            "query": payload.query,
            "segments": [],
            "total": 0,
            "warning": "素材检索服务未配置；可改用 list_media_segments 浏览已分析素材",
        }
    start_ms = end_ms = None
    if payload.time_range_ms is not None:
        start_ms, end_ms = payload.time_range_ms
    try:
        rows = context.retrieval_service.search(
            context.db,
            project_id=context.project.id,
            query=payload.query,
            media_id=payload.media_id,
            kinds=payload.kinds or None,
            start_ms=start_ms,
            end_ms=end_ms,
            top_k=payload.top_k,
        )
    except Exception as exc:  # noqa: BLE001 - provider boundary
        raise RuntimeError(f"素材检索失败：{exc}") from exc

    document = _document(context)
    asset_index = _asset_index(document)
    names = _media_names(context)
    segments = [
        _segment_from_search_item(
            row, asset_index=asset_index, names=names
        )
        for row in rows
    ]
    return {
        "configured": True,
        "query": payload.query,
        "segments": [segment.model_dump(mode="json") for segment in segments],
        "total": len(segments),
    }


def _search_transcripts(
    context: ToolContext, payload: SearchTranscriptsInput
) -> Any:
    if context.retrieval_service is None:
        return {
            "configured": False,
            "query": payload.query,
            "segments": [],
            "total": 0,
            "warning": "转录检索需要向量检索服务；当前未配置",
        }
    try:
        rows = context.retrieval_service.search(
            context.db,
            project_id=context.project.id,
            query=payload.query,
            media_id=payload.media_id,
            kinds=["utterance"],
            top_k=payload.top_k,
        )
    except Exception as exc:  # noqa: BLE001 - provider boundary
        raise RuntimeError(f"转录检索失败：{exc}") from exc

    document = _document(context)
    asset_index = _asset_index(document)
    names = _media_names(context)
    segments = [
        _segment_from_search_item(
            row, asset_index=asset_index, names=names
        )
        for row in rows
        if row.get("kind") == "utterance"
    ]
    return {
        "configured": True,
        "query": payload.query,
        "segments": [segment.model_dump(mode="json") for segment in segments],
        "total": len(segments),
    }


def _media_conditions(payload: ListMediaSegmentsInput, project_id: str):
    conditions = [
        AnalysisChunk.project_id == project_id,
        AnalysisChunk.media_id == payload.media_id,
        AnalysisChunk.is_active.is_(True),
    ]
    if payload.kinds:
        conditions.append(AnalysisChunk.kind.in_(payload.kinds))
    if payload.start_ms is not None:
        conditions.append(
            or_(
                AnalysisChunk.end_ms.is_(None),
                AnalysisChunk.end_ms > payload.start_ms,
            )
        )
    if payload.end_ms is not None:
        conditions.append(
            or_(
                AnalysisChunk.start_ms.is_(None),
                AnalysisChunk.start_ms < payload.end_ms,
            )
        )
    return conditions


def _list_media_segments(
    context: ToolContext, payload: ListMediaSegmentsInput
) -> Any:
    conditions = _media_conditions(payload, context.project.id)
    total = context.db.execute(
        select(func.count()).select_from(AnalysisChunk).where(*conditions)
    ).scalar_one()
    rows = context.db.execute(
        select(AnalysisChunk)
        .where(*conditions)
        .order_by(
            AnalysisChunk.start_ms.is_(None),
            AnalysisChunk.start_ms,
            AnalysisChunk.chunk_key,
        )
        .offset(payload.offset)
        .limit(payload.limit)
    ).scalars().all()

    document = _document(context)
    asset_index = _asset_index(document)
    names = _media_names(context)
    segments = [
        _segment_from_chunk(
            chunk,
            asset_index=asset_index,
            names=names,
            preview_chars=_PREVIEW_CHARS,
        )
        for chunk in rows
    ]
    return {
        "media_id": payload.media_id,
        "total": int(total),
        "offset": payload.offset,
        "limit": payload.limit,
        "segments": [segment.model_dump(mode="json") for segment in segments],
    }


def _read_material_segment(
    context: ToolContext, payload: ReadMaterialSegmentInput
) -> Any:
    parsed = parse_segment_id(payload.segment_id)
    if parsed is None:
        raise EditingValidationError(
            ["segment_id 格式不正确；请使用 search_material 返回的 segment_id"]
        )
    run_id, chunk_key = parsed
    chunk = context.db.execute(
        select(AnalysisChunk).where(
            AnalysisChunk.project_id == context.project.id,
            AnalysisChunk.run_id == run_id,
            AnalysisChunk.chunk_key == chunk_key,
        )
    ).scalar_one_or_none()
    if chunk is None:
        raise EditingValidationError([f"素材片段不存在：{payload.segment_id}"])

    document = _document(context)
    asset_index = _asset_index(document)
    names = _media_names(context)
    segment = _segment_from_chunk(
        chunk, asset_index=asset_index, names=names
    )
    return segment.model_dump(mode="json")


def _list_assets(context: ToolContext, payload: ListAssetsInput) -> Any:
    document = _document(context)
    names = _media_names(context)
    assets: list[dict[str, Any]] = []
    for asset in document.assets.items:
        media_id = asset.source.media_id
        assets.append(
            {
                "asset_id": asset.id,
                "type": asset.type,
                "name": asset.name,
                "media_id": media_id,
                "media_file_name": names.get(str(media_id))
                if media_id
                else None,
                "duration_ms": _asset_duration_ms(asset),
                "has_audio": _asset_has_audio(asset),
                "analysis_status": asset.analysis.status,
                "tags": list(asset.tags),
                "library": (
                    asset.source.library.model_dump(mode="json")
                    if asset.source.library is not None
                    else None
                ),
            }
        )

    library: dict[str, Any] = {"configured": False, "types": []}
    warnings: list[str] = []
    if payload.include_library:
        if context.asset_catalog is None:
            warnings.append("在线素材库未配置")
        else:
            try:
                types = context.asset_catalog.get_types()
                library = {
                    "configured": True,
                    "stale": types.stale,
                    "types": [
                        {
                            "type": item.type,
                            "display_name": item.display_name,
                            "supported_kinds": list(item.supported_kinds),
                            "asset_count": item.asset_count,
                        }
                        for item in types.items
                    ],
                }
            except Exception as exc:  # noqa: BLE001 - upstream boundary
                warnings.append(f"在线素材库不可用：{exc}")
                library = {"configured": True, "types": []}

    return {
        "assets": assets,
        "total": len(assets),
        "library": library,
        "warnings": warnings,
    }


def _search_library_assets(
    context: ToolContext, payload: SearchLibraryAssetsInput
) -> Any:
    if context.asset_catalog is None:
        return {
            "configured": False,
            "items": [],
            "total": 0,
            "warning": "在线素材库未配置",
        }
    try:
        result = context.asset_catalog.search(
            asset_type=payload.asset_type,
            kind=payload.kind,
            q=payload.query,
            tag=payload.tag,
            format=payload.format,
            page=payload.page,
            page_size=payload.page_size,
        )
    except Exception as exc:  # noqa: BLE001 - upstream boundary
        raise RuntimeError(f"在线素材库检索失败：{exc}") from exc
    return {
        "configured": True,
        "items": [card.model_dump(mode="json") for card in result.items],
        "total": result.total,
        "page": result.page,
        "page_size": result.page_size,
        "cached_at": result.cached_at,
        "stale": result.stale,
    }


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def register(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            name="search_material",
            description=(
                "按语义检索已分析素材，返回 MaterialSegment（片段 id、素材、"
                "时间范围、描述、转录、标签、关键时间点、质量分数）。"
                "只读；后续用 read_material_segment 看某个片段的完整细节。"
            ),
            input_model=SearchMaterialInput,
            handler=_search_material,
            read_only=True,
        )
    )
    registry.register(
        ToolSpec(
            name="search_transcripts",
            description=(
                "按语义检索对白/转录片段，返回 utterance 类型的 MaterialSegment。只读。"
            ),
            input_model=SearchTranscriptsInput,
            handler=_search_transcripts,
            read_only=True,
        )
    )
    registry.register(
        ToolSpec(
            name="list_media_segments",
            description=(
                "按素材和时间范围分页列出已分析的语义片段摘要，"
                "用于浏览某条素材里有什么可剪的内容。只读。"
            ),
            input_model=ListMediaSegmentsInput,
            handler=_list_media_segments,
            read_only=True,
        )
    )
    registry.register(
        ToolSpec(
            name="read_material_segment",
            description=(
                "读取单个素材片段的完整信息（描述、转录、标签、实体、"
                "关键时间点、是否有原声）。只读。"
            ),
            input_model=ReadMaterialSegmentInput,
            handler=_read_material_segment,
            read_only=True,
        )
    )
    registry.register(
        ToolSpec(
            name="list_assets",
            description=(
                "列出项目素材（asset_id / media_id / 时长 / 音轨 / 分析状态），"
                "可选附带在线素材库类型摘要。只读。"
            ),
            input_model=ListAssetsInput,
            handler=_list_assets,
            read_only=True,
        )
    )
    registry.register(
        ToolSpec(
            name="search_library_assets",
            description=(
                "检索在线素材库并返回素材卡片（只读，不导入）。"
                "选中的卡片需要先 import_library_asset 才能落时间线。"
            ),
            input_model=SearchLibraryAssetsInput,
            handler=_search_library_assets,
            read_only=True,
        )
    )


__all__ = [
    "ListAssetsInput",
    "ListMediaSegmentsInput",
    "ReadMaterialSegmentInput",
    "SearchLibraryAssetsInput",
    "SearchMaterialInput",
    "SearchTranscriptsInput",
    "make_segment_id",
    "parse_segment_id",
    "register",
]