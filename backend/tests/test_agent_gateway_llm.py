"""Director / editor LLM client on top of the unified model gateway.

The agent loops keep their ``LLMClient.chat(model, messages, temperature,
max_tokens, timeout, response_format)`` signature, but the request itself is
sent by ``model_gateway`` (storage/model_settings.json). These tests drive a
real ``Gateway`` with an in-memory ``MockTransport`` and assert the wire body.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from model_gateway import MockTransport
from model_gateway.transport import TransportResponse


def _chat_reply(content: str = '{"action":"done"}', model: str = "qwen3.8-flash") -> dict:
    return {
        "model": model,
        "choices": [
            {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 12, "completion_tokens": 7},
    }


def _settings_payload(
    *,
    director_key: str = "sk-director-test-key-1234",
    editor_key: str = "sk-editor-test-key-5678",
    director_model: str = "qwen3.8-flash",
    editor_model: str = "qwen3.8-max",
) -> dict:
    return {
        "schema_version": 1,
        "purposes": {
            "director": {
                "provider": "dashscope",
                "base_url": "https://dashscope.example/v1",
                "api_key": director_key,
                "model": director_model,
                "params": {"temperature": 0.7, "max_output_tokens": 4096, "timeout_seconds": 120},
            },
            "editor": {
                "provider": "dashscope",
                "base_url": "https://dashscope.example/v1",
                "api_key": editor_key,
                "model": editor_model,
                "params": {"temperature": 0.2, "max_output_tokens": 4096, "timeout_seconds": 120},
            },
        },
    }


@pytest.fixture
def agent_gateway(monkeypatch, tmp_path):
    """Gateway bound to a throwaway settings file and an in-memory transport."""

    from app.core.config import get_settings
    from app.core.model_gateway_runtime import (
        ensure_model_gateway,
        reset_model_gateway_for_tests,
    )
    from model_gateway import reset_gateway, reset_store

    path = tmp_path / "model_settings.json"
    path.write_text(json.dumps(_settings_payload()), encoding="utf-8")
    monkeypatch.setenv("MODEL_SETTINGS_FILE", str(path))
    get_settings.cache_clear()
    reset_model_gateway_for_tests()
    gateway = ensure_model_gateway()

    state = {"reply": lambda payload: _chat_reply(model=payload.get("model", ""))}
    transport = MockTransport(lambda url, headers, payload: state["reply"](payload))
    gateway._transport = transport
    try:
        yield path, gateway, transport, state
    finally:
        # Never leak this temp file into other test modules.
        reset_model_gateway_for_tests()
        reset_store()
        reset_gateway()
        get_settings.cache_clear()


def _write_settings(path, payload: dict, gateway=None) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    # Drop the store's mtime cache so a same-tick rewrite is always re-read.
    if gateway is not None:
        gateway.store.invalidate()


# --- the wire body ---------------------------------------------------------


def test_director_chat_goes_through_gateway(agent_gateway) -> None:
    from app.agent.llm import build_llm_client
    from app.agent.protocol import decision_response_format

    _path, _gateway, transport, _state = agent_gateway
    client = build_llm_client(SimpleNamespace(), purpose="director")

    response = client.chat(
        model="ignored-by-gateway",
        messages=[
            {"role": "system", "content": "你是导演"},
            {"role": "user", "content": "剪个 vlog"},
        ],
        temperature=0.7,
        max_tokens=99999,
        timeout=30.0,
        response_format=decision_response_format(),
    )

    assert response.content == '{"action":"done"}'
    assert response.model == "qwen3.8-flash"
    assert response.tokens_in == 12
    assert response.tokens_out == 7
    assert response.finish_reason == "stop"

    assert len(transport.calls) == 1
    call = transport.calls[0]
    assert call["url"] == "https://dashscope.example/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer sk-director-test-key-1234"
    body = call["payload"]
    # The model comes from storage/model_settings.json, never the caller.
    assert body["model"] == "qwen3.8-flash"
    # max_tokens is clamped to the catalog cap for qwen3.8-flash (8192).
    assert body["max_tokens"] == 8192
    assert body["temperature"] == 0.7
    assert body["enable_thinking"] is False
    assert body["response_format"]["type"] == "json_schema"


def test_editor_purpose_uses_editor_model_and_key(agent_gateway) -> None:
    from app.agent.llm import OpenAICompatibleClient, build_llm_client

    _path, _gateway, transport, _state = agent_gateway
    client = build_llm_client(SimpleNamespace(), purpose="editor")
    assert isinstance(client, OpenAICompatibleClient)

    response = client.chat(
        model="whatever",
        messages=[{"role": "user", "content": "hi"}],
        temperature=0.2,
        max_tokens=512,
        timeout=30.0,
    )

    body = transport.calls[0]["payload"]
    assert body["model"] == "qwen3.8-max"
    assert transport.calls[0]["headers"]["Authorization"] == "Bearer sk-editor-test-key-5678"
    assert response.model == "qwen3.8-max"


def test_json_schema_400_degrades_to_json_object(agent_gateway) -> None:
    from app.agent.llm import build_llm_client

    _path, _gateway, transport, state = agent_gateway
    seen: list[str | None] = []

    def reply(payload):
        fmt = payload.get("response_format") or {}
        seen.append(fmt.get("type"))
        if fmt.get("type") == "json_schema":
            return TransportResponse(
                status_code=400,
                text=json.dumps({"error": "json_schema is not supported"}),
            )
        return TransportResponse(status_code=200, text=json.dumps(_chat_reply()))

    state["reply"] = reply
    client = build_llm_client(SimpleNamespace(), purpose="director")
    response = client.chat(
        model="ignored",
        messages=[{"role": "user", "content": "hi"}],
        temperature=0.7,
        max_tokens=1024,
        timeout=30.0,
    )

    assert response.content == '{"action":"done"}'
    assert seen == ["json_schema", "json_object"]
    # The degraded retry still hit the same endpoint.
    assert all(call["url"].endswith("/chat/completions") for call in transport.calls)


# --- error mapping ---------------------------------------------------------


def test_missing_api_key_raises_agent_config_error(agent_gateway) -> None:
    from app.agent.errors import AgentConfigError
    from app.agent.llm import build_llm_client

    path, gateway, transport, _state = agent_gateway
    _write_settings(path, _settings_payload(director_key=""), gateway)
    client = build_llm_client(SimpleNamespace(), purpose="director")

    with pytest.raises(AgentConfigError) as error:
        client.chat(
            model="ignored",
            messages=[{"role": "user", "content": "hi"}],
            temperature=0.7,
            max_tokens=512,
            timeout=30.0,
        )

    message = error.value.message
    assert error.value.http_status == 503
    assert "导演" in message
    assert "设置 → 模型服务" in message
    # Nothing was sent upstream.
    assert transport.calls == []


def test_ensure_llm_ready_reports_panel_entry(agent_gateway) -> None:
    from app.agent.errors import AgentConfigError
    from app.agent.llm import ensure_agent_llm_ready

    path, gateway, _transport, _state = agent_gateway
    _write_settings(path, {"schema_version": 1, "purposes": {}}, gateway)

    with pytest.raises(AgentConfigError) as error:
        ensure_agent_llm_ready("director", "editor")
    assert error.value.http_status == 503
    assert "导演" in error.value.message
    assert "设置 → 模型服务" in error.value.message


def test_orchestrator_ensure_llm_ready_uses_gateway_not_settings(agent_gateway) -> None:
    from app.agent.errors import AgentConfigError
    from app.agent.orchestrator import TurnOrchestrator

    path, gateway, _transport, _state = agent_gateway
    orchestrator = TurnOrchestrator.__new__(TurnOrchestrator)
    # A deliberately bare settings object: the check must not read retired
    # agent_*_model / resolved_agent_api_key fields.
    orchestrator.settings = SimpleNamespace()
    orchestrator.llm_factory = None

    # Configured file: no error, and the resolved params come from the gateway.
    orchestrator._ensure_llm_ready()
    params = orchestrator._director_llm_params()
    assert params.model == "qwen3.8-flash"
    assert params.temperature == 0.7
    assert params.max_tokens == 4096
    assert params.timeout == 120.0

    # Cleared key: the agent config error surfaces with the panel hint.
    _write_settings(path, _settings_payload(director_key=""), gateway)
    with pytest.raises(AgentConfigError) as error:
        orchestrator._ensure_llm_ready()
    assert "导演" in error.value.message
    assert "设置 → 模型服务" in error.value.message


def test_loop_prompt_budget_comes_from_model_capability(agent_gateway) -> None:
    from app.agent.llm import describe_agent_llm

    _path, gateway, _transport, _state = agent_gateway
    budget = gateway.capabilities("director").input_char_budget()

    # qwen3.8-flash: 131072 context -> floor(0.8 * 131072) * 4 chars.
    params = describe_agent_llm("director", settings=SimpleNamespace())
    assert params.max_input_chars == budget
    assert params.max_input_chars > 160_000

    # The retired Settings.agent_max_input_chars still caps the budget when a
    # caller carries it (取 min).
    clamped = describe_agent_llm(
        "director", settings=SimpleNamespace(agent_max_input_chars=160_000)
    )
    assert clamped.max_input_chars == 160_000


def test_describe_tolerates_unconfigured_gateway(agent_gateway) -> None:
    from app.agent.llm import describe_agent_llm
    from model_gateway import reset_gateway, reset_store

    # Drop the process-wide gateway: introspection must fall back to defaults
    # instead of raising while the loop is being constructed.
    reset_gateway()
    reset_store()
    params = describe_agent_llm("editor", settings=SimpleNamespace())
    assert params.purpose == "editor"
    assert params.model == ""
    assert params.temperature == 0.2
    assert params.max_tokens == 4096
