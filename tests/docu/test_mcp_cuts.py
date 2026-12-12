"""Free documentary cuts over MCP: scenes and the film's own time, not limited to the planned slices (#1022)."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import mcp_tools, visual
from engine.dubflow.docu.project import DocuError, work_dir, write_json
from engine.dubflow.mcp.server import TOOLS, Server

from test_docu import make_run


def _planned(run: Path) -> None:
    """Three scenes (0-6, 6-10, 10-16 s) over two sources; scene 2's second slice is the satellite map."""
    write_json(run / "documentary_script.json", {"project_title": "Dam", "script_sha256": "s", "chapters": [
        {"chapter_type": "HOOK", "scenes": [{"scene_id": f"sc_00{n}", "narration_text": f"Line {n}.", "needs_review": False,
                                             "review_notes": []} for n in (1, 2, 3)]}]})
    write_json(run / "master_audio_timeline.json", {"duration": 16.0, "scenes": [
        {"scene_id": "sc_001", "start": 0.0, "end": 5.5, "slot_end": 6.0}, {"scene_id": "sc_002", "start": 6.0, "end": 9.5, "slot_end": 10.0},
        {"scene_id": "sc_003", "start": 10.0, "end": 15.5, "slot_end": 16.0}]})
    write_json(run / "visual_plan.json", {"script_sha256": "s", "duration": 16.0, "graphics": {"map_01": {"kind": "map", "scene_id": "sc_002"}},
                                          "sources": [{"id": "src_01", "duration": 60.0, "framing": {}}, {"id": "src_02", "duration": 30.0, "framing": {}}],
                                          "scenes": [
        {"scene_id": "sc_001", "start": 0.0, "end": 6.0, "warnings": [], "slices": [
            {"source_id": "src_01", "start": 1.0, "end": 4.0, "at": 0.0, "tier": 0},
            {"source_id": "src_02", "start": 2.0, "end": 5.0, "at": 3.0, "tier": 0}]},
        {"scene_id": "sc_002", "start": 6.0, "end": 10.0, "warnings": [], "slices": [
            {"source_id": "src_01", "start": 10.0, "end": 12.0, "at": 6.0, "tier": 0},
            {"source_id": "src_01", "start": 20.0, "end": 22.0, "at": 8.0, "tier": 1, "kind": "map", "ref": "map_01"}]},
        {"scene_id": "sc_003", "start": 10.0, "end": 16.0, "warnings": [], "slices": [
            {"source_id": "src_02", "start": 0.0, "end": 6.0, "at": 10.0, "tier": 0}]}], "warnings": []})


def _scene(run: Path, scene_id: str) -> dict:
    plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
    return next(scene for scene in plan["scenes"] if scene["scene_id"] == scene_id)


def _shape(scene: dict) -> list[tuple]:
    return [(piece["source_id"], piece["start"], piece["end"], piece["at"]) for piece in scene["slices"]]


class SceneCutTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.run = make_run(Path(self.temp.name))
        _planned(self.run)

    def tearDown(self):
        self.temp.cleanup()

    def test_a_scene_is_cut_freely_by_lengths_and_times(self):
        result = mcp_tools.edit_scene_cuts(self.run, [{"scene_id": "sc_001", "cuts": [
            {"source_id": "src_02", "start": 10, "length": 1.2},
            {"source_id": "src_01", "start": 30},
            {"source_id": "src_02", "start": 0, "at": 2.5, "length": 0.5},
            {"source_id": "src_01", "start": 50, "cover": {"band": {"top": 0.8, "bottom": 0.95}, "logos": [[0.85, 0.05, 0.1, 0.08]]}}]}])
        # Four cuts where the plan had two, tiling the scene: 0-1.2, 1.2-2.5, 2.5-3.0, 3.0-6.0.
        self.assertEqual(_shape(_scene(self.run, "sc_001")), [("src_02", 10.0, 11.2, 0.0), ("src_01", 30.0, 31.3, 1.2),
                                                              ("src_02", 0.0, 0.5, 2.5), ("src_01", 50.0, 53.0, 3.0)])
        last = _scene(self.run, "sc_001")["slices"][-1]
        self.assertEqual(last["cover"], {"band": {"top": 0.8, "bottom": 0.95, "share": 1.0}, "logos": [[0.85, 0.05, 0.1, 0.08]]})
        self.assertEqual(result["edited"][0]["slices"][-1]["cover"]["logos"], [[0.85, 0.05, 0.1, 0.08]])
        self.assertTrue(all(piece["hand_picked"] for piece in result["edited"][0]["slices"]))
        self.assertEqual(_shape(_scene(self.run, "sc_003")), [("src_02", 0.0, 6.0, 10.0)], "scenes not named are left alone")
        saved = visual.load_overrides(self.run)["scenes"]["sc_001"]
        self.assertEqual((saved["start"], saved["end"], len(saved["slices"])), (0.0, 6.0, 4), "a new plan keeps the scene")

    def test_one_long_cut_can_cover_a_whole_scene_and_a_planned_map_is_kept(self):
        mcp_tools.edit_scene_cuts(self.run, [{"scene_id": "sc_003", "cuts": [{"source_id": "src_01", "start": 40}]},
                                             {"scene_id": "sc_002", "cuts": [{"source_id": "src_02", "start": 5, "length": 1}, {"planned": 1}]}])
        self.assertEqual(_shape(_scene(self.run, "sc_003")), [("src_01", 40.0, 46.0, 10.0)])
        map_cut = _scene(self.run, "sc_002")["slices"][1]
        self.assertEqual((map_cut["at"], map_cut["kind"], map_cut["ref"], map_cut["source_id"], map_cut["start"]), (7.0, "map", "map_01", "src_01", 20.0))
        state = mcp_tools.inspect(self.run)
        scene = state["chapters"][0]["scenes"][1]
        self.assertEqual((scene["cut_from"], scene["cut_to"], scene["slices"][1]["graphic"]), (6.0, 10.0, "map"))

    def test_planned_indices_are_pinned_to_the_plan_they_were_read_from(self):
        # The Fehmarnbelt film (2026-12-12): a cut list made on an older plan swapped the fly-in map for a duplicate.
        revision = mcp_tools.inspect(self.run)["chapters"][0]["scenes"][1]["revision"]
        self.assertEqual(revision, mcp_tools.scene_revision(_scene(self.run, "sc_002")))
        pinned = {"scene_id": "sc_002", "revision": revision,
                  "cuts": [{"source_id": "src_02", "start": 5, "length": 1}, {"planned": 1, "source_id": "src_01", "start": 20}]}
        plan = json.loads((self.run / "visual_plan.json").read_text(encoding="utf-8"))
        plan["scenes"][1]["slices"].reverse()  # a new plan: the map is slice 0 now
        write_json(self.run / "visual_plan.json", plan)
        with self.assertRaisesRegex(DocuError, "sc_002 đã đổi từ lần đọc có revision"):
            mcp_tools.edit_scene_cuts(self.run, [pinned])
        with self.assertRaisesRegex(DocuError, "giờ là src_01 từ 10 s, không phải src_01 từ 20 s"):
            mcp_tools.edit_scene_cuts(self.run, [{**pinned, "revision": None}])
        with self.assertRaisesRegex(DocuError, "không phải src_02"):
            mcp_tools.edit_scene_cuts(self.run, [{"scene_id": "sc_002", "cuts": [{"planned": 0, "source_id": "src_02"}]}])
        done = mcp_tools.edit_scene_cuts(self.run, [{"scene_id": "sc_002", "cuts": [
            {"source_id": "src_02", "start": 5, "length": 1}, {"planned": 0, "source_id": "src_01", "start": 20}]}])
        self.assertEqual(done["edited"][0]["revision"], mcp_tools.scene_revision(_scene(self.run, "sc_002")))
        self.assertEqual(_scene(self.run, "sc_002")["slices"][1].get("kind"), "map")

    def test_a_hand_cut_scene_with_a_satellite_map_survives_a_new_plan(self):
        # The Fehmarnbelt film (2026-12-12): the satellite map has no source (""), and a new plan dropped the scene's cuts.
        plan = json.loads((self.run / "visual_plan.json").read_text(encoding="utf-8"))
        plan["scenes"][1]["slices"][1].update(source_id="", start=0.0, end=4.5)
        write_json(self.run / "visual_plan.json", plan)
        fresh = json.loads((self.run / "visual_plan.json").read_text(encoding="utf-8"))
        mcp_tools.edit_scene_cuts(self.run, [{"scene_id": "sc_002", "cuts": [
            {"source_id": "src_02", "start": 5, "length": 1.5}, {"planned": 1}]}])
        cut = _shape(_scene(self.run, "sc_002"))
        self.assertEqual(visual.apply_overrides(self.run, fresh), [])
        scene = next(item for item in fresh["scenes"] if item["scene_id"] == "sc_002")
        self.assertEqual(_shape(scene), cut)
        self.assertEqual((scene["slices"][1]["kind"], scene["slices"][1]["ref"]), ("map", "map_01"))
        # A new plan without the map: the cut has no picture for that place, so the scene goes back to the plan's.
        gone = json.loads(json.dumps(fresh))
        gone["graphics"] = {}
        gone["scenes"][1]["slices"] = plan["scenes"][1]["slices"][:1]
        self.assertIn("không còn chỗ", visual.apply_overrides(self.run, gone)[0])

    def test_hand_edits_keep_the_plan_flow_current(self):
        # The Fehmarnbelt film (2026-12-12): inspect_timeline_state's plan_flow still counted cuts edited away.
        from engine.dubflow.docu import continuity
        plan = json.loads((self.run / "visual_plan.json").read_text(encoding="utf-8"))
        plan["flow"] = {"stale": True}
        write_json(self.run / "visual_plan.json", plan)
        mcp_tools.edit_scene_cuts(self.run, [{"scene_id": "sc_003", "cuts": [{"source_id": "src_01", "start": 10.5}]}])
        plan = json.loads((self.run / "visual_plan.json").read_text(encoding="utf-8"))
        self.assertEqual(plan["flow"], continuity.analyse(plan, {})["summary"])
        self.assertEqual(plan["flow"]["reused"], 1, "src_01 10.5 s on shows again what sc_002 shows")
        plan["flow"] = {"stale": True}
        write_json(self.run / "visual_plan.json", plan)
        mcp_tools.replace_clip(self.run, "sc_003", 0, "src_02", 20.0)
        self.assertNotIn("stale", mcp_tools.inspect(self.run)["plan_flow"])

    def test_cuts_that_take_out_a_map_or_data_slide_report_it(self):
        # #1173: a graphic no slice draws is not in the film; inspect and the cut tools say so.
        plan = json.loads((self.run / "visual_plan.json").read_text(encoding="utf-8"))
        plan["graphics"]["info_01"] = {"kind": "share", "title": "Tariff", "value": "25%", "scene_id": "sc_003"}
        plan["scenes"][2]["slices"][0].update({"kind": "infographic", "ref": "info_01"})
        write_json(self.run / "visual_plan.json", plan)
        self.assertEqual(mcp_tools.inspect(self.run)["unplaced_graphics"], [])
        kept = mcp_tools.edit_scene_cuts(self.run, [{"scene_id": "sc_002", "cuts": [{"source_id": "src_02", "start": 5, "length": 1},
                                                                                    {"planned": 1}]}])
        self.assertNotIn("unplaced_graphics", kept, "the map is still drawn")
        cut = mcp_tools.edit_scene_cuts(self.run, [{"scene_id": "sc_002", "cuts": [{"source_id": "src_02", "start": 5}]}])
        self.assertEqual(cut["unplaced_graphics"], [{"ref": "map_01", "kind": "map", "scene_id": "sc_002"}])
        replaced = mcp_tools.replace_clip(self.run, "sc_003", 0, "src_01", 30.0)
        self.assertEqual(replaced["unplaced_graphics"], [{"ref": "map_01", "kind": "map", "scene_id": "sc_002"},
                                                         {"ref": "info_01", "kind": "share", "scene_id": "sc_003"}])
        self.assertEqual(mcp_tools.inspect(self.run)["unplaced_graphics"], replaced["unplaced_graphics"])

    def test_bad_cuts_are_refused_and_change_nothing(self):
        before = (self.run / "visual_plan.json").read_bytes()
        cases = [([{"scene_id": "sc_009", "cuts": [{"source_id": "src_01", "start": 0}]}], "sc_009"),
                 ([{"scene_id": "sc_001", "cuts": []}], "đoạn cắt"),
                 ([{"scene_id": "sc_001", "cuts": [{"source_id": "src_01", "start": 0}, {"source_id": "src_02", "start": 0}]}], "length"),
                 ([{"scene_id": "sc_001", "cuts": [{"source_id": "src_01", "start": 0, "length": 0.2}, {"source_id": "src_02", "start": 0}]}], "0.5"),
                 ([{"scene_id": "sc_001", "cuts": [{"source_id": "src_07", "start": 0}]}], "src_07"),
                 ([{"scene_id": "sc_001", "cuts": [{"planned": 5}]}], "planned"),
                 ([{"scene_id": "sc_001", "cuts": [{"source_id": "src_01", "start": 0, "cover": {"band": {"top": 0.9, "bottom": 0.1}}}]}], "Dải che"),
                 ("sc_001", "scenes")]
        for scenes, words in cases:
            with self.subTest(words=words), self.assertRaises(DocuError) as caught:
                mcp_tools.edit_scene_cuts(self.run, scenes)
            self.assertIn(words, str(caught.exception))
        self.assertEqual((self.run / "visual_plan.json").read_bytes(), before)
        (self.run / "visual_plan.json").unlink()
        with self.assertRaises(DocuError) as caught:
            mcp_tools.edit_scene_cuts(self.run, [{"scene_id": "sc_001", "cuts": [{"source_id": "src_01", "start": 0}]}])
        self.assertIn("plan_visuals", str(caught.exception))


class TimelineCutTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.run = make_run(Path(self.temp.name))
        _planned(self.run)

    def tearDown(self):
        self.temp.cleanup()

    def test_cuts_run_across_scene_boundaries_and_keep_playing(self):
        result = mcp_tools.edit_timeline_cuts(self.run, [
            {"at": 0, "source_id": "src_01", "start": 5},     # 0-4.5
            {"at": 4.5, "source_id": "src_02", "start": 10},  # 4.5-8, across the 6 s boundary
            {"at": 8, "source_id": "src_01", "start": 30}], until=10)
        self.assertEqual(_shape(_scene(self.run, "sc_001")), [("src_01", 5.0, 9.5, 0.0), ("src_02", 10.0, 11.5, 4.5)])
        self.assertEqual(_shape(_scene(self.run, "sc_002")), [("src_02", 11.5, 13.5, 6.0), ("src_01", 30.0, 32.0, 8.0)],
                         "the cut across the boundary plays on where it left off")
        self.assertEqual(_shape(_scene(self.run, "sc_003")), [("src_02", 0.0, 6.0, 10.0)], "past until: unchanged")
        self.assertEqual([scene["scene_id"] for scene in result["edited"]], ["sc_001", "sc_002"])

    def test_a_sliver_at_a_boundary_joins_its_neighbour_and_the_default_end_is_the_films(self):
        mcp_tools.edit_timeline_cuts(self.run, [{"at": 6, "source_id": "src_01", "start": 0},
                                                {"at": 9.8, "source_id": "src_02", "start": 3}])  # 0.2 s of sc_002, then sc_003
        self.assertEqual(_shape(_scene(self.run, "sc_002")), [("src_01", 0.0, 4.0, 6.0)], "the 0.2 s sliver goes to the cut before")
        self.assertEqual(_shape(_scene(self.run, "sc_003")), [("src_02", 3.2, 9.2, 10.0)])

    def test_the_span_must_meet_scene_boundaries(self):
        before = (self.run / "visual_plan.json").read_bytes()
        cases = [([{"at": 1, "source_id": "src_01", "start": 0}], None, "đầu một cảnh"),
                 ([{"at": 0, "source_id": "src_01", "start": 0}], 7.0, "cuối một cảnh"),
                 ([{"at": 0, "source_id": "src_01", "start": 0}, {"at": 0, "source_id": "src_02", "start": 0}], None, "tăng dần"),
                 ([{"at": 0, "source_id": "src_01", "start": 0}, {"at": 3, "source_id": "src_02", "start": 0}], 3.0, "cuối một cảnh"),
                 ([{"at": 0, "source_id": "src_09", "start": 0}], None, "src_09"),
                 ([], None, "cuts")]
        for cuts, until, words in cases:
            with self.subTest(words=words, until=until), self.assertRaises(DocuError) as caught:
                mcp_tools.edit_timeline_cuts(self.run, cuts, until)
            self.assertIn(words, str(caught.exception))
        self.assertEqual((self.run / "visual_plan.json").read_bytes(), before)


class ResetAndCoverTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.run = make_run(Path(self.temp.name))
        _planned(self.run)

    def tearDown(self):
        self.temp.cleanup()

    def test_reset_forgets_hand_cuts_then_plans_again(self):
        mcp_tools.edit_scene_cuts(self.run, [{"scene_id": "sc_001", "cuts": [{"source_id": "src_02", "start": 1}]},
                                             {"scene_id": "sc_003", "cuts": [{"source_id": "src_01", "start": 2}]}])
        # Footage sc_001's cut shows (a repeat within 150 s, ADR-0076): kept only because it is forced.
        mcp_tools.replace_clip(self.run, "sc_002", 0, "src_02", 4.0, force=True)
        planned = []
        result = mcp_tools.reset_scene_cuts(self.run, ["sc_001", "sc_002"], replan=lambda run: planned.append(run) or {"state": "COMPLETED"})
        self.assertEqual((result["reset"], planned), (2, [self.run]))
        saved = visual.load_overrides(self.run)
        self.assertEqual((sorted(saved["scenes"]), saved["slices"]), (["sc_003"], {}))
        self.assertEqual(mcp_tools.reset_scene_cuts(self.run, None, replan=lambda run: {"state": "COMPLETED"})["reset"], 1)
        with self.assertRaises(DocuError):
            mcp_tools.reset_scene_cuts(self.run, None, replan=lambda run: {"state": "FAILED", "message": "no shots"})
        with self.assertRaises(DocuError):
            mcp_tools.reset_scene_cuts(self.run, "sc_001", replan=lambda run: {"state": "COMPLETED"})

    def test_a_source_cover_is_set_by_hand(self):
        result = mcp_tools.set_source_cover(self.run, "src_02", {"top": 0.82, "bottom": 0.96}, [[0.02, 0.03, 0.12, 0.07]])
        self.assertTrue(result["plan"])
        edits = json.loads((work_dir(self.run) / visual.COVER_EDITS).read_text(encoding="utf-8"))["sources"]["src_02"]
        self.assertEqual(edits, {"band": {"top": 0.82, "bottom": 0.96, "share": 1.0}, "logos": [[0.02, 0.03, 0.12, 0.07]]})
        self.assertIsNone(mcp_tools.set_source_cover(self.run, "src_01", None, None)["plan"] and None)
        for bad in (("src_09", None, []), ("src_01", {"top": 0.5, "bottom": 0.4}, []), ("src_01", None, [[0.9, 0.9, 0.5, 0.5]]), (None, None, [])):
            with self.subTest(bad=bad), self.assertRaises(DocuError):
                mcp_tools.set_source_cover(self.run, *bad)


