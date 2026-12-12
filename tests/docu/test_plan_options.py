"""Plan options and per-scene graphic edits over MCP (#1202, ADR-0071)."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from engine.dubflow.docu import infographic, mapgen, mcp_tools, motion, planopts, routemap, visual
from engine.dubflow.docu.project import DocuError, load_spec, script_path, spec_path, work_dir, write_json
from engine.dubflow.mcp.server import TOOLS

import test_docu  # noqa: F401 (keeps the map offline: mapgen._http raises)
from test_charts import CARD, CHART, rows
import test_picture_flow
from test_roughcut import _project
from test_routes import BERLIN_MUNICH, offline, route
from test_stills import _still_project


def _run(temp: Path) -> Path:
    """The render fixture with its sources' lengths in the plan, as plan_visuals writes them."""
    run, _spec, _plan = _project(temp)
    plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
    for source in plan["sources"]:
        source["duration"] = 20.0
    write_json(run / "visual_plan.json", plan)
    return run


class OptionTests(unittest.TestCase):
    def test_defaults_are_the_codes_own(self):
        self.assertEqual(planopts.DEFAULTS, {"fly_in": True, "max_slides": None, "card_slides": True,
                                             "max_routes": routemap.MAX_ROUTES, "route_look": "satellite", "still_motion": "auto",
                                             "still_amount": motion.STILL_AMOUNT, "screen_speed": list(visual.STEP_SPEED),
                                             "cold_open": "off", "max_zoom": 1.3})
        with TemporaryDirectory() as temp:
            run = Path(temp)
            self.assertEqual(planopts.load(run), planopts.DEFAULTS)
            self.assertEqual(planopts.changed(planopts.load(run)), {})
            described = planopts.describe(run)
            self.assertEqual(set(described), set(planopts.DEFAULTS))
            self.assertEqual(described["max_slides"]["maximum"], infographic.SPEC_MOST)
            self.assertEqual((described["screen_speed"]["minimum"], described["screen_speed"]["maximum"]), visual.SPEED_RANGE)
            self.assertTrue(all(item["about"] for item in described.values()))

    def test_saved_checked_and_reset(self):
        with TemporaryDirectory() as temp:
            run = Path(temp)
            saved = planopts.save(run, {"fly_in": False, "max_slides": 2, "route_look": "chart", "still_motion": "zoom_out",
                                        "still_amount": 0.3, "screen_speed": [1, 2.5], "max_routes": 0, "card_slides": False})
            self.assertEqual(planopts.load(run), saved)
            self.assertEqual(saved["screen_speed"], [1.0, 2.5])
            stored = json.loads((work_dir(run) / planopts.FILE).read_text(encoding="utf-8"))
            self.assertEqual(stored["schema_version"], 1)
            # null gives an option back its default; only changed options are stored.
            again = planopts.save(run, {"fly_in": None, "max_slides": None, "screen_speed": None})
            self.assertEqual((again["fly_in"], again["max_slides"], again["screen_speed"]), (True, None, [0.5, 3.0]))
            self.assertNotIn("fly_in", json.loads((work_dir(run) / planopts.FILE).read_text(encoding="utf-8")))
            for bad in ({}, {"zoom": 1}, {"fly_in": "no"}, {"max_slides": 21}, {"max_slides": 1.5}, {"max_routes": -1},
                        {"max_routes": True}, {"route_look": "map"}, {"still_motion": "spin"}, {"still_amount": 0.9},
                        {"screen_speed": [3, 1]}, {"screen_speed": [0.1, 2]}, {"screen_speed": [1]}, {"screen_speed": "fast"}):
                with self.subTest(bad=bad), self.assertRaises(DocuError):
                    planopts.save(run, bad)
            # A saved value that is no longer valid is its default.
            write_json(work_dir(run) / planopts.FILE, {"schema_version": 1, "max_routes": 99, "route_look": "chart"})
            self.assertEqual((planopts.load(run)["max_routes"], planopts.load(run)["route_look"]), (routemap.MAX_ROUTES, "chart"))

    def test_still_motion(self):
        defaults = planopts.load(Path("missing"))
        for size in ((3000, 2000), (5000, 1000), (1000, 2000)):
            self.assertEqual(planopts.still_motion(defaults, *size, 3), motion.auto(*size, 3))
        self.assertEqual(planopts.still_motion({**defaults, "still_amount": 0.3}, 3000, 2000, 0)["amount"], 0.3)
        self.assertEqual(planopts.still_motion({**defaults, "still_motion": "pan_left", "still_amount": 0.2}, 3000, 2000, 1),
                         {"preset": "pan_left", "amount": 0.2, "ease": "smooth"})
        self.assertEqual(motion.checked(planopts.still_motion({**defaults, "still_motion": "none"}, 3000, 2000, 0)),
                         {"preset": "none", "ease": "smooth"})
        with TemporaryDirectory() as temp:
            run, _spec = _still_project(Path(temp))
            planopts.save(run, {"still_motion": "zoom_out", "still_amount": 0.25})
            plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
            visual.still_motions(run, plan, {"src_02": (3000, 2000)})
            self.assertEqual(plan["scenes"][0]["slices"][1]["motion"], {"preset": "zoom_out", "amount": 0.25, "ease": "smooth"})


