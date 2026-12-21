from __future__ import annotations

import json
import re

import pytest

from app.agent.llm import LLMResponse
from app.agent.orchestrator import TurnOrchestrator
from app.agent.stages import plan_post_stages, requests_subtitle_removal
from app.agent.store import AgentStore
from app.core.config import get_settings
from app.editing.service import EditingService
from app.models import Project


def _storyboard_decision(*, constraints: dict) -> dict:
    return {
        "action": "emit",
        "tool": "emit_storyboard",
        "arguments": {
            "name": "测试故事板",
            "target_duration_ms": 6000,
            "duration_range_ms": [4000, 8000],
            "constraints": constraints,
            "beats": [
                {
                    "order": 1,
                    "purpose": "开场",
                    "duration_target_ms": 3000,
                    "duration_range_ms": [2000, 4000],
                },
                {
                    "order": 2,
                    "purpose": "结束",
                    "duration_target_ms": 3000,
                    "duration_range_ms": [2000, 4000],
                },
            ],
        },
    }


class _BaseLLM:
    def __init__(self) -> None:
        self.stage_calls: dict[str, int] = {}

    def _stage(self, system: str) -> str | None:
        for stage in ("first_cut", "fine_cut", "visual", "audio", "subtitles"):
            if f"（{stage}）" in system:
                return stage
        return None

    def _respond(self, payload: dict, model: str) -> LLMResponse:
        return LLMResponse(
            content=json.dumps(payload, ensure_ascii=False),
            model=model,
            tokens_in=5,
            tokens_out=5,
        )

    @staticmethod
    def _text(messages, marker: str) -> str:
        return "\n".join(
            message["content"]
            for message in messages
            if marker in message.get("content", "")
        )


class Phase2LLM(_BaseLLM):
    """Director + editor decisions for S1, S3, S4 and S5."""

    def __init__(self, constraints: dict | None = None) -> None:
        super().__init__()
        self.constraints = (
            {
                "visual": {"look": "暖调"},
                "music": {"enabled": True, "mood": "轻快"},
                "subtitles": {"enabled": True},
            }
            if constraints is None
            else constraints
        )
        self.director_calls = 0

    def chat(self, *, model, messages, temperature, max_tokens, timeout):
        system = messages[0]["content"]
        if "导演 agent" in system:
            self.director_calls += 1
            return self._respond(
                _storyboard_decision(constraints=self.constraints),
                model,
            )
        stage = self._stage(system)
        assert stage is not None, system[:120]
        call = self.stage_calls.get(stage, 0) + 1
        self.stage_calls[stage] = call
        if stage == "first_cut":
            return self._first_cut(messages, model, call)
        if stage == "fine_cut":
            return self._fine_cut(messages, model, call)
        if stage == "visual":
            return self._visual(messages, model, call)
        if stage == "audio":
            return self._audio(messages, model, call)
        if stage == "subtitles":
            return self._subtitles(messages, model, call)
        return self._report(stage, model)

    def _first_cut(self, messages, model, call):
        if call > 1:
            return self._report("first_cut", model)
        context = "\n".join(message["content"] for message in messages)
        beats = list(dict.fromkeys(re.findall(r"bt_[a-f0-9]{12}", context)))
        asset = re.search(r"ast_[a-f0-9]{12}", context).group(0)
        operations = [
            {
                "op": "add_item",
                "payload": {
                    "kind": "clip",
                    "asset_id": asset,
                    "timeline_start_ms": index * 3000,
                    "source_in_ms": index * 3000,
                    "source_out_ms": (index + 1) * 3000,
                    "beat_id": beat,
                    "link_audio": True,
                },
            }
            for index, beat in enumerate(beats[:2])
        ]
        return self._respond(
            {
                "action": "tool",
                "tool": "execute_operations",
                "arguments": {"operations": operations},
            },
            model,
        )

    def _fine_cut(self, messages, model, call):
        return self._report("fine_cut", model)

    def _visual(self, messages, model, call):
        if call > 1:
            return self._report("visual", model)
        context = "\n".join(message["content"] for message in messages)
        match = re.search(r"(itm_[a-f0-9]{12}) V1", context)
        assert match is not None
        return self._respond(
            {
                "action": "tool",
                "tool": "execute_operations",
                "arguments": {
                    "operations": [
                        {
                            "op": "add_effect",
                            "item_id": match.group(1),
                            "payload": {
                                "type": "opacity",
                                "params": {"opacity": {"value": 0.85}},
                            },
                        }
                    ]
                },
            },
            model,
        )

    def _audio(self, messages, model, call):
        if call == 1:
            return self._respond(
                {
                    "action": "tool",
                    "tool": "read_window",
                    "arguments": {"track_types": ["audio"]},
                },
                model,
            )
        audio_item = self._latest_audio_item(messages)
        if call == 2:
            return self._respond(
                {
                    "action": "tool",
                    "tool": "duck_audio",
                    "arguments": {
                        "item_id": audio_item,
                        "duck_db": -12,
                    },
                },
                model,
            )
        if call == 3:
            return self._respond(
                {
                    "action": "tool",
                    "tool": "audio_edit",
                    "arguments": {
                        "item_id": audio_item,
                        "fade_in_ms": 200,
                        "fade_out_ms": 200,
                    },
                },
                model,
            )
        return self._report("audio", model)

    @staticmethod
    def _latest_audio_item(messages) -> str:
        for message in reversed(messages):
            content = message.get("content", "")
            if 'tool="read_window"' in content:
                match = re.search(r"(itm_[a-f0-9]{12}) A1", content)
                if match is not None:
                    return match.group(1)
        raise AssertionError("no audio item in read_window result")

    def _subtitles(self, messages, model, call):
        context = "\n".join(message["content"] for message in messages)
        transcripts = re.findall(r"trs_[a-f0-9]{12}", context)
        if not transcripts:
            asset = re.search(r"ast_[a-f0-9]{12}", context)
            assert asset is not None
            return self._respond(
                {
                    "action": "tool",
                    "tool": "import_transcript",
                    "arguments": {"asset_id": asset.group(0)},
                },
                model,
            )
        if call <= 2:
            return self._respond(
                {
                    "action": "tool",
                    "tool": "generate_subtitles",
                    "arguments": {
                        "transcript_id": transcripts[0],
                        "max_chars": 18,
                    },
                },
                model,
            )
        return self._report("subtitles", model)

    def _report(self, stage: str, model: str) -> LLMResponse:
        return self._respond(
            {
                "action": "tool",
                "tool": "report_stage",
                "arguments": {
                    "stage": stage,
                    "summary": f"{stage} 完成",
                },
            },
            model,
        )


