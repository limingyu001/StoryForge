"""Provider presets, built-in model capability table and the conservative default.

Everything here is static data plus pure lookup helpers. Updating a vendor's
default endpoint or a model's limits is a change to this file only.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

from model_gateway.types import ModelCapability

DASHSCOPE_COMPATIBLE = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DASHSCOPE_NATIVE_BEIJING = "https://dashscope.aliyuncs.com"
DASHSCOPE_NATIVE_INTL = "https://dashscope-intl.aliyuncs.com"
XIAOMIMIMO_BASE = "https://api.xiaomimimo.com/v1"

#: Provider presets. Only defaults live here; the runtime value always comes
#: from storage/model_settings.json.
PROVIDERS: dict[str, dict[str, Any]] = {
    "dashscope": {
        "label": "阿里云 DashScope（通义千问）",
        "base_url": DASHSCOPE_COMPATIBLE,
        "auth_header": "bearer",
        "max_tokens_field": "max_tokens",
        "temperature_min": 0.0,
        "temperature_max": 2.0,
        "json_modes": ("json_object", "json_schema"),
        "tool_calling": True,
        "thinking_switch": "enable_thinking",
        "vision_input": ("data_uri",),
        "max_images_per_request": 8,
        "embedding_style": "dashscope_native",
        "embedding_dimensions_param": False,
        "embedding_text_type": True,
        "embedding_max_batch": 10,
        "models": [
            "qwen3.8-flash",
            "qwen3.8-max",
            "qwen3.7-flash",
            "qwen3.7-max",
            "qwen-plus",
            "qwen3.7-text-embedding-flash",
        ],
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "auth_header": "bearer",
        "max_tokens_field": "max_tokens",
        "temperature_min": 0.0,
        "temperature_max": 2.0,
        "json_modes": ("json_object", "json_schema"),
        "tool_calling": True,
        "thinking_switch": "reasoning_effort",
        "vision_input": ("data_uri", "http_url"),
        "max_images_per_request": 10,
        "embedding_style": "openai",
        "embedding_dimensions_param": True,
        "embedding_text_type": False,
        "embedding_max_batch": 128,
        "models": [
            "gpt-4o",
            "gpt-4o-mini",
            "gpt-5",
            "o4-mini",
            "text-embedding-3-small",
            "text-embedding-3-large",
        ],
    },
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "auth_header": "bearer",
        "max_tokens_field": "max_tokens",
        "temperature_min": 0.0,
        "temperature_max": 2.0,
        "json_modes": ("json_object",),
        "tool_calling": True,
        "thinking_switch": None,
        "vision_input": (),
        "max_images_per_request": 0,
        "embedding_style": "openai",
        "embedding_dimensions_param": False,
        "embedding_text_type": False,
        "embedding_max_batch": 64,
        "models": ["deepseek-chat", "deepseek-reasoner"],
    },
    "moonshot": {
        "label": "Moonshot（Kimi）",
        "base_url": "https://api.moonshot.cn/v1",
        "auth_header": "bearer",
        "max_tokens_field": "max_tokens",
        "temperature_min": 0.0,
        "temperature_max": 1.0,
        "json_modes": ("json_object",),
        "tool_calling": True,
        "thinking_switch": None,
        "vision_input": ("data_uri",),
        "max_images_per_request": 8,
        "embedding_style": "openai",
        "embedding_dimensions_param": False,
        "embedding_text_type": False,
        "embedding_max_batch": 64,
        "models": ["moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k"],
    },
    "zhipu": {
        "label": "智谱 GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "auth_header": "bearer",
        "max_tokens_field": "max_tokens",
        "temperature_min": 0.01,
        "temperature_max": 1.0,
        "json_modes": ("json_object",),
        "tool_calling": True,
        "thinking_switch": None,
        "vision_input": ("data_uri",),
        "max_images_per_request": 8,
        "embedding_style": "openai",
        "embedding_dimensions_param": False,
        "embedding_text_type": False,
        "embedding_max_batch": 64,
        "models": ["glm-4-plus", "glm-4v-plus", "embedding-3"],
    },
    "siliconflow": {
        "label": "硅基流动 SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "auth_header": "bearer",
        "max_tokens_field": "max_tokens",
        "temperature_min": 0.0,
        "temperature_max": 2.0,
        "json_modes": ("json_object",),
        "tool_calling": True,
        "thinking_switch": None,
        "vision_input": ("data_uri",),
        "max_images_per_request": 8,
        "embedding_style": "openai",
        "embedding_dimensions_param": True,
        "embedding_text_type": False,
        "embedding_max_batch": 64,
        "models": ["Qwen/Qwen2.5-VL-72B-Instruct", "BAAI/bge-large-zh-v1.5"],
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "auth_header": "bearer",
        "max_tokens_field": "max_tokens",
        "temperature_min": 0.0,
        "temperature_max": 2.0,
        "json_modes": ("json_object",),
        "tool_calling": True,
        "thinking_switch": None,
        "vision_input": ("data_uri", "http_url"),
        "max_images_per_request": 8,
        "embedding_style": "openai",
        "embedding_dimensions_param": False,
        "embedding_text_type": False,
        "embedding_max_batch": 64,
        "models": [],
    },
    "xiaomimimo": {
        "label": "小米 MiMo（ASR / TTS）",
        "base_url": XIAOMIMIMO_BASE,
        "auth_header": "api-key",
        "max_tokens_field": "max_tokens",
        "temperature_min": 0.0,
        "temperature_max": 2.0,
        "json_modes": (),
        "tool_calling": False,
        "thinking_switch": None,
        "vision_input": (),
        "max_images_per_request": 0,
        "embedding_style": "openai",
        "embedding_dimensions_param": False,
        "embedding_text_type": False,
        "embedding_max_batch": 64,
        "asr_payload_styles": ("data_uri", "raw_base64"),
        "tts_audio_style": "wav",
        "models": ["mimo-v2.5-asr", "mimo-v2.5-tts"],
    },
    "ollama": {
        "label": "本地 Ollama / vLLM",
        "base_url": "http://127.0.0.1:11434/v1",
        "auth_header": "bearer",
        "max_tokens_field": "max_tokens",
        "temperature_min": 0.0,
        "temperature_max": 2.0,
        "json_modes": ("json_object",),
        "tool_calling": False,
        "thinking_switch": None,
        "vision_input": ("data_uri",),
        "max_images_per_request": 4,
        "embedding_style": "openai",
        "embedding_dimensions_param": False,
        "embedding_text_type": False,
        "embedding_max_batch": 32,
        "models": [],
    },
    "custom": {
        "label": "自定义（OpenAI 兼容）",
        "base_url": "",
        "auth_header": "bearer",
        "max_tokens_field": "max_tokens",
        "temperature_min": 0.0,
        "temperature_max": 1.0,
        "json_modes": ("json_object",),
        "tool_calling": False,
        "thinking_switch": None,
        "vision_input": ("data_uri",),
        "max_images_per_request": 4,
        "embedding_style": "openai",
        "embedding_dimensions_param": False,
        "embedding_text_type": False,
        "embedding_max_batch": 64,
        "models": [],
    },
}

DEFAULT_PROVIDER = "dashscope"


def preset(name: str | None) -> dict[str, Any]:
    key = (name or DEFAULT_PROVIDER).strip().lower()
    return PROVIDERS.get(key) or PROVIDERS["custom"]


def provider_names() -> list[str]:
    return list(PROVIDERS)


#: Conservative capability for a model we have never seen. The settings panel
#: shows a warning whenever this is used.
UNKNOWN_CAPABILITY = ModelCapability(
    provider="custom",
    model="",
    known=False,
    context_window_tokens=32768,
    max_output_tokens=4096,
    temperature_supported=True,
    temperature_min=0.0,
    temperature_max=1.0,
    top_p_supported=True,
    max_tokens_field="max_tokens",
    json_modes=("json_object",),
    tool_calling=False,
    thinking_switch=None,
    vision_input=("data_uri",),
    max_images_per_request=4,
    image_max_edge_px=1280,
    image_max_bytes=4 * 1024 * 1024,
    embedding_dim=None,
    embedding_dimensions_param=False,
    embedding_text_type=False,
    embedding_style="openai",
    embedding_max_batch=64,
    embedding_max_input_tokens=8192,
    auth_header="bearer",
    asr_payload_styles=("data_uri", "raw_base64"),
    tts_audio_style="wav",
    notes="未知模型，使用保守默认值：上下文 32K / 最大输出 4K / 温度 0-1 / 仅 JSON object。",
)


def unknown_capability(provider: str = "custom", model: str = "") -> ModelCapability:
    """Return the conservative default, flavoured with the chosen provider."""

    base = preset(provider)
    return replace(
        UNKNOWN_CAPABILITY,
        provider=provider or "custom",
        model=model or "",
        known=False,
        auth_header=str(base.get("auth_header", "bearer")),
        embedding_style=str(base.get("embedding_style", "openai")),
        embedding_dimensions_param=bool(base.get("embedding_dimensions_param", False)),
        embedding_text_type=bool(base.get("embedding_text_type", False)),
        embedding_max_batch=int(base.get("embedding_max_batch", 64)),
        vision_input=tuple(base.get("vision_input", ("data_uri",))) or ("data_uri",),
        max_images_per_request=int(base.get("max_images_per_request", 4)) or 4,
        asr_payload_styles=tuple(base.get("asr_payload_styles", ("data_uri", "raw_base64"))),
        tts_audio_style=base.get("tts_audio_style"),
    )


#: Built-in capability table. Matched by provider plus a model-name regex,
#: in order, so the first hit wins.
_BUILTIN_SPECS: tuple[dict[str, Any], ...] = (
    {
        "provider": "dashscope",
        "pattern": r"^qwen3\.8-(flash|max)(-|$)",
        "capability": dict(
            context_window_tokens=131072,
            max_output_tokens=8192,
            temperature_supported=True,
            temperature_min=0.0,
            temperature_max=2.0,
            top_p_supported=True,
            max_tokens_field="max_tokens",
            json_modes=("json_object", "json_schema"),
            tool_calling=True,
            thinking_switch="enable_thinking",
            vision_input=("data_uri",),
            max_images_per_request=8,
            image_max_edge_px=1920,
            image_max_bytes=8 * 1024 * 1024,
            auth_header="bearer",
            notes="通义千问 qwen3.8 多模态：兼容模式 /chat/completions，图片走 base64 data URI。",
        ),
    },
    {
        "provider": "dashscope",
        "pattern": r"^qwen3\.7-text-embedding",
        "capability": dict(
            context_window_tokens=8192,
            max_output_tokens=1,
            temperature_supported=False,
            temperature_min=0.0,
            temperature_max=0.0,
            top_p_supported=False,
            json_modes=(),
            tool_calling=False,
            thinking_switch=None,
            vision_input=(),
            max_images_per_request=0,
            embedding_dim=1024,
            embedding_dimensions_param=False,
            embedding_text_type=True,
            embedding_style="dashscope_native",
            embedding_max_batch=10,
            embedding_max_input_tokens=8192,
            notes="DashScope 原生 text-embedding，固定 1024 维，支持 text_type。",
        ),
    },
    {
        "provider": "dashscope",
        "pattern": r"^qwen.*(embedding)",
        "capability": dict(
            context_window_tokens=8192,
            max_output_tokens=1,
            temperature_supported=False,
            top_p_supported=False,
            json_modes=(),
            tool_calling=False,
            vision_input=(),
            max_images_per_request=0,
            embedding_dim=1024,
            embedding_text_type=True,
            embedding_style="dashscope_native",
            embedding_max_batch=10,
            notes="DashScope 原生 text-embedding，1024 维。",
        ),
    },
    {
        "provider": "xiaomimimo",
        "pattern": r"^mimo.*asr",
        "capability": dict(
            max_output_tokens=4096,
            temperature_supported=False,
            top_p_supported=False,
            json_modes=(),
            tool_calling=False,
            vision_input=(),
            max_images_per_request=0,
            auth_header="api-key",
            asr_payload_styles=("data_uri", "raw_base64"),
            notes="MiMo ASR：/chat/completions + input_audio，api-key 认证。",
        ),
    },
    {
        "provider": "xiaomimimo",
        "pattern": r"^mimo.*tts",
        "capability": dict(
            max_output_tokens=4096,
            temperature_supported=False,
            top_p_supported=False,
            json_modes=(),
            tool_calling=False,
            vision_input=(),
            max_images_per_request=0,
            auth_header="api-key",
            tts_audio_style="wav",
            notes="MiMo TTS：/chat/completions + audio 字段，文本放 assistant 消息。",
        ),
    },
    {
        "provider": "openai",
        "pattern": r"^(o1|o3|o4|gpt-5)",
        "capability": dict(
            context_window_tokens=400000,
            max_output_tokens=16384,
            temperature_supported=False,
            top_p_supported=False,
            max_tokens_field="max_completion_tokens",
            json_modes=("json_object", "json_schema"),
            tool_calling=True,
            thinking_switch="reasoning_effort",
            vision_input=("data_uri", "http_url"),
            max_images_per_request=10,
            notes="OpenAI 推理模型：不支持 temperature / top_p，用 max_completion_tokens。",
        ),
    },
    {
        "provider": "openai",
        "pattern": r"^text-embedding-3",
        "capability": dict(
            context_window_tokens=8191,
            max_output_tokens=1,
            temperature_supported=False,
            top_p_supported=False,
            json_modes=(),
            tool_calling=False,
            vision_input=(),
            max_images_per_request=0,
            embedding_dim=1024,
            embedding_dimensions_param=True,
            embedding_text_type=False,
            embedding_style="openai",
            embedding_max_batch=128,
            notes="OpenAI text-embedding-3：/embeddings，可传 dimensions。",
        ),
    },
    {
        "provider": "openai",
        "pattern": r"^gpt-4o",
        "capability": dict(
            context_window_tokens=128000,
            max_output_tokens=16384,
            temperature_supported=True,
            temperature_min=0.0,
            temperature_max=2.0,
            json_modes=("json_object", "json_schema"),
            tool_calling=True,
            vision_input=("data_uri", "http_url"),
            max_images_per_request=10,
            notes="GPT-4o 多模态。",
        ),
    },
    {
        "provider": "deepseek",
        "pattern": r"^deepseek",
        "capability": dict(
            context_window_tokens=65536,
            max_output_tokens=8192,
            temperature_supported=True,
            temperature_min=0.0,
            temperature_max=2.0,
            json_modes=("json_object",),
            tool_calling=True,
            vision_input=(),
            max_images_per_request=0,
            notes="DeepSeek：仅 JSON object，无视觉输入。",
        ),
    },
)

ASPECT_PRESETS = {
    "dashscope": (DASHSCOPE_COMPATIBLE, DASHSCOPE_NATIVE_BEIJING, DASHSCOPE_NATIVE_INTL),
}


def lookup(provider: str | None, model: str | None) -> ModelCapability:
    """Resolve a (provider, model) pair to a capability; unknown -> default."""

    provider_name = (provider or "custom").strip().lower()
    model_name = (model or "").strip()
    if not model_name:
        return unknown_capability(provider_name, "")
    for spec in _BUILTIN_SPECS:
        if spec["provider"] != provider_name:
            continue
        if re.search(spec["pattern"], model_name):
            return ModelCapability(
                provider=provider_name,
                model=model_name,
                known=True,
                **spec["capability"],
            )
    return unknown_capability(provider_name, model_name)


def apply_overrides(
    capability: ModelCapability, overrides: dict[str, Any] | None
) -> ModelCapability:
    """Apply user-supplied capability overrides (settings panel advanced tab)."""

    if not overrides:
        return capability
    allowed = set(ModelCapability.__dataclass_fields__)
    changes: dict[str, Any] = {}
    for key, value in overrides.items():
        if key not in allowed or value is None:
            continue
        if key in {"json_modes", "vision_input", "asr_payload_styles"} and isinstance(value, list):
            value = tuple(str(item) for item in value)
        changes[key] = value
    if not changes:
        return capability
    return replace(capability, **changes)


def catalog_payload() -> dict[str, Any]:
    """The shape the settings panel reads for its provider / model dropdowns."""

    return {
        "providers": [
            {
                "id": name,
                "label": data["label"],
                "base_url": data["base_url"],
                "auth_header": data["auth_header"],
                "max_tokens_field": data["max_tokens_field"],
                "temperature_min": data["temperature_min"],
                "temperature_max": data["temperature_max"],
                "json_modes": list(data["json_modes"]),
                "tool_calling": data["tool_calling"],
                "thinking_switch": data.get("thinking_switch"),
                "vision_input": list(data.get("vision_input", ())),
                "max_images_per_request": data.get("max_images_per_request", 0),
                "embedding_style": data["embedding_style"],
                "embedding_dimensions_param": data["embedding_dimensions_param"],
                "embedding_text_type": data["embedding_text_type"],
                "embedding_max_batch": data["embedding_max_batch"],
                "models": list(data.get("models", [])),
            }
            for name, data in PROVIDERS.items()
        ],
        "unknown_capability": UNKNOWN_CAPABILITY.to_dict(),
        "embedding_dim_locked": 1024,
    }


__all__ = [
    "DASHSCOPE_COMPATIBLE",
    "DASHSCOPE_NATIVE_BEIJING",
    "DASHSCOPE_NATIVE_INTL",
    "DEFAULT_PROVIDER",
    "PROVIDERS",
    "UNKNOWN_CAPABILITY",
    "XIAOMIMIMO_BASE",
    "apply_overrides",
    "catalog_payload",
    "lookup",
    "preset",
    "provider_names",
    "unknown_capability",
]