class PlannerTests(unittest.TestCase):
    def test_slides(self):
        scenes = rows(*[(act, CARD, 20.0) for act in ("PROBLEM",) * 6 + ("CRITICAL_EVALUATION",) * 6])
        self.assertEqual(infographic.select(scenes), infographic.select(scenes, most=None, cards=True))
        self.assertEqual(len(infographic.select(scenes, most=2)), 2)
        self.assertEqual(infographic.select(scenes, most=0), {})
        self.assertEqual(infographic.select(scenes, cards=False), {})
        charts = rows(("PROBLEM", CHART, 9.0), ("PROBLEM", CARD, 10.0), ("CRITICAL_EVALUATION", CARD, 10.0))
        self.assertEqual(list(infographic.select(charts, cards=False)), [0], "the script's charts stay")

    def test_routes(self):
        graphic = {"type": "ROUTE", "title": "Line", "value": "4 h", "route": {"mode": "rail", "stops": BERLIN_MUNICH}}
        scenes = [{"chapter_type": "HOOK", "on_screen_graphic": graphic, "narration_text": "", "slot": 8.0}] * 5
        self.assertEqual(list(routemap.select(scenes)), [0, 1, 2])
        self.assertEqual(list(routemap.select(scenes, 5)), [0, 1, 2, 3, 4])
        self.assertEqual(routemap.select(scenes, 0), {})
        with TemporaryDirectory() as temp:
            _source, _name, info = routemap.build(Path("ffmpeg"), Path(temp), {**route(), "look": "chart"}, 5,
                                                  lambda *_: self.fail("no satellite picture"), lambda: False,
                                                  fetch=lambda *_: self.fail("no tiles for a chart"))
            self.assertEqual(info, {"satellite": False, "tiles": {}})
            _source, _name, info = routemap.build(Path("ffmpeg"), Path(temp), route(), 5, lambda *_: self.fail("offline"),
                                                  lambda: False, fetch=offline)
            self.assertFalse(info["satellite"])

    def test_add_graphics_follows_the_options(self):
        graphic = {"type": "ROUTE", "title": "The Sprinter line", "value": "4 h", "subtext": "",
                   "route": {"mode": "rail", "stops": BERLIN_MUNICH}}
        script_value = {"target_Coordinates_3D": {"lat": 48.137, "lng": 11.575, "location_name": "Munich"},
                        "chapters": [{"chapter_type": "HOOK", "scenes": [
                            {"scene_id": "sc_001", "narration_text": "The line leaves Berlin.", "matched_source_refs": [],
                             "on_screen_graphic": graphic},
                            {"scene_id": "sc_002", "narration_text": "A station.", "matched_source_refs": []}]},
                                     {"chapter_type": "PROBLEM", "scenes": [
                            {"scene_id": "sc_003", "narration_text": "Late trains.", "matched_source_refs": []},
                            {"scene_id": "sc_004", "narration_text": "Then more.", "matched_source_refs": [], "on_screen_graphic": CARD}]}]}
        timeline = {"scenes": [{"scene_id": f"sc_{n:03d}", "chapter_type": kind, "start": start, "slot_end": start + 12.0}
                               for n, (kind, start) in enumerate((("HOOK", 0.0), ("HOOK", 12.0), ("PROBLEM", 24.0), ("PROBLEM", 36.0)), 1)]}

        def drawn(**options):
            return visual.add_graphics(visual._scenes(script_value, timeline), script_value, timeline, mapgen.target(script_value),
                                       options={**planopts.DEFAULTS, **options})[1]
        before = visual.add_graphics(visual._scenes(script_value, timeline), script_value, timeline, mapgen.target(script_value))[1]
        self.assertEqual(drawn(), before, "the defaults plan as before")
        self.assertEqual(sorted(before), ["info_01", "map_01", "route_01"])
        self.assertEqual(drawn(route_look="chart")["route_01"]["look"], "chart")
        self.assertNotIn("look", before["route_01"])
        self.assertEqual(sorted(drawn(max_routes=0)), ["info_01", "map_01"])
        self.assertEqual(sorted(drawn(card_slides=False)), ["map_01", "route_01"])
        self.assertEqual(sorted(drawn(max_slides=0)), ["map_01", "route_01"])

    def test_steps_follow_the_speed_range(self):
        plan = {"sources": [{"id": "scr", "duration": 60.0}],
                "scenes": [{"scene_id": "sc_001", "start": 0.0, "end": 10.0, "slices": [
                    {"source_id": "scr", "start": 0.0, "end": 10.0, "at": 0.0, "duration": 10.0, "tier": 1}]}]}
        script_value = {"chapters": [{"scenes": [{"scene_id": "sc_001", "matched_source_refs": [
            {"source_id": "scr", "start": 0, "end": 40}]}]}]}
        warnings = visual.step_order(plan, script_value, {"scr"}, (1.0, 4.0))
        self.assertEqual(warnings, [])
        self.assertEqual(plan["scenes"][0]["slices"][0]["speed"], 4.0)


