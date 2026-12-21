import json
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from storyforge.asr import MimoASRClient, build_utterances, transcribe
from storyforge.config import load_config
from storyforge.contracts import SpeechResult, TimeSpan, Track, Utterance
from storyforge.keys import ApiKeys
from storyforge.timeline_subtitles import transcribe_timeline
from tests.test_core import ROOT


def write_wav(path: Path, duration_ms: int = 10000) -> None:
    frames = round(duration_ms * 16000 / 1000)
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(16000)
        writer.writeframes(bytes(frames * 2))


class UtteranceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config(ROOT / "config.json").speech

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="storyforge_asr_")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.audio_path = self.root / "audio.wav"
        write_wav(self.audio_path)
        self.audio = Track(self.audio_path, TimeSpan(0, 10000))

    def test_nearby_vad_ranges_merge_and_pad(self):
        utterances = build_utterances(
            self.audio,
            [TimeSpan(1000, 2000), TimeSpan(2200, 3000)],
            self.root,
            self.config,
        )
        self.assertEqual(len(utterances), 1)
        self.assertEqual(utterances[0].span, TimeSpan(1000, 3000))
        self.assertGreaterEqual(utterances[0].asr_span.start_ms, 800)
        self.assertLessEqual(utterances[0].asr_span.end_ms, 3200)
        self.assertTrue((self.root / utterances[0].file).is_file())

    def test_distant_ranges_stay_separate(self):
        utterances = build_utterances(
            self.audio,
            [TimeSpan(1000, 2000), TimeSpan(3000, 4000)],
            self.root,
            self.config,
        )
        self.assertEqual(len(utterances), 2)
        self.assertLessEqual(utterances[0].asr_span.end_ms, utterances[1].asr_span.start_ms)

    def test_timeline_cut_keeps_speech_and_asr_padding_separate(self):
        utterances = build_utterances(
            self.audio,
            [TimeSpan(1000, 3000)],
            self.root,
            self.config,
            cut_points_ms=(2000,),
        )
        self.assertEqual([item.span for item in utterances], [TimeSpan(1000, 2000), TimeSpan(2000, 3000)])
        self.assertEqual(utterances[0].asr_span.end_ms, 2000)
        self.assertEqual(utterances[1].asr_span.start_ms, 2000)

    def test_timeline_transcription_reports_invalid_language_tags_as_partial(self):
        config = load_config(ROOT / "config.json")
        ranges = [TimeSpan(1000, 2000), TimeSpan(3000, 4000)]
        recognized = SpeechResult(
            True, ranges, [
                Utterance("uttr_0001", ranges[0], "<chinese>你好", "auto", "ok"),
                Utterance("uttr_0002", ranges[1], "<chinese> <chinese>", "auto", "ok"),
            ], "", "auto", "ok", [],
        )
        with patch("storyforge.timeline_subtitles.detect_speech_silero", return_value=ranges) as vad, patch(
            "storyforge.timeline_subtitles.transcribe", return_value=recognized
        ) as asr:
            path = transcribe_timeline(self.audio_path, self.root, config, (2400,))
        self.assertEqual(vad.call_args.args[1].min_silence_ms, 96)
        self.assertEqual(asr.call_args.args[3].merge_gap_ms, 64)
        self.assertEqual(asr.call_args.kwargs["cut_points_ms"], (2400,))
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["status"], "partial")
        self.assertEqual([item["text"] for item in payload["segments"]], ["你好", ""])
        self.assertEqual(payload["segments"][1]["status"], "empty")

    def test_long_speech_is_split(self):
        path = self.root / "long.wav"
        write_wav(path, 40000)
        audio = Track(path, TimeSpan(0, 40000))
        utterances = build_utterances(
            audio,
            [TimeSpan(0, 20000), TimeSpan(20000, 40000)],
            self.root,
            self.config,
        )
        self.assertGreaterEqual(len(utterances), 2)
        self.assertTrue(all(
            utterance.span.end_ms - utterance.span.start_ms <= self.config.max_utterance_ms
            for utterance in utterances
        ))

    def test_short_ranges_are_dropped(self):
        utterances = build_utterances(
            self.audio,
            [TimeSpan(1000, 1100)],
            self.root,
            self.config,
        )
        self.assertEqual(utterances, [])


class AsrClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config(ROOT / "config.json").speech

    def test_payload_styles(self):
        # The MiMo payload shape moved into the gateway adapter; the engine
        # client no longer builds request bodies itself.
        from model_gateway.adapters.asr_mimo import build_payload

        data_uri = build_payload(
            model="mimo-v2.5-asr", audio=b"abc", language="auto", payload_style="data_uri"
        )
        audio = data_uri["messages"][0]["content"][0]["input_audio"]
        self.assertTrue(audio["data"].startswith("data:audio/wav;base64,"))
        raw = build_payload(
            model="mimo-v2.5-asr", audio=b"abc", language="auto", payload_style="raw_base64"
        )
        audio = raw["messages"][0]["content"][0]["input_audio"]
        self.assertEqual(audio["format"], "wav")
        self.assertFalse(audio["data"].startswith("data:"))

    def test_transcribe_uses_fake_client_and_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            audio_path = root / "audio.wav"
            write_wav(audio_path, 5000)
            audio = Track(audio_path, TimeSpan(0, 5000))
            calls = []

            class FakeClient:
                def __init__(self, config, key):
                    pass

                def transcribe(self, audio_bytes):
                    calls.append(audio_bytes)
                    return "你好"

            with patch("storyforge.asr.MimoASRClient", FakeClient):
                first = transcribe(
                    audio, [TimeSpan(1000, 3000)], root,
                    self.config, ApiKeys(mimo="fake"),
                )
                second = transcribe(
                    audio, [TimeSpan(1000, 3000)], root,
                    self.config, ApiKeys(mimo="fake"),
                )
            self.assertEqual(first.status, "ok")
            self.assertEqual(first.utterances[0].text, "你好")
            self.assertEqual(second.utterances[0].text, "你好")
            self.assertEqual(len(calls), 1)

    def test_missing_key_is_hard_error(self):
        # Model configuration lives in storage/model_settings.json; a missing
        # ASR key must fail the run instead of returning an "unavailable"
        # result that looks like a completed analysis.
        from model_gateway import Gateway, MockTransport, configure_gateway, reset_gateway
        from model_gateway.errors import ModelNotConfiguredError
        from model_gateway.settings_store import ModelSettingsStore

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            audio_path = root / "audio.wav"
            write_wav(audio_path, 5000)
            store = ModelSettingsStore(root / "model_settings.json")
            store.write_atomic({
                "schema_version": 1,
                "purposes": {
                    "asr": {
                        "provider": "xiaomimimo",
                        "base_url": "https://api.xiaomimimo.com/v1",
                        "api_key": "",
                        "model": "mimo-v2.5-asr",
                    }
                },
            })
            configure_gateway(
                Gateway(store, MockTransport(lambda *_: {"choices": []}), sleep=lambda *_: None)
            )
            self.addCleanup(reset_gateway)
            with self.assertRaises(ModelNotConfiguredError):
                transcribe(
                    Track(audio_path, TimeSpan(0, 5000)),
                    [TimeSpan(1000, 3000)],
                    root,
                    self.config,
                    ApiKeys(mimo=""),
                )

    def test_429_is_retried_by_the_gateway(self):
        # 429 handling now lives in model_gateway._post: one 429 followed by a
        # 200 must be retried and return the transcript.
        from model_gateway import Gateway, MockTransport, configure_gateway, reset_gateway
        from model_gateway.settings_store import ModelSettingsStore
        from model_gateway.transport import TransportResponse

        responses = [
            TransportResponse(status_code=429, text=json.dumps({}), headers={"Retry-After": "0"}),
            TransportResponse(
                status_code=200,
                text=json.dumps({"choices": [{"message": {"content": "重试成功"}}]}),
            ),
        ]
        sleeps = []
        with tempfile.TemporaryDirectory() as directory:
            store = ModelSettingsStore(Path(directory) / "model_settings.json")
            store.write_atomic({
                "schema_version": 1,
                "purposes": {
                    "asr": {
                        "provider": "xiaomimimo",
                        "base_url": "https://api.xiaomimimo.com/v1",
                        "api_key": "key",
                        "model": "mimo-v2.5-asr",
                        # gateway max_retries counts total attempts
                        "params": {"max_retries": 2},
                    }
                },
            })
            transport = MockTransport(lambda url, headers, payload: responses.pop(0))
            configure_gateway(Gateway(store, transport, sleep=sleeps.append))
            self.addCleanup(reset_gateway)
            client = MimoASRClient(self.config, "key")
            text = client.transcribe(b"abc")
        self.assertEqual(text, "重试成功")
        self.assertEqual(len(transport.calls), 2)
        self.assertTrue(sleeps)


if __name__ == "__main__":
    unittest.main()
