from __future__ import annotations

import io
import wave
from types import SimpleNamespace

import pytest

from app.agent.editor_tools import (
    _normalize_operation_params,
    _normalize_transaction_operation,
    build_editor_toolbox,
)
from app.agent.errors import AgentToolError
from app.agent.store import AgentStore
from app.agent.tools import AgentContext
from app.asset_library.client import IMPORT_DEADLINE_MONOTONIC
from app.core.exceptions import AssetLibraryTimeoutError
from app.editing.schema import item_timeline_duration_ms
from app.editing.service import EditingService
from app.models import Project
from app.models.media_file import MediaFile
from app.schemas.editing import (
    AddTrackRequest,
    BeatInput,
    CreateStoryboardRequest,
    TransactionOperation,
)


class StubAnalysis:
    def get_document_payload(self, db, run_id, kind):
        return None


class StubRetrieval:
    def search(self, *args, **kwargs):
        return []


def _context(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
):
    project_id, _ = project_media
    service = EditingService(
        storage=storage,
        config=editing_config,
        lock_timeout_seconds=0.5,
        max_document_bytes=1024 * 1024,
    )
    store = AgentStore()
    db = sqlite_factory()
    project = db.get(Project, project_id)
    session = store.get_or_create_session(db, project_id)
    job = store.create_job(
        db,
        project_id=project_id,
        session_id=session.id,
        input_payload={"text": "test"},
        model="test",
        prompt_version="test",
        stage="first_cut",
    )
    draft = service.create_draft(
        db, project, turn_id=job.id, session_id=session.id
    )
    ctx = AgentContext(
        db=db,
        project=project,
        editing_service=service,
        analysis_service=StubAnalysis(),
        retrieval_service=StubRetrieval(),
        store=store,
        session=session,
        job=job,
        document=draft.document,
        draft=draft,
        sequence_id=draft.sequence_id,
    )
    return ctx, service, store, project_id, draft


def test_transaction_operation_normalization_accepts_model_shapes() -> None:
    moved = _normalize_transaction_operation(
        {
            "op": "update_item",
            "item_id": "itm_x",
            "track_id": "trk_x",
            "start_ms": 1000,
            "end_ms": 4000,
        }
    )
    assert moved["payload"]["timeline_start_ms"] == 1000
    assert "start_ms" not in moved["payload"]
    assert "end_ms" not in moved["payload"]
    effect = _normalize_transaction_operation(
        {
            "op": "add_effect",
            "item_id": "itm_x",
            "type": "warm_film",
            "payload": {"params": {"strength": {"value": 0.6}}},
        }
    )
    assert effect["payload"]["type"] == "warm_film"
    named = _normalize_transaction_operation(
        {
            "name": "add_item",
            "args": {
                "track_id": "trk_x",
                "item_type": "clip",
                "asset_id": "ast_x",
                "timeline_start_ms": 0,
                "source_out_ms": 1000,
            },
        }
    )
    assert named["op"] == "add_item"
    assert named["payload"]["kind"] == "clip"
    assert named["payload"]["asset_id"] == "ast_x"
    assert "name" not in named["payload"]


def test_transform_placeholders_and_unknown_keys_are_rejected() -> None:
    with pytest.raises(AgentToolError) as placeholders:
        _normalize_transaction_operation(
            {
                "op": "update_item",
                "payload": {
                    "item_id": "itm_x",
                    "transform": {
                        "anchor": "?",
                        "keyframes": "?",
                        "opacity": "?",
                        "pos_x": "?",
                        "pos_y": "?",
                        "rotation": "?",
                        "scale": "?",
                        "scale_x": "?",
                        "scale_y": "?",
                        "x": "?",
                        "y": "?",
                    },
                },
            }
        )
    assert placeholders.value.code == "AGENT_OPERATION_INVALID"

    with pytest.raises(AgentToolError) as unknown:
        _normalize_transaction_operation(
            {
                "op": "update_item",
                "payload": {
                    "item_id": "itm_x",
                    "transform": {"scale_x": 1.2, "scale_y": 1.2},
                },
            }
        )
    assert "scale_x" in unknown.value.message

    cleaned = _normalize_transaction_operation(
        {
            "op": "update_item",
            "payload": {
                "item_id": "itm_x",
                "transform": {"pos_x": 30, "pos_y": -12, "opacity": 0.8},
            },
        }
    )
    assert cleaned["payload"]["transform"] == {
        "x": 30,
        "y": -12,
        "opacity": 0.8,
    }


def test_noop_update_is_marked_and_can_be_guarded(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, _, project_id, draft = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        asset = draft.document.assets.items[0]
        added = service.apply_draft_operations(
            project_id,
            draft.draft_id,
            [
                TransactionOperation(
                    op="add_item",
                    payload={
                        "kind": "clip",
                        "asset_id": asset.id,
                        "source_out_ms": 3000,
                    },
                )
            ],
        )
        item_id = added.created_items[0].id
        box = build_editor_toolbox()
        rejected = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "update_item",
                        "payload": {
                            "item_id": item_id,
                            "transform": {"pos_x": "?", "scale_x": "?"},
                        },
                    }
                ]
            },
            ctx,
        )
        assert rejected["ok"] is False
        assert rejected["error"]["code"] == "AGENT_OPERATION_INVALID"
        assert "pos_x" in rejected["error"]["message"]

        # run_operation builds the TransactionOperation itself, so the same
        # validation must also guard that path.
        direct = box.call(
            "update_item",
            {
                "item_id": item_id,
                "transform": {"scale_x": "?"},
            },
            ctx,
        )
        assert direct["ok"] is False
        assert direct["error"]["code"] == "AGENT_OPERATION_INVALID"

        noop = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "update_item",
                        "payload": {
                            "item_id": item_id,
                            "enabled": True,
                        },
                    }
                ]
            },
            ctx,
        )
        assert noop["ok"] is True, noop
        assert noop["data"]["no_change"] is True, noop["data"]["changed"]
        assert noop["data"]["changed"] == []
        assert "没有产生有效变更" in noop["summary"]
    finally:
        ctx.db.close()


