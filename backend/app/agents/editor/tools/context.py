"""Read-only context tools."""

from __future__ import annotations

from typing import Any, Literal, get_args

from pydantic import BaseModel, Field

from app.agents.editor.tools.common import ToolContext, ToolRegistry, ToolSpec
from app.editing.effect_catalog import catalog_payload as effect_catalog_payload
from app.editing.projection import (
    build_brief,
    build_item_read,
    build_timeline_page,
    find_sequence,
)
from app.editing.schema import BlendMode, TextAnimationPreset
from app.editing.transition_catalog import catalog_payload as transition_catalog_payload
from app.core.exceptions import EditingValidationError


class GetProjectBriefInput(BaseModel):
    include: list[str] = Field(
        default_factory=list,
        description="可选；v1 总是返回 sequence/tracks/assets/director_binding/warnings",
    )


class ReadTimelineInput(BaseModel):
    sequence_id: str | None = Field(
        default=None, description="缺省使用第一条序列"
    )
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, ge=0)
    track_types: list[Literal["video", "audio", "subtitle", "overlay"]] = Field(
        default_factory=list
    )
    kinds: list[Literal["clip", "text", "overlay"]] = Field(default_factory=list)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=100, ge=1, le=200)
    text_preview_chars: int = Field(default=200, ge=0, le=2000)


class ReadItemInput(BaseModel):
    item_id: str = Field(min_length=1)


class ListCapabilitiesInput(BaseModel):
    domains: list[str] = Field(default_factory=list)


class ListTextStylesInput(BaseModel):
    include_style: bool = True


class ListTranscriptsInput(BaseModel):
    asset_id: str | None = None


class ReadBindingInput(BaseModel):
    include_shots: bool = Field(
        default=True, description="是否返回每个镜头的 id 列表"
    )


def _document(context: ToolContext):
    # ``ensure_document`` also syncs newly uploaded media and analysis caches;
    # it does not bump the revision when nothing changed. Read tools need the
    # synced view or an agent that just uploaded a file would not see it.
    return context.editing_service.ensure_document(
        context.db, context.project
    ).document


def _get_project_brief(context: ToolContext, payload: GetProjectBriefInput) -> Any:
    document = _document(context)
    return build_brief(
        document,
        context.storage,
    )


def _director_shot_map(document) -> dict[str, Any]:
    binding = (
        document.extensions.get("director")
        if document.extensions
        else None
    )
    if not isinstance(binding, dict):
        return {}
    shot_map = binding.get("shot_map")
    return shot_map if isinstance(shot_map, dict) else {}


def _shot_key_by_item(document) -> dict[str, str]:
    reverse: dict[str, str] = {}
    for shot_key, entry in _director_shot_map(document).items():
        if not isinstance(entry, dict):
            continue
        for key in ("clip_item_ids", "text_item_ids", "item_ids"):
            values = entry.get(key)
            if isinstance(values, list):
                for item_id in values:
                    reverse[str(item_id)] = str(shot_key)
    return reverse


def _read_timeline(context: ToolContext, payload: ReadTimelineInput) -> Any:
    document = _document(context)
    if payload.sequence_id:
        sequence = find_sequence(document, payload.sequence_id)
        if sequence is None:
            raise EditingValidationError(["序列不存在"])
    else:
        if not document.sequences:
            raise EditingValidationError(["工程缺少序列"])
        sequence = document.sequences[0]
    return build_timeline_page(
        sequence,
        start_ms=payload.start_ms,
        end_ms=payload.end_ms,
        track_types=set(payload.track_types) or None,
        kinds=set(payload.kinds) or None,
        page=payload.page,
        page_size=payload.page_size,
        text_preview_chars=payload.text_preview_chars,
        shot_keys=_shot_key_by_item(document),
    )


