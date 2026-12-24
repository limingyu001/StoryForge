"""storage/model_settings.json: the single source of truth for model config.

FastAPI is the only writer. Both processes read through this store; a changed
mtime is picked up without a restart. Writes are atomic (temp file + replace)
under a process-wide lock, mirroring app/asset_library/installs.py.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from model_gateway.purposes import PURPOSE_ORDER

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 2
ASSET_LIBRARY_SOURCES = ("none", "env_migration", "settings")

_LOCK = threading.RLock()


def empty_asset_library() -> dict[str, Any]:
    return {
        "base_url": "",
        "agent_key": "",
        "verify_tls": True,
        "host_header": "",
        "sources": {"base_url": "none", "agent_key": "none"},
        "migrated_at": None,
        "updated_at": None,
    }


def empty_settings() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "legacy_migrated_at": None,
        "legacy_sources": [],
        "purposes": {purpose: {} for purpose in PURPOSE_ORDER},
        "asset_library": empty_asset_library(),
    }


def normalize_base_url(value: str | None) -> str:
    """Trim and drop a trailing slash. Empty stays empty."""

    text = str(value or "").strip()
    return text.rstrip("/")


def _normalize_source(value: Any, *, has_value: bool) -> str:
    if not has_value:
        return "none"
    text = str(value or "").strip()
    if text in ASSET_LIBRARY_SOURCES:
        return text
    return "settings"


def _purpose_has_value(entry: dict[str, Any]) -> bool:
    return any(
        str(entry.get(key) or "").strip()
        for key in ("api_key", "model", "base_url")
    )


def normalize_asset_library(payload: Any) -> dict[str, Any]:
    """Coerce the asset_library section into its canonical shape."""

    base = empty_asset_library()
    if not isinstance(payload, dict):
        return base
    base_url = normalize_base_url(payload.get("base_url"))
    agent_key = str(payload.get("agent_key") or "").strip()
    raw_sources = payload.get("sources")
    sources = raw_sources if isinstance(raw_sources, dict) else {}
    raw_verify = payload.get("verify_tls")
    verify_tls = raw_verify if isinstance(raw_verify, bool) else True
    raw_host = payload.get("host_header")
    host_header = str(raw_host or "").strip() if isinstance(raw_host, str) else ""
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in host_header):
        host_header = ""
    base["base_url"] = base_url
    base["agent_key"] = agent_key
    base["verify_tls"] = verify_tls
    base["host_header"] = host_header
    base["sources"] = {
        "base_url": _normalize_source(
            sources.get("base_url"), has_value=bool(base_url)
        ),
        "agent_key": _normalize_source(
            sources.get("agent_key"), has_value=bool(agent_key)
        ),
    }
    migrated_at = payload.get("migrated_at")
    updated_at = payload.get("updated_at")
    base["migrated_at"] = (
        migrated_at.strip()
        if isinstance(migrated_at, str) and migrated_at.strip()
        else None
    )
    base["updated_at"] = (
        updated_at.strip()
        if isinstance(updated_at, str) and updated_at.strip()
        else None
    )
    return base


def normalize_settings(payload: Any) -> dict[str, Any]:
    """Coerce any loaded JSON into the canonical shape."""

    base = empty_settings()
    if not isinstance(payload, dict):
        return base
    base["schema_version"] = SCHEMA_VERSION
    base["legacy_migrated_at"] = payload.get("legacy_migrated_at")
    sources = payload.get("legacy_sources")
    base["legacy_sources"] = list(sources) if isinstance(sources, list) else []
    purposes = payload.get("purposes")
    if isinstance(purposes, dict):
        for name in PURPOSE_ORDER:
            entry = purposes.get(name)
            if isinstance(entry, dict):
                normalized_entry = dict(entry)
                normalized_entry["source"] = _normalize_source(
                    entry.get("source"), has_value=_purpose_has_value(entry)
                )
                base["purposes"][name] = normalized_entry
    base["asset_library"] = normalize_asset_library(payload.get("asset_library"))
    return base


@dataclass
class StoreSnapshot:
    payload: dict[str, Any]
    mtime_ns: int | None

    def purpose(self, purpose: str) -> dict[str, Any]:
        entry = self.payload.get("purposes", {}).get(purpose)
        return dict(entry) if isinstance(entry, dict) else {}

    def asset_library(self) -> dict[str, Any]:
        return normalize_asset_library(self.payload.get("asset_library"))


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

    def file_state(self) -> str:
        """Return 'missing', 'invalid' or 'ok' without mutating the cache."""

        if not self._path.is_file():
            return "missing"
        try:
            raw = self._path.read_text(encoding="utf-8-sig")
        except OSError:
            return "invalid"
        try:
            payload = json.loads(raw)
        except ValueError:
            return "invalid"
        return "ok" if isinstance(payload, dict) else "invalid"

    # --- reading -------------------------------------------------------

    def _read_file(self) -> dict[str, Any]:
        try:
            raw = self._path.read_text(encoding="utf-8-sig")
        except OSError:
            return empty_settings()
        try:
            payload = json.loads(raw)
        except ValueError:
            logger.warning(
                "Settings file %s is not valid JSON; treating settings as unconfigured",
                self._path,
            )
            return empty_settings()
        if not isinstance(payload, dict):
            logger.warning(
                "Settings file %s does not contain a JSON object; treating settings as unconfigured",
                self._path,
            )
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

    def asset_library(self) -> dict[str, Any]:
        return self.snapshot().asset_library()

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

    def save_asset_library(self, entry: dict[str, Any]) -> dict[str, Any]:
        """Replace the asset_library section, preserving model purposes."""

        with _LOCK:
            payload = self.load()
            payload["asset_library"] = normalize_asset_library(entry)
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
    "ASSET_LIBRARY_SOURCES",
    "ModelSettingsStore",
    "SCHEMA_VERSION",
    "StoreSnapshot",
    "configure_store",
    "empty_asset_library",
    "empty_settings",
    "get_store",
    "normalize_asset_library",
    "normalize_base_url",
    "normalize_settings",
    "reset_store",
]
