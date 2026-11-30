"""Offline example for the two-JSON schema."""

from pathlib import Path

from .contracts import (
    AggregationResult,
    AnalysisResult,
    AudioClip,
    AudioResult,
    ChangeSignal,
    Frame,
    KeyMoment,
    MediaInfo,
    OverallAnalysis,
    SceneAnalysis,
    SoundEvent,
    SoundLabel,
    SpeechResult,
    TimeSpan,
    Utterance,
    VisualChange,
    VisualResult,
    VisualSegment,
)


def build_demo() -> AnalysisResult:
    signal = ChangeSignal(
        signal_id="signal_0001",
        segment_id="scene_0001",
        source="diff_peak",
        peak_ms=6000,
        span=TimeSpan(5000, 6000),
        strength=42.0,
        before_ms=5000,
        after_ms=6000,
        selected_frame_ids=("f00005000", "f00006000"),
        pair_complete=True,
    )
    visual = VisualResult(
        segments=[
            VisualSegment(
                segment_id="scene_0001",
                span=TimeSpan(0, 12000),
                frames=[
                    Frame(0, None, "人物站在门边。", "f00000000", "anchor"),
                    Frame(5000, None, "人物抬手。", "f00005000", "change", "signal_0001"),
                    Frame(6000, None, "门被打开。", "f00006000", "change", "signal_0001"),
                ],
                summary="人物站在门边，随后打开门。",
                changes=[
                    VisualChange(
                        TimeSpan(5000, 6000),
                        "门从关闭变为打开。",
                        ["f00005000", "f00006000"],
                        0.92,
                    )
                ],
                status="ok",
                change_signals=[signal],
            )
        ],
        excluded_ranges=[],
        change_signals=[signal],
        status="ok",
    )
    audio = AudioResult(
        has_audio=True,
        events=[
            SoundEvent(
                "event_0001",
                TimeSpan(0, 12000),
                "Speech",
                0.9,
                2,
                [SoundLabel("Conversation", 0.55)],
            )
        ],
        clips=[
            AudioClip(
                "clip_0001",
                "event_0001",
                TimeSpan(0, 12000),
                None,
            )
        ],
        status="ok",
    )
    speech = SpeechResult(
        has_speech=True,
        vad_ranges=[TimeSpan(1000, 9000)],
        utterances=[
            Utterance(
                utterance_id="uttr_0001",
                span=TimeSpan(1000, 9000),
                text="我先把门打开。",
                language="auto",
                status="ok",
                source_vad_spans=[TimeSpan(1000, 9000)],
                padding_ms=200,
                file=None,
                asr_span=TimeSpan(800, 9200),
            )
        ],
        transcript="我先把门打开。",
        language_requested="auto",
        status="ok",
    )
    overall = OverallAnalysis(
        source="model",
        title="开门演示",
        one_line_summary="人物说话后打开门。",
        summary="画面中人物站在门边，抬手后把门打开；同时有一段人声说明要开门，环境声持续存在。",
        content_type="生活记录",
        tone=["平静"],
        narrative_structure=[
            {"name": "开场", "span": {"start_ms": 0, "end_ms": 5000}, "description": "人物站在门边"}
        ],
        main_subjects=[
            {"name": "人物", "description": "画面主体", "scene_ids": ["scene_0001"]}
        ],
        locations=[],
        keywords=["门", "人物", "开门"],
        cross_modal_insights=["人声内容与打开门这个动作一致。"],
        evidence={
            "scene_ids": ["scene_0001"],
            "change_ids": ["change_0001"],
            "audio_event_ids": ["event_0001"],
            "utterance_ids": ["uttr_0001"],
        },
        editing_suggestions=[
            {
                "span": {"start_ms": 5000, "end_ms": 9000},
                "suggestion": "可用作动作转折点",
                "reason": "画面变化与人声同步",
            }
        ],
    )
    aggregation = AggregationResult(
        overall=overall,
        scene_summaries=[
            SceneAnalysis(
                scene_id="scene_0001",
                status="ok",
                summary="人物站在门边，说话后把门打开。",
                tags=["人物", "门", "开门"],
                narrative_role="开场",
                cross_modal=["人声内容与开门动作一致。"],
                highlight=True,
            )
        ],
        key_moments=[
            KeyMoment(
                moment_id="moment_0001",
                span=TimeSpan(5000, 9000),
                title="打开门",
                description="人物抬手后把门打开，同时说明要开门。",
                reason="画面变化与人声同步",
                scene_id="scene_0001",
                modalities=["visual", "audio", "speech"],
            )
        ],
        facets={
            "people": [{"name": "人物", "scene_ids": ["scene_0001"]}],
            "places": [],
            "objects": [{"name": "门", "scene_ids": ["scene_0001"]}],
            "actions": [{"name": "开门", "scene_ids": ["scene_0001"]}],
            "emotions": [],
            "topics": [{"name": "生活记录", "scene_ids": []}],
        },
        warnings=[],
    )
    return AnalysisResult(
        media=MediaInfo(Path("demo.mp4"), 12000, True),
        visual=visual,
        audio=audio,
        speech=speech,
        aggregation=aggregation,
        status="ok",
    )