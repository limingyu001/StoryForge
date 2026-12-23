from __future__ import annotations

import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core import paths
from app.core.config import PROJECT_ROOT, Settings, get_settings
from app.core.data_layout import ensure_data_layout
from app.core.exceptions import EditingValidationError
from app.core.model_gateway_runtime import ensure_model_gateway, reset_model_gateway_for_tests
from app.core.startup_check import run_startup_self_check
from app.editing.ids import new_id
from app.editing.paths import normalize_document_paths, normalize_relative_path
from app.editing.schema import EditingFont
from app.editing.store import EditingStore
from app.main import app
from model_gateway.legacy_migrate import build_default_settings
from model_gateway.purposes import PURPOSE_ORDER
from tests.editing_helpers import make_asset, make_document


def test_data_dir_resolution_priority(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "app-config.json"
    monkeypatch.setenv("STORYFORGE_APP_CONFIG", str(config_path))
    monkeypatch.delenv("STORYFORGE_DATA_DIR", raising=False)
    configured = tmp_path / "from-config"
    config_path.write_text(json.dumps({"data_dir": str(configured)}), encoding="utf-8")
    assert paths.resolve_data_dir() == configured.resolve()

    env_dir = tmp_path / "from-env"
    monkeypatch.setenv("STORYFORGE_DATA_DIR", str(env_dir))
    assert paths.resolve_data_dir() == env_dir.resolve()

    monkeypatch.setenv("STORYFORGE_DATA_DIR", "relative/dir")
    with pytest.raises(ValueError):
        paths.resolve_data_dir()

    monkeypatch.delenv("STORYFORGE_DATA_DIR")
    config_path.write_text(json.dumps({"data_dir": "relative/config"}), encoding="utf-8")
    assert paths.resolve_data_dir() == paths.default_data_dir().resolve()
    assert paths.default_data_dir().name == "StoryForge"


def test_validate_data_dir_candidate_rules(tmp_path: Path) -> None:
    app_home = tmp_path / "program"
    app_home.mkdir()
    existing_file = tmp_path / "existing.txt"
    existing_file.write_text("x", encoding="utf-8")
    existing_dir = tmp_path / "existing-dir"
    existing_dir.mkdir()
    nested_new = existing_dir / "nested" / "data"

    assert paths.validate_data_dir_candidate(str(existing_dir), app_home=app_home) == existing_dir.resolve()
    assert paths.validate_data_dir_candidate(str(nested_new), app_home=app_home) == nested_new.resolve()
    assert not nested_new.exists()  # validation probes writability without creating it
    for invalid in ("", "relative/path", str(app_home), str(app_home / "inside"), str(existing_file)):
        with pytest.raises(ValueError):
            paths.validate_data_dir_candidate(invalid, app_home=app_home)


def test_settings_derives_paths_from_data_dir(tmp_path: Path, monkeypatch) -> None:
    for name in (
        "STORAGE_ROOT",
        "ASSET_LIBRARY_DIR",
        "ASSET_LIBRARY_CACHE_DIR",
        "MODEL_SETTINGS_FILE",
        "DATABASE_URL",
        "STORYFORGE_APP_CONFIG",
    ):
        monkeypatch.delenv(name, raising=False)
    data_dir = tmp_path / "custom-data"
    monkeypatch.setenv("STORYFORGE_DATA_DIR", str(data_dir))
    settings = Settings()
    assert settings.data_dir == data_dir.resolve()
    assert settings.storage_root == data_dir.resolve() / "projects"
    assert settings.asset_library_dir == data_dir.resolve() / "asset_library"
    assert settings.asset_library_cache_dir == data_dir.resolve() / "asset_library_cache"
    assert settings.model_settings_file == data_dir.resolve() / "model_settings.json"
    assert settings.log_dir == data_dir.resolve() / "logs"
    assert settings.crash_dir == data_dir.resolve() / "crash"
    assert settings.backups_dir == data_dir.resolve() / "backups"
    assert settings.database_url == "sqlite+pysqlite:///" + (data_dir.resolve() / "storyforge.db").as_posix()
    assert settings.frontend_dist_dir == (settings.app_home / "frontend" / "dist").resolve()


def test_data_layout_creates_dirs_and_seeds_asset_library_once(tmp_path: Path) -> None:
    app_home = tmp_path / "app"
    seed = app_home / "assets" / "asset_library"
    seed.mkdir(parents=True)
    (seed / "seed.txt").write_text("seed", encoding="utf-8")
    settings = Settings(data_dir=tmp_path / "data", app_home=app_home)
    info = ensure_data_layout(settings)
    for name in ("data_dir", "storage_root", "asset_library_dir", "asset_library_cache_dir", "log_dir", "crash_dir", "backups_dir"):
        assert Path(info[name]).is_dir()
    copied = Path(settings.asset_library_dir) / "seed.txt"
    assert copied.read_text(encoding="utf-8") == "seed"
    copied.write_text("user-changed", encoding="utf-8")
    ensure_data_layout(settings)
    assert copied.read_text(encoding="utf-8") == "user-changed"  # never overwritten


def test_default_model_settings_template_and_no_legacy_keys(tmp_path: Path) -> None:
    payload = build_default_settings()
    assert payload["schema_version"] == 2
    assert payload["legacy_migrated_at"] is None
    assert payload["legacy_sources"] == []
    assert set(payload["purposes"]) == set(PURPOSE_ORDER)
    for name in PURPOSE_ORDER:
        entry = payload["purposes"][name]
        assert entry["api_key"] == ""
        assert entry["model"]
        assert entry["base_url"].startswith("https://")
    assert payload["purposes"]["director"]["base_url"] == "https://dashscope.aliyuncs.com/compatible-mode/v1"
    assert payload["purposes"]["vision"]["base_url"] == "https://dashscope.aliyuncs.com/compatible-mode/v1"
    assert payload["purposes"]["embedding"]["base_url"] == "https://dashscope.aliyuncs.com"
    assert payload["purposes"]["embedding"]["protocol"] == "dashscope_native"
    assert payload["purposes"]["asr"]["base_url"] == "https://api.xiaomimimo.com/v1"
    assert payload["purposes"]["tts"]["base_url"] == "https://api.xiaomimimo.com/v1"
    assert payload["asset_library"]["base_url"] == ""
    assert payload["asset_library"]["agent_key"] == ""

    settings_path = tmp_path / "model_settings.json"
    settings = get_settings().model_copy(
        update={
            "model_settings_file": settings_path,
            "agent_api_key": "legacy-agent-key-should-not-migrate",
            "mimo_api_key": "legacy-mimo-key-should-not-migrate",
            "embedding_api_key": "legacy-embedding-key-should-not-migrate",
        }
    )
    reset_model_gateway_for_tests()
    try:
        ensure_model_gateway(settings)
        written = json.loads(settings_path.read_text(encoding="utf-8"))
        assert written["legacy_migrated_at"] is None
        assert written["legacy_sources"] == []
        for name in PURPOSE_ORDER:
            assert written["purposes"][name]["api_key"] == ""
    finally:
        reset_model_gateway_for_tests()


def test_system_data_dir_api_validation_and_persistence(tmp_path: Path) -> None:
    config_path = Path(paths.default_app_config_path())
    config_path.unlink(missing_ok=True)
    settings = get_settings()
    try:
        client = TestClient(app)
        state = client.get("/api/system/data-dir")
        assert state.status_code == 200
        body = state.json()
        assert body["current"] == str(Path(settings.data_dir).resolve())
        assert body["default"].endswith("StoryForge")
        assert body["app_config_file"] == str(config_path)
        assert body["source"] in {"env", "config", "default"}

        relative = client.put("/api/system/data-dir", json={"data_dir": "relative/data"})
        assert relative.status_code == 422
        assert "绝对路径" in relative.json()["detail"]

        program = client.put("/api/system/data-dir", json={"data_dir": str(PROJECT_ROOT)})
        assert program.status_code == 422
        assert "程序目录" in program.json()["detail"]

        inside = client.put(
            "/api/system/data-dir", json={"data_dir": str(PROJECT_ROOT / "storage" / "inside")}
        )
        assert inside.status_code == 422
        assert "程序目录" in inside.json()["detail"]

        existing_file = tmp_path / "file.txt"
        existing_file.write_text("x", encoding="utf-8")
        file_resp = client.put("/api/system/data-dir", json={"data_dir": str(existing_file)})
        assert file_resp.status_code == 422
        assert "文件" in file_resp.json()["detail"]

        chosen = tmp_path / "chosen-data"
        saved = client.put("/api/system/data-dir", json={"data_dir": str(chosen)})
        assert saved.status_code == 200
        payload = saved.json()
        assert payload["configured"] == str(chosen.resolve())
        assert payload["pending"] == str(chosen.resolve())
        assert payload["restart_required"] is True
        assert "重启后生效" in payload["message"]
        assert "不会自动迁移" in payload["message"]
        stored = json.loads(config_path.read_text(encoding="utf-8"))
        assert stored["data_dir"] == str(chosen.resolve())

        same = client.put("/api/system/data-dir", json={"data_dir": str(settings.data_dir)})
        assert same.status_code == 200 and same.json()["restart_required"] is False
    finally:
        config_path.unlink(missing_ok=True)


def test_static_hosting_spa_fallback_and_cache_headers(tmp_path: Path, monkeypatch) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><div id='app'>StoryForge</div>", encoding="utf-8")
    (dist / "assets" / "index-AbCdEf12.js").write_text("console.log('ok')", encoding="utf-8")
    (dist / "assets" / "index-AbCdEf12.css").write_text("body{}", encoding="utf-8")
    (dist / "favicon.ico").write_bytes(b"ico")
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET", encoding="utf-8")

    settings = get_settings()
    monkeypatch.setattr(settings, "frontend_dist_dir", dist)
    client = TestClient(app)

    root = client.get("/")
    assert root.status_code == 200
    assert "StoryForge" in root.text
    assert "no-cache" in root.headers["cache-control"]
    assert "no-store" in root.headers["cache-control"]

    deep = client.get("/projects/project_abc/settings")
    assert deep.status_code == 200
    assert "StoryForge" in deep.text
    assert "no-cache" in deep.headers["cache-control"]

    hashed = client.get("/assets/index-AbCdEf12.js")
    assert hashed.status_code == 200 and hashed.text == "console.log('ok')"
    assert "max-age=31536000" in hashed.headers["cache-control"]
    assert "immutable" in hashed.headers["cache-control"]
    assert "javascript" in hashed.headers["content-type"]

    css = client.get("/assets/index-AbCdEf12.css")
    assert css.status_code == 200 and "max-age=31536000" in css.headers["cache-control"]

    icon = client.get("/favicon.ico")
    assert icon.status_code == 200
    assert "no-cache" in icon.headers["cache-control"]

    missing_api = client.get("/api/definitely-not-a-route")
    assert missing_api.status_code == 404
    assert missing_api.json() == {"detail": "Not Found"}
    assert "StoryForge" not in missing_api.text

    docs = client.get("/docs")
    assert docs.status_code == 200

    traversal = client.get("/assets/..%2F..%2Fsecret.txt")
    assert traversal.status_code in (404, 200)
    assert "TOP-SECRET" not in traversal.text

    monkeypatch.setattr(settings, "frontend_dist_dir", tmp_path / "missing-dist")
    fallback = client.get("/")
    assert fallback.status_code == 200 and fallback.json()["name"] == "StoryForge API"
    unknown = client.get("/anything")
    assert unknown.status_code == 404


def test_project_paths_normalized_and_portable(tmp_path: Path, storage) -> None:
    assert normalize_relative_path("assets\\audio\\a.wav") == "assets/audio/a.wav"
    assert normalize_relative_path("./assets//fonts/./f.ttf") == "assets/fonts/f.ttf"
    with pytest.raises(EditingValidationError):
        normalize_relative_path("C:\\Users\\me\\a.mp4")
    with pytest.raises(EditingValidationError):
        normalize_relative_path("/absolute/path.mp4")
    with pytest.raises(EditingValidationError):
        normalize_relative_path("../escape.mp4")

    project_id = "project_" + uuid.uuid4().hex[:12]
    storage.create_project_structure(project_id)
    asset = make_asset()
    asset.source.relative_path = "assets\\audio\\voice.wav"
    document = make_document(project_id=project_id, assets=[asset])
    font = EditingFont(
        id=new_id("fnt"),
        name="测试字体",
        family="Test",
        relative_path="fonts\\test.ttf",
        format="ttf",
        size_bytes=1,
        sha256="a" * 64,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
    )
    document.fonts.append(font)
    store = EditingStore(storage, lock_timeout_seconds=1, max_document_bytes=1024 * 1024)
    store.write(document)

    raw = storage.editing_document_path(project_id).read_text(encoding="utf-8")
    payload = json.loads(raw)
    paths_in_doc = [
        item["source"]["relative_path"] for item in payload["assets"]["items"]
    ] + [item["relative_path"] for item in payload["fonts"]]
    assert paths_in_doc == ["assets/audio/voice.wav", "fonts/test.ttf"]
    assert "\\" not in "".join(paths_in_doc)
    assert "C:" not in raw

    loaded, recovered = store.read_or_recover(project_id)
    assert recovered is None
    assert loaded.assets.items[0].source.relative_path == "assets/audio/voice.wav"
    assert loaded.fonts[0].relative_path == "fonts/test.ttf"


def test_import_legacy_data_script(tmp_path: Path) -> None:
    from scripts.import_legacy_data import import_legacy_data

    source = tmp_path / "old"
    (source / "storage" / "projects" / "project_a" / "editing").mkdir(parents=True)
    (source / "storage" / "projects" / "project_a" / "editing" / "project.json").write_text("{}", encoding="utf-8")
    (source / "storage" / "asset_library").mkdir(parents=True)
    (source / "storage" / "asset_library" / "seed.txt").write_text("seed", encoding="utf-8")
    (source / "storage" / "model_settings.json").write_text("{\"schema_version\": 2}", encoding="utf-8")
    app_home = tmp_path / "app-home"
    app_home.mkdir()
    target = tmp_path / "new-data"

    dry = import_legacy_data(
        source_root=source, data_dir=target, dry_run=True, app_home=app_home
    )
    assert dry["plan"] == {"projects": True, "asset_library": True, "model_settings": True, "postgres": False}
    assert not target.exists()

    report = import_legacy_data(source_root=source, data_dir=target, app_home=app_home)
    assert report["copied"] == ["projects", "asset_library", "model_settings"]
    assert (target / "projects" / "project_a" / "editing" / "project.json").is_file()
    assert (target / "asset_library" / "seed.txt").read_text(encoding="utf-8") == "seed"
    assert (target / "model_settings.json").is_file()

    with pytest.raises(ValueError):
        import_legacy_data(source_root=source, data_dir=target, app_home=app_home)
    replaced = import_legacy_data(
        source_root=source, data_dir=target, replace=True, app_home=app_home
    )
    assert replaced["copied"] == ["projects", "asset_library", "model_settings"]
    with pytest.raises(ValueError):
        import_legacy_data(source_root=source, data_dir=app_home / "inside", app_home=app_home)


def test_startup_self_check_and_desktop_port(monkeypatch, tmp_path: Path) -> None:
    checks = run_startup_self_check(get_settings())
    names = {item["name"] for item in checks}
    assert {"data_dir", "model_settings", "frontend_dist", "analysis_engine", "ffmpeg", "ffprobe", "resvg"} <= names
    assert all(isinstance(item["ok"], bool) for item in checks)

    from desktop_entry import resolve_port

    monkeypatch.delenv("STORYFORGE_PORT", raising=False)
    assert resolve_port() == 17860
    monkeypatch.setenv("STORYFORGE_PORT", "17999")
    assert resolve_port() == 17999
    monkeypatch.setenv("STORYFORGE_PORT", "not-a-port")
    with pytest.raises(ValueError):
        resolve_port()
