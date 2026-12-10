from __future__ import annotations

import json

from app.agents.editor.brief.agent_loop import (
    BriefAgentLoop,
    BriefLoopState,
    ProposalCheck,
)
from app.agents.editor.brief.budget import BriefBudget
from app.agents.editor.brief.contracts import ActBrief, Beat, StorylineBrief
from app.agents.editor.brief.llm import StubBriefAgentLLM
from app.agents.editor.orchestration.llm import LLMResult
from app.agents.editor.tools.executor import ToolExecutor
from app.models.project import Project


class ScriptedLLM:
    def __init__(self, decisions: list) -> None:
        self.decisions = list(decisions)
        self.prompts: list[str] = []
        self.contexts: list[dict] = []

    def complete(self, *, stage: str, prompt: str, context: dict) -> LLMResult:
        self.prompts.append(prompt)
        self.contexts.append(dict(context))
        payload = (
            self.decisions.pop(0)
            if self.decisions
            else {
                "action": "clarification",
                "question": "脚本已用完",
            }
        )
        text = (
            payload
            if isinstance(payload, str)
            else json.dumps(payload, ensure_ascii=False)
        )
        return LLMResult(
            text=text,
            tokens_in=len(prompt) // 4,
            tokens_out=len(text) // 4,
            model="test-brief-llm",
        )


def _brief(project_id: str, media_id: str, **overrides) -> StorylineBrief:
    data = {
        "brief_id": "brf_test_001",
        "session_id": "dsn_test",
        "project_id": project_id,
        "base_editing_revision": 0,
        "human_summary": "夜市收摊",
        "total_duration_ms": 6000,
        "acts": [
            ActBrief(
                act_id="act_1",
                purpose="开场",
                target_duration_ms=6000,
                beats=[
                    Beat(
                        beat_id="beat_1",
                        purpose="建立氛围",
                        target_duration_ms=3000,
                        mood="安静",
                        preferred_media_ids=[media_id],
                    )
                ],
            )
        ],
    }
    data.update(overrides)
    return StorylineBrief(**data)


def _proposal(media_id: str, *, operations: list[dict] | None = None) -> dict:
    return {
        "action": "proposal",
        "proposal": {
            "summary": "铺一段开场",
            "operations": operations
            or [
                {
                    "op": "add_clip",
                    "media_id": media_id,
                    "source_in_ms": 0,
                    "source_out_ms": 2000,
                    "target_beat_id": "beat_1",
                }
            ],
        },
    }


def _executor(db, project_id: str, service) -> ToolExecutor:
    return ToolExecutor(
        db=db,
        project=db.get(Project, project_id),
        editing_service=service,
        session_id="dsn_loop_test",
    )


def test_tool_observation_then_proposal(
    sqlite_factory, project_media, editing_service
) -> None:
    project_id, media_id = project_media
    llm = ScriptedLLM(
        [
            {"action": "tool", "tool": "list_assets", "args": {}},
            _proposal(media_id),
        ]
    )
    loop = BriefAgentLoop(llm, budget=BriefBudget(max_llm_calls=4))
    with sqlite_factory() as db:
        result = loop.run(_brief(project_id, media_id), _executor(db, project_id, editing_service))

    assert result.outcome == "proposal", result.message
    assert result.proposal is not None
    assert result.proposal.brief_id == "brf_test_001"
    assert result.proposal.session_id == "dsn_test"
    assert result.proposal.project_id == project_id
    assert result.proposal.proposal_id.startswith("prp_")
    assert result.proposal.operations[0].op == "add_clip"
    assert result.proposal.base_sequence_revision >= 0

    assert result.observations[0]["tool"] == "get_project_brief"
    assert result.observations[1]["tool"] == "list_assets"
    assert result.observations[1]["ok"] is True
    assert result.state_history[:2] == [
        BriefLoopState.RECEIVING,
        BriefLoopState.LOADING_BRIEF,
    ]
    assert BriefLoopState.TOOL_CALLS in result.state_history
    assert result.state_history[-1] == BriefLoopState.AWAITING_APPROVAL
    assert result.budget["llm_calls"] == 2
    assert result.budget["tool_calls"] == 1
    # The second prompt must contain the brief and the tool observation.
    assert "故事线 brief" in llm.prompts[1]
    assert "list_assets" in llm.prompts[1]


