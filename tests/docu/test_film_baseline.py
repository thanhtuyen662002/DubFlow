"""check_film against an already-checked baseline, and the film's own text (#1233, ADR-0075)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from engine.dubflow.docu import clean_tools, filmqa, mcp_tools, overlays, owntext, roughcut, visual
from engine.dubflow.docu.project import DocuError, spec_path, write_json
from engine.dubflow.mcp.server import TOOLS, Server

try:
    from test_docu import make_run
except ModuleNotFoundError:  # run from the repository root
    from tests.docu.test_docu import make_run

# Six 10 s slices over a 60 s narration: (source, start, end, at).
PIECES = [("src_01", 0.0, 10.0, 0.0), ("src_02", 0.0, 10.0, 10.0), ("src_01", 20.0, 30.0, 20.0),
          ("src_02", 20.0, 30.0, 30.0), ("src_01", 40.0, 50.0, 40.0), ("src_02", 40.0, 50.0, 50.0)]
GERMAN = ("Die Brücke ist das längste Bauwerk der Region und sie wird von den Ingenieuren mit einem neuen Verfahren "
          "gebaut, das auf dem Meer und unter dem Wasser für mehr Sicherheit sorgt. ")


def _plan(pieces=PIECES, duration: float = 60.0) -> dict:
    return {"script_sha256": "s", "duration": duration, "sources": [{"id": "src_01"}, {"id": "src_02"}],
            "scenes": [{"scene_id": f"sc_{n:03d}", "start": at, "end": at + end - start,
                        "slices": [{"source_id": source, "start": start, "end": end, "at": at}]}
                       for n, (source, start, end, at) in enumerate(pieces, 1)]}


def _insert(kind: str, frame: int, frames: int) -> dict:
    return {"kind": kind, "frame": frame, "frames": frames, "label": "", "lead": 0.2, "voice_seconds": frames / 30 - 0.6,
            "picture": {"source_id": "src_01", "start": 100.0, "end": 100.0 + frames / 30, "crop": [0.0, 0.0, 1.0]}}


def _keep(run: Path, name: str, plan: dict, inserts=(), *, language: str = "en", graphics: bool = True,
          saved_at: str = "2026-12-11T00:00:00+00:00") -> Path:
    """A kept render: renders/<name>.mp4 and its receipt (plan, options, CTA record)."""
    folder = run / clean_tools.RENDERS
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.mp4").write_bytes(b"film")
    record = None
    if inserts:
        from engine.dubflow.docu import cta
        record = {"schema_version": 1, "graphics": graphics, "language": language, "inserts": list(inserts),
                  "spans": [[kind, a, b] for kind, a, b in cta.film_spans(list(inserts))]}
    write_json(folder / f"{name}.json", {"schema_version": 1, "name": name, "saved_at": saved_at, "duration": None,
                                          "options": {**overlays.load_options(run), "graphics": graphics}, "plan": plan,
                                          "cta": record})
    return folder / f"{name}.mp4"


def _copy(run: Path, title: str) -> Path:
    """The German project: the English run copied to its own film folder (as make_de_project.py does)."""
    other = run.parent.parent / f"Phim tai lieu - {title}" / "run-000000000002"
    shutil.copytree(run, other, ignore=shutil.ignore_patterns(clean_tools.RENDERS, clean_tools.QA))
    return other


class CarryTests(unittest.TestCase):
    def test_findings_move_with_their_slice_and_drop_outside(self):
        # The other film's 0-20 s is this film's 0-20 s; its 26-46 s is this film's 20-40 s (a 6 s insert gone).
        segments = [[0.0, 20.0, 0.0], [26.0, 46.0, -6.0]]
        flashes = filmqa.carried([[5.0, 5.1], [22.0, 22.1], [40.0, 40.1]], segments)
        self.assertEqual(flashes, [[5.0, 5.1], [34.0, 34.1]])
        # A long finding is cut at the segments' edges, each part moved; dicts say inherited.
        bars = filmqa.carried([{"start": 15.0, "end": 30.0, "edges": {"top": 20}}], segments)
        self.assertEqual(bars, [{"start": 15.0, "end": 20.0, "edges": {"top": 20}, "inherited": True},
                                {"start": 20.0, "end": 24.0, "edges": {"top": 20}, "inherited": True}])
        reads = filmqa.carried([{"time": 30.5, "reads": []}], segments, mark=False)
        self.assertEqual(reads, [{"time": 24.5, "reads": []}])

    def test_a_report_is_carried_check_by_check(self):
        report = {"flashes": [[40.0, 40.1]], "steps": [[27.0, 28.0, 4]], "reads": [{"time": 1.5, "reads": []}],
                  "bars": [], "text": {"frames": 9, "intervals": [[30.0, 31.0, 2]]},
                  "blur": {"norm": 0.42, "frames": 9, "slices": [{"start": 26.0, "end": 36.0, "sharpness": 0.3}],
                           "intervals": []}, "continuity": {"splits": [1]}}
        found = filmqa.carried_report(report, [[0.0, 20.0, 0.0], [26.0, 46.0, -6.0]])
        self.assertEqual(found["flashes"], [[34.0, 34.1]])
        self.assertEqual(found["steps"], [[21.0, 22.0, 4]])
        self.assertEqual(found["text"], {"intervals": [[24.0, 25.0, 2]]})
        self.assertEqual(found["blur"]["norm"], 0.42)
        self.assertEqual(found["blur"]["slices"], [{"start": 20.0, "end": 30.0, "sharpness": 0.3, "inherited": True}])
        self.assertNotIn("continuity", found)


class FilmSliceTests(unittest.TestCase):
    def test_frames_move_past_the_inserts_exactly(self):
        # An insert at narration frame 600 (after the second slice) of 180 frames; the slices around it keep theirs.
        found = owntext.film_slices(_plan(), [_insert("mid", 600, 180)])
        self.assertEqual([(item["frame"], item["first"], item["frames"]) for item in found],
                         [(0, 0, 300), (300, 300, 300), (600, 780, 300), (900, 1080, 300), (1200, 1380, 300), (1500, 1680, 300)])
        self.assertEqual((found[2]["film_start"], found[2]["film_end"]), (26.0, 36.0))
        # Uneven slice starts: frames from the rounded starts, as the render counts them.
        plan = _plan([("src_01", 0.0, 1.01, 0.0), ("src_02", 0.0, 2.0, 1.017), ("src_01", 0.0, 3.0, 3.0)], duration=6.0)
        self.assertEqual([item["frames"] for item in owntext.film_slices(plan, [])], [31, 59, 90])


class OwnTextTests(unittest.TestCase):
    def test_a_card_box_holds_its_misread_words(self):
        table = owntext.styles(0)
        title = owntext.event_item(overlays.Event(10.6, 16.6, "CardTitle", "TOTAL CONCRETE", (1810, 70), overlays.CARD_SLIDE), table)
        value = owntext.event_item(overlays.Event(10.6, 16.6, "CardValue", "280 Million Cubic Feet", (1810, 124), overlays.CARD_SLIDE), table)
        self.assertEqual(title["kind"], "card")
        items = [title, value]
        # The OCR read the value as nonsense: still the card, while it is on screen.
        self.assertIs(owntext.at(12.0, [0.42, 0.13, 0.93, 0.23], items), value)
        self.assertIsNone(owntext.at(20.0, [0.42, 0.13, 0.93, 0.23], items))
        self.assertIsNone(owntext.at(12.0, [0.05, 0.70, 0.30, 0.78], items))
        third = owntext.event_item(overlays.Event(0.4, 5.4, "ThirdTitle", "Zheduo Mountain climb", (110, 908)), table)
        self.assertEqual(third["kind"], "lower_third")
        self.assertIs(owntext.at(2.0, [0.06, 0.79, 0.30, 0.84], [third]), third)
        # The accent bar is a drawing, not words.
        self.assertIsNone(owntext.event_item(overlays.Event(0.0, 5.0, "Accent", "{\\p1}m 0 0{\\p0}", (100, 100)), table))

    def test_a_reading_inside_the_films_own_words_is_intended(self):
        import numpy as np
        here = np.zeros((1080, 1920, 3), np.uint8)
        items = [{"start": 10.0, "end": 16.0, "kind": "card", "text": "TOTAL CONCRETE", "box": [0.7, 0.04, 1.0, 0.16]}]
        own = filmqa.reading(["NITTTTT", 0.8, (1440, 60, 1800, 150)], 12.0, here, [], [], items)
        self.assertEqual((own["kind"], own["own"]), ("intended", "card"))
        other = filmqa.reading(["NITTTTT", 0.8, (100, 700, 500, 780)], 12.0, here, [], [], items)
        self.assertEqual(other["kind"], "unsure")
        self.assertNotIn("own", other)

    def test_the_engines_english_words(self):
        self.assertEqual(owntext.english_words("DATA  //  OVERVIEW"), ["DATA", "OVERVIEW"])
        self.assertEqual(owntext.english_words("DATAOVERVIEW"), ["DATA", "OVERVIEW"])
        self.assertEqual(owntext.english_words("SATELLITE RECON // ESRI WORLD IMAGERY"), ["SATELLITE", "RECON"])
        self.assertEqual(owntext.english_words("OVERVlEW"), ["OVERVIEW"])
        self.assertEqual(owntext.english_words("SUBSCRIBE"), ["SUBSCRIBE"])
        for german in ("DATEN // ÜBERSICHT", "SATELLITENBILD // ESRI WORLD IMAGERY", "ZIEL ERFASST", "ABONNIEREN",
                       "Schreib's in die Kommentare", "Figuren", "Trend der Preise", "VEKTORKARTE // OFFLINE"):
            self.assertEqual(owntext.english_words(german), [], german)
        # A word German has too counts only beside another one.
        self.assertEqual(owntext.english_words("DATA // TREND"), ["DATA", "TREND"])

    def test_a_german_narration_makes_a_german_film(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            self.assertEqual(owntext.film_language(run), ("en", "spec"))
            write_json(run / "documentary_script.json", {"chapters": [{"scenes": [{"narration_text": GERMAN * 3}]}]})
            self.assertEqual(owntext.film_language(run), ("de", "narration"))
            self.assertEqual(owntext.film_language(run, "en"), ("en", "argument"))

    def test_english_text_groups_readings_and_leaves_the_receipts_spans_to_it(self):
        fixed = [{"where": "cta mid", "start": 20.0, "end": 26.0, "text": "SUBSCRIBE / SUBSCRIBED", "words": ["SUBSCRIBE"],
                  "from": "receipt"}]
        reads = [{"time": 21.5, "reads": [{"kind": "intended", "own": "cta", "text": "SUBSCRIBE"}]},
                 {"time": 40.5, "reads": [{"kind": "intended", "own": "step", "text": "STEP 2"},
                                          {"kind": "physical", "text": "TARGET LOCK"}]},
                 {"time": 41.5, "reads": [{"kind": "intended", "own": "step", "text": "STEP 2"}]}]
        slides = [{"time": 33.0, "where": "slide info_01 (bar)", "texts": ["DATA  //  OVERVIEW", "Tunnel length"]},
                  {"time": 50.0, "where": "map map_01 (map)", "texts": ["SATELLITENBILD  //  ESRI WORLD IMAGERY"]}]
        found = filmqa.english_text(reads, slides, owntext.english_words, fixed)
        self.assertEqual([(item["where"], item["words"]) for item in found],
                         [("cta mid", ["SUBSCRIBE"]), ("slide info_01 (bar)", ["DATA", "OVERVIEW"]), ("step", ["STEP"])])
        self.assertEqual(found[2]["times"], [40.5, 41.5])


class BaselineTests(unittest.TestCase):
    """clean_tools.check_film {baseline} end to end on two projects, the frame readers stubbed."""

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.english = make_run(Path(self.temp.name))
        write_json(self.english / visual.PLAN, _plan())
        self.windows: list = []
        self.durations: dict[str, int] = {}

    def tearDown(self):
        self.temp.cleanup()

    def check(self, run: Path, cuts=(), duration: float = 60.0, **options):
        def scene_cuts(_ffmpeg, _film, threshold=filmqa.CUT_THRESHOLD, windows=None):
            self.windows.append(windows)
            return list(cuts)

        with mock.patch.object(clean_tools, "probe_duration_ms", return_value=round(duration * 1000)), \
                mock.patch.object(filmqa, "scene_cuts", side_effect=scene_cuts), \
                mock.patch.object(filmqa.sheets, "build", return_value=[]):
            return clean_tools.check_film(run, checks=options.pop("checks", ["flashes", "continuity"]), ffmpeg=Path("ffmpeg"),
                                          ffprobe=Path("ffprobe"), readers=options.pop("readers", None), **options)

    def english_checked(self) -> None:
        """The English final render: a mid CTA after the second slice (6 s), checked in full."""
        _keep(self.english, "final", _plan(), [_insert("mid", 600, 180)])
        # Flashes in the first slice, in the third (26-36 s in this film), in the sixth (56-66 s).
        result = self.check(self.english, cuts=[5.0, 5.1, 30.0, 30.1, 60.0, 60.1], duration=66.0, render="final")
        self.assertEqual(result["flashes"], [[5.0, 5.1], [30.0, 30.1], [60.0, 60.1]])

    def test_a_german_version_rechecks_only_what_differs(self):
        self.english_checked()
        german = _copy(self.english, "Brücke")
        plan = _plan()
        # The German film replaced the last slice's footage; its CTA sits after the fourth slice (5 s).
        plan["scenes"][5]["slices"][0].update(start=70.0, end=80.0)
        write_json(german / visual.PLAN, plan)
        _keep(german, "final", plan, [_insert("mid", 1200, 150)])
        result = self.check(german, cuts=[44.9, 45.0], duration=65.0, render="final",
                            baseline={"project": str(self.english), "render": "final"})
        self.assertEqual(result["mode"], "baseline", result.get("full_because"))
        done = result["baseline"]
        self.assertEqual((done["project"], done["render"]), (str(self.english), "final"))
        self.assertEqual(done["slices"], [{"scene_id": "sc_006", "index": 0, "at": 55.0, "until": 65.0, "why": "picture"}])
        # Read again: the joint the two films join differently (20 s), the CTA (40-45 s) and the replaced slice
        # (55-65 s); the fifth slice (45-55 s) is the English one, 1 s earlier.
        self.assertEqual(self.windows[-1], [[19.0, 21.0], [39.0, 46.0], [54.0, 65.0]])
        self.assertEqual(done["checked"], [[19.5, 20.5], [39.5, 45.5], [54.5, 65.0]])
        # The English flashes stand at this film's times: 30 s was 6 s after the English CTA; 60 s is in the new slice.
        self.assertEqual(result["flashes"], [[5.0, 5.1], [24.0, 24.1], [44.9, 45.0]])
        self.assertEqual(done["inherited"]["spans"], [[0.0, 19.5], [20.5, 39.5], [45.5, 54.5]])
        report = json.loads(Path(result["report"]).read_text(encoding="utf-8"))
        self.assertEqual(report["partial"]["baseline"]["render"], "final")
        # The merged report is this project's basis: only_changed compares with it.
        again = self.check(german, cuts=[], duration=65.0, render="final", only_changed=True)
        self.assertEqual((again["mode"], self.windows[-1]), ("partial", []))
        self.assertEqual(again["flashes"], [[5.0, 5.1], [24.0, 24.1], [44.9, 45.0]])

    def test_told_nothing_the_final_render_is_compared_with_the_checked_qa_render(self):
        _keep(self.english, "qa", _plan(), graphics=False)
        self.check(self.english, cuts=[45.0, 45.1], render="qa")
        _keep(self.english, "final", _plan(), [_insert("mid", 900, 180)])
        result = self.check(self.english, cuts=[], duration=66.0, render="final")
        self.assertEqual((result["mode"], result["baseline"]["render"]), ("baseline", "qa"), result.get("full_because"))
        self.assertEqual((self.windows[-1], result["flashes"]), ([[29.0, 37.0]], [[51.0, 51.1]]))
        # The next one builds on this check in turn.
        again = self.check(self.english, cuts=[], duration=66.0, render="final")
        self.assertEqual((again["mode"], again["flashes"]), ("partial", [[51.0, 51.1]]))

    def test_the_final_render_against_its_checked_qa_render(self):
        # qa: graphics off and no CTA, checked in full; final: a mid CTA after the third slice.
        _keep(self.english, "qa", _plan(), graphics=False)
        self.check(self.english, cuts=[45.0, 45.1], render="qa")
        _keep(self.english, "final", _plan(), [_insert("mid", 900, 180)])
        result = self.check(self.english, cuts=[], duration=66.0, render="final", baseline={"render": "qa"})
        self.assertEqual(result["mode"], "baseline", result.get("full_because"))
        self.assertEqual(result["baseline"]["changed_slices"], 0)
        self.assertEqual(self.windows[-1], [[29.0, 37.0]])
        self.assertEqual(result["flashes"], [[51.0, 51.1]])

    def test_words_over_the_same_picture_are_read_by_the_text_checks_only(self):
        script = {"project_title": "T", "chapters": [{"chapter_type": "PROBLEM", "scenes": [
            {"scene_id": f"sc_{n:03d}", "narration_text": "x",
             "on_screen_graphic": {"type": "METRIC_CALLOUT", "title": "GATE GAP", "value": "0.002 in"} if n == 4 else None}
            for n in range(1, 7)]}]}
        write_json(self.english / "documentary_script.json", script)
        timeline = {"scenes": [{"scene_id": f"sc_{n:03d}", "start": 10.0 * (n - 1), "end": 10.0 * n} for n in range(1, 7)],
                    "chapters": []}
        write_json(self.english / "master_audio_timeline.json", timeline)
        plan = {**_plan(), "timeline_sha256": hashlib.sha256((self.english / "master_audio_timeline.json").read_bytes()).hexdigest()}
        write_json(self.english / visual.PLAN, plan)
        _keep(self.english, "qa", plan, graphics=False)
        windows: dict[str, list] = {}

        def stubbed(run: Path, **options):
            def text(_ffmpeg, _film, _detector, _skip, _cancelled, windows=None):
                return 1, []
            with mock.patch.object(filmqa, "every_frame_text", side_effect=text) as every, \
                    mock.patch.object(filmqa, "read_text", return_value=[]) as read, \
                    mock.patch.object(filmqa, "black_bars", return_value=[]) as bars:
                found = self.check(run, checks=["flashes", "text", "read", "bars"], readers=mock.Mock(), **options)
            windows.update(text=every.call_args.kwargs["windows"], bars=bars.call_args.kwargs["windows"],
                           times=read.call_args.args[2])
            return found

        stubbed(self.english, render="qa")
        _keep(self.english, "final", plan)
        result = stubbed(self.english, render="final", baseline={"render": "qa"})
        self.assertEqual(result["mode"], "baseline", result.get("full_because"))
        # The card is drawn 30.6-36.6 s over the same footage: text checks read it, the picture checks do not.
        self.assertEqual(windows["text"], [[29.6, 37.6]])
        self.assertEqual(windows["bars"], [])
        self.assertTrue(windows["times"] and all(30.1 <= t < 37.1 for t in windows["times"]), windows["times"])
        self.assertEqual(result["baseline"]["picture_seconds"], 0)

    def test_a_baseline_that_cannot_be_used_falls_back_to_the_whole_film(self):
        # No check of it yet.
        _keep(self.english, "qa", _plan(), graphics=False)
        _keep(self.english, "final", _plan(), [_insert("mid", 600, 180)])
        result = self.check(self.english, duration=66.0, render="final", baseline={"render": "qa"})
        self.assertEqual(result["mode"], "full")
        self.assertTrue(result["full_because"].startswith("bản dựng nền qa chưa được kiểm tra"), result["full_because"])
        self.assertEqual(self.windows[-1], None)
        # No receipt.
        result = self.check(self.english, duration=66.0, render="final", baseline={"render": "gone"})
        self.assertEqual(result["full_because"], clean_tools.BASELINE_BECAUSE["receipt"].format(render="gone"))
        # Checked, but the slice count differs.
        self.check(self.english, render="qa")
        plan = _plan(PIECES[:5], duration=50.0)
        _keep(self.english, "final", plan, [_insert("mid", 600, 180)])
        result = self.check(self.english, duration=56.0, render="final", baseline={"render": "qa"})
        self.assertEqual(result["full_because"], clean_tools.BASELINE_BECAUSE["count"].format(mine=5, theirs=6))
        # Saved again after its check.
        _keep(self.english, "final", _plan(), [_insert("mid", 600, 180)])
        _keep(self.english, "qa", _plan(), graphics=False, saved_at="2999-01-01T00:00:00+00:00")
        result = self.check(self.english, duration=66.0, render="final", baseline={"render": "qa"})
        self.assertEqual(result["full_because"], clean_tools.BASELINE_BECAUSE["stale"].format(render="qa"))
        # Its check saw another plan than its receipt now has.
        other = _plan()
        other["scenes"][0]["slices"][0]["start"] = 90.0
        _keep(self.english, "qa", other, graphics=False)
        result = self.check(self.english, duration=66.0, render="final", baseline={"render": "qa"})
        self.assertEqual(result["full_because"], clean_tools.BASELINE_BECAUSE["seen"])
        # The film's own render is no baseline.
        with self.assertRaises(DocuError):
            self.check(self.english, duration=66.0, render="final", baseline={"render": "final"})
        with self.assertRaises(DocuError):
            self.check(self.english, duration=66.0, render="final", baseline={"film": "qa"})

    def test_a_german_film_reports_the_engines_english_words(self):
        write_json(self.english / "documentary_script.json", {"chapters": [{"scenes": [{"narration_text": GERMAN * 3}]}]})
        plan = _plan()
        plan["scenes"][2]["slices"][0] = {"kind": "infographic", "ref": "info_01", "at": 20.0, "duration": 10.0,
                                          "start": 0.0, "end": 10.0}
        plan["graphics"] = {"info_01": {"kind": "bar", "title": "Tunnel", "value": "24 km"}}
        write_json(self.english / visual.PLAN, plan)
        _keep(self.english, "final", plan, [_insert("mid", 900, 180)])
        readers = mock.Mock()
        readers.read.return_value = [["DATA  //  OVERVIEW", 0.9, (120, 44, 400, 70)]]
        with mock.patch.object(filmqa, "frame_at", return_value=object()) as frame, \
                mock.patch.object(filmqa, "every_frame_text", return_value=(1, [])), \
                mock.patch.object(filmqa, "read_text", return_value=[]):
            result = self.check(self.english, duration=66.0, render="final", checks=["read", "text"], readers=readers)
        self.assertEqual(result["language"], {"film": "de", "from": "narration"})
        self.assertEqual(frame.call_args.args[2], 26.0)
        self.assertEqual([(item["where"], item["words"]) for item in result["english_text"]],
                         [("slide info_01 (bar)", ["DATA", "OVERVIEW"]), ("cta mid", ["SUBSCRIBE", "SUBSCRIBED"])])
        self.assertEqual(result["summary"]["english_text"], 2)
        self.assertFalse(result["summary"]["clean"])
        # An English film is not asked.
        with mock.patch.object(filmqa, "frame_at", return_value=object()), \
                mock.patch.object(filmqa, "every_frame_text", return_value=(1, [])), \
                mock.patch.object(filmqa, "read_text", return_value=[]):
            english = self.check(self.english, duration=66.0, render="final", checks=["read"], readers=readers, language="en")
        self.assertNotIn("english_text", english)
        self.assertEqual(english["language"], {"film": "en", "from": "argument"})


class McpTests(unittest.TestCase):
    def test_the_tool_takes_a_baseline_and_a_language(self):
        schema = next(tool for tool in TOOLS if tool["name"] == "check_film")
        properties = schema["inputSchema"]["properties"]
        self.assertEqual(set(properties["baseline"]["properties"]), {"project", "render"})
        self.assertEqual(properties["language"]["enum"], ["en", "de"])
        self.assertIn("baseline: {project, render}", schema["description"])
        self.assertIn("english_text", schema["description"])

    def test_a_baseline_project_outside_the_chosen_roots_is_refused(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            run = make_run(base / "home")
            outside = make_run(base / "elsewhere")
            write_json(run / visual.PLAN, _plan())
            (run / roughcut.VIDEO).write_bytes(b"film")
            server = Server(mcp_tools.Install(base, Path("ffmpeg"), Path("ffprobe"), base), roots=lambda: [run.parent.parent],
                            activity=False)
            with mock.patch.object(Server, "_readers", return_value=None):
                reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                    "name": "check_film", "arguments": {"project": str(run), "baseline": {"project": str(outside)}}}})
            self.assertTrue(reply["result"]["isError"])
            self.assertIn("ngoài thư mục DubFlow Output", reply["result"]["content"][0]["text"])
            self.assertTrue(spec_path(outside).is_file())


if __name__ == "__main__":
    unittest.main()
