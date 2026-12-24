from __future__ import annotations

import io
import json
import tempfile
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.api.deps import get_asset_catalog, get_asset_importer
from app.asset_library.catalog import AssetCatalog
from app.asset_library.client import (
    IMPORT_DEADLINE_MONOTONIC,
    AssetLibraryClient,
)
from app.asset_library.importer import AssetImporter
from app.asset_library.installs import InstallRegistry
from app.asset_library.schemas import LibraryAssetCard, LibrarySearchResult
from app.core.exceptions import (
    AssetLibraryInvalidContentError,
    AssetLibraryNotFoundError,
    AssetLibraryTimeoutError,
    AssetLibraryUnavailableError,
    AssetLibraryUnsupportedError,
)
from app.schemas.editing import AddItemRequest, UpdateItemRequest
from app.editing.service import EditingService
from app.models.asset_library import LibraryAssetUsage
from app.models.media_file import MediaFile
from app.models.project import Project
from model_gateway.settings_store import ModelSettingsStore, configure_store, reset_store

BGM_ID = "bgm_test00000001"
AUDIO_BYTES = b"ID3" + b"\x00" * 256

FONT_ID = "fonts_test0000001"
FONT_SAMPLE = (
    Path(__file__).resolve().parents[2]
    / "asset_example"
    / "fonts"
    / "龙藏体-LongCang.woff2"
)


class _StubCatalog:
    def get_raw(self, asset_id: str) -> dict:
        assert asset_id == BGM_ID
        return {
            "id": BGM_ID,
            "type": "bgm",
            "kind": "file",
            "name": "Test BGM",
            "tags": ["cinematic"],
            "content_url": f"/api/v1/assets/{BGM_ID}/content",
            "filename": "test.mp3",
            "format": "mp3",
            "mime_type": "audio/mpeg",
            "size": len(AUDIO_BYTES),
            "extra": {"duration": 12.5},
        }

    def get_card(self, asset_id: str) -> LibraryAssetCard:
        raw = self.get_raw(asset_id)
        return LibraryAssetCard(
            id=raw["id"],
            type=raw["type"],
            kind=raw["kind"],
            name=raw["name"],
            tags=raw["tags"],
            format=raw["format"],
            mime_type=raw["mime_type"],
            size=raw["size"],
            duration_ms=12500,
            preview_url=f"/api/asset-library/assets/{BGM_ID}/content",
            content_url=f"/api/asset-library/assets/{BGM_ID}/content",
        )


class _StubClient:
    def download_content(self, asset_id: str, *, max_bytes: int):
        assert asset_id == BGM_ID
        assert max_bytes > len(AUDIO_BYTES)
        return AUDIO_BYTES, {"content-type": "audio/mpeg"}


class _StubFontCatalog:
    def get_raw(self, asset_id: str) -> dict:
        assert asset_id == FONT_ID
        return {
            "id": FONT_ID,
            "type": "fonts",
            "kind": "file",
            "name": "龙藏体",
            "tags": ["书法"],
            "content_url": f"/api/v1/assets/{FONT_ID}/content",
            "filename": FONT_SAMPLE.name,
            "format": "woff2",
            "mime_type": "font/woff2",
            "size": FONT_SAMPLE.stat().st_size,
            "extra": {"family": "Long Cang"},
        }

    def get_card(self, asset_id: str) -> LibraryAssetCard:
        raw = self.get_raw(asset_id)
        return LibraryAssetCard(
            id=raw["id"],
            type=raw["type"],
            kind=raw["kind"],
            name=raw["name"],
            tags=raw["tags"],
            format=raw["format"],
            mime_type=raw["mime_type"],
            size=raw["size"],
            family="Long Cang",
            preview_url=f"/api/asset-library/assets/{FONT_ID}/content",
            content_url=f"/api/asset-library/assets/{FONT_ID}/content",
        )


class _StubFontClient:
    def download_content(self, asset_id: str, *, max_bytes: int):
        assert asset_id == FONT_ID
        data = FONT_SAMPLE.read_bytes()
        assert max_bytes > len(data)
        return data, {"content-type": "font/woff2"}


ART_TEXT_ID = "art_text_test0001"
ART_TEXT_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="400" '
    'viewBox="0 0 1200 400">'
    '<text x="600" y="240" text-anchor="middle" '
    'font-family="Long Cang" font-size="104">OPEN LATE</text>'
    '<text x="600" y="300" text-anchor="middle" '
    'font-family="Long Cang" font-size="18">NIGHT MARKET</text>'
    "</svg>"
).encode("utf-8")


OVERLAY_IMAGE_ID = "overlays_image0001"
OVERLAY_VIDEO_ID = "overlays_video0001"


def _png_bytes() -> bytes:
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGBA", (64, 32), (255, 0, 0, 255)).save(
        buffer, format="PNG"
    )
    return buffer.getvalue()


