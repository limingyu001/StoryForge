from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.agent.editor_tools import build_editor_toolbox
from app.asset_library.catalog import AssetCatalog
from app.asset_library.index_store import record_asset_usage, resolve_embedding_runtime
from app.asset_library.retrieval import build_summary
from app.models.asset_library import LibraryAsset, LibraryAssetUsage
from model_gateway.settings_store import ModelSettingsStore, configure_store, reset_store

BASE_URL = "https://example.invalid/api/v1"


def _configure_runtime(tmp_path) -> None:
    store = ModelSettingsStore(tmp_path / "model_settings.json")
    store.write_atomic(
        {
            "asset_library": {
                "base_url": BASE_URL,
                "agent_key": "test-key",
                "sources": {"base_url": "settings", "agent_key": "settings"},
                "migrated_at": "2026-01-01T00:00:00+00:00",
                "updated_at": "2026-01-01T00:00:00+00:00",
            }
        }
    )
    configure_store(store.path)


def _settings(tmp_path, *, ttl: int = 300, fake_embedding: dict | None = None) -> SimpleNamespace:
    _configure_runtime(tmp_path)
    payload = {
        "asset_library_cache_dir": tmp_path / "cache",
        "asset_library_cache_ttl_seconds": ttl,
        "api_prefix": "/api",
        "embedding_provider": "fake" if fake_embedding else "",
    }
    if fake_embedding:
        payload.update(
            embedding_model=fake_embedding["model"],
            embedding_dim=fake_embedding["dim"],
            embedding_batch_size=4,
        )
    return SimpleNamespace(**payload)


def _asset(asset_id: str, asset_type: str = "bgm", **fields) -> dict:
    item = {
        "id": asset_id,
        "type": asset_type,
        "kind": "file",
        "name": fields.pop("name", asset_id),
        "description": fields.pop("description", ""),
        "tags": fields.pop("tags", []),
        "format": fields.pop("format", "mp3"),
        "extra": fields.pop("extra", {"duration": 120}),
    }
    item.update(fields)
    return item


class _Upstream:
    def __init__(self, types: list[str], assets_by_type: dict[str, list[dict]]):
        self.types = types
        self.assets_by_type = assets_by_type
        self.types_calls = 0
        self.index_calls: list[str | None] = []

    def fetch_types(self) -> dict:
        self.types_calls += 1
        return {
            "types": [
                {"type": name, "display_name": name, "supported_kinds": ["file"]}
                for name in self.types
            ]
        }

    def fetch_index(self, asset_type: str | None = None) -> dict:
        self.index_calls.append(asset_type)
        if asset_type is None:
            assets = [item for values in self.assets_by_type.values() for item in values]
        else:
            assets = list(self.assets_by_type.get(asset_type, []))
        return {"assets": assets, "generated_at": "2026-12-20T00:00:00Z"}


@pytest.fixture(autouse=True)
def _reset_store_runtime():
    yield
    reset_store()


