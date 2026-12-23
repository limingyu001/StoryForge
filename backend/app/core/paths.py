"""Cross-platform app/data directory resolution and shared Electron app-config.

Writable user data lives in ``data_dir`` (default %LOCALAPPDATA%\\StoryForge on
Windows). The remembered choice lives in ``%APPDATA%\\StoryForge\\app-config.json``
(outside both the program directory and the data directory so switching the
data directory never loses the preference). The Electron shell (stage 4) reads
and writes the same file; the backend also reads it as a fallback and exposes
a settings API that writes it, and always lets ``STORYFORGE_DATA_DIR`` win.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

APP_DIR_NAME = "StoryForge"


def _windows_folder(env_name: str, fallback_parts: tuple[str, ...]) -> Path:
    raw = os.environ.get(env_name, "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home().joinpath(*fallback_parts)


def default_app_config_path() -> Path:
    override = os.environ.get("STORYFORGE_APP_CONFIG", "").strip()
    if override:
        path = Path(override).expanduser()
        return path.resolve() if path.is_absolute() else (Path.cwd() / path).resolve()
    if os.name == "nt":
        base = _windows_folder("APPDATA", ("AppData", "Roaming"))
    elif os.sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", "") or (Path.home() / ".config"))
    return base / APP_DIR_NAME / "app-config.json"


def default_data_dir() -> Path:
    if os.name == "nt":
        base = _windows_folder("LOCALAPPDATA", ("AppData", "Local"))
    elif os.sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", "") or (Path.home() / ".local" / "share"))
    return base / APP_DIR_NAME


def read_app_config() -> dict[str, Any]:
    path = default_app_config_path()
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def write_app_config(updates: dict[str, Any]) -> dict[str, Any]:
    """Atomically merge update keys into app-config.json (keeps Electron fields)."""
    path = default_app_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = read_app_config()
    payload.update(updates)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return payload


def require_absolute_env_data_dir(raw: str | os.PathLike[str]) -> Path:
    text = os.fspath(raw).strip()
    if not text:
        raise ValueError("STORYFORGE_DATA_DIR 不能为空")
    candidate = Path(text).expanduser()
    if not candidate.is_absolute():
        raise ValueError("STORYFORGE_DATA_DIR 必须是绝对路径")
    return candidate.resolve()


def resolve_data_dir() -> Path:
    """env > app-config data_dir > platform default."""
    env_value = os.environ.get("STORYFORGE_DATA_DIR", "").strip()
    if env_value:
        return require_absolute_env_data_dir(env_value)
    configured = read_app_config().get("data_dir")
    if isinstance(configured, str) and configured.strip():
        candidate = Path(configured.strip()).expanduser()
        if candidate.is_absolute():
            return candidate.resolve()
        logger.warning("Ignoring relative data_dir in app-config.json: %s", configured)
    return default_data_dir().resolve()


def _probe_writable(directory: Path) -> None:
    try:
        with tempfile.NamedTemporaryFile(
            prefix=".storyforge-write-probe-", dir=directory, delete=True
        ):
            pass
    except OSError as error:
        raise ValueError(f"目录不可写：{directory}（{error}）") from error


def validate_data_dir_candidate(raw: str, *, app_home: Path) -> Path:
    """Validate a user-chosen data directory.

    Rules: non-empty absolute path, not a file, cannot be the program
    directory or inside it, and its existing directory (or nearest existing
    ancestor when it will be created) must be writable.
    """
    text = str(raw or "").strip()
    if not text:
        raise ValueError("数据目录不能为空")
    if "\x00" in text:
        raise ValueError("数据目录包含非法字符")
    candidate = Path(text).expanduser()
    if not candidate.is_absolute():
        raise ValueError("数据目录必须是绝对路径")
    candidate = candidate.resolve()
    home = app_home.expanduser().resolve()
    if candidate == home or candidate.is_relative_to(home):
        raise ValueError("数据目录不能是程序目录或位于程序目录内")
    if candidate.exists():
        if not candidate.is_dir():
            raise ValueError("数据目录路径指向一个文件")
        _probe_writable(candidate)
        return candidate
    ancestor = candidate.parent
    while not ancestor.exists() and ancestor != ancestor.parent:
        ancestor = ancestor.parent
    if not ancestor.exists() or not ancestor.is_dir():
        raise ValueError("数据目录所在磁盘或路径不存在")
    _probe_writable(ancestor)
    return candidate


def resolve_repo_app_home() -> Path:
    return Path(__file__).resolve().parents[3]