class _StubOverlayCatalog:
    def __init__(
        self,
        asset_id,
        name,
        fmt,
        filename,
        mime,
        *,
        asset_type="overlays",
        kind="file",
    ):
        self.asset_id = asset_id
        self.name = name
        self.format = fmt
        self.filename = filename
        self.mime = mime
        self.asset_type = asset_type
        self.kind = kind

    def get_raw(self, asset_id: str) -> dict:
        assert asset_id == self.asset_id
        return {
            "id": self.asset_id,
            "type": self.asset_type,
            "kind": self.kind,
            "name": self.name,
            "tags": ["overlay"],
            "filename": self.filename,
            "format": self.format,
            "mime_type": self.mime,
        }

    def get_card(self, asset_id: str) -> LibraryAssetCard:
        raw = self.get_raw(asset_id)
        return LibraryAssetCard(
            id=raw["id"],
            type=raw["type"],
            kind=raw["kind"],
            name=raw["name"],
            tags=raw["tags"],
            format=raw["format"],
            mime_type=raw["mime_type"],
            preview_url=f"/api/asset-library/assets/{self.asset_id}/content",
            content_url=f"/api/asset-library/assets/{self.asset_id}/content",
        )


class _StubOverlayClient:
    def __init__(self, data: bytes):
        self.data = data

    def download_content(self, asset_id: str, *, max_bytes: int):
        return self.data, {"content-type": "application/octet-stream"}


class _StubArtTextCatalog:
    def get_raw(self, asset_id: str) -> dict:
        if asset_id == ART_TEXT_ID:
            return {
                "id": ART_TEXT_ID,
                "type": "art_text",
                "kind": "file",
                "name": "Test Art Text",
                "tags": ["neon"],
                "filename": "test.svg",
                "format": "svg",
                "mime_type": "image/svg+xml",
                "size": len(ART_TEXT_SVG),
            }
        return _StubFontCatalog().get_raw(asset_id)

    def get_card(self, asset_id: str) -> LibraryAssetCard:
        if asset_id == ART_TEXT_ID:
            return LibraryAssetCard(
                id=ART_TEXT_ID,
                type="art_text",
                kind="file",
                name="Test Art Text",
                tags=["neon"],
                format="svg",
                mime_type="image/svg+xml",
                size=len(ART_TEXT_SVG),
                preview_url=f"/api/asset-library/assets/{ART_TEXT_ID}/content",
                content_url=f"/api/asset-library/assets/{ART_TEXT_ID}/content",
            )
        return _StubFontCatalog().get_card(asset_id)

    def search(
        self,
        *,
        asset_type: str | None = None,
        kind: str | None = None,
        q: str | None = None,
        tag: str | None = None,
        format: str | None = None,
        category: str | None = None,
        page: int = 1,
        page_size: int = 20,
        refresh: bool = False,
    ) -> LibrarySearchResult:
        items = (
            [_StubFontCatalog().get_card(FONT_ID)]
            if asset_type == "fonts"
            else []
        )
        return LibrarySearchResult(
            items=items,
            total=len(items),
            page=page,
            page_size=page_size,
            cached_at="2026-12-06T00:00:00Z",
            stale=False,
        )


class _StubArtTextClient:
    def download_content(self, asset_id: str, *, max_bytes: int):
        if asset_id == ART_TEXT_ID:
            return ART_TEXT_SVG, {"content-type": "image/svg+xml"}
        return _StubFontClient().download_content(
            asset_id, max_bytes=max_bytes
        )


