from __future__ import annotations

import shutil
import wave
from pathlib import Path

import numpy as np
import pytest

from app.editing.audio_controls import slice_envelope, split_fades
from app.editing.schema import AudioEnvelopePoint
from app.rendering.audio_envelope import (
    audio_gain_factor,
    envelope_factor,
    envelope_factor_array,
    fade_factor,
)
from app.rendering.audio_mix import render_audio_mix
from editing_helpers import make_asset, make_document, make_item

ffmpeg_required = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg is required for audio render tests",
)


# --- Formulas -------------------------------------------------------------


def test_fade_factor_edges() -> None:
    assert fade_factor(-100, 2000, 500, 500) == 0
    assert fade_factor(0, 2000, 500, 500) == 0
    assert fade_factor(250, 2000, 500, 500) == pytest.approx(0.5)
    assert fade_factor(500, 2000, 500, 500) == pytest.approx(1)
    assert fade_factor(1000, 2000, 500, 500) == pytest.approx(1)
    assert fade_factor(1750, 2000, 500, 500) == pytest.approx(0.5)
    assert fade_factor(2000, 2000, 500, 500) == 0
    assert fade_factor(2500, 2000, 500, 500) == 0


def test_fade_factor_disabled() -> None:
    assert fade_factor(-50, 2000, 0, 0) == 1
    assert fade_factor(2500, 2000, 0, 0) == 1


def test_envelope_interpolates_db_then_linear() -> None:
    points = [
        AudioEnvelopePoint(at_ms=0, gain_db=0),
        AudioEnvelopePoint(at_ms=1000, gain_db=-12),
    ]
    assert envelope_factor(-10, points) == pytest.approx(1)
    assert envelope_factor(0, points) == pytest.approx(1)
    assert envelope_factor(500, points) == pytest.approx(10 ** (-6 / 20))
    assert envelope_factor(1000, points) == pytest.approx(10 ** (-12 / 20))
    assert envelope_factor(5000, points) == pytest.approx(10 ** (-12 / 20))
    assert envelope_factor(500, None) == 1


def test_envelope_multi_point_easing() -> None:
    points = [
        AudioEnvelopePoint(at_ms=0, gain_db=0, easing="ease_in"),
        AudioEnvelopePoint(at_ms=1000, gain_db=-12),
        AudioEnvelopePoint(at_ms=2000, gain_db=-6),
    ]
    # ease_in at half progress is 0.125, so the dB value is -1.5.
    assert envelope_factor(500, points) == pytest.approx(10 ** (-1.5 / 20))
    # Linear segment from -12 dB to -6 dB at half progress => -9 dB.
    assert envelope_factor(1500, points) == pytest.approx(10 ** (-9 / 20))


def test_envelope_array_matches_scalar_for_sorted_and_unsorted_times() -> None:
    points = [
        AudioEnvelopePoint(at_ms=0, gain_db=0),
        AudioEnvelopePoint(at_ms=1000, gain_db=-12, easing="ease_in"),
        AudioEnvelopePoint(at_ms=2500, gain_db=-4, easing="ease_out"),
        AudioEnvelopePoint(at_ms=4000, gain_db=-60),
    ]
    sorted_times = np.linspace(-500, 4500, 801)
    expected = np.array(
        [envelope_factor(float(value), points) for value in sorted_times]
    )
    assert np.allclose(envelope_factor_array(sorted_times, points), expected)

    unsorted_times = sorted_times.copy()
    rng = np.random.default_rng(7)
    rng.shuffle(unsorted_times)
    expected_unsorted = np.array(
        [envelope_factor(float(value), points) for value in unsorted_times]
    )
    assert np.allclose(
        envelope_factor_array(unsorted_times, points), expected_unsorted
    )


def test_audio_gain_factor_combines_fade_and_envelope() -> None:
    item = make_item(start_ms=1000, in_ms=0, out_ms=2000)
    item.fade_in_ms = 1000
    item.fade_out_ms = 0
    item.audio_envelope = [
        AudioEnvelopePoint(at_ms=0, gain_db=0),
        AudioEnvelopePoint(at_ms=2000, gain_db=-6),
    ]
    local_ms = 500
    expected = 0.5 * 10 ** (-1.5 / 20)
    assert audio_gain_factor(item, local_ms) == pytest.approx(expected)


