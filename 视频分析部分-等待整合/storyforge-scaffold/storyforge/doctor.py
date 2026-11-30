"""Read-only environment checks; never print credentials or call paid APIs."""

import hashlib
import importlib
import importlib.metadata
import subprocess
import sys
from pathlib import Path

from .config import Config


def _git_ignored(path: Path) -> bool | None:
    try:
        result = subprocess.run(
            ["git", "check-ignore", "-q", path.name],
            cwd=path.parent,
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.returncode == 0


def check_environment(config: Config) -> bool:
    failures = 0

    def report(ok: bool, name: str, detail: str) -> None:
        nonlocal failures
        failures += not ok
        print(f"[{'OK' if ok else 'FAIL'}] {name}: {detail}")

    report(sys.version_info >= (3, 10), "Python", f"{sys.version.split()[0]} ({sys.executable})")
    report(sys.prefix != sys.base_prefix, "virtual environment", sys.prefix)
    for package, module in (
        ("numpy", "numpy"),
        ("opencv-python", "cv2"),
        ("scenedetect", "scenedetect"),
        ("onnxruntime", "onnxruntime"),
        ("dashscope", "dashscope"),
        ("requests", "requests"),
    ):
        try:
            imported = importlib.import_module(module)
            version = importlib.metadata.version(package)
            if module == "numpy" and int(version.split(".")[0]) >= 2:
                raise RuntimeError("requires NumPy < 2; install requirements.txt")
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

    keys = config.api_keys
    report(config.api_keys_path.is_file(), "api_keys.json", str(config.api_keys_path))
    report(bool(keys.dashscope), "dashscope key", "present (not authenticated)" if keys.dashscope else "missing")
    report(bool(keys.mimo), "mimo key", "present (not authenticated)" if keys.mimo else "missing")
    ignored = _git_ignored(config.api_keys_path)
    if ignored is None:
        print("[WARN] git ignore check: git unavailable; verify api_keys.json is ignored manually")
    else:
        report(ignored, "api_keys.json ignored", "git check-ignore")
    print(f"\n{failures} check(s) failed. Model compatibility and API access require a real video run.")
    return failures == 0