class StubAnalysis:
    def get_document_payload(self, db, run_id, kind):
        return None


class StubRetrieval:
    def search(self, *args, **kwargs):
        return []


def _build(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    llm,
    *,
    stage_steps: int = 8,
):
    project_id, _ = project_media
    settings = get_settings().model_copy(
        update={
            "agent_run_inline": True,
            "agent_turn_planner_enabled": False,
            "agent_editor_stage_steps": stage_steps,
            "agent_editor_repair_rounds": 1,
        }
    )
    service = EditingService(
        storage=storage,
        config=editing_config,
        lock_timeout_seconds=0.5,
        max_document_bytes=1024 * 1024,
    )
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
    return project_id, service, store, orchestrator


def test_stage_planner_respects_user_intent_and_constraints() -> None:
    assert plan_post_stages(
        user_text="剪个 vlog，配个轻快的音乐，加字幕"
    ) == ["audio", "subtitles"]
    assert plan_post_stages(user_text="只粗剪") == []
    assert plan_post_stages(
        user_text="只粗剪",
        constraints={"music": {"enabled": True}},
    ) == []
    assert plan_post_stages(
        user_text="先粗剪，再加字幕",
        constraints={"music": {"enabled": True}},
    ) == ["subtitles"]
    assert plan_post_stages(user_text="只加字幕") == ["subtitles"]
    assert plan_post_stages(
        user_text="再加一点文字说明，现在太单调了"
    ) == ["subtitles"]
    assert plan_post_stages(user_text="调个色，精剪一下") == [
        "fine_cut",
        "visual",
    ]
    assert plan_post_stages(
        user_text="剪个 vlog",
        constraints={
            "subtitles": {"enabled": True},
            "visual": {"look": "清透"},
        },
    ) == ["visual", "subtitles"]
    assert plan_post_stages(
        user_text="剪个 vlog，加字幕",
        constraints={"skip_post_stages": True},
    ) == []
    assert plan_post_stages(
        user_text="剪个 vlog，不要音乐",
        constraints={"music": {"enabled": True}},
    ) == []


