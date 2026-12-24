"""Runtime access to the online asset library configuration.

The base URL and AI Agent read-only key live in storage/model_settings.json
(the same ModelSettingsStore as the model purposes). Deployment-only options
(TLS verification, Host override, timeout, cache TTL / size / directory) still
come from app Settings / .env.

Production code must read these two values through this module only; the
legacy Settings.asset_library_base_url / asset_library_agent_key fields are
read once by the first-start migration and never at runtime.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from model_gateway.settings_store import (
    ModelSettingsStore,
    empty_asset_library,
    normalize_asset_library,
    normalize_base_url,
)

logger = logging.getLogger(__name__)

SOURCE_NONE = "none"
SOURCE_ENV_MIGRATION = "env_migration"
SOURCE_SETTINGS = "settings"


@dataclass(frozen=True)
class AssetLibraryRuntimeConfig:
    base_url: str = ""
    agent_key: str = field(default="", repr=False)
    verify_tls: bool = True
    host_header: str = ""
    base_url_source: str = SOURCE_NONE
    agent_key_source: str = SOURCE_NONE
    legacy_migrated_at: str | None = None
    updated_at: str | None = None

    @property
    def base_url_configured(self) -> bool:
        return bool(self.base_url)

    @property
    def agent_key_configured(self) -> bool:
        return bool(self.agent_key)

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.agent_key)


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


_HOST_HEADER_PATTERN = re.compile(r"^[A-Za-z0-9.\-]+(?::[0-9]{1,5})?$")


def validate_asset_library_host_header(value: str | None) -> str:
    """Validate the optional Host override used for IP direct connections.

    Empty is allowed (means "use the host in base_url"). Only a bare hostname
    or hostname:port is accepted; schemes, paths, whitespace and CR/LF are
    rejected so the value cannot inject extra headers.
    """

    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) > 255:
        raise ValueError("Host 头不能超过 255 个字符")
    if not _HOST_HEADER_PATTERN.fullmatch(text):
        raise ValueError("Host 头格式不正确，只填写主机名（可带 :端口），不要带协议或路径")
    if ":" in text:
        port = int(text.rsplit(":", 1)[1])
        if port < 1 or port > 65535:
            raise ValueError("Host 头中的端口必须在 1-65535 之间")
    return text


def validate_asset_library_base_url(value: str | None) -> str:
    """Validate and normalize the upstream API root.

    Only http/https roots are accepted; embedded credentials, query strings and
    fragments are rejected. A trailing slash is removed. Error messages never
    echo the submitted value (it could contain a password).
    """

    text = str(value or "").strip()
    if not text:
        raise ValueError("素材库地址不能为空")
    if any(char.isspace() for char in text):
        raise ValueError("素材库地址不能包含空白字符")
    parsed = urlsplit(text)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("素材库地址必须以 http:// 或 https:// 开头")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("素材库地址不允许包含用户名或密码")
    if parsed.query or "?" in text:
        raise ValueError("素材库地址不允许包含查询参数（?）")
    if parsed.fragment or "#" in text:
        raise ValueError("素材库地址不允许包含片段（#）")
    if not parsed.hostname:
        raise ValueError("素材库地址缺少主机名")
    return normalize_base_url(text)


def current_asset_library_config() -> AssetLibraryRuntimeConfig:
    """Read the current asset library config from the shared settings store."""

    try:
        from model_gateway import get_store
    except Exception:  # noqa: BLE001
        return AssetLibraryRuntimeConfig()
    try:
        store = get_store()
    except RuntimeError:
        return AssetLibraryRuntimeConfig()
    raw = store.snapshot().asset_library()
    sources = raw.get("sources") if isinstance(raw.get("sources"), dict) else {}
    return AssetLibraryRuntimeConfig(
        base_url=str(raw.get("base_url") or ""),
        agent_key=str(raw.get("agent_key") or ""),
        verify_tls=raw.get("verify_tls") is not False,
        host_header=str(raw.get("host_header") or ""),
        base_url_source=str(sources.get("base_url") or SOURCE_NONE),
        agent_key_source=str(sources.get("agent_key") or SOURCE_NONE),
        legacy_migrated_at=raw.get("migrated_at"),
        updated_at=raw.get("updated_at"),
    )


def migrate_legacy_asset_library(
    store: ModelSettingsStore,
    settings: Any = None,
) -> bool:
    """One-time migration of ASSET_LIBRARY_BASE_URL / ASSET_LIBRARY_AGENT_KEY.

    Runs only when the settings file is valid JSON and asset_library.migrated_at
    is empty. Existing non-empty values are preserved. Missing or corrupt files
    are left alone (never re-created from .env) and the runtime never falls
    back to .env. A missing migration is logged and the library simply reports
    "not configured" in the settings panel.
    """

    state = store.file_state()
    if state == "missing":
        logger.info(
            "Settings file %s does not exist; skipping asset library .env migration",
            store.path,
        )
        return False
    if state != "ok":
        logger.error(
            "Settings file %s is not a valid JSON object; skipping asset library "
            ".env migration and leaving the library unconfigured",
            store.path,
        )
        return False

    payload = store.load()
    current = normalize_asset_library(payload.get("asset_library"))
    if current.get("migrated_at"):
        return False

    if settings is None:
        from app.core.config import get_settings

        settings = get_settings()

    env_base_raw = str(getattr(settings, "asset_library_base_url", "") or "").strip()
    env_key = str(getattr(settings, "asset_library_agent_key", "") or "").strip()

    now = _now_iso()
    base_url = str(current.get("base_url") or "")
    agent_key = str(current.get("agent_key") or "")
    sources = dict(current.get("sources") or {})
    if not sources.get("base_url"):
        sources["base_url"] = SOURCE_NONE if not base_url else SOURCE_SETTINGS
    if not sources.get("agent_key"):
        sources["agent_key"] = SOURCE_NONE if not agent_key else SOURCE_SETTINGS

    if not base_url and env_base_raw:
        try:
            validated = validate_asset_library_base_url(env_base_raw)
        except ValueError as exc:
            logger.warning(
                "Legacy ASSET_LIBRARY_BASE_URL is invalid (%s); leaving the base URL unconfigured",
                exc,
            )
            validated = ""
        if validated:
            base_url = validated
            sources["base_url"] = SOURCE_ENV_MIGRATION
    if not agent_key and env_key:
        agent_key = env_key
        sources["agent_key"] = SOURCE_ENV_MIGRATION

    env_verify_raw = getattr(settings, "asset_library_verify_tls", None)
    env_host_raw = getattr(settings, "asset_library_host_header", "")
    env_verify = env_verify_raw if isinstance(env_verify_raw, bool) else True
    try:
        env_host = validate_asset_library_host_header(
            env_host_raw if isinstance(env_host_raw, str) else ""
        )
    except ValueError as exc:
        logger.warning(
            "Legacy ASSET_LIBRARY_HOST_HEADER is invalid (%s); ignoring it", exc
        )
        env_host = ""
    payload["asset_library"] = {
        "base_url": base_url,
        "agent_key": agent_key,
        "verify_tls": env_verify,
        "host_header": env_host,
        "sources": sources,
        "migrated_at": now,
        "updated_at": now,
    }
    store.write_atomic(payload)
    logger.info(
        "Asset library settings migrated from legacy .env to %s "
        "(base_url_configured=%s, agent_key_configured=%s)",
        store.path,
        bool(base_url),
        bool(agent_key),
    )
    return True


__all__ = [
    "AssetLibraryRuntimeConfig",
    "SOURCE_ENV_MIGRATION",
    "SOURCE_NONE",
    "SOURCE_SETTINGS",
    "current_asset_library_config",
    "migrate_legacy_asset_library",
    "validate_asset_library_base_url",
    "validate_asset_library_host_header",
]