def test_transform_percentage_aliases_resolve_against_frame(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, _, project_id, draft = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        asset = draft.document.assets.items[0]
        added = service.apply_draft_operations(
            project_id,
            draft.draft_id,
            [
                TransactionOperation(
                    op="add_item",
                    payload={
                        "kind": "clip",
                        "asset_id": asset.id,
                        "source_out_ms": 3000,
                    },
                )
            ],
        )
        item_id = added.created_items[0].id
        service.apply_draft_operations(
            project_id,
            draft.draft_id,
            [
                TransactionOperation(
                    op="update_item",
                    item_id=item_id,
                    payload={"transform": {"scale": 0.85}},
                )
            ],
        )
        box = build_editor_toolbox()
        frame = ctx.current_sequence().format
        moved = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "update_item",
                        "payload": {
                            "item_id": item_id,
                            "transform": {
                                "y_pct": -10,
                                "x_ratio": 0.05,
                            },
                        },
                    }
                ]
            },
            ctx,
        )
        assert moved["ok"] is True, moved
        item = next(
            item
            for track in ctx.current_sequence().tracks
            for item in track.items
            if item.id == item_id
        )
        assert item.transform.y == pytest.approx(-0.1 * frame.height)
        assert item.transform.x == pytest.approx(0.05 * frame.width)
        # Partial transform patches must not reset scale/keyframes.
        assert item.transform.scale == pytest.approx(0.85)

        read = box.call("read_item", {"item_id": item_id}, ctx)
        data = read["data"]["item"]
        assert data["frame"]["height_px"] == frame.height
        assert data["transform_pct"]["y_pct"] == pytest.approx(-10.0)

        subpixel = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "update_item",
                        "payload": {
                            "item_id": item_id,
                            "transform": {"y": -0.5},
                        },
                    }
                ]
            },
            ctx,
        )
        assert subpixel["ok"] is True, subpixel
        assert any(
            "transform.y=-0.5" in warning
            for warning in subpixel["warnings"]
        )

        ambiguous = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "update_item",
                        "payload": {
                            "item_id": item_id,
                            "transform": {"x": 10, "x_pct": 5},
                        },
                    }
                ]
            },
            ctx,
        )
        assert ambiguous["ok"] is False
        assert ambiguous["error"]["code"] == "AGENT_OPERATION_INVALID"

        capabilities = box.call(
            "read_capabilities", {"stage": "visual"}, ctx
        )
        assert capabilities["data"]["frame"]["width_px"] == frame.width
        assert capabilities["data"]["frame"]["height_px"] == frame.height
    finally:
        ctx.db.close()


def test_operation_param_normalization_accepts_model_shapes() -> None:
    nested_id = _normalize_operation_params(
        "update_item",
        {"payload": {"item_id": "itm_x", "source_out_ms": 3000}},
    )
    assert nested_id["item_id"] == "itm_x"
    transition = _normalize_operation_params(
        "add_transition",
        {
            "payload": {
                "track_id": "trk_x",
                "item_a_id": "itm_a",
                "item_b_id": "itm_b",
            }
        },
    )
    assert transition["from_item_id"] == "itm_a"
    assert transition["to_item_id"] == "itm_b"
    assert transition["payload"]["from_item_id"] == "itm_a"