def test_slice_envelope_preserves_boundary_value() -> None:
    points = [
        AudioEnvelopePoint(at_ms=0, gain_db=0),
        AudioEnvelopePoint(at_ms=2000, gain_db=-12),
    ]
    left, right = slice_envelope(
        points,
        split_ms=1000,
        left_duration_ms=1000,
        right_duration_ms=1000,
        original_duration_ms=2000,
    )
    assert left is not None and right is not None
    assert left[-1].at_ms == 1000
    assert left[-1].gain_db == pytest.approx(-6)
    assert right[0].at_ms == 0
    assert right[0].gain_db == pytest.approx(-6)
    assert right[-1].at_ms == 1000
    assert right[-1].gain_db == pytest.approx(-12)


def test_split_fades_keeps_edges_on_their_halves() -> None:
    left, right = split_fades(
        500,
        700,
        left_duration_ms=1000,
        right_duration_ms=1000,
    )
    assert left == (500, 0)
    assert right == (0, 700)


# --- API validation -------------------------------------------------------


def _get_document(client, project_id: str) -> dict:
    response = client.get(f"/api/projects/{project_id}/editing")
    assert response.status_code == 200
    return response.json()


def _audio_item(sequence: dict) -> dict:
    return next(
        item
        for track in sequence["tracks"]
        if track["type"] == "audio"
        for item in track["items"]
    )


def _video_item(sequence: dict) -> dict:
    return next(
        item
        for track in sequence["tracks"]
        if track["type"] == "video"
        for item in track["items"]
    )


