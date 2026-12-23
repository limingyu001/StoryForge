"""Desktop backend entrypoint: single-worker uvicorn on loopback with file logs.

Configuration comes from environment variables (injected by the Electron shell
in stage 4 or set manually in development):
  STORYFORGE_DATA_DIR / STORYFORGE_APP_HOME / STORYFORGE_PORT etc.

Run:
    python desktop_entry.py
"""

from __future__ import annotations

import faulthandler
import logging
import os
import sys
import traceback
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

_CRASH_HANDLE = None


def resolve_port() -> int:
    raw = os.environ.get("STORYFORGE_PORT", "").strip()
    try:
        port = int(raw) if raw else 17860
    except ValueError as error:
        raise ValueError(f"STORYFORGE_PORT 不是有效端口：{raw}") from error
    if not 1 <= port <= 65535:
        raise ValueError(f"STORYFORGE_PORT 超出范围：{port}")
    return port


def configure_logging(log_dir: Path, crash_dir: Path) -> None:
    global _CRASH_HANDLE
    log_dir.mkdir(parents=True, exist_ok=True)
    crash_dir.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for handler in list(root.handlers):
        root.removeHandler(handler)
    file_handler = RotatingFileHandler(
        log_dir / "backend.log", maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    stream_handler = logging.StreamHandler(sys.stderr)
    stream_handler.setFormatter(formatter)
    root.addHandler(file_handler)
    root.addHandler(stream_handler)

    try:
        crash_path = crash_dir / "faulthandler.log"
        _CRASH_HANDLE = crash_path.open("a", encoding="utf-8")
        faulthandler.enable(file=_CRASH_HANDLE, all_threads=True)
    except OSError:
        logging.getLogger(__name__).exception("Could not enable faulthandler crash log")

    def _excepthook(exc_type, exc_value, exc_tb) -> None:
        try:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
            (crash_dir / f"crash-{stamp}.log").write_text(text, encoding="utf-8")
        except OSError:
            pass
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = _excepthook


def main() -> int:
    # Importing Settings resolves STORYFORGE_DATA_DIR > app-config > default.
    from app.core.config import get_settings

    settings = get_settings()
    configure_logging(Path(settings.log_dir), Path(settings.crash_dir))
    logger = logging.getLogger("storyforge.desktop_entry")
    try:
        port = resolve_port()
    except ValueError as error:
        logger.error("%s", error)
        return 2
    logger.info(
        "Starting StoryForge backend on 127.0.0.1:%s (data_dir=%s, app_home=%s)",
        port,
        settings.data_dir,
        settings.app_home,
    )
    import uvicorn

    from app.core.runtime_control import set_shutdown_callback

    config = uvicorn.Config(
        "app.main:app",
        host="127.0.0.1",
        port=port,
        workers=1,
        reload=False,
        log_config=None,
        access_log=False,
    )
    server = uvicorn.Server(config)
    set_shutdown_callback(lambda: setattr(server, "should_exit", True))
    server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
