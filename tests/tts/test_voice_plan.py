"""Credit-aware cloud voice keys (Issue #1146, ADR-0066): the key that reads a whole run is chosen before any line is
paid for, and a run only changes key when the chosen one refuses a line."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.tts import vibi, voice_plan

ELEVEN = {"provider": "elevenlabs", "voice_id": "VR6AewLTigWG4xSOukaG", "voice_name": "Arnold", "model_id": "eleven_turbo_v2_5",
          "language_code": "vi", "owner_id": "ownerABC123"}
MINIMAX = {"provider": "minimax", "voice_id": "English_ManWithDeepVoice", "model_id": "speech-2.8-hd", "language_code": "English"}


class Account:
    """One saved key: its credits, its model rates and what each call does."""

    def __init__(self, service, key, credits=None, rate=None, refuse=None, refuse_after=None):
        self.service, self.key, self.credits, self.rate = service, key, credits, rate
        self.refuse = refuse or {}
        self.refuse_after = refuse_after  # speak refuses NO_CREDITS after this many lines
        self.calls: list[tuple[str, str]] = []
        self.spoken: list[tuple[str, str, str]] = []

    def _check(self, name):
        self.calls.append((name, ""))
        code = self.refuse.get(name)
        if code:
            raise vibi.VibiError(code, f"refused {code}", retryable=code in ("RATE_LIMITED", "SERVER"))

    def me(self):
        self._check("me")
        return {"email": "", "name": "", "credit_balance": self.credits}

    def models(self, provider):
        self._check("models")
        item = {"model_id": ELEVEN["model_id"] if provider == "elevenlabs" else MINIMAX["model_id"]}
        if self.rate is not None:
            item.update({"model_rates": {"character_cost_multiplier": self.rate}} if provider == "elevenlabs" else {"credit_ratio": self.rate})
        return [item]

    def speak(self, settings, text, *, cancelled=None):
        self._check("speak")
        if self.refuse_after is not None and len(self.spoken) >= self.refuse_after:
            raise vibi.VibiError("NO_CREDITS", "het credit")
        self.spoken.append((settings.service, settings.owner_id, text))
        return f"{self.key}:{text}".encode()


class Bank:
    """The factory ``plan`` builds clients with: every account by key."""

    def __init__(self, **accounts: Account):
        self.accounts = {account.key: account for account in accounts.values()}

    def __call__(self, service, key):
        account = self.accounts[key]
        assert account.service == service, (service, key)
        return account

    def calls(self):
        return [call for account in self.accounts.values() for call in account.calls]


def keys(vibi_keys=(), eleven_keys=()):
    return {"vibi": "\n".join(vibi_keys), "elevenlabs": "\n".join(eleven_keys)}


TEXTS = ["a" * 40, "b" * 60, "a" * 40, "  "]  # 100 characters to read: the repeated line once, the blank not at all


class PlanTests(unittest.TestCase):
    def settings(self, value=ELEVEN, **changes):
        return vibi.VoiceSettings.from_mapping({**value, **changes})

    def test_the_first_key_that_covers_the_whole_run_reads_it(self):
        bank = Bank(a=Account("vibi", "VK-1", credits=50, rate=1), b=Account("vibi", "VK-2", credits=500, rate=1))
        plan = voice_plan.plan(self.settings(), keys(["VK-1", "VK-2"]), TEXTS, factory=bank)
        self.assertEqual(plan.characters, 100)
        self.assertEqual(plan.needed, 115)  # 100 characters x 1 credit, 15 % spare
        self.assertTrue(plan.covered)
        self.assertEqual((plan.client.lanes[0].service, plan.client.lanes[0].index), ("vibi", 1))
        self.assertEqual(plan.summary()["key"], 2)
        joined = " ".join(plan.notes)
        self.assertIn("Vibi.pro số 1/2", joined)
        self.assertIn("không đủ", joined)
        self.assertNotIn("VK-", joined + json.dumps(plan.summary(), ensure_ascii=False))
        self.assertEqual(plan.client.speak(plan.settings, "xin chào"), "VK-2:xin chào".encode())

    def test_the_model_rate_the_service_lists_sets_the_credits_needed(self):
        bank = Bank(a=Account("vibi", "VK-1", credits=58, rate=0.5))
        plan = voice_plan.plan(self.settings(), keys(["VK-1"]), TEXTS, factory=bank)
        self.assertEqual((plan.needed, plan.rate, plan.covered), (58, 0.5, True))
        unlisted = Bank(a=Account("vibi", "VK-1", credits=58, rate=None))
        plan = voice_plan.plan(self.settings(), keys(["VK-1"]), TEXTS, factory=unlisted)
        self.assertEqual((plan.needed, plan.rate, plan.covered), (115, 1.0, False))

    def test_auto_reads_an_elevenlabs_voice_through_the_other_service_when_its_own_keys_are_short(self):
        bank = Bank(a=Account("vibi", "VK-1", credits=10, rate=1), b=Account("elevenlabs", "EK-1", credits=900, rate=1))
        plan = voice_plan.plan(self.settings(), keys(["VK-1"], ["EK-1"]), TEXTS, factory=bank)
        self.assertEqual(plan.client.lanes[0].service, "elevenlabs")
        self.assertIn("đọc qua ElevenLabs", " ".join(plan.notes))
        plan.client.speak(plan.settings, "câu một")
        self.assertEqual(bank.accounts["EK-1"].spoken, [("elevenlabs", "ownerABC123", "câu một")])

    def test_same_service_never_crosses_and_starts_with_the_fullest_key(self):
        bank = Bank(a=Account("vibi", "VK-1", credits=30, rate=1), b=Account("vibi", "VK-2", credits=80, rate=1),
                    c=Account("elevenlabs", "EK-1", credits=900, rate=1))
        plan = voice_plan.plan(self.settings(), keys(["VK-1", "VK-2"], ["EK-1"]), TEXTS, factory=bank, choice="same_service")
        self.assertEqual([(lane.service, lane.index) for lane in plan.client.lanes], [("vibi", 1), ("vibi", 0)])
        self.assertIs(plan.covered, False)
        self.assertIn("các khóa cộng lại chỉ còn 110 credit, có thể thiếu phần cuối", " ".join(plan.notes))
        self.assertEqual(bank.accounts["EK-1"].calls, [])

    def test_a_minimax_voice_only_uses_vibi_keys(self):
        bank = Bank(a=Account("vibi", "VK-1", credits=500, rate=1), b=Account("elevenlabs", "EK-1", credits=900, rate=1))
        plan = voice_plan.plan(self.settings(MINIMAX), keys(["VK-1"], ["EK-1"]), TEXTS, factory=bank)
        self.assertEqual([lane.service for lane in plan.client.lanes], ["vibi"])
        with self.assertRaises(vibi.VibiError) as caught:
            voice_plan.plan(self.settings(MINIMAX), keys(["VK-1"], ["EK-1"]), TEXTS, factory=bank, service="elevenlabs")
        self.assertEqual(caught.exception.code, "SETTINGS_INVALID")

    def test_every_key_empty_or_refused_stops_before_a_line_is_paid_for(self):
        bank = Bank(a=Account("vibi", "VK-1", credits=0, rate=1), b=Account("vibi", "VK-2", refuse={"me": "KEY_INVALID"}))
        with self.assertRaises(vibi.VibiError) as caught:
            voice_plan.plan(self.settings(), keys(["VK-1", "VK-2"]), TEXTS, factory=bank)
        self.assertEqual(caught.exception.code, "NO_CREDITS")
        self.assertIn("chưa tốn credit", caught.exception.message)
        self.assertNotIn("speak", [name for name, _ in bank.calls()])

    def test_cached_lines_cost_nothing_and_ask_nothing(self):
        bank = Bank(a=Account("vibi", "VK-1", credits=0, rate=1))
        settings = self.settings()
        with TemporaryDirectory() as folder:
            cache = vibi.AudioCache(Path(folder))
            for text in TEXTS[:2]:
                path = cache.path(settings, text)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"x" * 100)
            plan = voice_plan.plan(settings, keys(["VK-1"]), TEXTS, cache=cache, factory=bank)
        self.assertEqual((plan.characters, plan.needed), (0, 0))
        self.assertEqual(bank.calls(), [])
        self.assertIn("không tốn credit", plan.notes[0])

    def test_one_jobs_service_and_key_come_first(self):
        bank = Bank(a=Account("vibi", "VK-1", credits=900, rate=1), b=Account("vibi", "VK-2", credits=20, rate=1),
                    c=Account("elevenlabs", "EK-1", credits=900, rate=1), d=Account("elevenlabs", "EK-2", credits=900, rate=1))
        plan = voice_plan.plan(self.settings(), keys(["VK-1", "VK-2"], ["EK-1", "EK-2"]), TEXTS, factory=bank, key=2)
        self.assertEqual((plan.client.lanes[0].service, plan.client.lanes[0].index, plan.covered), ("vibi", 1, False))
        self.assertIn("được chọn cho việc này chỉ còn 20 credit", " ".join(plan.notes))
        plan = voice_plan.plan(self.settings(), keys(["VK-1", "VK-2"], ["EK-1", "EK-2"]), TEXTS, factory=bank,
                               service="elevenlabs", key=2)
        self.assertEqual(plan.settings.service, "elevenlabs")
        self.assertEqual({lane.service for lane in plan.client.lanes}, {"elevenlabs"})
        self.assertEqual(plan.client.lanes[0].index, 1)
        with self.assertRaises(vibi.VibiError) as caught:
            voice_plan.plan(self.settings(), keys(["VK-1"]), TEXTS, factory=bank, key=3)
        self.assertEqual(caught.exception.code, "SETTINGS_INVALID")
        with self.assertRaises(vibi.VibiError) as caught:
            voice_plan.plan(self.settings(), keys(["VK-1"]), TEXTS, factory=bank, service="elevenlabs")
        self.assertEqual(caught.exception.code, "KEY_MISSING")

    def test_in_order_asks_nothing_and_keeps_the_saved_order(self):
        bank = Bank(a=Account("vibi", "VK-1", credits=0, rate=1), b=Account("vibi", "VK-2", credits=900, rate=1),
                    c=Account("elevenlabs", "EK-1", credits=900, rate=1))
        plan = voice_plan.plan(self.settings(), keys(["VK-1", "VK-2"], ["EK-1"]), TEXTS, factory=bank, choice="in_order")
        self.assertEqual([(lane.service, lane.index) for lane in plan.client.lanes], [("vibi", 0), ("vibi", 1)])
        self.assertEqual((plan.needed, plan.covered), (None, None))
        self.assertEqual(bank.calls(), [])

    def test_a_key_that_runs_dry_mid_run_hands_on_and_says_so(self):
        bank = Bank(a=Account("vibi", "VK-1", credits=500, rate=1, refuse_after=1), b=Account("vibi", "VK-2", credits=200, rate=1))
        heard: list[str] = []
        plan = voice_plan.plan(self.settings(), keys(["VK-1", "VK-2"]), TEXTS, factory=bank, on_switch=heard.append)
        self.assertEqual(plan.client.speak(plan.settings, "một"), "VK-1:một".encode())
        self.assertEqual(plan.client.speak(plan.settings, "hai"), "VK-2:hai".encode())
        self.assertEqual(plan.client.speak(plan.settings, "ba"), "VK-2:ba".encode())  # the new key stays current
        self.assertEqual(len(heard), 1)
        self.assertIn("chuyển sang khóa Vibi.pro số 2/2", heard[0])
        self.assertEqual(plan.client.notes, heard)

    def test_a_voice_the_other_service_lacks_hands_the_line_back(self):
        bank = Bank(a=Account("vibi", "VK-1", credits=10, rate=1),
                    b=Account("elevenlabs", "EK-1", credits=900, rate=1, refuse={"speak": "NOT_FOUND"}))
        plan = voice_plan.plan(self.settings(), keys(["VK-1"], ["EK-1"]), TEXTS, factory=bank)
        self.assertEqual(plan.client.lanes[0].service, "elevenlabs")
        self.assertEqual(plan.client.speak(plan.settings, "một"), "VK-1:một".encode())
        same = Bank(a=Account("vibi", "VK-1", credits=900, rate=1, refuse={"speak": "NOT_FOUND"}))
        plan = voice_plan.plan(self.settings(), keys(["VK-1"]), TEXTS, factory=same)
        with self.assertRaises(vibi.VibiError) as caught:
            plan.client.speak(plan.settings, "một")
        self.assertEqual(caught.exception.code, "NOT_FOUND")

    def test_a_key_that_hides_its_balance_or_a_busy_server_is_tried_when_nothing_is_known_to_cover(self):
        bank = Bank(a=Account("vibi", "VK-1", credits=20, rate=1), b=Account("vibi", "VK-2", refuse={"me": "SERVER"}))
        plan = voice_plan.plan(self.settings(), keys(["VK-1", "VK-2"]), TEXTS, factory=bank)
        self.assertEqual((plan.client.lanes[0].index, plan.covered), (1, None))
        self.assertEqual([lane.index for lane in plan.client.lanes], [1, 0])

    def test_no_saved_key_is_key_missing(self):
        with self.assertRaises(vibi.VibiError) as caught:
            voice_plan.plan(self.settings(), keys(), TEXTS, factory=Bank())
        self.assertEqual(caught.exception.code, "KEY_MISSING")


class ReportTests(unittest.TestCase):
    def test_every_key_and_the_keys_that_cover_a_job(self):
        bank = Bank(a=Account("vibi", "VK-1", credits=50, rate=1), b=Account("vibi", "VK-2", credits=5000, rate=1),
                    c=Account("elevenlabs", "EK-1", refuse={"me": "KEY_INVALID"}))
        settings = vibi.VoiceSettings.from_mapping(ELEVEN)
        report = voice_plan.keys_report(settings, keys(["VK-1", "VK-2"], ["EK-1"]), chars=1000, factory=bank)
        vibi_entry = report["services"]["vibi"]
        self.assertEqual(vibi_entry["needed_credits"], 1150)
        self.assertEqual(vibi_entry["covering_keys"], [2])
        self.assertEqual([item["credit_balance"] for item in vibi_entry["keys"]], [50.0, 5000.0])
        self.assertEqual(report["services"]["elevenlabs"]["keys"][0]["code"], "KEY_INVALID")
        self.assertNotIn("VK-", json.dumps(report))
        minimax = voice_plan.keys_report(vibi.VoiceSettings.from_mapping(MINIMAX), keys(["VK-1"], ["EK-1"]), chars=10, factory=bank)
        self.assertIn("note", minimax["services"]["elevenlabs"])
        self.assertNotIn("needed_credits", minimax["services"]["elevenlabs"])


class RateAndOwnerTests(unittest.TestCase):
    def test_credit_rate_reads_both_listings(self):
        self.assertEqual(vibi.credit_rate({"model_rates": {"character_cost_multiplier": 0.5}}), 0.5)
        self.assertEqual(vibi.credit_rate({"credit_ratio": 1}), 1.0)
        self.assertEqual(vibi.credit_rate({"credit_ratio": 0}), 0.0)
        for bad in ({}, {"credit_ratio": True}, {"credit_ratio": "1"}, {"credit_ratio": -1}, {"model_rates": {"character_cost_multiplier": float("nan")}}):
            self.assertIsNone(vibi.credit_rate(bad))

    def test_an_elevenlabs_voice_keeps_its_owner_through_vibi_without_changing_its_identity(self):
        through_vibi = vibi.VoiceSettings.from_mapping(ELEVEN)
        self.assertEqual((through_vibi.service, through_vibi.owner_id), ("vibi", "ownerABC123"))
        self.assertEqual(through_vibi.identity(), vibi.VoiceSettings.from_mapping({**ELEVEN, "owner_id": ""}).identity())
        self.assertEqual(vibi.VoiceSettings.from_mapping(through_vibi.to_dict()), through_vibi)
        self.assertEqual(vibi.VoiceSettings.from_mapping({**MINIMAX, "owner_id": "ownerABC123"}).owner_id, "")
        direct = voice_plan.for_service(through_vibi, "elevenlabs")
        self.assertEqual((direct.service, direct.owner_id), ("elevenlabs", "ownerABC123"))
        self.assertEqual(voice_plan.for_service(direct, "vibi"), through_vibi)


if __name__ == "__main__":
    unittest.main()
