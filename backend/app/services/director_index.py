"""Build the director's global index from the project's analysed material.

The director agent never reads videos or filesystem paths. It consumes one
inline index. This module assembles that index from what is already persisted
in the database:

* the project's video assets (so the agent first knows what material exists);
* each video's latest analysis run;
* the ``overall`` analysis document (``search_index.json``).

Per-video scene / moment / utterance IDs are namespaced as
``{media_id}:{source_id}`` because every analysis run numbers its own
``scene_0001``. Namespacing keeps evidence references unambiguous when the
director plan is later rendered or traced back to a source clip.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import DirectorJobConflictError
from app.models.analysis import AnalysisDocument, AnalysisRun
from app.models.media_file import MediaFile

_ID_SEPARATOR = ":"


def namespaced(media_id: str, entity_id: str) -> str:
    return f"{media_id}{_ID_SEPARATOR}{entity_id}"


def _as_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value.strip()))
        except ValueError:
            return default
    return default


def _positive(value: Any) -> int:
    parsed = _as_int(value)
    return parsed if parsed > 0 else 0


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _span(item: dict[str, Any]) -> tuple[int, int]:
    span = _dict(item.get("span"))
    start = _as_int(item.get("start_ms", span.get("start_ms", 0)))
    end = _as_int(item.get("end_ms", span.get("end_ms", 0)))
    if end <= start:
        end = start + _positive(item.get("duration_ms"))
    return start, end


def _truncated_flag(value: Any) -> bool:
    if isinstance(value, dict):
        return any(bool(item) for item in value.values())
    return bool(value)


def _latest_runs_by_media(
    db: Session, project_id: str
) -> dict[str, AnalysisRun]:
    runs = db.scalars(
        select(AnalysisRun)
        .where(AnalysisRun.project_id == project_id)
        .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
    ).all()
    latest: dict[str, AnalysisRun] = {}
    for run in runs:
        latest.setdefault(run.media_id, run)
    return latest


def _overall_document(db: Session, run_id: str) -> dict[str, Any]:
    document = db.scalar(
        select(AnalysisDocument).where(
            AnalysisDocument.run_id == run_id,
            AnalysisDocument.kind == "overall",
        )
    )
    payload = document.payload if document is not None else None
    if not isinstance(payload, dict) or not payload:
        raise DirectorJobConflictError(
            "分析索引还没有写入数据库，请稍后再试或重新分析"
        )
    return payload


def _media_duration(payload: dict[str, Any], run: AnalysisRun, scenes: list[dict[str, Any]]) -> int:
    duration = _positive(payload.get("duration_ms")) or _positive(run.duration_ms)
    if duration:
        return duration
    return max((scene["end_ms"] for scene in scenes), default=0)


def build_project_index(db: Session, project_id: str) -> dict[str, Any]:
    """Return one inline director index for the whole project.

    Raises ``DirectorJobConflictError`` (HTTP 409) when a video has no ready
    analysis, when there are no video assets, or when the analysis produced no
    usable scenes.
    """

    media_rows = list(
        db.scalars(
            select(MediaFile)
            .where(
                MediaFile.project_id == project_id,
                MediaFile.file_type == "video",
            )
            .order_by(MediaFile.created_at.asc(), MediaFile.id.asc())
        ).all()
    )
    if not media_rows:
        raise DirectorJobConflictError("项目里还没有可用的视频素材")

    latest_runs = _latest_runs_by_media(db, project_id)

    index_media: list[dict[str, Any]] = []
    scenes: list[dict[str, Any]] = []
    key_moments: list[dict[str, Any]] = []
    utterances: list[dict[str, Any]] = []
    overviews: dict[str, Any] = {}
    warnings: list[str] = []
    generated_at: list[str] = []
    truncated = False

    for media in media_rows:
        run = latest_runs.get(media.id)
        if run is None:
            raise DirectorJobConflictError(
                f"「{media.file_name}」还没有开始内容分析"
            )
        if run.engine_status not in {"succeeded", "partial"}:
            raise DirectorJobConflictError(
                f"「{media.file_name}」的内容分析还没有完成"
            )
        if run.index_status != "ready" or not run.index_path:
            raise DirectorJobConflictError(
                f"「{media.file_name}」的分析检索索引还没准备好"
            )

        payload = _overall_document(db, run.id)
        media_scenes: list[dict[str, Any]] = []

        for number, item in enumerate(_list(payload.get("scenes")), start=1):
            if not isinstance(item, dict):
                continue
            source_id = str(
                item.get("scene_id") or item.get("id") or f"scene_{number:04d}"
            )
            start, end = _span(item)
            if end <= start:
                continue
            media_scenes.append(
                {
                    "scene_id": namespaced(media.id, source_id),
                    "source_scene_id": source_id,
                    "media_id": media.id,
                    "start_ms": start,
                    "end_ms": end,
                    "summary": str(item.get("summary") or ""),
                    "tags": [str(tag) for tag in _list(item.get("tags"))],
                    "narrative_role": str(item.get("narrative_role") or ""),
                    "highlight": bool(item.get("highlight")),
                    "detail_ref": item.get("detail_ref"),
                }
            )

        media_duration = _media_duration(payload, run, media_scenes)
        index_media.append(
            {
                "media_id": media.id,
                "name": media.file_name,
                "file_name": media.file_name,
                "duration_ms": media_duration,
                "width": 1920,
                "height": 1080,
                "fps": 30,
                "has_audio": bool(run.has_audio) if run.has_audio is not None else True,
            }
        )
        scenes.extend(media_scenes)
        overviews[media.id] = _dict(payload.get("overall"))

        for number, item in enumerate(_list(payload.get("key_moments")), start=1):
            if not isinstance(item, dict):
                continue
            source_id = str(
                item.get("moment_id") or item.get("id") or f"moment_{number:04d}"
            )
            start, end = _span(item)
            parent_scene = item.get("scene_id")
            key_moments.append(
                {
                    "moment_id": namespaced(media.id, source_id),
                    "source_moment_id": source_id,
                    "media_id": media.id,
                    "start_ms": start,
                    "end_ms": end,
                    "title": str(item.get("title") or ""),
                    "reason": str(item.get("reason") or ""),
                    "scene_id": (
                        namespaced(media.id, str(parent_scene))
                        if parent_scene
                        else None
                    ),
                }
            )

        for item in _list(payload.get("transcript_outline")):
            if not isinstance(item, dict):
                continue
            start, end = _span(item)
            gist = str(item.get("gist") or item.get("summary") or "")
            for raw_utterance_id in _list(item.get("utterance_ids")):
                utterance_id = str(raw_utterance_id)
                if not utterance_id:
                    continue
                utterances.append(
                    {
                        "utterance_id": namespaced(media.id, utterance_id),
                        "source_utterance_id": utterance_id,
                        "media_id": media.id,
                        "start_ms": start,
                        "end_ms": end,
                        "text": gist,
                    }
                )

        if _truncated_flag(payload.get("truncated")):
            truncated = True
            warnings.append(f"「{media.file_name}」的分析摘要被截断，证据可能不完整")
        if not media_scenes:
            warnings.append(f"「{media.file_name}」的分析结果里没有识别出场景")

        stamp = payload.get("generated_at_utc")
        if isinstance(stamp, str) and stamp:
            generated_at.append(stamp)

    if not scenes:
        raise DirectorJobConflictError(
            "内容分析结果里没有可用的场景，暂时无法生成故事板"
        )

    first_run = latest_runs[media_rows[0].id]
    reference_time = first_run.finished_at or first_run.created_at
    fallback_stamp = (
        reference_time.isoformat()
        if reference_time is not None
        else "1970-01-01T00:00:00+00:00"
    )

    return {
        "schema_version": "1.0",
        "generated_at_utc": max(generated_at) if generated_at else fallback_stamp,
        "truncated": truncated,
        "media": index_media,
        "overviews": overviews,
        "scenes": scenes,
        "key_moments": key_moments,
        "utterances": utterances,
        "warnings": warnings,
        "stats": {
            "media_count": len(index_media),
            "scene_count": len(scenes),
            "key_moment_count": len(key_moments),
            "utterance_count": len(utterances),
            "total_duration_ms": sum(item["duration_ms"] for item in index_media),
        },
    }


__all__ = ["build_project_index", "namespaced"]