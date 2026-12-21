"""Error types raised by the model gateway.

Every failure carries a stable code and an http_status so the FastAPI layer can
map it, and so callers can branch on the failure class without string matching.
"""

from __future__ import annotations

from typing import Any


class ModelGatewayError(Exception):
    code = "MODEL_ERROR"
    http_status = 502
    retryable = False

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        http_status: int | None = None,
        details: dict[str, Any] | None = None,
        retryable: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if http_status is not None:
            self.http_status = http_status
        if retryable is not None:
            self.retryable = retryable
        self.details = details or {}

    def to_detail(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            payload["details"] = self.details
        return payload


class ModelNotConfiguredError(ModelGatewayError):
    """The purpose has no base URL / API key / model configured."""

    code = "MODEL_NOT_CONFIGURED"
    http_status = 503


class ModelAuthError(ModelGatewayError):
    """Upstream rejected the credentials (401/403)."""

    code = "MODEL_AUTH_FAILED"
    http_status = 502


class ModelUpstreamError(ModelGatewayError):
    code = "MODEL_UPSTREAM"
    http_status = 502


class ModelTimeoutError(ModelGatewayError):
    code = "MODEL_TIMEOUT"
    http_status = 504
    retryable = True


class ModelCapabilityError(ModelGatewayError):
    code = "MODEL_UNSUPPORTED"
    http_status = 502


class ModelContextOverflowError(ModelGatewayError):
    code = "MODEL_CONTEXT_OVERFLOW"
    http_status = 422


class ModelProtocolError(ModelGatewayError):
    """Upstream answered 2xx but the payload shape is unusable."""

    code = "MODEL_BAD_RESPONSE"
    http_status = 502


class EmbeddingDimMismatchError(ModelGatewayError):
    """The returned vector length differs from the fixed 1024-dim column."""

    code = "EMBEDDING_DIM_MISMATCH"
    http_status = 409


__all__ = [
    "EmbeddingDimMismatchError",
    "ModelAuthError",
    "ModelCapabilityError",
    "ModelContextOverflowError",
    "ModelGatewayError",
    "ModelNotConfiguredError",
    "ModelProtocolError",
    "ModelTimeoutError",
    "ModelUpstreamError",
]