def test_sync_fetches_per_type_ttl_and_diff(tmp_path, sqlite_factory) -> None:
    settings = _settings(tmp_path)
    upstream = _Upstream(
        ["bgm", "fonts", "art_text"],
        {
            "bgm": [_asset("bgm_1", extra={"duration": 10, "genre": "folk"}), _asset("bgm_2")],
            "fonts": [_asset("fonts_1", "fonts", extra={"family": "Caveat"})],
            "art_text": [_asset("art_1", "art_text")],
        },
    )
    catalog = AssetCatalog(client=upstream, settings=settings, session_factory=sqlite_factory)

    assert catalog.search(asset_type="bgm").total == 2
    assert upstream.types_calls == 1
    assert sorted(upstream.index_calls) == ["art_text", "bgm", "fonts"]
    assert catalog.store.asset_counts_by_type() == {"bgm": 2, "fonts": 1, "art_text": 1}

    # TTL: searches inside the window must not hit the upstream again.
    calls_before = list(upstream.index_calls)
    assert catalog.search(asset_type="bgm").total == 2
    assert catalog.search_hybrid(intent="folk", asset_type="bgm")["items"]
    assert upstream.index_calls == calls_before
    assert upstream.types_calls == 1

    catalog.search(refresh=True)
    assert len(upstream.index_calls) == len(calls_before) + 3

    store = catalog.store
    base_payload = {
        "bgm": {"assets": [_asset("bgm_1", extra={"duration": 10, "genre": "folk"}), _asset("bgm_2")]},
        "fonts": {"assets": [_asset("fonts_1", "fonts", extra={"family": "Caveat"})]},
    }
    stats = store.sync_payload(
        assets_by_type=base_payload,
        types_payload={"types": [{"type": "bgm", "display_name": "bgm"}]},
        base_url=BASE_URL,
        with_embeddings=False,
    )
    assert stats["added"] == 0
    assert stats["updated"] == 0
    assert stats["deleted"] == 1  # art_text removed
    assert stats["unchanged"] == 3

    with sqlite_factory() as db:
        before = db.get(LibraryAsset, "bgm_2")
        hash_before = before.content_hash
        updated_at_before = before.updated_at

    # Unknown fields are ignored by parsing but still participate in the hash.
    changed = _asset("bgm_2", future_field={"nested": 1})
    stats2 = store.sync_payload(
        assets_by_type={
            "bgm": {"assets": [_asset("bgm_1", extra={"duration": 10, "genre": "folk"}), changed]},
            "fonts": {"assets": [_asset("fonts_1", "fonts", extra={"family": "Caveat"})]},
        },
        types_payload={"types": [{"type": "bgm", "display_name": "bgm"}]},
        base_url=BASE_URL,
        with_embeddings=False,
    )
    assert stats2["updated"] == 1
    assert stats2["unchanged"] == 2
    with sqlite_factory() as db:
        row = db.get(LibraryAsset, "bgm_2")
        assert row.content_hash != hash_before
        assert "future_field" in row.raw_json
        assert row.updated_at >= updated_at_before

    # Malformed entries are ignored without failing the sync.
    stats3 = store.sync_payload(
        assets_by_type={
            "bgm": {
                "assets": [
                    {"type": "bgm", "name": "missing id"},
                    "not-a-dict",
                    _asset("bgm_1", extra={"duration": 10, "genre": "folk"}),
                ]
            }
        },
        types_payload={"types": [{"type": "bgm", "display_name": "bgm"}]},
        base_url=BASE_URL,
        with_embeddings=False,
    )
    assert stats3["total"] == 1
    assert stats3["deleted"] == 2  # bgm_2 + fonts_1


def test_embedding_cache_invalidates_on_model_change_and_degrades(tmp_path, sqlite_factory) -> None:
    assets = {
        "bgm": [
            _asset("bgm_a", name="Warm Wedding", description="温暖婚礼", tags=["婚礼"], extra={"duration": 30, "genre": "folk"}),
            _asset("bgm_b", name="Folk Dance", description="舞蹈", tags=["舞蹈"], extra={"duration": 40}),
        ]
    }
    settings_old = _settings(tmp_path, fake_embedding={"model": "embed-v1", "dim": 8})
    upstream = _Upstream(["bgm"], assets)
    catalog = AssetCatalog(client=upstream, settings=settings_old, session_factory=sqlite_factory)
    catalog.search(asset_type="bgm")
    sig_old = resolve_embedding_runtime(settings_old).signature
    assert catalog.store.vector_count(sig_old) == 2

    unchanged = catalog.store.sync_payload(
        assets_by_type={"bgm": {"assets": assets["bgm"]}},
        types_payload={"types": [{"type": "bgm", "display_name": "bgm"}]},
        base_url=BASE_URL,
        with_embeddings=True,
    )
    assert unchanged["embedded"] == 0

    settings_new = _settings(tmp_path, fake_embedding={"model": "embed-v2", "dim": 8})
    sig_new = resolve_embedding_runtime(settings_new).signature
    assert sig_new != sig_old
    catalog_new = AssetCatalog(client=upstream, settings=settings_new, session_factory=sqlite_factory)
    result = catalog_new.search_hybrid(intent="婚礼 Warm Wedding", asset_type="bgm")
    assert result["degraded"] is False
    assert result["items"]
    assert catalog_new.store.vector_count(sig_new) == 2
    assert catalog_new.store.vector_count(sig_old) == 0

    # No embedding key / not configured: search must still work via keyword + filters.
    degraded_settings = _settings(tmp_path)
    catalog_degraded = AssetCatalog(client=upstream, settings=degraded_settings, session_factory=sqlite_factory)
    degraded = catalog_degraded.search_hybrid(intent="婚礼", asset_type="bgm")
    assert degraded["degraded"] is True
    assert degraded["degraded_reason"]
    assert degraded["items"]
    assert "结构化" in degraded["items"][0]["recall_reason"] or degraded["items"][0]["recall_reason"]


