import copy
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import (
    get_analysis_service,
    get_editing_service,
    get_media_service,
    get_project_service,
    get_retrieval_service,
)
from app.db.session import get_db
from app.editing.service import EditingService
from app.models.analysis import AnalysisRun
from app.models.media_file import MediaFile
from app.schemas.analysis import (
    AnalysisBatchItem,
    AnalysisBatchResponse,
    AnalysisRunRead,
    AnalysisSearchRequest,
    AnalysisWindowRead,
    AssetCardsRead,
    RetrievalResponse,
)
from app.services.analysis_service import AnalysisService, run_elapsed_seconds
from app.services.analysis_window import build_asset_card, slice_analysis_window
from app.services.media_service import MediaService
from app.services.project_service import ProjectService
from app.services.retrieval_service import RetrievalService

router = APIRouter(tags=["analysis"])


def _to_run_read(run: AnalysisRun, media_file_name: str) -> AnalysisRunRead:
    return AnalysisRunRead(
        run_id=run.id,
        media_id=run.media_id,
        media_file_name=media_file_name,
        engine_status=run.engine_status,
        index_status=run.index_status,
        stage=run.stage,
        progress=run.progress or 0,
        message=run.message,
        elapsed_seconds=run_elapsed_seconds(run),
        warnings=list(run.warnings or []),
        error=run.error,
        is_active=bool(run.is_active),
        reused_from_run_id=run.reused_from_run_id,
        detail_available=run.detail_path is not None and run.index_status == "ready",
        index_available=run.index_path is not None and run.index_status == "ready",
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
    )


def _media_name(db: Session, media_id: str) -> str:
    media = db.get(MediaFile, media_id)
    return media.file_name if media is not None else ""


def _strip_filesystem_paths(value: Any) -> Any:
    """Remove relative engine artifact paths before returning detail JSON."""
    if isinstance(value, dict):
        return {
            key: _strip_filesystem_paths(item)
            for key, item in value.items()
            if key not in {"file", "clip_file", "file_path", "work_dir", "detail_path", "index_path"}
        }
    if isinstance(value, list):
        return [_strip_filesystem_paths(item) for item in value]
    return value


@router.post(
    "/projects/{project_id}/media/{media_id}/analysis",
    response_model=AnalysisRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_analysis(
    project_id: str,
    media_id: str,
    force: bool = False,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    media_service: MediaService = Depends(get_media_service),
    analysis_service: AnalysisService = Depends(get_analysis_service),
) -> AnalysisRunRead:
    project = project_service.get_project(db, project_id)
    media = media_service.get_media(db, project_id, media_id)
    run = analysis_service.start_analysis(
        db,
        project=project,
        media=media,
        force=force,
        allow_reuse=not force,
    )
    return _to_run_read(run, media.file_name)


@router.post(
    "/projects/{project_id}/analysis/start-all",
    response_model=AnalysisBatchResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="把所有未完成的视频加入分析队列",
)
def start_all_analysis(
    project_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    analysis_service: AnalysisService = Depends(get_analysis_service),
) -> AnalysisBatchResponse:
    project = project_service.get_project(db, project_id)
    results = analysis_service.start_all_analysis(db, project=project)
    items = [AnalysisBatchItem(**item) for item in results]
    return AnalysisBatchResponse(
        total=len(items),
        started=sum(item.action == "started" for item in items),
        reindexed=sum(item.action == "reindexed" for item in items),
        skipped=sum(item.action == "skipped" for item in items),
        failed=sum(item.action == "failed" for item in items),
        items=items,
    )


@router.get("/analysis/runs/{run_id}", response_model=AnalysisRunRead)
def get_analysis_run(
    run_id: str,
    db: Session = Depends(get_db),
    analysis_service: AnalysisService = Depends(get_analysis_service),
) -> AnalysisRunRead:
    run = analysis_service.get_run(db, run_id)
    return _to_run_read(run, _media_name(db, run.media_id))


@router.get("/projects/{project_id}/analysis", response_model=list[AnalysisRunRead])
def list_project_analysis(
    project_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    analysis_service: AnalysisService = Depends(get_analysis_service),
) -> list[AnalysisRunRead]:
    project_service.get_project(db, project_id)
    rows = analysis_service.list_project_runs(db, project_id)
    return [_to_run_read(run, file_name) for run, file_name in rows]


@router.get("/analysis/runs/{run_id}/detail")
def get_analysis_detail(
    run_id: str,
    db: Session = Depends(get_db),
    analysis_service: AnalysisService = Depends(get_analysis_service),
) -> JSONResponse:
    analysis_service.get_run(db, run_id)
    payload = analysis_service.get_document_payload(db, run_id, "detail")
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="分析详情尚未生成"
        )
    return JSONResponse(content=_strip_filesystem_paths(copy.deepcopy(payload)))


