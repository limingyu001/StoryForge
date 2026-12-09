from __future__ import annotations

from app.agents.director.revision_contracts import (
    ApplyPolicy,
    DetailEditInstruction,
    PlanBase,
    RevisionIntent,
)
from app.agents.editor.stub import StubEditingAgent


def _instruction() -> DetailEditInstruction:
    return DetailEditInstruction(
        instruction_id="ins_stub",
        session_id="dsn_stub",
        project_id="project_abc123def456",
        base=PlanBase(plan_job_id="job_stub", plan_revision=1, editing_revision=2),
        intent=RevisionIntent(
            raw_text="改字幕",
            summary="改字幕",
            category="subtitle",
            scope="detail",
        ),
        targets=[],
        apply=ApplyPolicy(),
        human_summary="改字幕",
    )


def test_stub_capabilities_cover_detail_categories() -> None:
    caps = StubEditingAgent().capabilities()
    assert caps.supports_dry_run is True
    assert "subtitle_text" in caps.supported_detail_categories
    assert caps.text_animations == [
        "none",
        "fade",
        "slide_up",
        "slide_down",
        "pop",
    ]
    assert "cross_dissolve" in caps.transition_types
    assert "fade" not in caps.transition_types
    assert caps.limits["speed_range"] == [0.25, 4.0]


def test_stub_detail_dry_run_preserves_shot_list() -> None:
    result = StubEditingAgent().dry_run(_instruction(), editing_revision=2)
    assert result.shot_list_changed is False
    assert result.warnings


def test_stub_apply_is_explicitly_unsupported() -> None:
    report = StubEditingAgent().apply(_instruction(), editing_revision=2)
    assert report.status == "unsupported"
    assert report.new_revision == 2
    assert report.warnings