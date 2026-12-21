"""storage/model_settings.json: the single source of truth for model config.

FastAPI is the only writer. Both processes read through this store; a changed
mtime is picked up without a restart. Writes are atomic (temp file + replace)
under a process-wide lock, mirroring app/asset_library/installs.py.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from model_gateway.purposes import PURPOSE_ORDER

SCHEMA_VERSION = 1

_LOCK = threading.RLock()


def empty_settings() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "legacy_migrated_at": None,
        "legacy_sources": [],
        "purposes": {purpose: {} for purpose in PURPOSE_ORDER},
    }


def normalize_base_url(value: str | None) -> str:
    """Trim and drop a trailing slash. Empty stays empty."""

    text = str(value or "").strip()
    return text.rstrip("/")


def normalize_settings(payload: Any) -> dict[str, Any]:
    """Coerce any loaded JSON into the canonical shape."""

    base = empty_settings()
    if not isinstance(payload, dict):
        return base
    base["schema_version"] = int(payload.get("schema_version") or SCHEMA_VERSION)
    base["legacy_migrated_at"] = payload.get("legacy_migrated_at")
    sources = payload.get("legacy_sources")
    base["legacy_sources"] = list(sources) if isinstance(sources, list) else []
    purposes = payload.get("purposes")
    if isinstance(purposes, dict):
        for name in PURPOSE_ORDER:
            entry = purposes.get(name)
            if isinstance(entry, dict):
                base["purposes"][name] = dict(entry)
    return base


@dataclass
class StoreSnapshot:
    payload: dict[str, Any]
    mtime_ns: int | None

    def purpose(self, purpose: str) -> dict[str, Any]:
        entry = self.payload.get("purposes", {}).get(purpose)
        return dict(entry) if isinstance(entry, dict) else {}


class ModelSettingsStore:
    """File-backed settings store with mtime-based hot reload."""

    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)
        self._cached: StoreSnapshot | None = None

    # --- paths ---------------------------------------------------------

    @property
    def path(self) -> Path:
        return self._path

    def exists(self) -> bool:
        return self._path.is_file()

    # --- reading -------------------------------------------------------

    def _read_file(self) -> dict[str, Any]:
        try:
            raw = self._path.read_text(encoding="utf-8-sig")
        except OSError:
            return empty_settings()
        try:
            payload = json.loads(raw)
        except ValueError:
            return empty_settings()
        return normalize_settings(payload)

    def snapshot(self) -> StoreSnapshot:
        """Return the current settings, reloading only when mtime changed."""

        try:
            mtime = self._path.stat().st_mtime_ns
        except OSError:
            mtime = None
        with _LOCK:
            cached = self._cached
            if cached is not None and cached.mtime_ns == mtime:
                return cached
            payload = self._read_file() if mtime is not None else empty_settings()
            snapshot = StoreSnapshot(payload=payload, mtime_ns=mtime)
            self._cached = snapshot
            return snapshot

    def load(self) -> dict[str, Any]:
        """Uncached read, used by the write path and by tests."""

        with _LOCK:
            return self._read_file()

    def purpose(self, purpose: str) -> dict[str, Any]:
        return self.snapshot().purpose(purpose)

    def invalidate(self) -> None:
        with _LOCK:
            self._cached = None

    # --- writing -------------------------------------------------------

    def write_atomic(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Write the whole document atomically and refresh the cache."""

        normalized = normalize_settings(payload)
        text = json.dumps(normalized, ensure_ascii=False, indent=2) + "\n"
        with _LOCK:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(
                dir=str(self._path.parent), prefix=".model_settings-", suffix=".tmp"
            )
            temp_path = Path(temp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(text)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp_path, self._path)
            finally:
                if temp_path.exists():
                    try:
                        temp_path.unlink()
                    except OSError:
                        pass
            try:
                os.chmod(self._path, 0o600)
            except OSError:
                pass
            self._cached = None
        return normalized

    def save_purpose(self, purpose: str, entry: dict[str, Any]) -> dict[str, Any]:
        """Replace one purpose entry, preserving every other purpose."""

        with _LOCK:
            payload = self.load()
            payload.setdefault("purposes", {})[purpose] = dict(entry)
            return self.write_atomic(payload)

    def replace_purposes(self, entries: dict[str, dict[str, Any]]) -> dict[str, Any]:
        with _LOCK:
            payload = self.load()
            purposes = payload.setdefault("purposes", {})
            for purpose, entry in entries.items():
                purposes[purpose] = dict(entry)
            return self.write_atomic(payload)


_STORE: ModelSettingsStore | None = None
_STORE_LOCK = threading.Lock()


def configure_store(path: Path | str) -> ModelSettingsStore:
    """Bind the process-wide store to a path (called at app / engine startup)."""

    global _STORE
    with _STORE_LOCK:
        _STORE = ModelSettingsStore(path)
        return _STORE


def get_store() -> ModelSettingsStore:
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            raise RuntimeError(
                "model_gateway store is not configured; call configure_store(path) first"
            )
        return _STORE


def reset_store() -> None:
    """Test helper: drop the process-wide store binding."""

    global _STORE
    with _STORE_LOCK:
        _STORE = None


__all__ = [
    "ModelSettingsStore",
    "SCHEMA_VERSION",
    "StoreSnapshot",
    "configure_store",
    "empty_settings",
    "get_store",
    "normalize_base_url",
    "normalize_settings",
    "reset_store",
]
