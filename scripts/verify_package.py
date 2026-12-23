"""Scan the staged Windows package for completeness, licenses, keys and dev data."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

EXPECTED_SHA256 = {
    "app/analysis_engine/models/silero_vad.onnx": "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31",
    "app/analysis_engine/ced.cpp/ced-base-f16.gguf": "5c058d9f7b737167195fa54eae4a2ae17658ac2c0a8073f7f116ba006b2ab32c",
    "bin/ffmpeg.exe": "7fbe032ef8f8dfde7f0f69a3880b8b1d5c022464173a4337ef56639ef8d2619f",
    "bin/ffprobe.exe": "4946b6a1cf609a8c8ba9ea9f93cbf9aa5c66fc203f29a30e5284595f936a3f1b",
    "app/assets/fonts/NotoSansSC-Regular.otf": "2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b",
}
REQUIRED_FILES = [
    "runtime/python.exe",
    "runtime/python312._pth",
    "runtime/site-packages/fastapi/__init__.py",
    "runtime/site-packages/cv2/__init__.py",
    "runtime/site-packages/onnxruntime/__init__.py",
    "runtime/site-packages/scenedetect/__init__.py",
    "app/backend/desktop_entry.py",
    "app/backend/app/main.py",
    "app/backend/model_gateway/__init__.py",
    "app/analysis_engine/main.py",
    "app/analysis_engine/config.json",
    "app/analysis_engine/models/silero_vad.onnx",
    "app/analysis_engine/ced.cpp/ced-cli.exe",
    "app/analysis_engine/ced.cpp/ced-base-f16.gguf",
    "app/frontend/dist/index.html",
    "app/assets/fonts/NotoSansSC-Regular.otf",
    "bin/ffmpeg.exe",
    "bin/ffprobe.exe",
    "bin/resvg.exe",
]
REQUIRED_FILTERS = [
    "scale", "crop", "pad", "rotate", "transpose", "fps", "trim", "setpts",
    "overlay", "blend", "maskedmerge", "geq", "colorchannelmixer", "lut3d",
    "gblur", "convolution", "format", "split", "concat", "select", "atrim",
    "asetpts", "aresample", "volume", "amix", "afade", "adelay", "apad",
    "blackdetect",
]
REQUIRED_ENCODERS = ["h264_mf", "aac", "mjpeg", "png"]
FORBIDDEN_NAMES = {".env", "api_keys.json", "model_settings.json", ".venv"}
FORBIDDEN_DIR_NAMES = {"__pycache__", ".pytest_cache", "node_modules", ".git", "vedio", "outputs"}
FORBIDDEN_SUFFIXES = (".pyc", ".pyo", ".db", ".sqlite", ".sqlite3", ".mp4", ".mov", ".mkv")
PLACEHOLDER_PATTERNS = (
    re.compile(r"your[_-]?api[_-]?key", re.I),
    re.compile(r"sk-(test|mock|fake|xxx|example)", re.I),
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def dir_stats(path: Path) -> tuple[int, int]:
    files = 0
    total = 0
    for item in path.rglob("*"):
        if item.is_file():
            files += 1
            try:
                total += item.stat().st_size
            except OSError:
                pass
    return files, total


SECRET_KEY_TOKENS = ("api_key", "token", "password", "secret", "agent_key")


def collect_secrets() -> list[bytes]:
    secrets: set[str] = set()

    def add_value(value, key_name: str):
        if not isinstance(value, str):
            return
        text = value.strip()
        if len(text) < 16:
            return
        if text.startswith(("env:", "env_", "${")) or re.fullmatch(r"[A-Z][A-Z0-9_]+", text):
            return
        if any(p.search(text) for p in PLACEHOLDER_PATTERNS):
            return
        secrets.add(text)

    def walk(node, under_secret_key: str | None = None):
        if isinstance(node, dict):
            for key, item in node.items():
                if isinstance(key, str) and any(token in key.lower() for token in SECRET_KEY_TOKENS):
                    if isinstance(item, str):
                        add_value(item, key)
                    else:
                        walk(item)
                elif isinstance(item, (dict, list)):
                    walk(item)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    def load_json(path: Path):
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return None

    for rel in ("storage/model_settings.json", "backend/analysis_engine/api_keys.json"):
        data = load_json(ROOT / rel)
        if data is not None:
            walk(data)
    env_path = ROOT / "backend" / ".env"
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if any(token in key.upper() for token in ("KEY", "TOKEN", "SECRET", "PASSWORD", "DATABASE_URL")):
                if key.upper() == "DATABASE_URL":
                    m = re.search(r"://[^:/]+:([^@]+)@", value)
                    if m:
                        add_value(m.group(1), key)
                else:
                    add_value(value, key)
    return [item.encode("utf-8") for item in sorted(secrets)]


def scan(target: Path) -> dict:
    report: dict = {
        "target": str(target),
        "passed": True,
        "checks": [],
        "failures": [],
        "stats": {},
    }

    def check(name: str, ok: bool, detail: str = "") -> None:
        report["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            report["passed"] = False
            report["failures"].append({"check": name, "detail": detail})

    if not target.is_dir():
        check("target_exists", False, str(target))
        return report
    report["stats"]["files"], report["stats"]["bytes"] = dir_stats(target)

    # 1. Required files and hashes
    for rel in REQUIRED_FILES:
        check(f"required:{rel}", (target / rel).is_file())
    for rel, expected in EXPECTED_SHA256.items():
        path = target / rel
        if not path.is_file():
            check(f"sha256:{rel}", False, "missing")
            continue
        actual = sha256_file(path)
        check(f"sha256:{rel}", actual == expected, actual if actual != expected else "ok")

    # 2. Forbidden content / user data
    forbidden: list[str] = []
    for item in target.rglob("*"):
        rel = item.relative_to(target).as_posix()
        if item.is_dir():
            if item.name in FORBIDDEN_DIR_NAMES or rel.startswith("storage/projects"):
                forbidden.append(rel + "/")
            continue
        if item.is_file() and (
            item.name in FORBIDDEN_NAMES
            or item.name.startswith(".env")
            or item.suffix.lower() in FORBIDDEN_SUFFIXES
            or "__pycache__" in item.parts
            or rel.startswith("storage/projects")
        ):
            forbidden.append(rel)
    check("no_forbidden_files_or_user_data", not forbidden, ", ".join(forbidden[:20]))

    # 3. Secret scan in memory (never prints values)
    secrets = collect_secrets()
    secret_hits: list[str] = []
    regexes = [
        ("key_pattern", re.compile(rb"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{20,}")),
        ("postgres_url", re.compile(rb"postgres(?:ql)?(?:\+[a-z0-9]+)?://[^\s\"']+")),
        ("dev_path_project", re.compile(rb"E:\\Project\\claude\\Storyforge\\main")),
        ("dev_path_user", re.compile(rb"C:\\Users\\lmy53")),
    ]
    dev_path_regexes = regexes[2:]
    for item in target.rglob("*"):
        if not item.is_file():
            continue
        rel = item.relative_to(target).as_posix()
        try:
            data = item.read_bytes()
        except OSError:
            continue
        for secret in secrets:
            if secret and secret in data:
                secret_hits.append(f"{rel}:secret")
        in_site_packages = rel.startswith("runtime/site-packages/")
        text_like = (len(data) <= 8 * 1024 * 1024 and item.suffix.lower() in {".py", ".json", ".txt", ".yml", ".yaml", ".js", ".html", ".css", ".md", ".pth", ".cfg", ".ini"}) or item.name in {"main.py", "config.json", "desktop_entry.py"}
        # Project text files: full regex set. Third-party site-packages: only dev path checks
        # (library docstrings legitimately contain example key/database URL patterns).
        if text_like:
            for label, pattern in (dev_path_regexes if in_site_packages else regexes):
                match = pattern.search(data)
                if match and not any(p.search(match.group(0).decode("utf-8", "ignore")) for p in PLACEHOLDER_PATTERNS):
                    if label == "key_pattern" and b"mock" in match.group(0).lower():
                        continue
                    secret_hits.append(f"{rel}:{label}")
        elif item.suffix.lower() in {".exe", ".dll", ".pyd", ".otf", ".gguf"}:
            for label, pattern in dev_path_regexes:
                if pattern.search(data):
                    secret_hits.append(f"{rel}:{label}")
    check("no_secrets_or_dev_paths", not secret_hits, ", ".join(secret_hits[:20]))

    # 4. Runtime ._pth / imports
    pth = target / "runtime" / "python312._pth"
    if pth.is_file():
        text = pth.read_text(encoding="utf-8", errors="replace")
        check("pth_has_app_paths", "site-packages" in text and ".." in text and "app" in text, text.replace("\n", " | "))
    runtime_py = target / "runtime" / "python.exe"
    if runtime_py.is_file():
        probe = subprocess.run(
            [str(runtime_py), "-c", "import fastapi, numpy, cv2, onnxruntime, scenedetect, requests, app.main; print('runtime-ok')"],
            capture_output=True, text=True, timeout=120,
            env={**os.environ, "STORYFORGE_DATA_DIR": str(Path(os.environ.get("TEMP", ".")) / "storyforge-scan-probe"), "PYTHONDONTWRITEBYTECODE": "1"},
        )
        check("runtime_imports", probe.returncode == 0 and "runtime-ok" in probe.stdout, (probe.stdout + probe.stderr).strip()[-300:])

    # 5. FFmpeg build & capabilities
    ffmpeg = target / "bin" / "ffmpeg.exe"
    if ffmpeg.is_file():
        conf = subprocess.run([str(ffmpeg), "-hide_banner", "-buildconf"], capture_output=True, text=True, timeout=60)
        buildconf = conf.stdout + conf.stderr
        version = subprocess.run([str(ffmpeg), "-hide_banner", "-version"], capture_output=True, text=True, timeout=60)
        version_text = version.stdout + version.stderr
        check("ffmpeg_lgpl_no_gpl_flags", "--enable-gpl" not in buildconf and "--enable-nonfree" not in buildconf and "--enable-libx264" not in buildconf)
        check("ffmpeg_version_9_1", "ffmpeg version n9.1" in version_text)
        filters_out = subprocess.run([str(ffmpeg), "-hide_banner", "-filters"], capture_output=True, text=True, timeout=60).stdout
        encoders_out = subprocess.run([str(ffmpeg), "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=60).stdout
        missing_filters = [f for f in REQUIRED_FILTERS if not re.search(r"\s" + re.escape(f) + r"\s", filters_out)]
        missing_encoders = [e for e in REQUIRED_ENCODERS if not re.search(r"\s" + re.escape(e) + r"\s", encoders_out)]
        check("ffmpeg_required_filters", not missing_filters, ", ".join(missing_filters))
        check("ffmpeg_required_encoders", not missing_encoders, ", ".join(missing_encoders))
    report["secret_values_checked"] = len(secrets)
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default=str(ROOT / "build" / "phase4" / "stage"))
    parser.add_argument("--output", default=str(ROOT / "build" / "phase4" / "scan-report.json"))
    args = parser.parse_args(argv)
    target = Path(args.target).resolve()
    report = scan(target)
    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    failed = [item for item in report["checks"] if not item["ok"]]
    print(f"package scan {'PASS' if report['passed'] else 'FAIL'}: {len(report['checks'])} checks, {len(failed)} failed")
    for item in failed:
        print(f"  FAIL {item['name']}: {item['detail']}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
