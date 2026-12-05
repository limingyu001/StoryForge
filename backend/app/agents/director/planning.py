"""Pure planning helpers shared by generation and conversation revisions.

These functions intentionally know nothing about the state machine, the
checkpoint store or the database. ``DirectorOrchestrator`` delegates to them,
and the revision planner reuses the same prompts/coercion so a conversation
revision looks like a normal director decision.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from app.agents.director.contracts import (
    STRUCTURES,
    Act,
    DirectorInput,
    Shot,
    Story,
)
from app.agents.director.index_view import IndexView


def preset_structure(inp: DirectorInput) -> str:
    mapping = {
        "chaptered": "chaptered",
        "chronological": "chronological",
        "three_act": "three_act",
        "hook_first": "hook_first",
        "auto": "chaptered",
    }
    return mapping.get(inp.policy.narrative_preset, "chaptered")


def build_planning_context(
    inp: DirectorInput,
    view: IndexView,
    *,
    structure: str | None = None,
) -> dict[str, Any]:
    constraints = inp.constraints
    target = inp.intent.target_duration_ms
    count = constraints.target_acts
    per_act = max(1, target // count)
    media_ids = view.media_ids()
    acts = []
    for index in range(count):
        start = index * per_act
        act_target = target - start if index == count - 1 else per_act
        acts.append(
            Act(
                act_id=f"act_{index + 1}",
                purpose=f"第 {index + 1} 段：承接素材时间线",
                target_ms=act_target,
                media_ids=media_ids,
                scene_ids=[s.scene_id for s in view.scenes][:4],
            ).model_dump(mode="json")
        )
    return {
        "structure": structure or preset_structure(inp),
        "logline": inp.intent.raw_text[:80] or "按素材时间线展开的横屏长片",
        "acts": acts,
    }


def context_json(inp: DirectorInput) -> dict[str, Any]:
    index = inp.index
    return {
        "generated_at_utc": index.get("generated_at_utc", ""),
        "truncated": index.get("truncated", False),
        "media": index.get("media", []),
        "overviews": index.get("overviews", {}),
        "scenes": index.get("scenes", []),
        "key_moments": index.get("key_moments", []),
        "utterances": index.get("utterances", []),
    }


def dump(value: Any, limit: int = 60_000) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "…(truncated)"


def build_act_evidence(
    act: Act,
    index: dict[str, Any],
    view: IndexView,
) -> dict[str, Any]:
    allowed = set(act.media_ids) or set(view.media_ids())
    media = [
        item
        for item in index.get("media", [])
        if isinstance(item, dict) and item.get("media_id") in allowed
    ]
    scenes = [
        item
        for item in index.get("scenes", [])
        if isinstance(item, dict) and item.get("media_id") in allowed
    ]
    moments = [
        item
        for item in index.get("key_moments", [])
        if isinstance(item, dict) and item.get("media_id") in allowed
    ]
    utterances = [
        item
        for item in index.get("utterances", [])
        if isinstance(item, dict) and item.get("media_id") in allowed
    ]
    overviews = {
        media_id: overview
        for media_id, overview in (index.get("overviews") or {}).items()
        if media_id in allowed
    }
    return {
        "media": media,
        "overviews": overviews,
        "scenes": scenes,
        "key_moments": moments,
        "utterances": utterances,
    }


def shot_schema(act_id: str) -> str:
    return (
        '{"shot_id":"shot_temp","act_id":"' + act_id + '",'
        '"source":{"media_id":"media_x","in_ms":0,"out_ms":3000},'
        '"role":"hook|build|turn|payoff|outro","purpose":"一句话说明这场戏",'
        '"evidence_refs":{"scene_ids":["media_x:scene_0001"],"moment_ids":[],"utterance_ids":[]},'
        '"speed":1.0,"transition_in":"cut|fade|dissolve|whip","transition_ms":0,'
        '"framing":{"mode":"original|crop_center|kenburns","scale":1.0},'
        '"subtitle":null,'
        '"audio":{"keep_native":true,"native_gain_db":0,"music_cue_id":null,"duck_db":-8},'
        '"confidence":0.8,"uncertain_reason":null}'
    )


def shot_rules(inp: DirectorInput) -> str:
    constraints = inp.constraints
    return (
        f"单镜头时长必须在 {constraints.min_shot_ms}-{constraints.max_shot_ms}ms；"
        "source.in_ms/out_ms 是该素材内的局部毫秒，必须满足 "
        "0 <= in_ms < out_ms <= 该素材 duration_ms；"
        "每个镜头 evidence_refs 至少一个非空，且 ID 必须原样来自下方 scenes/key_moments/utterances；"
        "source.media_id 必须是该幕 media 清单中的一个；"
        "transition_in 为 cut 时 transition_ms 必须为 0，否则 0-800；"
        f"speed 必须在 0.5-2.0；confidence 在 0-1，低于 0.5 必须给 uncertain_reason；"
        f"全片镜头数不超过 {constraints.max_shots}，单幕不超过 {constraints.max_shots_per_act}。"
        "禁止编造任何 ID 或时间区间。"
    )


def planning_prompt(
    inp: DirectorInput,
    context: dict[str, Any],
    *,
    structure: str | None = None,
) -> str:
    return (
        "你是视频剪辑导演。第一步：阅读项目的素材清单与内容分析结果，"
        "判断每个素材适合承担什么叙事作用；第二步：为用户需求规划故事板结构。\n"
        f"用户需求：{inp.intent.raw_text or '（未填写，自行判断）'}\n"
        f"目标时长：{inp.intent.target_duration_ms}ms；"
        f"目标幕数：{inp.constraints.target_acts}（允许 ±1）\n"
        f"结构预设：{structure or preset_structure(inp)}\n"
        f"素材与分析索引（JSON）：{dump(context_json(inp))}\n"
        "只输出一个 JSON 对象，格式：\n"
        '{"structure":"chaptered|chronological|three_act|hook_first|montage",'
        '"logline":"一句话故事线",'
        '"acts":[{"act_id":"act_1","purpose":"这一幕讲什么",'
        '"target_ms":100000,"media_ids":["media_x"],'
        '"scene_ids":["media_x:scene_0001"]}]}\n'
        "要求：act_id 从 act_1 连续编号；acts[].target_ms 之和接近目标时长；"
        "每幕 media_ids 必须来自素材清单；scene_ids 必须原样引用索引里的 scene_id；"
        "先决定每一幕使用哪些素材的哪些场景，再分配时长。"
    )


def scripting_prompt(
    act: Act,
    inp: DirectorInput,
    view: IndexView,
    story: Story | None,
) -> str:
    evidence = build_act_evidence(act, inp.index, view)
    story_payload = story.model_dump(mode="json") if story is not None else {}
    return (
        f"现在为第 {act.act_id} 幕生成镜头表。这一幕的目标时长是 {act.target_ms}ms，"
        f"这一幕主要讲述：{act.purpose or '承接素材时间线'}。\n"
        f"故事结构：{dump(story_payload, 8000)}\n"
        f"本幕可用的素材与证据（JSON）：{dump(evidence)}。\n"
        f"镜头规则：{shot_rules(inp)}\n"
        "先根据证据决定这一场戏怎么讲，再给出具体 in/out。"
        "所有镜头按成片顺序排列；本幕镜头总屏幕时长应接近 target_ms（±15%）。\n"
        "只输出一个 JSON 对象：{\"shots\":[shot, ...]}。每个 shot 的字段与示例：\n"
        f"{shot_schema(act.act_id)}"
    )


def coerce_story(
    payload: Any,
    inp: DirectorInput,
    view: IndexView,
    *,
    structure: str | None = None,
) -> Story | None:
    """Normalise a model-authored story skeleton.

    Unknown extra keys are ignored, fabricated media/scene IDs are dropped, and
    an invalid structure falls back to the configured preset. ``None`` means the
    deterministic act layout should be used.
    """

    if not isinstance(payload, dict):
        return None
    raw_acts = payload.get("acts")
    if not isinstance(raw_acts, list) or not raw_acts:
        return None

    resolved_structure = payload.get("structure")
    if resolved_structure not in STRUCTURES:
        resolved_structure = structure or preset_structure(inp)

    valid_media = set(view.media_ids())
    valid_scenes = view.scene_ids
    default_target = max(
        1,
        inp.intent.target_duration_ms // max(1, len(raw_acts)),
    )

    acts: list[dict[str, Any]] = []
    seen: set[str] = set()
    for number, item in enumerate(raw_acts, start=1):
        if not isinstance(item, dict):
            continue
        act_id = str(item.get("act_id") or f"act_{number}").strip()
        if not act_id or act_id in seen:
            act_id = f"act_{number}"
        seen.add(act_id)
        try:
            target_ms = int(item.get("target_ms") or 0)
        except (TypeError, ValueError):
            target_ms = 0
        if target_ms <= 0:
            target_ms = default_target
        media_ids = [
            str(media_id)
            for media_id in item.get("media_ids") or []
            if str(media_id) in valid_media
        ] or sorted(valid_media)
        scene_ids = [
            str(scene_id)
            for scene_id in item.get("scene_ids") or []
            if str(scene_id) in valid_scenes
        ]
        acts.append(
            {
                "act_id": act_id,
                "purpose": str(item.get("purpose") or ""),
                "target_ms": target_ms,
                "media_ids": media_ids,
                "scene_ids": scene_ids,
            }
        )

    if not acts:
        return None
    try:
        return Story(
            structure=resolved_structure,
            logline=str(payload.get("logline") or "")[:200],
            acts=[Act(**act) for act in acts],
        )
    except ValidationError:
        return None


def coerce_shots(raw: Any, act_id: str) -> list[dict[str, Any]]:
    """Validate model shots against the wire contract; drop invalid entries."""

    if not isinstance(raw, list):
        return []
    valid: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        candidate = dict(item)
        candidate["shot_id"] = str(candidate.get("shot_id") or "shot_temp")
        # The model is generating this act; pin the act id so a copy/paste
        # mistake does not leak shots into another act.
        candidate["act_id"] = act_id
        try:
            valid.append(Shot.model_validate(candidate).model_dump(mode="json"))
        except ValidationError:
            continue
    return valid