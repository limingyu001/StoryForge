"""Read-only environment checks; never print credentials or call paid APIs."""

import hashlib
import importlib
import importlib.metadata
import json
import subprocess
import sys
from pathlib import Path

from .config import Config

_ENGINE_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_MODEL_SETTINGS = _ENGINE_ROOT.parent.parent / "storage" / "model_settings.json"

#: Set from main.py --model-settings so --check-env inspects the same file.
_MODEL_SETTINGS_OVERRIDE: Path | None = None


def _model_settings_path() -> Path:
    if _MODEL_SETTINGS_OVERRIDE is not None:
        return Path(_MODEL_SETTINGS_OVERRIDE)
    return _DEFAULT_MODEL_SETTINGS


def _describe_purpose(purpose: str, settings_path: Path) -> dict | None:
    """Lightweight read of one purpose from model_settings.json for --check-env."""

    try:
        payload = json.loads(settings_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    purposes = payload.get("purposes")
    if not isinstance(purposes, dict):
        return None
    entry = purposes.get(purpose)
    if not isinstance(entry, dict):
        return {"configured": False, "model": ""}
    model = str(entry.get("model") or "").strip()
    base_url = str(entry.get("base_url") or "").strip()
    api_key = str(entry.get("api_key") or "").strip()
    configured = bool(model and base_url and api_key)
    return {"configured": configured, "model": model}


def check_environment(config: Config, model_settings_path: Path | None = None) -> bool:
    global _MODEL_SETTINGS_OVERRIDE
    if model_settings_path is not None:
        _MODEL_SETTINGS_OVERRIDE = Path(model_settings_path)
    failures = 0

    def report(ok: bool, name: str, detail: str) -> None:
        nonlocal failures
        failures += not ok
        print(f"[{'OK' if ok else 'FAIL'}] {name}: {detail}")

    report(sys.version_info >= (3, 10), "Python", f"{sys.version.split()[0]} ({sys.executable})")
    # A venv is no longer required: the packaged app runs on an embeddable
    # unified runtime (sys.prefix == sys.base_prefix). Dependencies below are
    # checked through importlib.metadata, which works in both layouts.
    runtime_kind = "venv" if sys.prefix != sys.base_prefix else "unified/embeddable"
    report(True, "Python runtime", f"{runtime_kind}: {sys.prefix}")
    for package, module in (
        ("numpy", "numpy"),
        ("opencv-python", "cv2"),
        ("scenedetect", "scenedetect"),
        ("onnxruntime", "onnxruntime"),
        ("requests", "requests"),
    ):
        try:
            imported = importlib.import_module(module)
            version = importlib.metadata.version(package)
            if module == "cv2":
                import numpy as np

                imported.cvtColor(np.zeros((2, 2, 3), dtype=np.uint8), imported.COLOR_BGR2GRAY)
            if module == "onnxruntime":
                imported.get_available_providers()
            report(True, package, version)
        except Exception as error:
            report(False, package, type(error).__name__ + "; reinstall requirements.txt")

    for name in ("ffmpeg", "ffprobe"):
        executable = getattr(config.media, name)
        try:
            result = subprocess.run(
                [executable, "-version"], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=15,
            )
            first_line = result.stdout.splitlines()
            report(result.returncode == 0, name, first_line[0] if first_line else "cannot read version")
        except (OSError, subprocess.TimeoutExpired):
            report(False, name, f"not executable: {executable}")

    cli = config.audio.ced_cli
    try:
        result = subprocess.run(
            [str(cli)], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=15,
        )
        usage = (result.stdout + result.stderr).lower()
        report("usage:" in usage and "ced-cli" in usage, "CED executable", str(cli))
    except (OSError, subprocess.TimeoutExpired):
        report(False, "CED executable", f"not executable: {cli}")
    model = config.audio.ced_model
    try:
        with model.open("rb") as stream:
            valid_header = stream.read(4) == b"GGUF"
            detail = "GGUF header check only"
            if model.name == "ced-base-f16.gguf":
                stream.seek(0)
                digest = hashlib.sha256()
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
                valid_header = valid_header and digest.hexdigest() == (
                    "5c058d9f7b737167195fa54eae4a2ae17658ac2c0a8073f7f116ba006b2ab32c"
                )
                detail = "official SHA256 matches" if valid_header else "incomplete or SHA256 mismatch"
        report(valid_header, "CED model", str(model) + f" ({detail})")
    except OSError:
        report(False, "CED model", f"not readable: {model}")

    vad_model = config.vad.model_path
    try:
        data = vad_model.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        expected = config.vad.model_sha256
        sha_ok = not expected or digest == expected
        import onnxruntime as ort

        session = ort.InferenceSession(str(vad_model), providers=["CPUExecutionProvider"])
        names = {item.name for item in session.get_inputs()}
        report(
            sha_ok and {"input", "state", "sr"} <= names,
            "Silero VAD model",
            f"{vad_model} ({len(data)} bytes, sha256 {'matches' if sha_ok else 'mismatch'})",
        )
    except Exception as error:
        report(False, "Silero VAD model", f"{vad_model}: {type(error).__name__}")

    # Model configuration (API keys, endpoints, model names) lives in
    # storage/model_settings.json and is managed by the Web settings panel;
    # the engine no longer reads api_keys.json at runtime.
    settings_path = _model_settings_path()
    report(
        settings_path.is_file(),
        "model_settings.json",
        str(settings_path) if settings_path.is_file() else f"{settings_path}（不存在）",
    )
    if settings_path.is_file():
        for purpose in ("vision", "asr"):
            described = _describe_purpose(purpose, settings_path)
            if described is None:
                report(False, f"{purpose} 用途模型", "无法读取 model_settings.json")
                continue
            configured = bool(described.get("configured"))
            model = described.get("model") or "-"
            report(
                configured,
                f"{purpose} 用途模型",
                f"{model}（已配置，未做网络验证）" if configured else "未配置：请到 Web「设置 → 模型服务」填写",
            )
    print(
        "\n提示：API Key 已从 api_keys.json 迁移到 storage/model_settings.json，"
        "请在 Web 设置面板的「模型服务」中配置。"
    )
    print(f"\n{failures} check(s) failed. Model compatibility and API access require a real video run.")
    return failures == 0