def test_post_stages_run_in_order_and_checkpoint_each(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
    analysis_detail,
) -> None:
    llm = Phase2LLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        llm,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db, project, session, text="剪个 vlog，配乐加字幕"
        )
        db.refresh(job)
        assert job.status == "completed", job.error_message
        result = json.loads(job.result_json)
        assert result["completed_stages"] == [
            "first_cut",
            "visual",
            "audio",
            "subtitles",
        ]
        assert result["committed_checkpoints"] == [
            "first_cut",
            "visual",
            "audio",
            "subtitles",
        ]
        assert result["revision"] >= 5

        events = [event.event for event in store.list_events(db, job.id)]
        assert events.count("checkpoint.committed") == 4
        assert "editor.stage.plan" in events
        assert "editor.stage.report" in events

        loaded = service.ensure_document(db, project)
        sequence = loaded.document.sequences[0]
        video = next(track for track in sequence.tracks if track.type == "video")
        audio = next(track for track in sequence.tracks if track.type == "audio")
        subtitle = next(
            track for track in sequence.tracks if track.type == "subtitle"
        )
        assert len(video.items) == 2
        assert video.items[0].effects
        assert audio.items and audio.items[0].fade_in_ms == 200
        assert audio.items[0].audio_envelope
        assert min(
            point.gain_db for point in audio.items[0].audio_envelope
        ) == -12
        assert subtitle.items
        assert loaded.document.transcripts


@pytest.mark.parametrize("recognition_status", ["ok", "partial"])
def test_timeline_asr_generates_and_commits_subtitles_without_llm_guessing(
    sqlite_factory, storage, editing_config, project_media, analysis_run,
    recognition_status,
) -> None:
    from app.services.timeline_subtitles import TimelineSubtitleCue, TimelineSubtitleResult

    llm = Phase2LLM(constraints={"subtitles": {"enabled": True}})
    project_id, service, store, orchestrator = _build(
        sqlite_factory, storage, editing_config, project_media, llm
    )
    cues = [TimelineSubtitleCue(100, 1200, "成片第一句"), TimelineSubtitleCue(1400, 2100, "成片第二句")]

    class FakeTimelineASR:
        def transcribe(self, document, sequence_id, *, cancelled):
            assert not cancelled()
            sequence = document.sequences[0]
            assert sequence.id == sequence_id
            assert any(track.items for track in sequence.tracks if track.type == "audio")
            return TimelineSubtitleResult(
                cues, 15000, recognition_status, "zh-CN",
                ["1 个句段识别失败"] if recognition_status == "partial" else [],
            )

    orchestrator.timeline_subtitle_service = FakeTimelineASR()
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(db, project, session, text="剪掉废话，添加字幕")
        db.refresh(job)
        assert job.status == ("completed" if recognition_status == "ok" else "partial"), job.error_message
        result = json.loads(job.result_json)
        assert "subtitles" in result["committed_checkpoints"]
        assert "subtitles" not in llm.stage_calls
        sequence = service.ensure_document(db, project).document.sequences[0]
        captions = [item for track in sequence.tracks if track.type == "subtitle" for item in track.items]
        assert [(item.timeline_start_ms, item.timeline_start_ms + item.duration_ms, item.text.content) for item in captions] == [(cue.start_ms, cue.end_ms, cue.text) for cue in cues]
        if recognition_status == "partial":
            assert "1 个句段识别失败" in result["warnings"]
        else:
            before_video = next(track for track in sequence.tracks if track.type == "video")
            before_audio = next(track for track in sequence.tracks if track.type == "audio")
            director_calls = llm.director_calls
            second, _ = orchestrator.start_turn(
                db, project, session, text="保留现有剪辑，只重新生成口播字幕"
            )
            db.refresh(second)
            assert second.status == "completed", second.error_message
            assert json.loads(second.result_json)["completed_stages"] == ["subtitles"]
            assert llm.director_calls == director_calls
            sequence = service.ensure_document(db, project).document.sequences[0]
            assert next(track for track in sequence.tracks if track.type == "video") == before_video
            assert next(track for track in sequence.tracks if track.type == "audio") == before_audio