def test_direct_operation_name_routes_to_run_operation(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, _, project_id, draft = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        asset = draft.document.assets.items[0]
        result = service.apply_draft_operations(
            project_id,
            draft.draft_id,
            [
                TransactionOperation(
                    op="add_item",
                    payload={
                        "kind": "clip",
                        "asset_id": asset.id,
                        "source_out_ms": 3000,
                    },
                )
            ],
        )
        item_id = result.created_items[0].id
        box = build_editor_toolbox()
        moved = box.call(
            "update_item",
            {
                "item_id": item_id,
                "payload": {"timeline_start_ms": 5000},
            },
            ctx,
        )
        assert moved["ok"] is True, moved
        assert moved["tool"] == "run_operation"
        item = next(
            item
            for track in ctx.current_sequence().tracks
            for item in track.items
            if item.id == item_id
        )
        assert item.timeline_start_ms == 5000
    finally:
        ctx.db.close()


def test_direct_add_item_keeps_track_id_in_payload(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, draft = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        asset = draft.document.assets.items[0]
        video_track = next(
            track
            for track in ctx.current_sequence().tracks
            if track.type == "video"
        )
        box = build_editor_toolbox()
        added = box.call(
            "add_item",
            {
                "kind": "clip",
                "asset_id": asset.id,
                "track_id": video_track.id,
                "timeline_start_ms": 5000,
                "source_out_ms": 3000,
            },
            ctx,
        )
        assert added["ok"] is True, added
        assert added["tool"] == "run_operation"
        new_id = added["data"]["created_item_ids"][0]
        current_track = next(
            track
            for track in ctx.current_sequence().tracks
            if track.id == video_track.id
        )
        assert any(item.id == new_id for item in current_track.items)
    finally:
        ctx.db.close()


def test_unknown_tool_returns_error_instead_of_raising(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, _ = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        box = build_editor_toolbox()
        result = box.call("definitely_not_a_tool", {}, ctx)
        assert result["ok"] is False
        assert result["error"]["code"] == "AGENT_TOOL_NOT_FOUND"
        assert result["error"]["retryable"] is True
    finally:
        ctx.db.close()


def test_duck_audio_writes_envelope_around_speech(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, _, project_id, draft = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        asset = draft.document.assets.items[0]
        service.apply_draft_operations(
            project_id,
            draft.draft_id,
            [
                TransactionOperation(
                    op="add_item",
                    payload={
                        "kind": "clip",
                        "asset_id": asset.id,
                        "source_in_ms": 0,
                        "source_out_ms": 6000,
                        "timeline_start_ms": 0,
                        "link_audio": True,
                    },
                )
            ],
        )
        audio_item = next(
            item
            for track in ctx.current_sequence().tracks
            if track.type == "audio"
            for item in track.items
        )
        service.apply_draft_operations(
            project_id,
            draft.draft_id,
            [
                TransactionOperation(
                    op="add_item",
                    payload={
                        "kind": "text",
                        "content": "测试对白",
                        "timeline_start_ms": 1000,
                        "duration_ms": 1000,
                    },
                )
            ],
        )
        box = build_editor_toolbox("audio")
        result = box.call(
            "duck_audio",
            {"item_id": audio_item.id, "duck_db": -12, "margin_ms": 100},
            ctx,
        )
        assert result["ok"] is True, result
        current = next(
            item
            for track in ctx.current_sequence().tracks
            if track.type == "audio"
            for item in track.items
            if item.id == audio_item.id
        )
        assert current.audio_envelope
        gains = [point.gain_db for point in current.audio_envelope]
        assert min(gains) == -12
        assert current.audio_envelope[0].at_ms == 0
        assert current.audio_envelope[-1].at_ms == 6000
    finally:
        ctx.db.close()


def test_duck_audio_preserves_existing_base_gain(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, _, project_id, draft = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        asset = draft.document.assets.items[0]
        service.apply_draft_operations(
            project_id,
            draft.draft_id,
            [
                TransactionOperation(
                    op="add_item",
                    payload={
                        "kind": "clip",
                        "asset_id": asset.id,
                        "source_in_ms": 0,
                        "source_out_ms": 6000,
                        "timeline_start_ms": 0,
                        "link_audio": True,
                    },
                )
            ],
        )
        audio_item = next(
            item
            for track in ctx.current_sequence().tracks
            if track.type == "audio"
            for item in track.items
        )
        service.apply_draft_operations(
            project_id,
            draft.draft_id,
            [
                TransactionOperation(
                    op="add_item",
                    payload={
                        "kind": "text",
                        "content": "测试对白",
                        "timeline_start_ms": 1000,
                        "duration_ms": 1000,
                    },
                )
            ],
        )
        box = build_editor_toolbox("audio")
        gain = box.call(
            "audio_edit", {"item_id": audio_item.id, "gain_db": -8}, ctx
        )
        assert gain["ok"] is True, gain

        result = box.call(
            "duck_audio",
            {"item_id": audio_item.id, "duck_db": -12, "margin_ms": 100},
            ctx,
        )
        assert result["ok"] is True, result
        current = next(
            item
            for track in ctx.current_sequence().tracks
            if track.type == "audio"
            for item in track.items
            if item.id == audio_item.id
        )
        gains = [point.gain_db for point in current.audio_envelope or []]
        assert max(gains) == -8
        assert min(gains) == -20
    finally:
        ctx.db.close()


def test_audio_edit_rejects_unchanged_fades(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, _, project_id, draft = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        asset = draft.document.assets.items[0]
        service.apply_draft_operations(
            project_id,
            draft.draft_id,
            [
                TransactionOperation(
                    op="add_item",
                    payload={
                        "kind": "clip",
                        "asset_id": asset.id,
                        "source_in_ms": 0,
                        "source_out_ms": 6000,
                        "timeline_start_ms": 0,
                        "link_audio": True,
                    },
                )
            ],
        )
        audio_item = next(
            item
            for track in ctx.current_sequence().tracks
            if track.type == "audio"
            for item in track.items
        )
        box = build_editor_toolbox("audio")
        first = box.call(
            "audio_edit",
            {
                "item_id": audio_item.id,
                "fade_in_ms": 1500,
                "fade_out_ms": 2000,
            },
            ctx,
        )
        assert first["ok"] is True, first

        second = box.call(
            "audio_edit",
            {
                "item_id": audio_item.id,
                "fade_in_ms": 1500,
                "fade_out_ms": 2000,
            },
            ctx,
        )
        assert second["ok"] is False
        assert second["error"]["code"] == "AGENT_NO_CHANGE"
    finally:
        ctx.db.close()


class StubImporter:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def import_asset(self, db, project, library_asset_id, *, replace=False):
        self.calls.append(library_asset_id)
        return {
            "kind": "effect",
            "library_asset_id": library_asset_id,
            "effect": {"library_asset_id": library_asset_id},
            "warnings": [],
        }


def test_import_asset_rebases_and_returns_result(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, _ = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        importer = StubImporter()
        ctx.asset_importer = importer
        box = build_editor_toolbox("visual")
        result = box.call(
            "import_asset", {"library_asset_id": "lib_filter_1"}, ctx
        )
        assert result["ok"] is True, result
        assert result["data"]["kind"] == "effect"
        assert importer.calls == ["lib_filter_1"]
    finally:
        ctx.db.close()


class TimeoutImporter:
    settings = SimpleNamespace(agent_asset_import_timeout_seconds=1800.0)

    def import_asset(self, db, project, library_asset_id, *, replace=False):
        raise AssetLibraryTimeoutError("在线素材库导入超时")


def test_import_asset_timeout_returns_retryable_error(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, _ = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        ctx.asset_importer = TimeoutImporter()
        box = build_editor_toolbox("visual")
        result = box.call(
            "import_asset", {"library_asset_id": "art_text_slow"}, ctx
        )
        assert result["ok"] is False
        assert result["error"]["code"] == "AGENT_ASSET_IMPORT_TIMEOUT"
        assert result["error"]["retryable"] is True
        assert IMPORT_DEADLINE_MONOTONIC.get() is None
        assert ctx.require_draft() is not None
    finally:
        ctx.db.close()


def test_import_asset_refuses_stale_draft_baseline(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, _, project_id, draft = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        project = ctx.db.get(Project, project_id)
        sequence = ctx.current_sequence()
        service.add_track(
            ctx.db,
            project,
            sequence.id,
            AddTrackRequest(
                type="audio",
                name="A2",
                index=None,
                expected_revision=sequence.revision,
            ),
        )
        importer = StubImporter()
        ctx.asset_importer = importer
        box = build_editor_toolbox("audio")
        result = box.call(
            "import_asset", {"library_asset_id": "lib_bgm_1"}, ctx
        )
        assert result["ok"] is False
        assert result["error"]["code"] == "AGENT_DRAFT_CONFLICT"
        assert importer.calls == []
    finally:
        ctx.db.close()


class StubTTS:
    def __init__(self, media_id: str, duration_ms: int) -> None:
        self.result = SimpleNamespace(
            media_id=media_id,
            duration_ms=duration_ms,
            file_name="voice.wav",
        )
        self.calls: list[str] = []

    def synthesize(self, db, project, *, text, voice=None, style=None):
        self.calls.append(text)
        return self.result


def _wav_bytes(duration_ms: int = 100) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8000)
        wav.writeframes(b"\x00\x00" * max(1, duration_ms * 8))
    return buffer.getvalue()


def test_tts_adds_generated_voice_to_audio_track(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, project_id, draft = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        stored = storage.save_generated_audio(
            project_id, _wav_bytes(100), file_name="voice.wav"
        )
        media_id = "media_" + "d" * 12
        ctx.db.add(
            MediaFile(
                id=media_id,
                project_id=project_id,
                file_name=stored.file_name,
                file_path=stored.relative_path,
                file_type="audio",
                file_size=stored.size,
            )
        )
        ctx.db.commit()
        tts = StubTTS(media_id, 100)
        ctx.tts_service = tts
        box = build_editor_toolbox("audio")
        result = box.call(
            "tts",
            {"text": "你好，这是配音。", "timeline_start_ms": 0},
            ctx,
        )
        assert result["ok"] is True, result
        assert result["data"]["media_id"] == media_id
        audio_track = next(
            track
            for track in draft.document.sequences[0].tracks
            if track.type == "audio"
        )
        assert any(
            item.kind == "clip"
            and item.source.asset_id == result["data"]["asset_id"]
            for item in audio_track.items
        )
        assert tts.calls == ["你好，这是配音。"]
    finally:
        ctx.db.close()


def test_read_dependencies_filters_and_handles_text_styles(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, _ = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        box = build_editor_toolbox("fine_cut")
        result = box.call("read_dependencies", {"types": ["transitions"]}, ctx)
        assert result["ok"] is True, result
        assert set(result["data"]) == {"transitions"}
        capabilities = box.call("read_capabilities", {"stage": "subtitles"}, ctx)
        assert capabilities["ok"] is True, capabilities
        assert capabilities["data"]["text_styles"]
    finally:
        ctx.db.close()


def test_text_updates_merge_content_and_style(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, _ = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        box = build_editor_toolbox("subtitles")
        created = box.call(
            "add_text",
            {
                "items": [
                    {"content": "旧文字一", "start_ms": 0, "end_ms": 2000},
                    {"content": "旧文字二", "start_ms": 3000, "end_ms": 5000},
                ]
            },
            ctx,
        )
        assert created["ok"] is True, created
        ids = created["data"]["created_item_ids"]
        assert len(ids) == 2

        updated = box.call(
            "add_text",
            {
                "items": [
                    {
                        "item_id": ids[0],
                        "content": "新文字一",
                        "text_style": {"font_size_px": 84},
                    },
                    {"item_id": ids[1], "text": "新文字二"},
                ]
            },
            ctx,
        )
        assert updated["ok"] is True, updated
        text_items = [
            item
            for track in ctx.current_sequence().tracks
            if track.type == "subtitle"
            for item in track.items
        ]
        by_id = {item.id: item for item in text_items}
        assert len(text_items) == 2  # updates, not duplicates
        assert by_id[ids[0]].text.content == "新文字一"
        assert by_id[ids[1]].text.content == "新文字二"
        assert by_id[ids[0]].text.style is not None
        assert by_id[ids[0]].text.style.font.size_px == 84

        aliased = box.call(
            "run_operation",
            {
                "name": "update_item",
                "params": {
                    "item_id": ids[1],
                    "text_content": "别名更新",
                },
            },
            ctx,
        )
        assert aliased["ok"] is True, aliased
        assert _text_by_id(ctx, ids[1]).text.content == "别名更新"

        style_id = ctx.current_document().settings.default_text_style_id
        shared = box.call(
            "update_text_style",
            {
                "style_id": style_id,
                "changes": {
                    "font_size_px": 72,
                    "outline_width_px": 5,
                    "color": "#FF0000",
                    "safe_area": {"width_pct": 100, "height_pct": 90},
                },
            },
            ctx,
        )
        assert shared["ok"] is True, shared
        shared_style = next(
            style
            for style in ctx.current_document().text_styles
            if style.id == style_id
        )
        assert shared_style.font.size_px == 72
        assert shared_style.stroke.width_px == 5
        assert shared_style.fill.color == "#FF0000"
        assert shared_style.safe_area.width_pct == 100

        described = box.call(
            "describe_operation", {"op": "update_item"}, ctx
        )
        assert described["ok"] is True, described
    finally:
        ctx.db.close()


def test_run_operation_accepts_payload_and_rejects_composite_batch(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, _ = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        box = build_editor_toolbox("visual")
        style_id = ctx.current_document().settings.default_text_style_id

        # Models often reuse the execute_operations shape here. Accepting
        # ``payload`` must not silently turn into empty params.
        via_payload = box.call(
            "run_operation",
            {
                "name": "update_text_style",
                "payload": {"style_id": style_id, "font_size_px": 56},
            },
            ctx,
        )
        assert via_payload["ok"] is True, via_payload
        style = next(
            item
            for item in ctx.current_document().text_styles
            if item.id == style_id
        )
        assert style.font.size_px == 56

        via_flat = box.call(
            "run_operation",
            {"name": "update_text_style", "style_id": style_id, "font_size_px": 58},
            ctx,
        )
        assert via_flat["ok"] is True, via_flat

        # Composite operations belong to run_operation; failing inside
        # TransactionOperation validation gives the model nothing to act on.
        rejected = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "update_text_style",
                        "payload": {"style_id": style_id, "font_size_px": 60},
                    }
                ]
            },
            ctx,
        )
        assert rejected["ok"] is False
        assert rejected["error"]["code"] == "AGENT_OPERATION_COMPOSITE"
        assert "run_operation" in (rejected["error"]["hint"] or "")
    finally:
        ctx.db.close()


def test_effect_keyframes_error_points_to_text_animation(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, _ = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        box = build_editor_toolbox("visual")
        added = box.call(
            "add_text",
            {"content": "STEP 01", "start_ms": 0, "end_ms": 3000},
            ctx,
        )
        assert added["ok"], added
        item_id = added["data"]["created_item_ids"][0]
        rejected = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "add_effect",
                        "payload": {
                            "item_id": item_id,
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
                ]
            },
            ctx,
        )
        assert rejected["ok"] is False
        assert rejected["error"]["code"] == "EDITING_VALIDATION_FAILED"
        assert rejected["error"]["issues"]
        assert "text_style.animation" in (rejected["error"]["hint"] or "")
    finally:
        ctx.db.close()


def _text_by_id(ctx: AgentContext, item_id: str):
    for track in ctx.current_sequence().tracks:
        for item in track.items:
            if item.id == item_id:
                return item
    raise AssertionError(item_id)


def test_add_track_tool_creates_track(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, _ = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        box = build_editor_toolbox("audio")
        result = box.call(
            "add_track", {"type": "audio", "name": "A2"}, ctx
        )
        assert result["ok"] is True, result
        assert any(
            track.type == "audio" and track.name == "A2"
            for track in ctx.current_sequence().tracks
        )
    finally:
        ctx.db.close()


def test_rough_cut_defers_dialogue_when_subtitles_are_scheduled(
    sqlite_factory, storage, editing_config, project_media, analysis_run
) -> None:
    ctx, _, _, _, _ = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        ctx.summary["defer_dialogue_subtitles"] = True
        box = build_editor_toolbox("first_cut")
        subtitle = {"text": "粗剪里猜测的台词", "start_ms": 0, "end_ms": 5000}
        draft = ctx.require_draft()
        revision = draft.draft_revision
        results = (
            box.call("add_text", {"items": [subtitle]}, ctx),
            box.call(
                "execute_operations",
                {"operations": [
                    {
                        "op": "add_item",
                        "payload": {
                            "kind": "text",
                            "content": subtitle["text"],
                            "duration_ms": 5000,
                        },
                    },
                ]},
                ctx,
            ),
        )
        assert all(
            result["error"]["code"] == "AGENT_SUBTITLES_DEFERRED"
            for result in results
        )
        assert draft.draft_revision == revision

        title = box.call("add_text", {**subtitle, "text": "片头", "role": "title"}, ctx)
        assert title["ok"], title
    finally:
        ctx.db.close()


def test_add_text_creates_new_subtitle_tracks_and_accepts_aliases(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, _ = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        box = build_editor_toolbox("subtitles")
        first = box.call(
            "add_text",
            {"content": "标题", "start_ms": 0, "end_ms": 3000},
            ctx,
        )
        second = box.call(
            "add_text",
            {"text": "同时出现的字幕", "start_ms": 0, "end_ms": 3000},
            ctx,
        )
        batch = box.call(
            "add_text",
            {
                "items": [
                    {"text": "批量一", "start_ms": 5000, "end_ms": 8000},
                    {"text": "批量二", "start_ms": 5000, "end_ms": 8000},
                ]
            },
            ctx,
        )
        first_track = next(
            track
            for track in ctx.current_sequence().tracks
            if track.type == "subtitle"
        )
        explicit = box.call(
            "add_text",
            {
                "text": "显式指定已满轨道",
                "start_ms": 0,
                "end_ms": 3000,
                "track_id": first_track.id,
            },
            ctx,
        )
        assert first["ok"] is True, first
        assert second["ok"] is True, second
        assert batch["ok"] is True, batch
        assert explicit["ok"] is True, explicit
        sequence = ctx.current_sequence()
        subtitle_tracks = [
            track for track in sequence.tracks if track.type == "subtitle"
        ]
        assert len(subtitle_tracks) >= 2
        items = [
            item
            for track in subtitle_tracks
            for item in track.items
        ]
        assert sum(1 for item in items if item.timeline_start_ms == 0) == 3
        assert sum(1 for item in items if item.timeline_start_ms == 5000) == 2
        assert all(
            item.duration_ms == 3000
            for item in items
            if item.timeline_start_ms == 0
        )
    finally:
        ctx.db.close()


def test_reconcile_summary_counts_landed_beats(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, service, _, project_id, draft = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        storyboard_result = service.create_draft_storyboard_approved(
            project_id,
            draft.draft_id,
            CreateStoryboardRequest(
                name="test",
                mode="beats",
                target_duration_ms=6000,
                duration_range_ms=[4000, 8000],
                beats=[
                    BeatInput(
                        order=1,
                        purpose="one",
                        duration_target_ms=3000,
                        duration_range_ms=[2000, 4000],
                    ),
                    BeatInput(
                        order=2,
                        purpose="two",
                        duration_target_ms=3000,
                        duration_range_ms=[2000, 4000],
                    ),
                ],
                expected_revision=1,
            ),
        )
        storyboard = storyboard_result.payload["storyboard"]
        beat_id = storyboard["beats"][0]["id"]
        service.bind_draft_storyboard(
            project_id, draft.draft_id, storyboard["id"]
        )
        asset = draft.document.assets.items[0]
        service.apply_draft_operations(
            project_id,
            draft.draft_id,
            [
                TransactionOperation(
                    op="add_item",
                    payload={
                        "kind": "clip",
                        "asset_id": asset.id,
                        "source_out_ms": 3000,
                        "beat_id": beat_id,
                    },
                )
            ],
        )
        box = build_editor_toolbox()
        reconcile = box.call("reconcile_storyboard", {}, ctx)
        assert reconcile["ok"] is True, reconcile
        assert "1/2 个 beat 已落地" in reconcile["summary"]
    finally:
        ctx.db.close()


def test_stage_validation_exposes_the_real_s1_constraint_window(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    """Coverage and the per-beat cap can leave a narrow valid interval.

    Reproduces the shape of the runaway run: one final beat is capped at
    5000ms, while V1 must cover at least 90% of a 5500ms target. Only an
    out point in [4950, 5000] is accepted; 4900 looks structurally valid and
    5100 covers the target but exceeds the beat cap. The agent-facing tools
    must report both failures instead of saying "valid".
    """

    ctx, service, _, project_id, draft = _context(
        sqlite_factory,
        storage,
        editing_config,
        project_media,
        analysis_run,
    )
    try:
        storyboard_result = service.create_draft_storyboard_approved(
            project_id,
            draft.draft_id,
            CreateStoryboardRequest(
                name="窄有效区间",
                mode="beats",
                target_duration_ms=5500,
                duration_range_ms=[4000, 8000],
                beats=[
                    BeatInput(
                        order=1,
                        purpose="收尾",
                        duration_target_ms=5000,
                        duration_range_ms=[3000, 5000],
                    )
                ],
                expected_revision=1,
            ),
        )
        storyboard = storyboard_result.payload["storyboard"]
        service.bind_draft_storyboard(
            project_id, draft.draft_id, storyboard["id"]
        )
        beat_id = storyboard["beats"][0]["id"]
        asset = draft.document.assets.items[0]
        added = service.apply_draft_operations(
            project_id,
            draft.draft_id,
            [
                TransactionOperation(
                    op="add_item",
                    payload={
                        "kind": "clip",
                        "asset_id": asset.id,
                        "source_out_ms": 4900,
                        "beat_id": beat_id,
                    },
                )
            ],
        )
        item_id = added.created_items[0].id
        box = build_editor_toolbox("first_cut")

        too_short = box.call("validate_timeline", {}, ctx)
        assert too_short["ok"] is True
        assert too_short["data"]["valid"] is False
        assert too_short["data"]["stage_checked"] is True
        assert any(
            "V1 视频内容只到 4900ms" in item
            for item in too_short["data"]["issues"]
        )
        assert not any(
            "不在硬范围" in item for item in too_short["data"]["issues"]
        )
        assert "未通过" in too_short["summary"]

        gaps = box.call("analyze_timeline_gaps", {}, ctx)
        assert gaps["data"]["minimum_end_ms"] == 4950
        assert gaps["data"]["shortfall_ms"] == 50
        assert "增加约 50ms" in gaps["next_hint"]

        def update_out(value: int) -> dict:
            return box.call(
                "execute_operations",
                {
                    "operations": [
                        {
                            "op": "update_item",
                            "payload": {
                                "item_id": item_id,
                                "source_out_ms": value,
                            },
                        }
                    ]
                },
                ctx,
            )

        assert update_out(5100)["ok"] is True
        too_long = box.call("validate_timeline", {}, ctx)
        assert too_long["data"]["valid"] is False
        assert any(
            "时长 5100ms 不在硬范围 [3000, 5000] 内" in item
            for item in too_long["data"]["issues"]
        )
        reconcile = box.call("reconcile_storyboard", {}, ctx)
        assert "超出硬范围" in reconcile["summary"]
        assert "S1 硬性校验未通过" in reconcile["summary"]
        assert reconcile["data"]["issues"]

        assert update_out(4975)["ok"] is True
        valid = box.call("validate_timeline", {}, ctx)
        assert valid["data"]["issues"] == []
        assert valid["data"]["valid"] is True
        assert "S1 粗剪硬性校验通过" in valid["summary"]
        assert "report_stage" in valid["next_hint"]
        reconcile = box.call("reconcile_storyboard", {}, ctx)
        assert reconcile["data"]["issues"] == []
        assert "S1 硬性校验通过" in reconcile["summary"]
    finally:
        ctx.db.close()


def _draft_text_items(ctx):
    return [
        item
        for track in ctx.current_sequence().tracks
        for item in track.items
        if item.kind == "text"
    ]


def test_add_text_absolute_position_and_read_back(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, _ = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        box = build_editor_toolbox("subtitles")
        frame = ctx.current_sequence().format
        added = box.call(
            "add_text",
            {
                "content": "顶部标题",
                "role": "title",
                "start_ms": 0,
                "duration_ms": 2000,
                "position": {"x_pct": 50, "y_pct": 15},
            },
            ctx,
        )
        assert added["ok"] is True, added
        item = _draft_text_items(ctx)[-1]
        assert item.transform.x == pytest.approx(0)
        assert item.transform.y == pytest.approx(
            0.15 * frame.height - frame.height / 2
        )

        read = box.call("read_item", {"item_id": item.id}, ctx)
        position = read["data"]["item"]["text_position_pct"]
        assert position["x_pct"] == pytest.approx(50)
        assert position["y_pct"] == pytest.approx(15)

        moved = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "update_item",
                        "payload": {
                            "item_id": item.id,
                            "position": {"x_pct": 25, "y_pct": 80},
                        },
                    }
                ]
            },
            ctx,
        )
        assert moved["ok"] is True, moved
        moved_item = _draft_text_items(ctx)[-1]
        assert moved_item.transform.x == pytest.approx(
            0.25 * frame.width - frame.width / 2
        )
        assert moved_item.transform.y == pytest.approx(
            0.80 * frame.height - frame.height / 2
        )

        conflict = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "update_item",
                        "payload": {
                            "item_id": item.id,
                            "position": {"y_pct": 10},
                            "transform": {"y": 10},
                        },
                    }
                ]
            },
            ctx,
        )
        assert conflict["ok"] is False
        assert conflict["error"]["code"] == "AGENT_OPERATION_INVALID"
    finally:
        ctx.db.close()


def test_text_role_and_creation_defaults_do_not_move_existing_item(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, _ = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        box = build_editor_toolbox("subtitles")
        frame = ctx.current_sequence().format
        added = box.call(
            "add_text",
            {
                "content": "标题",
                "role": "title",
                "start_ms": 0,
                "duration_ms": 2000,
                "position": {"x_pct": 50, "y_pct": 20},
            },
            ctx,
        )
        assert added["ok"] is True, added
        item = _draft_text_items(ctx)[-1]
        before = item.transform.model_dump()

        changed = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "update_item",
                        "payload": {"item_id": item.id, "role": "subtitle"},
                    }
                ]
            },
            ctx,
        )
        assert changed["ok"] is True, changed
        after = _draft_text_items(ctx)[-1]
        assert after.text.role == "subtitle"
        assert after.transform.model_dump() == before

        subtitle = box.call(
            "add_text",
            {
                "content": "底部字幕",
                "role": "subtitle",
                "start_ms": 2000,
                "duration_ms": 2000,
            },
            ctx,
        )
        assert subtitle["ok"] is True, subtitle
        subtitle_item = _draft_text_items(ctx)[-1]
        assert subtitle_item.transform.y == pytest.approx(
            0.32 * frame.height
        )

        title = box.call(
            "add_text",
            {
                "content": "居中标题",
                "role": "title",
                "start_ms": 4000,
                "duration_ms": 2000,
            },
            ctx,
        )
        assert title["ok"] is True, title
        title_item = _draft_text_items(ctx)[-1]
        assert title_item.transform.y == pytest.approx(0)
    finally:
        ctx.db.close()


def test_text_style_position_write_is_rejected_with_hint(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, _ = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        box = build_editor_toolbox("subtitles")
        style_id = ctx.current_document().text_styles[0].id
        rejected = box.call(
            "update_text_style",
            {
                "style_id": style_id,
                "position": {"x_pct": 10, "y_pct": 10},
            },
            ctx,
        )
        assert rejected["ok"] is False
        assert rejected["error"]["code"] == "AGENT_OPERATION_INVALID"
        assert "position" in rejected["error"]["message"]

        anchor_only = box.call(
            "update_text_style",
            {"style_id": style_id, "position": {"anchor": "left"}},
            ctx,
        )
        assert anchor_only["ok"] is True, anchor_only
    finally:
        ctx.db.close()


def test_position_on_non_text_item_is_rejected(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, _ = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        box = build_editor_toolbox()
        rejected = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "add_item",
                        "payload": {
                            "kind": "clip",
                            "asset_id": "ast_000000000000",
                            "source_out_ms": 1000,
                            "position": {"x_pct": 50, "y_pct": 50},
                        },
                    }
                ]
            },
            ctx,
        )
        assert rejected["ok"] is False
        assert rejected["error"]["code"] == "AGENT_OPERATION_INVALID"
        assert "text" in rejected["error"]["message"]
    finally:
        ctx.db.close()


