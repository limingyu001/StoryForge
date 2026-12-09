from __future__ import annotations

from app.agents.director.revision_contracts import (
    ApplyPolicy,
    DesiredOutcome,
    DetailEditInstruction,
    EditTarget,
    PlanBase,
    RevisionIntent,
)
from app.agents.editor.tools.executor import ToolExecutor
from app.models.media_file import MediaFile
from app.models.project import Project
from editing_agent_helpers import make_director_plan


def _executor(db, project, service):
    return ToolExecutor(
        db=db,
        project=project,
        editing_service=service,
        session_id="dsn_edit_test",
    )


def _brief(executor):
    result = executor.execute("get_project_brief", {})
    assert result["ok"] is True, result
    return result["result"]


def _sequence(executor):
    document = executor.execute("read_timeline", {"page_size": 200})
    assert document["ok"] is True, document
    return document["result"]


def _add_audio_media(storage, session_factory, project_id: str) -> str:
    media_id = "media_" + "d" * 12
    path = storage.project_dir(project_id) / "source" / "bgm.mp3"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00")
    with session_factory() as db:
        db.add(
            MediaFile(
                id=media_id,
                project_id=project_id,
                file_name="bgm.mp3",
                file_path="source/bgm.mp3",
                file_type="audio",
                file_size=path.stat().st_size,
            )
        )
        db.commit()
    return media_id