def _hybrid_catalog(tmp_path, sqlite_factory, assets: list[dict]):
    upstream = _Upstream(["bgm"], {"bgm": assets})
    catalog = AssetCatalog(
        client=upstream,
        settings=_settings(tmp_path),
        session_factory=sqlite_factory,
    )
    catalog.search(asset_type="bgm")
    return catalog


def test_hybrid_top6_cursor_and_card_fields(tmp_path, sqlite_factory) -> None:
    assets = [
        _asset(
            f"bgm_{index:02d}",
            name=f"Wedding Track {index}",
            description="温暖的婚礼背景音乐" + ("，适合剪映开场，手风琴贯穿全曲。" if index == 0 else ""),
            tags=["婚礼", "温暖", "开心", "轻快", "纯音乐", "背景", "推荐", "热门", "额外标签"],
            extra={"duration": 120 + index, "genre": f"g{index % 5}", "mood": "warm, happy", "bpm": 90 + index},
        )
        for index in range(10)
    ]
    # long description on one asset so the summary must jump to the keyword hit
    assets[3]["description"] = ("开场铺垫很长。" * 60) + "高潮部分使用手风琴和轻快鼓点。" + ("结尾补充描述。" * 30)
    catalog = _hybrid_catalog(tmp_path, sqlite_factory, assets)
    fixed_now = datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc)

    first = catalog.search_hybrid(intent="温暖婚礼背景音乐", asset_type="bgm", project_id="project_a", now=fixed_now)
    assert len(first["items"]) == 6
    assert first["has_more"] is True
    assert first["next_cursor"]
    card = first["items"][0]
    assert set(card) == {
        "library_asset_id",
        "type",
        "name",
        "description",
        "tags",
        "duration_ms",
        "structured",
        "recall_reason",
    }
    assert len(card["tags"]) <= 8
    assert card["duration_ms"] == 120000 + int(card["library_asset_id"].split("_")[1]) * 1000
    assert card["structured"]["genre"]
    assert card["structured"]["bpm"]
    assert card["structured"]["mood"]
    assert card["structured"]["duration_ms"] == card["duration_ms"]
    assert card["recall_reason"]

    second = catalog.search_hybrid(
        intent="温暖婚礼背景音乐",
        asset_type="bgm",
        project_id="project_a",
        cursor=first["next_cursor"],
        now=fixed_now,
    )
    assert len(second["items"]) == 4
    assert second["has_more"] is False
    assert second["next_cursor"] is None
    ids = [item["library_asset_id"] for item in first["items"] + second["items"]]
    assert len(ids) == len(set(ids)) == 10

    with pytest.raises(ValueError):
        catalog.search_hybrid(
            intent="温暖婚礼背景音乐",
            asset_type="bgm",
            project_id="project_a",
            cursor=first["next_cursor"],
            now=fixed_now + timedelta(days=1),
        )

    long_summary = build_summary(assets[3]["description"], "手风琴 轻快")
    assert "手风琴" in long_summary
    assert long_summary.startswith("…")
    assert len(long_summary) <= 125


