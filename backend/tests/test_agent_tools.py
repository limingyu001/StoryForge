from __future__ import annotations

import io
import wave
from types import SimpleNamespace

from app.agent.editor_tools import (
    _normalize_operation_params,
    _normalize_transaction_operation,
    build_editor_toolbox,
)
from app.agent.store import AgentStore
from app.agent.tools import AgentContext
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
            },
        }
    )
    assert named["op"] == "add_item"
    assert named["payload"]["kind"] == "clip"
    assert named["payload"]["asset_id"] == "ast_x"
    assert "name" not in named["payload"]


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