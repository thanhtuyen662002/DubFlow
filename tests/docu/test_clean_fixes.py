"""Clean-plan fixes without repeated footage, slice reads dense enough for half-second tags, recurring tags (#1215).

The Mega Project season-2 films (2026-12-09): verify_clean_plan's fix rounds made the whole plan again and filled the
Shenzhen film (374 slices) with 144 slice pairs showing the same source frames; Bilibili uploader tags, channel logos and
date stamps shown only part of the time slipped between the reads.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

import numpy as np

from engine.dubflow.docu import clean, continuity, matcher, mcp_tools, textcheck, visual
from engine.dubflow.docu.project import load_spec, spec_path, write_json

from test_docu import make_run
from test_film_check import FakeDetector, FakeRecognizer
from test_mcp_cuts import _planned

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")


def _shots(duration: float, every: float) -> tuple[float, ...]:
    return tuple(round(k * every, 3) for k in range(1, int(duration / every)) if k * every < duration)


def _footage(plan_or_scenes) -> list[tuple[str, float, float, float]]:
    """(source, start, end, at) of every footage slice in film order."""
    if isinstance(plan_or_scenes, dict):
        pieces = [piece for scene in plan_or_scenes["scenes"] for piece in scene["slices"] if not piece.get("kind")]
        return sorted((p["source_id"], float(p["start"]), float(p["end"]), float(p["at"])) for p in pieces)
    return sorted(((piece.source_id, piece.start, piece.end, piece.at) for _scene, pieces, _notes in plan_or_scenes
                   for piece in pieces if piece.kind == matcher.FOOTAGE), key=lambda item: item[3])


def _too_close(slices: list[tuple[str, float, float, float]], margin: float) -> list[tuple]:
    """Pairs of slices of one source closer than ``margin`` in source time, except a slice that starts where the slice
    just before it in the film ended (or later: the source's next moment)."""
    ordered = sorted(slices, key=lambda item: item[3])
    found = []
    for i, a in enumerate(ordered):
        for j, b in enumerate(ordered):
            if j <= i or a[0] != b[0]:
                continue
            gap = max(b[1] - a[2], a[1] - b[2])
            consecutive = j == i + 1 and b[1] >= a[2] - 1e-6
            if gap < margin - 1e-6 and not consecutive:
                found.append((a, b, round(gap, 3)))
    return found


class MatcherMarginTests(unittest.TestCase):
    def test_free_keeps_a_margin_except_after_the_slice_just_shown(self):
        used = matcher._Used()
        used.add("s", 10.0, 12.0)
        used.add("s", 20.0, 22.0)
        self.assertEqual(used.free("s", 0.0, 30.0), [(0.0, 10.0), (12.0, 20.0), (22.0, 30.0)])
        self.assertEqual(used.free("s", 0.0, 30.0, 1.0), [(0.0, 9.0), (13.0, 19.0), (23.0, 30.0)])
        # The slice just shown may be continued frame to frame: no margin after its end.
        self.assertEqual(used.free("s", 0.0, 30.0, 1.0, (10.0, 12.0)), [(0.0, 9.0), (12.0, 19.0), (23.0, 30.0)])
        self.assertEqual(used.times("s", 11.0, 21.0), 0.2)

    def test_fresh_footage_keeps_a_second_away_from_every_other_slice(self):
        # Two sources cut every 4 s: plenty of shots, each shown once. No slice of the plan starts or ends within a
        # second of the source time another slice shows, unless it continues the slice just before it.
        sources = [matcher.Source("src_01", 120.0, _shots(120.0, 4.0)), matcher.Source("src_02", 90.0, _shots(90.0, 4.0))]
        scenes = [matcher.Scene(f"sc_{n:03d}", n * 10.0, n * 10.0 + 10.0, ()) for n in range(8)]
        planned = matcher.plan(scenes, sources)
        slices = _footage(planned)
        self.assertEqual(_too_close(slices, matcher.REUSE_MARGIN), [])
        self.assertFalse(any(piece.reused for _s, pieces, _n in planned for piece in pieces))

    def test_repeats_spread_over_the_footage_when_it_runs_out(self):
        # 16 s of footage in four 4 s shots for 40 s of narration: footage must repeat, but never one stretch again and
        # again (the Shenzhen film showed one 2 s shot four times).
        source = matcher.Source("src_01", 16.0, (4.0, 8.0, 12.0))
        scenes = [matcher.Scene(f"sc_{n:03d}", n * 8.0, n * 8.0 + 8.0, ()) for n in range(5)]
        slices = _footage(matcher.plan(scenes, [source]))
        counts = {}
        for _source, start, end, _at in slices:
            for tenth in range(int(round(start * 10)), int(round(end * 10))):
                counts[tenth] = counts.get(tenth, 0) + 1
        # 40 s from 15.5 s of shots is 2.6 showings on average; before #1215 every repeat started at a window's start, so
        # the first seconds of each shot were shown four times.
        self.assertLessEqual(max(counts.values()), 3)


class RepairTests(unittest.TestCase):
    """A fix replaces only the slices that read text, with footage no other slice shows, or keeps them."""

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.run = make_run(Path(self.temp.name))
        _planned(self.run)
        self.plan = {"script_sha256": "s", "duration": 16.0, "cinematic_framing_preset": "clean", "graphics": {}, "warnings": [],
                     "sources": [{"id": "src_01", "duration": 60.0, "framing": {}}, {"id": "src_02", "duration": 30.0, "framing": {}}],
                     "scenes": [
                         {"scene_id": "sc_001", "start": 0.0, "end": 6.0, "warnings": [], "slices": [
                             {"source_id": "src_01", "start": 5.0, "end": 8.0, "at": 0.0, "duration": 3.0, "tier": 3, "crop": [0, 0, 1]},
                             {"source_id": "src_02", "start": 2.0, "end": 5.0, "at": 3.0, "duration": 3.0, "tier": 3, "crop": [0, 0, 1]}]},
                         {"scene_id": "sc_002", "start": 6.0, "end": 10.0, "warnings": [], "slices": [
                             {"source_id": "src_01", "start": 20.0, "end": 22.0, "at": 6.0, "duration": 2.0, "tier": 3, "crop": [0, 0, 1]},
                             {"source_id": "src_02", "start": 12.0, "end": 14.0, "at": 8.0, "duration": 2.0, "tier": 3, "crop": [0, 0, 1]}]},
                         {"scene_id": "sc_003", "start": 10.0, "end": 16.0, "warnings": [], "slices": [
                             {"source_id": "src_01", "start": 40.0, "end": 43.0, "at": 10.0, "duration": 3.0, "tier": 3, "crop": [0, 0, 1]},
                             {"source_id": "src_02", "start": 22.0, "end": 25.0, "at": 13.0, "duration": 3.0, "tier": 3, "crop": [0, 0, 1]}]}]}
        write_json(self.run / visual.PLAN, self.plan)
        # Scarce clean footage, as in the season-2 films once the fix rounds had blocked the text they read.
        self.windows = {"src_01": [[5.0, 9.0, 1.1, 0.0, 0.05, 0.9], [19.0, 24.0, 1.0, 0.0, 0.0, 1.0],
                                   [30.0, 34.0, 1.2, 0.1, 0.0, 0.8333], [40.0, 44.0, 1.0, 0.0, 0.0, 1.0]],
                        "src_02": [[2.0, 6.0, 1.0, 0.0, 0.0, 1.0], [11.5, 15.0, 1.0, 0.0, 0.0, 1.0], [21.5, 26.0, 1.0, 0.0, 0.0, 1.0]]}
        self.sources = [matcher.Source("src_01", 60.0, (9.5, 18.5, 29.5, 35.0, 39.5), clean=tuple((a, b) for a, b, *_ in self.windows["src_01"])),
                        matcher.Source("src_02", 30.0, (10.0, 20.0), clean=tuple((a, b) for a, b, *_ in self.windows["src_02"]))]

    def tearDown(self):
        self.temp.cleanup()

    def _repair(self, redo):
        spec = load_spec(spec_path(self.run))
        script = json.loads((self.run / "documentary_script.json").read_text(encoding="utf-8"))
        timeline = json.loads((self.run / "master_audio_timeline.json").read_text(encoding="utf-8"))
        return visual._repair(self.run, spec, script, timeline, self.sources, self.windows, redo)

    def test_a_fix_never_repeats_footage_and_keeps_what_it_cannot_replace(self):
        report = self._repair([{"scene_id": "sc_002", "index": 0}, {"scene_id": "sc_003", "index": 1}])
        plan = json.loads((self.run / visual.PLAN).read_text(encoding="utf-8"))
        # The 2 s slice moves to the one clean stretch nobody shows (src_01 30-34), with that window's crop.
        (moved,) = report["replaced"]
        self.assertEqual((moved["scene_id"], moved["index"], moved["to"]["source_id"]), ("sc_002", 0, "src_01"))
        self.assertTrue(30.0 <= moved["to"]["start"] and moved["to"]["end"] <= 34.0)
        piece = plan["scenes"][1]["slices"][0]
        self.assertEqual((piece["at"], piece["end"] - piece["start"], piece["crop"]), (6.0, 2.0, [0.1, 0.0, 0.8333]))
        # Nothing unused and clean is 3 s long for the other: it is kept as it was, and reported.
        (kept,) = report["kept"]
        self.assertEqual((kept["scene_id"], kept["index"], kept["source_id"], kept["start"]), ("sc_003", 1, "src_02", 22.0))
        self.assertEqual(plan["scenes"][2]["slices"][1]["start"], 22.0)
        # Every other slice is exactly as it was, and no footage is shown twice or within a second of another slice.
        for scene, before in zip(plan["scenes"], self.plan["scenes"]):
            for index, (now, then) in enumerate(zip(scene["slices"], before["slices"])):
                if (scene["scene_id"], index) != ("sc_002", 0):
                    self.assertEqual(now, then)
        self.assertEqual(continuity.analyse(plan, {})["reused"], [])
        self.assertEqual(_too_close(_footage(plan), matcher.REUSE_MARGIN), [])

    def test_the_shenzhen_pattern_rounds_of_fixes_never_reuse_a_window(self):
        # Round after round the reads find text in more slices; each fix may only take footage nobody shows.
        for redo in ([("sc_001", 0), ("sc_002", 1)], [("sc_003", 0)], [("sc_002", 0), ("sc_001", 1)]):
            self._repair([{"scene_id": scene_id, "index": index} for scene_id, index in redo])
            plan = json.loads((self.run / visual.PLAN).read_text(encoding="utf-8"))
            self.assertEqual(continuity.analyse(plan, {})["reused"], [])
            self.assertEqual(_too_close(_footage(plan), matcher.REUSE_MARGIN), [])

    def test_only_planned_footage_of_a_video_source_is_replaced(self):
        self.plan["scenes"][0]["slices"][0]["tier"] = -1  # hand-picked
        self.plan["scenes"][1]["slices"][1].update({"kind": "map", "ref": "map_01", "source_id": ""})
        write_json(self.run / visual.PLAN, self.plan)
        report = self._repair([{"scene_id": "sc_001", "index": 0}, {"scene_id": "sc_002", "index": 1},
                               {"scene_id": "sc_009", "index": 0}, {"scene_id": "sc_001", "index": "x"}, "junk"])
        self.assertEqual((report["replaced"], report["kept"]), ([], []))
        # Each one that cannot be replaced this way says why (#1219: plan_visuals replace over MCP).
        reasons = {(item.get("scene_id"), item.get("index")): item["reason"] for item in report["skipped"]}
        self.assertEqual(reasons[("sc_001", 0)], visual.REPAIR_SKIPPED["hand"])
        self.assertEqual(reasons[("sc_002", 1)], visual.REPAIR_SKIPPED["generated"])
        self.assertEqual(reasons[("sc_009", 0)], visual.REPAIR_SKIPPED["unknown"])
        self.assertEqual(reasons[("sc_001", "x")], visual.REPAIR_SKIPPED["unknown"])
        self.assertEqual(len(report["skipped"]), 5)
        self.assertEqual(json.loads((self.run / visual.PLAN).read_text(encoding="utf-8"))["scenes"], self.plan["scenes"])


class RepairRunTests(unittest.TestCase):
    def test_plan_visuals_with_repair_replaces_only_the_named_slices(self):
        from engine.dubflow.docu import context, script
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            raw = json.loads(spec_path(run).read_text(encoding="utf-8"))
            raw["cinematic_framing_preset"] = "clean"
            write_json(spec_path(run), raw)
            spec = load_spec(spec_path(run))
            context.build_all(run, spec, lambda path: 60_000)
            draft = {"chapters": [{"chapter_type": "HOOK", "scenes": [
                {"scene_id": "sc_001", "narration_text": "The dam rises above the canyon.", "matched_source_refs": [{"source_id": "src_01", "start": 0, "end": 9}]},
                {"scene_id": "sc_002", "narration_text": "Turbines spin inside the mountain.", "matched_source_refs": [{"source_id": "src_02", "start": 8, "end": 9}]}]}]}
            checked = script.check(draft, spec, script.load_contexts(run, spec))
            write_json(run / "documentary_script.json", checked)
            write_json(run / "master_audio_timeline.json", {"script_sha256": checked["script_sha256"], "duration": 16.0, "scenes": [
                {"scene_id": "sc_001", "start": 0.2, "end": 7.5, "slot_end": 8.0}, {"scene_id": "sc_002", "start": 8.0, "end": 15.6, "slot_end": 16.0}]})
            identity = {"recipe": "test"}
            for source in spec.sources:
                # A clean scan already made (cached): no text anywhere, a 1080p source.
                write_json(visual.context_path(run, source.id).with_name(visual.CLEAN_SCAN), {
                    "identity": clean.identity_of(source.video, identity), "source": [1920, 1080], "frame": [960, 540],
                    "samples": [[k / 2, []] for k in range(120)], "pictures": []})

            def runner(argv, cwd, cancelled):
                (cwd / "scdet.txt").write_text("".join(f"lavfi.scd.time={t}\n" for t in range(6, 60, 6)), encoding="utf-8")

            def plan_visuals(repair=None):
                return visual.run(run, spec, ffmpeg=Path("ffmpeg"), scanner=lambda: None, ocr_identity=identity,
                                  ffmpeg_runner=runner, repair=repair)

            self.assertEqual(plan_visuals()["state"], "COMPLETED")
            before = json.loads((run / visual.PLAN).read_text(encoding="utf-8"))
            target = before["scenes"][1]["slices"][0]
            done = plan_visuals([{"scene_id": "sc_002", "index": 0}])
            self.assertEqual(done["state"], "COMPLETED", done)
            (moved,) = done["repair"]["replaced"]
            self.assertEqual(moved["from"], {key: target[key] for key in ("source_id", "start", "end")})
            after = json.loads((run / visual.PLAN).read_text(encoding="utf-8"))
            new = after["scenes"][1]["slices"][0]
            self.assertEqual((new["at"], round(new["end"] - new["start"], 3)), (target["at"], round(target["end"] - target["start"], 3)))
            self.assertIn("crop", new)
            self.assertEqual(after["scenes"][0], before["scenes"][0], "every other slice stays as it was")
            self.assertEqual(after["scenes"][1]["slices"][1:], before["scenes"][1]["slices"][1:])
            self.assertEqual(_too_close(_footage(after), matcher.REUSE_MARGIN), [])
            self.assertEqual(continuity.analyse(after, {})["reused"], [])


class FixRoundTests(unittest.TestCase):
    def test_rounds_replace_only_dirty_slices_and_stop_on_kept_ones(self):
        first = {"checked": 3, "frames": 90, "frames_read": 90, "dirty": [
            {"scene_id": "sc_001", "index": 0, "source_id": "src_01", "hand_picked": False, "text_spans": [[10.0, 12.0]]},
            {"scene_id": "sc_002", "index": 1, "source_id": "src_02", "hand_picked": False, "text_spans": [[3.0, 4.0]]},
            {"scene_id": "sc_003", "index": 0, "source_id": "src_02", "hand_picked": True, "text_spans": [[1.0, 2.0]]}]}
        second = {"checked": 3, "frames": 90, "frames_read": 30, "dirty": first["dirty"][1:]}
        results = iter([first, second, second])
        calls = []

        def repair(run, slices):
            calls.append(slices)
            return {"state": "COMPLETED", "repair": {
                "replaced": [{"scene_id": "sc_001", "index": 0, "from": {}, "to": {}}] if len(calls) == 1 else [],
                "kept": [{"scene_id": "sc_002", "index": 1, "reason": visual.REPAIR_KEPT}] if len(calls) == 1 else []}}

        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            with mock.patch.object(textcheck, "verify_plan", lambda *args, **kwargs: next(results)):
                result = textcheck.verify_and_fix(run, ffmpeg=Path("ffmpeg"), readers=None, probe=None, repair=repair, rounds=3)
            self.assertEqual(calls, [[{"scene_id": "sc_001", "index": 0}, {"scene_id": "sc_002", "index": 1}]],
                             "one repair: the kept slice is not tried again, the hand-picked one never")
            self.assertEqual(result["rounds"], [3, 2])
            self.assertEqual([item["index"] for item in result["replaced"]], [0])
            self.assertEqual([(item["scene_id"], item["index"]) for item in result["kept"]], [("sc_002", 1)])
            self.assertEqual(visual.load_blocks(run), {"src_01": [[10.0, 12.0]], "src_02": [[3.0, 4.0]]})

    def test_a_failed_repair_is_an_error(self):
        dirty = {"checked": 1, "frames": 9, "frames_read": 9, "dirty": [
            {"scene_id": "sc_001", "index": 0, "source_id": "src_01", "hand_picked": False, "text_spans": [[1.0, 2.0]]}]}
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            with mock.patch.object(textcheck, "verify_plan", lambda *args, **kwargs: dirty):
                with self.assertRaises(Exception):
                    textcheck.verify_and_fix(run, ffmpeg=Path("ffmpeg"), readers=None, probe=None,
                                             repair=lambda run, slices: {"state": "FAILED", "message": "x"}, rounds=1)


def _clip(fps: float, length: float, tag: tuple[float, float], size=(64, 36)):
    """A fake ``clean.frames``: a ``length`` s grey clip at ``fps`` whose top-right corner shows a tag (pure red, which
    the fake detector reads) during [tag[0], tag[1]) of the source, decoded as the filter asks (``fps=N`` or every
    frame)."""
    def frames(ffmpeg, video, vf, *, start=None, length=None, passthrough=False, drop="", gpu=False):
        vf = ",".join(part for part in (drop, vf) if part)  # the frames chosen (#1289), then the picture
        rate = re.search(r"fps=([\d.]+)", vf)
        step = 1 / float(rate.group(1)) if rate else 1 / fps
        t = start or 0.0
        stop = (start or 0.0) + (length or 0.0)
        while t < stop - 1e-9:
            # The frame on screen at t (the source's own frame grid).
            shown = int(t * fps + 1e-6) / fps
            rgb = np.full((size[1], size[0], 3), 90, np.uint8)
            if tag[0] <= shown < tag[1]:
                rgb[2:6, 44:60, 0] = 255
            yield rgb
            t += step
    return frames


class DenseReadTests(unittest.TestCase):
    def setUp(self):
        self.readers = textcheck.Readers(FakeDetector, FakeRecognizer)

    def _read(self, start, end, fps, tag):
        with mock.patch.object(clean, "frames", _clip(30.0, 60.0, tag)):
            return textcheck.read_window(Path("v.mp4"), (64, 36), start, end, None, ffmpeg=Path("ffmpeg"), readers=self.readers,
                                         fps=fps)

    def test_slices_under_three_seconds_are_read_at_every_frame(self):
        self.assertIsNone(textcheck.slice_rate(2.9))
        self.assertEqual(textcheck.slice_rate(3.0), textcheck.SLICE_FPS)
        self.assertGreaterEqual(textcheck.SLICE_FPS, 4)
        self.assertIn("select=", textcheck.window_filter(1920, 1080, None, None))
        self.assertNotIn("fps=", textcheck.window_filter(1920, 1080, None, None))

    def test_a_tag_shown_for_half_a_second_is_caught(self):
        # Every phase of a 0.5 s tag against a 2.5 s slice (every frame) and a 4 s slice (6 a second).
        for offset in np.arange(0.0, 0.5, 1 / 30):
            tag = (11.0 + offset, 11.5 + offset)
            rows = self._read(10.0, 12.5, textcheck.slice_rate(2.5), tag)
            self.assertGreaterEqual(len(rows), 74)
            hits = [t for t, found in rows if found]
            self.assertGreaterEqual(len(hits), 14, f"tag at {tag}")
            self.assertTrue(all(tag[0] - 0.05 <= t < tag[1] + 0.05 for t in hits))
            rows = self._read(10.0, 14.0, textcheck.slice_rate(4.0), tag)
            self.assertEqual(len(rows), 24)
            self.assertGreaterEqual(sum(1 for _t, found in rows if found), 2, f"tag at {tag}")

    def test_spans_and_stretches_from_every_frame_rows(self):
        rows = self._read(10.0, 12.5, None, (11.0, 11.5))
        self.assertEqual(textcheck.text_spans(rows)[0][0], 10.5)
        stretches = textcheck.clean_stretches(rows, None)
        self.assertEqual(stretches[0][0], 10.0)
        self.assertAlmostEqual(stretches[0][1], 11.0, delta=0.05)
        self.assertAlmostEqual(stretches[1][1], 12.5, delta=0.05)

    def test_verify_reads_each_slice_densely_and_caches_by_rate(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            _planned(run)
            seen = []

            def frames(ffmpeg, video, vf, **kwargs):
                seen.append(("fps=" in vf + kwargs.get("drop", ""), kwargs.get("passthrough")))
                return _clip(30.0, 60.0, (2.5, 3.0))(ffmpeg, video, vf, **kwargs)

            with mock.patch.object(clean, "frames", frames):
                result = textcheck.verify_plan(run, ffmpeg=Path("ffmpeg"), readers=self.readers, probe=lambda video: (64, 36))
                # sc_001: src_01 1-4 (3 s, 6 a second), src_02 2-5 (3 s); sc_002: src_01 10-12 (2 s, every frame); sc_003:
                # src_02 0-6 (6 s). The tag at 2.5-3.0 s of both sources is in three of them.
                self.assertEqual(result["checked"], 4)
                self.assertEqual(sorted((item["scene_id"], item["index"]) for item in result["dirty"]),
                                 [("sc_001", 0), ("sc_001", 1), ("sc_003", 0)])
                self.assertEqual(result["frames"], 18 + 18 + 60 + 36)
                self.assertIn((False, True), seen, "a 2 s slice: every frame, never repeated")
                again = textcheck.verify_plan(run, ffmpeg=Path("ffmpeg"), readers=self.readers, probe=lambda video: (64, 36))
                self.assertEqual(again["frames_read"], 0, "read once, then from the cache")


@unittest.skipUnless(FFMPEG, "needs FFmpeg")
class DenseReadMediaTests(unittest.TestCase):
    def test_a_half_second_tag_in_a_real_clip(self):
        class RedDetector:
            def detect(self, rgb, band_top, band_height):
                mask = (rgb[:, :, 0] > 180) & (rgb[:, :, 1] < 90) & (rgb[:, :, 2] < 90)
                ys, xs = np.nonzero(mask)
                if len(xs) < 12:
                    return []
                height, width = rgb.shape[:2]
                return [type("B", (), {"x": xs.min() / width, "y": band_top + band_height * ys.min() / height,
                                       "w": (xs.max() + 1 - xs.min()) / width, "h": band_height * (ys.max() + 1 - ys.min()) / height})()]

        readers = textcheck.Readers(RedDetector, FakeRecognizer)
        with TemporaryDirectory() as temp:
            for rate in ("25", "60"):
                video = Path(temp) / f"tag{rate}.mp4"
                subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=0x505050:size=320x180:rate={rate}:duration=6",
                                "-vf", "drawbox=x=230:y=10:w=70:h=16:color=red:t=fill:enable='between(t,2,2.5)'",
                                "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", str(video)], check=True, capture_output=True)
                rows = textcheck.read_window(video, (320, 180), 1.0, 3.5, None, ffmpeg=Path(FFMPEG), readers=readers,
                                             fps=textcheck.slice_rate(2.5))
                self.assertGreaterEqual(len(rows), 60, rate)
                hits = [t for t, found in rows if found]
                self.assertGreaterEqual(len(hits), 11, rate)
                self.assertTrue(all(1.9 <= t <= 2.6 for t in hits), (rate, hits))


