from __future__ import annotations

import json
import re

from app.agent.director_tools import build_director_toolbox
from app.agent.editor_tools import build_editor_toolbox
from app.agent.llm import LLMResponse
from app.agent.orchestrator import TurnOrchestrator
from app.agent.store import AgentStore
from app.core.config import get_settings
from app.editing.schema import AssetProbe
from app.editing.service import EditingService
from app.models import Project
from app.schemas.editing import (
    TransactionOperation,
    TransactionRequest,
    UpdateItemRequest,
)
from test_agent_tools import _context


class StubAnalysis:
    def get_document_payload(self, db, run_id, kind):
        return None


class StubRetrieval:
    def search(self, *args, **kwargs):
        return []


def _editing_service(storage, editing_config) -> EditingService:
    return EditingService(
        storage=storage,
        config=editing_config,
        lock_timeout_seconds=0.5,
        max_document_bytes=1024 * 1024,
    )


def _asset_duration(asset) -> int:
    if asset.analysis.duration_ms is not None:
        return asset.analysis.duration_ms
    if asset.source.probe is not None and asset.source.probe.duration_ms:
        return asset.source.probe.duration_ms
    return 60000


def _shot_list_args(asset_id: str, duration_ms: int) -> dict:
    return {
        "name": "精确清单",
        "items": [
            {
                "key": "s1",
                "order": 1,
                "asset_id": asset_id,
                "source_in_ms": 0,
                "source_out_ms": min(3000, duration_ms),
                "speed": 1.0,
            },
            {
                "key": "s2",
                "order": 2,
                "asset_id": asset_id,
                "source_in_ms": min(5000, duration_ms - 2000),
                "source_out_ms": min(8000, duration_ms),
                "speed": 1.0,
            },
        ],
        "mode": "replace",
        "target_duration_ms": 6000,
        "duration_tolerance_ms": 0,
    }