def test_post_only_request_skips_director_and_preserves_cut(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = Phase2LLM(constraints={})
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        llm,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        first, _ = orchestrator.start_turn(
            db, project, session, text="剪个 6 秒 vlog"
        )
        db.refresh(first)
        assert first.status == "completed", first.error_message
        assert llm.director_calls == 1

        before = service.ensure_document(db, project).document
        before_sequence = before.sequences[0]
        before_video = next(
            track for track in before_sequence.tracks if track.type == "video"
        )
        before_clip_ids = [item.id for item in before_video.items]
        assert before_clip_ids

        llm.stage_calls = {}
        second, _ = orchestrator.start_turn(
            db, project, session, text="调个色"
        )
        db.refresh(second)
        assert second.status == "completed", second.error_message
        assert llm.director_calls == 1  # post-only must not call the director
        result = json.loads(second.result_json)
        assert result["completed_stages"] == ["visual"]
        assert result["committed_checkpoints"] == ["visual"]

        after = service.ensure_document(db, project).document
        after_video = next(
            track
            for track in after.sequences[0].tracks
            if track.type == "video"
        )
        assert [item.id for item in after_video.items] == before_clip_ids
        assert any(item.effects for item in after_video.items)
        assert after.meta.revision > before.meta.revision


class ProseThenReportLLM(Phase2LLM):
    """Visual stage writes effects, then emits prose instead of JSON."""

    def __init__(self) -> None:
        super().__init__(constraints={"visual": {"look": "暖调"}})

    def _visual(self, messages, model, call):
        last = str(messages[-1].get("content") or "")
        if "协议修复次数已用完" in last:
            return self._respond(
                {
                    "action": "report",
                    "report": {
                        "stage": "visual",
                        "summary": "已完成暖调效果",
                    },
                },
                model,
            )
        if call == 1:
            context = "\n".join(
                message["content"] for message in messages
            )
            match = re.search(r"(itm_[a-f0-9]{12}) V1", context)
            assert match is not None
            return self._respond(
                {
                    "action": "tool",
                    "tool": "execute_operations",
                    "arguments": {
                        "operations": [
                            {
                                "op": "add_effect",
                                "item_id": match.group(1),
                                "payload": {
                                    "type": "opacity",
                                    "params": {"opacity": {"value": 0.9}},
                                },
                            }
                        ]
                    },
                },
                model,
            )
        return LLMResponse(
            content="我已经完成视觉处理。",
            model=model,
            tokens_in=5,
            tokens_out=5,
        )


class ReadLoopLLM(Phase2LLM):
    def __init__(self) -> None:
        super().__init__(constraints={"fine_cut": {"enabled": True}})

    def _fine_cut(self, messages, model, call):
        context = "\n".join(message["content"] for message in messages)
        match = re.search(r"(itm_[a-f0-9]{12}) V1", context)
        assert match is not None
        return self._respond(
            {
                "action": "tool",
                "tool": "read_item",
                "arguments": {"item_id": match.group(1)},
            },
            model,
        )


class LongCyclicProbeLLM(Phase2LLM):
    """Cycles through 20 distinct read signatures then starts again."""

    def __init__(self) -> None:
        super().__init__(constraints={"visual": {"look": "暖调"}})
        self.visual_contexts: list[str] = []

    def _visual(self, messages, model, call):
        context = "\n".join(message["content"] for message in messages)
        self.visual_contexts.append(context)
        asset = re.search(r"ast_[a-f0-9]{12}", context).group(0)
        return self._respond(
            {
                "action": "tool",
                "tool": "probe_asset",
                "arguments": {
                    "asset_id": asset,
                    "max_frames": 1 + ((call - 1) % 20),
                },
            },
            model,
        )


class NoOpWriteLoopLLM(Phase2LLM):
    """Keeps "succeeding" without changing any document field."""

    def __init__(self) -> None:
        super().__init__(constraints={"visual": {"look": "暖调"}})

    def _visual(self, messages, model, call):
        context = "\n".join(message["content"] for message in messages)
        match = re.search(r"(itm_[a-f0-9]{12}) V1", context)
        assert match is not None
        return self._respond(
            {
                "action": "tool",
                "tool": "execute_operations",
                "arguments": {
                    "operations": [
                        {
                            "op": "update_item",
                            "payload": {
                                "item_id": match.group(1),
                                "enabled": True,
                            },
                        }
                    ]
                },
            },
            model,
        )


class WouldKeepTweakingLLM(Phase2LLM):
    """Would alternate real values forever, but the first draft is already valid."""

    def __init__(self) -> None:
        super().__init__(constraints={"skip_post_stages": True})

    def _first_cut(self, messages, model, call):
        if call == 1:
            return super()._first_cut(messages, model, call)
        if call == 2:
            return self._respond(
                {
                    "action": "tool",
                    "tool": "read_window",
                    "arguments": {"track_types": ["video"]},
                },
                model,
            )
        context = "\n".join(message["content"] for message in messages)
        item_ids = re.findall(r"(itm_[a-f0-9]{12}) V1", context)
        assert item_ids, "read_window should expose the V1 item ids"
        # Both values are valid writes to the last clip (starts at 3000ms),
        # and each one really changes the draft. Alternating them reproduces
        # the runaway pattern that the old guard treated as progress.
        source_out_ms = 6500 if (call - 3) % 2 == 0 else 6600
        return self._respond(
            {
                "action": "tool",
                "tool": "execute_operations",
                "arguments": {
                    "operations": [
                        {
                            "op": "update_item",
                            "payload": {
                                "item_id": item_ids[-1],
                                "source_out_ms": source_out_ms,
                            },
                        }
                    ]
                },
            },
            model,
        )


class NonConvergingShortCutLLM(Phase2LLM):
    """Builds a coverage-short S1 draft, then toggles two still-invalid values."""

    def __init__(self) -> None:
        super().__init__(constraints={"skip_post_stages": True})

    def _first_cut(self, messages, model, call):
        if call == 1:
            context = "\n".join(message["content"] for message in messages)
            beats = list(dict.fromkeys(re.findall(r"bt_[a-f0-9]{12}", context)))
            asset = re.search(r"ast_[a-f0-9]{12}", context).group(0)
            return self._respond(
                {
                    "action": "tool",
                    "tool": "execute_operations",
                    "arguments": {
                        "operations": [
                            {
                                "op": "add_item",
                                "payload": {
                                    "kind": "clip",
                                    "asset_id": asset,
                                    "timeline_start_ms": index * 2000,
                                    "source_in_ms": 0,
                                    "source_out_ms": 2000,
                                    "beat_id": beat,
                                    "link_audio": True,
                                },
                            }
                            for index, beat in enumerate(beats[:2])
                        ]
                    },
                },
                model,
            )
        if call == 2:
            return self._respond(
                {
                    "action": "tool",
                    "tool": "read_window",
                    "arguments": {"track_types": ["video"]},
                },
                model,
            )
        context = "\n".join(message["content"] for message in messages)
        item_ids = re.findall(r"(itm_[a-f0-9]{12}) V1", context)
        assert item_ids
        # 3000 -> total 5000ms (coverage short by 400ms); 3100 -> total
        # 5100ms (short by 300ms). Both writes are real, neither is valid,
        # and alternating them revisits the same two draft states forever.
        source_out_ms = 3000 if (call - 3) % 2 == 0 else 3100
        return self._respond(
            {
                "action": "tool",
                "tool": "execute_operations",
                "arguments": {
                    "operations": [
                        {
                            "op": "update_item",
                            "payload": {
                                "item_id": item_ids[-1],
                                "source_out_ms": source_out_ms,
                            },
                        }
                    ]
                },
            },
            model,
        )


class FailRepeatLLM(Phase2LLM):
    """Keeps failing the same tool with slightly different params."""

    def __init__(self) -> None:
        super().__init__(constraints={"visual": {"look": "暖调"}})

    def _visual(self, messages, model, call):
        return self._respond(
            {
                "action": "tool",
                "tool": "run_operation",
                "arguments": {
                    "name": "update_text_style",
                    "params": {"font_size_px": 30 + call},
                },
            },
            model,
        )


class LimitAudioLLM(Phase2LLM):
    def __init__(self) -> None:
        super().__init__(constraints={"music": {"enabled": True}})

    def _audio(self, messages, model, call):
        return self._respond(
            {
                "action": "tool",
                "tool": "read_window",
                "arguments": {"track_types": ["audio"]},
            },
            model,
        )


def test_visual_stage_forces_final_report_after_prose(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = ProseThenReportLLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        llm,
        stage_steps=20,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db, project, session, text="剪个 vlog，调个暖色"
        )
        db.refresh(job)
        assert job.status == "completed", job.error_message
        result = json.loads(job.result_json)
        assert result["completed_stages"] == ["first_cut", "visual"]
        assert result["committed_checkpoints"] == ["first_cut", "visual"]
        events = store.list_events(db, job.id)
        assert any(event.event == "agent.final_report" for event in events)
        assert any(event.event == "agent.protocol_error" for event in events)
        loaded = service.ensure_document(db, project)
        video = next(
            track
            for track in loaded.document.sequences[0].tracks
            if track.type == "video"
        )
        assert any(item.effects for item in video.items)


def test_read_only_loop_guard_stops_stage_and_keeps_draft(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = ReadLoopLLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        llm,
        stage_steps=80,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db, project, session, text="剪个 vlog 并精剪"
        )
        db.refresh(job)
        assert job.status == "partial", job.error_message
        result = json.loads(job.result_json)
        assert result["completed_stages"] == ["first_cut"]
        assert result["committed_checkpoints"] == ["first_cut"]
        events = store.list_events(db, job.id)
        assert any(event.event == "agent.loop_guard" for event in events)
        started = [
            event for event in events if event.event == "agent.tool.started"
        ]
        assert started, "工具执行前应先写入 started 事件"
        first_tool = next(
            event for event in events if event.event == "editor.tool"
        )
        assert any(event.seq < first_tool.seq for event in started)
        reads = []
        for event in events:
            if event.event == "editor.tool":
                payload = json.loads(event.payload_json)
                if payload.get("tool") == "read_item":
                    reads.append(payload)
        assert 4 <= len(reads) < 80
        draft = service.get_active_draft(project_id)
        assert draft is not None
        service.discard_draft(project_id, draft.draft_id)


def test_repeated_identical_reads_stop_without_capping_unique_exploration(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
    analysis_detail,
) -> None:
    llm = LongCyclicProbeLLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        llm,
        stage_steps=140,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db, project, session, text="剪个 vlog，调个暖色"
        )
        db.refresh(job)
        assert job.status == "partial", job.error_message
        assert "只读循环" in (job.error_message or "")
        events = store.list_events(db, job.id)
        probes = [
            json.loads(event.payload_json)
            for event in events
            if event.event == "editor.tool"
            and json.loads(event.payload_json).get("tool") == "probe_asset"
        ]
        # Twenty unique reads are allowed. The 21st starts repeating data that
        # was already returned; only those four redundant reads trigger stop.
        assert len(probes) == 24
        assert llm.stage_calls["visual"] == 24
        # The first exploratory call has no ledger yet. From the second call
        # onward the model is explicitly given the evidence already returned,
        # even after those original tool messages later leave the chat window.
        assert "<session_read_ledger>" not in llm.visual_contexts[0]
        assert "<session_read_ledger>" in llm.visual_contexts[1]
        assert "probe_asset" in llm.visual_contexts[1]
        assert "已返回的证据摘要" in llm.visual_contexts[1]
        # When the first probe is requested again, the next model call sees
        # that this exact evidence was already returned twice.
        assert "[2次] probe_asset" in llm.visual_contexts[21]
        guard = [
            json.loads(event.payload_json)
            for event in events
            if event.event == "agent.loop_guard"
        ]
        assert any(item.get("reason") == "redundant_read" for item in guard)
        draft = service.get_active_draft(project_id)
        assert draft is not None
        service.discard_draft(project_id, draft.draft_id)


