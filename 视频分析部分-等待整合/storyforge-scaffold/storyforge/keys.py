"""File-based credentials. No environment variables are read."""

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
                "api_keys.json 中缺少 dashscope.api_key，无法调用画面理解/汇总模型"
            )
        return self.dashscope

    def require_mimo(self) -> str:
        if not self.mimo:
            raise RuntimeError(
                "api_keys.json 中缺少 mimo.api_key，无法调用 MiMo ASR"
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
    """Load keys from a JSON file; missing or malformed files yield empty keys."""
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