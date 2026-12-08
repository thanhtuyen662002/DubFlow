"""The Phim tài liệu page's engine commands (#1203, ADR-0071): one source prepared as MCP prepares it, the licensed
archives, the plan options and large captions; and the page's copies of the engine's rules and limits."""
from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from engine.dubflow.docu import __main__ as cli
from engine.dubflow.docu import archives, intake, motion, overlays, planopts, screenrec, stills
from engine.dubflow.docu.project import DocuError, IMAGE_SUFFIXES, load_spec, spec_path, work_dir, write_json

import test_stills

ROOT = Path(__file__).resolve().parents[2]
FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")
FFPROBE = os.environ.get("DUBFLOW_TEST_FFPROBE") or shutil.which("ffprobe")


def _cli(*argv: str) -> tuple[int, dict]:
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main(list(argv))
    return code, json.loads(out.getvalue().splitlines()[-1])


def _recording(base: Path) -> Path:
    """A DubFlow screen recording's folder (record_screen, #1201): the video, its step marks and its record."""
    folder = base / "Dark mode 20261208-101500"
    folder.mkdir()
    video = folder / screenrec.VIDEO
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
    (folder / screenrec.STEPS).write_text("1\n00:00:00,500 --> 00:00:03,000\nStep 1: Open Settings\n", encoding="utf-8")
    write_json(folder / screenrec.INFO, {"schema_version": 1, "kind": "screen", "title": "Dark mode", "video": screenrec.VIDEO})
    return video


class SourceCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.run = self.base / "run"
        work_dir(self.run).mkdir(parents=True)
        self.tools = ["--app-root", str(self.base), "--model-root", str(self.base), "--ffmpeg", str(FFMPEG or self.base / "ffmpeg.exe"),
                      "--ffprobe", str(FFPROBE or self.base / "ffprobe.exe")]

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _source(self, source_id: str, item: object) -> tuple[int, dict]:
        path = self.base / f"{source_id}.json"
        path.write_text(json.dumps(item), encoding="utf-8")
        return _cli("source", "--run-dir", str(self.run), f"--id={source_id}", "--item", str(path), *self.tools)

    def test_a_screen_recording_is_prepared_as_mcp_prepares_it(self):
        video = _recording(self.base)
        code, result = self._source("src_02", {"video": str(video), "title": "Recording"})
        self.assertEqual(code, 0, result)
        self.assertEqual(result["source"], {"id": "src_02", "title": "Recording", "video": str(video), "kind": "screen",
                                            "transcript": str(video.parent / screenrec.STEPS), "origin_url": None, "credit": None})
        self.assertEqual(result["notes"], [])
        # The same entry MCP's add_sources writes.
        notes: list[str] = []
        entry = intake.prepare_source(self.run, "src_02", {"video": str(video), "title": "Recording"}, app_root=self.base,
                                      model_root=self.base, ffmpeg=self.base, ffprobe=self.base, notes=notes)
        self.assertEqual(entry, result["source"])

    def test_bad_items_are_refused(self):
        video = _recording(self.base)
        for item in ({"video": str(video), "extra": 1}, ["x"], {"video": "relative.mp4"}, {"image": str(video)},
                     {"video": str(video), "image": str(video)}, {"video": str(video), "description": "x" * 2001}):
            with self.subTest(item=str(item)[:60]):
                code, result = self._source("src_01", item)
                self.assertEqual((code, result["state"]), (1, "FAILED"))
        bad = self.base / "bad.json"
        bad.write_text("{", encoding="utf-8")
        code, result = _cli("source", "--run-dir", str(self.run), "--id=src_01", "--item", str(bad), *self.tools)
        self.assertEqual((code, result["state"]), (1, "FAILED"))

    @unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe not available")
    def test_an_archive_picture_brings_its_credit_licence_and_description(self):
        folder = self.base / "DubFlow Sources" / "commons-Dam"
        folder.mkdir(parents=True)
        image = test_stills.picture(folder / "Dam.jpg", 1600, 1000)
        write_json(folder / "info.json", {"url": "https://commons.wikimedia.org/wiki/File:Dam.jpg", "page_url": "https://commons.wikimedia.org/wiki/File:Dam.jpg",
                                          "provider": archives.PLATFORMS["commons"], "title": "Dam 1994", "creator": "A. Person",
                                          "platform": archives.PLATFORMS["commons"], "description": "The dam under construction.",
                                          "licence": {"name": "CC BY-SA 4.0", "url": "https://creativecommons.org/licenses/by-sa/4.0"}})
        original = stills.h264.h264_encoders
        stills.h264.h264_encoders = lambda ffmpeg: test_stills.encoders()
        try:
            code, result = self._source("src_03", {"image": str(image), "title": "Dam"})
        finally:
            stills.h264.h264_encoders = original
        self.assertEqual(code, 0, result)
        source = result["source"]
        self.assertEqual((source["kind"], source["image"], source["title"]), ("still", str(image), "Dam"))
        self.assertEqual(source["credit"]["creator"], "A. Person")
        self.assertEqual(source["credit"]["licence"]["name"], "CC BY-SA 4.0")
        self.assertEqual(source["origin_url"], "https://commons.wikimedia.org/wiki/File:Dam.jpg")
        # The archive's description is the still's line.
        self.assertIn("The dam under construction.", Path(source["transcript"]).read_text(encoding="utf-8"))

    def test_the_stills_note_names_only_stills(self):
        # Before #1203 a project's "ảnh tĩnh" note named its screen recordings too.
        video = _recording(self.base)
        plain = self.base / "tour.mp4"
        plain.write_bytes(b"\x00" * 64)
        srt = self.base / "tour.srt"
        srt.write_text("1\n00:00:01,000 --> 00:00:04,000\nThe dam rose.\n", encoding="utf-8")
        made = intake.create_project(title="Dark mode", topic="", target_minutes=3, framing="none", burn_end_credits=False,
                                     sources=[{"video": str(video)}, {"video": str(plain), "subtitles": str(srt)}], app_root=self.base,
                                     model_root=self.base, ffmpeg=self.base, ffprobe=self.base, base=self.base, probe=lambda path: 4000)
        notes = made.get("notes") or []
        self.assertFalse(any("ảnh tĩnh" in note for note in notes), notes)
        self.assertTrue(any(note.startswith("src_01: quay màn hình") for note in notes), notes)


