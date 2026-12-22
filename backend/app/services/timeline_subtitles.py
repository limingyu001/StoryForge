"""Recognize the dialogue mix of an immutable editing sequence."""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from app.editing.schema import EditingDocument, item_timeline_end_ms, sequence_duration_ms
from app.rendering.audio_mix import render_audio_mix
from app.rendering.media import ffmpeg_bin
from app.rendering.resources import asset_file_path


#: backend/: the directory that holds both ``app/`` and ``model_gateway/``.
BACKEND_DIR = Path(__file__).resolve().parents[2]


class TimelineSubtitleError(RuntimeError):
    pass


class TimelineSubtitleCancelled(TimelineSubtitleError):
    pass


@dataclass(frozen=True)
class TimelineSubtitleCue:
    start_ms: int
    end_ms: int
    text: str


@dataclass(frozen=True)
class TimelineSubtitleResult:
    cues: list[TimelineSubtitleCue]
    duration_ms: int
    status: str
    language: str
    warnings: list[str]


class TimelineSubtitleService:
    def __init__(self, storage, settings) -> None:
        self.storage = storage
        self.settings = settings

    def transcribe(
        self,
        document: EditingDocument,
        sequence_id: str,
        *,
        cancelled: Callable[[], bool],
    ) -> TimelineSubtitleResult:
        self._check_cancelled(cancelled)
        snapshot = document.model_copy(deep=True)
        sequence = next(
            (item for item in snapshot.sequences if item.id == sequence_id),
            None,
        )
        if sequence is None:
            raise TimelineSubtitleError("找不到时间线")
        snapshot.sequences = [sequence]
        # Old subtitle items can extend past the selected media. Use the media
        # timeline and the renderer's real audio composition for recognition.
        sequence.tracks = [track for track in sequence.tracks if track.type != "subtitle"]
        duration_ms = sequence_duration_ms(sequence)
        assets = {asset.id: asset for asset in snapshot.assets.items}
        cuts: set[int] = set()
        audio_ids: set[str] = set()
        for track in sequence.tracks:
            if track.type != "audio" or track.state.muted:
                continue
            for item in track.items:
                if item.kind != "clip" or not item.enabled:
                    continue
                asset = assets[item.source.asset_id]
                library = asset.source.library
                if library is not None and library.type.lower() in {"bgm", "sfx"}:
                    item.enabled = False
                    continue
                audio_ids.add(item.id)
                cuts.update((item.timeline_start_ms, item_timeline_end_ms(item)))

        if not audio_ids or duration_ms <= 0:
            return TimelineSubtitleResult([], duration_ms, "ok", snapshot.settings.language, ["时间线没有可用于生成字幕的原声"])

        with tempfile.TemporaryDirectory(
            prefix="subtitle-asr-", dir=self.storage.project_dir(document.project_id)
        ) as directory:
            root = Path(directory)
            mixed = root / "mixed.wav"
            mono = root / "dialogue.wav"
            items_by_id = {
                item.id: item
                for track in snapshot.sequences[0].tracks
                for item in track.items
            }
            assets = {asset.id: asset for asset in snapshot.assets.items}
            if any(
                asset_file_path(
                    self.storage,
                    document.project_id,
                    assets.get(items_by_id[item_id].source.asset_id),
                )
                is None
                for item_id in audio_ids
                if item_id in items_by_id
            ):
                raise TimelineSubtitleError("时间线原声素材缺失，无法生成可靠字幕")
            render_audio_mix(
                snapshot,
                project_id=document.project_id,
                storage=self.storage,
                config=self.settings,
                output_path=mixed,
                duration_ms=duration_ms,
            )
            self._check_cancelled(cancelled)
            self._run([
                ffmpeg_bin(self.settings), "-v", "error", "-nostdin", "-y",
                "-i", str(mixed), "-ac", "1", "-ar", "16000",
                "-c:a", "pcm_s16le", str(mono),
            ], cancelled=cancelled, error="无法将时间线原声转换为字幕识别音频")

            cut_file = root / "cuts.json"
            cut_file.write_text(json.dumps(sorted(point for point in cuts if 0 < point < duration_ms)), encoding="utf-8")
            self._run([
                str(self.settings.analysis_python),
                str(self.settings.analysis_engine_root / "main.py"),
                "--timeline-audio", str(mono), "--cut-points", str(cut_file),
                "--output", str(root), "--config", str(self.settings.analysis_config),
                # Unified model settings forwarded to the engine subprocess.
                "--model-settings", str(self._model_settings_file()),
                "--gateway-root", str(BACKEND_DIR),
            ], cancelled=cancelled, error="时间线音频 VAD/ASR 字幕识别失败")
            try:
                payload = json.loads((root / "timeline_subtitles.json").read_text(encoding="utf-8"))
                return self._parse_result(payload, duration_ms)
            except (OSError, ValueError, KeyError, TypeError) as error:
                raise TimelineSubtitleError("时间线字幕识别结果无效") from error

    def _model_settings_file(self) -> Path:
        """storage/model_settings.json shared with FastAPI (Settings default)."""

        value = getattr(self.settings, "model_settings_file", None)
        if value:
            return Path(value)
        return BACKEND_DIR.parent / "storage" / "model_settings.json"

    @staticmethod
    def _check_cancelled(cancelled: Callable[[], bool]) -> None:
        if cancelled():
            raise TimelineSubtitleCancelled("已取消时间线字幕识别")

    def _run(self, command: list[str], *, cancelled, error: str) -> None:
        self._check_cancelled(cancelled)
        try:
            with subprocess.Popen(
                command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as process:
                deadline = time.monotonic() + self.settings.analysis_timeout_seconds
                try:
                    while process.poll() is None:
                        self._check_cancelled(cancelled)
                        if time.monotonic() >= deadline:
                            raise TimelineSubtitleError(f"{error}：超时")
                        time.sleep(0.25)
                    if process.returncode != 0:
                        raise TimelineSubtitleError(f"{error}（退出码 {process.returncode}）")
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait()
        except OSError as exc:
            raise TimelineSubtitleError(error) from exc

    @staticmethod
    def _parse_result(payload: dict, duration_ms: int) -> TimelineSubtitleResult:
        if not isinstance(payload, dict) or abs(payload["duration_ms"] - duration_ms) > 1:
            raise ValueError("Unexpected audio duration")
        status = payload["status"]
        if status not in {"ok", "partial", "unavailable"}:
            raise ValueError("Invalid transcription status")
        cues = []
        previous_end = 0
        for segment in payload["segments"]:
            start, end = segment["start_ms"], segment["end_ms"]
            text = segment["text"]
            if not (
                type(start) is int and type(end) is int
                and previous_end <= start < end <= duration_ms + 1
                and start < duration_ms and isinstance(text, str)
            ):
                raise ValueError("Invalid caption range")
            previous_end = end
            if segment["status"] == "ok" and text.strip():
                cues.append(TimelineSubtitleCue(start, min(end, duration_ms), text.strip()))
            elif status == "ok":
                status = "partial"
        if payload["has_speech"] and not cues:
            status = "unavailable"
        warnings = list(payload["warnings"])
        if not payload["has_speech"]:
            warnings.append("在剪后原声中没有检测到语音")
        language = payload["language"]
        return TimelineSubtitleResult(cues, duration_ms, status, language, warnings)