def test_text_position_shifts_existing_keyframes(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, _ = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        box = build_editor_toolbox("subtitles")
        frame = ctx.current_sequence().format
        added = box.call(
            "add_text",
            {
                "content": "动画字幕",
                "role": "subtitle",
                "start_ms": 0,
                "duration_ms": 2000,
            },
            ctx,
        )
        assert added["ok"] is True, added
        item = _draft_text_items(ctx)[-1]
        animated = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "update_item",
                        "payload": {
                            "item_id": item.id,
                            "transform": {
                                "keyframes": {
                                    "y": [
                                        {"at_ms": 0, "value": 0},
                                        {"at_ms": 1000, "value": 100},
                                    ]
                                }
                            },
                        },
                    }
                ]
            },
            ctx,
        )
        assert animated["ok"] is True, animated

        moved = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "update_item",
                        "payload": {
                            "item_id": item.id,
                            "position": {"y_pct": 50},
                        },
                    }
                ]
            },
            ctx,
        )
        assert moved["ok"] is True, moved
        moved_item = _draft_text_items(ctx)[-1]
        assert moved_item.transform.y == pytest.approx(0)
        delta = 0 - 0.32 * frame.height
        assert [
            frame.value for frame in moved_item.transform.keyframes["y"]
        ] == pytest.approx([delta, delta + 100])
    finally:
        ctx.db.close()


