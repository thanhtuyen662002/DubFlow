"""A cloud voice for Bán hàng, Tổng hợp and Gói đăng bài (Issue #1147, ADR-0066): the host's settings file and keys are
read once, the keys leave the environment, and a voice no key can read leaves the job on VieNeu with the reason."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_voice_plan import ELEVEN, MINIMAX, Account, Bank  # noqa: E402

from engine.dubflow.tts import cloud_narration, vibi  # noqa: E402


class Failure(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def settings_file(folder: Path, voice: dict, plan: dict | None = None) -> Path:
    path = folder / "vibi_voice.json"
    path.write_text(json.dumps({**voice, **({"plan": plan} if plan is not None else {})}), encoding="utf-8")
    return path


class LoadTests(unittest.TestCase):
    def test_no_file_reads_with_vienu_as_before_and_leaves_the_environment_alone(self):
        environ = {"DUBFLOW_VIBI_KEY": "sk_one"}
        self.assertEqual(cloud_narration.load(None, environ), (None, ""))
        self.assertEqual(environ, {"DUBFLOW_VIBI_KEY": "sk_one"})

    def test_the_keys_leave_the_environment_and_the_plan_is_read(self):
        with TemporaryDirectory() as folder:
            environ = {"DUBFLOW_VIBI_KEY": "sk_one\nsk_two", "DUBFLOW_ELEVENLABS_KEY": "sk_eleven", "OTHER": "kept"}
            cloud, note = cloud_narration.load(settings_file(Path(folder), MINIMAX, {"choice": "in_order", "key": 2}), environ)
        self.assertEqual(note, "")
        self.assertEqual(environ, {"OTHER": "kept"})
        self.assertEqual(cloud.keys, {"vibi": "sk_one\nsk_two", "elevenlabs": "sk_eleven"})
        self.assertEqual(cloud.options, {"choice": "in_order", "key": 2})
        self.assertEqual(cloud.producer, "vibi:" + cloud.settings.identity())

    def test_a_named_service_reads_the_voice_through_it(self):
        with TemporaryDirectory() as folder:
            cloud, _ = cloud_narration.load(settings_file(Path(folder), ELEVEN, {"service": "elevenlabs"}), {})
        self.assertEqual(cloud.settings.service, "elevenlabs")

    def test_a_file_that_is_not_settings_falls_back_with_the_reason_and_still_takes_the_keys(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "vibi_voice.json"
            for content in ("not json", "[]", json.dumps({**MINIMAX, "plan": {"choice": "cheapest"}})):
                path.write_text(content, encoding="utf-8")
                environ = {"DUBFLOW_VIBI_KEY": "sk_one"}
                cloud, note = cloud_narration.load(path, environ)
                self.assertIsNone(cloud)
                self.assertTrue(note.startswith("Không dùng được giọng đám mây"), note)
                self.assertTrue(note.endswith("đọc bằng giọng có sẵn trong máy."), note)
                self.assertEqual(environ, {})
            path.write_text(json.dumps(MINIMAX), encoding="utf-8")
            self.assertIsNone(cloud_narration.load(Path(folder) / "missing.json", {})[0])


class ChooseTests(unittest.TestCase):
    def choose(self, bank, keys, texts, folder, **options):
        cloud = cloud_narration.CloudVoice(vibi.VoiceSettings.from_mapping(MINIMAX), options, keys)
        return cloud.choose(texts, model_root=Path(folder), ffmpeg="ffmpeg", error=Failure, factory=bank)

    def test_the_key_that_covers_every_sentence_reads_them(self):
        bank = Bank(a=Account("vibi", "sk_a", credits=5), b=Account("vibi", "sk_b", credits=500))
        with TemporaryDirectory() as folder:
            speaker, note = self.choose(bank, {"vibi": "sk_a\nsk_b", "elevenlabs": ""}, ["Câu một.", "Câu hai."], folder)
            self.assertIsInstance(speaker, cloud_narration.Speaker)
            self.assertEqual(speaker.sample_rate, vibi.SAMPLE_RATE)
            self.assertEqual(speaker.inner.client.lane.index, 1)
        self.assertTrue(note.startswith("Giọng "), note)
        self.assertNotIn("sk_", note)

    def test_no_key_with_credits_leaves_the_job_on_vieneu_before_anything_is_read(self):
        bank = Bank(a=Account("vibi", "sk_a", credits=0), b=Account("vibi", "sk_b", refuse={"me": "KEY_INVALID"}))
        with TemporaryDirectory() as folder:
            speaker, note = self.choose(bank, {"vibi": "sk_a\nsk_b", "elevenlabs": ""}, ["Câu một."], folder)
        self.assertIsNone(speaker)
        self.assertIn("NO_CREDITS", note)
        self.assertTrue(note.endswith("đọc bằng giọng có sẵn trong máy."))
        self.assertFalse([call for call in bank.calls() if call[0] == "speak"])

    def test_no_saved_key_leaves_the_job_on_vieneu(self):
        with TemporaryDirectory() as folder:
            speaker, note = self.choose(Bank(), {"vibi": "", "elevenlabs": ""}, ["Câu một."], folder)
        self.assertIsNone(speaker)
        self.assertIn("KEY_MISSING", note)

    def test_a_refused_line_is_the_tools_own_error(self):
        class Refusing:
            sample_rate = vibi.SAMPLE_RATE

            def speak(self, text):
                raise vibi.VibiError("NO_CREDITS", "Mọi khóa đã hết credit")

            def close(self):
                pass
        speaker = cloud_narration.Speaker(Refusing(), Failure)
        with self.assertRaises(Failure) as caught:
            speaker.speak("Câu một.")
        self.assertEqual(caught.exception.message, "Mọi khóa đã hết credit")

    def test_sentences_are_split_the_way_the_tool_reads_them(self):
        self.assertEqual(cloud_narration.sentences(["A. B.", "", None, "C."], lambda text: text.split()), ["A.", "B.", "C."])


if __name__ == "__main__":
    unittest.main()
