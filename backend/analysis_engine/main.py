"""StoryForge 音画分析框架入口。"""

import argparse
import json
import sys
from pathlib import Path

from storyforge.config import load_config
from storyforge.demo import build_demo
from storyforge.output import write_results
from storyforge.pipeline import analyze_video, extract_frames_only
from storyforge.telemetry import run_session, stage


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
    mode.add_argument("--timeline-audio", type=Path, help="剪后 16kHz 单声道原声 WAV；只做字幕转录")
    mode.add_argument(
        "--frames-only",
        type=Path,
        metavar="VIDEO",
        help="只抽帧，不上传模型、不处理音频",
    )
    parser.add_argument("--output", type=Path, help="输出目录")
    parser.add_argument("--config", type=Path, default=project_dir / "config.json")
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
            ready = check_environment(load_config(args.config))
        except (OSError, ValueError, TypeError, KeyError) as error:
            parser.exit(1, f"配置读取失败：{error}\n")
        parser.exit(0 if ready else 1)

    if args.frames_only:
        output_name = f"{args.frames_only.stem}_frames"
    elif args.timeline_audio:
        output_name = f"{args.timeline_audio.stem}_subtitles"
    elif args.demo:
        output_name = "demo"
    else:
        output_name = args.video.stem
    output_dir = args.output or project_dir / "outputs" / output_name

    if not args.demo:
        source = (args.frames_only or args.timeline_audio or args.video).expanduser().resolve()
        if not source.is_file():
            parser.error(f"找不到媒体文件 {source}")

    processing_mode = (
        "frames_only" if args.frames_only else (
            "timeline_subtitles" if args.timeline_audio else ("demo" if args.demo else "analysis")
        )
    )
    try:
        with run_session(output_dir, processing_mode, args.progress_jsonl):
            with stage("config"):
                config = load_config(args.config)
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
            else:
                result = analyze_video(source, output_dir, config)
                with stage("write_results"):
                    paths = write_results(result, output_dir, processing_mode, config)
    except NotImplementedError as error:
        parser.exit(2, f"待接入：{error}\n可运行 python main.py --demo 查看输出结构。\n")
    except (RuntimeError, OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(1, f"处理失败：{error}\n")

    for path in paths:
        print(path.resolve())


if __name__ == "__main__":
    main()