def test_add_item_clip_normalizes_source_aliases_and_requires_out_point(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        asset = draft.document.assets.items[0]
        box = build_editor_toolbox()
        added = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "add_item",
                        "payload": {
                            "kind": "clip",
                            "asset_id": asset.id,
                            "source_start_ms": 1000,
                            "source_end_ms": 3000,
                            "timeline_start_ms": 0,
                            "link_audio": False,
                        },
                    }
                ]
            },
            ctx,
        )
        assert added["ok"] is True, added
        clip = next(
            item
            for track in ctx.current_sequence().tracks
            for item in track.items
            if item.kind == "clip"
        )
        assert clip.source.in_ms == 1000
        assert clip.source.out_ms == 3000
        assert item_timeline_duration_ms(clip) == 2000

        missing = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "add_item",
                        "payload": {
                            "kind": "clip",
                            "asset_id": asset.id,
                            "timeline_start_ms": 3000,
                            "link_audio": False,
                        },
                    }
                ]
            },
            ctx,
        )
        assert missing["ok"] is False
        assert missing["error"]["code"] == "AGENT_OPERATION_INVALID"
        assert "source_out_ms" in missing["error"]["hint"]
    finally:
        ctx.db.close()


def test_add_item_batch_with_source_aliases_lands_contiguous_clips(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        asset = draft.document.assets.items[0]
        box = build_editor_toolbox()
        result = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "add_item",
                        "payload": {
                            "kind": "clip",
                            "asset_id": asset.id,
                            "source_start_ms": 0,
                            "source_end_ms": 2000,
                            "timeline_start_ms": 0,
                            "link_audio": False,
                        },
                    },
                    {
                        "op": "add_item",
                        "payload": {
                            "kind": "clip",
                            "asset_id": asset.id,
                            "source_start_ms": 2000,
                            "source_end_ms": 4000,
                            "timeline_start_ms": 2000,
                            "link_audio": False,
                        },
                    },
                    {
                        "op": "add_item",
                        "payload": {
                            "kind": "clip",
                            "asset_id": asset.id,
                            "source_start_ms": 4000,
                            "source_end_ms": 6000,
                            "timeline_start_ms": 4000,
                            "link_audio": False,
                        },
                    },
                ]
            },
            ctx,
        )
        assert result["ok"] is True, result
        clips = sorted(
            (
                item
                for track in ctx.current_sequence().tracks
                if track.type == "video"
                for item in track.items
                if item.kind == "clip"
            ),
            key=lambda item: item.timeline_start_ms,
        )
        assert [item.timeline_start_ms for item in clips] == [0, 2000, 4000]
        assert [
            item_timeline_duration_ms(item) for item in clips
        ] == [2000, 2000, 2000]
    finally:
        ctx.db.close()


