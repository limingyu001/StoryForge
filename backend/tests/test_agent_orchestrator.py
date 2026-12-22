from __future__ import annotations

import json
import re
from concurrent.futures import Future
from types import SimpleNamespace

import pytest

from app.agent.errors import AgentTurnBusyError
from app.agent.llm import LLMResponse
from app.agent.orchestrator import TurnOrchestrator
from app.agent.store import AgentStore
from app.core.config import get_settings
from app.editing.service import EditingService
from app.models import Project


class ScriptedLLM:
    def __init__(self) -> None:
        self.editor_calls = 0
        self.calls: list[list[dict[str, str]]] = []

    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        self.calls.append(messages)
        system = messages[0]["content"]
        if "导演 agent" in system:
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "emit",
                        "tool": "emit_storyboard",
                        "arguments": {
                            "name": "海边 vlog",
                            "brief": "三段式海边 vlog",
                            "target_duration_ms": 9000,
                            "duration_range_ms": [8000, 10000],
                            "constraints": {
                                "tone": ["轻松"],
                                "music": {"enabled": True},
                            },
                            "beats": [
                                {
                                    "order": 1,
                                    "purpose": "开场建立地点",
                                    "narrative_role": "hook",
                                    "duration_target_ms": 3000,
                                    "duration_range_ms": [2000, 4000],
                                    "must_include": ["海边"],
                                },
                                {
                                    "order": 2,
                                    "purpose": "展开活动",
                                    "narrative_role": "build",
                                    "duration_target_ms": 3000,
                                    "duration_range_ms": [2000, 4000],
                                },
                                {
                                    "order": 3,
                                    "purpose": "收束",
                                    "narrative_role": "outro",
                                    "duration_target_ms": 3000,
                                    "duration_range_ms": [2000, 4000],
                                },
                            ],
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
                tokens_in=100,
                tokens_out=50,
            )
        if "剪辑 agent" in system:
            self.editor_calls += 1
            if self.editor_calls == 1:
                context = "\n".join(
                    message["content"]
                    for message in messages
                    if "STORYBOARD=" in message.get("content", "")
                )
                beat_ids = list(
                    dict.fromkeys(re.findall(r"bt_[a-f0-9]{12}", context))
                )
                asset_id = re.search(r"ast_[a-f0-9]{12}", context).group(0)
                operations = [
                    {
                        "op": "add_item",
                        "payload": {
                            "kind": "clip",
                            "asset_id": asset_id,
                            "timeline_start_ms": index * 3000,
                            "source_in_ms": 0,
                            "source_out_ms": 3000,
                            "link_audio": True,
                            "beat_id": beat_id,
                            "rationale": "测试粗剪",
                        },
                    }
                    for index, beat_id in enumerate(beat_ids[:3])
                ]
                return LLMResponse(
                    content=json.dumps(
                        {
                            "action": "tool",
                            "tool": "execute_operations",
                            "arguments": {"operations": operations},
                        },
                        ensure_ascii=False,
                    ),
                    model=model,
                    tokens_in=80,
                    tokens_out=40,
                )
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "tool",
                        "tool": "report_stage",
                        "arguments": {
                            "stage": "first_cut",
                            "summary": "三个 beat 已落地",
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
                tokens_in=40,
                tokens_out=20,
            )
        raise AssertionError(f"unexpected system prompt: {system[:80]}")


class StubAnalysis:
    def get_document_payload(self, db, run_id, kind):
        return None


class StubRetrieval:
    def search(self, *args, **kwargs):
        return []


def _editing_service(storage, editing_config) -> EditingService:
    return EditingService(
        storage=storage,
        config=editing_config,
        lock_timeout_seconds=0.5,
        max_document_bytes=1024 * 1024,
    )


