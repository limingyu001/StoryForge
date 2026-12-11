"""Editor-only timeline write tools.

Every write goes through ``DraftMixin`` -> ``MutationCore``; the formal document
is untouched until the orchestrator commits a checkpoint. Each successful call
emits ``draft.updated`` / ``draft.diff`` events for the workbench.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from app.agent.errors import AgentToolError
from app.agent.operation_registry import operation_registry
from app.agent.tools import AgentContext, ToolSpec, Toolbox, ok
from app.editing.schema import (
    item_timeline_duration_ms,
    sequence_duration_ms,
)
from app.schemas.editing import (
    GenerateSubtitlesRequest,
    TransactionOperation,
    UpdateTextStyleRequest,
)


_OPERATION_TOP_LEVEL_KEYS = {
    "op",
    "local_id",
    "item_id",
    "effect_id",
    "transition_id",
    "track_id",
    "group_id",
    "payload",
}


def _normalize_transaction_operation(
    item: dict[str, Any],
) -> dict[str, Any]:
    """Fold model-shaped extra fields into ``payload``.

    Models often put ``type`` / ``params`` / ``start_ms`` / ``mode`` on the
    operation instead of inside ``payload``. The transaction schema only reads
    ``payload`` for those, so lift them instead of failing the whole batch.
    """

    raw = dict(item)
    name_as_op = False
    if not raw.get("op") and isinstance(raw.get("name"), str):
        # Some models use {"name": "add_item", "args": {...}}.
        raw["op"] = raw["name"]
        name_as_op = True
    payload = raw.get("payload")
    payload = dict(payload) if isinstance(payload, dict) else {}
    for alias in ("args", "arguments", "input"):
        candidate = raw.get(alias)
        if isinstance(candidate, dict):
            for key, value in candidate.items():
                payload.setdefault(key, value)
    for key, value in raw.items():
        if key in _OPERATION_TOP_LEVEL_KEYS or key in {
            "args",
            "arguments",
            "input",
        }:
            continue
        if key == "name" and name_as_op:
            continue
        payload.setdefault(key, value)

    op = str(raw.get("op") or "")
    if op == "add_item" and "kind" not in payload:
        candidate_kind = payload.get("item_type") or payload.get("type")
        if candidate_kind in {"clip", "text", "overlay"}:
            payload["kind"] = candidate_kind
    if op == "update_item":
        if "start_ms" in payload:
            payload.setdefault("timeline_start_ms", payload["start_ms"])
            payload.pop("start_ms", None)
        payload.pop("end_ms", None)
    if op == "add_transition":
        if "item_a_id" in payload:
            payload.setdefault("from_item_id", payload["item_a_id"])
        if "item_b_id" in payload:
            payload.setdefault("to_item_id", payload["item_b_id"])

    for id_key in (
        "item_id",
        "effect_id",
        "transition_id",
        "track_id",
        "group_id",
    ):
        if not raw.get(id_key) and isinstance(payload.get(id_key), str):
            raw[id_key] = payload[id_key]

    normalized = {
        key: raw[key] for key in _OPERATION_TOP_LEVEL_KEYS if key in raw
    }
    normalized["payload"] = payload
    return normalized


def _parse_operations(raw: Any) -> list[TransactionOperation]:
    if not isinstance(raw, list) or not raw:
        raise AgentToolError(
            "operations 必须是非空数组",
            code="AGENT_INVALID_ARGUMENT",
        )
    if len(raw) > 200:
        raise AgentToolError(
            "单次事务最多 200 个操作",
            code="AGENT_INVALID_ARGUMENT",
        )
    parsed: list[TransactionOperation] = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise AgentToolError(
                f"第 {index} 个操作必须是对象",
                code="AGENT_INVALID_ARGUMENT",
            )
        item = _normalize_transaction_operation(item)
        try:
            parsed.append(TransactionOperation.model_validate(item))
        except ValidationError as exc:
            messages = [
                f"{'.'.join(str(part) for part in error.get('loc', ()))}: "
                f"{error.get('msg')}"
                for error in exc.errors()
            ]
            raise AgentToolError(
                f"第 {index} 个操作参数错误：" + "；".join(messages),
                code="AGENT_OPERATION_INVALID",
            ) from exc
    return parsed


def _item_ids(items) -> list[str]:
    return [item.id for item in items]


def _execute(
    ctx: AgentContext,
    operations: list[TransactionOperation],
    *,
    tool: str,
) -> dict[str, Any]:
    draft = ctx.require_draft()
    result = ctx.editing_service.apply_draft_operations(
        ctx.project.id,
        draft.draft_id,
        operations,
        sequence_id=draft.sequence_id,
    )
    created_ids = _item_ids(result.created_items)
    updated_ids = _item_ids(result.updated_items)
    ctx.store.append_event(
        ctx.db,
        job_id=ctx.job.id,
        event="draft.updated",
        payload={
            "draft_id": draft.draft_id,
            "draft_revision": result.draft_revision,
            "sequence_id": result.sequence_id,
            "created_item_ids": created_ids,
            "updated_item_ids": updated_ids,
            "deleted_item_ids": list(result.deleted_item_ids),
            "operation_count": len(operations),
        },
        from_state="running",
        to_state="running",
    )
    if result.changed:
        ctx.store.append_event(
            ctx.db,
            job_id=ctx.job.id,
            event="draft.diff",
            payload={
                "draft_id": draft.draft_id,
                "draft_revision": result.draft_revision,
                "changes": result.changed[:20],
                "ops": result.ops[:20],
            },
            from_state="running",
            to_state="running",
        )
    sequence = ctx.current_sequence()
    data = {
        "draft_id": draft.draft_id,
        "draft_revision": result.draft_revision,
        "created_item_ids": created_ids,
        "updated_item_ids": updated_ids,
        "deleted_item_ids": list(result.deleted_item_ids),
        "operation_log": list(result.ops),
        "changed": list(result.changed[:20]),
        "warnings": list(result.warnings),
        "total_duration_ms": (
            sequence_duration_ms(sequence) if sequence is not None else 0
        ),
        "item_count": sum(
            len(track.items) for track in sequence.tracks
        )
        if sequence is not None
        else 0,
    }
    summary = (
        f"草稿 r{result.draft_revision}：新增 {len(created_ids)}，"
        f"修改 {len(updated_ids)}，删除 {len(result.deleted_item_ids)}；"
        f"总时长 {data['total_duration_ms'] / 1000:.1f}s"
    )
    return ok(
        tool,
        summary,
        data,
        warnings=list(result.warnings),
        next_hint="继续下一个 beat，或调用 report_stage 结束本阶段",
    )


def _execute_operations(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    operations = _parse_operations(args.get("operations"))
    return _execute(ctx, operations, tool="execute_operations")


def _find_subtitle_track(ctx: AgentContext):
    sequence = ctx.current_sequence()
    if sequence is None:
        return None
    return next(
        (track for track in sequence.tracks if track.type == "subtitle"),
        None,
    )


def _add_text(ctx: AgentContext, args: dict[str, Any]) -> dict[str, Any]:
    item_id = args.get("item_id")
    if item_id:
        payload: dict[str, Any] = {"item_id": item_id}
        for key in ("content", "role", "style_id", "text_style"):
            if key in args and args[key] is not None:
                payload[key] = args[key]
        if len(payload) == 1:
            raise AgentToolError(
                "只给了 item_id，没有要修改的文本字段",
                code="AGENT_INVALID_ARGUMENT",
            )
        operation = TransactionOperation(
            op="update_item", item_id=str(item_id), payload=payload
        )
        return _execute(ctx, [operation], tool="add_text")

    content = str(args.get("content") or "").strip()
    if not content:
        raise AgentToolError("content 不能为空", code="AGENT_TEXT_EMPTY")
    duration_ms = int(args.get("duration_ms") or 0)
    if duration_ms <= 0:
        raise AgentToolError(
            "加字幕需要 duration_ms",
            code="AGENT_INVALID_ARGUMENT",
        )
    start = int(args.get("timeline_start_ms") or 0)
    if start < 0:
        raise AgentToolError(
            "timeline_start_ms 不能为负",
            code="AGENT_INVALID_ARGUMENT",
        )
    track_id = args.get("track_id")
    operations: list[TransactionOperation] = []
    if not track_id:
        track = _find_subtitle_track(ctx)
        if track is None:
            operations.append(
                TransactionOperation(
                    op="add_track",
                    local_id="subtitle_track",
                    payload={"type": "subtitle", "name": "S1"},
                )
            )
            track_id = "subtitle_track"
        else:
            track_id = track.id
    payload = {
        "kind": "text",
        "track_id": track_id,
        "timeline_start_ms": start,
        "duration_ms": duration_ms,
        "content": content,
    }
    for key in ("role", "style_id", "text_style", "beat_id"):
        if args.get(key) is not None:
            payload[key] = args[key]
    operations.append(
        TransactionOperation(op="add_item", payload=payload)
    )
    return _execute(ctx, operations, tool="add_text")


def _announce_draft(ctx: AgentContext, result) -> None:
    draft = ctx.require_draft()
    created_ids = _item_ids(result.created_items)
    updated_ids = _item_ids(result.updated_items)
    ctx.store.append_event(
        ctx.db,
        job_id=ctx.job.id,
        event="draft.updated",
        payload={
            "draft_id": draft.draft_id,
            "draft_revision": result.draft_revision,
            "sequence_id": result.sequence_id,
            "created_item_ids": created_ids,
            "updated_item_ids": updated_ids,
            "deleted_item_ids": list(result.deleted_item_ids),
        },
        from_state="running",
        to_state="running",
    )


def _audio_edit(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    item_id = args.get("item_id")
    if not item_id:
        raise AgentToolError(
            "audio_edit 需要 item_id", code="AGENT_INVALID_ARGUMENT"
        )
    params: dict[str, Any] = {}
    nested = args.get("payload")
    if isinstance(nested, dict):
        params.update(nested)
    for key in ("fade_in_ms", "fade_out_ms", "audio_envelope", "gain_db"):
        if key in args:
            params.setdefault(key, args[key])
    payload = {
        key: params[key]
        for key in ("fade_in_ms", "fade_out_ms", "audio_envelope")
        if key in params
    }
    if "gain_db" in params and "audio_envelope" not in payload:
        gain = max(-60.0, min(0.0, float(params["gain_db"])))
        track, item = _find_clip(ctx, str(item_id))
        if track.type != "audio":
            raise AgentToolError(
                "gain_db 只能作用于音频片段",
                code="AGENT_INVALID_ARGUMENT",
                hint="对视频片段请改它联动的 A1 音频片段",
            )
        duration = item_timeline_duration_ms(item)
        payload["audio_envelope"] = [
            {"at_ms": 0, "gain_db": gain},
            {"at_ms": max(1, duration), "gain_db": gain},
        ]
    if not payload:
        raise AgentToolError(
            "audio_edit 没有要修改的音频字段",
            code="AGENT_INVALID_ARGUMENT",
        )
    return _execute(
        ctx,
        [
            TransactionOperation(
                op="update_item", item_id=str(item_id), payload=payload
            )
        ],
        tool="audio_edit",
    )


def _find_clip(ctx: AgentContext, item_id: str):
    sequence = ctx.current_sequence()
    if sequence is None:
        raise AgentToolError("工程缺少序列", code="AGENT_NO_SEQUENCE")
    for track in sequence.tracks:
        for item in track.items:
            if item.id == item_id:
                return track, item
    raise AgentToolError(
        f"找不到片段：{item_id}",
        code="AGENT_ITEM_NOT_FOUND",
        hint="先用 find_items / read_window 确认 id",
    )


def _duck_audio(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    item_id = str(args.get("item_id") or "").strip()
    if not item_id:
        raise AgentToolError(
            "duck_audio 需要 item_id", code="AGENT_INVALID_ARGUMENT"
        )
    track, item = _find_clip(ctx, item_id)
    if track.type != "audio":
        raise AgentToolError(
            "duck_audio 只能作用于音频轨上的片段",
            code="AGENT_INVALID_ARGUMENT",
            hint="对视频片段请先找到它联动的 A1 音频片段",
        )
    from app.agent.read_tools import collect_agent_speech_intervals

    intervals, speech_warnings = collect_agent_speech_intervals(ctx)
    if not intervals:
        raise AgentToolError(
            "没有可用的人声区间，无法闪避",
            code="AGENT_NO_SPEECH_INTERVALS",
            hint="确认素材分析里有语音/字幕，或改用 audio_envelope 手动调音量",
            issues=speech_warnings,
        )
    duck_db = float(args.get("duck_db", -12))
    duck_db = max(-30.0, min(-3.0, duck_db))
    margin = max(0, min(1000, int(args.get("margin_ms", 150))))
    fade = max(0, min(1000, int(args.get("fade_ms", 100))))

    start = item.timeline_start_ms
    duration = item_timeline_duration_ms(item)
    spans: list[tuple[int, int]] = []
    for raw_start, raw_end in intervals:
        local_start = max(0, raw_start - start - margin)
        local_end = min(duration, raw_end - start + margin)
        if local_end <= local_start:
            continue
        if spans and local_start <= spans[-1][1] + fade:
            spans[-1] = (spans[-1][0], max(spans[-1][1], local_end))
        else:
            spans.append((local_start, local_end))
    if not spans:
        raise AgentToolError(
            "人声区间与这个音频片段没有交集",
            code="AGENT_NO_SPEECH_INTERVALS",
            hint="确认片段位置和 read_speech_intervals 的区间",
        )

    points: list[tuple[int, float]] = [(0, 0.0)]
    for span_start, span_end in spans:
        ramp_in_at = max(0, span_start - fade)
        span_start = max(ramp_in_at, span_start)
        points.append((ramp_in_at, 0.0))
        points.append((span_start, duck_db))
        points.append((span_end, duck_db))
        ramp_out_at = min(duration, span_end + fade)
        points.append((ramp_out_at, 0.0))
    points.append((duration, 0.0))

    normalized: list[dict[str, Any]] = []
    for at_ms, gain in sorted(points):
        if normalized and at_ms <= normalized[-1]["at_ms"]:
            normalized[-1]["gain_db"] = gain
            continue
        normalized.append({"at_ms": int(at_ms), "gain_db": round(gain, 2)})
    if len(normalized) > 64:
        raise AgentToolError(
            f"人声区间太多，闪避需要 {len(normalized)} 个包络点（上限 64）",
            code="AGENT_AUDIO_ENVELOPE_TOO_COMPLEX",
            hint="先合并过碎的字幕，再对 BGM 做闪避",
        )
    return _execute(
        ctx,
        [
            TransactionOperation(
                op="update_item",
                item_id=item_id,
                payload={"audio_envelope": normalized},
            )
        ],
        tool="duck_audio",
    )


def _import_transcript(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    asset_id = str(args.get("asset_id") or "").strip()
    if not asset_id:
        raise AgentToolError(
            "import_transcript 需要 asset_id",
            code="AGENT_INVALID_ARGUMENT",
        )
    draft = ctx.require_draft()
    result = ctx.editing_service.import_draft_transcript(
        ctx.db,
        ctx.project,
        draft.draft_id,
        asset_id=asset_id,
        force=bool(args.get("force")),
    )
    _announce_draft(ctx, result)
    transcript = result.payload.get("transcript") or {}
    return ok(
        "import_transcript",
        f"导入转录 {transcript.get('id')}，{len(transcript.get('segments') or [])} 个句段",
        {
            "draft_id": draft.draft_id,
            "draft_revision": result.draft_revision,
            "transcript": transcript,
        },
        warnings=list(result.warnings),
        next_hint="调用 generate_subtitles 生成字幕片段",
    )


def _generate_subtitles(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    transcript_id = str(args.get("transcript_id") or "").strip()
    if not transcript_id:
        raise AgentToolError(
            "generate_subtitles 需要 transcript_id",
            code="AGENT_INVALID_ARGUMENT",
        )
    request = GenerateSubtitlesRequest(
        transcript_id=transcript_id,
        track_id=args.get("track_id"),
        max_chars=int(args.get("max_chars") or 18),
        max_cps=float(args.get("max_cps") or 9.0),
        min_duration_ms=int(args.get("min_duration_ms") or 800),
        max_duration_ms=int(args.get("max_duration_ms") or 6000),
        gap_ms=int(args.get("gap_ms") or 80),
        replace=bool(args.get("replace")),
        expected_revision=1,
    )
    draft = ctx.require_draft()
    result = ctx.editing_service.generate_draft_subtitles(
        ctx.project.id, draft.draft_id, request
    )
    _announce_draft(ctx, result)
    created_ids = _item_ids(result.created_items)
    return ok(
        "generate_subtitles",
        f"生成 {len(created_ids)} 条字幕（草稿 r{result.draft_revision}）",
        {
            "draft_id": draft.draft_id,
            "draft_revision": result.draft_revision,
            "transcript_id": transcript_id,
            "created_item_ids": created_ids,
            "deleted_item_ids": list(result.deleted_item_ids),
        },
        warnings=list(result.warnings),
        next_hint="检查字幕轨是否重叠；需要样式时用 update_text_style",
    )


def _update_text_style(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    style_id = str(args.get("style_id") or "").strip()
    if not style_id:
        raise AgentToolError(
            "update_text_style 需要 style_id",
            code="AGENT_INVALID_ARGUMENT",
            hint="先用 read_dependencies 看 style_id",
        )
    request = UpdateTextStyleRequest(
        **{
            key: args[key]
            for key in (
                "name",
                "font",
                "fill",
                "stroke",
                "shadow",
                "background",
                "position",
                "alignment",
                "line_height",
                "max_chars_per_line",
                "safe_area",
                "animation",
            )
            if key in args
        },
        expected_revision=1,
    )
    draft = ctx.require_draft()
    result = ctx.editing_service.update_draft_text_style(
        ctx.project.id, draft.draft_id, style_id, request
    )
    _announce_draft(ctx, result)
    style = result.payload.get("text_style") or {}
    return ok(
        "update_text_style",
        f"修改共享文本样式 {style_id}（草稿 r{result.draft_revision}）",
        {
            "draft_id": draft.draft_id,
            "draft_revision": result.draft_revision,
            "style": style,
        },
    )


def _ensure_draft_baseline(ctx: AgentContext) -> None:
    """Reject out-of-band writes before importing assets or synthesizing TTS.

    Those two paths touch the formal document outside the draft. If the user
    edited it in the meantime, rebasing the draft would silently overwrite
    their change, so stop and let the checkpoint conflict flow handle it.
    """

    draft = ctx.require_draft()
    document = ctx.editing_service.read_document_for_view(ctx.project.id)
    if document is None:
        return
    sequence = next(
        (
            item
            for item in document.sequences
            if item.id == draft.sequence_id
        ),
        None,
    )
    if (
        draft.base_editing_revision != document.meta.revision
        or (
            sequence is not None
            and draft.base_sequence_revision != sequence.revision
        )
    ):
        raise AgentToolError(
            "正式文档在任务期间被修改，草稿基线已过期",
            code="AGENT_DRAFT_CONFLICT",
            hint="先停止本 turn，基于最新版本重试",
            retryable=False,
        )


def _tts(ctx: AgentContext, args: dict[str, Any]) -> dict[str, Any]:
    service = getattr(ctx, "tts_service", None)
    if service is None:
        raise AgentToolError(
            "当前 agent 没有接入 TTS 服务",
            code="AGENT_TTS_NOT_CONFIGURED",
            hint="改用工程里已有的音频素材",
            retryable=False,
        )
    text = str(args.get("text") or "").strip()
    if not text:
        raise AgentToolError("tts 需要 text", code="AGENT_INVALID_ARGUMENT")
    _ensure_draft_baseline(ctx)
    from app.services.tts_service import (
        TTSNotConfiguredError,
        TTSServiceError,
    )

    try:
        result = service.synthesize(
            ctx.db,
            ctx.project,
            text=text,
            voice=args.get("voice"),
            style=args.get("style"),
        )
    except TTSNotConfiguredError as exc:
        raise AgentToolError(
            str(exc),
            code="AGENT_TTS_NOT_CONFIGURED",
            retryable=False,
        ) from exc
    except TTSServiceError as exc:
        raise AgentToolError(
            f"TTS 失败：{exc}",
            code="AGENT_TTS_FAILED",
            hint="检查 TTS 配置或稍后重试",
        ) from exc

    draft = ctx.require_draft()
    ctx.editing_service.rebase_draft_assets(
        ctx.db, ctx.project, draft.draft_id
    )
    asset = next(
        (
            item
            for item in draft.document.assets.items
            if item.source.media_id == result.media_id
        ),
        None,
    )
    if asset is None:
        raise AgentToolError(
            "配音已经生成，但素材还没有同步到工程",
            code="AGENT_ASSET_SYNC_FAILED",
            hint="稍后重试 tts，或让用户手动同步素材",
        )
    start = max(
        0,
        int(args.get("timeline_start_ms") or ctx.playhead_ms or 0),
    )
    duration_ms = int(result.duration_ms)
    asset_duration = asset.analysis.duration_ms or (
        asset.source.probe.duration_ms
        if asset.source.probe is not None
        else None
    )
    if asset_duration:
        duration_ms = min(duration_ms, int(asset_duration))
    payload: dict[str, Any] = {
        "kind": "clip",
        "asset_id": asset.id,
        "timeline_start_ms": start,
        "source_in_ms": 0,
        "source_out_ms": duration_ms,
        "link_audio": False,
    }
    if args.get("track_id"):
        payload["track_id"] = args["track_id"]
    executed = _execute(
        ctx,
        [TransactionOperation(op="add_item", payload=payload)],
        tool="tts",
    )
    data = dict(executed.get("data") or {})
    data.update(
        {
            "media_id": result.media_id,
            "asset_id": asset.id,
            "duration_ms": duration_ms,
            "timeline_start_ms": start,
        }
    )
    executed["data"] = data
    executed["summary"] = (
        f"生成配音 {duration_ms / 1000:.1f}s 并放到 "
        f"{start / 1000:.1f}s"
    )
    return executed


def _import_asset(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    importer = getattr(ctx, "asset_importer", None)
    if importer is None:
        raise AgentToolError(
            "当前 agent 没有接入在线素材库",
            code="AGENT_ASSET_LIBRARY_UNAVAILABLE",
            hint="改用工程里已有的素材",
            retryable=False,
        )
    library_asset_id = str(args.get("library_asset_id") or "").strip()
    if not library_asset_id:
        raise AgentToolError(
            "import_asset 需要 library_asset_id",
            code="AGENT_INVALID_ARGUMENT",
        )
    _ensure_draft_baseline(ctx)
    try:
        imported = importer.import_asset(
            ctx.db,
            ctx.project,
            library_asset_id,
            replace=bool(args.get("replace")),
        )
    except Exception as exc:
        raise AgentToolError(
            f"素材导入失败：{exc}",
            code="AGENT_ASSET_IMPORT_FAILED",
            hint="换一个素材，或先用 search_library 确认 id",
        ) from exc
    draft = ctx.require_draft()
    ctx.editing_service.rebase_draft_assets(
        ctx.db, ctx.project, draft.draft_id
    )
    asset = imported.get("asset") or {}
    warnings = list(imported.get("warnings") or [])
    if imported.get("kind") == "asset" and asset.get("type") == "audio":
        next_hint = (
            "用 asset_id add_item；不要指定 A1 原声轨，"
            "省略 track_id 会自动找空轨/建新轨，或先 add_track 建 A2。"
        )
    elif imported.get("kind") == "asset":
        next_hint = "用 asset_id 添加到对应的叠加/视频轨"
    else:
        next_hint = "该资源已登记到工程，可直接在后续操作里引用"
    return ok(
        "import_asset",
        f"导入 {imported.get('kind')}："
        f"{asset.get('name') or imported.get('library_asset_id')}",
        {
            "draft_id": draft.draft_id,
            "kind": imported.get("kind"),
            "already_imported": imported.get("already_imported"),
            "asset": asset,
            "font": imported.get("font"),
            "effect": imported.get("effect"),
        },
        warnings=warnings,
        next_hint=next_hint,
    )


def _normalize_operation_params(
    name: str, params: dict[str, Any]
) -> dict[str, Any]:
    """Accept the common malformed shapes models produce.

    Models often put ``item_id`` inside ``payload`` or use ``item_a_id`` /
    ``item_b_id`` for transitions. Lift/alias those instead of failing a whole
    transaction and making the model retry.
    """

    normalized = dict(params)
    for alias in ("args", "arguments", "input"):
        candidate = normalized.get(alias)
        if isinstance(candidate, dict):
            merged = dict(candidate)
            for key, value in normalized.items():
                if key not in {"args", "arguments", "input"}:
                    merged.setdefault(key, value)
            normalized = merged
            break
    if name == "add_item" and "kind" not in normalized:
        candidate_kind = normalized.get("item_type") or normalized.get("type")
        if candidate_kind in {"clip", "text", "overlay"}:
            normalized["kind"] = candidate_kind
    if name == "update_item":
        if "start_ms" in normalized and "timeline_start_ms" not in normalized:
            normalized["timeline_start_ms"] = normalized.pop("start_ms")
        normalized.pop("end_ms", None)
    nested = normalized.get("payload")
    if isinstance(nested, dict):
        if name == "update_item":
            if "start_ms" in nested and "timeline_start_ms" not in nested:
                nested["timeline_start_ms"] = nested.pop("start_ms")
            nested.pop("end_ms", None)
        for key in (
            "item_id",
            "effect_id",
            "transition_id",
            "group_id",
            "track_id",
        ):
            if not normalized.get(key) and nested.get(key):
                normalized[key] = nested[key]
    if name == "add_transition":
        nested = normalized.get("payload")
        if "from_item_id" not in normalized:
            if "item_a_id" in normalized:
                normalized["from_item_id"] = normalized["item_a_id"]
            elif isinstance(nested, dict) and "item_a_id" in nested:
                normalized["from_item_id"] = nested["item_a_id"]
        if "to_item_id" not in normalized:
            if "item_b_id" in normalized:
                normalized["to_item_id"] = normalized["item_b_id"]
            elif isinstance(nested, dict) and "item_b_id" in nested:
                normalized["to_item_id"] = nested["item_b_id"]
        if isinstance(nested, dict):
            if "from_item_id" not in nested and "item_a_id" in nested:
                nested["from_item_id"] = nested["item_a_id"]
            if "to_item_id" not in nested and "item_b_id" in nested:
                nested["to_item_id"] = nested["item_b_id"]
    return normalized


def _run_operation(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    name = str(args.get("name") or "").strip()
    spec = operation_registry.get(name)
    if spec is None:
        raise AgentToolError(
            f"未知操作：{name}",
            code="AGENT_OPERATION_NOT_FOUND",
            hint="先用 list_operations / describe_operation",
        )
    params = args.get("params")
    if not isinstance(params, dict):
        params = {}
    params = _normalize_operation_params(name, params)
    if name == "add_text":
        return _add_text(ctx, params)
    if name == "audio_edit":
        return _audio_edit(ctx, params)
    if name == "duck_audio":
        return _duck_audio(ctx, params)
    if name == "import_transcript":
        return _import_transcript(ctx, params)
    if name == "generate_subtitles":
        return _generate_subtitles(ctx, params)
    if name == "update_text_style":
        return _update_text_style(ctx, params)
    if name == "tts":
        return _tts(ctx, params)
    if name == "import_asset":
        return _import_asset(ctx, params)
    if name not in operation_registry.transaction_ops():
        raise AgentToolError(
            f"操作 {name} 暂未接入执行器",
            code="AGENT_OPERATION_UNSUPPORTED",
            retryable=False,
        )
    id_keys = {
        "local_id",
        "item_id",
        "effect_id",
        "transition_id",
        "track_id",
        "group_id",
    }
    # These operations carry track_id inside their payload rather than as the
    # transaction operation's top-level target.
    payload_track_ops = {"add_item", "move_item_to_track", "add_transition"}
    if name in payload_track_ops:
        payload_id_keys = {"track_id"}
    else:
        payload_id_keys = set()
    id_keys_for_payload = id_keys - payload_id_keys
    nested = params.get("payload")
    if isinstance(nested, dict):
        # Accept both the transaction shape (``payload`` nested) and the
        # flat run_operation shape, so a direct ``update_item`` call works.
        payload = dict(nested)
        for key, value in params.items():
            if key not in id_keys_for_payload and key != "payload":
                payload.setdefault(key, value)
    else:
        payload = {
            key: value
            for key, value in params.items()
            if key not in id_keys_for_payload
        }
    operation = TransactionOperation(
        op=name,
        local_id=params.get("local_id"),
        item_id=params.get("item_id"),
        effect_id=params.get("effect_id"),
        transition_id=params.get("transition_id"),
        track_id=params.get("track_id"),
        group_id=params.get("group_id"),
        payload=payload,
    )
    return _execute(ctx, [operation], tool="run_operation")


def _report_stage(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    report = args.get("report") if isinstance(args.get("report"), dict) else args
    summary = str(report.get("summary") or report.get("human_summary") or "")
    return ok(
        "report_stage",
        summary or "阶段完成报告",
        {
            "report": report,
            "stage": str(report.get("stage") or ctx.stage),
            "terminal": True,
        },
        next_hint="由编排层校验并提交 checkpoint",
    )


def build_editor_toolbox(stage: str = "first_cut") -> Toolbox:
    from app.agent.read_tools import register_read_tools

    box = Toolbox()
    register_read_tools(box)
    box.register(
        ToolSpec(
            "execute_operations",
            "原子执行一批时间线操作，返回草稿 revision 和 diff",
            {
                "type": "object",
                "properties": {
                    "operations": {
                        "type": "array",
                        "items": {"type": "object"},
                    }
                },
                "required": ["operations"],
            },
            _execute_operations,
            category="write",
            stage=["first_cut", "fine_cut", "visual", "audio", "subtitles"],
        )
    )
    box.register(
        ToolSpec(
            "add_text",
            "加字幕/标题/叠加文字，或按 item_id 改文字内容和样式",
            {
                "type": "object",
                "properties": {
                    "item_id": {"type": "string"},
                    "content": {"type": "string"},
                    "timeline_start_ms": {"type": "integer"},
                    "duration_ms": {"type": "integer"},
                    "track_id": {"type": "string"},
                    "role": {"type": "string"},
                    "style_id": {"type": "string"},
                    "text_style": {"type": "object"},
                    "beat_id": {"type": "string"},
                },
            },
            _add_text,
            category="write",
            stage=["first_cut", "subtitles"],
        )
    )
    box.register(
        ToolSpec(
            "run_operation",
            "按操作目录执行一个低频操作",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "params": {"type": "object"},
                },
                "required": ["name"],
            },
            _run_operation,
            category="write",
        )
    )
    box.register(
        ToolSpec(
            "report_stage",
            "输出结构化阶段报告，结束当前阶段；提交由系统做",
            {
                "type": "object",
                "properties": {
                    "stage": {"type": "string"},
                    "summary": {"type": "string"},
                    "beats": {"type": "array"},
                    "issues": {"type": "array"},
                    "warnings": {"type": "array"},
                },
            },
            _report_stage,
            category="control",
        )
    )
    if stage in {"visual", "audio"}:
        box.register(
            ToolSpec(
                "import_asset",
                "从在线素材库导入 BGM/音效/滤镜/叠加素材",
                {
                    "type": "object",
                    "properties": {
                        "library_asset_id": {"type": "string"},
                        "replace": {"type": "boolean"},
                    },
                    "required": ["library_asset_id"],
                },
                _import_asset,
                category="write",
                stage=["visual", "audio"],
            )
        )
    if stage == "audio":
        box.register(
            ToolSpec(
                "audio_edit",
                "改音频片段的淡入淡出和音量包络",
                {
                    "type": "object",
                    "properties": {
                        "item_id": {"type": "string"},
                        "fade_in_ms": {"type": "integer"},
                        "fade_out_ms": {"type": "integer"},
                        "gain_db": {"type": "number"},
                        "audio_envelope": {"type": "array"},
                    },
                    "required": ["item_id"],
                },
                _audio_edit,
                category="write",
                stage=["audio"],
            )
        )
        box.register(
            ToolSpec(
                "duck_audio",
                "按人声区间给 BGM/音效自动闪避",
                {
                    "type": "object",
                    "properties": {
                        "item_id": {"type": "string"},
                        "duck_db": {"type": "number"},
                        "margin_ms": {"type": "integer"},
                        "fade_ms": {"type": "integer"},
                    },
                    "required": ["item_id"],
                },
                _duck_audio,
                category="write",
                stage=["audio"],
            )
        )
        box.register(
            ToolSpec(
                "tts",
                "把文字合成为配音素材并放到音频轨",
                {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "voice": {"type": "string"},
                        "style": {"type": "string"},
                        "timeline_start_ms": {"type": "integer"},
                        "track_id": {"type": "string"},
                    },
                    "required": ["text"],
                },
                _tts,
                category="write",
                stage=["audio"],
            )
        )
    if stage in {"subtitles", "visual"}:
        box.register(
            ToolSpec(
                "update_text_style",
                "改共享文本样式（字体、字号、颜色、描边、安全区）",
                {
                    "type": "object",
                    "properties": {
                        "style_id": {"type": "string"},
                        "name": {"type": "string"},
                        "font": {"type": "object"},
                        "fill": {"type": "object"},
                        "stroke": {"type": "object"},
                        "shadow": {"type": "object"},
                        "background": {"type": "object"},
                        "position": {"type": "object"},
                        "alignment": {"type": "string"},
                        "line_height": {"type": "number"},
                        "max_chars_per_line": {"type": "integer"},
                        "safe_area": {"type": "object"},
                        "animation": {"type": "object"},
                    },
                    "required": ["style_id"],
                },
                _update_text_style,
                category="write",
                stage=["subtitles", "visual"],
            )
        )
    if stage == "subtitles":
        box.register(
            ToolSpec(
                "import_transcript",
                "把素材分析的语音句段导入为工程转录",
                {
                    "type": "object",
                    "properties": {
                        "asset_id": {"type": "string"},
                        "force": {"type": "boolean"},
                    },
                    "required": ["asset_id"],
                },
                _import_transcript,
                category="write",
                stage=["subtitles"],
            )
        )
        box.register(
            ToolSpec(
                "generate_subtitles",
                "按转录生成字幕片段",
                {
                    "type": "object",
                    "properties": {
                        "transcript_id": {"type": "string"},
                        "track_id": {"type": "string"},
                        "max_chars": {"type": "integer"},
                        "max_cps": {"type": "number"},
                        "min_duration_ms": {"type": "integer"},
                        "max_duration_ms": {"type": "integer"},
                        "gap_ms": {"type": "integer"},
                        "replace": {"type": "boolean"},
                    },
                    "required": ["transcript_id"],
                },
                _generate_subtitles,
                category="write",
                stage=["subtitles"],
            )
        )
    return box