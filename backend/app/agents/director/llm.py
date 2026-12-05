"""Pluggable model boundary for the director agent.

The orchestrator only speaks the ``DirectorLLM`` protocol, so the state machine,
validator and fallback can be tested and dry-run entirely offline. The default
``StubLLM`` is deterministic and emits schema-valid structures; swap in
``OpenAICompatibleLLM`` (or any other adapter) by injecting it into
``DirectorOrchestrator``.

``context`` carries pre-parsed structured hints (acts, candidate shots, error
list). A real adapter ignores it and works from ``prompt`` alone; the stub uses
it as its answer key. This keeps the protocol honest without hard-coding a
test fixture into production behaviour.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, runtime_checkable

from app.agents.director.errors import DirectorJobError


@dataclass(frozen=True)
class LLMResult:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    model: str = "stub"


@runtime_checkable
class DirectorLLM(Protocol):
    def complete(
        self,
        *,
        stage: str,
        prompt: str,
        context: dict[str, Any],
    ) -> LLMResult: ...


def _json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False)


class StubLLM:
    """Offline, deterministic stand-in used by v1 and by the test suite."""

    def __init__(self, *, cost_per_call: float = 0.02, model: str = "stub-director-v1") -> None:
        self.cost_per_call = cost_per_call
        self.model = model
        self.calls: list[str] = []

    def complete(self, *, stage: str, prompt: str, context: dict[str, Any]) -> LLMResult:
        self.calls.append(stage)
        if stage == "planning":
            payload = {
                "structure": context.get("structure", "chaptered"),
                "logline": context.get("logline", "按时间顺序讲完这段素材。"),
                "acts": context.get("acts", []),
            }
        elif stage in {"scripting", "repairing"}:
            payload = {"shots": context.get("shots", [])}
        elif stage == "briefing":
            payload = context.get("intent", {})
        elif stage == "revision_intent":
            payload = context.get("intent", {})
        elif stage == "change_classify":
            payload = context.get("decision", {})
        elif stage == "detail_instruction":
            payload = context.get("instruction", {})
        elif stage == "story_revision":
            payload = context.get("revision", {})
        else:  # pragma: no cover - defensive
            payload = {}
        text = _json(payload)
        return LLMResult(
            text=text,
            tokens_in=len(prompt) // 4,
            tokens_out=len(text) // 4,
            cost_usd=self.cost_per_call,
            model=self.model,
        )


class CallableLLM:
    """Test adapter: ``responder(stage, prompt, context) -> str``."""

    def __init__(
        self,
        responder: Callable[[str, str, dict[str, Any]], str],
        *,
        cost_per_call: float = 0.0,
        model: str = "test-llm",
    ) -> None:
        self.responder = responder
        self.cost_per_call = cost_per_call
        self.model = model
        self.calls: list[str] = []

    def complete(self, *, stage: str, prompt: str, context: dict[str, Any]) -> LLMResult:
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
class OpenAICompatibleLLM:
    """Optional real adapter; zero extra dependencies (stdlib urllib only).

    Enabled only when explicitly injected. Credentials come from environment
    variables, never from the repository.
    """

    base_url: str = field(
        default_factory=lambda: os.getenv(
            "DIRECTOR_LLM_BASE_URL", "https://api.openai.com/v1"
        )
    )
    api_key: str = field(default_factory=lambda: os.getenv("DIRECTOR_LLM_API_KEY", ""))
    model: str = field(
        default_factory=lambda: os.getenv("DIRECTOR_LLM_MODEL", "gpt-4o-mini")
    )
    timeout_s: int = 120
    max_tokens: int | None = 8192
    cost_per_1k_tokens: float = 0.01

    def complete(self, *, stage: str, prompt: str, context: dict[str, Any]) -> LLMResult:
        if not self.api_key:
            raise DirectorJobError(
                "E201",
                "未配置 DIRECTOR_LLM_API_KEY（或 analysis_engine/api_keys.json 缺少 dashscope.api_key）",
            )
        body = json.dumps(
            {
                "model": self.model,
                "temperature": 0.2,
                "response_format": {"type": "json_object"},
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "你是视频剪辑导演 Agent。先根据素材清单和内容分析结果规划故事板，"
                            "再生成可直接执行的镜头表。只输出 JSON，不要输出解释文字。"
                            "所有 ID 必须原样来自给定 index，禁止编造。"
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
                **({"max_tokens": self.max_tokens} if self.max_tokens else {}),
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url.rstrip('/')}/chat/completions",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                raw = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise DirectorJobError("E201", f"模型调用失败: {exc}") from exc

        try:
            text = raw["choices"][0]["message"]["content"]
            usage = raw.get("usage", {})
            tokens_in = int(usage.get("prompt_tokens", 0))
            tokens_out = int(usage.get("completion_tokens", 0))
        except (KeyError, IndexError, TypeError) as exc:
            raise DirectorJobError("E201", "模型返回格式不符合预期") from exc

        return LLMResult(
            text=text,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=round(
                (tokens_in + tokens_out) / 1000 * self.cost_per_1k_tokens, 6
            ),
            model=self.model,
        )


def default_llm() -> DirectorLLM:
    """Environment-only factory, kept for tests and ad-hoc scripts.

    Set ``DIRECTOR_LLM_BACKEND=openai`` together with ``DIRECTOR_LLM_API_KEY``
    to switch to a real model. The API layer uses :func:`build_director_llm`,
    which also knows how to reuse the analysis DashScope key.
    """

    backend = os.getenv("DIRECTOR_LLM_BACKEND", "stub").strip().lower()
    if backend == "openai":
        return OpenAICompatibleLLM()
    return StubLLM()


def build_director_llm(settings: Any) -> DirectorLLM:
    """Build the director's model adapter from :class:`app.core.config.Settings`.

    ``Settings`` is passed as ``Any`` to keep this module importable without
    pulling the FastAPI configuration layer into the agent package.
    """

    backend = str(getattr(settings, "director_llm_backend", "stub")).strip().lower()
    if backend not in {"openai", "openai_compatible", "dashscope"}:
        return StubLLM()
    return OpenAICompatibleLLM(
        base_url=str(
            getattr(
                settings,
                "director_llm_base_url",
                "https://dashscope.aliyuncs.com/compatible-mode/v1",
            )
        ),
        api_key=str(getattr(settings, "resolved_director_llm_api_key", "") or ""),
        model=str(getattr(settings, "director_llm_model", "qwen3.8-flash")),
        timeout_s=int(getattr(settings, "director_llm_timeout_seconds", 120)),
        max_tokens=int(getattr(settings, "director_llm_max_tokens", 8192)),
        cost_per_1k_tokens=float(
            getattr(settings, "director_llm_cost_per_1k_tokens", 0.002)
        ),
    )