def test_probe_asset_is_rejected_in_subtitles_stage(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        ctx.stage = "subtitles"
        box = build_editor_toolbox("subtitles")
        result = box.call(
            "probe_asset",
            {"asset_id": draft.document.assets.items[0].id},
            ctx,
        )
        assert result["ok"] is False
        assert result["error"]["code"] == "AGENT_PROBE_NOT_FOR_SUBTITLES"
        assert "probe_asset" in result["error"]["message"]
        assert "add_text" in result["error"]["hint"]
    finally:
        ctx.db.close()


def test_source_range_error_reports_asset_duration(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        asset = draft.document.assets.items[0]
        box = build_editor_toolbox()
        result = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "add_item",
                        "payload": {
                            "kind": "clip",
                            "asset_id": asset.id,
                            "source_in_ms": 0,
                            "source_out_ms": 999_999,
                            "timeline_start_ms": 0,
                            "link_audio": False,
                        },
                    }
                ]
            },
            ctx,
        )
        assert result["ok"] is False
        assert result["error"]["code"] == "EDITING_SOURCE_RANGE_EXCEEDED"
        details = result["error"]["details"]
        assert details["asset_id"] == asset.id
        assert details["asset_duration_ms"] is not None
        assert details["source_out_ms"] == 999_999
        assert "asset_duration_ms" in result["error"]["hint"]
    finally:
        ctx.db.close()


