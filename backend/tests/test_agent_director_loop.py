from __future__ import annotations

import json
import re
import threading
import time

import pytest

from app.agent.director_tools import (
    _check_storyboard_total,
    _requested_duration_ms,
    _strip_existing_beat_ids,
)
from app.agent.errors import AgentToolError
from app.agent.llm import LLMResponse
from app.agent.orchestrator import TurnOrchestrator
from app.agent.store import AgentStore
from app.core.config import get_settings
from app.editing.service import EditingService
from app.models import Project


def _storyboard_decision(*, preview_only: bool = False, bad_beat: bool = False):
    first: dict = {
        "order": 1,
        "purpose": "开场",
        "duration_target_ms": 3000,
        "duration_range_ms": [2000, 4000],
    }
    if bad_beat:
        first["source_in_ms"] = 0
        first["source_out_ms"] = 3000
    return {
        "action": "emit",
        "tool": "emit_storyboard",
        "arguments": {
            "name": "测试故事板",
            "target_duration_ms": 6000,
            "duration_range_ms": [5000, 7000],
            "preview_only": preview_only,
            "beats": [
                first,
                {
                    "order": 2,
                    "purpose": "结束",
                    "duration_target_ms": 3000,
                    "duration_range_ms": [2000, 4000],
                },
            ],
        },
    }


class RetryOnceLLM:
    def __init__(self) -> None:
        self.director_calls = 0
        self.editor_calls = 0

    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        system = messages[0]["content"]
        if "导演 agent" in system:
            self.director_calls += 1
            decision = _storyboard_decision(
                bad_beat=self.director_calls == 1
            )
            return LLMResponse(
                content=json.dumps(decision, ensure_ascii=False),
                model=model,
                tokens_in=10,
                tokens_out=5,
            )
        self.editor_calls += 1
        if self.editor_calls == 1:
            context = "\n".join(
                message["content"]
                for message in messages
                if "STORYBOARD=" in message.get("content", "")
            )
            beats = list(dict.fromkeys(re.findall(r"bt_[a-f0-9]{12}", context)))
            asset_id = re.search(r"ast_[a-f0-9]{12}", context).group(0)
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "tool",
                        "tool": "execute_operations",
                        "arguments": {
                            "operations": [
                                {
                                    "op": "add_item",
                                    "payload": {
                                        "kind": "clip",
                                        "asset_id": asset_id,
                                        "timeline_start_ms": index * 3000,
                                        "source_out_ms": 3000,
                                        "beat_id": beat,
                                    },
                                }
                                for index, beat in enumerate(beats[:2])
                            ]
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
                tokens_in=5,
                tokens_out=5,
            )
        return LLMResponse(
            content=json.dumps(
                {
                    "action": "tool",
                    "tool": "report_stage",
                    "arguments": {"stage": "first_cut"},
                }
            ),
            model=model,
            tokens_in=5,
            tokens_out=5,
        )


class AskThenPlanLLM(RetryOnceLLM):
    def __init__(self) -> None:
        super().__init__()
        self.asked = False

    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        system = messages[0]["content"]
        if "导演 agent" in system and not self.asked:
            self.asked = True
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "ask",
                        "question": {
                            "text": "想要横屏还是竖屏？",
                            "options": ["横屏", "竖屏"],
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
                tokens_in=5,
                tokens_out=5,
            )
        return super().chat(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
        )


class AliasIdNoTotalLLM(RetryOnceLLM):
    """Mimics real models: invented beat ids and no storyboard total."""

    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        system = messages[0]["content"]
        if "导演 agent" not in system:
            return super().chat(
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout=timeout,
            )
        decision = _storyboard_decision()
        arguments = decision["arguments"]
        arguments.pop("target_duration_ms", None)
        arguments.pop("duration_range_ms", None)
        arguments["beats"][0]["id"] = "beat_1"
        arguments["beats"][1]["id"] = "beat_2"
        return LLMResponse(
            content=json.dumps(decision, ensure_ascii=False),
            model=model,
            tokens_in=10,
            tokens_out=5,
        )


class FlakyEditorLLM(RetryOnceLLM):
    """First editor decision is an unknown tool; the loop must recover."""

    def __init__(self) -> None:
        super().__init__()
        self.phase = 0

    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        system = messages[0]["content"]
        if "导演 agent" in system:
            return super().chat(
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout=timeout,
            )
        self.phase += 1
        if self.phase == 1:
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "tool",
                        "tool": "update_item",
                        "arguments": {"item_id": "itm_missing"},
                    }
                ),
                model=model,
                tokens_in=5,
                tokens_out=5,
            )
        if self.phase == 2:
            self.editor_calls = 0
            return super().chat(
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout=timeout,
            )
        return LLMResponse(
            content=json.dumps(
                {
                    "action": "tool",
                    "tool": "report_stage",
                    "arguments": {"stage": "first_cut"},
                }
            ),
            model=model,
            tokens_in=5,
            tokens_out=5,
        )


