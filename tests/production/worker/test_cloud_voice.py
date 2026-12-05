"""cloud_voice.json: a Vibi.pro voice for the dubbing, never a reason to fail the job (#632); the saved key that covers
the whole dubbing reads it (Issue #1146)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest import mock

from engine.dubflow.tts import vibi
from engine.dubflow.worker import production_job

SETTINGS = {"provider": "elevenlabs", "voice_id": "VR6AewLTigWG4xSOukaG", "voice_name": "Arnold", "model_id": "eleven_multilingual_v2",
            "language_code": "vi", "stability": 0.45, "similarity_boost": 0.78, "style": 0.15}


class FakeClient:
    balance = 500
    error: vibi.VibiError | None = None

    def __init__(self, key):
        if not key:
            raise vibi.VibiError("KEY_MISSING", "Chưa có khóa Vibi.pro")
        self.key = key

    def me(self):
        if FakeClient.error:
            raise FakeClient.error
        return {"credit_balance": FakeClient.balance}

    def models(self, provider):
        return [{"model_id": "eleven_multilingual_v2", "model_rates": {"character_cost_multiplier": 1}}]


TEXTS = ["Xin chào các bạn.", "Hôm nay mình thử nồi chiên."]


class CloudVoiceTests(unittest.TestCase):
    def setUp(self):
        FakeClient.balance, FakeClient.error = 500, None

    def run_with(self, document, key="sk_test_1234567890", dubbing=True, texts=TEXTS):
        with TemporaryDirectory() as temp:
            if document is not None:
                Path(temp, production_job.CLOUD_VOICE_FILE).write_text(json.dumps(document), encoding="utf-8")
            config = SimpleNamespace(output_dir=Path(temp), enable_dubbing=dubbing)
            warnings: list[str] = []
            env = {production_job.VIBI_KEY_ENV: key} if key else {}
            with mock.patch.dict(os.environ, env), mock.patch.object(vibi, "VibiClient", FakeClient):
                result = production_job._cloud_voice(config, warnings, texts)
                self.assertNotIn(production_job.VIBI_KEY_ENV, os.environ)  # Read once, gone from the environment.
            return result, warnings

    def test_chosen_voice_and_key_reach_the_dubbing(self):
        result, warnings = self.run_with({"schema_version": 1, "vibi": SETTINGS})
        settings, key, client = result
        self.assertEqual((settings.voice_id, settings.stability, key), ("VR6AewLTigWG4xSOukaG", 0.45, "sk_test_1234567890"))
        self.assertEqual((client.lane.service, client.lane.index), ("vibi", 0))
        self.assertEqual(warnings, [])

    def test_the_key_that_covers_the_dubbing_and_one_jobs_choice(self):
        accounts = {"sk_one": 10, "sk_two": 900}

        class Account(FakeClient):
            def me(self):
                return {"credit_balance": accounts[self.key]}
        with TemporaryDirectory() as temp:
            config = SimpleNamespace(output_dir=Path(temp), enable_dubbing=True)
            for plan, expected in ((None, 1), ({"choice": "in_order"}, 0), ({"key": 1}, 0)):
                document = {"schema_version": 1, "vibi": SETTINGS, **({"plan": plan} if plan else {})}
                Path(temp, production_job.CLOUD_VOICE_FILE).write_text(json.dumps(document), encoding="utf-8")
                warnings, notes = [], []
                with self.subTest(plan=plan), mock.patch.dict(os.environ, {production_job.VIBI_KEY_ENV: "sk_one\nsk_two"}), \
                        mock.patch.object(vibi, "VibiClient", Account):
                    _settings, _key, client = production_job._cloud_voice(config, warnings, TEXTS, notes)
                    self.assertEqual(client.lane.index, expected)
                    self.assertTrue(notes)
                    self.assertFalse(any("sk_" in note for note in notes + warnings))
            Path(temp, production_job.CLOUD_VOICE_FILE).write_text(json.dumps(
                {"schema_version": 1, "vibi": SETTINGS, "plan": {"key": 1, "extra": True}}), encoding="utf-8")
            warnings = []
            with mock.patch.dict(os.environ, {production_job.VIBI_KEY_ENV: "sk_one"}), mock.patch.object(vibi, "VibiClient", Account):
                self.assertIsNone(production_job._cloud_voice(config, warnings, TEXTS))
            self.assertIn("plan must hold only", warnings[0])

    def test_no_file_or_no_dubbing_keeps_the_built_in_voice_silently(self):
        self.assertEqual(self.run_with(None), (None, []))
        self.assertEqual(self.run_with({"schema_version": 1, "vibi": SETTINGS}, dubbing=False), (None, []))

    def test_missing_key_refused_key_empty_balance_and_bad_file_fall_back_with_a_warning(self):
        cases = [({"schema_version": 1, "vibi": SETTINGS}, "", None, "Chưa lưu khóa Vibi.pro"),
                 ({"schema_version": 1, "vibi": SETTINGS}, "sk_test_1", vibi.VibiError("KEY_INVALID", "Khóa Vibi.pro không đúng"), "không đúng"),
                 ({"schema_version": 1, "vibi": {**SETTINGS, "stability": 4}}, "sk_test_1", None, "Stability"),
                 ({"schema_version": 2}, "sk_test_1", None, "schema_version")]
        for document, key, error, expected in cases:
            with self.subTest(expected=expected):
                FakeClient.error = error
                result, warnings = self.run_with(document, key)
                self.assertIsNone(result)
                self.assertEqual(len(warnings), 1)
                self.assertTrue(warnings[0].startswith("CLOUD_VOICE_SKIPPED"))
                self.assertIn(expected, warnings[0])
        FakeClient.error, FakeClient.balance = None, 0
        result, warnings = self.run_with({"schema_version": 1, "vibi": SETTINGS})
        self.assertIsNone(result)
        self.assertIn("hết credit", warnings[0])

    def test_an_elevenlabs_voice_takes_the_elevenlabs_key_and_both_keys_leave_the_environment(self):
        from engine.dubflow.tts import elevenlabs
        document = {"schema_version": 1, "vibi": {**SETTINGS, "service": "elevenlabs"}}
        with TemporaryDirectory() as temp:
            Path(temp, production_job.CLOUD_VOICE_FILE).write_text(json.dumps(document), encoding="utf-8")
            config = SimpleNamespace(output_dir=Path(temp), enable_dubbing=True)
            env = {production_job.VIBI_KEY_ENV: "sk_vibi_1234567890", production_job.ELEVENLABS_KEY_ENV: "sk_eleven_1234567890"}
            warnings: list[str] = []
            with mock.patch.dict(os.environ, env), mock.patch.object(elevenlabs, "ElevenLabsClient", FakeClient), \
                    mock.patch.object(vibi, "VibiClient", FakeClient):
                settings, key, client = production_job._cloud_voice(config, warnings, TEXTS)
                self.assertNotIn(production_job.VIBI_KEY_ENV, os.environ)
                self.assertNotIn(production_job.ELEVENLABS_KEY_ENV, os.environ)
            self.assertEqual((settings.service, key, warnings), ("elevenlabs", "sk_eleven_1234567890", []))
            self.assertEqual([lane.service for lane in client.lanes], ["elevenlabs", "vibi"])
            FakeClient.balance = 0
            with mock.patch.dict(os.environ, env), mock.patch.object(elevenlabs, "ElevenLabsClient", FakeClient), \
                    mock.patch.object(vibi, "VibiClient", FakeClient):
                self.assertIsNone(production_job._cloud_voice(config, warnings, TEXTS))
            self.assertIn("ElevenLabs (khóa duy nhất): hết credit", warnings[0])


if __name__ == "__main__":
    unittest.main()
