"""ElevenLabs voices read with the user's own ElevenLabs key, against a mocked API (the cloud CI cannot reach elevenlabs.io)."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock
import urllib.error
import urllib.parse

from engine.dubflow.tts import elevenlabs, vibi

AUDIO = b"ID3" + b"\x00" * 200
SETTINGS = {"service": "elevenlabs", "provider": "elevenlabs", "voice_id": "VR6AewLTigWG4xSOukaG", "voice_name": "Arnold",
            "model_id": "eleven_turbo_v2_5", "language_code": "vi", "stability": 0.45, "similarity_boost": 0.78, "style": 0.15,
            "use_speaker_boost": True, "speed": 1.0}


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def refused(request, status, detail):
    return urllib.error.HTTPError(request.full_url, status, "x", {}, io.BytesIO(json.dumps({"detail": detail}).encode()))


class FakeElevenLabs:
    """Answers like api.elevenlabs.io; records every request."""

    def __init__(self, *, fail: dict[str, tuple[int, dict]] | None = None, must_add: bool = False, subscription: dict | None = None):
        self.fail = dict(fail or {})
        self.must_add = must_add
        self.subscription = subscription or {"tier": "creator", "character_count": 12_000, "character_limit": 100_000}
        self.requests: list[tuple[str, str, dict, dict | None, dict]] = []
        self.spoken = 0
        self.added: list[str] = []

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlsplit(request.full_url)
        query = dict(urllib.parse.parse_qsl(url.query))
        body = json.loads(request.data) if request.data else None
        headers = {key.lower(): value for key, value in request.header_items()}
        self.requests.append((request.get_method(), url.path, query, body, headers))
        path = url.path
        if path in self.fail:
            status, detail = self.fail[path]
            raise refused(request, status, detail)
        if path == "/v1/user/subscription":
            return FakeResponse(json.dumps(self.subscription).encode())
        if path == "/v1/models":
            return FakeResponse(json.dumps([
                {"model_id": "eleven_flash_v2_5", "name": "Eleven Flash v2.5", "can_do_text_to_speech": True, "can_use_style": False,
                 "can_use_speaker_boost": True, "languages": [{"language_id": "vi", "name": "Vietnamese"}]},
                {"model_id": "eleven_english_sts_v2", "name": "STS", "can_do_text_to_speech": False}]).encode())
        if path == "/v1/shared-voices":
            return FakeResponse(json.dumps({"voices": [
                {"voice_id": "VR6AewLTigWG4xSOukaG", "public_owner_id": "ab12cd34", "name": "Arnold", "gender": "male", "age": "middle_aged",
                 "accent": "american", "language": "en", "descriptive": "deep", "use_case": "narrative_story",
                 "preview_url": "https://storage.googleapis.com/arnold.mp3", "cloned_by_count": 9, "verified_languages": [{"language": "vi"}]}],
                "has_more": True, "total_count": 1200}).encode())
        if path == "/v2/voices":
            if query.get("voice_type") == "default":
                return FakeResponse(json.dumps({"voices": [
                    {"voice_id": "21m00Tcm4TlvDq8ikWAM", "name": "Rachel", "category": "premade", "labels": {"gender": "female", "accent": "american"},
                     "preview_url": "https://storage.googleapis.com/rachel.mp3"},
                    {"voice_id": "pNInz6obpgDQGcFmaJgB", "name": "Adam", "category": "premade", "labels": {"gender": "male", "accent": "american"}}],
                    "has_more": False, "next_page_token": None}).encode())
            if not query.get("next_page_token"):
                return FakeResponse(json.dumps({"voices": [{"voice_id": "mine1", "name": "Giọng của tôi", "category": "cloned", "labels": {}}],
                                                "has_more": True, "next_page_token": "t2"}).encode())
            return FakeResponse(json.dumps({"voices": [{"voice_id": "mine2", "name": "Thư viện đã thêm", "category": "professional",
                                                        "labels": {"gender": "female"}}], "has_more": False}).encode())
        if path.startswith("/v1/voices/add/"):
            self.added.append(path)
            return FakeResponse(json.dumps({"voice_id": "addedVoice01"}).encode())
        if path.startswith("/v1/text-to-speech/"):
            voice = path.rsplit("/", 1)[1]
            if self.must_add and voice == "VR6AewLTigWG4xSOukaG":
                raise refused(request, 404, {"code": "voice_not_found", "message": "A voice with that id was not found"})
            self.spoken += 1
            return FakeResponse(AUDIO)
        if path.endswith(".mp3"):
            return FakeResponse(AUDIO)
        raise AssertionError(f"unexpected {path}")


def client(fake: FakeElevenLabs) -> elevenlabs.ElevenLabsClient:
    return elevenlabs.ElevenLabsClient("sk_test_1234567890", opener=fake, sleep=lambda _s: None)


class SettingsTests(unittest.TestCase):
    def test_the_service_is_part_of_the_sound_and_a_vibi_voice_keeps_its_identity(self):
        direct = vibi.VoiceSettings.from_mapping(SETTINGS)
        through_vibi = vibi.VoiceSettings.from_mapping({key: value for key, value in SETTINGS.items() if key != "service"})
        self.assertEqual((direct.service, through_vibi.service), ("elevenlabs", "vibi"))
        self.assertNotEqual(direct.identity(), through_vibi.identity(), "the same voice from another service is other audio")
        # The identity a Vibi voice had before ElevenLabs could be used directly (no "service" in it).
        legacy = vibi.hashlib.sha256(json.dumps({"provider": "elevenlabs", "voice_id": "VR6AewLTigWG4xSOukaG", "model_id": "eleven_turbo_v2_5",
                                                 "language_code": "vi", "voice_settings": through_vibi.voice_settings()},
                                                sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.assertEqual(through_vibi.identity(), legacy)
        self.assertEqual(direct.label(), "Arnold (ElevenLabs, khóa riêng)")
        self.assertEqual(direct.to_dict()["service"], "elevenlabs")
        self.assertNotIn("service", through_vibi.to_dict())

    def test_minimax_and_unknown_services_are_refused_and_owners_are_checked(self):
        for bad in ({**SETTINGS, "provider": "minimax", "voice_id": "English_ManWithDeepVoice"}, {**SETTINGS, "service": "openai"}):
            with self.subTest(bad=bad), self.assertRaises(vibi.VibiError):
                vibi.VoiceSettings.from_mapping(bad)
        self.assertEqual(vibi.VoiceSettings.from_mapping({**SETTINGS, "owner_id": "ab12cd34"}).owner_id, "ab12cd34")
        self.assertEqual(vibi.VoiceSettings.from_mapping({**SETTINGS, "owner_id": "../x"}).owner_id, "")
        # An ElevenLabs voice chosen through Vibi.pro keeps its owner: a run may read it with an ElevenLabs key (#1146).
        self.assertEqual(vibi.VoiceSettings.from_mapping({**SETTINGS, "service": "vibi", "owner_id": "ab12cd34"}).owner_id, "ab12cd34")
        self.assertEqual(vibi.VoiceSettings.from_mapping({**SETTINGS, "provider": "minimax", "service": "vibi", "voice_id": "Wise_Woman",
                                                          "owner_id": "ab12cd34"}).owner_id, "")

    def test_each_service_gets_its_own_client_and_key(self):
        self.assertIsInstance(vibi.client_for("elevenlabs", "sk_test_1234567890"), elevenlabs.ElevenLabsClient)
        self.assertIsInstance(vibi.client_for("vibi", "sk_test_1234567890"), vibi.VibiClient)
        with self.assertRaises(vibi.VibiError):
            vibi.client_for("openai", "sk_test_1234567890")
        environ = {"DUBFLOW_VIBI_KEY": "sk_vibi", "DUBFLOW_ELEVENLABS_KEY": "sk_eleven", "PATH": "x"}
        self.assertEqual(vibi.take_keys(environ), {"vibi": "sk_vibi", "elevenlabs": "sk_eleven"})
        self.assertEqual(environ, {"PATH": "x"}, "both keys leave the environment")
        with self.assertRaises(vibi.VibiError) as caught:
            elevenlabs.ElevenLabsClient("  ")
        self.assertIn("Cài đặt › Giọng đọc", caught.exception.message)


class ClientTests(unittest.TestCase):
    def test_speech_is_one_call_with_the_key_the_settings_and_the_language(self):
        fake = FakeElevenLabs()
        audio = client(fake).speak(vibi.VoiceSettings.from_mapping(SETTINGS), "  Xin chào.  ")
        self.assertEqual(audio, AUDIO)
        method, path, query, body, headers = fake.requests[-1]
        self.assertEqual((method, path, query), ("POST", "/v1/text-to-speech/VR6AewLTigWG4xSOukaG", {"output_format": "mp3_44100_128"}))
        self.assertEqual(headers["xi-api-key"], "sk_test_1234567890")
        self.assertEqual(body, {"text": "Xin chào.", "model_id": "eleven_turbo_v2_5", "language_code": "vi",
                                "voice_settings": {"stability": 0.45, "similarity_boost": 0.78, "style": 0.15, "use_speaker_boost": True,
                                                   "speed": 1.0}})
        self.assertEqual(len(fake.requests), 1, "no task to poll: ElevenLabs answers with the MP3")

    def test_multilingual_v2_gets_no_language_code(self):
        fake = FakeElevenLabs()
        client(fake).speak(vibi.VoiceSettings.from_mapping({**SETTINGS, "model_id": "eleven_multilingual_v2", "language_code": "en"}), "Hi")
        self.assertNotIn("language_code", fake.requests[-1][3])

    def test_a_library_voice_is_added_once_when_elevenlabs_asks_for_it(self):
        fake = FakeElevenLabs(must_add=True)
        speaker = client(fake)
        settings = vibi.VoiceSettings.from_mapping({**SETTINGS, "owner_id": "ab12cd34"})
        self.assertEqual(speaker.speak(settings, "Một."), AUDIO)
        self.assertEqual(speaker.speak(settings, "Hai."), AUDIO)
        self.assertEqual(fake.added, ["/v1/voices/add/ab12cd34/VR6AewLTigWG4xSOukaG"])
        self.assertEqual(fake.requests[fake.requests.index(next(r for r in fake.requests if r[1].startswith("/v1/voices/add/")))][3],
                         {"new_name": "Arnold"})
        self.assertEqual([r[1] for r in fake.requests if r[1].startswith("/v1/text-to-speech/")][-1], "/v1/text-to-speech/addedVoice01")
        with self.assertRaises(vibi.VibiError) as caught:
            client(FakeElevenLabs(must_add=True)).speak(vibi.VoiceSettings.from_mapping(SETTINGS), "Ba.")
        self.assertEqual(caught.exception.code, "NOT_FOUND", "without its owner the voice cannot be added")

    def test_refusals_are_plain_messages_and_only_limits_are_retried(self):
        cases = [(401, {"code": "invalid_api_key"}, "KEY_INVALID", "Khóa ElevenLabs"),
                 (402, {"code": "insufficient_credits"}, "NO_CREDITS", "hết credit"),
                 (401, {"status": "quota_exceeded", "message": "quota"}, "NO_CREDITS", "hết credit"),
                 (403, {"code": "subscription_required"}, "PLAN", "gói miễn phí"),
                 (403, {"code": "missing_permissions"}, "FORBIDDEN", "Text to Speech"),
                 (400, {"code": "text_too_long", "message": "Text is too long"}, "REQUEST", "Text is too long")]
        for status, detail, code, words in cases:
            with self.subTest(code=code, detail=detail):
                fake = FakeElevenLabs(fail={"/v1/text-to-speech/VR6AewLTigWG4xSOukaG": (status, detail)})
                with self.assertRaises(vibi.VibiError) as caught:
                    client(fake).speak(vibi.VoiceSettings.from_mapping(SETTINGS), "Hi")
                self.assertEqual(caught.exception.code, code)
                self.assertIn(words, caught.exception.message)
                self.assertEqual(len(fake.requests), 1)
        fake = FakeElevenLabs(fail={"/v1/text-to-speech/VR6AewLTigWG4xSOukaG": (429, {"code": "concurrent_limit_exceeded"})})
        with self.assertRaises(vibi.VibiError) as caught:
            client(fake).speak(vibi.VoiceSettings.from_mapping(SETTINGS), "Hi")
        self.assertEqual((caught.exception.code, len(fake.requests)), ("RATE_LIMITED", vibi.RETRIES))

    def test_balance_is_the_credits_left_and_a_key_without_user_access_still_works(self):
        self.assertEqual(client(FakeElevenLabs()).me()["credit_balance"], 88_000)
        self.assertEqual(client(FakeElevenLabs(subscription={"character_count": 10, "character_limit": 5})).me()["credit_balance"], 0)
        limited = FakeElevenLabs(fail={"/v1/user/subscription": (403, {"code": "missing_permissions"})})
        self.assertIsNone(client(limited).me()["credit_balance"])
        with self.assertRaises(vibi.VibiError):
            client(FakeElevenLabs(fail={"/v1/user/subscription": (401, {"code": "invalid_api_key"})})).me()

    def test_models_and_voices_in_vibis_shape(self):
        fake = FakeElevenLabs()
        speaker = client(fake)
        self.assertEqual([model["model_id"] for model in speaker.models("elevenlabs")], ["eleven_flash_v2_5"])
        shared = speaker.voices("elevenlabs", "shared", page=2, gender="Male", language="vi", use_case="narrative_story", search=" deep  voice ")
        self.assertEqual(fake.requests[-1][2], {"page_size": "30", "page": "2", "search": "deep voice", "gender": "male", "language": "vi",
                                                 "use_cases": "narrative_story", "sort": "trending"})
        self.assertEqual((shared["voices"][0]["owner_id"], shared["voices"][0]["name"], shared["has_more"], shared["total"]),
                         ("ab12cd34", "Arnold", True, 1200))
        default = speaker.voices("elevenlabs", "default", gender="female")
        self.assertEqual([voice["name"] for voice in default["voices"]], ["Rachel"])
        mine = speaker.voices("elevenlabs", "mine")
        self.assertEqual([voice["voice_id"] for voice in mine["voices"]], ["mine1", "mine2"], "every page of the account's voices")
        self.assertEqual(mine["voices"][0]["tags"], ["Nhân bản"])
        for provider, source in (("minimax", "system"), ("elevenlabs", "cloned")):
            with self.subTest(source=source), self.assertRaises(vibi.VibiError):
                speaker.voices(provider, source)

    def test_previews_never_carry_the_key_off_elevenlabs(self):
        fake = FakeElevenLabs()
        self.assertEqual(client(fake).download("https://storage.googleapis.com/arnold.mp3"), AUDIO)
        self.assertNotIn("xi-api-key", fake.requests[-1][4])
        with self.assertRaises(vibi.VibiError):
            client(fake).download("http://storage.googleapis.com/arnold.mp3")


class CommandTests(unittest.TestCase):
    def test_desktop_calls_go_to_the_service_they_name(self):
        fake = FakeElevenLabs()
        result = vibi.handle({"action": "voices", "service": "elevenlabs", "provider": "elevenlabs", "source": "mine", "page": 0}, "k",
                             client=client(fake))
        self.assertEqual(len(result["voices"]), 2)
        self.assertEqual(vibi.request_service({"action": "sample", "service": "vibi", "settings": SETTINGS}), "elevenlabs")
        self.assertEqual(vibi.request_service({"action": "me"}), "vibi")
        with self.assertRaises(vibi.VibiError):
            vibi.request_service({"action": "me", "service": "openai"})
        presets = vibi.handle({"action": "presets"}, "")
        self.assertEqual(presets["key_pages"]["elevenlabs"], "https://elevenlabs.io/app/settings/api-keys")
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(vibi, "default_cache_root", return_value=Path(temp)):
            out = Path(temp) / "s.mp3"
            vibi.handle({"action": "sample", "settings": SETTINGS, "out": str(out)}, "k", client=client(fake))
            self.assertEqual(out.read_bytes(), AUDIO)
            self.assertEqual(fake.requests[-1][1], "/v1/text-to-speech/VR6AewLTigWG4xSOukaG")

    def test_command_line_uses_the_elevenlabs_key_for_an_elevenlabs_call(self):
        env = {key: value for key, value in os.environ.items() if key not in vibi.KEY_ENVS.values()}
        env["DUBFLOW_VIBI_KEY"] = "sk_vibi_only_1234567890"
        root = Path(__file__).resolve().parents[2]
        result = subprocess.run([os.sys.executable, "-B", "-m", "engine.dubflow.tts.vibi"], input=b'{"action":"me","service":"elevenlabs"}',
                                capture_output=True, cwd=root, env=env, timeout=60)
        answer = json.loads(result.stdout.decode().strip().splitlines()[-1])
        self.assertEqual((answer["ok"], answer["code"]), (False, "KEY_MISSING"), "the Vibi key never goes to ElevenLabs")
        self.assertIn("ElevenLabs", answer["message"])


if __name__ == "__main__":
    unittest.main()
