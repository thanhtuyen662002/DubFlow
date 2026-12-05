"""Several keys per voice service, used in turn (Issue #1042): the owner rotates Vibi.pro and ElevenLabs keys."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest import mock

from engine.dubflow.tts import elevenlabs, vibi

SETTINGS = {"service": "elevenlabs", "provider": "elevenlabs", "voice_id": "VR6AewLTigWG4xSOukaG", "voice_name": "Arnold",
            "model_id": "eleven_turbo_v2_5", "language_code": "vi"}


class FakeKey:
    """One account: its credits, and what each call does (``None`` answers; a code raises that refusal)."""

    accounts: dict[str, dict] = {}

    def __init__(self, key, **_options):
        if not key:
            raise vibi.VibiError("KEY_MISSING", "Chưa có khóa")
        self.key = key
        self.calls = []

    def _account(self):
        return FakeKey.accounts[self.key]

    def _refuse(self, name):
        code = self._account().get(name)
        if code:
            raise vibi.VibiError(code, f"refused: {code}", retryable=code == "RATE_LIMITED")

    def me(self):
        self._refuse("me")
        return {"email": f"{self.key}@example.com", "name": "", "credit_balance": self._account().get("credits")}

    def speak(self, settings, text, *, cancelled=None):
        self.calls.append(text)
        self._refuse("speak")
        return f"{self.key}:{text}".encode()

    def models(self, provider):
        self._refuse("models")
        return [{"model_id": "m"}]


class RotationTests(unittest.TestCase):
    def setUp(self):
        FakeKey.accounts = {}
        self.patch = mock.patch.object(elevenlabs, "ElevenLabsClient", FakeKey)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def test_one_key_per_line_and_a_single_key_stays_a_plain_client(self):
        self.assertEqual(vibi.split_keys(" sk_a \n\n sk_b\r\nsk_c "), ["sk_a", "sk_b", "sk_c"])
        self.assertEqual(vibi.split_keys(None), [])
        FakeKey.accounts = {"sk_a": {}, "sk_b": {}}
        self.assertIsInstance(vibi.client_for("elevenlabs", "sk_a"), FakeKey)
        rotating = vibi.client_for("elevenlabs", "sk_a\nsk_b")
        self.assertIsInstance(rotating, vibi.RotatingClient)
        self.assertEqual([client.key for client in rotating.clients], ["sk_a", "sk_b"])

    def test_a_spent_or_refused_key_hands_the_call_to_the_next_which_stays_current(self):
        FakeKey.accounts = {"sk_a": {"speak": "NO_CREDITS"}, "sk_b": {"speak": "RATE_LIMITED"}, "sk_c": {}}
        client = vibi.client_for("elevenlabs", "sk_a\nsk_b\nsk_c")
        settings = vibi.VoiceSettings.from_mapping(SETTINGS)
        self.assertEqual(client.speak(settings, "Một."), "sk_c:Một.".encode())
        self.assertEqual(client.speak(settings, "Hai."), "sk_c:Hai.".encode())
        self.assertEqual([len(each.calls) for each in client.clients], [1, 1, 2], "spent keys are not asked again")

    def test_a_refusal_every_key_would_give_is_not_rotated(self):
        FakeKey.accounts = {"sk_a": {"speak": "TEXT_TOO_LONG"}, "sk_b": {}}
        client = vibi.client_for("elevenlabs", "sk_a\nsk_b")
        with self.assertRaises(vibi.VibiError) as caught:
            client.speak(vibi.VoiceSettings.from_mapping(SETTINGS), "x")
        self.assertEqual(caught.exception.code, "TEXT_TOO_LONG")
        self.assertEqual(len(client.clients[1].calls), 0)

    def test_every_key_spent_says_so(self):
        FakeKey.accounts = {"sk_a": {"speak": "NO_CREDITS"}, "sk_b": {"speak": "KEY_INVALID"}}
        client = vibi.client_for("elevenlabs", "sk_a\nsk_b")
        with self.assertRaises(vibi.VibiError) as caught:
            client.speak(vibi.VoiceSettings.from_mapping(SETTINGS), "x")
        self.assertIn("Cả 2 khóa", caught.exception.message)

    def test_the_accounts_together_and_each_key_on_its_own(self):
        FakeKey.accounts = {"sk_a": {"credits": 0}, "sk_b": {"me": "KEY_INVALID"}, "sk_c": {"credits": 1500}}
        together = vibi.client_for("elevenlabs", "sk_a\nsk_b\nsk_c").me()
        self.assertEqual((together["credit_balance"], together["keys"], together["usable"]), (1500, 3, 2))
        FakeKey.accounts = {"sk_a": {"me": "KEY_INVALID"}, "sk_b": {"me": "NO_CREDITS"}}
        with self.assertRaises(vibi.VibiError):
            vibi.client_for("elevenlabs", "sk_a\nsk_b").me()
        FakeKey.accounts = {"sk_a": {"credits": 0}, "sk_b": {"me": "KEY_INVALID"}, "sk_c": {"credits": 1500}}
        results = vibi.handle({"action": "keys", "service": "elevenlabs"}, "sk_a\nsk_b\nsk_c")["keys"]
        self.assertEqual([(item["index"], item["ok"], item.get("credit_balance"), item.get("code")) for item in results],
                         [(0, True, 0, None), (1, False, None, "KEY_INVALID"), (2, True, 1500, None)])
        self.assertNotIn("sk_", json.dumps([{key: value for key, value in item.items() if key != "email"} for item in results]),
                         "no key in the answer")
        self.assertEqual(vibi.handle({"action": "keys", "service": "elevenlabs"}, "")["keys"], [], "no key, nothing to check")

    def test_a_dubbing_job_starts_with_any_key_that_has_credit(self):
        from engine.dubflow.worker import production_job
        FakeKey.accounts = {"sk_a": {"credits": 0}, "sk_b": {"credits": 900}}
        with TemporaryDirectory() as temp:
            Path(temp, production_job.CLOUD_VOICE_FILE).write_text(json.dumps({"schema_version": 1, "vibi": SETTINGS}), encoding="utf-8")
            config = SimpleNamespace(output_dir=Path(temp), enable_dubbing=True)
            warnings: list[str] = []
            with mock.patch.dict(os.environ, {production_job.ELEVENLABS_KEY_ENV: "sk_a\nsk_b"}):
                settings, key, client = production_job._cloud_voice(config, warnings, ["Xin chào các bạn."])
            self.assertEqual((settings.service, key, warnings), ("elevenlabs", "sk_a\nsk_b", []))
            self.assertEqual(client.lane.index, 1, "the key with credit reads first (Issue #1146)")
            FakeKey.accounts = {"sk_a": {"credits": 0}, "sk_b": {"credits": 0}}
            with mock.patch.dict(os.environ, {production_job.ELEVENLABS_KEY_ENV: "sk_a\nsk_b"}):
                self.assertIsNone(production_job._cloud_voice(config, warnings, ["Xin chào các bạn."]))
            self.assertIn("hết credit", warnings[-1])


if __name__ == "__main__":
    unittest.main()
