"""The picture under a CTA insert keeps the clean film's rules like any slice (#1243): never a talking head or an
interview, a banned stretch, a mark or text read there; it goes on from the shot before it more often; check_film
judges what each placed insert shows.

The fixtures follow the 1.2.32 ITER film, whose end CTA showed a seated interview (its src_32 133.25-140.65 s): the
last slice is a reused alt-crop revisit whose shot ends too soon to go on, and the chapter's nearest source has a
clean window that is one long interview."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from engine.dubflow.docu import clean_tools, cta, filmqa, overlays, visual
from engine.dubflow.docu.project import DocuError, context_path, write_json

try:
    from test_docu import make_run
except ModuleNotFoundError:  # run from the repository root
    from tests.docu.test_docu import make_run

CROP = [0.08, 0.0, 0.8333]
REVISIT_CROP = [0.02, 0.31, 0.6849]
# One sample a second of a face 0.4 of the frame high, in the middle: a seated interview.
INTERVIEW = [(float(t), 0.4) for t in range(130, 151)]


def _timeline() -> dict:
    """sc_001 (PROBLEM, 0-10 s) and sc_002 (RESOLUTION, 10-20 s), one sentence each."""
    return {"duration": 20.0, "producer": "kokoro:abc", "voice_id": "am_michael", "speed": 1.0,
            "chapters": [{"chapter_type": "PROBLEM", "start": 0.0, "end": 9.6, "slot_end": 10.0},
                         {"chapter_type": "RESOLUTION", "start": 10.0, "end": 19.6, "slot_end": 20.0}],
            "scenes": [{"scene_id": "sc_001", "chapter_type": "PROBLEM", "start": 0.3, "end": 9.6,
                        "sentences": [{"text": "Line one.", "start": 0.3, "end": 9.6}]},
                       {"scene_id": "sc_002", "chapter_type": "RESOLUTION", "start": 10.3, "end": 19.6,
                        "sentences": [{"text": "Line two.", "start": 10.3, "end": 19.6}]}]}


def _plan() -> dict:
    """The clean framing. The resolution ends on src_03, a repeat of a shot that ends 0.45 s after it; before it src_01
    (the interview source, nearest the end) and src_02 (machines)."""
    return {"duration": 20.0, "cinematic_framing_preset": "clean",
            "sources": [{"id": f"src_0{n}", "duration": 400.0} for n in range(1, 6)],
            "scenes": [{"scene_id": "sc_001", "start": 0.0, "end": 10.0,
                        "slices": [{"source_id": "src_02", "start": 0.0, "end": 10.0, "at": 0.0, "crop": CROP}]},
                       {"scene_id": "sc_002", "start": 10.0, "end": 20.0,
                        "slices": [{"source_id": "src_02", "start": 50.0, "end": 54.0, "at": 10.0, "crop": CROP},
                                   {"source_id": "src_01", "start": 100.0, "end": 104.0, "at": 14.0, "crop": CROP},
                                   {"source_id": "src_03", "start": 166.75, "end": 168.75, "at": 18.0, "duration": 2.0,
                                    "reused": True, "variation": "alt_crop", "flags": ["revisit"], "crop": REVISIT_CROP}]}]}


def _source(run: Path, source_id: str, *, windows=(), cuts=(), faces=None) -> None:
    """A source's cached scans: its clean windows, its shot cuts and (``faces``: [(t, height)]) its face scan."""
    folder = context_path(run, source_id).parent
    folder.mkdir(parents=True, exist_ok=True)
    write_json(folder / visual.CLEAN_WINDOWS, {"schema_version": 1, "windows": [list(item) for item in windows]})
    write_json(folder / "shots.json", {"cuts": list(cuts)})
    if faces is not None:
        write_json(folder / visual.FACE_SCAN, {"schema_version": 1, "identity": {}, "analysed": [1920, 1080], "frames": 400,
                                               "samples": [[t, 1, height, 0.95, 0.5] for t, height in faces]})


