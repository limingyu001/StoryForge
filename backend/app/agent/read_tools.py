"""Shared read tools for the director and editor agents.

Every tool returns the compact envelope from design section 8.5 and only
exposes ids/times/previews the model needs. Full analysis detail and filesystem
paths never enter the context.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.agent.errors import AgentToolError
from app.agent.stage_validation import validate_first_cut
from app.agent.tools import AgentContext, ToolSpec, Toolbox, ok
from app.editing.gaps import DEFAULT_COVERAGE_RATIO
from app.editing.projection import build_brief, build_timeline_page
from app.editing.schema import (
    EditingAsset,
    EditingItem,
    Storyboard,
    item_timeline_duration_ms,
    item_timeline_end_ms,
    sequence_duration_ms,
)
from app.editing.text_layout import (
    absolute_position_pct,
    effective_text_style,
)
from app.editing.validation import collect_warnings, validate_document
from app.models.analysis import AnalysisDocument, AnalysisRun
from app.services.analysis_window import build_asset_card, slice_analysis_window

_DEFAULT_CARD_CHARS = 200


def _dump(value) -> dict[str, Any]:
    if value is None:
        return {}
    return value.model_dump(mode="json")


def _asset_duration(asset: EditingAsset) -> int | None:
    if asset.analysis.duration_ms is not None:
        return asset.analysis.duration_ms
    if asset.source.probe is not None:
        return asset.source.probe.duration_ms
    return None


def _asset_map(ctx: AgentContext) -> dict[str, EditingAsset]:
    return {asset.id: asset for asset in ctx.current_document().assets.items}


def _active_run(ctx: AgentContext, asset: EditingAsset) -> AnalysisRun | None:
    if asset.analysis.run_id:
        run = ctx.db.get(AnalysisRun, asset.analysis.run_id)
        if run is not None and run.project_id == ctx.project.id:
            return run
    if asset.source.media_id:
        return ctx.db.scalar(
            select(AnalysisRun)
            .where(
                AnalysisRun.project_id == ctx.project.id,
                AnalysisRun.media_id == asset.source.media_id,
                AnalysisRun.is_active.is_(True),
            )
            .limit(1)
        )
    return None


def _analysis_payload(
    ctx: AgentContext, asset: EditingAsset, kind: str
) -> dict[str, Any] | None:
    run = _active_run(ctx, asset)
    if run is None:
        return None
    payload = None
    if ctx.analysis_service is not None:
        try:
            payload = ctx.analysis_service.get_document_payload(
                ctx.db, run.id, kind
            )
        except Exception:
            payload = None
    if isinstance(payload, dict):
        return payload
    from app.models.analysis import AnalysisDocument

    row = ctx.db.scalar(
        select(AnalysisDocument).where(
            AnalysisDocument.run_id == run.id,
            AnalysisDocument.kind == kind,
        )
    )
    return row.payload if row is not None and isinstance(row.payload, dict) else None


def _batch_analysis_payloads(
    ctx: AgentContext, assets: list[EditingAsset], kind: str
) -> dict[str, dict[str, Any] | None]:
    """Resolve active runs and analysis payloads for many assets with 2 queries."""
    explicit_ids = {
        asset.analysis.run_id
        for asset in assets
        if asset.analysis.run_id
    }
    runs_by_id: dict[str, AnalysisRun] = {}
    if explicit_ids:
        runs_by_id = {
            run.id: run
            for run in ctx.db.scalars(
                select(AnalysisRun).where(
                    AnalysisRun.id.in_(explicit_ids)
                )
            ).all()
            if run.project_id == ctx.project.id
        }

    media_ids = {
        asset.source.media_id
        for asset in assets
        if asset.source.media_id
        and asset.analysis.run_id not in runs_by_id
    }
    runs_by_media: dict[str, AnalysisRun] = {}
    if media_ids:
        rows = ctx.db.scalars(
            select(AnalysisRun)
            .where(
                AnalysisRun.project_id == ctx.project.id,
                AnalysisRun.media_id.in_(media_ids),
                AnalysisRun.is_active.is_(True),
            )
            .order_by(AnalysisRun.created_at.desc())
        ).all()
        for run in rows:
            runs_by_media.setdefault(run.media_id, run)

    resolved: dict[str, AnalysisRun] = {}
    for asset in assets:
        run = runs_by_id.get(asset.analysis.run_id or "")
        if run is None and asset.source.media_id:
            run = runs_by_media.get(asset.source.media_id)
        if run is not None:
            resolved[asset.id] = run

    payload_by_run: dict[str, dict[str, Any]] = {}
    run_ids = {run.id for run in resolved.values()}
    if run_ids:
        for row in ctx.db.scalars(
            select(AnalysisDocument).where(
                AnalysisDocument.run_id.in_(run_ids),
                AnalysisDocument.kind == kind,
            )
        ).all():
            if isinstance(row.payload, dict):
                payload_by_run[row.run_id] = row.payload
    return {
        asset.id: (
            payload_by_run.get(resolved[asset.id].id)
            if asset.id in resolved
            else None
        )
        for asset in assets
    }


def _current_storyboard(ctx: AgentContext) -> Storyboard | None:
    document = ctx.current_document()
    sequence = ctx.current_sequence()
    if sequence is not None and sequence.storyboard_ref is not None:
        for storyboard in document.storyboards:
            if storyboard.id == sequence.storyboard_ref.id:
                return storyboard
    return document.storyboards[0] if document.storyboards else None


def _reconcile(ctx: AgentContext) -> dict[str, Any]:
    sequence = ctx.current_sequence()
    storyboard = _current_storyboard(ctx)
    if sequence is None:
        raise AgentToolError("工程缺少序列", code="AGENT_NO_SEQUENCE")
    if storyboard is None:
        raise AgentToolError(
            "当前没有故事板",
            code="AGENT_STORYBOARD_NOT_FOUND",
            hint="先让导演产出 storyboard",
            retryable=True,
        )
    if storyboard.mode == "beats":
        result = ctx.editing_service._reconcile_beats(sequence, storyboard)
    else:
        result = ctx.editing_service._reconcile_shots(sequence, storyboard)
    result = dict(result)
    result["total_duration_ms"] = sequence_duration_ms(sequence)
    result["target_range_ms"] = list(storyboard.duration_range_ms)
    video_end = max(
        (
            item_timeline_end_ms(item)
            for track in sequence.tracks
            if track.type == "video"
            for item in track.items
            if item.kind == "clip" and item.enabled
        ),
        default=0,
    )
    target = int(storyboard.target_duration_ms or 0)
    result["video_end_ms"] = video_end
    result["target_duration_ms"] = target
    result["video_coverage_ok"] = (
        target <= 0 or video_end >= target * 0.9
    )
    return result


def _window_lines(page) -> list[str]:
    lines: list[str] = []
    for track in page.tracks:
        for item in track.items:
            lines.append(_item_line(track, item))
    return lines


def _item_line(track, item) -> str:
    start = item.start_ms / 1000
    end = item.end_ms / 1000
    label = f"{item.id} {track.name} {start:.1f}-{end:.1f}s"
    if item.kind == "clip":
        source = ""
        if item.source_in_ms is not None and item.source_out_ms is not None:
            source = (
                f" 源 {item.source_in_ms / 1000:.1f}-"
                f"{item.source_out_ms / 1000:.1f}s"
            )
        return f"{label} clip {item.asset_id}{source}"
    if item.kind == "text":
        return f"{label} text {item.text_preview or ''!r}"
    return f"{label} overlay {item.asset_id}"


# --- Handlers -------------------------------------------------------------


def _get_project_brief(ctx: AgentContext, args: dict[str, Any]) -> dict[str, Any]:
    document = ctx.current_document()
    try:
        brief = build_brief(document, ctx.editing_service.storage)
    except ValueError as exc:
        raise AgentToolError(str(exc), code="AGENT_NO_SEQUENCE") from exc
    if ctx.draft is not None:
        brief.draft_revision = ctx.draft.draft_revision
    return ok(
        "get_project_brief",
        f"{brief.project_name}，{len(brief.tracks)} 条轨道",
        {"brief": brief.model_dump(mode="json")},
    )


def _list_assets(ctx: AgentContext, args: dict[str, Any]) -> dict[str, Any]:
    document = ctx.current_document()
    limit = min(int(args.get("limit") or 80), 100)
    type_filter = args.get("type")
    rows = []
    for asset in document.assets.items:
        if type_filter and asset.type != type_filter:
            continue
        rows.append(
            {
                "asset_id": asset.id,
                "name": asset.name,
                "type": asset.type,
                "duration_ms": _asset_duration(asset),
                "analysis_status": asset.analysis.status,
                "tags": list(asset.tags),
                "flag": asset.flag,
            }
        )
    omitted = max(0, len(rows) - limit)
    return ok(
        "list_assets",
        f"{len(rows)} 个素材" + (f"，另有 {omitted} 个未展开" if omitted else ""),
        {"assets": rows[:limit], "total": len(rows), "omitted": omitted},
    )


def _get_asset_cards(ctx: AgentContext, args: dict[str, Any]) -> dict[str, Any]:
    document = ctx.current_document()
    asset_map = _asset_map(ctx)
    raw_ids = args.get("asset_ids") or args.get("ids")
    if isinstance(raw_ids, str):
        raw_ids = [part.strip() for part in raw_ids.split(",") if part.strip()]
    selected: list[EditingAsset]
    if raw_ids:
        missing = [asset_id for asset_id in raw_ids if asset_id not in asset_map]
        if missing:
            raise AgentToolError(
                f"素材不存在：{missing[0]}",
                code="AGENT_ASSET_NOT_FOUND",
                hint="先用 list_assets 确认素材 id",
            )
        selected = [asset_map[asset_id] for asset_id in raw_ids]
    else:
        selected = list(document.assets.items)
    max_chars = int(args.get("max_chars") or _DEFAULT_CARD_CHARS)
    limit = 50
    window = selected[:limit]
    payloads: dict[str, dict[str, Any] | None] | None
    try:
        payloads = _batch_analysis_payloads(ctx, window, "overall")
    except Exception:
        # Keep the old per-asset failure reporting if the batch query fails.
        payloads = None
    cards = []
    failures = []
    for asset in window:
        overall = None
        if payloads is not None:
            overall = payloads.get(asset.id)
        else:
            try:
                overall = _analysis_payload(ctx, asset, "overall")
            except Exception as exc:  # analysis is optional for audio/image
                failures.append(f"{asset.id}: {exc}")
        card = build_asset_card(asset, overall, max_chars=max_chars)
        if overall is not None:
            card.analysis_status = "ready"
        cards.append(card.model_dump(mode="json"))
    omitted = max(0, len(selected) - limit)
    return ok(
        "get_asset_cards",
        f"{len(cards)} 张素材卡"
        + (f"，另有 {omitted} 个未展开" if omitted else ""),
        {"cards": cards, "total": len(selected), "omitted": omitted},
        warnings=failures,
        next_hint="需要精确时间点时对候选素材用 probe_asset",
    )


def _search_material(ctx: AgentContext, args: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query") or "").strip()
    if not query:
        raise AgentToolError("query 不能为空", code="AGENT_INVALID_ARGUMENT")
    asset_id = args.get("asset_id")
    media_id = None
    if asset_id:
        asset = _asset_map(ctx).get(asset_id)
        if asset is None:
            raise AgentToolError("素材不存在", code="AGENT_ASSET_NOT_FOUND")
        media_id = asset.source.media_id
    kinds = args.get("kinds")
    if isinstance(kinds, str):
        kinds = [part.strip() for part in kinds.split(",") if part.strip()]
    try:
        results = ctx.retrieval_service.search(
            ctx.db,
            project_id=ctx.project.id,
            query=query,
            media_id=media_id,
            kinds=kinds if isinstance(kinds, list) else None,
            start_ms=args.get("start_ms"),
            end_ms=args.get("end_ms"),
            top_k=int(args.get("top_k") or 8),
        )
    except Exception as exc:
        raise AgentToolError(
            "语义检索不可用（向量索引或 embedding 服务未就绪）",
            code="AGENT_SEARCH_UNAVAILABLE",
            hint="可以改用 list_assets + probe_asset 选段",
            retryable=True,
            details={"reason": str(exc)[:200]},
        ) from exc
    compact = [
        {
            key: item.get(key)
            for key in (
                "media_id",
                "media_file_name",
                "kind",
                "ref",
                "span",
                "score",
                "text",
            )
        }
        for item in results
    ]
    return ok(
        "search_material",
        f"找到 {len(compact)} 条与“{query}”相关的片段",
        {"results": compact},
    )


def _probe_asset(ctx: AgentContext, args: dict[str, Any]) -> dict[str, Any]:
    if ctx.stage == "subtitles":
        raise AgentToolError(
            "字幕阶段不要用 probe_asset 找台词；它只返回分析窗口，"
            "不会生成字幕。",
            code="AGENT_PROBE_NOT_FOR_SUBTITLES",
            hint=(
                "先 read_dependencies 看现有字幕与文本样式："
                "需要自动生成口播字幕时在 subtitles 阶段触发系统时间线字幕生成"
                "（对最终时间线音频做 VAD/ASR）；否则根据现有字幕调整，"
                "或用 add_text / update_item / delete_item 手动增删文本。"
                "没有可识别语音时直接 add_text 写文案或 report_stage，"
                "不要重复 probe_asset。"
            ),
            retryable=True,
        )
    asset_id = str(args.get("asset_id") or "")
    asset = _asset_map(ctx).get(asset_id)
    if asset is None:
        raise AgentToolError("素材不存在", code="AGENT_ASSET_NOT_FOUND")
    if asset.type != "video":
        return ok(
            "probe_asset",
            f"{asset.name} 是 {asset.type} 素材，没有内容分析",
            {"asset_id": asset.id, "duration_ms": _asset_duration(asset)},
        )
    payload = _analysis_payload(ctx, asset, "detail")
    if payload is None:
        raise AgentToolError(
            "该素材还没有可用的分析详情",
            code="AGENT_ANALYSIS_NOT_READY",
            hint="改用 list_assets 查看 analysis_status，或换一个 ready 的素材",
            retryable=True,
        )
    run = _active_run(ctx, asset)
    kinds = args.get("kinds")
    if isinstance(kinds, str):
        kinds = {part.strip() for part in kinds.split(",") if part.strip()}
    elif isinstance(kinds, list):
        kinds = set(kinds)
    else:
        kinds = None
    duration_ms = _asset_duration(asset)
    probe_key = (
        asset.id,
        int(args.get("start_ms") or 0),
        int(args.get("end_ms") or duration_ms or 0),
        tuple(sorted(kinds or ())),
        int(args.get("max_frames") or 8),
    )
    probed_windows = ctx.summary.setdefault("probed_asset_windows", set())
    duplicate = probe_key in probed_windows
    probed_windows.add(probe_key)
    window = slice_analysis_window(
        asset.id,
        run.id if run is not None else "",
        payload,
        start_ms=args.get("start_ms"),
        end_ms=args.get("end_ms"),
        kinds=kinds,
        max_frames=int(args.get("max_frames") or 8),
        duration_ms=duration_ms,
    )
    ctx.summary.setdefault("probed_asset_ids", set()).add(asset.id)
    warnings = ["内容已截断"] if window.truncated else []
    next_hint = None
    if duplicate:
        warnings.append("该素材窗口已经探测过，本次结果与之前相同")
        next_hint = (
            "重复探测：这个素材窗口的结果已经返回过，读取不会改变任何时间线。"
            "不要再次调用 probe_asset；直接编辑，或调用 report_stage 结束阶段。"
        )
    elif ctx.stage == "fine_cut":
        next_hint = (
            "精剪可以用 probe_asset 核实需要调整的切点；同一素材窗口已有结果"
            "时直接复用。信息已足够时继续编辑，确实没有可改进项则 report_stage。"
        )
    return ok(
        "probe_asset",
        f"{asset.name} 在窗口内有 {len(window.scenes)} 个场景、"
        f"{len(window.moments)} 个关键瞬间、{len(window.utterances)} 句台词",
        window.model_dump(mode="json"),
        warnings=warnings or None,
        next_hint=next_hint,
    )


def _frame_info(ctx: AgentContext) -> dict[str, Any]:
    """Frame size + explicit transform units for the model.

    ``item.transform.x/y`` are pixels on the composition canvas, not a
    normalized ratio. Models that assume -0.1 means "up 10%" otherwise move
    the item by a fraction of a pixel. Always return the real frame and
    ready-to-use examples.
    """

    sequence = ctx.current_sequence()
    fmt = getattr(sequence, "format", None)
    width = int(getattr(fmt, "width", 1920) or 1920)
    height = int(getattr(fmt, "height", 1080) or 1080)
    fps = int(getattr(fmt, "fps", 30) or 30)
    return {
        "width_px": width,
        "height_px": height,
        "fps": fps,
        "transform_units": "px",
        "transform_origin": "画面中心；正 x 向右，正 y 向下",
        "text_position_units": "percent",
        "text_position_note": (
            "文字绝对位置用 position={x_pct,y_pct}（0–100）；"
            "transform_pct 是相对画面中心的偏移，不是绝对位置"
        ),
        "examples": {
            "move_up_10pct": {"y": -round(height * 0.1)},
            "move_down_10pct": {"y": round(height * 0.1)},
            "move_right_5pct": {"x": round(width * 0.05)},
            "percentage_aliases": {"y_pct": -10, "x_pct": 5},
            "ratio_aliases": {"y_ratio": -0.1, "x_ratio": 0.05},
            "text_title_top": {"position": {"x_pct": 50, "y_pct": 15}},
            "text_subtitle_bottom": {
                "position": {"x_pct": 50, "y_pct": 82}
            },
        },
    }


def _transform_percent(ctx: AgentContext, item) -> dict[str, float] | None:
    transform = getattr(item, "transform", None)
    if transform is None:
        return None
    frame = _frame_info(ctx)
    width = int(frame["width_px"])
    height = int(frame["height_px"])
    return {
        "x_pct": round(float(transform.x) / width * 100, 2),
        "y_pct": round(float(transform.y) / height * 100, 2),
    }


def _item_asset_info(ctx: AgentContext, item) -> dict[str, Any] | None:
    if item.kind != "clip":
        return None
    source = getattr(item, "source", None)
    asset_id = getattr(source, "asset_id", None) or getattr(
        item, "asset_id", None
    )
    if not isinstance(asset_id, str):
        return None
    asset = _asset_map(ctx).get(asset_id)
    if asset is None:
        return None
    return {
        "asset_id": asset.id,
        "name": asset.name,
        "duration_ms": _asset_duration(asset),
    }


def _text_position_info(ctx: AgentContext, item) -> dict[str, Any] | None:
    """Absolute text anchor, distinct from ``transform_pct`` offsets."""

    if item.kind != "text":
        return None
    frame = _frame_info(ctx)
    x_pct, y_pct = absolute_position_pct(
        item.transform,
        int(frame["width_px"]),
        int(frame["height_px"]),
    )
    style = effective_text_style(ctx.current_document(), item)
    return {
        "x_pct": round(x_pct, 2),
        "y_pct": round(y_pct, 2),
        "anchor": getattr(
            getattr(style, "position", None), "anchor", "center"
        ),
        "note": (
            "绝对锚点（基础值，未计关键帧/动画）；"
            "改文字位置用 update_item 的 position，"
            "不是 text_style.position"
        ),
    }


def _read_timeline_summary(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    sequence = ctx.current_sequence()
    if sequence is None:
        raise AgentToolError("工程缺少序列", code="AGENT_NO_SEQUENCE")
    tracks = []
    item_count = 0
    for track in sequence.tracks:
        tracks.append(
            {
                "track_id": track.id,
                "name": track.name,
                "type": track.type,
                "items": len(track.items),
                "locked": track.state.locked,
            }
        )
        item_count += len(track.items)
    storyboard_summary = None
    storyboard = _current_storyboard(ctx)
    if storyboard is not None:
        try:
            storyboard_summary = _reconcile(ctx)
        except AgentToolError:
            storyboard_summary = None
    page = build_timeline_page(sequence, page_size=20)
    return ok(
        "read_timeline_summary",
        f"总时长 {sequence_duration_ms(sequence) / 1000:.1f}s，"
        f"{item_count} 个片段，{len(sequence.tracks)} 条轨道",
        {
            "sequence_id": sequence.id,
            "sequence_revision": sequence.revision,
            "frame": _frame_info(ctx),
            "total_duration_ms": sequence_duration_ms(sequence),
            "tracks": tracks,
            "item_count": item_count,
            "visible_items": [line for line in _window_lines(page)],
            "storyboard": storyboard_summary,
        },
    )


def _read_window(ctx: AgentContext, args: dict[str, Any]) -> dict[str, Any]:
    sequence = ctx.current_sequence()
    if sequence is None:
        raise AgentToolError("工程缺少序列", code="AGENT_NO_SEQUENCE")
    track_types = args.get("track_types")
    if isinstance(track_types, str):
        track_types = {part.strip() for part in track_types.split(",") if part.strip()}
    kinds = args.get("kinds")
    if isinstance(kinds, str):
        kinds = {part.strip() for part in kinds.split(",") if part.strip()}
    page = build_timeline_page(
        sequence,
        start_ms=args.get("start_ms"),
        end_ms=args.get("end_ms"),
        track_types=track_types if isinstance(track_types, set) else None,
        kinds=kinds if isinstance(kinds, set) else None,
        page=int(args.get("page") or 1),
        page_size=int(
            args.get("page_size")
            or ctx.summary.get("timeline_page_size")
            or 80
        ),
    )
    lines = _window_lines(page)
    return ok(
        "read_window",
        f"{args.get('start_ms', 0)}-{args.get('end_ms', 'end')}ms 内有 "
        f"{page.total} 个片段",
        {
            "sequence_id": sequence.id,
            "frame": _frame_info(ctx),
            "page": page.page,
            "total": page.total,
            "has_more": page.has_more,
            "lines": lines,
            "items": [
                {
                    **item.model_dump(mode="json"),
                    **(
                        {"asset": info}
                        if (info := _item_asset_info(ctx, item)) is not None
                        else {}
                    ),
                }
                for track in page.tracks
                for item in track.items
            ],
        },
    )


def _find_items(ctx: AgentContext, args: dict[str, Any]) -> dict[str, Any]:
    document = ctx.current_document()
    asset_id = args.get("asset_id")
    beat_id = args.get("beat_id")
    kinds = args.get("kinds")
    if isinstance(kinds, str):
        kinds = {part.strip() for part in kinds.split(",") if part.strip()}
    track_types = args.get("track_types")
    if isinstance(track_types, str):
        track_types = {part.strip() for part in track_types.split(",") if part.strip()}
    text_query = str(args.get("text_query") or "").strip().lower()
    start_ms = args.get("start_ms")
    end_ms = args.get("end_ms")
    limit = min(int(args.get("limit") or 50), 50)
    matches = []
    for sequence in document.sequences:
        for track in sequence.tracks:
            if track_types and track.type not in track_types:
                continue
            for item in track.items:
                if kinds and item.kind not in kinds:
                    continue
                item_start = item.timeline_start_ms
                item_end = item_start + item_timeline_duration_ms(item)
                if start_ms is not None and item_end <= start_ms:
                    continue
                if end_ms is not None and item_start >= end_ms:
                    continue
                if asset_id:
                    item_asset = None
                    if item.kind == "clip":
                        item_asset = item.source.asset_id
                    elif item.kind == "overlay":
                        item_asset = item.asset_id
                    if item_asset != asset_id:
                        continue
                if beat_id and getattr(item, "beat_id", None) != beat_id:
                    continue
                if text_query and item.kind == "text":
                    if text_query not in item.text.content.lower():
                        continue
                elif text_query and item.kind != "text":
                    continue
                matches.append(
                    {
                        "item_id": item.id,
                        "kind": item.kind,
                        "track_id": track.id,
                        "track_type": track.type,
                        "start_ms": item_start,
                        "end_ms": item_end,
                        "asset_id": (
                            item.source.asset_id
                            if item.kind == "clip"
                            else getattr(item, "asset_id", None)
                        ),
                        "beat_id": getattr(item, "beat_id", None),
                        "text_preview": (
                            item.text.content[:120] if item.kind == "text" else None
                        ),
                    }
                )
    return ok(
        "find_items",
        f"找到 {len(matches)} 个片段",
        {"items": matches[:limit], "total": len(matches)},
    )


def _read_selection(ctx: AgentContext, args: dict[str, Any]) -> dict[str, Any]:
    document = ctx.current_document()
    item_ids = list((ctx.selection or {}).get("item_ids") or [])
    found = []
    index = {
        item.id: item
        for sequence in document.sequences
        for track in sequence.tracks
        for item in track.items
    }
    for item_id in item_ids:
        item = index.get(item_id)
        if item is not None:
            entry = _item_read(item)
            asset_info = _item_asset_info(ctx, item)
            if asset_info is not None:
                entry["asset"] = asset_info
            position = _text_position_info(ctx, item)
            if position is not None:
                entry["text_position_pct"] = position
            found.append(entry)
    return ok(
        "read_selection",
        f"选中 {len(found)} 个片段，播放头 {ctx.playhead_ms or 0}ms",
        {
            "item_ids": item_ids,
            "items": found,
            "time_range": (ctx.selection or {}).get("time_range"),
            "playhead_ms": ctx.playhead_ms,
            "asset_ids": (ctx.selection or {}).get("asset_ids") or [],
        },
    )


def _item_read(item: EditingItem) -> dict[str, Any]:
    data = item.model_dump(mode="json")
    return {
        "item_id": item.id,
        "kind": item.kind,
        "timeline_start_ms": item.timeline_start_ms,
        "duration_ms": item_timeline_duration_ms(item),
        "beat_id": getattr(item, "beat_id", None),
        "shot_id": getattr(item, "shot_id", None),
        "asset_id": (
            item.source.asset_id
            if item.kind == "clip"
            else getattr(item, "asset_id", None)
        ),
        "source": (
            data.get("source") if item.kind == "clip" else None
        ),
        "speed": getattr(item, "speed", None),
        "text": data.get("text") if item.kind == "text" else None,
        "art_text": data.get("art_text") if item.kind == "overlay" else None,
        "fit": getattr(item, "fit", None),
        "blend_mode": getattr(item, "blend_mode", None),
        "transform": data.get("transform"),
        "effects": [
            {"effect_id": effect.id, "type": effect.type}
            for effect in getattr(item, "effects", [])
        ],
        "linked_group_id": getattr(item, "linked_group_id", None),
        "created_by": getattr(item.provenance, "created_by", None),
        "updated_by": getattr(item.provenance, "updated_by", None),
        "enabled": getattr(item, "enabled", True),
    }


def _read_item(ctx: AgentContext, args: dict[str, Any]) -> dict[str, Any]:
    item_id = str(args.get("item_id") or "")
    if not item_id:
        raise AgentToolError("item_id 不能为空", code="AGENT_INVALID_ARGUMENT")
    for sequence in ctx.current_document().sequences:
        for track in sequence.tracks:
            for item in track.items:
                if item.id == item_id:
                    data = _item_read(item)
                    data["frame"] = _frame_info(ctx)
                    data["transform_pct"] = _transform_percent(ctx, item)
                    asset_info = _item_asset_info(ctx, item)
                    if asset_info is not None:
                        data["asset"] = asset_info
                    position = _text_position_info(ctx, item)
                    if position is not None:
                        data["text_position_pct"] = position
                    return ok(
                        "read_item",
                        f"{item.kind} {item.id}",
                        {"item": data, "track_id": track.id},
                    )
    raise AgentToolError(
        f"片段不存在：{item_id}",
        code="AGENT_ITEM_NOT_FOUND",
        hint="先用 read_window / find_items 确认 id",
    )


def _read_storyboard(ctx: AgentContext, args: dict[str, Any]) -> dict[str, Any]:
    artifact_id = args.get("artifact_id")
    if artifact_id:
        artifact = ctx.store.get_artifact(
            ctx.db, ctx.project.id, str(artifact_id)
        )
        return ok(
            "read_storyboard",
            f"产物 {artifact.kind}（{artifact.status}）",
            {"artifact": ctx.store.artifact_read(artifact)},
        )
    storyboard_id = args.get("storyboard_id")
    storyboard = None
    if storyboard_id:
        storyboard = next(
            (
                item
                for item in ctx.current_document().storyboards
                if item.id == storyboard_id
            ),
            None,
        )
    else:
        storyboard = _current_storyboard(ctx)
    if storyboard is None:
        # ShotsList and instruction turns have no storyboard object; return the
        # current artifact instead so the editor can re-read its contract.
        try:
            import json

            state = json.loads(ctx.session.session_state_json or "{}")
        except (TypeError, ValueError):
            state = {}
        current_id = (
            state.get("current_artifact_id")
            if isinstance(state, dict)
            else None
        )
        if current_id:
            try:
                artifact = ctx.store.get_artifact(
                    ctx.db, ctx.project.id, str(current_id)
                )
                return ok(
                    "read_storyboard",
                    f"当前产物 {artifact.kind}（{artifact.status}）",
                    {"artifact": ctx.store.artifact_read(artifact)},
                )
            except Exception:
                pass
        raise AgentToolError(
            "当前没有故事板",
            code="AGENT_STORYBOARD_NOT_FOUND",
            retryable=True,
        )
    return ok(
        "read_storyboard",
        f"{storyboard.name}（{storyboard.mode}，{storyboard.status}）",
        {"storyboard": _dump(storyboard)},
    )


def _analyze_timeline_gaps(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    from app.editing.gaps import analyze_gaps

    sequence = ctx.current_sequence()
    if sequence is None:
        raise AgentToolError("工程缺少序列", code="AGENT_NO_SEQUENCE")
    raw_types = args.get("track_types") or ["video"]
    if isinstance(raw_types, str):
        raw_types = [
            part.strip() for part in raw_types.split(",") if part.strip()
        ]
    track_types = [
        str(value)
        for value in raw_types
        if str(value) in {"video", "audio", "subtitle", "overlay"}
    ] or ["video"]
    min_gap_ms = max(0, int(args.get("min_gap_ms") or 100))
    storyboard = _current_storyboard(ctx)
    default_target = (
        int(storyboard.target_duration_ms or 0)
        if storyboard is not None
        else 0
    )
    if default_target <= 0:
        default_target = sequence_duration_ms(sequence)
    target_ms = int(args.get("target_duration_ms") or default_target)

    analyses: dict[str, Any] = {}
    for track_type in track_types:
        intervals = [
            (item.timeline_start_ms, item_timeline_end_ms(item))
            for track in sequence.tracks
            if track.type == track_type
            for item in track.items
            if item.enabled
        ]
        analyses[track_type] = analyze_gaps(
            intervals,
            target_ms=target_ms,
            min_gap_ms=min_gap_ms,
        )

    video = analyses.get("video")
    tail_gap_ms = 0
    minimum_end_ms = 0
    shortfall_ms = 0
    blocking_gaps: list[dict[str, Any]] = []
    video_coverage_ok: bool | None = None
    if video is not None:
        gaps = video["gaps"]
        blocking_gaps = [
            gap
            for gap in gaps
            if gap.get("kind") in {"lead", "internal"}
        ]
        tail_gap_ms = sum(
            int(gap.get("duration_ms") or 0)
            for gap in gaps
            if gap.get("kind") == "tail"
        )
        # The first-cut gate accepts 90% coverage.  Report the actual gate
        # and the remaining distance to it; reporting the full tail up to the
        # ideal target made models chase a value that could violate a beat's
        # hard duration cap.
        minimum_end_ms = int(
            target_ms * DEFAULT_COVERAGE_RATIO + 0.999999
        )
        shortfall_ms = max(
            0, minimum_end_ms - int(video["covered_end_ms"])
        )
        video_coverage_ok = bool(video["coverage_ok"])
        if video_coverage_ok:
            summary = (
                f"V1 覆盖到 {video['covered_end_ms'] / 1000:.1f}s，"
                f"已达到最低要求 {minimum_end_ms / 1000:.1f}s，"
                "无阻断性空洞"
            )
            if tail_gap_ms > 0:
                summary += (
                    f"；尾部余量 {tail_gap_ms / 1000:.1f}s 不阻断粗剪"
                )
            next_hint = (
                "视频覆盖和内部连续性已满足粗剪硬要求。"
                "尾部余量不阻断，不要仅为消除余量或追求精确目标时长"
                "继续改出入点；接下来 validate_timeline，若 issues 为空"
                "立即调用 report_stage。"
            )
        else:
            reasons: list[str] = []
            if shortfall_ms > 0:
                reasons.append(
                    f"距最低要求 {minimum_end_ms / 1000:.1f}s "
                    f"还差 {shortfall_ms / 1000:.1f}s"
                )
            if blocking_gaps:
                blocked_ms = sum(
                    int(gap.get("duration_ms") or 0)
                    for gap in blocking_gaps
                )
                reasons.append(
                    f"有 {len(blocking_gaps)} 段开头/内部空洞，"
                    f"共 {blocked_ms / 1000:.1f}s"
                )
            summary = (
                f"V1 覆盖到 {video['covered_end_ms'] / 1000:.1f}s，"
                f"未达到最低要求 {minimum_end_ms / 1000:.1f}s："
                + "；".join(reasons)
            )
            if shortfall_ms > 0 and not blocking_gaps:
                next_hint = (
                    f"覆盖只差 {shortfall_ms}ms。若通过延长末尾片段补足，"
                    "保持 source_in_ms 不变，把 source_out_ms 在当前值上"
                    f"增加约 {shortfall_ms}ms（不可超过 asset.duration_ms），"
                    "并确认该 beat 的新时长仍在硬范围内。"
                    "不要把 source_out_ms 直接写成故事板目标时长。"
                )
            else:
                next_hint = (
                    "先补齐开头/内部空洞，并确保 V1 覆盖达到最低要求；"
                    "不要用 BGM 撑时长，也不要只在两个越界值之间来回改。"
                )
    else:
        summary = f"{len(track_types)} 条轨道的空洞分析"
        next_hint = None
    return ok(
        "analyze_timeline_gaps",
        summary,
        {
            "frame": _frame_info(ctx),
            "target_duration_ms": target_ms,
            "coverage_ratio": DEFAULT_COVERAGE_RATIO,
            "minimum_end_ms": minimum_end_ms,
            "shortfall_ms": shortfall_ms,
            "tail_gap_ms": tail_gap_ms,
            "blocking_gaps": blocking_gaps,
            "min_gap_ms": min_gap_ms,
            "tracks": analyses,
            "video_coverage_ok": video_coverage_ok,
            "video_gaps": video["gaps"] if video is not None else [],
        },
        next_hint=next_hint,
    )


def _reconcile_storyboard(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    result = _reconcile(ctx)
    storyboard = _current_storyboard(ctx)
    validation: dict[str, Any] = {"issues": [], "warnings": []}
    if ctx.stage == "first_cut" and storyboard is not None:
        validation = validate_first_cut(ctx, storyboard.id)
        if validation.get("reconcile"):
            result = dict(validation["reconcile"])
    beats = result.get("beats") or []
    landed = sum(
        1
        for beat in beats
        if not beat.get("missing") and beat.get("status") != "missing"
    )
    deviations = sum(
        1 for beat in beats if beat.get("status") == "deviation"
    )
    summary = (
        f"{landed}/{len(beats)} 个 beat 已落地，"
        f"总时长 {result.get('total_duration_ms', 0) / 1000:.1f}s"
    )
    if deviations:
        summary += f"，{deviations} 个 beat 时长超出硬范围"
    if not result.get("video_coverage_ok", True):
        summary += (
            f"；但 V1 只到 "
            f"{result.get('video_end_ms', 0) / 1000:.1f}s，"
            f"目标 {result.get('target_duration_ms', 0) / 1000:.1f}s，"
            "不要用 BGM 补时长"
        )
    issues = list(validation.get("issues") or [])
    if ctx.stage == "first_cut" and storyboard is not None:
        if issues:
            summary += "；S1 硬性校验未通过：" + "；".join(issues[:3])
        else:
            summary += "；S1 硬性校验通过，下一步调用 report_stage"
    result = dict(result)
    result["issues"] = issues
    result["warnings"] = list(validation.get("warnings") or [])
    return ok(
        "reconcile_storyboard",
        summary,
        result,
        next_hint=(
            "按 issues 修正硬性约束；如果 issues 为空，立即 report_stage，"
            "不要继续追求 warnings 或理想目标值。"
            if ctx.stage == "first_cut" and storyboard is not None
            else None
        ),
    )


_DIRECTOR_CAPABILITIES = {
    "stages": ["first_cut", "fine_cut", "visual", "audio", "subtitles"],
    "phase": "storyboard -> S1–S5",
    "artifacts": ["storyboard"],
    "rules": [
        "storyboard 只写段落目的、时长范围、倾向素材、must include/avoid",
        "不写源出入点和时间线位置",
        "用 constraints 里的 music/subtitles/visual/fine_cut 开关决定后期阶段",
        "用户说只粗剪时设置 skip_post_stages=true",
        "shotsList / instruction 在 Phase 3 开放",
    ],
}

_EDITOR_CAPABILITIES = {
    "stages": ["first_cut", "fine_cut", "visual", "audio", "subtitles"],
    "phase": "S1–S5",
    "description": (
        "按 storyboard 铺片，然后按需做精剪、视觉、音频和字幕；"
        "所有变更只写草稿。"
    ),
}


def _effect_capabilities() -> list[dict[str, Any]]:
    from app.editing.effect_catalog import effect_specs

    entries: list[dict[str, Any]] = []
    for name, spec in effect_specs().items():
        params: dict[str, Any] = {}
        for param, definition in (spec.get("params") or {}).items():
            params[param] = {
                key: definition[key]
                for key in ("type", "default", "min", "max", "options")
                if key in definition
            }
        entries.append(
            {
                "type": name,
                "label": spec.get("label") or name,
                "description": str(spec.get("description") or "")[:120],
                "targets": list(spec.get("targets") or []),
                "params": params,
            }
        )
    return entries


def _transition_capabilities() -> list[dict[str, Any]]:
    from app.editing.transition_catalog import transition_specs

    entries: list[dict[str, Any]] = []
    for name, spec in transition_specs().items():
        params: dict[str, Any] = {}
        for param, definition in (spec.get("params") or {}).items():
            params[param] = {
                key: definition[key]
                for key in ("type", "default", "min", "max", "options")
                if key in definition
            }
        entries.append(
            {
                "type": name,
                "label": spec.get("label") or name,
                "description": str(spec.get("description") or "")[:100],
                "track_types": list(spec.get("track_types") or []),
                "default_duration_ms": spec.get("default_duration_ms"),
                "min_duration_ms": spec.get("min_duration_ms"),
                "max_duration_ms": spec.get("max_duration_ms"),
                "alignments": list(spec.get("alignments") or []),
                "params": params,
            }
        )
    return entries


def _editor_capabilities(ctx: AgentContext, stage: str) -> dict[str, Any]:
    from app.agent.operation_registry import operation_registry
    from app.agent.stages import inspect_stage, normalize_stage

    stage = normalize_stage(stage)
    document = ctx.current_document()
    operations = [
        {
            "name": spec.name,
            "summary": spec.summary,
            "category": spec.category,
            "stage": list(spec.stage),
        }
        for spec in operation_registry.list(stage=stage)
    ]
    return {
        **_EDITOR_CAPABILITIES,
        "stage": inspect_stage(stage),
        "frame": _frame_info(ctx),
        "text_position": {
            "units": "percent",
            "operation": "add_text / update_item 的 position={x_pct,y_pct}",
            "note": "绝对位置；role 只表示语义，text_style.position 不定位",
        },
        "operations": operations,
        "effects": (
            _effect_capabilities() if stage == "visual" else []
        ),
        "transitions": (
            _transition_capabilities() if stage == "fine_cut" else []
        ),
        "text_styles": [
            {
                "style_id": style.id,
                "name": style.name,
                "role": getattr(style, "role", None),
                "font_size_px": getattr(style.font, "size_px", None),
                "font_family": getattr(style.font, "family", None),
                "line_height": style.line_height,
                "max_chars_per_line": style.max_chars_per_line,
                "safe_area": style.safe_area.model_dump(mode="json"),
                "background": style.background.model_dump(mode="json"),
            }
            for style in document.text_styles
        ]
        if stage in {"visual", "subtitles"}
        else [],
        "default_text_style_id": document.settings.default_text_style_id,
        "text_animations": [
            "none",
            "fade",
            "slide_up",
            "slide_down",
            "pop",
        ],
    }


def _list_capabilities(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    role = str(args.get("role") or "editor")
    if role == "director":
        return ok("list_capabilities", "能力目录", _DIRECTOR_CAPABILITIES)
    stage = str(args.get("stage") or ctx.stage or "first_cut")
    data = _editor_capabilities(ctx, stage)
    return ok(
        "list_capabilities",
        f"{stage} 阶段能力目录",
        data,
    )


def _analysis_speech_utterances(
    ctx: AgentContext, sequence
) -> list[dict[str, Any]]:
    """Speech rows from analysis for assets currently used on video tracks."""

    document = ctx.current_document()
    used_assets = {
        item.source.asset_id
        for track in sequence.tracks
        if track.type == "video" and not track.state.hidden
        for item in track.items
        if item.kind == "clip" and item.enabled
    }
    rows: list[dict[str, Any]] = []
    for asset in document.assets.items:
        if asset.id not in used_assets:
            continue
        payload = _analysis_payload(ctx, asset, "detail")
        if not isinstance(payload, dict):
            continue
        utterances = (
            payload.get("dimensions", {})
            .get("speech", {})
            .get("utterances", [])
        )
        for utterance in utterances if isinstance(utterances, list) else []:
            if not isinstance(utterance, dict) or utterance.get("status") != "ok":
                continue
            span = utterance.get("span") or {}
            start = span.get("start_ms")
            end = span.get("end_ms")
            if not (
                isinstance(start, int)
                and isinstance(end, int)
                and end > start
            ):
                continue
            rows.append(
                {
                    "asset_id": asset.id,
                    "start_ms": start,
                    "end_ms": end,
                    "text": str(utterance.get("text") or "")[:120],
                }
            )
    rows.sort(key=lambda row: (row["asset_id"], row["start_ms"]))
    return rows


def _analysis_speech_intervals(ctx: AgentContext, sequence) -> list[tuple[int, int]]:
    from app.editing.speech import intervals_for_segments

    segments: dict[str, list[tuple[int, int]]] = {}
    for row in _analysis_speech_utterances(ctx, sequence):
        segments.setdefault(row["asset_id"], []).append(
            (row["start_ms"], row["end_ms"])
        )
    intervals: list[tuple[int, int]] = []
    for asset_id, spans in segments.items():
        if spans:
            intervals.extend(intervals_for_segments(sequence, asset_id, spans))
    return intervals


def collect_agent_speech_intervals(
    ctx: AgentContext,
) -> tuple[list[tuple[int, int]], list[str]]:
    """Speech intervals from subtitles, transcripts and analysis utterances."""

    from app.editing.speech import collect_speech_intervals, merge_intervals

    sequence = ctx.current_sequence()
    if sequence is None:
        raise AgentToolError("工程缺少序列", code="AGENT_NO_SEQUENCE")
    intervals, warnings = collect_speech_intervals(
        sequence, ctx.current_document()
    )
    analysis = _analysis_speech_intervals(ctx, sequence)
    if analysis:
        intervals = merge_intervals(list(intervals) + analysis)
        warnings = []
    return intervals, warnings


def _read_speech_intervals(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    intervals, warnings = collect_agent_speech_intervals(ctx)
    sequence = ctx.current_sequence()
    speech_sources = (
        _analysis_speech_utterances(ctx, sequence)
        if sequence is not None
        else []
    )
    document = ctx.current_document()
    transcripts = [
        {
            "transcript_id": transcript.id,
            "asset_id": transcript.asset_id,
            "segment_count": len(transcript.segments),
        }
        for transcript in document.transcripts
    ]
    if ctx.stage == "subtitles":
        if transcripts:
            hint = (
                "已有转录/字幕：需要自动生成口播字幕时在 subtitles 阶段触发"
                "系统时间线字幕生成；否则根据现有字幕用 update_item / "
                "add_text / delete_item 调整；不要用 probe_asset 找台词。"
            )
        elif speech_sources:
            hint = (
                "分析结果里已有台词（见 speech_sources，只读参考）："
                "需要自动生成口播字幕时在 subtitles 阶段触发系统时间线字幕生成；"
                "否则根据现有字幕调整，或用 add_text 手动增删文本；"
                "不要用 probe_asset 找台词。"
            )
        else:
            hint = (
                "没有可识别语音：根据现有字幕调整，或用 add_text 写文案 / "
                "report_stage，不要重复 probe_asset。"
            )
    else:
        hint = "用它给 BGM 设置 duck_audio，或检查字幕是否覆盖人声"
    return ok(
        "read_speech_intervals",
        f"{len(intervals)} 段人声区间",
        {
            "intervals": [
                {"start_ms": start, "end_ms": end}
                for start, end in intervals
            ],
            "transcripts": transcripts,
            "speech_sources": speech_sources[:50],
            "speech_source_total": len(speech_sources),
        },
        warnings=warnings,
        next_hint=hint,
    )


_LIBRARY_FILTER_KEYS = (
    "genre",
    "mood",
    "bpm",
    "bpm_min",
    "bpm_max",
    "duration_min_ms",
    "duration_max_ms",
    "category",
    "family",
    "style",
    "tags",
)


def _current_project_library_ids(ctx: AgentContext) -> set[str]:
    ids: set[str] = set()
    try:
        document = ctx.current_document()
    except Exception:
        return ids
    assets = getattr(getattr(document, "assets", None), "items", None) or []
    for asset in assets:
        library = getattr(getattr(asset, "source", None), "library", None)
        asset_id = getattr(library, "asset_id", None) if library is not None else None
        if asset_id:
            ids.add(str(asset_id))
    for font in getattr(document, "fonts", []) or []:
        library = getattr(font, "library", None)
        asset_id = getattr(library, "asset_id", None) if library is not None else None
        if asset_id:
            ids.add(str(asset_id))
    return ids


def _search_library(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    importer = getattr(ctx, "asset_importer", None)
    catalog = getattr(importer, "catalog", None)
    if catalog is None:
        raise AgentToolError(
            "在线素材库未接入当前 agent",
            code="AGENT_ASSET_LIBRARY_UNAVAILABLE",
            hint="改用工程里已有的素材，或让用户手动导入",
            retryable=False,
        )
    intent = str(args.get("intent") or "").strip()
    if not intent:
        raise AgentToolError(
            "search_library 需要 intent：请用自然语言写清素材用途、场景、风格、情绪、节奏或时长",
            code="AGENT_INVALID_ARGUMENT",
            hint=(
                "示例：intent=\"温暖的婚礼开场背景音乐，节奏轻快，带手风琴\"，"
                "type=\"bgm\"，可同时传 genre/mood/bpm_min/bpm_max/duration_min_ms/duration_max_ms"
            ),
            retryable=True,
        )
    asset_type = str(args.get("type") or "").strip() or None
    filters = {
        key: args.get(key)
        for key in _LIBRARY_FILTER_KEYS
        if args.get(key) not in (None, "", [])
    }
    cursor = str(args.get("cursor") or "").strip() or None
    project_id = str(getattr(getattr(ctx, "project", None), "id", "") or "")
    hybrid = getattr(catalog, "search_hybrid", None)
    stale = False
    degraded = False
    degraded_reason = None
    has_more = False
    next_cursor = None
    total = None
    if callable(hybrid):
        try:
            result = hybrid(
                intent=intent,
                asset_type=asset_type,
                filters=filters,
                project_id=project_id,
                excluded_ids=_current_project_library_ids(ctx),
                cursor=cursor,
            )
        except ValueError as exc:
            raise AgentToolError(
                str(exc),
                code="AGENT_INVALID_ARGUMENT",
                hint="去掉 cursor 重新搜索，或放宽结构化筛选条件",
                retryable=True,
            ) from exc
        except Exception as exc:
            raise AgentToolError(
                f"素材库搜索失败：{exc}",
                code="AGENT_ASSET_LIBRARY_UNAVAILABLE",
                hint="稍后重试，或改用工程里已有素材",
            ) from exc
        items = list(result.get("items") or [])
        has_more = bool(result.get("has_more"))
        next_cursor = result.get("next_cursor")
        degraded = bool(result.get("degraded"))
        degraded_reason = result.get("degraded_reason")
        stale = bool(result.get("stale"))
        total = result.get("candidate_count")
    else:
        # Compatibility for lightweight catalog stubs in older integrations.
        try:
            result = catalog.search(
                asset_type=asset_type,
                q=intent,
                page=1,
                page_size=6,
            )
        except Exception as exc:
            raise AgentToolError(
                f"素材库搜索失败：{exc}",
                code="AGENT_ASSET_LIBRARY_UNAVAILABLE",
                hint="稍后重试，或改用工程里已有素材",
            ) from exc
        from app.asset_library.retrieval import build_summary

        items = [
            {
                "library_asset_id": item.id,
                "type": item.type,
                "name": item.name,
                "description": build_summary(item.description or "", intent),
                "tags": item.tags[:8],
                "duration_ms": item.duration_ms,
                "structured": {
                    key: value
                    for key, value in {
                        "duration_ms": item.duration_ms,
                        "family": item.family,
                    }.items()
                    if value is not None
                },
                "recall_reason": "关键词匹配",
            }
            for item in result.items
        ]
        stale = bool(result.stale)
        total = result.total

    audio_type = asset_type in {"bgm", "sfx", "audio", "music"}
    if items:
        if has_more:
            next_hint = (
                "选中后调用 import_asset(library_asset_id=...)；"
                "需要更多候选时带上 next_cursor 继续翻页，不要重复相同 intent"
            )
        else:
            next_hint = (
                "选中后调用 import_asset(library_asset_id=...)，已到最后一页；"
                "换需求时重新写清 intent"
            )
    elif filters:
        next_hint = (
            "没有满足当前结构化过滤的素材：请放宽 genre/mood/bpm/时长 等筛选条件，"
            "或换一版更清晰的 intent/type 重新搜索；不要假定系统会自动忽略过滤条件"
        )
        if audio_type:
            next_hint += (
                "；音频仍为空时不要用视频素材充当 BGM 加到音频轨，"
                "可跳过该项并把缺失写进 report_stage 的 issues/warnings"
            )
    elif audio_type:
        next_hint = (
            "素材库没有可用音频素材：不要用视频素材充当 BGM 加到音频轨；"
            "可换更具体的关键词/intent 或类型再搜一次，仍没有就跳过该项，"
            "把缺失写进 report_stage 的 issues/warnings"
        )
    else:
        next_hint = "素材库暂无匹配结果：换关键词/intent 或放宽条件/类型，或改用工程已有素材"

    if degraded:
        next_hint = (
            f"向量检索不可用（{degraded_reason or '未配置/失败'}），"
            "已降级为关键词+结构化过滤。" + next_hint
        )
    summary = f"素材库返回 {len(items)} 条"
    if has_more:
        summary += "，可继续翻页"
    if degraded:
        summary += "（已降级为关键词+结构化检索）"
    return ok(
        "search_library",
        summary,
        {
            "items": items,
            "has_more": has_more,
            "next_cursor": next_cursor,
            "degraded": degraded,
            "degraded_reason": degraded_reason,
            "filters_applied": filters,
            "candidate_count": total,
            "stale": stale,
        },
        next_hint=next_hint,
    )


def _read_dependencies(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    document = ctx.current_document()
    sequence = ctx.current_sequence()
    if sequence is None:
        raise AgentToolError("工程缺少序列", code="AGENT_NO_SEQUENCE")
    styles = [
        {
            "style_id": style.id,
            "name": style.name,
            "role": getattr(style, "role", None),
            "font_size_px": getattr(style.font, "size_px", None),
            "line_height": style.line_height,
            "safe_area": style.safe_area.model_dump(mode="json"),
            "background": style.background.model_dump(mode="json"),
        }
        for style in document.text_styles
    ]
    data: dict[str, Any] = {
        "text_styles": styles,
        "fonts": [
            {"font_id": font.id, "name": font.name, "family": font.family}
            for font in document.fonts
        ],
        "transcripts": [
            {
                "transcript_id": transcript.id,
                "asset_id": transcript.asset_id,
                "language": transcript.language,
                "segment_count": len(transcript.segments),
            }
            for transcript in document.transcripts
        ],
        "linked_groups": [
            {"group_id": group.id, "item_ids": list(group.item_ids)}
            for group in sequence.linked_groups
        ],
        "transitions": [
            {
                "transition_id": transition.id,
                "type": transition.type,
                "track_id": transition.track_id,
                "duration_ms": transition.duration_ms,
                "alignment": transition.alignment,
                "from_item_id": transition.from_item_id,
                "to_item_id": transition.to_item_id,
            }
            for transition in sequence.transitions
        ],
        "markers": [
            {
                "marker_id": marker.id,
                "time_ms": marker.time_ms,
                "name": marker.name,
            }
            for marker in sequence.markers
        ],
    }
    raw_types = args.get("types")
    if isinstance(raw_types, str):
        raw_types = [part.strip() for part in raw_types.split(",")]
    if isinstance(raw_types, list) and raw_types:
        aliases = {
            "style": "text_styles",
            "styles": "text_styles",
            "text_style": "text_styles",
            "text_styles": "text_styles",
            "font": "fonts",
            "fonts": "fonts",
            "transcript": "transcripts",
            "transcripts": "transcripts",
            "linked_group": "linked_groups",
            "linked_groups": "linked_groups",
            "transition": "transitions",
            "transitions": "transitions",
            "marker": "markers",
            "markers": "markers",
        }
        wanted = {
            aliases.get(str(item).strip().lower(), str(item).strip().lower())
            for item in raw_types
            if str(item).strip()
        }
        data = {key: value for key, value in data.items() if key in wanted}
    return ok(
        "read_dependencies",
        f"{len(styles)} 个文本样式，{len(sequence.transitions)} 个转场",
        data,
    )


def _validate_timeline(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    document = ctx.current_document()
    try:
        warnings = validate_document(
            document,
            storage=ctx.editing_service.storage,
            expected_project_id=ctx.project.id,
        )
    except Exception as exc:
        issues = getattr(exc, "issues", [str(exc)])
        return ok(
            "validate_timeline",
            "结构校验未通过",
            {"valid": False, "issues": list(issues), "warnings": []},
            next_hint="先按 issues 修复工程结构，再继续本阶段。",
        )
    extras = collect_warnings(document, storage=ctx.editing_service.storage)
    all_warnings = list(warnings) + [w for w in extras if w not in warnings]
    issues: list[str] = []
    stage_checked = False
    if ctx.stage == "first_cut":
        storyboard = _current_storyboard(ctx)
        if storyboard is not None:
            stage_checked = True
            checked = validate_first_cut(ctx, storyboard.id)
            issues = list(checked.get("issues") or [])
            all_warnings = list(checked.get("warnings") or all_warnings)
    if issues:
        summary = f"S1 粗剪硬性校验未通过：{len(issues)} 个阻断问题"
        next_hint = (
            "这些 issues 会阻止 checkpoint 提交。先逐条修正硬性约束；"
            "如果覆盖不足，看 analyze_timeline_gaps 的 shortfall_ms，"
            "如果 beat 超长，必须缩回它的硬范围，不能靠继续加长解决。"
        )
    elif stage_checked:
        summary = "S1 粗剪硬性校验通过" + (
            f"，另有 {len(all_warnings)} 条不阻断的 warning"
            if all_warnings
            else ""
        )
        next_hint = (
            "issues 为空，已满足 S1 提交条件。warnings 不阻断，"
            "不要继续优化；下一步立即调用 report_stage。"
        )
    else:
        summary = (
            "结构校验通过"
            if not all_warnings
            else f"通过，{len(all_warnings)} 条 warning（不阻断提交）"
        )
        warning_hint = ""
        if all_warnings:
            if any("素材余量不足" in warning for warning in all_warnings):
                warning_hint = (
                    " warning 不阻断提交。转场素材余量不足时优先用 update_transition "
                    "改 alignment（start 只消耗 from 右侧余量，end 只消耗 to 左侧余量）"
                    "或缩短 duration_ms；素材本身不够就保留 warning 直接 report_stage，"
                    "不要反复修改片段出入点去消除 warning。"
                )
            else:
                warning_hint = " warning 不阻断提交，不要为了消除 warning 反复改写。"
        next_hint = (
            "结构校验通过。" + warning_hint
            + "满足当前阶段目标后调用 report_stage。"
        )
    return ok(
        "validate_timeline",
        summary,
        {
            "valid": not issues,
            "issues": issues,
            "warnings": all_warnings,
            "stage_checked": stage_checked,
        },
        next_hint=next_hint,
    )


def _list_operations(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    from app.agent.operation_registry import operation_registry
    from app.agent.stages import normalize_stage

    category = args.get("category")
    stage = args.get("stage")
    if stage:
        stage = normalize_stage(str(stage))
    read_only = args.get("read_only")
    specs = operation_registry.list(
        category=str(category) if category else None,
        stage=str(stage) if stage else None,
        read_only=read_only if isinstance(read_only, bool) else None,
    )
    return ok(
        "list_operations",
        f"{len(specs)} 个操作",
        {
            "operations": [
                {
                    "name": spec.name,
                    "summary": spec.summary,
                    "category": spec.category,
                    "stage": list(spec.stage),
                    "read_only": spec.read_only,
                }
                for spec in specs
            ]
        },
    )


def _describe_operation(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    from app.agent.operation_registry import operation_registry

    name = str(
        args.get("name")
        or args.get("operation_id")
        or args.get("operation")
        or args.get("op")
        or ""
    ).strip()
    spec = operation_registry.get(name)
    if spec is None:
        raise AgentToolError(
            f"未知操作：{name}",
            code="AGENT_OPERATION_NOT_FOUND",
            hint="先用 list_operations 查看操作名",
        )
    return ok("describe_operation", spec.summary, spec.describe())


def _read_timeline_alias(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    return _read_window(ctx, args)


def register_read_tools(box: Toolbox) -> None:
    specs = [
        ToolSpec(
            "get_project_brief",
            "读项目名、画幅、轨数、素材计数、故事板绑定与阶段",
            {"type": "object", "properties": {}},
            _get_project_brief,
            stage=["first_cut", "visual", "audio", "subtitles"],
        ),
        ToolSpec(
            "list_assets",
            "列出素材 id、名称、类型、时长、分析状态、tags、flag",
            {
                "type": "object",
                "properties": {
                    "type": {"type": "string"},
                    "limit": {"type": "integer"},
                },
            },
            _list_assets,
        ),
        ToolSpec(
            "get_asset_cards",
            "批量取素材卡：简介、语气、关键词、结构、亮点",
            {
                "type": "object",
                "properties": {
                    "asset_ids": {"type": "array", "items": {"type": "string"}},
                    "max_chars": {"type": "integer"},
                },
            },
            _get_asset_cards,
        ),
        ToolSpec(
            "search_material",
            "语义检索画面、台词、声音事件、关键瞬间",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "asset_id": {"type": "string"},
                    "kinds": {"type": "array", "items": {"type": "string"}},
                    "start_ms": {"type": "integer"},
                    "end_ms": {"type": "integer"},
                    "top_k": {"type": "integer"},
                },
                "required": ["query"],
            },
            _search_material,
        ),
        ToolSpec(
            "probe_asset",
            "按需看某素材某时间窗的场景、关键瞬间、台词、声音事件、帧；"
            "相同窗口已有结果时直接复用",
            {
                "type": "object",
                "properties": {
                    "asset_id": {"type": "string"},
                    "start_ms": {"type": "integer"},
                    "end_ms": {"type": "integer"},
                    "kinds": {"type": "array", "items": {"type": "string"}},
                    "max_frames": {"type": "integer"},
                },
                "required": ["asset_id"],
            },
            _probe_asset,
        ),
        ToolSpec(
            "read_timeline_summary",
            "读当前时间线摘要、轨道统计和故事板覆盖",
            {"type": "object", "properties": {}},
            _read_timeline_summary,
        ),
        ToolSpec(
            "read_window",
            "按时间窗读多轨片段；返回 item id、轨道、起止、源区间、beat",
            {
                "type": "object",
                "properties": {
                    "start_ms": {"type": "integer"},
                    "end_ms": {"type": "integer"},
                    "track_types": {"type": "array", "items": {"type": "string"}},
                    "kinds": {"type": "array", "items": {"type": "string"}},
                    "page": {"type": "integer"},
                    "page_size": {"type": "integer"},
                },
            },
            _read_window,
        ),
        ToolSpec(
            "read_timeline",
            "分页读时间线（read_window 的别名，便于剪辑使用）",
            {
                "type": "object",
                "properties": {
                    "start_ms": {"type": "integer"},
                    "end_ms": {"type": "integer"},
                    "track_types": {"type": "array", "items": {"type": "string"}},
                    "kinds": {"type": "array", "items": {"type": "string"}},
                    "page": {"type": "integer"},
                    "page_size": {"type": "integer"},
                },
            },
            _read_timeline_alias,
        ),
        ToolSpec(
            "find_items",
            "按轨道类型、item 类型、时间、素材、beat、文本找片段",
            {"type": "object", "properties": {}},
            _find_items,
        ),
        ToolSpec(
            "read_selection",
            "读当前选中 item、播放头和选中时间范围",
            {"type": "object", "properties": {}},
            _read_selection,
        ),
        ToolSpec(
            "read_item",
            "读单个 item 的完整字段",
            {
                "type": "object",
                "properties": {"item_id": {"type": "string"}},
                "required": ["item_id"],
            },
            _read_item,
        ),
        ToolSpec(
            "read_storyboard",
            "读当前故事板（beats 或 shots）及 revision；也可以传 artifact_id "
            "读 shotsList / instruction 产物",
            {
                "type": "object",
                "properties": {
                    "storyboard_id": {"type": "string"},
                    "artifact_id": {"type": "string"},
                },
            },
            _read_storyboard,
        ),
        ToolSpec(
            "analyze_timeline_gaps",
            "程序化求轨道空洞：覆盖到哪、lead/internal/tail 空洞、"
            "是否覆盖故事板目标（默认分析 V1）",
            {
                "type": "object",
                "properties": {
                    "track_types": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": [
                                "video",
                                "audio",
                                "subtitle",
                                "overlay",
                            ],
                        },
                    },
                    "target_duration_ms": {"type": "integer"},
                    "min_gap_ms": {"type": "integer"},
                },
            },
            _analyze_timeline_gaps,
        ),
        ToolSpec(
            "reconcile_storyboard",
            "检查每个 beat 是否落地、时长、偏离、缺失",
            {"type": "object", "properties": {}},
            _reconcile_storyboard,
        ),
        ToolSpec(
            "read_dependencies",
            "读文本样式、字体、转录、联动组、转场、标记；types 可按需过滤",
            {
                "type": "object",
                "properties": {
                    "types": {
                        "type": "array",
                        "items": {"type": "string"},
                    }
                },
            },
            _read_dependencies,
        ),
        ToolSpec(
            "read_capabilities",
            "读当前阶段可用操作、效果、转场、文本样式和能力",
            {
                "type": "object",
                "properties": {
                    "role": {"type": "string"},
                    "stage": {"type": "string"},
                },
            },
            _list_capabilities,
        ),
        ToolSpec(
            "list_capabilities",
            "同 read_capabilities",
            {
                "type": "object",
                "properties": {
                    "role": {"type": "string"},
                    "stage": {"type": "string"},
                },
            },
            _list_capabilities,
        ),
        ToolSpec(
            "read_speech_intervals",
            "读字幕/人声在时间线上合并后的区间，用于 BGM 闪避和字幕对齐",
            {"type": "object", "properties": {}},
            _read_speech_intervals,
            stage=["audio", "subtitles"],
        ),
        ToolSpec(
            "search_library",
            "按素材库本地索引做混合检索：intent 必填（自然语言用途/场景/风格/情绪/节奏/时长），"
            "type 可选 bgm/sfx/filters/overlays/fonts/art_text/transitions/motion_graphics；"
            "可传 genre/mood/bpm_min/bpm_max/duration_min_ms/duration_max_ms/category/family/style/tags 硬过滤；"
            "返回 Top 6 卡片（description 摘要 + 完整 structured + recall_reason），用 cursor 翻页",
            {
                "type": "object",
                "properties": {
                    "intent": {
                        "type": "string",
                        "description": "必填：自然语言检索意图，写清用途、场景、风格、情绪、节奏或时长",
                    },
                    "type": {"type": "string"},
                    "genre": {"type": "string"},
                    "mood": {"type": "string"},
                    "bpm": {"type": "number"},
                    "bpm_min": {"type": "number"},
                    "bpm_max": {"type": "number"},
                    "duration_min_ms": {"type": "integer"},
                    "duration_max_ms": {"type": "integer"},
                    "category": {"type": "string"},
                    "family": {"type": "string"},
                    "style": {"type": "string"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "cursor": {
                        "type": "string",
                        "description": "上一页返回的 next_cursor；查询条件不变时继续翻页",
                    },
                },
                "required": ["intent"],
            },
            _search_library,
            stage=["visual", "audio"],
        ),
        ToolSpec(
            "validate_timeline",
            "校验草稿结构与当前阶段硬性约束，返回 issues / warnings",
            {"type": "object", "properties": {}},
            _validate_timeline,
            category="validate",
        ),
        ToolSpec(
            "list_operations",
            "列出操作目录，可按 category / stage / read_only 过滤",
            {
                "type": "object",
                "properties": {
                    "category": {"type": "string"},
                    "stage": {"type": "string"},
                    "read_only": {"type": "boolean"},
                },
            },
            _list_operations,
            category="catalog",
        ),
        ToolSpec(
            "describe_operation",
            "读某个操作的完整参数 schema、示例和恢复建议",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "operation_id": {"type": "string"},
                },
            },
            _describe_operation,
            category="catalog",
        ),
    ]
    for spec in specs:
        box.register(spec)
