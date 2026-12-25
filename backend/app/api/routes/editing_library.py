from __future__ import annotations

from pathlib import Path

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from app.api.deps import (
    get_asset_importer,
    get_editing_service,
    get_media_proxy_service,
    get_project_service,
    get_storage_service,
)
from app.asset_library.importer import AssetImporter
from app.asset_library.schemas import (
    ImportLibraryAssetRequest,
    ImportLibraryAssetResult,
)
from app.core.config import get_settings
from app.core.exceptions import EditingNotFoundError, StorageError
from app.db.session import get_db
from app.editing.projection import build_asset_read
from app.editing.service import EditingService
from app.schemas.editing import AssetReplaceRead
from app.services.asset_content_service import AssetContentService
from app.services.media_proxy_service import MediaProxyService
from app.rendering.art_text import (
    apply_art_text_fonts,
    apply_art_text_slots,
)
from app.rendering.svg_raster import ResvgRasterizer, SvgRenderError
from app.schemas.editing import ArtTextRenderRequest
from app.models.project import Project
from app.services.project_service import ProjectService
from app.storage.local import LocalStorageService

router = APIRouter(
    prefix="/projects/{project_id}",
    tags=["editing-library"],
)

_FONT_MIME = {
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}


@router.post(
    "/asset-library/import",
    response_model=ImportLibraryAssetResult,
)
def import_library_asset(
    project_id: str,
    payload: ImportLibraryAssetRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    importer: AssetImporter = Depends(get_asset_importer),
) -> ImportLibraryAssetResult:
    project: Project = project_service.get_project(db, project_id)
    result = importer.import_asset(
        db,
        project,
        payload.library_asset_id,
        replace=payload.replace,
    )
    return ImportLibraryAssetResult(**result)


@router.put("/assets/{asset_id}/content", response_model=AssetReplaceRead)
async def replace_asset_content(
    project_id: str,
    asset_id: str,
    file: UploadFile = File(...),
    clamp: bool = Query(default=False),
    expected_revision: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
    storage: LocalStorageService = Depends(get_storage_service),
    proxy_service: MediaProxyService = Depends(get_media_proxy_service),
) -> AssetReplaceRead:
    project = project_service.get_project(db, project_id)
    service = AssetContentService(
        storage, editing_service, proxy_service=proxy_service
    )
    result = await service.replace_upload(
        db,
        project,
        asset_id,
        file,
        clamp=clamp,
        expected_revision=expected_revision,
    )
    editing_service.mark_project_editing(db, project)
    return AssetReplaceRead(
        asset=build_asset_read(result.asset, result.document, storage),
        affected_item_ids=result.affected_item_ids,
        warnings=result.warnings,
        clamped=result.clamped,
    )


def _project_font_paths(document, storage) -> list[Path]:
    paths: list[Path] = []
    for font in document.fonts:
        try:
            path = storage.resolve_project_relative_path(
                document.project_id, font.relative_path
            )
        except StorageError:
            continue
        if path.is_file() and path not in paths:
            paths.append(path)
    settings = get_settings()
    default_font = settings.resolved_editing_default_font_path
    if default_font is not None and default_font.is_file() and default_font not in paths:
        paths.append(default_font)
    return paths


@router.post("/art-text/render")
def render_art_text(
    project_id: str,
    payload: ArtTextRenderRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
    storage: LocalStorageService = Depends(get_storage_service),
) -> Response:
    project = project_service.get_project(db, project_id)
    document = editing_service.ensure_document(db, project).document
    asset = next(
        (
            item
            for item in document.assets.items
            if item.id == payload.template_asset_id
        ),
        None,
    )
    if asset is None:
        raise EditingNotFoundError("asset", payload.template_asset_id)
    if asset.type != "art_text":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="指定素材不是艺术字模板",
        )
    try:
        path = storage.resolve_project_relative_path(
            project.id, asset.source.relative_path or ""
        )
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="艺术字模板文件不存在",
        ) from exc
    if not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="艺术字模板文件不存在",
        )

    meta = asset.text if isinstance(asset.text, dict) else {}
    slots = meta.get("slots") if isinstance(meta.get("slots"), list) else []
    replacements: dict[str, str] = {}
    for slot in slots:
        if not isinstance(slot, dict):
            continue
        original = slot.get("original")
        slot_id = slot.get("id")
        if not isinstance(original, str) or not isinstance(slot_id, str):
            continue
        replacements[original] = payload.slots.get(slot_id, original)

    svg = apply_art_text_slots(path.read_bytes(), replacements)
    family_map = {
        str(font.get("family")): str(font.get("project_font_family"))
        for font in (meta.get("fonts") or [])
        if isinstance(font, dict)
        and font.get("family")
        and font.get("project_font_family")
    }
    svg = apply_art_text_fonts(svg, family_map)
    settings = get_settings()
    rasterizer = ResvgRasterizer(
        binary=settings.resolved_resvg_bin,
        timeout=settings.resvg_timeout_seconds,
    )
    missing_font = any(
        isinstance(font, dict) and font.get("missing")
        for font in (meta.get("fonts") or [])
    )
    try:
        png = rasterizer.render(
            svg,
            fonts=_project_font_paths(document, storage),
            width=payload.width,
            skip_system_fonts=not missing_font,
        )
    except SvgRenderError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=60"},
    )


@router.get("/fonts/{font_id}/content")
def stream_project_font(
    project_id: str,
    font_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
    storage: LocalStorageService = Depends(get_storage_service),
) -> FileResponse:
    project = project_service.get_project(db, project_id)
    document = editing_service.ensure_document(db, project).document
    font = next(
        (item for item in document.fonts if item.id == font_id),
        None,
    )
    if font is None:
        raise EditingNotFoundError("font", font_id)
    try:
        path = storage.resolve_project_relative_path(
            project.id, font.relative_path
        )
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="字体文件不存在或无法访问",
        ) from exc
    if not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="字体文件不存在或无法访问",
        )
    suffix = Path(path).suffix.lower()
    media_type = _FONT_MIME.get(
        suffix,
        f"font/{font.format.lstrip('.')}" if font.format else "application/octet-stream",
    )
    return FileResponse(
        path,
        media_type=media_type,
        headers={
            "Cache-Control": "private, max-age=31536000, immutable",
        },
    )