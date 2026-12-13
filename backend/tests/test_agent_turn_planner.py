from __future__ import annotations

import json

import pytest

from app.agent.llm import LLMResponse
from app.agent.turn_planner import parse_turn_plan, plan_turn


class _StubLLM:
    def __init__(self, content: str) -> None:
        self.content = content
        self.calls: list[dict] = []

    def chat(self, **kwargs) -> LLMResponse:
        self.calls.append(kwargs)
        return LLMResponse(
            content=self.content,
            model=kwargs["model"],
            tokens_in=10,
            tokens_out=10,
            finish_reason="stop",
        )


def test_parse_post_plan_for_negated_duration_and_reorder() -> None:
    plan = parse_turn_plan(
        json.dumps(
            {
                "mode": "post",
                "stages": ["fine_cut"],
                "target_duration_ms": None,
                "reason": "只在已有时间线上删片段和调顺序",
            },
            ensure_ascii=False,
        )
    )
    assert plan.mode == "post"
    assert plan.stages == ["fine_cut"]
    assert plan.target_duration_ms is None


def test_parse_rebuild_plan_with_target_duration() -> None:
    plan = parse_turn_plan(
        """```json
        {"mode":"rebuild","stages":["audio","subtitles"],
         "target_duration_ms":60000,"reason":"需要补画面到一分钟"}
        ```"""
    )
    assert plan.mode == "rebuild"
    assert plan.stages == ["audio", "subtitles"]
    assert plan.target_duration_ms == 60000


def test_plan_turn_calls_llm_and_parses_response() -> None:
    llm = _StubLLM(
        json.dumps(
            {
                "mode": "post",
                "stages": ["audio"],
                "target_duration_ms": None,
                "reason": "只换 BGM",
            }
        )
    )
    plan = plan_turn(
        llm,
        model="test-model",
        system_prompt="planner",
        user_message="换首 BGM",
    )
    assert plan.mode == "post"
    assert plan.stages == ["audio"]
    assert llm.calls[0]["model"] == "test-model"


@pytest.mark.parametrize(
    "content",
    [
        '{"mode":"post","stages":[],"target_duration_ms":null}',
        '{"mode":"nope","stages":["audio"]}',
        '{"mode":"post","stages":["unknown"]}',
        '{"mode":"rebuild","stages":["audio"],"target_duration_ms":"?"}',
        "not json",
    ],
)
def test_invalid_plans_are_rejected(content: str) -> None:
    with pytest.raises(ValueError):
        parse_turn_plan(content)