def _insert(kind: str = "end", frame: int = 600, chapter: str = "RESOLUTION") -> cta.Insert:
    return cta.Insert(kind, "sc_002", frame, 114, "Subscribe.", "", 1.0, cta.LEAD, "sau cảnh cuối", chapter)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.run = make_run(Path(self.temp.name))
        # src_01: an interview fills its long clean window (the ITER src_32 at 130-151 s); src_02: machines, nobody;
        # src_03: the revisit's shot ends at 169.2 s.
        _source(self.run, "src_01", windows=[[130.31, 132.0, 1.2, *CROP], [133.25, 150.5, 1.2, *CROP]], faces=INTERVIEW)
        _source(self.run, "src_02", windows=[[20.0, 40.0, 1.25, *CROP]], cuts=[15.0, 45.0], faces=[])
        _source(self.run, "src_03", windows=[[166.75, 168.5, 1.46, *REVISIT_CROP]], cuts=[163.13, 169.202], faces=[])

    def tearDown(self):
        self.temp.cleanup()

    def pick(self, plan: dict, insert: cta.Insert | None = None, **changes) -> dict:
        footage = cta.footage_of(self.run, plan)
        for key, value in changes.items():
            setattr(footage, key, value)
        return cta.pick_picture(plan, insert or _insert(), footage, _timeline())