def test_emit_shots_list_validates_and_stores_artifact(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, store, project_id, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        asset = draft.document.assets.items[0]
        args = _shot_list_args(asset.id, _asset_duration(asset))
        result = build_director_toolbox().call(
            "emit_shots_list", args, ctx
        )
        assert result["ok"], result
        assert result["data"]["shot_list"]["items"][0]["order"] == 1
        artifact = store.get_artifact(
            ctx.db, project_id, result["data"]["artifact_id"]
        )
        assert artifact.kind == "shot_list"
        assert artifact.status == "issued"
        payload = json.loads(artifact.payload_json)
        assert payload["total_duration_ms"] == 6000
    finally:
        ctx.db.close()


def test_emit_shots_list_rejects_out_of_range(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, store, project_id, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        asset = draft.document.assets.items[0]
        duration = _asset_duration(asset)
        args = _shot_list_args(asset.id, duration)
        args["items"][0]["source_out_ms"] = duration + 5000
        result = build_director_toolbox().call(
            "emit_shots_list", args, ctx
        )
        assert result["ok"] is False
        assert result["error"]["code"] == "AGENT_SHOT_LIST_INVALID"
    finally:
        ctx.db.close()


def test_apply_shots_list_is_strict_and_idempotent(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, store, project_id, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        asset = draft.document.assets.items[0]
        emitted = build_director_toolbox().call(
            "emit_shots_list",
            _shot_list_args(asset.id, _asset_duration(asset)),
            ctx,
        )
        assert emitted["ok"], emitted
        editor = build_editor_toolbox("first_cut")
        applied = editor.call("apply_shots_list", {}, ctx)
        assert applied["ok"], applied
        assert len(applied["data"]["applied_item_ids"]) == 2

        sequence = ctx.current_sequence()
        video = [
            item
            for track in sequence.tracks
            if track.type == "video"
            for item in track.items
        ]
        audio = [
            item
            for track in sequence.tracks
            if track.type == "audio"
            for item in track.items
        ]
        assert len(video) == 2
        assert len(audio) == 2
        assert len(sequence.linked_groups) == 2
        assert all(
            item.source.in_ms == 0 or item.source.in_ms >= 5000
            for item in video
        )
        assert all(
            item.provenance.rationale
            == f"shot_list:{emitted['data']['shot_list_id']}"
            for item in video
        )

        again = editor.call("apply_shots_list", {}, ctx)
        assert again["ok"] is False
        assert again["error"]["code"] == "AGENT_SHOT_LIST_ALREADY_APPLIED"
    finally:
        ctx.db.close()


class ShotListLLM:
    def __init__(self) -> None:
        self.applied = False

    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        system = messages[0]["content"]
        if "导演 agent" in system:
            context = "\n".join(
                message["content"]
                for message in messages
                if "<data>" in message.get("content", "")
            )
            asset_id = re.search(r"ast_[a-f0-9]{12}", context).group(0)
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "emit",
                        "tool": "emit_shots_list",
                        "arguments": {
                            "name": "两段清单",
                            "items": [
                                {
                                    "key": "s1",
                                    "order": 1,
                                    "asset_id": asset_id,
                                    "source_in_ms": 0,
                                    "source_out_ms": 3000,
                                },
                                {
                                    "key": "s2",
                                    "order": 2,
                                    "asset_id": asset_id,
                                    "source_in_ms": 5000,
                                    "source_out_ms": 8000,
                                },
                            ],
                            "target_duration_ms": 6000,
                            "duration_tolerance_ms": 0,
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        if "剪辑 agent" in system:
            context = "\n".join(
                message["content"] for message in messages
            )
            if "SHOT_LIST=" in context and not self.applied:
                self.applied = True
                return LLMResponse(
                    content=json.dumps(
                        {
                            "action": "tool",
                            "tool": "apply_shots_list",
                            "arguments": {},
                        },
                        ensure_ascii=False,
                    ),
                    model=model,
                )
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "tool",
                        "tool": "report_stage",
                        "arguments": {
                            "stage": "first_cut",
                            "summary": "清单已应用",
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        raise AssertionError(system[:80])


def test_shot_list_turn_commits_first_cut(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    project_id, _ = project_media
    settings = get_settings().model_copy(
        update={
            "agent_run_inline": True,
            "agent_turn_planner_enabled": False,
            "agent_editor_stage_steps": 6,
            "agent_director_shots_steps": 4,
            "agent_editor_repair_rounds": 0,
        }
    )
    service = _editing_service(storage, editing_config)
    store = AgentStore()
    orchestrator = TurnOrchestrator(
        settings=settings,
        editing_service=service,
        analysis_service=StubAnalysis(),
        retrieval_service=StubRetrieval(),
        session_factory=sqlite_factory,
        store=store,
        llm_factory=lambda: ShotListLLM(),
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, duplicate = orchestrator.start_turn(
            db,
            project,
            session,
            text="按这份清单剪",
            mode_hint="shot_list",
        )
        assert duplicate is False
        db.refresh(job)
        assert job.status == "completed", job.error_message
        result = json.loads(job.result_json)
        assert result["committed_checkpoints"] == ["first_cut"]
        assert result["artifact_kind"] == "shot_list"
        assert result["shot_list_id"]
        loaded = service.ensure_document(db, project)
        video = [
            item
            for sequence in loaded.document.sequences
            for track in sequence.tracks
            if track.type == "video"
            for item in track.items
        ]
        assert len(video) == 2
        assert [item.source.in_ms for item in video] == [0, 5000]
        assert loaded.document.extensions["director"]["last_shot_list_id"]


class InstructionLLM:
    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        system = messages[0]["content"]
        context = "\n".join(
            message["content"] for message in messages
        )
        item_id = re.search(r"itm_[a-f0-9]{12}", context).group(0)
        if "导演 agent" in system:
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "emit",
                        "tool": "emit_instruction",
                        "arguments": {
                            "goal": "把字幕字号调大",
                            "operation": "update_item",
                            "target": {"item_ids": [item_id]},
                            "params": {
                                "text_style": {"font": {"size_px": 32}}
                            },
                            "expected_outcome": "字号从 24 变为 32",
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        assert "剪辑 agent" in system, system[:80]
        if "<tool_result" in context:
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "report",
                        "report": {
                            "stage": "instruction",
                            "summary": "已调大字号",
                            "issues": [],
                            "warnings": [],
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        return LLMResponse(
            content=json.dumps(
                {
                    "action": "tool",
                    "tool": "execute_operations",
                    "arguments": {
                        "operations": [
                            {
                                "op": "update_item",
                                "payload": {
                                    "item_id": item_id,
                                    "text_style": {
                                        "font": {"size_px": 32}
                                    },
                                },
                            }
                        ]
                    },
                },
                ensure_ascii=False,
            ),
            model=model,
        )


class BatchInstructionLLM:
    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        system = messages[0]["content"]
        context = "\n".join(message["content"] for message in messages)
        item_ids = list(
            dict.fromkeys(re.findall(r"itm_[a-f0-9]{12}", context))
        )
        assert len(item_ids) >= 2
        if "导演 agent" in system:
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "emit",
                        "tool": "emit_instruction",
                        "arguments": {
                            "goal": "把两条字幕放到画面下方",
                            "operations": [
                                {
                                    "operation": "update_item",
                                    "target": {"item_ids": [item_ids[0]]},
                                    "params": {
                                        "position": {
                                            "x_pct": 50,
                                            "y_pct": 74,
                                        }
                                    },
                                },
                                {
                                    "operation": "update_item",
                                    "target": {"item_ids": [item_ids[1]]},
                                    "params": {
                                        "position": {
                                            "x_pct": 50,
                                            "y_pct": 78,
                                        }
                                    },
                                },
                            ],
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        assert "剪辑 agent" in system, system[:80]
        if "<tool_result" in context:
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "report",
                        "report": {
                            "stage": "instruction",
                            "summary": "已移动两条字幕",
                            "issues": [],
                            "warnings": [],
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        return LLMResponse(
            content=json.dumps(
                {
                    "action": "tool",
                    "tool": "execute_operations",
                    "arguments": {
                        "operations": [
                            {
                                "op": "update_item",
                                "payload": {
                                    "item_id": item_ids[0],
                                    "position": {
                                        "x_pct": 50,
                                        "y_pct": 74,
                                    },
                                },
                            },
                            {
                                "op": "update_item",
                                "payload": {
                                    "item_id": item_ids[1],
                                    "position": {
                                        "x_pct": 50,
                                        "y_pct": 78,
                                    },
                                },
                            },
                        ]
                    },
                },
                ensure_ascii=False,
            ),
            model=model,
        )


class AnimateInstructionLLM:
    """Director asks for animation; editor chooses text vs keyframes."""

    def __init__(self, text_id: str, overlay_id: str) -> None:
        self.text_id = text_id
        self.overlay_id = overlay_id

    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        system = messages[0]["content"]
        context = "\n".join(message["content"] for message in messages)
        item_ids = [self.text_id, self.overlay_id]
        assert self.text_id in context and self.overlay_id in context
        if "导演 agent" in system:
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "emit",
                        "tool": "emit_instruction",
                        "arguments": {
                            "goal": "给文字和艺术字加入场动画",
                            "operations": [
                                {
                                    "operation": "animate",
                                    "target": {"item_ids": [item_ids[0]]},
                                    "params": {"preset": "fade", "in_ms": 300},
                                },
                                {
                                    "operation": "animate",
                                    "target": {"item_ids": [item_ids[1]]},
                                    "params": {"preset": "fade", "in_ms": 300},
                                },
                            ],
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        assert "剪辑 agent" in system, system[:80]
        if "<tool_result" in context:
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "report",
                        "report": {
                            "stage": "instruction",
                            "summary": "文字用动画、艺术字用关键帧",
                            "issues": [],
                            "warnings": [],
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        return LLMResponse(
            content=json.dumps(
                {
                    "action": "tool",
                    "tool": "execute_operations",
                    "arguments": {
                        "operations": [
                            {
                                "op": "update_item",
                                "payload": {
                                    "item_id": item_ids[0],
                                    "text_style": {
                                        "animation": {
                                            "preset": "fade",
                                            "in_ms": 300,
                                        }
                                    },
                                },
                            },
                            {
                                "op": "update_item",
                                "payload": {
                                    "item_id": item_ids[1],
                                    "transform": {
                                        "keyframes": {
                                            "opacity": [
                                                {"at_ms": 0, "value": 0},
                                                {"at_ms": 300, "value": 1},
                                            ]
                                        }
                                    },
                                },
                            },
                        ]
                    },
                },
                ensure_ascii=False,
            ),
            model=model,
        )


def test_batch_instruction_turn_commits_once(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    project_id, _ = project_media
    settings = get_settings().model_copy(
        update={
            "agent_run_inline": True,
            "agent_turn_planner_enabled": False,
            "agent_editor_instruction_steps": 20,
            "agent_director_instruction_steps": 20,
        }
    )
    service = _editing_service(storage, editing_config)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = service.ensure_document(db, project)
        sequence = loaded.document.sequences[0]
        seeded = service.execute_transaction(
            db,
            project,
            TransactionRequest(
                operations=[
                    TransactionOperation(
                        op="add_item",
                        payload={
                            "kind": "text",
                            "content": f"文字 {index}",
                            "timeline_start_ms": 0,
                            "duration_ms": 3000,
                        },
                    )
                    for index in (1, 2)
                ],
                expected_revision=sequence.revision,
            ),
        )
        item_ids = [item.id for item in seeded.created_items]

    store = AgentStore()
    orchestrator = TurnOrchestrator(
        settings=settings,
        editing_service=service,
        analysis_service=StubAnalysis(),
        retrieval_service=StubRetrieval(),
        session_factory=sqlite_factory,
        store=store,
        llm_factory=lambda: BatchInstructionLLM(),
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db,
            project,
            session,
            text="把这两条字幕放到画面下方",
            selection={"item_ids": item_ids},
            mode_hint="instruction",
        )
        db.refresh(job)
        assert job.status == "completed", job.error_message
        result = json.loads(job.result_json)
        assert result["committed_checkpoints"] == ["turn_end"]
        loaded = service.ensure_document(db, project)
        texts = {
            item.id: item
            for sequence in loaded.document.sequences
            for track in sequence.tracks
            for item in track.items
            if item.kind == "text"
        }
        for item_id in item_ids:
            assert texts[item_id].transform.y > 0


def test_animate_instruction_is_implemented_by_editor(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    project_id, _ = project_media
    settings = get_settings().model_copy(
        update={
            "agent_run_inline": True,
            "agent_turn_planner_enabled": False,
            "agent_editor_instruction_steps": 20,
            "agent_director_instruction_steps": 20,
        }
    )
    service = _editing_service(storage, editing_config)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = service.ensure_document(db, project)
        sequence = loaded.document.sequences[0]
        asset_id = loaded.document.assets.items[0].id
        seeded = service.execute_transaction(
            db,
            project,
            TransactionRequest(
                operations=[
                    TransactionOperation(
                        op="add_item",
                        payload={
                            "kind": "text",
                            "content": "STEP 01",
                            "timeline_start_ms": 0,
                            "duration_ms": 3000,
                        },
                    ),
                    TransactionOperation(
                        op="add_item",
                        payload={
                            "kind": "overlay",
                            "asset_id": asset_id,
                            "timeline_start_ms": 0,
                            "duration_ms": 3000,
                        },
                    ),
                ],
                expected_revision=sequence.revision,
            ),
        )
        text_id = seeded.created_items[0].id
        overlay_id = seeded.created_items[1].id

    store = AgentStore()
    orchestrator = TurnOrchestrator(
        settings=settings,
        editing_service=service,
        analysis_service=StubAnalysis(),
        retrieval_service=StubRetrieval(),
        session_factory=sqlite_factory,
        store=store,
        llm_factory=lambda: AnimateInstructionLLM(text_id, overlay_id),
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db,
            project,
            session,
            text="给 STEP 字幕和艺术字加入场动画",
            mode_hint="instruction",
        )
        db.refresh(job)
        assert job.status == "completed", job.error_message
        result = json.loads(job.result_json)
        assert result["committed_checkpoints"] == ["turn_end"]
        assert result["feedback_rounds"] == 0
        loaded = service.ensure_document(db, project)
        items = {
            item.id: item
            for sequence in loaded.document.sequences
            for track in sequence.tracks
            for item in track.items
        }
        text = items[text_id]
        assert text.text.style is not None
        assert text.text.style.animation is not None
        assert text.text.style.animation.preset == "fade"
        overlay = items[overlay_id]
        assert overlay.transform.keyframes.get("opacity")


class FeedbackInstructionLLM:
    """First editor attempt is a no-op; director revises after feedback."""

    def __init__(self, text_id: str) -> None:
        self.text_id = text_id
        self.director_calls = 0

    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        system = messages[0]["content"]
        context = "\n".join(message["content"] for message in messages)
        assert self.text_id in context
        if "导演 agent" in system:
            self.director_calls += 1
            if self.director_calls > 1:
                assert "<editor_feedback>" in context
            y_pct = 74 if self.director_calls == 1 else 80
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "emit",
                        "tool": "emit_instruction",
                        "arguments": {
                            "goal": "把字幕放到画面下方",
                            "operation": "update_item",
                            "target": {"item_ids": [self.text_id]},
                            "params": {
                                "position": {"x_pct": 50, "y_pct": y_pct}
                            },
                            "expected_outcome": f"字幕移动到 y={y_pct}%",
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        assert "剪辑 agent" in system, system[:80]
        if "<tool_result" in context:
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "report",
                        "report": {
                            "stage": "instruction",
                            "summary": "已处理字幕位置",
                            "issues": [],
                            "warnings": [],
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        if "INSTRUCTION_FEEDBACK=" in context:
            payload = {
                "item_id": self.text_id,
                "position": {"x_pct": 50, "y_pct": 80},
            }
        else:
            # First attempt: a successful call that changes nothing.
            payload = {"item_id": self.text_id, "enabled": True}
        return LLMResponse(
            content=json.dumps(
                {
                    "action": "tool",
                    "tool": "execute_operations",
                    "arguments": {
                        "operations": [
                            {"op": "update_item", "payload": payload}
                        ]
                    },
                },
                ensure_ascii=False,
            ),
            model=model,
        )


def test_instruction_feedback_goes_back_to_director(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    project_id, _ = project_media
    settings = get_settings().model_copy(
        update={
            "agent_run_inline": True,
            "agent_turn_planner_enabled": False,
            "agent_editor_instruction_steps": 8,
            "agent_director_instruction_steps": 8,
        }
    )
    service = _editing_service(storage, editing_config)
    text_item_id = _seed_text_item(sqlite_factory, service, project_id)
    llm = FeedbackInstructionLLM(text_item_id)
    store = AgentStore()
    orchestrator = TurnOrchestrator(
        settings=settings,
        editing_service=service,
        analysis_service=StubAnalysis(),
        retrieval_service=StubRetrieval(),
        session_factory=sqlite_factory,
        store=store,
        llm_factory=lambda: llm,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db,
            project,
            session,
            text="把字幕放到画面下方",
            selection={"item_ids": [text_item_id]},
            mode_hint="instruction",
        )
        db.refresh(job)
        assert job.status == "completed", job.error_message
        result = json.loads(job.result_json)
        assert result["feedback_rounds"] == 1
        assert llm.director_calls == 2
        events = store.list_events(db, job.id)
        feedback = [
            json.loads(event.payload_json)
            for event in events
            if event.event == "editor.feedback"
        ]
        assert len(feedback) == 1
        assert feedback[0]["category"] == "instruction_unmet"
        assert any(
            event.event == "director.feedback.revised"
            for event in events
        )
        loaded = service.ensure_document(db, project)
        text = next(
            item
            for sequence in loaded.document.sequences
            for track in sequence.tracks
            for item in track.items
            if item.id == text_item_id
        )
        assert text.transform.y > 0


class NeverApplyLLM:
    """Editor always reports success without changing the target."""

    def __init__(self, text_id: str) -> None:
        self.text_id = text_id
        self.director_calls = 0

    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        system = messages[0]["content"]
        context = "\n".join(message["content"] for message in messages)
        if "导演 agent" in system:
            self.director_calls += 1
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "emit",
                        "tool": "emit_instruction",
                        "arguments": {
                            "goal": "把字幕放到画面下方",
                            "operation": "update_item",
                            "target": {"item_ids": [self.text_id]},
                            "params": {
                                "position": {
                                    "x_pct": 50,
                                    "y_pct": 70 + self.director_calls,
                                }
                            },
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        assert "剪辑 agent" in system, system[:80]
        if "<tool_result" in context:
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "report",
                        "report": {
                            "stage": "instruction",
                            "summary": "已处理",
                            "issues": [],
                            "warnings": [],
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        return LLMResponse(
            content=json.dumps(
                {
                    "action": "tool",
                    "tool": "execute_operations",
                    "arguments": {
                        "operations": [
                            {
                                "op": "update_item",
                                "payload": {
                                    "item_id": self.text_id,
                                    "enabled": True,
                                },
                            }
                        ]
                    },
                },
                ensure_ascii=False,
            ),
            model=model,
        )


def test_instruction_feedback_stops_after_two_rounds(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    project_id, _ = project_media
    settings = get_settings().model_copy(
        update={
            "agent_run_inline": True,
            "agent_turn_planner_enabled": False,
            "agent_editor_instruction_steps": 8,
            "agent_director_instruction_steps": 8,
        }
    )
    service = _editing_service(storage, editing_config)
    text_item_id = _seed_text_item(sqlite_factory, service, project_id)
    llm = NeverApplyLLM(text_item_id)
    store = AgentStore()
    orchestrator = TurnOrchestrator(
        settings=settings,
        editing_service=service,
        analysis_service=StubAnalysis(),
        retrieval_service=StubRetrieval(),
        session_factory=sqlite_factory,
        store=store,
        llm_factory=lambda: llm,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db,
            project,
            session,
            text="把字幕放到画面下方",
            selection={"item_ids": [text_item_id]},
            mode_hint="instruction",
        )
        db.refresh(job)
        assert job.status == "partial", job.error_message
        assert llm.director_calls == 3  # initial + 2 feedback rounds
        events = store.list_events(db, job.id)
        feedback = [
            json.loads(event.payload_json)
            for event in events
            if event.event == "editor.feedback"
        ]
        assert len(feedback) == 2
        draft = service.get_active_draft(project_id)
        assert draft is not None
        service.discard_draft(project_id, draft.draft_id)


class RepairAnimationLLM:
    """First emit is an invalid effect keyframe; repair uses animate."""

    def __init__(self, text_id: str) -> None:
        self.text_id = text_id
        self.director_calls = 0

    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        system = messages[0]["content"]
        context = "\n".join(message["content"] for message in messages)
        assert self.text_id in context
        if "导演 agent" in system:
            self.director_calls += 1
            if self.director_calls == 1:
                args = {
                    "goal": "给字幕加淡入",
                    "operation": "add_effect",
                    "target": {"item_ids": [self.text_id]},
                    "params": {
                        "type": "opacity",
                        "params": {
                            "opacity": {
                                "keyframes": [
                                    {"at_ms": 0, "value": 0},
                                    {"at_ms": 300, "value": 1},
                                ]
                            }
                        },
                    },
                }
            else:
                args = {
                    "goal": "给字幕加淡入",
                    "operation": "animate",
                    "target": {"item_ids": [self.text_id]},
                    "params": {"preset": "fade", "in_ms": 300},
                    "expected_outcome": "字幕带淡入动画",
                }
            return LLMResponse(
                content=json.dumps(
                    {"action": "emit", "tool": "emit_instruction",
                     "arguments": args},
                    ensure_ascii=False,
                ),
                model=model,
            )
        assert "剪辑 agent" in system, system[:80]
        if "<tool_result" in context:
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "report",
                        "report": {
                            "stage": "instruction",
                            "summary": "已写入淡入动画",
                            "issues": [],
                            "warnings": [],
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        return LLMResponse(
            content=json.dumps(
                {
                    "action": "tool",
                    "tool": "execute_operations",
                    "arguments": {
                        "operations": [
                            {
                                "op": "update_item",
                                "payload": {
                                    "item_id": self.text_id,
                                    "text_style": {
                                        "animation": {
                                            "preset": "fade",
                                            "in_ms": 300,
                                        }
                                    },
                                },
                            }
                        ]
                    },
                },
                ensure_ascii=False,
            ),
            model=model,
        )


def test_invalid_effect_emit_is_repaired_with_animate(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    project_id, _ = project_media
    settings = get_settings().model_copy(
        update={
            "agent_run_inline": True,
            "agent_turn_planner_enabled": False,
            "agent_editor_instruction_steps": 8,
            "agent_director_instruction_steps": 8,
            "agent_director_repair_steps": 2,
        }
    )
    service = _editing_service(storage, editing_config)
    text_item_id = _seed_text_item(sqlite_factory, service, project_id)
    llm = RepairAnimationLLM(text_item_id)
    store = AgentStore()
    orchestrator = TurnOrchestrator(
        settings=settings,
        editing_service=service,
        analysis_service=StubAnalysis(),
        retrieval_service=StubRetrieval(),
        session_factory=sqlite_factory,
        store=store,
        llm_factory=lambda: llm,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db,
            project,
            session,
            text="给字幕加淡入动画",
            selection={"item_ids": [text_item_id]},
            mode_hint="instruction",
        )
        db.refresh(job)
        assert job.status == "completed", job.error_message
        assert llm.director_calls >= 2
        loaded = service.ensure_document(db, project)
        text = next(
            item
            for sequence in loaded.document.sequences
            for track in sequence.tracks
            for item in track.items
            if item.id == text_item_id
        )
        assert text.text.style is not None
        assert text.text.style.animation is not None
        assert text.text.style.animation.preset == "fade"


class FeedbackAskLLM:
    """Editor never applies; on feedback the director asks the user."""

    def __init__(self, text_id: str) -> None:
        self.text_id = text_id

    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        system = messages[0]["content"]
        context = "\n".join(message["content"] for message in messages)
        if "导演 agent" in system:
            if "<editor_feedback>" in context:
                return LLMResponse(
                    content=json.dumps(
                        {
                            "action": "ask",
                            "question": {
                                "text": "这个字幕位置需要你确认",
                                "options": [
                                    {"id": "keep", "label": "保持原样"},
                                    {"id": "move", "label": "移到下方"},
                                ],
                            },
                        },
                        ensure_ascii=False,
                    ),
                    model=model,
                )
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "emit",
                        "tool": "emit_instruction",
                        "arguments": {
                            "goal": "把字幕放到画面下方",
                            "operation": "update_item",
                            "target": {"item_ids": [self.text_id]},
                            "params": {
                                "position": {"x_pct": 50, "y_pct": 74}
                            },
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        assert "剪辑 agent" in system, system[:80]
        if "<tool_result" in context:
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "report",
                        "report": {
                            "stage": "instruction",
                            "summary": "已处理",
                            "issues": [],
                            "warnings": [],
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        return LLMResponse(
            content=json.dumps(
                {
                    "action": "tool",
                    "tool": "execute_operations",
                    "arguments": {
                        "operations": [
                            {
                                "op": "update_item",
                                "payload": {
                                    "item_id": self.text_id,
                                    "enabled": True,
                                },
                            }
                        ]
                    },
                },
                ensure_ascii=False,
            ),
            model=model,
        )


def test_instruction_feedback_can_ask_user(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    project_id, _ = project_media
    settings = get_settings().model_copy(
        update={
            "agent_run_inline": True,
            "agent_turn_planner_enabled": False,
            "agent_editor_instruction_steps": 8,
            "agent_director_instruction_steps": 8,
        }
    )
    service = _editing_service(storage, editing_config)
    text_item_id = _seed_text_item(sqlite_factory, service, project_id)
    store = AgentStore()
    orchestrator = TurnOrchestrator(
        settings=settings,
        editing_service=service,
        analysis_service=StubAnalysis(),
        retrieval_service=StubRetrieval(),
        session_factory=sqlite_factory,
        store=store,
        llm_factory=lambda: FeedbackAskLLM(text_item_id),
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db,
            project,
            session,
            text="把字幕放到画面下方",
            selection={"item_ids": [text_item_id]},
            mode_hint="instruction",
        )
        db.refresh(job)
        assert job.status == "awaiting_user", job.error_message
        result = json.loads(job.result_json)
        assert result["question"]["text"]
        draft = service.get_active_draft(project_id)
        assert draft is not None
        service.discard_draft(project_id, draft.draft_id)


def _seed_text_item(
    sqlite_factory, service: EditingService, project_id: str
) -> str:
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = service.ensure_document(db, project)
        sequence = loaded.document.sequences[0]
        result = service.execute_transaction(
            db,
            project,
            TransactionRequest(
                operations=[
                    TransactionOperation(
                        op="add_item",
                        payload={
                            "kind": "text",
                            "content": "这是一句字幕",
                            "timeline_start_ms": 0,
                            "duration_ms": 3000,
                        },
                    )
                ],
                expected_revision=sequence.revision,
            ),
        )
        return result.created_items[0].id


def test_instruction_turn_commits_turn_end(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    project_id, _ = project_media
    settings = get_settings().model_copy(
        update={
            "agent_run_inline": True,
            "agent_turn_planner_enabled": False,
            "agent_editor_instruction_steps": 3,
            "agent_director_instruction_steps": 3,
        }
    )
    service = _editing_service(storage, editing_config)
    text_item_id = _seed_text_item(sqlite_factory, service, project_id)
    store = AgentStore()
    orchestrator = TurnOrchestrator(
        settings=settings,
        editing_service=service,
        analysis_service=StubAnalysis(),
        retrieval_service=StubRetrieval(),
        session_factory=sqlite_factory,
        store=store,
        llm_factory=lambda: InstructionLLM(),
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db,
            project,
            session,
            text="把选中的字幕调大",
            selection={"item_ids": [text_item_id]},
            mode_hint="instruction",
        )
        db.refresh(job)
        assert job.status == "completed", job.error_message
        result = json.loads(job.result_json)
        assert result["operation"] == "update_item"
        assert result["committed_checkpoints"] == ["turn_end"]
        loaded = service.ensure_document(db, project)
        text = next(
            item
            for sequence in loaded.document.sequences
            for track in sequence.tracks
            for item in track.items
            if item.id == text_item_id
        )
        assert text.text.style is not None
        assert text.text.style.font.size_px == 32


def test_replace_clip_source_preserves_effects_and_link(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, store, project_id, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        asset = draft.document.assets.items[0]
        duration = _asset_duration(asset)
        editor = build_editor_toolbox("fine_cut")
        added = editor.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "add_item",
                        "payload": {
                            "kind": "clip",
                            "asset_id": asset.id,
                            "timeline_start_ms": 0,
                            "source_in_ms": 0,
                            "source_out_ms": 4000,
                            "link_audio": True,
                        },
                    }
                ]
            },
            ctx,
        )
        assert added["ok"], added
        item_id = added["data"]["created_item_ids"][0]
        effect = editor.call(
            "run_operation",
            {
                "name": "add_effect",
                "params": {"item_id": item_id, "type": "warm_film"},
            },
            ctx,
        )
        assert effect["ok"], effect

        audio_id = added["data"]["created_item_ids"][1]
        video_track = next(t for t in ctx.current_sequence().tracks if t.type == "video")
        audio_settings = {
            "fade_in_ms": 300,
            "fade_out_ms": 500,
            "audio_envelope": [
                {"at_ms": 0, "gain_db": -6},
                {"at_ms": 2000, "gain_db": -12},
            ],
        }
        service.apply_draft_operations(
            project_id, draft.draft_id,
            [
                TransactionOperation(op="update_item", item_id=audio_id, payload=audio_settings),
                TransactionOperation(
                    op="add_item", local_id="next",
                    payload={
                        "asset_id": asset.id, "timeline_start_ms": 4000,
                        "source_in_ms": 1000, "source_out_ms": 4000,
                        "link_audio": False,
                    },
                ),
                TransactionOperation(
                    op="add_transition",
                    payload={
                        "track_id": video_track.id, "from_item_id": item_id,
                        "to_item_id": "next", "type": "cross_dissolve", "duration_ms": 500,
                    },
                ),
            ],
        )
        original_transition = ctx.current_sequence().transitions[0]
        replaced = editor.call(
            "run_operation",
            {
                "name": "replace_clip_source",
                "params": {
                    "item_id": item_id,
                    "asset_id": asset.id,
                    "source_in_ms": 1000,
                    "source_out_ms": min(5000, duration),
                },
            },
            ctx,
        )
        assert replaced["ok"], replaced
        sequence = ctx.current_sequence()
        clips = [
            item
            for track in sequence.tracks
            if track.type == "video"
            for item in track.items
        ]
        assert len(clips) == 2
        replacement = clips[0]
        assert replacement.id != item_id
        assert replacement.source.in_ms == 1000
        assert replacement.timeline_start_ms == 0
        assert replacement.effects
        assert replacement.effects[0].type == "warm_film"
        assert replacement.linked_group_id is not None
        assert len(sequence.linked_groups) == 1
        audio = next(t for t in sequence.tracks if t.type == "audio").items[0]
        assert audio.fade_in_ms == 300 and audio.fade_out_ms == 500
        assert [(p.at_ms, p.gain_db) for p in audio.audio_envelope] == [(0, -6), (2000, -12)]
        assert sequence.transitions == [
            original_transition.model_copy(update={"from_item_id": replacement.id})
        ]
        before = draft.document.model_dump()
        invalid = editor.call(
            "run_operation",
            {"name": "replace_clip_source", "params": {
                "item_id": replacement.id, "source_out_ms": 3000,
            }},
            ctx,
        )
        assert not invalid["ok"]
        assert draft.document.model_dump() == before
    finally:
        ctx.db.close()


def test_replace_silent_source_requires_explicit_unlink(
    sqlite_factory, storage, editing_config, project_media, analysis_run
) -> None:
    ctx, service, _, project_id, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        asset = draft.document.assets.items[0]
        added = service.apply_draft_operations(
            project_id, draft.draft_id,
            [TransactionOperation(
                op="add_item", payload={"asset_id": asset.id, "source_out_ms": 3000}
            )],
        )
        video, audio = added.created_items
        silent = asset.model_copy(deep=True)
        silent.id = "ast_abcdef123456"
        silent.source.probe = AssetProbe(has_audio=False)
        draft.document.assets.items.append(silent)
        editor = build_editor_toolbox("fine_cut")
        params = {"item_id": video.id, "asset_id": silent.id}
        before = draft.document.model_dump()
        rejected = editor.call(
            "run_operation", {"name": "replace_clip_source", "params": params}, ctx
        )
        assert not rejected["ok"]
        assert draft.document.model_dump() == before
        accepted = editor.call(
            "run_operation",
            {"name": "replace_clip_source", "params": {**params, "link_audio": False}},
            ctx,
        )
        assert accepted["ok"], accepted
        assert not accepted["data"]["preserved_linked_audio"]
        assert audio.id in accepted["data"]["deleted_item_ids"]
        assert not ctx.current_sequence().linked_groups
    finally:
        ctx.db.close()


class PreviewShotListLLM(ShotListLLM):
    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        system = messages[0]["content"]
        if "导演 agent" in system:
            context = "\n".join(
                message["content"] for message in messages
            )
            asset_id = re.search(r"ast_[a-f0-9]{12}", context).group(0)
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "emit",
                        "tool": "emit_shots_list",
                        "arguments": {
                            "name": "预览清单",
                            "items": [
                                {
                                    "key": "s1",
                                    "order": 1,
                                    "asset_id": asset_id,
                                    "source_in_ms": 0,
                                    "source_out_ms": 3000,
                                }
                            ],
                            "target_duration_ms": 3000,
                            "preview_only": True,
                        },
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        return super().chat(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
        )


def test_shot_list_preview_resumes_on_start(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    project_id, _ = project_media
    settings = get_settings().model_copy(
        update={
            "agent_run_inline": True,
            "agent_turn_planner_enabled": False,
            "agent_editor_stage_steps": 4,
            "agent_editor_repair_rounds": 0,
        }
    )
    service = _editing_service(storage, editing_config)
    store = AgentStore()
    llm = PreviewShotListLLM()
    orchestrator = TurnOrchestrator(
        settings=settings,
        editing_service=service,
        analysis_service=StubAnalysis(),
        retrieval_service=StubRetrieval(),
        session_factory=sqlite_factory,
        store=store,
        llm_factory=lambda: llm,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        first, _ = orchestrator.start_turn(
            db,
            project,
            session,
            text="先给我方案",
            mode_hint="shot_list",
        )
        db.refresh(first)
        assert first.status == "completed", first.error_message
        assert json.loads(first.result_json)["stage"] == "shot_list_preview"
        assert service.get_active_draft(project_id) is None
        db.refresh(session)

        second, _ = orchestrator.start_turn(
            db,
            project,
            session,
            text="开始剪",
        )
        db.refresh(second)
        assert second.status == "completed", second.error_message
        result = json.loads(second.result_json)
        assert result["committed_checkpoints"] == ["first_cut"]
        loaded = service.ensure_document(db, project)
        video = [
            item
            for sequence in loaded.document.sequences
            for track in sequence.tracks
            if track.type == "video"
            for item in track.items
        ]
        assert len(video) == 1


def test_apply_shots_list_append_keeps_existing_clips(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, store, project_id, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        asset = draft.document.assets.items[0]
        editor = build_editor_toolbox("first_cut")
        added = editor.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "add_item",
                        "payload": {
                            "kind": "clip",
                            "asset_id": asset.id,
                            "timeline_start_ms": 0,
                            "source_in_ms": 0,
                            "source_out_ms": 2000,
                            "link_audio": False,
                        },
                    }
                ]
            },
            ctx,
        )
        assert added["ok"], added
        existing_id = added["data"]["created_item_ids"][0]

        emitted = build_director_toolbox().call(
            "emit_shots_list",
            {
                "mode": "append",
                "items": [
                    {
                        "key": "s1",
                        "order": 1,
                        "asset_id": asset.id,
                        "source_in_ms": 3000,
                        "source_out_ms": 5000,
                    }
                ],
                "target_duration_ms": 2000,
                "duration_tolerance_ms": 0,
            },
            ctx,
        )
        assert emitted["ok"], emitted
        applied = editor.call("apply_shots_list", {}, ctx)
        assert applied["ok"], applied
        video = sorted(
            (
                item
                for track in ctx.current_sequence().tracks
                if track.type == "video"
                for item in track.items
            ),
            key=lambda item: item.timeline_start_ms,
        )
        assert len(video) == 2
        assert video[0].id == existing_id
        assert video[0].timeline_start_ms == 0
        assert video[1].timeline_start_ms == 2000
    finally:
        ctx.db.close()


def test_apply_shots_list_preserves_transitions(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, store, project_id, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        asset = draft.document.assets.items[0]
        emitted = build_director_toolbox().call(
            "emit_shots_list",
            {
                "items": [
                    {
                        "key": "s1",
                        "order": 1,
                        "asset_id": asset.id,
                        "source_in_ms": 0,
                        "source_out_ms": 3000,
                    },
                    {
                        "key": "s2",
                        "order": 2,
                        "asset_id": asset.id,
                        "source_in_ms": 5000,
                        "source_out_ms": 8000,
                        "transition_in": {
                            "type": "cross_dissolve",
                            "duration_ms": 300,
                        },
                    },
                ],
                "target_duration_ms": 6000,
                "duration_tolerance_ms": 0,
            },
            ctx,
        )
        assert emitted["ok"], emitted
        applied = build_editor_toolbox("first_cut").call(
            "apply_shots_list", {}, ctx
        )
        assert applied["ok"], applied
        assert len(ctx.current_sequence().transitions) == 1
    finally:
        ctx.db.close()


def test_emit_instruction_requires_target_or_selection(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, store, project_id, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        result = build_director_toolbox().call(
            "emit_instruction",
            {
                "goal": "调大字幕",
                "operation": "update_item",
                "params": {"text_style": {"font": {"size_px": 32}}},
            },
            ctx,
        )
        assert result["ok"] is False
        assert result["error"]["code"] == "AGENT_INSTRUCTION_TARGET_REQUIRED"
    finally:
        ctx.db.close()


def test_emit_instruction_rejects_effect_keyframes(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, store, project_id, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        added = build_editor_toolbox("subtitles").call(
            "add_text",
            {"content": "STEP 01", "start_ms": 0, "end_ms": 3000},
            ctx,
        )
        assert added["ok"], added
        item_id = added["data"]["created_item_ids"][0]
        director = build_director_toolbox()

        rejected = director.call(
            "emit_instruction",
            {
                "goal": "给 STEP 字幕加淡入",
                "operation": "add_effect",
                "target": {"item_ids": [item_id]},
                "params": {
                    "type": "opacity",
                    "params": {
                        "opacity": {
                            "keyframes": [
                                {"at_ms": 0, "value": 0},
                                {"at_ms": 300, "value": 1},
                            ]
                        }
                    },
                },
            },
            ctx,
        )
        assert rejected["ok"] is False
        assert rejected["error"]["code"] == "AGENT_INSTRUCTION_INVALID"
        assert "animate" in (rejected["error"]["hint"] or "")

        animated = director.call(
            "emit_instruction",
            {
                "goal": "STEP 字幕淡入并调大",
                "operation": "update_item",
                "target": {"item_ids": [item_id]},
                "params": {
                    "text_style": {
                        "font_size_px": 56,
                        "animation": {"preset": "fade", "in_ms": 300},
                    }
                },
            },
            ctx,
        )
        assert animated["ok"] is True, animated

        static_effect = director.call(
            "emit_instruction",
            {
                "goal": "调整字幕不透明度",
                "operation": "add_effect",
                "target": {"item_ids": [item_id]},
                "params": {
                    "type": "opacity",
                    "params": {"opacity": {"value": 0.8}},
                },
            },
            ctx,
        )
        assert static_effect["ok"] is True, static_effect
    finally:
        ctx.db.close()


class RepeatingInvalidEmitLLM:
    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        return LLMResponse(
            content=json.dumps(
                {
                    "action": "emit",
                    "tool": "emit_shots_list",
                    "arguments": {"items": []},
                }
            ),
            model=model,
        )


def test_director_stops_repeating_invalid_artifact(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    from app.agent.loops import DirectorLoop

    ctx, service, store, project_id, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        loop = DirectorLoop(
            llm=RepeatingInvalidEmitLLM(),
            store=store,
            box=build_director_toolbox(),
            model="test",
            temperature=0,
            max_tokens=100,
            timeout=5,
            max_steps=1000,
            repair_limit=0,
        )
        result = loop.run(
            ctx, system_prompt="导演", user_message="随便剪"
        )
        assert result.status == "ask"
        assert result.error_code == "AGENT_ARTIFACT_LOOP"
        assert result.steps == 3
        assert result.question and result.question["reason"] == "artifact_loop"
    finally:
        ctx.db.close()


def test_batch_instruction_updates_multiple_items(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    from app.agent.instruction import execute_instruction

    ctx, service, store, project_id, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        editor = build_editor_toolbox("first_cut")
        added = editor.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "add_item",
                        "payload": {
                            "kind": "text",
                            "content": "STEP 01",
                            "timeline_start_ms": 0,
                            "duration_ms": 3000,
                        },
                    },
                    {
                        "op": "add_item",
                        "payload": {
                            "kind": "text",
                            "content": "说明文字",
                            "timeline_start_ms": 0,
                            "duration_ms": 3000,
                        },
                    },
                ]
            },
            ctx,
        )
        assert added["ok"], added
        first_id, second_id = added["data"]["created_item_ids"]

        emitted = build_director_toolbox().call(
            "emit_instruction",
            {
                "goal": "把两条字幕放到画面下方",
                "operations": [
                    {
                        "operation": "update_item",
                        "target": {"item_ids": [first_id]},
                        "params": {"position": {"x_pct": 50, "y_pct": 74}},
                    },
                    {
                        "operation": "update_item",
                        "target": {"item_ids": [second_id]},
                        "params": {"position": {"x_pct": 50, "y_pct": 78}},
                    },
                ],
            },
            ctx,
        )
        assert emitted["ok"], emitted
        instruction = emitted["data"]["instruction"]
        assert len(instruction["operations"]) == 2

        result = execute_instruction(ctx, instruction)
        assert result["ok"], result
        verification = result["data"]["verification"]
        assert verification["ok"]
        assert set(verification["changed_item_ids"]) == {
            first_id,
            second_id,
        }
    finally:
        ctx.db.close()


def test_project_agent_mode_rejects_other_artifact(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, store, project_id, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        asset = draft.document.assets.items[0]
        ctx.summary["forced_director_mode"] = "storyboard"
        result = build_director_toolbox().call(
            "emit_shots_list",
            _shot_list_args(asset.id, _asset_duration(asset)),
            ctx,
        )
        assert result["ok"] is False
        assert result["error"]["code"] == "AGENT_PROJECT_MODE_MISMATCH"

        ctx.summary["forced_director_mode"] = "shot_list"
        storyboard = build_director_toolbox().call(
            "emit_storyboard",
            {
                "beats": [
                    {
                        "order": 1,
                        "purpose": "开场",
                        "duration_range_ms": [2000, 4000],
                    }
                ],
                "target_duration_ms": 3000,
                "duration_range_ms": [2000, 4000],
            },
            ctx,
        )
        assert storyboard["ok"] is False
        assert (
            storyboard["error"]["code"] == "AGENT_PROJECT_MODE_MISMATCH"
        )
    finally:
        ctx.db.close()


def test_emit_storyboard_revision_preserves_beat_ids(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, store, project_id, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        director = build_director_toolbox()
        first = director.call(
            "emit_storyboard",
            {
                "name": "修订测试",
                "target_duration_ms": 9000,
                "duration_range_ms": [6000, 12000],
                "beats": [
                    {
                        "order": 1,
                        "purpose": "开场",
                        "duration_range_ms": [2000, 4000],
                    },
                    {
                        "order": 2,
                        "purpose": "发展",
                        "duration_range_ms": [2000, 4000],
                    },
                    {
                        "order": 3,
                        "purpose": "收束",
                        "duration_range_ms": [2000, 4000],
                    },
                ],
            },
            ctx,
        )
        assert first["ok"], first
        storyboard = first["data"]["storyboard"]
        original_ids = {beat["purpose"]: beat["id"] for beat in storyboard["beats"]}

        revised = director.call(
            "emit_storyboard",
            {
                "storyboard_id": storyboard["id"],
                "name": "修订测试",
                "target_duration_ms": 6000,
                "duration_range_ms": [4000, 8000],
                "beats": [
                    {
                        "order": 1,
                        "purpose": "发展",
                        "duration_range_ms": [2000, 4000],
                    },
                    {
                        "order": 2,
                        "purpose": "收束",
                        "duration_range_ms": [2000, 4000],
                    },
                ],
            },
            ctx,
        )
        assert revised["ok"], revised
        beats = revised["data"]["storyboard"]["beats"]
        assert [beat["purpose"] for beat in beats] == ["发展", "收束"]
        assert beats[0]["id"] == original_ids["发展"]
        assert beats[1]["id"] == original_ids["收束"]
        assert revised["data"]["storyboard"]["revision"] >= 2
    finally:
        ctx.db.close()