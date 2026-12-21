"""Embedding adapters: OpenAI-compatible /embeddings and DashScope native."""

from __future__ import annotations

from typing import Any

from model_gateway.catalog import DASHSCOPE_NATIVE_BEIJING, DASHSCOPE_NATIVE_INTL
from model_gateway.errors import EmbeddingDimMismatchError, ModelProtocolError

NATIVE_PATH = "/api/v1/services/embeddings/text-embedding/text-embedding"


def openai_url(base_url: str) -> str:
    return f"{base_url.rstrip('/')}/embeddings"


def dashscope_native_url(base_url: str, region: str | None = None) -> str:
    base = (base_url or "").strip().rstrip("/")
    if not base:
        base = (
            DASHSCOPE_NATIVE_INTL
            if "international" in str(region or "").lower()
            else DASHSCOPE_NATIVE_BEIJING
        )
    if base.endswith(NATIVE_PATH):
        return base
    if base.endswith("/compatible-mode/v1"):
        base = base[: -len("/compatible-mode/v1")]
    return f"{base.rstrip('/')}{NATIVE_PATH}"


def build_openai_body(
    model: str,
    texts: list[str],
    *,
    dimensions: int | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"model": model, "input": list(texts)}
    if dimensions:
        body["dimensions"] = int(dimensions)
    return body


def build_native_body(
    model: str,
    texts: list[str],
    *,
    text_type: str | None,
    instruct: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"model": model, "input": {"texts": list(texts)}}
    parameters: dict[str, Any] = {}
    if text_type:
        parameters["text_type"] = text_type
    if instruct:
        parameters["instruct"] = instruct
    if parameters:
        body["parameters"] = parameters
    return body


def _ordered_vectors(candidates: Any, expected: int, dim: int) -> list[list[float]]:
    if not isinstance(candidates, list):
        raise ModelProtocolError("Embedding 响应缺少 embeddings")
    ordered: list[tuple[int, list[float]]] = []
    for index, item in enumerate(candidates):
        text_index = index
        vector: Any = item
        if isinstance(item, dict):
            if isinstance(item.get("text_index"), int):
                text_index = item["text_index"]
            elif isinstance(item.get("index"), int):
                text_index = item["index"]
            vector = item.get("embedding")
        if not isinstance(vector, list) or not vector:
            raise ModelProtocolError("Embedding 响应向量为空")
        if len(vector) != dim:
            raise EmbeddingDimMismatchError(
                f"Embedding 维度不符：期望 {dim}，实际 {len(vector)}。"
                "向量列固定 1024 维，换模型需迁移数据库。"
            )
        ordered.append((text_index, [float(value) for value in vector]))
    if len(ordered) != expected:
        raise ModelProtocolError(
            f"Embedding 数量不符：期望 {expected}，实际 {len(ordered)}"
        )
    ordered.sort(key=lambda pair: pair[0])
    return [vector for _, vector in ordered]


def parse_native(payload: Any, expected: int, dim: int) -> list[list[float]]:
    if not isinstance(payload, dict):
        raise ModelProtocolError("Embedding 响应不是 JSON 对象")
    output = payload.get("output")
    candidates: Any = None
    if isinstance(output, dict):
        candidates = output.get("embeddings")
        if candidates is None:
            candidates = output.get("data")
    if candidates is None:
        candidates = payload.get("data")
    return _ordered_vectors(candidates, expected, dim)


def parse_openai(payload: Any, expected: int, dim: int) -> list[list[float]]:
    if not isinstance(payload, dict):
        raise ModelProtocolError("Embedding 响应不是 JSON 对象")
    return _ordered_vectors(payload.get("data"), expected, dim)


__all__ = [
    "NATIVE_PATH",
    "build_native_body",
    "build_openai_body",
    "dashscope_native_url",
    "openai_url",
    "parse_native",
    "parse_openai",
]
