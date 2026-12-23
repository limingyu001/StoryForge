"""Explicit one-shot import of legacy development data into a data directory.

Never runs automatically on startup. The user invokes it and confirms the
source/target; by default it copies:
  storage/projects            -> <data-dir>/projects
  storage/asset_library       -> <data-dir>/asset_library
  storage/model_settings.json -> <data-dir>/model_settings.json (when present)
With --pg-url it also migrates the legacy PostgreSQL database into
<data-dir>/storyforge.db through the stage-2 migration helper.

Examples:
    python scripts/import_legacy_data.py --source-root .. --data-dir D:/StoryForgeData --dry-run
    python scripts/import_legacy_data.py --source-root .. --data-dir D:/StoryForgeData --pg-url <postgres url>
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core import paths  # noqa: E402


def _dir_stats(path: Path) -> tuple[int, int]:
    files = 0
    total = 0
    if not path.exists():
        return 0, 0
    for item in path.rglob("*"):
        if item.is_file():
            files += 1
            try:
                total += item.stat().st_size
            except OSError:
                pass
    return files, total


def import_legacy_data(
    *,
    source_root: Path,
    data_dir: Path,
    replace: bool = False,
    dry_run: bool = False,
    pg_url: str | None = None,
    app_home: Path = REPO_ROOT,
) -> dict:
    source = Path(source_root).expanduser().resolve()
    target = Path(data_dir).expanduser()
    if not target.is_absolute():
        raise ValueError("--data-dir 必须是绝对路径")
    target = target.resolve()
    home = Path(app_home).expanduser().resolve()
    if target == home or target.is_relative_to(home):
        raise ValueError("数据目录不能是程序目录或位于程序目录内")

    storage = source / "storage"
    if not storage.is_dir():
        raise ValueError(f"源目录下没有 storage：{source}")
    source_projects = storage / "projects"
    source_asset_library = storage / "asset_library"
    source_settings = storage / "model_settings.json"

    if target.exists() and any(target.iterdir()) and not replace:
        raise ValueError("目标数据目录非空；确认覆盖请加 --replace")

    plan = {
        "projects": source_projects.is_dir(),
        "asset_library": source_asset_library.is_dir(),
        "model_settings": source_settings.is_file(),
        "postgres": bool(pg_url),
    }
    stats = {
        "projects": _dir_stats(source_projects),
        "asset_library": _dir_stats(source_asset_library),
    }
    report = {
        "source_root": str(source),
        "data_dir": str(target),
        "dry_run": dry_run,
        "replace": replace,
        "plan": plan,
        "source_stats": {k: {"files": v[0], "bytes": v[1]} for k, v in stats.items()},
        "copied": [],
        "pg_migration": None,
    }
    if dry_run:
        return report

    target.mkdir(parents=True, exist_ok=True)
    if source_projects.is_dir():
        shutil.copytree(source_projects, target / "projects", dirs_exist_ok=True)
        report["copied"].append("projects")
    if source_asset_library.is_dir():
        shutil.copytree(source_asset_library, target / "asset_library", dirs_exist_ok=True)
        report["copied"].append("asset_library")
    if source_settings.is_file():
        shutil.copy2(source_settings, target / "model_settings.json")
        report["copied"].append("model_settings")

    if pg_url:
        os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")
        from scripts.migrate_pg_to_sqlite import migrate

        report["pg_migration"] = migrate(
            pg_url,
            target / "storyforge.db",
            replace=replace,
            dry_run=False,
        )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", default=str(REPO_ROOT))
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--pg-url", help="可选：把旧 PostgreSQL 数据迁移到目标 storyforge.db")
    parser.add_argument("--report")
    args = parser.parse_args(argv)
    try:
        report = import_legacy_data(
            source_root=Path(args.source_root),
            data_dir=Path(args.data_dir),
            replace=args.replace,
            dry_run=args.dry_run,
            pg_url=args.pg_url,
        )
    except Exception as error:  # noqa: BLE001 - operator-facing CLI
        print(f"导入失败：{error}", file=sys.stderr)
        return 1
    target = Path(args.data_dir).resolve()
    report_path = (
        Path(args.report).resolve()
        if args.report
        else target.parent / (target.name + ".import-report.json")
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(
        f"import {'DRY-RUN' if report['dry_run'] else 'DONE'}; copied={report['copied']}; report: {report_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
