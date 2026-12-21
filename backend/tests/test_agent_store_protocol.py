from __future__ import annotations

import pytest

from app.agent.errors import AgentProtocolError
from app.agent.llm import GatewayLLMClient
from app.agent.operation_registry import operation_registry
from app.agent.protocol import decision_response_format, parse_decision
from app.agent.store import AgentStore
from app.models import Project


def test_decision_protocol_accepts_documented_shapes() -> None:
    tool = parse_decision(
        '{"action":"tool","tool":"read_window","arguments":{"start_ms":0}}'
    )
    assert tool.action == "tool"
    assert tool.tool == "read_window"
    assert tool.arguments == {"start_ms": 0}

    emit = parse_decision(
        "```json\n"
        '{"action":"emit","tool":"emit_storyboard","arguments":{"beats":[]}}'
        "\n```"
    )
    assert emit.action == "emit"

    report = parse_decision(
        '{"action":"report","report":{"stage":"first_cut","summary":"done"}}'
    )
    assert report.report is not None
    assert report.report["stage"] == "first_cut"

    ask = parse_decision('{"action":"ask","question":"要几分钟？"}')
    assert ask.question is not None
    assert ask.question["text"] == "要几分钟？"

    bare = parse_decision('{"tool":"get_project_brief","args":{}}')
    assert bare.action == "tool"
    assert bare.tool == "get_project_brief"


def test_decision_response_format_requires_an_action() -> None:
    response_format = decision_response_format()
    assert response_format["type"] == "json_schema"
    schema = response_format["json_schema"]["schema"]
    assert schema["required"] == ["action"]
    assert set(schema["properties"]["action"]["enum"]) == {
        "tool",
        "emit",
        "ask",
        "report",
        "done",
    }


class _StubGateway:
    """Gateway double: ``chat`` returns a ChatResult-shaped object."""

    def __init__(self, result):
        self.result = result
        self.calls: list[dict] = []

    def chat(self, purpose, **kwargs):
        self.calls.append({"purpose": purpose, **kwargs})
        return self.result


def test_llm_response_exposes_finish_reason() -> None:
    from types import SimpleNamespace

    result = SimpleNamespace(
        content='{"action":"done"}',
        model="qwen-test",
        tokens_in=10,
        tokens_out=20,
        finish_reason="length",
        raw={"model": "qwen-test"},
        clamped=[],
        meta=None,
    )
    gateway = _StubGateway(result)
    client = GatewayLLMClient("director", gateway=gateway)
    response = client.chat(
        model="ignored-model",
        messages=[{"role": "user", "content": "hi"}],
        temperature=0.2,
        max_tokens=100,
        timeout=30.0,
    )
    assert response.finish_reason == "length"
    assert response.tokens_in == 10
    assert response.tokens_out == 20
    assert response.model == "qwen-test"
    # The bound purpose drives the gateway; the caller's model is ignored.
    assert gateway.calls[0]["purpose"] == "director"
    assert "model" not in gateway.calls[0]


def test_decision_protocol_rejects_invalid_output() -> None:
    with pytest.raises(AgentProtocolError):
        parse_decision("just some prose")
    with pytest.raises(AgentProtocolError):
        parse_decision('{"action":"dance"}')


def test_operation_registry_covers_transaction_ops() -> None:
    names = {spec.name for spec in operation_registry.list()}
    assert {
        "add_item",
        "update_item",
        "delete_item",
        "split_item",
        "add_track",
        "add_transition",
        "add_text",
        "audio_edit",
    }.issubset(names)
    spec = operation_registry.get("add_item")
    assert spec is not None
    assert "asset_id" in spec.describe()["parameters_schema"]["properties"]


def test_agent_store_session_message_and_events(db_session) -> None:
    db_session.add(Project(id="project_" + "f" * 12, name="agent"))
    db_session.commit()
    store = AgentStore()
    session = store.get_or_create_session(db_session, "project_" + "f" * 12)
    assert session.status == "active"
    # A session exists before its first turn. An empty-string placeholder
    # violates the historic FK on Postgres, so it must be NULL.
    assert session.plan_job_id is None

    message = store.add_message(
        db_session,
        session_id=session.id,
        role="user",
        text="剪个 vlog",
        structured={"turn_id": "turn_x"},
        client_message_id="client-1",
    )
    assert message.id.startswith("dms_")
    found = store.find_message_by_client_id(
        db_session, session.id, "client-1"
    )
    assert found is not None

    job = store.create_job(
        db_session,
        project_id=session.project_id,
        session_id=session.id,
        input_payload={"text": "hi"},
        model="test",
        prompt_version="v1",
        stage="first_cut",
    )
    first = store.append_event(
        db_session, job_id=job.id, event="turn.started", payload={"a": 1}
    )
    second = store.append_event(
        db_session, job_id=job.id, event="director.tool", payload={"b": 2}
    )
    assert first.seq == 1
    assert second.seq == 2
    rows = store.list_events(db_session, job.id, since_seq=1)
    assert [row.seq for row in rows] == [2]
    assert store.event_read(rows[0])["payload"] == {"b": 2}

    artifact = store.create_artifact(
        db_session,
        session_id=session.id,
        project_id=session.project_id,
        kind="storyboard_beats",
        status="issued",
        payload={"storyboard": {"id": "sbd_" + "1" * 12}},
        human_summary="测试",
    )
    assert artifact.id.startswith("art_")
    store.update_artifact(
        db_session,
        artifact,
        status="applied",
        report={"ok": True},
        applied=True,
    )
    assert store.artifact_read(artifact)["status"] == "applied"

def test_recover_interrupted_turns_closes_running_jobs(db_session) -> None:
    db_session.add(Project(id="project_" + "e" * 12, name="recover"))
    db_session.commit()
    store = AgentStore()
    session = store.get_or_create_session(db_session, "project_" + "e" * 12)
    job = store.create_job(
        db_session,
        project_id=session.project_id,
        session_id=session.id,
        input_payload={"text": "剪个 vlog"},
        model="test",
        prompt_version="v1",
        stage="fine_cut",
    )
    store.update_job(db_session, job, status="running")
    store.append_event(
        db_session,
        job_id=job.id,
        event="checkpoint.committed",
        payload={"stage": "first_cut", "revision": 3},
    )
    store.update_session_state(
        db_session,
        session,
        active_draft_id="drf_lost",
        current_turn_id=job.id,
    )

    recovered = store.recover_interrupted(db_session)
    assert recovered == [job.id]
    db_session.refresh(job)
    assert job.status == "partial"
    assert job.error_code == "AGENT_TURN_INTERRUPTED"
    db_session.refresh(session)
    assert session.active_draft_id is None
    assert session.current_turn_id is None
    events = [event.event for event in store.list_events(db_session, job.id)]
    assert "turn.interrupted" in events