@router.get("/analysis/runs/{run_id}/overall")
def get_analysis_overall(
    run_id: str,
    db: Session = Depends(get_db),
    analysis_service: AnalysisService = Depends(get_analysis_service),
) -> JSONResponse:
    analysis_service.get_run(db, run_id)
    payload = analysis_service.get_document_payload(db, run_id, "overall")
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="分析索引尚未生成"
        )
    return JSONResponse(content=payload)


@router.post(
    "/analysis/runs/{run_id}/reindex",
    response_model=AnalysisRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def reindex_analysis(
    run_id: str,
    db: Session = Depends(get_db),
    analysis_service: AnalysisService = Depends(get_analysis_service),
) -> AnalysisRunRead:
    run = analysis_service.reindex(db, run_id)
    return _to_run_read(run, _media_name(db, run.media_id))


@router.post(
    "/projects/{project_id}/analysis/search",
    response_model=RetrievalResponse,
)
def search_project_analysis(
    project_id: str,
    payload: AnalysisSearchRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    media_service: MediaService = Depends(get_media_service),
    retrieval_service: RetrievalService = Depends(get_retrieval_service),
) -> RetrievalResponse:
    project_service.get_project(db, project_id)
    if payload.media_id:
        media_service.get_media(db, project_id, payload.media_id)
    results = retrieval_service.search(
        db,
        project_id=project_id,
        query=payload.query,
        media_id=payload.media_id,
        kinds=payload.kinds,
        start_ms=payload.start_ms,
        end_ms=payload.end_ms,
        top_k=payload.top_k,
    )
    return RetrievalResponse(query=payload.query, results=results)


# --- Agent read surface: asset cards / analysis windows ------------------


def _project_asset(project_id: str, asset_id: str, editing_service):
    document = editing_service.read_document_for_view(project_id)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="编辑工程尚未创建",
        )
    asset = next(
        (item for item in document.assets.items if item.id == asset_id), None
    )
    if asset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="素材不存在"
        )
    return asset


def _active_run(db: Session, project_id: str, asset) -> AnalysisRun | None:
    if asset.analysis.run_id:
        run = db.get(AnalysisRun, asset.analysis.run_id)
        if run is not None and run.project_id == project_id:
            return run
    return db.scalar(
        select(AnalysisRun)
        .where(
            AnalysisRun.project_id == project_id,
            AnalysisRun.media_id == asset.source.media_id,
            AnalysisRun.is_active.is_(True),
        )
        .limit(1)
    )


