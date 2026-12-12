"""#1257: the cold open, a 3-5 s take at 0.0 before the hook's establishing shot."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from engine.dubflow.docu import audiolib, automix, mapgen, matcher, overlays, planopts, visual
from engine.dubflow.docu.project import DocuError, load_spec, spec_path, write_json
from test_automix import _Library, _film
from test_docu import make_run

TAKE = {"source_id": "src_02", "start": 30.0, "length": 4.0}


def _moving(duration: float, speed: float) -> tuple[tuple[float, float, float], ...]:
    return tuple((float(t), speed, 0.0) for t in range(int(duration)))


def _script(first_slot_text: str = "The dam rises.") -> dict:
    return {"chapters": [
        {"chapter_type": "HOOK", "scenes": [
            {"scene_id": "sc_001", "narration_text": first_slot_text,
             "on_screen_graphic": {"type": "STAT", "title": "Height", "value": "289 m"}},
            {"scene_id": "sc_002", "narration_text": "It holds a lake."}]},
        {"chapter_type": "PROBLEM", "scenes": [{"scene_id": "sc_003", "narration_text": "The river changed."}]}]}


class OptionTests(unittest.TestCase):
    def test_the_option_takes_off_auto_or_a_take(self):
        self.assertEqual(planopts.DEFAULTS["cold_open"], "off")
        self.assertEqual(planopts.checked("cold_open", "auto"), "auto")
        self.assertEqual(planopts.checked("cold_open", None), "off")
        self.assertEqual(planopts.checked("cold_open", {"source_id": "src_02", "start": 30, "length": 4}), TAKE)
        for bad in ("on", 3, {"source_id": "src_02", "start": 30, "length": 2.5},
                    {"source_id": "src_02", "start": -1, "length": 4}, {"source_id": "", "start": 0, "length": 4},
                    {"source_id": "src_02", "start": 0, "length": 4, "crop": 1}, {"source_id": "src_02", "start": True, "length": 4}):
            with self.subTest(bad=bad), self.assertRaises(DocuError):
                planopts.checked("cold_open", bad)
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            self.assertEqual(planopts.save(run, {"cold_open": TAKE})["cold_open"], TAKE)
            self.assertEqual(planopts.load(run)["cold_open"], TAKE)
            self.assertEqual(planopts.save(run, {"cold_open": None})["cold_open"], "off")

    def test_the_mcp_schema_takes_a_string_or_a_take(self):
        from engine.dubflow.mcp import server

        schema = server._PLAN_OPTIONS["cold_open"]
        self.assertEqual(set(schema["type"]), {"string", "object", "null"})
        self.assertEqual(schema["required"], ["source_id", "start", "length"])
        self.assertEqual(schema["properties"]["length"]["maximum"], 5.0)


class MatcherTests(unittest.TestCase):
    def test_the_take_opens_the_scene_and_the_held_shot_follows(self):
        main = matcher.Source("src_01", 120.0, tuple(float(t) for t in range(10, 120, 10)))
        other = matcher.Source("src_02", 60.0, (20.0, 40.0))
        scene = matcher.Scene("sc_001", 0.0, 16.0, (matcher.Ref("src_01", 0, 120),), hold="first",
                              inserts=(matcher.Insert(matcher.FOOTAGE, 0.0, 4.0, "", "src_02", 30.0),))
        pieces = matcher.plan([scene], [main, other])[0][1]
        self.assertEqual((pieces[0].source_id, pieces[0].start, pieces[0].end, pieces[0].at), ("src_02", 30.0, 34.0, 0.0))
        self.assertEqual(pieces[0].flags, (matcher.COLD_OPEN,))
        self.assertEqual(pieces[0].kind, matcher.FOOTAGE)
        self.assertEqual(pieces[1].at, 4.0)
        self.assertNotIn(matcher.COLD_OPEN, pieces[1].flags)
        self.assertGreaterEqual(pieces[1].duration, matcher.LONG_MIN - 1e-6, "the hook's held establishing shot comes next")
        self.assertAlmostEqual(sum(piece.duration for piece in pieces), 16.0, places=3)
        self.assertEqual(visual.slice_json(pieces[0])["flags"], ["cold_open"])
        # A take of a source outside the pool: the plan fills its place as usual.
        lost = matcher.Scene("sc_001", 0.0, 16.0, (matcher.Ref("src_01", 0, 120),),
                             inserts=(matcher.Insert(matcher.FOOTAGE, 0.0, 4.0, "", "src_09", 30.0),))
        pieces = matcher.plan([lost], [main])[0][1]
        self.assertTrue(all(piece.source_id == "src_01" for piece in pieces))
        self.assertAlmostEqual(sum(piece.duration for piece in pieces), 16.0, places=3)


class ChoiceTests(unittest.TestCase):
    def scenes(self, *refs):
        return [matcher.Scene("sc_001", 0.0, 16.0, tuple(refs)), matcher.Scene("sc_002", 16.0, 30.0, ()),
                matcher.Scene("sc_003", 30.0, 40.0, (matcher.Ref("src_05", 0, 60),))]

    def test_auto_takes_the_moving_non_aerial_take_of_the_hook(self):
        cuts = (20.0, 40.0)
        sources = {
            "src_01": matcher.Source("src_01", 60.0, cuts, motion=_moving(60, 0.2), sizes=((0.0, 60.0, "aerial"),)),
            "src_02": matcher.Source("src_02", 60.0, cuts, motion=_moving(60, 0.06), sizes=((0.0, 60.0, "medium"),)),
            "src_03": matcher.Source("src_03", 60.0, cuts, motion=_moving(60, 0.15)),
            "src_04": matcher.Source("src_04", 60.0, cuts, motion=_moving(60, 0.01), sizes=((0.0, 60.0, "close"),)),
            # Not cited by the hook: never the cold open, however much it moves.
            "src_05": matcher.Source("src_05", 60.0, cuts, motion=_moving(60, 0.5), sizes=((0.0, 60.0, "close"),)),
        }
        kinds = {key: "video" for key in sources}
        scenes = self.scenes(*(matcher.Ref(key, 21.0, 23.0) for key in ("src_01", "src_02", "src_03", "src_04")))
        take, warnings = visual.cold_open("auto", _script(), scenes, sources, kinds)
        self.assertEqual(warnings, [])
        self.assertEqual(take["source_id"], "src_02", "tagged non-aerial footage first, then the most motion")
        self.assertEqual((take["length"], take["how"], take["size"]), (5.0, "auto", "medium"))
        self.assertTrue(20.0 + matcher.SHOT_MARGIN - 1e-6 <= take["start"] and take["start"] + 5.0 <= 40.0 - matcher.SHOT_MARGIN + 1e-6,
                        "widened inside the cited shot")
        # Untagged footage when no tagged take moves; nothing that moves: no cold open, and why.
        del sources["src_02"]
        self.assertEqual(visual.cold_open("auto", _script(), scenes, sources, kinds)[0]["source_id"], "src_03")
        still = {key: matcher.Source(key, 60.0, cuts) for key in sources}
        self.assertEqual(visual.cold_open("auto", _script(), scenes, still, kinds), (None, [visual.COLD_OPEN_NONE]))
        # A soft, banned or texted take is passed over.
        sources["src_03"] = matcher.Source("src_03", 60.0, cuts, motion=_moving(60, 0.15), banned=((20.0, 40.0),))
        self.assertIsNone(visual.cold_open("auto", _script(), scenes, sources, kinds)[0])

    def test_a_given_take_is_checked(self):
        sources = {"src_02": matcher.Source("src_02", 60.0, ()), "src_06": matcher.Source("src_06", 60.0, ())}
        kinds = {"src_02": "video", "src_06": "still"}
        scenes = self.scenes()
        take, warnings = visual.cold_open(TAKE, _script(), scenes, sources, kinds)
        self.assertEqual((take["source_id"], take["start"], take["length"], take["how"]), ("src_02", 30.0, 4.0, "given"))
        self.assertEqual(warnings, [])
        for wrong in ({**TAKE, "source_id": "src_09"}, {**TAKE, "source_id": "src_06"}, {**TAKE, "start": 58.0}):
            self.assertEqual(visual.cold_open(wrong, _script(), scenes, sources, kinds)[0], None)
        # A first scene too short for two slices after the take keeps one (6.0 s: the 4 s take and 2 s), shortening the
        # take when it must (5.3 s: 3.5 s and 1.8 s), down to 3 s; shorter still, no cold open, and why.
        kept, notes = visual.cold_open(TAKE, _script(), [matcher.Scene("sc_001", 0.0, 6.0, ())], sources, kinds)
        self.assertEqual((kept["length"], notes), (4.0, []))
        shortened, notes = visual.cold_open(TAKE, _script(), [matcher.Scene("sc_001", 0.0, 5.3, ())], sources, kinds)
        self.assertEqual((shortened["start"], shortened["length"]), (30.0, 3.5))
        self.assertIn("rút còn 3.5 s (chọn 4.0 s)", notes[0])
        none, why = visual.cold_open(TAKE, _script(), [matcher.Scene("sc_001", 0.0, 4.5, ())], sources, kinds)
        self.assertIsNone(none)
        self.assertIn("4.5 s, cần ít nhất 4.8 s", why[0])
        self.assertEqual(visual.cold_open("off", _script(), scenes, sources, kinds), (None, []))


class GraphicsTests(unittest.TestCase):
    def test_the_fly_in_moves_after_the_take(self):
        place = {"lat": 30.0, "lon": 110.0, "label": "Dam"}
        script = _script()
        scenes = [matcher.Scene("sc_001", 0.0, 16.0, ()), matcher.Scene("sc_002", 16.0, 30.0, ()),
                  matcher.Scene("sc_003", 30.0, 40.0, ())]
        plain, _ = visual.add_graphics(scenes, script, {}, place)
        cold = {"source_id": "src_02", "start": 30.0, "length": 4.0}
        moved, graphics = visual.add_graphics(scenes, script, {}, place, cold=cold)
        before = next(insert for insert in plain[0].inserts if insert.kind == "map")
        inserts = moved[0].inserts
        self.assertEqual(inserts[0], matcher.Insert(matcher.FOOTAGE, 0.0, 4.0, "", "src_02", 30.0))
        fly = next(insert for insert in inserts if insert.kind == "map")
        spot = mapgen.placement(16.0 - 4.0, matcher.shortest(scenes[0].max_slice))
        self.assertEqual((fly.offset, fly.duration), (4.0 + spot[0], spot[1]))
        self.assertGreater(fly.offset, before.offset)
        self.assertEqual(graphics["map_01"]["scene_id"], "sc_001")
        # A first scene with room for the fly-in only without the take: the fly-in finds another scene.
        tight = [matcher.Scene("sc_001", 0.0, 9.0, ()), *scenes[1:]]
        self.assertTrue(any(insert.kind == "map" for insert in visual.add_graphics(tight, script, {}, place)[0][0].inserts))
        squeezed, graphics = visual.add_graphics(tight, script, {}, place, cold=cold)
        self.assertFalse(any(insert.kind == "map" for insert in squeezed[0].inserts))
        self.assertNotEqual(graphics.get("map_01", {}).get("scene_id"), "sc_001")

    def test_the_hero_card_goes_on_the_shot_after_the_take(self):
        timeline = {"scenes": [{"scene_id": "sc_001", "start": 0.0, "end": 12.0, "slot_end": 16.0}]}
        script = {"chapters": [_script()["chapters"][0]]}
        hero = [event for event in overlays.graphic_events(script, timeline, 0) if event.slide == overlays.HERO_SLIDE]
        self.assertEqual(min(event.start for event in hero), 0.6)
        later = overlays.graphic_events(script, timeline, 0, opening=4.0)
        self.assertEqual(overlays.hero_starts(later), [4.6])
        self.assertEqual(overlays.opening({"cold_open": {"length": 4.0}}), 4.0)
        self.assertEqual(overlays.opening({}), 0.0)
        self.assertEqual(overlays.opening({"cold_open": {"length": "x"}}), 0.0)

    def test_the_braam_hits_on_the_cut_after_the_take(self):
        with TemporaryDirectory() as temp:
            hit = {"measurement_mode": "max_momentary_lufs", "measured_level": -12.0, "true_peak_dbtp": -1.0, "duration_sec": 1.5,
                   "r_vocal": 0.3}
            library = _Library(Path(temp), sfx={"cinematic_braam_dark": hit})
            with mock.patch.dict(os.environ, {audiolib.LIBRARY_ENV: str(library.root)}):
                film, timeline = _film(4)
                planner = automix.Planner(None, film, timeline, timeline["duration"])
                plain = [(cue.name, cue.at, cue.reason) for cue in planner.cues({"scenes": []}, [])]
                cold = [(cue.name, cue.at, cue.reason) for cue in planner.cues({"scenes": [], "cold_open": TAKE}, [])]
        self.assertIn(("cinematic_braam_dark", 0.0, "the hook opens"), plain)
        self.assertIn(("cinematic_braam_dark", 4.0, "the cut after the cold open"), cold)


class WiringTests(unittest.TestCase):
    def _project(self, temp: Path) -> Path:
        from engine.dubflow.docu import context, script

        run = make_run(temp)
        spec = load_spec(spec_path(run))
        context.build_all(run, spec, lambda path: 20_000)
        draft = {"chapters": [{"chapter_type": "HOOK", "scenes": [
            {"scene_id": "sc_001", "narration_text": "The dam rises above the canyon and holds back a lake.",
             "matched_source_refs": [{"source_id": "src_01", "start": 0, "end": 9}]},
            {"scene_id": "sc_002", "narration_text": "It changed the river.",
             "matched_source_refs": [{"source_id": "src_02", "start": 2, "end": 9}]}]}]}
        checked = script.check(draft, spec, script.load_contexts(run, spec))
        write_json(run / "documentary_script.json", checked)
        write_json(run / "master_audio_timeline.json", {"script_sha256": checked["script_sha256"], "duration": 20.0, "scenes": [
            {"scene_id": "sc_001", "start": 0.0, "end": 11.5, "slot_end": 12.0},
            {"scene_id": "sc_002", "start": 12.0, "end": 19.5, "slot_end": 20.0}]})
        return run

    def run_plan(self, run: Path) -> dict:
        def runner(argv, cwd, cancelled):
            (cwd / "scdet.txt").write_text("lavfi.scd.time=6\nlavfi.scd.time=13\n", encoding="utf-8")
        done = visual.run(run, load_spec(spec_path(run)), ffmpeg=Path("ffmpeg"), scanner=None, ocr_identity=None,
                          ffmpeg_runner=runner)
        self.assertEqual(done["state"], "COMPLETED", done)
        return json.loads((run / visual.PLAN).read_text(encoding="utf-8"))

    def test_a_given_take_opens_the_film_and_auto_says_why_not(self):
        with TemporaryDirectory() as temp:
            run = self._project(Path(temp))
            planopts.save(run, {"cold_open": {"source_id": "src_02", "start": 7.0, "length": 3.0}})
            plan = self.run_plan(run)
            first = plan["scenes"][0]["slices"]
            self.assertEqual((first[0]["source_id"], first[0]["start"], first[0]["end"], first[0]["at"]), ("src_02", 7.0, 10.0, 0.0))
            self.assertEqual(first[0]["flags"], ["cold_open"])
            self.assertEqual(first[1]["at"], 3.0)
            self.assertEqual(plan["cold_open"]["how"], "given")
            self.assertEqual(overlays.opening(plan), 3.0)
            # auto without a look scan: nothing moves, the plan says so and opens as before.
            planopts.save(run, {"cold_open": "auto"})
            plan = self.run_plan(run)
            self.assertNotIn("cold_open", plan)
            self.assertIn(visual.COLD_OPEN_NONE, plan["warnings"])
            self.assertEqual(plan["cold_open_skipped"], visual.COLD_OPEN_NONE)
            self.assertEqual(plan["scenes"][0]["slices"][0]["at"], 0.0)


if __name__ == "__main__":
    unittest.main()
