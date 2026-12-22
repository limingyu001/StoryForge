"""Build scene bundles and the two product JSON documents."""

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from .config import Config
from .contracts import (
    AggregationResult,
    AnalysisResult,
    AudioResult,
    ExcludedVisualRange,
    KeyMoment,
    MediaInfo,
    SceneAnalysis,
    SoundEvent,
    SpeechResult,
    TimeSpan,
    Utterance,
    VisualChangeRecord,
    VisualResult,
)


@dataclass(frozen=True)
class SceneBundle:
    scene_id: str
    status: str
    span: TimeSpan
    visual_summary: str
    changes: list[VisualChangeRecord]
    audio_events: list[SoundEvent]
    utterances: list[Utterance]
    usable_ranges: list[TimeSpan]


def overlaps(left: TimeSpan, right: TimeSpan) -> bool:
    return left.start_ms < right.end_ms and right.start_ms < left.end_ms


def _subtract_ranges(
    span: TimeSpan, excluded_ranges: list[ExcludedVisualRange]
) -> list[TimeSpan]:
    remaining = [span]
    for excluded in sorted(excluded_ranges, key=lambda item: item.span.start_ms):
        next_remaining = []
        for current in remaining:
            if (
                excluded.span.end_ms <= current.start_ms
                or excluded.span.start_ms >= current.end_ms
            ):
                next_remaining.append(current)
                continue
            if excluded.span.start_ms > current.start_ms:
                next_remaining.append(TimeSpan(current.start_ms, excluded.span.start_ms))
            if excluded.span.end_ms < current.end_ms:
                next_remaining.append(TimeSpan(excluded.span.end_ms, current.end_ms))
        remaining = next_remaining
    return [item for item in remaining if item.end_ms > item.start_ms]


def build_change_records(visual: VisualResult) -> list[VisualChangeRecord]:
    records: list[VisualChangeRecord] = []
    for segment in visual.segments:
        for change in segment.changes:
            records.append(
                VisualChangeRecord(
                    change_id=f"change_{len(records) + 1:04d}",
                    scene_id=segment.segment_id,
                    span=change.span,
                    description=change.description,
                    frame_ids=list(change.frame_ids),
                    confidence=change.confidence,
                )
            )
    return records


def build_scene_bundles(
    media: MediaInfo,
    visual: VisualResult,
    audio: AudioResult,
    speech: SpeechResult,
    change_records: list[VisualChangeRecord],
) -> list[SceneBundle]:
    bundles: list[SceneBundle] = []
    for segment in visual.segments:
        changes = [
            record for record in change_records if record.scene_id == segment.segment_id
        ]
        events = [
            event for event in audio.events if overlaps(segment.span, event.span)
        ]
        utterances = [
            utterance
            for utterance in speech.utterances
            if overlaps(segment.span, utterance.span)
        ]
        usable = (
            []
            if segment.status == "no_usable_frames"
            else _subtract_ranges(segment.span, visual.excluded_ranges)
        )
        bundles.append(
            SceneBundle(
                scene_id=segment.segment_id,
                status=segment.status,
                span=segment.span,
                visual_summary=segment.summary,
                changes=changes,
                audio_events=events,
                utterances=utterances,
                usable_ranges=usable,
            )
        )
    return bundles


def _span_dict(span: TimeSpan) -> dict:
    return {"start_ms": span.start_ms, "end_ms": span.end_ms}


def _warnings(result: AnalysisResult) -> list[dict]:
    warnings: list[dict] = []
    for item in list(result.warnings) + list(result.audio.warnings) + list(result.speech.warnings):
        if isinstance(item, dict) and item not in warnings:
            warnings.append(item)
    if result.aggregation is not None:
        for item in result.aggregation.warnings:
            if isinstance(item, dict) and item not in warnings:
                warnings.append(item)
    return warnings