class WiringTests(unittest.TestCase):
    def test_plan_visuals_reads_the_options(self):
        with TemporaryDirectory() as temp:
            run, checked = test_picture_flow.PlanWiringTests._project(None, Path(temp))
            checked["target_Coordinates_3D"] = {"lat": 26.0, "lng": 103.0, "location_name": "Baihetan"}
            write_json(script_path(run), checked)

            def runner(argv, cwd, cancelled):
                (cwd / "scdet.txt").write_text("lavfi.scd.time=4\n", encoding="utf-8")
            spec = load_spec(spec_path(run))
            with mock.patch.object(mapgen, "fetch_tiles") as tiles:
                done = visual.run(run, spec, ffmpeg=Path("ffmpeg"), scanner=None, ocr_identity=None, ffmpeg_runner=runner)
            self.assertEqual(done["state"], "COMPLETED", done)
            self.assertEqual(tiles.call_count, 1, "the fly-in's tiles")
            plan = json.loads((run / visual.PLAN).read_text(encoding="utf-8"))
            self.assertNotIn("options", plan)
            self.assertNotIn("replan_needed", mcp_tools.inspect(run))
            planopts.save(run, {"fly_in": False})
            state = mcp_tools.inspect(run)
            self.assertFalse(state["plan_options"]["fly_in"])
            self.assertEqual(len(state["replan_needed"]), 1, "the plan was made with other options")
            with mock.patch.object(mapgen, "fetch_tiles") as tiles:
                visual.run(run, spec, ffmpeg=Path("ffmpeg"), scanner=None, ocr_identity=None, ffmpeg_runner=runner)
            tiles.assert_not_called()
            plan = json.loads((run / visual.PLAN).read_text(encoding="utf-8"))
            self.assertEqual(plan["options"], {"fly_in": False})
            self.assertNotIn("map_01", plan["graphics"])
            self.assertNotIn("replan_needed", mcp_tools.inspect(run))

    def test_set_plan_options_replans(self):
        with TemporaryDirectory() as temp:
            run = _run(Path(temp))
            calls = []

            def replanner(path):
                calls.append(path)
                return {"state": "COMPLETED"}
            result = mcp_tools.set_plan_options(run, {"max_routes": 1}, replan=None, replanner=replanner)
            self.assertEqual((result["replanned"], result["changed"], calls), (True, {"max_routes": 1}, [run]))
            later = mcp_tools.set_plan_options(run, {"route_look": "chart"}, replan=False, replanner=replanner)
            self.assertFalse(later["replanned"])
            self.assertEqual(len(calls), 1)
            with self.assertRaises(DocuError):
                mcp_tools.set_plan_options(run, {"fly_in": True}, replan=True,
                                           replanner=lambda path: {"state": "FAILED", "message": "no sources"})
            (run / "visual_plan.json").unlink()
            fresh = mcp_tools.set_plan_options(run, {"fly_in": False}, replan=True, replanner=replanner)
            self.assertFalse(fresh["replanned"], "no plan yet: plan_visuals will use them")

    def test_set_scene_graphic(self):
        with TemporaryDirectory() as temp:
            run = _run(Path(temp))
            before = json.loads(script_path(run).read_text(encoding="utf-8"))
            replanned = []
            step = mcp_tools.set_scene_graphic(run, "sc_001", {"type": "STEP", "title": "Open Settings", "value": "1"}, replan=None,
                                               replanner=replanned.append)
            self.assertEqual(step["on_screen_graphic"], {"type": "STEP", "title": "Open Settings", "value": "1", "subtext": ""})
            self.assertFalse(any("Số liệu" in note for note in step["review_notes"]), "a step's number is not a figure")
            self.assertFalse(step["replanned"])
            self.assertEqual(step["replan_needed"], [], "a STEP banner is drawn from the script (#1270)")
            self.assertEqual(replanned, [])
            after = json.loads(script_path(run).read_text(encoding="utf-8"))
            self.assertEqual(after["script_sha256"], before["script_sha256"], "the narration stays valid")
            self.assertEqual(after["chapters"][0]["scenes"][0]["on_screen_graphic"]["type"], "STEP")
            self.assertNotIn("replan_needed", mcp_tools.inspect(run))
            # A figure the sources do not have flags the scene; data that cannot be drawn becomes a number card.
            card = mcp_tools.set_scene_graphic(run, "sc_001", {"type": "METRIC_CALLOUT", "title": "Concrete", "value": "999 tons"},
                                               replan=False, replanner=replanned.append)
            self.assertTrue(card["needs_review"])
            self.assertTrue(any("999" in note for note in card["review_notes"]))
            self.assertEqual(card["replan_needed"], ["đồ họa cảnh sc_001 đã đổi"], "a titled figure may be a measure slide (#1295)")
            broken = mcp_tools.set_scene_graphic(run, "sc_001", {"type": "CHART", "title": "Riders", "value": "", "chart": {"kind": "pie"}},
                                                 replan=False, replanner=replanned.append)
            self.assertEqual(broken["on_screen_graphic"]["type"], "METRIC_CALLOUT")
            self.assertIsNone(infographic.classify(broken["on_screen_graphic"]), "a card without a figure makes no slide")
            # A chart that draws is a data slide the plan must place.
            chart = mcp_tools.set_scene_graphic(run, "sc_001", CHART, replan=False, replanner=replanned.append)
            self.assertEqual(chart["replan_needed"], ["đồ họa cảnh sc_001 đã đổi"])
            retitled = mcp_tools.set_scene_graphic(run, "sc_001", CHART | {"title": "Riders"}, replan=False, replanner=replanned.append)
            self.assertEqual(retitled["replan_needed"], ["đồ họa cảnh sc_001 đã đổi"], "the earlier reason stays")
            self.assertEqual(mcp_tools.inspect(run)["replan_needed"], ["đồ họa cảnh sc_001 đã đổi"], "one reason per scene")
            gone = mcp_tools.set_scene_graphic(run, "sc_001", None, replan=True, replanner=lambda path: replanned.append(path) or
                                               {"state": "COMPLETED"})
            self.assertIsNone(gone["on_screen_graphic"])
            self.assertTrue(gone["replanned"])
            self.assertEqual(replanned, [run])
            for scene_id, graphic in (("sc_009", None), ("sc_001", "STEP"), ("sc_001", ["STEP"])):
                with self.subTest(scene_id=scene_id, graphic=graphic), self.assertRaises(DocuError):
                    mcp_tools.set_scene_graphic(run, scene_id, graphic, replan=False, replanner=replanned.append)

    def test_a_graphic_only_edit_keeps_the_plan_and_its_hand_cuts(self):
        """#1270: new words on a planned data slide or route go into the plan; its slices stay as they are."""
        with TemporaryDirectory() as temp:
            run = _run(Path(temp))
            saved = json.loads(script_path(run).read_text(encoding="utf-8"))
            saved["chapters"][0]["scenes"][0]["on_screen_graphic"] = CARD
            write_json(script_path(run), saved)
            plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
            backdrop = {"source_id": plan["sources"][0]["id"], "at": 3.0}
            plan["graphics"] = {"info_01": {**infographic.classify(CARD), "scene_id": "sc_001", "backdrop": backdrop},
                                "map_01": {"kind": "map", "scene_id": "sc_001"}}
            plan["scenes"][0]["hand"] = "kept"
            write_json(run / "visual_plan.json", plan)
            done = mcp_tools.set_scene_graphic(run, "sc_001", CARD | {"subtext": "of the market in 2024"}, replan=False,
                                               replanner=lambda path: self.fail("no replan"))
            self.assertEqual(done["replan_needed"], [])
            after = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
            self.assertEqual(after["graphics"]["info_01"]["subtext"], "of the market in 2024")
            self.assertEqual(after["graphics"]["info_01"]["backdrop"], backdrop)
            self.assertEqual(after["graphics"]["map_01"], {"kind": "map", "scene_id": "sc_001"})
            self.assertEqual(after["scenes"], plan["scenes"], "the slices and hand cuts stay")
            # A share that becomes a plain figure is another kind of slide: the plan must place it again.
            changed = mcp_tools.set_scene_graphic(run, "sc_001", CARD | {"value": "$58 million"}, replan=False,
                                                  replanner=lambda path: self.fail("no replan"))
            self.assertEqual(changed["replan_needed"], ["đồ họa cảnh sc_001 đã đổi"])

    def test_a_route_keeps_its_place_when_its_words_change(self):
        plan = {"graphics": {"route_01": {**route(), "scene_id": "sc_002", "look": "chart"}}}
        old = {"type": "ROUTE", "title": "", "value": "", "route": {"mode": "rail", "stops": BERLIN_MUNICH}}
        new = old | {"title": "Berlin to Munich", "value": "4 h"}
        self.assertTrue(mcp_tools.graphic_in_place(plan, "sc_002", old, new, "", "en"))
        self.assertEqual(plan["graphics"]["route_01"]["title"], "Berlin to Munich")
        self.assertEqual(plan["graphics"]["route_01"]["look"], "chart")
        self.assertFalse(mcp_tools.graphic_in_place(plan, "sc_002", old, None, "", "en"), "a route that goes moves the plan")
        third = {"type": "LOWER_THIRD", "title": "Munich", "value": "Bavaria"}
        self.assertTrue(mcp_tools.graphic_in_place(plan, "sc_003", third, third | {"value": "Germany"}, "", "en"))

    def test_a_script_saved_by_hand_is_not_rewritten(self):
        with TemporaryDirectory() as temp:
            run = _run(Path(temp))
            saved = json.loads(script_path(run).read_text(encoding="utf-8"))
            saved["chapters"][0]["scenes"][0]["narration_text"] = "x" * 2000
            write_json(script_path(run), saved)
            with self.assertRaises(DocuError):
                mcp_tools.set_scene_graphic(run, "sc_001", None, replan=False, replanner=lambda path: None)


class ToolTests(unittest.TestCase):
    def test_the_tools_say_what_the_code_does(self):
        tools = {tool["name"]: tool["inputSchema"] for tool in TOOLS}
        options = tools["set_plan_options"]["properties"]
        self.assertEqual(set(options) - {"project", "replan"}, set(planopts.DEFAULTS))
        self.assertEqual(options["max_routes"]["maximum"], planopts.MAX_ROUTES_LIMIT)
        self.assertEqual(options["route_look"]["enum"], ["satellite", "chart", None])
        self.assertEqual(options["screen_speed"]["items"]["maximum"], visual.SPEED_RANGE[1])
        self.assertIn("null", options["fly_in"]["type"])
        self.assertEqual(tools["set_plan_options"]["required"], ["project"])
        graphic = tools["set_scene_graphic"]["properties"]["graphic"]
        self.assertEqual(graphic["properties"]["type"]["enum"][-1], "STEP")
        self.assertEqual(tools["set_scene_graphic"]["required"], ["project", "scene_id", "graphic"])
        self.assertEqual(tools["get_plan_options"]["required"], ["project"])


if __name__ == "__main__":
    unittest.main()
