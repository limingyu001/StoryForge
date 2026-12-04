"""Read-only adapter over the upstream index (docs section 3.5).

The index field layout belongs to the material-understanding agent, not to us.
This module only *consumes* it: it normalises a handful of common spellings
into a flat view used by the validator, fallback generator and orchestrator.

The director never fetches evidence outside the index. If a category of IDs is
not declared by the index at all, existence checks for that category are
skipped rather than guessed (see ``has_*`` flags) - guessing would either
reject valid plans or silently accept fabricated references.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

_ROLE_ORDER = {"开场": 0, "hook": 0, "opening": 0, "发展": 1, "build": 1,
               "高潮": 2, "turn": 2, "climax": 2, "结尾": 3, "outro": 3,
               "ending": 3}


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _first(mapping: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if mapping.get(key) is not None:
            return mapping[key]
    return default


def _as_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return default


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "y"}
    return bool(value)


@dataclass(frozen=True)
class MediaMeta:
    media_id: str
    duration_ms: int
    width: int = 1920
    height: int = 1080
    fps: int = 30
    has_audio: bool = True


@dataclass(frozen=True)
class SceneMeta:
    scene_id: str
    media_id: str
    start_ms: int
    end_ms: int
    narrative_role: str = ""
    highlight: bool = False

    @property
    def duration_ms(self) -> int:
        return max(0, self.end_ms - self.start_ms)

    @property
    def center_ms(self) -> int:
        return (self.start_ms + self.end_ms) // 2


@dataclass
class IndexView:
    media: dict[str, MediaMeta] = field(default_factory=dict)
    scenes: list[SceneMeta] = field(default_factory=list)
    scene_ids: set[str] = field(default_factory=set)
    moment_ids: set[str] = field(default_factory=set)
    utterance_ids: set[str] = field(default_factory=set)
    ownership: dict[str, str] = field(default_factory=dict)
    has_scenes: bool = False
    has_moments: bool = False
    has_utterances: bool = False
    truncated: bool = False
    generated_at_utc: str = ""
    index_hash: str = ""

    @property
    def total_source_ms(self) -> int:
        return sum(item.duration_ms for item in self.media.values())

    def media_ids(self) -> list[str]:
        return list(self.media)

    def duration_of(self, media_id: str) -> int | None:
        item = self.media.get(media_id)
        return item.duration_ms if item else None

    def owner_of(self, evidence_id: str) -> str | None:
        return self.ownership.get(evidence_id)

    def knows_id(self, evidence_id: str) -> bool | None:
        """True / False when the category is declared; None when unknown."""

        for declared, ids in (
            (self.has_scenes, self.scene_ids),
            (self.has_moments, self.moment_ids),
            (self.has_utterances, self.utterance_ids),
        ):
            if evidence_id in ids:
                return True
        if any(
            declared
            for declared in (self.has_scenes, self.has_moments, self.has_utterances)
        ):
            return False
        return None

    def scenes_for_media(self, media_id: str) -> list[SceneMeta]:
        return [scene for scene in self.scenes if scene.media_id == media_id]

    def ranked_scenes(self) -> list[SceneMeta]:
        """narrative_role order, highlight first inside each role (fallback 2.4)."""

        return sorted(
            self.scenes,
            key=lambda s: (
                _ROLE_ORDER.get(s.narrative_role.strip().lower(), 9),
                0 if s.highlight else 1,
                s.start_ms,
            ),
        )

    @classmethod
    def from_dict(cls, index: dict[str, Any]) -> IndexView:
        if not isinstance(index, dict) or not index:
            raise ValueError("index 为空或格式错误")

        view = cls()
        view.index_hash = hashlib.sha256(
            json.dumps(index, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
                "utf-8"
            )
        ).hexdigest()
        meta = _dict(index.get("meta"))
        view.generated_at_utc = str(
            _first(index, "generated_at_utc", "generated_at", default="")
            or _first(meta, "generated_at_utc", "generated_at", default="")
        )
        view.truncated = _as_bool(
            _first(index, "truncated", "is_truncated", default=False)
        )

        view._parse_scenes(index)
        view._parse_media(index)
        view._parse_moments(index)
        view._parse_utterances(index)
        return view

    # -- internal parsing -------------------------------------------------

    def _parse_scenes(self, index: dict[str, Any]) -> None:
        raw = _first(index, "scenes", "scene_index", "scene_list", default=None)
        if raw is None:
            overview = _dict(index.get("overview"))
            raw = overview.get("scenes")
        items = _list(raw)
        self.has_scenes = bool(items)
        for number, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                continue
            scene_id = str(_first(item, "scene_id", "id", default=f"scene_{number:04d}"))
            span = _dict(item.get("span"))
            start = _as_int(_first(item, "start_ms", "start", default=span.get("start_ms", 0)))
            end = _as_int(
                _first(
                    item,
                    "end_ms",
                    "end",
                    default=_first(span, "end_ms", "end", default=0),
                )
            )
            if end <= start:
                duration = _as_int(_first(item, "duration_ms", "duration", default=0))
                end = start + duration
            media_id = str(
                _first(item, "media_id", "source_id", "video_id", default="")
            )
            scene = SceneMeta(
                scene_id=scene_id,
                media_id=media_id,
                start_ms=start,
                end_ms=end,
                narrative_role=str(
                    _first(item, "narrative_role", "role", default="")
                ),
                highlight=_as_bool(
                    _first(item, "highlight", "is_highlight", "key", default=False)
                ),
            )
            self.scenes.append(scene)
            self.scene_ids.add(scene_id)
            if media_id:
                self.ownership[scene_id] = media_id

    def _parse_media(self, index: dict[str, Any]) -> None:
        raw = _first(
            index, "media", "media_files", "sources", "videos", "media_list", default=None
        )
        if raw is None:
            meta = _dict(index.get("meta"))
            raw = meta.get("media") or meta.get("media_files")
        items: list[Any] = _list(raw)
        if isinstance(raw, dict):
            items = [
                {"media_id": key, **(_dict(value))} for key, value in raw.items()
            ]

        for item in items:
            if not isinstance(item, dict):
                continue
            media_id = str(_first(item, "media_id", "id", "source_id", default=""))
            if not media_id:
                continue
            self.media[media_id] = MediaMeta(
                media_id=media_id,
                duration_ms=_as_int(
                    _first(item, "duration_ms", "duration", default=0)
                ),
                width=_as_int(_first(item, "width", default=1920), 1920),
                height=_as_int(_first(item, "height", default=1080), 1080),
                fps=_as_int(_first(item, "fps", default=30), 30),
                has_audio=_as_bool(_first(item, "has_audio", default=True)),
            )

        # Derive missing media entries and durations from scene evidence.
        for scene in self.scenes:
            if not scene.media_id:
                continue
            current = self.media.get(scene.media_id)
            if current is None:
                self.media[scene.media_id] = MediaMeta(
                    media_id=scene.media_id, duration_ms=scene.end_ms
                )
            elif current.duration_ms < scene.end_ms:
                self.media[scene.media_id] = MediaMeta(
                    media_id=scene.media_id,
                    duration_ms=scene.end_ms,
                    width=current.width,
                    height=current.height,
                    fps=current.fps,
                    has_audio=current.has_audio,
                )

    def _parse_moments(self, index: dict[str, Any]) -> None:
        raw = _first(index, "key_moments", "moments", "highlights", default=None)
        if raw is None:
            raw = _dict(index.get("overview")).get("key_moments")
        items = _list(raw)
        self.has_moments = bool(items)
        for number, item in enumerate(items, start=1):
            if isinstance(item, str):
                moment_id, media_id = item, ""
            elif isinstance(item, dict):
                moment_id = str(
                    _first(item, "moment_id", "id", default=f"moment_{number:04d}")
                )
                media_id = str(_first(item, "media_id", "source_id", default=""))
            else:
                continue
            self.moment_ids.add(moment_id)
            if media_id:
                self.ownership[moment_id] = media_id

    def _parse_utterances(self, index: dict[str, Any]) -> None:
        raw = _first(
            index, "utterances", "transcript_outline", "transcript", "speech", default=None
        )
        items = _list(raw)
        self.has_utterances = bool(items)
        for number, item in enumerate(items, start=1):
            if isinstance(item, str):
                utterance_id, media_id = item, ""
            elif isinstance(item, dict):
                utterance_id = str(
                    _first(item, "utterance_id", "id", default=f"uttr_{number:04d}")
                )
                media_id = str(_first(item, "media_id", "source_id", default=""))
            else:
                continue
            self.utterance_ids.add(utterance_id)
            if media_id:
                self.ownership[utterance_id] = media_id
