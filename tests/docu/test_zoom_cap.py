"""The clean framing's crops never zoom past the project's max_zoom (#1271): 1.3 by default, even on 4K sources that
would allow 1.5; a source with no clean window under it says how far it would need."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import clean, mcp_tools, planopts, visual
from engine.dubflow.docu.project import DocuError, context_path, write_json

from test_docu import make_run
from test_mcp_cuts import _planned


def _windows(run: Path, source_id: str, windows: list[list[float]]) -> None:
    path = context_path(run, source_id).with_name(visual.CLEAN_WINDOWS)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, {"schema_version": 1, "key": "k", "windows": windows})


class CapTests(unittest.TestCase):
    def test_the_cap_is_1_3_unless_the_project_says_otherwise(self):
        self.assertEqual(planopts.DEFAULTS["max_zoom"], 1.3)
        self.assertEqual(clean.zmax_for(3840, 2160), 1.5, "a sharp 4K source would allow 1.5")
        self.assertEqual(clean.zmax_for(3840, 2160, 1.3), 1.3)
        self.assertEqual(clean.zmax_for(1920, 1080, 1.45), 1.3, "never more than the source allows")
        self.assertEqual(planopts.checked("max_zoom", 1.25), 1.25)
        self.assertEqual(planopts.checked("max_zoom", None), 1.3)
        for bad in (0.9, 1.6, "1.3", True):
            with self.subTest(bad=bad), self.assertRaises(DocuError):
                planopts.checked("max_zoom", bad)

    def test_saved_windows_past_the_cap_are_not_used(self):
        with TemporaryDirectory() as temp:
            run = Path(temp)
            _windows(run, "src_01", [[0.0, 10.0, 1.45, 0.1, 0.1, 0.69], [10.0, 20.0, 1.25, 0.0, 0.1, 0.8]])
            self.assertEqual(visual.zoom_cap(run), 1.3)
            self.assertIsNone(visual.clean_crop(run, {"sources": []}, "src_01", 2.0, 6.0), "1.45x is past 1.3")
            self.assertEqual(visual.clean_crop(run, {"sources": []}, "src_01", 12.0, 16.0), [0.0, 0.1, 0.8])
            planopts.save(run, {"max_zoom": 1.5})
            self.assertEqual(visual.clean_crop(run, {"sources": []}, "src_01", 2.0, 6.0), [0.1, 0.1, 0.69])

    def test_the_framing_and_the_warning_say_what_limits_the_crop(self):
        framing = visual._clean_framing([[0.0, 4.0, 1.2, 0.0, 0.0, 0.84]], [3840, 2160], 1.3)
        self.assertEqual((framing["clean"]["zmax"], framing["clean"]["zmax_source"]), (1.3, 1.5))
        self.assertNotIn("zmax_source", visual._clean_framing([], [1920, 1080], 1.3)["clean"])
        warning = visual.no_clean_warning("src_05", 1.3, 1.5)
        self.assertIn("≤ 1.3x (max_zoom", warning)
        self.assertIn("phóng đến 1.5x: tăng max_zoom", warning)
        self.assertNotIn("tăng max_zoom", visual.no_clean_warning("src_05", 1.3, 1.3))


class HandCropTests(unittest.TestCase):
    def test_a_hand_crop_past_the_cap_is_kept_with_a_warning(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            _planned(run)
            close = mcp_tools.replace_clip(run, "sc_003", 0, "src_01", 30.0, {"x": 0.1, "y": 0.1, "size": 0.7})
            self.assertEqual(close["slice"]["crop"], [0.1, 0.1, 0.7])
            self.assertIn("1.43x, quá max_zoom 1.3x", close["zoom_warning"])
            fine = mcp_tools.replace_clip(run, "sc_003", 0, "src_01", 30.0, {"x": 0.1, "y": 0.1, "size": 0.8})
            self.assertNotIn("zoom_warning", fine)
            # 1 / 1.3 written to 4 decimals (1.30005x) and to the hint's 3 (1.3004x) are at the cap, not past it.
            for size in (0.7692, 0.769):
                at_cap = mcp_tools.replace_clip(run, "sc_003", 0, "src_01", 30.0, {"x": 0.1, "y": 0.1, "size": size})
                self.assertNotIn("zoom_warning", at_cap, size)
            self.assertTrue(visual.zooms_past(0.768, 1.3))
            cuts = mcp_tools.edit_scene_cuts(run, [{"scene_id": "sc_001", "cuts": [
                {"source_id": "src_01", "start": 10, "length": 2, "crop": {"x": 0.05, "y": 0.0, "size": 0.68}},
                {"source_id": "src_02", "start": 3, "crop": {"x": 0.0, "y": 0.0, "size": 0.9}}]}])
            self.assertIn("1 lát cắt có crop phóng quá max_zoom 1.3x (sc_001#0)", cuts["zoom_warning"])


if __name__ == "__main__":
    unittest.main()