def _read_item(context: ToolContext, payload: ReadItemInput) -> Any:
    document = _document(context)
    for sequence in document.sequences:
        for track in sequence.tracks:
            for item in track.items:
                if item.id != payload.item_id:
                    continue
                result = build_item_read(item).model_dump(mode="json")
                result["track_type"] = track.type
                result["track_name"] = track.name
                result["transitions"] = [
                    transition.model_dump(mode="json")
                    for transition in sequence.transitions
                    if transition.from_item_id == item.id
                    or transition.to_item_id == item.id
                ]
                linked_group_id = getattr(item, "linked_group_id", None)
                if linked_group_id:
                    group = next(
                        (
                            entry
                            for entry in sequence.linked_groups
                            if entry.id == linked_group_id
                        ),
                        None,
                    )
                    result["linked_item_ids"] = (
                        list(group.item_ids) if group is not None else []
                    )
                shot_key = None
                binding = document.extensions.get("director") if document.extensions else None
                if isinstance(binding, dict) and isinstance(binding.get("shot_map"), dict):
                    for key, entry in binding["shot_map"].items():
                        if not isinstance(entry, dict):
                            continue
                        ids = [
                            *entry.get("clip_item_ids", []),
                            *entry.get("text_item_ids", []),
                            *entry.get("item_ids", []),
                        ]
                        if item.id in ids:
                            shot_key = key
                            break
                result["shot_key"] = shot_key
                result["track_id"] = track.id
                result["created_by"] = item.provenance.created_by
                result["updated_by"] = item.provenance.updated_by
                result["user_modified"] = (
                    item.provenance.created_by == "user"
                    or item.provenance.updated_by == "user"
                )
                return result
    raise EditingValidationError([f"片段不存在：{payload.item_id}"])


def _read_binding(context: ToolContext, payload: ReadBindingInput) -> Any:
    document = _document(context)
    binding = (
        document.extensions.get("director")
        if document.extensions
        else None
    )
    binding = binding if isinstance(binding, dict) else {}
    shot_map = (
        binding.get("shot_map")
        if isinstance(binding.get("shot_map"), dict)
        else {}
    )
    existing_ids = {
        item.id
        for seq in document.sequences
        for track in seq.tracks
        for item in track.items
    }
    shots: list[dict[str, Any]] = []
    missing_ids: list[str] = []
    for shot_key, entry in shot_map.items():
        if not isinstance(entry, dict):
            continue
        referenced: list[str] = []
        for key in ("clip_item_ids", "text_item_ids", "item_ids"):
            values = entry.get(key)
            if isinstance(values, list):
                referenced.extend(str(value) for value in values)
        for item_id in referenced:
            if item_id not in existing_ids and item_id not in missing_ids:
                missing_ids.append(item_id)
        if not payload.include_shots:
            continue
        shots.append(
            {
                "shot_key": str(shot_key),
                "act_id": entry.get("act_id"),
                "storyboard_id": entry.get("storyboard_id"),
                "storyboard_shot_id": entry.get("storyboard_shot_id")
                or entry.get("shot_id"),
                "clip_item_ids": list(entry.get("clip_item_ids") or []),
                "text_item_ids": list(entry.get("text_item_ids") or []),
                "item_ids": list(entry.get("item_ids") or []),
                "status": entry.get("status"),
            }
        )
    warnings = list(binding.get("warnings") or [])
    if missing_ids:
        warnings.append(
            f"绑定引用了 {len(missing_ids)} 个不存在的片段，需要重新对账"
        )
    return {
        "ready": bool(shot_map),
        "plan_job_id": binding.get("plan_job_id"),
        "plan_revision": binding.get("plan_revision"),
        "first_cut_at": binding.get("first_cut_at"),
        "needs_reconcile": bool(binding.get("needs_reconcile")),
        "shot_count": len(shot_map),
        "shots": shots,
        "missing_item_ids": missing_ids,
        "warnings": warnings,
    }


