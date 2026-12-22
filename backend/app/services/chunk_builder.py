"""Turn the two analysis JSON documents into semantic chunks.

Seven kinds are extracted: overall, scene, utterance, moment, frame,
audio_event and change. References are RFC 6901 JSON Pointers into
``analysis_detail.json`` so later retrieval can fetch exact evidence.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

TARGET_CHARS = 1000
MAX_CHARS = 2000
OVERLAP_CHARS = 100
_SHORT_TEXT_LIMIT = 1200
_SENTENCE_BOUNDARY = re.compile(r"(?<=[。！？!?；;.\n])")


@dataclass(slots=True)
class BuiltChunk:
    chunk_key: str
    kind: str
    ref: str
    text: str
    entity_id: str | None = None
    scene_id: str | None = None
    start_ms: int | None = None
    end_ms: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ChunkBuildResult:
    chunks: list[BuiltChunk]
    warnings: list[dict[str, Any]]


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def format_ms(value: int | None, *, millis: bool = True) -> str:
    if value is None:
        return "--:--"
    value = max(0, int(value))
    minutes, remainder = divmod(value, 60_000)
    seconds, milliseconds = divmod(remainder, 1000)
    if millis:
        return f"{minutes:02d}:{seconds:02d}.{milliseconds:03d}"
    return f"{minutes:02d}:{seconds:02d}"


def format_span(start: int | None, end: int | None, *, millis: bool = True) -> str:
    return f"{format_ms(start, millis=millis)} - {format_ms(end, millis=millis)}"


def split_text(
    text: str,
    *,
    target: int = TARGET_CHARS,
    hard_limit: int = MAX_CHARS,
    overlap: int = OVERLAP_CHARS,
) -> list[str]:
    """Split long evidence into overlapping sentence-aware parts."""
    text = " ".join(text.split())
    if not text:
        return []
    if len(text) <= _SHORT_TEXT_LIMIT:
        return [text]

    pieces = [part for part in _SENTENCE_BOUNDARY.split(text) if part]
    parts: list[str] = []
    current = ""
    for piece in pieces:
        if len(piece) > hard_limit:
            # Pathological single sentence: hard split it.
            for offset in range(0, len(piece), hard_limit):
                segment = piece[offset : offset + hard_limit]
                if current:
                    parts.append(current)
                    current = ""
                parts.append(segment)
            continue
        if current and len(current) + len(piece) > target:
            parts.append(current)
            current = current[-overlap:] if overlap else ""
        current += piece
        if len(current) >= hard_limit:
            parts.append(current)
            current = ""
    if current:
        parts.append(current)

    # Guarantee the hard limit even after overlap prefixing.
    bounded: list[str] = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        while len(part) > hard_limit:
            bounded.append(part[:hard_limit])
            part = part[hard_limit - overlap :] if overlap else part[hard_limit:]
        if part:
            bounded.append(part)
    return bounded


def _as_str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _as_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _span(value: Any) -> tuple[int | None, int | None]:
    if not isinstance(value, dict):
        return None, None
    return _as_int(value.get("start_ms")), _as_int(value.get("end_ms"))


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _join(items: list[str], separator: str = "、") -> str:
    return separator.join(item for item in items if item)


def _label_list(items: list[Any], key: str = "label") -> list[str]:
    labels: list[str] = []
    for item in items:
        if isinstance(item, dict):
            label = _as_str(item.get(key))
            if label:
                labels.append(label)
    return labels


def _scene_text(scene: dict[str, Any], utterances: list[dict[str, Any]],
                events: list[dict[str, Any]], changes: list[dict[str, Any]]) -> str:
    start, end = _span(scene.get("span"))
    scene_id = _as_str(scene.get("scene_id")) or "scene"
    role = _as_str(scene.get("narrative_role")) or "未知"
    tags = _join([_as_str(tag) for tag in _list(scene.get("tags"))])
    lines = [
        f"场景 {scene_id}，时间 {format_span(start, end)}，叙事角色：{role}"
        + (f"，标签：{tags}。" if tags else "。"),
    ]
    summary = _as_str(scene.get("summary"))
    if summary:
        lines.append(f"画面：{summary}")
    cross_modal = [_as_str(item) for item in _list(scene.get("cross_modal")) if _as_str(item)]
    if cross_modal:
        lines.append("跨模态：")
        lines.extend(f"- {item}" for item in cross_modal)
    dialogues = []
    for utterance in utterances:
        text = _as_str(utterance.get("text"))
        if not text:
            continue
        u_start, u_end = _span(utterance.get("span"))
        dialogues.append(f"  [{format_span(u_start, u_end)}] {text}")
    if dialogues:
        lines.append("对白：")
        lines.extend(dialogues)
    event_labels = _label_list(events)
    if event_labels:
        lines.append(f"声音事件：{'；'.join(event_labels)}")
    change_lines = []
    for change in changes:
        description = _as_str(change.get("description"))
        if not description:
            continue
        c_start, c_end = _span(change.get("span"))
        change_lines.append(f"- {description}（{format_span(c_start, c_end, millis=False)}）")
    if change_lines:
        lines.append("视觉变化：")
        lines.extend(change_lines)
    return "\n".join(lines)


def _overall_text(detail: dict[str, Any], index: dict[str, Any]) -> str:
    overall = _dict(detail.get("overall"))
    index_overall = _dict(index.get("overall"))

    def pick(*keys: str) -> str:
        for key in keys:
            value = _as_str(overall.get(key)) or _as_str(index_overall.get(key))
            if value:
                return value
        return ""

    title = pick("title")
    one_line = pick("one_line_summary")
    content_type = pick("content_type")
    summary = pick("summary")
    keywords = [str(item).strip() for item in _list(overall.get("keywords")) if str(item).strip()]
    if not keywords:
        keywords = [str(item).strip() for item in _list(index_overall.get("keywords")) if str(item).strip()]
    tone = [str(item).strip() for item in _list(overall.get("tone")) if str(item).strip()]
    if not tone:
        tone = [str(item).strip() for item in _list(index_overall.get("tone")) if str(item).strip()]

    lines: list[str] = ["整体分析"]
    if title:
        lines.append(f"标题：{title}")
    if one_line:
        lines.append(f"一句话摘要：{one_line}")
    if content_type:
        lines.append(f"类型：{content_type}")
    if tone:
        lines.append(f"情绪：{_join(tone)}")
    if keywords:
        lines.append(f"关键词：{_join(keywords)}")
    if summary:
        lines.append(f"完整摘要：{summary}")
    insights = [_as_str(item) for item in _list(overall.get("cross_modal_insights")) if _as_str(item)]
    if insights:
        lines.append("跨模态洞察：")
        lines.extend(f"- {item}" for item in insights)
    suggestions = []
    for item in _list(overall.get("editing_suggestions")):
        if not isinstance(item, dict):
            continue
        suggestion = _as_str(item.get("suggestion"))
        reason = _as_str(item.get("reason"))
        start, end = _span(item.get("span"))
        if not suggestion:
            continue
        prefix = f"[{format_span(start, end, millis=False)}] " if start is not None else ""
        suggestions.append(f"- {prefix}{suggestion}" + (f"（原因：{reason}）" if reason else ""))
    if suggestions:
        lines.append("剪辑建议：")
        lines.extend(suggestions)
    return "\n".join(lines)


def _scene_map(detail: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    scenes = [scene for scene in _list(detail.get("scenes")) if isinstance(scene, dict)]
    return scenes, {_as_str(scene.get("scene_id")): scene for scene in scenes}


def _scene_for_time(scenes: list[dict[str, Any]], start: int | None, end: int | None) -> dict[str, Any] | None:
    if start is None:
        return None
    end = start if end is None else end
    for scene in scenes:
        s_start, s_end = _span(scene.get("span"))
        if s_start is None or s_end is None:
            continue
        if start < s_end and s_start < end:
            return scene
    return None


def _frame_chunk_candidates(
    detail: dict[str, Any],
    scenes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    segments = _list(_dict(detail.get("dimensions")).get("visual", {}).get("segments"))
    for segment_index, segment in enumerate(segments):
        if not isinstance(segment, dict):
            continue
        segment_id = _as_str(segment.get("scene_id")) or _as_str(segment.get("segment_id"))
        scene = next((item for item in scenes if _as_str(item.get("scene_id")) == segment_id), None)
        scene = scene or (scenes[segment_index] if segment_index < len(scenes) else None)
        for frame_index, frame in enumerate(_list(segment.get("frames"))):
            if not isinstance(frame, dict):
                continue
            description = _as_str(frame.get("description"))
            if not description:
                continue
            reason = _as_str(frame.get("reason")) or "sample"
            highlight = bool(scene.get("highlight")) if scene else False
            if reason == "change":
                rank = 0
            elif highlight:
                rank = 1
            elif reason == "anchor":
                rank = 2
            else:
                rank = 3
            candidates.append(
                {
                    "segment_index": segment_index,
                    "frame_index": frame_index,
                    "segment": segment,
                    "frame": frame,
                    "scene": scene,
                    "description": description,
                    "rank": rank,
                }
            )
    return candidates


def _metadata(
    source_video: str,
    *,
    scene: dict[str, Any] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    metadata: dict[str, Any] = {"source_video": source_video}
    if scene:
        metadata.update(
            scene_id=_as_str(scene.get("scene_id")) or None,
            tags=[_as_str(tag) for tag in _list(scene.get("tags")) if _as_str(tag)],
            narrative_role=_as_str(scene.get("narrative_role")) or None,
            highlight=bool(scene.get("highlight")),
        )
    metadata.update({key: value for key, value in extra.items() if value is not None})
    return metadata


def _unique_key(key: str, used: set[str]) -> str:
    candidate = key
    counter = 2
    while candidate in used:
        candidate = f"{key}_{counter}"
        counter += 1
    used.add(candidate)
    return candidate


def build_chunks(
    detail: dict[str, Any],
    index: dict[str, Any],
    *,
    max_frame_chunks: int = 2000,
) -> ChunkBuildResult:
    warnings: list[dict[str, Any]] = []
    chunks: list[BuiltChunk] = []
    meta = _dict(detail.get("meta"))
    source_video = _as_str(meta.get("source_video")) or _as_str(
        index.get("source_video")
    )
    duration = _as_int(meta.get("duration_ms"))
    media_type = _as_str(meta.get("media_type")) or "video"
    is_image = media_type == "image"
    scenes, scenes_by_id = _scene_map(detail)
    dimensions = _dict(detail.get("dimensions"))
    utterances = [
        item for item in _list(_dict(dimensions.get("speech")).get("utterances")) if isinstance(item, dict)
    ]
    events = [
        item for item in _list(_dict(dimensions.get("audio")).get("events")) if isinstance(item, dict)
    ]
    changes = [
        item for item in _list(_dict(dimensions.get("visual")).get("changes")) if isinstance(item, dict)
    ]
    utterances_by_id = {_as_str(item.get("utterance_id")): item for item in utterances}
    events_by_id = {_as_str(item.get("event_id")): item for item in events}
    changes_by_id = {_as_str(item.get("change_id")): item for item in changes}
    utterance_scene: dict[str, dict[str, Any]] = {}
    event_scene: dict[str, dict[str, Any]] = {}
    for scene in scenes:
        scene_id = _as_str(scene.get("scene_id"))
        for utterance_id in _list(scene.get("utterance_ids")):
            utterance_scene[_as_str(utterance_id)] = scene
        for event_id in _list(scene.get("audio_event_ids")):
            event_scene[_as_str(event_id)] = scene

    # --- overall ---------------------------------------------------------
    overall_text = _overall_text(detail, index)
    if overall_text:
        chunks.append(
            BuiltChunk(
                chunk_key="overall",
                kind="overall",
                ref="/overall",
                text=overall_text,
                start_ms=None if is_image else 0,
                end_ms=None if is_image else duration,
                metadata={
                    "source_video": source_video,
                    "title": _as_str(_dict(detail.get("overall")).get("title")),
                    "content_type": _as_str(_dict(detail.get("overall")).get("content_type")),
                    "tone": _list(_dict(detail.get("overall")).get("tone")),
                    "keywords": _list(_dict(detail.get("overall")).get("keywords")),
                    **({"media_type": media_type} if is_image else {}),
                },
            )
        )

    # --- scenes ----------------------------------------------------------
    for scene_index, scene in enumerate(scenes):
        scene_id = _as_str(scene.get("scene_id"))
        scene_utterances = [
            utterances_by_id[uid]
            for uid in (_as_str(item) for item in _list(scene.get("utterance_ids")))
            if uid in utterances_by_id
        ]
        scene_events = [
            events_by_id[eid]
            for eid in (_as_str(item) for item in _list(scene.get("audio_event_ids")))
            if eid in events_by_id
        ]
        scene_changes = []
        for change in changes:
            if _as_str(change.get("scene_id")) == scene_id:
                scene_changes.append(change)
        text = _scene_text(scene, scene_utterances, scene_events, scene_changes)
        if not text:
            continue
        start, end = _span(scene.get("span"))
        chunks.append(
            BuiltChunk(
                chunk_key=_unique_key(f"scene_{scene_id or scene_index}", set()),
                kind="scene",
                ref=f"/scenes/{scene_index}",
                text=text,
                entity_id=scene_id or None,
                scene_id=scene_id or None,
                start_ms=start,
                end_ms=end,
                metadata=_metadata(source_video, scene=scene, modalities=_modalities(scene)),
            )
        )

    # --- utterances ------------------------------------------------------
    for utterance_index, utterance in enumerate(utterances):
        text = _as_str(utterance.get("text"))
        if not text:
            continue
        utterance_id = _as_str(utterance.get("utterance_id")) or f"uttr_{utterance_index + 1:04d}"
        scene = utterance_scene.get(utterance_id) or _scene_for_time(
            scenes, *_span(utterance.get("span"))
        )
        start, end = _span(utterance.get("span"))
        lines = [f"[{format_span(start, end)}] {text}"]
        if scene:
            summary = _as_str(scene.get("summary"))
            if summary:
                lines.append(f"场景：{summary}")
        chunks.append(
            BuiltChunk(
                chunk_key=_unique_key(utterance_id, set()),
                kind="utterance",
                ref=f"/dimensions/speech/utterances/{utterance_index}",
                text="\n".join(lines),
                entity_id=utterance_id,
                scene_id=_as_str(scene.get("scene_id")) if scene else None,
                start_ms=start,
                end_ms=end,
                metadata=_metadata(
                    source_video,
                    scene=scene,
                    modalities=["speech"],
                    language=_as_str(utterance.get("language")) or None,
                    status=_as_str(utterance.get("status")) or None,
                ),
            )
        )

    # --- key moments -----------------------------------------------------
    for moment_index, moment in enumerate(_list(detail.get("key_moments"))):
        if not isinstance(moment, dict):
            continue
        moment_id = _as_str(moment.get("moment_id")) or f"moment_{moment_index + 1:04d}"
        scene = scenes_by_id.get(_as_str(moment.get("scene_id")))
        start, end = _span(moment.get("span"))
        title = _as_str(moment.get("title"))
        description = _as_str(moment.get("description"))
        reason = _as_str(moment.get("reason"))
        modalities = [_as_str(item) for item in _list(moment.get("modalities")) if _as_str(item)]
        if not (title or description or reason):
            continue
        lines = [f"关键瞬间：{title}" if title else "关键瞬间"]
        if start is not None:
            lines.append(f"时间：{format_span(start, end)}")
        if description:
            lines.append(f"描述：{description}")
        if reason:
            lines.append(f"原因：{reason}")
        if modalities:
            lines.append(f"模态：{_join(modalities)}")
        if scene:
            summary = _as_str(scene.get("summary"))
            if summary:
                lines.append(f"场景：{summary}")
        chunks.append(
            BuiltChunk(
                chunk_key=_unique_key(moment_id, set()),
                kind="moment",
                ref=f"/key_moments/{moment_index}",
                text="\n".join(lines),
                entity_id=moment_id,
                scene_id=_as_str(moment.get("scene_id")) or None,
                start_ms=start,
                end_ms=end,
                metadata=_metadata(
                    source_video,
                    scene=scene,
                    modalities=modalities or None,
                    moment_ref=_as_str(moment.get("detail_ref")) or None,
                ),
            )
        )

    # --- frames ----------------------------------------------------------
    candidates = _frame_chunk_candidates(detail, scenes)
    if max_frame_chunks >= 0 and len(candidates) > max_frame_chunks:
        skipped = len(candidates) - max_frame_chunks
        keep = sorted(enumerate(candidates), key=lambda item: (item[1]["rank"], item[0]))[
            :max_frame_chunks
        ]
        kept_indices = {index for index, _ in keep}
        candidates = [item for index, item in enumerate(candidates) if index in kept_indices]
        warnings.append(
            {
                "code": "frame_chunks_truncated",
                "dimension": "ingest",
                "message": "帧语义块超过上限，优先保留变化帧、highlight 场景与锚点帧",
                "count": skipped,
            }
        )
    # Keep chronological order after quota selection.
    candidates.sort(key=lambda item: (item["segment_index"], item["frame_index"]))
    for candidate in candidates:
        segment_index = candidate["segment_index"]
        frame_index = candidate["frame_index"]
        segment = candidate["segment"]
        frame = candidate["frame"]
        scene = candidate["scene"]
        description = candidate["description"]
        frame_id = _as_str(frame.get("frame_id")) or f"f{int(frame.get('timestamp_ms') or 0):08d}"
        scene_id = _as_str(
            _dict(segment).get("scene_id") or _dict(segment).get("segment_id")
        ) or (_as_str(scene.get("scene_id")) if scene else "scene")
        timestamp = _as_int(frame.get("timestamp_ms")) or _as_int(frame.get("requested_ms"))
        lines = [f"[{format_ms(timestamp, millis=False)}] {description}"]
        if scene:
            summary = _as_str(scene.get("summary"))
            tags = _join([_as_str(tag) for tag in _list(scene.get("tags"))])
            if summary:
                lines.append(f"场景摘要：{summary}")
            if tags:
                lines.append(f"标签：{tags}")
        chunks.append(
            BuiltChunk(
                chunk_key=_unique_key(f"frame_{scene_id}_{frame_id}", set()),
                kind="frame",
                ref=f"/dimensions/visual/segments/{segment_index}/frames/{frame_index}",
                text="\n".join(lines),
                entity_id=frame_id,
                scene_id=scene_id,
                start_ms=timestamp,
                end_ms=timestamp,
                metadata=_metadata(
                    source_video,
                    scene=scene,
                    frame_id=frame_id,
                    reason=_as_str(frame.get("reason")) or None,
                    timestamp_ms=timestamp,
                    change_signal_id=_as_str(frame.get("change_signal_id")) or None,
                    modalities=["visual"],
                ),
            )
        )

    # --- audio events ----------------------------------------------------
    for event_index, event in enumerate(events):
        label = _as_str(event.get("label"))
        if not label:
            continue
        event_id = _as_str(event.get("event_id")) or f"event_{event_index + 1:04d}"
        start, end = _span(event.get("span"))
        scene = event_scene.get(event_id) or _scene_for_time(scenes, start, end)
        lines = [f"[{format_span(start, end)}] 声音事件：{label}"]
        if scene:
            summary = _as_str(scene.get("summary"))
            if summary:
                lines.append(f"场景：{summary}")
        alternatives = [
            _as_str(item.get("label")) for item in _list(event.get("alternatives")) if _as_str(item.get("label"))
        ]
        if alternatives:
            lines.append(f"近似类别：{_join(alternatives)}")
        chunks.append(
            BuiltChunk(
                chunk_key=_unique_key(event_id, set()),
                kind="audio_event",
                ref=f"/dimensions/audio/events/{event_index}",
                text="\n".join(lines),
                entity_id=event_id,
                scene_id=_as_str(scene.get("scene_id")) if scene else None,
                start_ms=start,
                end_ms=end,
                metadata=_metadata(
                    source_video,
                    scene=scene,
                    label=label,
                    score=event.get("score") if isinstance(event.get("score"), (int, float)) else None,
                    modalities=["audio"],
                ),
            )
        )

    # --- visual changes --------------------------------------------------
    frames_by_id: dict[str, dict[str, Any]] = {}
    for candidate in _frame_chunk_candidates(detail, scenes):
        frame = candidate["frame"]
        frame_id = _as_str(frame.get("frame_id"))
        if frame_id:
            frames_by_id[frame_id] = frame
    for change_index, change in enumerate(changes):
        description = _as_str(change.get("description"))
        if not description:
            continue
        change_id = _as_str(change.get("change_id")) or f"change_{change_index + 1:04d}"
        start, end = _span(change.get("span"))
        scene = scenes_by_id.get(_as_str(change.get("scene_id")))
        lines = [f"视觉变化：{description}", f"时间：{format_span(start, end)}"]
        frame_ids = [_as_str(item) for item in _list(change.get("frame_ids")) if _as_str(item)]
        frame_notes = []
        for frame_id in frame_ids:
            frame = frames_by_id.get(frame_id)
            frame_description = _as_str(frame.get("description")) if frame else ""
            frame_notes.append(f"{frame_id}" + (f"（{frame_description}）" if frame_description else ""))
        if frame_notes:
            lines.append(f"相关帧：{'；'.join(frame_notes)}")
        if scene:
            summary = _as_str(scene.get("summary"))
            if summary:
                lines.append(f"场景：{summary}")
        chunks.append(
            BuiltChunk(
                chunk_key=_unique_key(change_id, set()),
                kind="change",
                ref=f"/dimensions/visual/changes/{change_index}",
                text="\n".join(lines),
                entity_id=change_id,
                scene_id=_as_str(change.get("scene_id")) or None,
                start_ms=start,
                end_ms=end,
                metadata=_metadata(
                    source_video,
                    scene=scene,
                    frame_ids=frame_ids,
                    confidence=change.get("confidence")
                    if isinstance(change.get("confidence"), (int, float))
                    else None,
                    audio_event_ids=_list(change.get("audio_event_ids")) or None,
                    utterance_ids=_list(change.get("utterance_ids")) or None,
                    modalities=["visual"],
                ),
            )
        )

    # --- splitting + key uniqueness --------------------------------------
    used_keys: set[str] = set()
    final_chunks: list[BuiltChunk] = []
    for chunk in chunks:
        parts = split_text(chunk.text)
        if not parts:
            continue
        if len(parts) == 1:
            chunk.chunk_key = _unique_key(chunk.chunk_key, used_keys)
            final_chunks.append(chunk)
            continue
        for part_index, part in enumerate(parts, start=1):
            key = _unique_key(f"{chunk.chunk_key}#p{part_index}", used_keys)
            final_chunks.append(
                BuiltChunk(
                    chunk_key=key,
                    kind=chunk.kind,
                    ref=chunk.ref,
                    text=part,
                    entity_id=chunk.entity_id,
                    scene_id=chunk.scene_id,
                    start_ms=chunk.start_ms,
                    end_ms=chunk.end_ms,
                    metadata=dict(chunk.metadata),
                )
            )
    return ChunkBuildResult(chunks=final_chunks, warnings=warnings)


def _modalities(scene: dict[str, Any]) -> list[str]:
    modalities = ["visual"]
    if _list(scene.get("utterance_ids")):
        modalities.append("speech")
    if _list(scene.get("audio_event_ids")):
        modalities.append("audio")
    return modalities