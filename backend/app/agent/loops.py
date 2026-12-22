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


def _read_evidence_digest(tool_result: dict[str, Any]) -> str:
    """Preserve the useful part of a successful read outside chat history."""

    data = tool_result.get("data")
    if not isinstance(data, dict) or not data:
        return ""
    text = json.dumps(
        data,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    if len(text) <= 1200:
        return text
    return text[:1200] + "…"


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
        self._emit_fail_streak = 0
        self._emit_signatures: list[str] = []
        self._fail_signatures: list[str] = []
        # Convergence tracking for stages with authoritative hard metrics
        # (currently S1).  A successful write is not progress when the hard
        # defect score stagnates or the same timeline state keeps returning.
        self._best_defect_score: int | None = None
        self._no_improve_writes = 0
        self._state_visits: dict[str, int] = {}
        # Read-only exploration is useful once, not in circles.  Count exact
        # successful read calls since the last productive write so a cycle
        # longer than the signature window (e.g. probing 20 assets by turn)
        # is still recognised as asking for information we already returned.
        self._read_call_counts: dict[str, int] = {}
        self._redundant_reads = 0
        # The chat history is intentionally short, but evidence gathered from
        # successful read-only tools is run memory.  Keep a compact ledger and
        # re-inject it outside the trim window so a model cannot mistake an
        # already-probed asset for new information after its full result ages
        # out of the 32-message context.
        self._read_ledger: dict[str, dict[str, Any]] = {}

    def run(
        self,
        ctx: AgentContext,
        *,
        system_prompt: str,
        user_message: str,
    ) -> LoopResult:
        # Repair rounds reuse this loop instance.  Guard history describes one
        # continuous attempt; a fresh report/repair run must not inherit a
        # previous round's streak.  Successful-write count is intentionally
        # kept because the final-report fallback also spans rounds.
        self._read_streak = 0
        self._signature_history.clear()
        self._guard_nudges.clear()
        self._fail_signatures.clear()
        self._best_defect_score = None
        self._no_improve_writes = 0
        self._state_visits.clear()
        self._read_call_counts.clear()
        self._redundant_reads = 0
        self._read_ledger.clear()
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
            self.store.append_event(
                ctx.db,
                job_id=ctx.job.id,
                event="agent.llm.started",
                payload={
                    "stage": ctx.stage,
                    "step": step,
                    "model": self.model,
                },
                from_state="running",
                to_state="running",
            )
            try:
                response = self.llm.chat(
                    model=self.model,
                    messages=self._trim(messages),
                    temperature=self.temperature,
                    max_tokens=self.max_tokens,
                    timeout=self.timeout,
                )
            except AgentLLMError as exc:
                self.store.append_event(
                    ctx.db,
                    job_id=ctx.job.id,
                    event="agent.llm.failed",
                    payload={
                        "stage": ctx.stage,
                        "step": step,
                        "error": exc.message,
                    },
                    from_state="running",
                    to_state="running",
                )
                result.error_code = exc.code
                result.error_message = exc.message
                return result
            self.store.append_event(
                ctx.db,
                job_id=ctx.job.id,
                event="agent.llm.completed",
                payload={
                    "stage": ctx.stage,
                    "step": step,
                    "tokens_in": response.tokens_in,
                    "tokens_out": response.tokens_out,
                    "finish_reason": response.finish_reason,
                },
                from_state="running",
                to_state="running",
            )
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
                if self._check_emit_guard(ctx, decision, result):
                    return result
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"{decision.tool} 未通过校验："
                            f"{result.error_message or '参数错误'}。"
                            "请只修改导致错误的部分后重发；不要原样重复。"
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
        # Some tools (notably online asset downloads) can take a while. Emit a
        # start event before running them so the workbench shows what is
        # happening instead of freezing on the previous step count.
        self.store.append_event(
            ctx.db,
            job_id=ctx.job.id,
            event="agent.tool.started",
            payload={
                "stage": ctx.stage,
                "tool": tool,
                "arguments": _shrink(decision.arguments),
            },
            from_state="running",
            to_state="running",
        )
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
        data = (
            tool_result.get("data")
            if isinstance(tool_result.get("data"), dict)
            else {}
        )
        no_change = bool(data.get("no_change"))
        made_progress = (
            ok_value
            and not no_change
            and spec is not None
            and spec.category not in {"read", "catalog", "validate"}
        )
        if made_progress:
            self._successful_writes += 1
            self._read_streak = 0
            self._fail_signatures.clear()
            # Transient error/no-op streaks have ended.  Keep the "repeat"
            # marker so an A/B oscillation cannot spam a nudge every cycle.
            self._guard_nudges.discard("no_change")
            self._guard_nudges.discard("fail_repeat")
            self._guard_nudges.discard("redundant_read")
            self._read_call_counts.clear()
            self._redundant_reads = 0
            self._read_ledger.clear()
            # Do not clear signature history here.  A write that really
            # changes a field can still be part of an oscillation
            # (29100 -> 31500 -> 29100 -> 31500).  Clearing history on every
            # successful write made that loop invisible to this guard.
        else:
            self._read_streak += 1

        stage_check = data.get("stage_check")
        if (
            made_progress
            and isinstance(stage_check, dict)
            and stage_check.get("valid")
        ):
            # For S1 the hard feasibility contract is complete.  Stop paying
            # for more model decisions and let the orchestrator's authoritative
            # validator commit this valid draft.
            result.status = "report"
            result.report = {
                "stage": ctx.stage,
                "summary": "S1 硬性约束已满足，系统自动结束粗剪并提交 checkpoint",
                "issues": [],
                "warnings": [],
                "automatic": True,
            }
            result.error_code = None
            result.error_message = None
            self.store.append_event(
                ctx.db,
                job_id=ctx.job.id,
                event="agent.final_report",
                payload={
                    "stage": ctx.stage,
                    "summary": result.report["summary"],
                    "automatic": True,
                    "draft_revision": data.get("draft_revision"),
                },
                from_state="running",
                to_state="running",
            )
            return True

        convergence_nudge: tuple[str, str] | None = None
        convergence_stop = False
        if made_progress and isinstance(stage_check, dict):
            score = int(stage_check.get("hard_defect_score") or 0)
            fingerprint = str(data.get("state_fingerprint") or "")
            visits = self._state_visits.get(fingerprint, 0) + 1
            if fingerprint:
                self._state_visits[fingerprint] = visits
            if self._best_defect_score is None or score < self._best_defect_score:
                self._best_defect_score = score
                self._no_improve_writes = 0
            else:
                self._no_improve_writes += 1
            repeated_state = bool(fingerprint) and visits >= 2
            if (repeated_state or self._no_improve_writes >= 2) and (
                "convergence" not in self._guard_nudges
            ):
                issues = list(stage_check.get("issues") or [])
                convergence_nudge = (
                    "convergence",
                    "S1 没有继续收敛："
                    + (
                        f"同一草稿状态第 {visits} 次出现；"
                        if repeated_state
                        else ""
                    )
                    + f"当前硬缺陷分 {score}，历史最佳 "
                    f"{self._best_defect_score}，已连续 "
                    f"{self._no_improve_writes} 次写入没有创新低。"
                    "不要再手工试更多数字；立即调用 report_stage，"
                    "由系统用确定性排程修复。当前 issues："
                    + "；".join(issues[:4]),
                )
            convergence_stop = (
                visits >= 3 or self._no_improve_writes >= 4
            )
        fail_repeat = 0
        if not ok_value:
            error = tool_result.get("error") or {}
            failure = json.dumps(
                [
                    decision.tool,
                    error.get("code") or "",
                    error.get("message") or "",
                ],
                ensure_ascii=False,
                separators=(",", ":"),
            )
            self._fail_signatures.append(failure)
            if len(self._fail_signatures) > 30:
                del self._fail_signatures[:-30]
            fail_repeat = self._fail_signatures[-20:].count(failure)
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

        read_only_success = bool(
            ok_value
            and spec is not None
            and spec.category in {"read", "catalog", "validate"}
        )
        read_loop_nudge: tuple[str, str] | None = None
        read_loop_stop = False
        if read_only_success:
            prior_calls = self._read_call_counts.get(signature, 0)
            self._read_call_counts[signature] = prior_calls + 1
            ledger_entry = self._read_ledger.get(signature)
            if ledger_entry is None:
                self._read_ledger[signature] = {
                    "tool": decision.tool,
                    "arguments": _shrink(decision.arguments),
                    "summary": str(tool_result.get("summary") or "成功")[:240],
                    "evidence": _read_evidence_digest(tool_result),
                    "count": 1,
                }
            else:
                ledger_entry["count"] = int(ledger_entry.get("count") or 1) + 1
            if prior_calls > 0:
                self._redundant_reads += 1
            if (
                self._redundant_reads >= 2
                and "redundant_read" not in self._guard_nudges
            ):
                read_loop_nudge = (
                    "redundant_read",
                    "检测到只读循环：你已经连续请求之前返回过的相同数据"
                    f"（重复 {self._redundant_reads} 次，当前工具 "
                    f"{decision.tool}）。读取不会改变草稿，继续探测也不会"
                    "产生新信息。停止重复这些已经返回过的请求，基于现有"
                    "信息继续编辑；如果确实无需修改，立即调用 report_stage。",
                )
            if self._redundant_reads >= 4:
                read_loop_stop = True

        nudge: tuple[str, str] | None = None
        if convergence_nudge is not None:
            nudge = convergence_nudge
        elif read_loop_nudge is not None:
            nudge = read_loop_nudge
        elif (
            no_change
            and repeat >= 2
            and "no_change" not in self._guard_nudges
        ):
            nudge = (
                "no_change",
                f"{decision.tool} 已经连续 {repeat} 次返回成功，"
                "但草稿没有任何实际字段变化（只有 updated_at 被刷新）。"
                "这说明参数没有生效，常见原因是字段名不对或用了 \"?\" 占位。"
                "请改用真实字段和值；不要重复同一调用。",
            )
        elif repeat >= 3 and "repeat" not in self._guard_nudges:
            nudge = (
                "repeat",
                f"你已经用相同参数重复调用 {decision.tool} {repeat} 次，"
                "或反复在少数几个值之间改动同一对象。请立即停止试探："
                "先调用 validate_timeline / reconcile_storyboard 看精确的"
                "硬性 issues。若没有 issues（哪怕有 warning），直接 report_stage；"
                "warning 不阻断提交，不要为了消除 warning 反复改写。若仍被拒绝，"
                "按 issue 给出的边界一次修正，不要再次改回旧值。",
            )
        elif fail_repeat >= 3 and "fail_repeat" not in self._guard_nudges:
            error = tool_result.get("error") or {}
            nudge = (
                "fail_repeat",
                f"{decision.tool} 已经 {fail_repeat} 次返回同一错误："
                f"{error.get('message') or '参数错误'}。"
                "不要再重复这个调用；按 hint 换参数/换工具，"
                "做不到就 report_stage。",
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

        recent = self._signature_history[-30:]
        low_novelty = len(recent) >= 30 and len(set(recent)) <= 6
        # Repeating an identical *successful* write four times is already an
        # A -> B -> A -> B oscillation.  Stop one cycle after the nudge instead
        # of waiting for the much larger generic threshold.
        repeated_progress = bool(made_progress and repeat >= 4)
        if (
            convergence_stop
            or read_loop_stop
            or repeat >= 6
            or repeated_progress
            or fail_repeat >= 4
            or (self._read_streak >= 60 and low_novelty)
        ):
            result.status = "failed"
            result.error_code = "AGENT_TOOL_LOOP"
            if convergence_stop:
                result.error_message = (
                    "S1 剪辑没有收敛：硬缺陷分长期没有下降或草稿状态反复"
                    "回到同一处。已停止让模型继续试探；确定性排程器将"
                    "尝试修复当前草稿。"
                )
            elif read_loop_stop:
                result.error_message = (
                    "检测到无意义的只读循环：草稿没有任何变化时，模型反复"
                    "请求已经返回过的相同数据，没有获得新信息，也没有编辑。"
                    "已停止本阶段；"
                    "草稿已保留，可以检查后在现有时间线上重新执行该阶段。"
                )
            elif fail_repeat >= 4:
                error = tool_result.get("error") or {}
                result.error_message = (
                    f"{decision.tool} 连续 {fail_repeat} 次返回同一错误："
                    f"{error.get('message') or '参数错误'}。"
                    "已停止本阶段；草稿已保留，可以继续预览或丢弃。"
                )
            elif made_progress:
                result.error_message = (
                    f"检测到来回修改：{decision.tool} 的相同调用已在近期"
                    f"出现 {repeat} 次，期间草稿在少数状态间反复变化，"
                    "没有收敛到新的有效结果。已停止本阶段；草稿已保留，"
                    "可以继续预览或丢弃。"
                )
            else:
                result.error_message = (
                    "检测到重复读取或反复提交相同调用"
                    f"（该调用出现 {repeat} 次，连续 {self._read_streak} 次"
                    "没有产生有效变更），已停止本阶段；"
                    "草稿已保留，可以继续预览或丢弃。"
                )
            return True
        return False

    def _check_emit_guard(
        self,
        ctx: AgentContext,
        decision: Decision,
        result: LoopResult,
    ) -> bool:
        """Stop a director that keeps re-emitting the same invalid artifact.

        ``_check_loop_guard`` only runs after ``tool`` decisions; an invalid
        ``emit_storyboard`` / ``emit_shots_list`` never produced a tool result,
        so without this guard a long ``agent_director_shots_steps`` budget lets
        the model repeat the same rejection hundreds of times.
        """

        signature = json.dumps(
            [decision.tool, decision.arguments],
            ensure_ascii=False,
            sort_keys=True,
            default=str,
            separators=(",", ":"),
        )
        self._emit_signatures.append(signature)
        if len(self._emit_signatures) > 30:
            del self._emit_signatures[:-30]
        self._emit_fail_streak += 1
        repeat = self._emit_signatures.count(signature)

        if repeat < 3 and self._emit_fail_streak < 8:
            return False

        last_error = result.error_message or "参数错误"
        result.error_code = "AGENT_ARTIFACT_LOOP"
        result.error_message = (
            f"{decision.tool} 连续 {self._emit_fail_streak} 次未通过校验"
            f"（相同参数重复 {repeat} 次）。最后一次错误：{last_error}。"
            "已停止本轮，避免继续消耗预算。"
        )
        if self.role == "director":
            # The director often reaches this point because the material cannot
            # meet the requested duration. Let the user decide instead of
            # failing the whole turn or asking the model again.
            result.status = "ask"
            result.question = {
                "text": (
                    "这个方案连续多次没有通过校验，最后一次错误："
                    f"{last_error}。接下来怎么处理？"
                ),
                "options": [
                    {"id": "shorten", "label": "按现有素材缩短目标时长"},
                    {"id": "add_material", "label": "我补充素材后再试"},
                    {"id": "stop", "label": "先停止本轮"},
                ],
                "reason": "artifact_loop",
            }
        else:
            result.status = "failed"
        self.store.append_event(
            ctx.db,
            job_id=ctx.job.id,
            event="agent.loop_guard",
            payload={
                "stage": ctx.stage,
                "tool": decision.tool,
                "emit_fail_streak": self._emit_fail_streak,
                "repeat": repeat,
                "reason": "emit_repeat",
            },
            from_state="running",
            to_state="running",
        )
        return True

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
            trimmed = messages
        else:
            trimmed = [
                *head,
                {
                    "role": "user",
                    "content": (
                        f"（已省略较早的 {dropped} 条交互；"
                        "完整工具结果可能已移出窗口，但成功读取的证据摘要"
                        "保留在下方任务台账中。）"
                    ),
                },
                *selected,
            ]
        return self._attach_read_ledger(trimmed)

    def _attach_read_ledger(
        self, messages: list[dict[str, str]]
    ) -> list[dict[str, str]]:
        if not self._read_ledger:
            return messages
        entries = list(self._read_ledger.values())
        shown = entries[-32:]
        lines = [
            "<session_read_ledger>",
            "下面是本次任务中已经成功执行并返回过的只读调用摘要。系统在上下文"
            "裁剪之外单独保存了这份台账：这些信息已经知道，不是新材料或新发现。",
        ]
        omitted = len(entries) - len(shown)
        if omitted > 0:
            lines.append(f"（另有 {omitted} 条更早的成功读取未在此展开。）")
        for entry in shown:
            arguments = json.dumps(
                entry.get("arguments") or {},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            )
            lines.append(
                f"- [{entry.get('count', 1)}次] {entry.get('tool')} "
                f"{arguments[:240]} => {entry.get('summary') or ''}"
            )
            if entry.get("evidence"):
                lines.append(
                    "  已返回的证据摘要：" + str(entry.get("evidence"))
                )
        lines.extend(
            [
                "决策要求：先复用台账中的证据继续编辑或判断；只有当前目标确实"
                "缺少另一个窗口/对象的证据时，才发起参数有意义不同的新读取。"
                "不要把已经列出的素材再次当作新信息逐项探测。",
                "</session_read_ledger>",
            ]
        )
        return [
            *messages,
            {"role": "user", "content": "\n".join(lines)},
        ]


class DirectorLoop(BaseLoop):
    role = "director"
    event_name = "director.tool"


class EditorLoop(BaseLoop):
    role = "editor"
    event_name = "editor.tool"