def _list_text_styles(context: ToolContext, payload: ListTextStylesInput) -> Any:
    document = _document(context)
    return {
        "default_style_id": document.settings.default_text_style_id,
        "styles": [
            {
                "id": style.id,
                "name": style.name,
                **(
                    style.model_dump(mode="json")
                    if payload.include_style
                    else {}
                ),
            }
            for style in document.text_styles
        ],
    }


def _list_transcripts(context: ToolContext, payload: ListTranscriptsInput) -> Any:
    document = _document(context)
    transcripts = document.transcripts
    if payload.asset_id:
        transcripts = [
            transcript
            for transcript in transcripts
            if transcript.asset_id == payload.asset_id
        ]
    return {
        "transcripts": [
            {
                "id": transcript.id,
                "asset_id": transcript.asset_id,
                "language": transcript.language,
                "source": transcript.source,
                "revision": transcript.revision,
                "segment_count": len(transcript.segments),
            }
            for transcript in transcripts
        ]
    }


def _list_capabilities(context: ToolContext, payload: ListCapabilitiesInput) -> Any:
    effects = effect_catalog_payload()
    transitions = transition_catalog_payload()
    return {
        "effects": effects["types"],
        "effect_errors": effects.get("errors", []),
        "transitions": transitions["types"],
        "transition_errors": transitions.get("errors", []),
        "text_animations": list(get_args(TextAnimationPreset)),
        "blend_modes": list(get_args(BlendMode)),
        "track_types": ["video", "audio", "subtitle", "overlay"],
        "limits": {
            "speed_range": [0.25, 4.0],
            "max_items_per_read": 200,
            "max_transaction_operations": 200,
            "max_text_chars": 5000,
        },
    }


def register(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            name="get_project_brief",
            description=(
                "读取工程级摘要：工程 revision、序列、轨道、素材计数、"
                "导演镜头绑定状态和 warnings。不返回完整时间线。"
            ),
            input_model=GetProjectBriefInput,
            handler=_get_project_brief,
            read_only=True,
        )
    )
    registry.register(
        ToolSpec(
            name="read_timeline",
            description=(
                "按时间窗、轨道类型、片段类型分页读取紧凑时间线。"
                "返回 item id、起止、素材、source in/out、speed、效果类型、"
                "转场 id 和字幕摘要；不返回整条 sequence。"
            ),
            input_model=ReadTimelineInput,
            handler=_read_timeline,
            read_only=True,
        )
    )
    registry.register(
        ToolSpec(
            name="read_item",
            description=(
                "读取单个片段的完整细节：transform、effects、text style、"
                "linked group、关联转场和导演 shot_key。"
            ),
            input_model=ReadItemInput,
            handler=_read_item,
            read_only=True,
        )
    )
    registry.register(
        ToolSpec(
            name="list_capabilities",
            description=(
                "列出当前工作台真实支持的效果、转场、文字动画、混合模式和限制。"
                "Agent 不应假设不存在的 fade 转场或 float 动画。"
            ),
            input_model=ListCapabilitiesInput,
            handler=_list_capabilities,
            read_only=True,
        )
    )
    registry.register(
        ToolSpec(
            name="list_text_styles",
            description="列出项目共享字幕样式和默认样式 ID。",
            input_model=ListTextStylesInput,
            handler=_list_text_styles,
            read_only=True,
        )
    )
    registry.register(
        ToolSpec(
            name="read_binding",
            description=(
                "读取导演镜头绑定：plan job/revision、first_cut_at、"
                "每个 shot_key 的 act_id、clip/text/item id 和状态，"
                "以及悬空引用。只读，不写盘。"
            ),
            input_model=ReadBindingInput,
            handler=_read_binding,
            read_only=True,
        )
    )
    registry.register(
        ToolSpec(
            name="list_transcripts",
            description=(
                "列出项目转录及其素材、语言和句段数量；"
                "生成字幕前用 transcript_id 指定来源。"
            ),
            input_model=ListTranscriptsInput,
            handler=_list_transcripts,
            read_only=True,
        )
    )