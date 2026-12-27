"""Several sources scanned at once before they are read one after another, and clips vouched for as text-free (ADR-0078)."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest import mock

from engine.dubflow.docu import clean, intake, prescan, visual
from engine.dubflow.docu.project import DocuError, context_path, load_spec, spec_path

from test_docu import make_run
from test_late_sources import _add


def items(count: int) -> list[prescan.Item]:
    return [prescan.Item(f"src_{n:02d}", Path(f"{n}.mp4"), 10.0) for n in range(count)]


class WarmTests(unittest.TestCase):
    def test_sources_run_side_by_side_and_each_ones_scans_in_order(self):
        seen, running, most, lock = {}, [0], [0], threading.Lock()

        def step(item, name):
            def run():
                with lock:
                    running[0] += 1
                    most[0] = max(most[0], running[0])
                time.sleep(0.02)
                with lock:
                    seen.setdefault(item.id, []).append(name)
                    running[0] -= 1
            return run
        told = []
        prescan.warm(items(6), lambda item, _halted: [step(item, "a"), step(item, "b")], at_once=3,
                     progress=lambda done, of: told.append((done, of)))
        self.assertEqual(seen, {item.id: ["a", "b"] for item in items(6)})
        self.assertTrue(1 < most[0] <= 3)
        self.assertEqual(told, [(n, 6) for n in range(1, 7)])

    def test_a_failing_source_ends_only_its_own_scans_and_nothing_is_raised(self):
        seen = []

        def steps(item, _halted):
            def first():
                if item.id == "src_01":
                    raise RuntimeError("no decoder")
                seen.append(item.id)
            return [first, lambda: seen.append(item.id + "+")]
        prescan.warm(items(3), steps, at_once=2)
        self.assertEqual(sorted(seen), ["src_00", "src_00+", "src_02", "src_02+"])

    def test_one_source_or_one_worker_leaves_it_to_the_caller(self):
        for count, at_once in ((1, 4), (5, 1)):
            prescan.warm(items(count), lambda *_: self.fail("scanned"), at_once=at_once)

    def test_cancelling_stops_the_scans(self):
        ran = []
        prescan.warm(items(8), lambda item, _halted: [lambda: ran.append(item.id)], at_once=2, cancelled=lambda: True)
        self.assertEqual(ran, [])

    def test_the_worker_count_follows_the_thread_budget(self):
        for budget, expected in (("all", 4), ("8", 2), ("3", 1), ("1", 1)):
            with mock.patch.dict("os.environ", {"DUBFLOW_THREADS": budget}), \
                    mock.patch("engine.dubflow.resources.machine_threads", return_value=20):
                self.assertEqual(prescan.workers(), expected, budget)

    def test_a_model_is_made_once_for_all_threads_and_a_failure_is_not_kept(self):
        made = []

        def make():
            made.append(1)
            if len(made) == 1:
                raise OSError("offline")
            time.sleep(0.02)
            return object()
        get = prescan.once(make)
        with self.assertRaises(OSError):
            get()
        got = []
        threads = [threading.Thread(target=lambda: got.append(get())) for _ in range(5)]
        [thread.start() for thread in threads]
        [thread.join() for thread in threads]
        self.assertEqual((len(made), len(set(map(id, got)))), (2, 1))


class ScanSourcesTests(unittest.TestCase):
    def test_scan_sources_gives_the_same_report_side_by_side(self):
        """The report with several workers equals the one with one, and no source is scanned twice."""
        reports, calls = [], []
        for at_once in (1, 3):
            with TemporaryDirectory() as temp:
                base = Path(temp)
                run = make_run(base)
                for name in "abcd":
                    _add(run, base, name)
                for source in load_spec(spec_path(run)).sources:
                    source.video.parent.mkdir(parents=True, exist_ok=True)
                    source.video.write_bytes(b"v" + source.id.encode())
                count, lock = {}, threading.Lock()

                def framer(video, duration, cache, _cancelled):
                    if not cache.is_file():
                        with lock:
                            count[str(cache)] = count.get(str(cache), 0) + 1
                        cache.write_text(json.dumps({"frames": 0, "duration": duration}), encoding="utf-8")
                    return json.loads(cache.read_text(encoding="utf-8"))
                with mock.patch.object(prescan, "workers", return_value=at_once), \
                        mock.patch.object(visual.shots, "detect", return_value=[4.0]):
                    reports.append(visual.scan_sources(run, ffmpeg=Path("ffmpeg"), framer=framer, facer=None))
                calls.append(count)
        self.assertEqual(reports[0], reports[1])
        self.assertGreaterEqual(len(calls[1]), 4)
        self.assertEqual(set(calls[1].values()), {1})


class TextFreeTests(unittest.TestCase):
    def test_a_vouched_clip_gets_a_clean_scan_the_scanner_is_never_asked_for(self):
        import numpy as np

        with TemporaryDirectory() as temp:
            base = Path(temp)
            run = make_run(base)
            result = _add(run, base, "clip", text_free=True)
            source_id = result["added"][0]["id"]
            self.assertEqual(result["text_free"], [source_id])
            identity = {"recipe": "r", "profile": "p"}
            with mock.patch.object(clean, "frames", return_value=iter([np.zeros((1080, 1920, 3), np.uint8)])):
                visual.trust_text_free(run, source_id, ffmpeg=Path("ffmpeg"), identity=identity)
            source = next(item for item in load_spec(spec_path(run)).sources if item.id == source_id)
            found, size = visual.clean_source(run, source_id, source.video, 60.0, [20.0], ffmpeg=Path("ffmpeg"),
                                              scanner=lambda: self.fail("the text detector was loaded"), identity=identity, blocked=[])
            self.assertEqual(size, [1920, 1080])
            self.assertEqual({round(window[2], 3) for window in found}, {1.0})
            self.assertGreater(sum(b - a for a, b, *_ in found), 57.0)
            source.video.write_bytes(b"another film")  # a changed file is no longer vouched for
            with self.assertRaises(AssertionError):
                visual.clean_source(run, source_id, source.video, 60.0, [20.0], ffmpeg=Path("ffmpeg"),
                                    scanner=lambda: self.fail("the text detector was loaded"), identity=identity, blocked=[])
            self.assertTrue(json.loads(context_path(run, source_id).with_name(visual.CLEAN_SCAN).read_text(encoding="utf-8"))["text_free"])

    def test_other_clips_are_not_marked_and_a_wrong_value_is_refused(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            run = make_run(base)
            self.assertNotIn("text_free", _add(run, base, "plain"))
            with self.assertRaises(DocuError):
                _add(run, base, "odd", text_free="yes")

    def test_add_sources_through_the_server_scans_no_text_on_a_vouched_clip(self):
        """The MCP call itself: the clip's text scan is written, its windows are found, no text model is loaded."""
        import numpy as np
        from engine.dubflow.docu import mcp_tools, project
        from engine.dubflow.mcp.server import Server

        with TemporaryDirectory() as temp:
            base = Path(temp)
            run = make_run(base)
            raw = json.loads(spec_path(run).read_text(encoding="utf-8"))
            raw["cinematic_framing_preset"] = "clean"
            project.write_json(spec_path(run), raw)
            (base / "clip.mp4").write_bytes(b"clip")
            (base / "clip.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nx\n", encoding="utf-8")
            server = Server(mcp_tools.Install(Path(__file__).resolve().parents[2], Path("ffmpeg"), Path("ffprobe"), base),
                            roots=lambda: [run.parent.parent], activity=False)
            with mock.patch("engine.dubflow.product.job.probe_duration_ms", return_value=60_000), \
                    mock.patch("engine.dubflow.models.runtime.ensure_model_profile", side_effect=AssertionError("a model was loaded")), \
                    mock.patch.object(clean, "frames", side_effect=lambda *_a, **_k: iter([np.zeros((1080, 1920, 3), np.uint8)])), \
                    mock.patch.object(visual.shots, "detect", return_value=[]), \
                    mock.patch.object(visual, "frame_source", return_value=None), \
                    mock.patch.object(visual, "look_source", return_value=None):
                answer = json.loads(server.call("add_sources", {"project": str(run), "sources": [
                    {"video": str(base / "clip.mp4"), "subtitles": str(base / "clip.srt"), "creator": "x", "text_free": True}]})[0]["text"])
            self.assertEqual(answer["text_free"], ["src_03"])
            self.assertEqual([row["windows"] for row in answer["clean_windows"]], [1])
            self.assertIn("wall_s", answer["timing"])


if __name__ == "__main__":
    unittest.main()