def test_edit_text_add_update_remove(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        revision = _brief(executor)["sequence"]["revision"]

        added = executor.execute(
            "edit_text",
            {
                "action": "add",
                "content": "手动字幕",
                "timeline_start_ms": 0,
                "duration_ms": 2000,
                "expected_revision": revision,
            },
        )
        assert added["ok"] is True, added
        item_id = added["result"]["created_item_ids"][0]
        revision = added["result"]["sequence_revision"]

        updated = executor.execute(
            "edit_text",
            {
                "action": "update",
                "item_id": item_id,
                "content": "改过的字幕",
                "expected_revision": revision,
            },
        )
        assert updated["ok"] is True, updated
        revision = updated["result"]["sequence_revision"]

        detail = executor.execute("read_item", {"item_id": item_id})
        assert detail["ok"] is True, detail
        assert detail["result"]["text"]["content"] == "改过的字幕"

        removed = executor.execute(
            "edit_text",
            {
                "action": "remove",
                "item_id": item_id,
                "expected_revision": revision,
            },
        )
        assert removed["ok"] is True, removed
        assert removed["result"]["deleted_item_ids"] == [item_id]


def test_edit_items_add_and_effect(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        revision = _brief(executor)["sequence"]["revision"]
        asset_id = _asset_id(executor)

        result = executor.execute(
            "edit_items",
            {
                "operations": [
                    {
                        "op": "add_item",
                        "local_id": "v1",
                        "payload": {
                            "asset_id": asset_id,
                            "source_out_ms": 3000,
                            "link_audio": False,
                        },
                    },
                    {
                        "op": "add_effect",
                        "item_id": "v1",
                        "payload": {
                            "type": "opacity",
                            "params": {
                                "opacity": {"mode": "static", "value": 0.5}
                            },
                        },
                    },
                ],
                "expected_revision": revision,
            },
        )
        assert result["ok"] is True, result
        item_id = result["result"]["created_item_ids"][0]
        detail = executor.execute("read_item", {"item_id": item_id})
        assert detail["ok"] is True, detail
        assert [effect["type"] for effect in detail["result"]["effects"]] == [
            "opacity"
        ]


def _asset_id(executor) -> str:
    document = executor.execute("read_timeline", {"page_size": 10})
    assert document["ok"] is True
    # read_timeline has no asset list; use the full project via the service.
    project = executor.project
    loaded = executor.editing_service.ensure_document(executor.db, project)
    return loaded.document.assets.items[0].id


def test_mix_audio_add_update_duck_and_disable(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    media_id = _add_audio_media(storage, sqlite_factory, project_id)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        # Force asset sync.
        brief = _brief(executor)
        loaded = editing_service.ensure_document(db, project)
        audio_asset = next(
            asset
            for asset in loaded.document.assets.items
            if asset.source.media_id == media_id
        )
        audio_track = next(
            track
            for track in loaded.document.sequences[0].tracks
            if track.type == "audio"
        )

        added = executor.execute(
            "mix_audio",
            {
                "action": "add_cue",
                "asset_id": audio_asset.id,
                "track_id": audio_track.id,
                "timeline_start_ms": 0,
                "source_out_ms": 5000,
                "gain_db": -6,
                "fade_in_ms": 200,
                "fade_out_ms": 300,
                "expected_revision": brief["sequence"]["revision"],
            },
        )
        assert added["ok"] is True, added
        item_id = added["result"]["created_item_ids"][0]
        revision = added["result"]["sequence_revision"]

        updated = executor.execute(
            "mix_audio",
            {
                "action": "update_mix",
                "item_id": item_id,
                "gain_db": -12,
                "fade_in_ms": 500,
                "expected_revision": revision,
            },
        )
        assert updated["ok"] is True, updated
        revision = updated["result"]["sequence_revision"]
        detail = executor.execute("read_item", {"item_id": item_id})
        assert detail["ok"] is True, detail
        assert detail["result"]["fade_in_ms"] == 500
        gain = next(
            effect
            for effect in detail["result"]["effects"]
            if effect["type"] == "audio_gain"
        )
        assert gain["params"]["gain_db"]["value"] == -12

        # A subtitle interval lets duck generate an envelope.
        text = executor.execute(
            "edit_text",
            {
                "action": "add",
                "content": "对白",
                "timeline_start_ms": 0,
                "duration_ms": 1000,
                "expected_revision": revision,
            },
        )
        assert text["ok"] is True, text
        revision = text["result"]["sequence_revision"]
        ducked = executor.execute(
            "mix_audio",
            {
                "action": "duck",
                "item_id": item_id,
                "duck": {"amount_db": -10, "attack_ms": 200, "release_ms": 400},
                "expected_revision": revision,
            },
        )
        assert ducked["ok"] is True, ducked
        revision = ducked["result"]["sequence_revision"]
        detail = executor.execute("read_item", {"item_id": item_id})
        assert detail["result"]["audio_envelope"]

        disabled = executor.execute(
            "mix_audio",
            {
                "action": "set_native",
                "item_id": item_id,
                "enabled": False,
                "expected_revision": revision,
            },
        )
        assert disabled["ok"] is True, disabled
        detail = executor.execute("read_item", {"item_id": item_id})
        assert detail["result"]["enabled"] is False


def _first_cut(executor, project_id: str, media_id: str):
    plan = make_director_plan(project_id, media_id)
    revision = _brief(executor)["sequence"]["revision"]
    result = executor.execute(
        "assemble_first_cut",
        {
            "plan": plan.model_dump(mode="json"),
            "expected_revision": revision,
            "idempotency_key": "edit-tool-first-cut",
        },
    )
    assert result["ok"] is True, result
    return result["result"]


def _instruction(
    project_id: str,
    *,
    category: str,
    requested: list[str],
    shot_key: str,
    content: str = "",
    examples: list[str] | None = None,
) -> dict:
    instruction = DetailEditInstruction(
        instruction_id="ins_test",
        session_id="dsn_test",
        project_id=project_id,
        base=PlanBase(plan_job_id="job_test", plan_revision=1, editing_revision=1),
        intent=RevisionIntent(
            raw_text="测试",
            summary="测试",
            category=category,
            scope="detail",
            requested_operations=requested,
        ),
        targets=[EditTarget(type="shot", shot_key=shot_key)],
        desired_outcome=DesiredOutcome(
            description="测试",
            content=content or None,
            examples=examples or [],
        ),
        apply=ApplyPolicy(),
        human_summary="测试",
    )
    return instruction.model_dump(mode="json")


def test_apply_detail_instruction_subtitle_color_and_transition(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        applied = _first_cut(executor, project_id, media_id)
        revision = applied["sequence_revision"]

        subtitle = executor.execute(
            "apply_detail_instruction",
            {
                "instruction": _instruction(
                    project_id,
                    category="subtitle",
                    requested=["update_subtitle"],
                    shot_key="shk_a1",
                    content="新字幕",
                ),
                "expected_revision": revision,
            },
        )
        assert subtitle["ok"] is True, subtitle
        assert subtitle["result"]["status"] == "applied"
        revision = subtitle["result"]["sequence_revision"]
        timeline = _sequence(executor)
        previews = [
            item["text_preview"]
            for track in timeline["tracks"]
            if track["type"] == "subtitle"
            for item in track["items"]
        ]
        assert "新字幕" in previews

        color = executor.execute(
            "apply_detail_instruction",
            {
                "instruction": _instruction(
                    project_id,
                    category="color",
                    requested=["color_grade"],
                    shot_key="shk_b2",
                    examples=["mono"],
                ),
                "expected_revision": revision,
            },
        )
        assert color["ok"] is True, color
        assert color["result"]["status"] == "applied"
        revision = color["result"]["sequence_revision"]

        transition = executor.execute(
            "apply_detail_instruction",
            {
                "instruction": _instruction(
                    project_id,
                    category="transition",
                    requested=["transition"],
                    shot_key="shk_b2",
                    examples=["wipe"],
                ),
                "expected_revision": revision,
            },
        )
        assert transition["ok"] is True, transition
        assert transition["result"]["status"] == "applied"
        stored = editing_service.ensure_document(executor.db, project).document
        assert [t.type for t in stored.sequences[0].transitions] == [
            "wipe",
            "cross_dissolve",
        ]