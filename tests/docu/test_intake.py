from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engine.dubflow.docu import context, intake, script, transcribe, visual
from engine.dubflow.docu.project import DocuError, load_spec, script_path, spec_path, write_json
from engine.dubflow.mcp.server import TOOLS


def fake_audio(argv, **kwargs):
    Path(argv[-1]).write_bytes(b"RIFF")
    return SimpleNamespace(returncode=0)


def recognise(audio, **kwargs):
    cue = SimpleNamespace(cue_id="c1", start_ms=1000, end_ms=4000, source_text="这座大楼有26层，建筑面积40萬平方米")
    kwargs["on_chunk"](1, 1, "chunk", "hash")
    return SimpleNamespace(cues=[cue])


class RunRecordTests(unittest.TestCase):
    def test_record_uses_the_app_key_and_keeps_an_existing_record(self):
        with TemporaryDirectory() as temp:
            data, run = Path(temp) / "data", Path(temp) / "DubFlow Output" / "Phim tai lieu - Dam's $5M" / "run-74ac8002faf2"
            run.mkdir(parents=True)
            intake.record_run(data, run)
            folder = run.resolve()
            key = hashlib.sha256(str(folder).lower().encode("utf-8")).digest()[:10].hex()
            record = data / "control" / "runs" / f"{key}.json"
            self.assertEqual(json.loads(record.read_text(encoding="utf-8")), {"schema_version": 1, "kind": "docu", "dir": str(folder)})
            record.write_text("{}", encoding="utf-8")
            intake.record_run(data, run)
            self.assertEqual(record.read_text(encoding="utf-8"), "{}")


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.videos = []
        for name in ("a.mp4", "b.mp4"):
            video = self.base / "src" / name
            video.parent.mkdir(exist_ok=True)
            video.write_bytes(b"video " + name.encode())
            self.videos.append(video)
        (self.base / "src" / "b.srt").write_text("1\n00:00:01,000 --> 00:00:03,000\n总投资40亿元\n", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def create(self, **changes):
        args = dict(title="Hubei: Pig Tower?", topic="pig skyscraper", target_minutes=6, framing="letterbox_235", burn_end_credits=True,
                    sources=[{"video": str(self.videos[0]), "url": "https://www.bilibili.com/video/BV1Vy4y1Z7C1", "creator": "海报视频"},
                             {"video": str(self.videos[1]), "subtitles": str(self.base / "src" / "b.srt"), "title": "Second"}],
                    app_root=self.base, model_root=self.base, ffmpeg=Path("ffmpeg"), ffprobe=Path("ffprobe"), base=self.base,
                    probe=lambda video: 60_000, recognise=recognise)
        args.update(changes)
        with patch.object(transcribe.subprocess, "run", fake_audio):
            return intake.create_project(**args)

    def test_a_project_from_plain_videos(self):
        # 2026-11-04: a documentary source had to be a finished Vietsub job (237 MB render) just for its transcript.
        steps = []
        created = self.create(progress=steps.append)
        run = Path(created["project"])
        self.assertEqual(run.parent.name, "Phim tai lieu - Hubei Pig Tower")
        self.assertRegex(run.name, r"^run-[0-9a-f]{12}$")
        spec = load_spec(spec_path(run))
        self.assertEqual(spec.cinematic_framing_preset, "letterbox_235")
        self.assertEqual(spec.sources[0].transcript, run / ".dubflow-work" / "sources" / "src_01" / "transcript.json")
        self.assertEqual(spec.sources[0].credit["platform"], "Bilibili")
        self.assertEqual(spec.sources[1].transcript.suffix, ".srt")
        self.assertEqual([item["segments"] for item in created["sources"]], [1, 1])
        self.assertEqual(len(steps), 1, "only the source without subtitles is recognised")
        saved = json.loads(spec.sources[0].transcript.read_text(encoding="utf-8"))
        self.assertEqual(saved["cues"][0]["source_text"], "这座大楼有26层，建筑面积40萬平方米")
        self.assertFalse((spec.sources[0].transcript.parent / "analysis.wav").exists())
        # The same video again: the transcript is reused, nothing is recognised.
        out = spec.sources[0].transcript.parent
        again = transcribe.transcribe(self.videos[0], out, app_root=self.base, model_root=self.base, ffmpeg=Path("ffmpeg"),
                                      recognise=lambda *a, **k: self.fail("recognised again"))
        self.assertEqual(again, spec.sources[0].transcript)

        brief = intake.script_brief(run)
        self.assertEqual([chapter["word_budget"] for chapter in brief["chapters"]], [63, 180, 450, 207])
        self.assertIn("[src_01:1.0-4.0] 这座大楼有26层", brief["source_lines"])
        self.assertIn("40万平方米 = 98.84 acres", brief["quantity_facts"])

        draft = {"project_title": "Pig Tower", "chapters": [{"chapter_type": kind, "scenes": [{
            "narration_text": "The tower has a floor area of about 98.8 acres, and it cost 9 billion dollars.",
            "matched_source_refs": [{"source_id": "src_01", "start": 1, "end": 4}]}]} for kind in intake.CHAPTERS]}
        saved = intake.save_script(run, draft)
        self.assertEqual(saved["scenes"], 4)
        self.assertIn("9 billion dollars", saved["needs_review"][0]["notes"][0])
        self.assertTrue(script_path(run).is_file())

    def test_music_only_b_roll_is_a_source_of_pictures(self):
        # 2026-11-29: a drone clip with only music stopped create_project at ASR_EMPTY; nine shot-log .srt files had to be
        # written by hand to get past it.
        heard = []

        def silent(audio, **kwargs):
            heard.append(audio)
            return SimpleNamespace(cues=[SimpleNamespace(cue_id="c1", start_ms=0, end_ms=900, source_text="  ")])
        created = self.create(recognise=silent)
        run = Path(created["project"])
        self.assertEqual([(item["id"], item["segments"], item["speech"]) for item in created["sources"]],
                         [("src_01", 0, False), ("src_02", 1, True)])
        self.assertEqual(len(created["notes"]), 1)
        self.assertIn("src_01", created["notes"][0])
        spec = load_spec(spec_path(run))
        transcript = spec.sources[0].transcript
        saved = json.loads(transcript.read_text(encoding="utf-8"))
        self.assertEqual((saved["speech"], saved["cues"]), (False, []))
        self.assertFalse((transcript.parent / "analysis.wav").exists())
        # Heard once: the same clip is not recognised again.
        again = transcribe.transcribe(self.videos[0], transcript.parent, app_root=self.base, model_root=self.base, ffmpeg=Path("ffmpeg"),
                                      recognise=lambda *a, **k: self.fail("recognised again"))
        self.assertEqual((again, len(heard)), (transcript, 1))

        contexts = script.load_contexts(run, spec)
        self.assertEqual(contexts["src_01"]["segments"], [])
        brief = intake.script_brief(run)
        self.assertEqual([item["speech"] for item in brief["sources"]], [False, True])
        self.assertNotIn("[src_01:", brief["source_lines"])
        self.assertIn("[src_02:1.0-3.0]", brief["source_lines"])

        # Its pictures can be cited; it vouches for no number.
        draft = {"project_title": "Pig Tower", "chapters": [{"chapter_type": kind, "scenes": [{
            "narration_text": "The tower climbs 26 floors above the farm.",
            "matched_source_refs": [{"source_id": "src_01", "start": 2, "end": 9}]}]} for kind in intake.CHAPTERS]}
        checked = intake.save_script(run, draft)
        self.assertEqual(len(checked["needs_review"]), 4)
        self.assertIn("26", checked["needs_review"][0]["notes"][0])
        written = json.loads(script_path(run).read_text(encoding="utf-8"))
        self.assertEqual(written["chapters"][0]["scenes"][0]["matched_source_refs"], [{"source_id": "src_01", "start": 2.0, "end": 9.0}])

        # The planner takes it: no speech to look for captions in, its footage still cut into slices.
        write_json(run / "master_audio_timeline.json", {"script_sha256": written["script_sha256"], "duration": 20.0, "scenes": [
            {"scene_id": f"sc_{index:03d}", "start": index * 5 - 5, "end": index * 5 - 0.5, "slot_end": index * 5} for index in range(1, 5)]})
        speech_seen = {}

        class Scanner:
            def scan(self, video, duration_s, speech_ms):
                speech_seen[Path(video).name] = list(speech_ms)
                return SimpleNamespace(caption_rows=(), frame_size=(1920, 1080), summary=lambda: {})

            def scan_frame_text(self, video, duration_s, band_top=None):
                return [], []

        def cuts(argv, cwd, cancelled):
            (cwd / "scdet.txt").write_text("lavfi.scd.time=12\nlavfi.scd.time=30\n", encoding="utf-8")
        status = visual.run(run, spec, ffmpeg=Path("ffmpeg"), scanner=Scanner, ocr_identity={"recipe": "r"}, ffmpeg_runner=cuts)
        self.assertEqual(status["state"], "COMPLETED", status)
        self.assertEqual(speech_seen, {"a.mp4": [], "b.mp4": [(1000, 3000)]})
        plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
        self.assertEqual(plan["sources"][0]["framing"]["band"], None)
        self.assertIn("src_01", {piece["source_id"] for piece in plan["scenes"][0]["slices"]})

    def test_faster_whisper_hearing_nothing_is_not_a_failure(self):
        from engine.dubflow.worker.production_job import ProductionJobError

        def failing(code):
            def recognise(audio, model_root, language, **kwargs):
                raise ProductionJobError(code, "ASR produced no source-owned speech groups" if code == "ASR_EMPTY" else "model crashed")
            return recognise
        for code, out in (("ASR_EMPTY", self.base / "silent"), ("ASR_FAILED", self.base / "broken")):
            with self.subTest(code), patch("engine.dubflow.models.runtime.ensure_model_profile"), \
                    patch("engine.dubflow.worker.production_job._transcribe_with_faster_whisper", failing(code)), \
                    patch.object(transcribe.subprocess, "run", fake_audio):
                if code == "ASR_EMPTY":
                    path = transcribe.transcribe(self.videos[0], out, app_root=self.base, model_root=self.base, ffmpeg=Path("ffmpeg"))
                    self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["speech"], False)
                    self.assertEqual(context.read_lines(path), [])
                else:
                    # Any other recognition failure still stops the project.
                    with self.assertRaises(DocuError) as caught:
                        transcribe.transcribe(self.videos[0], out, app_root=self.base, model_root=self.base, ffmpeg=Path("ffmpeg"))
                    self.assertIn("ASR_FAILED", caught.exception.message)
                    self.assertFalse((out / "transcript.json").exists())

    def test_bad_requests_are_refused(self):
        for changes, words in (({"framing": "wide"}, "framing"), ({"sources": [{"video": str(self.videos[0])}]}, "2 đến 15"),
                               ({"sources": [{"video": "relative.mp4"}, {"video": str(self.videos[1])}]}, "Nguồn 1"),
                               ({"sources": [{"video": str(self.videos[0]), "subtitles": str(self.videos[1])}, {"video": str(self.videos[1])}]}, ".srt")):
            with self.subTest(words), self.assertRaises(DocuError) as caught:
                self.create(**changes)
            self.assertIn(words, caught.exception.message)

    def test_downloads_go_through_the_verified_adapter(self):
        self.assertEqual(intake.provider_of("https://www.bilibili.com/video/BV1QdFzz7E47"), "bilibili")
        self.assertEqual(intake.provider_of("https://v.douyin.com/abc/"), "douyin")
        self.assertEqual(intake.provider_of("https://example.com/a.mp4"), "generic")
        with self.assertRaises(DocuError):
            intake.provider_of("file:///C:/a.mp4")
        calls = []

        class Adapter:
            def inspect(self, url):
                return SimpleNamespace(identity=SimpleNamespace(source_id="BV1QdFzz7E47"), title="养猪大楼", duration_ticks=287320)

            def download(self, item, destination, **kwargs):
                calls.append(kwargs)
                destination.write_bytes(b"mp4")
                return SimpleNamespace(size_bytes=3)
        result = intake.download("https://www.bilibili.com/video/BV1QdFzz7E47", version_root=self.base, data_root=self.base,
                                 folder=self.base / "Sources", adapter_factory=lambda provider: Adapter())
        self.assertEqual(result["video"], str(self.base / "Sources" / "BV1QdFzz7E47" / "source-media.mp4"))
        self.assertEqual(result["duration_s"], 287.32)
        self.assertEqual(json.loads((self.base / "Sources" / "BV1QdFzz7E47" / "info.json").read_text(encoding="utf-8"))["title"], "养猪大楼")
        self.assertFalse(calls[0]["resume"])

    def test_an_expired_login_says_how_to_refresh_it(self):
        # Film 13 (#1295): AUTH_REQUIRED and NETWORK from the downloader, with no word that the Bilibili login had expired.
        from engine.dubflow.download.source_adapter import SourceError, SourceErrorCode

        def refusing(code):
            class Adapter:
                def inspect(self, url):
                    raise SourceError(code, "Bilibili authentication is required", provider_id="bilibili", action="authenticate")
            return lambda provider: Adapter()

        url = "https://www.bilibili.com/video/BV1QdFzz7E47"
        sessions = self.base / "control" / "source-sessions"
        sessions.mkdir(parents=True)
        with self.assertRaises(DocuError) as caught:
            intake.download(url, version_root=self.base, data_root=self.base, folder=self.base / "S",
                            adapter_factory=refusing(SourceErrorCode.AUTH_REQUIRED))
        self.assertIn("AUTH_REQUIRED", caught.exception.message)
        self.assertIn("chưa có phiên đăng nhập Bilibili", caught.exception.message)
        self.assertIn("Hàng đợi", caught.exception.message)
        saved = sessions / "bilibili.session.json"
        saved.write_text("{}", encoding="utf-8")
        old = saved.stat().st_mtime - 30 * 3600
        os.utime(saved, (old, old))
        with self.assertRaises(DocuError) as caught:
            intake.download(url, version_root=self.base, data_root=self.base, folder=self.base / "S",
                            adapter_factory=refusing(SourceErrorCode.NETWORK))
        self.assertIn("NETWORK", caught.exception.message)
        self.assertIn("đã hết hạn (lưu cách đây 30 giờ", caught.exception.message)
        self.assertIn("Hàng đợi", caught.exception.message)
        # A fresh login and a network error: only the network.
        os.utime(saved, None)
        with self.assertRaises(DocuError) as caught:
            intake.download(url, version_root=self.base, data_root=self.base, folder=self.base / "S",
                            adapter_factory=refusing(SourceErrorCode.NETWORK))
        self.assertNotIn("Hàng đợi", caught.exception.message)
        self.assertIn("Kiểm tra mạng", caught.exception.message)

    def test_the_whole_flow_is_in_the_tool_list(self):
        names = [tool["name"] for tool in TOOLS]
        for name in ("discover_videos", "download_video", "create_project", "get_script_brief", "save_script", "narrate", "plan_visuals"):
            self.assertIn(name, names)
        with self.assertRaises(DocuError):
            intake.discover("youtube", "x")


if __name__ == "__main__":
    unittest.main()
