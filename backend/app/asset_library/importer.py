from __future__ import annotations

import hashlib
import io
import json
import logging
import shutil
import uuid
import xml.etree.ElementTree as ET
import zipfile
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

from fontTools.ttLib import TTFont
from PIL import Image, ImageFont
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.asset_library.catalog import AssetCatalog
from app.asset_library.client import AssetLibraryClient
from app.asset_library.installs import InstallRegistry
from app.core.config import Settings
from app.asset_library.index_store import record_asset_usage
from app.services.vector_cache import invalidate_project
from app.core.exceptions import (
    AssetLibraryInvalidContentError,
    AssetLibraryNotFoundError,
    AssetLibraryUnsupportedError,
)
from app.editing.bootstrap import _probe_duration_ms
from app.editing.ids import new_id
from app.editing.projection import build_asset_read, build_font_read
from app.editing.schema import (
    AssetAnalysis,
    AssetProbe,
    AssetSource,
    EditingAsset,
    EditingFont,
    LibrarySource,
)
from app.editing.service import EditingService
from app.editing.time import utc_now_iso
from app.effect_library.registry import (
    PACKAGE_ROOT,
    EffectLibrary,
    get_effect_library,
)
from app.effect_library.schemas import (
    FilterManifest,
    TransitionManifest,
)
from app.models.media_file import MediaFile
from app.rendering.art_text import extract_art_text
from app.models.project import Project
from app.services.asset_content_service import AssetContentService
from app.storage.local import LocalStorageService

logger = logging.getLogger(__name__)

_AUDIO_TYPES = {"bgm", "sfx"}
_AUDIO_SUFFIXES = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"}
_AUDIO_MIME = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
}
# ``LocalStorageService._looks_like_audio`` implements these containers.
_HEADER_CHECKED = {".mp3", ".wav", ".m4a", ".aac"}

_FONT_SUFFIXES = {".ttf", ".otf", ".woff", ".woff2"}
_FONT_MIME = {
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}

_EFFECT_TYPES = {"filters", "transitions"}

_OVERLAY_VIDEO_SUFFIXES = {".mp4", ".mov", ".webm", ".m4v"}
_OVERLAY_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"}
_MOTION_GRAPHIC_SUFFIXES = {".mp4", ".mov", ".webm", ".gif"}
_OVERLAY_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".gif": "image/gif",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".m4v": "video/mp4",
}

# Common display-name → internal-family aliases used by the art-text
# templates. The online font assets may be named in either language.
_FONT_ALIASES = {
    "思源黑体": ["Source Han Sans SC", "Noto Sans SC"],
    "思源宋体": ["Source Han Serif SC", "Noto Serif SC"],
    "微软雅黑": ["Microsoft YaHei"],
    "苹方": ["PingFang SC"],
    "站酷庆科黄油体": ["ZCOOL QingKe HuangYou"],
    "霞鹜文楷": ["LXGW WenKai"],
    "马善政毛笔楷书": ["Ma Shan Zheng"],
}
_MAX_MANIFEST_BYTES = 512 * 1024
_MAX_BUNDLE_BYTES = 50 * 1024 * 1024
_MAX_BUNDLE_FILES = 100
_BUNDLE_ROOTS = {"filters", "transitions", "luts"}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _audio_suffix(raw: dict[str, Any], card_format: str | None) -> str:
    if card_format:
        suffix = f".{card_format.strip().lower().lstrip('.')}"
        if suffix in _AUDIO_SUFFIXES:
            return suffix
    filename = raw.get("filename")
    if isinstance(filename, str):
        suffix = Path(filename).suffix.lower()
        if suffix in _AUDIO_SUFFIXES:
            return suffix
    raise AssetLibraryInvalidContentError("在线音频格式不受支持")


def _font_suffix(raw: dict[str, Any], card_format: str | None) -> str:
    if card_format:
        suffix = f".{card_format.strip().lower().lstrip('.')}"
        if suffix in _FONT_SUFFIXES:
            return suffix
    filename = raw.get("filename")
    if isinstance(filename, str):
        suffix = Path(filename).suffix.lower()
        if suffix in _FONT_SUFFIXES:
            return suffix
    raise AssetLibraryInvalidContentError("在线字体格式不受支持")


def _renderable_font(data: bytes, suffix: str) -> tuple[bytes, str]:
    """Convert WOFF/WOFF2 to raw TTF/OTF for resvg.

    resvg/fontdb only accepts raw sfnt fonts. The browser can read WOFF2, but
    using one file for both preview and export keeps them consistent.
    """

    if suffix not in {".woff", ".woff2"}:
        return data, suffix
    try:
        font = TTFont(BytesIO(data))
        is_cff = "CFF " in font or "CFF2" in font
        font.flavor = None
        output = BytesIO()
        font.save(output)
    except Exception as exc:
        raise AssetLibraryInvalidContentError(
            "字体文件转换失败，请改用 TTF/OTF 字体"
        ) from exc
    return output.getvalue(), ".otf" if is_cff else ".ttf"