def _scene_view(
    bundle: SceneBundle,
    analysis: SceneAnalysis | None,
) -> dict:
    summary = analysis.summary if analysis is not None else bundle.visual_summary
    tags = list(analysis.tags) if analysis is not None else []
    role = analysis.narrative_role if analysis is not None else "未知"
    cross_modal = list(analysis.cross_modal) if analysis is not None else []
    highlight = analysis.highlight if analysis is not None else False
    return {
        "scene_id": bundle.scene_id,
        "status": bundle.status,
        "span": _span_dict(bundle.span),
        "summary": summary,
        "tags": tags,
        "narrative_role": role,
        "cross_modal": cross_modal,
        "highlight": highlight,
        "visual_change_ids": [change.change_id for change in bundle.changes],
        "audio_event_ids": [event.event_id for event in bundle.audio_events],
        "utterance_ids": [utterance.utterance_id for utterance in bundle.utterances],
        "usable_ranges": [_span_dict(span) for span in bundle.usable_ranges],
    }


def _details(
    media: MediaInfo,
    processing_mode: str,
    generated_at: str,
    result: AnalysisResult,
    config: Config,
    bundles: list[SceneBundle],
    change_records: list[VisualChangeRecord],
) -> dict:
    aggregation = result.aggregation
    if aggregation is None:
        raise RuntimeError("缺少跨模态汇总结果，无法生成详细 JSON")
    scene_analyses = {item.scene_id: item for item in aggregation.scene_summaries}
    scenes = [_scene_view(bundle, scene_analyses.get(bundle.scene_id)) for bundle in bundles]

    changes = []
    for bundle in bundles:
        for change in bundle.changes:
            audio_ids = [
                event.event_id
                for event in bundle.audio_events
                if change.span.start_ms < event.span.end_ms and event.span.start_ms < change.span.end_ms
            ]
            utterance_ids = [
                utterance.utterance_id
                for utterance in bundle.utterances
                if change.span.start_ms < utterance.span.end_ms and utterance.span.start_ms < change.span.end_ms
            ]
            changes.append(
                {
                    "change_id": change.change_id,
                    "scene_id": change.scene_id,
                    "span": _span_dict(change.span),
                    "description": change.description,
                    "frame_ids": list(change.frame_ids),
                    "confidence": change.confidence,
                    "audio_event_ids": audio_ids,
                    "utterance_ids": utterance_ids,
                }
            )

    visual_segments = []
    for segment in result.visual.segments:
        segment_changes = [
            change["change_id"] for change in changes if change["scene_id"] == segment.segment_id
        ]
        visual_segments.append(
            {
                "segment_id": segment.segment_id,
                "scene_id": segment.segment_id,
                "status": segment.status,
                "span": _span_dict(segment.span),
                "summary": segment.summary,
                "frames": [asdict(frame) for frame in segment.frames],
                "change_ids": segment_changes,
            }
        )

    frame_counts = {
        "frames_total": sum(len(segment.frames) for segment in result.visual.segments),
        "frames_anchor": sum(1 for segment in result.visual.segments for frame in segment.frames if frame.reason == "anchor"),
        "frames_change": sum(1 for segment in result.visual.segments for frame in segment.frames if frame.reason == "change"),
        "frames_representative": sum(1 for segment in result.visual.segments for frame in segment.frames if frame.reason == "representative"),
        "signals_total": len(result.visual.change_signals),
        "signals_pair_complete": sum(1 for signal in result.visual.change_signals if signal.pair_complete),
        "signals_single_frame": sum(1 for signal in result.visual.change_signals if len(signal.selected_frame_ids) == 1),
        "signals_without_frames": sum(1 for signal in result.visual.change_signals if not signal.selected_frame_ids),
    }

    moments = []
    for index, moment in enumerate(aggregation.key_moments):
        moments.append(
            {
                **asdict(moment),
                "detail_ref": f"/key_moments/{index}",
            }
        )

    timeline = []
    for scene in scenes:
        timeline.append(
            {
                "type": "scene",
                "id": scene["scene_id"],
                "span": scene["span"],
                "summary": scene["summary"][:120],
            }
        )
    for change in changes:
        timeline.append(
            {
                "type": "visual_change",
                "id": change["change_id"],
                "span": change["span"],
                "summary": change["description"][:80],
            }
        )
    for event in result.audio.events:
        timeline.append(
            {
                "type": "audio_event",
                "id": event.event_id,
                "span": _span_dict(event.span),
                "label": event.label,
            }
        )
    for utterance in result.speech.utterances:
        timeline.append(
            {
                "type": "utterance",
                "id": utterance.utterance_id,
                "span": _span_dict(utterance.span),
                "text": utterance.text[:200],
            }
        )
    for moment in moments:
        timeline.append(
            {
                "type": "key_moment",
                "id": moment["moment_id"],
                "span": moment["span"],
                "title": moment["title"],
            }
        )
    timeline.sort(key=lambda item: (item["span"]["start_ms"], item["type"], item["id"]))

    # The effective models come from the gateway (storage/model_settings.json);
    # the deprecated config values are only a fallback for offline runs.
    from .llm import describe_purpose, resolved_model

    is_image = media.media_type == "image"
    if is_image:
        models = {"vision": resolved_model("vision", config.visual.dashscope_model)}
        time_basis = {}
        settings = {
            "search_index_max_bytes": config.output.search_index_max_bytes,
        }
    else:
        asr_info = describe_purpose("asr") or {}
        asr_params = asr_info.get("params") if isinstance(asr_info.get("params"), dict) else {}
        models = {
            "visual": resolved_model("vision", config.visual.dashscope_model),
            "vad": "silero-vad-onnx",
            "asr": resolved_model("asr", config.speech.model),
            "aggregation": resolved_model("vision", config.aggregation.model),
        }
        time_basis = {
            "visual": "sampled_frame",
            "audio": "sed_window",
            "speech": "vad_utterance",
        }
        settings = {
            "scan_interval_ms": config.visual.scan_interval_ms,
            "frame_interval_ms": config.visual.frame_interval_ms,
            "max_frames_per_segment": config.visual.max_frames_per_segment,
            "change_min_span_ms": config.visual.change_min_span_ms,
            "change_peak_min_gap_ms": config.visual.change_peak_min_gap_ms,
            "vad_threshold": config.vad.threshold,
            "vad_min_speech_ms": config.vad.min_speech_ms,
            "asr_language": str(asr_params.get("language") or config.speech.language),
            "search_index_max_bytes": config.output.search_index_max_bytes,
        }

    meta = {
        "source_video": media.source_video.name,
        "processing_mode": processing_mode,
        "duration_ms": None if is_image else media.duration_ms,
        "has_audio": False if is_image else media.has_audio,
        "status": result.status,
        "analyzed_at_utc": generated_at,
        "models": models,
        "time_basis": time_basis,
        "settings": settings,
        "warnings": _warnings(result),
    }
    if is_image:
        meta["media_type"] = "image"

    return {
        "schema_version": "2.0",
        "time_unit": "ms",
        "meta": meta,
        "overall": asdict(aggregation.overall),
        "scenes": scenes,
        "dimensions": {
            "visual": {
                "segments": visual_segments,
                "changes": changes,
                "change_signals": [asdict(signal) for signal in result.visual.change_signals],
                "sampling": frame_counts,
                "excluded_ranges": [asdict(item) for item in result.visual.excluded_ranges],
            },
            "audio": {
                "status": result.audio.status,
                "events": [
                    {
                        **asdict(event),
                        "clip_id": next(
                            (clip.clip_id for clip in result.audio.clips if clip.event_id == event.event_id),
                            None,
                        ),
                        "clip_file": next(
                            (clip.file for clip in result.audio.clips if clip.event_id == event.event_id),
                            None,
                        ),
                    }
                    for event in result.audio.events
                ],
                "speech_ranges": [_span_dict(span) for span in result.speech.vad_ranges],
                "clips": [asdict(clip) for clip in result.audio.clips],
                "warnings": result.audio.warnings,
            },
            "speech": {
                "status": result.speech.status,
                "language_requested": result.speech.language_requested,
                "utterances": [asdict(utterance) for utterance in result.speech.utterances],
                "transcript": {
                    "language": result.speech.language_requested,
                    "text": result.speech.transcript,
                    "utterance_ids": [utterance.utterance_id for utterance in result.speech.utterances],
                },
                "warnings": result.speech.warnings,
            },
        },
        "key_moments": moments,
        "timeline": timeline,
    }


