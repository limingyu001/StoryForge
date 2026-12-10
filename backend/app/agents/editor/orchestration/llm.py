"""Model boundary for the editing-agent interpreter.

The orchestrator only speaks the ``EditPlanLLM`` protocol, so prompts and
all-or-nothing parsing can be tested offline. The default backend is the
deterministic stub; a real OpenAI-compatible adapter is available behind the
existing ``EDITING_AGENT_BACKEND`` setting.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, runtime_checkable

from app.agents.editor.orchestration.prompts import EDIT_PLAN_SYSTEM_PROMPT


class EditPlanLLMError(RuntimeError):
    """Raised when the model call itself fails (network, auth, response)."""


@dataclass(frozen=True)
class LLMResult:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    model: str = "stub"
    # Provider-reported reasoning tokens (included in ``tokens_out`` when the
    # provider counts them that way). Diagnostics only; budget uses tokens_out.
    reasoning_tokens: int = 0


@runtime_checkable
class EditPlanLLM(Protocol):
    def complete(
        self,
        *,
        stage: str,
        prompt: str,
        context: dict[str, Any],
    ) -> LLMResult: ...


class StubEditPlanLLM:
    """Offline stand-in.

    It answers from ``context["plan"]`` when a test supplies one; otherwise it
    returns ``needs_clarification`` instead of inventing an edit. Production
    must not silently apply a stub plan.
    """

    def __init__(
        self,
        *,
        model: str = "stub-editor-v1",
        cost_per_call: float = 0.0,
        responses: dict[str, Any] | None = None,
    ) -> None:
        self.model = model
        self.cost_per_call = cost_per_call
        self.responses = responses or {}
        self.calls: list[str] = []

    def complete(
        self, *, stage: str, prompt: str, context: dict[str, Any]
    ) -> LLMResult:
        self.calls.append(stage)
        instruction = context.get("instruction") or {}
        payload = self.responses.get(stage)
        if payload is None:
            payload = context.get("plan")
        if payload is None:
            payload = {
                "instruction_id": instruction.get("instruction_id", "ins_stub"),
                "outcome": "needs_clarification",
                "clarification_question": (
                    "剪辑 Agent 当前使用离线 stub，无法解释这条语义指令"
                ),
            }
        text = (
            payload
            if isinstance(payload, str)
            else json.dumps(payload, ensure_ascii=False)
        )
        return LLMResult(
            text=text,
            tokens_in=len(prompt) // 4,
            tokens_out=len(text) // 4,
            cost_usd=self.cost_per_call,
            model=self.model,
        )


class CallableEditPlanLLM:
    """Test adapter: ``responder(stage, prompt, context) -> str``."""

    def __init__(
        self,
        responder: Callable[[str, str, dict[str, Any]], str],
        *,
        model: str = "test-editor-llm",
        cost_per_call: float = 0.0,
    ) -> None:
        self.responder = responder
        self.model = model
        self.cost_per_call = cost_per_call
        self.calls: list[str] = []

    def complete(
        self, *, stage: str, prompt: str, context: dict[str, Any]
    ) -> LLMResult:
        self.calls.append(stage)
        text = self.responder(stage, prompt, context)
        return LLMResult(
            text=text,
            tokens_in=len(prompt) // 4,
            tokens_out=len(text) // 4,
            cost_usd=self.cost_per_call,
            model=self.model,
        )


@dataclass
class OpenAICompatibleEditPlanLLM:
    base_url: str
    api_key: str
    model: str = "qwen3.8-flash"
    timeout_s: int = 60
    max_tokens: int = 4096
    cost_per_1k_tokens: float = 0.002
    # Qwen3-style models may default to thinking. The bounded planner is a
    # single structured decision; disabling thinking saves output tokens.
    # ``None`` means the provider rejected the flag; omit it from then on.
    enable_thinking: bool | None = False
    system_prompt: str = field(default=EDIT_PLAN_SYSTEM_PROMPT)

    def complete(
        self, *, stage: str, prompt: str, context: dict[str, Any]
    ) -> LLMResult:
        if not self.api_key:
            raise EditPlanLLMError("未配置 EDITING_AGENT_LLM_API_KEY")
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": self.max_tokens,
        }
        if self.enable_thinking is not None:
            payload["enable_thinking"] = bool(self.enable_thinking)

        def _call(body_payload: dict[str, Any]):
            request = urllib.request.Request(
                f"{self.base_url.rstrip('/')}/chat/completions",
                data=json.dumps(body_payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.api_key}",
                },
                method="POST",
            )
            with urllib.request.urlopen(
                request, timeout=self.timeout_s
            ) as response:
                return json.loads(response.read().decode("utf-8"))

        try:
            raw = _call(payload)
        except urllib.error.HTTPError as exc:
            # Some OpenAI-compatible providers reject vendor-specific fields.
            # Drop ``enable_thinking`` once instead of failing every call.
            if exc.code == 400 and "enable_thinking" in payload:
                self.enable_thinking = None
                payload.pop("enable_thinking", None)
                try:
                    raw = _call(payload)
                except (urllib.error.URLError, TimeoutError, ValueError) as retry_exc:
                    raise EditPlanLLMError(
                        f"编辑 Agent 模型调用失败：{retry_exc}"
                    ) from retry_exc
            else:
                raise EditPlanLLMError(
                    f"编辑 Agent 模型调用失败：HTTP {exc.code}"
                ) from exc
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise EditPlanLLMError(f"编辑 Agent 模型调用失败：{exc}") from exc
        try:
            text = raw["choices"][0]["message"]["content"]
            usage = raw.get("usage", {})
            tokens_in = int(usage.get("prompt_tokens", 0))
            tokens_out = int(usage.get("completion_tokens", 0))
            details = usage.get("completion_tokens_details") or {}
            reasoning_tokens = int(
                details.get("reasoning_tokens", 0)
                or usage.get("reasoning_tokens", 0)
                or 0
            )
        except (KeyError, IndexError, TypeError) as exc:
            raise EditPlanLLMError("编辑 Agent 模型返回格式不符合预期") from exc
        return LLMResult(
            text=text,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=round(
                (tokens_in + tokens_out) / 1000 * self.cost_per_1k_tokens, 6
            ),
            model=self.model,
            reasoning_tokens=reasoning_tokens,
        )


def build_editing_agent_llm(settings: Any) -> EditPlanLLM:
    backend = str(
        getattr(settings, "editing_agent_backend", "stub")
    ).strip().lower()
    if backend not in {"openai", "openai_compatible", "dashscope"}:
        return StubEditPlanLLM()
    base_url = str(getattr(settings, "editing_agent_base_url", "") or "").strip()
    if not base_url:
        base_url = str(
            getattr(
                settings,
                "director_llm_base_url",
                "https://dashscope.aliyuncs.com/compatible-mode/v1",
            )
        )
    api_key = str(
        getattr(settings, "resolved_editing_agent_api_key", "") or ""
    ).strip()
    model = str(getattr(settings, "editing_agent_model", "") or "").strip()
    if not model:
        model = str(
            getattr(settings, "director_llm_model", "qwen3.8-flash")
        )
    return OpenAICompatibleEditPlanLLM(
        base_url=base_url,
        api_key=api_key,
        model=model,
        timeout_s=int(getattr(settings, "editing_agent_timeout_seconds", 60)),
        max_tokens=int(getattr(settings, "editing_agent_max_tokens", 4096)),
        cost_per_1k_tokens=float(
            getattr(settings, "editing_agent_cost_per_1k_tokens", 0.002)
        ),
        enable_thinking=bool(
            getattr(settings, "editing_agent_enable_thinking", False)
        ),
    )


__all__ = [
    "CallableEditPlanLLM",
    "EditPlanLLM",
    "EditPlanLLMError",
    "LLMResult",
    "OpenAICompatibleEditPlanLLM",
    "StubEditPlanLLM",
    "build_editing_agent_llm",
]