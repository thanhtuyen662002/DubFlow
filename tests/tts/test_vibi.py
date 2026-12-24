"""Vibi.pro voices (#632) against a mocked API: the cloud CI cannot reach vibi.pro."""
from __future__ import annotations

import io
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest import mock
import urllib.error
import urllib.parse
import wave

from engine.dubflow.tts import vibi


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeVibi:
    """Answers like api.vibi.pro; records every request."""

    def __init__(self, audio: bytes = b"ID3" + b"\x00" * 200, polls: int = 2, fail_status: int | None = None) -> None:
        self.audio = audio
        self.polls = polls
        self.fail_status = fail_status
        self.requests: list[tuple[str, str, dict, dict | None]] = []
        self.tasks = 0

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlsplit(request.full_url)
        query = dict(urllib.parse.parse_qsl(url.query))
        body = json.loads(request.data) if request.data else None
        self.requests.append((request.get_method(), url.path, query, body, dict(request.header_items())))
        if self.fail_status:
            raise urllib.error.HTTPError(request.full_url, self.fail_status, "x", {}, io.BytesIO(b'{"error":"nope"}'))
        path = url.path
        if path == "/v1/auth/me":
            return FakeResponse(json.dumps({"id": "u", "email": "a@b.c", "name": "Oscar", "credit_balance": 1200}).encode())
        if path == "/v1/models":
            if query.get("provider") == "minimax":
                return FakeResponse(json.dumps([{"model_id": "speech-2.8-hd", "name": "Speech 2.8 HD", "credit_ratio": 1}]).encode())
            return FakeResponse(json.dumps([
                {"model_id": "eleven_turbo_v2_5", "name": "Eleven Turbo v2.5", "can_do_text_to_speech": True, "can_use_style": True,
                 "can_use_speaker_boost": True, "languages": [{"language_id": "en", "name": "English"}]},
                {"model_id": "eleven_english_sts_v2", "name": "STS", "can_do_text_to_speech": False}]).encode())
        if path == "/v1/shared-voices":
            return FakeResponse(json.dumps({"voices": [
                {"voice_id": "VR6AewLTigWG4xSOukaG", "name": "Arnold", "gender": "male", "age": "middle_aged", "accent": "american",
                 "language": "en", "descriptive": "deep", "use_case": "narrative_story", "description": "A documentary voice",
                 "preview_url": "https://storage.example/arnold.mp3", "cloned_by_count": 9,
                 "verified_languages": [{"language": "en"}, {"language": "vi"}]},
                {"voice_id": "x", "name": "Bad preview", "preview_url": "http://insecure/x.mp3"}], "has_more": True}).encode())
        if path == "/v1/default-voices":
            return FakeResponse(json.dumps({"voices": [{"voice_id": "a1", "name": "Rachel", "gender": "female", "accent": "american"},
                                                       {"voice_id": "a2", "name": "Adam", "gender": "male", "accent": "american"}]}).encode())
        if path == "/v1/minimax/system-voices":
            return FakeResponse(json.dumps({"voice_list": [{"voice_id": "226905123659939", "voice_name": "Deep Man", "uniq_id": "English_ManWithDeepVoice",
                                                            "tag_list": ["English", "Male", "Narration"], "sample_audio": "https://cdn.example/s.mp3"}],
                                            "total": 300, "has_more": True}).encode())
        if path.startswith("/v1/text-to-speech/"):
            self.tasks += 1
            return FakeResponse(json.dumps({"id": f"task-{self.tasks}", "status": "pending"}).encode())
        if path.startswith("/v1/history/"):
            task = path.rsplit("/", 1)[1]
            self.polls -= 1
            if self.polls > 0:
                return FakeResponse(json.dumps({"id": task, "status": "processing", "progress": 50}).encode())
            return FakeResponse(json.dumps({"id": task, "status": "completed", "result": {"audio_url": f"https://api.vibi.pro/audio/{task}.mp3"}}).encode())
        if path.startswith("/audio/") or path.endswith(".mp3"):
            return FakeResponse(self.audio)
        raise AssertionError(f"unexpected {path}")


def client(fake: FakeVibi) -> vibi.VibiClient:
    return vibi.VibiClient("sk_test_1234567890", opener=fake, sleep=lambda _s: None)