class InterviewTests(Fixture):
    def test_the_iter_end_cta_never_gets_the_interview(self):
        plan = _plan()
        footage = cta.footage_of(self.run, plan)
        # What 1.2.32 picked: the chapter's nearest source, its least zoomed clean window. A talking head.
        self.assertEqual(footage.faults("src_01", 133.25, 137.05, CROP), ["face", "presenter"])
        picture = cta.pick_picture(plan, _insert(), footage, _timeline())
        self.assertEqual((picture["tier"], picture["source_id"], picture["start"], picture["end"]), ("chapter", "src_02", 20.0, 23.8))
        self.assertEqual(picture["crop"], CROP)
        self.assertEqual(footage.faults("src_02", 20.0, 23.8, CROP), [])
        # Without the rules (the old picker's view of the same windows) it is the interview.
        blind = cta.Footage(footage.windows, footage.cuts, footage.durations, clean=True)
        self.assertEqual(cta.pick_picture(plan, _insert(), blind, _timeline())["source_id"], "src_01")

    def test_the_search_goes_on_past_the_interview_in_the_same_window(self):
        _source(self.run, "src_01", windows=[[128.0, 175.0, 1.2, *CROP]], faces=INTERVIEW)
        picture = self.pick(_plan())
        # Faces in view 129-151 s (one sample a second, 1 s either side), the presenter 129.5-150.5 s.
        self.assertEqual((picture["tier"], picture["source_id"], picture["start"]), ("chapter", "src_01", 151.0))

    def test_a_face_outside_the_crop_or_too_small_in_it_is_no_person(self):
        # The face sits at the frame's right edge (x 0.95), outside the crop [0.08, 0.91]; then small (0.05 high).
        folder = context_path(self.run, "src_01").parent
        write_json(folder / visual.FACE_SCAN, {"schema_version": 1, "identity": {}, "analysed": [1920, 1080], "frames": 400,
                                               "samples": [[float(t), 1, 0.08, 0.95, 0.95] for t in range(130, 151)]})
        self.assertEqual(self.pick(_plan())["source_id"], "src_01")
        write_json(folder / visual.FACE_SCAN, {"schema_version": 1, "identity": {}, "analysed": [1920, 1080], "frames": 400,
                                               "samples": [[float(t), 3, 0.05, 0.95, 0.5] for t in range(130, 151)]})
        self.assertEqual(self.pick(_plan())["source_id"], "src_01")

    def test_hand_marked_people_count_without_a_face_scan_and_replace_it(self):
        (context_path(self.run, "src_01").parent / visual.FACE_SCAN).unlink()
        self.assertEqual(self.pick(_plan())["source_id"], "src_01")  # nobody scanned or marked a face there
        visual.set_subject(self.run, "src_01", people=[[125.0, 160.0]])
        self.assertEqual(self.pick(_plan())["source_id"], "src_02")
        # Marks replace the scan: an empty list says the source shows nobody (the scan is not used).
        _source(self.run, "src_01", windows=[[130.31, 132.0, 1.2, *CROP], [133.25, 150.5, 1.2, *CROP]], faces=INTERVIEW)
        visual.set_subject(self.run, "src_01", people=[])
        footage = cta.footage_of(self.run, _plan())
        self.assertEqual(footage.faults("src_01", 133.25, 137.05, CROP), ["face"])  # the face in view still counts

    def test_the_plans_own_presenters_and_faces_count_when_no_scan_is_left(self):
        (context_path(self.run, "src_01").parent / visual.FACE_SCAN).unlink()
        plan = _plan()
        plan["sources"][0].update(people=[[129.5, 150.5]], ingest={"faces": [[129.0, 151.0]]})
        self.assertEqual(self.pick(plan)["source_id"], "src_02")

    def test_banned_stretches_blocks_and_cuts_are_skipped_too(self):
        plan = _plan()
        # A flash at the window's start and text a check read just after it; a shot cut where the span would end.
        plan["sources"][1]["ingest"] = {"banned": [[20.0, 21.0, "flash"]]}
        visual.save_blocks(self.run, {"src_02": [[21.0, 23.0]]})
        _source(self.run, "src_02", windows=[[20.0, 40.0, 1.25, *CROP]], cuts=[26.0], faces=[])
        picture = self.pick(plan)
        self.assertEqual((picture["source_id"], picture["start"]), ("src_02", round(26.0 + 0.12, 3)))
        footage = cta.footage_of(self.run, plan)
        self.assertEqual(footage.faults("src_02", 20.5, 24.3, CROP), ["banned:flash", "blocked"])
        self.assertEqual(footage.faults("src_02", 23.0, 26.8, CROP), ["crossed"])

    def test_a_scanned_source_comes_before_one_never_scanned(self):
        plan = _plan()
        # Both windows as little zoomed; src_04 (no face scan) is nearer the insert than src_05 (scanned, nobody).
        plan["scenes"][1]["slices"][1:1] = [{"source_id": "src_05", "start": 0.0, "end": 1.0, "at": 12.0, "crop": CROP},
                                            {"source_id": "src_04", "start": 0.0, "end": 1.0, "at": 13.0, "crop": CROP}]
        _source(self.run, "src_04", windows=[[20.0, 40.0, 1.0, *CROP]])
        _source(self.run, "src_05", windows=[[20.0, 40.0, 1.0, *CROP]], faces=[])
        self.assertEqual(self.pick(plan)["source_id"], "src_05")

    def test_the_repeat_skips_footage_of_an_interview(self):
        plan = _plan()
        # No clean window left anywhere; the farthest footage (src_02 at 0 s) is turned into an interview.
        for source_id in ("src_01", "src_02", "src_03"):
            (context_path(self.run, source_id).parent / visual.CLEAN_WINDOWS).unlink()
        _source(self.run, "src_02", faces=[(float(t), 0.4) for t in range(0, 12)])
        picture = self.pick(plan)
        self.assertEqual((picture["tier"], picture["source_id"]), ("repeat", "src_02"))
        self.assertGreaterEqual(picture["start"], 50.0)  # the src_02 slice at 10 s, past the face (0-12 s)
        _source(self.run, "src_02", faces=[(float(t), 0.4) for t in range(0, 60)])
        picture = self.pick(plan)
        self.assertEqual((picture["tier"], picture["source_id"], picture["start"]), ("repeat", "src_01", 100.0))

    def test_the_shot_beside_comes_back_only_as_a_plain_last_repeat(self):
        plan = _plan()
        for source_id in ("src_01", "src_02", "src_03"):
            (context_path(self.run, source_id).parent / visual.CLEAN_WINDOWS).unlink()
        # Everything else is an interview; the last slice's own shot (no window left to go on in) is clean.
        _source(self.run, "src_01", faces=[(float(t), 0.4) for t in range(90, 120)])
        _source(self.run, "src_02", faces=[(float(t), 0.4) for t in range(0, 60)])
        _source(self.run, "src_03", faces=[])
        insert = _insert()
        picture = self.pick(plan, insert)
        self.assertEqual((picture["tier"], picture["source_id"], picture["start"]), ("repeat", "src_03", 166.75))
        self.assertEqual(insert.warnings, [])

    def test_a_rescue_breaks_a_rule_said_aloud_never_a_person(self):
        plan = _plan()
        for source_id in ("src_01", "src_02", "src_03"):
            (context_path(self.run, source_id).parent / visual.CLEAN_WINDOWS).unlink()
        # Every slice's footage has a transition in it; src_02 at 0 s (the farthest) is an interview.
        plan["sources"][0]["ingest"] = {"banned": [[0.0, 300.0, "transition"]]}
        plan["sources"][1]["ingest"] = {"banned": [[0.0, 300.0, "transition"]]}
        plan["sources"][2]["ingest"] = {"banned": [[0.0, 300.0, "transition"]]}
        _source(self.run, "src_02", faces=[(float(t), 0.4) for t in range(0, 60)])
        insert = _insert()
        picture = self.pick(plan, insert)
        self.assertEqual((picture["tier"], picture["source_id"], picture["risks"]), ("rescue", "src_01", ["banned:transition"]))
        self.assertEqual(picture["zoom"], list(cta.REPEAT_PULL))
        self.assertTrue(any("src_01" in warning for warning in insert.warnings))
        # Only people left: refused, never a talking head.
        _source(self.run, "src_01", faces=[(float(t), 0.4) for t in range(90, 120)])
        _source(self.run, "src_03", faces=[(float(t), 0.4) for t in range(160, 175)])
        with self.assertRaises(DocuError) as caught:
            self.pick(plan)
        self.assertIn("người", caught.exception.message)

    def test_going_on_into_a_talking_head_falls_through(self):
        plan = _plan()
        # The last slice is fresh footage whose shot goes on long enough, but someone walks up to the camera.
        plan["scenes"][1]["slices"][2].update(reused=False, variation=None, flags=[], start=60.0, end=62.0)
        _source(self.run, "src_03", windows=[[55.0, 90.0, 1.2, *REVISIT_CROP]], faces=[(float(t), 0.6) for t in range(64, 70)])
        picture = self.pick(plan)
        # Nor back into that shot's clean window (a jump cut): the machines of src_02.
        self.assertEqual((picture["tier"], picture["source_id"]), ("chapter", "src_02"))
        _source(self.run, "src_03", windows=[[55.0, 90.0, 1.2, *REVISIT_CROP]], faces=[])
        self.assertEqual(self.pick(plan)["tier"], "continue")


