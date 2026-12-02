"""Clean picture framing (ADR-0062): crop geometry, clean windows, bars, frame-grid seeks, crops through the plan."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from engine.dubflow.docu import clean, matcher, mcp_tools, roughcut, visual
from engine.dubflow.docu.project import DocuError, load_spec, spec_path, write_json

from test_docu import make_run
from test_mcp_cuts import _planned, _scene


def _scan(samples, pictures=(), frame=(960, 540)):
    return {"frame": list(frame), "samples": [[t, boxes] for t, boxes in samples], "pictures": [[t, box] for t, box in pictures]}


class GeometryTests(unittest.TestCase):
    def test_base_rect_and_zoom_cap(self):
        self.assertEqual(clean.base_rect(16 / 9), (0.0, 0.0, 1.0, 1.0))
        left, top, width, height = clean.base_rect(4 / 3)
        self.assertAlmostEqual(top, 0.125)
        self.assertAlmostEqual(height, 0.75)
        self.assertEqual((left, width), (0.0, 1.0))
        self.assertEqual(clean.zmax_for(1920, 1080), 1.3)
        self.assertEqual(clean.zmax_for(3840, 2160), 1.5)  # 4K stays sharp at 1.5x
        self.assertEqual(clean.zmax_for(2560, 1440), 1.333)
        self.assertEqual(clean.zmax_for(None, None), 1.3)

    def test_best_crop_keeps_text_out(self):
        self.assertEqual(clean.best_crop([], 1.3), (1.0, 0.0, 0.0, 1.0))
        # A caption on the bottom rows: a slight zoom from the top clears it.
        zoom, x, y, size = clean.best_crop([[0.3, 0.9, 0.4, 0.06]], 1.3)
        self.assertLessEqual(zoom, 1.16)
        self.assertLessEqual(y + size, 0.9 - clean.MARGIN + 1e-6)
        # A logo in the top-left corner and a caption at the bottom: the crop sits between them.
        zoom, x, y, size = clean.best_crop([[0.02, 0.02, 0.12, 0.08], [0.3, 0.9, 0.4, 0.06]], 1.3)
        self.assertTrue(x >= 0.14 or y >= 0.1)
        self.assertLessEqual(y + size, 0.9)
        # Text across the middle of the frame cannot be cropped away within 1.3x.
        self.assertIsNone(clean.best_crop([[0.1, 0.45, 0.8, 0.1]], 1.3))

    def test_checked_crop_and_pixels(self):
        self.assertEqual(clean.checked_crop({"x": 0.1, "y": 0.05, "size": 0.8}), [0.1, 0.05, 0.8])
        self.assertEqual(clean.checked_crop([0.1, 0.05, 0.8]), [0.1, 0.05, 0.8])
        self.assertIsNone(clean.checked_crop(None))
        for bad in ({"x": 0.1}, {"x": "a", "y": 0, "size": 0.9}, {"x": 0, "y": 0, "size": 0.5}, {"x": 0.3, "y": 0, "size": 0.9}):
            with self.assertRaises(DocuError):
                clean.checked_crop(bad)
        w, h, x, y = clean.crop_pixels(1920, 1080, [0.1, 0.05, 0.8])
        self.assertEqual((w, h), (1536, 864))
        self.assertTrue(w % 2 == 0 and h % 2 == 0, "even sizes for 4:2:0")
        # A 4:3 source: the crop is taken inside its 16:9 base, below the top band.
        w, h, x, y = clean.crop_pixels(1440, 1080, [0.0, 0.0, 1.0])
        self.assertEqual((w, h, x, y), (1440, 810, 0, 135))
        self.assertEqual(clean.crop_json([0.0, 0.1, 0.8]), {"x": 0.0, "y": 0.1, "size": 0.8, "zoom": 1.25})


class BarTests(unittest.TestCase):
    def test_letterbox_and_pillarbox_are_found(self):
        frame = np.zeros((540, 960), np.uint8)
        frame[42:498, :] = 120  # letterbox rows like s-qingshuihe (84-996 at 1080p)
        box = clean.picture_box(frame)
        self.assertEqual(box, [0.0, round(42 / 540, 4), 1.0, round(498 / 540, 4)])
        bars = clean.bar_boxes(box)
        self.assertEqual(len(bars), 2)
        frame = np.zeros((540, 960), np.uint8)
        frame[:, 120:840] = 90
        self.assertEqual(clean.bar_boxes(clean.picture_box(frame))[0][0], 0.0)
        self.assertIsNone(clean.picture_box(np.zeros((540, 960), np.uint8)), "a black frame has no picture")
        self.assertEqual(clean.bar_boxes([0.0, 0.0, 1.0, 1.0]), [])

    def test_shot_box_takes_what_nearly_every_frame_shows(self):
        boxes = [[0.0, 0.08, 1.0, 0.92]] * 9 + [[0.0, 0.0, 1.0, 1.0]]
        self.assertEqual(clean.shot_box(boxes), [0.0, 0.08, 1.0, 0.92])
        self.assertIsNone(clean.shot_box([None, None]))


class WindowTests(unittest.TestCase):
    def test_runs_cut_around_a_wandering_credit(self):
        # Thirty seconds, one shot; a faint credit drifting across the middle of the frame from 11 to 12.5 s (like
        # BV1HQwtzuE94 at 11.17-12.37): no crop within 1.3x clears it, so the shot splits around it.
        samples = [(t / 2, [[0.2 + 0.05 * t - 1.1, 0.45, 0.3, 0.08]] if 11.0 <= t / 2 <= 12.5 else []) for t in range(60)]
        found = clean.runs(_scan(samples), [], 30.0)
        self.assertEqual(len(found), 2)
        first, second = found
        self.assertLessEqual(first[1], 11.0)
        self.assertGreaterEqual(second[0], 12.5)
        self.assertTrue(all(window[2] == 1.0 for window in found), "no zoom where there is no text")

    def test_runs_respect_shots_bars_and_blocks(self):
        samples = [(t / 2, []) for t in range(40)]
        pictures = [(t / 2, [0.0, 0.08, 1.0, 0.92]) for t in range(40)]
        found = clean.runs(_scan(samples, pictures), [10.0], 20.0)
        self.assertEqual(len(found), 2, "one window per shot")
        self.assertTrue(all(window[2] > 1.0 for window in found), "the letterbox bars are cropped away")
        self.assertTrue(all(window[0] >= 10.0 or window[1] <= 10.0 for window in found), "no window crosses a cut")
        blocked = clean.runs(_scan(samples, pictures), [10.0], 20.0, blocked=[[3.0, 6.0]])
        self.assertTrue(all(b <= 3.0 or a >= 6.0 for a, b, *_ in blocked))
        self.assertEqual(clean.tiers(found)[">1.3"], 0.0)

    def test_recurring_middle_text_is_not_a_logo(self):
        # A label in the middle of the frame in a fifth of the samples, a watermark in the top-right corner in all.
        samples = [(t / 2, [[0.85, 0.03, 0.1, 0.06]] + ([[0.4, 0.45, 0.2, 0.08]] if t % 5 == 0 else [])) for t in range(100)]
        logos = clean.persistent(samples)
        self.assertEqual(len(logos), 1)
        self.assertGreater(logos[0][0], 0.8)

    def test_window_crop_and_span_crop(self):
        windows = [[1.0, 5.0, 1.1, 0.0, 0.0, 0.9091]]
        self.assertEqual(clean.window_crop(windows, 2.0, 4.0), [0.0, 0.0, 0.9091])
        self.assertIsNone(clean.window_crop(windows, 4.0, 6.0))
        samples = [(t / 2, [[0.3, 0.9, 0.4, 0.06]]) for t in range(20)]
        crop = clean.crop_for_span(_scan(samples), [], 10.0, 2.0, 4.0)
        self.assertIsNotNone(crop)
        self.assertLess(crop[1] + crop[2], 0.9)
        self.assertIsNone(clean.crop_for_span(_scan([(t / 2, [[0.1, 0.45, 0.8, 0.1]]) for t in range(20)]), [], 10.0, 2.0, 4.0))


class RenderTests(unittest.TestCase):
    def test_seek_lands_on_the_frame_grid(self):
        # Tập 2's joint: a slice at 171.574 of a 30 fps reel; the seek starts half a frame before the grid point.
        seek = roughcut.seek_time(185.267, 171.574)
        self.assertAlmostEqual(seek, 185.267 + (round(171.574 * 30) / 30 - 171.574) - 0.5 / 30, places=9)
        self.assertEqual(roughcut.seek_time(0.0, 0.0), 0.0)
        # Microsecond seeks: a millisecond-rounded seek could land on the frame before.
        argv = roughcut.slice_argv(Path("ffmpeg"), Path("a.mp4"), 1.234567891, 60, "null", "libx264", Path("o.mp4"))
        self.assertIn("1.234568", argv)

    def test_clean_filter_crops_then_scales(self):
        text = roughcut.clean_filter(1920, 1080, [0.1, 0.05, 0.8], frames=90, ken_burns=False)
        self.assertTrue(text.startswith("[0:v]crop=1536:864:192:54,"))
        self.assertIn("scale=1920:1080", text)
        self.assertTrue(text.endswith("[video]"))
        self.assertNotIn("boxblur", text)


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.run = make_run(Path(self.temp.name))
        _planned(self.run)

    def tearDown(self):
        self.temp.cleanup()

    def test_matcher_cuts_only_inside_clean_windows(self):
        source = matcher.Source("src_01", 60.0, (), False, (), (), False, True, clean=((5.0, 9.0), (30.0, 40.0)))
        self.assertEqual(tuple(source.windows), ((5.0, 9.0), (30.0, 40.0)))

    def test_scene_cut_and_replaced_slice_carry_a_crop(self):
        mcp_tools.edit_scene_cuts(self.run, [{"scene_id": "sc_001", "cuts": [
            {"source_id": "src_01", "start": 10, "length": 2, "crop": {"x": 0.05, "y": 0.0, "size": 0.85}},
            {"source_id": "src_02", "start": 3, "cover": {"band": {"top": 0.8, "bottom": 0.95}, "logos": []},
             "crop": {"x": 0.0, "y": 0.0, "size": 0.9}}]}])
        first, second = _scene(self.run, "sc_001")["slices"]
        self.assertEqual(first["crop"], [0.05, 0.0, 0.85])
        self.assertEqual(second["crop"], [0.0, 0.0, 0.9])
        self.assertNotIn("cover", second, "a cropped cut is never covered")
        state = mcp_tools.inspect(self.run)
        self.assertEqual(state["chapters"][0]["scenes"][0]["slices"][0]["crop"]["zoom"], 1.176)
        mcp_tools.replace_clip(self.run, "sc_003", 0, "src_01", 30.0, {"x": 0.1, "y": 0.1, "size": 0.8})
        self.assertEqual(_scene(self.run, "sc_003")["slices"][0]["crop"], [0.1, 0.1, 0.8])
        saved = visual.load_overrides(self.run)
        self.assertIn("crop", json.dumps(saved))
        with self.assertRaises(DocuError):
            mcp_tools.edit_scene_cuts(self.run, [{"scene_id": "sc_001", "cuts": [{"source_id": "src_01", "start": 1,
                                                                                    "crop": {"x": 0, "y": 0, "size": 0.4}}]}])

    def test_a_map_without_footage_is_kept_by_index(self):
        # The satellite map's slice has no source (it is drawn); keeping it by index used to fail.
        plan = json.loads((self.run / "visual_plan.json").read_text(encoding="utf-8"))
        plan["scenes"][1]["slices"][1].update({"source_id": "", "start": 0.0, "end": 2.0})
        write_json(self.run / "visual_plan.json", plan)
        mcp_tools.edit_scene_cuts(self.run, [{"scene_id": "sc_002", "cuts": [{"source_id": "src_02", "start": 5, "length": 1.5},
                                                                             {"planned": 1}]}])
        map_cut = _scene(self.run, "sc_002")["slices"][1]
        self.assertEqual((map_cut["kind"], map_cut["source_id"], map_cut["at"], map_cut["duration"]), ("map", "", 7.5, 2.5))

    def test_clean_mode_fills_hand_cuts_from_the_scan(self):
        raw = json.loads(spec_path(self.run).read_text(encoding="utf-8"))
        raw["cinematic_framing_preset"] = "clean"
        write_json(spec_path(self.run), raw)
        load_spec(spec_path(self.run))
        plan = json.loads((self.run / "visual_plan.json").read_text(encoding="utf-8"))
        plan["cinematic_framing_preset"] = "clean"
        write_json(self.run / "visual_plan.json", plan)
        folder = visual.context_path(self.run, "src_02").parent
        folder.mkdir(parents=True, exist_ok=True)
        write_json(folder / visual.CLEAN_SCAN, _scan([(t / 2, [[0.3, 0.9, 0.4, 0.06]]) for t in range(60)]))
        mcp_tools.edit_scene_cuts(self.run, [{"scene_id": "sc_003", "cuts": [{"source_id": "src_02", "start": 4}]}])
        crop = _scene(self.run, "sc_003")["slices"][0]["crop"]
        self.assertLess(crop[1] + crop[2], 0.9, "the caption rows are cropped away")
        result = visual.reframe(self.run, "letterbox_235")
        self.assertTrue(result["replan"])


if __name__ == "__main__":
    unittest.main()