SETTINGS = {"provider": "elevenlabs", "voice_id": "VR6AewLTigWG4xSOukaG", "voice_name": "Arnold", "model_id": "eleven_turbo_v2_5",
            "language_code": "en", "stability": 0.45, "similarity_boost": 0.78, "style": 0.15, "use_speaker_boost": True, "speed": 1.0}


def tone_wav(seconds: float = 1.0, rate: int = 22050) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 220 * i / rate))) for i in range(int(seconds * rate))))
    return out.getvalue()


def misprobed_mp3(frames: int = 40) -> bytes:
    """A valid silent MP3 (MPEG-1 layer III, 192 kbit/s, 44.1 kHz, mono) that FFmpeg's probe takes for raw H.266 video.

    The frames carry no sound data, so everything after their side information is spare. The first four hold what reads as
    an H.266 SPS, PPS and two picture units, as in the Vibi.pro file of Issue #1315: vvc then scores 51 on the first
    2,048 bytes, where only three whole MP3 frames give mp3 25."""
    units = (b"\x00\x00\x01\x15\x79", b"\x00\x00\x01\x2a\x81", b"\x00\x00\x01\x24\x39", b"\x00\x00\x01\x24\xb1")
    out = bytearray(b"ID3\x04\x00\x00\x00\x00\x00\x00")
    for index in range(frames):
        frame = bytearray(144 * 192_000 // 44_100)
        frame[:4] = b"\xff\xfb\xb0\xc4"
        if index < len(units):
            frame[64:69] = units[index]
        out += frame
    return bytes(out)


class SettingsTests(unittest.TestCase):
    def test_mega_projects_preset_is_oscars_recipe(self):
        self.assertEqual(vibi.MEGA_PROJECTS["model_id"], "eleven_turbo_v2_5")
        self.assertTrue(0.40 <= vibi.MEGA_PROJECTS["stability"] <= 0.50)
        self.assertTrue(0.75 <= vibi.MEGA_PROJECTS["similarity_boost"] <= 0.80)
        self.assertTrue(0.10 <= vibi.MEGA_PROJECTS["style"] <= 0.20)

    def test_elevenlabs_request_carries_every_slider(self):
        settings = vibi.VoiceSettings.from_mapping(SETTINGS)
        self.assertEqual(settings.request("Hi"), {"text": "Hi", "model_id": "eleven_turbo_v2_5", "provider": "elevenlabs", "language_code": "en",
                                                  "voice_settings": {"stability": 0.45, "similarity_boost": 0.78, "style": 0.15,
                                                                     "use_speaker_boost": True, "speed": 1.0}})
        self.assertEqual(settings.label(), "Arnold (ElevenLabs)")

    def test_minimax_request_uses_speed_pitch_and_volume(self):
        settings = vibi.VoiceSettings.from_mapping({"provider": "minimax", "voice_id": "English_ManWithDeepVoice", "model_id": "speech-2.8-hd",
                                                    "language_code": "English", "speed": 1.5, "pitch": -3, "vol": 2})
        self.assertEqual(settings.request("Hi")["voice_settings"], {"speed": 1.5, "pitch": -3, "vol": 2.0})

    def test_identity_follows_the_sound_not_the_name(self):
        base = vibi.VoiceSettings.from_mapping(SETTINGS)
        self.assertEqual(base.identity(), vibi.VoiceSettings.from_mapping({**SETTINGS, "voice_name": "Other"}).identity())
        self.assertNotEqual(base.identity(), vibi.VoiceSettings.from_mapping({**SETTINGS, "stability": 0.5}).identity())

    def test_out_of_range_values_are_refused(self):
        for change in ({"stability": 1.5}, {"style": -0.1}, {"speed": 1.5}, {"provider": "openai"}, {"voice_id": "../x"},
                       {"use_speaker_boost": "yes"}, {"model_id": "a b;rm"}):
            with self.subTest(change=change), self.assertRaises(vibi.VibiError):
                vibi.VoiceSettings.from_mapping({**SETTINGS, **change})
        with self.assertRaises(vibi.VibiError):
            vibi.VoiceSettings.from_mapping({**SETTINGS, "provider": "minimax", "pitch": 13})


class ClientTests(unittest.TestCase):
    def test_key_is_sent_as_xi_api_key_and_balance_is_read(self):
        fake = FakeVibi()
        self.assertEqual(client(fake).me()["credit_balance"], 1200)
        method, path, _query, _body, headers = fake.requests[0]
        self.assertEqual((method, path), ("GET", "/v1/auth/me"))
        self.assertEqual(headers.get("Xi-api-key"), "sk_test_1234567890")

    def test_missing_key_says_where_to_put_it(self):
        with self.assertRaises(vibi.VibiError) as caught:
            vibi.VibiClient("  ")
        self.assertEqual(caught.exception.code, "KEY_MISSING")
        self.assertIn("Cài đặt", caught.exception.message)

    def test_refused_key_and_empty_balance_are_plain_messages(self):
        for status, code in ((401, "KEY_INVALID"), (402, "NO_CREDITS"), (400, "REQUEST")):
            with self.subTest(status=status), self.assertRaises(vibi.VibiError) as caught:
                client(FakeVibi(fail_status=status)).me()
            self.assertEqual(caught.exception.code, code)

    def test_server_errors_are_retried_a_bounded_number_of_times(self):
        fake = FakeVibi(fail_status=503)
        with self.assertRaises(vibi.VibiError) as caught:
            client(fake).me()
        self.assertEqual(caught.exception.code, "SERVER")
        self.assertEqual(len(fake.requests), vibi.RETRIES)

    def test_models_skip_speech_to_speech_and_fall_back_when_empty(self):
        fake = FakeVibi()
        models = client(fake).models("elevenlabs")
        self.assertEqual([model["model_id"] for model in models], ["eleven_turbo_v2_5"])
        self.assertEqual(client(fake).models("minimax")[0]["model_id"], "speech-2.8-hd")
        self.assertEqual(fake.requests[-1][2], {"provider": "minimax"})

    def test_shared_voices_are_filtered_paged_and_normalised(self):
        fake = FakeVibi()
        page = client(fake).voices("elevenlabs", "shared", page=2, search="  deep  voice ", gender="Male", language="en",
                                   use_case="narrative_and_story")
        _method, path, query, _body, _headers = fake.requests[0]
        self.assertEqual(path, "/v1/shared-voices")
        self.assertEqual(query, {"page_size": "30", "page": "2", "search": "deep voice", "gender": "male", "required_languages": "en",
                                 "use_cases": "narrative_and_story", "sort": "trending"})
        self.assertTrue(page["has_more"])
        arnold = page["voices"][0]
        self.assertEqual((arnold["voice_id"], arnold["name"], arnold["accent"], arnold["age"]), ("VR6AewLTigWG4xSOukaG", "Arnold", "american", "middle aged"))
        self.assertEqual(arnold["languages"], ["en", "vi"])
        self.assertEqual(page["voices"][1]["preview_url"], "")  # Not HTTPS: never played.

    def test_default_voices_filter_by_gender_here(self):
        page = client(FakeVibi()).voices("elevenlabs", "default", gender="female")
        self.assertEqual([voice["name"] for voice in page["voices"]], ["Rachel"])

    def test_minimax_pages_count_from_one_and_use_the_readable_id(self):
        fake = FakeVibi()
        page = client(fake).voices("minimax", "system", page=0, gender="male", language="English")
        self.assertEqual(fake.requests[0][2], {"page": "1", "page_size": "30", "gender": "Male", "language": "English"})
        voice = page["voices"][0]
        self.assertEqual((voice["voice_id"], voice["gender"], voice["tags"], page["total"]), ("English_ManWithDeepVoice", "Male", ["English", "Narration"], 300))

    def test_speech_polls_the_task_then_downloads_with_the_key_only_from_vibi(self):
        fake = FakeVibi(polls=3)
        settings = vibi.VoiceSettings.from_mapping(SETTINGS)
        audio = client(fake).speak(settings, "  It swallowed a staggering — twenty billion dollars. ")
        self.assertEqual(audio, fake.audio)
        posts = [entry for entry in fake.requests if entry[0] == "POST"]
        self.assertEqual(posts[0][1], "/v1/text-to-speech/VR6AewLTigWG4xSOukaG")
        self.assertEqual(posts[0][3]["text"], "It swallowed a staggering — twenty billion dollars.")
        self.assertEqual([entry[1] for entry in fake.requests].count("/v1/history/task-1"), 3)
        with self.assertRaises(vibi.VibiError):
            client(fake).download("http://api.vibi.pro/audio/x.mp3")
        other = client(fake)
        other.download("https://cdn.example/preview.mp3")
        self.assertNotIn("Xi-api-key", fake.requests[-1][4])

    def test_failed_task_reports_the_reason(self):
        fake = FakeVibi()

        def failing(request, timeout=None):
            if "/v1/history/" in request.full_url:
                return FakeResponse(b'{"status":"failed","error":"voice not available"}')
            return fake(request, timeout)
        with self.assertRaises(vibi.VibiError) as caught:
            vibi.VibiClient("sk_test_1234567890", opener=failing, sleep=lambda _s: None).speak(vibi.VoiceSettings.from_mapping(SETTINGS), "Hi")
        self.assertIn("voice not available", caught.exception.message)


class CacheTests(unittest.TestCase):
    def test_a_sentence_is_paid_for_once(self):
        fake = FakeVibi()
        settings = vibi.VoiceSettings.from_mapping(SETTINGS)
        with tempfile.TemporaryDirectory() as temp:
            cache = vibi.AudioCache(temp)
            first = cache.fetch(client(fake), settings, "Hello there.")
            second = cache.fetch(client(fake), settings, "Hello there.")
            self.assertEqual(first, second)
            self.assertEqual(fake.tasks, 1)
            cache.fetch(client(fake), vibi.VoiceSettings.from_mapping({**SETTINGS, "style": 0.2}), "Hello there.")
            self.assertEqual(fake.tasks, 2)


BAD, GOOD = b"BAD!" + b"\x00" * 200, b"ID3" + b"\x00" * 200


def fake_ffmpeg(argv, *, input, **_options):
    """Refuses ``BAD`` the way FFmpeg does; anything else is 10 ms of samples."""
    if input == BAD:
        return subprocess.CompletedProcess(argv, 1, b"", b"[vvc @ 0] Failed to parse picture unit.")
    return subprocess.CompletedProcess(argv, 0, b"\x00\x10" * 480, b"")


class FormatTests(unittest.TestCase):
    """What FFmpeg is told about the bytes in the pipe (Issue #1315)."""

    def test_the_first_bytes_name_the_format(self):
        for head, expected in ((b"ID3\x04", "mp3"), (b"\xff\xfb\xb0\xc4", "mp3"), (b"\xff\xf3\x40\xc4", "mp3"), (b"\xff\xe3\x18\xc4", "mp3"),
                               (b"\xff\xfd\xa0\x04", "mp3"), (b"RIFF\x24\x00\x00\x00WAVEfmt ", "wav"),
                               (b"\xff\xf1\x50\x80", None), (b"\xff\xf9\x50\x80", None),  # AAC in ADTS frames
                               (b"\xff\xeb\xb0\xc4", None), (b"RIFF\x24\x00\x00\x00AVI LIST", None), (b"OggS", None), (b"fLaC", None),
                               (b"\x00\x00\x01\x15\x79", None), (b"\xff", None), (b"", None)):
            with self.subTest(head=head):
                self.assertEqual(vibi.input_format(head), expected)

    def test_ffmpeg_is_told_the_format_before_the_input_or_probes(self):
        for encoded, before in ((misprobed_mp3(), ["-f", "mp3"]), (tone_wav(0.1), ["-f", "wav"]), (b"OggS" + b"\x00" * 60, ["-v", "error"])):
            with self.subTest(before=before), mock.patch.object(vibi.subprocess, "run", side_effect=fake_ffmpeg) as run:
                vibi.decode("ffmpeg", encoded, tempo=1.25)
                argv = run.call_args.args[0]
                at = argv.index("-i")
                self.assertEqual((argv[at - 2:at], argv[at + 1]), (before, "pipe:0"))
                self.assertEqual(argv[-3:], ["-f", "s16le", "pipe:1"])


class BadFileTests(unittest.TestCase):
    """A file FFmpeg refuses never stays in the cache, so it cannot stop every run at one sentence (Issue #1315)."""

    TEXT = "Der Tunnel ist fertig."

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.settings = vibi.VoiceSettings.from_mapping(SETTINGS)
        self.path = vibi.AudioCache(self.root).path(self.settings, self.TEXT)

    def cached(self, audio: bytes) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(audio)

    def speaker(self, fake) -> vibi.VibiSpeaker:
        return vibi.VibiSpeaker(self.settings, "", "ffmpeg", cache_root=self.root, client=client(fake))

    def test_a_bad_cached_file_is_read_once_more_and_replaced(self):
        self.cached(BAD)
        fake = FakeVibi(audio=GOOD)
        with mock.patch.object(vibi.subprocess, "run", side_effect=fake_ffmpeg):
            self.assertEqual(len(self.speaker(fake).speak(self.TEXT)), 480)
            self.assertEqual((fake.tasks, self.path.read_bytes()), (1, GOOD))
            self.speaker(fake).speak(self.TEXT)
        self.assertEqual(fake.tasks, 1)  # The new file is in the cache.

    def test_dubbing_reads_a_bad_cached_line_once_more_too(self):
        self.cached(BAD)
        fake = FakeVibi(audio=GOOD)
        speech = vibi._VibiSpeech(client(fake), self.settings, vibi.AudioCache(self.root), "ffmpeg")
        with mock.patch.object(vibi.subprocess, "run", side_effect=fake_ffmpeg):
            speech.generate(self.TEXT)
            speech.generate(self.TEXT, speed=1.2)
        self.assertEqual((fake.tasks, self.path.read_bytes()), (1, GOOD))

    def test_two_bad_files_fail_and_neither_stays(self):
        fake = FakeVibi(audio=BAD)
        with mock.patch.object(vibi.subprocess, "run", side_effect=fake_ffmpeg), self.assertRaises(vibi.VibiError) as caught:
            self.speaker(fake).speak(self.TEXT)
        self.assertEqual((caught.exception.code, fake.tasks), ("DECODE_FAILED", 2))
        self.assertIn("Failed to parse picture unit", caught.exception.message)
        self.assertFalse(self.path.exists())

    def test_a_bad_file_leaves_the_cache_even_when_it_cannot_be_read_again(self):
        # A CTA line then counts as unread, so the next request goes to the app, which has the keys.
        self.cached(BAD)
        with mock.patch.object(vibi.subprocess, "run", side_effect=fake_ffmpeg), self.assertRaises(vibi.VibiError) as caught:
            self.speaker(FakeVibi(fail_status=402)).speak(self.TEXT)
        self.assertEqual(caught.exception.code, "NO_CREDITS")
        self.assertFalse(self.path.exists())

    def test_an_ffmpeg_that_does_not_run_keeps_the_paid_for_file(self):
        self.cached(GOOD)
        killed = subprocess.CompletedProcess([], 1, b"", b"")
        for name, outcome in (("missing", {"side_effect": FileNotFoundError()}), ("hangs", {"side_effect": subprocess.TimeoutExpired("ffmpeg", 300)}),
                              ("killed", {"return_value": killed})):
            fake = FakeVibi(audio=GOOD)
            with self.subTest(name), mock.patch.object(vibi.subprocess, "run", **outcome), self.assertRaises(vibi.VibiError) as caught:
                self.speaker(fake).speak(self.TEXT)
            self.assertEqual((caught.exception.code, fake.tasks, self.path.read_bytes()), ("DECODE_FAILED", 0, GOOD))


@unittest.skipUnless(shutil.which("ffmpeg"), "needs FFmpeg")
class AudioTests(unittest.TestCase):
    def test_an_mp3_that_probes_as_h266_video_is_decoded(self):
        ffmpeg, encoded = shutil.which("ffmpeg"), misprobed_mp3()
        self.assertAlmostEqual(len(vibi.decode(ffmpeg, encoded)) / 48_000, 40 * 1152 / 44_100, delta=0.06)
        with mock.patch.object(vibi, "input_format", return_value=None):
            try:
                vibi.decode(ffmpeg, encoded)
            except vibi.UndecodableAudio:
                return  # What every such sentence did before: the sample still shows the fault.
        self.skipTest("this FFmpeg does not take the sample for H.266 video")

    def test_a_cached_file_that_is_no_audio_is_replaced(self):
        ffmpeg, fake = shutil.which("ffmpeg"), FakeVibi(audio=tone_wav(0.5))
        settings = vibi.VoiceSettings.from_mapping(SETTINGS)
        with tempfile.TemporaryDirectory() as temp:
            path = vibi.AudioCache(temp).path(settings, "Hello.")
            path.parent.mkdir(parents=True)
            path.write_bytes(b"<html>502 Bad Gateway</html>" * 8)
            samples = vibi.VibiSpeaker(settings, "", ffmpeg, cache_root=temp, client=client(fake)).speak("Hello.")
            self.assertAlmostEqual(len(samples) / 48_000, 0.5, delta=0.05)
            self.assertEqual((fake.tasks, path.read_bytes()), (1, fake.audio))

    def test_speaker_returns_48k_samples_and_atempo_shortens(self):
        ffmpeg = shutil.which("ffmpeg")
        fake = FakeVibi(audio=tone_wav(1.0))
        settings = vibi.VoiceSettings.from_mapping(SETTINGS)
        with tempfile.TemporaryDirectory() as temp:
            speaker = vibi.VibiSpeaker(settings, "", ffmpeg, cache_root=temp, client=client(fake))
            samples = speaker.speak("Hello.")
            self.assertEqual(speaker.sample_rate, 48_000)
            self.assertAlmostEqual(len(samples) / 48_000, 1.0, delta=0.05)
            self.assertGreater(max(abs(value) for value in samples), 0.1)
            faster = vibi.decode(ffmpeg, fake.audio, tempo=1.25)
            self.assertAlmostEqual(len(faster) / 48_000, 0.8, delta=0.05)

    def test_dubbing_engine_drives_vieneu_duration_fit_with_vibi_speech(self):
        from engine.dubflow.tts.adapter import FAST_FIT_MAX_MILLI
        ffmpeg = shutil.which("ffmpeg")
        fake = FakeVibi(audio=tone_wav(1.2))
        settings = vibi.VoiceSettings.from_mapping({**SETTINGS, "language_code": "vi"})
        with tempfile.TemporaryDirectory() as temp:
            pack, voice, engine = vibi.dubbing_engine(settings, "", ffmpeg, cache_root=temp, client=client(fake))
            self.assertTrue(voice.voice_id.startswith("vibi-"))
            self.assertEqual(voice.language, "vi")
            self.assertTrue(engine.healthcheck(voice).ready)
            natural = engine._tts.generate("Xin chào", sid=0, speed=1.0)
            fitted = engine._tts.generate("Xin chào", sid=0, speed=1.2)
            self.assertLess(len(fitted.samples), len(natural.samples))
            self.assertEqual(fake.tasks, 1)  # The tempo pass reuses the same speech.
            self.assertGreaterEqual(FAST_FIT_MAX_MILLI, 1200)
            engine.close()


class CommandTests(unittest.TestCase):
    def test_presets_need_no_key(self):
        result = vibi.handle({"action": "presets"}, "")
        self.assertEqual(result["presets"]["mega_projects"], vibi.MEGA_PROJECTS)
        self.assertEqual(result["key_page"], "https://vibi.pro/docs")

    def test_voices_and_preview_actions(self):
        fake = FakeVibi()
        result = vibi.handle({"action": "voices", "provider": "minimax", "source": "system", "page": 0, "filters": {"search": "deep"}}, "k",
                             client=client(fake))
        self.assertEqual(result["voices"][0]["name"], "Deep Man")
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "p.mp3"
            vibi.handle({"action": "preview", "url": "https://cdn.example/s.mp3", "out": str(out)}, "k", client=client(fake))
            self.assertEqual(out.read_bytes(), fake.audio)
            with self.assertRaises(vibi.VibiError):
                vibi.handle({"action": "preview", "url": "file:///etc/passwd", "out": str(out)}, "k", client=client(fake))
            with self.assertRaises(vibi.VibiError):
                vibi.handle({"action": "preview", "url": "https://cdn.example/s.mp3", "out": "relative.mp3"}, "k", client=client(fake))

    def test_command_line_reads_the_key_from_the_environment_and_answers_one_json_line(self):
        env = {key: value for key, value in os.environ.items() if key != vibi.KEY_ENV}
        root = Path(__file__).resolve().parents[2]
        result = subprocess.run([os.sys.executable, "-B", "-m", "engine.dubflow.tts.vibi"], input=b'{"action":"me"}', capture_output=True,
                                cwd=root, env=env, timeout=60)
        answer = json.loads(result.stdout.decode().strip().splitlines()[-1])
        self.assertEqual((answer["ok"], answer["code"]), (False, "KEY_MISSING"))


if __name__ == "__main__":
    unittest.main()
