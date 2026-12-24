"""Hybrid retrieval over the local asset library index.

Candidate recall runs entirely against local SQLite rows: hard structured
filters, keyword scoring, optional embedding cosine, cross-project usage
demotion and project/date tie jitter. Cards are fixed-size pages (Top 6) with
an opaque cursor; nothing here depends on the upstream asset total.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

import numpy as np

from app.asset_library.index_store import (
    AssetRecord,
    LocalLibraryIndex,
    as_utc,
    resolve_embedding_runtime,
    utc_now,
)

CARD_LIMIT = 6
MAX_PER_GENRE = 2
SUMMARY_TARGET_CHARS = 120
USAGE_DECAY_DAYS = 7.0
USAGE_PENALTY_PER_PROJECT = 0.2
USAGE_PENALTY_CAP = 0.6
USAGE_MAX_AGE_DAYS = 30.0

_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_SPLIT_RE = re.compile(r"[,，、/|;；\s]+")

_NUMERIC_FILTERS = {"bpm", "bpm_min", "bpm_max", "duration_min_ms", "duration_max_ms"}
_STRING_FILTERS = {"genre", "mood", "category", "family", "style"}


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return float(value)
    if isinstance(value, str):
        try:
            parsed = float(value.strip())
        except ValueError:
            return None
        if math.isfinite(parsed):
            return parsed
    return None


def normalize_filters(raw: dict[str, Any] | None) -> dict[str, Any]:
    filters: dict[str, Any] = {}
    if not isinstance(raw, dict):
        return filters
    for key in _STRING_FILTERS:
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            filters[key] = value.strip()
    for key in _NUMERIC_FILTERS:
        value = raw.get(key)
        if value is None or value == "":
            continue
        parsed = _as_number(value)
        if parsed is None:
            continue
        filters[key] = int(parsed) if key.startswith("duration") else parsed
    tags_value = raw.get("tags")
    tags: list[str] = []
    if isinstance(tags_value, str):
        tags = [part.strip() for part in _SPLIT_RE.split(tags_value) if part.strip()]
    elif isinstance(tags_value, (list, tuple, set)):
        tags = [str(part).strip() for part in tags_value if str(part).strip()]
    if tags:
        filters["tags"] = tags
    if "bpm" in filters and "bpm_min" not in filters and "bpm_max" not in filters:
        exact = float(filters["bpm"])
        filters["bpm_min"] = exact - 0.5
        filters["bpm_max"] = exact + 0.5
        filters.pop("bpm", None)
    return filters


def _structured_values(structured: dict[str, Any]) -> list[str]:
    values: list[str] = []
    for value in structured.values():
        if value is None:
            continue
        if isinstance(value, (list, tuple)):
            values.extend(str(item) for item in value)
        elif isinstance(value, dict):
            values.extend(str(item) for item in value.values())
        else:
            values.append(str(value))
    return values


def _genre_of(structured: dict[str, Any]) -> str | None:
    value = structured.get("genre")
    if value is None:
        return None
    text = str(value).strip().casefold()
    return text or None


def _split_values(value: Any) -> list[str]:
    if value is None:
        return []
    return [part.casefold() for part in _SPLIT_RE.split(str(value)) if part.strip()]


def matches_filters(record: AssetRecord, filters: dict[str, Any]) -> bool:
    """Explicit hard filters exclude assets that do not carry the field."""

    if not filters:
        return True
    structured = record.structured or {}
    if "genre" in filters:
        genre_value = structured.get("genre")
        if genre_value is None or not str(genre_value).strip():
            return False
        parts = _split_values(genre_value)
        wanted = str(filters["genre"]).strip().casefold()
        if wanted not in parts and wanted not in str(genre_value).casefold():
            return False
    if "mood" in filters:
        mood_value = structured.get("mood")
        if mood_value is None or not str(mood_value).strip():
            return False
        wanted = str(filters["mood"]).strip().casefold()
        mood_text = str(mood_value).casefold()
        if wanted not in mood_text and not any(wanted in part for part in _split_values(mood_value)):
            return False
    if "bpm_min" in filters or "bpm_max" in filters:
        bpm = _as_number(structured.get("bpm"))
        if bpm is None:
            return False
        if "bpm_min" in filters and bpm < float(filters["bpm_min"]):
            return False
        if "bpm_max" in filters and bpm > float(filters["bpm_max"]):
            return False
    if "duration_min_ms" in filters or "duration_max_ms" in filters:
        duration = record.duration_ms
        if duration is None:
            return False
        if "duration_min_ms" in filters and duration < int(filters["duration_min_ms"]):
            return False
        if "duration_max_ms" in filters and duration > int(filters["duration_max_ms"]):
            return False
    if "category" in filters:
        category = record.manifest_category or structured.get("manifest_category") or structured.get("category")
        if category is None or not str(category).strip():
            return False
        if str(category).strip().casefold() != str(filters["category"]).strip().casefold():
            return False
    if "family" in filters:
        family = structured.get("family")
        if family is None or not str(family).strip():
            return False
        if str(family).strip().casefold() != str(filters["family"]).strip().casefold():
            return False
    if "style" in filters:
        style = structured.get("style")
        if style is None or not str(style).strip():
            return False
        if str(style).strip().casefold() != str(filters["style"]).strip().casefold():
            return False
    if "tags" in filters:
        if not record.tags:
            return False
        tag_set = {str(tag).strip().casefold() for tag in record.tags}
        for wanted in filters["tags"]:
            if str(wanted).strip().casefold() not in tag_set:
                return False
    return True


def intent_tokens(intent: str, *, limit: int = 48) -> list[str]:
    text = str(intent or "").casefold()
    tokens: list[str] = []

    def add(token: str) -> None:
        token = token.strip()
        if token and token not in tokens:
            tokens.append(token)

    for match in _TOKEN_RE.findall(text):
        if _CJK_RE.search(match):
            if len(match) <= 4:
                add(match)
            if len(match) >= 2:
                for index in range(len(match) - 1):
                    add(match[index : index + 2])
        else:
            if len(match) >= 2 or len(text.strip()) <= 1:
                add(match)
    if not tokens and text.strip():
        add(text.strip())
    return tokens[:limit]


def summary_keywords(intent: str) -> list[str]:
    text = str(intent or "").casefold()
    keywords: list[str] = []
    for match in _TOKEN_RE.findall(text):
        if _CJK_RE.search(match):
            if len(match) >= 2:
                keywords.append(match)
                if len(match) > 2:
                    for index in range(len(match) - 1):
                        keywords.append(match[index : index + 2])
        elif len(match) >= 2:
            keywords.append(match)
    unique = []
    for keyword in sorted(keywords, key=lambda item: (-len(item), item)):
        if keyword not in unique:
            unique.append(keyword)
    return unique


def build_summary(description: str | None, intent: str, *, target: int = SUMMARY_TARGET_CHARS) -> str:
    """~120-char summary centred on an intent keyword hit instead of blind prefix."""

    text = str(description or "").strip()
    if len(text) <= target:
        return text
    haystack = text.casefold()
    best_pos: int | None = None
    best_len = 0
    for keyword in summary_keywords(intent):
        pos = haystack.find(keyword)
        if pos < 0:
            continue
        if len(keyword) > best_len or (
            len(keyword) == best_len and (best_pos is None or pos < best_pos)
        ):
            best_pos = pos
            best_len = len(keyword)
    if best_pos is None:
        return text[:target].rstrip() + "…"
    content_target = max(20, target - 2)
    start = max(0, best_pos - max(0, (content_target - best_len) // 2))
    start = min(start, max(0, len(text) - content_target))
    end = min(len(text), start + content_target)
    snippet = text[start:end]
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{snippet}{suffix}"


def _lexical_score(record: AssetRecord, tokens: list[str]) -> tuple[float, list[tuple[str, float]]]:
    if not tokens:
        return 0.0, []
    name = record.name.casefold()
    description = record.description.casefold()
    tags = " ".join(record.tags).casefold()
    structured = " ".join(_structured_values(record.structured or {})).casefold()
    search_text = record.search_text or ""
    total = 0.0
    hits: list[tuple[str, float]] = []
    for token in tokens:
        weight = 0.0
        if token in name:
            weight = 3.0
        elif token in tags:
            weight = 2.5
        elif token in structured:
            weight = 2.0
        elif token in description:
            weight = 1.0
        elif token in search_text:
            weight = 0.5
        if weight > 0:
            total += weight
            hits.append((token, weight))
    score = min(1.0, total / (max(1, len(tokens)) * 3.0))
    return score, hits


def _query_signature(
    *,
    project_id: str,
    date_str: str,
    intent: str,
    asset_type: str | None,
    filters: dict[str, Any],
    diversity: bool = True,
    exclude_project_imported: bool = True,
) -> str:
    payload = {
        "v": 1,
        "project_id": project_id or "",
        "date": date_str,
        "intent": str(intent or "").strip().casefold(),
        "type": asset_type or "",
        "filters": filters,
        "diversity": bool(diversity),
        "exclude_project_imported": bool(exclude_project_imported),
    }
    return hashlib.sha256(_json_dump(payload).encode("utf-8")).hexdigest()


def encode_cursor(offset: int, signature: str) -> str:
    payload = _json_dump({"v": 1, "o": int(offset), "s": signature}).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_cursor(cursor: str, signature: str) -> int:
    if not cursor:
        return 0
    try:
        padding = "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(cursor + padding)
        payload = json.loads(raw.decode("utf-8"))
    except Exception as error:
        raise ValueError("cursor 无效") from error
    if (
        not isinstance(payload, dict)
        or payload.get("v") != 1
        or not isinstance(payload.get("o"), int)
        or payload["o"] < 0
        or payload.get("s") != signature
    ):
        raise ValueError("cursor 与当前搜索条件不匹配，请去掉 cursor 重新搜索")
    return int(payload["o"])


def _usage_penalty(
    usage: list[tuple[str, str, datetime]],
    *,
    now: datetime,
) -> tuple[float, bool]:
    penalty = 0.0
    recent = False
    for _project_id, used_at in usage:
        age_days = max(0.0, (now - used_at).total_seconds() / 86400.0)
        if age_days > USAGE_MAX_AGE_DAYS:
            continue
        recent = True
        penalty += USAGE_PENALTY_PER_PROJECT * math.exp(-age_days / USAGE_DECAY_DAYS)
    return min(USAGE_PENALTY_CAP, penalty), recent


def _jitter(project_id: str, date_str: str, asset_id: str) -> float:
    digest = hashlib.sha256(
        f"{project_id}|{date_str}|{asset_id}".encode("utf-8")
    ).hexdigest()
    return int(digest[:8], 16) / float(0x100000000)


def _recall_reason(
    *,
    vector_score: float | None,
    hits: list[tuple[str, float]],
    filters: dict[str, Any],
    penalty: float,
    recent_used: bool,
) -> str:
    parts: list[str] = []
    if vector_score is not None:
        parts.append(f"语义相似度 {vector_score:.2f}")
    if hits:
        ordered = sorted(hits, key=lambda pair: (-pair[1], -len(pair[0]), pair[0]))
        display: list[str] = []
        for token, _weight in ordered:
            if token not in display:
                display.append(token)
            if len(display) >= 4:
                break
        parts.append("关键词命中：" + "、".join(display))
    if filters:
        filter_bits = [
            f"{key}={value}"
            for key, value in sorted(filters.items())
            if key not in {"bpm_min", "bpm_max", "duration_min_ms", "duration_max_ms"}
        ]
        if "bpm_min" in filters or "bpm_max" in filters:
            filter_bits.append(
                "bpm="
                + "-".join(
                    str(filters[key])
                    for key in ("bpm_min", "bpm_max")
                    if key in filters
                )
            )
        if "duration_min_ms" in filters or "duration_max_ms" in filters:
            filter_bits.append(
                "duration_ms="
                + "-".join(
                    str(filters[key])
                    for key in ("duration_min_ms", "duration_max_ms")
                    if key in filters
                )
            )
        parts.append("结构化命中：" + ", ".join(filter_bits))
    if recent_used or penalty > 0:
        parts.append("跨项目近期用过，已降权")
    return "；".join(parts) if parts else "本地召回"


def hybrid_search(
    *,
    store: LocalLibraryIndex,
    settings: Any,
    intent: str,
    asset_type: str | None = None,
    raw_filters: dict[str, Any] | None = None,
    project_id: str = "",
    excluded_ids: set[str] | None = None,
    cursor: str | None = None,
    stale: bool = False,
    now: datetime | None = None,
    diversity: bool = True,
    exclude_project_imported: bool = True,
) -> dict[str, Any]:
    intent = str(intent or "").strip()
    if not intent:
        raise ValueError("intent 必填：请用自然语言写清素材用途、风格、情绪、节奏或时长")
    filters = normalize_filters(raw_filters)
    now_utc = as_utc(now) or utc_now()
    date_str = now_utc.astimezone(timezone.utc).strftime("%Y-%m-%d")
    signature = _query_signature(
        project_id=project_id,
        date_str=date_str,
        intent=intent,
        asset_type=asset_type,
        filters=filters,
        diversity=diversity,
        exclude_project_imported=exclude_project_imported,
    )
    offset = decode_cursor(cursor, signature) if cursor else 0

    runtime = resolve_embedding_runtime(settings)
    degraded_reason: str | None = None
    query_vector = None
    vectors: dict[str, np.ndarray] = {}
    if runtime.available:
        try:
            backfill = store.recompute_embeddings(runtime=runtime, limit=256)
            if backfill.get("degraded"):
                degraded_reason = str(backfill.get("reason") or "embedding_unavailable")
            query_vector_raw = runtime.embed([intent], "query")[0]
            query_vector = np.asarray(query_vector_raw, dtype=np.float32)
            vectors = store.load_vectors(runtime.signature)
        except Exception as error:
            degraded_reason = str(error) or type(error).__name__
            query_vector = None
            vectors = {}
    else:
        degraded_reason = runtime.reason or "embedding_not_configured"

    records = store.load_records(asset_type=asset_type)
    excluded = set(excluded_ids or set())
    if exclude_project_imported:
        excluded |= store.project_used_ids(project_id)
    usage_map: dict[str, list[tuple[str, str, datetime]]] = defaultdict(list)
    if diversity:
        for asset_id, used_project_id, used_at in store.all_usage():
            usage_map[asset_id].append((used_project_id, used_at))
    tokens = intent_tokens(intent)

    ranked: list[dict[str, Any]] = []
    for record in records:
        if record.id in excluded:
            continue
        if not matches_filters(record, filters):
            continue
        lexical_score, hits = _lexical_score(record, tokens)
        vector_score: float | None = None
        if query_vector is not None:
            vector = vectors.get(record.id)
            if vector is not None and vector.shape[0] == query_vector.shape[0]:
                cosine = float(np.dot(query_vector, vector))
                vector_score = max(0.0, min(1.0, cosine))
        if vector_score is not None:
            base_score = 0.65 * vector_score + 0.35 * lexical_score
        else:
            base_score = lexical_score
        if base_score <= 0:
            continue
        if diversity:
            penalty, recent_used = _usage_penalty(
                usage_map.get(record.id, []), now=now_utc
            )
            final_score = base_score - penalty
            if final_score <= 0:
                final_score = 1e-6
            jitter = _jitter(project_id, date_str, record.id)
        else:
            penalty = 0.0
            recent_used = False
            final_score = base_score
            jitter = 0.0
        ranked.append(
            {
                "record": record,
                "score": final_score,
                "base_score": base_score,
                "vector_score": vector_score,
                "hits": hits,
                "penalty": penalty,
                "recent_used": recent_used,
                "jitter": jitter,
                "recall_reason": _recall_reason(
                    vector_score=vector_score,
                    hits=hits,
                    filters=filters,
                    penalty=penalty,
                    recent_used=recent_used,
                ),
            }
        )

    if diversity:
        ranked.sort(
            key=lambda entry: (
                -round(entry["score"], 6),
                entry["jitter"],
                entry["record"].id,
            )
        )
    else:
        ranked.sort(
            key=lambda entry: (-round(entry["score"], 6), entry["record"].id)
        )

    selected: list[dict[str, Any]] = []
    genre_counts: dict[str, int] = {}
    index = offset
    while index < len(ranked) and len(selected) < CARD_LIMIT:
        entry = ranked[index]
        if diversity:
            genre = _genre_of(entry["record"].structured or {})
            if genre and genre_counts.get(genre, 0) >= MAX_PER_GENRE:
                index += 1
                continue
            selected.append(entry)
            if genre:
                genre_counts[genre] = genre_counts.get(genre, 0) + 1
        else:
            selected.append(entry)
        index += 1
    next_offset = index
    has_more = next_offset < len(ranked)
    next_cursor = encode_cursor(next_offset, signature) if has_more else None

    items = []
    for entry in selected:
        record: AssetRecord = entry["record"]
        items.append(
            {
                "library_asset_id": record.id,
                "type": record.type,
                "name": record.name,
                "description": build_summary(record.description, intent),
                "tags": record.tags[:8],
                "duration_ms": record.duration_ms,
                "structured": record.structured,
                "recall_reason": entry["recall_reason"],
            }
        )

    return {
        "items": items,
        "has_more": has_more,
        "next_cursor": next_cursor,
        "candidate_count": len(ranked),
        "degraded": degraded_reason is not None,
        "degraded_reason": degraded_reason,
        "filters_applied": filters,
        "stale": bool(stale),
        "diversity": bool(diversity),
    }
