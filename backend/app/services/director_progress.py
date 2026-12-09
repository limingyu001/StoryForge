"""In-process progress for one director conversation turn.

The turn is still synchronous, but the client can poll this registry while the
request is running and show what the director is doing (intent parsing, which
act is being re-planned, applying, ...). This is action-level progress, not
the model's private reasoning. P1 assumes a single uvicorn worker.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

_MAX_ENTRIES = 64
_TTL_SECONDS = 15 * 60


@dataclass
class TurnProgress:
    session_id: str
    client_message_id: str | None
    stage: str = "receiving"
    message: str = "正在处理"
    done: bool = False
    error: str | None = None
    started_monotonic: float = field(default_factory=time.monotonic)
    finished_monotonic: float | None = None

    @property
    def elapsed_ms(self) -> int:
        end = self.finished_monotonic or time.monotonic()
        return max(0, int((end - self.started_monotonic) * 1000))

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "client_message_id": self.client_message_id,
            "stage": self.stage,
            "message": self.message,
            "elapsed_ms": self.elapsed_ms,
            "done": self.done,
            "error": self.error,
        }


class ProgressRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, str], TurnProgress] = {}

    @staticmethod
    def _key(session_id: str, client_message_id: str | None) -> tuple[str, str]:
        return session_id, client_message_id or "-"

    def _prune_locked(self) -> None:
        now = time.monotonic()
        stale = [
            key
            for key, entry in self._entries.items()
            if now - entry.started_monotonic > _TTL_SECONDS
        ]
        for key in stale:
            self._entries.pop(key, None)
        if len(self._entries) > _MAX_ENTRIES:
            ordered = sorted(
                self._entries.items(),
                key=lambda item: item[1].started_monotonic,
            )
            for key, _entry in ordered[: len(self._entries) - _MAX_ENTRIES]:
                self._entries.pop(key, None)

    def start(
        self, session_id: str, client_message_id: str | None
    ) -> None:
        key = self._key(session_id, client_message_id)
        with self._lock:
            self._prune_locked()
            self._entries[key] = TurnProgress(
                session_id=session_id,
                client_message_id=client_message_id,
                stage="receiving",
                message="正在接收你的修改",
            )

    def update(
        self,
        session_id: str,
        client_message_id: str | None,
        stage: str,
        message: str,
    ) -> None:
        key = self._key(session_id, client_message_id)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                entry = TurnProgress(
                    session_id=session_id,
                    client_message_id=client_message_id,
                )
                self._entries[key] = entry
            if entry.done:
                return
            entry.stage = stage
            entry.message = message

    def finish(
        self,
        session_id: str,
        client_message_id: str | None,
        *,
        error: str | None = None,
    ) -> None:
        key = self._key(session_id, client_message_id)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                entry = TurnProgress(
                    session_id=session_id,
                    client_message_id=client_message_id,
                )
                self._entries[key] = entry
            entry.done = True
            entry.finished_monotonic = time.monotonic()
            entry.error = error
            entry.stage = "failed" if error else "done"
            entry.message = "处理失败" if error else "完成"

    def get(
        self, session_id: str, client_message_id: str | None = None
    ) -> dict[str, Any] | None:
        key = self._key(session_id, client_message_id)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None and client_message_id is None:
                candidates = [
                    value
                    for value in self._entries.values()
                    if value.session_id == session_id
                ]
                # Dict insertion order: the last matching entry is the most
                # recent turn for this session.
                entry = candidates[-1] if candidates else None
            return entry.to_dict() if entry is not None else None


progress_registry = ProgressRegistry()

__all__ = [
    "ProgressRegistry",
    "TurnProgress",
    "progress_registry",
]