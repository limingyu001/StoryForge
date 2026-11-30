"""入口预处理。探测视频，然后分离出独立的画面和音频轨。"""

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .config import MediaConfig
from .contracts import MediaInfo, MediaTracks, TimeSpan, Track
from .telemetry import increment, submit_with_context

# 这些编码可以直接封装进 MP4，分离画面时无需重新编码
MP4_COPY_CODECS = frozenset({"h264", "hevc", "mpeg4", "av1", "vp9"})


def run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
    increment("external_commands")
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        )
    except FileNotFoundError as error:
        raise RuntimeError(
            f"找不到 {command[0]}，请检查 config.json 中的 ffmpeg/ffprobe 路径"
        ) from error
    except subprocess.CalledProcessError as error:
        lines = [line for line in (error.stderr or "").splitlines() if line.strip()]
        detail = lines[-1] if lines else "未知错误"
        raise RuntimeError(f"{Path(command[0]).name} 执行失败：{detail}") from error


def _probe(source: Path, config: MediaConfig) -> dict:
    command = [
        config.ffprobe,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(source),
    ]
    return json.loads(run_command(command).stdout)


def _first_stream(payload: dict, codec_type: str) -> dict | None:
    for stream in payload.get("streams", []):
        if stream.get("codec_type") != codec_type:
            continue
        if codec_type == "video" and stream.get("disposition", {}).get("attached_pic"):
            continue
        return stream
    return None


def _seconds(value: object, fallback: float | None = None) -> float | None:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback


def _duration_ms(payload: dict, video: dict) -> int:
    seconds = _seconds(payload.get("format", {}).get("duration"))
    if seconds is None:
        seconds = _seconds(video.get("duration"))
    if seconds is None or seconds <= 0:
        raise RuntimeError("FFprobe 没有返回有效时长")
    return max(1, round(seconds * 1000))


def _relative_span(stream: dict, video_start: float, duration_ms: int) -> TimeSpan:
    """把轨道时间换算成相对画面轨起点的区间，分离后的文件从零开始计时。"""
    start = max(0.0, (_seconds(stream.get("start_time"), 0.0) or 0.0) - video_start)
    start_ms = min(round(start * 1000), duration_ms)
    length = _seconds(stream.get("duration"))
    end_ms = duration_ms if length is None or length <= 0 else min(
        duration_ms, start_ms + round(length * 1000)
    )
    return TimeSpan(start_ms, max(start_ms, end_ms))


def _extract_video(
    source: Path, stream: dict, media_dir: Path, config: MediaConfig
) -> Path:
    codec = str(stream.get("codec_name") or "")
    suffix = ".mp4" if codec in MP4_COPY_CODECS else ".mkv"
    target = media_dir / f"video{suffix}"
    command = [
        config.ffmpeg,
        "-y",
        "-v",
        "error",
        "-i",
        str(source),
        "-map",
        f"0:{stream['index']}",
        "-an",
        "-c:v",
        "copy",
    ]
    if suffix == ".mp4":
        command += ["-movflags", "+faststart"]
    command.append(str(target))
    run_command(command)
    return target


def _extract_audio(
    source: Path, stream: dict, media_dir: Path, config: MediaConfig
) -> Path:
    target = media_dir / "audio.wav"
    run_command(
        [
            config.ffmpeg,
            "-y",
            "-v",
            "error",
            "-i",
            str(source),
            "-map",
            f"0:{stream['index']}",
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(target),
        ]
    )
    return target


def probe_media(source: Path, config: MediaConfig) -> MediaInfo:
    payload = _probe(source, config)
    video = _first_stream(payload, "video")
    if video is None:
        raise RuntimeError(f"{source.name} 中没有可用的视频流")
    return MediaInfo(
        source_video=source,
        duration_ms=_duration_ms(payload, video),
        has_audio=_first_stream(payload, "audio") is not None,
    )


def split_tracks(
    media: MediaInfo,
    output_dir: Path,
    config: MediaConfig,
    *,
    include_audio: bool = True,
) -> MediaTracks:
    payload = _probe(media.source_video, config)
    video_stream = _first_stream(payload, "video")
    if video_stream is None:
        raise RuntimeError(f"{media.source_video.name} 中没有可用的视频流")

    media_dir = output_dir / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    video_start = _seconds(video_stream.get("start_time"), 0.0) or 0.0

    audio_stream = (
        _first_stream(payload, "audio")
        if include_audio and media.has_audio
        else None
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        video_future = submit_with_context(
            pool, _extract_video, media.source_video, video_stream, media_dir, config
        )
        audio_future = (
            submit_with_context(
                pool, _extract_audio, media.source_video, audio_stream, media_dir, config
            )
            if audio_stream is not None
            else None
        )
        video_path = video_future.result()
        audio_path = audio_future.result() if audio_future is not None else None

    video_track = Track(
        file=video_path,
        span=_relative_span(video_stream, video_start, media.duration_ms),
    )
    audio_track = None
    if audio_stream is not None and audio_path is not None:
        audio_track = Track(
            file=audio_path,
            span=_relative_span(audio_stream, video_start, media.duration_ms),
        )

    return MediaTracks(video=video_track, audio=audio_track)
