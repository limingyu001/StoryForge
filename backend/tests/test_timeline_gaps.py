from __future__ import annotations

from app.agent.read_tools import _analyze_timeline_gaps
from app.editing.gaps import analyze_gaps
from editing_helpers import make_document, make_item


class _Context:
    def __init__(self, document) -> None:
        self.document = document

    def current_document(self):
        return self.document

    def current_sequence(self):
        return self.document.sequences[0]


def test_analyze_gaps_finds_internal_and_tail() -> None:
    result = analyze_gaps(
        [(0, 3000), (4000, 8000)],
        target_ms=10_000,
        min_gap_ms=100,
    )
    assert result["has_gaps"] is True
    assert result["covered_end_ms"] == 8000
    assert result["total_gap_ms"] == 3000
    assert [
        (gap["kind"], gap["start_ms"], gap["end_ms"])
        for gap in result["gaps"]
    ] == [("internal", 3000, 4000), ("tail", 8000, 10_000)]
    assert result["coverage_ok"] is False


def test_analyze_gaps_merges_adjacent_and_overlapping_items() -> None:
    result = analyze_gaps(
        [(0, 2000), (2000, 4000), (3000, 5000)],
        target_ms=5000,
        min_gap_ms=100,
    )
    assert result["has_gaps"] is False
    assert result["coverage_ok"] is True
    assert result["merged_intervals"] == [{"start_ms": 0, "end_ms": 5000}]


def test_analyze_gaps_detects_lead_gap() -> None:
    result = analyze_gaps(
        [(500, 2000)],
        target_ms=2000,
        min_gap_ms=100,
    )
    assert result["gaps"][0]["kind"] == "lead"
    assert result["gaps"][0]["duration_ms"] == 500


def test_analyze_timeline_gaps_tool_reports_video_tail() -> None:
    document = make_document(
        items=[
            make_item(start_ms=0, in_ms=0, out_ms=3000),
            make_item(start_ms=4000, in_ms=4000, out_ms=8000),
        ]
    )
    result = _analyze_timeline_gaps(
        _Context(document),
        {"target_duration_ms": 10_000},
    )
    assert result["ok"] is True
    assert result["data"]["video_coverage_ok"] is False
    assert result["data"]["tracks"]["video"]["covered_end_ms"] == 8000
    assert result["data"]["minimum_end_ms"] == 9000
    assert result["data"]["shortfall_ms"] == 1000
    assert [
        gap["kind"] for gap in result["data"]["video_gaps"]
    ] == ["internal", "tail"]


def test_tail_within_coverage_tolerance_is_not_reported_as_blocker() -> None:
    document = make_document(
        items=[make_item(start_ms=0, in_ms=0, out_ms=9000)]
    )
    result = _analyze_timeline_gaps(
        _Context(document),
        {"target_duration_ms": 10_000},
    )
    data = result["data"]
    assert data["video_coverage_ok"] is True
    assert data["tail_gap_ms"] == 1000
    assert data["shortfall_ms"] == 0
    assert data["blocking_gaps"] == []
    assert "已达到最低要求" in result["summary"]
    assert "不阻断粗剪" in result["summary"]
    assert "report_stage" in result["next_hint"]


def test_gap_tool_reports_only_shortfall_to_minimum_coverage() -> None:
    document = make_document(
        items=[make_item(start_ms=0, in_ms=0, out_ms=8000)]
    )
    result = _analyze_timeline_gaps(
        _Context(document),
        {"target_duration_ms": 10_000},
    )
    data = result["data"]
    assert data["video_coverage_ok"] is False
    assert data["tail_gap_ms"] == 2000
    assert data["shortfall_ms"] == 1000
    assert data["blocking_gaps"] == []
    assert "还差 1.0s" in result["summary"]
    assert "增加约 1000ms" in result["next_hint"]
    assert "不要把 source_out_ms 直接写成故事板目标时长" in result["next_hint"]
