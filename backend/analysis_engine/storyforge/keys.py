"""Deprecated file-based credentials loader.

API keys moved to `storage/model_settings.json` (per-purpose `api_key`, read by
`model_gateway`). This module is kept only for historical loaders and tests:
the engine no longer reads `api_keys.json` at runtime and no environment
variables are read. Do not add new call sites — resolve keys through the gateway.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

_DEFAULT_MIMO_BASE_URL = "https://api.xiaomimimo.com/v1"
_PLACEHOLDER = "REPLACE_ME"


@dataclass(frozen=True)
class ApiKeys:
    dashscope: str = field(default="", repr=False)
    mimo: str = field(default="", repr=False)
    mimo_base_url: str = _DEFAULT_MIMO_BASE_URL

    def require_dashscope(self) -> str:
        if not self.dashscope:
            raise RuntimeError(
                "模型 API Key 已迁移到 storage/model_settings.json（设置 → 模型服务），"
                "请在该处配置视觉用途的 API Key"
            )
        return self.dashscope

    def require_mimo(self) -> str:
        if not self.mimo:
            raise RuntimeError(
                "模型 API Key 已迁移到 storage/model_settings.json（设置 → 模型服务），"
                "请在该处配置 ASR 用途的 API Key"
            )
        return self.mimo

    def masked(self) -> dict:
        return {
            "dashscope": "present" if self.dashscope else "missing",
            "mimo": "present" if self.mimo else "missing",
            "mimo_base_url": self.mimo_base_url,
        }


def _clean(value) -> str:
    if not isinstance(value, str):
        return ""
    value = value.strip()
    return "" if value == _PLACEHOLDER else value


def load_api_keys(path: Path | None) -> ApiKeys:
    """Deprecated: load keys from a JSON file; missing/malformed files yield empty keys.

    Kept for tests and one-off tooling; the runtime path is the gateway store.
    """
    if path is None:
        return ApiKeys()
    path = Path(path)
    if not path.is_file():
        return ApiKeys()
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return ApiKeys()
    if not isinstance(payload, dict):
        return ApiKeys()
    dashscope = payload.get("dashscope")
    mimo = payload.get("mimo")
    dashscope_key = _clean(dashscope.get("api_key")) if isinstance(dashscope, dict) else ""
    mimo_key = _clean(mimo.get("api_key")) if isinstance(mimo, dict) else ""
    base_url = (
        _clean(mimo.get("base_url")) if isinstance(mimo, dict) else ""
    ) or _DEFAULT_MIMO_BASE_URL
    return ApiKeys(
        dashscope=dashscope_key,
        mimo=mimo_key,
        mimo_base_url=base_url.rstrip("/"),
    )