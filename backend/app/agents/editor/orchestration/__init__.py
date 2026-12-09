"""Editing-agent orchestration contracts and deterministic compiler.

v1 keeps the LLM outside this package: an interpreter produces an ``EditPlan``
and the compiler turns it into one atomic transaction. Nothing here calls a
model or writes the document.
"""

from app.agents.editor.orchestration.contracts import (
    AcceptanceCheckPlan,
    AddTextOverlay,
    DuckMusic,
    EditPlan,
    EditPlanOutcome,
    RemoveTextItems,
    ReplaceTransition,
    SemanticOperation,
    SetAudioGain,
    SetColorGrade,
    SetSubtitleStyle,
    SetSubtitleText,
    TargetSelector,
    parse_edit_plan,
)
from app.agents.editor.orchestration.compiler import (
    CompiledOperation,
    CompiledPlan,
    EditPlanCompileError,
    compile_edit_plan,
)
from app.agents.editor.orchestration.budget import (
    BudgetExceeded,
    BudgetedEditPlanLLM,
    BudgetedExecutor,
    RunBudget,
)
from app.agents.editor.orchestration.context import (
    AgentContext,
    ContextBinding,
    ContextBuildError,
    ContextLimits,
    ContextLocks,
    ContextProject,
    ContextSequence,
    ContextTargets,
    ContextTimelineWindow,
    build_agent_context,
)
from app.agents.editor.orchestration.interpreter import (
    EditPlanInterpreter,
    InterpretationResult,
    extract_json_object,
)
from app.agents.editor.orchestration.llm import (
    CallableEditPlanLLM,
    EditPlanLLM,
    StubEditPlanLLM,
    build_editing_agent_llm,
)
from app.agents.editor.orchestration.orchestrator import (
    DetailRunResult,
    EditingAgentOrchestrator,
    OrchestrationRunResult,
)
from app.agents.editor.orchestration.states import (
    OrchestrationState,
    apply_status_for,
    artifact_status_for,
)
from app.agents.editor.orchestration.validator import (
    PlanValidation,
    validate_compiled_plan,
    verify_compiled_apply,
)

__all__ = [
    "AcceptanceCheckPlan",
    "AddTextOverlay",
    "AgentContext",
    "BudgetExceeded",
    "BudgetedEditPlanLLM",
    "BudgetedExecutor",
    "CallableEditPlanLLM",
    "CompiledOperation",
    "CompiledPlan",
    "ContextBinding",
    "ContextBuildError",
    "ContextLimits",
    "ContextLocks",
    "ContextProject",
    "ContextSequence",
    "ContextTargets",
    "ContextTimelineWindow",
    "DetailRunResult",
    "DuckMusic",
    "EditPlan",
    "EditPlanCompileError",
    "EditPlanInterpreter",
    "EditingAgentOrchestrator",
    "EditPlanLLM",
    "EditPlanOutcome",
    "InterpretationResult",
    "OrchestrationRunResult",
    "OrchestrationState",
    "PlanValidation",
    "RemoveTextItems",
    "ReplaceTransition",
    "RunBudget",
    "SemanticOperation",
    "SetAudioGain",
    "SetColorGrade",
    "SetSubtitleStyle",
    "SetSubtitleText",
    "StubEditPlanLLM",
    "TargetSelector",
    "apply_status_for",
    "artifact_status_for",
    "build_agent_context",
    "build_editing_agent_llm",
    "compile_edit_plan",
    "extract_json_object",
    "parse_edit_plan",
    "validate_compiled_plan",
    "verify_compiled_apply",
]