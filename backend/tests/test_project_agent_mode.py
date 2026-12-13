from __future__ import annotations


def test_create_project_with_locked_agent_mode(api_client) -> None:
    response = api_client.post(
        "/api/projects",
        json={
            "name": "精确清单项目",
            "orientation": "landscape",
            "agent_mode": "shot_list",
        },
    )
    assert response.status_code == 201, response.text
    project = response.json()
    assert project["agent_mode"] == "shot_list"

    stored = api_client.get(f"/api/projects/{project['id']}")
    assert stored.status_code == 200
    assert stored.json()["agent_mode"] == "shot_list"


def test_create_project_defaults_to_auto_mode(api_client) -> None:
    response = api_client.post(
        "/api/projects",
        json={"name": "自动模式项目", "orientation": "portrait"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["agent_mode"] is None


def test_create_project_rejects_unknown_agent_mode(api_client) -> None:
    response = api_client.post(
        "/api/projects",
        json={
            "name": "错误模式",
            "orientation": "landscape",
            "agent_mode": "magic",
        },
    )
    assert response.status_code == 422, response.text