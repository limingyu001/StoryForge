from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

# The registry is process-global even though callers construct short-lived
# instances. A single lock keeps concurrent imports from losing records.
_LOCK = threading.RLock()


class InstallRegistry:
    """Records which online effects have been installed into the local library.

    The file lives next to ``filters/``, ``transitions/`` and ``luts/`` so the
    installed state travels with the asset library directory.
    """

    FILENAME = ".installs.json"

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.path = self.root / self.FILENAME

    def load(self) -> dict[str, dict[str, dict[str, Any]]]:
        with _LOCK:
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {"filters": {}, "transitions": {}}
            if not isinstance(payload, dict):
                return {"filters": {}, "transitions": {}}
            filters = payload.get("filters")
            transitions = payload.get("transitions")
            return {
                "filters": filters if isinstance(filters, dict) else {},
                "transitions": (
                    transitions if isinstance(transitions, dict) else {}
                ),
            }

    def find_by_library_asset(
        self, library_asset_id: str
    ) -> tuple[str, str, dict[str, Any]] | None:
        payload = self.load()
        for kind in ("filters", "transitions"):
            for effect_id, record in payload.get(kind, {}).items():
                if not isinstance(record, dict):
                    continue
                if record.get("library_asset_id") == library_asset_id:
                    return kind, effect_id, record
        return None

    def find_by_effect(
        self, kind: str, effect_id: str
    ) -> dict[str, Any] | None:
        record = self.load().get(kind, {}).get(effect_id)
        return record if isinstance(record, dict) else None

    def record(
        self,
        kind: str,
        effect_id: str,
        *,
        library_asset_id: str,
        version: str | None,
        sha256: str,
        installed_at: str,
        files: list[str],
    ) -> None:
        with _LOCK:
            payload = self.load()
            payload.setdefault(kind, {})[effect_id] = {
                "library_asset_id": library_asset_id,
                "version": version,
                "sha256": sha256,
                "installed_at": installed_at,
                "files": files,
            }
            self._write(payload)

    def summary(self) -> dict[str, dict[str, dict[str, Any]]]:
        return self.load()

    def _write(self, payload: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(self.path.suffix + ".tmp")
        temp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp.replace(self.path)