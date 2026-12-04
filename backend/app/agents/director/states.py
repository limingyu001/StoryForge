"""The 11-state machine (docs section 2.1 / 2.2).

Only two back-edges exist: ``validating -> repairing -> validating`` and
``awaiting_review -> planning``. ``scripting`` loops over acts *inside* the
state (``ACT_DONE``) and deliberately emits no transition event; progress is
tracked by act-level checkpoints instead.

``resolve()`` is pure: it takes the current state, an event and a small context
of guards, and returns the next state. No I/O, no clocks, no randomness.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable


class DirectorState(str, Enum):
    QUEUED = "queued"
    LOADING = "loading"
    BRIEFING = "briefing"
    PLANNING = "planning"
    SCRIPTING = "scripting"
    VALIDATING = "validating"
    REPAIRING = "repairing"
    AWAITING_REVIEW = "awaiting_review"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_STATES = frozenset(
    {DirectorState.COMPLETED, DirectorState.FAILED, DirectorState.CANCELLED}
)


class DirectorEvent(str, Enum):
    START = "START"
    LOADED = "LOADED"
    SOURCE_TOO_SHORT = "SOURCE_TOO_SHORT"
    LOAD_ERROR = "LOAD_ERROR"
    BRIEF_READY = "BRIEF_READY"
    BRIEF_AMBIGUOUS = "BRIEF_AMBIGUOUS"
    STRUCTURE_READY = "STRUCTURE_READY"
    MODEL_RETRYABLE = "MODEL_RETRYABLE"
    MODEL_FATAL = "MODEL_FATAL"
    ACT_DONE = "ACT_DONE"  # internal loop, no transition event written
    ALL_ACTS_DONE = "ALL_ACTS_DONE"
    VALID = "VALID"
    INVALID = "INVALID"
    REPAIRED = "REPAIRED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    REVIEW_TIMEOUT = "REVIEW_TIMEOUT"
    CANCEL = "CANCEL"
    TIMEOUT = "TIMEOUT"


@dataclass(frozen=True)
class TransitionContext:
    """Guards evaluated by ``resolve``. All fields have safe defaults."""

    retry: int = 0
    repair: int = 0
    revision: int = 0
    hitl: bool = False
    dry_run: bool = False
    short_source_action: str = "fail_fast"
    degraded: bool = False
    max_repair_attempts: int = 2
    model_retry_limit: int = 2

    def as_dict(self) -> dict[str, object]:
        return {
            "retry": self.retry,
            "repair": self.repair,
            "revision": self.revision,
            "hitl": self.hitl,
            "dry_run": self.dry_run,
            "short_source_action": self.short_source_action,
            "degraded": self.degraded,
        }


@dataclass(frozen=True)
class Transition:
    source: DirectorState | None  # None means "any state"
    event: DirectorEvent
    target: DirectorState
    guard: Callable[[TransitionContext], bool] | None = None
    note: str = ""
    internal: bool = False  # true => do not append a director_events row

    def matches(self, state: DirectorState, event: DirectorEvent, ctx: TransitionContext) -> bool:
        if self.source is not None and self.source != state:
            return False
        if self.event != event:
            return False
        return self.guard is None or self.guard(ctx)


def _retries_left(ctx: TransitionContext) -> bool:
    return ctx.retry < ctx.model_retry_limit


def _repairs_left(ctx: TransitionContext) -> bool:
    return ctx.repair < ctx.max_repair_attempts


def _revisions_left(ctx: TransitionContext) -> bool:
    return ctx.revision < 2


def _hitl(ctx: TransitionContext) -> bool:
    return ctx.hitl


def _no_hitl(ctx: TransitionContext) -> bool:
    return not ctx.hitl


def _dry_run(ctx: TransitionContext) -> bool:
    return ctx.dry_run


def _fail_fast(ctx: TransitionContext) -> bool:
    return ctx.short_source_action == "fail_fast"


def _clamp(ctx: TransitionContext) -> bool:
    return ctx.short_source_action == "clamp_to_source"


# Ordered: the first matching rule wins, so guards must be mutually exclusive.
TRANSITIONS: tuple[Transition, ...] = (
    # --- global interrupts (checked before every step boundary) ---
    Transition(None, DirectorEvent.CANCEL, DirectorState.CANCELLED, note="协作式取消"),
    Transition(None, DirectorEvent.TIMEOUT, DirectorState.FAILED, note="E601"),
    # --- loading ---
    Transition(DirectorState.QUEUED, DirectorEvent.START, DirectorState.LOADING),
    Transition(DirectorState.LOADING, DirectorEvent.LOADED, DirectorState.BRIEFING),
    Transition(
        DirectorState.LOADING,
        DirectorEvent.SOURCE_TOO_SHORT,
        DirectorState.FAILED,
        _fail_fast,
        note="E102",
    ),
    Transition(
        DirectorState.LOADING,
        DirectorEvent.SOURCE_TOO_SHORT,
        DirectorState.BRIEFING,
        _clamp,
        note="target_duration_ms 夹到素材总长 + warning",
    ),
    Transition(
        DirectorState.LOADING,
        DirectorEvent.LOAD_ERROR,
        DirectorState.LOADING,
        _retries_left,
        note="指数退避 2s / 6s",
    ),
    Transition(
        DirectorState.LOADING,
        DirectorEvent.LOAD_ERROR,
        DirectorState.FAILED,
        note="E101",
    ),
    # --- briefing / planning ---
    Transition(DirectorState.BRIEFING, DirectorEvent.BRIEF_READY, DirectorState.PLANNING),
    Transition(DirectorState.BRIEFING, DirectorEvent.BRIEF_AMBIGUOUS, DirectorState.PLANNING),
    Transition(DirectorState.PLANNING, DirectorEvent.STRUCTURE_READY, DirectorState.SCRIPTING),
    # --- scripting (act loop + model retries) ---
    Transition(
        DirectorState.SCRIPTING,
        DirectorEvent.ACT_DONE,
        DirectorState.SCRIPTING,
        note="状态内循环，写 acts/{act_id}.json，不写迁移事件",
        internal=True,
    ),
    Transition(DirectorState.SCRIPTING, DirectorEvent.ALL_ACTS_DONE, DirectorState.VALIDATING),
    # --- validating / repairing ---
    Transition(
        DirectorState.VALIDATING,
        DirectorEvent.VALID,
        DirectorState.VALIDATING,
        _dry_run,
        note="dry_run 停在 validating，不发布方案",
        internal=True,
    ),
    Transition(
        DirectorState.VALIDATING,
        DirectorEvent.VALID,
        DirectorState.AWAITING_REVIEW,
        _hitl,
    ),
    Transition(
        DirectorState.VALIDATING,
        DirectorEvent.VALID,
        DirectorState.COMPLETED,
        _no_hitl,
    ),
    Transition(
        DirectorState.VALIDATING,
        DirectorEvent.INVALID,
        DirectorState.REPAIRING,
        _repairs_left,
        note="只重跑出错的幕",
    ),
    Transition(
        DirectorState.VALIDATING,
        DirectorEvent.INVALID,
        DirectorState.AWAITING_REVIEW,
        lambda c: _hitl(c) and not _repairs_left(c),
        note="降级兜底，E301",
    ),
    Transition(
        DirectorState.VALIDATING,
        DirectorEvent.INVALID,
        DirectorState.COMPLETED,
        lambda c: not _hitl(c) and not _repairs_left(c),
        note="降级兜底，E301",
    ),
    Transition(DirectorState.REPAIRING, DirectorEvent.REPAIRED, DirectorState.VALIDATING),
    # --- human review ---
    Transition(DirectorState.AWAITING_REVIEW, DirectorEvent.APPROVED, DirectorState.COMPLETED),
    Transition(
        DirectorState.AWAITING_REVIEW,
        DirectorEvent.REJECTED,
        DirectorState.PLANNING,
        _revisions_left,
        note="反馈并入 brief",
    ),
    Transition(
        DirectorState.AWAITING_REVIEW,
        DirectorEvent.REJECTED,
        DirectorState.FAILED,
        note="E501",
    ),
    Transition(
        DirectorState.AWAITING_REVIEW,
        DirectorEvent.REVIEW_TIMEOUT,
        DirectorState.COMPLETED,
        note="auto_approve",
    ),
    # --- model failures (planning / scripting / repairing share these) ---
    Transition(
        DirectorState.PLANNING,
        DirectorEvent.MODEL_RETRYABLE,
        DirectorState.PLANNING,
        _retries_left,
    ),
    Transition(
        DirectorState.SCRIPTING,
        DirectorEvent.MODEL_RETRYABLE,
        DirectorState.SCRIPTING,
        _retries_left,
    ),
    Transition(
        DirectorState.REPAIRING,
        DirectorEvent.MODEL_RETRYABLE,
        DirectorState.REPAIRING,
        _retries_left,
    ),
    Transition(DirectorState.PLANNING, DirectorEvent.MODEL_FATAL, DirectorState.FAILED, note="E201"),
    Transition(DirectorState.SCRIPTING, DirectorEvent.MODEL_FATAL, DirectorState.FAILED, note="E202"),
    Transition(DirectorState.REPAIRING, DirectorEvent.MODEL_FATAL, DirectorState.FAILED, note="E202"),
)


class IllegalTransitionError(RuntimeError):
    def __init__(self, state: DirectorState, event: DirectorEvent, ctx: TransitionContext) -> None:
        super().__init__(
            f"非法状态迁移: {state.value} + {event.value} (ctx={ctx.as_dict()})"
        )
        self.state = state
        self.event = event


def resolve(
    state: DirectorState,
    event: DirectorEvent,
    ctx: TransitionContext | None = None,
) -> Transition:
    """Return the first matching transition or raise ``IllegalTransitionError``."""

    context = ctx or TransitionContext()
    for transition in TRANSITIONS:
        if transition.matches(state, event, context):
            return transition
    raise IllegalTransitionError(state, event, context)


@dataclass
class StateTraceEntry:
    seq: int
    from_state: DirectorState
    to_state: DirectorState
    event: DirectorEvent
    payload: dict[str, object] = field(default_factory=dict)


class StateTrace:
    """Append-only event log; ``ACT_DONE`` is intentionally not recorded."""

    def __init__(self, start_seq: int = 0) -> None:
        self._seq = start_seq
        self.entries: list[StateTraceEntry] = []

    @property
    def next_seq(self) -> int:
        """Seq that the next non-internal transition will receive."""

        return self._seq + 1

    def append(
        self,
        from_state: DirectorState,
        transition: Transition,
        payload: dict[str, object] | None = None,
    ) -> None:
        if transition.internal:
            return
        self._seq += 1
        self.entries.append(
            StateTraceEntry(
                seq=self._seq,
                from_state=from_state,
                to_state=transition.target,
                event=transition.event,
                payload=payload or {},
            )
        )