def _overlay_suffix(raw: dict[str, Any], card_format: str | None) -> str:
    candidates: list[str] = []
    if card_format:
        candidates.append(f".{card_format.strip().lower().lstrip('.')}")
    filename = raw.get("filename")
    if isinstance(filename, str):
        candidates.append(Path(filename).suffix.lower())
    for suffix in candidates:
        if suffix in _OVERLAY_IMAGE_SUFFIXES or suffix in _OVERLAY_VIDEO_SUFFIXES:
            return suffix
    raise AssetLibraryInvalidContentError("在线叠加素材格式不受支持")


def _dimension(value: Any, fallback: int) -> int:
    if value is None:
        return fallback
    text = str(value).strip().lower().replace("px", "")
    try:
        return max(1, int(round(float(text))))
    except ValueError:
        return fallback


def _svg_size(data: bytes) -> tuple[int, int]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise AssetLibraryInvalidContentError("叠加 SVG 解析失败") from exc
    width = _dimension(root.get("width"), 0)
    height = _dimension(root.get("height"), 0)
    view_box = root.get("viewBox")
    if view_box:
        parts = view_box.replace(",", " ").split()
        if len(parts) == 4:
            try:
                width = max(1, int(round(float(parts[2]))))
                height = max(1, int(round(float(parts[3]))))
            except ValueError:
                pass
    return width or 1200, height or 400


def _with_suffix(raw: dict[str, Any], suffix: str) -> str:
    filename = raw.get("filename") or f"asset{suffix}"
    if not str(filename).lower().endswith(suffix):
        filename = f"{Path(str(filename)).stem}{suffix}"
    return str(filename)


def _extra(raw: dict[str, Any]) -> dict[str, Any]:
    extra = raw.get("extra")
    return extra if isinstance(extra, dict) else {}


def _library_source(
    raw: dict[str, Any], *, asset_type: str, digest: str
) -> LibrarySource:
    extra = _extra(raw)
    version = (
        raw.get("version")
        or raw.get("manifest_version")
        or extra.get("version")
    )
    return LibrarySource(
        asset_id=str(raw.get("id") or ""),
        type=asset_type,
        version=str(version) if version else None,
        sha256=digest,
        license=str(extra["license"]) if extra.get("license") else None,
        attribution=(
            str(extra["attribution"]) if extra.get("attribution") else None
        ),
        original_url=(
            str(raw["content_url"]) if raw.get("content_url") else None
        ),
    )


