"""Resolve one purpose from storage/model_settings.json plus the static catalog.

There is no fallback chain to .env / api_keys.json / config.json: the JSON is
the only runtime source. Missing api_key -> ModelNotConfiguredError.
"""

from __future__ import annotations

from typing import Any

from model_gateway import catalog
from model_gateway.errors import ModelNotConfiguredError
from model_gateway.purposes import (
    PURPOSE_LABELS,
    PURPOSE_ORDER,
    normalize_purpose,
    purpose_label,
)
from model_gateway.settings_store import ModelSettingsStore, normalize_base_url
from model_gateway.types import ModelCapability, ResolvedEndpoint

EMBEDDING_DIM_LOCKED = 1024

#: Static defaults for params when the JSON does not carry a value. These are
#: product defaults, not legacy config: nothing here is read from .env.
DEFAULT_PARAMS: dict[str, dict[str, Any]] = {
    "director": {"temperature": 0.7, "max_output_tokens": 4096, "timeout_seconds": 120, "max_retries": 2},
    "editor": {"temperature": 0.2, "max_output_tokens": 4096, "timeout_seconds": 120, "max_retries": 2},
    "vision": {"temperature": 0.0, "max_output_tokens": 4096, "timeout_seconds": 120, "max_retries": 3},
    "embedding": {"embedding_dim": EMBEDDING_DIM_LOCKED, "batch_size": 16, "timeout_seconds": 60, "max_retries": 3},
    "asr": {"language": "auto", "timeout_seconds": 120, "max_retries": 3, "max_base64_bytes": 9_500_000, "payload_style": "data_uri"},
    "tts": {"voice": "mimo_default", "timeout_seconds": 120, "max_chars": 2000, "max_retries": 1},
}

#: Numeric bounds accepted when saving settings (422 on violation).
PARAM_BOUNDS: dict[str, dict[str, tuple[float, float]]] = {
    "temperature": (0.0, 2.0),
    "max_output_tokens": (64, 131072),
    "timeout_seconds": (5, 600),
    "max_retries": (0, 5),
    "batch_size": (1, 2048),
    "max_chars": (1, 100000),
    "max_base64_bytes": (1000, 50_000_000),
}


def _merged_params(purpose: str, entry: dict[str, Any]) -> dict[str, Any]:
    params = dict(DEFAULT_PARAMS.get(purpose, {}))
    raw = entry.get("params")
    if isinstance(raw, dict):
        for key, value in raw.items():
            if value is None:
                continue
            params[key] = value
    return params


def _capability(entry: dict[str, Any], provider: str, model: str) -> ModelCapability:
    capability = catalog.lookup(provider, model)
    overrides = entry.get("capability_overrides")
    if isinstance(overrides, dict) and overrides:
        capability = catalog.apply_overrides(capability, overrides)
    return capability


def _protocol(purpose: str, entry: dict[str, Any], provider: str) -> str:
    if purpose != "embedding":
        return "openai"
    value = str(entry.get("protocol") or "").strip().lower()
    if value in {"dashscope_native", "openai"}:
        return value
    return str(catalog.preset(provider).get("embedding_style", "openai"))


def _warnings(purpose: str, entry: dict[str, Any], capability: ModelCapability) -> list[str]:
    warnings: list[str] = []
    if capability and not capability.known:
        warnings.append(
            "模型能力未知，已使用保守默认值：上下文 32K / 最大输出 4K / 温度 0-1 / 仅 JSON object；"
            "可在高级设置里覆盖。"
        )
    if purpose == "vision" and capability.known and "data_uri" not in capability.vision_input:
        warnings.append("该模型未声明支持图片输入，视觉用途可能失败。")
    if purpose == "embedding" and capability.embedding_dim not in (None, EMBEDDING_DIM_LOCKED):
        warnings.append(
            f"该模型声明的向量维度是 {capability.embedding_dim}，与向量列固定的 1024 维不一致。"
        )
    return warnings


def resolve(
    purpose: str,
    store: ModelSettingsStore,
    *,
    draft: dict[str, Any] | None = None,
    require_api_key: bool = True,
) -> ResolvedEndpoint:
    """Build the effective endpoint for one purpose.

    draft: unsaved values from the settings panel test button. Any non-empty
    field in the draft wins over the saved entry; a draft api_key is used only
    when it is non-empty.
    """

    name = normalize_purpose(purpose)
    entry = store.purpose(name)
    if draft:
        merged = dict(entry)
        for key, value in draft.items():
            if key == "api_key":
                if isinstance(value, str) and value.strip():
                    merged["api_key"] = value.strip()
                continue
            if key == "params" and isinstance(value, dict):
                params = dict(entry.get("params") or {})
                params.update({k: v for k, v in value.items() if v is not None})
                merged["params"] = params
                continue
            if value is not None and value != "":
                merged[key] = value
        entry = merged

    provider = str(entry.get("provider") or catalog.DEFAULT_PROVIDER).strip().lower()
    preset = catalog.preset(provider)
    base_url = normalize_base_url(entry.get("base_url")) or normalize_base_url(
        preset.get("base_url")
    )
    api_key = str(entry.get("api_key") or "").strip()
    model = str(entry.get("model") or "").strip()
    params = _merged_params(name, entry)
    capability = _capability(entry, provider, model)
    protocol = _protocol(name, entry, provider)

    if not model:
        raise ModelNotConfiguredError(
            f"未配置「{purpose_label(name)}」模型的名称：请在「设置 → 模型服务」填写后重试",
            details={"purpose": name, "reason": "model_missing"},
        )
    if not base_url:
        raise ModelNotConfiguredError(
            f"未配置「{purpose_label(name)}」模型的 baseURL：请在「设置 → 模型服务」填写后重试",
            details={"purpose": name, "reason": "base_url_missing"},
        )
    if require_api_key and not api_key and provider not in {"ollama"}:
        raise ModelNotConfiguredError(
            f"未配置「{purpose_label(name)}」模型的 API Key：请在「设置 → 模型服务」填写后重试",
            details={"purpose": name, "reason": "api_key_missing"},
        )

    return ResolvedEndpoint(
        purpose=name,
        provider=provider,
        protocol=protocol,
        base_url=base_url,
        api_key=api_key,
        model=model,
        params=params,
        capability=capability,
        warnings=tuple(_warnings(name, entry, capability)),
        updated_at=entry.get("updated_at"),
    )


