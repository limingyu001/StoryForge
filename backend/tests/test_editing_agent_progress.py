"""Action-level progress: registry and parallel act planning."""

from __future__ import annotations

from app.agents.director.revision_contracts import (
    ChangeDecision,
    RevisionIntent,
)
from app.agents.director.storyboard_revision import plan_storyboard_revision
from app.services.director_progress import ProgressRegistry
from revision_helpers import FakeLLM, make_context, make_plan


def test_progress_registry_tracks_a_turn() -> None:
    registry = ProgressRegistry()
    registry.start("dsn_x", "client-1")
    registry.update("dsn_x", "client-1", "intent", "正在理解你的修改")
    data = registry.get("dsn_x", "client-1")
    assert data is not None
    assert data["stage"] == "intent"
    assert data["message"] == "正在理解你的修改"
    assert data["done"] is False

    registry.finish("dsn_x", "client-1")
    data = registry.get("dsn_x", "client-1")
    assert data["done"] is True
    assert data["stage"] == "done"

    registry.start("dsn_x", "client-2")
    registry.finish("dsn_x", "client-2", error="模型超时")
    data = registry.get("dsn_x", "client-2")
    assert data["done"] is True
    assert data["stage"] == "failed"
    assert data["error"] == "模型超时"

    # No id returns the latest turn for the session.
    latest = registry.get("dsn_x")
    assert latest is not None
    assert latest["client_message_id"] == "client-2"


def test_parallel_act_revision_reports_progress(sample_input, tmp_path) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    act_ids = [act.act_id for act in plan.story.acts[:2]]
    assert len(act_ids) == 2

    shot = plan.shots[0].model_dump(mode="json")
    shots = [{**shot, "shot_id": "shot_0001", "act_id": act_ids[0]}]
    act_payload = next(
        act for act in plan.story.acts if act.act_id == act_ids[0]
    ).model_dump(mode="json")
    llm = FakeLLM(
        {
            "story_revision": {
                "act": act_payload,
                "shots": shots,
            }
        }
    )

    messages: list[tuple[str, str]] = []

    def progress(stage: str, message: str) -> None:
        messages.append((stage, message))

    intent = RevisionIntent(
        raw_text="重规划两幕",
        summary="重规划两幕",
        category="structure",
        scope="framework",
        targets=[],
    )
    decision = ChangeDecision(
        scope="framework", affected_act_ids=act_ids
    )
    result = plan_storyboard_revision(
        intent,
        decision,
        context,
        llm,
        progress=progress,
        max_parallel_acts=2,
    )

    assert result is not None
    assert llm.calls.count("story_revision") == 2
    assert any("并发 2" in message for _stage, message in messages)
    completed = [
        message
        for stage, message in messages
        if stage == "story_revision" and "已完成" in message
    ]
    assert len(completed) == 2
    assert any("1/2" in message for message in completed)
    assert any("2/2" in message for message in completed)