def test_no_change_write_loop_guard_stops_stage(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = NoOpWriteLoopLLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        llm,
        stage_steps=80,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db, project, session, text="剪个 vlog，调个暖色"
        )
        db.refresh(job)
        assert job.status == "partial", job.error_message
        result = json.loads(job.result_json)
        assert result["completed_stages"] == ["first_cut"]
        assert result["committed_checkpoints"] == ["first_cut"]
        events = store.list_events(db, job.id)
        guard = [
            json.loads(event.payload_json)
            for event in events
            if event.event == "agent.loop_guard"
        ]
        assert any(item.get("reason") == "no_change" for item in guard)
        writes = [
            json.loads(event.payload_json)
            for event in events
            if event.event == "editor.tool"
            and json.loads(event.payload_json).get("tool")
            == "execute_operations"
        ]
        assert 2 <= len(writes) < 80
        draft = service.get_active_draft(project_id)
        assert draft is not None
        service.discard_draft(project_id, draft.draft_id)


def test_valid_first_cut_is_finalized_without_more_model_tweaks(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = WouldKeepTweakingLLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        llm,
        stage_steps=80,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db, project, session, text="把婚礼视频串起来，只做粗剪"
        )
        db.refresh(job)
        assert job.status == "completed", job.error_message
        events = store.list_events(db, job.id)
        writes = [
            json.loads(event.payload_json)
            for event in events
            if event.event == "editor.tool"
            and json.loads(event.payload_json).get("tool")
            == "execute_operations"
        ]
        # The first complete batch passes the authoritative check. The model
        # never gets to issue its planned second, tweaking write.
        assert len(writes) == 1
        finals = [
            json.loads(event.payload_json)
            for event in events
            if event.event == "agent.final_report"
        ]
        assert any(item.get("automatic") is True for item in finals)
        assert llm.stage_calls["first_cut"] == 1
        loaded = service.ensure_document(db, project)
        video = next(
            track
            for track in loaded.document.sequences[0].tracks
            if track.type == "video"
        )
        assert len(video.items) == 2