def test_hard_filters_exclude_missing_fields_and_empty_hint(tmp_path, sqlite_factory) -> None:
    assets = [
        _asset("bgm_romantic", name="Romantic Piano", description="温暖婚礼", tags=["婚礼"], extra={"duration": 120, "genre": "romantic", "mood": "warm, happy", "bpm": 90}),
        _asset("bgm_partial", name="Party Beat", description="温暖婚礼", tags=["婚礼"], extra={"duration": 60, "bpm": 130}),
        _asset("bgm_folk", name="Folk Dance", description="温暖婚礼", tags=["婚礼"], extra={"duration": 200, "genre": "folk", "mood": "calm", "bpm": 170}),
        _asset("bgm_noduration", name="Short Clip", description="温暖婚礼", tags=["婚礼"], extra={}),
    ]
    catalog = _hybrid_catalog(tmp_path, sqlite_factory, assets)
    fixed_now = datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc)

    def search(**filters):
        return catalog.search_hybrid(intent="温暖婚礼", asset_type="bgm", filters=filters, now=fixed_now)

    assert [item["library_asset_id"] for item in search(genre="romantic")["items"]] == ["bgm_romantic"]
    assert [item["library_asset_id"] for item in search(mood="calm")["items"]] == ["bgm_folk"]
    bpm_items = search(bpm_min=120)["items"]
    assert {item["library_asset_id"] for item in bpm_items} == {"bgm_partial", "bgm_folk"}
    duration_items = search(duration_max_ms=100000)["items"]
    assert {item["library_asset_id"] for item in duration_items} == {"bgm_partial"}
    assert search(genre="missing")["items"] == []
    assert search(genre="missing")["candidate_count"] == 0

    # Tool integration: zero after explicit filters must return empty + widen hint.
    class _Document:
        assets = SimpleNamespace(items=[])
        fonts = []

    ctx = SimpleNamespace(
        project=SimpleNamespace(id="project_x"),
        asset_importer=SimpleNamespace(catalog=catalog),
        current_document=lambda: _Document(),
    )
    box = build_editor_toolbox("audio")
    result = box.call(
        "search_library",
        {"intent": "温暖婚礼", "type": "bgm", "genre": "missing"},
        ctx,
    )
    assert result["ok"] is True
    assert result["data"]["items"] == []
    assert "放宽" in result["next_hint"]
    assert "report_stage" in result["next_hint"]


def test_exclude_project_and_demote_recent_cross_project_usage(tmp_path, sqlite_factory) -> None:
    assets = [
        _asset(
            f"bgm_{suffix}",
            name="Warm Wedding Track",
            description="warm wedding music",
            tags=["warm", "wedding"],
            extra={"duration": 120},
        )
        for suffix in ("a", "b", "c", "d")
    ]
    catalog = _hybrid_catalog(tmp_path, sqlite_factory, assets)
    fixed_now = datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc)
    recent = fixed_now - timedelta(days=1)

    with sqlite_factory() as db:
        assert record_asset_usage(db, library_asset_id="bgm_a", project_id="project_1", asset_type="bgm", now=recent) is True
        assert record_asset_usage(db, library_asset_id="bgm_a", project_id="project_1", asset_type="bgm", now=recent) is False
    with sqlite_factory() as db:
        rows = db.scalars(
            select(LibraryAssetUsage).where(LibraryAssetUsage.library_asset_id == "bgm_a")
        ).all()
        assert len(rows) == 1

    project_one = catalog.search_hybrid(
        intent="warm wedding", asset_type="bgm", project_id="project_1", now=fixed_now
    )
    project_one_ids = [item["library_asset_id"] for item in project_one["items"]]
    assert "bgm_a" not in project_one_ids
    assert len(project_one_ids) == 3

    project_two = catalog.search_hybrid(
        intent="warm wedding", asset_type="bgm", project_id="project_2", now=fixed_now
    )
    project_two_ids = [item["library_asset_id"] for item in project_two["items"]]
    assert len(project_two_ids) == 4
    assert project_two_ids[-1] == "bgm_a"
    used_card = next(item for item in project_two["items"] if item["library_asset_id"] == "bgm_a")
    assert "已降权" in used_card["recall_reason"]

    # Document-level exclusions passed by the agent tool are honoured too.
    excluded = catalog.search_hybrid(
        intent="warm wedding",
        asset_type="bgm",
        project_id="project_3",
        excluded_ids={"bgm_b"},
        now=fixed_now,
    )
    assert "bgm_b" not in [item["library_asset_id"] for item in excluded["items"]]


