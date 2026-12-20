from __future__ import annotations

from app.models.analysis import AnalysisDocument


def test_project_response_includes_active_analysis_brief(
    api_client, sqlite_factory, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        db.add(
            AnalysisDocument(
                run_id=analysis_run,
                kind="overall",
                payload={
                    "overall": {
                        "title": "食堂自拍：最后一个假期",
                        "one_line_summary": "两名学生在食堂聊假期与毕业。",
                        "content_type": "Vlog/校园日常",
                        "keywords": ["食堂自拍", "清明假期"],
                        "tone": ["轻松", "俏皮"],
                    },
                    "stats": {
                        "scene_count": 5,
                        "key_moment_count": 5,
                        "audio_event_count": 14,
                    },
                },
            )
        )
        db.commit()

    detail = api_client.get(f"/api/projects/{project_id}")
    assert detail.status_code == 200, detail.text
    brief = detail.json()["analysis"]
    assert brief == {
        "title": "食堂自拍：最后一个假期",
        "one_line_summary": "两名学生在食堂聊假期与毕业。",
        "content_type": "Vlog/校园日常",
        "keywords": ["食堂自拍", "清明假期"],
        "tone": ["轻松", "俏皮"],
        "scene_count": 5,
        "key_moment_count": 5,
        "audio_event_count": 14,
        "analyzed_media_count": 1,
    }

    listed = api_client.get("/api/projects")
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["analysis"] == brief


def test_new_project_has_no_analysis_brief(api_client) -> None:
    response = api_client.post(
        "/api/projects",
        json={"name": "尚无分析的项目", "orientation": "landscape"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["analysis"] is None