class PlanOptionAndCaptionCommandTests(unittest.TestCase):
    def test_plan_options_read_and_set(self):
        with TemporaryDirectory() as temp:
            run = Path(temp)
            work_dir(run).mkdir(parents=True)
            code, result = _cli("plan-options", "--run-dir", str(run))
            self.assertEqual(code, 0)
            self.assertEqual(result["options"], planopts.describe(run))
            self.assertEqual({name: item["value"] for name, item in result["options"].items()}, planopts.DEFAULTS)
            changes = run / "changes.json"
            changes.write_text(json.dumps({"fly_in": False, "route_look": "chart", "max_slides": 2}), encoding="utf-8")
            code, result = _cli("plan-options", "--run-dir", str(run), "--set", str(changes))
            self.assertEqual(code, 0)
            self.assertEqual(planopts.changed(planopts.load(run)), {"fly_in": False, "route_look": "chart", "max_slides": 2})
            self.assertEqual(result["options"]["route_look"]["value"], "chart")
            # null puts an option back to its default.
            changes.write_text(json.dumps({"route_look": None}), encoding="utf-8")
            self.assertEqual(_cli("plan-options", "--run-dir", str(run), "--set", str(changes))[0], 0)
            self.assertEqual(planopts.changed(planopts.load(run)), {"fly_in": False, "max_slides": 2})
            for bad in ({"route_look": "3d"}, {"nope": 1}, {}, "x"):
                with self.subTest(bad=bad):
                    changes.write_text(json.dumps(bad), encoding="utf-8")
                    code, result = _cli("plan-options", "--run-dir", str(run), "--set", str(changes))
                    self.assertEqual((code, result["state"]), (1, "FAILED"))

    def test_large_captions(self):
        with TemporaryDirectory() as temp:
            run = Path(temp)
            work_dir(run).mkdir(parents=True)
            code, result = _cli("options", "--run-dir", str(run), "--caption-size", "large")
            self.assertEqual(code, 0)
            self.assertEqual(result["options"]["caption_size"], "large")
            code, result = _cli("options", "--run-dir", str(run), "--graphics", "false")
            self.assertEqual(result["options"]["caption_size"], "large", "left out, the saved size stays")
            with self.assertRaises(SystemExit), redirect_stdout(io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
                cli.main(["options", "--run-dir", str(run), "--caption-size", "huge"])


class ArchiveCommandTests(unittest.TestCase):
    def test_search_and_download_go_through_the_archives_module(self):
        calls = []

        def search(query, **kwargs):
            calls.append(("search", query, kwargs))
            return {"query": query, "media": kwargs["media"], "results": []}

        def download(source, item_id, **kwargs):
            calls.append(("download", source, item_id, kwargs))
            return {"path": "C:/x.jpg", "source": {"image": "C:/x.jpg"}}

        with mock.patch.object(archives, "search", search), mock.patch.object(archives, "download", download):
            code, result = _cli("archive-search", "--query=-dam 1950", "--source=commons", "--media=video")
            self.assertEqual((code, result["state"], result["query"]), (0, "COMPLETED", "-dam 1950"))
            self.assertEqual(calls[-1], ("search", "-dam 1950", {"source": "commons", "media": "video", "limit": 20}))
            self.assertEqual(_cli("archive-download", "--source=archive", "--id=-item", "--file=a b.mp4")[0], 0)
            self.assertEqual(calls[-1], ("download", "archive", "-item", {"file": "a b.mp4", "folder": intake.default_base() / "DubFlow Sources"}))
            self.assertEqual(_cli("archive-download", "--source=commons", "--id=File:Dam.jpg", "--folder", "D:/Archive")[0], 0)
            self.assertEqual(calls[-1][3]["folder"], Path("D:/Archive"))

        def refused(*args, **kwargs):
            raise archives.ArchiveError("query: 2-200 ký tự")
        with mock.patch.object(archives, "search", refused):
            code, result = _cli("archive-search", "--query=x")
            self.assertEqual((code, result["state"], result["message"]), (1, "FAILED", "query: 2-200 ký tự"))


class PageParityTests(unittest.TestCase):
    """The page's copies of the engine's rules and limits are the engine's, word for word."""

    def read(self, path: str) -> str:
        return (ROOT / path).read_text(encoding="utf-8")

    def test_step_rules(self):
        page = self.read("apps/desktop/src/features/docu/ai.ts")
        self.assertIn(f"export const STEP_RULES = {json.dumps(intake.STEP_RULES)};", page)
        self.assertIn("${CHART_RULES} ${STEP_RULES}", page)

    def test_limits(self):
        rust = self.read("apps/desktop/src-tauri/src/docu.rs")
        images = re.search(r"const IMAGE_EXTENSIONS: \[&str; \d+\] = \[([^\]]+)\];", rust).group(1)
        self.assertEqual(tuple(f".{name}" for name in re.findall(r'"(\w+)"', images)), IMAGE_SUFFIXES)
        cuts = self.read("apps/desktop/src/features/edit/docu_cuts.ts")
        presets = re.search(r"export const MOTION_PRESETS = \[([^\]]+)\] as const;", cuts).group(1)
        self.assertEqual(tuple(re.findall(r'"(\w+)"', presets)), motion.PRESETS)
        speed = re.search(r"export const SPEED_RANGE = \[([\d.]+), ([\d.]+)\] as const;", cuts)
        self.assertEqual((float(speed.group(1)), float(speed.group(2))), planopts.SPEED_LIMITS)
        model = self.read("apps/desktop/src/features/docu/model.ts")
        self.assertIn(f"export const MAX_DESCRIPTION = {2000};", model)
        self.assertIn(f"const DESCRIPTION_LIMIT: usize = {2000};", rust)
        self.assertIn('"STEP"', re.search(r"export const GRAPHIC_TYPES = \[[^\]]+\]", model).group(0))
        for name in planopts.ROUTE_LOOKS:
            self.assertIn(f'value="{name}"', self.read("apps/desktop/src/features/docu/view.ts"))
        self.assertEqual(overlays.CAPTION_SIZES, ("normal", "large"))
        self.assertIn('["normal", "large"]', rust)

    def test_description_limit(self):
        with TemporaryDirectory() as temp:
            photo = Path(temp) / "a.jpg"
            photo.write_bytes(b"jpeg")
            intake._check_sources([{"image": str(photo), "description": "x" * 2000}])
            with self.assertRaises(DocuError):
                intake._check_sources([{"image": str(photo), "description": "x" * 2001}])


if __name__ == "__main__":
    unittest.main()