def test_audio_fade_and_envelope_roundtrip(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    document = _get_document(api_client, project_id)
    asset_id = document["assets"][0]["id"]
    sequence_id = document["sequences"][0]["id"]
    base = (
        f"/api/projects/{project_id}/editing/sequences/{sequence_id}/items"
    )

    added = api_client.post(
        base,
        json={
            "asset_id": asset_id,
            "source_out_ms": 4000,
            "link_audio": True,
            "expected_revision": document["revision"],
        },
    )
    assert added.status_code == 201
    sequence = added.json()["sequence"]
    audio = _audio_item(sequence)

    faded = api_client.patch(
        f"{base}/{audio['id']}",
        json={
            "fade_in_ms": 500,
            "fade_out_ms": 500,
            "expected_revision": sequence["revision"],
        },
    )
    assert faded.status_code == 200, faded.text
    updated = faded.json()["updated_items"][0]
    assert updated["fade_in_ms"] == 500
    assert updated["fade_out_ms"] == 500
    assert updated["audio_envelope"] is None
    sequence = faded.json()["sequence"]

    enveloped = api_client.patch(
        f"{base}/{audio['id']}",
        json={
            "audio_envelope": [
                {"at_ms": 0, "gain_db": 0, "easing": "linear"},
                {"at_ms": 1000, "gain_db": -12, "easing": "linear"},
                {"at_ms": 3000, "gain_db": -3, "easing": "ease_out"},
            ],
            "expected_revision": sequence["revision"],
        },
    )
    assert enveloped.status_code == 200, enveloped.text
    updated = enveloped.json()["updated_items"][0]
    assert [point["at_ms"] for point in updated["audio_envelope"]] == [
        0,
        1000,
        3000,
    ]
    assert updated["audio_envelope"][1]["gain_db"] == -12
    sequence = enveloped.json()["sequence"]

    cleared = api_client.patch(
        f"{base}/{audio['id']}",
        json={
            "audio_envelope": None,
            "expected_revision": sequence["revision"],
        },
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["updated_items"][0]["audio_envelope"] is None


def test_split_slices_audio_controls(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    document = _get_document(api_client, project_id)
    asset_id = document["assets"][0]["id"]
    sequence_id = document["sequences"][0]["id"]
    base = (
        f"/api/projects/{project_id}/editing/sequences/{sequence_id}/items"
    )
    added = api_client.post(
        base,
        json={
            "asset_id": asset_id,
            "source_out_ms": 4000,
            "link_audio": True,
            "expected_revision": document["revision"],
        },
    )
    assert added.status_code == 201
    sequence = added.json()["sequence"]
    audio = _audio_item(sequence)

    configured = api_client.patch(
        f"{base}/{audio['id']}",
        json={
            "fade_in_ms": 500,
            "fade_out_ms": 700,
            "audio_envelope": [
                {"at_ms": 0, "gain_db": 0},
                {"at_ms": 4000, "gain_db": -12},
            ],
            "expected_revision": sequence["revision"],
        },
    )
    assert configured.status_code == 200, configured.text
    revision = configured.json()["sequence"]["revision"]

    split = api_client.post(
        f"{base}/{audio['id']}/split",
        json={"at_ms": 2000, "expected_revision": revision},
    )
    assert split.status_code == 200, split.text
    sequence = split.json()["sequence"]
    audio_items = sorted(
        (
            item
            for track in sequence["tracks"]
            if track["type"] == "audio"
            for item in track["items"]
        ),
        key=lambda item: item["timeline_start_ms"],
    )
    assert len(audio_items) == 2
    left, right = audio_items
    assert left["id"] == audio["id"]
    assert left["fade_in_ms"] == 500
    assert left["fade_out_ms"] == 0
    assert right["fade_in_ms"] == 0
    assert right["fade_out_ms"] == 700

    assert left["audio_envelope"][-1]["at_ms"] == 2000
    assert left["audio_envelope"][-1]["gain_db"] == pytest.approx(-6)
    assert right["audio_envelope"][0]["at_ms"] == 0
    assert right["audio_envelope"][0]["gain_db"] == pytest.approx(-6)
    assert right["audio_envelope"][-1]["at_ms"] == 2000
    assert right["audio_envelope"][-1]["gain_db"] == pytest.approx(-12)


def test_trim_clamps_existing_audio_controls(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    document = _get_document(api_client, project_id)
    asset_id = document["assets"][0]["id"]
    sequence_id = document["sequences"][0]["id"]
    base = (
        f"/api/projects/{project_id}/editing/sequences/{sequence_id}/items"
    )
    added = api_client.post(
        base,
        json={
            "asset_id": asset_id,
            "source_out_ms": 4000,
            "link_audio": True,
            "expected_revision": document["revision"],
        },
    )
    assert added.status_code == 201
    sequence = added.json()["sequence"]
    audio = _audio_item(sequence)
    configured = api_client.patch(
        f"{base}/{audio['id']}",
        json={
            "fade_in_ms": 3000,
            "audio_envelope": [
                {"at_ms": 0, "gain_db": 0},
                {"at_ms": 4000, "gain_db": -12},
            ],
            "expected_revision": sequence["revision"],
        },
    )
    assert configured.status_code == 200, configured.text
    revision = configured.json()["sequence"]["revision"]

    trimmed = api_client.patch(
        f"{base}/{audio['id']}",
        json={"source_out_ms": 2000, "expected_revision": revision},
    )
    assert trimmed.status_code == 200, trimmed.text
    updated = trimmed.json()["updated_items"][0]
    assert updated["duration_ms"] == 2000
    assert updated["fade_in_ms"] == 2000
    points = updated["audio_envelope"]
    assert [point["at_ms"] for point in points] == [0, 2000]
    assert points[-1]["gain_db"] == pytest.approx(-6)


def test_undo_reverts_audio_envelope_in_one_step(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    document = _get_document(api_client, project_id)
    asset_id = document["assets"][0]["id"]
    sequence_id = document["sequences"][0]["id"]
    base = (
        f"/api/projects/{project_id}/editing/sequences/{sequence_id}/items"
    )
    added = api_client.post(
        base,
        json={
            "asset_id": asset_id,
            "source_out_ms": 4000,
            "link_audio": True,
            "expected_revision": document["revision"],
        },
    )
    assert added.status_code == 201
    sequence = added.json()["sequence"]
    audio = _audio_item(sequence)

    configured = api_client.patch(
        f"{base}/{audio['id']}",
        json={
            "fade_in_ms": 500,
            "audio_envelope": [
                {"at_ms": 0, "gain_db": 0},
                {"at_ms": 1000, "gain_db": -12},
            ],
            "expected_revision": sequence["revision"],
        },
    )
    assert configured.status_code == 200, configured.text

    undone = api_client.post(f"/api/projects/{project_id}/editing/undo")
    assert undone.status_code == 200, undone.text
    payload = undone.json()
    sequence = payload.get("sequence") or payload["sequences"][0]
    restored = _audio_item(sequence)
    assert restored["fade_in_ms"] == 0
    assert restored["fade_out_ms"] == 0
    assert restored["audio_envelope"] is None


def test_audio_controls_reject_invalid_payloads(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    document = _get_document(api_client, project_id)
    asset_id = document["assets"][0]["id"]
    sequence_id = document["sequences"][0]["id"]
    base = (
        f"/api/projects/{project_id}/editing/sequences/{sequence_id}/items"
    )
    added = api_client.post(
        base,
        json={
            "asset_id": asset_id,
            "source_out_ms": 4000,
            "link_audio": True,
            "expected_revision": document["revision"],
        },
    )
    assert added.status_code == 201
    sequence = added.json()["sequence"]
    audio = _audio_item(sequence)
    video = _video_item(sequence)
    revision = sequence["revision"]

    too_long = api_client.patch(
        f"{base}/{audio['id']}",
        json={
            "fade_in_ms": 3000,
            "fade_out_ms": 2000,
            "expected_revision": revision,
        },
    )
    assert too_long.status_code == 422
    assert "fade_in_ms" in too_long.text

    one_point = api_client.patch(
        f"{base}/{audio['id']}",
        json={
            "audio_envelope": [{"at_ms": 0, "gain_db": 0}],
            "expected_revision": revision,
        },
    )
    assert one_point.status_code == 422
    assert "audio_envelope" in one_point.text

    unordered = api_client.patch(
        f"{base}/{audio['id']}",
        json={
            "audio_envelope": [
                {"at_ms": 1000, "gain_db": 0},
                {"at_ms": 500, "gain_db": -6},
            ],
            "expected_revision": revision,
        },
    )
    assert unordered.status_code == 422
    assert "audio_envelope" in unordered.text

    positive_gain = api_client.patch(
        f"{base}/{audio['id']}",
        json={
            "audio_envelope": [
                {"at_ms": 0, "gain_db": 0},
                {"at_ms": 1000, "gain_db": 1},
            ],
            "expected_revision": revision,
        },
    )
    assert positive_gain.status_code == 422

    on_video = api_client.patch(
        f"{base}/{video['id']}",
        json={"fade_in_ms": 100, "expected_revision": revision},
    )
    assert on_video.status_code == 422
    assert "音频轨" in on_video.text

    # Failed requests must not bump the revision or persist anything.
    after = _get_document(api_client, project_id)
    assert after["revision"] == revision
    audio_after = _audio_item(after["sequences"][0])
    assert audio_after["fade_in_ms"] == 0
    assert audio_after["audio_envelope"] is None


# --- Render ---------------------------------------------------------------


def _write_sine(path: Path, *, seconds: float = 2.0, sample_rate: int = 48000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = int(seconds * sample_rate)
    times = np.arange(count, dtype=np.float64) / sample_rate
    mono = (0.5 * np.sin(2 * np.pi * 440 * times)).astype(np.float32)
    stereo = np.stack([mono, mono], axis=1)
    pcm = (stereo * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm.tobytes())


def _read_wave(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as handle:
        frames = handle.readframes(handle.getnframes())
        rate = handle.getframerate()
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32767.0
    samples = samples.reshape(-1, 2).mean(axis=1)
    return samples, rate


def _rms(samples: np.ndarray, rate: int, center_s: float, half_s: float = 0.01) -> float:
    start = max(0, int((center_s - half_s) * rate))
    end = min(samples.shape[0], int((center_s + half_s) * rate))
    window = samples[start:end]
    return float(np.sqrt(np.mean(window * window)))


@ffmpeg_required
def test_render_audio_applies_fade(tmp_path, storage, editing_config) -> None:
    project_id = "project_" + "d" * 12
    storage.create_project_structure(project_id)
    _write_sine(storage.project_dir(project_id) / "source" / "audio.wav")

    asset = make_asset(
        asset_id="ast_" + "1" * 12,
        media_id="media_" + "b" * 12,
        name="audio.wav",
        relative_path="source/audio.wav",
        duration_ms=2000,
    )
    item = make_item(start_ms=0, in_ms=0, out_ms=2000)
    item.fade_in_ms = 500
    item.fade_out_ms = 500
    document = make_document(assets=[asset], items=[])
    sequence = document.sequences[0]
    sequence.tracks[0].items = []
    audio_track = next(track for track in sequence.tracks if track.type == "audio")
    audio_track.items = [item]

    output = tmp_path / "audio.wav"
    progress_events: list[tuple[float, str]] = []
    assert (
        render_audio_mix(
            document,
            project_id=project_id,
            storage=storage,
            config=editing_config,
            output_path=output,
            duration_ms=2000,
            on_progress=lambda value, message: progress_events.append(
                (value, message)
            ),
        )
        is True
    )
    assert progress_events and progress_events[0][0] == 0.0
    assert progress_events[-1][0] == pytest.approx(1.0)
    assert all(
        earlier[0] <= later[0]
        for earlier, later in zip(progress_events, progress_events[1:])
    )

    samples, rate = _read_wave(output)
    assert rate == 48000
    middle = _rms(samples, rate, 1.0)
    first = _rms(samples, rate, 0.1)
    last = _rms(samples, rate, 1.9)
    assert middle > 0.1
    assert 0.12 < first / middle < 0.3
    assert 0.12 < last / middle < 0.3