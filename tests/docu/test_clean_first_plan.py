"""ADR-0076: the first plan is clean. The planner, its repairs and every hand pick keep to the ingest scan's findings
and the flow's hard rules; inspect_timeline_state says which slices still break one and why."""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import ingest, matcher, mcp_tools, risks, subject, textcheck, visual
from engine.dubflow.docu.project import context_path, spec_path, write_json
from test_docu import make_run
from test_mcp_cuts import _planned


def _flat(planned) -> list[matcher.Slice]:
    return [piece for _, pieces, _ in planned for piece in pieces if piece.kind == matcher.FOOTAGE]


def _cuts(duration: float, every: float) -> tuple[float, ...]:
    return tuple(float(t) for t in range(int(every), int(duration), int(every)))


def _scenes(count: int, length: float, **extra) -> list[matcher.Scene]:
    return [matcher.Scene(f"sc_{n:03d}", n * length, (n + 1) * length, (), **extra) for n in range(count)]


class PlanRuleTests(unittest.TestCase):
    def test_banned_stretches_are_never_shown_while_anything_else_fits(self):
        flashy = matcher.Source("src_01", 120.0, _cuts(120, 10), banned=((0.0, 60.0),))
        pieces = _flat(matcher.plan(_scenes(4, 5.0), [flashy]))
        self.assertTrue(all(piece.start >= 60.0 for piece in pieces), [(p.start, p.end) for p in pieces])
        # Nothing but banned footage: still a film, every slice flagged.
        alone = matcher.Source("src_01", 30.0, _cuts(30, 10), banned=((0.0, 30.0),))
        rescued = _flat(matcher.plan(_scenes(1, 5.0), [alone]))
        self.assertTrue(rescued and all("banned" in piece.flags for piece in rescued))

    def test_faces_only_where_people_are_asked_for_and_presenters_only_for_an_interview(self):
        crowd = matcher.Source("src_01", 60.0, _cuts(60, 10), faces=((0.0, 30.0),))
        host = matcher.Source("src_02", 60.0, _cuts(60, 10), people=((0.0, 30.0),))
        for source in (crowd, host):
            scene = matcher.Scene("sc_001", 0.0, 8.0, (matcher.Ref(source.id, 0.0, 20.0),))
            self.assertTrue(all(p.start >= 30.0 for p in _flat(matcher.plan([scene], [source]))), source.id)
        workers = matcher.Scene("sc_001", 0.0, 8.0, (matcher.Ref("src_01", 0.0, 20.0),), people_ok=True)
        self.assertLess(_flat(matcher.plan([workers], [crowd]))[0].start, 20.0)
        workers_host = matcher.Scene("sc_001", 0.0, 8.0, (matcher.Ref("src_02", 0.0, 20.0),), people_ok=True)
        self.assertTrue(all(p.start >= 30.0 for p in _flat(matcher.plan([workers_host], [host]))))

    def test_another_subject_only_in_the_rescue(self):
        main = matcher.Source("src_01", 40.0, _cuts(40, 10))
        bridge = matcher.Source("src_02", 600.0, _cuts(600, 10))
        scenes = _scenes(12, 5.0, subjects=(("src_02", matcher.OFF, 0),))
        pieces = _flat(matcher.plan(scenes, [main, bridge]))
        other = [piece for piece in pieces if piece.source_id == "src_02"]
        # 40 s of main footage for 60 s of film: repeats of it (flagged) come before the comparison bridge, and the
        # bridge only shows when nothing else at all fits.
        self.assertTrue(all("off_subject" in piece.flags for piece in other))
        self.assertLess(len(other), len(pieces))

    def test_a_shot_is_shown_at_most_twice_never_as_an_aba_and_repeats_far_away(self):
        # 3 shots of 10 s for 100 s of film: the planner runs out of fresh footage early.
        source = matcher.Source("src_01", 30.0, (10.0, 20.0))
        filler = matcher.Source("src_02", 600.0, _cuts(600, 10))
        planned = matcher.plan(_scenes(20, 5.0), [source, filler])
        shows: dict[tuple[str, int], list[matcher.Slice]] = {}
        previous = None
        for piece in _flat(planned):
            owner = source if piece.source_id == "src_01" else filler
            key = (piece.source_id, owner.shot((piece.start + piece.end) / 2))
            if previous is None or previous[0] != key or abs(piece.start - previous[1].end) > matcher.JOIN:
                shows.setdefault(key, []).append(piece)
            previous = (key, piece)
        for key, runs in shows.items():
            self.assertLessEqual(len(runs), matcher.MAX_SHOWINGS, key)
            if len(runs) == 2:
                self.assertGreaterEqual(runs[1].at - (runs[0].at + runs[0].duration), matcher.SPLIT_WINDOW - 1e-6, key)
        plan = {"scenes": [{"scene_id": scene.scene_id, "slices": [visual.slice_json(p) for p in pieces]}
                           for scene, pieces, _ in planned]}
        report = risks.assess(plan, cuts={"src_01": [10.0, 20.0], "src_02": list(_cuts(600, 10))})
        self.assertEqual(report["summary"]["reasons"].get("split", 0), 0)

    def test_footage_already_shown_comes_back_only_far_away(self):
        tight = matcher.Source("src_01", 24.0, (12.0,))
        planned = matcher.plan(_scenes(10, 4.0), [tight])
        pieces = _flat(planned)
        self.assertTrue(pieces)
        # 24 s of footage for 40 s of film: repeats are needed, and with less than FAR_REPEAT of film every repeat is the
        # rescue's, flagged.
        again = [piece for piece in pieces if "rescue" in piece.flags]
        self.assertTrue(again)