def test_stalled_invalid_s1_is_repaired_deterministically(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = NonConvergingShortCutLLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        llm,
        stage_steps=80,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db, project, session, text="把婚礼视频串起来，只做粗剪"
        )
        db.refresh(job)
        assert job.status == "completed", job.error_message
        events = store.list_events(db, job.id)
        guard = [
            json.loads(event.payload_json)
            for event in events
            if event.event == "agent.loop_guard"
        ]
        assert any(item.get("reason") == "convergence" for item in guard)
        repairs = [
            json.loads(event.payload_json)
            for event in events
            if event.event == "editor.auto_repair"
        ]
        assert len(repairs) == 1
        assert repairs[0]["ok"] is True
        assert repairs[0]["before"]["total_duration_ms"] == 5000
        assert repairs[0]["after"]["total_duration_ms"] == 5400
        # Bounded model exploration (initial add + read + four toggles), then
        # the solver moved 400ms onto the first beat to reach 90% coverage.
        assert llm.stage_calls["first_cut"] == 7
        loaded = service.ensure_document(db, project)
        sequence = loaded.document.sequences[0]
        video = next(track for track in sequence.tracks if track.type == "video")
        audio = next(track for track in sequence.tracks if track.type == "audio")
        assert [(item.timeline_start_ms, item.source.out_ms) for item in video.items] == [
            (0, 2400),
            (2400, 3000),
        ]
        # Linked audio follows the deterministic video layout.
        assert [(item.timeline_start_ms, item.source.out_ms) for item in audio.items] == [
            (0, 2400),
            (2400, 3000),
        ]
        result = json.loads(job.result_json)
        assert result["completed_stages"] == ["first_cut"]
        assert result["committed_checkpoints"] == ["first_cut"]


