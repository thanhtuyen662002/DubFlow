"""ADR-0064: the picture plan is subject-true, smooth and sharp (matcher rules and their wiring in plan_visuals)."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import continuity, matcher, visual
from engine.dubflow.docu.project import DocuError, load_spec, spec_path, work_dir, write_json
from test_docu import make_run


def _shots(source: matcher.Source, pieces: list[matcher.Slice]) -> list[tuple[str, int]]:
    return [(piece.source_id, source.shot((piece.start + piece.end) / 2)) for piece in pieces]


def _flat(planned) -> list[matcher.Slice]:
    return [piece for _, pieces, _ in planned for piece in pieces if piece.kind == matcher.FOOTAGE]


def _as_plan(planned) -> dict:
    return {"scenes": [{"scene_id": scene.scene_id, "slices": [visual.slice_json(piece) for piece in pieces]}
                       for scene, pieces, _ in planned]}


class FlowTests(unittest.TestCase):
    def test_a_fast_pace_over_short_shots_leaves_a_rest_that_fits(self):
        # 2 s shots (1.76 s clean) at a 2.5 s pace: 1.76 s from 4.6 s would leave 2.84 s, too long for one slice
        # and too short for two, so the slice shortens to leave two.
        self.assertAlmostEqual(matcher.fit_length(4.6, 2.5, 1.76, 1.5, 2.5), 1.6)
        self.assertIsNone(matcher.fit_length(4.6, 2.5, 1.76, 1.67, 2.5))
        self.assertEqual(matcher.fit_length(6.0, 3.0, 6.0, 1.8, 6.5), 3.0)
        fast = matcher.plan([matcher.Scene("sc_001", 0, 10, (matcher.Ref("src_01", 0, 60),), 2.5)],
                            [matcher.Source("src_01", 60, tuple(float(t) for t in range(2, 60, 2)))])
        pieces = fast[0][1]
        self.assertAlmostEqual(sum(piece.duration for piece in pieces), 10.0, places=3)
        self.assertTrue(all(len(matcher.Source("src_01", 60, tuple(float(t) for t in range(2, 60, 2))).shots(piece.start, piece.end)) == 1
                            for piece in pieces))

    def test_every_shot_is_shown_once_while_fresh_shots_are_left(self):
        # Oscar, 2026-12-03: one shot of a source split by another shot (A/B/A) feels broken.
        long_shots = matcher.Source("src_01", 120.0, (30.0, 60.0, 90.0))
        busy = matcher.Source("src_02", 200.0, tuple(float(t) for t in range(4, 200, 4)))
        scenes = [matcher.Scene(f"sc_{n:03d}", n * 10.0, (n + 1) * 10.0, (matcher.Ref("src_01", 0, 120),)) for n in range(6)]
        planned = matcher.plan(scenes, [long_shots, busy])
        report = continuity.analyse(_as_plan(planned), {"src_01": long_shots.cuts, "src_02": busy.cuts})
        self.assertEqual(report["summary"]["splits"], 0, report["splits"])
        self.assertEqual(report["summary"]["jump_cuts"], 0, report["jump_cuts"])
        self.assertEqual(report["summary"]["repeats"], 0, report["repeats"])
        self.assertFalse(any("revisit" in piece.flags for piece in _flat(planned)))

    def test_a_shot_runs_on_instead_of_jumping(self):
        # One long shot and nothing else: the slices continue each other; no jump inside the shot.
        one = matcher.Source("src_01", 60.0, ())
        planned = matcher.plan([matcher.Scene("sc_001", 0.0, 8.0, ())], [one])
        pieces = _flat(planned)
        self.assertGreater(len(pieces), 1)
        for before, after in zip(pieces, pieces[1:]):
            self.assertAlmostEqual(after.start, before.end, places=3)
        # The run of one shot stays under HOLD_MAX while anything else fits.
        two = [one, matcher.Source("src_02", 60.0, ())]
        planned = matcher.plan([matcher.Scene("sc_001", 0.0, 30.0, ())], two)
        report = continuity.analyse(_as_plan(planned), {"src_01": (), "src_02": ()})
        self.assertEqual(report["summary"]["jump_cuts"], 0)

    def test_a_shot_comes_back_only_far_later_and_says_so(self):
        # Two sources of one shot each and a 150 s film: after both shots are used, a shot is shown again only
        # REVISIT_GAP s after it was last on screen, flagged, and the scene says to add sources.
        tiny = [matcher.Source("src_01", 300.0, ()), matcher.Source("src_02", 300.0, ())]
        scenes = [matcher.Scene(f"sc_{n:03d}", n * 15.0, (n + 1) * 15.0, ()) for n in range(10)]
        planned = matcher.plan(scenes, tiny)
        report = continuity.analyse(_as_plan(planned), {"src_01": (), "src_02": ()})
        self.assertEqual(report["summary"]["jump_cuts"], 0)
        revisits = [piece for piece in _flat(planned) if "revisit" in piece.flags]
        self.assertTrue(revisits)
        notes = [note for _, _, scene_notes in planned for note in scene_notes]
        self.assertIn(matcher.FLAG_NOTES["revisit"], notes)

    def test_a_slice_runs_to_its_shot_end_rather_than_leave_a_sliver(self):
        source = matcher.Source("src_01", 60.0, (5.0, 20.0, 40.0))
        planned = matcher.plan([matcher.Scene("sc_001", 0.0, 9.0, (matcher.Ref("src_01", 0.0, 5.0),))], [source])
        first = _flat(planned)[0]
        self.assertAlmostEqual(first.end, 5.0 - matcher.SHOT_MARGIN, places=3, msg=first)

    def test_a_pan_is_not_followed_by_a_pan_the_other_way(self):
        left = tuple((float(t), -0.1, 0.0) for t in range(0, 60))
        right = tuple((float(t), 0.1, 0.0) for t in range(0, 60))
        first = matcher.Source("src_01", 60.0, (4.5,), motion=left)
        same = matcher.Source("src_02", 60.0, (4.5,), motion=left)
        other = matcher.Source("src_03", 60.0, (4.5,), motion=right)
        scene = matcher.Scene("sc_001", 0.0, 8.0, ())
        pieces = _flat(matcher.plan([scene], [first, other, same]))
        self.assertEqual([piece.source_id for piece in pieces[:2]], ["src_01", "src_02"])


class SubjectAndLookTests(unittest.TestCase):
    def test_a_citation_of_another_subject_is_dropped(self):
        kansai = matcher.Source("src_07", 120.0, tuple(float(t) for t in range(5, 120, 5)))
        dalian = matcher.Source("src_01", 120.0, tuple(float(t) for t in range(5, 120, 5)))
        scene = matcher.Scene("sc_001", 0.0, 10.0, (matcher.Ref("src_07", 10, 30),),
                              subjects=(("src_07", matcher.OFF, 0), ("src_01", matcher.NEUTRAL, 4)))
        scene_, pieces, notes = matcher.plan([scene], [kansai, dalian])[0]
        self.assertEqual({piece.source_id for piece in pieces}, {"src_01"})
        self.assertIn(matcher.DROPPED_NOTE.format(sources="src_07"), notes)
        self.assertIs(scene_, scene, "the plan keeps the scene as written")
        # With nothing else, the other subject's footage still fills the slot, flagged.
        alone = matcher.plan([scene], [kansai])[0][1]
        self.assertTrue(all("off_subject" in piece.flags for piece in alone))

    def test_filler_goes_to_the_closest_subject(self):
        far = matcher.Source("src_01", 120.0, tuple(float(t) for t in range(5, 120, 5)))
        near = matcher.Source("src_02", 120.0, tuple(float(t) for t in range(5, 120, 5)))
        scene = matcher.Scene("sc_001", 0.0, 4.0, (), subjects=(("src_01", matcher.NEUTRAL, 0), ("src_02", matcher.ON, 6)))
        self.assertEqual(_flat(matcher.plan([scene], [far, near]))[0].source_id, "src_02")

    def test_presenter_stretches_only_where_a_person_is_asked_for(self):
        host = matcher.Source("src_01", 60.0, (10.0, 20.0, 30.0, 40.0, 50.0), people=((0.0, 30.0),))
        scene = matcher.Scene("sc_001", 0.0, 8.0, (matcher.Ref("src_01", 0.0, 20.0),))
        pieces = _flat(matcher.plan([scene], [host]))
        self.assertTrue(all(piece.start >= 30.0 for piece in pieces), [(p.start, p.end) for p in pieces])
        interview = matcher.Scene("sc_001", 0.0, 8.0, (matcher.Ref("src_01", 0.0, 20.0),), people_ok=True)
        self.assertLess(_flat(matcher.plan([interview], [host]))[0].start, 20.0)

    def test_soft_filler_waits_and_soft_citations_rank_after_sharp_ones(self):
        cuts = tuple(float(t) for t in range(5, 120, 5))
        soft = matcher.Source("src_01", 120.0, cuts, soft=((0.0, 60.0),))
        sharp = matcher.Source("src_02", 120.0, cuts)
        # Uncited filler: the sharp source, even though the soft one sorts first.
        filler = _flat(matcher.plan([matcher.Scene("sc_001", 0.0, 12.0, ())], [soft, sharp]))
        self.assertTrue(all(not soft.is_soft(p.start, p.end) for p in filler if p.source_id == "src_01"))
        # Cited soft footage is still used (it is what the scene is about), after the sharp part of the citation.
        cited = matcher.Scene("sc_001", 0.0, 4.0, (matcher.Ref("src_01", 50.0, 70.0),))
        first = _flat(matcher.plan([cited], [soft, sharp]))[0]
        self.assertEqual(first.source_id, "src_01")
        self.assertGreaterEqual(first.start, 60.0)
        only_soft = matcher.Scene("sc_001", 0.0, 4.0, (matcher.Ref("src_01", 10.0, 30.0),))
        pieces = _flat(matcher.plan([only_soft], [soft, sharp]))
        self.assertEqual(pieces[0].source_id, "src_01")
        self.assertIn("soft", pieces[0].flags)


class PlanWiringTests(unittest.TestCase):
    def _project(self, temp: Path) -> tuple[Path, dict]:
        from engine.dubflow.docu import context, script

        run = make_run(temp)
        spec = load_spec(spec_path(run))
        context.build_all(run, spec, lambda path: 20_000)
        draft = {"chapters": [{"chapter_type": "HOOK", "scenes": [
            {"scene_id": "sc_001", "narration_text": "The dam rises above the canyon.",
             "matched_source_refs": [{"source_id": "src_01", "start": 0, "end": 9}]},
            {"scene_id": "sc_002", "narration_text": "An engineer explains the turbines.", "visual_search_tags": ["interview"],
             "matched_source_refs": [{"source_id": "src_02", "start": 8, "end": 9}]}]}]}
        checked = script.check(draft, spec, script.load_contexts(run, spec))
        write_json(run / "documentary_script.json", checked)
        write_json(run / "master_audio_timeline.json", {"script_sha256": checked["script_sha256"], "duration": 9.0, "scenes": [
            {"scene_id": "sc_001", "start": 0.2, "end": 3.8, "slot_end": 4.6},
            {"scene_id": "sc_002", "start": 4.6, "end": 8.6, "slot_end": 9.0}]})
        return run, checked

    def test_hand_subjects_and_the_look_scan_reach_the_plan(self):
        with TemporaryDirectory() as temp:
            run, _checked = self._project(Path(temp))
            with self.assertRaises(DocuError):
                visual.set_subject(run, "src_09", ["Kansai"])
            with self.assertRaises(DocuError):
                visual.set_subject(run, "src_01", people=[[5, 2]])
            saved = visual.set_subject(run, "src_02", ["Kansai"], [[0.0, 3.0]])
            self.assertEqual(saved["subject"], {"names": ["Kansai"], "people": [[0.0, 3.0]]})
            self.assertTrue((work_dir(run) / visual.SUBJECTS).is_file())
            calls = []

            def looker(video, duration, cache, cancelled):
                calls.append(cache.name)
                return {"analysed": [1920, 1080], "baseline": {"edge": 2.0},
                        "samples": [[float(t), 2.0 if t < 6 else 4.5, 900, 6.0, 1.05, 0.0, 0.0] for t in range(0, 20)]}

            def runner(argv, cwd, cancelled):
                (cwd / "scdet.txt").write_text("lavfi.scd.time=4\nlavfi.scd.time=9\nlavfi.scd.time=13\n", encoding="utf-8")
            spec = load_spec(spec_path(run))
            done = visual.run(run, spec, ffmpeg=Path("ffmpeg"), scanner=None, ocr_identity=None, ffmpeg_runner=runner,
                              looker=looker)
            self.assertEqual(done["state"], "COMPLETED", done)
            self.assertEqual(calls, [visual.LOOK_SCAN, visual.LOOK_SCAN])
            plan = json.loads((run / visual.PLAN).read_text(encoding="utf-8"))
            self.assertEqual(plan["subjects"]["hand"], ["src_02"])
            self.assertEqual(plan["subjects"]["sources"], {"src_02": ["kansai"]})
            by_id = {source["id"]: source for source in plan["sources"]}
            self.assertEqual(by_id["src_02"]["people"], [[0.0, 3.0]])
            self.assertGreater(by_id["src_01"]["look"]["soft_windows"], 0, by_id["src_01"]["look"])
            self.assertEqual(set(plan["flow"]), {"slices", "splits", "jump_cuts", "short", "repeats", "reused", "crossed",
                                                 "smooth"})
            self.assertTrue(plan["rules"]["one_use_per_shot"])
            cleared = visual.set_subject(run, "src_02", clear=True)
            self.assertEqual(cleared["subject"], {})
            self.assertEqual(visual.load_subjects(run), {})

    def test_a_failed_look_scan_never_stops_the_plan(self):
        with TemporaryDirectory() as temp:
            run, _checked = self._project(Path(temp))

            def broken(video, duration, cache, cancelled):
                raise OSError("no ffmpeg")

            def runner(argv, cwd, cancelled):
                (cwd / "scdet.txt").write_text("lavfi.scd.time=4\n", encoding="utf-8")
            spec = load_spec(spec_path(run))
            done = visual.run(run, spec, ffmpeg=Path("ffmpeg"), scanner=None, ocr_identity=None, ffmpeg_runner=runner,
                              looker=broken)
            self.assertEqual(done["state"], "COMPLETED", done)

    def test_the_one_take_scan_reaches_the_plan(self):
        # Issue #1083: a dissolve the take scan found inside scdet's shot is a cut, and no slice shows it.
        with TemporaryDirectory() as temp:
            run, _checked = self._project(Path(temp))
            calls = []

            def taker(video, duration, cache, cancelled):
                calls.append(cache.name)
                return {"spans": [[6.0, 6.6, "dissolve"]], "frames": int(duration * 30)}

            def runner(argv, cwd, cancelled):
                (cwd / "scdet.txt").write_text("lavfi.scd.time=13\n", encoding="utf-8")
            spec = load_spec(spec_path(run))
            done = visual.run(run, spec, ffmpeg=Path("ffmpeg"), scanner=None, ocr_identity=None, ffmpeg_runner=runner,
                              taker=taker)
            self.assertEqual(done["state"], "COMPLETED", done)
            self.assertEqual(calls, [visual.TAKE_SCAN, visual.TAKE_SCAN])
            plan = json.loads((run / visual.PLAN).read_text(encoding="utf-8"))
            self.assertTrue(plan["rules"]["one_take"])
            by_id = {source["id"]: source for source in plan["sources"]}
            self.assertEqual(by_id["src_01"]["takes"], {"spans": 1, "seconds": 0.6, "dissolve": 1})
            for scene in plan["scenes"]:
                for piece in scene["slices"]:
                    if not piece.get("kind"):
                        self.assertFalse(piece["start"] < 6.6 and piece["end"] > 6.0, piece)
            self.assertEqual(plan["flow"]["crossed"], 0)

    def test_a_failed_take_scan_never_stops_the_plan(self):
        with TemporaryDirectory() as temp:
            run, _checked = self._project(Path(temp))

            def broken(video, duration, cache, cancelled):
                raise OSError("no ffmpeg")

            def runner(argv, cwd, cancelled):
                (cwd / "scdet.txt").write_text("lavfi.scd.time=4\n", encoding="utf-8")
            spec = load_spec(spec_path(run))
            done = visual.run(run, spec, ffmpeg=Path("ffmpeg"), scanner=None, ocr_identity=None, ffmpeg_runner=runner,
                              taker=broken)
            self.assertEqual(done["state"], "COMPLETED", done)
            plan = json.loads((run / visual.PLAN).read_text(encoding="utf-8"))
            self.assertNotIn("takes", plan["sources"][0])

    def test_the_pool_warning_counts_what_ran_short(self):
        tiny = [matcher.Source("src_01", 300.0, ()), matcher.Source("src_02", 300.0, ())]
        scenes = [matcher.Scene(f"sc_{n:03d}", n * 15.0, (n + 1) * 15.0, ()) for n in range(10)]
        warning = visual.pool_warning(matcher.plan(scenes, tiny))
        self.assertIn("cú máy chiếu lại", warning)
        self.assertIn("add_sources", warning)
        self.assertIsNone(visual.pool_warning(matcher.plan(scenes[:1], tiny)))


if __name__ == "__main__":
    unittest.main()
