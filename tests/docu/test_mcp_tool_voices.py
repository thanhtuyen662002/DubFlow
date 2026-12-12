"""Cloud voices for every narrating tool (Issue #1147, ADR-0066): Bán hàng, Tổng hợp, Gói đăng bài and documentary
narration read with the profile's cloud voice when its switch for that tool is on or the agent names a service. Such a
run goes to the open app, which holds the keys; any other run is the MCP server's own, as before."""
from __future__ import annotations

import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import mcp_tools
from engine.dubflow.docu.project import DocuError, load_spec, spec_path
from engine.dubflow.mcp import outputs, profiles, voices

ELEVEN = {"provider": "elevenlabs", "voice_id": "VR6AewLTigWG4xSOukaG", "voice_name": "Arnold", "model_id": "eleven_turbo_v2_5"}
MINIMAX = {"provider": "minimax", "voice_id": "Vietnamese_Female", "model_id": "speech-2.8-hd"}
VOICES = {"default_voice_id": "vi-a", "voices": [{"voice_id": "vi-a", "name": "A", "approved": True}]}
ROOT = Path(__file__).resolve().parents[2]


def host_keys(name: str) -> list[str]:
    """An allow-list of inbox.rs, as the host checks an agent's request."""
    source = (ROOT / "apps" / "desktop" / "src-tauri" / "src" / "inbox.rs").read_text(encoding="utf-8")
    found = re.search(rf"const {name}: \[&str; \d+\] = \[([^\]]+)\]", source)
    assert found, name
    return re.findall(r'"([A-Za-z]+)"', found.group(1))


class ToolVoiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.data = Path(self.temp.name) / "data"

    def tearDown(self):
        self.temp.cleanup()

    def profile(self, voice, **use):
        profiles.create_profile(self.data, {"name": "Kênh", "activate": True, "set": {
            "cloud_voice": {"settings": voice, "use": {"dubbing": False, "documentary": False, **use}, "key_choice": "auto"}}})

    def test_without_a_cloud_voice_the_tool_runs_as_before(self):
        self.assertIsNone(voices.tool_voice({}, data_root=self.data, use="product"))
        self.assertIsNone(voices.tool_voice({}, data_root=None, use="package"))
        self.profile(ELEVEN, dubbing=True)
        self.assertIsNone(voices.tool_voice({}, data_root=self.data, use="compilation"), "only dubbing is on")
        self.assertIsNone(voices.tool_voice({"voice_service": "built_in"}, data_root=self.data, use="product"))
        self.assertIsNone(voices.tool_voice({"voice_service": "profile"}, data_root=self.data, use="product"))

    def test_the_profiles_switch_or_a_named_service_sends_the_run_to_the_app(self):
        self.profile(ELEVEN, product=True)
        self.assertEqual(voices.tool_voice({}, data_root=self.data, use="product"), {"voice_service": "profile", "voice_key": None})
        self.assertEqual(voices.tool_voice({"voice_key": 2}, data_root=self.data, use="product"), {"voice_service": "profile", "voice_key": 2})
        self.assertEqual(voices.tool_voice({"voice_service": "elevenlabs", "voice_key": 1}, data_root=self.data, use="package"),
                         {"voice_service": "elevenlabs", "voice_key": 1}, "a named service turns the voice on for the run")
        self.assertEqual(voices.tool_voice({"voice_service": "vibi"}, data_root=self.data, use="documentary"),
                         {"voice_service": "vibi", "voice_key": None})

    def test_a_run_the_app_would_refuse_is_refused_first(self):
        self.profile(MINIMAX)
        cases = [({"voice_service": "elevenlabs"}, "MiniMax"), ({"voice_key": 1}, "đang tắt giọng cloud cho Tổng hợp"),
                 ({"voice_service": "built_in", "voice_key": 1}, "voice_key"), ({"voice_service": "openai"}, "voice_service"),
                 ({"voice_service": "vibi", "voice_key": 11}, "voice_key"), ({"voice_service": "vibi", "voice_key": True}, "voice_key")]
        for args, words in cases:
            with self.subTest(args=args), self.assertRaises(DocuError) as caught:
                voices.tool_voice(args, data_root=self.data, use="compilation")
            self.assertIn(words, str(caught.exception))
        with self.assertRaises(DocuError):
            voices.tool_voice({"voice_service": "vibi"}, data_root=None, use="product")

    def test_no_voice_chosen_refuses_a_named_service(self):
        with self.assertRaises(DocuError) as caught:
            voices.tool_voice({"voice_service": "vibi"}, data_root=self.data, use="product")
        self.assertIn("chưa chọn giọng cloud", str(caught.exception))

    def test_the_app_starts_the_run_and_the_agent_follows_it(self):
        made = voices.app_run("compilation", {"title": "Top"}, {"voice_service": "vibi", "voice_key": None}, data_root=self.data,
                              next_step="get_compilation", now=lambda: 1_795_000_000.0, token=lambda: "a1b2c3d4")
        self.assertEqual((made["request"], made["request_state"]), ("mcp-20261118-110640-a1b2c3d4", "WAITING_FOR_APP"))
        inbox = self.data / "control" / "inbox"
        request = json.loads((inbox / f"{made['request']}.json").read_text(encoding="utf-8"))
        self.assertEqual(request, {"schema_version": 1, "kind": "compilation", "id": made["request"], "created_at": "2026-11-18T11:06:40Z",
                                   "request": {"title": "Top"}, "voice_service": "vibi"})
        self.assertEqual(voices.run_state(self.data, made["request"])["request_state"], "WAITING_FOR_APP")
        (inbox / "accepted").mkdir()
        (inbox / f"{made['request']}.json").replace(inbox / "accepted" / f"{made['request']}.json")
        self.assertEqual(voices.run_state(self.data, made["request"])["request_state"], "IN_APP")
        (inbox / "results").mkdir()
        (inbox / "results" / f"{made['request']}.json").write_text(json.dumps(
            {"state": "STARTED", "message": "DubFlow đang làm Tổng hợp", "run": "D:/out/run-1", "key": "sk_never"}), encoding="utf-8")
        found = voices.run_state(self.data, made["request"])
        self.assertEqual((found["request_state"], found["run"]), ("STARTED", "D:/out/run-1"))
        self.assertNotIn("key", found)
        with self.assertRaises(DocuError):
            voices.run_state(self.data, "../x")
        with self.assertRaises(DocuError):
            voices.run_state(self.data, "mcp-20261118-110640-ffffffff")