def test_repeated_tool_failure_stops_stage_early(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = FailRepeatLLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        llm,
        stage_steps=80,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db, project, session, text="剪个 vlog，调个暖色"
        )
        db.refresh(job)
        assert job.status == "partial", job.error_message
        result = json.loads(job.result_json)
        assert result["completed_stages"] == ["first_cut"]
        events = store.list_events(db, job.id)
        guard = [
            json.loads(event.payload_json)
            for event in events
            if event.event == "agent.loop_guard"
        ]
        assert any(item.get("reason") == "fail_repeat" for item in guard)
        calls = [
            json.loads(event.payload_json)
            for event in events
            if event.event == "editor.tool"
            and json.loads(event.payload_json).get("tool") == "run_operation"
        ]
        assert 3 <= len(calls) < 20
        draft = service.get_active_draft(project_id)
        assert draft is not None
        service.discard_draft(project_id, draft.draft_id)


def test_post_stage_step_limit_keeps_first_cut_checkpoint(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = LimitAudioLLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        llm,
        stage_steps=2,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db, project, session, text="剪个 vlog，配个乐"
        )
        db.refresh(job)
        assert job.status == "partial", job.error_message
        result = json.loads(job.result_json)
        assert result["completed_stages"] == ["first_cut"]
        assert result["committed_checkpoints"] == ["first_cut"]
        assert result["stage"] == "audio"

        draft = service.get_active_draft(project_id)
        assert draft is not None
        formal = service.ensure_document(db, project).document
        formal_video = next(
            track
            for track in formal.sequences[0].tracks
            if track.type == "video"
        )
        assert formal_video.items  # first cut is already committed
        service.discard_draft(project_id, draft.draft_id)


