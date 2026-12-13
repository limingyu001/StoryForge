from __future__ import annotations

import json
import re

from app.agent.llm import LLMResponse
from app.agent.orchestrator import TurnOrchestrator
from app.agent.store import AgentStore
from app.api.deps import get_agent_store, get_turn_orchestrator
from app.core.config import get_settings
from app.main import app
from app.models import Project
from app.schemas.editing import TransactionOperation


class ApiScriptedLLM:
    def __init__(self) -> None:
        self.editor_calls = 0

    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        system = messages[0]["content"]
        if "导演 agent" in system:
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "emit",
                        "tool": "emit_storyboard",
                        "arguments": {
                            "name": "api storyboard",
                            "target_duration_ms": 6000,
                            "duration_range_ms": [5000, 7000],
                            "beats": [
                                {
                                    "order": 1,
                                    "purpose": "开场",
                                    "duration_target_ms": 3000,
                                    "duration_range_ms": [2000, 4000],
                                },
                                {
                                    "order": 2,
                                    "purpose": "结束",
                                    "duration_target_ms": 3000,
                                    "duration_range_ms": [2000, 4000],
                                },
                            ],
                        },
                    },
                    ensure_ascii=False,
                ),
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
            operations = [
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


class StubAnalysis:
    def get_document_payload(self, db, run_id, kind):
        return None


class StubRetrieval:
    def search(self, *args, **kwargs):
        return []


def _install_orchestrator(api_client, sqlite_factory):
    settings = get_settings().model_copy(
        update={
            "agent_run_inline": True,
            "agent_turn_planner_enabled": False,
            "agent_editor_stage_steps": 6,
            "agent_editor_repair_rounds": 0,
        }
    )
    store = AgentStore()
    orchestrator = TurnOrchestrator(
        settings=settings,
        editing_service=api_client.editing_service,
        analysis_service=StubAnalysis(),
        retrieval_service=StubRetrieval(),
        session_factory=sqlite_factory,
        store=store,
        llm_factory=lambda: ApiScriptedLLM(),
    )
    app.dependency_overrides[get_turn_orchestrator] = lambda: orchestrator
    app.dependency_overrides[get_agent_store] = lambda: store
    return orchestrator


def test_agent_api_session_turn_and_events(
    api_client, sqlite_factory, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    orchestrator = _install_orchestrator(api_client, sqlite_factory)
    try:
        base = f"/api/projects/{project_id}/agent"
        session_response = api_client.post(f"{base}/sessions")
        assert session_response.status_code == 200, session_response.text
        session_id = session_response.json()["session_id"]

        message = api_client.post(
            f"{base}/sessions/{session_id}/messages",
            json={
                "text": "剪个 6 秒 vlog",
                "client_message_id": "api-msg-1",
            },
        )
        assert message.status_code == 202, message.text
        accepted = message.json()
        turn_id = accepted["turn_id"]
        assert accepted["duplicate"] is False
        assert accepted["status"] == "completed"

        duplicate = api_client.post(
            f"{base}/sessions/{session_id}/messages",
            json={
                "text": "剪个 6 秒 vlog",
                "client_message_id": "api-msg-1",
            },
        )
        assert duplicate.status_code == 202
        assert duplicate.json()["turn_id"] == turn_id
        assert duplicate.json()["duplicate"] is True

        turn = api_client.get(f"{base}/turns/{turn_id}")
        assert turn.status_code == 200
        payload = turn.json()
        assert payload["status"] == "completed"
        assert payload["result"]["committed_checkpoints"] == ["first_cut"]

        events = api_client.get(f"{base}/turns/{turn_id}/events")
        assert events.status_code == 200
        names = [item["event"] for item in events.json()["events"]]
        assert "turn.started" in names
        assert "checkpoint.committed" in names
        assert "turn.completed" in names

        # The artifact is discoverable through the events' summary only via
        # the database in this test; the API artifact route accepts its id.
        artifact_id = None
        with sqlite_factory() as db:
            from app.agent.models import DirectorArtifact

            artifact = db.query(DirectorArtifact).one()
            artifact_id = artifact.id
        artifact_response = api_client.get(f"{base}/artifacts/{artifact_id}")
        assert artifact_response.status_code == 200
        assert artifact_response.json()["status"] == "applied"

        # The draft is released after a successful commit.
        session = api_client.get(f"{base}/sessions/{session_id}")
        assert session.json()["active_draft_id"] is None

        with sqlite_factory() as draft_db:
            project = draft_db.get(Project, project_id)
            draft = api_client.editing_service.create_draft(draft_db, project)
            asset = draft.document.assets.items[0]
            mutation = api_client.editing_service.apply_draft_operations(
                project_id,
                draft.draft_id,
                [
                    TransactionOperation(
                        op="add_item",
                        payload={
                            "kind": "clip",
                            "asset_id": asset.id,
                            "source_out_ms": 3000,
                        },
                    )
                ],
            )
            new_item_id = mutation.created_items[0].id
            draft_project = api_client.get(
                f"{base}/drafts/{draft.draft_id}/project"
            )
            assert draft_project.status_code == 200, draft_project.text
            project_payload = draft_project.json()
            assert project_payload["project_id"] == project_id
            sequence_payload = project_payload["sequences"][0]
            video_items = [
                item
                for track in sequence_payload["tracks"]
                if track["type"] == "video"
                for item in track["items"]
            ]
            draft_item = next(
                item for item in video_items if item["id"] == new_item_id
            )
            assert draft_item["source"]["asset_id"] == asset.id
            assert any(
                "AI 草稿" in warning for warning in project_payload["warnings"]
            )
            api_client.editing_service.discard_draft(
                project_id, draft.draft_id
            )

        operations = api_client.get(f"{base}/operations")
        assert operations.status_code == 200
        names = {item["name"] for item in operations.json()["operations"]}
        assert "add_item" in names
        described = api_client.get(f"{base}/operations/add_item")
        assert described.status_code == 200
        assert "asset_id" in described.json()["parameters_schema"]["properties"]
        assert api_client.get(f"{base}/operations/nope").status_code == 404
    finally:
        app.dependency_overrides.pop(get_turn_orchestrator, None)
        app.dependency_overrides.pop(get_agent_store, None)
        orchestrator.shutdown()