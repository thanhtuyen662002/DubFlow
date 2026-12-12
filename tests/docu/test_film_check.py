"""Reading text in crop windows and checking a rendered film (ADR-0062), with fake models: no ONNX Runtime needed."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

from engine.dubflow.docu import clean_tools, filmqa, sheets, textcheck, visual
from engine.dubflow.docu.project import DocuError, context_path, spec_path, write_json
from engine.dubflow.ocr import recognize

from test_docu import make_run
from test_mcp_cuts import _planned

BY = {"name": "CC BY 4.0", "url": "https://creativecommons.org/licenses/by/4.0/", "kind": "by"}
BY_SA = {"name": "CC BY-SA 4.0", "url": "https://creativecommons.org/licenses/by-sa/4.0/", "kind": "by-sa"}
PD = {"name": "Public domain", "url": "https://commons.wikimedia.org/wiki/Help:Public_domain", "kind": "pd"}


def add_stills(run: Path, count: int, licences: tuple[dict, ...] = (BY, BY, BY_SA)) -> list[str]:
    """``count`` Wikimedia Commons stills added to a ``_planned`` project (src_03…) and shown one after another in its
    last scene, as the ITER film (#1244) shows its archive pictures. Two authors take turns and the licences cycle,
    so they make a few credit groups. Returns each still's full TASL credit line, as the package writes it."""
    spec = json.loads(spec_path(run).read_text(encoding="utf-8"))
    plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
    first = spec["sources"][0]
    lines = []
    for n in range(3, 3 + count):
        title = f"Vacuum vessel sector {n} lowered into the tokamak pit, seen from the north gallery"
        url = f"https://commons.wikimedia.org/wiki/File:Vacuum_vessel_sector_{n:02d}_lowered_into_the_tokamak_pit.jpg"
        author = "Christophe Roux / IRFM" if n % 2 else "Maximilien Brice, CERN"
        licence = licences[n % len(licences)]
        spec["sources"].append({"id": f"src_{n:02d}", "title": title, "video": first["video"], "transcript": first["transcript"],
                                "origin_url": url, "credit": {"schema_version": 1, "creator": author, "platform": "Commons",
                                                             "url": url, "rights": "licensed", "note": "", "licence": licence}})
        plan["scenes"][2]["slices"].append({"source_id": f"src_{n:02d}", "start": 0.0, "end": 0.1, "at": 10.0 + n / 100, "tier": 0})
        named = "Gemeinfrei" if licence is PD and spec.get("language") == "de" else licence["name"]
        lines.append(f"• “{title}” – {author} (Commons), {named} ({licence['url']}): {url}")
    write_json(spec_path(run), spec)
    write_json(run / "visual_plan.json", plan)
    return lines


@dataclass
class Box:
    x: float
    y: float
    w: float
    h: float


class FakeDetector:
    """Finds text wherever the frame's red channel is 255."""

    def detect(self, rgb, band_top, band_height):
        ys, xs = np.nonzero(rgb[:, :, 0] == 255)
        if not len(xs):
            return []
        height, width = rgb.shape[:2]
        return [Box(xs.min() / width, band_top + band_height * ys.min() / height, (xs.max() + 1 - xs.min()) / width,
                    band_height * (ys.max() + 1 - ys.min()) / height)]


class FakeRecognizer:
    def __init__(self, text="资料", score=0.98):
        self.text, self.score = text, score

    def read(self, rgb, boxes):
        return [(self.text, self.score) for _ in boxes]


class RecognizerTests(unittest.TestCase):
    def test_ctc_decode_merges_repeats_and_drops_blanks(self):
        characters = ["blank", "资", "料", "A", " "]
        steps = [1, 1, 0, 2, 2, 0, 0, 3]
        probs = np.full((1, len(steps), len(characters)), 0.01, np.float32)
        for t, index in enumerate(steps):
            probs[0, t, index] = 0.9
        (text, score), = recognize.decode(probs, characters)
        self.assertEqual(text, "资料A")
        self.assertAlmostEqual(score, 0.9, places=5)

    def test_meaningful_text(self):
        self.assertTrue(recognize.meaningful("资料"))
        self.assertTrue(recognize.meaningful("制片：130-2310-0003"))
        self.assertTrue(recognize.meaningful("CCTV"))
        self.assertTrue(recognize.meaningful("003"))
        # Patterns the recogniser reads as text: a window grid, brickwork, a grille.
        for noise in ("口", "二", "品", "HH", "PPP", "Dn", "I", "--"):
            self.assertFalse(recognize.meaningful(noise), noise)

    def test_recognizer_batches_crops_and_reads_the_model_charset(self):
        class Session:
            def __init__(self):
                self.shapes = []

            def get_inputs(self):
                return [SimpleNamespace(name="x")]

            def get_modelmeta(self):
                return SimpleNamespace(custom_metadata_map={"character": "资\n料"})

            def run(self, _outputs, feeds):
                batch = feeds["x"]
                self.shapes.append(batch.shape)
                probs = np.zeros((batch.shape[0], 4, 4), np.float32)
                probs[:, :, 0] = 0.1
                probs[:, 0, 1] = probs[:, 2, 2] = 0.95
                return [probs]

        session = Session()
        reader = recognize.Recognizer(Path("unused.onnx"), session=session)
        self.assertEqual(reader.characters, ["blank", "资", "料", " "])
        rgb = np.zeros((360, 640, 3), np.uint8)
        found = reader.read(rgb, [[0.1, 0.1, 0.3, 0.05], [0.5, 0.8, 0.2, 0.06]])
        self.assertEqual([text for text, _ in found], ["资料", "资料"])
        self.assertEqual(session.shapes[0][1:3], (3, recognize.HEIGHT))


class CropReadTests(unittest.TestCase):
    def test_readers_keep_real_text_only(self):
        rgb = np.zeros((90, 160, 3), np.uint8)
        rgb[70:80, 40:120, 0] = 255
        readers = textcheck.Readers(FakeDetector, FakeRecognizer)
        (text, score, box), = readers.read(rgb)
        self.assertEqual((text, score), ("资料", 0.98))
        self.assertEqual(box[1], 70)
        self.assertEqual(textcheck.Readers(FakeDetector, lambda: FakeRecognizer("|", 0.99)).read(rgb), [], "a pattern is not text")
        self.assertEqual(textcheck.Readers(FakeDetector, lambda: FakeRecognizer("资料", 0.2)).read(rgb), [], "an unsure read is not text")

    def test_spans_and_stretches(self):
        rows = [[t / 4, [["资料", 0.9, [0, 0, 1, 1]]] if 2.0 <= t / 4 <= 2.5 else []] for t in range(24)]
        self.assertEqual(textcheck.text_spans(rows), [[1.5, 3.0]])
        self.assertEqual(textcheck.clean_stretches(rows), [[0.0, 2.0], [2.75, 6.0]])
        self.assertEqual(textcheck.window_filter(3840, 2160, [0.0, 0.0, 0.8], 4.0), "crop=3072:1728:0:0,scale=1920:-2,fps=4")

    def test_fix_blocks_what_was_read_and_replaces_those_slices(self):
        dirty = {"dirty": [{"scene_id": "sc_001", "index": 0, "source_id": "src_01", "hand_picked": False, "text_spans": [[10.0, 12.0]]},
                           {"scene_id": "sc_002", "index": 0, "source_id": "src_02", "hand_picked": True, "text_spans": [[1.0, 2.0]]}],
                 "checked": 2, "frames_read": 8}
        results = iter([dirty, {"dirty": [dirty["dirty"][1]], "checked": 2, "frames_read": 4}])
        plans = []
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            with mock.patch.object(textcheck, "verify_plan", lambda *args, **kwargs: next(results)):
                result = textcheck.verify_and_fix(run, ffmpeg=Path("ffmpeg"), readers=None, probe=None,
                                                  repair=lambda r, slices: plans.append(slices) or {"state": "COMPLETED"}, rounds=3)
            self.assertEqual(result["rounds"], [2, 1])
            self.assertEqual(plans, [[{"scene_id": "sc_001", "index": 0}]], "only the automatic slice that read text")
            self.assertEqual(visual.load_blocks(run), {"src_01": [[10.0, 12.0]]}, "hand-picked slices are only reported")


class FilmCheckTests(unittest.TestCase):
    def test_flash_frames_from_scene_cuts(self):
        text = ("frame:10 pts:10 pts_time:0.333\nlavfi.scd.score=40.1 lavfi.scd.time=5.000\n"
                "frame:11 pts:11 pts_time:5.2\nlavfi.scd.score=30.0 lavfi.scd.time=5.200\n"
                "lavfi.scd.score=12.0 lavfi.scd.time=9.000\n")
        cuts = filmqa.parse_scdet(text)
        self.assertEqual(cuts, [5.0, 5.2, 9.0])
        self.assertEqual(filmqa.flashes(cuts), [[5.0, 5.2]])
        self.assertEqual(filmqa.flashes(cuts, skip=[[4.9, 5.1]]), [], "a map's own cuts are skipped")
        self.assertEqual(filmqa.merge([1.0, 1.1, 3.0], 0.2, 0.1), [[1.0, 1.2], [3.0, 3.1]])

    def test_timelapse_steps_are_not_flash_frames(self):
        # The ep02 test render (2026-12-02): a tunnel hyperlapse jumps every 0.2 s, so scdet finds 4 short shots back to
        # back; a lone short shot elsewhere is still a flash, and so is a pair.
        cuts = [29.433, 29.5, 29.633, 29.833, 30.033, 41.0, 188.433, 188.8, 200.0, 200.2, 200.4, 210.0]
        self.assertEqual(filmqa.flashes(cuts), [[188.433, 188.8], [200.0, 200.2], [200.2, 200.4]])
        self.assertEqual(filmqa.steps(cuts), [[29.433, 30.033, 4]])
        self.assertEqual(filmqa.steps(cuts, skip=[[29.0, 29.6]]), [], "a run cut short by a skipped span is a pair")
        self.assertEqual(filmqa.flashes(cuts, skip=[[29.0, 29.6]])[:2], [[29.633, 29.833], [29.833, 30.033]])

    @staticmethod
    def _scene(seed: int) -> np.ndarray:
        """A grey frame with detail at every scale (smoothed noise), MOTION_H x MOTION_W, plus a margin to move in."""
        rng = np.random.default_rng(seed)
        noise = rng.normal(0, 1, (filmqa.MOTION_H + 40, filmqa.MOTION_W + 40)).astype(np.float32)
        soft = (noise + np.roll(noise, 1, 0) + np.roll(noise, 1, 1) + np.roll(noise, (1, 1), (0, 1))) / 4
        return 128 + 40 * soft

    def test_a_moved_frame_is_coherent_and_a_cut_is_not(self):
        # EN 14 (#1299): a fast drone flight through a steel truss jumps after each repeated frame (25 fps footage at
        # 30 fps); most of the next frame is the frame before, moved. A cut to another shot finds almost nothing.
        world, other = self._scene(1), self._scene(2)
        before = world[20:20 + filmqa.MOTION_H, 20:20 + filmqa.MOTION_W]
        moved = world[23:23 + filmqa.MOTION_H, 12:12 + filmqa.MOTION_W]
        cut = other[20:20 + filmqa.MOTION_H, 20:20 + filmqa.MOTION_W]
        self.assertGreater(filmqa.coherence(before, moved), 0.85, "all but the edge blocks, whose match left the frame")
        self.assertLess(filmqa.coherence(before, cut), 0.1)
        self.assertIsNone(filmqa.coherence(before, np.full_like(before, 16.0)), "a black frame has nothing to follow")

    def test_the_cameras_jumps_are_not_flash_frames(self):
        world, other = self._scene(1), self._scene(2)
        size = (filmqa.MOTION_H, filmqa.MOTION_W)

        def grey_rgb(grey: np.ndarray) -> np.ndarray:
            return np.repeat(np.clip(grey, 0, 255).astype(np.uint8)[..., None], 3, axis=2)
        frames = {149: world[20:20 + size[0], 20:20 + size[1]], 150: world[24:24 + size[0], 14:14 + size[1]],
                  155: world[20:20 + size[0], 20:20 + size[1]], 156: other[20:20 + size[0], 20:20 + size[1]]}
        asked = []

        def frames_at(_ffmpeg, _film, indexes, _cancelled, size=None):
            asked.append((sorted(indexes), size))
            return iter([(n, grey_rgb(frames[n])) for n in sorted(indexes)])
        cuts = [5.0, 5.2, 9.0]  # 5.0: the camera's jump; 5.2: a real cut; together a flash before #1299
        self.assertEqual(filmqa.flashes(cuts), [[5.0, 5.2]])
        with TemporaryDirectory() as temp, mock.patch.object(filmqa.sheets, "build", return_value=[]), \
                mock.patch.object(filmqa, "scene_cuts", return_value=cuts), \
                mock.patch.object(filmqa, "frames_at", side_effect=frames_at):
            result = filmqa.check(Path("film.mp4"), ffmpeg=Path("ffmpeg"), duration=12.0, readers=None, out=Path(temp),
                                  checks=("flashes",))
        self.assertEqual(asked, [([149, 150, 155, 156], (filmqa.MOTION_W, filmqa.MOTION_H))],
                         "only the frames either side of a short shot's cuts, small")
        self.assertEqual((result["flashes"], result["steps"]), ([], []))
        self.assertEqual(result["camera_moves"], [[5.0, 5.033]])
        self.assertEqual(result["summary"]["camera_moves"], 1)
        with mock.patch.object(filmqa, "frames_at", side_effect=RuntimeError("FFmpeg failed")):
            self.assertEqual(filmqa.camera_moves(Path("ffmpeg"), Path("film.mp4"), cuts), [], "unread frames keep every cut")

    def test_a_run_of_steps_is_judged_as_a_whole(self):
        # The Shenzhen film's time-lapse at 407 s (#1299): its jumps found 0.41 to 0.59 of their blocks. Taking away only
        # the cuts over the line left pairs of short shots, flashes; the run stays a run of steps instead.
        cuts = [20.0, 30.0, 30.2, 30.4, 30.6, 30.8, 31.0, 31.2, 40.0]
        self.assertEqual(filmqa.steps(cuts), [[30.0, 31.2, 6]])
        some = [30.4, 30.6, 31.2]
        self.assertEqual((filmqa.flashes(cuts, moves=some), filmqa.steps(cuts, moves=some)), ([], [[30.0, 31.2, 6]]))
        every = cuts[2:8]
        self.assertEqual((filmqa.flashes(cuts, moves=every), filmqa.steps(cuts, moves=every)), ([], []),
                         "a drone flight's jumps, every one the camera's")
        # In a pair, the camera's jump goes and the real cut stays: a short shot either side of it is one longer shot.
        pair = [10.0, 10.2, 10.4, 15.0]
        self.assertEqual(filmqa.flashes(pair, moves=[10.2]), [[10.0, 10.4]])
        self.assertEqual(filmqa.flashes(pair, moves=[10.0]), [[10.2, 10.4]])

    def test_frames_at_scales_when_asked(self):
        seen = []

        def frames(_ffmpeg, _film, vf, **options):
            seen.append(vf)
            yield np.zeros((108, 192, 3), np.uint8)
        with mock.patch.object(filmqa.clean, "frames", side_effect=frames):
            self.assertEqual([n for n, _ in filmqa.frames_at(Path("ffmpeg"), Path("film.mp4"), [10], size=(192, 108))], [10])
            list(filmqa.frames_at(Path("ffmpeg"), Path("film.mp4"), [10]))
        self.assertEqual(seen, ["scale=192:108:flags=area", "null"])

    def test_black_bars(self):
        frame = np.full((540, 960), 100, np.uint8)
        frame[:12] = 0
        self.assertEqual(filmqa.bar_edges(frame), {"top": 24})
        frame[:, -4:] = 0
        self.assertEqual(filmqa.bar_edges(frame), {"top": 24, "right": 8})
        self.assertEqual(filmqa.bar_edges(np.full((540, 960), 100, np.uint8)), {})

    def test_reads_are_classed_by_their_neighbours(self):
        here = np.random.default_rng(1).integers(0, 255, (360, 640, 3), dtype=np.uint8)
        moved = np.roll(here, 40, axis=1)
        burned = ["来源：央视", 0.9, [100, 300, 300, 330]]
        # Same words, same place, the picture moving around them: burned on.
        self.assertEqual(filmqa.classify(burned, here, [(moved, [["来源:央视", 0.9, [101, 300, 301, 330]]])]), "overlay")
        # The words move with the picture: a sign in the scene.
        self.assertEqual(filmqa.classify(burned, here, [(moved, [["来源：央视", 0.9, [140, 300, 340, 330]]])]), "physical")
        self.assertEqual(filmqa.classify(burned, here, []), "unsure")
        own = ["150 FOOTBALL FIELDS", 0.9, [10, 10, 300, 40]]
        self.assertEqual(filmqa.classify(own, here, [], [filmqa._plain("150 football fields")]), "intended")

    def test_scene_text_that_moves_a_little_is_physical_and_followed_text_is_unsure(self):
        # Film 13 (#1295): a plate on a passing car, a ferry's name, a crane's sign moved 5-30 px in 0.4 s, under the
        # old 1.5 % rule, and were counted as burned-in text.
        rng = np.random.default_rng(2)
        here = rng.integers(0, 255, (1080, 1920, 3), dtype=np.uint8)
        plate = ["苏E·OB11E", 0.9, [585, 728, 661, 751]]
        panned = np.roll(here, 6, axis=1)
        self.assertEqual(filmqa.classify(plate, here, [(panned, [["苏E·OB11E", 0.9, [591, 727, 668, 752]]])]), "physical")
        # A partial reading moves one side only: the words stayed (burned on: the picture around them changed).
        sign = ["中国中铁大桥局", 0.9, [341, 512, 525, 573]]
        other = rng.integers(0, 255, here.shape, dtype=np.uint8)
        self.assertEqual(filmqa.classify(sign, here, [(other, [["中国中铁大桥", 0.9, [341, 513, 490, 572]]])]), "overlay")
        # Words that stayed while only the far side of the picture changed: a name on a ferry the camera follows.
        followed = here.copy()
        followed[:, 1200:] = other[:, 1200:]
        self.assertEqual(filmqa.classify(sign, here, [(followed, [["中国中铁大桥局", 0.9, [342, 512, 526, 573]]])]), "unsure")
        # A box whose size jumps (a misread) says nothing when its middle stays near.
        self.assertEqual(filmqa.classify(sign, here, [(other, [["中国中铁大桥局", 0.9, [361, 500, 505, 590]]])]), "unsure")

    def test_contact_sheet_captions_are_plain(self):
        text = sheets._ass([(6, 364, "1.0s {overlay}: 来源\\N")], 1920, 780)
        self.assertIn("(overlay)", text)
        self.assertIn("PlayResX: 1920", text)

    def test_a_sheets_frames_are_grabbed_together_and_kept_in_order(self):
        # #1295: 8 sheets took 211 s of a 30 min check, one FFmpeg seek after another.
        import threading
        import time as clock

        running, most, lock = [0], [0], threading.Lock()

        def grab(_ffmpeg, _video, at, width, height):
            with lock:
                running[0] += 1
                most[0] = max(most[0], running[0])
            clock.sleep(0.05 if int(at) % 2 else 0.01)  # later frames finish first
            with lock:
                running[0] -= 1
            return np.full((height, width, 3), int(at), np.uint8)

        pages = []

        def encode(command, input=None, cwd=None, **_kwargs):
            pages.append(np.frombuffer(input, np.uint8).reshape(2 * (12 + sheets.CAPTION), 3 * 16, 3))
            (Path(cwd) / command[-1]).write_bytes(b"jpg")
            return SimpleNamespace(returncode=0)

        items = [sheets.Item(float(n), f"{n}") for n in range(1, 7)]
        with TemporaryDirectory() as folder, mock.patch.object(sheets, "grab", side_effect=grab), \
                mock.patch.object(sheets.subprocess, "run", side_effect=encode):
            made = sheets.build(Path("ffmpeg"), Path("film.mp4"), items, Path(folder), "s", tile=(16, 12))
        self.assertEqual(len(made), 1)
        self.assertGreater(most[0], 1, "frames are grabbed at once")
        self.assertLessEqual(most[0], sheets.GRABS)
        page = pages[0]
        tiles = [int(page[(i // 3) * (12 + sheets.CAPTION) + 6, (i % 3) * 16 + 8, 0]) for i in range(6)]
        self.assertEqual(tiles, [1, 2, 3, 4, 5, 6])

    def test_check_film_reads_every_frame_with_its_own_detector(self):
        # #1295: the every-frame detector runs on the GPU and the CPU at once; the 1080p reads keep the GPU one.
        made = []
        readers = textcheck.Readers(lambda: made.append("det") or "det", FakeRecognizer,
                                    lambda: made.append("frame") or "frame")
        self.assertEqual(readers.frame_detector, "frame")
        self.assertEqual(readers.frame_detector, "frame")
        self.assertEqual(made, ["frame"], "made once, on first use")
        self.assertEqual(readers.detector, "det")
        plain = textcheck.Readers(lambda: "det", FakeRecognizer)
        self.assertEqual(plain.frame_detector, "det", "without one, the detector")


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.run = make_run(Path(self.temp.name))
        _planned(self.run)
        (self.run / "documentary.mp4").write_bytes(b"film")

    def tearDown(self):
        self.temp.cleanup()

    def test_named_renders_are_kept(self):
        saved = clean_tools.save_render(self.run, "final full", {"duration": 16.0})
        self.assertTrue(Path(saved["video"]).is_file())
        (self.run / "documentary.mp4").unlink()
        (self.run / "documentary.mp4").write_bytes(b"next render")
        self.assertEqual(Path(saved["video"]).read_bytes(), b"film", "the next render leaves it alone")
        self.assertEqual([item["name"] for item in clean_tools.list_renders(self.run)], ["final full"])
        for bad in ("../x", "", ".hidden", "a/b"):
            with self.assertRaises(DocuError):
                clean_tools.checked_name(bad)

    def test_upload_package_is_built_without_a_creator(self):
        # Owner, 2026-12-03 (#1070): a missing creator is a warning, never a refusal, and the description never names a
        # placeholder creator.
        args = {"titles": ["How a Dam Defies Physics"], "tags": ["dam", "engineering"]}
        result = clean_tools.upload_package(self.run, args)
        description = (Path(result["folder"]) / "02_description.txt").read_text(encoding="utf-8")
        self.assertEqual(result["credit_missing"], ["src_02"])
        self.assertTrue(any("src_02" in problem for problem in result["problems"]))
        self.assertIn("• Kênh A (Bilibili)", description)
        footage = description.split("FOOTAGE\n", 1)[1].split("\n\n", 1)[0].splitlines()
        self.assertEqual(len(footage), 2)
        self.assertTrue(footage[1].startswith("• ") and "Kênh" not in footage[1], footage[1])
        for word in ("unknown", "not recorded", "n/a"):
            self.assertNotIn(word, description.casefold())
        self.assertTrue((Path(result["folder"]) / "00_video.mp4").is_file())
        from engine.dubflow.docu import intake
        intake.set_source_credit(self.run, "src_02", "Kênh B", url="https://www.youtube.com/watch?v=abc")
        result = clean_tools.upload_package(self.run, args)
        description = (Path(result["folder"]) / "02_description.txt").read_text(encoding="utf-8")
        self.assertIn("• Kênh B (Youtube): https://www.youtube.com/watch?v=abc", description)
        self.assertNotIn("credit_missing", result)
        self.assertEqual(result["sources_used"], ["src_01", "src_02"])
        with self.assertRaises(DocuError):
            clean_tools.upload_package(self.run, {**args, "titles": ["Narrated by an AI voice"]})

    def test_footage_shown_only_behind_a_data_slide_is_credited(self):
        # EN 14 (#1299): src_31 showed only as the blurred backdrop of data slide info_02, and the credits left it out.
        add_stills(self.run, 2)
        plan = json.loads((self.run / "visual_plan.json").read_text(encoding="utf-8"))
        plan["scenes"][2]["slices"] = [piece for piece in plan["scenes"][2]["slices"] if piece["source_id"] != "src_03"]
        plan["scenes"][2]["slices"].append({"source_id": "src_01", "start": 0.0, "end": 4.0, "at": 12.0, "duration": 4.0,
                                            "tier": 0, "kind": "infographic", "ref": "info_01"})
        plan["scenes"][2]["slices"].append({"source_id": "src_04", "start": 0.0, "end": 4.0, "at": 13.0, "duration": 4.0,
                                            "tier": 0, "kind": "map", "ref": "map_01"})
        plan["graphics"] = {"info_01": {"kind": "bars", "scene_id": "sc_003", "backdrop": {"source_id": "src_03", "at": 0.05}},
                            "map_01": {"kind": "map", "scene_id": "sc_003"}}
        write_json(self.run / "visual_plan.json", plan)
        result = clean_tools.upload_package(self.run, {"titles": ["How a Dam Defies Physics"]})
        self.assertIn("src_03", result["sources_used"], "the slide's backdrop is footage of src_03")
        self.assertIn("src_04", result["sources_used"], "src_04 still has its own footage slice")
        credits = json.loads((Path(result["folder"]) / "credits.json").read_text(encoding="utf-8"))
        self.assertIn("src_03", [item["source_id"] for item in credits["sources"]])
        description = (Path(result["folder"]) / "02_description.txt").read_text(encoding="utf-8")
        self.assertIn("Vacuum vessel sector 3", description)
        plan["scenes"][2]["slices"] = [piece for piece in plan["scenes"][2]["slices"] if piece.get("kind") != "infographic"]
        self.assertNotIn("src_03", clean_tools._used_sources(plan))
        # The non-commercial check sees it too.
        spec = SimpleNamespace(sources=[SimpleNamespace(id="src_03", credit={"licence": {"name": "CC BY-NC 4.0"}})])
        shown = {"graphics": plan["graphics"], "scenes": [{"scene_id": "sc_003", "slices": [
            {"source_id": "src_01", "kind": "infographic", "ref": "info_01"}, {"source_id": "src_03", "kind": "map", "ref": "map_01"}]}]}
        self.assertEqual(visual.nc_sources(spec, shown), [{"source_id": "src_03", "licence": "CC BY-NC 4.0", "slices": ["sc_003:0"]}])

    def test_a_source_the_film_shows_but_the_project_lost_is_still_credited(self):
        # Lead review of #1071: a render can outlive a change of the project's sources; the film still shows that
        # footage, so the package names it (by the title the project kept) and says so, never dropping it silently.
        plan = json.loads((self.run / "visual_plan.json").read_text(encoding="utf-8"))
        plan["scenes"][2]["slices"].append({"source_id": "src_07", "start": 0.0, "end": 1.0, "at": 14.0, "tier": 0})
        plan["scenes"][2]["slices"].append({"source_id": "src_08", "start": 0.0, "end": 1.0, "at": 15.0, "tier": 0})
        write_json(self.run / "visual_plan.json", plan)
        write_json(context_path(self.run, "src_07"), {"schema_version": 1, "source_id": "src_07", "title": "Cầu cảng Đại Liên", "segments": []})
        result = clean_tools.upload_package(self.run, {"titles": ["How a Dam Defies Physics"]})
        description = (Path(result["folder"]) / "02_description.txt").read_text(encoding="utf-8")
        self.assertEqual(result["sources_used"], ["src_01", "src_02", "src_07", "src_08"])
        self.assertEqual(result["sources_not_in_project"], ["src_07", "src_08"])
        self.assertEqual(result["credit_missing"], ["src_02"])
        self.assertTrue(any("src_07, src_08" in problem and "add_sources" in problem for problem in result["problems"]))
        footage = description.split("FOOTAGE\n", 1)[1].split("\n\n", 1)[0].splitlines()
        self.assertEqual(footage[-1], "• Cầu cảng Đại Liên")
        self.assertEqual(len(footage), 3, "src_08 left nothing to name it by: it is in credits.json and the warning")
        for word in ("unknown", "not recorded", "n/a", "src_0"):
            self.assertNotIn(word, description.casefold())
        credits = json.loads((Path(result["folder"]) / "credits.json").read_text(encoding="utf-8"))["sources"]
        self.assertEqual([(item["source_id"], item.get("in_project", True), item["title"]) for item in credits][2:],
                         [("src_07", False, "Cầu cảng Đại Liên"), ("src_08", False, None)])

    def test_a_short_package_has_no_pinned_comment(self):
        result = clean_tools.upload_package(self.run, {"titles": ["How a Dam Defies Physics"]})
        folder = Path(result["folder"])
        description = (folder / "02_description.txt").read_text(encoding="utf-8")
        self.assertEqual(result["credits"], "full")
        self.assertEqual(result["description_chars"], len(description))
        self.assertNotIn("pinned_comment_chars", result)
        self.assertFalse((folder / clean_tools.PINNED_COMMENT).exists())
        self.assertIn("FOOTAGE\n• Kênh A (Bilibili): https://www.bilibili.com/video/BV1\n• Nguồn B\n\n", description)
        self.assertNotIn("pinned comment", description)

    def test_credits_too_long_for_the_description_go_to_a_pinned_comment(self):
        # The ITER film on 1.2.32 (#1244): about 20 Commons stills credited in full made a 9,559-character description,
        # and the package was refused. Now the description lists each creator once and the full credits are a comment.
        stills = add_stills(self.run, 24)
        args = {"titles": ["How a Dam Defies Physics"], "intro": ["The dam that should not stand."],
                "key_numbers": ["289 m tall"], "hashtags": "#Dam #Engineering"}
        result = clean_tools.upload_package(self.run, args)
        folder = Path(result["folder"])
        description = (folder / "02_description.txt").read_text(encoding="utf-8")
        comment = (folder / clean_tools.PINNED_COMMENT).read_text(encoding="utf-8")
        self.assertEqual(result["credits"], "compact")
        self.assertEqual(result["description_chars"], len(description))
        self.assertLessEqual(len(description), 5000)
        self.assertEqual(result["pinned_comment_chars"], len(comment))
        self.assertEqual(result["pinned_comment"], str(folder / clean_tools.PINNED_COMMENT))
        self.assertEqual(len(result["problems"]), 1, "the comment fits: only the missing creator of src_02 is reported")
        self.assertIn("src_02", result["problems"][0])
        self.assertEqual(len(result["sources_used"]), 26)
        # The description: each credit group once, in film order, then the closing line and hashtags as before.
        footage = description.split(clean_tools.HEADINGS["en"]["footage_compact"] + "\n", 1)[1].split("\n\n", 1)
        self.assertEqual(footage[0].splitlines(), [
            "• Kênh A (Bilibili)", "• Nguồn B", "• Christophe Roux / IRFM (Commons, CC BY 4.0)",
            "• Maximilien Brice, CERN (Commons, CC BY 4.0)", "• Christophe Roux / IRFM (Commons, CC BY-SA 4.0)",
            "• Maximilien Brice, CERN (Commons, CC BY-SA 4.0)"])
        self.assertEqual(footage[1], f"{clean_tools.CLOSING}\n\n#Dam #Engineering\n")
        self.assertTrue(description.startswith("The dam that should not stand.\n\nCHAPTERS\n"))
        self.assertIn("KEY NUMBERS\n• 289 m tall", description)
        self.assertNotIn("FOOTAGE\n", description)
        self.assertNotIn("commons.wikimedia.org", description)
        # The pinned comment: every full line, title, author, licence with its link and the file link, in film order.
        self.assertEqual(comment, "FOOTAGE CREDITS\n• Kênh A (Bilibili): https://www.bilibili.com/video/BV1\n• Nguồn B\n"
                         + "\n".join(stills) + "\n")
        self.assertGreater(len(description) - len(footage[0]) + len(comment), 5000, "the full credits would not fit")
        self.assertTrue((folder / "00_video.mp4").is_file())

    def test_a_pinned_comment_over_youtubes_limit_is_a_warning(self):
        add_stills(self.run, 45)
        result = clean_tools.upload_package(self.run, {"titles": ["How a Dam Defies Physics"]})
        self.assertEqual(result["credits"], "compact")
        self.assertGreater(result["pinned_comment_chars"], 10000)
        self.assertLessEqual(result["description_chars"], 5000)
        self.assertTrue(any(f"dài {result['pinned_comment_chars']} ký tự (YouTube tối đa 10000)" in problem
                            for problem in result["problems"]), result["problems"])
        self.assertTrue((Path(result["folder"]) / clean_tools.PINNED_COMMENT).is_file(), "still built")

    def test_a_description_too_long_even_with_compact_credits_is_refused(self):
        add_stills(self.run, 24)
        with self.assertRaises(DocuError) as refused:
            clean_tools.upload_package(self.run, {"titles": ["How a Dam Defies Physics"], "intro": ["Words. " * 700]})
        self.assertIn("tối đa 5000", refused.exception.message)
        self.assertIn("intro", refused.exception.message)
        self.assertFalse((self.run.parent / "youtube_upload").exists(), "nothing is written")

    def test_a_shorter_package_takes_away_the_earlier_pinned_comment(self):
        original = (self.run / "visual_plan.json").read_text(encoding="utf-8")
        add_stills(self.run, 24)
        long = clean_tools.upload_package(self.run, {"titles": ["How a Dam Defies Physics"]})
        pinned = Path(long["folder"]) / clean_tools.PINNED_COMMENT
        self.assertTrue(pinned.is_file())
        (self.run / "visual_plan.json").write_text(original, encoding="utf-8")  # a re-cut that shows two sources
        short = clean_tools.upload_package(self.run, {"titles": ["How a Dam Defies Physics"]})
        self.assertEqual(short["credits"], "full")
        self.assertEqual(short["sources_used"], ["src_01", "src_02"])
        self.assertFalse(pinned.exists(), "no comment left from the longer package")
        self.assertIn("FOOTAGE\n• Kênh A (Bilibili)", (pinned.parent / "02_description.txt").read_text(encoding="utf-8"))

    def test_the_mcp_texts_say_to_post_and_pin_the_comment(self):
        from engine.dubflow.mcp.server import INSTRUCTIONS, TOOLS, _summary, _text
        described = {tool["name"]: tool["description"] for tool in TOOLS}["export_upload_package"]
        for words in ("05_pinned_comment.txt", "pin it", 'credits: "compact"', "pinned_comment_chars"):
            self.assertIn(words, described)
        self.assertIn("05_pinned_comment.txt", INSTRUCTIONS)
        # The app's MCP activity list tells the user what to do with the file.
        line = _summary("export_upload_package", _text({"credits": "compact", "pinned_comment_chars": 7478}))
        self.assertIn("05_pinned_comment.txt", line)
        self.assertIn("ghim", line)
        self.assertEqual(_summary("export_upload_package", _text({"credits": "full"})), "Đã xong")

    def test_compact_footage_groups_creators(self):
        def source(title, creator=None, url=None, platform="", licence=None):
            credit = {"creator": creator, "platform": platform, "url": url, "licence": licence} if creator or url else None
            return SimpleNamespace(title=title, origin_url=url, credit=credit)

        sources = [source("Clip 1", "CGTN", "https://youtu.be/a"), source("Clip 2", "CGTN", "https://youtu.be/b"),
                   source("Clip 3", "CGTN", "https://www.bilibili.com/video/BV2"),
                   source("Still", "NASA", "https://commons.wikimedia.org/wiki/File:A.jpg", "Commons", PD),
                   source("Still 2", "nasa", "https://commons.wikimedia.org/wiki/File:B.jpg", "Commons", PD),
                   source("在海上建一座机场有多难？", url="https://www.bilibili.com/video/BV3"),
                   source("", url="https://example.org/clip.mp4"), source("Local clip"), source("")]
        self.assertEqual(clean_tools.compact_footage(sources), [
            "• CGTN (YouTube)", "• CGTN (Bilibili)", "• NASA (Commons, Public domain)", "• 在海上建一座机场有多难？ (Bilibili)",
            "• Example", "• Local clip"])
        self.assertEqual(clean_tools.compact_footage(sources[3:4], "de"), ["• NASA (Commons, Gemeinfrei)"])

    def _package_reading(self, source_id: object) -> tuple[list[Path], DocuError | None]:
        """Build the package from a plan whose last footage slice shows ``source_id``; every file _json read, and the
        refusal if any."""
        plan = json.loads((self.run / "visual_plan.json").read_text(encoding="utf-8"))
        plan["scenes"][2]["slices"].append({"source_id": source_id, "start": 0.0, "end": 1.0, "at": 14.0, "tier": 0})
        write_json(self.run / "visual_plan.json", plan)
        read: list[Path] = []
        real_json = clean_tools._json

        def spy(path):
            read.append(Path(path))
            return real_json(path)

        with mock.patch.object(clean_tools, "_json", side_effect=spy):
            try:
                clean_tools.upload_package(self.run, {"titles": ["How a Dam Defies Physics"]})
            except DocuError as error:
                return read, error
        return read, None

    def test_a_plan_source_id_that_is_not_a_project_id_is_refused_before_any_path(self):
        # Lead security review of #1071: the plan is read from JSON, so a slice's source_id may be anything. One that is
        # not a project id (src_NN) never becomes a path: the package is refused before any read or write.
        outside = Path(self.temp.name) / "outside"
        write_json(outside / "source_context.json", {"title": "OUTSIDE SECRET"})
        package = self.run.parent / "youtube_upload"
        original = (self.run / "visual_plan.json").read_text(encoding="utf-8")
        for bad in ("../../outside", "..\\..\\outside", "src_07/../../../../outside", str(outside), outside.as_posix(),
                    "src_7", "src_007", "src_07\n", "SRC_07", 7, True, ["src_01"], {"id": "src_01"}):
            with self.subTest(source_id=bad):
                (self.run / "visual_plan.json").write_text(original, encoding="utf-8")
                read, refused = self._package_reading(bad)
                self.assertIsNotNone(refused, "a malformed source id is refused")
                self.assertIn("src_01", refused.message)
                self.assertEqual([path for path in read if outside.name in path.parts], [], "nothing outside is read")
                self.assertFalse(package.exists(), "no package is written from a malformed plan")

    def test_a_linked_source_folder_that_leads_outside_the_project_is_never_read(self):
        # A valid id whose folder is a symlink or junction to another place: the kept context is not read from there.
        outside = Path(self.temp.name) / "outside"
        write_json(outside / "source_context.json", {"title": "OUTSIDE SECRET"})
        link = context_path(self.run, "src_09").parent
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(outside, link, target_is_directory=True)
        except OSError:  # Windows without the symlink right: a junction needs none
            import _winapi
            _winapi.CreateJunction(str(outside), str(link))
        try:
            self.assertEqual(context_path(self.run, "src_09").resolve(), (outside / "source_context.json").resolve())
            read, refused = self._package_reading("src_09")
            self.assertIsNotNone(refused, "a link out of the project is refused")
            self.assertIn("src_09", refused.message)
            self.assertEqual([path for path in read if outside.name in path.resolve().parts], [], "nothing outside is read")
            self.assertFalse((self.run.parent / "youtube_upload").exists())
        finally:
            os.rmdir(link) if os.name == "nt" else os.unlink(link)
        self.assertTrue((outside / "source_context.json").is_file(), "removing the link left the outside alone")

    def test_footage_line_without_a_creator(self):
        source = SimpleNamespace(title="在海上建一座机场有多难？", origin_url="https://www.bilibili.com/video/BV1rZAmzfEh2", credit=None)
        self.assertEqual(clean_tools.footage_line(source), "• 在海上建一座机场有多难？ (Bilibili): https://www.bilibili.com/video/BV1rZAmzfEh2")
        source = SimpleNamespace(title="Tunnel", origin_url=None, credit={"creator": "", "platform": "", "url": "https://youtu.be/x"})
        self.assertEqual(clean_tools.footage_line(source), "• Tunnel (YouTube): https://youtu.be/x")
        self.assertEqual(clean_tools.footage_line(SimpleNamespace(title="Local clip", origin_url=None, credit=None)), "• Local clip")

    def test_frame_box_maps_a_crop_onto_the_frame(self):
        self.assertEqual(clean_tools.frame_box([1440, 1080], [0.0, 0.0, 1.0]), [0.0, 0.125, 1.0, 0.875])


class CreditTests(unittest.TestCase):
    def test_creator_of_reads_bilibili_and_youtube(self):
        from engine.dubflow.mcp import sources

        class Client:
            def json(self, platform, url, params=None):
                if platform == "bilibili":
                    return {"code": 0, "data": {"owner": {"mid": 1, "name": "三维动画制作局"}}}
                return {"author_name": "Real Engineering"}

            def request(self, *args, **kwargs):
                raise AssertionError("the API answered")

        self.assertEqual(sources.creator_of("https://www.bilibili.com/video/BV1HQwtzuE94/", client=Client()),
                         {"creator": "三维动画制作局", "platform": "Bilibili"})
        self.assertEqual(sources.creator_of("https://youtu.be/abc", client=Client()), {"creator": "Real Engineering", "platform": "YouTube"})

        class Page(Client):
            def json(self, platform, url, params=None):
                raise OSError("blocked")

            def request(self, platform, url, accept=None):
                return '<script>{"owner":{"mid":42,"name":"明珠\\u6444\\u5f71"}}</script>'.encode("utf-8")

        self.assertEqual(sources.creator_of("https://www.bilibili.com/video/BV1HQwtzuE94", client=Page())["creator"], "明珠摄影")
        self.assertEqual(sources.creator_of("https://example.com/v.mp4", client=Client()), {})

        class Down(Client):
            def json(self, *args, **kwargs):
                raise OSError("offline")

        self.assertEqual(sources.creator_of("https://youtu.be/abc", client=Down()), {}, "a failed lookup never stops a download")

    def test_projects_take_the_download_record_and_grow(self):
        from engine.dubflow.docu import intake

        with TemporaryDirectory() as temp:
            base = Path(temp)
            run = make_run(base)
            folder = base / "Sources" / "BV1"
            folder.mkdir(parents=True)
            video = folder / "source-media.mp4"
            video.write_bytes(b"v")
            write_json(folder / "info.json", {"url": "https://cdn/x.mp4", "page_url": "https://www.bilibili.com/video/BV1HQwtzuE94",
                                              "creator": "三维动画制作局", "platform": "Bilibili"})
            srt = base / "c.srt"
            srt.write_text("1\n00:00:01,000 --> 00:00:02,000\n大坝\n\n", encoding="utf-8")
            result = intake.add_sources(run, [{"video": str(video), "subtitles": str(srt)}], app_root=base, model_root=base,
                                        ffmpeg=Path("ffmpeg"), ffprobe=Path("ffprobe"), probe=lambda path: 60_000)
            self.assertEqual([item["id"] for item in result["added"]], ["src_03"])
            self.assertNotIn("credit_missing", result)
            from engine.dubflow.docu.project import load_spec, spec_path
            added = load_spec(spec_path(run)).sources[-1]
            self.assertEqual((added.credit["creator"], added.origin_url), ("三维动画制作局", "https://www.bilibili.com/video/BV1HQwtzuE94"))
            again = intake.add_sources(run, [{"video": str(video), "subtitles": str(srt)}], app_root=base, model_root=base,
                                       ffmpeg=Path("ffmpeg"), ffprobe=Path("ffprobe"), probe=lambda path: 60_000)
            self.assertEqual(again["added"], [], "a video already in the pool is not added twice")
            with self.assertRaises(DocuError):
                intake.set_source_credit(run, "src_01", "Unknown")


if __name__ == "__main__":
    unittest.main()
