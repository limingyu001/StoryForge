from __future__ import annotations

import sys
from pathlib import Path

import pytest

from app.core.config import Settings
from app.services.analysis_engine import (
    AnalysisEngineError,
    AnalysisEngineRunner,
    AnalysisEngineTimeout,
)
from app.storage.local import LocalStorageService

FAKE_MAIN = r'''
import argparse, json, os, sys, time
from pathlib import Path

parser = argparse.ArgumentParser()
for name in (
    "--video", "--output", "--config", "--progress-jsonl",
    "--model-settings", "--gateway-root",
):
    parser.add_argument(name)
args = parser.parse_args()
progress = Path(args.progress_jsonl)
progress.parent.mkdir(parents=True, exist_ok=True)
with progress.open("a", encoding="utf-8") as handle:
    handle.write(json.dumps({
        "event": "stage_start", "stage": "probe_media", "status": "started",
        "elapsed_seconds": 0, "timestamp": "test",
    }) + "\n")
sleep = os.environ.get("FAKE_SLEEP")
if sleep:
    time.sleep(float(sleep))
code = os.environ.get("FAKE_EXIT")
if code:
    sys.exit(int(code))
out = Path(args.output)
out.mkdir(parents=True, exist_ok=True)
(out / "analysis_detail.json").write_text("{}", encoding="utf-8")
(out / "search_index.json").write_text("{}", encoding="utf-8")
'''


def _make(tmp_path: Path, *, timeout: int = 30):
    engine = tmp_path / "engine"
    engine.mkdir(parents=True)
    (engine / "main.py").write_text(FAKE_MAIN, encoding="utf-8")
    settings = Settings(
        database_url="sqlite://",
        storage_root=tmp_path / "storage",
        analysis_engine_root=engine,
        analysis_python=Path(sys.executable),
        analysis_config=engine / "config.json",
        analysis_timeout_seconds=30,
    ).model_copy(update={"analysis_timeout_seconds": timeout})
    storage = LocalStorageService(
        root=tmp_path / "storage",
        max_upload_size_bytes=1024,
        allowed_extensions={".mp4"},
    )
    project_id = "project_" + "a" * 12
    storage.create_project_structure(project_id)
    source = storage.project_dir(project_id) / "source" / "video.mp4"
    source.write_bytes(b"video")
    runner = AnalysisEngineRunner(
        settings=settings, storage=storage, poll_interval_seconds=0.05
    )
    return runner, storage, project_id, source


def test_build_command(tmp_path: Path) -> None:
    runner, storage, project_id, source = _make(tmp_path)
    run_id = "run_" + "c" * 12
    output = storage.ensure_analysis_run_dir(project_id, "media_" + "b" * 12, run_id)
    progress = output / "debug" / "progress.jsonl"
    command = runner.build_command(
        source_path=source, output_dir=output, progress_path=progress
    )
    assert command[0] == sys.executable
    assert command[1].endswith("main.py")
    assert "--video" in command and str(source) in command
    assert "--output" in command and str(output) in command
    assert "--progress-jsonl" in command and str(progress) in command
    # Unified model settings are forwarded to the engine subprocess.
    assert "--model-settings" in command
    settings_path = command[command.index("--model-settings") + 1]
    assert settings_path == str(runner.settings.model_settings_file)
    assert "--gateway-root" in command
    gateway_root = Path(command[command.index("--gateway-root") + 1])
    assert (gateway_root / "model_gateway").is_dir()


def test_success_writes_log_and_progress(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("FAKE_SLEEP", raising=False)
    monkeypatch.delenv("FAKE_EXIT", raising=False)
    runner, storage, project_id, source = _make(tmp_path)
    run_id = "run_" + "c" * 12
    output = storage.ensure_analysis_run_dir(project_id, "media_" + "b" * 12, run_id)
    progress = output / "debug" / "progress.jsonl"
    ticks: list[float] = []
    result = runner.run(
        project_id=project_id,
        run_id=run_id,
        source_path=source,
        output_dir=output,
        progress_path=progress,
        on_tick=ticks.append,
    )
    assert result.exit_code == 0
    assert result.log_path.is_file()
    assert "started" in result.log_path.read_text(encoding="utf-8")
    assert progress.is_file() and "probe_media" in progress.read_text(encoding="utf-8")
    assert ticks


def test_nonzero_exit_code(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("FAKE_SLEEP", raising=False)
    monkeypatch.setenv("FAKE_EXIT", "3")
    runner, storage, project_id, source = _make(tmp_path)
    output = storage.ensure_analysis_run_dir(
        project_id, "media_" + "b" * 12, "run_" + "c" * 12
    )
    with pytest.raises(AnalysisEngineError) as caught:
        runner.run(
            project_id=project_id,
            run_id="run_" + "c" * 12,
            source_path=source,
            output_dir=output,
            progress_path=output / "debug" / "progress.jsonl",
        )
    assert caught.value.exit_code == 3


def test_timeout_terminates_process(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_SLEEP", "5")
    monkeypatch.delenv("FAKE_EXIT", raising=False)
    runner, storage, project_id, source = _make(tmp_path, timeout=1)
    output = storage.ensure_analysis_run_dir(
        project_id, "media_" + "b" * 12, "run_" + "c" * 12
    )
    with pytest.raises(AnalysisEngineTimeout):
        runner.run(
            project_id=project_id,
            run_id="run_" + "c" * 12,
            source_path=source,
            output_dir=output,
            progress_path=output / "debug" / "progress.jsonl",
        )


def test_build_command_image_mode(tmp_path: Path) -> None:
    runner, storage, project_id, source = _make(tmp_path)
    run_id = "run_" + "c" * 12
    output = storage.ensure_analysis_run_dir(project_id, "media_" + "b" * 12, run_id)
    progress = output / "debug" / "progress.jsonl"

    image_command = runner.build_command(
        source_path=source,
        output_dir=output,
        progress_path=progress,
        media_type="image",
    )
    assert "--image" in image_command and "--video" not in image_command
    assert str(source) in image_command

    video_command = runner.build_command(
        source_path=source,
        output_dir=output,
        progress_path=progress,
    )
    assert "--video" in video_command and "--image" not in video_command