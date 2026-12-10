from __future__ import annotations

from types import SimpleNamespace

from app.agents.editor.tools.executor import ToolExecutor
from app.agents.editor.tools.retrieval import make_segment_id, parse_segment_id
from app.asset_library.schemas import LibraryAssetCard, LibrarySearchResult, LibraryTypeInfo
from app.models.analysis import AnalysisChunk
from app.models.project import Project


class FakeRetrievalService:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.calls: list[dict] = []

    def search(self, db, **kwargs):
        self.calls.append(kwargs)
        return [dict(row) for row in self.rows]


class FakeCatalog:
    def __init__(self) -> None:
        self.search_calls: list[dict] = []

    def get_types(self):
        return SimpleNamespace(
            items=[
                LibraryTypeInfo(
                    type="bgm",
                    display_name="背景音乐",
                    supported_kinds=["audio"],
                    asset_count=2,
                )
            ],
            cached_at="2026-01-01T00:00:00Z",
            stale=False,
        )

    def search(self, **kwargs):
        self.search_calls.append(kwargs)
        card = LibraryAssetCard(
            id="bgm_001",
            type="bgm",
            name="深夜咖啡",
            tags=["lofi"],
            duration_ms=180_000,
            preview_url="https://example.invalid/preview",
            content_url="https://example.invalid/content",
        )
        return LibrarySearchResult(
            items=[card],
            total=1,
            page=kwargs.get("page", 1),
            page_size=kwargs.get("page_size", 10),
            cached_at="2026-01-01T00:00:00Z",
            stale=False,
        )


def _executor(db, project, service, *, retrieval=None, catalog=None):
    return ToolExecutor(
        db=db,
        project=project,
        editing_service=service,
        session_id="dsn_retrieval_test",
        retrieval_service=retrieval,
        asset_catalog=catalog,
    )


def _chunk(run_id: str, media_id: str, key: str, **overrides) -> AnalysisChunk:
    data = {
        "run_id": run_id,
        "project_id": "project_" + "a" * 12,
        "media_id": media_id,
        "chunk_key": key,
        "kind": "scene",
        "ref": f"/scenes/{key}",
        "text": f"场景 {key}",
        "text_sha256": "0" * 64,
        "chunk_metadata": {"source_video": "video.mp4", "tags": ["夜市"]},
        "is_active": True,
        "start_ms": 0,
        "end_ms": 1000,
    }
    data.update(overrides)
    return AnalysisChunk(**data)


def _seed_chunks(sqlite_factory, analysis_run, media_id) -> None:
    with sqlite_factory() as db:
        db.add_all(
            [
                _chunk(
                    analysis_run,
                    media_id,
                    "scene_1",
                    start_ms=0,
                    end_ms=1000,
                    text="[00:00.000 - 00:01.000] 夜市开场",
                    chunk_metadata={"source_video": "video.mp4", "tags": ["夜市"]},
                ),
                _chunk(
                    analysis_run,
                    media_id,
                    "uttr_1",
                    kind="utterance",
                    ref="/dimensions/speech/utterances/0",
                    start_ms=1000,
                    end_ms=2500,
                    text="[00:01.000 - 00:02.500] 这是第一句。\n场景：夜市",
                    chunk_metadata={"source_video": "video.mp4", "status": "ok"},
                ),
                _chunk(
                    analysis_run,
                    media_id,
                    "scene_2",
                    start_ms=3000,
                    end_ms=4000,
                    text="[00:03.000 - 00:04.000] 收摊",
                ),
                _chunk(
                    analysis_run,
                    media_id,
                    "inactive",
                    start_ms=5000,
                    end_ms=6000,
                    is_active=False,
                ),
            ]
        )
        db.commit()