class ContinueTests(Fixture):
    def test_a_repeat_drawn_through_its_crop_goes_on(self):
        # The ITER end: a reused alt-crop revisit, here with footage left in its shot.
        plan = _plan()
        _source(self.run, "src_03", windows=[[160.0, 180.0, 1.46, *REVISIT_CROP]], cuts=[163.13, 179.0], faces=[])
        picture = self.pick(plan)
        self.assertEqual((picture["tier"], picture["source_id"], picture["start"], picture["end"]), ("continue", "src_03", 168.75, 172.55))
        self.assertEqual(picture["crop"], REVISIT_CROP)
        # Outside the clean framing a repeat without its own crop is drawn with an alternate crop: not continued.
        plan["cinematic_framing_preset"] = "letterbox_235"
        plan["scenes"][1]["slices"][2]["crop"] = None
        self.assertNotEqual(self.pick(plan)["tier"], "continue")
        # With a crop it is drawn like any slice: continued.
        plan["scenes"][1]["slices"][2]["crop"] = REVISIT_CROP
        self.assertEqual(self.pick(plan)["tier"], "continue")
        # Its own motion or pace still stops it.
        plan["scenes"][1]["slices"][2]["motion"] = {"preset": "zoom_in", "amount": 0.12}
        self.assertNotEqual(self.pick(plan)["tier"], "continue")

    def test_the_continuation_may_lie_in_another_window_that_holds_the_crop(self):
        plan = _plan()
        plan["scenes"][1]["slices"][2].update(reused=False, start=60.0, end=62.0)  # a hand pick before any window
        _source(self.run, "src_03", windows=[[61.5, 90.0, 1.3, 0.0, 0.25, 0.75]], faces=[])
        self.assertEqual(self.pick(plan)["tier"], "continue")
        # A window whose crop leaves out part of the slice's: the text it avoids may be in the slice's crop.
        _source(self.run, "src_03", windows=[[61.5, 90.0, 1.3, 0.1, 0.25, 0.75]], faces=[])
        self.assertNotEqual(self.pick(plan)["tier"], "continue")
        # The footage after the slice shown elsewhere: not continued.
        _source(self.run, "src_03", windows=[[61.5, 90.0, 1.3, 0.0, 0.25, 0.75]], faces=[])
        plan["scenes"][0]["slices"].append({"source_id": "src_03", "start": 64.0, "end": 66.0, "at": 8.0, "crop": REVISIT_CROP})
        plan["scenes"][0]["slices"][0]["end"] = 8.0
        self.assertNotEqual(self.pick(plan)["tier"], "continue")

    def test_a_lead_in_keeps_the_rules(self):
        plan = _plan()
        # A mid insert before sc_002: the first slice of sc_002 (src_02 50-54 s) starts earlier, unless that is a face.
        plan["scenes"][0]["slices"][0].update(start=0.0, end=10.0)
        _source(self.run, "src_02", windows=[[20.0, 60.0, 1.25, *CROP]], cuts=[9.9], faces=[])
        mid = _insert("mid", 300, "PROBLEM")
        self.assertEqual(self.pick(plan, mid)["tier"], "lead_in")
        _source(self.run, "src_02", windows=[[20.0, 60.0, 1.25, *CROP]], cuts=[9.9], faces=[(float(t), 0.4) for t in range(46, 49)])
        self.assertNotEqual(self.pick(plan, _insert("mid", 300, "PROBLEM"))["tier"], "lead_in")


