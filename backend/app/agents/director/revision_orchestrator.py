"""The conversation revision loop.

Unlike the one-shot ``DirectorOrchestrator`` this loop is light: understand,
classify, then either regenerate affected acts or compose a detail instruction.
It does not write files or talk to the database; the service layer persists the
returned artifacts.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from typing import Callable

ProgressCallback = Callable[[str, str], None]

# "Start / apply the current plan" is an action, not a revision. It must not
# be forced through the detail-edit validator (which only knows about subtitle,
# colour, transition, audio, ...).
_APPLY_OPERATIONS = frozenset(
    {
        "apply_current_plan",
        "apply_plan",
        "start_editing",
        "generate_timeline",
        "apply_storyboard",
        "start_first_cut",
        "render_timeline",
    }
)
_APPLY_KEYWORDS = (
    "开始剪辑",
    "执行剪辑",
    "铺首剪",
    "铺成首剪",
    "生成时间线",
    "应用现有时间线",
    "应用当前方案",
    "按当前故事线",
    "按现在的故事线",
)
_DETAIL_OPERATIONS = frozenset(
    {
        "update_subtitle",
        "update_subtitle_style",
        "add_text_overlay",
        "update_text_overlay",
        "remove_text_overlay",
        "color_grade",
        "transition",
        "audio_mix",
        "add_music_cue",
        "framing",
        "style",
        "speed",
        "trim",
    }
)
_DETAIL_CATEGORIES = frozenset(
    {
        "subtitle",
        "text_overlay",
        "color",
        "audio",
        "transition",
        "framing",
        "style",
        "pacing",
    }
)


def _is_apply_current_plan(
    intent: RevisionIntent, context: RevisionContext
) -> bool:
    """Detect "lay the current plan / start editing" on an unbound timeline."""

    if context.editing.binding_ready:
        return False
    operations = set(intent.requested_operations)
    if operations & _DETAIL_OPERATIONS:
        return False
    if intent.category in _DETAIL_CATEGORIES:
        return False
    if operations & _APPLY_OPERATIONS:
        return True
    text = " ".join(
        [
            intent.raw_text,
            intent.summary,
            intent.desired_outcome.description,
        ]
    )
    return any(keyword in text for keyword in _APPLY_KEYWORDS)

from app.agents.director.change_classifier import classify_change
from app.agents.director.contracts import DirectorPlan
from app.agents.director.instruction import (
    compose_detail_instruction,
    should_confirm,
    validate_instruction,
)
from app.agents.director.intent_parser import parse_revision_intent
from app.agents.director.llm import DirectorLLM
from app.agents.director.revision_context import RevisionContext
from app.agents.director.revision_contracts import (
    ApplyPolicy,
    ChangeDecision,
    DetailEditInstruction,
    DirectorArtifact,
    PlanBase,
    RevisionIntent,
    RevisionPreserve,
    RevisionTurnResult,
    SelectionContext,
    StoryboardRevision,
)
from app.agents.director.storyboard_revision import plan_storyboard_revision


@dataclass
class RevisionTurn:
    result: RevisionTurnResult
    plan: DirectorPlan | None = None


class DirectorRevisionOrchestrator:
    def __init__(self, llm: DirectorLLM) -> None:
        self.llm = llm

    def handle_message(
        self,
        text: str,
        selection: SelectionContext | None,
        context: RevisionContext,
        *,
        progress: ProgressCallback | None = None,
    ) -> RevisionTurn:
        if selection is not None:
            context.selection = selection

        if progress:
            progress("intent", "正在理解你的修改")
        intent = parse_revision_intent(text, context, self.llm)
        # "Apply the current plan" does not need a target, so check it before
        # the generic "which act/shot?" clarification from the intent parser.
        if _is_apply_current_plan(intent, context):
            if progress:
                progress("first_cut", "正在按当前故事线准备首剪")
            return self._apply_current_plan_turn(intent, context)
        if intent.needs_clarification:
            return self._clarify(intent)

        if progress:
            progress("classify", "正在判断是改镜头列表还是改细节")
        decision = classify_change(intent, context, self.llm)
        if decision.requires_clarification or decision.scope == "unclear":
            return self._clarify(intent, decision)

        if decision.scope == "framework":
            return self._framework_turn(
                intent, decision, context, progress=progress
            )

        if decision.scope == "detail":
            return self._detail_turn(intent, context, progress=progress)

        # mixed: run the framework part first so detail targets can be resolved
        # against the new shot list when their keys survived.
        framework = self._framework_turn(
            intent, decision, context, progress=progress
        )
        if framework.result.needs_clarification:
            return framework
        assert framework.plan is not None
        detail_context = replace(context, plan=framework.plan)
        detail = self._detail_turn(
            intent, detail_context, progress=progress
        )

        artifacts: list[DirectorArtifact] = list(framework.result.artifacts)
        artifacts.extend(detail.result.artifacts)
        if not detail.result.artifacts:
            framework.result.warnings.append(
                detail.result.clarification_question
                or "细节部分没能生成指令，已先返回镜头列表修订"
            )
        context.state.merge_intent(intent)
        return RevisionTurn(
            result=RevisionTurnResult(
                message=(
                    "这条包含两部分：一面会改变镜头列表，另一面只改表现。"
                    f"{framework.result.message} {detail.result.message}"
                ).strip(),
                artifacts=artifacts,
                needs_clarification=False,
                status=(
                    "awaiting_confirm"
                    if framework.result.status == "awaiting_confirm"
                    or detail.result.status == "awaiting_confirm"
                    else "awaiting_apply"
                ),
                warnings=list(
                    dict.fromkeys(
                        framework.result.warnings + detail.result.warnings
                    )
                ),
            ),
            plan=framework.plan,
        )

    # -- branches --------------------------------------------------------

    def _apply_current_plan_turn(
        self,
        intent: RevisionIntent,
        context: RevisionContext,
    ) -> RevisionTurn:
        """Offer the current plan as a confirmable first-cut artifact."""

        plan = context.plan
        artifact = StoryboardRevision(
            revision_id=f"rev_apply{uuid.uuid4().hex[:8]}",
            session_id=context.session_id,
            project_id=context.project_id,
            base=PlanBase(
                plan_job_id=plan.job_id,
                plan_revision=plan.plan_revision,
                editing_revision=context.editing_revision,
            ),
            plan_revision=plan.plan_revision,
            intent=intent,
            story=plan.story,
            shots=plan.shots,
            affected_shot_keys=[shot.shot_key for shot in plan.shots],
            preserve=RevisionPreserve(
                user_edits=True,
                unaffected_shots=True,
                total_duration_ms=plan.render_spec.total_duration_ms,
            ),
            apply=ApplyPolicy(
                mode="atomic",
                on_conflict="abort_and_report",
                dry_run=False,
                confirm_required=False,
            ),
            human_summary=(
                f"按当前故事线铺设首剪（{len(plan.shots)} 个镜头）"
            ),
        )
        message = (
            "这条会按当前故事线把首剪铺到时间线，"
            f"共 {len(plan.shots)} 个镜头，镜头列表不再重规划。"
        )
        return RevisionTurn(
            result=RevisionTurnResult(
                message=message,
                artifacts=[artifact],
                status="awaiting_apply",
                warnings=[],
            )
        )

    def _framework_turn(
        self,
        intent: RevisionIntent,
        decision: ChangeDecision,
        context: RevisionContext,
        *,
        progress: ProgressCallback | None = None,
    ) -> RevisionTurn:
        result = plan_storyboard_revision(
            intent, decision, context, self.llm, progress=progress
        )
        if result is None:
            return self._clarify(
                intent,
                decision,
                question=(
                    "这次要改哪一幕或哪些镜头？我需要在当前镜头列表里定位它。"
                ),
            )
        artifact = result.artifact
        confirm = _framework_requires_confirm(artifact, context)
        artifact.apply.confirm_required = confirm
        context.state.merge_intent(intent)
        warnings = list(artifact.warnings)
        message = (
            "这条会改变镜头列表。"
            f"{artifact.human_summary}"
        )
        if warnings:
            message += " 注意：" + "；".join(warnings)
        return RevisionTurn(
            result=RevisionTurnResult(
                message=message,
                artifacts=[artifact],
                status="awaiting_confirm" if confirm else "awaiting_apply",
                warnings=warnings,
            ),
            plan=result.plan,
        )

    def _detail_turn(
        self,
        intent: RevisionIntent,
        context: RevisionContext,
        *,
        progress: ProgressCallback | None = None,
    ) -> RevisionTurn:
        if progress:
            progress("detail_instruction", "正在生成细节修改指令")
        instruction = compose_detail_instruction(intent, context, self.llm)
        report = validate_instruction(instruction, context, context.capabilities)
        if not report.ok:
            message = "；".join(issue.message for issue in report.errors[:3])
            return RevisionTurn(
                result=RevisionTurnResult(
                    message=f"这条修改还不能执行：{message}",
                    artifacts=[],
                    needs_clarification=True,
                    clarification_question=message,
                    status="needs_clarification",
                )
            )

        confirm = should_confirm(instruction, context)
        instruction.apply.confirm_required = confirm
        context.state.merge_intent(intent)
        warnings = [issue.message for issue in report.warnings]
        message = "这条不改镜头列表。" + instruction.human_summary
        if warnings:
            message += " 注意：" + "；".join(warnings)
        return RevisionTurn(
            result=RevisionTurnResult(
                message=message,
                artifacts=[instruction],
                status="awaiting_confirm" if confirm else "awaiting_apply",
                warnings=warnings,
            )
        )

    # -- clarification ---------------------------------------------------

    def _clarify(
        self,
        intent: RevisionIntent,
        decision: ChangeDecision | None = None,
        *,
        question: str | None = None,
    ) -> RevisionTurn:
        query = (
            question
            or intent.clarification_question
            or (decision.question if decision is not None else None)
            or "你这次想改的是镜头本身，还是镜头里的字幕、文字、声音或画面效果？"
        )
        return RevisionTurn(
            result=RevisionTurnResult(
                message=query,
                artifacts=[],
                needs_clarification=True,
                clarification_question=query,
                status="needs_clarification",
            )
        )


def _framework_requires_confirm(
    artifact: StoryboardRevision,
    context: RevisionContext,
) -> bool:
    if artifact.apply.confirm_required:
        return True
    old_keys = {
        shot.shot_key
        for shot in context.plan.shots
        if shot.act_id in {act.act_id for act in artifact.story.acts}
    }
    new_keys = {shot.shot_key for shot in artifact.shots}
    if old_keys - new_keys:
        # Removing shots is destructive.
        return True
    if len(artifact.affected_shot_keys) > 5:
        return True
    total = sum(shot.screen_ms for shot in artifact.shots) - sum(
        shot.transition_ms for shot in artifact.shots
    )
    target = context.inp.intent.target_duration_ms
    return abs(total - target) > target * 0.05


def preview_summary(artifact: StoryboardRevision | DetailEditInstruction) -> str:
    if artifact.kind == "storyboard_revision":
        return (
            f"将重写 {len(artifact.affected_shot_keys)} 个镜头，"
            f"新方案共 {len(artifact.shots)} 个镜头"
        )
    return (
        f"将执行 {len(artifact.targets)} 个细节目标，"
        "镜头列表保持不变"
    )