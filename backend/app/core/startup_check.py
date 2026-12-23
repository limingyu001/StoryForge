"""Read-only startup self-check: log readable diagnostics for bundled tools."""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path

from app.core.config import Settings

logger = logging.getLogger(__name__)


def _command_available(command: str, base: Path) -> bool:
    raw = (command or "").strip()
    if not raw:
        return False
    candidate = Path(raw).expanduser()
    if candidate.is_absolute():
        return candidate.is_file()
    return bool(shutil.which(raw)) or (base / raw).is_file()


def run_startup_self_check(settings: Settings) -> list[dict]:
    """Log tool/resource availability. Never blocks local features."""
    backend_dir = Path(__file__).resolve().parents[2]
    engine_root = Path(settings.analysis_engine_root)
    if not engine_root.is_absolute():
        engine_root = (backend_dir / engine_root).resolve()
    checks: list[tuple[str, bool, str]] = []
    checks.append(
        ("data_dir", Path(settings.data_dir).is_dir(), str(settings.data_dir))
    )
    checks.append(
        (
            "model_settings",
            Path(settings.model_settings_file).is_file(),
            str(settings.model_settings_file),
        )
    )
    checks.append(
        ("frontend_dist", Path(settings.frontend_dist_dir).is_dir(), str(settings.frontend_dist_dir))
    )
    checks.append(
        ("analysis_engine", engine_root.is_dir(), str(engine_root))
    )
    checks.append(
        (
            "analysis_config",
            Path(settings.analysis_config).is_file(),
            str(settings.analysis_config),
        )
    )
    checks.append(
        (
            "ffmpeg",
            _command_available(settings.ffmpeg_bin, backend_dir),
            settings.ffmpeg_bin,
        )
    )
    checks.append(
        (
            "ffprobe",
            _command_available(settings.ffprobe_bin, backend_dir),
            settings.ffprobe_bin,
        )
    )
    checks.append(
        (
            "resvg",
            _command_available(settings.resolved_resvg_bin, backend_dir),
            settings.resolved_resvg_bin,
        )
    )
    try:
        config_payload = json.loads(Path(settings.analysis_config).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        config_payload = {}
    audio_cfg = config_payload.get("audio") if isinstance(config_payload, dict) else {}
    vad_cfg = config_payload.get("vad") if isinstance(config_payload, dict) else {}
    if isinstance(audio_cfg, dict):
        ced_cli = str(audio_cfg.get("ced_cli") or "")
        ced_model = str(audio_cfg.get("ced_model") or "")
        if ced_cli:
            checks.append(
                ("ced_cli", (engine_root / ced_cli).is_file(), str(engine_root / ced_cli))
            )
        if ced_model:
            checks.append(
                ("ced_model", (engine_root / ced_model).is_file(), str(engine_root / ced_model))
            )
    if isinstance(vad_cfg, dict):
        vad_model = str(vad_cfg.get("model_path") or "")
        if vad_model:
            checks.append(
                ("vad_model", (engine_root / vad_model).is_file(), str(engine_root / vad_model))
            )

    results: list[dict] = []
    for name, ok, detail in checks:
        results.append({"name": name, "ok": ok, "detail": detail})
        if ok:
            logger.info("self-check [OK] %s: %s", name, detail)
        else:
            logger.warning("self-check [WARN] %s unavailable: %s", name, detail)
    return results
