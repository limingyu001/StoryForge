from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.api.deps import get_asset_catalog
from app.asset_library.catalog import AssetCatalog, CANONICAL_LIBRARY_TYPES
from app.asset_library.index_store import record_asset_usage
from model_gateway.settings_store import ModelSettingsStore, configure_store, reset_store

BASE_URL = "https://example.invalid/api/v1"


@pytest.fixture(autouse=True)
def _reset_store_runtime():
    yield
    reset_store()


def _configure_runtime(tmp_path) -> None:
    store = ModelSettingsStore(tmp_path / "model_settings.json")
    store.write_atomic(
        {
            "asset_library": {
                "base_url": BASE_URL,
                "agent_key": "test-key",
                "sources": {"base_url": "settings", "agent_key": "settings"},
            }
        }
    )
    configure_store(store.path)


def _settings(tmp_path) -> SimpleNamespace:
    _configure_runtime(tmp_path)
    return SimpleNamespace(
        asset_library_cache_dir=tmp_path / "cache",
        asset_library_cache_ttl_seconds=300,
        api_prefix="/api",
        embedding_provider="",
    )


class _Upstream:
    def __init__(self, assets_by_type: dict[str, list[dict]]):
        self.assets_by_type = assets_by_type
        self.index_calls: list[str | None] = []

    def fetch_types(self) -> dict:
        types = [
            {"type": item["type"], "display_name": item["display_name"]}
            for item in CANONICAL_LIBRARY_TYPES
        ]
        return {"types": types}

    def fetch_index(self, asset_type: str | None = None) -> dict:
        self.index_calls.append(asset_type)
        return {"assets": list(self.assets_by_type.get(asset_type or "", []))}


def _asset(asset_id: str, asset_type: str = "bgm", **fields) -> dict:
    item = {
        "id": asset_id,
        "type": asset_type,
        "kind": "file",
        "name": fields.pop("name", asset_id),
        "description": fields.pop("description", ""),
        "tags": fields.pop("tags", []),
        "format": fields.pop("format", "mp3"),
        "size": fields.pop("size", 1024),
        "extra": fields.pop("extra", {"duration": 30}),
    }
    item.update(fields)
    return item


def _setup_catalog(tmp_path, sqlite_factory, assets_by_type, *, settings=None):
    upstream = _Upstream(assets_by_type)
    catalog = AssetCatalog(
        client=upstream,
        settings=settings or _settings(tmp_path),
        session_factory=sqlite_factory,
    )
    return catalog, upstream


def _use_catalog(api_client, catalog):
    from app.main import app

    app.dependency_overrides[get_asset_catalog] = lambda: catalog


def test_types_endpoint_returns_all_eight_types_with_zero_counts(
    tmp_path, sqlite_factory, api_client
) -> None:
    assets = {
        "bgm": [
            _asset("bgm_1", name="Warm Wedding", extra={"duration": 30, "genre": "folk"}),
            _asset("bgm_2", name="Night Monologue", extra={"duration": 60}),
        ],
        "fonts": [_asset("fonts_1", "fonts", format="woff2", extra={"family": "Caveat"})],
    }
    catalog, _ = _setup_catalog(tmp_path, sqlite_factory, assets)
    _use_catalog(api_client, catalog)

    response = api_client.get("/api/asset-library/types")
    assert response.status_code == 200
    payload = response.json()
    types = {item["type"]: item for item in payload["items"]}
    assert set(types) == {entry["type"] for entry in CANONICAL_LIBRARY_TYPES}
    assert len(payload["items"]) == 8
    assert types["bgm"]["asset_count"] == 2
    assert types["fonts"]["asset_count"] == 1
    assert types["sfx"]["asset_count"] == 0
    assert types["overlays"]["asset_count"] == 0
    assert payload["total_assets"] == 3
    assert payload["embedding"]["available"] is False
    assert payload["embedding"]["degraded"] is True
    assert payload["embedding"]["reason"] == "embedding_not_configured"


