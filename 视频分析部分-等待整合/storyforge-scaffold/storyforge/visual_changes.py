"""Deterministic, conservative validation of model-proposed visual changes."""

import math
import re
import unicodedata
from dataclasses import asdict

from .config import VisualConfig
from .contracts import Frame, Segment, TimeSpan, VisualChange

POLICY_VERSION = "visual-changes-v2"


def validate_policy(config: VisualConfig) -> int:
    value = config.change_min_confidence
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise RuntimeError("visual.change_min_confidence must be between 0 and 1")
    minimum = config.frame_interval_ms if config.change_min_span_ms is None else config.change_min_span_ms
    if type(minimum) is not int or minimum < 1:
        raise RuntimeError("visual.change_min_span_ms must be a positive integer")
    if type(config.change_max_frame_gap_ms) is not int or config.change_max_frame_gap_ms < 1:
        raise RuntimeError("visual.change_max_frame_gap_ms must be a positive integer")
    if type(config.model_temperature) not in (int, float) or not math.isfinite(config.model_temperature) or not 0 <= config.model_temperature < 2:
        raise RuntimeError("visual.model_temperature must be >= 0 and < 2")
    if type(config.enable_summary_cache) is not bool:
        raise RuntimeError("visual.enable_summary_cache must be boolean")
    if not isinstance(config.cache_namespace, str) or not config.cache_namespace.strip():
        raise RuntimeError("visual.cache_namespace must be nonempty text")
    return minimum


def _normalized(text):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text).casefold())


def parse_summary(payload: dict, segment: Segment, frames: list[Frame], config: VisualConfig):
    minimum = validate_policy(config)
    if not isinstance(payload, dict) or not isinstance(payload.get("summary"), str) or not payload["summary"].strip():
        raise RuntimeError("Visual summary must contain nonempty summary text")
    if not isinstance(payload.get("changes"), list):
        raise RuntimeError("Visual summary changes must be an array")
    known = {frame.frame_id: frame for frame in frames}
    if len(known) != len(frames) or any(not f.frame_id or not segment.span.start_ms <= f.timestamp_ms < segment.span.end_ms for f in frames):
        raise RuntimeError("Visual evidence frames have duplicate IDs or invalid timestamps")
    decisions, candidates = [], []
    for index, item in enumerate(payload["changes"]):
        decision = dict(candidate_index=index, status="rejected", reason="invalid_candidate")
        decisions.append(decision)
        if not isinstance(item, dict):
            continue
        score = item.get("confidence")
        if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1:
            decision["reason"] = "missing_or_invalid_confidence"
            continue
        decision["confidence"] = score
        if score < config.change_min_confidence:
            decision["reason"] = "low_confidence"
            continue
        start, end = item.get("start_ms"), item.get("end_ms")
        if type(start) is not int or type(end) is not int or not segment.span.start_ms <= start < end <= segment.span.end_ms:
            decision["reason"] = "invalid_span"
            continue
        decision["claimed_span"] = asdict(TimeSpan(start, end))
        description = item.get("description")
        if not isinstance(description, str) or not description.strip():
            decision["reason"] = "empty_description"
            continue
        refs = item.get("frame_ids")
        if not isinstance(refs, list) or any(not isinstance(ref, str) or ref not in known for ref in refs):
            decision["reason"] = "missing_or_unknown_frame_ids"
            continue
        refs = sorted(set(refs), key=lambda ref: (known[ref].timestamp_ms, ref))
        times = sorted({known[ref].timestamp_ms for ref in refs})
        if len(times) < 2:
            decision["reason"] = "insufficient_distinct_frames"
            continue
        if times[0] < start or times[-1] > end:
            decision["reason"] = "evidence_outside_claimed_span"
            continue
        if times[-1] - times[0] < minimum:
            decision["reason"] = "evidence_span_too_short"
            continue
        if any(b - a > config.change_max_frame_gap_ms for a, b in zip(times, times[1:])):
            decision["reason"] = "evidence_gap_too_large"
            continue
        descriptions = [known[ref].description for ref in refs]
        if any(not isinstance(text, str) or not text.strip() for text in descriptions):
            decision["reason"] = "missing_frame_description"
            continue
        if len({_normalized(text) for text in descriptions}) < 2:
            decision["reason"] = "identical_evidence_descriptions"
            continue
        # Canonical bracket from the actual cited frames, never invented nearest frames.
        change = VisualChange(TimeSpan(times[0], times[-1]), description.strip(), refs, float(score))
        decision["span"] = asdict(change.span)
        decision["frame_ids"] = refs
        candidates.append((change, decision))
    selected = []
    for change, decision in sorted(candidates, key=lambda pair: (
        -pair[0].confidence, pair[0].span.end_ms - pair[0].span.start_ms,
        pair[0].span.start_ms, pair[0].span.end_ms, pair[0].description, tuple(pair[0].frame_ids))):
        if any(change.span.start_ms < other.span.end_ms and other.span.start_ms < change.span.end_ms for other in selected):
            decision["reason"] = "duplicate_or_overlapping_change"
            continue
        selected.append(change)
        decision.update(status="accepted", reason="validated")
    selected.sort(key=lambda change: (change.span.start_ms, change.span.end_ms, change.description))
    return payload["summary"].strip(), selected, decisions
