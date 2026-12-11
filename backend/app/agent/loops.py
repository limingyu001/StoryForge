"""The director and editor tool loops."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from app.agent.errors import (
    AgentError,
    AgentLLMError,
    AgentProtocolError,
    AgentToolError,
)
from app.agent.llm import LLMClient, LLMResponse
from app.agent.protocol import Decision, parse_decision, repair_message
from app.agent.store import AgentStore
from app.agent.tools import AgentContext, Toolbox

_MAX_RESULT_CHARS = 16000


@dataclass
class LoopResult:
    status: str
    steps: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    content: str = ""
    tool: str | None = None
    tool_result: dict[str, Any] | None = None
    question: dict[str, Any] | None = None
    report: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    messages: list[dict[str, str]] = field(default_factory=list)


def _json_message(value: Any) -> str:
    text = json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), default=str
    )
    if len(text) <= _MAX_RESULT_CHARS:
        return text
    compact = _shrink(value)
    text = json.dumps(
        compact, ensure_ascii=False, separators=(",", ":"), default=str
    )
    if len(text) <= _MAX_RESULT_CHARS:
        return text
    return text[:_MAX_RESULT_CHARS] + "…(truncated)"


def _shrink(value: Any, depth: int = 0) -> Any:
    if depth > 4:
        return "…"
    if isinstance(value, str):
        return value if len(value) <= 2000 else value[:2000] + "…"
    if isinstance(value, list):
        items = [_shrink(item, depth + 1) for item in value[:30]]
        if len(value) > 30:
            items.append(f"…({len(value) - 30} more)")
        return items
    if isinstance(value, dict):
        return {
            key: _shrink(item, depth + 1)
            for key, item in list(value.items())[:60]
        }
    return value


class BaseLoop:
    role = "agent"
    event_name = "agent.tool"

    def __init__(
        self,
        *,
        llm: LLMClient,
        store: AgentStore,
        box: Toolbox,
        model: str,
        temperature: float,
        max_tokens: int,
        timeout: float,
        max_steps: int,
        history_messages: int = 12,
        repair_limit: int = 2,
        max_input_chars: int = 160_000,
    ) -> None:
        self.llm = llm
        self.store = store
        self.box = box
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.max_steps = max_steps
        self.history_messages = history_messages
        self.repair_limit = repair_limit
        self.max_input_chars = max(20_000, max_input_chars)
        self._read_streak = 0
        self._signature_history: list[str] = []
        self._guard_nudges: set[str] = set()
        self._successful_writes = 0
        self._final_report_attempted = False

    def run(
        self,
        ctx: AgentContext,
        *,
        system_prompt: str,
        user_message: str,
    ) -> LoopResult:
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ]
        result = LoopResult(status="failed", messages=messages)
        protocol_errors = 0
        for step in range(1, self.max_steps + 1):
            result.steps = step
            if self._cancelled(ctx):
                result.status = "cancelled"
                result.error_code = "AGENT_CANCELLED"
                result.error_message = "用户已取消"
                return result
            try:
                response = self.llm.chat(
                    model=self.model,
                    messages=self._trim(messages),
                    temperature=self.temperature,
                    max_tokens=self.max_tokens,
                    timeout=self.timeout,
                )
            except AgentLLMError as exc:
                result.error_code = exc.code
                result.error_message = exc.message
                return result
            result.tokens_in += response.tokens_in
            result.tokens_out += response.tokens_out
            result.content = response.content
            messages.append(
                {"role": "assistant", "content": response.content}
            )
            try:
                decision = parse_decision(response.content)
            except AgentProtocolError as exc:
                protocol_errors += 1
                error_message = exc.message
                if response.finish_reason == "length":
                    error_message = (
                        "模型输出达到 max_tokens 被截断"
                        "（finish_reason=length）"
                    )
                self.store.append_event(
                    ctx.db,
                    job_id=ctx.job.id,
                    event="agent.protocol_error",
                    payload={
                        "stage": ctx.stage,
                        "error": error_message,
                        "finish_reason": response.finish_reason,
                        "preview": response.content[:500],
                    },
                    from_state="running",
                    to_state="running",
                )
                if protocol_errors > self.repair_limit:
                    final = self._attempt_final_report(
                        ctx, messages, result
                    )
                    if final is not None:
                        return final
                    result.error_code = exc.code
                    result.error_message = error_message
                    return result
                messages.append(
                    {"role": "user", "content": repair_message(error_message)}
                )
                continue

            if decision.action == "tool":
                if self._handle_tool(ctx, messages, decision, result):
                    return result
                if self._check_loop_guard(ctx, messages, decision, result):
                    return result
                continue
            if decision.action == "emit":
                emit_result = self._handle_emit(ctx, decision, result)
                if emit_result is not None:
                    return emit_result
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"{decision.tool} 未通过校验："
                            f"{result.error_message or '参数错误'}。请修正后重试。"
                        ),
                    }
                )
                continue
            if decision.action == "ask":
                result.status = "ask"
                result.question = decision.question or {}
                self.store.append_event(
                    ctx.db,
                    job_id=ctx.job.id,
                    event="user.question",
                    payload=result.question,
                    from_state="running",
                    to_state="awaiting_user",
                )
                return result
            if decision.action == "report":
                result.status = "report"
                result.report = decision.report or {}
                return result
            if decision.action == "done":
                result.status = "done"
                result.content = decision.message or response.content
                return result

        result.error_code = "AGENT_STEP_LIMIT"
        result.error_message = f"达到步数上限 {self.max_steps}"
        return result

    def _handle_tool(
        self,
        ctx: AgentContext,
        messages: list[dict[str, str]],
        decision: Decision,
        result: LoopResult,
    ) -> bool:
        tool = decision.tool or ""
        tool_result = self.box.call(tool, decision.arguments, ctx)
        result.tool = tool
        result.tool_result = tool_result
        ok_value = bool(tool_result.get("ok"))
        if not ok_value:
            result.error_code = (
                tool_result.get("error", {}).get("code")
            )
            result.error_message = (
                tool_result.get("error", {}).get("message")
            )
        self.store.append_event(
            ctx.db,
            job_id=ctx.job.id,
            event=self.event_name,
            payload={
                "tool": tool,
                "executed_tool": tool_result.get("tool") or tool,
                "arguments": _shrink(decision.arguments),
                "ok": ok_value,
                "summary": tool_result.get("summary")
                or tool_result.get("error", {}).get("message"),
            },
            from_state="running",
            to_state="running",
        )
        spec = self.box.get(tool)
        if ok_value and spec is not None and spec.category == "write":
            next_hint = (
                "写操作成功。若本阶段目标已达成，下一步立即调用 "
                "report_stage；不要输出自然语言总结。"
            )
        else:
            next_hint = (
                "继续下一步决策：可以继续 tool，或 emit_storyboard / "
                "ask_user / report_stage。"
            )
        messages.append(
            {
                "role": "user",
                "content": (
                    f'<tool_result tool="{tool}">\n'
                    f"{_json_message(tool_result)}\n"
                    "</tool_result>\n"
                    + next_hint
                ),
            }
        )
        if ok_value and spec is not None and spec.category == "emit":
            result.status = "artifact"
            result.tool = tool
            result.tool_result = tool_result
            return True
        data = tool_result.get("data") if isinstance(tool_result, dict) else None
        if (
            ok_value
            and isinstance(data, dict)
            and data.get("terminal")
        ):
            result.status = "report"
            result.report = data.get("report") or {}
            result.tool = tool
            return True
        return False

    def _attempt_final_report(
        self,
        ctx: AgentContext,
        messages: list[dict[str, str]],
        result: LoopResult,
    ) -> LoopResult | None:
        """Ask for one minimal JSON report after protocol repair is exhausted.

        The editor may already have made valid changes but then degenerated
        into prose or a truncated response. A short forced-report turn lets the
        orchestrator validate and commit those changes instead of blocking the
        whole stage. It is only used after at least one successful write.
        """

        if (
            self.role != "editor"
            or self._final_report_attempted
            or self._successful_writes <= 0
        ):
            return None
        self._final_report_attempted = True
        stage = getattr(ctx, "stage", "") or "current"
        final_prompt = (
            "协议修复次数已用完。不要再调用工具，也不要解释。"
            "只输出一个 JSON 对象，格式："
            + json.dumps(
                {
                    "action": "report",
                    "report": {
                        "stage": stage,
                        "summary": "用一句话总结本阶段完成的改动",
                        "issues": [],
                        "warnings": [],
                    },
                },
                ensure_ascii=False,
            )
        )
        try:
            response = self.llm.chat(
                model=self.model,
                messages=self._trim(
                    [*messages, {"role": "user", "content": final_prompt}]
                ),
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                timeout=self.timeout,
            )
        except AgentLLMError:
            return None
        result.tokens_in += response.tokens_in
        result.tokens_out += response.tokens_out
        result.content = response.content
        messages.append({"role": "assistant", "content": response.content})
        try:
            decision = parse_decision(response.content)
        except AgentProtocolError:
            return None
        if decision.action not in {"report", "done"}:
            return None
        result.status = decision.action
        report = dict(decision.report or {})
        report.setdefault("stage", stage)
        report.setdefault(
            "summary",
            decision.message or "阶段完成",
        )
        result.report = report
        if decision.action == "done":
            result.content = decision.message or response.content
        self.store.append_event(
            ctx.db,
            job_id=ctx.job.id,
            event="agent.final_report",
            payload={
                "stage": stage,
                "summary": report.get("summary"),
            },
            from_state="running",
            to_state="running",
        )
        return result

    def _check_loop_guard(
        self,
        ctx: AgentContext,
        messages: list[dict[str, str]],
        decision: Decision,
        result: LoopResult,
    ) -> bool:
        """Detect read-only / invalid-call loops before they eat the budget.

        A successful write resets the counters. Reads, failed writes and
        repeated identical calls accumulate; after a nudge the loop stops with
        ``AGENT_TOOL_LOOP`` so the orchestrator can preserve the draft.
        """

        spec = self.box.get(decision.tool)
        tool_result = result.tool_result or {}
        ok_value = bool(tool_result.get("ok"))
        made_progress = (
            ok_value
            and spec is not None
            and spec.category not in {"read", "catalog", "validate"}
        )
        if made_progress:
            self._successful_writes += 1
            self._read_streak = 0
            self._signature_history.clear()
            self._guard_nudges.clear()
            return False

        self._read_streak += 1
        signature = json.dumps(
            [decision.tool, decision.arguments],
            ensure_ascii=False,
            sort_keys=True,
            default=str,
            separators=(",", ":"),
        )
        self._signature_history.append(signature)
        if len(self._signature_history) > 60:
            del self._signature_history[:-60]
        repeat = self._signature_history.count(signature)

        nudge: tuple[str, str] | None = None
        if self._read_streak >= 30 and "read_streak" not in self._guard_nudges:
            nudge = (
                "read_streak",
                f"你已经连续 {self._read_streak} 次只读调用，没有产生新变更。"
                "不要继续逐条读取；基于已有结果立即写草稿，"
                "或调用 report_stage 结束当前阶段。",
            )
        elif repeat >= 4 and "repeat" not in self._guard_nudges:
            nudge = (
                "repeat",
                f"你已经用相同参数重复调用 {decision.tool} {repeat} 次，"
                "结果不会变化。请停止重复读取，直接做决策或 report_stage。",
            )
        if nudge:
            key, text = nudge
            self._guard_nudges.add(key)
            messages.append(
                {
                    "role": "user",
                    "content": f"<loop_guard>\n{text}\n</loop_guard>",
                }
            )
            self.store.append_event(
                ctx.db,
                job_id=ctx.job.id,
                event="agent.loop_guard",
                payload={
                    "stage": ctx.stage,
                    "tool": decision.tool,
                    "read_streak": self._read_streak,
                    "repeat": repeat,
                    "reason": key,
                },
                from_state="running",
                to_state="running",
            )

        if self._read_streak >= 50 or repeat >= 8:
            result.status = "failed"
            result.error_code = "AGENT_TOOL_LOOP"
            result.error_message = (
                "检测到剪辑在重复读取或反复提交无效调用"
                f"（连续 {self._read_streak} 次），已停止本阶段；"
                "草稿已保留，可以继续预览或丢弃。"
            )
            return True
        return False

    def _handle_emit(
        self,
        ctx: AgentContext,
        decision: Decision,
        result: LoopResult,
    ) -> LoopResult | None:
        tool = decision.tool or ""
        spec = self.box.get(tool)
        if spec is None or spec.category != "emit":
            result.error_code = "AGENT_TOOL_NOT_FOUND"
            result.error_message = f"未知产物工具：{tool}"
            return result
        tool_result = self.box.call(tool, decision.arguments, ctx)
        artifact_data = tool_result.get("data") or {}
        self.store.append_event(
            ctx.db,
            job_id=ctx.job.id,
            event="director.artifact",
            payload={
                "tool": tool,
                "ok": bool(tool_result.get("ok")),
                "artifact_id": artifact_data.get("artifact_id"),
                "storyboard_id": (
                    (artifact_data.get("storyboard") or {}).get("id")
                ),
                "preview_only": bool(artifact_data.get("preview_only")),
                "arguments": _shrink(decision.arguments),
                "summary": tool_result.get("summary")
                or tool_result.get("error", {}).get("message"),
            },
            from_state="running",
            to_state="running",
        )
        if tool_result.get("ok"):
            result.status = "artifact"
            result.tool = tool
            result.tool_result = tool_result
            return result
        error = tool_result.get("error") or {}
        result.error_code = error.get("code")
        result.error_message = error.get("message") or "产物校验失败"
        return None

    def _cancelled(self, ctx: AgentContext) -> bool:
        try:
            ctx.db.refresh(ctx.job)
        except Exception:
            return False
        return bool(ctx.job.cancel_requested)

    def _trim(self, messages: list[dict[str, str]]) -> list[dict[str, str]]:
        keep = max(4, self.history_messages)
        head = messages[:2]
        tail = messages[2:]
        if len(tail) > keep:
            tail = tail[-keep:]
        selected: list[dict[str, str]] = []
        total = sum(len(message["content"]) for message in head)
        for message in reversed(tail):
            size = len(message["content"])
            if selected and total + size > self.max_input_chars:
                break
            selected.append(message)
            total += size
        selected.reverse()
        dropped = len(messages) - len(head) - len(selected)
        if dropped <= 0:
            return messages
        return [
            *head,
            {
                "role": "user",
                "content": (
                    f"（已省略较早的 {dropped} 条交互；"
                    "以最近结果和当前状态为准。）"
                ),
            },
            *selected,
        ]


class DirectorLoop(BaseLoop):
    role = "director"
    event_name = "director.tool"


class EditorLoop(BaseLoop):
    role = "editor"
    event_name = "editor.tool"