"""StoryForge 音画分析框架入口。"""

import argparse
import json
import sys
from pathlib import Path

from storyforge.config import load_config
from storyforge.demo import build_demo
from storyforge.image_analysis import analyze_image
from storyforge.output import write_results
from storyforge.pipeline import analyze_video, extract_frames_only
from storyforge.telemetry import run_session, stage

_ENGINE_DIR = Path(__file__).resolve().parent
#: backend/: holds both app/ and model_gateway/ (default when not overridden).
_DEFAULT_GATEWAY_ROOT = _ENGINE_DIR.parent
#: storage/model_settings.json, the single source of truth for model config.
_DEFAULT_MODEL_SETTINGS = _ENGINE_DIR.parent.parent / "storage" / "model_settings.json"


def _bootstrap_model_gateway(gateway_root: Path, model_settings: Path) -> None:
    """Put backend/ on sys.path and bind the gateway to storage/model_settings.json.

    The engine imports model_gateway lazily, so failing here is reported by the
    callers that actually need a model (with a clear error) instead of at
    import time.
    """

    root = str(gateway_root)
    if root not in sys.path:
        sys.path.insert(0, root)
    from model_gateway.bootstrap import bootstrap_gateway

    bootstrap_gateway(model_settings)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    project_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="StoryForge 音画分析框架")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="用示例数据生成两份 JSON")
    mode.add_argument("--check-env", action="store_true", help="检查运行环境，不调用付费 API")
    mode.add_argument("--video", type=Path, help="输入视频路径")
    mode.add_argument("--image", type=Path, help="输入图片路径（单次视觉模型分析）")
    mode.add_argument("--timeline-audio", type=Path, help="剪后 16kHz 单声道原声 WAV；只做字幕转录")
    mode.add_argument(
        "--frames-only",
        type=Path,
        metavar="VIDEO",
        help="只抽帧，不上传模型、不处理音频",
    )
    parser.add_argument("--output", type=Path, help="输出目录")
    parser.add_argument("--config", type=Path, default=project_dir / "config.json")
    parser.add_argument(
        "--model-settings",
        type=Path,
        default=_DEFAULT_MODEL_SETTINGS,
        help="模型配置文件（storage/model_settings.json）；由 FastAPI 侧透传",
    )
    parser.add_argument(
        "--gateway-root",
        type=Path,
        default=_DEFAULT_GATEWAY_ROOT,
        help="包含 model_gateway 包的目录（默认 backend/）；由 FastAPI 侧透传",
    )
    parser.add_argument("--cut-points", type=Path, help="字幕转录使用的剪辑点 JSON（毫秒数组）")
    parser.add_argument(
        "--progress-jsonl",
        type=Path,
        help="可选：把阶段开始/结束事件写成 JSONL，供上层任务系统读取进度",
    )
    args = parser.parse_args()

    if args.check_env:
        from storyforge.doctor import check_environment

        try:
            ready = check_environment(
                load_config(args.config), args.model_settings
            )
        except (OSError, ValueError, TypeError, KeyError) as error:
            parser.exit(1, f"配置读取失败：{error}\n")
        parser.exit(0 if ready else 1)

    if args.frames_only:
        output_name = f"{args.frames_only.stem}_frames"
    elif args.timeline_audio:
        output_name = f"{args.timeline_audio.stem}_subtitles"
    elif args.image:
        output_name = args.image.stem
    elif args.demo:
        output_name = "demo"
    else:
        output_name = args.video.stem
    output_dir = args.output or project_dir / "outputs" / output_name

    if not args.demo:
        source = (
            args.frames_only or args.timeline_audio or args.image or args.video
        ).expanduser().resolve()
        if not source.is_file():
            parser.error(f"找不到媒体文件 {source}")

    processing_mode = (
        "frames_only" if args.frames_only else (
            "timeline_subtitles" if args.timeline_audio else (
                "image_analysis" if args.image else ("demo" if args.demo else "analysis")
            )
        )
    )
    try:
        with run_session(output_dir, processing_mode, args.progress_jsonl):
            with stage("config"):
                config = load_config(args.config)
            # Model configuration (key/model/endpoint/params) is resolved by
            # model_gateway from storage/model_settings.json. --demo never
            # touches a model, so it skips the bootstrap.
            if not args.demo:
                with stage("model_gateway"):
                    _bootstrap_model_gateway(
                        args.gateway_root.expanduser().resolve(),
                        args.model_settings.expanduser(),
                    )
            if args.demo:
                with stage("demo"):
                    result = build_demo()
                with stage("write_results"):
                    paths = write_results(result, output_dir, processing_mode, config)
            elif args.frames_only:
                paths = [extract_frames_only(source, output_dir, config)]
            elif args.timeline_audio:
                from storyforge.timeline_subtitles import transcribe_timeline

                cuts = [] if not args.cut_points else json.loads(
                    args.cut_points.read_text(encoding="utf-8-sig")
                )
                if not isinstance(cuts, list) or any(type(point) is not int for point in cuts):
                    raise ValueError("剪辑点必须是毫秒整数数组")
                paths = [transcribe_timeline(source, output_dir, config, tuple(cuts))]
            elif args.image:
                result = analyze_image(source, output_dir, config)
                with stage("write_results"):
                    paths = write_results(result, output_dir, processing_mode, config)
            else:
                result = analyze_video(source, output_dir, config)
                with stage("write_results"):
                    paths = write_results(result, output_dir, processing_mode, config)
    except NotImplementedError as error:
        parser.exit(2, f"待接入：{error}\n可运行 python main.py --demo 查看输出结构。\n")
    except (RuntimeError, OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(1, f"处理失败：{error}\n")
    except Exception as error:  # noqa: BLE001 - gateway errors are config errors
        from storyforge.llm import is_model_gateway_error

        if not is_model_gateway_error(error):
            raise
        parser.exit(1, f"模型配置或调用失败：{error}\n请到 Web「设置 → 模型服务」检查该用途的配置。\n")

    for path in paths:
        print(path.resolve())


if __name__ == "__main__":
    main()