class AssetImporter:
    """Download a catalog asset and turn it into a normal project resource."""

    def __init__(
        self,
        *,
        catalog: AssetCatalog,
        client: AssetLibraryClient,
        storage: LocalStorageService,
        editing_service: EditingService,
        settings: Settings,
        proxy_service: Any | None = None,
    ) -> None:
        self.catalog = catalog
        self.client = client
        self.storage = storage
        self.editing_service = editing_service
        self.settings = settings
        self.proxy_service = proxy_service
        self.asset_content = AssetContentService(
            storage, editing_service, settings, proxy_service=proxy_service
        )

    def import_asset(
        self,
        db: Session,
        project: Project,
        library_asset_id: str,
        *,
        replace: bool = False,
    ) -> dict[str, Any]:
        result = self._import_asset_impl(
            db, project, library_asset_id, replace=replace
        )
        asset_type: str | None = None
        try:
            raw = self.catalog.get_raw(library_asset_id)
            asset_type = str(raw.get("type") or "") or None
        except Exception:  # noqa: BLE001 - usage bookkeeping must not fail import
            asset_type = None
        record_asset_usage(
            db,
            library_asset_id=library_asset_id,
            project_id=project.id,
            asset_type=asset_type,
        )
        return result

    def _import_asset_impl(
        self,
        db: Session,
        project: Project,
        library_asset_id: str,
        *,
        replace: bool = False,
    ) -> dict[str, Any]:
        raw = self.catalog.get_raw(library_asset_id)
        asset_type = str(raw.get("type") or "")

        if (
            asset_type not in _AUDIO_TYPES
            and asset_type not in {"fonts", "art_text", "overlays", "motion_graphics"}
            and asset_type not in _EFFECT_TYPES
        ):
            raise AssetLibraryUnsupportedError(
                f"「{raw.get('name') or library_asset_id}」是 {asset_type} 素材，"
                "该类型的导入将在后续阶段开放"
            )

        card = self.catalog.get_card(library_asset_id)
        if asset_type in _EFFECT_TYPES:
            return self._import_effect(db, project, raw, card)

        document = self.editing_service.ensure_document(db, project).document

        if asset_type in {"art_text", "overlays", "motion_graphics"}:
            existing = next(
                (
                    asset
                    for asset in document.assets.items
                    if asset.source.library is not None
                    and asset.source.library.asset_id == library_asset_id
                ),
                None,
            )
            if existing is not None:
                if replace and asset_type in {
                    "overlays",
                    "motion_graphics",
                }:
                    return self._replace_media_asset(
                        db, project, existing, raw, card
                    )
                return {
                    "kind": "asset",
                    "library_asset_id": library_asset_id,
                    "already_imported": True,
                    "asset": build_asset_read(
                        existing, document, self.storage
                    ).model_dump(mode="json"),
                }
            if asset_type == "art_text":
                return self._import_art_text(db, project, raw, card)
            if asset_type == "overlays":
                return self._import_overlay(db, project, raw, card)
            return self._import_motion_graphic(db, project, raw, card)

        if asset_type in _AUDIO_TYPES:
            existing = next(
                (
                    asset
                    for asset in document.assets.items
                    if asset.source.library is not None
                    and asset.source.library.asset_id == library_asset_id
                ),
                None,
            )
            if existing is not None:
                if replace:
                    return self._replace_audio_asset(
                        db, project, existing, raw, card
                    )
                return {
                    "kind": "asset",
                    "library_asset_id": library_asset_id,
                    "already_imported": True,
                    "asset": build_asset_read(
                        existing, document, self.storage
                    ).model_dump(mode="json"),
                }
            return self._import_audio(db, project, raw, card)

        existing_font = next(
            (
                font
                for font in document.fonts
                if font.library is not None
                and font.library.asset_id == library_asset_id
            ),
            None,
        )
        if existing_font is not None:
            return {
                "kind": "font",
                "library_asset_id": library_asset_id,
                "already_imported": True,
                "font": build_font_read(
                    existing_font, document.project_id
                ).model_dump(mode="json"),
            }
        return self._import_font(db, project, raw, card)

    # --- Audio -----------------------------------------------------------

    def _import_audio(
        self,
        db: Session,
        project: Project,
        raw: dict[str, Any],
        card,
    ) -> dict[str, Any]:
        asset_type = str(card.type)
        suffix = _audio_suffix(raw, card.format)
        filename = _with_suffix(raw, suffix)

        data, _headers = self.client.download_content(
            card.id, max_bytes=self.settings.asset_library_max_bytes
        )
        if not data:
            raise AssetLibraryInvalidContentError("在线音频内容为空")

        if suffix in _HEADER_CHECKED and not LocalStorageService._looks_like_audio(
            data[:32], suffix
        ):
            raise AssetLibraryInvalidContentError(
                "在线音频内容与文件格式不匹配"
            )

        kind = "bgm" if asset_type == "bgm" else "sfx"
        stored = self.storage.save_library_file(
            project.id,
            data,
            file_name=filename,
            kind=kind,
            media_type=_AUDIO_MIME.get(suffix, "application/octet-stream"),
        )
        digest = _sha256(data)

        media = MediaFile(
            project_id=project.id,
            file_name=stored.file_name,
            file_path=stored.relative_path,
            file_type="audio",
            file_size=stored.size,
        )
        try:
            db.add(media)
            db.commit()
            invalidate_project(project.id)
            db.refresh(media)
        except Exception:
            db.rollback()
            self.storage.remove_relative_file(project.id, stored.relative_path)
            logger.exception("Failed to persist imported audio media")
            raise

        now = utc_now_iso()
        asset = EditingAsset(
            id=new_id("ast"),
            type="audio",
            name=card.name,
            source=AssetSource(
                kind="library",
                media_id=media.id,
                relative_path=stored.relative_path,
                sha256=digest,
                size_bytes=stored.size,
                probe=AssetProbe(
                    duration_ms=card.duration_ms,
                    has_audio=True,
                ),
                library=_library_source(
                    raw, asset_type=asset_type, digest=digest
                ),
            ),
            analysis=AssetAnalysis(status="missing"),
            text=None,
            tags=list(card.tags),
            rating=None,
            flag=None,
            notes=[],
            marked_ranges=[],
            created_at=now,
            updated_at=now,
        )

        try:
            result = self.editing_service.add_library_asset(
                db, project, asset
            )
        except Exception:
            logger.exception("Failed to attach imported asset to the project")
            try:
                db.delete(media)
                db.commit()
            except Exception:
                db.rollback()
            self.storage.remove_relative_file(project.id, stored.relative_path)
            raise

        created = result.document
        stored_asset = next(
            (
                item
                for item in created.assets.items
                if item.source.library is not None
                and item.source.library.asset_id == card.id
            ),
            asset,
        )
        self.editing_service.mark_project_editing(db, project)
        return {
            "kind": "asset",
            "library_asset_id": card.id,
            "already_imported": bool(
                (result.payload or {}).get("already_imported")
            ),
            "asset": build_asset_read(
                stored_asset, created, self.storage
            ).model_dump(mode="json"),
        }

    def _replace_audio_asset(
        self,
        db: Session,
        project: Project,
        existing,
        raw: dict[str, Any],
        card,
    ) -> dict[str, Any]:
        asset_type = str(card.type)
        suffix = _audio_suffix(raw, card.format)
        filename = _with_suffix(raw, suffix)
        data, _headers = self.client.download_content(
            card.id, max_bytes=self.settings.asset_library_max_bytes
        )
        if not data:
            raise AssetLibraryInvalidContentError("在线音频内容为空")
        if suffix in _HEADER_CHECKED and not LocalStorageService._looks_like_audio(
            data[:32], suffix
        ):
            raise AssetLibraryInvalidContentError(
                "在线音频内容与文件格式不匹配"
            )
        digest = _sha256(data)
        kind = "bgm" if asset_type == "bgm" else "sfx"
        result = self.asset_content.replace_library_bytes(
            db,
            project,
            existing,
            data=data,
            file_name=filename,
            kind=kind,
            media_type=_AUDIO_MIME.get(suffix, "application/octet-stream"),
            new_type="audio",
            probe=None,
            sha256=digest,
            name=card.name,
            library=_library_source(
                raw, asset_type=asset_type, digest=digest
            ),
            clamp=True,
        )
        return self._replace_result(db, project, card, result)

    def _replace_media_asset(
        self,
        db: Session,
        project: Project,
        existing,
        raw: dict[str, Any],
        card,
    ) -> dict[str, Any]:
        library_type = (
            "motion_graphics"
            if str(card.type) == "motion_graphics"
            else "overlays"
        )
        suffix = _overlay_suffix(raw, card.format)
        filename = _with_suffix(raw, suffix)
        data, _headers = self.client.download_content(
            card.id, max_bytes=self.settings.asset_library_max_bytes
        )
        if not data:
            raise AssetLibraryInvalidContentError("在线叠加素材为空")
        is_video = suffix in _OVERLAY_VIDEO_SUFFIXES
        if (
            is_video
            and suffix in {".mp4", ".mov", ".m4v"}
            and not LocalStorageService._looks_like_video(data[:32], suffix)
        ):
            raise AssetLibraryInvalidContentError(
                "在线视频叠加内容与文件格式不匹配"
            )
        digest = _sha256(data)
        result = self.asset_content.replace_library_bytes(
            db,
            project,
            existing,
            data=data,
            file_name=filename,
            kind="video" if is_video else "image",
            media_type=_OVERLAY_MIME.get(
                suffix, "application/octet-stream"
            ),
            new_type="video" if is_video else "image",
            probe=None,
            sha256=digest,
            name=card.name,
            library=_library_source(
                raw, asset_type=library_type, digest=digest
            ),
            clamp=True,
        )
        return self._replace_result(db, project, card, result)

    def _replace_result(
        self, db: Session, project: Project, card, result
    ) -> dict[str, Any]:
        self.editing_service.mark_project_editing(db, project)
        return {
            "kind": "asset",
            "library_asset_id": card.id,
            "already_imported": False,
            "asset": build_asset_read(
                result.asset, result.document, self.storage
            ).model_dump(mode="json"),
            "replaced": True,
            "warnings": result.warnings,
            "affected_item_ids": result.affected_item_ids,
        }

    # --- Fonts -----------------------------------------------------------

    def _import_font(
        self,
        db: Session,
        project: Project,
        raw: dict[str, Any],
        card,
    ) -> dict[str, Any]:
        suffix = _font_suffix(raw, card.format)

        data, _headers = self.client.download_content(
            card.id, max_bytes=self.settings.asset_library_max_bytes
        )
        if not data:
            raise AssetLibraryInvalidContentError("在线字体内容为空")

        data, suffix = _renderable_font(data, suffix)
        filename = _with_suffix(raw, suffix)

        try:
            probe = ImageFont.truetype(BytesIO(data), 40)
            pil_family, _style = probe.getname()
        except OSError as exc:
            raise AssetLibraryInvalidContentError(
                "在线字体文件无法解析，可能不是有效的 TTF/OTF/WOFF 字体"
            ) from exc

        stored = self.storage.save_library_file(
            project.id,
            data,
            file_name=filename,
            kind="font",
            media_type=_FONT_MIME.get(suffix, "application/octet-stream"),
        )
        digest = _sha256(data)
        extra = _extra(raw)
        # resvg matches the family embedded in the font file, so prefer the
        # PIL-read internal family over the library's display metadata.
        family = str(pil_family or extra.get("family") or card.name)
        now = utc_now_iso()
        font = EditingFont(
            id=new_id("fnt"),
            name=card.name,
            family=family,
            relative_path=stored.relative_path,
            format=suffix.lstrip("."),
            size_bytes=stored.size,
            sha256=digest,
            license=(
                str(extra["license"]) if extra.get("license") else None
            ),
            attribution=(
                str(extra["attribution"]) if extra.get("attribution") else None
            ),
            library=_library_source(
                raw, asset_type="fonts", digest=digest
            ),
            created_at=now,
            updated_at=now,
        )

        try:
            result = self.editing_service.add_font(db, project, font)
        except Exception:
            logger.exception("Failed to attach imported font to the project")
            self.storage.remove_relative_file(project.id, stored.relative_path)
            raise

        created = result.document
        stored_font = next(
            (
                item
                for item in created.fonts
                if item.library is not None
                and item.library.asset_id == card.id
            ),
            font,
        )
        self.editing_service.mark_project_editing(db, project)
        return {
            "kind": "font",
            "library_asset_id": card.id,
            "already_imported": bool(
                (result.payload or {}).get("already_imported")
            ),
            "font": build_font_read(
                stored_font, created.project_id
            ).model_dump(mode="json"),
        }

    # --- Art text --------------------------------------------------------

    @staticmethod
    def _pick_font(items, family: str):
        needle = family.strip().casefold()
        for item in items:
            if (item.family or "").strip().casefold() == needle:
                return item
        for item in items:
            haystack = f"{item.name} {item.family or ''}".casefold()
            if needle in haystack:
                return item
        return None

    def _search_font(self, family: str):
        names = [family, *_FONT_ALIASES.get(family, [])]
        for name in names:
            try:
                search = self.catalog.search(
                    asset_type="fonts", q=name, page_size=20
                )
            except Exception:
                continue
            candidate = self._pick_font(search.items, name)
            if candidate is not None:
                return candidate
        return None

    def _import_overlay(
        self,
        db: Session,
        project: Project,
        raw: dict[str, Any],
        card,
    ) -> dict[str, Any]:
        return self._import_media_asset(
            db,
            project,
            raw,
            card,
            library_type="overlays",
            gif_as_video=False,
        )

    def _import_motion_graphic(
        self,
        db: Session,
        project: Project,
        raw: dict[str, Any],
        card,
    ) -> dict[str, Any]:
        if str(card.kind) == "structured":
            raise AssetLibraryUnsupportedError(
                "结构化动态图形暂不支持，请上传 mp4/mov/webm/gif 文件"
            )
        return self._import_media_asset(
            db,
            project,
            raw,
            card,
            library_type="motion_graphics",
            # GIF stays an image asset: browsers can animate it in preview;
            # export uses the first frame. Video formats animate end-to-end.
            gif_as_video=False,
        )

    def _import_media_asset(
        self,
        db: Session,
        project: Project,
        raw: dict[str, Any],
        card,
        *,
        library_type: str,
        gif_as_video: bool,
    ) -> dict[str, Any]:
        suffix = _overlay_suffix(raw, card.format)
        if (
            library_type == "motion_graphics"
            and suffix not in _MOTION_GRAPHIC_SUFFIXES
        ):
            raise AssetLibraryInvalidContentError(
                "动态图形只支持 mp4/mov/webm/gif"
            )
        filename = _with_suffix(raw, suffix)

        data, _headers = self.client.download_content(
            card.id, max_bytes=self.settings.asset_library_max_bytes
        )
        if not data:
            raise AssetLibraryInvalidContentError("在线叠加素材为空")

        is_video = suffix in _OVERLAY_VIDEO_SUFFIXES or (
            gif_as_video and suffix == ".gif"
        )
        width: int | None = None
        height: int | None = None
        duration_ms: int | None = None

        if is_video:
            if (
                suffix in {".mp4", ".mov", ".m4v"}
                and not LocalStorageService._looks_like_video(
                    data[:32], suffix
                )
            ):
                raise AssetLibraryInvalidContentError(
                    "在线视频叠加内容与文件格式不匹配"
                )
        elif suffix == ".svg":
            width, height = _svg_size(data)
        else:
            try:
                with Image.open(BytesIO(data)) as image:
                    width, height = image.size
            except OSError as exc:
                raise AssetLibraryInvalidContentError(
                    "在线图片叠加文件无法解析"
                ) from exc

        stored = self.storage.save_library_file(
            project.id,
            data,
            file_name=filename,
            kind="video" if is_video else "image",
            media_type=_OVERLAY_MIME.get(
                suffix, "application/octet-stream"
            ),
        )
        digest = _sha256(data)

        media = MediaFile(
            project_id=project.id,
            file_name=stored.file_name,
            file_path=stored.relative_path,
            file_type="video" if is_video else "image",
            file_size=stored.size,
            content_sha256=digest,
        )
        try:
            db.add(media)
            db.commit()
            invalidate_project(project.id)
            db.refresh(media)
        except Exception:
            db.rollback()
            self.storage.remove_relative_file(project.id, stored.relative_path)
            logger.exception("Failed to persist imported overlay media")
            raise

        if is_video:
            try:
                path = self.storage.resolve_project_relative_path(
                    project.id, stored.relative_path
                )
            except Exception:
                path = None
            duration_ms = _probe_duration_ms(
                path, getattr(self.settings, "ffprobe_bin", None)
            )

        now = utc_now_iso()
        asset = EditingAsset(
            id=new_id("ast"),
            type="video" if is_video else "image",
            name=card.name,
            source=AssetSource(
                kind="library",
                media_id=media.id,
                relative_path=stored.relative_path,
                sha256=digest,
                size_bytes=stored.size,
                probe=AssetProbe(
                    duration_ms=duration_ms,
                    width=width,
                    height=height,
                    has_audio=None if is_video else False,
                ),
                library=_library_source(
                    raw, asset_type=library_type, digest=digest
                ),
            ),
            analysis=AssetAnalysis(status="missing"),
            text=None,
            tags=list(card.tags),
            rating=None,
            flag=None,
            notes=[],
            marked_ranges=[],
            created_at=now,
            updated_at=now,
        )
        try:
            result = self.editing_service.add_library_asset(
                db, project, asset
            )
        except Exception:
            logger.exception("Failed to attach imported overlay to project")
            try:
                db.delete(media)
                db.commit()
            except Exception:
                db.rollback()
            self.storage.remove_relative_file(project.id, stored.relative_path)
            raise

        created = result.document
        stored_asset = next(
            (
                item
                for item in created.assets.items
                if item.source.library is not None
                and item.source.library.asset_id == card.id
            ),
            asset,
        )
        self.editing_service.mark_project_editing(db, project)
        if is_video:
            self._schedule_proxy(project.id, media.id, stored.relative_path, digest)
        return {
            "kind": "asset",
            "library_asset_id": card.id,
            "already_imported": bool(
                (result.payload or {}).get("already_imported")
            ),
            "asset": build_asset_read(
                stored_asset, created, self.storage
            ).model_dump(mode="json"),
        }

    def _schedule_proxy(
        self,
        project_id: str,
        media_id: str,
        relative_path: str,
        content_sha256: str,
    ) -> None:
        if self.proxy_service is None:
            return
        try:
            self.proxy_service.schedule(
                project_id,
                media_id,
                relative_path=relative_path,
                file_type="video",
                content_sha256=content_sha256,
            )
        except Exception:  # noqa: BLE001 - proxy is best-effort preview work
            logger.warning(
                "Failed to schedule preview proxy for %s/%s",
                project_id,
                media_id,
                exc_info=True,
            )

    def _import_art_text(
        self,
        db: Session,
        project: Project,
        raw: dict[str, Any],
        card,
    ) -> dict[str, Any]:
        data, _headers = self.client.download_content(
            card.id, max_bytes=self.settings.asset_library_max_bytes
        )
        if not data:
            raise AssetLibraryInvalidContentError("在线艺术字模板为空")
        try:
            meta = extract_art_text(data)
        except ET.ParseError as exc:
            raise AssetLibraryInvalidContentError(
                "艺术字模板不是有效 SVG"
            ) from exc

        warnings: list[str] = []
        font_records: list[dict[str, Any]] = []
        for family in meta.get("families", []):
            candidate = self._search_font(family)
            if candidate is None:
                warnings.append(f"字体「{family}」未在在线素材库找到")
                font_records.append({"family": family, "missing": True})
                continue

            current = self.editing_service.ensure_document(db, project).document
            existing = next(
                (
                    font
                    for font in current.fonts
                    if font.library is not None
                    and font.library.asset_id == candidate.id
                ),
                None,
            )
            if existing is not None:
                font_records.append(
                    {
                        "family": family,
                        "project_font_id": existing.id,
                        "project_font_family": existing.family,
                        "library_asset_id": candidate.id,
                    }
                )
                continue
            try:
                font_raw = self.catalog.get_raw(candidate.id)
                imported = self._import_font(
                    db, project, font_raw, candidate
                )
                font_records.append(
                    {
                        "family": family,
                        "project_font_id": imported["font"]["id"],
                        "project_font_family": imported["font"]["family"],
                        "library_asset_id": candidate.id,
                    }
                )
            except Exception as exc:
                logger.warning(
                    "Failed to import font %s for art text %s",
                    family,
                    card.id,
                    exc_info=True,
                )
                warnings.append(f"字体「{family}」导入失败：{exc}")
                font_records.append({"family": family, "missing": True})

        meta["fonts"] = font_records
        meta["warnings"] = warnings

        suffix = ".svg"
        filename = _with_suffix(raw, suffix)
        stored = self.storage.save_library_file(
            project.id,
            data,
            file_name=filename,
            kind="art_text",
            media_type="image/svg+xml",
        )
        digest = _sha256(data)

        media = MediaFile(
            project_id=project.id,
            file_name=stored.file_name,
            file_path=stored.relative_path,
            file_type="art_text",
            file_size=stored.size,
        )
        try:
            db.add(media)
            db.commit()
            invalidate_project(project.id)
            db.refresh(media)
        except Exception:
            db.rollback()
            self.storage.remove_relative_file(project.id, stored.relative_path)
            logger.exception("Failed to persist imported art-text media")
            raise

        canvas = meta.get("canvas") if isinstance(meta.get("canvas"), dict) else {}
        now = utc_now_iso()
        asset = EditingAsset(
            id=new_id("ast"),
            type="art_text",
            name=card.name,
            source=AssetSource(
                kind="library",
                media_id=media.id,
                relative_path=stored.relative_path,
                sha256=digest,
                size_bytes=stored.size,
                probe=AssetProbe(
                    width=int(canvas.get("width") or 1200),
                    height=int(canvas.get("height") or 400),
                    has_audio=False,
                ),
                library=_library_source(
                    raw, asset_type="art_text", digest=digest
                ),
            ),
            analysis=AssetAnalysis(status="missing"),
            text=meta,
            tags=list(card.tags),
            rating=None,
            flag=None,
            notes=[],
            marked_ranges=[],
            created_at=now,
            updated_at=now,
        )
        try:
            result = self.editing_service.add_library_asset(
                db, project, asset
            )
        except Exception:
            logger.exception("Failed to attach imported art text to project")
            try:
                db.delete(media)
                db.commit()
            except Exception:
                db.rollback()
            self.storage.remove_relative_file(project.id, stored.relative_path)
            raise

        created = result.document
        stored_asset = next(
            (
                item
                for item in created.assets.items
                if item.source.library is not None
                and item.source.library.asset_id == card.id
            ),
            asset,
        )
        self.editing_service.mark_project_editing(db, project)
        return {
            "kind": "asset",
            "library_asset_id": card.id,
            "already_imported": bool(
                (result.payload or {}).get("already_imported")
            ),
            "asset": build_asset_read(
                stored_asset, created, self.storage
            ).model_dump(mode="json"),
        }

    # --- Effects ---------------------------------------------------------

    def _import_effect(
        self,
        db: Session,
        project: Project,
        raw: dict[str, Any],
        card,
    ) -> dict[str, Any]:
        registry = InstallRegistry(self.settings.asset_library_dir)
        existing = registry.find_by_library_asset(card.id)
        if existing is not None:
            kind, effect_id, _record = existing
            return {
                "kind": "effect",
                "library_asset_id": card.id,
                "already_imported": True,
                "effect": {
                    "type": effect_id,
                    "label": card.name,
                    "installed": True,
                },
            }

        asset_type = str(card.type)
        bundle_url = f"/assets/{quote(card.id)}/bundle"
        manifest_url = f"/assets/{quote(card.id)}/manifest"

        data: bytes | None = None
        from_bundle = False
        try:
            candidate = self.client.download_bytes(
                bundle_url, max_bytes=_MAX_BUNDLE_BYTES
            )
        except AssetLibraryNotFoundError:
            candidate = None
        if candidate is not None and zipfile.is_zipfile(io.BytesIO(candidate)):
            data = candidate
            from_bundle = True
        if data is None:
            try:
                data = self.client.download_bytes(
                    manifest_url, max_bytes=_MAX_MANIFEST_BYTES
                )
            except AssetLibraryNotFoundError as exc:
                raise AssetLibraryInvalidContentError(
                    "该效果没有可下载的 manifest"
                ) from exc
            from_bundle = False

        kind, effect_id, label, version, files = self._install_effect(
            asset_type=asset_type,
            library_asset_id=card.id,
            data=data,
            from_bundle=from_bundle,
        )
        registry.record(
            kind,
            effect_id,
            library_asset_id=card.id,
            version=version,
            sha256=_sha256(data),
            installed_at=utc_now_iso(),
            files=files,
        )
        return {
            "kind": "effect",
            "library_asset_id": card.id,
            "already_imported": False,
            "effect": {
                "type": effect_id,
                "label": label,
                "installed": True,
            },
        }

    def _install_effect(
        self,
        *,
        asset_type: str,
        library_asset_id: str,
        data: bytes,
        from_bundle: bool,
    ) -> tuple[str, str, str, str | None, list[str]]:
        root = Path(self.settings.asset_library_dir)
        root.mkdir(parents=True, exist_ok=True)
        temp_root = root / f".tmp_install_{uuid.uuid4().hex}"
        temp_root.mkdir(parents=True, exist_ok=False)
        try:
            if from_bundle:
                self._extract_bundle(data, temp_root)
                kind, effect_id, label, version = self._effect_from_bundle(
                    temp_root, asset_type
                )
            else:
                kind, effect_id, label, version = self._parse_effect_manifest(
                    asset_type, data
                )
                target = temp_root / kind / f"{effect_id}.json"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)

            self._validate_effect_dir(temp_root, asset_type, effect_id)

            registry = InstallRegistry(root)
            occupied = registry.find_by_effect(kind, effect_id)
            if (
                occupied is not None
                and occupied.get("library_asset_id") != library_asset_id
            ):
                raise AssetLibraryInvalidContentError(
                    f"效果 ID 已被其他素材占用：{effect_id}"
                )

            files: list[str] = []
            created_files: list[str] = []
            try:
                for path in sorted(temp_root.rglob("*")):
                    if not path.is_file():
                        continue
                    relative = path.relative_to(temp_root)
                    destination = root / relative
                    if destination.exists():
                        # Shared LUT files are safe to reuse when bytes match.
                        if (
                            relative.parts[0] == "luts"
                            and _sha256(destination.read_bytes())
                            == _sha256(path.read_bytes())
                        ):
                            files.append(relative.as_posix())
                            continue
                        raise AssetLibraryInvalidContentError(
                            f"本地已存在同名文件：{relative.as_posix()}"
                        )
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, destination)
                    files.append(relative.as_posix())
                    created_files.append(relative.as_posix())
            except Exception:
                for relative in created_files:
                    (root / relative).unlink(missing_ok=True)
                raise

            verify = EffectLibrary(
                filters_dirs=[
                    PACKAGE_ROOT / "manifests" / "filters",
                    root / "filters",
                ],
                transitions_dirs=[
                    PACKAGE_ROOT / "manifests" / "transitions",
                    root / "transitions",
                ],
            )
            verify.ensure_loaded()
            collection = (
                verify.filters
                if asset_type == "filters"
                else verify.transitions
            )
            spec = collection.get(effect_id)
            if spec is None or spec.get("source") != "library":
                for relative in created_files:
                    (root / relative).unlink(missing_ok=True)
                raise AssetLibraryInvalidContentError(
                    "效果安装后未通过本地目录校验"
                )
            # Refresh the process-global library used by the effect catalog
            # endpoints. On a normal deployment this points at the same root.
            get_effect_library().ensure_loaded()
            return kind, effect_id, label, version, files
        finally:
            shutil.rmtree(temp_root, ignore_errors=True)

    @staticmethod
    def _parse_effect_manifest(
        asset_type: str, data: bytes
    ) -> tuple[str, str, str, str | None]:
        try:
            payload = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise AssetLibraryInvalidContentError(
                "效果 manifest 不是有效 JSON"
            ) from exc
        try:
            if asset_type == "filters":
                manifest = FilterManifest.model_validate(payload)
                return "filters", manifest.id, manifest.label, manifest.version
            manifest = TransitionManifest.model_validate(payload)
            return (
                "transitions",
                manifest.type,
                manifest.label,
                manifest.version,
            )
        except ValidationError as exc:
            raise AssetLibraryInvalidContentError(
                f"效果 manifest 校验失败：{exc.errors()[:1]}"
            ) from exc

    def _effect_from_bundle(
        self, temp_root: Path, asset_type: str
    ) -> tuple[str, str, str, str | None]:
        kind = "filters" if asset_type == "filters" else "transitions"
        manifests = sorted((temp_root / kind).glob("*.json"))
        if len(manifests) != 1:
            raise AssetLibraryInvalidContentError(
                "效果 bundle 必须包含且只包含一个 manifest"
            )
        return self._parse_effect_manifest(
            asset_type, manifests[0].read_bytes()
        )

    @staticmethod
    def _validate_effect_dir(
        temp_root: Path, asset_type: str, effect_id: str
    ) -> None:
        library = EffectLibrary(
            filters_dirs=[
                PACKAGE_ROOT / "manifests" / "filters",
                temp_root / "filters",
            ],
            transitions_dirs=[
                PACKAGE_ROOT / "manifests" / "transitions",
                temp_root / "transitions",
            ],
        )
        library.ensure_loaded()
        if library.errors:
            raise AssetLibraryInvalidContentError(
                "；".join(library.errors[:3])
            )
        collection = (
            library.filters if asset_type == "filters" else library.transitions
        )
        spec = collection.get(effect_id)
        if spec is None or spec.get("source") != "library":
            raise AssetLibraryInvalidContentError(
                "效果 manifest 未通过本地校验"
            )

    @staticmethod
    def _extract_bundle(data: bytes, temp_root: Path) -> None:
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise AssetLibraryInvalidContentError(
                "效果 bundle 不是有效 Zip"
            ) from exc

        count = 0
        total = 0
        with archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                count += 1
                if count > _MAX_BUNDLE_FILES:
                    raise AssetLibraryInvalidContentError(
                        "效果 bundle 文件数量过多"
                    )
                name = info.filename.replace("\\", "/")
                path = PurePosixPath(name)
                if (
                    path.is_absolute()
                    or not path.parts
                    or ".." in path.parts
                    or len(path.parts) != 2
                ):
                    raise AssetLibraryInvalidContentError(
                        f"效果 bundle 包含非法路径：{name}"
                    )
                root_name = path.parts[0]
                suffix = path.suffix.lower()
                if root_name not in _BUNDLE_ROOTS:
                    raise AssetLibraryInvalidContentError(
                        f"效果 bundle 包含未知目录：{root_name}"
                    )
                if root_name == "luts" and suffix != ".cube":
                    raise AssetLibraryInvalidContentError(
                        f"LUT 只支持 .cube：{name}"
                    )
                if root_name in {"filters", "transitions"} and suffix != ".json":
                    raise AssetLibraryInvalidContentError(
                        f"manifest 只支持 .json：{name}"
                    )
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise AssetLibraryInvalidContentError(
                        f"效果 bundle 不允许符号链接：{name}"
                    )
                destination = temp_root.joinpath(*path.parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, destination.open(
                    "wb"
                ) as output:
                    while chunk := source.read(1024 * 1024):
                        total += len(chunk)
                        if total > _MAX_BUNDLE_BYTES:
                            raise AssetLibraryInvalidContentError(
                                "效果 bundle 解压后超过大小限制"
                            )
                        output.write(chunk)