def _index_overall(overall: dict) -> dict:
    return {
        "title": overall.get("title", ""),
        "one_line_summary": overall.get("one_line_summary", ""),
        "content_type": overall.get("content_type", "unknown"),
        "tone": list(overall.get("tone", []))[:6],
        "keywords": list(overall.get("keywords", []))[:12],
        "main_subjects": [
            {"name": item.get("name", ""), "scene_ids": list(item.get("scene_ids", []))[:5]}
            for item in overall.get("main_subjects", [])[:8]
        ],
        "locations": [
            {"name": item.get("name", ""), "scene_ids": list(item.get("scene_ids", []))[:5]}
            for item in overall.get("locations", [])[:8]
        ],
    }


def build_index(detail: dict, result: AnalysisResult, config: Config) -> dict:
    aggregation = result.aggregation
    is_image = result.media.media_type == "image"
    scenes = detail["scenes"]
    index_scenes = [
        {
            "scene_id": scene["scene_id"],
            "status": scene["status"],
            "span": scene["span"],
            "summary": scene["summary"],
            "tags": list(scene["tags"]),
            "narrative_role": scene["narrative_role"],
            "highlight": scene["highlight"],
            "detail_ref": f"/scenes/{index}",
        }
        for index, scene in enumerate(scenes)
    ]
    moments = [
        {
            "moment_id": moment["moment_id"],
            "span": moment["span"],
            "title": moment["title"],
            "reason": moment["reason"],
            "scene_id": moment["scene_id"],
            "detail_ref": f"/key_moments/{index}",
        }
        for index, moment in enumerate(detail["key_moments"])
    ]
    transcript_outline = []
    for scene, source in zip(index_scenes, scenes):
        if not source["utterance_ids"]:
            continue
        gist = scene["summary"]
        transcript_outline.append(
            {
                "scene_id": scene["scene_id"],
                "span": scene["span"],
                "gist": gist,
                "utterance_ids": list(source["utterance_ids"]),
            }
        )
    facets = dict(aggregation.facets) if aggregation is not None else {}
    stats = {
        "scene_count": len(scenes),
        "utterance_count": len(detail["dimensions"]["speech"]["utterances"]),
        "audio_event_count": len(detail["dimensions"]["audio"]["events"]),
        "key_moment_count": len(moments),
    }
    index_overall = _index_overall(detail["overall"])
    if is_image:
        index_overall["summary"] = detail["overall"]["summary"]
    index = {
        "schema_version": "1.0",
        "time_unit": "ms",
        **({"media_type": "image"} if is_image else {}),
        "detail_file": "analysis_detail.json",
        "detail_ref_format": "json_pointer",
        "lookup_hint": "python -m storyforge.lookup --index <this file> --scene <scene_id>",
        "source_video": detail["meta"]["source_video"],
        "duration_ms": detail["meta"]["duration_ms"],
        "status": detail["meta"]["status"],
        "generated_at_utc": detail["meta"]["analyzed_at_utc"],
        "warnings": list(detail["meta"]["warnings"]),
        "truncated": {
            "scenes": False,
            "transcript": False,
            "facets": False,
            "overall": False,
            "key_moments": False,
        },
        "overall": index_overall,
        "scenes": index_scenes,
        "key_moments": moments,
        "facets": facets,
        "transcript_outline": transcript_outline,
        "stats": stats,
    }
    return fit_index(index, config)


