from __future__ import annotations

from app.editing.schema import TextItem, TextItemText
from app.editing.speech import collect_speech_intervals
from editing_helpers import NOW, make_document


def _text_item(item_id: str, start_ms: int, duration_ms: int, *, enabled: bool = True) -> TextItem:
    return TextItem(
        id=item_id,
        kind="text",
        timeline_start_ms=start_ms,
        duration_ms=duration_ms,
        enabled=enabled,
        text=TextItemText(content="对白"),
        created_at=NOW,
        updated_at=NOW,
    )


def _subtitle_track(document):
    sequence = document.sequences[0]
    return sequence, next(track for track in sequence.tracks if track.type == "subtitle")


def test_speech_intervals_merge_overlapping_and_adjacent() -> None:
    document = make_document()
    sequence, track = _subtitle_track(document)
    track.items = [
        _text_item("itm_000000000001", 1000, 2000),
        _text_item("itm_000000000002", 2800, 1200),
        _text_item("itm_000000000003", 4000, 1000),
        _text_item("itm_000000000004", 7000, 1000),
    ]

    intervals, warnings = collect_speech_intervals(sequence)

    assert intervals == [(1000, 5000), (7000, 8000)]
    assert warnings == []


def test_speech_intervals_skip_disabled_items_and_hidden_tracks() -> None:
    document = make_document()
    sequence, track = _subtitle_track(document)
    track.items = [
        _text_item("itm_000000000001", 0, 1000),
        _text_item("itm_000000000002", 1000, 1000, enabled=False),
    ]

    intervals, warnings = collect_speech_intervals(sequence)
    assert intervals == [(0, 1000)]
    assert warnings == []

    track.state.hidden = True
    intervals, warnings = collect_speech_intervals(sequence)
    assert intervals == []
    assert warnings == ["没有可用的字幕或转录句段，无法生成对白区间"]


def test_speech_intervals_empty_document_warns() -> None:
    document = make_document()
    intervals, warnings = collect_speech_intervals(document.sequences[0])
    assert intervals == []
    assert warnings


def _add_text(client, project_id: str, sequence_id: str, *, start_ms: int, duration_ms: int, revision: int) -> dict:
    response = client.post(
        f"/api/projects/{project_id}/editing/sequences/{sequence_id}/items",
        json={
            "kind": "text",
            "content": "对白",
            "timeline_start_ms": start_ms,
            "duration_ms": duration_ms,
            "expected_revision": revision,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_speech_intervals_api(api_client, project_media, analysis_run) -> None:
    project_id, _ = project_media
    document = api_client.get(f"/api/projects/{project_id}/editing").json()
    sequence_id = document["sequences"][0]["id"]
    url = (
        f"/api/projects/{project_id}/editing/sequences/{sequence_id}"
        "/speech-intervals"
    )

    empty = api_client.get(url)
    assert empty.status_code == 200
    assert empty.json()["source"] == "subtitle"
    assert empty.json()["intervals"] == []
    assert empty.json()["warnings"]

    first = _add_text(
        api_client,
        project_id,
        sequence_id,
        start_ms=1000,
        duration_ms=2000,
        revision=document["revision"],
    )
    second = _add_text(
        api_client,
        project_id,
        sequence_id,
        start_ms=2500,
        duration_ms=1500,
        revision=first["revision"],
    )

    response = api_client.get(url)
    assert response.status_code == 200
    payload = response.json()
    assert payload["intervals"] == [{"start_ms": 1000, "end_ms": 4000}]
    assert payload["warnings"] == []

    sequence = second["sequence"]
    revision = sequence["revision"]
    # Overlapping subtitles may auto-create another subtitle track; hide every
    # subtitle track to exercise the "no visible subtitles" path.
    for subtitle_track in [
        track for track in sequence["tracks"] if track["type"] == "subtitle"
    ]:
        hidden = api_client.patch(
            f"/api/projects/{project_id}/editing/sequences/{sequence_id}/tracks/"
            f"{subtitle_track['id']}",
            json={
                "state": {
                    "locked": False,
                    "muted": False,
                    "solo": False,
                    "hidden": True,
                },
                "expected_revision": revision,
            },
        )
        assert hidden.status_code == 200, hidden.text
        revision = hidden.json()["revision"]

    hidden_payload = api_client.get(url).json()
    assert hidden_payload["intervals"] == []
    assert hidden_payload["warnings"]