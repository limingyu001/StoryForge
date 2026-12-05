"""Shared fixtures for director conversation revision tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from app.agents.director.contracts import DirectorInput, DirectorPlan
from app.agents.director.editing_view import EditingView
from app.agents.director.index_view import IndexView
from app.agents.director.llm import LLMResult, StubLLM
from app.agents.director.orchestrator import run_director_job
from app.agents.director.revision_context import RevisionContext
from app.agents.director.session_state import SessionState
from app.agents.editor.contracts import EditingAgentCapabilities
from editing_helpers import ITEM_ID, make_document, make_item


def make_plan(inp: DirectorInput, editing_dir: Path) -> DirectorPlan:
    result = run_director_job(inp, editing_dir=editing_dir, llm=StubLLM())
    assert result.plan is not None
    return result.plan


def make_editing_view(
    plan: DirectorPlan,
    *,
    project_id: str | None = None,
    bind_first_shot: bool = True,
) -> EditingView:
    document = make_document(
        project_id=project_id or plan.project_id,
        items=[make_item()],
    ).model_dump(mode="json")
    if bind_first_shot:
        first = plan.shots[0]
        document["extensions"] = {
            "director": {
                "session_id": "dsn_abc123def456",
                "plan_job_id": plan.job_id,
                "plan_revision": plan.plan_revision,
                "shot_map": {
                    first.shot_key: {
                        "storyboard_shot_id": "sht_" + "9" * 12,
                        "clip_item_ids": [ITEM_ID],
                        "status": "landed",
                    }
                },
            }
        }
    return EditingView.from_context(document, plan)


def make_context(
    inp: DirectorInput,
    plan: DirectorPlan,
    *,
    editing: EditingView | None = None,
    capabilities: EditingAgentCapabilities | None = None,
    editing_revision: int = 1,
) -> RevisionContext:
    return RevisionContext(
        project_id=inp.project_id,
        session_id="dsn_abc123def456",
        inp=inp,
        plan=plan,
        view=IndexView.from_dict(inp.index),
        editing=editing or make_editing_view(plan),
        state=SessionState(),
        editing_revision=editing_revision,
        capabilities=capabilities or EditingAgentCapabilities.default(),
    )


class FakeLLM:
    """Stage -> payload responder. A payload may also be a callable."""

    def __init__(self, responses: dict[str, Any] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[str] = []

    def complete(
        self, *, stage: str, prompt: str, context: dict[str, Any]
    ) -> LLMResult:
        self.calls.append(stage)
        payload = self.responses.get(stage, {})
        if callable(payload):
            payload = payload(stage=stage, prompt=prompt, context=context)
        text = (
            payload
            if isinstance(payload, str)
            else json.dumps(payload, ensure_ascii=False)
        )
        return LLMResult(text=text, model="fake-revision")


def detail_intent_payload(
    *,
    shot_key: str,
    raw_text: str = "把开头字幕改口语一点",
    category: str = "subtitle",
    operations: list[str] | None = None,
    persistence: str = "this_turn",
) -> dict[str, Any]:
    return {
        "raw_text": raw_text,
        "summary": "修改字幕文案，镜头列表不变",
        "category": category,
        "scope": "detail",
        "targets": [
            {
                "type": "shot",
                "scope": "detail",
                "shot_key": shot_key,
                "description": "目标镜头",
            }
        ],
        "desired_outcome": {
            "description": "字幕更口语、更短，保留原意",
            "must_keep": ["原意"],
            "must_avoid": ["改变镜头列表"],
        },
        "requested_operations": operations or ["update_subtitle"],
        "persistence": persistence,
        "needs_clarification": False,
        "confidence": 0.9,
    }


def detail_instruction_payload(
    *, shot_key: str
) -> dict[str, Any]:
    return {
        "kind": "detail_edit",
        "schema_version": "1.0",
        "instruction_id": "ins_test",
        "targets": [{"type": "shot", "shot_key": shot_key}],
        "desired_outcome": {
            "description": "字幕更口语、更短，保留原意",
            "must_keep": ["原意"],
            "must_avoid": ["改变镜头列表"],
        },
        "constraints": {
            "preserve_shot_list": True,
            "preserve_shot_order": True,
            "preserve_total_duration": True,
            "protect_user_edits": True,
            "allowed_changes": ["update_subtitle"],
            "forbidden_changes": [],
        },
        "acceptance": [
            {"check": "shot_list_unchanged"},
            {"check": "total_duration_unchanged"},
            {"check": "target_updated"},
        ],
        "apply": {
            "mode": "atomic",
            "on_conflict": "abort_and_report",
            "dry_run": False,
            "confirm_required": False,
        },
        "human_summary": "只改字幕文案，镜头和时长不变",
    }


def framework_intent_payload(
    *,
    act_id: str = "act_2",
    operations: list[str] | None = None,
    raw_text: str = "不要用这一幕里的某个镜头",
) -> dict[str, Any]:
    return {
        "raw_text": raw_text,
        "summary": "重规划这一幕的镜头",
        "category": "structure",
        "scope": "framework",
        "targets": [{"type": "act", "scope": "framework", "act_id": act_id}],
        "desired_outcome": {
            "description": "替换这一幕里的镜头",
            "must_keep": ["总时长"],
            "must_avoid": [],
        },
        "requested_operations": operations or ["remove_shots"],
        "persistence": "this_turn",
        "needs_clarification": False,
        "confidence": 0.9,
    }