def test_trim_only_request_is_post_only(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = Phase2LLM(constraints={})
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        llm,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        first, _ = orchestrator.start_turn(
            db, project, session, text="剪个 6 秒 vlog"
        )
        db.refresh(first)
        assert first.status == "completed", first.error_message
        before = service.ensure_document(db, project).document
        before_ids = [
            item.id
            for track in before.sequences[0].tracks
            if track.type == "video"
            for item in track.items
        ]

        llm.stage_calls = {}
        second, _ = orchestrator.start_turn(
            db, project, session, text="精剪一下"
        )
        db.refresh(second)
        assert second.status == "completed", second.error_message
        assert llm.director_calls == 1
        result = json.loads(second.result_json)
        assert result["completed_stages"] == ["fine_cut"]
        after = service.ensure_document(db, project).document
        after_ids = [
            item.id
            for track in after.sequences[0].tracks
            if track.type == "video"
            for item in track.items
        ]
        assert after_ids == before_ids


def test_user_says_only_first_cut_skips_post_stages(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = Phase2LLM()
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        llm,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db, project, session, text="只粗剪，不要后期"
        )
        db.refresh(job)
        assert job.status == "completed", job.error_message
        result = json.loads(job.result_json)
        assert result["completed_stages"] == ["first_cut"]
        assert result["committed_checkpoints"] == ["first_cut"]
        assert "visual" not in llm.stage_calls
        assert "audio" not in llm.stage_calls
        assert "subtitles" not in llm.stage_calls


def test_rebuild_logic_fix_does_not_launch_optional_fine_cut(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    llm = Phase2LLM(constraints={"fine_cut": {"enabled": True}})
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        llm,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        job, _ = orchestrator.start_turn(
            db,
            project,
            session,
            text="为什么到了宴会厅后面又放路上的镜头？",
        )
        db.refresh(job)
        assert job.status == "completed", job.error_message
        result = json.loads(job.result_json)
        assert result["completed_stages"] == ["first_cut"]
        assert result["committed_checkpoints"] == ["first_cut"]
        # fine_cut.enabled is persisted on the storyboard, but a rebuild that
        # fixes narrative/scene placement has no remaining S2 objective.
        assert "fine_cut" not in llm.stage_calls

def test_order_complaint_includes_fine_cut() -> None:
    stages = plan_post_stages(
        user_text="片段顺序不对，不符合字幕给的顺序。音乐不好听，"
        "并且时长只有30s，我要的是一分钟的",
        constraints={},
    )
    assert "fine_cut" in stages
    assert "audio" in stages
    assert "subtitles" in stages
    assert stages == ["fine_cut", "audio", "subtitles"]


def test_subtitle_removal_intent_is_not_confused_with_regeneration() -> None:
    assert requests_subtitle_removal(
        "把对白字幕去掉，视频原声压到原来的10%，加一些视觉处理，再换一首背景音乐"
    )
    assert requests_subtitle_removal("所有字幕都删掉")
    assert requests_subtitle_removal("不要现有口播字幕")
    assert not requests_subtitle_removal("删除旧字幕并重新生成正确字幕")
    assert not requests_subtitle_removal("给视频加字幕")


def test_subtitle_removal_is_deterministic_and_never_regenerates(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
    analysis_detail,
) -> None:
    llm = Phase2LLM(constraints={"subtitles": {"enabled": True}})
    project_id, service, store, orchestrator = _build(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        llm,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        session = store.get_or_create_session(db, project_id)
        first, _ = orchestrator.start_turn(
            db, project, session, text="剪个 vlog，加字幕"
        )
        db.refresh(first)
        assert first.status == "completed", first.error_message
        before = service.ensure_document(db, project).document.sequences[0]
        before_subtitles = [
            item
            for track in before.tracks
            if track.type == "subtitle"
            for item in track.items
        ]
        assert before_subtitles

        llm.stage_calls = {}

        class _MustNotTranscribe:
            def transcribe(self, *args, **kwargs):
                raise AssertionError("移除字幕不得调用剪后 ASR")

        orchestrator.timeline_subtitle_service = _MustNotTranscribe()
        second, _ = orchestrator.start_turn(
            db,
            project,
            session,
            text="把对白字幕去掉",
        )
        db.refresh(second)
        assert second.status == "completed", second.error_message
        assert "subtitles" not in llm.stage_calls
        events = store.list_events(db, second.id)
        tool_events = [
            json.loads(event.payload_json)
            for event in events
            if event.event == "editor.tool"
        ]
        removals = [
            item for item in tool_events if item.get("tool") == "remove_subtitles"
        ]
        assert len(removals) == 1
        assert removals[0]["ok"] is True
        assert all(
            item.get("tool")
            not in {"transcribe_timeline", "import_transcript", "generate_subtitles"}
            for item in tool_events
        )
        completed = json.loads(second.result_json)
        assert completed["completed_stages"] == ["subtitles"]
        after = service.ensure_document(db, project).document.sequences[0]
        after_subtitles = [
            item
            for track in after.tracks
            if track.type == "subtitle"
            for item in track.items
        ]
        assert after_subtitles == []