class _FakeRasterizer:
    def render(
        self,
        svg: bytes,
        *,
        fonts,
        width: int,
        skip_system_fonts: bool = True,
    ) -> bytes:
        from io import BytesIO

        from PIL import Image

        image = Image.new(
            "RGBA", (max(1, width), max(1, width // 3)), (255, 0, 0, 255)
        )
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()


class _StubUpstream:
    def fetch_types(self) -> dict:
        return {
            "types": [
                {
                    "type": "bgm",
                    "display_name": "背景音乐",
                    "supported_kinds": ["file"],
                    "allowed_formats": ["mp3"],
                    "preview_type": "audio",
                }
            ]
        }

    def fetch_index(self) -> dict:
        return {
            "schema_version": "1.0.0",
            "generated_at": "2026-12-06T00:00:00Z",
            "asset_count": 1,
            "assets": [
                {
                    "id": BGM_ID,
                    "type": "bgm",
                    "kind": "file",
                    "name": "Cinematic Track",
                    "tags": ["cinematic", "warm"],
                    "format": "mp3",
                    "mime_type": "audio/mpeg",
                    "size": len(AUDIO_BYTES),
                    "extra": {"duration": 12.5},
                }
            ],
        }


class _FailingUpstream:
    def fetch_types(self) -> dict:
        raise AssetLibraryUnavailableError()

    def fetch_index(self) -> dict:
        raise AssetLibraryUnavailableError()


@pytest.fixture(autouse=True)
def _reset_asset_runtime_store():
    yield
    reset_store()


def _configure_asset_runtime(
    tmp_path: Path,
    *,
    base_url: str = "https://example.invalid/api/v1",
    agent_key: str = "test-key",
) -> None:
    store = ModelSettingsStore(tmp_path / "model_settings.json")
    store.write_atomic(
        {
            "asset_library": {
                "base_url": base_url,
                "agent_key": agent_key,
                "sources": {
                    "base_url": "settings" if base_url else "none",
                    "agent_key": "settings" if agent_key else "none",
                },
                "migrated_at": "2026-01-01T00:00:00+00:00",
                "updated_at": "2026-01-01T00:00:00+00:00",
            }
        }
    )
    configure_store(store.path)


def _catalog_settings(tmp_path, ttl: int = 300) -> SimpleNamespace:
    _configure_asset_runtime(tmp_path)
    return SimpleNamespace(
        asset_library_cache_dir=tmp_path / "cache",
        asset_library_cache_ttl_seconds=ttl,
        api_prefix="/api",
    )


def _importer_settings(
    asset_library_dir: Path | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        asset_library_max_bytes=16 * 1024 * 1024,
        asset_library_dir=(
            asset_library_dir
            if asset_library_dir is not None
            else Path(tempfile.mkdtemp(prefix="sf-asset-library-"))
        ),
    )


def _client_settings(tmp_path: Path) -> SimpleNamespace:
    _configure_asset_runtime(tmp_path)
    return SimpleNamespace(
        asset_library_host_header="",
        asset_library_timeout_seconds=10,
        asset_library_verify_tls=True,
    )


def test_client_forwards_uncompressed_content_length(tmp_path: Path) -> None:
    body = b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(
            200,
            headers={
                "Content-Type": "image/svg+xml",
                "Content-Length": str(len(body)),
            },
            content=body,
        )

    client = AssetLibraryClient(
        _client_settings(tmp_path), transport=httpx.MockTransport(handler)
    )
    status, headers, iterator = client.open_content("art_text_test")
    data = b"".join(iterator)

    assert status == 200
    assert headers["content-length"] == str(len(body))
    assert data == body


def test_client_aborts_when_import_deadline_passed(tmp_path: Path) -> None:
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, content=b"data")

    client = AssetLibraryClient(
        _client_settings(tmp_path), transport=httpx.MockTransport(handler)
    )
    token = IMPORT_DEADLINE_MONOTONIC.set(time.monotonic() - 1)
    try:
        with pytest.raises(AssetLibraryTimeoutError):
            client.download_content("fonts_test0000001", max_bytes=1024)
    finally:
        IMPORT_DEADLINE_MONOTONIC.reset(token)

    assert called is False


def test_catalog_search_normalizes_duration_and_tags(tmp_path) -> None:
    catalog = AssetCatalog(
        client=_StubUpstream(), settings=_catalog_settings(tmp_path)
    )

    result = catalog.search(asset_type="bgm", q="cinematic")

    assert result.total == 1
    assert result.items[0].id == BGM_ID
    assert result.items[0].duration_ms == 12500
    assert result.items[0].preview_url.endswith(
        f"/api/asset-library/assets/{BGM_ID}/content"
    )
    assert result.stale is False

    filtered = catalog.search(asset_type="bgm", tag="warm")
    assert filtered.total == 1
    assert catalog.search(asset_type="bgm", tag="missing").total == 0


def test_catalog_search_splits_multi_keyword_query(tmp_path) -> None:
    class MultiUpstream:
        def fetch_types(self) -> dict:
            return _StubUpstream().fetch_types()

        def fetch_index(self) -> dict:
            return {
                "schema_version": "1.0.0",
                "generated_at": "2026-12-06T00:00:00Z",
                "asset_count": 3,
                "assets": [
                    {
                        "id": "bgm_warm_romantic",
                        "type": "bgm",
                        "kind": "file",
                        "name": "Warm Romantic",
                        "tags": ["warm", "romantic"],
                        "format": "mp3",
                        "size": 10,
                        "extra": {"duration": 10},
                    },
                    {
                        "id": "bgm_warm_light",
                        "type": "bgm",
                        "kind": "file",
                        "name": "Warm Light",
                        "tags": ["warm"],
                        "format": "mp3",
                        "size": 10,
                        "extra": {"duration": 10},
                    },
                    {
                        "id": "bgm_other",
                        "type": "bgm",
                        "kind": "file",
                        "name": "Metal",
                        "tags": ["metal"],
                        "format": "mp3",
                        "size": 10,
                        "extra": {"duration": 10},
                    },
                ],
            }

    catalog = AssetCatalog(
        client=MultiUpstream(), settings=_catalog_settings(tmp_path)
    )

    result = catalog.search(asset_type="bgm", q="warm romantic 婚礼")
    assert [item.id for item in result.items] == [
        "bgm_warm_romantic",
        "bgm_warm_light",
    ]
    assert result.total == 2
    assert catalog.search(asset_type="bgm", q="warm，romantic").total == 2
    assert catalog.search(asset_type="bgm", q="jazz folk").total == 0


def test_catalog_falls_back_to_stale_disk_cache(tmp_path) -> None:
    settings = _catalog_settings(tmp_path)
    first = AssetCatalog(client=_StubUpstream(), settings=settings)
    assert first.search(asset_type="bgm").total == 1

    stale_settings = _catalog_settings(tmp_path, ttl=0)
    stale = AssetCatalog(
        client=_FailingUpstream(), settings=stale_settings
    )
    result = stale.search(asset_type="bgm")

    assert result.stale is True
    assert result.total == 1
    assert result.items[0].name == "Cinematic Track"


def test_import_bgm_creates_project_audio_asset(
    sqlite_factory, storage, editing_service, project_media
) -> None:
    project_id, _ = project_media
    importer = AssetImporter(
        catalog=_StubCatalog(),
        client=_StubClient(),
        storage=storage,
        editing_service=editing_service,
        settings=_importer_settings(),
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        assert project is not None
        result = importer.import_asset(db, project, BGM_ID)

    assert result["kind"] == "asset"
    assert result["already_imported"] is False
    asset = result["asset"]
    assert asset["type"] == "audio"
    assert asset["name"] == "Test BGM"
    assert asset["duration_ms"] == 12500
    assert asset["library"]["asset_id"] == BGM_ID
    assert asset["availability"] == "online"

    with sqlite_factory() as db:
        media = (
            db.query(MediaFile)
            .filter(MediaFile.project_id == project_id)
            .all()
        )
        assert len(media) == 2  # original video + imported BGM
        audio = next(item for item in media if item.file_type == "audio")
        assert audio.file_path.startswith("assets/library/bgm/")

    # The imported asset is in the editing document and survives a reload.
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
    imported = [
        item
        for item in document.assets.items
        if item.source.library is not None
    ]
    assert len(imported) == 1
    assert imported[0].source.library.asset_id == BGM_ID
    assert imported[0].source.probe.duration_ms == 12500


def test_import_bgm_is_idempotent(
    sqlite_factory, storage, editing_service, project_media
) -> None:
    project_id, _ = project_media
    importer = AssetImporter(
        catalog=_StubCatalog(),
        client=_StubClient(),
        storage=storage,
        editing_service=editing_service,
        settings=_importer_settings(),
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        first = importer.import_asset(db, project, BGM_ID)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        second = importer.import_asset(db, project, BGM_ID)

    assert first["already_imported"] is False
    assert second["already_imported"] is True
    assert second["asset"]["id"] == first["asset"]["id"]

    with sqlite_factory() as db:
        usage = (
            db.query(LibraryAssetUsage)
            .filter(
                LibraryAssetUsage.library_asset_id == BGM_ID,
                LibraryAssetUsage.project_id == project_id,
            )
            .all()
        )
        assert len(usage) == 1
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
    assert (
        len(
            [
                item
                for item in document.assets.items
                if item.source.library is not None
            ]
        )
        == 1
    )
    assert len(document.assets.items) == 2


@pytest.mark.skipif(
    not FONT_SAMPLE.is_file(), reason="font sample is not available"
)
def test_import_font_creates_project_font(
    sqlite_factory, storage, editing_service, project_media
) -> None:
    project_id, _ = project_media
    importer = AssetImporter(
        catalog=_StubFontCatalog(),
        client=_StubFontClient(),
        storage=storage,
        editing_service=editing_service,
        settings=_importer_settings(),
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        assert project is not None
        first = importer.import_asset(db, project, FONT_ID)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        second = importer.import_asset(db, project, FONT_ID)

    assert first["kind"] == "font"
    assert first["already_imported"] is False
    font = first["font"]
    assert font["id"].startswith("fnt_")
    assert font["family"] == "Long Cang"
    assert font["format"] == "ttf"
    assert font["library"]["asset_id"] == FONT_ID
    assert font["content_url"].endswith(f"/fonts/{font['id']}/content")
    assert second["already_imported"] is True
    assert second["font"]["id"] == font["id"]

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
    assert len(document.fonts) == 1
    saved = document.fonts[0]
    path = storage.resolve_project_relative_path(
        project_id, saved.relative_path
    )
    assert path.is_file()

    from app.rendering.text_render import resolve_font

    loaded = resolve_font(
        saved.family, 40, 400, False, font_path=path
    )
    assert loaded.getname()[0]


@pytest.mark.skipif(
    not FONT_SAMPLE.is_file(), reason="font sample is not available"
)
def test_render_text_block_with_project_font() -> None:
    from app.editing.schema import (
        TextItem,
        TextItemText,
        TextStyleFont,
        TextVisualStyle,
    )
    from app.rendering.text_render import render_text_block

    item = TextItem(
        id="itm_" + "1" * 12,
        timeline_start_ms=0,
        duration_ms=1000,
        text=TextItemText(content="Hello 字体"),
        created_at="2026-12-06T00:00:00Z",
        updated_at="2026-12-06T00:00:00Z",
    )
    style = TextVisualStyle(
        font=TextStyleFont(
            family="Long Cang", size_px=48, weight=400, italic=False
        )
    )

    block = render_text_block(
        item, style, 640, 360, font_path=FONT_SAMPLE
    )

    assert block.width > 0
    assert block.height > 0
    assert block.image.getbbox() is not None


@pytest.mark.skipif(
    not FONT_SAMPLE.is_file(), reason="font sample is not available"
)
def test_font_content_route(
    api_client, sqlite_factory, storage, editing_config, project_media
) -> None:
    from app.main import app

    project_id, _ = project_media
    editing_service = EditingService(
        storage=storage,
        config=editing_config,
        lock_timeout_seconds=0.5,
        max_document_bytes=1024 * 1024,
    )
    importer = AssetImporter(
        catalog=_StubFontCatalog(),
        client=_StubFontClient(),
        storage=storage,
        editing_service=editing_service,
        settings=_importer_settings(),
    )
    app.dependency_overrides[get_asset_importer] = lambda: importer

    imported = api_client.post(
        f"/api/projects/{project_id}/asset-library/import",
        json={"library_asset_id": FONT_ID},
    )
    assert imported.status_code == 200
    font_id = imported.json()["font"]["id"]

    response = api_client.get(
        f"/api/projects/{project_id}/fonts/{font_id}/content"
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("font/ttf")
    # WOFF2 is converted to a raw TrueType font for resvg.
    assert response.content[:4] == b"\x00\x01\x00\x00"


FILTER_ID = "filters_test0000001"
FILTER_MANIFEST = {
    "schema": "storyforge.filter/1",
    "id": "test_filter",
    "label": "Test Filter",
    "description": "test",
    "renderer": {
        "kind": "color_pipeline",
        "matrix": [
            1, 0, 0, 0, 0,
            0, 1, 0, 0, 0,
            0, 0, 1, 0, 0,
            0, 0, 0, 1, 0,
        ],
    },
}

TRANSITION_ID = "transitions_test001"
TRANSITION_MANIFEST = {
    "schema": "storyforge.transition/1",
    "type": "test_dissolve",
    "label": "Test Dissolve",
    "renderer": {"kind": "dissolve"},
    "default_duration_ms": 600,
}

BUNDLE_FILTER_ID = "filters_test0000002"
BUNDLE_FILTER_MANIFEST = {
    "schema": "storyforge.filter/1",
    "id": "bundle_filter",
    "label": "Bundle Filter",
    "renderer": {"kind": "color_pipeline", "lut": "../luts/test.cube"},
}
CUBE_LUT = """TITLE "test"
LUT_3D_SIZE 2
DOMAIN_MIN 0 0 0
DOMAIN_MAX 1 1 1
0 0 0
1 0 0
0 1 0
1 1 0
0 0 1
1 0 1
0 1 1
1 1 1
"""


class _StubManifestCatalog:
    def __init__(self, asset_id, asset_type, name, manifest):
        self.asset_id = asset_id
        self.asset_type = asset_type
        self.name = name
        self.manifest = manifest

    def get_raw(self, asset_id: str) -> dict:
        assert asset_id == self.asset_id
        return {
            "id": self.asset_id,
            "type": self.asset_type,
            "kind": "structured",
            "name": self.name,
            "tags": [],
            "manifest_id": self.manifest.get("id") or self.manifest.get("type"),
        }

    def get_card(self, asset_id: str) -> LibraryAssetCard:
        raw = self.get_raw(asset_id)
        return LibraryAssetCard(
            id=raw["id"],
            type=raw["type"],
            kind=raw["kind"],
            name=raw["name"],
            tags=[],
            manifest_id=raw["manifest_id"],
            preview_url=f"/api/asset-library/assets/{self.asset_id}/content",
            content_url=f"/api/asset-library/assets/{self.asset_id}/content",
        )


class _StubManifestClient:
    def __init__(self, manifest: dict):
        self.manifest = manifest

    def download_bytes(self, path: str, *, max_bytes: int):
        if path.endswith("/bundle"):
            raise AssetLibraryNotFoundError("bundle")
        if path.endswith("/manifest"):
            return json.dumps(self.manifest, ensure_ascii=False).encode("utf-8")
        raise AssetLibraryNotFoundError(path)


class _StubBundleClient:
    def __init__(self, bundle: bytes):
        self.bundle = bundle

    def download_bytes(self, path: str, *, max_bytes: int):
        if path.endswith("/bundle"):
            return self.bundle
        raise AssetLibraryNotFoundError(path)


def _bundle(files: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in files.items():
            archive.writestr(name, payload)
    return buffer.getvalue()


def _effect_importer(catalog, client, storage, editing_service, asset_library_dir):
    return AssetImporter(
        catalog=catalog,
        client=client,
        storage=storage,
        editing_service=editing_service,
        settings=_importer_settings(asset_library_dir),
    )


def test_import_filter_manifest_installs_and_is_idempotent(
    tmp_path, sqlite_factory, storage, editing_service, project_media
) -> None:
    project_id, _ = project_media
    library_dir = tmp_path / "asset_library"
    importer = _effect_importer(
        _StubManifestCatalog(
            FILTER_ID, "filters", "Test Filter", FILTER_MANIFEST
        ),
        _StubManifestClient(FILTER_MANIFEST),
        storage,
        editing_service,
        library_dir,
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        first = importer.import_asset(db, project, FILTER_ID)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        second = importer.import_asset(db, project, FILTER_ID)

    assert first["kind"] == "effect"
    assert first["effect"]["type"] == "test_filter"
    assert first["already_imported"] is False
    assert (library_dir / "filters" / "test_filter.json").is_file()
    assert second["already_imported"] is True

    summary = InstallRegistry(library_dir).summary()
    record = summary["filters"]["test_filter"]
    assert record["library_asset_id"] == FILTER_ID
    assert record["files"] == ["filters/test_filter.json"]


def test_import_transition_manifest(
    tmp_path, sqlite_factory, storage, editing_service, project_media
) -> None:
    project_id, _ = project_media
    library_dir = tmp_path / "asset_library"
    importer = _effect_importer(
        _StubManifestCatalog(
            TRANSITION_ID, "transitions", "Test Dissolve", TRANSITION_MANIFEST
        ),
        _StubManifestClient(TRANSITION_MANIFEST),
        storage,
        editing_service,
        library_dir,
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = importer.import_asset(db, project, TRANSITION_ID)

    assert result["effect"]["type"] == "test_dissolve"
    assert (library_dir / "transitions" / "test_dissolve.json").is_file()


def test_import_filter_bundle_with_lut(
    tmp_path, sqlite_factory, storage, editing_service, project_media
) -> None:
    project_id, _ = project_media
    library_dir = tmp_path / "asset_library"
    bundle = _bundle(
        {
            "filters/bundle_filter.json": json.dumps(BUNDLE_FILTER_MANIFEST),
            "luts/test.cube": CUBE_LUT,
        }
    )
    importer = _effect_importer(
        _StubManifestCatalog(
            BUNDLE_FILTER_ID, "filters", "Bundle Filter", BUNDLE_FILTER_MANIFEST
        ),
        _StubBundleClient(bundle),
        storage,
        editing_service,
        library_dir,
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = importer.import_asset(db, project, BUNDLE_FILTER_ID)

    assert result["effect"]["type"] == "bundle_filter"
    assert (library_dir / "filters" / "bundle_filter.json").is_file()
    assert (library_dir / "luts" / "test.cube").is_file()


def test_rejects_unsafe_bundle_path(
    tmp_path, sqlite_factory, storage, editing_service, project_media
) -> None:
    project_id, _ = project_media
    library_dir = tmp_path / "asset_library"
    bundle = _bundle({"../evil.json": "{}"})
    importer = _effect_importer(
        _StubManifestCatalog(
            BUNDLE_FILTER_ID, "filters", "Bad Filter", BUNDLE_FILTER_MANIFEST
        ),
        _StubBundleClient(bundle),
        storage,
        editing_service,
        library_dir,
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        with pytest.raises(AssetLibraryInvalidContentError):
            importer.import_asset(db, project, BUNDLE_FILTER_ID)


def test_import_art_text_and_create_overlay(
    tmp_path, sqlite_factory, storage, editing_service, project_media
) -> None:
    project_id, _ = project_media
    importer = AssetImporter(
        catalog=_StubArtTextCatalog(),
        client=_StubArtTextClient(),
        storage=storage,
        editing_service=editing_service,
        settings=_importer_settings(tmp_path / "asset_library"),
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = importer.import_asset(db, project, ART_TEXT_ID)

    assert result["kind"] == "asset"
    asset = result["asset"]
    assert asset["type"] == "art_text"
    assert len(asset["art_text"]["slots"]) == 2
    assert asset["art_text"]["slots"][0]["original"] == "OPEN LATE"
    assert asset["art_text"]["fonts"][0]["project_font_id"].startswith("fnt_")
    asset_id = asset["id"]

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
        sequence_id = document.sequences[0].id
        sequence_revision = document.sequences[0].revision
        assert len(document.fonts) == 1

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        added = editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                kind="overlay",
                art_text={
                    "template_asset_id": asset_id,
                    "slots": {"text_1": "NEW HEADLINE"},
                },
                duration_ms=3000,
                expected_revision=sequence_revision,
            ),
        )

    assert added.created_item is not None
    assert added.created_item.kind == "overlay"
    overlay_track = next(
        track for track in added.sequence.tracks if track.type == "overlay"
    )
    assert len(overlay_track.items) == 1

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        updated = editing_service.update_item(
            db,
            project,
            sequence_id,
            added.created_item.id,
            UpdateItemRequest(
                art_text={
                    "template_asset_id": asset_id,
                    "slots": {
                        "text_1": "UPDATED",
                        "text_2": "SUBLINE",
                    },
                },
                expected_revision=added.sequence.revision,
            ),
        )

    assert updated.updated_items[0].art_text.slots["text_1"] == "UPDATED"
    assert updated.updated_items[0].art_text.slots["text_2"] == "SUBLINE"

    from app.rendering.layers import LayerBuilder

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
    item = next(
        entry
        for track in document.sequences[0].tracks
        if track.type == "overlay"
        for entry in track.items
        if entry.id == added.created_item.id
    )
    builder = LayerBuilder(
        document,
        project_id=project_id,
        storage=storage,
        config=SimpleNamespace(
            resvg_bin="resvg",
            resvg_timeout_seconds=20,
            resolved_editing_default_font_path=None,
        ),
        width=document.sequences[0].format.width,
        height=document.sequences[0].format.height,
        fps=document.sequences[0].format.fps,
    )
    builder.rasterizer = _FakeRasterizer()
    layer = builder.overlay_base_image(item)
    assert layer is not None
    assert layer.getbbox() is not None

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        blended = editing_service.update_item(
            db,
            project,
            sequence_id,
            added.created_item.id,
            UpdateItemRequest(
                blend_mode="screen",
                expected_revision=updated.sequence.revision,
            ),
        )
    assert blended.updated_items[0].blend_mode == "screen"


def test_import_overlay_image_and_render(
    tmp_path, sqlite_factory, storage, editing_service, project_media
) -> None:
    project_id, _ = project_media
    importer = AssetImporter(
        catalog=_StubOverlayCatalog(
            OVERLAY_IMAGE_ID,
            "Overlay PNG",
            "png",
            "overlay.png",
            "image/png",
        ),
        client=_StubOverlayClient(_png_bytes()),
        storage=storage,
        editing_service=editing_service,
        settings=_importer_settings(tmp_path / "asset_library"),
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = importer.import_asset(db, project, OVERLAY_IMAGE_ID)

    assert result["kind"] == "asset"
    asset = result["asset"]
    assert asset["type"] == "image"
    assert asset["width"] == 64
    assert asset["height"] == 32
    asset_id = asset["id"]

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
        sequence_id = document.sequences[0].id
        sequence_revision = document.sequences[0].revision
        imported = next(
            item
            for item in document.assets.items
            if item.source.library is not None
            and item.source.library.asset_id == OVERLAY_IMAGE_ID
        )
        assert imported.source.relative_path.startswith(
            "assets/library/image/"
        )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        added = editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                kind="overlay",
                asset_id=asset_id,
                duration_ms=2000,
                expected_revision=sequence_revision,
            ),
        )
    assert added.created_item is not None

    from app.rendering.layers import LayerBuilder

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
    item = next(
        entry
        for track in document.sequences[0].tracks
        if track.type == "overlay"
        for entry in track.items
        if entry.id == added.created_item.id
    )
    builder = LayerBuilder(
        document,
        project_id=project_id,
        storage=storage,
        config=SimpleNamespace(
            resvg_bin="resvg",
            resvg_timeout_seconds=20,
            resolved_editing_default_font_path=None,
        ),
        width=document.sequences[0].format.width,
        height=document.sequences[0].format.height,
        fps=document.sequences[0].format.fps,
    )
    layer = builder.overlay_base_image(item)
    assert layer is not None
    assert layer.getbbox() is not None

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        updated = editing_service.update_item(
            db,
            project,
            sequence_id,
            added.created_item.id,
            UpdateItemRequest(
                blend_mode="screen",
                expected_revision=added.sequence.revision,
            ),
        )
    assert updated.updated_items[0].blend_mode == "screen"


def test_import_overlay_video_creates_video_asset(
    tmp_path, sqlite_factory, storage, editing_service, project_media
) -> None:
    project_id, _ = project_media
    video = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
    importer = AssetImporter(
        catalog=_StubOverlayCatalog(
            OVERLAY_VIDEO_ID,
            "Overlay Video",
            "mp4",
            "overlay.mp4",
            "video/mp4",
        ),
        client=_StubOverlayClient(video),
        storage=storage,
        editing_service=editing_service,
        settings=_importer_settings(tmp_path / "asset_library"),
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = importer.import_asset(db, project, OVERLAY_VIDEO_ID)

    assert result["kind"] == "asset"
    assert result["asset"]["type"] == "video"

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
    imported = next(
        item
        for item in document.assets.items
        if item.source.library is not None
        and item.source.library.asset_id == OVERLAY_VIDEO_ID
    )
    assert imported.source.relative_path.startswith("assets/library/video/")


MOTION_ID = "motion_graphics_test01"


def test_import_motion_graphic_video(
    tmp_path, sqlite_factory, storage, editing_service, project_media
) -> None:
    project_id, _ = project_media
    video = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
    importer = AssetImporter(
        catalog=_StubOverlayCatalog(
            MOTION_ID,
            "Motion Graphic",
            "mp4",
            "motion.mp4",
            "video/mp4",
            asset_type="motion_graphics",
        ),
        client=_StubOverlayClient(video),
        storage=storage,
        editing_service=editing_service,
        settings=_importer_settings(tmp_path / "asset_library"),
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = importer.import_asset(db, project, MOTION_ID)

    assert result["kind"] == "asset"
    assert result["asset"]["type"] == "video"

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
    imported = next(
        item
        for item in document.assets.items
        if item.source.library is not None
        and item.source.library.asset_id == MOTION_ID
    )
    assert imported.source.relative_path.startswith("assets/library/video/")


def test_structured_motion_graphic_is_rejected(
    tmp_path, sqlite_factory, storage, editing_service, project_media
) -> None:
    project_id, _ = project_media
    importer = AssetImporter(
        catalog=_StubOverlayCatalog(
            MOTION_ID,
            "Structured Motion",
            "json",
            "motion.json",
            "application/json",
            asset_type="motion_graphics",
            kind="structured",
        ),
        client=_StubOverlayClient(b"{}"),
        storage=storage,
        editing_service=editing_service,
        settings=_importer_settings(tmp_path / "asset_library"),
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        with pytest.raises(AssetLibraryUnsupportedError):
            importer.import_asset(db, project, MOTION_ID)


def test_asset_library_api_effect_install(
    api_client,
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    tmp_path,
    monkeypatch,
) -> None:
    from app.main import app

    project_id, _ = project_media
    library_dir = tmp_path / "asset_library"
    editing_service = EditingService(
        storage=storage,
        config=editing_config,
        lock_timeout_seconds=0.5,
        max_document_bytes=1024 * 1024,
    )
    importer = _effect_importer(
        _StubManifestCatalog(
            FILTER_ID, "filters", "Test Filter", FILTER_MANIFEST
        ),
        _StubManifestClient(FILTER_MANIFEST),
        storage,
        editing_service,
        library_dir,
    )
    app.dependency_overrides[get_asset_importer] = lambda: importer
    monkeypatch.setattr(
        "app.asset_library.routes.get_settings",
        lambda: SimpleNamespace(asset_library_dir=library_dir),
    )

    imported = api_client.post(
        f"/api/projects/{project_id}/asset-library/import",
        json={"library_asset_id": FILTER_ID},
    )
    assert imported.status_code == 200
    payload = imported.json()
    assert payload["kind"] == "effect"
    assert payload["effect"]["type"] == "test_filter"

    installs = api_client.get("/api/asset-library/installs")
    assert installs.status_code == 200
    assert (
        installs.json()["filters"]["test_filter"]["library_asset_id"]
        == FILTER_ID
    )


def test_asset_library_api_search_and_import(
    api_client, sqlite_factory, storage, editing_config, project_media
) -> None:
    from app.main import app

    project_id, _ = project_media
    # The search endpoint only needs the catalog; the import endpoint needs an
    # importer bound to the same test storage/database fixtures.
    _configure_asset_runtime(storage.root.parent)
    search_catalog = AssetCatalog(
        client=_StubUpstream(),
        settings=SimpleNamespace(
            asset_library_cache_dir=storage.root.parent / "asset-cache",
            asset_library_cache_ttl_seconds=300,
            api_prefix="/api",
        ),
    )
    editing_service = EditingService(
        storage=storage,
        config=editing_config,
        lock_timeout_seconds=0.5,
        max_document_bytes=1024 * 1024,
    )
    importer = AssetImporter(
        catalog=_StubCatalog(),
        client=_StubClient(),
        storage=storage,
        editing_service=editing_service,
        settings=_importer_settings(),
    )
    app.dependency_overrides[get_asset_catalog] = lambda: search_catalog
    app.dependency_overrides[get_asset_importer] = lambda: importer

    search = api_client.get("/api/asset-library/assets?type=bgm")
    assert search.status_code == 200
    assert search.json()["total"] == 1

    imported = api_client.post(
        f"/api/projects/{project_id}/asset-library/import",
        json={"library_asset_id": BGM_ID},
    )
    assert imported.status_code == 200
    payload = imported.json()
    assert payload["kind"] == "asset"
    assert payload["asset"]["type"] == "audio"

class _StubClientV2:
    def download_content(self, asset_id: str, *, max_bytes: int):
        return AUDIO_BYTES + b"v2", {"content-type": "audio/mpeg"}


def test_reimport_bgm_with_replace_keeps_ids(
    sqlite_factory, storage, editing_service, project_media
) -> None:
    import hashlib

    project_id, _ = project_media
    first_importer = AssetImporter(
        catalog=_StubCatalog(),
        client=_StubClient(),
        storage=storage,
        editing_service=editing_service,
        settings=_importer_settings(),
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        first = first_importer.import_asset(db, project, BGM_ID)
        media_id = first["asset"]["media_id"]
        old_media = db.get(MediaFile, media_id)
        assert old_media is not None
        old_path = old_media.file_path

    replacement_importer = AssetImporter(
        catalog=_StubCatalog(),
        client=_StubClientV2(),
        storage=storage,
        editing_service=editing_service,
        settings=_importer_settings(),
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        replaced = replacement_importer.import_asset(
            db, project, BGM_ID, replace=True
        )

    assert replaced["replaced"] is True
    assert replaced["already_imported"] is False
    assert replaced["asset"]["id"] == first["asset"]["id"]
    assert replaced["asset"]["media_id"] == media_id
    expected_sha = hashlib.sha256(AUDIO_BYTES + b"v2").hexdigest()
    assert replaced["asset"]["library"]["sha256"] == expected_sha

    with sqlite_factory() as db:
        media = db.get(MediaFile, media_id)
        assert media is not None
        assert media.file_path != old_path
        assert (storage.project_dir(project_id) / media.file_path).is_file()
    assert not (storage.project_dir(project_id) / old_path).exists()