class ToolRunTests(unittest.TestCase):
    """The tools themselves: with the cloud voice nothing is spawned and the request holds only the host's keys."""

    def setUp(self):
        self.temp = TemporaryDirectory()
        root = Path(self.temp.name).resolve()
        self.root = root
        self.data = root / "data"
        app = root / "versions" / "9.9.9" / "app"
        (app / "models" / "manifests").mkdir(parents=True)
        (app / "models" / "manifests" / "production-vieneu-v1.json").write_text(json.dumps(VOICES), encoding="utf-8")
        self.install = mcp_tools.Install(app, root / "ffmpeg.exe", root / "ffprobe.exe", self.data / "models")
        self.spawned = []
        profiles.create_profile(self.data, {"name": "Kênh", "activate": True, "set": {
            "cloud_voice": {"settings": ELEVEN, "use": {"dubbing": False, "documentary": False, "compilation": True, "package": True},
                            "key_choice": "auto"}}})

    def tearDown(self):
        self.temp.cleanup()

    def dubbed(self, title):
        folder = self.root / "DubFlow Output" / f"{title} - vi" / "run-0123456789ab"
        (folder / ".dubflow-work").mkdir(parents=True)
        (folder / "final_vi.mp4").write_bytes(b"\x00")
        (folder / ".dubflow-work" / "translation.json").write_text(json.dumps({"schema_version": 1, "cues": []}), encoding="utf-8")
        return folder / "final_vi.mp4"

    def inbox(self, made):
        return json.loads((self.data / "control" / "inbox" / f"{made['request']}.json").read_text(encoding="utf-8"))

    def test_a_package_with_the_cloud_voice_goes_to_the_app(self):
        video = self.dubbed("Đập")
        made = outputs.package({"video": str(video), "intro": "Xin chào", "voice_id": "vi-a", "voice_key": 2}, self.install,
                               data_root=self.data, spawn=lambda *args: self.spawned.append(args))
        self.assertEqual((made["request_state"], made["kind"]), ("WAITING_FOR_APP", "package"))
        self.assertEqual(self.spawned, [])
        request = self.inbox(made)
        self.assertEqual((request["kind"], request["voice_service"], request["voice_key"]), ("package", "profile", 2))
        self.assertEqual(request["request"]["outputPath"], str(video))
        self.assertTrue(set(request["request"]) <= set(host_keys("PACKAGE_KEYS")), request["request"])
        self.assertFalse((video.parent / ".dubflow-work" / "package").exists(), "the app makes the package")
        self.assertEqual(outputs.video_job(str(video), "package", request=made["request"], data_root=self.data)["request_state"], "WAITING_FOR_APP")
        built_in = outputs.package({"video": str(video), "intro": "Xin chào", "voice_service": "built_in"}, self.install,
                                   data_root=self.data, spawn=lambda *args: self.spawned.append(args))
        self.assertEqual(built_in["state"], "RUNNING")

    def test_a_compilation_with_the_cloud_voice_goes_to_the_app(self):
        first, second = self.dubbed("Đập"), self.dubbed("Cầu")
        made = outputs.create_compilation(
            {"title": "Top 2", "layout": "toan-man-hinh", "voice_id": "vi-a", "intro": "Chào mừng", "voice_service": "elevenlabs",
             "items": [{"video": str(first), "title": "Đập", "lead": "Đầu tiên", "score": 9, "pros": ["To"]},
                       {"video": str(second), "title": "Cầu", "start_ms": 1000, "end_ms": 8000}]},
            self.install, record_run=lambda kind, run: None, spawn=lambda *args: self.spawned.append(args), data_root=self.data)
        self.assertEqual((made["request_state"], made["parts"], self.spawned), ("WAITING_FOR_APP", 2, []))
        request = self.inbox(made)
        self.assertEqual((request["kind"], request["voice_service"]), ("compilation", "elevenlabs"))
        self.assertNotIn("voice_key", request)
        body = request["request"]
        self.assertEqual(sorted(body), sorted(host_keys("COMPILATION_KEYS")))
        self.assertEqual(body["items"][1], {"video": str(second), "title": "Cầu", "lead": "", "score": None, "pros": [], "cons": [],
                                            "startMs": 1000, "endMs": 8000})
        self.assertFalse(list((self.root / "DubFlow Output").glob("Tong hop - *")), "no run folder: the app makes it")
        self.assertEqual(outputs.compilation(None, request=made["request"], data_root=self.data)["request_state"], "WAITING_FOR_APP")

    def test_narration_with_the_cloud_voice_goes_to_the_app_and_is_followed(self):
        from engine.dubflow.mcp.server import Server
        from test_docu import make_run
        run = make_run(self.root / "docu")
        server = Server(self.install, roots=lambda: [run.parent.parent], activity=False)

        def call(**args):
            reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "narrate", "arguments": args}})
            return reply["result"]["isError"], json.loads(reply["result"]["content"][0]["text"]) if not reply["result"]["isError"]                 else reply["result"]["content"][0]["text"]
        failed, made = call(project=str(run), voice="am_michael", voice_service="elevenlabs", voice_key=1)
        self.assertFalse(failed, made)
        self.assertEqual(made["request_state"], "WAITING_FOR_APP")
        request = self.inbox(made)
        self.assertEqual((request["kind"], request["voice_service"], request["voice_key"]), ("docu_narrate", "elevenlabs", 1))
        self.assertEqual(request["request"], {"dir": str(run), "voice": "am_michael", "speed": 1.0})
        inbox = self.data / "control" / "inbox"
        (inbox / "accepted").mkdir()
        (inbox / f"{made['request']}.json").replace(inbox / "accepted" / f"{made['request']}.json")
        (inbox / "results").mkdir()
        (inbox / "results" / f"{made['request']}.json").write_text(json.dumps({"state": "STARTED", "message": "x", "project": str(run)}),
                                                                    encoding="utf-8")
        (run / ".dubflow-work" / "narration").mkdir(parents=True)
        (run / ".dubflow-work" / "narration" / "status.json").write_text(json.dumps({"state": "COMPLETED", "message": "Xong"}), encoding="utf-8")
        failed, found = call(project=str(run), voice="am_michael", request=made["request"])
        self.assertFalse(failed, found)
        self.assertEqual((found["request_state"], found["state"], found["next"]), ("COMPLETED", "COMPLETED", "plan_visuals"))
        self.assertNotIn("pace_warning", found)
        # The Fehmarnbelt film (2026-12-12): 1,483 words in 8:42 against the project's target, said with what would fix it.
        minutes = load_spec(spec_path(run)).target_minutes
        (run / "master_audio_timeline.json").write_text(json.dumps({"duration": minutes * 60 * 0.87, "speed": 1.0, "pace": {
            "words": 1483, "speech_seconds": minutes * 60 * 0.8, "words_per_minute": 184.0, "overall_words_per_minute": 170.5,
            "target_words_per_minute": 150}}), encoding="utf-8")
        failed, found = call(project=str(run), voice="am_michael", request=made["request"])
        self.assertLess(found["pace_warning"]["suggested_speed"], 1.0)
        self.assertGreater(found["pace_warning"]["word_delta"], 0)
        failed, why = call(project=str(run), voice="am_michael", voice_service="elevenlabs", voice_key=1, speed=1.5)
        self.assertTrue(failed)
        self.assertIn("từ 0.7 đến 1.2", why)
        failed, why = call(project=str(run), voice="am_michael", voice_key=1)
        self.assertTrue(failed)
        self.assertIn("lời đọc phim tài liệu", why)

    def test_the_mcp_requests_hold_only_what_the_host_accepts(self):
        self.assertEqual(set(host_keys("NARRATE_KEYS")), {"dir", "voice", "speed"})
        self.assertIn("voiceId", host_keys("RENDER_KEYS"))


if __name__ == "__main__":
    unittest.main()
