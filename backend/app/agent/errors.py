"""Agent error types shared by the orchestrator, tools and API routes."""

from __future__ import annotations

from typing import Any


class AgentError(Exception):
    code = "AGENT_ERROR"
    http_status = 500

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        http_status: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if http_status is not None:
            self.http_status = http_status
        self.details = details or {}

    def to_detail(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            **({"details": self.details} if self.details else {}),
        }


class AgentConfigError(AgentError):
    code = "AGENT_NOT_CONFIGURED"
    http_status = 503


class AgentLLMError(AgentError):
    code = "AGENT_LLM_ERROR"
    http_status = 502


class AgentProtocolError(AgentError):
    code = "AGENT_PROTOCOL_ERROR"
    http_status = 502


class AgentToolError(AgentError):
    code = "AGENT_TOOL_ERROR"
    http_status = 400

    def __init__(
        self,
        message: str,
        *,
        code: str = "AGENT_TOOL_ERROR",
        issues: list[str] | None = None,
        hint: str | None = None,
        retryable: bool = True,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code=code,
            http_status=400,
            details=details,
        )
        self.issues = list(issues or [])
        self.hint = hint
        self.retryable = retryable

    def to_tool_result(self, tool: str) -> dict[str, Any]:
        return {
            "ok": False,
            "tool": tool,
            "error": {
                "code": self.code,
                "message": self.message,
                "issues": self.issues,
                "hint": self.hint,
                "retryable": self.retryable,
                "details": self.details,
            },
        }


class AgentTurnBusyError(AgentError):
    code = "AGENT_TURN_BUSY"
    http_status = 409


class AgentTurnNotFoundError(AgentError):
    code = "AGENT_TURN_NOT_FOUND"
    http_status = 404


class AgentSessionNotFoundError(AgentError):
    code = "AGENT_SESSION_NOT_FOUND"
    http_status = 404


class AgentArtifactNotFoundError(AgentError):
    code = "AGENT_ARTIFACT_NOT_FOUND"
    http_status = 404


class AgentCancelled(AgentError):
    code = "AGENT_CANCELLED"
    http_status = 409