def test_browse_endpoint_pagination_empty_type_and_imported_flag(
    tmp_path, sqlite_factory, api_client, project_media
) -> None:
    project_id, _ = project_media
    assets = {
        "bgm": [
            _asset("bgm_a", name="Alpha", extra={"duration": 30, "genre": "folk", "license": "CC0"}),
            _asset("bgm_b", name="Beta", extra={"duration": 45, "genre": "cinematic"}),
            _asset("bgm_c", name="Gamma", extra={"duration": 50}),
        ]
    }
    catalog, _ = _setup_catalog(tmp_path, sqlite_factory, assets)
    _use_catalog(api_client, catalog)

    empty = api_client.get("/api/asset-library/browse", params={"type": "sfx"})
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    assert empty.json()["total"] == 0

    first = api_client.get(
        "/api/asset-library/browse",
        params={"type": "bgm", "limit": 2, "project_id": project_id},
    )
    assert first.status_code == 200
    first_payload = first.json()
    assert first_payload["total"] == 3
    assert len(first_payload["items"]) == 2
    assert first_payload["has_more"] is True
    assert first_payload["next_cursor"]
    first_card = first_payload["items"][0]
    assert first_card["id"] == "bgm_a"
    assert first_card["structured"]["genre"] == "folk"
    assert first_card["license"] == "CC0"
    assert first_card["imported"] is False
    assert first_card["preview_url"].endswith("/api/asset-library/assets/bgm_a/content")

    second = api_client.get(
        "/api/asset-library/browse",
        params={
            "type": "bgm",
            "limit": 2,
            "cursor": first_payload["next_cursor"],
            "project_id": project_id,
        },
    )
    assert second.status_code == 200
    second_payload = second.json()
    assert [item["id"] for item in second_payload["items"]] == ["bgm_c"]
    assert second_payload["has_more"] is False

    with sqlite_factory() as db:
        record_asset_usage(
            db,
            library_asset_id="bgm_a",
            project_id=project_id,
            asset_type="bgm",
            now=datetime.now(timezone.utc),
        )
    marked = api_client.get(
        "/api/asset-library/browse",
        params={"type": "bgm", "limit": 10, "project_id": project_id},
    )
    cards = {item["id"]: item for item in marked.json()["items"]}
    assert cards["bgm_a"]["imported"] is True
    assert cards["bgm_b"]["imported"] is False


def test_hybrid_search_endpoint_page_mode_keeps_imported_and_degraded(
    tmp_path, sqlite_factory, api_client, project_media
) -> None:
    project_id, _ = project_media
    assets = {
        "bgm": [
            _asset(
                "bgm_warm_a",
                name="Warm Wedding A",
                description="温暖的婚礼开场背景音乐",
                tags=["婚礼", "温暖"],
                extra={
                    "duration": 90,
                    "genre": "folk",
                    "mood": "warm",
                    "bpm": 96,
                    "license": "CC-BY",
                    "attribution": "Test Author",
                },
            ),
            _asset(
                "bgm_warm_b",
                name="Warm Wedding B",
                description="温暖的婚礼背景音乐",
                tags=["婚礼"],
                extra={"duration": 120, "genre": "folk", "mood": "warm", "bpm": 100},
            ),
            _asset(
                "bgm_night",
                name="Night Monologue",
                description="深夜独白安静的背景音乐",
                tags=["深夜"],
                extra={"duration": 180, "genre": "ambient", "mood": "calm", "bpm": 70},
            ),
        ]
    }
    catalog, _ = _setup_catalog(tmp_path, sqlite_factory, assets)
    _use_catalog(api_client, catalog)

    with sqlite_factory() as db:
        record_asset_usage(
            db,
            library_asset_id="bgm_warm_a",
            project_id=project_id,
            asset_type="bgm",
            now=datetime.now(timezone.utc),
        )

    response = api_client.get(
        "/api/asset-library/search",
        params={
            "intent": "温暖的婚礼开场背景音乐",
            "type": "bgm",
            "project_id": project_id,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["degraded"] is True
    assert payload["degraded_reason"]
    assert payload["has_more"] is False
    assert len(payload["items"]) == 3
    cards = {item["id"]: item for item in payload["items"]}
    # Page mode keeps the current-project imported asset and marks it.
    assert "bgm_warm_a" in cards
    assert cards["bgm_warm_a"]["imported"] is True
    assert cards["bgm_warm_a"]["structured"]["genre"] == "folk"
    assert cards["bgm_warm_a"]["structured"]["bpm"] == 96
    assert cards["bgm_warm_a"]["structured"]["mood"] == "warm"
    assert cards["bgm_warm_a"]["license"] == "CC-BY"
    assert cards["bgm_warm_a"]["attribution"] == "Test Author"
    assert cards["bgm_warm_a"]["recall_reason"]

    filtered = api_client.get(
        "/api/asset-library/search",
        params={
            "intent": "温暖的婚礼开场背景音乐",
            "type": "bgm",
            "genre": "ambient",
        },
    )
    assert filtered.status_code == 200
    assert [item["id"] for item in filtered.json()["items"]] == ["bgm_night"]

    empty = api_client.get(
        "/api/asset-library/search",
        params={
            "intent": "温暖的婚礼开场背景音乐",
            "type": "bgm",
            "genre": "does_not_exist",
        },
    )
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    assert empty.json()["candidate_count"] == 0


def test_refresh_endpoint_reports_embedding_status(
    tmp_path, sqlite_factory, api_client
) -> None:
    catalog, upstream = _setup_catalog(tmp_path, sqlite_factory, {"bgm": [_asset("bgm_1")]})
    _use_catalog(api_client, catalog)

    response = api_client.post("/api/asset-library/refresh")
    assert response.status_code == 200
    payload = response.json()
    assert payload["asset_count"] == 1
    assert payload["stale"] is False
    assert payload["embedding"]["available"] is False
    assert payload["embedding"]["degraded"] is True
    assert upstream.index_calls
