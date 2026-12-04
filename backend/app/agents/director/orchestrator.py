"""Director agent orchestrator (docs section 2).

Drives the 11-state machine, generates shots act-by-act so a 10-minute plan
never exceeds a single model output, checkpoints every act, validates
deterministically, repairs only the offending acts, and degrades to a rule-based
rough cut when the repair budget runs out.

No filesystem paths from the index are ever used: the only file I/O is the
project's own ``editing/`` directory, mediated by ``CheckpointStore``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import ValidationError

from app.agents.director.checkpoints import CheckpointStore
from app.agents.director.contracts import (
    PLAN_SCHEMA_VERSION,
    Act,
    AudioDecision,
    AudioPlan,
    Brief,
    DirectorInput,
    DirectorPlan,
    EvidenceRefs,
    Framing,
    MusicCue,
    Provenance,
    RenderSpec,
    SelfCheck,
    Shot,
    Source,
    Story,
    STRUCTURES,
    SubtitleCue,
    TextPlan,
)
from app.agents.director.errors import (
    DirectorJobError,
    ValidationReport,
)
from app.agents.director.fallback import _build_clip_pool, build_fallback_plan
from app.agents.director.index_view import IndexView
from app.agents.director.llm import DirectorLLM, LLMResult, StubLLM, default_llm
from app.agents.director.states import (
    DirectorEvent,
    DirectorState,
    StateTrace,
    StateTraceEntry,
    Transition,
    TransitionContext,
    resolve,
)
from app.agents.director.validator import (
    issues_for_prompt,
    normalize_plan,
    validate_plan,
)

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_S = 45 * 60


def compute_input_hash(inp: DirectorInput, view: IndexView) -> str:
    """Idempotency key (docs 2.3 invariant 1).

    Any change to the index, the user's raw request, normalised parameters or
    the plan schema produces a different hash, so a stale plan is never reused.
    """

    normalised = json.dumps(
        {
            "intent": inp.intent.model_dump(mode="json"),
            "constraints": inp.constraints.model_dump(mode="json"),
            "policy": inp.policy.model_dump(mode="json"),
            "schema_version": PLAN_SCHEMA_VERSION,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    material = "|".join(
        [
            view.generated_at_utc,
            view.index_hash,
            inp.intent.raw_text,
            normalised,
        ]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class _Cancelled(Exception):
    pass


@dataclass
class RunResult:
    job_id: str
    state: DirectorState
    plan: DirectorPlan | None
    input_hash: str
    cost_usd: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    attempts: int = 0
    repair_attempts: int = 0
    revision_count: int = 0
    degraded: bool = False
    published: bool = False
    error_code: str | None = None
    error_message: str | None = None
    warnings: list[str] = field(default_factory=list)
    validation_errors: list[str] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    trace: list[StateTraceEntry] = field(default_factory=list)


class DirectorOrchestrator:
    def __init__(
        self,
        *,
        inp: DirectorInput,
        store: CheckpointStore,
        llm: DirectorLLM | None = None,
        view: IndexView | None = None,
        start_state: DirectorState = DirectorState.QUEUED,
        start_seq: int = 0,
        attempts: int = 0,
        repair_attempts: int = 0,
        revision_count: int = 0,
        feedback: str | None = None,
        review_action: Literal["approve", "reject", "timeout"] | None = None,
        existing_plan: DirectorPlan | None = None,
        cancel_check: Callable[[], bool] | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        on_transition: Callable[[DirectorState], None] | None = None,
    ) -> None:
        self.inp = inp
        self.store = store
        self.llm: DirectorLLM = llm or default_llm()
        self._load_error: str | None = None
        try:
            self.view = view or IndexView.from_dict(inp.index)
        except ValueError as exc:
            # Defer to loading so the failure is recorded as E101 via the
            # state machine instead of escaping from the constructor.
            self.view = IndexView()
            self._load_error = str(exc)
        self.state = start_state
        self.trace = StateTrace(start_seq=start_seq)
        self.attempts = attempts + 1
        self.repair_attempts = repair_attempts
        self.revision_count = revision_count
        self.feedback = feedback
        self.review_action = review_action
        self.existing_plan = existing_plan
        self.cancel_check = cancel_check or (lambda: False)
        self.timeout_s = timeout_s
        self.on_transition = on_transition
        self.started_at = time.monotonic()

        self.input_hash = compute_input_hash(inp, self.view)
        self.cost_usd = 0.0
        self.tokens_in = 0
        self.tokens_out = 0
        self.model_name = "stub"
        self.retry = 0
        self.error_code: str | None = None
        self.error_message: str | None = None
        self.warnings: list[str] = []
        self._degradation_reasons: list[str] = []
        self.validation_errors: list[str] = []
        self.plan: DirectorPlan | None = existing_plan
        self.published = False
        self._act_shots: dict[str, list[dict[str, Any]]] = {}
        self._story: Story | None = None
        self._brief: Brief | None = None
        self._last_report: ValidationReport | None = None

    # -- state helpers --------------------------------------------------

    def _ctx(self) -> TransitionContext:
        return TransitionContext(
            retry=self.retry,
            repair=self.repair_attempts,
            revision=self.revision_count,
            hitl=self.inp.policy.hitl,
            dry_run=self.inp.policy.dry_run,
            short_source_action=self.inp.policy.short_source_action,
            max_repair_attempts=self.inp.constraints.max_repair_attempts,
        )

    def _emit(self, event: DirectorEvent, payload: dict[str, Any] | None = None) -> Transition:
        transition = resolve(self.state, event, self._ctx())
        self.trace.append(self.state, transition, payload)
        logger.debug(
            "director %s: %s + %s -> %s",
            self.inp.job_id,
            self.state.value,
            event.value,
            transition.target.value,
        )
        self.state = transition.target
        if self.on_transition is not None:
            try:
                self.on_transition(self.state)
            except Exception:  # pragma: no cover - progress reporting is best effort
                logger.exception("director %s: on_transition failed", self.inp.job_id)
        return transition

    def _check_interrupt(self) -> None:
        if self.cancel_check():
            self._emit(DirectorEvent.CANCEL)
            raise _Cancelled()
        if time.monotonic() - self.started_at > self.timeout_s:
            self.error_code = "E601"
            self.error_message = "生成超时，请重试"
            self._emit(DirectorEvent.TIMEOUT, {"error_code": "E601"})
            raise DirectorJobError("E601")

    def _call_llm(self, stage: str, prompt: str, context: dict[str, Any]) -> dict[str, Any]:
        """Single model call with retry, cost ceiling and JSON parsing."""

        last_error: Exception | None = None
        for attempt in range(2):
            self._check_interrupt()
            self.retry = attempt
            try:
                result: LLMResult = self.llm.complete(
                    stage=stage, prompt=prompt, context=context
                )
                self.cost_usd += result.cost_usd
                self.tokens_in += result.tokens_in
                self.tokens_out += result.tokens_out
                self.model_name = result.model
                self.store.write_prompt_snapshot(
                    self.trace.next_seq,
                    {"stage": stage, "attempt": attempt, "prompt": prompt[:8000]},
                )
                if self.cost_usd > self.inp.constraints.max_cost_usd:
                    raise DirectorJobError(
                        "E401",
                        f"累计成本 {self.cost_usd:.4f} 超过上限 "
                        f"{self.inp.constraints.max_cost_usd}",
                    )
                payload = json.loads(result.text)
                if not isinstance(payload, dict):
                    raise ValueError("模型输出不是 JSON 对象")
                self.retry = 0
                return payload
            except DirectorJobError:
                raise
            except (ValueError, json.JSONDecodeError) as exc:
                last_error = exc
                logger.warning("director %s: %s 输出非法 JSON (第 %d 次)", stage, attempt + 1)
                if attempt == 0:
                    self._emit(DirectorEvent.MODEL_RETRYABLE, {"stage": stage})
                    continue
        raise DirectorJobError(
            "E201" if stage == "planning" else "E202",
            f"{stage} 输出无法解析为 JSON: {last_error}",
        )

    # -- pipeline stages -------------------------------------------------

    def _fail_loading(self, detail: str) -> None:
        self.error_code, self.error_message = "E101", "素材分析结果不可用，请重新分析"
        # LOAD_ERROR with retry<2 loops; a fatal load error must land on FAILED.
        self.retry = 2
        self._emit(DirectorEvent.LOAD_ERROR, {"detail": detail})

    def _do_loading(self) -> None:
        self._check_interrupt()
        view = self.view
        if self._load_error:
            self._fail_loading(self._load_error)
            return
        if not view.media:
            self._fail_loading("index 中没有素材清单")
            return

        if view.total_source_ms < self.inp.intent.target_duration_ms:
            self._emit(
                DirectorEvent.SOURCE_TOO_SHORT,
                {
                    "source_ms": view.total_source_ms,
                    "target_ms": self.inp.intent.target_duration_ms,
                },
            )
            if self.state == DirectorState.FAILED:
                self.error_code, self.error_message = "E102", "素材时长不够，无法生成 10 分钟成片"
                return
            # clamp_to_source: keep a normalised brief with the reduced target.
            self.inp = self.inp.model_copy(
                update={
                    "intent": self.inp.intent.model_copy(
                        update={"target_duration_ms": view.total_source_ms}
                    )
                }
            )
            self.input_hash = compute_input_hash(self.inp, view)
            self.warnings.append(
                f"素材总时长 {view.total_source_ms}ms，目标时长已按 clamp_to_source 缩短"
            )
        else:
            self._emit(DirectorEvent.LOADED)
        if view.truncated:
            self.warnings.append("index 标注 truncated=true，证据可能不完整")

    def _do_briefing(self) -> None:
        self._check_interrupt()
        assumptions: list[str] = []
        intent = self.inp.intent
        if intent.raw_text == "":
            assumptions.append("用户未提供需求原文，使用默认风格")
        if intent.target_duration_ms != 600_000:
            assumptions.append(f"目标时长归一为 {intent.target_duration_ms}ms")
        if self.feedback:
            assumptions.append(f"并入人工反馈：{self.feedback}")
        self._brief = Brief(
            **intent.model_dump(),
            assumptions=assumptions,
        )
        self.store.write_artifact("brief.json", self._brief.model_dump(mode="json"))
        self._emit(
            DirectorEvent.BRIEF_AMBIGUOUS if assumptions else DirectorEvent.BRIEF_READY,
            {"assumptions": assumptions},
        )

    def _planning_context(self) -> dict[str, Any]:
        constraints = self.inp.constraints
        target = self.inp.intent.target_duration_ms
        count = constraints.target_acts
        per_act = max(1, target // count)
        media_ids = self.view.media_ids()
        acts = []
        for index in range(count):
            start = index * per_act
            act_target = target - start if index == count - 1 else per_act
            acts.append(
                Act(
                    act_id=f"act_{index + 1}",
                    purpose=f"第 {index + 1} 段：承接素材时间线",
                    target_ms=act_target,
                    media_ids=media_ids,
                    scene_ids=[s.scene_id for s in self.view.scenes][:4],
                ).model_dump(mode="json")
            )
        return {
            "structure": self._preset_structure(),
            "logline": self.inp.intent.raw_text[:80] or "按素材时间线展开的横屏长片",
            "acts": acts,
        }

    def _preset_structure(self) -> str:
        preset = self.inp.policy.narrative_preset
        mapping = {
            "chaptered": "chaptered",
            "chronological": "chronological",
            "three_act": "three_act",
            "hook_first": "hook_first",
            "auto": "chaptered",
        }
        return mapping.get(preset, "chaptered")

    def _coerce_story(self, payload: Any) -> Story | None:
        """Normalise a model-authored story skeleton.

        Unknown extra keys are ignored, fabricated media/scene IDs are dropped,
        and an invalid structure falls back to the configured preset. Returning
        ``None`` means the deterministic act layout should be used.
        """

        if not isinstance(payload, dict):
            return None
        raw_acts = payload.get("acts")
        if not isinstance(raw_acts, list) or not raw_acts:
            return None

        structure = payload.get("structure")
        if structure not in STRUCTURES:
            structure = self._preset_structure()

        valid_media = set(self.view.media_ids())
        valid_scenes = self.view.scene_ids
        default_target = max(
            1,
            self.inp.intent.target_duration_ms // max(1, len(raw_acts)),
        )

        acts: list[dict[str, Any]] = []
        seen: set[str] = set()
        for number, item in enumerate(raw_acts, start=1):
            if not isinstance(item, dict):
                continue
            act_id = str(item.get("act_id") or f"act_{number}").strip()
            if not act_id or act_id in seen:
                act_id = f"act_{number}"
            seen.add(act_id)
            try:
                target_ms = int(item.get("target_ms") or 0)
            except (TypeError, ValueError):
                target_ms = 0
            if target_ms <= 0:
                target_ms = default_target
            media_ids = [
                str(media_id)
                for media_id in item.get("media_ids") or []
                if str(media_id) in valid_media
            ] or sorted(valid_media)
            scene_ids = [
                str(scene_id)
                for scene_id in item.get("scene_ids") or []
                if str(scene_id) in valid_scenes
            ]
            acts.append(
                {
                    "act_id": act_id,
                    "purpose": str(item.get("purpose") or ""),
                    "target_ms": target_ms,
                    "media_ids": media_ids,
                    "scene_ids": scene_ids,
                }
            )

        if not acts:
            return None
        try:
            return Story(
                structure=structure,
                logline=str(payload.get("logline") or "")[:200],
                acts=[Act(**act) for act in acts],
            )
        except ValidationError:
            return None

    def _do_planning(self) -> None:
        self._check_interrupt()
        context = self._planning_context()
        cached = self.store.read_checkpoint("structure.json")
        if cached and not self.feedback:
            payload = cached
            self.warnings.append("planning 复用 checkpoint")
        else:
            payload = self._call_llm(
                "planning",
                self._planning_prompt(context),
                context,
            )
            self.store.write_checkpoint("structure.json", payload)
            self.store.clear_acts()

        story = self._coerce_story(payload)
        if story is None:
            logger.warning(
                "director %s: planning output unusable, using deterministic acts",
                self.inp.job_id,
            )
            self.warnings.append("模型给出的幕结构不合法，已按素材时间线均分")
            self._degradation_reasons.append("叙事结构由规则兜底")
            story = Story.model_validate(context)
        self._story = story
        self.store.write_checkpoint("structure.json", story.model_dump(mode="json"))
        self._emit(DirectorEvent.STRUCTURE_READY, {"acts": len(story.acts)})

    def _context_json(self) -> dict[str, Any]:
        """The material inventory + analysis the model reasons over.

        Kept as the raw index so scene summaries, highlights and overviews are
        available to the model; the validator still reads ``IndexView``.
        """

        index = self.inp.index
        return {
            "generated_at_utc": index.get("generated_at_utc", ""),
            "truncated": index.get("truncated", False),
            "media": index.get("media", []),
            "overviews": index.get("overviews", {}),
            "scenes": index.get("scenes", []),
            "key_moments": index.get("key_moments", []),
            "utterances": index.get("utterances", []),
        }

    @staticmethod
    def _dump(value: Any, limit: int = 60_000) -> str:
        text = json.dumps(value, ensure_ascii=False)
        return text if len(text) <= limit else text[:limit] + "…(truncated)"

    def _act_evidence(self, act: Act) -> dict[str, Any]:
        allowed = set(act.media_ids) or set(self.view.media_ids())
        index = self.inp.index
        media = [
            item
            for item in index.get("media", [])
            if isinstance(item, dict) and item.get("media_id") in allowed
        ]
        scenes = [
            item
            for item in index.get("scenes", [])
            if isinstance(item, dict) and item.get("media_id") in allowed
        ]
        moments = [
            item
            for item in index.get("key_moments", [])
            if isinstance(item, dict) and item.get("media_id") in allowed
        ]
        utterances = [
            item
            for item in index.get("utterances", [])
            if isinstance(item, dict) and item.get("media_id") in allowed
        ]
        overviews = {
            media_id: overview
            for media_id, overview in (index.get("overviews") or {}).items()
            if media_id in allowed
        }
        return {
            "media": media,
            "overviews": overviews,
            "scenes": scenes,
            "key_moments": moments,
            "utterances": utterances,
        }

    @staticmethod
    def _shot_schema(act_id: str) -> str:
        return (
            '{"shot_id":"shot_temp","act_id":"' + act_id + '",'
            '"source":{"media_id":"media_x","in_ms":0,"out_ms":3000},'
            '"role":"hook|build|turn|payoff|outro","purpose":"一句话说明这场戏",'
            '"evidence_refs":{"scene_ids":["media_x:scene_0001"],"moment_ids":[],"utterance_ids":[]},'
            '"speed":1.0,"transition_in":"cut|fade|dissolve|whip","transition_ms":0,'
            '"framing":{"mode":"original|crop_center|kenburns","scale":1.0},'
            '"subtitle":null,'
            '"audio":{"keep_native":true,"native_gain_db":0,"music_cue_id":null,"duck_db":-8},'
            '"confidence":0.8,"uncertain_reason":null}'
        )

    def _shot_rules(self) -> str:
        constraints = self.inp.constraints
        return (
            f"单镜头时长必须在 {constraints.min_shot_ms}-{constraints.max_shot_ms}ms；"
            "source.in_ms/out_ms 是该素材内的局部毫秒，必须满足 "
            "0 <= in_ms < out_ms <= 该素材 duration_ms；"
            "每个镜头 evidence_refs 至少一个非空，且 ID 必须原样来自下方 scenes/key_moments/utterances；"
            "source.media_id 必须是该幕 media 清单中的一个；"
            "transition_in 为 cut 时 transition_ms 必须为 0，否则 0-800；"
            f"speed 必须在 0.5-2.0；confidence 在 0-1，低于 0.5 必须给 uncertain_reason；"
            f"全片镜头数不超过 {constraints.max_shots}，单幕不超过 {constraints.max_shots_per_act}。"
            "禁止编造任何 ID 或时间区间。"
        )

    def _planning_prompt(self, context: dict[str, Any]) -> str:
        return (
            "你是视频剪辑导演。第一步：阅读项目的素材清单与内容分析结果，"
            "判断每个素材适合承担什么叙事作用；第二步：为用户需求规划故事板结构。\n"
            f"用户需求：{self.inp.intent.raw_text or '（未填写，自行判断）'}\n"
            f"目标时长：{self.inp.intent.target_duration_ms}ms；"
            f"目标幕数：{self.inp.constraints.target_acts}（允许 ±1）\n"
            f"结构预设：{self._preset_structure()}\n"
            f"素材与分析索引（JSON）：{self._dump(self._context_json())}\n"
            "只输出一个 JSON 对象，格式：\n"
            '{"structure":"chaptered|chronological|three_act|hook_first|montage",'
            '"logline":"一句话故事线",'
            '"acts":[{"act_id":"act_1","purpose":"这一幕讲什么",'
            '"target_ms":100000,"media_ids":["media_x"],'
            '"scene_ids":["media_x:scene_0001"]}]}\n'
            "要求：act_id 从 act_1 连续编号；acts[].target_ms 之和接近目标时长；"
            "每幕 media_ids 必须来自素材清单；scene_ids 必须原样引用索引里的 scene_id；"
            "先决定每一幕使用哪些素材的哪些场景，再分配时长。"
        )

    def _generate_act_shots(self) -> dict[str, list[dict[str, Any]]]:
        """Deterministic 'answer key' for the stub adapter.

        A real adapter derives shots from the prompt + index; the stub is given
        this pre-computed legal shot set so offline runs produce a plan that
        passes R01-R14. Clips are consumed in timeline order, which also keeps
        R06 (monotonic act / media order) satisfied.
        """

        if self._story is None:
            return {}
        pool = _build_clip_pool(self.inp, self.view)
        # Timeline order is what matters here, not narrative-role ranking.
        pool = sorted(pool, key=lambda c: (c.global_start, c.in_ms))
        constraints = self.inp.constraints
        result: dict[str, list[dict[str, Any]]] = {a.act_id: [] for a in self._story.acts}
        cursor = 0
        pool_len = len(pool)

        for index, act in enumerate(self._story.acts):
            remaining = act.target_ms
            guard = 0
            while remaining > 0 and pool_len and guard < constraints.max_shots:
                guard += 1
                clip = pool[cursor % pool_len]
                cursor += 1
                available = clip.out_ms - clip.in_ms
                if available <= 0:
                    continue
                if remaining < constraints.min_shot_ms:
                    if result[act.act_id]:
                        last = result[act.act_id][-1]
                        cap = (
                            self.view.duration_of(last["source"]["media_id"]) or 0
                        ) - last["source"]["out_ms"]
                        headroom = constraints.max_shot_ms - (
                            last["source"]["out_ms"] - last["source"]["in_ms"]
                        )
                        extra = min(remaining, cap, headroom)
                        if extra > 0:
                            last["source"]["out_ms"] += int(extra)
                            remaining -= extra
                    break
                take = min(available, remaining, constraints.max_shot_ms)
                if take < constraints.min_shot_ms:
                    continue
                shot = Shot(
                    shot_id="shot_temp",
                    act_id=act.act_id,
                    source=Source(
                        media_id=clip.scene.media_id,
                        in_ms=clip.in_ms,
                        out_ms=clip.in_ms + int(take),
                    ),
                    role="hook" if index == 0 and not result[act.act_id] else "build",
                    purpose=f"第 {index + 1} 段：{clip.scene.narrative_role or '素材片段'}",
                    evidence_refs=EvidenceRefs(scene_ids=[clip.scene.scene_id]),
                    speed=1.0,
                    transition_in="cut",
                    transition_ms=0,
                    framing=Framing(),
                    subtitle=None,
                    audio=AudioDecision(
                        keep_native=True,
                        music_cue_id=f"cue_{index + 1:02d}",
                    ),
                    confidence=0.78,
                )
                result[act.act_id].append(shot.model_dump(mode="json"))
                remaining -= take
        return result

    def _do_scripting(self) -> None:
        if self._story is None:
            cached = self.store.read_checkpoint("structure.json")
            self._story = Story.model_validate(cached) if cached else Story(acts=[])
        self._act_shots = self._generate_act_shots()
        completed = set(self.store.completed_act_ids())

        for act in self._story.acts:
            self._check_interrupt()
            if act.act_id in completed:
                existing = self.store.read_act(act.act_id)
                if existing:
                    self.warnings.append(f"{act.act_id} 复用幕级 checkpoint")
                    self._emit(DirectorEvent.ACT_DONE, {"act_id": act.act_id})
                    continue
            context = {
                "act": act.model_dump(mode="json"),
                "shots": self._act_shots.get(act.act_id, []),
            }
            payload = self._call_llm(
                "scripting",
                self._scripting_prompt(act),
                context,
            )
            raw_shots = payload.get("shots") if isinstance(payload, dict) else None
            shots = self._coerce_shots(raw_shots, act.act_id)
            if not isinstance(raw_shots, list):
                # The model ignored the contract entirely; keep the job
                # progressable with the deterministic shot set.
                shots = self._coerce_shots(
                    self._act_shots.get(act.act_id, []), act.act_id
                )
                self.warnings.append(
                    f"{act.act_id} 没有返回镜头列表，已使用规则生成的分镜"
                )
                self._degradation_reasons.append(f"{act.act_id} 分镜由规则兜底")
            elif len(shots) < len(raw_shots):
                # An explicit empty list stays empty so validating enters the
                # repair loop (or the deterministic fallback) as designed.
                dropped = len(raw_shots) - len(shots)
                self.warnings.append(
                    f"{act.act_id} 有 {dropped} 个镜头不符合契约，已剔除"
                )
                self._degradation_reasons.append(
                    f"{act.act_id} 的部分镜头被剔除"
                )
            self.store.write_act(act.act_id, {"shots": shots})
            self._emit(DirectorEvent.ACT_DONE, {"act_id": act.act_id})

        self.plan = self._assemble()
        self.store.write_checkpoint(
            "shots.raw.json", self.plan.model_dump(mode="json")
        )
        self._emit(DirectorEvent.ALL_ACTS_DONE, {"shots": len(self.plan.shots)})

    def _coerce_shots(
        self, raw: Any, act_id: str
    ) -> list[dict[str, Any]]:
        """Validate model shots against the wire contract.

        Invalid entries are dropped rather than crashing assembly. The caller
        records a degradation warning, and the validator/repair loop can still
        converge (or the deterministic fallback takes over).
        """

        if not isinstance(raw, list):
            return []
        valid: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            candidate = dict(item)
            candidate["shot_id"] = str(candidate.get("shot_id") or "shot_temp")
            # The model is generating this act; pin the act id so a copy/paste
            # mistake does not leak shots into another act.
            candidate["act_id"] = act_id
            try:
                valid.append(Shot.model_validate(candidate).model_dump(mode="json"))
            except ValidationError:
                continue
        return valid

    def _scripting_prompt(self, act: Act) -> str:
        evidence = self._act_evidence(act)
        story = self._story.model_dump(mode="json") if self._story else {}
        return (
            f"现在为第 {act.act_id} 幕生成镜头表。这一幕的目标时长是 {act.target_ms}ms，"
            f"这一幕主要讲述：{act.purpose or '承接素材时间线'}。\n"
            f"故事结构：{self._dump(story, 8000)}\n"
            f"本幕可用的素材与证据（JSON）：{self._dump(evidence)}。\n"
            f"镜头规则：{self._shot_rules()}\n"
            "先根据证据决定这一场戏怎么讲，再给出具体 in/out。"
            "所有镜头按成片顺序排列；本幕镜头总屏幕时长应接近 target_ms（±15%）。\n"
            "只输出一个 JSON 对象：{\"shots\":[shot, ...]}。每个 shot 的字段与示例：\n"
            f"{self._shot_schema(act.act_id)}"
        )

    def _assemble(self) -> DirectorPlan:
        assert self._story is not None
        all_shots: list[dict[str, Any]] = []
        for act in self._story.acts:
            payload = self.store.read_act(act.act_id) or {}
            all_shots.extend(payload.get("shots", []))

        # Cached act checkpoints may predate a contract change: validate before
        # assembly so a corrupt checkpoint degrades instead of raising a 500.
        validated: list[Shot] = []
        for raw in all_shots:
            if not isinstance(raw, dict):
                continue
            candidate = dict(raw)
            candidate["shot_id"] = str(candidate.get("shot_id") or "shot_temp")
            try:
                validated.append(Shot.model_validate(candidate))
            except ValidationError:
                continue
        dropped = len(all_shots) - len(validated)
        if dropped:
            self.warnings.append(f"有 {dropped} 个缓存镜头不符合契约，已跳过")
        # Global re-numbering after all acts are merged (docs 2.1).
        renumbered: list[dict[str, Any]] = []
        for index, shot in enumerate(validated, start=1):
            data = shot.model_dump(mode="json")
            data["shot_id"] = f"shot_{index:04d}"
            renumbered.append(data)

        brief = self._brief or Brief(**self.inp.intent.model_dump())
        cues: list[MusicCue] = []
        cursor = 0
        for index, act in enumerate(self._story.acts):
            act_shots = [s for s in renumbered if s.get("act_id") == act.act_id]
            act_ms = sum(
                s["source"]["out_ms"] - s["source"]["in_ms"] for s in act_shots
            )
            cues.append(
                MusicCue(
                    cue_id=f"cue_{index + 1:02d}",
                    asset_id=None,
                    act_id=act.act_id,
                    in_ms=cursor,
                    out_ms=cursor + act_ms,
                    gain_db=-6.0,
                    fade_in_ms=800 if index else 0,
                    fade_out_ms=800,
                    mood=f"第 {index + 1} 段情绪铺底",
                )
            )
            cursor += act_ms

        subtitles: list[SubtitleCue] = []
        for act in self._story.acts:
            act_shots = [s for s in renumbered if s.get("act_id") == act.act_id]
            if act_shots:
                subtitles.append(
                    SubtitleCue(
                        text=f"第 {act.act_id.split('_')[-1]} 章",
                        shot_id=act_shots[0]["shot_id"],
                        in_offset_ms=0,
                        out_offset_ms=-500,
                        style="chapter_card",
                    )
                )

        degraded_reason = (
            "；".join(dict.fromkeys(self._degradation_reasons)) or None
        )
        plan = DirectorPlan(
            schema_version=PLAN_SCHEMA_VERSION,
            job_id=self.inp.job_id,
            project_id=self.inp.project_id,
            status="degraded" if degraded_reason else "ok",
            degraded_reason=degraded_reason,
            brief=brief,
            story=self._story,
            shots=[Shot.model_validate(s) for s in renumbered],
            audio_plan=AudioPlan(mode="ducked_mix", music_cues=cues),
            text_plan=TextPlan(
                title=(self.inp.intent.raw_text or "未命名成片")[:20],
                subtitles=subtitles,
            ),
            render_spec=RenderSpec(
                total_duration_ms=self.inp.intent.target_duration_ms,
                aspect_ratio=self.inp.intent.aspect_ratio,
            ),
            self_check=SelfCheck(warnings=list(self.warnings)),
            provenance=Provenance(
                model=self.model_name,
                tokens_in=self.tokens_in,
                tokens_out=self.tokens_out,
                cost_usd=round(self.cost_usd, 6),
                attempts=self.attempts,
                repair_attempts=self.repair_attempts,
                input_hash=self.input_hash,
                index_hash=self.view.index_hash,
            ),
        )
        return normalize_plan(plan, self.view)

    def _do_validating(self) -> None:
        assert self.plan is not None
        while True:
            self._check_interrupt()
            report = validate_plan(self.plan, self.inp, self.view)
            self._last_report = report
            self.validation_errors = report.error_codes()
            self.store.write_checkpoint(
                "validation.json",
                {"ok": report.ok, "issues": [i.model_dump() for i in report.issues]},
            )
            if report.ok:
                self._emit(DirectorEvent.VALID, {"warnings": [w.message for w in report.warnings]})
                break
            if self.repair_attempts < self.inp.constraints.max_repair_attempts:
                self._emit(
                    DirectorEvent.INVALID,
                    {"errors": issues_for_prompt(report), "acts": sorted(report.acts_with_errors())},
                )
                self._do_repairing()
                self.repair_attempts += 1
                continue
            # Repair budget exhausted -> deterministic fallback (2.4).
            self.plan = build_fallback_plan(
                self.inp,
                self.view,
                story=self._story,
                input_hash=self.input_hash,
                reason=f"校验未通过且修复轮次用尽：{', '.join(report.error_codes()[:5])}",
            )
            self.error_code, self.error_message = "E301", "方案已按规则兜底，建议人工检查"
            self._emit(
                DirectorEvent.INVALID,
                {"degraded": True, "error_code": "E301"},
            )
            break

    def _do_repairing(self) -> None:
        assert self._story is not None and self._last_report is not None
        acts_by_id = {act.act_id: act for act in self._story.acts}
        broken = self._last_report.acts_with_errors() & set(acts_by_id)
        if not broken:
            broken = set(acts_by_id)
        issues = issues_for_prompt(self._last_report)
        for act_id in sorted(broken):
            self._check_interrupt()
            act = acts_by_id[act_id]
            current = (
                [
                    shot.model_dump(mode="json")
                    for shot in (self.plan.shots if self.plan else [])
                    if shot.act_id == act_id
                ]
                or self._act_shots.get(act_id, [])
            )
            prompt = (
                f"上一次第 {act_id} 幕的镜头表未通过校验。请只修复这一幕，"
                "并根据错误重新选择素材区间。\n"
                f"校验错误：\n{issues}\n"
                f"本幕目标时长：{act.target_ms}ms；这一幕讲述：{act.purpose or '承接素材时间线'}\n"
                f"当前镜头（JSON）：{self._dump(current, 12000)}\n"
                f"本幕可用素材与证据（JSON）：{self._dump(self._act_evidence(act), 20000)}\n"
                f"镜头规则：{self._shot_rules()}\n"
                "只输出一个 JSON 对象：{\"shots\":[shot, ...]}，字段与示例：\n"
                f"{self._shot_schema(act_id)}"
            )
            payload = self._call_llm(
                "repairing",
                prompt,
                {"act_id": act_id, "shots": current},
            )
            raw_shots = payload.get("shots") if isinstance(payload, dict) else None
            shots = self._coerce_shots(raw_shots, act_id)
            if not isinstance(raw_shots, list):
                shots = current
            self.store.write_act(act_id, {"shots": shots})
        self.plan = self._assemble()
        self._emit(DirectorEvent.REPAIRED, {"acts": sorted(broken)})

    # -- review / publish ------------------------------------------------

    def _handle_review(self) -> bool:
        """Returns True when the run should stop immediately."""

        if self.state != DirectorState.AWAITING_REVIEW or not self.review_action:
            return False
        if self.review_action == "timeout":
            self._emit(
                DirectorEvent.REVIEW_TIMEOUT,
                {"reason": "24h 无响应，按 review_timeout_action 自动通过"},
            )
            return False
        if self.review_action == "approve":
            self._emit(DirectorEvent.APPROVED, {"reviewer": "api"})
            return False
        self._emit(
            DirectorEvent.REJECTED,
            {"feedback": self.feedback or ""},
        )
        if self.state == DirectorState.FAILED:
            self.error_code, self.error_message = (
                "E501",
                "方案多次未通过，请补充更明确的需求",
            )
            return True
        self.revision_count += 1
        self.store.clear_acts()
        return False

    def _publish(self) -> None:
        if self.plan is None:
            return
        data = self.plan.model_dump(mode="json")
        if self.state == DirectorState.COMPLETED:
            self.store.write_artifact("plan.v1.json", data)
            self.store.write_artifact("plan.latest.json", data)
            self.store.write_artifact("director_plan.json", data)
            self.published = True
        elif self.state == DirectorState.AWAITING_REVIEW:
            self.store.write_artifact("plan.pending.json", data)
        # dry_run stops at validating: no artifact is published.

    # -- entry point -----------------------------------------------------

    def run(self) -> RunResult:
        try:
            if self._handle_review():
                return self._result()
            if self.state == DirectorState.QUEUED:
                self._emit(DirectorEvent.START)
            if self.state == DirectorState.LOADING:
                self._do_loading()
            if self.state == DirectorState.BRIEFING:
                self._do_briefing()
            if self.state == DirectorState.PLANNING:
                self._do_planning()
            if self.state == DirectorState.SCRIPTING:
                self._do_scripting()
            if self.state == DirectorState.VALIDATING:
                self._do_validating()
        except _Cancelled:
            self.error_code, self.error_message = None, None
        except DirectorJobError as exc:
            self.error_code = exc.code
            self.error_message = exc.message
            if self.state not in {
                DirectorState.FAILED,
                DirectorState.CANCELLED,
                DirectorState.COMPLETED,
            }:
                try:
                    self._emit(DirectorEvent.MODEL_FATAL, {"error_code": exc.code})
                except Exception:  # pragma: no cover - defensive
                    self.state = DirectorState.FAILED
        self._publish()
        return self._result()

    def _result(self) -> RunResult:
        events = [
            {
                "seq": entry.seq,
                "from_state": entry.from_state.value,
                "to_state": entry.to_state.value,
                "event": entry.event.value,
                "payload": entry.payload,
            }
            for entry in self.trace.entries
        ]
        degraded = bool(self.plan and self.plan.status == "degraded")
        return RunResult(
            job_id=self.inp.job_id,
            state=self.state,
            plan=self.plan,
            input_hash=self.input_hash,
            cost_usd=round(self.cost_usd, 6),
            tokens_in=self.tokens_in,
            tokens_out=self.tokens_out,
            attempts=self.attempts,
            repair_attempts=self.repair_attempts,
            revision_count=self.revision_count,
            degraded=degraded,
            published=self.published,
            error_code=self.error_code,
            error_message=self.error_message,
            warnings=list(self.warnings)
            + ([i.message for i in self._last_report.warnings] if self._last_report else []),
            validation_errors=self.validation_errors,
            events=events,
            trace=list(self.trace.entries),
        )


def run_director_job(
    inp: DirectorInput,
    *,
    editing_dir: Path,
    llm: DirectorLLM | None = None,
    **kwargs: Any,
) -> RunResult:
    """Convenience entry point used by the API service and tests."""

    store = CheckpointStore(editing_dir)
    return DirectorOrchestrator(inp=inp, store=store, llm=llm, **kwargs).run()
