"""Write the two product JSON documents atomically."""

import json
import uuid
from pathlib import Path

from .config import Config
from .contracts import AnalysisResult, TimeSpan
from .indexing import build_documents


def overlaps(left: TimeSpan, right: TimeSpan) -> bool:
    return left.start_ms < right.end_ms and right.start_ms < left.end_ms


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8", newline="\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_frames_manifest(output_dir: Path, manifest: dict) -> Path:
    path = output_dir / "frames_manifest.json"
    _write_text(
        path,
        json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
    )
    return path


def write_results(
    result: AnalysisResult,
    output_dir: Path,
    processing_mode: str,
    config: Config,
    *,
    generated_at: str | None = None,
) -> list[Path]:
    detail, index = build_documents(
        result, processing_mode, config, generated_at=generated_at
    )
    index_text = json.dumps(
        index, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ) + "\n"
    size = len(index_text.encode("utf-8"))
    if size > config.output.search_index_max_bytes:
        raise RuntimeError(
            f"search_index.json 为 {size} 字节，超过 {config.output.search_index_max_bytes} 字节预算"
        )
    detail_text = json.dumps(
        detail, ensure_ascii=False, indent=2, allow_nan=False
    ) + "\n"
    output_dir.mkdir(parents=True, exist_ok=True)
    detail_path = output_dir / "analysis_detail.json"
    index_path = output_dir / "search_index.json"
    _write_text(detail_path, detail_text)
    _write_text(index_path, index_text)
    return [detail_path, index_path]