def test_server_owns_proposal_identity(
    sqlite_factory, project_media, editing_service
) -> None:
    project_id, media_id = project_media
    proposal = _proposal(media_id)
    proposal["proposal"]["proposal_id"] = "ins_temp"
    proposal["proposal"]["brief_id"] = "forged"
    proposal["proposal"]["session_id"] = "forged"
    proposal["proposal"]["project_id"] = "project_" + "f" * 12
    proposal["proposal"]["base_editing_revision"] = 999
    proposal["proposal"]["base_sequence_revision"] = 999
    loop = BriefAgentLoop(ScriptedLLM([proposal]))
    with sqlite_factory() as db:
        result = loop.run(
            _brief(project_id, media_id),
            _executor(db, project_id, editing_service),
        )
    assert result.outcome == "proposal", result.message
    assert result.proposal.proposal_id != "ins_temp"
    assert result.proposal.brief_id == "brf_test_001"
    assert result.proposal.session_id == "dsn_test"
    assert result.proposal.project_id == project_id
    assert result.proposal.base_editing_revision != 999
    assert result.proposal.base_sequence_revision != 999


def test_write_tool_is_rejected_then_proposal(
    sqlite_factory, project_media, editing_service
) -> None:
    project_id, media_id = project_media
    llm = ScriptedLLM(
        [
            {"action": "tool", "tool": "edit_items", "args": {"operations": []}},
            _proposal(media_id),
        ]
    )
    loop = BriefAgentLoop(llm)
    with sqlite_factory() as db:
        result = loop.run(
            _brief(project_id, media_id),
            _executor(db, project_id, editing_service),
        )
    assert result.outcome == "proposal", result.message
    rejected = [
        item
        for item in result.observations
        if item.get("tool") == "edit_items"
    ]
    assert rejected and rejected[0]["error"]["code"] == "TOOL_NOT_ALLOWED"
    assert result.budget["tool_calls"] == 0


def test_invalid_tool_arguments_are_observed(
    sqlite_factory, project_media, editing_service
) -> None:
    project_id, media_id = project_media
    llm = ScriptedLLM(
        [
            {"action": "tool", "tool": "read_item", "args": {}},
            _proposal(media_id),
        ]
    )
    loop = BriefAgentLoop(llm)
    with sqlite_factory() as db:
        result = loop.run(
            _brief(project_id, media_id),
            _executor(db, project_id, editing_service),
        )
    assert result.outcome == "proposal", result.message
    observation = next(
        item for item in result.observations if item.get("tool") == "read_item"
    )
    assert observation["ok"] is False
    assert observation["error"]["code"] == "INVALID_ARGUMENTS"


def test_malformed_json_is_repaired(
    sqlite_factory, project_media, editing_service
) -> None:
    project_id, media_id = project_media
    llm = ScriptedLLM(["this is not json", _proposal(media_id)])
    loop = BriefAgentLoop(llm)
    with sqlite_factory() as db:
        result = loop.run(
            _brief(project_id, media_id),
            _executor(db, project_id, editing_service),
        )
    assert result.outcome == "proposal", result.message
    assert any("JSON" in error for error in result.errors)
    assert llm.contexts[1]["repair_error"]


def test_budget_exhaustion_stops_the_loop(
    sqlite_factory, project_media, editing_service
) -> None:
    project_id, media_id = project_media
    llm = ScriptedLLM(
        [
            {"action": "tool", "tool": "list_assets", "args": {}},
            _proposal(media_id),
        ]
    )
    loop = BriefAgentLoop(llm, budget=BriefBudget(max_llm_calls=1))
    with sqlite_factory() as db:
        result = loop.run(
            _brief(project_id, media_id),
            _executor(db, project_id, editing_service),
        )
    assert result.outcome == "failed"
    assert "预算耗尽" in result.message
    assert result.state_history[-1] == BriefLoopState.BUDGET_EXHAUSTED
    assert result.proposal is None