def _measure(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _trim_facets(index: dict) -> None:
    for key, items in index["facets"].items():
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    item["scene_ids"] = item.get("scene_ids", [])[:3]
            index["facets"][key] = items[:8]
    index["truncated"]["facets"] = True


def _trim_transcript(index: dict) -> None:
    for item in index["transcript_outline"]:
        item["gist"] = item.get("gist", "")[:60]
    index["truncated"]["transcript"] = True


def _trim_key_moments(index: dict) -> None:
    index["key_moments"] = index["key_moments"][:8]
    index["truncated"]["key_moments"] = True


def _trim_scene_text(index: dict) -> None:
    for scene in index["scenes"]:
        scene["tags"] = scene.get("tags", [])[:3]
        scene["summary"] = scene.get("summary", "")[:60]
    index["truncated"]["scenes"] = True


def _skeleton_scenes(index: dict) -> None:
    for scene in index["scenes"]:
        keep = {
            "scene_id": scene["scene_id"],
            "status": scene["status"],
            "span": scene["span"],
            "detail_ref": scene["detail_ref"],
        }
        scene.clear()
        scene.update(keep)
    index["truncated"]["scenes"] = True


def _subset_scenes(index: dict, limit: int) -> None:
    scenes = index["scenes"]
    if len(scenes) <= limit:
        return
    keep = {0, len(scenes) - 1}
    for moment in index["key_moments"][:8]:
        for position, scene in enumerate(scenes):
            if scene["scene_id"] == moment.get("scene_id"):
                keep.add(position)
                break
    remaining = max(0, limit - len(keep))
    if remaining:
        step = max(1, (len(scenes) - 1) // max(1, remaining))
        position = 0
        while position < len(scenes) and len(keep) < limit:
            keep.add(position)
            position += step
    index["scenes"] = [scene for position, scene in enumerate(scenes) if position in keep]
    index["truncated"]["scenes"] = True


def _trim_overall(index: dict) -> None:
    overall = index["overall"]
    if "summary" in overall:
        overall["summary"] = overall.get("summary", "")[:300]
    overall["tone"] = overall.get("tone", [])[:4]
    overall["keywords"] = overall.get("keywords", [])[:8]
    overall["main_subjects"] = overall.get("main_subjects", [])[:5]
    overall["locations"] = overall.get("locations", [])[:5]
    index["truncated"]["overall"] = True


def _add_truncated_warning(index: dict) -> None:
    warning = dict(
        code="index_truncated",
        dimension="output",
        message="索引超过预算，已确定性裁剪；完整内容见 analysis_detail.json",
        count=1,
    )
    if warning not in index["warnings"]:
        index["warnings"].append(warning)


def fit_index(index: dict, config: Config) -> dict:
    index = json.loads(json.dumps(index, ensure_ascii=False))
    # Reserve one byte for the trailing newline written by output.write_results.
    limit = max(1, config.output.search_index_max_bytes - 1)
    if _measure(index) <= limit:
        return index
    _add_truncated_warning(index)
    _trim_facets(index)
    if _measure(index) <= limit:
        return index
    _trim_transcript(index)
    if _measure(index) <= limit:
        return index
    _trim_key_moments(index)
    if _measure(index) <= limit:
        return index
    _trim_scene_text(index)
    if _measure(index) <= limit:
        return index
    _skeleton_scenes(index)
    if _measure(index) <= limit:
        return index
    _subset_scenes(index, max(4, config.output.index_max_scenes))
    if _measure(index) <= limit:
        return index
    index["transcript_outline"] = []
    index["truncated"]["transcript"] = True
    if _measure(index) <= limit:
        return index
    for key, items in index.get("facets", {}).items():
        if isinstance(items, list):
            index["facets"][key] = items[:4]
    index["truncated"]["facets"] = True
    index["key_moments"] = index["key_moments"][:4]
    index["truncated"]["key_moments"] = True
    if _measure(index) <= limit:
        return index
    index["facets"] = {key: [] for key in index.get("facets", {})}
    index["truncated"]["facets"] = True
    if _measure(index) <= limit:
        return index
    _trim_overall(index)
    if _measure(index) <= limit:
        return index
    warning = dict(
        code="index_truncated",
        dimension="output",
        message="索引超过预算，已确定性裁剪；完整内容见 analysis_detail.json",
        count=1,
    )
    if warning not in index["warnings"]:
        index["warnings"].append(warning)
    if _measure(index) > limit:
        raise RuntimeError("search_index.json 无法压缩到预算内")
    return index


def build_documents(
    result: AnalysisResult,
    processing_mode: str,
    config: Config,
    *,
    generated_at: str | None = None,
) -> tuple[dict, dict]:
    generated_at = generated_at or datetime.now(timezone.utc).isoformat()
    change_records = build_change_records(result.visual)
    bundles = build_scene_bundles(
        result.media, result.visual, result.audio, result.speech, change_records
    )
    detail = _details(
        result.media,
        processing_mode,
        generated_at,
        result,
        config,
        bundles,
        change_records,
    )
    index = build_index(detail, result, config)
    return detail, index