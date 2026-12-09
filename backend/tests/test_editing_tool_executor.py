from __future__ import annotations

from app.agents.editor.tools import default_registry
from app.agents.editor.tools.executor import ToolExecutor
from app.models.project import Project
from editing_agent_helpers import make_director_plan


class FakeRenderService:
    def preview_cover(
        self, project_id, document, time_ms, *, width=None, height=None
    ):
        return b"\x89PNG\r\n\x1a\nfake-image"

    def start(self, project_id, document, **kwargs):
        return {
            "job_id": "rnd_000000000001",
            "status": "queued",
            "progress": 0.0,
            "revision": kwargs.get("revision", 1),
            "width": kwargs.get("width") or 1920,
            "height": kwargs.get("height") or 1080,
            "fps": kwargs.get("fps") or 30,
            "quality": kwargs.get("quality", "draft"),
            "duration_ms": 9000,
            "start_ms": kwargs.get("start_ms") or 0,
            "end_ms": kwargs.get("end_ms") or 9000,
        }

    def get_job(self, project_id, job_id):
        return {
            "job_id": job_id,
            "status": "completed",
            "progress": 1.0,
            "output": "output.mp4",
        }


def _executor(db, project, service, render_service=None):
    return ToolExecutor(
        db=db,
        project=project,
        editing_service=service,
        render_service=render_service,
        session_id="dsn_tool_test",
    )


def _brief(executor):
    result = executor.execute("get_project_brief", {})
    assert result["ok"] is True, result
    return result["result"]


def test_registry_and_validation_errors(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    names = {spec.name for spec in default_registry.list_specs()}
    assert {
        "get_project_brief",
        "read_timeline",
        "read_item",
        "list_capabilities",
        "resolve_plan",
        "assemble_first_cut",
        "validate_edit",
        "render",
        "edit_items",
        "edit_text",
        "mix_audio",
        "apply_detail_instruction",
        "list_text_styles",
        "list_transcripts",
    } <= names

    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)

        unknown = executor.execute("does_not_exist", {})
        assert unknown["ok"] is False
        assert unknown["error"]["code"] == "TOOL_NOT_FOUND"

        invalid = executor.execute("read_item", {})
        assert invalid["ok"] is False
        assert invalid["error"]["code"] == "INVALID_ARGUMENTS"


def test_context_tools_are_compact(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)

        brief = _brief(executor)
        assert brief["project_id"] == project_id
        assert "items" not in brief
        assert len(brief["tracks"]) == 3

        timeline = executor.execute("read_timeline", {"page_size": 10})
        assert timeline["ok"] is True, timeline
        assert timeline["result"]["total"] == 0

        caps = executor.execute("list_capabilities", {})
        assert caps["ok"] is True, caps
        transition_types = {
            item["type"] for item in caps["result"]["transitions"]
        }
        assert "fade" not in transition_types
        assert "pop" in caps["result"]["text_animations"]

        styles = executor.execute("list_text_styles", {})
        assert styles["ok"] is True, styles
        assert styles["result"]["styles"]

        transcripts = executor.execute("list_transcripts", {})
        assert transcripts["ok"] is True, transcripts
        assert transcripts["result"]["transcripts"] == []


def test_first_cut_tool_dry_run_and_apply(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    plan = make_director_plan(project_id, media_id).model_dump(mode="json")

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(
            db, project, editing_service, render_service=FakeRenderService()
        )
        revision = _brief(executor)["sequence"]["revision"]

        resolved = executor.execute("resolve_plan", {"plan": plan})
        assert resolved["ok"] is True, resolved
        assert len(resolved["result"]["shots"]) == 3
        assert resolved["result"]["shots"][1]["transition_type"] == "cross_dissolve"

        dry = executor.execute(
            "assemble_first_cut",
            {
                "plan": plan,
                "dry_run": True,
                "expected_revision": revision,
            },
        )
        assert dry["ok"] is True, dry
        assert dry["result"]["status"] == "dry_run"
        assert dry["result"]["valid"] is True
        assert _brief(executor)["sequence"]["revision"] == revision

        applied = executor.execute(
            "assemble_first_cut",
            {
                "plan": plan,
                "expected_revision": revision,
                "idempotency_key": "tool-first-cut-1",
            },
        )
        assert applied["ok"] is True, applied
        assert applied["result"]["status"] == "applied"
        assert applied["result"]["revision"] == revision + 1
        assert len(applied["result"]["created_item_ids"]) == 9
        assert applied["result"]["shot_map"]["shk_a1"]["clip_item_ids"]

        timeline = executor.execute(
            "read_timeline", {"page_size": 100}
        )
        assert timeline["ok"] is True, timeline
        assert timeline["result"]["total"] == 9

        first_item = timeline["result"]["tracks"][0]["items"][0]
        detail = executor.execute("read_item", {"item_id": first_item["id"]})
        assert detail["ok"] is True, detail
        assert detail["result"]["shot_key"] == "shk_a1"

        validated = executor.execute(
            "validate_edit",
            {
                "expected_duration_ms": 9000,
                "require_binding": True,
            },
        )
        assert validated["ok"] is True, validated
        assert validated["result"]["valid"] is True
        assert validated["result"]["binding"]["bound_shots"] == 3

        preview = executor.execute(
            "render",
            {"action": "preview_frame", "time_ms": 1000, "width": 640, "height": 360},
        )
        assert preview["ok"] is True, preview
        assert preview["result"]["image_base64"]

        status = executor.execute(
            "render",
            {"action": "status", "job_id": "rnd_000000000001"},
        )
        assert status["ok"] is True, status
        assert status["result"]["status"] == "completed"

    # Agent writes must be marked as agent, not user.
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
        created = [
            item for track in document.sequences[0].tracks for item in track.items
        ]
        assert created
        assert all(item.provenance.created_by == "agent" for item in created)