def test_clarification_and_unsupported(
    sqlite_factory, project_media, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        executable = _executor(db, project_id, editing_service)
        clarification = BriefAgentLoop(
            ScriptedLLM(
                [{"action": "clarification", "question": "你想保留哪一段？"}]
            )
        ).run(_brief(project_id, media_id), executable)
        assert clarification.outcome == "clarification"
        assert clarification.question == "你想保留哪一段？"

        unsupported = BriefAgentLoop(
            ScriptedLLM(
                [
                    {
                        "action": "unsupported",
                        "missing_capabilities": ["pip_render"],
                    }
                ]
            )
        ).run(_brief(project_id, media_id), executable)
        assert unsupported.outcome == "unsupported"
        assert unsupported.missing_capabilities == ["pip_render"]
        assert "pip_render" in unsupported.message


def test_stub_llm_never_invents_a_proposal(
    sqlite_factory, project_media, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        result = BriefAgentLoop(StubBriefAgentLLM()).run(
            _brief(project_id, media_id),
            _executor(db, project_id, editing_service),
        )
    assert result.outcome == "clarification"
    assert result.proposal is None


def test_proposal_checker_rejection_is_fed_back(
    sqlite_factory, project_media, editing_service
) -> None:
    project_id, media_id = project_media
    llm = ScriptedLLM([_proposal(media_id), _proposal(media_id)])
    checks: list[bool] = []

    def checker(proposal, observations) -> ProposalCheck:
        checks.append(True)
        if len(checks) == 1:
            return ProposalCheck(
                ok=False,
                issues=["beat_1 没有被任何片段覆盖"],
                candidate_id="cand_1",
            )
        return ProposalCheck(ok=True, candidate_id="cand_2")

    loop = BriefAgentLoop(
        llm,
        proposal_checker=checker,
        budget=BriefBudget(max_llm_calls=4, max_candidate_attempts=2),
    )
    with sqlite_factory() as db:
        result = loop.run(
            _brief(project_id, media_id),
            _executor(db, project_id, editing_service),
        )
    assert result.outcome == "proposal", result.message
    assert len(checks) == 2
    assert result.proposal_check["ok"] is True
    assert result.proposal_check["candidate_id"] == "cand_2"
    assert any(
        item.get("tool") == "proposal_check" and item.get("ok") is False
        for item in result.observations
    )
    assert result.budget["candidate_attempts"] == 2
    assert llm.contexts[1]["repair_error"]


def test_proposal_over_operation_budget_fails(
    sqlite_factory, project_media, editing_service
) -> None:
    project_id, media_id = project_media
    operations = [
        {
            "op": "add_clip",
            "media_id": media_id,
            "source_in_ms": 0,
            "source_out_ms": 1000,
        },
        {
            "op": "add_clip",
            "media_id": media_id,
            "source_in_ms": 1000,
            "source_out_ms": 2000,
        },
    ]
    loop = BriefAgentLoop(
        ScriptedLLM([_proposal(media_id, operations=operations)]),
        budget=BriefBudget(max_operations=1),
    )
    with sqlite_factory() as db:
        result = loop.run(
            _brief(project_id, media_id),
            _executor(db, project_id, editing_service),
        )
    assert result.outcome == "failed"
    assert "预算耗尽" in result.message
    assert result.proposal is None


def test_brief_project_mismatch_is_rejected(
    sqlite_factory, project_media, editing_service
) -> None:
    project_id, media_id = project_media
    brief = _brief(project_id, media_id).model_copy(
        update={"project_id": "project_" + "f" * 12}
    )
    with sqlite_factory() as db:
        result = BriefAgentLoop(ScriptedLLM([])).run(
            brief, _executor(db, project_id, editing_service)
        )
    assert result.outcome == "failed"
    assert "不属于当前项目" in result.message