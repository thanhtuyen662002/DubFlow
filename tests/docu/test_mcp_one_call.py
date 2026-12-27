"""All labels in one call, and a plan made from a cut map (ADR-0078)."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from engine.dubflow.docu import context, matcher, mcp_tools, roughcut, visual
from engine.dubflow.docu.project import DocuError, load_spec, spec_path, work_dir, write_json
from engine.dubflow.mcp.server import Server

from test_docu import make_run
from test_mcp_cuts import _planned, _scene, _shape


def label(text: str, scene: str = "sc_001", **more) -> dict:
    return {"scene_id": scene, "text_en": text, "pos_x": 0.5, "pos_y": 0.88, "width": 0.4, **more}


class Case(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.run_dir = make_run(self.base)
        _planned(self.run_dir)
        self.server = Server(mcp_tools.Install(self.base, Path("ffmpeg"), Path("ffprobe"), self.base),
                             roots=lambda: [self.run_dir.parent.parent], activity=False)

    def tearDown(self):
        self.temp.cleanup()

    def call(self, name, **args):
        return json.loads(self.server.call(name, {"project": str(self.run_dir), **args})[0]["text"])


class SetLabelsTests(Case):
    def test_the_list_replaces_every_label_and_known_ones_keep_their_ids(self):
        self.assertEqual(self.call("set_labels", labels=[label("A"), label("B", clip_index=1), label("A")])["added"], 3)
        found = self.call("set_labels", labels=[label("B", clip_index=1), label("C", "sc_003")])
        self.assertEqual((found["added"], found["kept"], found["removed"]), (1, 1, 2))
        self.assertEqual([(item["id"], item["text"]) for item in roughcut.load_labels(self.run_dir)], [("l002", "B"), ("l004", "C")])
        self.assertEqual(self.call("set_labels", labels=[])["removed"], 2)
        self.assertEqual(roughcut.load_labels(self.run_dir), [])
        # A removed label's id is still never handed out again.
        self.assertEqual(mcp_tools.apply_label(self.run_dir, "sc_001", "D", 0.5, 0.5, 0.3)["label"]["id"], "l005")

    def test_a_wrong_label_changes_nothing_and_every_wrong_one_is_named(self):
        self.call("set_labels", labels=[label("A")])
        with self.assertRaises(DocuError) as caught:
            mcp_tools.set_labels(self.run_dir, [label("ok"), label("x", "sc_009"), label(""), label("y", clip_index=7), "z",
                                                label("w", pos_x=True)])
        for number in (1, 2, 3, 4, 5):
            self.assertIn(f"nhãn {number}:", str(caught.exception))
        self.assertNotIn("nhãn 0:", str(caught.exception))
        self.assertEqual([item["text"] for item in roughcut.load_labels(self.run_dir)], ["A"])

    def test_a_whole_films_labels_fit(self):
        self.assertEqual(self.call("set_labels", labels=[label(f"L{n}") for n in range(120)])["added"], 120)
        with self.assertRaises(DocuError):
            mcp_tools.set_labels(self.run_dir, [label("x")] * (mcp_tools.MAX_LABELS + 1))


MAP = [{"scene_id": "sc_001", "cuts": [{"source_id": "src_02", "start": 10, "length": 2.5}, {"source_id": "src_01", "start": 30}]},
       {"scene_id": "sc_002", "cuts": [{"graphic": 0}, {"source_id": "src_01", "start": 3}]},
       {"scene_id": "sc_003", "cuts": [{"source_id": "src_01", "start": 40}]}]


class PlanFromCutsTests(Case):
    def replan(self, run, by_hand=False):
        """What visual.run {by_hand} leaves: every scene with only its map or slide."""
        self.assertTrue(by_hand)
        plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
        for scene in plan["scenes"]:
            scene["slices"] = [piece for piece in scene["slices"] if piece.get("kind")]
        write_json(run / "visual_plan.json", plan)
        return {"state": "COMPLETED"}

    def test_the_cut_map_is_the_plan(self):
        with mock.patch.object(self.server, "_replan", self.replan):
            found = self.call("plan_visuals", scenes=MAP)
        self.assertEqual((found["state"], found["slices"]), ("COMPLETED", 5))
        self.assertEqual(_shape(_scene(self.run_dir, "sc_001")), [("src_02", 10, 12.5, 0.0), ("src_01", 30, 33.5, 2.5)])
        opening, after = _scene(self.run_dir, "sc_002")["slices"]
        # The map by its number, at its planned length.
        self.assertEqual((opening["kind"], opening["ref"], opening["at"], after["at"], after["end"]), ("map", "map_01", 6.0, 8.0, 5.0))

    def test_a_refused_map_leaves_the_plan_and_the_hand_cuts(self):
        mcp_tools.edit_scene_cuts(self.run_dir, [{"scene_id": "sc_003", "cuts": [{"source_id": "src_02", "start": 5}]}])
        files = [self.run_dir / "visual_plan.json", work_dir(self.run_dir) / visual.OVERRIDES]
        before = [path.read_bytes() for path in files]
        wrong = [*MAP[:2], {"scene_id": "sc_003", "cuts": [{"source_id": "src_09", "start": 0}]}]
        for scenes, says in ((wrong, "src_09"), (MAP[:2], "sc_003"), ([*MAP, MAP[0]], "đúng một lần"), ("x", "sc_001"),
                             ([MAP[0], {"scene_id": "sc_002", "cuts": [{"graphic": 1}]}, MAP[2]], "graphic")):
            with self.subTest(says), self.assertRaisesRegex(DocuError, says):
                mcp_tools.plan_from_cuts(self.run_dir, scenes, self.replan)
            self.assertEqual([path.read_bytes() for path in files], before)
        with self.assertRaisesRegex(DocuError, "hỏng"):
            mcp_tools.plan_from_cuts(self.run_dir, MAP, lambda run, by_hand: {"state": "FAILED", "message": "hỏng"})
        self.assertEqual([path.read_bytes() for path in files], before)

    def test_the_real_planner_chooses_no_footage(self):
        spec = load_spec(spec_path(self.run_dir))
        context.build_all(self.run_dir, spec, lambda path: 60_000)
        write_json(self.run_dir / "documentary_script.json", {**json.loads((self.run_dir / "documentary_script.json").read_text(
            encoding="utf-8"))})
        write_json(self.run_dir / "master_audio_timeline.json", {**json.loads((self.run_dir / "master_audio_timeline.json").read_text(
            encoding="utf-8")), "script_sha256": "s"})

        def runner(_argv, cwd, _cancelled):
            (cwd / "scdet.txt").write_text("lavfi.scd.time=6\n", encoding="utf-8")

        def replan(run, by_hand=False):
            with mock.patch.object(matcher, "plan", side_effect=AssertionError("footage was chosen")):
                return visual.run(run, spec, ffmpeg=Path("ffmpeg"), scanner=None, ocr_identity=None, ffmpeg_runner=runner,
                                  by_hand=by_hand)
        cuts = [{"scene_id": f"sc_00{n}", "cuts": [{"source_id": "src_01", "start": 10 * n}]} for n in (1, 2, 3)]
        found = mcp_tools.plan_from_cuts(self.run_dir, cuts, replan)
        self.assertEqual((found["state"], found["slices"]), ("COMPLETED", 3))
        self.assertEqual(_shape(_scene(self.run_dir, "sc_002")), [("src_01", 20, 24.0, 6.0)])


if __name__ == "__main__":
    unittest.main()
