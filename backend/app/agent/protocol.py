"""Strict JSON decision protocol used by both agent loops."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.agent.errors import AgentProtocolError

_ACTIONS = {"tool", "emit", "ask", "report", "done"}
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def decision_response_format() -> dict[str, Any]:
    """Provider-side structured-output schema for one decision object.

    This guarantees the *shape* of the envelope (an object with an ``action``
    from the documented set). Tool arguments remain free-form because every
    tool has a different schema, and the loop still validates them.
    """

    return {
        "type": "json_schema",
        "json_schema": {
            "name": "agent_decision",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "tool",
                            "emit",
                            "ask",
                            "report",
                            "done",
                        ],
                    },
                    "tool": {"type": "string"},
                    "arguments": {
                        "type": "object",
                        "additionalProperties": True,
                    },
                    "question": {
                        "type": "object",
                        "additionalProperties": True,
                    },
                    "report": {
                        "type": "object",
                        "additionalProperties": True,
                    },
                    "message": {"type": "string"},
                    "reason": {"type": "string"},
                    "name": {"type": "string"},
                    "args": {
                        "type": "object",
                        "additionalProperties": True,
                    },
                    "input": {
                        "type": "object",
                        "additionalProperties": True,
                    },
                },
                "required": ["action"],
                "additionalProperties": False,
            },
        },
    }



def turn_plan_response_format() -> dict[str, Any]:
    """Provider-side schema for the lightweight turn planner."""

    return {
        "type": "json_schema",
        "json_schema": {
            "name": "turn_plan",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": [
                            "rebuild",
                            "post",
                            "answer",
                            "shot_list",
                            "instruction",
                        ],
                    },
                    "stages": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": [
                                "fine_cut",
                                "visual",
                                "audio",
                                "subtitles",
                            ],
                        },
                    },
                    "target_duration_ms": {
                        "type": ["integer", "null"],
                    },
                    "reason": {"type": "string"},
                },
                "required": [
                    "mode",
                    "stages",
                    "target_duration_ms",
                    "reason",
                ],
                "additionalProperties": False,
            },
        },
    }


@dataclass
class Decision:
    action: str
    tool: str | None = None
    arguments: dict[str, Any] = field(default_factory=dict)
    question: dict[str, Any] | None = None
    report: dict[str, Any] | None = None
    message: str = ""
    reason: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


def _strip_fence(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = _FENCE.sub("", stripped)
    return stripped.strip()


def _json_object(text: str) -> dict[str, Any]:
    candidate = _strip_fence(text)
    try:
        value = json.loads(candidate)
        if isinstance(value, dict):
            return value
    except ValueError:
        pass
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start < 0 or end <= start:
        raise AgentProtocolError("模型输出不是 JSON 对象")
    snippet = candidate[start : end + 1]
    try:
        value = json.loads(snippet)
    except ValueError as exc:
        raise AgentProtocolError(f"JSON 解析失败：{exc}") from exc
    if not isinstance(value, dict):
        raise AgentProtocolError("模型输出必须是 JSON 对象")
    return value


def parse_decision(content: str) -> Decision:
    """Parse one model message into a :class:`Decision`.

    Accepted shapes::

        {"action":"tool","tool":"read_window","arguments":{...}}
        {"action":"emit","tool":"emit_storyboard","arguments":{...}}
        {"action":"ask","question":{...}}
        {"action":"report","report":{...}}
        {"action":"done","message":"..."}

    A bare ``{"tool": ..., "arguments": ...}`` is treated as ``action=tool``,
    which is what many models emit despite the instruction.
    """

    payload = _json_object(content)
    action = str(payload.get("action") or "").strip().lower()
    if not action:
        if payload.get("tool"):
            action = "tool"
        elif payload.get("question"):
            action = "ask"
        elif payload.get("report"):
            action = "report"
        elif payload.get("message"):
            action = "done"
    if action in {"tool_call", "call_tool"}:
        action = "tool"
    if action in {"finish", "complete"}:
        action = "done"
    if action not in _ACTIONS:
        raise AgentProtocolError(
            f"未知 action：{action or '<empty>'}；"
            "允许 tool / emit / ask / report / done"
        )

    arguments = payload.get("arguments")
    if arguments is None:
        arguments = payload.get("args")
    if arguments is None:
        arguments = payload.get("input")
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            arguments = {}
    if not isinstance(arguments, dict):
        arguments = {}

    tool = payload.get("tool") or payload.get("name")
    tool = str(tool).strip() if tool else None
    if action in {"tool", "emit"} and not tool:
        raise AgentProtocolError("tool/emit 决策缺少 tool 名称")

    question = payload.get("question")
    if action == "ask" and not isinstance(question, dict):
        question = {"text": str(question or payload.get("message") or "")}
    report = payload.get("report")
    if action == "report" and not isinstance(report, dict):
        report = {"summary": str(report or payload.get("message") or "")}

    return Decision(
        action=action,
        tool=tool,
        arguments=arguments,
        question=question if isinstance(question, dict) else None,
        report=report if isinstance(report, dict) else None,
        message=str(payload.get("message") or ""),
        reason=str(payload.get("reason") or ""),
        raw=payload,
    )


def repair_message(error: str) -> str:
    return (
        "上一条输出无法解析，错误："
        f"{error}。请只输出一个 JSON 对象，不要 Markdown、不要解释；"
        "格式必须是 "
        '{"action":"tool","tool":"工具名","arguments":{...}} 或 '
        '{"action":"emit","tool":"emit_storyboard","arguments":{...}} 或 '
        '{"action":"ask","question":{...}} 或 '
        '{"action":"report","report":{...}}。'
    )