class RepairRuleTests(unittest.TestCase):
    def test_a_repair_never_reuses_the_replaced_footage_and_falls_back_on_one_far_repeat(self):
        source = matcher.Source("src_01", 40.0, (20.0,))
        other = matcher.Source("src_02", 4.0, ())
        scenes = [matcher.Scene("sc_001", 0.0, 30.0, ()), matcher.Scene("sc_002", 196.0, 204.0, ())]
        # Every second of src_01 but the slice to replace is shown in the first 30 s; src_02 runs just before it.
        placed = [("sc_001", 0, matcher.Slice("src_01", 1.0, 5.0, 0.0, 0)),
                  ("sc_001", 1, matcher.Slice("src_01", 6.0, 19.0, 4.0, 0)),
                  ("sc_001", 2, matcher.Slice("src_01", 27.0, 40.0, 17.0, 0)),
                  ("sc_002", 0, matcher.Slice("src_02", 0.0, 4.0, 196.0, 0)),
                  ("sc_002", 1, matcher.Slice("src_01", 22.0, 26.0, 200.0, 0))]
        new = matcher.repair(scenes, [source, other], placed, [("sc_002", 1)])[("sc_002", 1)]
        self.assertIsNotNone(new, "one far repeat rather than a dirty slice kept")
        self.assertEqual(new.source_id, "src_01")
        self.assertGreaterEqual(new.start, 27.0, "never the replaced footage, and never shot 0 a third time")
        self.assertTrue(new.reused)
        self.assertNotIn("rescue", new.flags)
        # The same repeat 100 s after its first showing is too near: nothing fits, the slice is kept.
        near = [(scene_id, index, dataclasses.replace(piece, at=piece.at - 100.0) if scene_id == "sc_002" else piece)
                for scene_id, index, piece in placed]
        self.assertIsNone(matcher.repair(scenes, [source, other], near, [("sc_002", 1)])[("sc_002", 1)])

    def test_a_repair_never_takes_another_subject_or_a_face(self):
        main = matcher.Source("src_01", 4.0, ())
        other = matcher.Source("src_02", 100.0, _cuts(100, 10))
        faced = matcher.Source("src_03", 100.0, _cuts(100, 10), faces=((0.0, 100.0),))
        scene = matcher.Scene("sc_001", 0.0, 4.0, (), subjects=(("src_02", matcher.OFF, 0),))
        placed = [("sc_001", 0, matcher.Slice("src_01", 0.0, 4.0, 0.0, 0))]
        self.assertIsNone(matcher.repair([scene], [main, other, faced], placed, [("sc_001", 0)])[("sc_001", 0)])

    def test_a_non_commercial_slice_is_replaced(self):
        free = matcher.Source("src_01", 60.0, _cuts(60, 10))
        scene = matcher.Scene("sc_001", 0.0, 4.0, ())
        placed = [("sc_001", 0, matcher.Slice("src_09", 0.0, 4.0, 0.0, 0))]
        new = matcher.repair([scene], [free], placed, [("sc_001", 0)])[("sc_001", 0)]
        self.assertEqual(new.source_id, "src_01")


class SubjectTests(unittest.TestCase):
    def test_workers_ask_for_people_and_an_interview_for_a_presenter(self):
        scenes = [subject.SceneText("sc_001", "The crew lifts the coil.", ("workers in the hall",), ()),
                  subject.SceneText("sc_002", "The director explains.", ("interview with the director",), ())]
        found = subject.analyse(scenes, {})
        self.assertEqual((found.people["sc_001"], found.heads["sc_001"]), (True, False))
        self.assertEqual((found.people["sc_002"], found.heads["sc_002"]), (True, True))


