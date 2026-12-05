from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.effect_library.lut import LutError, parse_cube
from app.effect_library.schemas import FilterManifest, TransitionManifest

logger = logging.getLogger(__name__)

MAX_MANIFEST_BYTES = 512 * 1024
PACKAGE_ROOT = Path(__file__).resolve().parent


class EffectLibrary:
    """Loads built-in and user/library filter and transition manifests.

    Manifests are deliberately declarative JSON: filters are color matrices /
    channel curves, transitions reference a small router of built-in renderer
    primitives. No manifest can execute code, which keeps a later online
    library safe to download and cache locally.
    """

    def __init__(
        self,
        *,
        filters_dirs: list[Path],
        transitions_dirs: list[Path],
    ) -> None:
        self.filters_dirs = filters_dirs
        self.transitions_dirs = transitions_dirs
        self.filters: dict[str, dict[str, Any]] = {}
        self.transitions: dict[str, dict[str, Any]] = {}
        self.errors: list[str] = []
        self._signature: tuple[Any, ...] | None = None
        self._lock = threading.RLock()

    def _dir_signature(self, path: Path) -> tuple[str, int, int]:
        try:
            stat = path.stat()
        except OSError:
            return (str(path), -1, -1)
        return (str(path), stat.st_mtime_ns, stat.st_size)

    def _current_signature(self) -> tuple[Any, ...]:
        return tuple(
            self._dir_signature(path)
            for path in [*self.filters_dirs, *self.transitions_dirs]
        ) + tuple(
            (str(path / entry.name), entry.stat().st_mtime_ns, entry.stat().st_size)
            for path in [*self.filters_dirs, *self.transitions_dirs]
            if path.is_dir()
            for entry in sorted(path.glob("*.json"))
            if entry.is_file()
        )

    def ensure_loaded(self) -> None:
        signature = self._current_signature()
        with self._lock:
            if signature == self._signature:
                return
            self._load()
            self._signature = signature

    def _load(self) -> None:
        filters: dict[str, dict[str, Any]] = {}
        transitions: dict[str, dict[str, Any]] = {}
        errors: list[str] = []
        for directory, source, allowed_root in [
            (
                self.filters_dirs[0],
                "builtin",
                PACKAGE_ROOT / "manifests",
            ),
            *[
                (path, "library", path.parent)
                for path in self.filters_dirs[1:]
            ],
        ]:
            self._load_filters(directory, source, allowed_root, filters, errors)
        for directory, source in [
            (self.transitions_dirs[0], "builtin"),
            *[(path, "library") for path in self.transitions_dirs[1:]],
        ]:
            self._load_transitions(directory, source, transitions, errors)
        self.filters = filters
        self.transitions = transitions
        self.errors = errors

    def filter_lut_bytes(self, filter_type: str) -> bytes | None:
        self.ensure_loaded()
        spec = self.filters.get(filter_type)
        if spec is None:
            return None
        lut = spec.get("_lut")
        return None if lut is None else lut.rgba_bytes()

    def _read_json(self, path: Path, errors: list[str]) -> Any | None:
        try:
            if path.stat().st_size > MAX_MANIFEST_BYTES:
                errors.append(f"{path.name}: manifest 超过 512 KB")
                return None
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            errors.append(f"{path.name}: {exc}")
            return None

    def _load_filters(
        self,
        directory: Path,
        source: str,
        allowed_root: Path,
        target: dict[str, dict[str, Any]],
        errors: list[str],
    ) -> None:
        if not directory.is_dir():
            return
        for path in sorted(directory.glob("*.json")):
            payload = self._read_json(path, errors)
            if payload is None:
                continue
            try:
                manifest = FilterManifest.model_validate(payload)
            except ValidationError as exc:
                errors.append(f"{path.name}: {_validation_message(exc)}")
                continue
            except ValueError as exc:
                errors.append(f"{path.name}: {exc}")
                continue
            if manifest.id in target:
                errors.append(f"{path.name}: 滤镜 ID 重复：{manifest.id}")
                continue
            spec = manifest.spec(source=source)
            lut_path = manifest.renderer.lut
            if lut_path:
                try:
                    spec["_lut"] = self._load_lut(
                        path, lut_path, allowed_root
                    )
                    spec["renderer"].pop("lut", None)
                    spec["renderer"]["lut_size"] = spec["_lut"].size
                except LutError as exc:
                    errors.append(f"{path.name}: {exc}")
                    continue
            target[manifest.id] = spec

    @staticmethod
    def _load_lut(manifest_path: Path, reference: str, allowed_root: Path):
        candidate = Path(reference)
        if candidate.is_absolute():
            raise LutError("LUT 路径必须相对 manifest 文件")
        resolved = (manifest_path.parent / candidate).resolve()
        root = allowed_root.resolve()
        if not resolved.is_relative_to(root):
            raise LutError("LUT 路径越界")
        if not resolved.is_file():
            raise LutError(f"LUT 文件不存在：{reference}")
        return parse_cube(resolved)

    def _load_transitions(
        self,
        directory: Path,
        source: str,
        target: dict[str, dict[str, Any]],
        errors: list[str],
    ) -> None:
        if not directory.is_dir():
            return
        for path in sorted(directory.glob("*.json")):
            payload = self._read_json(path, errors)
            if payload is None:
                continue
            try:
                manifest = TransitionManifest.model_validate(payload)
            except ValidationError as exc:
                errors.append(f"{path.name}: {_validation_message(exc)}")
                continue
            except ValueError as exc:
                errors.append(f"{path.name}: {exc}")
                continue
            if manifest.type in target:
                errors.append(f"{path.name}: 转场 ID 重复：{manifest.type}")
                continue
            target[manifest.type] = manifest.spec(source=source)


def _validation_message(exc: ValidationError) -> str:
    messages = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ()))
        messages.append(f"{location}: {error.get('msg')}")
    return "；".join(messages) or "manifest 校验失败"


_library: EffectLibrary | None = None
_library_lock = threading.Lock()


def build_effect_library(user_root: Path | None) -> EffectLibrary:
    filters_dirs = [PACKAGE_ROOT / "manifests" / "filters"]
    transitions_dirs = [PACKAGE_ROOT / "manifests" / "transitions"]
    if user_root is not None:
        filters_dirs.append(user_root / "filters")
        transitions_dirs.append(user_root / "transitions")
    return EffectLibrary(
        filters_dirs=filters_dirs,
        transitions_dirs=transitions_dirs,
    )


def get_effect_library() -> EffectLibrary:
    global _library
    if _library is None:
        with _library_lock:
            if _library is None:
                try:
                    from app.core.config import get_settings

                    user_root = get_settings().asset_library_dir
                except Exception:  # pragma: no cover - settings should exist
                    user_root = None
                _library = build_effect_library(
                    Path(user_root) if user_root is not None else None
                )
                logger.info("Effect library loaded from %s", _library.filters_dirs)
    _library.ensure_loaded()
    return _library


def set_effect_library(library: EffectLibrary | None) -> None:
    """Test/bootstrap hook; ``None`` restores settings-based loading."""
    global _library
    with _library_lock:
        _library = library