def _batch_active_runs(db: Session, project_id: str, assets: list) -> dict[str, AnalysisRun]:
    """Resolve the active run for many assets with two queries."""
    explicit_ids = {
        asset.analysis.run_id for asset in assets if asset.analysis.run_id
    }
    runs_by_id: dict[str, AnalysisRun] = {}
    if explicit_ids:
        runs_by_id = {
            run.id: run
            for run in db.scalars(
                select(AnalysisRun).where(AnalysisRun.id.in_(explicit_ids))
            ).all()
            if run.project_id == project_id
        }
    media_ids = {
        asset.source.media_id
        for asset in assets
        if asset.source.media_id
        and asset.analysis.run_id not in runs_by_id
    }
    runs_by_media: dict[str, AnalysisRun] = {}
    if media_ids:
        rows = db.scalars(
            select(AnalysisRun)
            .where(
                AnalysisRun.project_id == project_id,
                AnalysisRun.media_id.in_(media_ids),
                AnalysisRun.is_active.is_(True),
            )
            .order_by(AnalysisRun.created_at.desc())
        ).all()
        for run in rows:
            runs_by_media.setdefault(run.media_id, run)
    resolved: dict[str, AnalysisRun] = {}
    for asset in assets:
        run = runs_by_id.get(asset.analysis.run_id or "")
        if run is None and asset.source.media_id:
            run = runs_by_media.get(asset.source.media_id)
        if run is not None:
            resolved[asset.id] = run
    return resolved


@router.get(
    "/projects/{project_id}/assets/cards",
    response_model=AssetCardsRead,
)
def get_asset_cards(
    project_id: str,
    ids: str | None = Query(default=None),
    max_chars: int = Query(default=200, ge=0, le=2000),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
    analysis_service: AnalysisService = Depends(get_analysis_service),
) -> AssetCardsRead:
    project_service.get_project(db, project_id)
    document = editing_service.read_document_for_view(project_id)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="编辑工程尚未创建",
        )

    assets = list(document.assets.items)
    if ids:
        wanted = [part.strip() for part in ids.split(",") if part.strip()]
        asset_map = {asset.id: asset for asset in assets}
        missing = [asset_id for asset_id in wanted if asset_id not in asset_map]
        if missing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"素材不存在：{missing[0]}",
            )
        selected = [asset_map[asset_id] for asset_id in wanted]
    else:
        selected = assets

    omitted = max(0, len(selected) - 50)
    window = selected[:50]
    runs = _batch_active_runs(db, project_id, window)
    payloads = analysis_service.get_document_payloads(
        db, {run.id for run in runs.values()}, "overall"
    )
    cards = []
    for asset in window:
        overall = None
        run = runs.get(asset.id)
        if run is not None:
            overall = payloads.get(run.id)
        card = build_asset_card(asset, overall, max_chars=max_chars)
        if overall is not None:
            card.analysis_status = "ready"
        cards.append(card)
    return AssetCardsRead(
        cards=cards,
        omitted=omitted,
        truncated=omitted > 0,
    )


@router.get(
    "/projects/{project_id}/assets/{asset_id}/analysis-window",
    response_model=AnalysisWindowRead,
)
def get_analysis_window(
    project_id: str,
    asset_id: str,
    start_ms: int | None = Query(default=None, ge=0),
    end_ms: int | None = Query(default=None, ge=0),
    kinds: str | None = Query(default=None),
    max_frames: int = Query(default=8, ge=0, le=8),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
    analysis_service: AnalysisService = Depends(get_analysis_service),
) -> AnalysisWindowRead:
    project_service.get_project(db, project_id)
    asset = _project_asset(project_id, asset_id, editing_service)
    if asset.type not in {"video"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该素材类型没有内容分析",
        )
    if (
        start_ms is not None
        and end_ms is not None
        and start_ms >= end_ms
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="start_ms 必须小于 end_ms",
        )
    run = _active_run(db, project_id, asset)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="素材没有可用的分析结果",
        )
    detail = analysis_service.get_document_payload(db, run.id, "detail")
    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="分析详情尚未生成",
        )
    selected = (
        {part.strip() for part in kinds.split(",") if part.strip()}
        if kinds
        else None
    )
    asset_duration = (
        asset.analysis.duration_ms
        or (
            asset.source.probe.duration_ms
            if asset.source.probe is not None
            else None
        )
    )
    return slice_analysis_window(
        asset.id,
        run.id,
        detail,
        start_ms=start_ms,
        end_ms=end_ms,
        kinds=selected,
        max_frames=max_frames,
        duration_ms=asset_duration,
    )