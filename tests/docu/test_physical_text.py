"""#1272: the clean framing tells the picture from an overlay. Dense texture and a still camera's scene are not marks;
a stretch tagged physical_text may show text inside the picture (NASA on a rocket, NO STEP on a panel) while tags,
camera ids and captions at the frame's edges still count."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from engine.dubflow.docu import clean, ingest, risks, textcheck, visual
from engine.dubflow.docu.project import work_dir, write_json
from test_docu import make_run
from test_ingest import _frame
from test_mcp_cuts import _planned

MIDDLE = [0.3, 0.3, 0.4, 0.4]       # a logo painted on the rocket: no 1.3x crop keeps it out
CAMERA_ID = [0.02, 0.03, 0.12, 0.05]  # a camera id in the top-left corner


def _share(background: float, ring_share: float, strokes: float, seed: int = 1) -> tuple[np.ndarray, list[float]]:
    """A held-edge share map (215 x 383) with a 30 x 20 px box at (200, 100): ``strokes`` of its pixels held in 0.9 of
    the looks, ``ring_share`` of the pixels around it held in 0.5, the rest ``background``."""
    rng = np.random.default_rng(seed)
    share = np.full((215, 383), background, np.float32)
    around = rng.random((215, 383)) < ring_share
    share[around] = 0.5
    box = share[100:120, 200:230]
    box[rng.random(box.shape) < strokes] = 0.9
    return share, [200 / 383, 100 / 215, 30 / 383, 20 / 215]


class OverlayTests(unittest.TestCase):
    def test_a_logo_has_dense_strokes_over_calm_surroundings(self):
        share, box = _share(0.1, 0.0, 0.25)
        self.assertTrue(ingest.overlay_like(share, box))

    def test_a_faint_logo_over_surroundings_that_never_hold_is_kept(self):
        share, box = _share(0.05, 0.0, 0.03)
        self.assertTrue(ingest.overlay_like(share, box))

    def test_girders_and_a_still_cameras_scene_are_the_picture(self):
        busy, box = _share(0.2, 0.5, 0.04)  # sparse strokes amid texture that holds as often
        self.assertFalse(ingest.overlay_like(busy, box))
        still, box = _share(0.1, 0.35, 0.3)  # dense strokes, but the scene around holds too
        self.assertFalse(ingest.overlay_like(still, box))
        sparse, box = _share(0.0, 0.05, 0.04)  # a dark still scene: few strokes, a few held edges around
        self.assertFalse(ingest.overlay_like(sparse, box))

    def test_the_scan_keeps_what_it_found_to_be_the_picture(self):
        counter = ingest.MarkCounter()
        for seed in range(12):
            for _ in range(2):
                counter.add(_frame(seed))  # a scene that changes in every look, with a corner logo
        marks, picture, looks = counter.sorted()
        self.assertEqual((len(marks), picture, looks), (1, [], 12))
        self.assertEqual(counter.result(), (marks, looks))
        # A box held amid a scene that holds too (a still camera): the picture, kept apart.
        still = ingest.MarkCounter()
        share, _box = _share(0.1, 0.35, 0.3)
        still.held, still.looks = np.round(share * 12).astype(np.uint16), 12
        marks, picture, _looks = still.sorted()
        self.assertEqual(marks, [])
        self.assertEqual(len(picture), 1)


def _scan(boxes: list[list[float]], seconds: int = 20) -> dict:
    return {"frame": [960, 540], "samples": [[t / 2, [list(box) for box in boxes]] for t in range(seconds * 2)], "pictures": []}


class PhysicalTextTests(unittest.TestCase):
    def test_spots_inside_the_picture(self):
        self.assertTrue(clean.physical_spot(MIDDLE))
        for box in (CAMERA_ID, [0.4, 0.85, 0.2, 0.08], [0.88, 0.4, 0.1, 0.1], [0.4, 0.02, 0.2, 0.05]):
            self.assertFalse(clean.physical_spot(box), box)

    def test_a_tagged_stretch_may_show_text_in_the_picture_but_not_a_camera_id(self):
        scan = _scan([MIDDLE, CAMERA_ID])
        self.assertEqual(clean.runs(scan, [], 20.0), [], "the logo on the rocket leaves no clean window")
        windows = clean.runs(scan, [], 20.0, physical=[[0.0, 20.0]])
        self.assertTrue(windows)
        for _a, _b, zoom, x, y, size in windows:
            self.assertLessEqual(zoom, clean.ZMAX + 1e-6)
            self.assertGreaterEqual(y, 0.08 - 1e-6, "the camera id stays out")
        self.assertIsNone(clean.crop_for_span(scan, [], 20.0, 2.0, 6.0))
        self.assertIsNotNone(clean.crop_for_span(scan, [], 20.0, 2.0, 6.0, physical=[[0.0, 20.0]]))
        # Outside the tagged stretch nothing changes; a mark inside the picture is allowed there too.
        self.assertIsNone(clean.crop_for_span(scan, [], 20.0, 2.0, 6.0, physical=[[10.0, 20.0]]))
        self.assertIsNotNone(clean.crop_for_span(_scan([]), [], 20.0, 2.0, 6.0, marks=[MIDDLE], physical=[[0.0, 20.0]]))
        self.assertNotEqual(clean.windows_key({}, [], 20.0, 1.3, [], []), clean.windows_key({}, [], 20.0, 1.3, [], [], [[0, 20]]))

    def test_a_hand_pick_over_a_mark_in_the_picture_is_not_refused(self):
        entry = {"id": "src_01", "framing": {"frame_size": [1920, 1080]}, "ingest": {"marks": [MIDDLE]}}
        piece = {"source_id": "src_01", "start": 2.0, "end": 5.0, "crop": [0.1, 0.1, 0.8]}
        scene = {"scene_id": "sc_001"}
        self.assertIn("mark", risks.slice_reasons(piece, entry, scene, preset="clean", cuts=[], nc=False))
        entry["ingest"]["physical"] = [[0.0, 10.0]]
        self.assertNotIn("mark", risks.slice_reasons(piece, entry, scene, preset="clean", cuts=[], nc=False))
        entry["ingest"]["marks"] = [CAMERA_ID]
        piece["crop"] = [0.0, 0.0, 0.8]
        self.assertIn("mark", risks.slice_reasons(piece, entry, scene, preset="clean", cuts=[], nc=False))

    def test_reads_in_the_picture_are_dropped_and_captions_kept(self):
        size, crop = [3840, 2160], [0.1, 0.1, 0.8]
        # The window is 3072 x 1728 px of the frame, read at 1920 wide (scale 1.6).
        box = textcheck.frame_box([600, 400, 900, 500], size, crop)
        self.assertAlmostEqual(box[0], (384 + 600 * 1.6) / 3840, places=4)
        self.assertAlmostEqual(box[3], 100 * 1.6 / 2160, places=4)
        rows = [[1.0, [["NASA", 0.9, [600, 400, 900, 500]], ["SUBTITLE", 0.9, [500, 1000, 1400, 1060]]]], [1.25, []]]
        kept = textcheck.overlay_reads(rows, size, crop)
        self.assertEqual([[t, [r[0] for r in readings]] for t, readings in kept], [[1.0, ["SUBTITLE"]], [1.25, []]])


class TaggingTests(unittest.TestCase):
    def test_the_tag_reaches_the_plan_and_the_windows(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            _planned(run)
            done = visual.set_shot_sizes(run, "src_01", marks=[{"start": 0, "end": 30, "mark": "physical_text"}])
            self.assertEqual(done["marks"], [[0.0, 30.0, "physical_text"]])
            self.assertEqual(visual.physical_spans(run, "src_01"), [[0.0, 30.0]])
            plan = json.loads((run / visual.PLAN).read_text(encoding="utf-8"))
            entry = next(item for item in plan["sources"] if item["id"] == "src_01")
            self.assertEqual(entry["ingest"]["physical"], [[0.0, 30.0]])
            visual.set_shot_sizes(run, "src_01", marks=[{"start": 0, "end": 30, "mark": None}])
            plan = json.loads((run / visual.PLAN).read_text(encoding="utf-8"))
            entry = next(item for item in plan["sources"] if item["id"] == "src_01")
            self.assertNotIn("physical", entry.get("ingest") or {})

    def test_old_frame_scans_are_known(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "frame_scan.json"
            write_json(path, {"schema_version": 1, "marks": [MIDDLE]})
            self.assertTrue(visual.stale_marks(path))
            write_json(path, {"schema_version": 1, "marks": [], "picture_marks": [MIDDLE]})
            self.assertFalse(visual.stale_marks(path))
            self.assertFalse(visual.stale_marks(Path(temp) / "missing.json"))


if __name__ == "__main__":
    unittest.main()
