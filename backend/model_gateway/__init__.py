"""Unified external-model access layer for StoryForge.

Public surface:
    from model_gateway import get_gateway, Purpose, configure_store, configure_gateway
"""

from __future__ import annotations

from model_gateway.bootstrap import bootstrap_gateway, bootstrap_store, current_gateway
from model_gateway.catalog import PROVIDERS, apply_overrides, catalog_payload, lookup, preset, unknown_capability
from model_gateway.errors import (
    EmbeddingDimMismatchError,
    ModelAuthError,
    ModelCapabilityError,
    ModelContextOverflowError,
    ModelGatewayError,
    ModelNotConfiguredError,
    ModelProtocolError,
    ModelTimeoutError,
    ModelUpstreamError,
)
from model_gateway.gateway import Gateway, configure_gateway, get_gateway, reset_gateway
from model_gateway.imaging import build_content, build_image_part
from model_gateway.legacy_migrate import (
    build_default_settings,
    build_legacy_settings,
    migrate_legacy_model_settings,
)
from model_gateway.purposes import (
    PURPOSE_DESCRIPTIONS,
    PURPOSE_LABELS,
    PURPOSE_ORDER,
    Purpose,
    normalize_purpose,
    purpose_kind,
    purpose_label,
)
from model_gateway.resolve import (
    EMBEDDING_DIM_LOCKED,
    describe_all,
    describe_purpose,
    resolve,
    validate_entry,
)
from model_gateway.settings_store import (
    ModelSettingsStore,
    configure_store,
    get_store,
    normalize_base_url,
    reset_store,
)
from model_gateway.transport import (
    HttpxTransport,
    MockTransport,
    RequestsTransport,
    StdlibTransport,
    Transport,
    TransportError,
    TransportResponse,
    TransportTimeout,
)
from model_gateway.types import (
    CallMeta,
    ChatResult,
    ClampRecord,
    EmbedResult,
    ModelCapability,
    ProbeResult,
    ResolvedEndpoint,
    mask_key,
)

__all__ = [
    "CallMeta",
    "ChatResult",
    "ClampRecord",
    "EMBEDDING_DIM_LOCKED",
    "EmbedResult",
    "EmbeddingDimMismatchError",
    "Gateway",
    "HttpxTransport",
    "MockTransport",
    "ModelAuthError",
    "ModelCapability",
    "ModelCapabilityError",
    "ModelContextOverflowError",
    "ModelGatewayError",
    "ModelNotConfiguredError",
    "ModelProtocolError",
    "ModelSettingsStore",
    "ModelTimeoutError",
    "ModelUpstreamError",
    "PURPOSE_DESCRIPTIONS",
    "PURPOSE_LABELS",
    "PURPOSE_ORDER",
    "PROVIDERS",
    "ProbeResult",
    "Purpose",
    "RequestsTransport",
    "ResolvedEndpoint",
    "StdlibTransport",
    "Transport",
    "TransportError",
    "TransportResponse",
    "TransportTimeout",
    "apply_overrides",
    "bootstrap_gateway",
    "bootstrap_store",
    "build_content",
    "build_image_part",
    "build_default_settings",
    "build_legacy_settings",
    "catalog_payload",
    "configure_gateway",
    "configure_store",
    "current_gateway",
    "describe_all",
    "describe_purpose",
    "get_gateway",
    "get_store",
    "lookup",
    "mask_key",
    "migrate_legacy_model_settings",
    "normalize_base_url",
    "normalize_purpose",
    "preset",
    "purpose_kind",
    "purpose_label",
    "reset_gateway",
    "reset_store",
    "resolve",
    "unknown_capability",
    "validate_entry",
]