def test_agent_turn_completes_first_cut_and_commit(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    project_id, _ = project_media
    settings = get_settings().model_copy(
        update={
            "agent_run_inline": True,
            "agent_turn_planner_enabled": False,
            "agent_editor_stage_steps": 6,
            "agent_director_storyboard_steps": 4,
            "agent_editor_repair_rounds": 0,
        }
    )
    service = _editing_service(storage, editing_config)
    store = AgentStore()
    llm = ScriptedLLM()
    orchestrator = TurnOrchestrator(
        settings=settings,
        editing_service=service,
        analysis_service=StubAnalysis(),
        retrieval_service=StubRetrieval(),
        session_factory=sqlite_factory,
        store=store,
        llm_factory=lambda: llm,
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, duplicate = orchestrator.start_turn(
            db,
            project,
            session,
            text="剪个 9 秒海边 vlog",
            client_message_id="msg-1",
        )
        assert duplicate is False
        db.refresh(job)
        assert job.status == "completed", job.error_message
        assert job.result_json
        result = json.loads(job.result_json)
        assert result["committed_checkpoints"] == ["first_cut"]
        assert result["revision"] >= 2
        assert len(result["beats"]) == 3
        assert all(not beat["missing"] for beat in result["beats"])

        session = store.get_session(db, project_id, session.id)
        assert session.active_draft_id is None

        loaded = service.ensure_document(db, project)
        document = loaded.document
        video_items = [
            item
            for sequence in document.sequences
            for track in sequence.tracks
            if track.type == "video"
            for item in track.items
        ]
        audio_items = [
            item
            for sequence in document.sequences
            for track in sequence.tracks
            if track.type == "audio"
            for item in track.items
        ]
        assert len(video_items) == 3
        assert len(audio_items) == 3
        assert all(item.beat_id for item in video_items)
        assert document.storyboards[0].status == "approved"
        assert document.storyboards[0].mode == "beats"
        beat_map = document.extensions["director"]["beat_map"]
        assert len(beat_map) == 3
        assert all(entry["status"] == "landed" for entry in beat_map.values())
        assert document.sequences[0].storyboard_ref is not None

        events = store.list_events(db, job.id)
        names = [event.event for event in events]
        assert "turn.started" in names
        assert "director.artifact" in names
        assert "editor.stage.started" in names
        assert "draft.updated" in names
        assert "checkpoint.committed" in names
        assert "turn.completed" in names

        artifacts = store.list_events(db, job.id)
        artifact_id = None
        for event in artifacts:
            payload = json.loads(event.payload_json)
            if event.event == "director.artifact":
                artifact_id = payload.get("artifact_id")
        # Artifact ids live in the draft tool result, not the event payload;
        # read the only storyboard artifact for this session.
        from app.agent.models import DirectorArtifact

        artifact = db.query(DirectorArtifact).filter_by(
            session_id=session.id
        ).one()
        assert artifact.status == "applied"
        assert artifact.applied_at is not None

        revision_before_undo = document.meta.revision
        restored, undo_warnings = service.undo(db, project)
        assert undo_warnings == []
        assert restored.meta.revision >= revision_before_undo
        remaining = [
            item
            for sequence in restored.sequences
            for track in sequence.tracks
            for item in track.items
        ]
        assert remaining == []


def test_agent_message_idempotency_returns_same_turn(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    project_id, _ = project_media
    settings = get_settings().model_copy(
        update={
            "agent_run_inline": True,
            "agent_turn_planner_enabled": False,
            "agent_editor_stage_steps": 6,
        }
    )
    service = _editing_service(storage, editing_config)
    store = AgentStore()
    llm = ScriptedLLM()
    orchestrator = TurnOrchestrator(
        settings=settings,
        editing_service=service,
        analysis_service=StubAnalysis(),
        retrieval_service=StubRetrieval(),
        session_factory=sqlite_factory,
        store=store,
        llm_factory=lambda: llm,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        first, duplicate = orchestrator.start_turn(
            db,
            project,
            session,
            text="剪个 vlog",
            client_message_id="same-client-id",
        )
        assert duplicate is False
        assert first.status == "completed", first.error_message
        second, duplicate = orchestrator.start_turn(
            db,
            project,
            session,
            text="剪个 vlog",
            client_message_id="same-client-id",
        )
        assert duplicate is True
        assert second.id == first.id
        third, duplicate = orchestrator.start_turn(
            db, project, session, text="再剪一次", client_message_id="next-id"
        )
        assert duplicate is False
        assert third.id != first.id


def test_background_turn_keeps_project_busy_until_worker_finishes(
    sqlite_factory, project_media, editing_service, monkeypatch
) -> None:
    project_id, _ = project_media
    orchestrator = TurnOrchestrator(
        settings=get_settings().model_copy(update={"agent_run_inline": False}),
        editing_service=editing_service,
        session_factory=sqlite_factory,
        llm_factory=ScriptedLLM,
    )
    pending, next_job = Future(), Future()
    jobs = iter((pending, next_job))
    monkeypatch.setattr(orchestrator._executor, "submit", lambda fn, job_id: next(jobs))
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = orchestrator.store.get_or_create_session(db, project_id)
        first, _ = orchestrator.start_turn(db, project, session, text="第一条消息")
        with pytest.raises(AgentTurnBusyError):
            orchestrator.start_turn(db, project, session, text="任务仍在执行")
        pending.cancel()
        second, _ = orchestrator.start_turn(db, project, session, text="下一条消息")
        assert second.id != first.id
        next_job.set_result(None)


def test_duration_request_is_not_post_only() -> None:
    from app.agent.orchestrator import TurnOrchestrator
    from editing_helpers import make_document, make_item

    document = make_document(items=[make_item()])
    orchestrator = TurnOrchestrator.__new__(TurnOrchestrator)

    assert (
        orchestrator._is_post_only_request(
            "片段顺序不对，不符合字幕给的顺序。音乐不好听，"
            "并且时长只有30s，我要的是一分钟的",
            document,
        )
        is False
    )
    assert orchestrator._is_post_only_request("换首 BGM", document) is True


def test_negated_duration_request_stays_post_only() -> None:
    from app.agent.orchestrator import TurnOrchestrator
    from app.agent.stages import plan_post_stages
    from editing_helpers import make_document, make_item

    document = make_document(items=[make_item()])
    orchestrator = TurnOrchestrator.__new__(TurnOrchestrator)
    text = (
        "删掉最后一个片段，不用保证时长严格60s。"
        "另外片段顺序应该是先压榨再离心提纯，以及剥果应该在晾晒之前。"
    )
    assert orchestrator._is_post_only_request(text, document) is True
    assert plan_post_stages(user_text=text, constraints={}) == ["fine_cut"]


def test_llm_turn_planner_routes_post_request(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    from app.agent.llm import LLMResponse
    from app.agent.orchestrator import TurnOrchestrator
    from test_agent_tools import _context

    ctx, _, _, _, _ = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )

    class PlannerLLM:
        def __init__(self) -> None:
            self.messages: list[dict] = []

        def chat(self, **kwargs) -> LLMResponse:
            self.messages.append(kwargs)
            return LLMResponse(
                content=json.dumps(
                    {
                        "mode": "post",
                        "stages": ["fine_cut"],
                        "target_duration_ms": None,
                        "reason": "只删片段和调顺序，不改结构时长",
                    },
                    ensure_ascii=False,
                ),
                model=kwargs["model"],
            )

    try:
        settings = get_settings().model_copy(
            update={"agent_turn_planner_enabled": True}
        )
        llm = PlannerLLM()
        orchestrator = TurnOrchestrator.__new__(TurnOrchestrator)
        orchestrator.settings = settings
        orchestrator.llm_factory = lambda: llm

        plan = orchestrator._plan_turn(
            ctx,
            "删掉最后一个片段，不用保证时长严格60s，"
            "片段顺序改成先压榨再离心。",
        )

        assert plan is not None
        assert plan.mode == "post"
        assert plan.stages == ["fine_cut"]
        assert plan.target_duration_ms is None
        # The planner runs on the director purpose: the model comes from the
        # gateway settings (agent_turn_planner_model is retired).
        assert llm.messages[0]["model"] == orchestrator._director_llm_params().model
        assert "TIMELINE_CONTEXT=" in llm.messages[0]["messages"][1]["content"]
    finally:
        ctx.db.close()


def test_rebuild_reapplies_storyboard_constraints() -> None:
    from types import SimpleNamespace

    from app.agent.turn_planner import TurnPlan

    doc = SimpleNamespace(
        storyboards=[
            SimpleNamespace(
                constraints={
                    "fine_cut": {"enabled": True},
                    "visual": {"look": "暖调"},
                    "music": {"enabled": True},
                    "subtitles": {"enabled": True},
                }
            )
        ]
    )
    ctx = SimpleNamespace(
        current_document=lambda: doc,
        current_sequence=lambda: SimpleNamespace(storyboard_ref=None),
    )
    orchestrator = TurnOrchestrator.__new__(TurnOrchestrator)
    plan = TurnPlan(
        mode="rebuild",
        stages=["fine_cut", "audio"],
        target_duration_ms=60000,
    )

    assert orchestrator._rebuild_post_stages(
        ctx, "重剪到60秒，精剪节奏，换音乐", plan
    ) == ["fine_cut", "visual", "audio", "subtitles"]
    assert orchestrator._rebuild_post_stages(
        ctx, "重剪到60秒，换音乐", plan
    ) == ["visual", "audio", "subtitles"]
    assert orchestrator._rebuild_post_stages(
        ctx, "重剪到60秒，换音乐，不要字幕", plan
    ) == ["visual", "audio"]
    assert orchestrator._rebuild_post_stages(
        ctx, "重剪到60秒，换音乐，不要后期", plan
    ) == ["audio"]
    # Reordering, deleting the wrong scene or changing narrative logic is a
    # rebuild responsibility. It must not launch an open-ended S2 polish pass,
    # even when the planner mentioned fine_cut and the storyboard default has
    # fine_cut.enabled=true.
    assert orchestrator._rebuild_post_stages(
        ctx,
        "1.没有返程 2.为什么已经到了宴会厅你又放在在路上的镜头？",
        plan,
    ) == ["visual", "audio", "subtitles"]


def test_answer_mode_done_finishes_turn_as_completed(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    project_id, _ = project_media
    settings = get_settings().model_copy(
        update={
            "agent_run_inline": True,
            "agent_turn_planner_enabled": False,
            "agent_director_storyboard_steps": 4,
        }
    )
    service = _editing_service(storage, editing_config)
    store = AgentStore()
    answer_text = "这是朋友婚礼的记录，不强调是谁的婚礼。"

    class AnswerLLM:
        def chat(self, *, model, messages, temperature, max_tokens, timeout):
            system = messages[0]["content"]
            assert "导演 agent" in system, system[:80]
            return LLMResponse(
                content=json.dumps(
                    {"action": "done", "message": answer_text},
                    ensure_ascii=False,
                ),
                model=model,
                tokens_in=120,
                tokens_out=20,
            )

    orchestrator = TurnOrchestrator(
        settings=settings,
        editing_service=service,
        analysis_service=StubAnalysis(),
        retrieval_service=StubRetrieval(),
        session_factory=sqlite_factory,
        store=store,
        llm_factory=lambda: AnswerLLM(),
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, duplicate = orchestrator.start_turn(
            db,
            project,
            session,
            text="你就非要说谁的婚礼吗....",
            mode_hint="answer",
        )
        assert duplicate is False
        db.refresh(job)
        assert job.status == "completed", job.error_message
        result = json.loads(job.result_json)
        assert result["answer"] is True
        assert result["human_summary"] == answer_text
        assert result["committed_checkpoints"] == []

        events = store.list_events(db, job.id)
        names = [event.event for event in events]
        assert "turn.completed" in names
        assert "turn.failed" not in names

        messages = store.list_messages(db, session.id)
        assert messages[-1].role == "assistant"
        assert messages[-1].text == answer_text

        session = store.get_session(db, project_id, session.id)
        assert session.active_draft_id is None
