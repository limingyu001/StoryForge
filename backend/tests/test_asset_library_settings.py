"""Asset library settings: store migration, API contract, masking, hot apply."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.asset_library.catalog import AssetCatalog
from app.asset_library.client import AssetLibraryClient
from app.asset_library.settings import (
    current_asset_library_config,
    migrate_legacy_asset_library,
)
from model_gateway.settings_store import (
    ModelSettingsStore,
    configure_store,
    normalize_settings,
    reset_store,
)

DEFAULT_BASE_URL = "https://library.example/api/v1"
DEFAULT_AGENT_KEY = "sk-library-secret-1234"


@pytest.fixture(autouse=True)
def _clean_runtime_binding():
    yield
    reset_store()
    try:
        from app.api.deps import clear_asset_library_caches

        clear_asset_library_caches()
    except Exception:  # noqa: BLE001
        pass


def _write_settings_file(
    path: Path,
    *,
    base_url: str = DEFAULT_BASE_URL,
    agent_key: str = DEFAULT_AGENT_KEY,
    base_url_source: str | None = "settings",
    agent_key_source: str | None = "settings",
    migrated_at: str | None = "2026-02-01T00:00:00+00:00",
    purposes: dict[str, Any] | None = None,
) -> None:
    payload = {
        "schema_version": 2,
        "purposes": purposes or {},
        "asset_library": {
            "base_url": base_url,
            "agent_key": agent_key,
            "sources": {
                "base_url": base_url_source
                or ("settings" if base_url else "none"),
                "agent_key": agent_key_source
                or ("settings" if agent_key else "none"),
            },
            "migrated_at": migrated_at,
            "updated_at": None,
        },
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def asset_env(monkeypatch, tmp_path):
    from app.api.deps import clear_asset_library_caches
    from app.core.config import get_settings
    from app.core.model_gateway_runtime import (
        ensure_model_gateway,
        reset_model_gateway_for_tests,
    )

    path = tmp_path / "model_settings.json"
    _write_settings_file(path)
    monkeypatch.setenv("MODEL_SETTINGS_FILE", str(path))
    monkeypatch.setenv("ASSET_LIBRARY_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("ASSET_LIBRARY_TIMEOUT_SECONDS", "5")
    monkeypatch.delenv("ASSET_LIBRARY_BASE_URL", raising=False)
    monkeypatch.delenv("ASSET_LIBRARY_AGENT_KEY", raising=False)
    get_settings.cache_clear()
    reset_model_gateway_for_tests()
    reset_store()
    clear_asset_library_caches()
    ensure_model_gateway()
    yield path
    reset_model_gateway_for_tests()
    reset_store()
    clear_asset_library_caches()
    get_settings.cache_clear()


class _GuardedEnvSettings:
    """Legacy Settings stand-in that fails if .env fields are read twice."""

    def __init__(self, base_url: str = "", agent_key: str = "") -> None:
        self._base_url = base_url
        self._agent_key = agent_key
        self.allow_reads = True
        self.base_reads = 0
        self.key_reads = 0

    @property
    def asset_library_base_url(self) -> str:
        if not self.allow_reads:
            raise AssertionError("legacy ASSET_LIBRARY_BASE_URL read after migration")
        self.base_reads += 1
        return self._base_url

    @property
    def asset_library_agent_key(self) -> str:
        if not self.allow_reads:
            raise AssertionError("legacy ASSET_LIBRARY_AGENT_KEY read after migration")
        self.key_reads += 1
        return self._agent_key


# --- First-start migration -------------------------------------------------


def test_first_start_migration_migrates_existing_model_file_once(tmp_path) -> None:
    path = tmp_path / "model_settings.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "purposes": {
                    "director": {
                        "provider": "dashscope",
                        "base_url": "https://dash/v1",
                        "model": "qwen3.8-flash",
                        "api_key": "sk-model-key-keep",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    settings = _GuardedEnvSettings(
        "https://legacy.example/api/v1/", "sk-legacy-key-1111"
    )
    store = ModelSettingsStore(path)

    assert migrate_legacy_asset_library(store, settings) is True
    payload = store.load()
    library = payload["asset_library"]
    assert payload["schema_version"] == 2
    assert library["base_url"] == "https://legacy.example/api/v1"
    assert library["agent_key"] == "sk-legacy-key-1111"
    assert library["sources"] == {
        "base_url": "env_migration",
        "agent_key": "env_migration",
    }
    assert library["migrated_at"]
    # Existing model configuration is preserved.
    assert payload["purposes"]["director"]["api_key"] == "sk-model-key-keep"
    assert payload["purposes"]["director"]["base_url"] == "https://dash/v1"
    assert settings.base_reads == 1 and settings.key_reads == 1

    # Second start must not read .env again and must not overwrite settings.
    settings.allow_reads = False
    assert migrate_legacy_asset_library(store, settings) is False
    assert store.load()["asset_library"]["agent_key"] == "sk-legacy-key-1111"


def test_migration_marks_marker_even_when_both_env_values_are_empty(tmp_path) -> None:
    path = tmp_path / "model_settings.json"
    path.write_text(json.dumps({"purposes": {}}), encoding="utf-8")
    settings = _GuardedEnvSettings("", "")
    store = ModelSettingsStore(path)

    assert migrate_legacy_asset_library(store, settings) is True
    library = store.load()["asset_library"]
    assert library["base_url"] == ""
    assert library["agent_key"] == ""
    assert library["sources"] == {"base_url": "none", "agent_key": "none"}
    assert library["migrated_at"]

    settings.allow_reads = False
    assert migrate_legacy_asset_library(store, settings) is False


def test_migration_preserves_existing_non_empty_values(tmp_path) -> None:
    path = tmp_path / "model_settings.json"
    _write_settings_file(
        path,
        base_url="https://already.example/api/v1",
        agent_key="",
        base_url_source="settings",
        agent_key_source=None,
        migrated_at=None,
    )
    settings = _GuardedEnvSettings(
        "https://legacy.example/api/v1", "sk-legacy-key-2222"
    )
    store = ModelSettingsStore(path)

    assert migrate_legacy_asset_library(store, settings) is True
    library = store.load()["asset_library"]
    assert library["base_url"] == "https://already.example/api/v1"
    assert library["sources"]["base_url"] == "settings"
    assert library["agent_key"] == "sk-legacy-key-2222"
    assert library["sources"]["agent_key"] == "env_migration"
    assert library["migrated_at"]


def test_corrupt_settings_file_does_not_migrate_or_fall_back_to_env(tmp_path) -> None:
    path = tmp_path / "model_settings.json"
    path.write_text("{not valid json", encoding="utf-8")
    settings = _GuardedEnvSettings(
        "https://legacy.example/api/v1", "sk-legacy-key-3333"
    )
    settings.allow_reads = False
    store = ModelSettingsStore(path)

    assert migrate_legacy_asset_library(store, settings) is False
    assert path.read_text(encoding="utf-8") == "{not valid json"

    configure_store(path)
    config = current_asset_library_config()
    assert config.base_url == "" and config.agent_key == ""
    client = AssetLibraryClient(
        _client_deploy_settings(),
        transport=httpx.MockTransport(
            lambda request: (_ for _ in ()).throw(AssertionError("no network"))
        ),
    )
    result = client.test_connection()
    assert result["ok"] is False
    assert result["code"] == "ASSET_LIBRARY_BASE_URL_NOT_CONFIGURED"


def test_corrupt_settings_file_reports_unconfigured_via_api(
    asset_env, api_client
) -> None:
    asset_env.write_text("{broken", encoding="utf-8")
    from model_gateway import get_store

    get_store().invalidate()
    response = api_client.get("/api/settings/asset-library")
    assert response.status_code == 200
    body = response.json()
    assert body["base_url"] == {"configured": False, "value": "", "source": "none"}
    assert body["agent_key"] == {
        "configured": False,
        "masked": None,
        "source": "none",
    }
    assert body["legacy_migrated_at"] is None


# --- Shared store section isolation ---------------------------------------


def test_model_and_asset_library_saves_preserve_each_other(tmp_path) -> None:
    store = ModelSettingsStore(tmp_path / "model_settings.json")
    store.replace_purposes(
        {
            "director": {
                "provider": "dashscope",
                "base_url": "https://dash/v1",
                "model": "qwen3.8-flash",
                "api_key": "sk-model-key",
            }
        }
    )
    store.save_asset_library(
        {
            "base_url": "https://library.example/api/v1",
            "agent_key": "sk-library-key",
            "sources": {"base_url": "settings", "agent_key": "settings"},
            "migrated_at": "2026-02-01T00:00:00+00:00",
            "updated_at": None,
        }
    )
    payload = store.load()
    assert payload["purposes"]["director"]["api_key"] == "sk-model-key"
    assert payload["asset_library"]["agent_key"] == "sk-library-key"
    assert payload["asset_library"]["base_url"] == "https://library.example/api/v1"

    store.replace_purposes(
        {"director": {"provider": "openai", "base_url": "https://x/v1", "model": "m2", "api_key": "k2"}}
    )
    payload = store.load()
    assert payload["purposes"]["director"]["model"] == "m2"
    assert payload["asset_library"]["agent_key"] == "sk-library-key"
    assert payload["asset_library"]["base_url"] == "https://library.example/api/v1"


def test_normalize_settings_backfills_old_schema_and_purpose_source() -> None:
    payload = normalize_settings(
        {
            "schema_version": 1,
            "purposes": {
                "director": {
                    "provider": "dashscope",
                    "base_url": "https://dash/v1",
                    "model": "qwen",
                    "api_key": "sk-key",
                },
                "editor": {},
            },
        }
    )
    assert payload["schema_version"] == 2
    assert payload["purposes"]["director"]["source"] == "settings"
    assert payload["purposes"]["editor"]["source"] == "none"
    assert payload["asset_library"]["base_url"] == ""
    assert payload["asset_library"]["sources"] == {
        "base_url": "none",
        "agent_key": "none",
    }


# --- GET / PUT / masking / validation -------------------------------------


def test_get_and_put_mask_key_and_never_echo_plaintext(
    asset_env, api_client
) -> None:
    response = api_client.get("/api/settings/asset-library")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["base_url"] == {
        "configured": True,
        "value": DEFAULT_BASE_URL,
        "source": "settings",
    }
    assert body["agent_key"] == {
        "configured": True,
        "masked": "sk-...1234",
        "source": "settings",
    }
    assert body["apply_mode"] == "hot"
    assert body["restart_required"] is False
    assert body["legacy_migrated_at"] == "2026-02-01T00:00:00+00:00"
    assert body["updated_at"] is None
    assert DEFAULT_AGENT_KEY not in response.text

    new_key = "sk-brand-new-secret-9876"
    put = api_client.put(
        "/api/settings/asset-library",
        json={"base_url": "https://next.example/api/v1/", "agent_key": new_key},
    )
    assert put.status_code == 200, put.text
    updated = put.json()
    assert new_key not in put.text
    assert updated["base_url"] == {
        "configured": True,
        "value": "https://next.example/api/v1",
        "source": "settings",
    }
    assert updated["agent_key"] == {
        "configured": True,
        "masked": "sk-...9876",
        "source": "settings",
    }
    assert updated["legacy_migrated_at"] == "2026-02-01T00:00:00+00:00"
    assert updated["updated_at"]
    stored = json.loads(asset_env.read_text(encoding="utf-8"))["asset_library"]
    assert stored["base_url"] == "https://next.example/api/v1"
    assert stored["agent_key"] == new_key
    assert stored["migrated_at"] == "2026-02-01T00:00:00+00:00"

    # Omitting / null keeps both values.
    keep = api_client.put(
        "/api/settings/asset-library",
        json={"base_url": None, "agent_key": None},
    )
    assert keep.status_code == 200
    assert keep.json()["base_url"]["value"] == "https://next.example/api/v1"
    assert keep.json()["agent_key"]["masked"] == "sk-...9876"


def test_put_clear_agent_key_takes_priority(asset_env, api_client) -> None:
    response = api_client.put(
        "/api/settings/asset-library",
        json={"agent_key": "sk-ignored-key-5555", "clear_agent_key": True},
    )
    assert response.status_code == 200, response.text
    assert "sk-ignored-key-5555" not in response.text
    body = response.json()
    assert body["agent_key"] == {
        "configured": False,
        "masked": None,
        "source": "none",
    }
    stored = json.loads(asset_env.read_text(encoding="utf-8"))["asset_library"]
    assert stored["agent_key"] == ""
    assert stored["sources"]["agent_key"] == "none"
    # base_url untouched
    assert stored["base_url"] == DEFAULT_BASE_URL


def test_empty_string_clears_and_never_falls_back_to_env(
    asset_env, api_client, monkeypatch
) -> None:
    cleared = api_client.put(
        "/api/settings/asset-library", json={"agent_key": "   "}
    )
    assert cleared.status_code == 200
    assert cleared.json()["agent_key"]["configured"] is False
    assert cleared.json()["agent_key"]["source"] == "none"

    # Tempting .env fallback: runtime must ignore it completely.
    monkeypatch.setenv("ASSET_LIBRARY_AGENT_KEY", "sk-env-should-never-be-used")
    monkeypatch.setenv("ASSET_LIBRARY_BASE_URL", "https://env.example/api/v1")
    from app.core.config import get_settings

    get_settings.cache_clear()

    assert api_client.get("/api/settings/asset-library").json()["agent_key"]["configured"] is False
    runtime = api_client.get("/api/asset-library/types")
    assert runtime.status_code == 503
    assert runtime.json()["detail"]["code"] == "ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED"

    cleared_base = api_client.put(
        "/api/settings/asset-library", json={"base_url": "  "}
    )
    assert cleared_base.status_code == 200
    assert cleared_base.json()["base_url"] == {
        "configured": False,
        "value": "",
        "source": "none",
    }
    runtime = api_client.get("/api/asset-library/types")
    assert runtime.status_code == 503
    assert runtime.json()["detail"]["code"] == "ASSET_LIBRARY_BASE_URL_NOT_CONFIGURED"


@pytest.mark.parametrize(
    "bad_url",
    [
        "ftp://host/api",
        "https://user:pass@host/api",
        "https://host/api?token=1",
        "https://host/api?",
        "https://host/api#frag",
        "https://host/api#",
        "not-a-url",
        "https:///missing-host",
        "https://host/api path",
    ],
)
def test_put_rejects_invalid_base_url_without_echoing_key(
    asset_env, api_client, bad_url: str
) -> None:
    secret = "sk-must-not-appear-in-error-7777"
    response = api_client.put(
        "/api/settings/asset-library",
        json={"base_url": bad_url, "agent_key": secret},
    )
    assert response.status_code == 422, response.text
    assert secret not in response.text
    detail = response.json()["detail"]
    assert isinstance(detail, str) and detail
    stored = json.loads(asset_env.read_text(encoding="utf-8"))["asset_library"]
    assert stored["base_url"] == DEFAULT_BASE_URL
    assert stored["agent_key"] == DEFAULT_AGENT_KEY


# --- POST /test -----------------------------------------------------------


def _client_deploy_settings():
    from app.core.config import get_settings

    return get_settings()


def _install_mock_client(api_client, handler):
    from app.api.deps import get_asset_library_client
    from app.main import app

    client = AssetLibraryClient(
        _client_deploy_settings(), transport=httpx.MockTransport(handler)
    )
    app.dependency_overrides[get_asset_library_client] = lambda: client
    return client


def test_connection_probe_success_uses_saved_config_and_no_cache(
    asset_env, api_client
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"data": {"types": []}})

    _install_mock_client(api_client, handler)
    response = api_client.post("/api/settings/asset-library/test")
    assert response.status_code == 200, response.text
    body = response.json()
    assert DEFAULT_AGENT_KEY not in response.text
    assert body["ok"] is True
    assert body["code"] is None
    assert isinstance(body["elapsed_ms"], int) and body["elapsed_ms"] >= 0
    assert len(requests) == 1
    request = requests[0]
    assert str(request.url) == f"{DEFAULT_BASE_URL}/asset-types"
    assert request.headers["authorization"] == f"Bearer {DEFAULT_AGENT_KEY}"
    # Probe bypasses the catalog: no catalog instance/cache is created or written.
    from app.api.deps import get_asset_catalog
    from app.core.config import get_settings

    assert get_asset_catalog.cache_info().currsize == 0
    cache_dir = get_settings().asset_library_cache_dir
    assert not cache_dir.exists() or not any(cache_dir.iterdir())


def test_connection_probe_ignores_body_credentials(asset_env, api_client) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"data": {"types": []}})

    _install_mock_client(api_client, handler)
    response = api_client.post(
        "/api/settings/asset-library/test",
        json={
            "base_url": "https://evil.example/api/v1",
            "agent_key": "sk-evil-key-0000",
        },
    )
    assert response.status_code == 200, response.text
    assert "sk-evil-key-0000" not in response.text
    assert response.json()["ok"] is True
    assert len(requests) == 1
    assert str(requests[0].url) == f"{DEFAULT_BASE_URL}/asset-types"
    assert requests[0].headers["authorization"] == f"Bearer {DEFAULT_AGENT_KEY}"


@pytest.mark.parametrize(
    "clear_payload,expected_code",
    [
        ({"clear_agent_key": True}, "ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED"),
        ({"base_url": ""}, "ASSET_LIBRARY_BASE_URL_NOT_CONFIGURED"),
    ],
)
def test_connection_probe_reports_missing_config_without_network(
    asset_env, api_client, clear_payload, expected_code
) -> None:
    assert (
        api_client.put("/api/settings/asset-library", json=clear_payload).status_code
        == 200
    )
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={})

    _install_mock_client(api_client, handler)
    response = api_client.post("/api/settings/asset-library/test")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False
    assert body["code"] == expected_code
    assert body["message"]
    assert called is False


@pytest.mark.parametrize("status_code", [401, 403])
def test_connection_probe_reports_agent_key_auth_failure(
    asset_env, api_client, status_code: int
) -> None:
    _install_mock_client(
        api_client,
        lambda request: httpx.Response(status_code, json={"error": "denied"}),
    )
    response = api_client.post("/api/settings/asset-library/test")
    assert response.status_code == 200, response.text
    assert DEFAULT_AGENT_KEY not in response.text
    body = response.json()
    assert body["ok"] is False
    assert body["code"] == "ASSET_LIBRARY_AUTH_FAILED"
    assert "AI Agent Key" in body["message"]
    assert "认证失败" in body["message"]


def test_connection_probe_reports_404_timeout_unreachable_and_5xx(
    asset_env, api_client
) -> None:
    _install_mock_client(
        api_client, lambda request: httpx.Response(404, json={"error": "not found"})
    )
    body = api_client.post("/api/settings/asset-library/test").json()
    assert body["ok"] is False
    assert body["code"] == "ASSET_LIBRARY_ENDPOINT_NOT_FOUND"
    assert "404" in body["message"]

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    _install_mock_client(api_client, timeout_handler)
    body = api_client.post("/api/settings/asset-library/test").json()
    assert body["ok"] is False
    assert body["code"] == "ASSET_LIBRARY_TIMEOUT"

    def connect_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    _install_mock_client(api_client, connect_handler)
    body = api_client.post("/api/settings/asset-library/test").json()
    assert body["ok"] is False
    assert body["code"] == "ASSET_LIBRARY_UNREACHABLE"

    _install_mock_client(
        api_client, lambda request: httpx.Response(503, json={"error": "down"})
    )
    body = api_client.post("/api/settings/asset-library/test").json()
    assert body["ok"] is False
    assert body["code"] == "ASSET_LIBRARY_UPSTREAM_ERROR"
    assert "503" in body["message"]


# --- Hot apply and cache isolation ---------------------------------------


def test_put_hot_applies_and_clears_asset_library_caches(
    asset_env, api_client
) -> None:
    from app.api.deps import get_asset_catalog, get_asset_library_client

    old_client = get_asset_library_client()
    old_catalog = get_asset_catalog()
    assert old_client.base_url == DEFAULT_BASE_URL
    assert old_catalog.client is old_client
    assert get_asset_library_client.cache_info().currsize == 1
    assert get_asset_catalog.cache_info().currsize == 1

    response = api_client.put(
        "/api/settings/asset-library",
        json={
            "base_url": "https://second.example/api/v2",
            "agent_key": "sk-second-key-2222",
        },
    )
    assert response.status_code == 200, response.text
    assert get_asset_library_client.cache_info().currsize == 0
    assert get_asset_catalog.cache_info().currsize == 0

    new_client = get_asset_library_client()
    assert new_client is not old_client
    assert new_client.base_url == "https://second.example/api/v2"
    assert new_client.config.agent_key == "sk-second-key-2222"
    new_catalog = get_asset_catalog()
    assert new_catalog is not old_catalog
    assert new_catalog.client is new_client


def test_catalog_disk_cache_is_scoped_to_base_url_and_switches_hot(
    asset_env, api_client
) -> None:
    from app.core.config import get_settings

    settings = get_settings()
    cache_dir = settings.asset_library_cache_dir
    cache_dir.mkdir(parents=True, exist_ok=True)
    fetched_at = (
        datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    )
    (cache_dir / "index.json").write_text(
        json.dumps(
            {
                "assets": [
                    {"id": "bgm_old", "type": "bgm", "name": "Old library track"}
                ]
            }
        ),
        encoding="utf-8",
    )
    (cache_dir / "types.json").write_text(
        json.dumps({"types": []}), encoding="utf-8"
    )
    (cache_dir / "meta.json").write_text(
        json.dumps({"base_url": DEFAULT_BASE_URL, "fetched_at": fetched_at}),
        encoding="utf-8",
    )

    class _Stub:
        def __init__(self) -> None:
            self.calls = 0

        def fetch_types(self) -> dict:
            self.calls += 1
            raise RuntimeError("network fetch after base URL switch")

        def fetch_index(self) -> dict:
            self.calls += 1
            raise RuntimeError("network fetch after base URL switch")

    stub = _Stub()
    catalog = AssetCatalog(client=stub, settings=settings)
    result = catalog.search(asset_type="bgm")
    assert result.total == 1
    assert result.items[0].name == "Old library track"
    assert stub.calls == 0

    # Same catalog instance must not keep serving the old library after a
    # base URL switch, and the old disk cache must not be reused.
    api_client.put(
        "/api/settings/asset-library",
        json={"base_url": "https://other.example/api/v9"},
    )
    with pytest.raises(RuntimeError):
        catalog.search(asset_type="bgm")
    assert stub.calls >= 1


def test_catalog_meta_records_current_base_url(asset_env) -> None:
    from app.core.config import get_settings

    class _Upstream:
        def fetch_types(self) -> dict:
            return {"types": []}

        def fetch_index(self) -> dict:
            return {"assets": []}

    settings = get_settings()
    catalog = AssetCatalog(client=_Upstream(), settings=settings)
    catalog.refresh()
    meta = json.loads(
        (settings.asset_library_cache_dir / "meta.json").read_text(
            encoding="utf-8"
        )
    )
    assert meta["base_url"] == DEFAULT_BASE_URL


def test_catalog_never_uses_cached_data_after_key_cleared(
    asset_env, api_client
) -> None:
    from app.core.config import get_settings
    from app.core.exceptions import AssetLibraryAgentKeyNotConfiguredError

    settings = get_settings()
    cache_dir = settings.asset_library_cache_dir
    cache_dir.mkdir(parents=True, exist_ok=True)
    fetched_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    (cache_dir / "index.json").write_text(
        json.dumps(
            {"assets": [{"id": "bgm_cached", "type": "bgm", "name": "Cached"}]}
        ),
        encoding="utf-8",
    )
    (cache_dir / "types.json").write_text(
        json.dumps({"types": []}), encoding="utf-8"
    )
    (cache_dir / "meta.json").write_text(
        json.dumps({"base_url": DEFAULT_BASE_URL, "fetched_at": fetched_at}),
        encoding="utf-8",
    )

    class _Upstream:
        def fetch_types(self) -> dict:
            return {"types": []}

        def fetch_index(self) -> dict:
            return {"assets": []}

    catalog = AssetCatalog(client=_Upstream(), settings=settings)
    assert catalog.search(asset_type="bgm").total == 1

    assert (
        api_client.put(
            "/api/settings/asset-library", json={"clear_agent_key": True}
        ).status_code
        == 200
    )
    with pytest.raises(AssetLibraryAgentKeyNotConfiguredError):
        catalog.search(asset_type="bgm")

    response = api_client.get("/api/asset-library/assets?type=bgm")
    assert response.status_code == 503
    assert (
        response.json()["detail"]["code"]
        == "ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED"
    )


# --- Model purpose source -------------------------------------------------


def test_model_migration_marks_env_migration_source(tmp_path) -> None:
    from model_gateway import build_legacy_settings

    payload = build_legacy_settings(
        api_keys_file=tmp_path / "missing-keys.json",
        engine_config_file=tmp_path / "missing-config.json",
    )
    assert payload["purposes"]
    assert all(
        entry["source"] == "env_migration"
        for entry in payload["purposes"].values()
    )


def test_model_source_backfill_and_put_marks_settings_preserving_asset(
    asset_env, api_client
) -> None:
    payload = json.loads(asset_env.read_text(encoding="utf-8"))
    payload["purposes"] = {
        "director": {
            "provider": "dashscope",
            "base_url": "https://dash/v1",
            "model": "qwen3.8-flash",
            "api_key": "sk-model-key-aaaa",
        },
        "editor": {},
    }
    asset_env.write_text(json.dumps(payload), encoding="utf-8")
    from model_gateway import get_store

    get_store().invalidate()

    body = api_client.get("/api/settings/models").json()
    director = next(item for item in body["purposes"] if item["purpose"] == "director")
    editor = next(item for item in body["purposes"] if item["purpose"] == "editor")
    assert director["source"] == "settings"
    assert editor["source"] == "none"

    saved = api_client.put(
        "/api/settings/models",
        json={
            "purposes": [
                {
                    "purpose": "editor",
                    "provider": "dashscope",
                    "base_url": "https://dash/v1",
                    "model": "qwen3.8-flash",
                    "api_key": "sk-editor-key-bbbb",
                }
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    stored = json.loads(asset_env.read_text(encoding="utf-8"))
    assert stored["purposes"]["editor"]["source"] == "settings"
    # Saving model purposes must not drop the asset library section.
    assert stored["asset_library"]["base_url"] == DEFAULT_BASE_URL
    assert stored["asset_library"]["agent_key"] == DEFAULT_AGENT_KEY

    # Saving asset library must not drop model purposes.
    asset = api_client.put(
        "/api/settings/asset-library",
        json={"base_url": "https://changed.example/api/v1"},
    )
    assert asset.status_code == 200, asset.text
    stored = json.loads(asset_env.read_text(encoding="utf-8"))
    assert stored["purposes"]["director"]["api_key"] == "sk-model-key-aaaa"
    assert stored["purposes"]["editor"]["api_key"] == "sk-editor-key-bbbb"
    assert stored["asset_library"]["base_url"] == "https://changed.example/api/v1"
    assert stored["asset_library"]["agent_key"] == DEFAULT_AGENT_KEY


# --- Connection options (Host header / TLS verification) ------------------


def test_migration_carries_tls_and_host_header_from_legacy_env(tmp_path) -> None:
    path = tmp_path / "model_settings.json"
    path.write_text(json.dumps({"purposes": {}}), encoding="utf-8")
    settings = SimpleNamespace(
        asset_library_base_url="https://8.156.41.171:8443/storyforge/api/v1",
        asset_library_agent_key="sk-legacy-key-4444",
        asset_library_verify_tls=False,
        asset_library_host_header="storyforge.starring.asia",
    )
    store = ModelSettingsStore(path)

    assert migrate_legacy_asset_library(store, settings) is True
    library = store.load()["asset_library"]
    assert library["verify_tls"] is False
    assert library["host_header"] == "storyforge.starring.asia"


def test_connection_options_roundtrip_and_validation(asset_env, api_client) -> None:
    initial = api_client.get("/api/settings/asset-library")
    assert initial.status_code == 200
    assert initial.json()["verify_tls"] is True
    assert initial.json()["host_header"] == ""

    updated = api_client.put(
        "/api/settings/asset-library",
        json={"verify_tls": False, "host_header": " storyforge.starring.asia "},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["verify_tls"] is False
    assert body["host_header"] == "storyforge.starring.asia"
    stored = json.loads(asset_env.read_text(encoding="utf-8"))["asset_library"]
    assert stored["verify_tls"] is False
    assert stored["host_header"] == "storyforge.starring.asia"

    # Omitting the fields keeps the stored values.
    kept = api_client.put(
        "/api/settings/asset-library",
        json={"base_url": None, "agent_key": None},
    )
    assert kept.status_code == 200
    assert kept.json()["verify_tls"] is False
    assert kept.json()["host_header"] == "storyforge.starring.asia"

    rejected = api_client.put(
        "/api/settings/asset-library",
        json={"host_header": "https://storyforge.starring.asia/path"},
    )
    assert rejected.status_code == 422
    assert json.loads(asset_env.read_text(encoding="utf-8"))["asset_library"]["host_header"] == (
        "storyforge.starring.asia"
    )

    cleared = api_client.put(
        "/api/settings/asset-library",
        json={"host_header": ""},
    )
    assert cleared.status_code == 200
    assert cleared.json()["host_header"] == ""


def test_client_uses_saved_host_header_and_verify_tls(
    asset_env, api_client, monkeypatch
) -> None:
    monkeypatch.delenv("ASSET_LIBRARY_HOST_HEADER", raising=False)
    monkeypatch.delenv("ASSET_LIBRARY_VERIFY_TLS", raising=False)
    saved = api_client.put(
        "/api/settings/asset-library",
        json={
            "base_url": "https://8.156.41.171:8443/storyforge/api/v1",
            "verify_tls": False,
            "host_header": "storyforge.starring.asia",
        },
    )
    assert saved.status_code == 200, saved.text

    seen: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["host"] = request.headers.get("host")
        return httpx.Response(200, json={"data": {"types": []}})

    client = _install_mock_client(api_client, handler)
    result = client.test_connection()
    assert result["ok"] is True
    assert seen["host"] == "storyforge.starring.asia"
    assert client.config.verify_tls is False
    assert client.config.host_header == "storyforge.starring.asia"
    assert client._verify_tls(client.config) is False
    assert client._host_header(client.config) == "storyforge.starring.asia"
