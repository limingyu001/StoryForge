"""Detail-edit tools: batches, text, audio, and deterministic instruction apply."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.agents.director.revision_contracts import DetailEditInstruction, parse_artifact
from app.agents.editor.audio_plan import build_duck_envelope
from app.agents.editor.tools.common import ToolContext, ToolRegistry, ToolSpec
from app.core.exceptions import EditingValidationError
from app.editing.effect_catalog import get_effect_spec
from app.editing.projection import build_compact_mutation_read, find_sequence
from app.editing.schema import (
    AudioEnvelopePoint,
    EffectParam,
    ItemTransform,
    TextRole,
    TextVisualStyle,
    item_timeline_duration_ms,
    item_timeline_end_ms,
)
from app.editing.transition_catalog import get_spec as get_transition_spec
from app.schemas.editing import (
    AddItemRequest,
    EffectSeed,
    GenerateSubtitlesRequest,
    TransactionOperation,
    TransactionRequest,
    UpdateItemRequest,
)

_RIPPLE_SCOPES = {"linked", "track", "all_tracks"}


class EditItemsInput(BaseModel):
    sequence_id: str | None = None
    operations: list[TransactionOperation] = Field(min_length=1, max_length=200)
    dry_run: bool = False
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class GenerateSubtitlesInput(BaseModel):
    transcript_id: str
    track_id: str | None = None
    max_chars: int = Field(default=18, ge=1)
    max_cps: float = Field(default=9.0, gt=0)
    min_duration_ms: int = Field(default=800, ge=1)
    max_duration_ms: int = Field(default=6000, ge=1)
    gap_ms: int = Field(default=80, ge=0)
    replace: bool = False


class EditTextInput(BaseModel):
    action: Literal["add", "update", "remove", "generate_subtitles"]
    sequence_id: str | None = None
    item_id: str | None = None
    kind: Literal["text", "overlay"] = "text"
    track_id: str | None = None
    timeline_start_ms: int | None = Field(default=None, ge=0)
    duration_ms: int | None = Field(default=None, gt=0)
    content: str | None = None
    role: TextRole = "subtitle"
    style_id: str | None = None
    style: TextVisualStyle | None = None
    name: str | None = None
    overlay: dict[str, Any] | None = None
    transform: ItemTransform | None = None
    effects: list[EffectSeed] | None = None
    patch: dict[str, Any] | None = None
    mode: Literal["lift", "ripple"] = "lift"
    ripple_scope: Literal["linked", "track", "all_tracks"] = "linked"
    generate: GenerateSubtitlesInput | None = None
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class DuckOptions(BaseModel):
    under: Literal["speech"] = "speech"
    amount_db: float = Field(default=-8.0, ge=-60.0, le=0.0)
    attack_ms: int = Field(default=200, ge=0, le=5000)
    release_ms: int = Field(default=400, ge=0, le=5000)


class MixAudioInput(BaseModel):
    action: Literal["add_cue", "update_mix", "duck", "set_native"]
    sequence_id: str | None = None
    item_id: str | None = None
    asset_id: str | None = None
    track_id: str | None = None
    timeline_start_ms: int | None = Field(default=None, ge=0)
    source_in_ms: int = Field(default=0, ge=0)
    source_out_ms: int | None = Field(default=None, gt=0)
    gain_db: float = Field(default=0.0, ge=-60.0, le=12.0)
    fade_in_ms: int = Field(default=0, ge=0)
    fade_out_ms: int = Field(default=0, ge=0)
    audio_envelope: list[AudioEnvelopePoint] | None = None
    enabled: bool | None = None
    duck: DuckOptions | None = None
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


class ApplyDetailInstructionInput(BaseModel):
    instruction: dict[str, Any]
    dry_run: bool = False
    allow_user_edit_overwrite: bool = False
    expected_revision: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, max_length=200)


def _compact(result):
    return build_compact_mutation_read(
        result.document,
        result.sequence,
        created_items=result.created_items,
        updated_items=result.updated_items,
        deleted_item_ids=result.deleted_item_ids,
        warnings=result.warnings,
        issues=list(result.payload.get("issues", [])),
        dry_run=bool(result.payload.get("dry_run", False)),
        valid=bool(result.payload.get("valid", True)),
        idempotent_replay=result.idempotent_replay,
    )


def _document(context: ToolContext):
    return context.editing_service.ensure_document(
        context.db, context.project
    ).document


def _sequence(context: ToolContext, sequence_id: str | None):
    document = _document(context)
    if sequence_id:
        sequence = find_sequence(document, sequence_id)
    else:
        sequence = document.sequences[0] if document.sequences else None
    if sequence is None:
        raise EditingValidationError(["序列不存在"])
    return document, sequence


def _edit_items(context: ToolContext, payload: EditItemsInput) -> Any:
    document, sequence = _sequence(context, payload.sequence_id)
    request = TransactionRequest(
        operations=payload.operations,
        dry_run=payload.dry_run,
        sequence_id=sequence.id,
        expected_revision=payload.expected_revision,
        idempotency_key=payload.idempotency_key,
    )
    result = context.editing_service.execute_transaction(
        context.db, context.project, request
    )
    return _compact(result)


def _edit_text(context: ToolContext, payload: EditTextInput) -> Any:
    if payload.action == "add":
        data: dict[str, Any] = {
            "kind": payload.kind,
            "track_id": payload.track_id,
            "timeline_start_ms": payload.timeline_start_ms,
            "duration_ms": payload.duration_ms,
            "name": payload.name,
            "transform": payload.transform,
            "effects": payload.effects,
            "expected_revision": payload.expected_revision,
            "idempotency_key": payload.idempotency_key,
        }
        if payload.kind == "text":
            if not payload.content:
                raise EditingValidationError(["text 片段必须提供 content"])
            data.update(
                {
                    "content": payload.content,
                    "role": payload.role,
                    "style_id": payload.style_id,
                    "text_style": payload.style,
                }
            )
        else:
            if payload.overlay is None:
                raise EditingValidationError(["overlay 片段必须提供 overlay"])
            data.update(payload.overlay)
        request = AddItemRequest.model_validate(data)
        result = context.editing_service.add_item(
            context.db,
            context.project,
            _sequence(context, payload.sequence_id)[1].id,
            request,
        )
        return _compact(result)

    if payload.action == "update":
        if not payload.item_id:
            raise EditingValidationError(["update 需要 item_id"])
        data = dict(payload.patch or {})
        if payload.content is not None:
            data["content"] = payload.content
        if payload.style_id is not None:
            data["style_id"] = payload.style_id
        if payload.style is not None:
            data["text_style"] = payload.style
        if payload.duration_ms is not None:
            data["duration_ms"] = payload.duration_ms
        if payload.timeline_start_ms is not None:
            data["timeline_start_ms"] = payload.timeline_start_ms
        if payload.transform is not None:
            data["transform"] = payload.transform
        data["expected_revision"] = payload.expected_revision
        data["idempotency_key"] = payload.idempotency_key
        request = UpdateItemRequest.model_validate(data)
        result = context.editing_service.update_item(
            context.db,
            context.project,
            _sequence(context, payload.sequence_id)[1].id,
            payload.item_id,
            request,
        )
        return _compact(result)

    if payload.action == "remove":
        if not payload.item_id:
            raise EditingValidationError(["remove 需要 item_id"])
        result = context.editing_service.delete_item(
            context.db,
            context.project,
            _sequence(context, payload.sequence_id)[1].id,
            payload.item_id,
            expected_revision=payload.expected_revision,
            idempotency_key=payload.idempotency_key,
            mode=payload.mode,
            ripple_scope=payload.ripple_scope,
        )
        return _compact(result)

    if payload.generate is None:
        raise EditingValidationError(["generate_subtitles 需要 generate"])
    request = GenerateSubtitlesRequest(
        transcript_id=payload.generate.transcript_id,
        track_id=payload.generate.track_id,
        max_chars=payload.generate.max_chars,
        max_cps=payload.generate.max_cps,
        min_duration_ms=payload.generate.min_duration_ms,
        max_duration_ms=payload.generate.max_duration_ms,
        gap_ms=payload.generate.gap_ms,
        replace=payload.generate.replace,
        expected_revision=payload.expected_revision,
        idempotency_key=payload.idempotency_key,
    )
    result = context.editing_service.generate_subtitles(
        context.db,
        context.project,
        _sequence(context, payload.sequence_id)[1].id,
        request,
    )
    return _compact(result)


def _find_audio_gain_effect(item):
    return next(
        (effect for effect in item.effects if effect.type == "audio_gain"),
        None,
    )


def _update_audio_effect_ops(item, gain_db: float) -> list[TransactionOperation]:
    effect = _find_audio_gain_effect(item)
    payload = {
        "params": {"gain_db": EffectParam(mode="static", value=gain_db)}
    }
    if effect is not None:
        return [
            TransactionOperation(
                op="update_effect",
                item_id=item.id,
                effect_id=effect.id,
                payload=payload,
            )
        ]
    return [
        TransactionOperation(
            op="add_effect",
            item_id=item.id,
            payload={"type": "audio_gain", **payload},
        )
    ]


def _mix_audio(context: ToolContext, payload: MixAudioInput) -> Any:
    document, sequence = _sequence(context, payload.sequence_id)

    if payload.action == "add_cue":
        if not payload.asset_id:
            raise EditingValidationError(["add_cue 需要 asset_id"])
        if payload.source_out_ms is None:
            raise EditingValidationError(["add_cue 需要 source_out_ms"])
        effects = []
        if payload.gain_db:
            effects.append(
                EffectSeed(
                    type="audio_gain",
                    params={
                        "gain_db": EffectParam(
                            mode="static", value=payload.gain_db
                        )
                    },
                )
            )
        request = AddItemRequest(
            kind="clip",
            asset_id=payload.asset_id,
            track_id=payload.track_id,
            timeline_start_ms=payload.timeline_start_ms,
            source_in_ms=payload.source_in_ms,
            source_out_ms=payload.source_out_ms,
            link_audio=False,
            fade_in_ms=payload.fade_in_ms,
            fade_out_ms=payload.fade_out_ms,
            audio_envelope=payload.audio_envelope,
            effects=effects,
            expected_revision=payload.expected_revision,
            idempotency_key=payload.idempotency_key,
        )
        result = context.editing_service.add_item(
            context.db, context.project, sequence.id, request
        )
        return _compact(result)

    if payload.action == "duck":
        if not payload.item_id:
            raise EditingValidationError(["duck 需要 item_id"])
        track, item = context.editing_service._find_item(
            sequence, payload.item_id
        )
        if item.kind != "clip" or track.type != "audio":
            raise EditingValidationError(["duck 只能用于音频轨上的片段"])
        intervals = context.editing_service.speech_intervals(
            context.db, context.project, sequence.id, source="subtitle"
        )
        ranges = [
            (entry["start_ms"], entry["end_ms"])
            for entry in intervals.get("intervals", [])
        ]
        duck = payload.duck or DuckOptions()
        envelope, warnings = build_duck_envelope(
            item.timeline_start_ms,
            item_timeline_duration_ms(item),
            ranges,
            duck.amount_db,
            attack_ms=duck.attack_ms,
            release_ms=duck.release_ms,
        )
        if envelope is None:
            raise EditingValidationError(
                ["没有对白区间，无法生成闪避包络"] + warnings
            )
        result = context.editing_service.update_item(
            context.db,
            context.project,
            sequence.id,
            item.id,
            UpdateItemRequest(
                audio_envelope=envelope,
                expected_revision=payload.expected_revision,
                idempotency_key=payload.idempotency_key,
            ),
        )
        return _compact(result)

    if not payload.item_id:
        raise EditingValidationError([f"{payload.action} 需要 item_id"])
    track, item = context.editing_service._find_item(sequence, payload.item_id)
    if item.kind != "clip" or track.type != "audio":
        raise EditingValidationError(["音频操作只能用于音频轨上的片段"])

    operations: list[TransactionOperation] = []
    patch: dict[str, Any] = {}
    if payload.fade_in_ms:
        patch["fade_in_ms"] = payload.fade_in_ms
    if payload.fade_out_ms:
        patch["fade_out_ms"] = payload.fade_out_ms
    if payload.audio_envelope is not None:
        patch["audio_envelope"] = payload.audio_envelope
    if payload.enabled is not None:
        patch["enabled"] = payload.enabled
    if patch:
        operations.append(
            TransactionOperation(
                op="update_item", item_id=item.id, payload=patch
            )
        )
    if payload.action == "update_mix" and payload.gain_db != 0:
        operations.extend(_update_audio_effect_ops(item, payload.gain_db))
    if payload.action == "set_native" and payload.gain_db != 0:
        operations.extend(_update_audio_effect_ops(item, payload.gain_db))
    if not operations:
        raise EditingValidationError(["没有需要修改的音频字段"])
    result = context.editing_service.execute_transaction(
        context.db,
        context.project,
        TransactionRequest(
            operations=operations,
            sequence_id=sequence.id,
            expected_revision=payload.expected_revision,
            idempotency_key=payload.idempotency_key,
        ),
    )
    return _compact(result)


# --- Deterministic detail instruction subset ----------------------------


def _instruction_target_ids(document, instruction: DetailEditInstruction):
    binding = document.extensions.get("director") if document.extensions else None
    shot_map = (
        binding.get("shot_map")
        if isinstance(binding, dict) and isinstance(binding.get("shot_map"), dict)
        else {}
    )
    item_ids: list[str] = []
    shot_keys: list[str] = []
    for target in instruction.targets:
        if target.type in {"item", "text_overlay"} and target.item_id:
            item_ids.append(target.item_id)
        elif target.type == "shot" and target.shot_key:
            shot_keys.append(target.shot_key)
            entry = shot_map.get(target.shot_key)
            if isinstance(entry, dict):
                item_ids.extend(entry.get("clip_item_ids", []))
                item_ids.extend(entry.get("text_item_ids", []))
        elif target.type == "time_range" and target.time_range_ms:
            start, end = target.time_range_ms
            for sequence in document.sequences:
                for track in sequence.tracks:
                    for item in track.items:
                        if (
                            item.timeline_start_ms < end
                            and item_timeline_end_ms(item) > start
                        ):
                            item_ids.append(item.id)
        elif target.type == "act" and target.act_id:
            for key, entry in shot_map.items():
                if isinstance(entry, dict) and entry.get("act_id") == target.act_id:
                    shot_keys.append(key)
                    item_ids.extend(entry.get("clip_item_ids", []))
                    item_ids.extend(entry.get("text_item_ids", []))
        elif target.type == "global":
            for sequence in document.sequences:
                for track in sequence.tracks:
                    item_ids.extend(item.id for item in track.items)
    return sorted(set(item_ids)), sorted(set(shot_keys))


def _find_item_in_document(document, item_id: str):
    for sequence in document.sequences:
        for track in sequence.tracks:
            for item in track.items:
                if item.id == item_id:
                    return sequence, track, item
    return None, None, None


def _apply_detail_instruction(
    context: ToolContext, payload: ApplyDetailInstructionInput
) -> Any:
    try:
        artifact = parse_artifact(payload.instruction)
    except Exception as exc:  # noqa: BLE001 - tool boundary
        raise EditingValidationError([f"指令格式错误：{exc}"]) from exc
    if not isinstance(artifact, DetailEditInstruction):
        raise EditingValidationError(["只支持 detail_edit 指令"])
    document, sequence = _sequence(context, None)
    item_ids, shot_keys = _instruction_target_ids(document, artifact)
    if not item_ids:
        return {
            "status": "unsupported",
            "code": "NO_TARGETS",
            "message": "指令没有定位到时间线片段",
            "warnings": [artifact.human_summary] if artifact.human_summary else [],
        }

    category = artifact.intent.category
    requested = set(artifact.intent.requested_operations)
    content = (artifact.desired_outcome.content or "").strip()
    examples = artifact.desired_outcome.examples

    operations: list[TransactionOperation] = []
    interpreted_as = ""

    if category == "subtitle":
        text_items = [
            item
            for item_id in item_ids
            if (item := _find_item_in_document(document, item_id)[2]) is not None
            and item.kind == "text"
        ]
        if not text_items:
            return {
                "status": "unsupported",
                "code": "NO_TEXT_TARGET",
                "message": "目标里没有字幕片段",
            }
        style_requested = "update_subtitle_style" in requested
        if style_requested:
            style_name = next((example for example in examples if example), "")
            style = next(
                (
                    entry
                    for entry in document.text_styles
                    if entry.id == style_name or entry.name == style_name
                ),
                None,
            )
            if style is None:
                return {
                    "status": "unsupported",
                    "code": "STYLE_REQUIRED",
                    "message": "desired_outcome.examples 需要提供已有样式名/ID",
                }
            for item in text_items:
                operations.append(
                    TransactionOperation(
                        op="update_item",
                        item_id=item.id,
                        payload={"style_id": style.id},
                    )
                )
            interpreted_as = f"套用字幕样式 {style.name}"
        else:
            if not content:
                return {
                    "status": "unsupported",
                    "code": "CONTENT_REQUIRED",
                    "message": "字幕文案修改需要 desired_outcome.content",
                }
            item = text_items[0]
            if (
                item.provenance.updated_by == "user"
                and not payload.allow_user_edit_overwrite
            ):
                return {
                    "status": "conflict",
                    "code": "USER_EDIT_PROTECTED",
                    "message": "目标字幕有用户修改",
                }
            operations.append(
                TransactionOperation(
                    op="update_item",
                    item_id=item.id,
                    payload={"content": content},
                )
            )
            interpreted_as = f"更新字幕 {item.id} 的文案"

    elif category in {"color", "color_grade"}:
        effect_type = next(
            (
                example
                for example in examples
                if get_effect_spec(example) is not None
            ),
            None,
        )
        if effect_type is None:
            return {
                "status": "unsupported",
                "code": "EFFECT_REQUIRED",
                "message": "desired_outcome.examples 需要提供已有滤镜/效果类型",
            }
        clip_items = [
            item
            for item_id in item_ids
            if (item := _find_item_in_document(document, item_id)[2]) is not None
            and item.kind == "clip"
        ]
        for item in clip_items:
            operations.append(
                TransactionOperation(
                    op="add_effect",
                    item_id=item.id,
                    payload={"type": effect_type},
                )
            )
        interpreted_as = f"给 {len(clip_items)} 个片段添加 {effect_type}"

    elif category == "transition":
        transition_type = next(
            (
                example
                for example in examples
                if get_transition_spec(example) is not None
            ),
            None,
        )
        if transition_type is None:
            return {
                "status": "unsupported",
                "code": "TRANSITION_REQUIRED",
                "message": "desired_outcome.examples 需要提供已有转场类型",
            }
        clip_ids = {
            item_id
            for item_id in item_ids
            if (item := _find_item_in_document(document, item_id)[2]) is not None
            and item.kind == "clip"
        }
        # Prefer the cut into the target shot; fall back to its outgoing cut.
        transitions = [
            transition
            for transition in sequence.transitions
            if transition.to_item_id in clip_ids
        ] or [
            transition
            for transition in sequence.transitions
            if transition.from_item_id in clip_ids
        ]
        if not transitions:
            return {
                "status": "unsupported",
                "code": "NO_TRANSITION_AT_TARGET",
                "message": "目标切点没有现有转场；请先新增转场",
            }
        for transition in transitions:
            operations.append(
                TransactionOperation(
                    op="update_transition",
                    transition_id=transition.id,
                    payload={"type": transition_type},
                )
            )
        interpreted_as = f"把 {len(transitions)} 个转场改成 {transition_type}"

    else:
        return {
            "status": "unsupported",
            "code": "UNSUPPORTED_CATEGORY",
            "message": f"当前确定性执行器不支持类别：{category}",
        }

    if not operations:
        return {
            "status": "unsupported",
            "code": "NO_OPERATION",
            "message": "指令解析后没有可执行操作",
        }

    result = context.editing_service.execute_transaction(
        context.db,
        context.project,
        TransactionRequest(
            operations=operations,
            dry_run=payload.dry_run,
            sequence_id=sequence.id,
            expected_revision=payload.expected_revision,
            idempotency_key=payload.idempotency_key,
        ),
    )
    compact = _compact(result).model_dump(mode="json")
    compact["status"] = "dry_run" if payload.dry_run else "applied"
    compact["interpreted_as"] = interpreted_as
    compact["shot_keys"] = shot_keys
    return compact


def register(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            name="edit_items",
            description=(
                "原子批量编辑时间线：add/update/delete item、效果、转场、轨道、"
                "联动、移动轨道、分割。支持 local_id 引用同批创建项；"
                "一次 revision/撤销，支持 dry_run。"
            ),
            input_model=EditItemsInput,
            handler=_edit_items,
            read_only=False,
            cost="medium",
        )
    )
    registry.register(
        ToolSpec(
            name="edit_text",
            description=(
                "新增/修改/删除字幕、文字或叠加层；从转录生成字幕。"
                "add 支持 text/overlay；update 使用 patch 字段；"
                "generate_subtitles 使用 transcript_id。"
            ),
            input_model=EditTextInput,
            handler=_edit_text,
            read_only=False,
            cost="low",
        )
    )
    registry.register(
        ToolSpec(
            name="mix_audio",
            description=(
                "音频操作：add_cue 添加音乐/音效并设增益/淡入淡出；"
                "update_mix 改增益/淡入淡出/包络；duck 按对白区间生成闪避；"
                "set_native 改原声片段增益/启用状态。"
            ),
            input_model=MixAudioInput,
            handler=_mix_audio,
            read_only=False,
            cost="low",
        )
    )
    registry.register(
        ToolSpec(
            name="apply_detail_instruction",
            description=(
                "确定性执行 DetailEditInstruction 的有限子集：字幕文案/样式、"
                "调色滤镜、现有转场替换。语义不明确或类别不支持时返回 unsupported；"
                "完整的语义解释由剪辑 Agent 负责。"
            ),
            input_model=ApplyDetailInstructionInput,
            handler=_apply_detail_instruction,
            read_only=False,
            cost="medium",
        )
    )