def test_new_retrieval_tools_are_registered(
    sqlite_factory, project_media, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        executor = _executor(db, db.get(Project, project_id), editing_service)
        names = {spec["name"] for spec in executor.schemas()}
        assert {
            "search_material",
            "search_transcripts",
            "list_media_segments",
            "read_material_segment",
            "list_assets",
            "search_library_assets",
        } <= names


def test_list_and_read_media_segments(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    _seed_chunks(sqlite_factory, analysis_run, media_id)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)

        listed = executor.execute("list_media_segments", {"media_id": media_id})
        assert listed["ok"] is True, listed
        result = listed["result"]
        assert result["total"] == 3  # inactive chunk excluded
        kinds = [item["kind"] for item in result["segments"]]
        assert kinds == ["scene", "utterance", "scene"]
        assert result["segments"][0]["asset_id"]
        assert result["segments"][1]["transcript"] == "这是第一句。"
        assert result["segments"][0]["has_audio"] is True

        windowed = executor.execute(
            "list_media_segments",
            {
                "media_id": media_id,
                "start_ms": 1200,
                "end_ms": 2600,
            },
        )["result"]
        assert windowed["total"] == 1
        assert windowed["segments"][0]["start_ms"] == 1000

        paged = executor.execute(
            "list_media_segments",
            {"media_id": media_id, "offset": 1, "limit": 1},
        )["result"]
        assert paged["total"] == 3
        assert len(paged["segments"]) == 1

        segment_id = result["segments"][0]["segment_id"]
        assert parse_segment_id(segment_id) == (analysis_run, "scene_1")
        full = executor.execute(
            "read_material_segment", {"segment_id": segment_id}
        )
        assert full["ok"] is True, full
        assert full["result"]["description"] == "[00:00.000 - 00:01.000] 夜市开场"
        assert full["result"]["metadata"]["media_file_name"] == "video.mp4"

        bad = executor.execute(
            "read_material_segment", {"segment_id": "nope"}
        )
        assert bad["ok"] is False
        assert bad["error"]["code"] == "VALIDATION_FAILED"

        missing = executor.execute(
            "read_material_segment",
            {"segment_id": make_segment_id(analysis_run, "does_not_exist")},
        )
        assert missing["ok"] is False
        assert missing["error"]["code"] == "VALIDATION_FAILED"


def test_search_material_uses_retrieval_and_maps_segments(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    rows = [
        {
            "run_id": analysis_run,
            "media_id": media_id,
            "media_file_name": "video.mp4",
            "kind": "scene",
            "ref": "/scenes/0",
            "chunk_key": "scene_1",
            "entity_id": "scene_0001",
            "scene_id": "scene_0001",
            "span": {"start_ms": 0, "end_ms": 2000},
            "score": 0.93,
            "text": "夜市开场",
            "metadata": {"source_video": "video.mp4", "file": "secret.mp4", "tags": ["夜市"]},
        }
    ]
    retrieval = FakeRetrievalService(rows)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service, retrieval=retrieval)
        response = executor.execute(
            "search_material",
            {
                "query": "夜市",
                "media_id": media_id,
                "kinds": ["scene"],
                "time_range_ms": [0, 5000],
                "top_k": 5,
            },
        )
        assert response["ok"] is True, response
        result = response["result"]
        assert result["configured"] is True
        assert result["total"] == 1
        segment = result["segments"][0]
        assert segment["segment_id"] == make_segment_id(analysis_run, "scene_1")
        assert segment["score"] == 0.93
        assert segment["tags"] == ["夜市"]
        assert segment["entities"] == ["scene_0001"]
        assert "file" not in segment["metadata"]
        assert retrieval.calls[0]["start_ms"] == 0
        assert retrieval.calls[0]["end_ms"] == 5000
        assert retrieval.calls[0]["kinds"] == ["scene"]

    named = None
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        named = executor.execute("search_material", {"query": "夜市"})
        assert named["ok"] is True
        assert named["result"]["configured"] is False
        assert named["result"]["segments"] == []


def test_search_transcripts_filters_utterances(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    rows = [
        {
            "run_id": analysis_run,
            "media_id": media_id,
            "kind": "utterance",
            "ref": "/dimensions/speech/utterances/0",
            "chunk_key": "uttr_1",
            "span": {"start_ms": 1000, "end_ms": 2500},
            "score": 0.8,
            "text": "[00:01.000 - 00:02.500] 今天收了。",
            "metadata": {},
        },
        {
            "run_id": analysis_run,
            "media_id": media_id,
            "kind": "scene",
            "ref": "/scenes/0",
            "chunk_key": "scene_1",
            "span": {"start_ms": 0, "end_ms": 1000},
            "score": 0.7,
            "text": "夜市",
            "metadata": {},
        },
    ]
    retrieval = FakeRetrievalService(rows)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service, retrieval=retrieval)
        response = executor.execute(
            "search_transcripts", {"query": "收摊"}
        )
        assert response["ok"] is True, response
        result = response["result"]
        assert result["total"] == 1
        assert result["segments"][0]["kind"] == "utterance"
        assert result["segments"][0]["transcript"] == "今天收了。"
        assert retrieval.calls[0]["kinds"] == ["utterance"]


def test_list_assets_and_library_search(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    catalog = FakeCatalog()
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service, catalog=catalog)

        assets = executor.execute("list_assets", {"include_library": True})
        assert assets["ok"] is True, assets
        result = assets["result"]
        assert result["total"] == 1
        assert result["assets"][0]["media_id"] == media_id
        assert result["assets"][0]["duration_ms"] == 60000
        assert result["library"]["configured"] is True
        assert result["library"]["types"][0]["type"] == "bgm"

        cards = executor.execute(
            "search_library_assets", {"query": "深夜", "asset_type": "bgm"}
        )
        assert cards["ok"] is True, cards
        assert cards["result"]["configured"] is True
        assert cards["result"]["items"][0]["id"] == "bgm_001"
        assert cards["result"]["total"] == 1
        assert catalog.search_calls[0]["q"] == "深夜"

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        cards = executor.execute("search_library_assets", {"query": "深夜"})
        assert cards["ok"] is True
        assert cards["result"]["configured"] is False
        assert cards["result"]["items"] == []