"""Still images as sources and per-slice motion (#1199, ADR-0071)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import intake, motion, roughcut, stills, visual
from engine.dubflow.docu.project import DocuError, load_spec, spec_path, work_dir, write_json
from engine.dubflow.mcp.server import TOOLS, _SOURCE

from test_roughcut import _project

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")
FFPROBE = os.environ.get("DUBFLOW_TEST_FFPROBE") or shutil.which("ffprobe")


def encoders() -> tuple[str, ...]:
    """The CPU H.264 encoders the test FFmpeg has: the bundled one has OpenH264, a system one usually libx264."""
    names = subprocess.run([FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    return tuple(name for name in ("libx264", "libopenh264", "h264_mf") if f" {name} " in names)


def picture(path: Path, width: int, height: int) -> Path:
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={width}x{height}:d=1", "-frames:v", "1", str(path)],
                   check=True, capture_output=True)
    return path


class MotionTests(unittest.TestCase):
    def test_checked_fills_defaults_and_refuses_nonsense(self):
        self.assertIsNone(motion.checked(None))
        self.assertEqual(motion.checked({"preset": "zoom_in"}), {"preset": "zoom_in", "ease": "smooth"})
        self.assertEqual(motion.checked({"preset": "pan_up", "amount": 0.2, "focus": [0.5, 0.3], "ease": "linear", "start": 1, "length": 2}),
                         {"preset": "pan_up", "amount": 0.2, "focus": [0.5, 0.3], "ease": "linear", "start": 1.0, "length": 2.0})
        self.assertEqual(motion.checked({"to": {"x": 0.7, "y": 0.3, "zoom": 2}}),
                         {"from": {"x": 0.5, "y": 0.5, "zoom": 1.0}, "to": {"x": 0.7, "y": 0.3, "zoom": 2.0}, "ease": "smooth"})
        for bad in ({"preset": "spin"}, {"preset": "zoom_in", "amount": motion.MAX_AMOUNT + 0.01}, {"preset": "zoom_in", "focus": [2, 0]},
                    {"to": {"x": 0.5, "y": 0.5, "zoom": motion.MAX_ZOOM + 1}}, {"preset": "none", "from": {}}, {"ease": "bounce"},
                    {"preset": "zoom_in", "length": 0}, {"preset": "zoom_in", "amount": True}, [], "zoom_in", {}):
            with self.assertRaises(motion.MotionError, msg=bad):
                motion.checked(bad)

    def test_the_planner_moves_by_shape(self):
        self.assertEqual(motion.auto(6000, 2000, 0)["preset"], "pan_right")
        self.assertEqual(motion.auto(6000, 2000, 1)["preset"], "pan_left")
        tall = motion.auto(1200, 1800, 3)
        self.assertEqual((tall["preset"], tall["focus"]), ("pan_up", [0.5, 0.4]))
        self.assertEqual([motion.auto(3000, 2000, n)["preset"] for n in range(5)], [*motion.CYCLE, motion.CYCLE[0]])
        self.assertTrue(all(motion.auto(3000, 2000, n)["amount"] == motion.STILL_AMOUNT for n in range(4)))

    def test_windows_stay_inside_the_picture(self):
        bounds = (0.0, 0.0, 3000.0, 2000.0)
        for preset in motion.PRESETS:
            for focus in ([0.0, 0.0], [0.5, 0.5], [1.0, 1.0]):
                for amount in (0.0, 0.12, motion.MAX_AMOUNT):
                    for x, y, w in motion.windows({"preset": preset, "amount": amount, "focus": focus}, bounds):
                        h = w / motion.WIDE
                        self.assertGreaterEqual(x - w / 2, -1e-6, (preset, focus))
                        self.assertLessEqual(x + w / 2, 3000 + 1e-6, (preset, focus))
                        self.assertGreaterEqual(y - h / 2, -1e-6, (preset, focus))
                        self.assertLessEqual(y + h / 2, 2000 + 1e-6, (preset, focus))
        wide, tight = motion.windows({"preset": "zoom_in", "amount": 0.12}, bounds)
        self.assertAlmostEqual(wide[2], 3000)
        self.assertAlmostEqual(tight[2], 3000 / 1.12)
        start, end = motion.windows({"preset": "pan_right", "amount": 0.12}, (0.0, 0.0, 6000.0, 2000.0))
        self.assertLess(start[0], end[0])
        self.assertAlmostEqual(end[0] - start[0], motion.PAN_TRAVEL * start[2], msg="a pan along a panorama crosses part of it")
        up = motion.windows({"preset": "pan_up", "amount": 0.12}, (0.0, 0.0, 1200.0, 1800.0))
        self.assertGreater(up[0][1], up[1][1], "up ends higher")
        boxed = motion.windows({"from": {"x": 0.0, "y": 0.0, "zoom": 2.0}, "to": {"x": 1.0, "y": 1.0, "zoom": 4.0}}, bounds)
        self.assertAlmostEqual(boxed[0][2], 1500)
        self.assertAlmostEqual(boxed[0][0], 750, msg="pushed back inside")

    def test_still_graph_draws_from_the_picture(self):
        graph = motion.still_graph(3000, 2000, {"preset": "zoom_in", "amount": 0.12, "ease": "smooth"}, 90, after="fps=30")
        self.assertTrue(graph.startswith("[0:v]crop=3000:1"))
        self.assertIn(":d=91:", graph, "one spare frame for the rate filter")
        self.assertIn("out_color_matrix=bt709", graph)
        self.assertTrue(graph.endswith(",fps=30[video]"))
        still = motion.still_graph(3000, 2000, {"preset": "none"}, 30)
        self.assertNotIn("pow(", still)
        self.assertFalse(motion.moves({"preset": "none"}))
        self.assertFalse(motion.moves({"from": {"x": 0.5, "y": 0.5, "zoom": 1}, "to": {"x": 0.5, "y": 0.5, "zoom": 1}}))
        self.assertTrue(motion.moves({"preset": "zoom_out"}))
        step = motion.video_step({"preset": "zoom_in", "amount": 0.5, "start": 0.3, "length": 0.8}, 60)
        self.assertTrue(step.startswith("fps=30,scale=3840:2160,zoompan=z='3840/("))
        self.assertIn("(on/30-0.3)/0.800000", step)

    @unittest.skipUnless(FFMPEG, "ffmpeg not available")
    def test_a_real_still_slice_has_every_frame_and_no_border(self):
        with TemporaryDirectory() as temp:
            image = picture(Path(temp) / "tall.png", 1200, 1800)
            out = Path(temp) / "slice.mp4"
            graph = roughcut.still_graph(1200, 1800, motion.auto(1200, 1800, 0), frames=45, crop=None, labels=None, bar=0)
            encoder = encoders()[0]
            subprocess.run(roughcut.still_argv(Path(FFMPEG), image, 45, graph, encoder, out), check=True, capture_output=True)
            frames = subprocess.run([FFMPEG, "-v", "error", "-i", str(out), "-vf", "crop=8:8:0:0,scale=1:1", "-f", "rawvideo",
                                     "-pix_fmt", "gray", "-"], capture_output=True).stdout
            self.assertEqual(len(frames), 45)
            self.assertGreater(min(frames), 20, "the padding never shows in a corner")


class SpecTests(unittest.TestCase):
    def test_a_still_source_in_the_spec(self):
        with TemporaryDirectory() as temp:
            run, _spec, _plan = _project(Path(temp))
            value = json.loads(spec_path(run).read_text(encoding="utf-8"))
            value["sources"][1].update({"kind": "still", "image": str(Path(temp) / "photo.jpg")})
            write_json(spec_path(run), value)
            source = load_spec(spec_path(run)).sources[1]
            self.assertEqual((source.kind, source.image.name), ("still", "photo.jpg"))
            self.assertEqual(load_spec(spec_path(run)).sources[0].kind, "video")
            for change in ({"kind": "still", "image": None}, {"kind": "still"}, {"kind": "clip"}, {"kind": "video", "image": "C:/a.jpg"},
                           {"kind": "still", "image": str(Path(temp) / "photo.gif")}, {"extra": 1}):
                broken = json.loads(json.dumps(value))
                broken["sources"][1].pop("image", None)
                broken["sources"][1].pop("kind", None)
                broken["sources"][1].update({key: item for key, item in change.items() if item is not None or key != "image"})
                write_json(spec_path(run), broken)
                with self.assertRaises(DocuError, msg=change):
                    load_spec(spec_path(run))


class PrepareTests(unittest.TestCase):
    def test_sizes_are_checked(self):
        self.assertEqual(stills.checked_size(1920, 1080, "a.jpg"), [])
        self.assertTrue(stills.checked_size(800, 600, "a.jpg"))
        with self.assertRaises(DocuError):
            stills.checked_size(300, stills.MIN_SIDE - 1, "a.jpg")
        with self.assertRaises(DocuError):
            stills.checked_size(20_000, 8_000, "a.jpg")

    def test_caption_is_the_description_on_a_word(self):
        self.assertEqual(stills.caption("  Leipzig,\n9 October 1989 "), "Leipzig, 9 October 1989")
        long = stills.caption("word " * 200)
        self.assertLessEqual(len(long), stills.DESCRIPTION_CHARS + 1)
        self.assertTrue(long.endswith("word…"))

    @unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe not available")
    def test_prepare_makes_the_clip_once(self):
        with TemporaryDirectory() as temp:
            run = Path(temp) / "run"
            work_dir(run).mkdir(parents=True)
            image = picture(Path(temp) / "photo.jpg", 3000, 2000)
            calls = []

            def runner(argv):
                calls.append(argv)
                return subprocess.run(argv, capture_output=True).returncode
            made = stills.prepare(run, "src_03", image, ffmpeg=Path(FFMPEG), ffprobe=Path(FFPROBE), description="Leipzig, 1989",
                                  encoders=("no_such_encoder", *encoders()), runner=runner)
            self.assertEqual((made["width"], made["height"], made["notes"]), (3000, 2000, []))
            self.assertEqual(len(calls), 2, "the first encoder failed, the next one worked")
            probe = json.loads(subprocess.run([FFPROBE, "-v", "error", "-show_entries", "stream=width,height:format=duration", "-of", "json",
                                               str(made["video"])], capture_output=True, text=True).stdout)
            self.assertEqual((probe["streams"][0]["width"], probe["streams"][0]["height"]), (1920, 1080))
            self.assertAlmostEqual(float(probe["format"]["duration"]), stills.CLIP_SECONDS, places=1)
            self.assertEqual(made["transcript"].read_text(encoding="utf-8"), "1\n00:00:00,000 --> 00:00:08,000\nLeipzig, 1989\n")
            self.assertEqual(stills.info(run, "src_03")["size"], [3000, 2000])
            calls.clear()
            again = stills.prepare(run, "src_03", image, ffmpeg=Path(FFMPEG), ffprobe=Path(FFPROBE), runner=runner)
            self.assertEqual(calls, [], "the clip of the same file is kept")
            self.assertEqual(json.loads(again["transcript"].read_text(encoding="utf-8"))["speech"], False)
            tiny = picture(Path(temp) / "tiny.png", 200, 150)
            with self.assertRaises(DocuError):
                stills.prepare(run, "src_04", tiny, ffmpeg=Path(FFMPEG), ffprobe=Path(FFPROBE), runner=runner)

    @unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe not available")
    def test_create_project_and_add_sources_take_stills(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            video = base / "clip.mp4"
            subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=12",
                            "-pix_fmt", "yuv420p", str(video)], check=True, capture_output=True)
            srt = base / "clip.srt"
            srt.write_text("1\n00:00:01,000 --> 00:00:04,000\nThe dam rose.\n", encoding="utf-8")
            photo, wide = picture(base / "photo.jpg", 1000, 700), picture(base / "wide.png", 2400, 1000)
            original = stills.h264.h264_encoders
            stills.h264.h264_encoders = lambda ffmpeg: encoders()
            try:
                made = intake.create_project(title="Leipzig", topic="", target_minutes=5, framing="none", burn_end_credits=False,
                                             sources=[{"video": str(video), "subtitles": str(srt)},
                                                      {"image": str(photo), "description": "Leipzig, Montagsdemonstration, 1989",
                                                       "creator": "Bundesarchiv"}],
                                             app_root=base, model_root=base, ffmpeg=Path(FFMPEG), ffprobe=Path(FFPROBE), base=base)
                run = Path(made["project"])
                spec = load_spec(spec_path(run))
                self.assertEqual([source.kind for source in spec.sources], ["video", "still"])
                self.assertEqual(spec.sources[1].image, photo)
                self.assertEqual(spec.sources[1].video.name, stills.CLIP)
                self.assertEqual(made["sources"][1]["kind"], "still")
                self.assertTrue(made["sources"][1]["speech"], "the description is its line")
                self.assertTrue(any("src_02: Ảnh photo.jpg chỉ rộng 1000 px" in note for note in made["notes"]))
                self.assertTrue(any("Ken Burns" in note for note in made["notes"]))
                added = intake.add_sources(run, [{"video": str(wide)}], app_root=base, model_root=base, ffmpeg=Path(FFMPEG),
                                           ffprobe=Path(FFPROBE))
                self.assertEqual([item["id"] for item in added["added"]], ["src_03"])
                self.assertEqual(added["added"][0]["kind"], "still")
                self.assertFalse(added["added"][0]["speech"])
                again = intake.add_sources(run, [{"image": str(wide)}], app_root=base, model_root=base, ffmpeg=Path(FFMPEG),
                                           ffprobe=Path(FFPROBE))
                self.assertEqual(again["added"], [], "the same picture is not added twice")
                with self.assertRaises(DocuError):
                    intake.add_sources(run, [{"video": str(video), "image": str(photo)}], app_root=base, model_root=base,
                                       ffmpeg=Path(FFMPEG), ffprobe=Path(FFPROBE))
            finally:
                stills.h264.h264_encoders = original


def _still_project(temp: Path) -> tuple[Path, object]:
    """The render fixture with src_02 a 3000x2000 still."""
    run, _spec, _plan = _project(temp)
    image = temp / "photo.jpg"
    image.write_bytes(b"jpeg")
    value = json.loads(spec_path(run).read_text(encoding="utf-8"))
    value["sources"][1].update({"kind": "still", "image": str(image)})
    write_json(spec_path(run), value)
    folder = work_dir(run) / "sources" / "src_02"
    folder.mkdir(parents=True, exist_ok=True)
    write_json(folder / stills.INFO, {"schema_version": 1, "image": str(image), "size": [3000, 2000]})
    plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
    plan["sources"][1].update({"kind": "still", "still": {"size": [3000, 2000]}})
    plan["scenes"][0]["warnings"] = []
    plan["scenes"][0]["start"], plan["scenes"][0]["end"] = 0.0, 6.0
    plan["sources"][0]["duration"] = plan["sources"][1]["duration"] = 20.0
    write_json(run / "visual_plan.json", plan)
    return run, load_spec(spec_path(run))


class PlanTests(unittest.TestCase):
    def test_stills_get_motions_and_hand_motions_stay(self):
        with TemporaryDirectory() as temp:
            run, _spec = _still_project(Path(temp))
            plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
            visual.still_motions(run, plan, {"src_02": (3000, 2000)})
            self.assertNotIn("motion", plan["scenes"][0]["slices"][0], "video keeps its push")
            self.assertEqual(plan["scenes"][0]["slices"][1]["motion"], motion.auto(3000, 2000, 0))
            write_json(run / "visual_plan.json", plan)
            chosen = visual.set_motion(run, "sc_001", 0, {"preset": "zoom_in", "amount": 0.5, "focus": [0.7, 0.3], "length": 0.8})
            self.assertEqual((chosen["source_id"], chosen["still"]), ("src_01", False))
            self.assertEqual(chosen["motion"]["length"], 0.8)
            with self.assertRaises(DocuError):
                visual.set_motion(run, "sc_001", 5, {"preset": "zoom_in"})
            with self.assertRaises(DocuError):
                visual.set_motion(run, "sc_001", 0, {"preset": "spin"})
            # A new plan: the slice that still shows src_01 gets it back; one showing other footage does not.
            fresh = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
            fresh["scenes"][0]["slices"][0].pop("motion")
            self.assertEqual(visual.apply_motions(run, fresh), [])
            self.assertEqual(fresh["scenes"][0]["slices"][0]["motion"]["preset"], "zoom_in")
            fresh["scenes"][0]["slices"][0].update({"source_id": "src_02"})
            fresh["scenes"][0]["slices"][0].pop("motion")
            self.assertEqual(len(visual.apply_motions(run, fresh)), 1)
            self.assertNotIn("motion", fresh["scenes"][0]["slices"][0])
            # null gives a still back to the planner.
            back = visual.set_motion(run, "sc_001", 1, None)
            self.assertEqual(back["motion"], motion.auto(3000, 2000, 0))
            self.assertTrue(back["still"])
            self.assertEqual(visual.reset_cuts(run, ["sc_001"]), 1)
            self.assertEqual(visual.load_overrides(run)["motions"], {})

    def test_back_to_back_slices_of_a_still_become_one(self):
        plan = {"sources": [{"id": "src_01", "duration": 30.0}, {"id": "src_02", "duration": stills.CLIP_SECONDS}],
                "scenes": [{"scene_id": "sc_001", "slices": [
                    {"source_id": "src_02", "start": 4.0, "end": 7.0, "at": 0.0, "duration": 3.0},
                    {"source_id": "src_02", "start": 0.0, "end": 3.5, "at": 3.0, "duration": 3.5, "flags": ["revisit"]},
                    {"source_id": "src_01", "start": 1.0, "end": 3.0, "at": 6.5, "duration": 2.0},
                    {"source_id": "src_02", "start": 7.0, "end": 8.0, "at": 8.5, "duration": 1.0}]}]}
        visual.join_stills(plan, {"src_02": (3000, 2000)})
        pieces = plan["scenes"][0]["slices"]
        self.assertEqual([(p["source_id"], p["start"], p["end"], p["at"], p["duration"]) for p in pieces],
                         [("src_02", 1.5, 8.0, 0.0, 6.5), ("src_01", 1.0, 3.0, 6.5, 2.0), ("src_02", 7.0, 8.0, 8.5, 1.0)])
        self.assertEqual(pieces[0]["flags"], ["revisit"])

    def test_a_hand_cut_carries_its_motion(self):
        scene = {"scene_id": "sc_001", "start": 0.0, "end": 6.0}
        pieces = visual._edited_scene(scene, [{"source_id": "src_01", "start": 1.0, "at": 0.0,
                                               "motion": {"preset": "pan_left", "amount": 0.2}}], {}, {"src_01": 20.0})
        self.assertEqual(pieces[0]["motion"], {"preset": "pan_left", "amount": 0.2, "ease": "smooth"})
        with self.assertRaises(DocuError):
            visual._edited_scene(scene, [{"source_id": "src_01", "start": 1.0, "at": 0.0, "motion": {"preset": "x"}}], {}, {"src_01": 20.0})


class RenderTests(unittest.TestCase):
    def test_a_still_slice_is_drawn_from_its_picture(self):
        with TemporaryDirectory() as temp:
            run, spec = _still_project(Path(temp))
            calls = []

            def runner(argv, cwd, cancelled):
                calls.append(argv)
                Path(cwd, Path(argv[-1]).name).write_bytes(b"mp4")
            before = roughcut.video_filter(1920, 1080, {"zoom": 1.0, "shift": 0.0, "letterbox": 0.0, "clear": True}, frames=90,
                                           ken_burns=False)
            self.assertEqual(before, roughcut.video_filter(1920, 1080, {"zoom": 1.0, "shift": 0.0, "letterbox": 0.0, "clear": True},
                                                           frames=90, ken_burns=False, moved=None))
            result = roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: (1920, 1080), ffmpeg_runner=runner)
            self.assertEqual(result["state"], "COMPLETED", result)
            slices = [argv for argv in calls if "-frames:v" in argv and "-filter_complex" in argv]
            video, still = slices[0], slices[1]
            self.assertIn("-ss", video)
            self.assertNotIn("-ss", still)
            self.assertEqual(Path(still[still.index("-i") + 1]).name, "photo.jpg")
            graph = still[still.index("-filter_complex") + 1]
            self.assertIn(":d=91:", graph)
            self.assertIn(roughcut.LOOK, graph)
            self.assertIn("-colorspace", still)
            # A hand-set motion on the video slice replaces its push; the still's receipt is reused.
            plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
            plan["scenes"][0]["slices"][0]["motion"] = {"preset": "zoom_in", "amount": 0.5, "length": 0.8, "ease": "smooth"}
            write_json(run / "visual_plan.json", plan)
            calls.clear()
            roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: (1920, 1080), ffmpeg_runner=runner)
            slices = [argv for argv in calls if "-frames:v" in argv and "-filter_complex" in argv]
            self.assertEqual(len(slices), 1, "only the video slice is drawn again")
            graph = slices[0][slices[0].index("-filter_complex") + 1]
            self.assertIn(motion.video_step(plan["scenes"][0]["slices"][0]["motion"], 90), graph)

    def test_clean_crop_bounds_a_still(self):
        self.assertIsNone(roughcut.still_bounds(3000, 2000, None))
        self.assertIsNone(roughcut.still_bounds(3000, 2000, [0.0, 0.0, 1.0]))
        left, top, right, bottom = roughcut.still_bounds(3000, 2000, [0.0, 0.0, 0.8])
        self.assertAlmostEqual(left, 0.0, delta=2)
        self.assertAlmostEqual(top, (2000 - 1687.5) / 2, delta=2)
        self.assertAlmostEqual(right - left, 2400, delta=4)
        self.assertAlmostEqual((right - left) / (bottom - top), 16 / 9, places=2)


class WriterTests(unittest.TestCase):
    def test_the_mcp_says_what_the_code_does(self):
        tool = next(tool for tool in TOOLS if tool["name"] == "set_slice_motion")
        schema = tool["inputSchema"]["properties"]["motion"]["properties"]
        self.assertEqual(schema["preset"]["enum"], list(motion.PRESETS))
        self.assertEqual(schema["amount"]["maximum"], motion.MAX_AMOUNT)
        self.assertIn(f"default {motion.STILL_AMOUNT:g}", schema["amount"]["description"])
        self.assertEqual(schema["from"]["properties"]["zoom"]["maximum"], motion.MAX_ZOOM)
        self.assertEqual(schema["ease"]["enum"], list(motion.EASES))
        cut = next(tool for tool in TOOLS if tool["name"] == "edit_scene_cuts")
        self.assertIn("motion", cut["inputSchema"]["properties"]["scenes"]["items"]["properties"]["cuts"]["items"]["properties"])
        image = _SOURCE["properties"]["image"]["description"]
        self.assertIn(f"at least {stills.MIN_SIDE} px", image)
        self.assertIn(f"at most {stills.MAX_PIXELS // 1_000_000} megapixels", image)
        self.assertIn("JPG, JPEG, PNG, WEBP, BMP, TIF, TIFF", image)
        self.assertIn(f"in turn, {motion.STILL_AMOUNT * 100:g} %", tool["inputSchema"]["properties"]["motion"]["description"])


if __name__ == "__main__":
    unittest.main()