def test_genre_cap_per_page(tmp_path, sqlite_factory) -> None:
    assets = []
    for index in range(5):
        assets.append(
            _asset(
                f"bgm_folk_{index}",
                name="Warm Wedding Folk",
                description="warm wedding music",
                tags=["warm", "wedding"],
                extra={"duration": 60, "genre": "folk"},
            )
        )
    for index in range(3):
        assets.append(
            _asset(
                f"bgm_ambient_{index}",
                name="Ambient",
                description="warm wedding music",
                tags=["warm"],
                extra={"duration": 60, "genre": "ambient"},
            )
        )
    for index in range(2):
        assets.append(
            _asset(
                f"bgm_electro_{index}",
                name="Electro",
                description="warm music",
                tags=["warm"],
                extra={"duration": 60, "genre": "electronic"},
            )
        )
    catalog = _hybrid_catalog(tmp_path, sqlite_factory, assets)
    fixed_now = datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc)
    result = catalog.search_hybrid(
        intent="warm wedding", asset_type="bgm", project_id="project_cap", now=fixed_now
    )
    assert len(result["items"]) == 6
    genres = [item["structured"].get("genre") for item in result["items"]]
    assert genres.count("folk") <= 2
    assert genres.count("ambient") <= 2
    assert genres.count("electronic") <= 2


def test_tie_order_jitters_by_project_and_date(tmp_path, sqlite_factory) -> None:
    assets = [
        _asset(
            f"bgm_tie_{index}",
            name="Warm Wedding Track",
            description="warm wedding music",
            tags=["warm", "wedding"],
            extra={"duration": 120},
        )
        for index in range(5)
    ]
    catalog = _hybrid_catalog(tmp_path, sqlite_factory, assets)
    day_one = datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc)
    day_two = datetime(2026, 12, 25, 6, 0, tzinfo=timezone.utc)

    first = [item["library_asset_id"] for item in catalog.search_hybrid(
        intent="warm wedding", asset_type="bgm", project_id="project_a", now=day_one
    )["items"]]
    again = [item["library_asset_id"] for item in catalog.search_hybrid(
        intent="warm wedding", asset_type="bgm", project_id="project_a", now=day_one
    )["items"]]
    other_project = [item["library_asset_id"] for item in catalog.search_hybrid(
        intent="warm wedding", asset_type="bgm", project_id="project_b", now=day_one
    )["items"]]
    other_day = [item["library_asset_id"] for item in catalog.search_hybrid(
        intent="warm wedding", asset_type="bgm", project_id="project_a", now=day_two
    )["items"]]
    assert first == again
    assert len(set(first)) == 5
    assert first != other_project or first != other_day
    assert first != other_project
    assert first != other_day


def test_page_mode_turns_off_diversity_and_keeps_imported(tmp_path, sqlite_factory) -> None:
    assets = [
        _asset(
            f"bgm_same_{index}",
            name="Warm Wedding Track",
            description="warm wedding music",
            tags=["warm", "wedding"],
            extra={"duration": 120, "genre": "folk"},
        )
        for index in range(6)
    ]
    catalog = _hybrid_catalog(tmp_path, sqlite_factory, assets)
    fixed_now = datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc)
    with sqlite_factory() as db:
        record_asset_usage(
            db,
            library_asset_id="bgm_same_0",
            project_id="project_page_a",
            asset_type="bgm",
            now=fixed_now - timedelta(days=1),
        )

    page_a = catalog.search_hybrid(
        intent="warm wedding",
        asset_type="bgm",
        project_id="project_page_a",
        now=fixed_now,
        diversity=False,
        exclude_project_imported=False,
    )
    page_b = catalog.search_hybrid(
        intent="warm wedding",
        asset_type="bgm",
        project_id="project_page_b",
        now=fixed_now + timedelta(days=1),
        diversity=False,
        exclude_project_imported=False,
    )
    ids_a = [item["library_asset_id"] for item in page_a["items"]]
    ids_b = [item["library_asset_id"] for item in page_b["items"]]
    # Page mode: no genre cap (6 items), no project jitter/date jitter, no import exclusion.
    assert len(ids_a) == 6
    assert ids_a == ids_b
    assert "bgm_same_0" in ids_a
    used_card = next(item for item in page_a["items"] if item["library_asset_id"] == "bgm_same_0")
    assert "已降权" not in used_card["recall_reason"]
    assert page_a["diversity"] is False

    agent_view = catalog.search_hybrid(
        intent="warm wedding",
        asset_type="bgm",
        project_id="project_page_a",
        now=fixed_now,
    )
    agent_ids = [item["library_asset_id"] for item in agent_view["items"]]
    # Agent mode still excludes current-project imports and caps same genre at 2.
    assert "bgm_same_0" not in agent_ids
    assert len(agent_ids) == 2
