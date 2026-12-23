from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core import runtime_control
from app.main import app


def test_api_token_protects_all_api_routes(monkeypatch) -> None:
    token = "test-token-1234567890abcdef"
    monkeypatch.setenv("STORYFORGE_API_TOKEN", token)
    client = TestClient(app)

    assert client.get("/api/health").status_code == 401
    assert client.get("/api/health", headers={"X-StoryForge-Token": "wrong"}).status_code == 401
    assert client.get("/api/system/data-dir").status_code == 401
    assert client.get("/api/system/data-dir", headers={"X-StoryForge-Token": "wrong"}).status_code == 401
    ok = client.get("/api/health", headers={"X-StoryForge-Token": token})
    assert ok.status_code == 200 and ok.json()["status"] == "ok"
    data_dir = client.get("/api/system/data-dir", headers={"X-StoryForge-Token": token})
    assert data_dir.status_code == 200

    # Cookie issued by the first page load also works.
    bootstrap = client.get(f"/?token={token}", follow_redirects=False)
    assert bootstrap.status_code == 302
    assert bootstrap.headers["location"] == "/"
    cookie_header = bootstrap.headers.get("set-cookie", "")
    assert "storyforge_token=" in cookie_header
    assert "HttpOnly" in cookie_header
    assert "samesite=strict" in cookie_header.lower()
    assert client.get("/api/health").status_code == 200

    # Static SPA still loads without API token; APIs remain protected.
    assert client.get("/projects/x").status_code in (200, 404)
    client.cookies.clear()
    assert client.get("/api/health", headers={"X-StoryForge-Token": "wrong"}).status_code == 401
    assert client.get("/?token=wrong-token", follow_redirects=False).status_code == 401


def test_api_without_token_env_remains_open(monkeypatch) -> None:
    monkeypatch.delenv("STORYFORGE_API_TOKEN", raising=False)
    client = TestClient(app)
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/system/data-dir").status_code == 200


def test_shutdown_endpoint_requires_callback_and_token(monkeypatch) -> None:
    token = "shutdown-token-abcdef"
    monkeypatch.setenv("STORYFORGE_API_TOKEN", token)
    client = TestClient(app)
    runtime_control.set_shutdown_callback(None)
    try:
        assert client.post("/api/system/shutdown").status_code == 401
        unavailable = client.post(
            "/api/system/shutdown", headers={"X-StoryForge-Token": token}
        )
        assert unavailable.status_code == 503
        called = []
        runtime_control.set_shutdown_callback(lambda: called.append(True))
        response = client.post(
            "/api/system/shutdown", headers={"X-StoryForge-Token": token}
        )
        assert response.status_code == 200
        assert response.json() == {"status": "shutting_down"}
        assert called == [True]
    finally:
        runtime_control.set_shutdown_callback(None)
