"""Value objects shared by the gateway, the settings store and the API."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal


@dataclass(frozen=True)
class ModelCapability:
    """What a concrete model accepts.

    Unknown models fall back to a conservative default built by
    ``catalog.unknown_capability``. ``known`` distinguishes a catalogued model
    from that fallback so the settings panel can warn the user."""

    provider: str = "custom"
    model: str = ""
    known: bool = False
    context_window_tokens: int = 32768
    max_output_tokens: int = 4096
    temperature_supported: bool = True
    temperature_min: float = 0.0
    temperature_max: float = 1.0
    top_p_supported: bool = True
    max_tokens_field: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    json_modes: tuple[str, ...] = ("json_object",)
    tool_calling: bool = False
    thinking_switch: str | None = None
    vision_input: tuple[str, ...] = ("data_uri",)
    max_images_per_request: int = 4
    image_max_edge_px: int = 1280
    image_max_bytes: int = 4 * 1024 * 1024
    embedding_dim: int | None = None
    embedding_dimensions_param: bool = False
    embedding_text_type: bool = False
    embedding_style: str = "openai"
    embedding_max_batch: int = 64
    embedding_max_input_tokens: int = 8192
    auth_header: str = "bearer"
    asr_payload_styles: tuple[str, ...] = ("data_uri", "raw_base64")
    tts_audio_style: str | None = None
    notes: str = ""

    def input_char_budget(self, char_per_token: int = 4) -> int:
        """Soft character budget for one prompt, ~4 chars per token."""

        tokens = int(self.context_window_tokens * 0.8)
        return max(2000, tokens * char_per_token)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["json_modes"] = list(self.json_modes)
        payload["vision_input"] = list(self.vision_input)
        payload["asr_payload_styles"] = list(self.asr_payload_styles)
        payload["input_char_budget"] = self.input_char_budget()
        return payload


@dataclass(frozen=True)
class ClampRecord:
    """One parameter that the gateway adjusted to fit the model."""

    field: str
    requested: Any
    applied: Any
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ResolvedEndpoint:
    purpose: str
    provider: str
    protocol: str
    base_url: str
    api_key: str = field(repr=False)
    model: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    capability: ModelCapability = field(default_factory=ModelCapability)
    warnings: tuple[str, ...] = ()
    updated_at: str | None = None

    def masked_key(self) -> str | None:
        return mask_key(self.api_key)

    def describe(self) -> dict[str, Any]:
        return {
            "purpose": self.purpose,
            "provider": self.provider,
            "protocol": self.protocol,
            "base_url": self.base_url,
            "model": self.model,
            "api_key_set": bool(self.api_key),
            "api_key_masked": self.masked_key(),
            "params": dict(self.params),
            "capability": self.capability.to_dict(),
            "capability_known": self.capability.known,
            "warnings": list(self.warnings),
            "updated_at": self.updated_at,
        }


def mask_key(key: str | None) -> str | None:
    """Return a display-safe form such as sk-...a1b2; never the raw key."""

    if not key:
        return None
    text = str(key).strip()
    if not text:
        return None
    if len(text) <= 8:
        return "*" * len(text)
    return f"{text[:3]}...{text[-4:]}"


@dataclass
class CallMeta:
    purpose: str
    provider: str
    model: str
    base_url: str
    elapsed_ms: int = 0
    attempts: int = 1
    clamped: list[ClampRecord] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "purpose": self.purpose,
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "elapsed_ms": self.elapsed_ms,
            "attempts": self.attempts,
            "clamped": [item.to_dict() for item in self.clamped],
            "warnings": list(self.warnings),
        }


@dataclass
class ChatResult:
    content: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    finish_reason: str | None = None
    clamped: list[ClampRecord] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)
    meta: CallMeta | None = None


@dataclass
class EmbedResult:
    vectors: list[list[float]]
    model: str
    dim: int
    cache_hits: int = 0
    api_calls: int = 0
    truncated: list[int] = field(default_factory=list)
    clamped: list[ClampRecord] = field(default_factory=list)
    meta: CallMeta | None = None


@dataclass
class ProbeResult:
    ok: bool
    kind: str
    elapsed_ms: int = 0
    echo_model: str = ""
    capability: dict[str, Any] = field(default_factory=dict)
    capability_known: bool = False
    clamped: list[dict[str, Any]] = field(default_factory=list)
    message: str = ""
    error: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "kind": self.kind,
            "elapsed_ms": self.elapsed_ms,
            "echo_model": self.echo_model,
            "capability": self.capability,
            "capability_known": self.capability_known,
            "clamped": list(self.clamped),
            "message": self.message,
            "error": self.error,
        }


__all__ = [
    "CallMeta",
    "ChatResult",
    "ClampRecord",
    "EmbedResult",
    "ModelCapability",
    "ProbeResult",
    "ResolvedEndpoint",
    "mask_key",
]
