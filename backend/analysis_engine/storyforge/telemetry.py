"""Scoped, thread-safe local diagnostics. No prompts, keys or responses are logged."""

import json
import logging
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path


_current = ContextVar("storyforge_run", default=None)
_COUNTERS = (
    "frames_sampled", "visual_segments", "audio_events", "audio_clips",
    "model_attempts", "model_retries", "frame_description_requests",
    "summary_requests", "frame_description_batches", "model_frame_compressed",
    "cache_hits", "cache_misses", "external_commands",
    "sed_classifications", "sed_silent_windows", "audio_boundaries_refined", "audio_boundaries_kept",
    "summary_cache_hits", "summary_cache_misses", "visual_changes_accepted", "visual_changes_rejected",
    "change_signals", "change_frames", "vad_chunks", "vad_speech_ranges",
    "speech_utterances", "asr_requests", "asr_retries", "asr_cache_hits",
    "asr_cache_misses", "asr_failures", "asr_empty", "asr_payload_fallbacks",
    "aggregation_requests", "aggregation_cache_hits", "aggregation_cache_misses",
    "aggregation_repairs", "aggregation_fallbacks", "key_moments",
)


def increment(name: str, count: int = 1) -> None:
    run = _current.get()
    if run is not None:
        with run["lock"]:
            counters = run["report"]["counters"]
            counters[name] = counters.get(name, 0) + count


def _write_progress(
    run: dict | None,
    event: str,
    stage_name: str,
    status: str,
    elapsed_seconds: float,
) -> None:
    """Append one progress event. Missing progress file means no-op."""
    if run is None:
        return
    path = run.get("progress_path")
    if path is None:
        return
    record = dict(
        event=event,
        stage=stage_name,
        status=status,
        elapsed_seconds=round(elapsed_seconds, 6),
        timestamp=datetime.now(timezone.utc).isoformat(),
    )
    try:
        with run["lock"]:
            with Path(path).open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                handle.flush()
    except OSError:
        # Progress reporting must never break the analysis itself.
        return


@contextmanager
def stage(name: str):
    run = _current.get()
    if run is None:
        yield
        return
    started = time.perf_counter()
    run["logger"].info("stage_start %s", name)
    _write_progress(run, "stage_start", name, "started", 0.0)
    status = "success"
    try:
        yield
    except BaseException:
        status = "failed"
        raise
    finally:
        elapsed = round(time.perf_counter() - started, 6)
        with run["lock"]:
            run["report"]["stages"].append(dict(name=name, status=status, elapsed_seconds=elapsed))
        _write_progress(run, "stage_end", name, status, elapsed)
        run["logger"].info("stage_end %s status=%s elapsed_seconds=%.6f", name, status, elapsed)


def timed(name: str):
    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            with stage(name):
                return function(*args, **kwargs)
        return wrapped
    return decorate


def submit_with_context(pool, function, *args):
    # Each task needs a distinct context; both frame and segment pools inherit the run.
    return pool.submit(copy_context().run, function, *args)


@contextmanager
def run_session(output_dir: Path, mode: str, progress_jsonl: Path | None = None):
    output_dir.mkdir(parents=True, exist_ok=True)
    debug_dir = output_dir / "debug"
    debug_dir.mkdir(parents=True, exist_ok=True)
    progress_path = Path(progress_jsonl) if progress_jsonl is not None else None
    if progress_path is not None:
        progress_path.parent.mkdir(parents=True, exist_ok=True)
        progress_path.write_text("", encoding="utf-8")
    run_id = uuid.uuid4().hex[:12]
    logger = logging.getLogger(f"storyforge.run.{run_id}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handlers = [logging.FileHandler(debug_dir / "analysis.log", encoding="utf-8"),
                logging.StreamHandler(sys.stderr)]
    for handler in handlers:
        handler.setFormatter(logging.Formatter(f"%(asctime)s %(levelname)s run={run_id} %(message)s"))
        logger.addHandler(handler)
    report = dict(run_id=run_id, mode=mode, status="running",
                  started_at_utc=datetime.now(timezone.utc).isoformat(),
                  counters={name: 0 for name in _COUNTERS}, stages=[])
    token = _current.set(
        dict(
            logger=logger,
            report=report,
            lock=threading.Lock(),
            progress_path=progress_path,
        )
    )
    started = time.perf_counter()
    logger.info("run_start mode=%s", mode)
    _write_progress(_current.get(), "run_start", mode, "started", 0.0)
    try:
        yield report
        report["status"] = "success"
    except BaseException as error:
        report["status"] = "failed"
        report["error_type"] = type(error).__name__
        logger.error("run_failed error_type=%s", type(error).__name__)
        raise
    finally:
        report["elapsed_seconds"] = round(time.perf_counter() - started, 6)
        _write_progress(
            _current.get(),
            "run_end",
            mode,
            "success" if report["status"] == "success" else "failed",
            report["elapsed_seconds"],
        )
        logger.info("run_end status=%s elapsed_seconds=%.6f counters=%s",
                    report["status"], report["elapsed_seconds"], json.dumps(report["counters"]))
        try:
            temporary = debug_dir / f"run_metrics.{run_id}.tmp"
            temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            temporary.replace(debug_dir / "run_metrics.json")
        finally:
            _current.reset(token)
            for handler in handlers:
                logger.removeHandler(handler)
                handler.close()
