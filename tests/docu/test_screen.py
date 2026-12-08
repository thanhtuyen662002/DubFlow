"""Screen tutorials (#1201, ADR-0071): recording with step marks, steps in order, slice speed, STEP banners, large captions."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from engine.dubflow.docu import edit_layers, intake, mcp_tools, motion, overlays, roughcut, screenrec, script, visual
from engine.dubflow.docu.project import DocuError, load_spec, spec_path, write_json
from engine.dubflow.media import encoders as h264
from engine.dubflow.mcp.server import TOOLS, _SOURCE

from test_mcp_cuts import _planned, _scene
from test_docu import make_run
from test_roughcut import _project
from test_stills import _still_project

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")
FFPROBE = os.environ.get("DUBFLOW_TEST_FFPROBE") or shutil.which("ffprobe")


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def wait(self, seconds: float) -> None:
        self.now += seconds


class Process:
    """FFmpeg recording: alive until it reads q (or dies at once when ``dies``), its Matroska file written."""

    def __init__(self, argv: list[str], *, dies: bool = False, empty: bool = False) -> None:
        self.argv, self.code, self.sent, self.terminated = argv, (1 if dies else None), b"", False
        self.stdin = self
        if not dies:
            Path(argv[-1]).write_bytes(b"" if empty else b"\x1a\x45\xdf\xa3matroska")

    def poll(self):
        return self.code

    def write(self, data: bytes) -> None:
        self.sent += data
        if data == b"q":
            self.code = 0

    def flush(self) -> None:
        pass

    def terminate(self) -> None:
        self.terminated, self.code = True, 1


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.base = Path(self.temp.name) / "Recordings"
        self.clock = Clock()
        self.spawned: list[Process] = []
        self.copies: list[list[str]] = []
        self.dying = {"h264_qsv"}
        self.copy_code = 0

        def spawn(argv):
            encoder = argv[argv.index("-c:v") + 1]
            process = Process(argv, dies=encoder in self.dying)
            self.spawned.append(process)
            return process

        def run(argv):
            self.copies.append(argv)
            if self.copy_code == 0:
                Path(argv[-1]).write_bytes(b"mp4")
            return self.copy_code
        self.recorder = screenrec.Recorder(Path("ffmpeg"), Path("ffprobe"), spawn=spawn, run=run, clock=self.clock,
                                           wait=self.clock.wait, encoders=("h264_qsv", "libopenh264"), duration=lambda video: 11.5)

    def tearDown(self):
        self.temp.cleanup()

    def test_a_recording_with_steps_becomes_a_screen_source(self):
        started = self.recorder.start(self.base, name="Dark mode", fps=25, mouse=False)
        # Quick Sync did not start: the next encoder records.
        self.assertEqual(started["encoder"], "libopenh264")
        self.assertEqual(len(self.spawned), 2)
        argv = self.spawned[-1].argv
        self.assertEqual(argv[argv.index("-f") + 1], "gdigrab")
        self.assertEqual(argv[argv.index("-framerate") + 1], "25")
        self.assertEqual(argv[argv.index("-draw_mouse") + 1], "0")
        self.assertEqual(argv[argv.index("-i") + 1], "desktop")
        self.assertEqual(argv[argv.index("-t") + 1], str(screenrec.MINUTES_DEFAULT * 60))
        self.assertEqual(argv[-3:-1], ["-f", "matroska"])
        self.assertEqual(Path(argv[-1]).name, screenrec.RAW)
        for part in h264.rate_args("libopenh264", screenrec.BITRATE):
            self.assertIn(part, argv)
        folder = Path(started["folder"])
        self.assertEqual(folder.parent, self.base)
        self.assertTrue(folder.name.startswith("Dark mode "))
        with self.assertRaises(DocuError):
            self.recorder.start(self.base, name="Again")
        self.clock.now += 3
        self.assertEqual(self.recorder.mark("  Open   Settings "), {"step": 1, "at": 5.0, "label": "Open Settings"})
        self.clock.now += 3
        self.recorder.mark("Turn on dark mode")
        with self.assertRaises(DocuError):
            self.recorder.mark("   ")
        status = self.recorder.status()
        self.assertTrue(status["recording"])
        self.assertEqual((status["seconds"], status["fps"], status["mouse"]), (8.0, 25, False))
        self.assertEqual([step["label"] for step in status["steps"]], ["Open Settings", "Turn on dark mode"])
        self.clock.now += 4
        stopped = self.recorder.stop()
        self.assertEqual(self.spawned[-1].sent, b"q")
        self.assertFalse(self.spawned[-1].terminated)
        # Recorded 12 s on the clock, 11.5 s in the file: the marks move back by the half second FFmpeg took to start.
        self.assertEqual(stopped["steps"], [{"at": 4.5, "label": "Open Settings"}, {"at": 7.5, "label": "Turn on dark mode"}])
        video = folder / screenrec.VIDEO
        self.assertEqual(stopped["video"], str(video))
        self.assertTrue(video.is_file())
        self.assertFalse((folder / screenrec.RAW).exists())
        self.assertEqual(self.copies[0][self.copies[0].index("-c") + 1], "copy")
        steps = (folder / screenrec.STEPS).read_text(encoding="utf-8")
        self.assertEqual(steps, "1\n00:00:04,500 --> 00:00:07,500\nStep 1: Open Settings\n\n"
                                "2\n00:00:07,500 --> 00:00:11,500\nStep 2: Turn on dark mode\n")
        info = json.loads((folder / screenrec.INFO).read_text(encoding="utf-8"))
        self.assertEqual((info["kind"], info["title"], info["video"], info["seconds"], info["area"], info["fps"]),
                         ("screen", "Dark mode", screenrec.VIDEO, 11.5, "desktop", 25))
        self.assertEqual(stopped["source"], {"video": str(video), "kind": "screen", "title": "Dark mode",
                                             "subtitles": str(folder / screenrec.STEPS)})
        self.assertEqual(self.recorder.status(), {"recording": False, "last": {"video": str(video), "seconds": 11.5,
                                                                               "steps": stopped["steps"]}})
        with self.assertRaises(DocuError):
            self.recorder.stop()
        with self.assertRaises(DocuError):
            self.recorder.mark("late")

    def test_requests_are_checked(self):
        for bad in ({"area": "screen"}, {"fps": 2}, {"fps": 61}, {"fps": True}, {"max_minutes": 0}, {"max_minutes": 121},
                    {"mouse": "yes"}, {"area": "region", "region": [0, 0, 10, 10]}, {"area": "region", "region": [0, 0, 640]},
                    {"area": "region", "region": [0, 0, 640.5, 480]}, {"area": "window", "window": ""},
                    {"area": "window", "window": "a\nb"}):
            with self.subTest(bad=bad), self.assertRaises(DocuError):
                self.recorder.start(self.base, **bad)
        self.assertEqual(self.spawned, [])
        with self.assertRaises(DocuError):
            self.recorder.mark("Open Settings")

    def test_a_region_and_a_window(self):
        started = self.recorder.start(self.base, area="region", region=[10, 20, 801, 601], name="Region")
        self.assertEqual(started["region"], [10, 20, 800, 600], "even sides")
        argv = self.spawned[-1].argv
        self.assertEqual(argv[argv.index("-offset_x") + 1:argv.index("-offset_x") + 6], ["10", "-offset_y", "20", "-video_size", "800x600"])
        self.recorder.stop()
        with mock.patch.object(screenrec, "windows", return_value=[{"title": "Cài đặt", "x": 0, "y": 0, "width": 800, "height": 600}]):
            with self.assertRaises(DocuError):
                self.recorder.start(self.base, area="window", window="Notepad", name="Window")
            self.recorder.start(self.base, area="window", window="Cài đặt", name="Window")
        argv = self.spawned[-1].argv
        self.assertEqual(argv[argv.index("-i") + 1], "title=Cài đặt")

    def test_no_encoder_starts(self):
        self.dying = {"h264_qsv", "libopenh264"}
        with self.assertRaises(DocuError) as caught:
            self.recorder.start(self.base, name="Broken")
        self.assertIn("h264_qsv, libopenh264", str(caught.exception))

    def test_a_failed_copy_keeps_the_matroska_file(self):
        self.copy_code = 1
        self.recorder.start(self.base, name="Kept")
        stopped = self.recorder.stop()
        self.assertTrue(stopped["video"].endswith(screenrec.RAW))
        self.assertNotIn("subtitles", stopped["source"])
        self.assertFalse(Path(stopped["video"]).with_name(screenrec.VIDEO).exists())

    def test_a_recording_that_ended_by_itself_is_saved_before_the_next(self):
        first = self.recorder.start(self.base, name="First")
        self.spawned[-1].code = 0  # its length limit
        self.assertFalse(self.recorder.status()["recording"])
        with self.assertRaises(DocuError):
            self.recorder.mark("late")
        self.recorder.start(self.base, name="Second")
        self.assertTrue((Path(first["folder"]) / screenrec.INFO).is_file())
        # One that left an empty file does not block the next either.
        self.spawned[-1].code = 0
        Path(self.spawned[-1].argv[-1]).write_bytes(b"")
        self.recorder.start(self.base, name="Third")
        self.assertIn("rỗng", self.recorder.last["error"])
        self.assertTrue(self.recorder.status()["recording"])

    def test_a_folder_with_files_is_not_reused(self):
        with mock.patch.object(screenrec.time, "strftime", return_value="20261208-101500"):
            self.recorder.start(self.base, name="Same")
            self.recorder.stop()
            with self.assertRaises(DocuError):
                self.recorder.start(self.base, name="Same")

    def test_a_process_that_ignores_q_is_ended(self):
        self.recorder.start(self.base, name="Stubborn")
        self.clock.now += 9.5
        self.recorder.mark("One")
        process = self.spawned[-1]
        process.write = lambda data: None
        stopped = self.recorder.stop()
        self.assertTrue(process.terminated)
        # The recording ended when it was asked to stop, not 30 s later when FFmpeg was ended: 0 s delay, mark kept.
        self.assertEqual(stopped["steps"], [{"at": 11.5, "label": "One"}])

    def test_names_and_steps(self):
        self.assertEqual(screenrec._name("a/b:c*d"), "a b c d")
        self.assertEqual(screenrec._name("Cài đặt Wi-Fi"), "Cài đặt Wi-Fi")
        self.assertEqual(screenrec._name(" .. "), "Ghi man hinh")
        self.assertEqual(len(screenrec._name("x" * 200)), screenrec.NAME_CHARS)
        srt = screenrec.steps_srt([{"at": 0.0, "label": "A"}, {"at": 0.02, "label": "B"}, {"at": 3.0, "label": "C"}], 5.0)
        self.assertEqual(srt, "1\n00:00:00,020 --> 00:00:03,000\nStep 2: B\n\n2\n00:00:03,000 --> 00:00:05,000\nStep 3: C\n")
        self.assertEqual(screenrec.capture_args("desktop", fps=30, mouse=True),
                         ["-f", "gdigrab", "-framerate", "30", "-draw_mouse", "1", "-i", "desktop"])
        self.assertTrue(str(screenrec.default_folder()).endswith(os.path.join("Videos", "DubFlow Recordings")))


def _plan(slices=None, *, start=0.0, end=10.0):
    return {"sources": [{"id": "scr", "duration": 60.0}, {"id": "src_01", "duration": 30.0}],
            "scenes": [{"scene_id": "sc_001", "start": start, "end": end,
                        "slices": slices or [{"source_id": "src_01", "start": 0.0, "end": end - start, "at": start,
                                              "duration": end - start, "tier": 1}]}]}


def _script(*refs):
    return {"chapters": [{"scenes": [{"scene_id": "sc_001", "matched_source_refs": [
        {"source_id": source, "start": a, "end": b} for source, a, b in refs]}]}]}


def _pieces(plan):
    return [(p["source_id"], p["start"], p["end"], p["at"], p["duration"], p["speed"]) for p in plan["scenes"][0]["slices"]]


class StepOrderTests(unittest.TestCase):
    def test_cited_steps_play_in_order_at_the_speed_that_fits(self):
        plan = _plan()
        warnings = visual.step_order(plan, _script(("scr", 5, 15), ("src_01", 0, 5), ("scr", 20, 30)), {"scr"})
        self.assertEqual(warnings, [])
        self.assertEqual(_pieces(plan), [("scr", 5.0, 15.0, 0.0, 5.0, 2.0), ("scr", 20.0, 30.0, 5.0, 5.0, 2.0)])
        self.assertTrue(all(piece["step"] and piece["tier"] == 0 for piece in plan["scenes"][0]["slices"]))

    def test_too_much_is_cut_at_three_times(self):
        plan = _plan(start=12.0, end=22.0)
        warnings = visual.step_order(plan, _script(("scr", 0, 20), ("scr", 30, 50)), {"scr"})
        self.assertEqual(_pieces(plan), [("scr", 0.0, 20.0, 12.0, 6.667, 3.0), ("scr", 30.0, 40.0, 18.667, 3.333, 3.0)])
        self.assertEqual(len(warnings), 1)
        self.assertIn("3 lần", warnings[0])

    def test_too_little_is_slowed_to_half_and_holds(self):
        plan = _plan()
        visual.step_order(plan, _script(("scr", 5, 7)), {"scr"})
        self.assertEqual(_pieces(plan), [("scr", 5.0, 7.0, 0.0, 10.0, 0.5)])

    def test_a_range_past_the_recording_is_clipped(self):
        plan = _plan()
        visual.step_order(plan, _script(("scr", 55, 80)), {"scr"})
        self.assertEqual(_pieces(plan), [("scr", 55.0, 60.0, 0.0, 10.0, 0.5)])

    def test_maps_and_plain_footage_keep_their_plan(self):
        drawn = [{"source_id": "src_01", "start": 0.0, "end": 10.0, "at": 0.0, "duration": 10.0, "kind": "map"}]
        plan = _plan([dict(drawn[0])])
        warnings = visual.step_order(plan, _script(("scr", 0, 10)), {"scr"})
        self.assertEqual(plan["scenes"][0]["slices"], drawn)
        self.assertIn("bản đồ", warnings[0])
        plain = _plan()
        before = json.loads(json.dumps(plain))
        self.assertEqual(visual.step_order(plain, _script(("scr", 0, 10)), set()), [])
        self.assertEqual(visual.step_order(plain, _script(("src_01", 0, 10)), {"scr"}), [])
        self.assertEqual(plain, before)


class SpeedTests(unittest.TestCase):
    def test_checked_speed(self):
        self.assertIsNone(visual.checked_speed(None))
        self.assertIsNone(visual.checked_speed(1))
        self.assertEqual(visual.checked_speed(2), 2.0)
        self.assertEqual(visual.checked_speed(0.25), 0.25)
        for bad in (0.2, 4.5, True, "2"):
            with self.subTest(bad=bad), self.assertRaises(DocuError):
                visual.checked_speed(bad)

    def _run(self, temp: Path) -> Path:
        run, _spec, _plan = _project(temp)
        plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
        plan["sources"][0]["duration"] = plan["sources"][1]["duration"] = 20.0
        plan["scenes"][0]["start"], plan["scenes"][0]["end"] = 0.0, 6.0
        write_json(run / "visual_plan.json", plan)
        return run

    def test_a_slice_speed_is_set_kept_and_given_back(self):
        with TemporaryDirectory() as temp:
            run = self._run(Path(temp))
            with self.assertRaises(DocuError):
                visual.set_motion(run, "sc_001", 0)
            chosen = visual.set_motion(run, "sc_001", 0, speed=2)
            self.assertEqual((chosen["speed"], chosen["start"], chosen["end"], chosen["motion"]), (2.0, 1.0, 7.0, None))
            saved = visual.load_overrides(run)["motions"]
            self.assertEqual(saved, {"sc_001": {"0": {"speed": 2.0, "source_id": "src_01"}}})
            both = visual.set_motion(run, "sc_001", 0, {"preset": "zoom_in"})
            self.assertEqual((both["speed"], both["motion"]["preset"]), (2.0, "zoom_in"), "a motion keeps the speed")
            # A new plan gets both back on the slice that still shows src_01.
            fresh = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
            fresh["scenes"][0]["slices"][0] = {"source_id": "src_01", "start": 1.0, "end": 4.0, "at": 0.0, "duration": 3.0}
            self.assertEqual(visual.apply_motions(run, fresh), [])
            piece = fresh["scenes"][0]["slices"][0]
            self.assertEqual((piece["speed"], piece["start"], piece["end"], piece["duration"], piece["motion"]["preset"]),
                             (2.0, 1.0, 7.0, 3.0, "zoom_in"))
            # Its own pace again: it reads its own length.
            back = visual.set_motion(run, "sc_001", 0, speed=None)
            self.assertEqual((back["speed"], back["start"], back["end"]), (1.0, 1.0, 4.0))
            self.assertNotIn("speed", visual.load_overrides(run)["motions"]["sc_001"]["0"])
            # Near its source's end it starts earlier; past its source's length it is refused.
            plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
            plan["scenes"][0]["slices"][1].update({"start": 17.0, "end": 20.0})
            write_json(run / "visual_plan.json", plan)
            moved = visual.set_motion(run, "sc_001", 1, speed=2)
            self.assertEqual((moved["start"], moved["end"]), (14.0, 20.0))
            self.assertEqual(visual.set_motion(run, "sc_001", 1, speed=4.0)["start"], 8.0)
            plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
            plan["sources"][1]["duration"] = 10.0
            write_json(run / "visual_plan.json", plan)
            with self.assertRaises(DocuError):
                visual.set_motion(run, "sc_001", 1, speed=4.0)
            with self.assertRaises(DocuError):
                visual.set_motion(run, "sc_001", 1, speed=5)

    def test_a_still_has_no_speed(self):
        with TemporaryDirectory() as temp:
            run, _spec = _still_project(Path(temp))
            with self.assertRaises(DocuError):
                visual.set_motion(run, "sc_001", 1, speed=2)

    def test_hand_cuts_carry_speed(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            _planned(run)
            mcp_tools.edit_scene_cuts(run, [{"scene_id": "sc_001", "cuts": [
                {"source_id": "src_01", "start": 10, "length": 2, "speed": 2},
                {"source_id": "src_02", "start": 5, "motion": {"preset": "pan_left"}}]}])
            first, second = _scene(run, "sc_001")["slices"]
            self.assertEqual((first["start"], first["end"], first["duration"], first["speed"]), (10.0, 14.0, 2.0, 2.0))
            self.assertEqual(second["motion"]["preset"], "pan_left")
            self.assertNotIn("speed", second)
            with self.assertRaises(DocuError):
                mcp_tools.edit_scene_cuts(run, [{"scene_id": "sc_001", "cuts": [{"source_id": "src_01", "start": 10, "speed": 9}]}])

    def test_a_planned_step_keeps_its_range_in_a_hand_cut(self):
        scene = {"scene_id": "sc_001", "start": 0.0, "end": 10.0}
        planned = {"source_id": "scr", "start": 5.0, "end": 7.0, "at": 0.0, "duration": 6.0, "speed": 0.5, "step": True, "tier": 0}
        pieces = visual._edited_scene(scene, [{"source_id": "scr", "start": 5.0, "at": 0.0, "from": ["sc_001", 0]},
                                              {"source_id": "src_01", "start": 0.0, "at": 6.0}],
                                      {("sc_001", 0): planned}, {"scr": 60.0, "src_01": 30.0})
        self.assertEqual((pieces[0]["start"], pieces[0]["end"], pieces[0]["speed"], pieces[0]["step"]), (5.0, 7.0, 0.5, True))
        self.assertNotIn("speed", pieces[1])


class RenderTests(unittest.TestCase):
    def test_paced_and_screen_graphs(self):
        graph = "[0:v]scale=1920:1080,fps=30[video]"
        self.assertEqual(roughcut.paced(graph, 2.0, 90),
                         "[0:v]setpts=(PTS-STARTPTS)/2.0000,tpad=stop_mode=clone:stop_duration=3.000,scale=1920:1080,fps=30[video]")
        for bad in ("[1:v]scale=2:2[video]", "[0:v]scale=2:2[out]"):
            with self.assertRaises(ValueError):
                roughcut.paced(bad, 2.0, 90)
        screen = roughcut.screen_filter(1280, 1024, frames=90)
        self.assertTrue(screen.startswith("[0:v]scale=1920:1080:force_original_aspect_ratio=decrease"))
        self.assertIn(f"pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color={roughcut.SCREEN_PAD}", screen)
        self.assertNotIn(roughcut.LOOK, screen)
        self.assertNotIn("drawbox", screen)
        barred = roughcut.screen_filter(1280, 1024, frames=90, bar=138, labels="slice-0001.ass", matrix="bt601",
                                        moved={"preset": "zoom_in", "amount": 0.5, "ease": "smooth"})
        self.assertTrue(barred.startswith(f"[0:v]{roughcut.TO_BT709},scale=1920:804:"))
        self.assertIn(motion.video_step({"preset": "zoom_in", "amount": 0.5, "ease": "smooth"}, 90), barred)
        self.assertLess(barred.index("drawbox"), barred.index("subtitles=slice-0001.ass"))
        argv = roughcut.slice_argv(Path("ffmpeg"), Path("a.mp4"), 1.0, 90, graph, "libx264", Path("out.mp4"), 6.0)
        self.assertLess(argv.index("-t"), argv.index("-i"))
        self.assertEqual(argv[argv.index("-t") + 1], "6.000000")
        self.assertNotIn("-t", roughcut.slice_argv(Path("ffmpeg"), Path("a.mp4"), 1.0, 90, graph, "libx264", Path("out.mp4")))

    def test_a_film_with_a_sped_slice_and_a_screen_recording(self):
        with TemporaryDirectory() as temp:
            run, _spec, _plan = _project(Path(temp))
            value = json.loads(spec_path(run).read_text(encoding="utf-8"))
            value["sources"][1]["kind"] = "screen"
            write_json(spec_path(run), value)
            spec = load_spec(spec_path(run))
            plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
            plan["scenes"][0]["slices"][0].update({"end": 7.0, "duration": 3.0, "speed": 2.0})
            write_json(run / "visual_plan.json", plan)
            calls = []

            def runner(argv, cwd, cancelled):
                calls.append(argv)
                Path(cwd, Path(argv[-1]).name).write_bytes(b"mp4")
            result = roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: (1280, 1024), ffmpeg_runner=runner)
            self.assertEqual(result["state"], "COMPLETED", result)
            sped, screen = [argv for argv in calls if "-frames:v" in argv and "-filter_complex" in argv]
            self.assertEqual(sped[sped.index("-t") + 1], "6.000000")
            self.assertIn("[0:v]setpts=(PTS-STARTPTS)/2.0000,tpad=stop_mode=clone:stop_duration=3.000,",
                          sped[sped.index("-filter_complex") + 1])
            self.assertNotIn("-t", screen)
            graph = screen[screen.index("-filter_complex") + 1]
            self.assertIn(roughcut.SCREEN_PAD, graph)
            self.assertNotIn(roughcut.LOOK, graph)
            receipt = json.loads((run / ".dubflow-work/render/slice-0001.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["key"]["span"], 6.0)
            self.assertNotIn("span", json.loads((run / ".dubflow-work/render/slice-0002.json").read_text(encoding="utf-8"))["key"])


STEPS_SCRIPT = {"chapters": [{"chapter_type": "HOW", "scenes": [
    {"scene_id": "sc_001", "on_screen_graphic": {"type": "STEP", "title": "Open Settings", "value": "", "subtext": ""}},
    {"scene_id": "sc_002", "on_screen_graphic": {"type": "STEP", "title": "Tap Display and brightness, then turn on Dark mode",
                                                 "value": "7"}},
    {"scene_id": "sc_003", "on_screen_graphic": {"type": "STEP", "title": "", "value": ""}}]}]}
STEPS_TIMELINE = {"scenes": [{"scene_id": "sc_001", "start": 0.0, "end": 4.0}, {"scene_id": "sc_002", "start": 4.0, "end": 9.0, "slot_end": 9.5},
                             {"scene_id": "sc_003", "start": 9.5, "end": 12.0}]}


class GraphicTests(unittest.TestCase):
    def test_step_banners_for_the_whole_scene(self):
        events = overlays.graphic_events(STEPS_SCRIPT, STEPS_TIMELINE, 0)
        self.assertEqual([(event.style, event.text) for event in events],
                         [("StepTag", "STEP 1"), ("StepText", "Open Settings"), ("StepTag", "STEP 7"),
                          ("StepText", "Tap Display and brightness,\nthen turn on Dark mode"), ("StepTag", "STEP 3")])
        self.assertEqual((events[0].start, events[0].end, events[0].pos, events[1].pos), (0.2, 4.0, (72, 44), (72, 128)))
        self.assertEqual((events[2].start, events[2].end), (4.2, 9.5))
        barred = overlays.graphic_events(STEPS_SCRIPT, STEPS_TIMELINE, 138, language="de")
        self.assertEqual((barred[0].text, barred[0].pos), ("SCHRITT 1", (72, 182)))
        styles = overlays.styles(0)
        for name in ("CaptionLarge", "StepTag", "StepText"):
            self.assertIn(f"Style: {name},", styles)
        # The Chữ page lists each banner as one text.
        items = edit_layers.text_items(events)
        self.assertEqual([item["kind"] for item in items], ["step", "step", "step"])

    def test_step_lines(self):
        self.assertEqual(overlays.step_lines("Open Settings"), "Open Settings")
        self.assertEqual(overlays.step_lines("x" * 50), "x" * 50)
        long = "Tap Display and brightness, then turn on Dark mode"
        broken = overlays.step_lines(long)
        self.assertEqual(broken.replace("\n", " "), long)
        self.assertTrue(all(len(line) <= overlays.STEP_LINE_CHARS for line in broken.split("\n")))

    def test_large_captions(self):
        srt = "1\n00:00:01,000 --> 00:00:02,500\nHello\n"
        self.assertEqual(overlays.caption_events(srt)[0].style, "Caption")
        large = overlays.caption_events(srt, "large")
        self.assertEqual((large[0].style, large[0].start, large[0].end), ("CaptionLarge", 1.0, 2.5))
        self.assertEqual(overlays.clear_spans(large, [(0.0, 5.0)]), large, "captions stay over full-screen graphics")
        with TemporaryDirectory() as temp:
            run = Path(temp)
            self.assertEqual(overlays.load_options(run)["caption_size"], "normal")
            overlays.save_options(run, caption_size="large")
            self.assertEqual(overlays.load_options(run)["caption_size"], "large")
            with self.assertRaises(DocuError):
                overlays.save_options(run, caption_size="huge")

    def test_a_step_value_is_not_a_figure(self):
        self.assertIn("STEP", script.GRAPHIC_TYPES)


@unittest.skipUnless(FFMPEG and FFPROBE, "needs FFmpeg")
class IntakeTests(unittest.TestCase):
    def test_a_recording_and_a_silent_video_need_no_speech_recognition(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            folder = base / "Dark mode 20261208-101500"
            folder.mkdir()
            recording = folder / screenrec.VIDEO
            silent = base / "silent.mp4"
            for path in (recording, silent):
                subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=4",
                                "-pix_fmt", "yuv420p", str(path)], check=True, capture_output=True)
            (folder / screenrec.STEPS).write_text("1\n00:00:00,500 --> 00:00:03,000\nStep 1: Open Settings\n", encoding="utf-8")
            write_json(folder / screenrec.INFO, {"schema_version": 1, "kind": "screen", "title": "Dark mode", "video": screenrec.VIDEO})
            self.assertFalse(intake.has_audio(Path(FFPROBE), silent))
            self.assertIsNone(intake.has_audio(base / "missing-ffprobe.exe", silent))

            def recognise(*args, **kwargs):
                raise AssertionError("no speech recognition")
            made = intake.create_project(title="Dark mode", topic="", target_minutes=3, framing="none", burn_end_credits=False,
                                         sources=[{"video": str(recording)}, {"video": str(silent)}], app_root=base, model_root=base,
                                         ffmpeg=Path(FFMPEG), ffprobe=Path(FFPROBE), base=base, recognise=recognise)
            spec = load_spec(spec_path(Path(made["project"])))
            self.assertEqual([source.kind for source in spec.sources], ["screen", "video"])
            self.assertEqual(spec.sources[0].title, "Dark mode")
            self.assertEqual(spec.sources[0].transcript, folder / screenrec.STEPS)
            self.assertEqual(json.loads(spec.sources[1].transcript.read_text(encoding="utf-8"))["speech"], False)
            self.assertTrue(any("src_02: video không có tiếng" in note for note in made["notes"]))
            # A screen source is a video, never a picture.
            for bad in ({"image": str(base / "x.png"), "kind": "screen"}, {"video": str(silent), "kind": "film"}):
                with self.subTest(bad=bad), self.assertRaises(DocuError):
                    intake._check_sources([bad])


class ToolTests(unittest.TestCase):
    def test_the_mcp_tools(self):
        tools = {tool["name"]: tool["inputSchema"] for tool in TOOLS}
        record = tools["record_screen"]
        self.assertEqual(record["properties"]["action"]["enum"], ["start", "mark", "stop", "status", "windows"])
        self.assertEqual(record["required"], ["action"])
        self.assertEqual(record["properties"]["fps"]["maximum"], screenrec.FPS_MAX)
        moved = tools["set_slice_motion"]
        self.assertNotIn("motion", moved["required"])
        self.assertEqual(moved["properties"]["speed"]["type"], ["number", "null"])
        self.assertEqual((moved["properties"]["speed"]["minimum"], moved["properties"]["speed"]["maximum"]), visual.SPEED_RANGE)
        cut = tools["edit_scene_cuts"]["properties"]["scenes"]["items"]["properties"]["cuts"]["items"]
        self.assertIn("speed", cut["properties"])
        self.assertEqual(tools["set_render_options"]["properties"]["caption_size"]["enum"], list(overlays.CAPTION_SIZES))
        self.assertIn("screen", _SOURCE["properties"]["kind"]["enum"])


if __name__ == "__main__":
    unittest.main()
