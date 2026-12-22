"""图片素材分析分支：单次视觉模型调用，产出与视频 overall 同构的描述。"""

from pathlib import Path

from .config import Config
from .contracts import (
    AggregationResult,
    AnalysisResult,
    AudioResult,
    MediaInfo,
    OverallAnalysis,
    SpeechResult,
    VisualResult,
)
from .llm import (
    DashScopeClient,
    ensure_models_configured,
    load_json_object,
    resolved_model,
)
from .telemetry import increment, stage

_DECODE_ERROR = "图片无法解码或格式不支持（仅支持 PNG/JPG/WebP 等位图）"
_FALLBACK_WARNING = {
    "code": "image_analysis_fallback",
    "message": "图片描述模型返回无法解析，已使用兜底描述",
}
_IMAGE_PROMPT = (
    "请分析这张图片素材，只输出一个 JSON 对象，不要输出 Markdown 代码围栏或额外说明。\n"
    "JSON 对象必须包含以下字段：\n"
    '  "title": 字符串，不超过 60 字的标题；\n'
    '  "one_line_summary": 字符串，不超过 80 字的一句话摘要；\n'
    '  "summary": 字符串，不超过 600 字的整体描述；\n'
    '  "content_type": 字符串，内容类型（如摄影照片、插画、海报、截图等）；\n'
    '  "tone": 字符串数组，画面情绪或风格；\n'
    '  "keywords": 字符串数组，标签关键词，最多 12 个；\n'
    '  "main_subjects": 主要主体，字符串数组或 {"name": "...", "description": "..."} 数组；\n'
    '  "locations": 场景地点，字符串数组或 {"name": "...", "description": "..."} 数组。\n'
    "请只依据图片内容作答；不要输出时间点、时间段或分镜信息。"
)


def _clean(value, limit: int | None = None) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if limit is not None:
        text = text[:limit].strip()
    return text


def _string_list(value, *, max_items: int) -> list[str]:
    if isinstance(value, str):
        raw = [value]
    elif isinstance(value, list):
        raw = value
    else:
        raw = []
    items: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if not text or text in seen:
            continue
        seen.add(text)
        items.append(text)
        if len(items) >= max_items:
            break
    return items


def _entities(value, *, max_items: int = 8) -> list[dict]:
    if isinstance(value, str):
        raw = [value]
    elif isinstance(value, dict):
        raw = [value]
    elif isinstance(value, list):
        raw = value
    else:
        raw = []
    entities: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if isinstance(item, str):
            name = item.strip()
            description = ""
        elif isinstance(item, dict):
            name = _clean(item.get("name"))
            description = _clean(item.get("description"))
        else:
            continue
        if not name or name in seen:
            continue
        seen.add(name)
        entities.append({"name": name, "description": description, "scene_ids": []})
        if len(entities) >= max_items:
            break
    return entities


def _empty_evidence() -> dict:
    return {
        "scene_ids": [],
        "change_ids": [],
        "audio_event_ids": [],
        "utterance_ids": [],
    }


def _parse_overall(payload: dict, config: Config) -> OverallAnalysis | None:
    title = _clean(payload.get("title"), 60)
    one_line_summary = _clean(payload.get("one_line_summary"), 80)
    summary = _clean(payload.get("summary"), config.aggregation.max_overall_chars)
    if not title or not one_line_summary or not summary:
        return None
    content_type = _clean(payload.get("content_type"), 40) or "image"
    return OverallAnalysis(
        source="model",
        title=title,
        one_line_summary=one_line_summary,
        summary=summary,
        content_type=content_type,
        tone=_string_list(payload.get("tone"), max_items=6),
        narrative_structure=[],
        main_subjects=_entities(payload.get("main_subjects"), max_items=8),
        locations=_entities(payload.get("locations"), max_items=8),
        keywords=_string_list(payload.get("keywords"), max_items=12),
        cross_modal_insights=[],
        evidence=_empty_evidence(),
        editing_suggestions=[],
    )


def _fallback_overall(
    source: Path, width: int, height: int, config: Config
) -> OverallAnalysis:
    file_name = source.name or "image"
    title = (source.stem or file_name)[:60]
    one_line_summary = f"图片素材：{file_name}"[:80]
    summary = (
        f"图片素材 {file_name}，尺寸 {width}×{height} 像素。"
        "未能从模型返回解析出图片描述。"
    )[: config.aggregation.max_overall_chars]
    return OverallAnalysis(
        source="fallback",
        title=title,
        one_line_summary=one_line_summary,
        summary=summary,
        content_type="image",
        tone=[],
        narrative_structure=[],
        main_subjects=[],
        locations=[],
        keywords=[],
        cross_modal_insights=[],
        evidence=_empty_evidence(),
        editing_suggestions=[],
    )


def _decode_image(source: Path) -> tuple[int, int]:
    import cv2
    import numpy as np

    data = source.read_bytes()
    if not data:
        raise RuntimeError(_DECODE_ERROR)
    try:
        image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    except Exception as error:  # noqa: BLE001 - OpenCV reports malformed bytes as cv2.error
        raise RuntimeError(_DECODE_ERROR) from error
    if image is None or getattr(image, "size", 0) == 0 or getattr(image, "ndim", 0) < 2:
        raise RuntimeError(_DECODE_ERROR)
    height, width = int(image.shape[0]), int(image.shape[1])
    if width <= 0 or height <= 0:
        raise RuntimeError(_DECODE_ERROR)
    return width, height


def _vision_client(config: Config) -> DashScopeClient:
    return DashScopeClient(
        "",
        resolved_model("vision", config.visual.dashscope_model),
        temperature=config.visual.model_temperature,
        max_retries=config.visual.model_max_retries,
        backoff_ms=config.visual.model_retry_backoff_ms,
    )


def analyze_image(
    source: Path,
    output_dir: Path,
    config: Config,
    *,
    client=None,
) -> AnalysisResult:
    del output_dir  # 图片分支不写中间文件；输出由 write_results 负责。
    with stage("image"):
        width, height = _decode_image(source)
        increment("image_analysis_requests", 1)
        ensure_models_configured("vision")
        vision_client = client if client is not None else _vision_client(config)
        raw = vision_client.call_vision(source, _IMAGE_PROMPT, "图片分析")
        payload = load_json_object(raw) if isinstance(raw, str) else None
        overall = _parse_overall(payload, config) if isinstance(payload, dict) else None
        if overall is None:
            warnings = [dict(_FALLBACK_WARNING)]
            overall = _fallback_overall(source, width, height, config)
            status = "partial"
            aggregation_status = "failed"
        else:
            warnings = []
            status = "ok"
            aggregation_status = "ok"

    media = MediaInfo(source, None, False, "image")
    visual = VisualResult(
        segments=[],
        excluded_ranges=[],
        change_signals=[],
        status="unavailable",
    )
    audio = AudioResult(
        has_audio=False,
        events=[],
        clips=[],
        status="unavailable",
    )
    speech = SpeechResult(
        has_speech=False,
        vad_ranges=[],
        utterances=[],
        transcript="",
        language_requested="",
        status="unavailable",
    )
    aggregation = AggregationResult(
        overall=overall,
        scene_summaries=[],
        key_moments=[],
        facets={},
        warnings=list(warnings),
        status=aggregation_status,
    )
    return AnalysisResult(
        media=media,
        visual=visual,
        audio=audio,
        speech=speech,
        aggregation=aggregation,
        status=status,
        warnings=list(warnings),
    )
