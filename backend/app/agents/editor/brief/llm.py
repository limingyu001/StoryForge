"""Offline model stand-ins for the brief-mode agent loop.

The loop only depends on the shared ``EditPlanLLM.complete`` protocol, so the
real OpenAI-compatible adapter and the callable test adapter work unchanged.
This module adds a deterministic stub that always ends the loop cleanly instead
of inventing an edit.
"""

from __future__ import annotations

import json
from typing import Any

from app.agents.editor.brief.prompts import BRIEF_AGENT_SYSTEM_PROMPT
from app.agents.editor.orchestration.llm import LLMResult


class StubBriefAgentLLM:
    """Offline stand-in.

    ``decisions`` may hold scripted JSON payloads (tests/fixtures). Without
    scripted decisions it asks for clarification, which is an explicit stop,
    never a guessed proposal. Production must not silently apply a stub plan.
    """

    def __init__(
        self,
        *,
        decisions: list[Any] | None = None,
        model: str = "stub-brief-editor-v1",
        cost_per_call: float = 0.0,
        system_prompt: str = BRIEF_AGENT_SYSTEM_PROMPT,
    ) -> None:
        self.decisions = list(decisions or [])
        self.model = model
        self.cost_per_call = cost_per_call
        self.system_prompt = system_prompt
        self.calls: list[str] = []

    def complete(
        self, *, stage: str, prompt: str, context: dict[str, Any]
    ) -> LLMResult:
        self.calls.append(stage)
        if self.decisions:
            payload = self.decisions.pop(0)
        else:
            payload = {
                "action": "clarification",
                "question": "剪辑 Agent 当前使用离线 stub，无法继续自主选材",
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


__all__ = ["StubBriefAgentLLM"]