def _with_ingest(run: Path, preset: str = "clean") -> None:
    """The _planned fixture with ingest findings on src_01 and src_02 and shots for both."""
    _planned(run)
    plan = json.loads((run / visual.PLAN).read_text(encoding="utf-8"))
    plan["cinematic_framing_preset"] = preset
    plan["sources"][0]["ingest"] = {"banned": [[30.0, 32.0, "flash"]], "faces": [[40.0, 45.0]],
                                    "marks": [[0.9, 0.02, 0.08, 0.08]]}
    plan["sources"][0]["framing"] = {"frame_size": [1920, 1080]}
    for scene in plan["scenes"]:
        for piece in scene["slices"]:
            if not piece.get("kind"):
                piece["crop"] = [0.0, 0.1, 0.8]
    write_json(run / visual.PLAN, plan)
    for source_id, cuts in (("src_01", [5.0, 15.0, 25.0, 35.0, 50.0]), ("src_02", [10.0, 20.0])):
        path = context_path(run, source_id).with_name("shots.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, {"schema_version": 1, "cuts": cuts})
    for source_id, windows in (("src_01", [[0.5, 4.5, 1.25, 0.0, 0.1, 0.8], [5.5, 14.5, 1.25, 0.0, 0.1, 0.8],
                                           [36.0, 49.5, 1.25, 0.0, 0.1, 0.8]]),
                               ("src_02", [[0.0, 9.5, 1.25, 0.0, 0.1, 0.8], [20.5, 30.0, 1.25, 0.0, 0.1, 0.8]])):
        write_json(context_path(run, source_id).with_name(visual.CLEAN_WINDOWS), {"schema_version": 1, "key": "k",
                                                                               "windows": windows})


class RiskTests(unittest.TestCase):
    def test_every_reason_is_named_on_its_slice(self):
        plan = {"cinematic_framing_preset": "clean", "sources": [
            {"id": "src_01", "duration": 100.0, "framing": {"frame_size": [1920, 1080]},
             "ingest": {"banned": [[10.0, 11.0, "flash"]], "faces": [[20.0, 25.0]], "marks": [[0.9, 0.02, 0.08, 0.08]]}},
            {"id": "src_02", "duration": 100.0, "ingest": {"nc": True}}],
            "scenes": [{"scene_id": "sc_001", "slices": [
                {"source_id": "src_01", "start": 9.0, "end": 12.0, "at": 0.0, "crop": [0.0, 0.1, 0.8]},
                {"source_id": "src_01", "start": 20.0, "end": 23.0, "at": 3.0, "crop": [0.0, 0.1, 0.8]},
                {"source_id": "src_01", "start": 60.0, "end": 63.0, "at": 6.0, "crop": [0.2, 0.0, 0.8]},
                {"source_id": "src_02", "start": 0.0, "end": 3.0, "at": 9.0},
                {"source_id": "src_01", "start": 61.0, "end": 64.0, "at": 12.0, "crop": [0.0, 0.1, 0.8]}]},
                {"scene_id": "sc_002", "people_ok": True, "slices": [
                    {"source_id": "src_01", "start": 21.0, "end": 24.0, "at": 15.0, "crop": [0.0, 0.1, 0.8]}]}]}
        report = risks.assess(plan, cuts={"src_01": [15.0, 30.0, 70.0], "src_02": []})
        by_index = {(item["scene_id"], item["index"]): item["reasons"] for item in report["slices"]}
        self.assertEqual(by_index[("sc_001", 0)], ["banned:flash"])
        self.assertEqual(by_index[("sc_001", 1)], ["face"])
        self.assertEqual(by_index[("sc_001", 2)], ["mark"])
        self.assertEqual(by_index[("sc_001", 3)], ["nc", "no_crop"])
        self.assertIn("split", by_index[("sc_001", 4)])
        self.assertIn("repeat", by_index[("sc_001", 4)])
        self.assertNotIn("face", by_index.get(("sc_002", 0), []), "the scene asks for people")
        self.assertEqual(report["summary"]["at_risk"], len(by_index))
        self.assertEqual(report["summary"]["reasons"]["nc"], 1)

    def test_a_third_showing_is_a_repeat(self):
        plan = {"sources": [{"id": "src_01", "duration": 1000.0}], "scenes": [{"scene_id": "sc_001", "slices": [
            {"source_id": "src_01", "start": 0.0, "end": 2.0, "at": 0.0},
            {"source_id": "src_01", "start": 100.0, "end": 102.0, "at": 2.0},
            {"source_id": "src_01", "start": 3.0, "end": 5.0, "at": 300.0},
            {"source_id": "src_01", "start": 200.0, "end": 202.0, "at": 302.0},
            {"source_id": "src_01", "start": 6.0, "end": 8.0, "at": 600.0}]}]}
        report = risks.assess(plan, cuts={"src_01": [50.0, 150.0]})
        self.assertEqual([(item["index"], item["reasons"]) for item in report["slices"]], [(4, ["repeat"])])


class ReplaceTests(unittest.TestCase):
    def test_a_pick_that_breaks_a_rule_is_refused_with_clean_alternatives(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            _with_ingest(run)
            before = (run / visual.PLAN).read_text(encoding="utf-8")
            refused = mcp_tools.replace_clip(run, "sc_003", 0, "src_01", 29.0, {"x": 0.0, "y": 0.1, "size": 0.8})
            self.assertFalse(refused["applied"])
            reasons = refused["problems"][0]["reasons"]
            self.assertIn("banned:flash", reasons)
            self.assertIn("crossed", reasons)
            self.assertEqual((run / visual.PLAN).read_text(encoding="utf-8"), before, "nothing changed")
            self.assertTrue(refused["alternatives"])
            for item in refused["alternatives"]:
                self.assertAlmostEqual(item["end"] - item["start"], 6.0, places=3)
                again = mcp_tools.replace_clip(run, "sc_003", 0, item["source_id"], item["start"], item.get("crop"))
                self.assertTrue(again["applied"], (item, again.get("problems")))
                (run / visual.PLAN).write_text(before, encoding="utf-8")
            forced = mcp_tools.replace_clip(run, "sc_003", 0, "src_01", 29.0, {"x": 0.0, "y": 0.1, "size": 0.8}, force=True)
            self.assertTrue(forced["applied"])
            self.assertIn("banned:flash", forced["risks"][0]["reasons"])

    def test_inspect_sums_up_the_risks(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            _with_ingest(run)
            mcp_tools.replace_clip(run, "sc_003", 0, "src_01", 40.0, {"x": 0.0, "y": 0.1, "size": 0.8}, force=True)
            state = mcp_tools.inspect(run)
            self.assertEqual(state["risks"]["reasons"].get("face"), 1)
            self.assertEqual(state["risks"]["hand_picked"], 1)
            slices = [piece for chapter in state["chapters"] for scene in chapter["scenes"] for piece in scene["slices"]]
            self.assertEqual([piece.get("risks") for piece in slices if piece.get("risks")], [["face"]])


class PoolTests(unittest.TestCase):
    def test_non_commercial_sources_leave_the_pool(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            raw = json.loads(spec_path(run).read_text(encoding="utf-8"))
            raw["sources"][1]["credit"] = {"schema_version": 1, "creator": "Pilot", "platform": "SkyPixel", "url": "",
                                           "rights": "unknown", "note": "", "licence": "CC BY-NC 4.0"}
            write_json(spec_path(run), raw)
            from engine.dubflow.docu.project import load_spec
            spec = load_spec(spec_path(run))
            self.assertEqual(visual.nc_ids(spec), {"src_02"})
            sources = [matcher.Source("src_01", 10.0, ()), matcher.Source("src_02", 10.0, ())]
            self.assertEqual([source.id for source in visual.pool(sources, {"src_02"})], ["src_01"])
            self.assertEqual(visual.pool(sources[1:], {"src_02"}), sources[1:], "never an empty pool")


class VerifyTests(unittest.TestCase):
    def test_the_fix_also_replaces_automatic_slices_at_risk(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            _with_ingest(run)
            plan = json.loads((run / visual.PLAN).read_text(encoding="utf-8"))
            plan["scenes"][2]["slices"][0].update({"source_id": "src_01", "start": 40.0, "end": 46.0})
            write_json(run / visual.PLAN, plan)
            asked = []

            def repair(project, slices):
                asked.append(slices)
                saved = json.loads((project / visual.PLAN).read_text(encoding="utf-8"))
                saved["scenes"][2]["slices"][0].update({"source_id": "src_02", "start": 21.0, "end": 27.0})
                write_json(project / visual.PLAN, saved)
                return {"state": "COMPLETED", "repair": {"replaced": [{"scene_id": "sc_003", "index": 0}], "kept": []}}

            original = textcheck.verify_plan
            textcheck.verify_plan = lambda *args, **kwargs: {"checked": 3, "dirty": [], "frames": 0, "frames_read": 0}
            try:
                result = textcheck.verify_and_fix(run, ffmpeg=Path("ffmpeg"), readers=None, probe=lambda path: (1920, 1080),
                                                  repair=repair)
            finally:
                textcheck.verify_plan = original
            self.assertEqual(asked, [[{"scene_id": "sc_003", "index": 0}]])
            self.assertNotIn("risky", result)


class IngestWiringTests(unittest.TestCase):
    def test_the_plan_entry_and_the_late_entry_carry_what_the_ingest_found(self):
        found = visual.ingest_entry([[1.0, 2.0, "flash"]], [[0.9, 0.0, 0.1, 0.1]], [(5.0, 7.0)], True)
        self.assertEqual(found, {"banned": [[1.0, 2.0, "flash"]], "marks": [[0.9, 0.0, 0.1, 0.1]], "faces": [[5.0, 7.0]],
                                 "nc": True})
        self.assertIsNone(visual.ingest_entry([], [], [], False))

    def test_a_cached_frame_scan_is_used_without_a_framer(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            video = Path(temp) / "a.mp4"
            y = [120.0] * 50 + [250.0] * 50
            import numpy as np
            value = {"schema_version": 1, "identity": ingest.identity_of(video), "duration": 4.0, "frames": 100,
                     "fps": 25.0, "signal": ingest.pack(np.array(y), np.array([30.0] * 50 + [1.0] * 50),
                                                         np.array([0.0] + [0.5] * 49 + [80.0] + [0.0] * 49)),
                     "marks": [[0.9, 0.0, 0.1, 0.1]], "looks": 8}
            cache = context_path(run, "src_01").with_name(visual.FRAME_SCAN)
            cache.parent.mkdir(parents=True, exist_ok=True)
            write_json(cache, value)
            banned, marks = visual.source_ingest(run, "src_01", video, 4.0, [], None)
            self.assertEqual([item[2] for item in banned], ["flat"])
            self.assertEqual(marks, [[0.9, 0.0, 0.1, 0.1]])


    def test_scan_sources_reports_what_each_source_gives_the_plan(self):
        import numpy as np

        from engine.dubflow.docu import context
        from engine.dubflow.docu.project import load_spec
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            raw = json.loads(spec_path(run).read_text(encoding="utf-8"))
            raw["sources"][1]["credit"] = {"schema_version": 1, "creator": "Pilot", "platform": "SkyPixel", "url": "",
                                           "rights": "unknown", "note": "", "licence": "CC BY-NC 4.0"}
            write_json(spec_path(run), raw)
            context.build_all(run, load_spec(spec_path(run)), lambda path: 20_000)
            framed, faced = [], []

            def framer(video, duration, cache, cancelled):
                framed.append(cache.parent.name)
                frames = int(duration * 25)
                y = np.array([120.0] * (frames - 50) + [250.0] * 50)
                s_ = np.array([30.0] * (frames - 50) + [1.0] * 50)
                d = np.zeros(frames)
                return {"frames": frames, "fps": 25.0, "duration": duration, "signal": ingest.pack(y, s_, d),
                        "marks": [[0.9, 0.0, 0.1, 0.1]], "looks": 8}

            def facer(video, duration, cache, cancelled):
                faced.append(cache.parent.name)
                return {"analysed": [640, 360], "samples": [[float(t), 1, 0.3, 0.9, 0.5] for t in range(4, 8)]}

            def runner(argv, cwd, cancelled):
                (cwd / "scdet.txt").write_text("lavfi.scd.time=10\n", encoding="utf-8")
            found = visual.scan_sources(run, ["src_01", "src_02"], ffmpeg=Path("ffmpeg"), framer=framer, facer=facer,
                                        ffmpeg_runner=runner)
            first, second = found["sources"]
            self.assertEqual((first["source_id"], first["shots"], list(first["banned"])), ("src_01", 2, ["flat"]))
            self.assertTrue(2.0 <= first["banned"]["flat"] <= 2.0 + 2 * ingest.PAD, first["banned"])  # the last 2 s, padded
            self.assertEqual(first["marks"], [[0.9, 0.0, 0.1, 0.1]])
            self.assertEqual(first["face_seconds"], 5.0)
            self.assertNotIn("nc", first)
            self.assertEqual((second["nc"], second["licence"]), (True, "CC BY-NC 4.0"))
            self.assertEqual(found["summary"]["nc"], ["src_02"])
            self.assertEqual(found["summary"]["with_marks"], 2)
            self.assertEqual(set(framed), {"src_01", "src_02"})
            with self.assertRaises(Exception):
                visual.scan_sources(run, ["src_09"], ffmpeg=Path("ffmpeg"), framer=framer, facer=facer)


if __name__ == "__main__":
    unittest.main()