class EndlessReadLLM(RetryOnceLLM):
    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        system = messages[0]["content"]
        if "导演 agent" in system:
            return super().chat(
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout=timeout,
            )
        return LLMResponse(
            content=json.dumps(
                {"action": "tool", "tool": "get_project_brief", "arguments": {}}
            ),
            model=model,
            tokens_in=5,
            tokens_out=5,
        )


class PreviewOnlyLLM:
    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        return LLMResponse(
            content=json.dumps(
                _storyboard_decision(preview_only=True), ensure_ascii=False
            ),
            model=model,
            tokens_in=5,
            tokens_out=5,
        )


class BlockingLLM:
    def __init__(self) -> None:
        self.called = threading.Event()
        self.release = threading.Event()

    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        self.called.set()
        self.release.wait(timeout=5)
        return LLMResponse(
            content=json.dumps(
                {"action": "tool", "tool": "get_project_brief", "arguments": {}}
            ),
            model=model,
            tokens_in=5,
            tokens_out=5,
        )


class StubAnalysis:
    def get_document_payload(self, db, run_id, kind):
        return None


class StubRetrieval:
    def search(self, *args, **kwargs):
        return []


def _build(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
    llm,
    *,
    inline: bool = True,
    editor_steps: int = 6,
):
    project_id, _ = project_media
    settings = get_settings().model_copy(
        update={
            "agent_run_inline": inline,
            "agent_turn_planner_enabled": False,
            "agent_editor_stage_steps": editor_steps,
            "agent_editor_repair_rounds": 0,
        }
    )
    service = EditingService(
        storage=storage,
        config=editing_config,
        lock_timeout_seconds=0.5,
        max_document_bytes=1024 * 1024,
    )
    store = AgentStore()
    orchestrator = TurnOrchestrator(
        settings=settings,
        editing_service=service,
        analysis_service=StubAnalysis(),
        retrieval_service=StubRetrieval(),
        session_factory=sqlite_factory,
        store=store,
        llm_factory=lambda: llm,
    )
    return project_id, service, store, orchestrator


def test_director_retries_after_exact_time_rejection(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = RetryOnceLLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
        llm,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db, project, session, text="剪个 6 秒 vlog"
        )
        db.refresh(job)
        assert job.status == "completed", job.error_message
        assert llm.director_calls == 2
        events = [event.event for event in store.list_events(db, job.id)]
        assert "director.tool" not in events  # emit failures are not tool calls
        loaded = service.ensure_document(db, project)
        assert len(loaded.document.storyboards) == 1


def test_preview_only_stops_before_editing(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = PreviewOnlyLLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
        llm,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db, project, session, text="先给我看方案"
        )
        db.refresh(job)
        assert job.status == "completed"
        result = json.loads(job.result_json)
        assert result["stage"] == "storyboard_preview"
        loaded = service.ensure_document(db, project)
        assert loaded.document.storyboards == []
        from app.agent.models import DirectorArtifact

        artifact = db.query(DirectorArtifact).one()
        assert artifact.status == "draft"
        assert service.get_active_draft(project_id) is None
        db.refresh(session)
        assert session.active_draft_id is None


