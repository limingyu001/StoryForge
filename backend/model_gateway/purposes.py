"""The six model purposes a user configures in the settings panel."""

from __future__ import annotations

from enum import Enum


class Purpose(str, Enum):
    DIRECTOR = "director"
    EDITOR = "editor"
    VISION = "vision"
    EMBEDDING = "embedding"
    ASR = "asr"
    TTS = "tts"


PURPOSE_ORDER: tuple[str, ...] = tuple(p.value for p in Purpose)

PURPOSE_LABELS: dict[str, str] = {
    Purpose.DIRECTOR.value: "导演",
    Purpose.EDITOR.value: "剪辑",
    Purpose.VISION.value: "视觉",
    Purpose.EMBEDDING.value: "向量",
    Purpose.ASR.value: "ASR",
    Purpose.TTS.value: "TTS",
}

PURPOSE_DESCRIPTIONS: dict[str, str] = {
    Purpose.DIRECTOR.value: "导演 Agent：理解需求、组织段落与分镜决策。",
    Purpose.EDITOR.value: "剪辑 Agent：按分镜选镜头、定出入点、落时间线。",
    Purpose.VISION.value: "画面理解与跨模态汇总：逐帧/批量/拼图描述、镜头汇总、全局分析。",
    Purpose.EMBEDDING.value: "检索向量：素材分块与查询语句的 embedding。",
    Purpose.ASR.value: "语音识别：把对白音轨转成文字。",
    Purpose.TTS.value: "语音合成：把文字转成配音音频。",
}

#: Which request shape a purpose uses. Drives adapter selection and probing.
PURPOSE_KINDS: dict[str, str] = {
    Purpose.DIRECTOR.value: "chat",
    Purpose.EDITOR.value: "chat",
    Purpose.VISION.value: "chat",
    Purpose.EMBEDDING.value: "embedding",
    Purpose.ASR.value: "asr",
    Purpose.TTS.value: "tts",
}

CHAT_PURPOSES = frozenset(
    {Purpose.DIRECTOR.value, Purpose.EDITOR.value, Purpose.VISION.value}
)

#: Purposes whose model call must not ask the model to "think" by default.
THINKING_DISABLED_PURPOSES = frozenset(
    {Purpose.DIRECTOR.value, Purpose.EDITOR.value}
)


def normalize_purpose(value) -> str:
    if isinstance(value, Purpose):
        return value.value
    text = str(value or "").strip().lower()
    if text not in PURPOSE_LABELS:
        raise ValueError(f"unknown model purpose: {value!r}")
    return text


def purpose_label(value) -> str:
    return PURPOSE_LABELS.get(normalize_purpose(value), str(value))


def purpose_kind(value) -> str:
    return PURPOSE_KINDS[normalize_purpose(value)]


__all__ = [
    "CHAT_PURPOSES",
    "PURPOSE_DESCRIPTIONS",
    "PURPOSE_KINDS",
    "PURPOSE_LABELS",
    "PURPOSE_ORDER",
    "THINKING_DISABLED_PURPOSES",
    "Purpose",
    "normalize_purpose",
    "purpose_kind",
    "purpose_label",
]