def _scan(samples, frame=(960, 540)):
    return {"frame": list(frame), "samples": [[t, boxes] for t, boxes in samples], "pictures": []}


TOP_RIGHT = [0.80, 0.03, 0.16, 0.05]    # 小胡航拍平陆运河 bilibili
BOTTOM_LEFT = [0.03, 0.88, 0.22, 0.07]  # 2026.10.05
TOP_BAND = [0.04, 0.02, 0.5, 0.09]      # 广西新闻 and a programme title


class RecurringTagTests(unittest.TestCase):
    def test_a_tag_seen_now_and_then_is_found_by_its_spot(self):
        # 200 s at 2 samples a second; the tag caught in 4 short stretches (3 % of the samples, far under PRESENCE), its
        # box wider or narrower each time; a caption in the centred band and a sign mid-frame are not tags.
        samples = []
        for k in range(400):
            t = k / 2
            boxes = []
            if any(a <= t < a + 1.5 for a in (12.0, 70.0, 121.0, 180.0)):
                boxes.append([0.80 + 0.01 * (k % 2), 0.03, 0.16 - 0.01 * (k % 3), 0.05])
            if k % 7 == 0:
                boxes.append([0.35, 0.86, 0.3, 0.06])
            if k % 40 == 0:
                boxes.append([0.45, 0.45, 0.1, 0.05])
            samples.append((t, boxes))
        self.assertEqual(clean.persistent(samples), [], "too rare to be a logo")
        (box, spans), = clean.recurring(samples)
        self.assertEqual(len(spans), 4)
        self.assertLessEqual(box[0], 0.80)
        self.assertGreaterEqual(box[0] + box[2], 0.96)
        self.assertEqual(clean.appearances([1.0, 1.5, 2.0, 9.0]), [[1.0, 2.5], [9.0, 9.5]])

    def test_every_window_keeps_its_crop_away_from_a_recurring_tag(self):
        samples = [(k / 2, [TOP_RIGHT] if any(a <= k / 2 < a + 1 for a in (10.0, 50.0, 90.0)) else []) for k in range(240)]
        windows = clean.runs(_scan(samples), [30.0, 60.0, 100.0], 120.0)
        self.assertTrue(windows)
        for start, end, zoom, x, y, size in windows:
            # The crop stays left of the tag or below it, in every window: also 30-60 s, where no sample saw it.
            self.assertTrue(x + size <= TOP_RIGHT[0] or y >= TOP_RIGHT[1] + TOP_RIGHT[3], (start, end, x, y, size))
        # Without the tag rule the 30-60 s shot showed the full frame.
        self.assertTrue(any(w[2] > 1.0 and 30.0 <= w[0] < 60.0 for w in windows))

    def test_a_tag_no_crop_can_keep_out_cuts_the_windows_around_each_appearance(self):
        # A title band across the top (often) and a date stamp bottom left (less often): a 1.3x crop cannot avoid both,
        # so the windows keep TAG_PAD away from every appearance of the date stamp.
        stamps = (20.0, 64.0, 100.0)
        samples = []
        for k in range(300):
            t = k / 2
            boxes = [TOP_BAND] if any(a <= t < a + 2 for a in (5.0, 35.0, 75.0, 110.0, 140.0)) else []
            if any(a <= t < a + 1 for a in stamps):
                boxes.append(BOTTOM_LEFT)
            samples.append((t, boxes))
        tags = clean.recurring(samples)
        self.assertEqual([len(spans) for _box, spans in tags], [5, 3])
        windows = clean.runs(_scan(samples), [], 150.0)
        self.assertTrue(windows)
        for start, end, *_crop in windows:
            for stamp in stamps:
                self.assertTrue(end <= stamp - clean.TAG_PAD + 1e-6 or start >= stamp + 1.0 + clean.TAG_PAD - 1e-6,
                                (start, end, stamp))
        # A hand cut near a date stamp is not clean; one elsewhere gets a crop below the title band.
        self.assertIsNone(clean.crop_for_span(_scan(samples), [], 150.0, 63.0, 66.0))
        crop = clean.crop_for_span(_scan(samples), [], 150.0, 85.0, 88.0)
        self.assertIsNotNone(crop)
        self.assertGreaterEqual(crop[1], TOP_BAND[1] + TOP_BAND[3])


