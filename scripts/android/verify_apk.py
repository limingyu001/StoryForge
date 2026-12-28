#!/usr/bin/env python3
"""Verify an Android Lite APK: required assets, ABI policy, forbidden native libs/secrets, signature.

Usage:
    python scripts/android/verify_apk.py android/dist/StoryForge-Android-Lite-debug.apk ^
        --apksigner <sdk>/build-tools/36.0.0/apksigner.bat
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

REQUIRED_ENTRIES = [
    "AndroidManifest.xml",
    "assets/web/index.html",
    "assets/contracts/sqlite-schema.json",
    "assets/contracts/sqlite-schema.sql",
    "assets/contracts/editing-document.schema.json",
    "assets/contracts/agent-contract.json",
]

FORBIDDEN_PATH_PATTERNS = [
    r"(?i)(^|/)(lib)?ffmpeg",
    r"(?i)(^|/)(lib)?ffprobe",
    r"(?i)(^|/)libav(codec|format|util|filter|resample|scale)",
    r"(?i)(^|/)lib(opencv|ced|x264|x265|av1|aom)",
    r"(?i)ffmpegkit",
    r"(?i)(^|/)assets/(model_settings\.json|api_keys\.json|\.env)",
    r"(?i)(^|/)\.env($|\.)",
]

SECRET_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
]

TEXT_SUFFIXES = {".html", ".js", ".css", ".json", ".sql", ".txt", ".xml", ".md"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("--apksigner", type=Path, default=None)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()

    apk: Path = args.apk
    errors: list[str] = []
    if not apk.is_file():
        print(f"APK not found: {apk}")
        return 1

    size = apk.stat().st_size
    with zipfile.ZipFile(apk) as archive:
        names = archive.namelist()
        name_set = set(names)

        for required in REQUIRED_ENTRIES:
            if required not in name_set:
                errors.append(f"missing required entry: {required}")

        native = sorted(name for name in names if name.startswith("lib/"))
        bad_abi = [name for name in native if not name.startswith("lib/arm64-v8a/")]
        if bad_abi:
            errors.append("unexpected native ABI entries: " + ", ".join(bad_abi[:5]))
        if not any("onnxruntime" in name for name in native):
            errors.append("ONNX Runtime native library missing from APK")

        for name in names:
            for pattern in FORBIDDEN_PATH_PATTERNS:
                if re.search(pattern, name):
                    errors.append(f"forbidden APK entry: {name}")
                    break

        scanned_text = 0
        for info in archive.infolist():
            if info.is_dir():
                continue
            suffix = Path(info.filename).suffix.lower()
            if suffix not in TEXT_SUFFIXES or info.file_size > 2 * 1024 * 1024:
                continue
            try:
                text = archive.read(info).decode("utf-8", errors="strict")
            except UnicodeDecodeError:
                continue
            scanned_text += 1
            for pattern in SECRET_PATTERNS:
                if pattern.search(text):
                    errors.append(f"possible secret in APK entry: {info.filename}")

        dex_count = sum(1 for name in names if name.endswith(".dex"))
        if dex_count == 0:
            errors.append("classes.dex missing")

    signature = "not_checked"
    if args.apksigner is not None:
        if not args.apksigner.is_file():
            errors.append(f"apksigner not found: {args.apksigner}")
        else:
            proc = subprocess.run(
                [str(args.apksigner), "verify", "--verbose", "--print-certs", str(apk)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if proc.returncode != 0:
                errors.append("apksigner verify failed: " + (proc.stderr or proc.stdout).strip()[:400])
            else:
                verified_v2 = re.search(r"Verified using v2 scheme.*?:\s*(true|false)", proc.stdout)
                signer = re.search(r"Signer #1 certificate DN:\s*(.+)", proc.stdout)
                signature = (
                    f"v2={verified_v2.group(1) if verified_v2 else 'unknown'}; "
                    f"cert={signer.group(1).strip() if signer else 'unknown'}"
                )

    summary = {
        "apk": str(apk.resolve()),
        "size_bytes": size,
        "size_mib": round(size / (1024 * 1024), 2),
        "sha256": sha256_file(apk),
        "abi": "arm64-v8a",
        "native_entries": native,
        "dex_count": dex_count,
        "text_entries_scanned": scanned_text,
        "signature": signature,
        "contract_assets": [name for name in REQUIRED_ENTRIES if name.startswith("assets/contracts/")],
        "errors": errors,
        "ok": not errors,
    }

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