class ServerTests(unittest.TestCase):
    def test_the_free_cut_tools_are_offered_and_reach_the_engine(self):
        names = {tool["name"] for tool in TOOLS}
        self.assertTrue({"edit_scene_cuts", "edit_timeline_cuts", "reset_scene_cuts", "set_source_cover"} <= names)
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            _planned(run)
            server = Server(mcp_tools.Install(Path(temp), Path("ffmpeg"), Path("ffprobe"), Path(temp)),
                            roots=lambda: [run.parent.parent.resolve()], activity=False)
            reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "edit_timeline_cuts", "arguments": {
                "project": str(run), "cuts": [{"at": 10, "source_id": "src_01", "start": 12}]}}})
            self.assertFalse(reply["result"]["isError"], reply)
            self.assertEqual(_shape(_scene(run, "sc_003")), [("src_01", 12.0, 18.0, 10.0)])
            reply = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "edit_scene_cuts", "arguments": {
                "project": str(run), "scenes": [{"scene_id": "sc_001", "cuts": [{"source_id": "src_01", "start": 0, "length": 9},
                                                                                {"source_id": "src_02", "start": 0}]}]}}})
            self.assertTrue(reply["result"]["isError"], "a cut longer than its scene leaves nothing for the next: refused")
            self.assertIn("0.5", reply["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