class WatermarkTests(unittest.TestCase):
    MARK = [0.47, 0.48, 0.06, 0.02]  # ©CLOUDPEAK, film 13 src_07 (#1295)

    def _samples(self, shots_with_mark=(0, 2, 5, 6), shots=8, seconds=4.0, caught=6):
        samples = []
        for k in range(int(shots * seconds * 2)):
            t = k / 2
            shot, index = int(t // seconds), k % int(seconds * 2)
            boxes = []
            if shot in shots_with_mark and index < caught:
                boxes.append([self.MARK[0] + 0.004 * (k % 2), self.MARK[1], self.MARK[2] - 0.006 * (k % 3), self.MARK[3]])
            samples.append((t, boxes))
        return samples, [seconds * n for n in range(1, shots)]

    def test_a_faint_mark_in_the_middle_of_shot_after_shot_is_a_watermark(self):
        samples, cuts = self._samples()
        self.assertEqual(clean.persistent(samples), [], "the middle of the frame is never a logo region")
        self.assertEqual(clean.recurring(samples), [], "nor a recurring tag's spot")
        (box, shots), = clean.stamps(samples, cuts)
        self.assertEqual(shots, 4)
        self.assertLessEqual(box[0], self.MARK[0])
        # No crop keeps the middle out: the source has no clean window, a physical_text stretch included.
        self.assertEqual(clean.runs(_scan(samples), cuts, 32.0), [])
        self.assertEqual(clean.runs(_scan(samples), cuts, 32.0, physical=[[0.0, 32.0]]), [])
        self.assertIsNone(clean.crop_for_span(_scan(samples), cuts, 32.0, 13.0, 15.0, physical=[[0.0, 32.0]]))
        # Before #1295 a physical_text stretch showed it, and the shots where the scan never caught it were clean.
        clear, _cuts = self._samples(shots_with_mark=())
        self.assertTrue(clean.runs(_scan(clear), cuts, 32.0))

    def test_a_sign_landing_on_one_spot_in_a_few_views_of_a_montage_is_not(self):
        # 27 shots of 6 s (film 13 src_02); a tower's sign falls on one spot in 3 of them, once each.
        samples, cuts = self._samples(shots_with_mark=(3, 11, 20), shots=27, seconds=6.0, caught=1)
        self.assertEqual(clean.stamps(samples, cuts), [])
        # Caught on most samples, but in 3 of 27 shots: still the scene, not the frame.
        samples, cuts = self._samples(shots_with_mark=(3, 11, 20), shots=27, seconds=6.0, caught=10)
        self.assertEqual(clean.stamps(samples, cuts), [])
        # Captions in the centred lower band come and go with speech: never a watermark.
        captions = [(k / 2, [[0.35, 0.86, 0.3, 0.06]] if k % 3 else []) for k in range(64)]
        self.assertEqual(clean.stamps(captions, [4.0 * n for n in range(1, 8)]), [])


class HandPickTests(unittest.TestCase):
    def test_a_hand_pick_without_a_clean_crop_says_so(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            _planned(run)
            plan = json.loads((run / visual.PLAN).read_text(encoding="utf-8"))
            plan["cinematic_framing_preset"] = "clean"
            write_json(run / visual.PLAN, plan)
            # No scan of src_02: no crop is known to clear its text, so the slice would show the full frame. A hard rule of
            # the clean film (ADR-0076): refused unless forced, and forced it still says so.
            refused = mcp_tools.replace_clip(run, "sc_003", 0, "src_02", 2.0)
            self.assertFalse(refused["applied"])
            self.assertIn("no_crop", refused["problems"][0]["reasons"])
            result = mcp_tools.replace_clip(run, "sc_003", 0, "src_02", 2.0, force=True)
            self.assertNotIn("crop", result["slice"])
            self.assertIn("warning", result)
            self.assertIn("no_crop", result["risks"][0]["reasons"])
            given = mcp_tools.replace_clip(run, "sc_003", 0, "src_02", 2.0, {"x": 0.0, "y": 0.0, "size": 0.9})
            self.assertNotIn("warning", given)


class McpReplaceTests(unittest.TestCase):
    """#1219: the repair is open to MCP as plan_visuals {replace}, and the activity pane names it and partial checks."""

    def call(self, server, run, arguments):
        return server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": "plan_visuals", "arguments": {"project": str(run), **arguments}}})

    def test_plan_visuals_replace_reaches_the_repair_and_returns_its_report(self):
        from engine.dubflow.mcp.server import TOOLS, Server

        schema = {tool["name"]: tool for tool in TOOLS}["plan_visuals"]["inputSchema"]["properties"]["replace"]
        self.assertEqual(schema["items"]["required"], ["scene_id", "index"])
        report = {"replaced": [{"scene_id": "sc_002", "index": 0}], "kept": [],
                  "skipped": [{"scene_id": "sc_001", "index": 0, "reason": visual.REPAIR_SKIPPED["hand"]}]}
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            _planned(run)
            server = Server(mcp_tools.Install(Path(temp), Path("ffmpeg"), Path("ffprobe"), Path(temp)),
                            roots=lambda: [run.parent.parent.resolve()], activity=False)
            wanted = [{"scene_id": "sc_002", "index": 0}, {"scene_id": "sc_001", "index": 0}]
            with mock.patch.object(Server, "_replan", return_value={"state": "COMPLETED", "message": "Đã thay 1 lát cắt",
                                                                    "repair": report}) as replan:
                reply = self.call(server, run, {"replace": wanted})
                self.assertFalse(reply["result"]["isError"], reply)
                self.assertEqual(replan.call_args.kwargs, {"repair": wanted})
                found = json.loads(reply["result"]["content"][0]["text"])
                self.assertEqual({key: found[key] for key in ("replaced", "kept", "skipped")}, report)
                self.assertTrue(found["next"].startswith("render_rough_cut"))
                # An empty list is a mistake, not a whole new plan.
                self.assertTrue(self.call(server, run, {"replace": []})["result"]["isError"])
                self.assertEqual(replan.call_count, 1)

    def test_activity_names_replacements_and_partial_checks(self):
        from engine.dubflow.mcp import activity
        from engine.dubflow.mcp.server import _summary, _text

        self.assertEqual(activity.label("plan_visuals", {"replace": [{"scene_id": "sc_001", "index": 0}] * 2}),
                         "Thay 2 lát cắt bằng cảnh sạch chưa dùng")
        self.assertEqual(activity.label("plan_visuals", {}), "Lập kế hoạch hình ảnh")
        self.assertEqual(activity.label("check_film", {"only_changed": True, "render": "v2"}), "Kiểm tra lại phần đã đổi của v2")
        self.assertEqual(activity.label("check_film", {"slices": [{"scene_id": "sc_001", "index": 0}]}),
                         "Kiểm tra lại phần đã đổi của bản nháp")
        self.assertEqual(activity.label("check_film", {}), "Kiểm tra từng khung hình của bản nháp")
        partial = {"mode": "partial", "summary": {"clean": True},
                   "partial": {"seconds": 11.0, "of": 957.2, "changed_slices": 3}}
        self.assertEqual(_summary("check_film", _text(partial)), "Kiểm tra lại 11/957 s quanh 3 lát đã đổi: sạch")
        self.assertEqual(_summary("check_film", _text({"mode": "full", "summary": {"clean": False}})),
                         "Kiểm tra toàn phim: có lỗi cần xem")


if __name__ == "__main__":
    unittest.main()
