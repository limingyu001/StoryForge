"""Editing-agent service behind ``EditingAgentPort``.

v1 supports deterministic detail edits (subtitle text/style, color, existing
transition replacement) through the tool executor. Storyboard revisions and
fully semantic instructions remain unsupported until the agent orchestration
layer exists.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import replace
from typing import Any

from app.agents.director.revision_contracts import (
    DetailEditInstruction,
    DirectorArtifact,
    StoryboardRevision,
    artifact_id,
)
from app.agents.editor.brief.agent_loop import BriefAgentLoop
from app.agents.editor.brief.application import apply_edit_proposal
from app.agents.editor.brief.budget import BriefBudget
from app.agents.editor.brief.candidate import make_proposal_checker
from app.agents.editor.brief.compiler import build_segment_resolver
from app.agents.editor.brief.contracts import (
    ActBrief,
    AddClip,
    AddText,
    EditProposal,
    StorylineBrief,
)
from app.agents.editor.brief.llm import StubBriefAgentLLM
from app.agents.editor.brief.planner import (
    BriefPlanner,
    build_beat_candidates,
    plan_to_operations,
)
from app.agents.editor.brief.prompts import BRIEF_AGENT_SYSTEM_PROMPT
from app.agents.editor.contracts import (
    AppliedOperation,
    ApplyReport,
    Deviation,
    DryRunResult,
    EditingAgentCapabilities,
    ShotListDiff,
)
from app.agents.editor.orchestration.budget import RunBudget
from app.agents.editor.orchestration.llm import (
    OpenAICompatibleEditPlanLLM,
    StubEditPlanLLM,
)
from app.agents.editor.orchestration.orchestrator import (
    EditingAgentOrchestrator,
)
from app.agents.editor.tools.executor import ToolExecutor
from app.editing.service import EditingService
from app.editing.time import utc_now_iso
from app.models.project import Project


def _agent_unavailable() -> dict[str, Any]:
    return {
        "ok": False,
        "error": {
            "code": "AGENT_UNAVAILABLE",
            "message": "剪辑 Agent 没有数据库会话",
        },
    }


def _apply_mode_supported(artifact: DirectorArtifact) -> str | None:
    """v1 only executes atomic plans; ``best_effort`` is a silent-partial trap."""

    if artifact.apply.mode != "atomic":
        return (
            f"v1 只支持 atomic 应用策略，不支持 {artifact.apply.mode}；"
            "请拆成明确的原子指令"
        )
    return None


class EditingAgentService:
    def __init__(
        self,
        *,
        editing_service: EditingService,
        render_service: Any | None = None,
        session_factory=None,
        llm=None,
        orchestrator: EditingAgentOrchestrator | None = None,
        max_llm_attempts: int = 2,
        budget: RunBudget | None = None,
        max_repair_attempts: int = 1,
        max_transaction_retries: int = 1,
        max_affected_shots: int = 150,
        retrieval_service=None,
        asset_catalog=None,
        brief_llm=None,
        brief_budget: BriefBudget | None = None,
        brief_stage_threshold: int = 6,
        brief_stage_max_beats: int = 4,
        brief_total_wall_clock_seconds: int = 540,
    ) -> None:
        self.editing_service = editing_service
        self.render_service = render_service
        self.session_factory = session_factory
        # Kept for brief mode; the legacy orchestrator holds its own reference.
        self.llm = llm
        self.retrieval_service = retrieval_service
        self.asset_catalog = asset_catalog
        self.brief_llm = brief_llm
        self.brief_budget = brief_budget or BriefBudget(
            max_tool_calls=60,
            max_operations=200,
            max_affected_items=150,
        )
        self.brief_stage_threshold = max(1, brief_stage_threshold)
        self.brief_stage_max_beats = max(1, brief_stage_max_beats)
        self.brief_total_wall_clock_seconds = max(
            30, brief_total_wall_clock_seconds
        )
        self.orchestrator = orchestrator or EditingAgentOrchestrator(
            llm=llm,
            max_llm_attempts=max_llm_attempts,
            budget=budget,
            max_repair_attempts=max_repair_attempts,
            max_transaction_retries=max_transaction_retries,
            max_affected_shots=max_affected_shots,
        )

    def capabilities(self) -> EditingAgentCapabilities:
        return EditingAgentCapabilities.default()

    def dry_run(
        self,
        artifact: DirectorArtifact,
        *,
        editing_revision: int,
    ) -> DryRunResult:
        supported = _apply_mode_supported(artifact)
        if supported is not None:
            return DryRunResult(
                artifact_id=artifact_id(artifact),
                shot_list_changed=False,
                conflicts=[supported],
                warnings=[supported],
            )
        if artifact.kind == "detail_edit":
            result = self._execute(artifact, editing_revision, dry_run=True)
        else:
            result = self._execute_storyboard(
                artifact, editing_revision, dry_run=True
            )
        return self._dry_run_result(artifact, result)

    def apply(
        self,
        artifact: DirectorArtifact,
        *,
        editing_revision: int,
    ) -> ApplyReport:
        unsupported = _apply_mode_supported(artifact)
        if unsupported is not None:
            return ApplyReport(
                artifact_id=artifact_id(artifact),
                status="unsupported",
                base_revision=editing_revision,
                new_revision=editing_revision,
                interpreted_as=unsupported,
                warnings=[unsupported],
            )
        if artifact.kind == "detail_edit":
            result = self._execute(artifact, editing_revision, dry_run=False)
        else:
            result = self._execute_storyboard(
                artifact, editing_revision, dry_run=False
            )
        return self._apply_report(artifact, editing_revision, result)

    # --- brief mode ------------------------------------------------------

    def propose_brief(
        self, brief: StorylineBrief, *, progress=None
    ) -> dict[str, Any]:
        """Run the agentic editor and return an EditProposal (never writes)."""

        if self.session_factory is None:
            return _agent_unavailable()
        try:
            with self.session_factory() as db:
                project = db.get(Project, brief.project_id)
                if project is None:
                    return {
                        "ok": False,
                        "error": {"code": "NOT_FOUND", "message": "项目不存在"},
                    }
                loaded = self.editing_service.ensure_document(db, project)
                document = loaded.document
                if (
                    brief.base_editing_revision
                    and brief.base_editing_revision != document.meta.revision
                ):
                    return {
                        "ok": False,
                        "error": {
                            "code": "REVISION_CONFLICT",
                            "message": "故事线 brief 的时间线基线已变化",
                            "details": {
                                "expected": brief.base_editing_revision,
                                "current": document.meta.revision,
                            },
                        },
                    }
                executor = ToolExecutor(
                    db=db,
                    project=project,
                    editing_service=self.editing_service,
                    render_service=self.render_service,
                    session_id=brief.session_id,
                    retrieval_service=self.retrieval_service,
                    asset_catalog=self.asset_catalog,
                )
                llm = self._brief_llm()
                if brief.scope == "build":
                    return self._propose_brief_planned(
                        db,
                        project,
                        brief,
                        llm,
                        document=document,
                        progress=progress,
                    )
                checker = make_proposal_checker(
                    editing_service=self.editing_service,
                    db=db,
                    project=project,
                    brief=brief,
                    max_operations=self.brief_budget.max_operations,
                    max_affected_items=self.brief_budget.max_affected_items,
                )
                loop = BriefAgentLoop(
                    llm,
                    budget=self.brief_budget,
                    proposal_checker=checker,
                    max_prompt_chars=16_000,
                )
                assets_response = executor.execute("list_assets", {})
                assets_seed = {
                    "step": 0,
                    "tool": "list_assets",
                    "ok": bool(assets_response.get("ok")),
                    "seeded": True,
                    "result": assets_response.get("result")
                    if assets_response.get("ok")
                    else None,
                    "error": assets_response.get("error")
                    if not assets_response.get("ok")
                    else None,
                }
                asset_media_ids = [
                    str(item.get("media_id"))
                    for item in (
                        (assets_response.get("result") or {}).get("assets")
                        or []
                    )
                    if item.get("media_id")
                ]
                seeds = self._stage_material_seed(
                    executor,
                    brief,
                    assets_seed=assets_seed,
                    asset_media_ids=asset_media_ids,
                    cache={},
                )
                if progress:
                    progress(
                        "brief_planning",
                        "正在读取时间线并生成修改提案",
                    )
                result = loop.run(
                    brief, executor, seed_observations=seeds
                )
                return {
                    "ok": result.outcome != "failed",
                    "tool": "brief_agent",
                    "result": result.payload(),
                }
        except Exception as exc:  # noqa: BLE001 - port boundary
            return {
                "ok": False,
                "error": {
                    "code": "AGENT_ERROR",
                    "message": str(exc) or exc.__class__.__name__,
                    "retryable": False,
                },
            }

    def _brief_llm(self):
        llm = self.brief_llm or self.llm
        if llm is None or isinstance(llm, StubEditPlanLLM):
            return StubBriefAgentLLM()
        if isinstance(llm, OpenAICompatibleEditPlanLLM):
            # The adapter's default system prompt describes the legacy
            # EditPlan protocol; the brief loop speaks a different one.
            return replace(llm, system_prompt=BRIEF_AGENT_SYSTEM_PROMPT)
        return llm

    def _propose_brief_planned(
        self,
        db,
        project,
        brief: StorylineBrief,
        llm,
        *,
        document,
        progress=None,
    ) -> dict[str, Any]:
        """Bounded planner: candidates in, one constrained LLM call per stage.

        No tool loop: the model only picks from a deterministic shortlist. The
        final proposal is still applied once, with the normal compile /
        dry-run / acceptance path.
        """

        chunks = self._stage_brief_chunks(brief)
        resolver = build_segment_resolver(db, project.id)
        planner = BriefPlanner(llm, budget=self.brief_budget)
        stages: list[dict[str, Any]] = []
        operations: list[Any] = []
        used_ranges: list[tuple[str, int, int]] = []
        used_labels: list[str] = []
        total_tokens = 0
        total_cost = 0.0
        total_reasoning = 0

        for index, chunk in enumerate(chunks, start=1):
            beats = [
                beat for act in chunk.acts for beat in act.beats
            ]
            if progress:
                progress(
                    "brief_candidates",
                    f"第 {index}/{len(chunks)} 段：正在预选 "
                    f"{len(beats)} 个 beat 的候选素材",
                )
            candidates_by_beat: dict[str, list[dict[str, Any]]] = {}
            missing: list[str] = []
            for beat in beats:
                candidates = build_beat_candidates(
                    db,
                    project_id=project.id,
                    document=document,
                    beat=beat,
                    exclude_ranges=used_ranges,
                    limit=5,
                )
                candidates_by_beat[beat.beat_id] = candidates
                if not candidates:
                    missing.append(beat.beat_id)
            if missing:
                message = (
                    f"第 {index}/{len(chunks)} 段（{chunk.human_summary}）"
                    "没有可用候选素材：" + ", ".join(missing)
                )
                stages.append(
                    {
                        "index": index,
                        "total": len(chunks),
                        "beats": [beat.beat_id for beat in beats],
                        "candidates": 0,
                        "attempts": 0,
                        "outcome": "failed",
                        "llm_calls": 0,
                        "tokens": 0,
                        "errors": [message],
                    }
                )
                return self._planned_failure(
                    message, stages, total_tokens, total_cost
                )

            if progress:
                progress(
                    "brief_planning",
                    f"第 {index}/{len(chunks)} 段：正在生成剪辑规划"
                    f"（{len(beats)} 个 beat，"
                    f"{sum(len(v) for v in candidates_by_beat.values())} 个候选）",
                )
            checker = make_proposal_checker(
                editing_service=self.editing_service,
                db=db,
                project=project,
                brief=chunk,
                max_operations=self.brief_budget.max_operations,
                max_affected_items=self.brief_budget.max_affected_items,
            )

            def validate_plan(plan, *, _chunk=chunk, _checker=checker):
                proposal = EditProposal(
                    proposal_id="prp_stage_check",
                    brief_id=_chunk.brief_id,
                    session_id=_chunk.session_id,
                    project_id=_chunk.project_id,
                    operations=plan_to_operations(plan),
                )
                check = _checker(proposal, [])
                return [] if check.ok else list(check.issues)

            result = planner.plan_stage(
                chunk,
                candidates_by_beat,
                used_ranges=used_labels,
                validator=validate_plan,
            )
            tokens = result.tokens_in + result.tokens_out
            total_tokens += tokens
            total_cost += result.cost_usd
            total_reasoning += result.reasoning_tokens
            stage = {
                "index": index,
                "total": len(chunks),
                "beats": [beat.beat_id for beat in beats],
                "candidates": sum(
                    len(items) for items in candidates_by_beat.values()
                ),
                "attempts": result.attempts,
                "outcome": "ok" if result.ok else "failed",
                "llm_calls": int(
                    (result.budget or {}).get("llm_calls", 0)
                ),
                "tokens": tokens,
                "reasoning_tokens": result.reasoning_tokens,
                "errors": list(result.errors),
            }
            stages.append(stage)
            if progress:
                progress(
                    "brief_stage",
                    f"第 {index}/{len(chunks)} 段完成："
                    f"LLM {stage['llm_calls']} 次，"
                    f"{tokens} tokens",
                )
            if not result.ok or result.plan is None:
                detail = "；".join(result.errors[-2:]) or "未知错误"
                message = (
                    f"第 {index}/{len(chunks)} 段（{chunk.human_summary}）"
                    f"生成失败：{detail}"
                    f"（LLM {stage['llm_calls']} 次，tokens {tokens}）"
                )
                return self._planned_failure(
                    message, stages, total_tokens, total_cost, result.errors
                )

            chunk_ops = plan_to_operations(result.plan)
            operations.extend(chunk_ops)
            for operation in chunk_ops:
                if not isinstance(operation, AddClip):
                    continue
                media_id, in_ms, out_ms = self._resolve_clip_bounds(
                    operation, resolver
                )
                if media_id and in_ms is not None and out_ms is not None:
                    used_ranges.append((media_id, in_ms, out_ms))
                    used_labels.append(f"{media_id}:{in_ms}-{out_ms}")

        if not operations:
            return self._planned_failure(
                "规划器没有生成任何操作", stages, total_tokens, total_cost
            )
        final = EditProposal(
            proposal_id=f"prp_{uuid.uuid4().hex[:12]}",
            brief_id=brief.brief_id,
            session_id=brief.session_id,
            project_id=brief.project_id,
            base_editing_revision=brief.base_editing_revision,
            summary=(
                f"{brief.human_summary}（分 {len(chunks)} 段受限规划）"
            ),
            operations=operations,
        )
        if progress:
            progress("brief_checking", "正在校验合并后的剪辑提案")
        final_checker = make_proposal_checker(
            editing_service=self.editing_service,
            db=db,
            project=project,
            brief=brief,
            max_operations=self.brief_budget.max_operations,
            max_affected_items=self.brief_budget.max_affected_items,
        )
        final_check = final_checker(final, [])
        if not final_check.ok:
            message = "；".join(final_check.issues) or "提案验收失败"
            return self._planned_failure(
                message,
                stages,
                total_tokens,
                total_cost,
                list(final_check.issues),
                proposal_check={
                    "ok": False,
                    "issues": list(final_check.issues),
                    "warnings": list(final_check.warnings),
                    "candidate_id": final_check.candidate_id,
                    "payload": dict(final_check.payload),
                },
            )
        if progress:
            progress("brief_ready", "剪辑提案已生成，等待确认")
        return {
            "ok": True,
            "tool": "brief_agent",
            "result": {
                "status": "proposal",
                "outcome": "proposal",
                "message": final.summary,
                "proposal": final.model_dump(mode="json"),
                "proposal_check": {
                    "ok": True,
                    "issues": [],
                    "warnings": list(final_check.warnings),
                    "candidate_id": final_check.candidate_id,
                    "payload": dict(final_check.payload),
                },
                "warnings": list(final_check.warnings),
                "issues": [],
                "errors": [],
                "stages": stages,
                "stage_summary": [
                    {
                        "index": stage["index"],
                        "beats": stage["beats"],
                        "outcome": stage["outcome"],
                        "candidates": stage["candidates"],
                        "tokens": stage["tokens"],
                    }
                    for stage in stages
                ],
                "budget": {
                    "stages": len(chunks),
                    "total_tokens": total_tokens,
                    "total_cost_usd": round(total_cost, 6),
                    "reasoning_tokens": total_reasoning,
                },
            },
        }

    def _planned_failure(
        self,
        message: str,
        stages: list[dict[str, Any]],
        total_tokens: int,
        total_cost: float,
        issues: list[str] | None = None,
        *,
        proposal_check: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        issues = list(issues or [message])
        return {
            "ok": False,
            "error": {
                "code": "BRIEF_PLAN_FAILED",
                "message": message,
                "issues": issues,
            },
            "result": {
                "status": "failed",
                "outcome": "failed",
                "message": message,
                "issues": issues,
                "errors": issues,
                "stages": stages,
                "proposal_check": proposal_check or {},
                "budget": {
                    "stages": len(stages),
                    "total_tokens": total_tokens,
                    "total_cost_usd": round(total_cost, 6),
                },
            },
        }

    def _propose_brief_staged(
        self,
        db,
        project,
        brief: StorylineBrief,
        executor,
        llm,
    ) -> dict[str, Any]:
        """Generate a long build in per-act chunks, then merge into one proposal.

        Each stage runs a fresh :class:`BriefAgentLoop` and budget, so a
        19-beat build cannot exhaust a single turn's token budget. The final
        proposal is still applied as one atomic transaction / one undo.
        """

        chunks = self._stage_brief_chunks(brief)
        started = time.monotonic()
        resolver = build_segment_resolver(db, project.id)
        proposals: list[tuple[StorylineBrief, EditProposal]] = []
        stages: list[dict[str, Any]] = []
        observations: list[dict[str, Any]] = []
        used_ranges: list[str] = []
        total_tokens = 0
        total_cost = 0.0

        # Preload cheap material candidates so a stage does not have to spend
        # several LLM/tool rounds rediscovering the same media.
        assets_response = executor.execute("list_assets", {})
        assets_seed = {
            "step": 0,
            "tool": "list_assets",
            "ok": bool(assets_response.get("ok")),
            "seeded": True,
            "result": assets_response.get("result")
            if assets_response.get("ok")
            else None,
            "error": assets_response.get("error")
            if not assets_response.get("ok")
            else None,
        }
        asset_media_ids = [
            str(item.get("media_id"))
            for item in ((assets_response.get("result") or {}).get("assets") or [])
            if item.get("media_id")
        ]
        segment_seed_cache: dict[str, dict[str, Any]] = {}
        stage_budget = self.brief_budget.model_copy(
            update={
                "max_llm_calls": 8,
                "max_tool_calls": 24,
                "max_searches": 4,
            }
        )

        for index, chunk in enumerate(chunks, start=1):
            if (
                time.monotonic() - started
                >= self.brief_total_wall_clock_seconds
            ):
                message = (
                    f"分阶段生成超过总时限 "
                    f"{self.brief_total_wall_clock_seconds}s，"
                    f"已完成 {index - 1}/{len(chunks)} 段"
                )
                return {
                    "ok": False,
                    "error": {
                        "code": "BRIEF_STAGE_TIMEOUT",
                        "message": message,
                    },
                    "result": {
                        "status": "failed",
                        "outcome": "failed",
                        "message": message,
                        "issues": [message],
                        "errors": [message],
                        "stages": stages,
                    },
                }
            stage_brief = chunk
            if used_ranges:
                stage_brief = chunk.model_copy(
                    update={
                        "notes": self._stage_notes(
                            brief.notes, used_ranges
                        )
                    }
                )
            checker = make_proposal_checker(
                editing_service=self.editing_service,
                db=db,
                project=project,
                brief=stage_brief,
                max_operations=self.brief_budget.max_operations,
                max_affected_items=self.brief_budget.max_affected_items,
            )
            loop = BriefAgentLoop(
                llm,
                budget=stage_budget,
                proposal_checker=checker,
                max_prompt_chars=16_000,
            )
            seeds = self._stage_material_seed(
                executor,
                stage_brief,
                assets_seed=assets_seed,
                asset_media_ids=asset_media_ids,
                cache=segment_seed_cache,
            )
            result = loop.run(
                stage_brief, executor, seed_observations=seeds
            )
            budget = result.budget or {}
            total_tokens += int(budget.get("tokens_in", 0) or 0) + int(
                budget.get("tokens_out", 0) or 0
            )
            total_cost += float(budget.get("cost_usd", 0.0) or 0.0)
            stage = {
                "index": index,
                "total": len(chunks),
                "beats": [
                    beat.beat_id
                    for act in chunk.acts
                    for beat in act.beats
                ],
                "outcome": result.outcome,
                "message": result.message,
                "budget": budget,
            }
            stages.append(stage)
            observations.extend(result.observations[-5:])
            if result.outcome != "proposal" or result.proposal is None:
                used_tokens = int(budget.get("tokens_in", 0) or 0) + int(
                    budget.get("tokens_out", 0) or 0
                )
                message = (
                    f"第 {index}/{len(chunks)} 段（{chunk.human_summary}）"
                    f"生成失败：{result.message}"
                    f"（LLM {budget.get('llm_calls', 0)} 次，"
                    f"工具 {budget.get('tool_calls', 0)} 次，"
                    f"tokens {used_tokens}）"
                )
                issues = list(result.errors)
                return {
                    "ok": False,
                    "error": {
                        "code": "BRIEF_STAGE_FAILED",
                        "message": message,
                        "issues": issues,
                    },
                    "result": {
                        "status": "failed",
                        "outcome": "failed",
                        "message": message,
                        "issues": issues,
                        "errors": issues,
                        "stages": stages,
                        "budget": {
                            "stages": len(chunks),
                            "total_tokens": total_tokens,
                            "total_cost_usd": round(total_cost, 6),
                        },
                    },
                }
            for operation in result.proposal.operations:
                if isinstance(operation, AddClip):
                    label = self._clip_range_label(operation, resolver)
                    if label:
                        used_ranges.append(label)
            proposals.append((stage_brief, result.proposal))

        try:
            merged = self._merge_staged_proposals(brief, proposals, resolver)
        except Exception as exc:  # noqa: BLE001 - merge boundary
            message = f"合并分阶段提案失败：{exc}"
            return {
                "ok": False,
                "error": {
                    "code": "BRIEF_STAGE_MERGE_FAILED",
                    "message": message,
                },
                "result": {
                    "status": "failed",
                    "outcome": "failed",
                    "message": message,
                    "issues": [message],
                    "stages": stages,
                },
            }

        final_checker = make_proposal_checker(
            editing_service=self.editing_service,
            db=db,
            project=project,
            brief=brief,
            max_operations=self.brief_budget.max_operations,
            max_affected_items=self.brief_budget.max_affected_items,
        )
        final_check = final_checker(merged, observations)
        stage_payload = [
            {
                "index": stage["index"],
                "beats": stage["beats"],
                "outcome": stage["outcome"],
            }
            for stage in stages
        ]
        if not final_check.ok:
            message = "；".join(final_check.issues) or "分阶段提案未通过验收"
            return {
                "ok": False,
                "error": {
                    "code": "BRIEF_STAGE_ACCEPTANCE_FAILED",
                    "message": message,
                    "issues": list(final_check.issues),
                },
                "result": {
                    "status": "failed",
                    "outcome": "failed",
                    "message": message,
                    "issues": list(final_check.issues),
                    "errors": list(final_check.issues),
                    "stages": stages,
                    "proposal_check": {
                        "ok": False,
                        "issues": list(final_check.issues),
                        "warnings": list(final_check.warnings),
                        "candidate_id": final_check.candidate_id,
                        "payload": dict(final_check.payload),
                    },
                },
            }

        return {
            "ok": True,
            "tool": "brief_agent",
            "result": {
                "status": "proposal",
                "outcome": "proposal",
                "message": merged.summary,
                "proposal": merged.model_dump(mode="json"),
                "proposal_check": {
                    "ok": True,
                    "issues": [],
                    "warnings": list(final_check.warnings),
                    "candidate_id": final_check.candidate_id,
                    "payload": dict(final_check.payload),
                },
                "warnings": list(final_check.warnings),
                "issues": [],
                "errors": [],
                "stages": stages,
                "stage_summary": stage_payload,
                "budget": {
                    "stages": len(chunks),
                    "total_tokens": total_tokens,
                    "total_cost_usd": round(total_cost, 6),
                },
            },
        }

    def _stage_material_seed(
        self,
        executor,
        chunk: StorylineBrief,
        *,
        assets_seed: dict[str, Any],
        asset_media_ids: list[str],
        cache: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        media_ids: list[str] = []
        for act in chunk.acts:
            for beat in act.beats:
                for media_id in beat.preferred_media_ids:
                    if media_id and media_id not in media_ids:
                        media_ids.append(media_id)
        if not media_ids:
            media_ids = list(asset_media_ids[:2])
        media_ids = media_ids[:2]
        seeds: list[dict[str, Any]] = [assets_seed]
        for media_id in media_ids:
            response = cache.get(media_id)
            if response is None:
                response = executor.execute(
                    "list_media_segments",
                    {
                        "media_id": media_id,
                        "kinds": ["scene", "moment", "utterance"],
                        "limit": 6,
                    },
                )
                cache[media_id] = response
            if not response.get("ok"):
                continue
            seeds.append(
                {
                    "step": 0,
                    "tool": "list_media_segments",
                    "ok": True,
                    "seeded": True,
                    "media_id": media_id,
                    "result": response.get("result"),
                }
            )
        return seeds

    def _stage_brief_chunks(
        self, brief: StorylineBrief
    ) -> list[StorylineBrief]:
        chunks: list[StorylineBrief] = []
        for act in brief.acts:
            beats = list(act.beats)
            if not beats:
                continue
            size = self.brief_stage_max_beats
            for start in range(0, len(beats), size):
                group = beats[start : start + size]
                target = sum(
                    beat.target_duration_ms or 0 for beat in group
                )
                if target <= 0:
                    target = max(
                        1,
                        int(
                            act.target_duration_ms
                            * len(group)
                            / max(1, len(beats))
                        ),
                    )
                chunks.append(
                    StorylineBrief(
                        brief_id=f"{brief.brief_id}_s{len(chunks) + 1}",
                        session_id=brief.session_id,
                        project_id=brief.project_id,
                        base_editing_revision=brief.base_editing_revision,
                        base_plan_revision=brief.base_plan_revision,
                        plan_revision=brief.plan_revision,
                        scope="build",
                        acts=[
                            ActBrief(
                                act_id=act.act_id,
                                purpose=act.purpose,
                                target_duration_ms=max(1, target),
                                beats=group,
                            )
                        ],
                        style=brief.style,
                        # Stage duration is intentionally soft: a 2.5s beat
                        # may legitimately use a 1s insert. The merged
                        # proposal is where the full-brief duration tolerance
                        # (10%) is enforced.
                        total_duration_ms=None,
                        must_keep=[],
                        must_avoid=[],
                        notes=brief.notes,
                        apply=brief.apply,
                        human_summary=(
                            f"{act.purpose or act.act_id} "
                            f"（第 {start // size + 1} 段）"
                        ),
                    )
                )
        return chunks

    def _merge_staged_proposals(
        self,
        brief: StorylineBrief,
        proposals: list[tuple[StorylineBrief, EditProposal]],
        resolver,
    ) -> EditProposal:
        if not proposals:
            raise ValueError("没有任何分阶段提案")
        clips: list[Any] = []
        others: list[tuple[int, Any]] = []
        offset_ms = 0
        for _chunk, proposal in proposals:
            chunk_duration = 0
            for operation in proposal.operations:
                if isinstance(operation, AddClip):
                    # Build stages were generated against an empty timeline.
                    # Let the merged compiler append them back-to-back instead
                    # of trusting each stage's zero-based start.
                    clips.append(
                        operation.model_copy(
                            update={"timeline_start_ms": None}
                        )
                    )
                    chunk_duration += self._clip_duration_ms(
                        operation, resolver
                    )
                else:
                    others.append((offset_ms, operation))
            offset_ms += chunk_duration

        shifted: list[Any] = []
        for act_offset, operation in others:
            if (
                isinstance(operation, AddText)
                and operation.timeline_start_ms is not None
            ):
                shifted.append(
                    operation.model_copy(
                        update={
                            "timeline_start_ms": (
                                operation.timeline_start_ms + act_offset
                            )
                        }
                    )
                )
            else:
                shifted.append(operation)

        operations = [*clips, *shifted]
        first = proposals[0][1]
        return EditProposal(
            proposal_id=f"prp_{uuid.uuid4().hex[:12]}",
            brief_id=brief.brief_id,
            session_id=brief.session_id,
            project_id=brief.project_id,
            base_editing_revision=(
                first.base_editing_revision or brief.base_editing_revision
            ),
            base_sequence_revision=first.base_sequence_revision,
            summary=(
                f"{brief.human_summary}（分 {len(proposals)} 段生成）"
            ),
            operations=operations,
        )

    @staticmethod
    def _resolve_clip_bounds(operation: AddClip, resolver):
        media_id = operation.media_id
        in_ms = operation.source_in_ms
        out_ms = operation.source_out_ms
        if operation.segment_id:
            segment = resolver(operation.segment_id)
            if segment is not None:
                media_id = media_id or segment.media_id
                if in_ms is None:
                    in_ms = segment.start_ms
                if out_ms is None:
                    out_ms = segment.end_ms
        return media_id, in_ms, out_ms

    @classmethod
    def _clip_duration_ms(cls, operation: AddClip, resolver) -> int:
        _media, in_ms, out_ms = cls._resolve_clip_bounds(
            operation, resolver
        )
        if in_ms is None or out_ms is None or out_ms <= in_ms:
            return 0
        return int(
            round((out_ms - in_ms) / max(0.25, operation.speed))
        )

    @classmethod
    def _clip_range_label(cls, operation: AddClip, resolver) -> str:
        media_id, in_ms, out_ms = cls._resolve_clip_bounds(
            operation, resolver
        )
        if not media_id or in_ms is None or out_ms is None:
            return ""
        return f"{media_id}:{in_ms}-{out_ms}"

    @staticmethod
    def _stage_notes(base_notes: str, used_ranges: list[str]) -> str:
        parts: list[str] = []
        if base_notes.strip():
            parts.append(base_notes.strip())
        if used_ranges:
            parts.append(
                "已使用素材区间（本段请避免重复）："
                + "；".join(used_ranges[-20:])
            )
        parts.append(
            "本段候选素材已预置在观察里；优先从中选段，"
            "最多再主动检索 2 次，然后必须提交提案。"
        )
        return "\n".join(parts)

    def apply_brief(
        self,
        proposal: EditProposal,
        *,
        brief: StorylineBrief | None = None,
        dry_run: bool = False,
        allow_user_edit_overwrite: bool = False,
        strict_duplicates: bool = False,
    ) -> dict[str, Any]:
        """Apply one confirmed brief-mode proposal atomically."""

        if self.session_factory is None:
            return _agent_unavailable()
        try:
            with self.session_factory() as db:
                project = db.get(Project, proposal.project_id)
                if project is None:
                    return {
                        "ok": False,
                        "error": {"code": "NOT_FOUND", "message": "项目不存在"},
                    }
                result = apply_edit_proposal(
                    editing_service=self.editing_service,
                    db=db,
                    project=project,
                    proposal=proposal,
                    brief=brief,
                    dry_run=dry_run,
                    allow_user_edit_overwrite=allow_user_edit_overwrite,
                    strict_duplicates=strict_duplicates,
                    max_operations=self.brief_budget.max_operations,
                    max_affected_items=self.brief_budget.max_affected_items,
                )
                payload = result.payload()
                response: dict[str, Any] = {
                    "ok": result.ok,
                    "tool": "brief_apply",
                    "result": payload,
                }
                if not result.ok:
                    response["error"] = {
                        "code": result.status.upper(),
                        "message": result.message,
                        "issues": list(result.issues),
                    }
                return response
        except Exception as exc:  # noqa: BLE001 - port boundary
            return {
                "ok": False,
                "error": {
                    "code": "AGENT_ERROR",
                    "message": str(exc) or exc.__class__.__name__,
                    "retryable": False,
                },
            }

    # --- internals -------------------------------------------------------

    def _execute(
        self,
        artifact: DetailEditInstruction,
        editing_revision: int,
        *,
        dry_run: bool,
    ) -> dict[str, Any]:
        if self.session_factory is None:
            return {
                "ok": False,
                "error": {
                    "code": "AGENT_UNAVAILABLE",
                    "message": "剪辑 Agent 没有数据库会话",
                },
            }
        try:
            with self.session_factory() as db:
                project = db.get(Project, artifact.project_id)
                if project is None:
                    return {
                        "ok": False,
                        "error": {
                            "code": "NOT_FOUND",
                            "message": "项目不存在",
                        },
                    }
                loaded = self.editing_service.ensure_document(db, project)
                # ``meta.revision`` is the session baseline checked against
                # ``artifact.base.editing_revision``; ``sequence.revision`` is
                # the optimistic lock passed to the transaction layer. Keep
                # the two separate.
                meta_revision = loaded.document.meta.revision
                sequence = loaded.document.sequences[0]
                # Idempotency identity never contains a revision: after a
                # successful apply both revisions move on, and a retried
                # response must replay instead of writing the same new items
                # again.
                idempotency_key = f"director:{artifact.instruction_id}"
                if not dry_run:
                    replay = self.editing_service.idempotency.lookup(
                        artifact.project_id, idempotency_key
                    )
                    if replay is not None:
                        stored = replay.get("result") or {}
                        return {
                            "ok": True,
                            "tool": "apply_detail_instruction",
                            "result": {
                                "status": "applied",
                                "revision": replay.get("revision", meta_revision),
                                "created_item_ids": list(
                                    stored.get("created_item_ids", [])
                                ),
                                "updated_item_ids": list(
                                    stored.get("updated_item_ids", [])
                                ),
                                "deleted_item_ids": list(
                                    stored.get("deleted_item_ids", [])
                                ),
                                "idempotent_replay": True,
                                "warnings": [],
                            },
                        }
                if (
                    artifact.base.editing_revision
                    and artifact.base.editing_revision != meta_revision
                ):
                    return {
                        "ok": False,
                        "error": {
                            "code": "REVISION_CONFLICT",
                            "message": "时间线基线已变化，请重新生成修改",
                            "details": {
                                "expected": artifact.base.editing_revision,
                                "current": meta_revision,
                                "sequence_revision": sequence.revision,
                            },
                        },
                    }
                executor = ToolExecutor(
                    db=db,
                    project=project,
                    editing_service=self.editing_service,
                    render_service=self.render_service,
                    session_id=artifact.session_id,
                )
                outcome = self.orchestrator.run_detail(
                    artifact,
                    executor,
                    dry_run=dry_run,
                    idempotency_key=idempotency_key,
                )
                return {
                    "ok": True,
                    "tool": "edit_detail",
                    "result": outcome.payload,
                }
        except Exception as exc:  # noqa: BLE001 - port boundary
            return {
                "ok": False,
                "error": {
                    "code": "AGENT_ERROR",
                    "message": str(exc) or exc.__class__.__name__,
                    "retryable": False,
                },
            }

    def _execute_storyboard(
        self,
        artifact: DirectorArtifact,
        editing_revision: int,
        *,
        dry_run: bool,
    ) -> dict[str, Any]:
        if self.session_factory is None:
            return {
                "ok": False,
                "error": {
                    "code": "AGENT_UNAVAILABLE",
                    "message": "剪辑 Agent 没有数据库会话",
                },
            }
        if artifact.kind != "storyboard_revision":
            return {
                "ok": False,
                "error": {
                    "code": "UNSUPPORTED_CAPABILITY",
                    "message": "首剪路径只处理 storyboard_revision",
                },
            }
        storyboard: StoryboardRevision = artifact
        try:
            with self.session_factory() as db:
                project = db.get(Project, storyboard.project_id)
                if project is None:
                    return {
                        "ok": False,
                        "error": {"code": "NOT_FOUND", "message": "项目不存在"},
                    }
                loaded = self.editing_service.ensure_document(db, project)
                meta_revision = loaded.document.meta.revision
                sequence = (
                    loaded.document.sequences[0]
                    if loaded.document.sequences
                    else None
                )
                idempotency_key = f"director:{artifact_id(storyboard)}"
                if not dry_run:
                    replay = self.editing_service.idempotency.lookup(
                        storyboard.project_id, idempotency_key
                    )
                    if replay is not None:
                        binding = (
                            loaded.document.extensions.get("director")
                            if loaded.document.extensions
                            else None
                        )
                        shot_map = (
                            binding.get("shot_map", {})
                            if isinstance(binding, dict)
                            else {}
                        )
                        stored = replay.get("result") or {}
                        shot_keys = sorted(shot_map)
                        return {
                            "ok": True,
                            "tool": "storyboard_revision",
                            "result": {
                                "status": "applied",
                                "path": "first_cut",
                                "interpreted_as": "重放已应用的首剪",
                                "revision": replay.get(
                                    "revision", meta_revision
                                ),
                                "sequence_revision": (
                                    sequence.revision
                                    if sequence is not None
                                    else None
                                ),
                                "created_item_ids": list(
                                    stored.get("created_item_ids", [])
                                ),
                                "updated_item_ids": [],
                                "deleted_item_ids": [],
                                "shot_keys": shot_keys,
                                "applied_operations": [
                                    {
                                        "type": "assemble_first_cut",
                                        "target_item_ids": list(
                                            stored.get("created_item_ids", [])
                                        ),
                                        "target_shot_keys": shot_keys,
                                        "summary": "重放已应用的首剪",
                                    }
                                ],
                                "shot_list_changed": True,
                                "shot_list_diff": {
                                    "added": shot_keys,
                                    "removed": [],
                                    "reordered": [],
                                    "source_changed": [],
                                },
                                "warnings": [],
                                "conflicts": [],
                                "deviations": [],
                                "issues": [],
                                "total_duration_ms": 0,
                                "idempotent_replay": True,
                            },
                        }
                if (
                    storyboard.base.editing_revision
                    and storyboard.base.editing_revision != meta_revision
                ):
                    return {
                        "ok": False,
                        "error": {
                            "code": "REVISION_CONFLICT",
                            "message": "时间线基线已变化，请重新生成修改",
                            "details": {
                                "expected": storyboard.base.editing_revision,
                                "current": meta_revision,
                            },
                        },
                    }
                executor = ToolExecutor(
                    db=db,
                    project=project,
                    editing_service=self.editing_service,
                    render_service=self.render_service,
                    session_id=storyboard.session_id,
                )
                outcome = self.orchestrator.run_storyboard(
                    storyboard,
                    executor,
                    dry_run=dry_run,
                    idempotency_key=idempotency_key,
                )
                return {
                    "ok": True,
                    "tool": "storyboard_revision",
                    "result": outcome.payload,
                }
        except Exception as exc:  # noqa: BLE001 - port boundary
            return {
                "ok": False,
                "error": {
                    "code": "AGENT_ERROR",
                    "message": str(exc) or exc.__class__.__name__,
                    "retryable": False,
                },
            }

    def _dry_run_result(
        self, artifact: DirectorArtifact, result: dict[str, Any]
    ) -> DryRunResult:
        if not result.get("ok"):
            error = result.get("error") or {}
            return DryRunResult(
                artifact_id=artifact_id(artifact),
                shot_list_changed=False,
                conflicts=[error.get("message", "指令预演失败")],
                warnings=[error.get("message", "")] if error.get("message") else [],
            )
        payload = result.get("result") or {}
        status = payload.get("status", "")
        warnings = list(payload.get("warnings", []))
        estimated = list(payload.get("estimated_changes") or [])
        if not estimated:
            estimated = [
                {
                    "interpreted_as": payload.get("interpreted_as", ""),
                    "status": status,
                }
            ]
        conflicts = list(payload.get("conflicts") or payload.get("issues") or [])
        if status in {
            "unsupported",
            "needs_clarification",
            "conflict",
            "rejected",
            "failed",
        }:
            message = (
                payload.get("message")
                or payload.get("interpreted_as")
                or "指令预演失败"
            )
            if message and message not in conflicts:
                conflicts.append(message)
            if message and message not in warnings:
                warnings.append(message)
        return DryRunResult(
            artifact_id=artifact_id(artifact),
            shot_list_changed=bool(payload.get("shot_list_changed", False)),
            shot_list_diff=ShotListDiff(**(payload.get("shot_list_diff") or {})),
            estimated_changes=estimated,
            total_duration_ms=int(payload.get("total_duration_ms") or 0),
            conflicts=conflicts,
            warnings=warnings,
        )

    def _apply_report(
        self,
        artifact: DirectorArtifact,
        editing_revision: int,
        result: dict[str, Any],
    ) -> ApplyReport:
        if not result.get("ok"):
            error = result.get("error") or {}
            code = error.get("code", "AGENT_ERROR")
            if code in {
                "REVISION_CONFLICT",
                "PROJECT_BUSY",
                "LOCKED",
                "USER_EDIT_PROTECTED",
            }:
                status = "conflict"
            elif code in {"NOT_FOUND", "SHOT_NOT_BOUND"}:
                status = "needs_clarification"
            elif code in {
                "VALIDATION_FAILED",
                "INVALID_ARGUMENTS",
            }:
                status = "rejected"
            elif code in {
                "TOOL_NOT_FOUND",
                "UNSUPPORTED_CAPABILITY",
                "NO_TARGETS",
                "CONTENT_REQUIRED",
                "STYLE_REQUIRED",
                "EFFECT_REQUIRED",
                "TRANSITION_REQUIRED",
                "NO_TRANSITION_AT_TARGET",
                "UNSUPPORTED_CATEGORY",
                "NO_OPERATION",
            }:
                status = "unsupported"
            else:
                status = "failed"
            message = error.get("message", "指令执行失败")
            return ApplyReport(
                artifact_id=artifact_id(artifact),
                status=status,
                base_revision=editing_revision,
                new_revision=error.get("details", {}).get(
                    "current", editing_revision
                ),
                interpreted_as=message,
                conflicts=[message],
                warnings=[message],
            )

        payload = result.get("result") or {}
        status = payload.get("status", "")
        shot_list_diff = ShotListDiff(**(payload.get("shot_list_diff") or {}))
        deviations = [
            Deviation(**entry) for entry in payload.get("deviations", [])
        ]
        if status in {
            "unsupported",
            "needs_clarification",
            "conflict",
            "rejected",
            "failed",
        }:
            message = (
                payload.get("message")
                or payload.get("interpreted_as")
                or "指令执行失败"
            )
            warnings = list(payload.get("warnings", []))
            if message and message not in warnings:
                warnings.append(message)
            conflicts = list(payload.get("conflicts", []))
            if status == "conflict" and message not in conflicts:
                conflicts.append(message)
            return ApplyReport(
                artifact_id=artifact_id(artifact),
                status=status,
                base_revision=editing_revision,
                new_revision=payload.get("revision", editing_revision),
                interpreted_as=message,
                shot_list_changed=bool(payload.get("shot_list_changed", False)),
                shot_list_diff=shot_list_diff,
                deviations=deviations,
                conflicts=conflicts,
                warnings=warnings,
                total_duration_ms=int(payload.get("total_duration_ms") or 0),
                applied_at=utc_now_iso(),
            )

        updated_ids = list(payload.get("updated_item_ids", []))
        created_ids = list(payload.get("created_item_ids", []))
        shot_keys = list(payload.get("shot_keys", []))
        applied_entries = list(payload.get("applied_operations") or [])
        if applied_entries:
            applied_operations = [
                AppliedOperation(**entry) for entry in applied_entries
            ]
        else:
            applied_operations = [
                AppliedOperation(
                    type=artifact.intent.category,
                    target_item_ids=[*created_ids, *updated_ids],
                    target_shot_keys=shot_keys,
                    summary=payload.get("interpreted_as", ""),
                )
            ]
        return ApplyReport(
            artifact_id=artifact_id(artifact),
            status="applied",
            base_revision=editing_revision,
            new_revision=payload.get("revision", editing_revision),
            interpreted_as=payload.get("interpreted_as", ""),
            applied_operations=applied_operations,
            shot_list_changed=bool(payload.get("shot_list_changed", False)),
            shot_list_diff=shot_list_diff,
            deviations=deviations,
            conflicts=list(payload.get("conflicts", [])),
            warnings=list(payload.get("warnings", [])),
            total_duration_ms=int(payload.get("total_duration_ms") or 0),
            undo_version_id=payload.get("undo_version_id"),
            applied_at=utc_now_iso(),
        )