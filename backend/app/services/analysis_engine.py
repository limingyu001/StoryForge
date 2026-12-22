"""Subprocess runner for the standalone analysis engine.

The engine is intentionally not imported into FastAPI: it has its own
dependencies and can be replaced without touching the web process.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from app.core.config import Settings
from app.storage.local import LocalStorageService

logger = logging.getLogger(__name__)

TickCallback = Callable[[float], None]

_WINDOWS_CREATE_NO_WINDOW = 0x08000000

#: backend/: the directory that holds both ``app/`` and ``model_gateway/``.
backend_dir = Path(__file__).resolve().parents[2]


class AnalysisEngineError(RuntimeError):
    def __init__(self, message: str, *, exit_code: int | None = None) -> None:
        super().__init__(message)
        self.exit_code = exit_code


class AnalysisEngineTimeout(AnalysisEngineError):
    pass


@dataclass(slots=True)
class EngineRunResult:
    exit_code: int
    log_path: Path
    elapsed_seconds: float


class AnalysisEngineRunner:
    def __init__(
        self,
        *,
        settings: Settings,
        storage: LocalStorageService,
        poll_interval_seconds: float = 1.0,
    ) -> None:
        self.settings = settings
        self.storage = storage
        self.poll_interval_seconds = max(0.02, poll_interval_seconds)

    def build_command(
        self,
        *,
        source_path: Path,
        output_dir: Path,
        progress_path: Path,
        media_type: str = "video",
    ) -> list[str]:
        engine_root = Path(self.settings.analysis_engine_root)
        mode_flag = "--image" if media_type == "image" else "--video"
        return [
            str(self.settings.analysis_python),
            str(engine_root / "main.py"),
            mode_flag,
            str(source_path),
            "--output",
            str(output_dir),
            "--config",
            str(self.settings.analysis_config),
            "--progress-jsonl",
            str(progress_path),
            # Unified model settings: the engine reads storage/model_settings.json
            # directly (same file as FastAPI) and imports model_gateway from
            # --gateway-root (the backend/ directory).
            "--model-settings",
            str(self.settings.model_settings_file),
            "--gateway-root",
            str(backend_dir),
        ]

    def run(
        self,
        *,
        project_id: str,
        run_id: str,
        source_path: Path,
        output_dir: Path,
        progress_path: Path,
        media_type: str = "video",
        on_tick: TickCallback | None = None,
    ) -> EngineRunResult:
        python_path = Path(self.settings.analysis_python)
        engine_root = Path(self.settings.analysis_engine_root)
        main_path = engine_root / "main.py"
        if not python_path.is_file():
            raise AnalysisEngineError(f"分析引擎 Python 不存在：{python_path.name}")
        if not main_path.is_file():
            raise AnalysisEngineError("分析引擎 main.py 不存在")
        if not source_path.is_file():
            raise AnalysisEngineError("源素材文件不存在")

        output_dir.mkdir(parents=True, exist_ok=True)
        progress_path.parent.mkdir(parents=True, exist_ok=True)
        log_path = self.storage.analysis_log_path(project_id, run_id)
        command = self.build_command(
            source_path=source_path,
            output_dir=output_dir,
            progress_path=progress_path,
            media_type=media_type,
        )
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        creationflags = _WINDOWS_CREATE_NO_WINDOW if sys.platform == "win32" else 0

        started = time.monotonic()
        with log_path.open("a", encoding="utf-8", newline="\n") as log_file:
            log_file.write(
                f"\n=== analysis run {run_id} started "
                f"{datetime.now(timezone.utc).isoformat()} ===\n"
            )
            log_file.flush()
            try:
                process = subprocess.Popen(
                    command,
                    cwd=str(engine_root),
                    stdin=subprocess.DEVNULL,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    env=env,
                    creationflags=creationflags,
                )
            except OSError as error:
                raise AnalysisEngineError(f"无法启动分析引擎：{error}") from error

            deadline = started + max(1, self.settings.analysis_timeout_seconds)
            try:
                while True:
                    self._tick(on_tick, time.monotonic() - started)
                    if process.poll() is not None:
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        self._terminate(process)
                        raise AnalysisEngineTimeout(
                            f"分析超时（超过 {self.settings.analysis_timeout_seconds} 秒）"
                        )
                    time.sleep(min(self.poll_interval_seconds, remaining))
            except BaseException:
                if process.poll() is None:
                    self._terminate(process)
                raise
            self._tick(on_tick, time.monotonic() - started)

        exit_code = process.returncode if process.returncode is not None else -1
        elapsed = time.monotonic() - started
        if exit_code != 0:
            raise AnalysisEngineError(
                f"分析引擎退出码 {exit_code}：{self._log_tail(log_path)}",
                exit_code=exit_code,
            )
        return EngineRunResult(exit_code=exit_code, log_path=log_path, elapsed_seconds=elapsed)

    @staticmethod
    def _terminate(process: subprocess.Popen) -> None:
        try:
            process.terminate()
            process.wait(timeout=8)
        except Exception:
            try:
                process.kill()
            except Exception:
                pass

    @staticmethod
    def _tick(callback: TickCallback | None, elapsed: float) -> None:
        if callback is None:
            return
        try:
            callback(elapsed)
        except Exception:
            # Progress bookkeeping must never abort the analysis.
            logger.exception("analysis progress callback failed")

    @staticmethod
    def _log_tail(path: Path, limit: int = 2000) -> str:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return "无法读取分析日志"
        text = text.strip()
        return text[-limit:] if text else "无日志输出"