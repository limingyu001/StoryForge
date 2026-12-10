"""Budget for one brief-mode agent turn.

Extends the shared :class:`RunBudget` with the brief-specific limits from the
redesign: search count, candidate attempts and wall-clock. Every check happens
*before* the call, so an exhausted budget stops the loop instead of discovering
the overrun afterwards.
"""

from __future__ import annotations

import time
from typing import Any

from pydantic import Field

from app.agents.editor.orchestration.budget import BudgetExceeded, RunBudget


class BriefBudget(RunBudget):
    # A single staged act can still use several tool reads; 60k tokens is
    # intentionally above the legacy 20k so one act never exhausts the budget.
    max_total_tokens: int = Field(default=60_000, ge=0)
    max_cost_usd: float = Field(default=0.60, ge=0)
    max_llm_calls: int = Field(default=10, ge=0)
    max_tool_calls: int = Field(default=60, ge=0)
    max_searches: int = Field(default=10, ge=0)
    max_candidate_attempts: int = Field(default=3, ge=0)
    max_wall_clock_ms: int = Field(default=180_000, ge=0)

    searches: int = 0
    candidate_attempts: int = 0
    # Monotonic clock, set by :meth:`start`; never serialized.
    started_at: float = 0.0

    def fresh(self) -> "BriefBudget":
        return BriefBudget(
            max_llm_calls=self.max_llm_calls,
            max_tool_calls=self.max_tool_calls,
            max_total_tokens=self.max_total_tokens,
            max_cost_usd=self.max_cost_usd,
            max_affected_items=self.max_affected_items,
            max_operations=self.max_operations,
            max_searches=self.max_searches,
            max_candidate_attempts=self.max_candidate_attempts,
            max_wall_clock_ms=self.max_wall_clock_ms,
        )

    # -- wall clock ------------------------------------------------------

    def start(self) -> None:
        if self.started_at <= 0:
            self.started_at = time.monotonic()

    def elapsed_ms(self) -> int:
        if self.started_at <= 0:
            return 0
        return int((time.monotonic() - self.started_at) * 1000)

    def ensure_wall_clock(self) -> None:
        if self.max_wall_clock_ms <= 0:
            return
        if self.elapsed_ms() >= self.max_wall_clock_ms:
            raise BudgetExceeded(
                "max_wall_clock_ms",
                f"执行时间达到上限 {self.max_wall_clock_ms} ms",
            )

    # -- searches --------------------------------------------------------

    def ensure_search(self) -> None:
        if self.searches >= self.max_searches:
            raise BudgetExceeded(
                "max_searches",
                f"检索次数达到上限 {self.max_searches}",
            )

    def record_search(self) -> None:
        self.searches += 1

    # -- candidate attempts ---------------------------------------------

    def ensure_candidate(self) -> None:
        if self.candidate_attempts >= self.max_candidate_attempts:
            raise BudgetExceeded(
                "max_candidate_attempts",
                f"候选时间线尝试达到上限 {self.max_candidate_attempts}",
            )

    def record_candidate(self) -> None:
        self.candidate_attempts += 1

    # -- report ----------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        data = self.model_dump(mode="json")
        data.pop("started_at", None)
        data["elapsed_ms"] = self.elapsed_ms()
        return data


__all__ = ["BriefBudget"]