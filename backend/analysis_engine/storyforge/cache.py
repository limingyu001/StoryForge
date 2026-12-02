"""Small, process-local JSON cache helpers shared by analysis stages."""

import hashlib
import json
import threading
import uuid
from pathlib import Path

LOCK = threading.Lock()


def load_cache(output_dir: Path, filename: str) -> dict:
    path = Path(output_dir) / filename
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def atomic_json(path: Path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False),
            encoding="utf-8",
        )
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def merge_cache(output_dir: Path, filename: str, updates: dict) -> None:
    with LOCK:
        merged = load_cache(output_dir, filename)
        merged.update(updates)
        atomic_json(Path(output_dir) / filename, merged)


def fingerprint(value) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()