def test_add_item_video_asset_to_audio_track_explains_asset_type(
    sqlite_factory,
    storage,
    editing_config,
    project_media,
    analysis_run,
) -> None:
    ctx, _, _, _, draft = _context(
        sqlite_factory, storage, editing_config, project_media, analysis_run
    )
    try:
        asset = draft.document.assets.items[0]
        assert asset.type != "audio"
        box = build_editor_toolbox("fine_cut")
        added_track = box.call(
            "add_track", {"type": "audio", "name": "BGM"}, ctx
        )
        assert added_track["ok"] is True, added_track
        audio_track = next(
            track
            for track in ctx.current_sequence().tracks
            if track.type == "audio"
        )
        result = box.call(
            "execute_operations",
            {
                "operations": [
                    {
                        "op": "add_item",
                        "payload": {
                            "kind": "clip",
                            "asset_id": asset.id,
                            "track_id": audio_track.id,
                            "source_in_ms": 0,
                            "source_out_ms": 2000,
                            "timeline_start_ms": 0,
                            "link_audio": False,
                        },
                    }
                ]
            },
            ctx,
        )
        assert result["ok"] is False
        issues = result["error"]["issues"]
        assert any(
            "只允许在视频轨添加该类片段" in issue and "音频轨" in issue
            for issue in issues
        ), issues
        hint = result["error"]["hint"]
        assert "音频素材" in hint
        assert "report_stage" in hint
    finally:
        ctx.db.close()


def test_search_library_empty_audio_hint_skips_bgm() -> None:
    class EmptyCatalog:
        def search(self, **kwargs):
            return SimpleNamespace(items=[], total=0, stale=False)

    box = build_editor_toolbox("audio")
    ctx = SimpleNamespace(
        asset_importer=SimpleNamespace(catalog=EmptyCatalog())
    )
    result = box.call("search_library", {"type": "bgm", "intent": "婚礼开场轻快背景音乐"}, ctx)
    assert result["ok"] is True, result
    assert "不要用视频素材" in result["next_hint"]
    assert "report_stage" in result["next_hint"]