def describe_purpose(purpose: str, store: ModelSettingsStore) -> dict[str, Any]:
    """Settings-panel view of one purpose. Never returns the raw key."""

    name = normalize_purpose(purpose)
    entry = store.purpose(name)
    provider = str(entry.get("provider") or catalog.DEFAULT_PROVIDER).strip().lower()
    preset = catalog.preset(provider)
    model = str(entry.get("model") or "").strip()
    capability = _capability(entry, provider, model)
    api_key = str(entry.get("api_key") or "").strip()
    return {
        "purpose": name,
        "label": PURPOSE_LABELS[name],
        "provider": provider,
        "protocol": _protocol(name, entry, provider),
        "base_url": normalize_base_url(entry.get("base_url")) or normalize_base_url(preset.get("base_url")),
        "model": model,
        "custom_model": bool(entry.get("custom_model", False)),
        "api_key_set": bool(api_key),
        "api_key_masked": _mask(api_key),
        "params": _merged_params(name, entry),
        "capability": capability.to_dict(),
        "capability_known": capability.known,
        "warnings": _warnings(name, entry, capability),
        "capability_overrides": entry.get("capability_overrides"),
        "updated_at": entry.get("updated_at"),
        "source": _purpose_source(entry),
    }


def describe_all(store: ModelSettingsStore) -> dict[str, Any]:
    snapshot = store.snapshot()
    return {
        "purposes": [describe_purpose(name, store) for name in PURPOSE_ORDER],
        "storage_path": str(store.path),
        "migrated_at": snapshot.payload.get("legacy_migrated_at"),
    }


def _mask(key: str) -> str | None:
    from model_gateway.types import mask_key

    return mask_key(key)


def _purpose_source(entry: dict[str, Any]) -> str:
    value = str(entry.get("source") or "").strip()
    if value in {"none", "env_migration", "settings"}:
        return value
    configured = any(
        str(entry.get(key) or "").strip()
        for key in ("api_key", "model", "base_url")
    )
    return "settings" if configured else "none"


def validate_entry(purpose: str, entry: dict[str, Any]) -> list[str]:
    """Return human-readable validation errors for one purpose entry."""

    name = normalize_purpose(purpose)
    errors: list[str] = []
    provider = str(entry.get("provider") or "").strip().lower()
    if provider and provider not in catalog.PROVIDERS:
        errors.append(f"未知厂商预设：{provider}")
    base_url = str(entry.get("base_url") or "").strip()
    if base_url and not (base_url.startswith("http://") or base_url.startswith("https://")):
        errors.append("baseURL 必须以 http:// 或 https:// 开头")
    model = str(entry.get("model") or "").strip()
    if not model:
        errors.append("模型名称不能为空")
    if name == "embedding":
        protocol = str(entry.get("protocol") or "").strip().lower()
        if protocol and protocol not in {"dashscope_native", "openai"}:
            errors.append("向量协议必须是 dashscope_native 或 openai")
    params = entry.get("params")
    if isinstance(params, dict):
        for key, (low, high) in PARAM_BOUNDS.items():
            if key in params and params[key] is not None:
                try:
                    value = float(params[key])
                except (TypeError, ValueError):
                    errors.append(f"参数 {key} 必须是数字")
                    continue
                if value < low or value > high:
                    errors.append(f"参数 {key} 超出允许范围 {low}–{high}")
        if name == "embedding":
            dim = params.get("embedding_dim")
            if dim is not None and int(dim) != EMBEDDING_DIM_LOCKED:
                errors.append("向量维度固定为 1024，修改维度需要迁移数据库（当前不支持）")
        if "temperature" in params and params["temperature"] is not None:
            try:
                if not (0.0 <= float(params["temperature"]) <= 2.0):
                    errors.append("temperature 必须在 0–2 之间")
            except (TypeError, ValueError):
                pass
    return errors


__all__ = [
    "DEFAULT_PARAMS",
    "EMBEDDING_DIM_LOCKED",
    "PARAM_BOUNDS",
    "describe_all",
    "describe_purpose",
    "resolve",
    "validate_entry",
]
