"""#1254: spec sentences and shot sizes (aerial runs, water runs, relief over spec talk) in the picture plan."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from engine.dubflow.docu import matcher, spec, visual
from engine.dubflow.docu.project import DocuError, load_spec, spec_path, work_dir, write_json
from test_docu import make_run


def _flat(planned) -> list[matcher.Slice]:
    return [piece for _, pieces, _ in planned for piece in pieces if piece.kind == matcher.FOOTAGE]


def _runs(pieces: list[matcher.Slice], sources: dict[str, matcher.Source], sizes: frozenset[str]) -> list[tuple[int, float]]:
    """(shots, seconds) of every run of slices whose size is in ``sizes`` (a slice continuing the last adds no shot)."""
    found, shots, seconds, previous = [], 0, 0.0, None
    for piece in pieces:
        size = sources[piece.source_id].size(piece.start, piece.end)
        if size in sizes:
            continued = (previous is not None and previous.source_id == piece.source_id
                         and abs(previous.end - piece.start) <= matcher.JOIN)
            shots += 0 if continued and shots else 1
            seconds += piece.duration
        elif shots:
            found.append((shots, round(seconds, 3)))
            shots, seconds = 0, 0.0
        previous = piece
    if shots:
        found.append((shots, round(seconds, 3)))
    return found


def _tagged(source_id: str, duration: float, cut_every: float, size: str) -> matcher.Source:
    cuts = tuple(float(t) for t in range(int(cut_every), int(duration), int(cut_every)))
    return matcher.Source(source_id, duration, cuts, sizes=((0.0, duration, size),))


class SpecTests(unittest.TestCase):
    def test_numbers_in_english(self):
        self.assertEqual(spec.numbers("The wall is 617 feet tall and cost $2.4 billion."), ["617", "$2.4 billion"])
        self.assertEqual(spec.numbers("It moves two to three thousand tonnes a day, 24 hours a day."),
                         ["two to three thousand", "24"])
        # Years and a lone "one" carry no figure.
        self.assertEqual(spec.numbers("In 2011 work began on one of the largest dams."), [])
        self.assertTrue(spec.is_spec("Forecast 132 vs 88 Mt by 2035."))
        self.assertFalse(spec.is_spec("Since 1998 the river has carried 40 percent more silt."))

    def test_numbers_in_german(self):
        self.assertEqual(spec.numbers("Die Mauer ist zweihundertvierzig Meter hoch und kostete drei Milliarden Euro.", "de"),
                         ["zweihundertvierzig", "drei milliarden"])
        # A spelled year after "Jahr"/"seit" is a year; articles are not numbers.
        self.assertEqual(spec.numbers("Im Jahr zweitausendelf begann der Bau einer Brücke.", "de"), [])
        self.assertEqual(spec.numbers("Ein Schiff mit dreitausenddreihundert Tonnen, seit neunzehnhundertneunzig.", "de"),
                         ["dreitausenddreihundert"])
        self.assertEqual(spec._german_value("einundzwanzig"), 21)
        self.assertEqual(spec._german_value("neunzehnhundertneunzig"), 1990)

    def test_spans_of_a_timeline_scene(self):
        sentences = [{"text": "The bridge is 565 m high and 1,420 m long.", "start": 1.0, "end": 5.0},
                     {"text": "It crosses a canyon.", "start": 5.2, "end": 7.0}, {"text": 3}, "x",
                     {"text": "Two towers, 262 m each.", "start": 7.2, "end": 7.2}]
        self.assertEqual(spec.spans(sentences), ((1.0, 5.0),))
        self.assertEqual(spec.spans(None), ())


class SizeTests(unittest.TestCase):
    def test_the_size_tagged_over_most_of_a_slice(self):
        source = matcher.Source("src_01", 60.0, (), sizes=((0.0, 10.0, "aerial"), (10.0, 20.0, "close")))
        self.assertEqual(source.size(2.0, 6.0), "aerial")
        self.assertEqual(source.size(8.0, 13.0), "close")
        self.assertEqual(source.size(9.0, 11.0), "")  # half and half: no size
        self.assertEqual(source.size(30.0, 34.0), "")
        self.assertEqual(matcher.Source("src_02", 60.0, ()).size(0.0, 4.0), "")

    def test_runs_and_relief_in_the_flow(self):
        flow = matcher._Flow()
        aerial = matcher.Source("src_01", 100.0, (10.0, 20.0, 30.0, 40.0), sizes=((0.0, 100.0, "aerial"),))
        for n in range(3):
            self.assertEqual(flow.variety("aerial", False, n * 3.0, 3.0, ()), 0)
            flow.add(aerial, matcher.Slice("src_01", n * 10.0 + 1, n * 10.0 + 4, n * 3.0, 0))
        # A fourth aerial shot in a row breaks the run rule; a medium shot does not.
        self.assertEqual(flow.variety("aerial", False, 9.0, 3.0, ()), 1)
        self.assertEqual(flow.variety("medium", False, 9.0, 3.0, ()), 0)
        # Continuing the last shot adds no shot, but the run's seconds still count (12 s at most).
        self.assertEqual(flow.variety("aerial", True, 9.0, 2.0, ()), 0)
        self.assertEqual(flow.variety("aerial", True, 9.0, 3.5, ()), 1)
        # A generated picture ends the run and gives relief.
        flow.break_run(14.0)
        self.assertEqual(flow.variety("aerial", False, 14.0, 3.0, ()), 0)
        self.assertEqual(flow.relief_end, 14.0)
        # A spec sentence 14–30 s: an aerial slice ending past 20 s leaves it bare for more than 6 s.
        self.assertEqual(flow.variety("aerial", False, 17.0, 3.0, ((14.0, 30.0),)), 0)
        self.assertEqual(flow.variety("aerial", False, 18.0, 3.0, ((14.0, 30.0),)), 1)
        self.assertEqual(flow.variety("close", False, 18.0, 3.0, ((14.0, 30.0),)), 0)
        self.assertEqual(flow.variety("", False, 18.0, 3.0, ((14.0, 30.0),)), 1, "untagged footage gives no relief")

    def test_water_only_aerials_run_two_at_most(self):
        flow = matcher._Flow()
        water = matcher.Source("src_01", 100.0, (10.0, 20.0, 30.0), sizes=((0.0, 100.0, "aerial_water"),))
        flow.add(water, matcher.Slice("src_01", 1, 4, 0.0, 0))
        flow.add(water, matcher.Slice("src_01", 11, 14, 3.0, 0))
        self.assertEqual(flow.variety("aerial_water", False, 6.0, 3.0, ()), 1, "a third water aerial in a row")
        self.assertEqual(flow.variety("aerial", False, 6.0, 3.0, ()), 0, "a third aerial, not over water")
        self.assertEqual(flow.variety("aerial_water", False, 6.0, 7.0, ()), 2, "and a 13 s aerial run")


class PlanTests(unittest.TestCase):
    def test_aerial_runs_stay_short_when_other_footage_is_left(self):
        aerial = _tagged("src_01", 240.0, 6, "aerial")
        ground = _tagged("src_02", 240.0, 6, "medium")
        sources = {source.id: source for source in (aerial, ground)}
        # Every scene cites the aerial source only: without sizes the plan is all aerial.
        scenes = [matcher.Scene(f"sc_{n:03d}", n * 15.0, (n + 1) * 15.0, (matcher.Ref("src_01", n * 30.0, n * 30.0 + 30),))
                  for n in range(6)]
        untagged = matcher.plan(scenes, [matcher.Source("src_01", 240.0, aerial.cuts), matcher.Source("src_02", 240.0, ground.cuts)])
        self.assertTrue(all(piece.source_id == "src_01" for piece in _flat(untagged)), "untagged: as before")
        planned = matcher.plan(scenes, sources.values())
        runs = _runs(_flat(planned), sources, matcher.AERIAL)
        self.assertTrue(runs)
        for shots, seconds in runs:
            self.assertLessEqual(shots, matcher.MAX_AERIAL_RUN)
            self.assertLessEqual(seconds, matcher.AERIAL_SECONDS + 1e-6)
        # The cited source still fills most of the film.
        cited = sum(piece.duration for piece in _flat(planned) if piece.source_id == "src_01")
        self.assertGreater(cited, 45.0)

    def test_a_thin_act_takes_soft_filler_before_stringing_aerials(self):
        # #1295: the strict round has only the cited aerials; the medium footage is soft, so only the next round may
        # use it. Before, the strict round took an aerial that broke the run rules.
        aerial = _tagged("src_01", 240.0, 6, "aerial")
        ground = matcher.Source("src_02", 240.0, tuple(float(t) for t in range(6, 240, 6)), sizes=((0.0, 240.0, "medium"),),
                                soft=((0.0, 240.0),))
        sources = {source.id: source for source in (aerial, ground)}
        scenes = [matcher.Scene(f"sc_{n:03d}", n * 15.0, (n + 1) * 15.0, (matcher.Ref("src_01", n * 30.0, n * 30.0 + 30),))
                  for n in range(4)]
        planned = matcher.plan(scenes, sources.values())
        for shots, seconds in _runs(_flat(planned), sources, matcher.AERIAL):
            self.assertLessEqual(shots, matcher.MAX_AERIAL_RUN)
            self.assertLessEqual(seconds, matcher.AERIAL_SECONDS + 1e-6)
        self.assertTrue(any(piece.source_id == "src_02" and "soft" in piece.flags for piece in _flat(planned)))
        self.assertEqual([rules.varied for rules in matcher.PASSES[:matcher.GATED]], [False] * matcher.GATED)
        self.assertTrue(all(rules.varied for rules in matcher.PASSES[matcher.GATED:]))

    def test_water_runs_and_spec_sentences(self):
        water = _tagged("src_01", 240.0, 6, "aerial_water")
        aerial = _tagged("src_02", 240.0, 6, "aerial")
        close = _tagged("src_03", 240.0, 6, "close")
        sources = {source.id: source for source in (water, aerial, close)}
        spec_span = ((20.0, 40.0),)
        scenes = [matcher.Scene("sc_001", 0.0, 20.0, (matcher.Ref("src_01", 0, 60),)),
                  matcher.Scene("sc_002", 20.0, 40.0, (matcher.Ref("src_01", 60, 120),), spec=spec_span)]
        planned = matcher.plan(scenes, sources.values())
        pieces = _flat(planned)
        for shots, _seconds in _runs(pieces, sources, frozenset(("aerial_water",))):
            self.assertLessEqual(shots, matcher.MAX_WATER_RUN)
        # Over the spec sentence a close shot comes at least every 6 s.
        bare, since = 0.0, 20.0
        for piece in pieces:
            if piece.at >= 40.0 or piece.at + piece.duration <= 20.0:
                continue
            if sources[piece.source_id].size(piece.start, piece.end) in matcher.RELIEF:
                since = piece.at + piece.duration
            else:
                bare = max(bare, min(piece.at + piece.duration, 40.0) - max(since, 20.0))
        self.assertLessEqual(bare, matcher.SPEC_RELIEF + 1e-6)

    def test_only_aerials_still_make_a_plan(self):
        aerial = _tagged("src_01", 120.0, 6, "aerial")
        planned = matcher.plan([matcher.Scene("sc_001", 0.0, 30.0, (matcher.Ref("src_01", 0, 120),), spec=((0.0, 30.0),))],
                               [aerial])
        self.assertAlmostEqual(sum(piece.duration for piece in _flat(planned)), 30.0, places=3)

    def test_a_generated_picture_breaks_the_run(self):
        aerial = _tagged("src_01", 240.0, 6, "aerial")
        scene = matcher.Scene("sc_001", 0.0, 24.0, (matcher.Ref("src_01", 0, 240),),
                              inserts=(matcher.Insert("map", 9.0, 4.5, "map_01"),))
        planned = matcher.plan([scene], [aerial])
        kinds = [piece.kind for piece in planned[0][1]]
        self.assertIn("map", kinds)
        self.assertAlmostEqual(sum(piece.duration for piece in planned[0][1]), 24.0, places=3)


class WiringTests(unittest.TestCase):
    def _project(self, temp: Path) -> Path:
        from engine.dubflow.docu import context, script

        run = make_run(temp)
        spec_ = load_spec(spec_path(run))
        context.build_all(run, spec_, lambda path: 20_000)
        draft = {"chapters": [{"chapter_type": "HOOK", "scenes": [
            {"scene_id": "sc_001", "narration_text": "The dam is 289 m high and holds 39 billion cubic metres.",
             "matched_source_refs": [{"source_id": "src_01", "start": 0, "end": 9}]},
            {"scene_id": "sc_002", "narration_text": "It changed the river.",
             "matched_source_refs": [{"source_id": "src_02", "start": 2, "end": 9}]}]}]}
        checked = script.check(draft, spec_, script.load_contexts(run, spec_))
        write_json(run / "documentary_script.json", checked)
        write_json(run / "master_audio_timeline.json", {"script_sha256": checked["script_sha256"], "duration": 9.0, "scenes": [
            {"scene_id": "sc_001", "start": 0.2, "end": 3.8, "slot_end": 4.6,
             "sentences": [{"text": "The dam is 289 m high and holds 39 billion cubic metres.", "start": 0.2, "end": 3.8}]},
            {"scene_id": "sc_002", "start": 4.6, "end": 8.6, "slot_end": 9.0,
             "sentences": [{"text": "It changed the river.", "start": 4.6, "end": 8.6}]}]})
        return run

    def test_set_shot_sizes_paints_stretches(self):
        with TemporaryDirectory() as temp:
            run = self._project(Path(temp))
            with self.assertRaises(DocuError):
                visual.set_shot_sizes(run, "src_09", [])
            for bad in ([{"start": 5, "end": 2, "size": "aerial"}], [{"start": 0, "end": 2, "size": "drone"}],
                        [[0, 2, "aerial"]], {"start": 0}):
                with self.assertRaises(DocuError):
                    visual.set_shot_sizes(run, "src_01", bad)
            done = visual.set_shot_sizes(run, "src_01", [{"start": 0, "end": 10, "size": "aerial"},
                                                         {"start": 10, "end": 12, "size": "aerial"},
                                                         {"start": 4, "end": 6, "size": "close"}])
            self.assertEqual(done["sizes"], [[0.0, 4.0, "aerial"], [4.0, 6.0, "close"], [6.0, 12.0, "aerial"]])
            self.assertEqual(done["seconds"], {"aerial": 10.0, "close": 2.0})
            # null untags; clear forgets the rest first.
            untagged = visual.set_shot_sizes(run, "src_01", [{"start": 0, "end": 5, "size": None}])
            self.assertEqual(untagged["sizes"], [[5.0, 6.0, "close"], [6.0, 12.0, "aerial"]])
            visual.set_shot_sizes(run, "src_02", [{"start": 0, "end": 3, "size": "medium"}])
            self.assertEqual(set(visual.load_shot_sizes(run)), {"src_01", "src_02"})
            visual.set_shot_sizes(run, "src_01", clear=True)
            self.assertEqual(set(visual.load_shot_sizes(run)), {"src_02"})
            saved = json.loads((work_dir(run) / visual.SHOT_SIZES).read_text(encoding="utf-8"))
            self.assertEqual(saved["schema_version"], 1)

    def test_tagged_sizes_and_spec_spans_reach_the_plan(self):
        with TemporaryDirectory() as temp:
            run = self._project(Path(temp))
            visual.set_shot_sizes(run, "src_01", [{"start": 0, "end": 30, "size": "aerial"}])
            visual.set_shot_sizes(run, "src_02", [{"start": 0, "end": 30, "size": "close"}])

            def runner(argv, cwd, cancelled):
                (cwd / "scdet.txt").write_text("lavfi.scd.time=4\nlavfi.scd.time=9\nlavfi.scd.time=13\n", encoding="utf-8")
            done = visual.run(run, load_spec(spec_path(run)), ffmpeg=Path("ffmpeg"), scanner=None, ocr_identity=None,
                              ffmpeg_runner=runner)
            self.assertEqual(done["state"], "COMPLETED", done)
            plan = json.loads((run / visual.PLAN).read_text(encoding="utf-8"))
            by_id = {source["id"]: source for source in plan["sources"]}
            self.assertEqual(by_id["src_01"]["sizes"], [[0.0, 30.0, "aerial"]])
            expected = {"src_01": "aerial", "src_02": "close"}
            footage = [piece for scene in plan["scenes"] for piece in scene["slices"] if not piece.get("kind")]
            self.assertTrue(footage)
            for piece in footage:
                self.assertEqual(piece.get("size"), expected[piece["source_id"]], piece)
            self.assertEqual(plan["variety"]["tagged_share"], 1.0)
            self.assertEqual(plan["variety"]["spec_sentences"], 1)
            self.assertGreater(plan["variety"]["aerial_share"], 0.0)
            self.assertEqual(plan["rules"]["max_aerial_run"], matcher.MAX_AERIAL_RUN)
            # The sheet lists the shots scdet found, 20 to a page, with their sizes.
            sheet = visual.shot_sheet(run, "src_01")
            self.assertEqual(sheet["pages"], 1)
            self.assertEqual([item["shot"] for item in sheet["items"]][:3], [0, 1, 2])
            self.assertEqual(sheet["items"][0]["size"], "aerial")
            self.assertAlmostEqual(sheet["items"][1]["frame"], (sheet["items"][1]["start"] + sheet["items"][1]["end"]) / 2, places=3)
            with self.assertRaises(DocuError):
                visual.shot_sheet(run, "src_01", 2)

    def test_the_sheet_needs_the_shots_and_the_tools_are_wired(self):
        from engine.dubflow.docu import mcp_tools

        with TemporaryDirectory() as temp:
            run = self._project(Path(temp))
            with self.assertRaises(DocuError):
                visual.shot_sheet(run, "src_01")
            shots = work_dir(run) / "sources" / "src_01" / "shots.json"
            shots.parent.mkdir(parents=True, exist_ok=True)
            write_json(shots, {"schema_version": 1, "duration": 50.0, "cuts": [float(t) for t in range(2, 50, 2)]})
            sheet = visual.shot_sheet(run, "src_01", 2)
            self.assertEqual((sheet["pages"], sheet["shots"], len(sheet["items"])), (2, 25, 5))

            def fake_build(ffmpeg, video, items, folder, stem, **kwargs):
                self.assertEqual(kwargs["tile"], visual.SHEET_TILE)
                self.assertTrue(items[0].caption.startswith("#20 40.0–42.0s"))
                folder.mkdir(parents=True, exist_ok=True)
                out = folder / f"{stem}_01.jpg"
                out.write_bytes(b"\xff\xd8jpeg")
                return [str(out)]

            install = mock.Mock(ffmpeg=Path("ffmpeg"))
            with mock.patch.object(mcp_tools.sheets, "build", fake_build):
                info, data = mcp_tools.source_sheet(run, install, "src_01", 2)
            self.assertEqual(data, b"\xff\xd8jpeg")
            self.assertNotIn("video", info)
            self.assertEqual(info["sizes"], list(matcher.SIZES))


if __name__ == "__main__":
    unittest.main()
