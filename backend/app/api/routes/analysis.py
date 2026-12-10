import copy
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.deps import (
    get_analysis_service,
    get_media_service,
    get_project_service,
    get_retrieval_service,
)
from app.db.session import get_db
from app.models.analysis import AnalysisRun
from app.models.media_file import MediaFile
from app.schemas.analysis import (
    AnalysisBatchItem,
    AnalysisBatchResponse,
    AnalysisRunRead,
    AnalysisSearchRequest,
    RetrievalResponse,
)
from app.services.analysis_service import AnalysisService, run_elapsed_seconds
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