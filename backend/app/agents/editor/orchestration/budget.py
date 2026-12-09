"""Per-turn RunBudget and budget-aware wrappers.

All retries share one budget. Checks happen *before* a call, so an exhausted
budget stops the turn instead of discovering the overrun afterwards.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class BudgetExceeded(RuntimeError):
    def __init__(self, limit: str, message: str) -> None:
        super().__init__(message)
        self.limit = limit
        self.message = message


class RunBudget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_llm_calls: int = Field(default=2, ge=0)
    max_tool_calls: int = Field(default=60, ge=0)
    max_total_tokens: int = Field(default=20_000, ge=0)
    max_cost_usd: float = Field(default=0.20, ge=0)
    max_affected_items: int = Field(default=150, ge=0)
    max_operations: int = Field(default=200, ge=0)

    llm_calls: int = 0
    tool_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0

    def fresh(self) -> "RunBudget":
        """Same limits, zero counters."""

        return RunBudget(
            max_llm_calls=self.max_llm_calls,
            max_tool_calls=self.max_tool_calls,
            max_total_tokens=self.max_total_tokens,
            max_cost_usd=self.max_cost_usd,
            max_affected_items=self.max_affected_items,
            max_operations=self.max_operations,
        )

    # -- LLM -------------------------------------------------------------

    def ensure_llm(self) -> None:
        if self.llm_calls >= self.max_llm_calls:
            raise BudgetExceeded(
                "max_llm_calls",
                f"LLM 调用次数达到上限 {self.max_llm_calls}",
            )
        if self.tokens_in + self.tokens_out >= self.max_total_tokens:
            raise BudgetExceeded(
                "max_total_tokens",
                f"token 总量达到上限 {self.max_total_tokens}",
            )
        if self.cost_usd >= self.max_cost_usd:
            raise BudgetExceeded(
                "max_cost_usd",
                f"模型成本达到上限 ${self.max_cost_usd:.2f}",
            )

    def record_llm(self, result: Any) -> None:
        self.llm_calls += 1
        self.tokens_in += int(getattr(result, "tokens_in", 0) or 0)
        self.tokens_out += int(getattr(result, "tokens_out", 0) or 0)
        self.cost_usd = round(
            self.cost_usd + float(getattr(result, "cost_usd", 0.0) or 0.0),
            6,
        )

    # -- tools -----------------------------------------------------------

    def ensure_tool(self) -> None:
        if self.tool_calls >= self.max_tool_calls:
            raise BudgetExceeded(
                "max_tool_calls",
                f"工具调用次数达到上限 {self.max_tool_calls}",
            )

    def record_tool(self) -> None:
        self.tool_calls += 1

    # -- plan size -------------------------------------------------------

    def ensure_work(self, *, operations: int, affected_items: int) -> None:
        if operations > self.max_operations:
            raise BudgetExceeded(
                "max_operations",
                f"计划有 {operations} 个操作，超过上限 {self.max_operations}",
            )
        if affected_items > self.max_affected_items:
            raise BudgetExceeded(
                "max_affected_items",
                f"计划影响 {affected_items} 个片段，"
                f"超过上限 {self.max_affected_items}",
            )

    def snapshot(self) -> dict[str, Any]:
        return self.model_dump(mode="json")

    @property
    def exhausted_reason(self) -> str | None:
        if self.llm_calls >= self.max_llm_calls:
            return "max_llm_calls"
        if self.tool_calls >= self.max_tool_calls:
            return "max_tool_calls"
        if self.tokens_in + self.tokens_out >= self.max_total_tokens:
            return "max_total_tokens"
        if self.cost_usd >= self.max_cost_usd:
            return "max_cost_usd"
        return None


class BudgetedExecutor:
    """Counts and gates every tool call made by one orchestration run."""

    def __init__(self, inner, budget: RunBudget) -> None:
        self.inner = inner
        self.budget = budget

    @property
    def db(self):
        return self.inner.db

    @property
    def project(self):
        return self.inner.project

    @property
    def editing_service(self):
        return self.inner.editing_service

    @property
    def session_id(self):
        return getattr(self.inner, "session_id", None)

    def execute(self, name: str, args: dict[str, Any] | None = None) -> Any:
        self.budget.ensure_tool()
        self.budget.record_tool()
        return self.inner.execute(name, args)


class BudgetedEditPlanLLM:
    """Counts and gates every model call made by one orchestration run."""

    def __init__(self, inner, budget: RunBudget) -> None:
        self.inner = inner
        self.budget = budget

    def complete(self, *, stage: str, prompt: str, context: dict[str, Any]):
        self.budget.ensure_llm()
        result = self.inner.complete(
            stage=stage, prompt=prompt, context=context
        )
        self.budget.record_llm(result)
        return result


__all__ = [
    "BudgetExceeded",
    "BudgetedEditPlanLLM",
    "BudgetedExecutor",
    "RunBudget",
]