class CheckFilmTests(Fixture):
    def _keep(self, plan: dict, picture: dict) -> Path:
        """A kept render with an end CTA showing ``picture``."""
        item = {"kind": "end", "after_scene": "sc_002", "frame": 600, "frames": 114, "label": "", "lead": 0.2,
                "voice_seconds": 3.0, "picture": picture}
        folder = self.run / clean_tools.RENDERS
        folder.mkdir(exist_ok=True)
        (folder / "final.mp4").write_bytes(b"film")
        record = {"schema_version": 1, "graphics": True, "language": "en", "inserts": [item],
                  "spans": [[kind, a, b] for kind, a, b in cta.film_spans([item])]}
        write_json(folder / "final.json", {"schema_version": 1, "name": "final", "saved_at": "2026-12-11T00:00:00+00:00",
                                           "duration": None, "options": {**overlays.load_options(self.run), "graphics": True},
                                           "plan": plan, "cta": record})
        return folder / "final.mp4"

    def check(self) -> dict:
        with mock.patch.object(clean_tools, "probe_duration_ms", return_value=23_800), \
                mock.patch.object(filmqa, "scene_cuts", return_value=[]), \
                mock.patch.object(filmqa.sheets, "build", return_value=[]):
            return clean_tools.check_film(self.run, render="final", checks=["flashes", "continuity"], ffmpeg=Path("ffmpeg"),
                                          ffprobe=Path("ffprobe"), readers=None)

    def test_a_talking_head_under_a_cta_is_a_finding(self):
        plan = _plan()
        write_json(self.run / visual.PLAN, plan)
        self._keep(plan, {"tier": "chapter", "source_id": "src_01", "start": 133.25, "end": 137.05, "crop": CROP})
        result = self.check()
        self.assertEqual(result["cta_pictures"], [{"kind": "end", "film_start": 20.0, "film_end": 23.8, "tier": "chapter",
                                                   "source_id": "src_01", "start": 133.25, "end": 137.05,
                                                   "reasons": ["face", "presenter"]}])
        self.assertEqual(result["summary"]["cta_pictures"], 1)
        self.assertFalse(result["summary"]["clean"])
        self.assertIn("cta_pictures", result["note"])

    def test_a_clean_cta_picture_passes(self):
        plan = _plan()
        write_json(self.run / visual.PLAN, plan)
        self._keep(plan, {"tier": "chapter", "source_id": "src_02", "start": 20.0, "end": 23.8, "crop": CROP})
        result = self.check()
        self.assertEqual(result["cta_pictures"][0]["reasons"], [])
        self.assertNotIn("cta_pictures", result["summary"])
        self.assertTrue(result["summary"]["clean"], result["summary"])

    def test_picture_checks_judge_every_placed_insert(self):
        plan = _plan()
        inserts = [{"kind": "mid", "frame": 300, "frames": 90, "picture": {"source_id": "src_02", "start": 20.0, "end": 23.0,
                                                                           "crop": None, "tier": "film"}},
                   {"kind": "end", "frame": 600, "frames": 114, "picture": {}}]
        found = cta.picture_checks(self.run, plan, inserts)
        # Shown whole in the clean framing (no crop): the rule any slice keeps. The empty picture is not judged.
        self.assertEqual([(item["kind"], item["reasons"]) for item in found], [("mid", ["no_crop"])])
        self.assertEqual(cta.picture_checks(self.run, plan, []), [])


if __name__ == "__main__":
    unittest.main()
