"""Download the resvg CLI into ``backend/bin`` for local development.

The binary is platform-specific and intentionally not committed to Git. Run:

    python backend/scripts/fetch_resvg.py

Then set ``RESVG_BIN=./bin/resvg.exe`` (Windows) or ``./bin/resvg`` in
``backend/.env``.
"""

from __future__ import annotations

import platform
import stat
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

RESVG_VERSION = "0.50.0"
BACKEND_DIR = Path(__file__).resolve().parents[1]
DEST_DIR = BACKEND_DIR / "bin"


def _asset() -> tuple[str, str]:
    system = platform.system().lower()
    machine = platform.machine().lower()
    arch = "aarch64" if "arm" in machine or "aarch64" in machine else "x86_64"
    if system == "windows":
        return f"resvg-win-{arch}.zip", ".exe"
    if system == "darwin":
        return f"resvg-macos-{arch}.zip", ""
    if system == "linux":
        return f"resvg-linux-{arch}.tar.gz", ""
    raise SystemExit(f"Unsupported platform: {platform.system()} {platform.machine()}")


def main() -> None:
    asset, suffix = _asset()
    url = (
        "https://github.com/linebender/resvg/releases/download/"
        f"v{RESVG_VERSION}/{asset}"
    )
    print(f"Downloading {url}")
    request = urllib.request.Request(
        url, headers={"User-Agent": "storyforge-resvg-fetch"}
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        data = response.read()

    DEST_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="sf-resvg-") as directory:
        root = Path(directory)
        archive_path = root / asset
        archive_path.write_bytes(data)
        if asset.endswith(".zip"):
            with zipfile.ZipFile(archive_path) as archive:
                archive.extractall(root)
        else:
            with tarfile.open(archive_path) as archive:
                archive.extractall(root, filter="data")
        candidates = [
            path
            for path in root.rglob(f"resvg{suffix}")
            if path.is_file()
        ]
        if not candidates:
            raise SystemExit("Downloaded archive did not contain resvg")
        target = DEST_DIR / f"resvg{suffix}"
        target.write_bytes(candidates[0].read_bytes())
        if suffix == "":
            target.chmod(target.stat().st_mode | stat.S_IEXEC)
    print(f"Saved {target}")
    print("Set RESVG_BIN to this path (or ./bin/resvg.exe on Windows).")


if __name__ == "__main__":
    main()