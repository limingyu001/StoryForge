from __future__ import annotations

import json
import re
from types import SimpleNamespace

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
        update={"agent_run_inline": True, "agent_editor_stage_steps": 6}
    )
    service = _editing_service(storage, editing_config)
    store = AgentStore()
    orchestrator = TurnOrchestrator(
        settings=settings,
        editing_service=service,
        analysis_service=StubAnalysis(),
        retrieval_service=StubRetrieval(),
        session_factory=sqlite_factory,
        store=store,
        llm_factory=lambda: ScriptedLLM(),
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
        second, duplicate = orchestrator.start_turn(
            db,
            project,
            session,
            text="剪个 vlog",
            client_message_id="same-client-id",
        )
        assert duplicate is True
        assert second.id == first.id