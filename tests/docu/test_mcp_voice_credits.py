"""Cloud voice keys for agents (Issue #1146, ADR-0066): get_voice_credits asks the open app (masked keys only), and a
dubbing job's voice_service / voice_key is checked against the profile's cloud voice before anything is queued."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu.project import DocuError
from engine.dubflow.mcp import dubbing, profiles, voices

ELEVEN = {"provider": "elevenlabs", "voice_id": "VR6AewLTigWG4xSOukaG", "voice_name": "Arnold", "model_id": "eleven_turbo_v2_5"}
MINIMAX = {"provider": "minimax", "voice_id": "English_ManWithDeepVoice", "model_id": "speech-2.8-hd"}
ANSWER = {"state": "ANSWERED", "message": "Giọng Arnold", "voice": {"name": "Arnold"}, "use": {"dubbing": True, "documentary": False},
          "key_choice": "auto", "credits": {"characters": 900, "services": {"vibi": {"keys": [{"key": 1, "masked": "…aaaa", "credit_balance": 5000}],
                                                                               "needed_credits": 1035, "covering_keys": [1]}}}}


class Clock:
    def __init__(self):
        self.time = 1_795_000_000.0

    def now(self):
        return self.time

    def sleep(self, seconds):
        self.time += seconds


class CreditsTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.data = Path(self.temp.name) / "data"
        self.inbox = self.data / "control" / "inbox"
        self.clock = Clock()

    def tearDown(self):
        self.temp.cleanup()

    def ask(self, args, on_sleep=None):
        def sleep(seconds):
            self.clock.sleep(seconds)
            if on_sleep:
                on_sleep()
        return voices.voice_credits(args, data_root=self.data, wait=5, now=self.clock.now, sleep=sleep, token=lambda: "c0ffee00")

    def answer(self, value=ANSWER):
        (self.inbox / "accepted").mkdir(parents=True, exist_ok=True)
        (self.inbox / "results").mkdir(parents=True, exist_ok=True)
        for request in self.inbox.glob("mcp-*.json"):
            request.replace(self.inbox / "accepted" / request.name)
            (self.inbox / "results" / request.name).write_text(json.dumps(value), encoding="utf-8")

    def test_the_app_answers_with_masked_keys_and_the_credits_a_job_needs(self):
        found = self.ask({"text": "x" * 900}, on_sleep=self.answer)
        self.assertEqual(found["request_state"], "ANSWERED")
        self.assertEqual(found["characters"], 900)
        self.assertEqual(found["credits"]["services"]["vibi"]["covering_keys"], [1])
        request = json.loads((self.inbox / "accepted" / f"{found['request']}.json").read_text(encoding="utf-8"))
        self.assertEqual({key: request[key] for key in ("schema_version", "kind", "characters")},
                         {"schema_version": 1, "kind": "voice_credits", "characters": 900})
        self.assertNotIn("profile", request, "no profile: the active one")

    def test_a_closed_app_returns_the_request_to_ask_again(self):
        waiting = self.ask({"characters": 10})
        self.assertEqual(waiting["request_state"], "WAITING_FOR_APP")
        self.assertEqual(self.ask({"request": waiting["request"]})["request_state"], "WAITING_FOR_APP")
        self.answer()
        self.assertEqual(self.ask({"request": waiting["request"]})["request_state"], "ANSWERED")
        (self.inbox / "results" / f"{waiting['request']}.json").write_text(json.dumps({"state": "FAILED", "message": "Không đọc được khóa"}),
                                                                         encoding="utf-8")
        self.assertEqual(self.ask({"request": waiting["request"]})["request_state"], "FAILED")
        with self.assertRaises(DocuError):
            self.ask({"request": "mcp-20261205-000000-ffffffff"})
        with self.assertRaises(DocuError):
            self.ask({"request": "../x"})

    def test_bad_counts_are_refused_and_nothing_is_left(self):
        for bad in (-1, 10_000_001, "9", 1.5):
            with self.subTest(bad=bad), self.assertRaises(DocuError):
                self.ask({"characters": bad})
        self.assertFalse(self.inbox.exists())

    def test_the_tool_is_read_only_and_never_asks_for_a_key(self):
        (tool,) = voices.TOOLS
        self.assertTrue(tool["annotations"]["readOnlyHint"])
        self.assertEqual(sorted(tool["inputSchema"]["properties"]), ["characters", "profile", "request", "text"])


class JobVoiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.data = self.root / "data"
        self.video = self.root / "clip.mp4"
        self.video.write_bytes(b"\x00")

    def tearDown(self):
        self.temp.cleanup()

    def profile(self, name, voice, dubbing_on=True, activate=True):
        return profiles.create_profile(self.data, {"name": name, "activate": activate, "set": {
            "cloud_voice": {"settings": voice, "use": {"dubbing": dubbing_on, "documentary": False}, "key_choice": "same_service"}}})

    def queue(self, **args):
        made = dubbing.queue_dubbing_job({"video": str(self.video), **args}, data_root=self.data, voices=lambda: [{"voice_id": "vi-a"}],
                                         token=lambda: "a1b2c3d4")
        return json.loads((self.data / "control" / "inbox" / f"{made['id']}.json").read_text(encoding="utf-8"))["options"]

    def test_a_job_names_its_service_and_key(self):
        self.profile("Kênh A", ELEVEN, dubbing_on=False)
        options = self.queue(voice_service="elevenlabs", voice_key=2)
        self.assertEqual((options["voice_service"], options["voice_key"]), ("elevenlabs", 2))
        self.assertEqual(self.queue(voice_service="built_in")["voice_service"], "built_in")
        self.assertEqual(self.queue()["voice_service"], None)

    def test_what_the_app_would_refuse_is_refused_first(self):
        self.profile("Kênh A", MINIMAX)
        self.profile("Kênh B", None, activate=False)
        self.profile("Kênh C", ELEVEN, dubbing_on=False, activate=False)
        cases = (({"voice_service": "elevenlabs"}, "chỉ đọc được qua Vibi.pro"), ({"voice_service": "vibi", "profile": "Kênh B"}, "chưa chọn giọng cloud"),
                 ({"voice_key": 2, "profile": "Kênh C"}, "đang tắt giọng cloud"), ({"voice_key": 11}, "từ 1 đến 10"),
                 ({"voice_service": "built_in", "voice_key": 1}, "chỉ dùng với giọng cloud"), ({"voice_service": "openai"}, "voice_service"),
                 ({"dub": False, "voice_service": "vibi"}, "chỉ dùng khi lồng tiếng"))
        for args, words in cases:
            with self.subTest(args=args), self.assertRaises(DocuError) as caught:
                self.queue(**args)
            self.assertIn(words, str(caught.exception))
        self.assertEqual(self.queue(voice_service="vibi", voice_key=1)["voice_key"], 1)

    def test_the_profile_schema_keeps_the_key_choice(self):
        setting = profiles.BY_NAME["cloud_voice"]
        self.assertEqual(setting.default["key_choice"], "auto")
        profiles.check({"settings": None, "use": {"dubbing": False, "documentary": False}, "key_choice": "in_order"}, setting.schema, "cloud_voice")
        profiles.check({"settings": None, "use": {"dubbing": False, "documentary": False}}, setting.schema, "cloud_voice")
        with self.assertRaises(DocuError):
            profiles.check({"settings": None, "use": {"dubbing": False, "documentary": False}, "key_choice": "cheapest"}, setting.schema, "cloud_voice")


if __name__ == "__main__":
    unittest.main()
