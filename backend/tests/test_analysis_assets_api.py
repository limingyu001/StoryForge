from __future__ import annotations

from sqlalchemy import select

from app.models.analysis import AnalysisDocument

OVERALL = {
    "overall": {
        "title": "海边清晨",
        "one_line_summary": "清晨海面，远处有人散步。",
        "content_type": "风景/生活",
        "tone": ["安静", "清新"],
        "keywords": ["海", "日出", "空镜"],
    },
    "scenes": [
        {
            "scene_id": "scene_0001",
            "narrative_role": "hook",
            "span": {"start_ms": 0, "end_ms": 16000},
            "summary": "清晨海边，远处有人散步。",
            "tags": ["海边", "空镜"],
            "usable_ranges": [
                {"start_ms": 0, "end_ms": 10000},
                {"start_ms": 9000, "end_ms": 16000},
            ],
        }
    ],
    "key_moments": [
        {
            "moment_id": "moment_0001",
            "span": {"start_ms": 4000, "end_ms": 6000},
            "title": "海浪特写",
            "reason": "适合做开场",
        }
    ],
    "stats": {
        "scene_count": 1,
        "utterance_count": 2,
        "key_moment_count": 1,
        "audio_event_count": 1,
    },
}

DETAIL = {
    "meta": {"duration_ms": 20000},
    "scenes": [
        {
            "scene_id": "scene_0001",
            "span": {"start_ms": 0, "end_ms": 16000},
            "summary": "清晨海边，远处有人散步。",
            "narrative_role": "hook",
            "tags": ["海边", "空镜"],
            "usable_ranges": [
                {"start_ms": 0, "end_ms": 10000},
                {"start_ms": 9000, "end_ms": 16000},
            ],
            "file": "must-not-leak.jpg",
        }
    ],
    "key_moments": [
        {
            "moment_id": "moment_0001",
            "span": {"start_ms": 4000, "end_ms": 6000},
            "title": "海浪特写",
            "reason": "适合做开场",
        }
    ],
    "dimensions": {
        "speech": {
            "utterances": [
                {
                    "utterance_id": "uttr_0001",
                    "span": {"start_ms": 4100, "end_ms": 5000},
                    "text": "海浪声",
                    "file": "must-not-leak.wav",
                },
                {
                    "utterance_id": "uttr_0002",
                    "span": {"start_ms": 8000, "end_ms": 9000},
                    "text": "远处的人声",
                },
            ]
        },
        "audio": {
            "events": [
                {
                    "event_id": "event_0001",
                    "span": {"start_ms": 4200, "end_ms": 5200},
                    "label": "waves",
                    "clip_file": "must-not-leak.wav",
                }
            ]
        },
        "visual": {
            "segments": [
                {
                    "segment_id": "scene_0001",
                    "span": {"start_ms": 0, "end_ms": 16000},
                    "frames": [
                        {
                            "timestamp_ms": 4000,
                            "description": "四秒画面",
                            "reason": "anchor",
                        },
                        {
                            "timestamp_ms": 5000,
                            "description": "五秒画面",
                            "reason": "change",
                        },
                        {
                            "timestamp_ms": 6000,
                            "description": "六秒画面",
                            "reason": "anchor",
                        },
                    ],
                }
            ],
            "changes": [
                {
                    "change_id": "change_0001",
                    "span": {"start_ms": 4500, "end_ms": 5500},
                    "description": "画面变化",
                }
            ],
        },
    },
}


def _seed(api_client, sqlite_factory, project_id, analysis_run, analysis_detail):
    with sqlite_factory() as db:
        detail = db.scalar(
            select(AnalysisDocument).where(
                AnalysisDocument.run_id == analysis_run,
                AnalysisDocument.kind == "detail",
            )
        )
        assert detail is not None
        detail.payload = DETAIL
        db.add(
            AnalysisDocument(
                run_id=analysis_run, kind="overall", payload=OVERALL
            )
        )
        db.commit()
    full = api_client.get(f"/api/projects/{project_id}/editing")
    assert full.status_code == 200, full.text
    return full.json()["assets"][0]["id"]


def test_asset_cards(
    api_client, sqlite_factory, project_media, analysis_run, analysis_detail
) -> None:
    project_id, _ = project_media
    asset_id = _seed(
        api_client, sqlite_factory, project_id, analysis_run, analysis_detail
    )
    response = api_client.get(
        f"/api/projects/{project_id}/assets/cards"
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["omitted"] == 0
    card = payload["cards"][0]
    assert card["asset_id"] == asset_id
    assert card["analysis_status"] == "ready"
    assert card["title"] == "海边清晨"
    assert card["one_line"].startswith("清晨海面")
    assert card["tone"] == ["安静", "清新"]
    assert card["structure"][0]["role"] == "hook"
    assert card["structure"][0]["span"] == {"start_ms": 0, "end_ms": 16000}
    assert card["highlights"][0]["title"] == "海浪特写"
    assert card["stats"]["scene_count"] == 1

    filtered = api_client.get(
        f"/api/projects/{project_id}/assets/cards",
        params={"ids": asset_id, "max_chars": 5},
    )
    assert filtered.status_code == 200, filtered.text
    assert filtered.json()["cards"][0]["one_line"].endswith("…")

    missing = api_client.get(
        f"/api/projects/{project_id}/assets/cards",
        params={"ids": "ast_" + "f" * 12},
    )
    assert missing.status_code == 404


def test_analysis_window_slice_and_caps(
    api_client, sqlite_factory, project_media, analysis_run, analysis_detail
) -> None:
    project_id, _ = project_media
    asset_id = _seed(
        api_client, sqlite_factory, project_id, analysis_run, analysis_detail
    )
    response = api_client.get(
        f"/api/projects/{project_id}/assets/{asset_id}/analysis-window",
        params={
            "start_ms": 4000,
            "end_ms": 6000,
            "max_frames": 1,
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["window"] == {"start_ms": 4000, "end_ms": 6000}
    assert len(payload["scenes"]) == 1
    assert payload["scenes"][0]["ref"] == "/scenes/0"
    assert len(payload["moments"]) == 1
    assert [item["utterance_id"] for item in payload["utterances"]] == [
        "uttr_0001"
    ]
    assert [item["event_id"] for item in payload["audio_events"]] == [
        "event_0001"
    ]
    assert [item["timestamp_ms"] for item in payload["frames"]] == [4000]
    assert payload["truncated"] is True
    assert payload["usable_ranges"] == [{"start_ms": 0, "end_ms": 16000}]
    assert payload["changes"][0]["change_id"] == "change_0001"
    serialized = response.text
    assert "must-not-leak" not in serialized

    only_scenes = api_client.get(
        f"/api/projects/{project_id}/assets/{asset_id}/analysis-window",
        params={"start_ms": 0, "end_ms": 20000, "kinds": "scene"},
    )
    assert only_scenes.status_code == 200, only_scenes.text
    payload = only_scenes.json()
    assert payload["scenes"]
    assert payload["moments"] == []
    assert payload["utterances"] == []
    assert payload["frames"] == []


def test_analysis_window_rejects_bad_range(
    api_client, sqlite_factory, project_media, analysis_run, analysis_detail
) -> None:
    project_id, _ = project_media
    asset_id = _seed(
        api_client, sqlite_factory, project_id, analysis_run, analysis_detail
    )
    response = api_client.get(
        f"/api/projects/{project_id}/assets/{asset_id}/analysis-window",
        params={"start_ms": 6000, "end_ms": 6000},
    )
    assert response.status_code == 422