def test_ask_user_then_answer_resumes_same_draft(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = AskThenPlanLLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
        llm,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        first, _ = orchestrator.start_turn(
            db, project, session, text="剪个 vlog"
        )
        db.refresh(first)
        assert first.status == "awaiting_user"
        draft_id = service.get_active_draft(project_id).draft_id
        assert draft_id == first.draft_id

        resumed, duplicate = orchestrator.answer(
            db, project, session, first.id, answer="横屏"
        )
        assert duplicate is False
        db.refresh(resumed)
        assert resumed.status == "completed", resumed.error_message
        assert resumed.draft_id == draft_id
        db.refresh(first)
        assert first.status == "completed"
        first_result = json.loads(first.result_json)
        assert first_result["resumed_turn_id"] == resumed.id
        loaded = service.ensure_document(db, project)
        assert len(loaded.document.storyboards) == 1


def test_model_beat_aliases_are_replaced_and_total_is_derived(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = AliasIdNoTotalLLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
        llm,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db, project, session, text="剪个 6 秒 vlog"
        )
        db.refresh(job)
        assert job.status == "completed", job.error_message
        loaded = service.ensure_document(db, project)
        storyboard = loaded.document.storyboards[0]
        assert all(
            re.match(r"^bt_[a-f0-9]{12}$", beat.id)
            for beat in storyboard.beats
        )
        assert storyboard.target_duration_ms == 6000
        assert storyboard.duration_range_ms == [4000, 8000]


def test_editor_recovers_from_a_failed_tool_call(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = FlakyEditorLLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
        llm,
        editor_steps=8,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db, project, session, text="剪个 6 秒 vlog"
        )
        db.refresh(job)
        assert job.status == "completed", job.error_message
        events = store.list_events(db, job.id)
        tool_results = []
        for event in events:
            if event.event == "editor.tool":
                payload = json.loads(event.payload_json)
                tool_results.append((payload.get("tool"), payload.get("ok")))
        assert ("update_item", False) in tool_results
        assert any(tool == "execute_operations" and ok for tool, ok in tool_results)
        # S1 now finalizes as soon as the authoritative post-write check is
        # clean, instead of spending another model decision on report_stage.
        finals = [
            json.loads(event.payload_json)
            for event in events
            if event.event == "agent.final_report"
        ]
        assert any(item.get("automatic") is True for item in finals)
        assert "checkpoint.committed" in [event.event for event in events]


def test_step_limit_keeps_draft_for_preview(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = EndlessReadLLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
        llm,
        editor_steps=1,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db, project, session, text="剪个 6 秒 vlog"
        )
        db.refresh(job)
        assert job.status == "partial"
        assert job.error_code == "AGENT_STAGE_BLOCKED"
        draft = service.get_active_draft(project_id)
        assert draft is not None
        assert draft.document.storyboards
        from app.agent.models import DirectorArtifact

        artifact = db.query(DirectorArtifact).one()
        assert artifact.status == "blocked"
        # The formal document still has no storyboard until the user keeps it.
        loaded = service.ensure_document(db, project)
        assert loaded.document.storyboards == []
        kept = service.keep_draft(db, project, draft.draft_id)
        assert kept.committed is True
        loaded = service.ensure_document(db, project)
        assert len(loaded.document.storyboards) == 1
        service.discard_draft(project_id, draft.draft_id)


def test_cancel_turn_discards_draft_and_keeps_formal_document(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = BlockingLLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
        llm,
        inline=False,
    )
    try:
        with sqlite_factory() as db:
            project = db.get(Project, project_id)
            session = store.get_or_create_session(db, project_id)
            job, _ = orchestrator.start_turn(
                db, project, session, text="剪个 vlog"
            )
            turn_id = job.id
            assert llm.called.wait(timeout=5)
            before = service.ensure_document(db, project).document.meta.revision
            orchestrator.cancel(db, project, turn_id)
            llm.release.set()

            deadline = time.time() + 8
            status = None
            while time.time() < deadline:
                with sqlite_factory() as check:
                    from app.agent.models import DirectorJob

                    row = check.get(DirectorJob, turn_id)
                    status = row.status if row is not None else None
                if status == "cancelled":
                    break
                time.sleep(0.05)
            assert status == "cancelled"
            assert service.get_active_draft(project_id) is None
            after = service.ensure_document(db, project).document.meta.revision
            assert after == before
    finally:
        orchestrator.shutdown()

def test_storyboard_total_must_cover_target() -> None:
    with pytest.raises(AgentToolError) as exc:
        _check_storyboard_total(60_000, 27_500, 27_500)
    assert exc.value.code == "AGENT_STORYBOARD_DURATION_MISMATCH"
    assert "60" in exc.value.message

    _check_storyboard_total(6_000, 6_000, 6_000)
    _check_storyboard_total(60_000, 55_000, 65_000)
    with pytest.raises(AgentToolError):
        _check_storyboard_total(55_500, 46_000, 46_000)


def test_requested_duration_parser_prefers_minutes() -> None:
    assert (
        _requested_duration_ms(
            "片段顺序不对。音乐不好听，并且时长只有30s，我要的是一分钟的"
        )
        == 60_000
    )
    assert _requested_duration_ms("剪成30s") == 30_000
    assert _requested_duration_ms("来一个半分钟的版本") == 30_000


def test_new_storyboard_strips_existing_beat_ids() -> None:
    from types import SimpleNamespace

    from app.schemas.editing import BeatInput

    existing = BeatInput(
        id="bt_000000000001",
        order=1,
        purpose="existing",
        duration_target_ms=3000,
        duration_range_ms=[2000, 4000],
    )
    fresh = BeatInput(
        id="bt_000000000002",
        order=2,
        purpose="fresh",
        duration_target_ms=3000,
        duration_range_ms=[2000, 4000],
    )
    document = SimpleNamespace(
        storyboards=[
            SimpleNamespace(beats=[SimpleNamespace(id=existing.id)])
        ]
    )

    _strip_existing_beat_ids([existing, fresh], document)

    assert existing.id is None
    assert fresh.id == "bt_000000000002"
