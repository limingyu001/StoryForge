"""First-start data directory layout and read-only seed templates."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from app.core.config import Settings

logger = logging.getLogger(__name__)

_SEED_DIRNAME = "asset_library"


def _seed_template_candidates(app_home: Path) -> list[Path]:
    return [
        app_home / "assets" / _SEED_DIRNAME,
        app_home / "storage" / _SEED_DIRNAME,
    ]


def _directory_is_empty(path: Path) -> bool:
    try:
        next(path.iterdir())
    except StopIteration:
        return True
    except OSError:
        return False
    return False


def ensure_asset_library_seed(settings: Settings) -> bool:
    """Copy the read-only asset_library seed into data_dir on first start only."""
    target = Path(settings.asset_library_dir)
    if target.exists() and not _directory_is_empty(target):
        return False
    for template in _seed_template_candidates(Path(settings.app_home)):
        if template.is_dir() and any(template.iterdir()):
            target.mkdir(parents=True, exist_ok=True)
            shutil.copytree(template, target, dirs_exist_ok=True)
            logger.info("Seeded asset library from %s to %s", template, target)
            return True
    target.mkdir(parents=True, exist_ok=True)
    return False


def ensure_data_layout(settings: Settings) -> dict[str, str]:
    """Create the writable data directory layout; never writes program files."""
    data_dir = Path(settings.data_dir)
    directories = {
        "data_dir": data_dir,
        "storage_root": Path(settings.storage_root),
        "asset_library_dir": Path(settings.asset_library_dir),
        "asset_library_cache_dir": Path(settings.asset_library_cache_dir),
        "log_dir": Path(settings.log_dir),
        "crash_dir": Path(settings.crash_dir),
        "backups_dir": Path(settings.backups_dir),
    }
    for name, path in directories.items():
        path.mkdir(parents=True, exist_ok=True)
    model_settings = Path(settings.model_settings_file)
    model_settings.parent.mkdir(parents=True, exist_ok=True)
    if settings.database_url.startswith("sqlite"):
        raw = settings.database_url.split(":///", 1)[-1]
        if raw and raw != ":memory:":
            Path(raw).parent.mkdir(parents=True, exist_ok=True)
    ensure_asset_library_seed(settings)
    return {name: str(path) for name, path in directories.items()}
