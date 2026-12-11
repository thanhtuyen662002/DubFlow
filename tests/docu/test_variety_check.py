"""check_film's variety check (#1259): aerial runs, bare spec sentences, look-alike repeats, bare pauses, insets, fog
and the aerial share, from the plan, the narration and the tagged shot sizes and marks."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest import mock
import wave

from engine.dubflow.docu import clean_tools, filmqa, matcher, roughcut, variety, visual
from engine.dubflow.docu.project import DocuError, work_dir, write_json
from engine.dubflow.mcp.server import TOOLS

try:
    from test_docu import make_run
except ModuleNotFoundError:  # run from the repository root
    from tests.docu.test_docu import make_run

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")
SPEC = "The dam is 289 m high and holds 39 billion cubic metres."
SIZES = {"src_01": [[0.0, 200.0, "aerial"]], "src_02": [[0.0, 200.0, "aerial_water"]], "src_03": [[0.0, 200.0, "close"]],
         "src_05": [[0.0, 200.0, "ground_wide"]]}


def plan(*pieces: tuple) -> dict:
    """One scene per slice: (source or kind, start, end, at[, duration])."""
    scenes = []
    for number, (what, start, end, at, *rest) in enumerate(pieces, 1):
        piece = {"start": start, "end": end, "at": at, "duration": rest[0] if rest else end - start}
        if what in ("map", "infographic"):
            piece.update(kind=what, ref=f"g{number}")
        else:
            piece["source_id"] = what
        scenes.append({"scene_id": f"sc_{number:03d}", "slices": [piece]})
    return {"duration": max((p[3] + (p[4] if len(p) > 4 else p[2] - p[1]) for p in pieces), default=0.0),
            "sources": [{"id": f"src_{n:02d}"} for n in range(1, 6)], "scenes": scenes}


def timeline(*sentences: tuple, chapters: dict | None = None) -> dict:
    """One scene per sentence: (start, end, text); ``chapters`` {scene_id: chapter_type}."""
    return {"scenes": [{"scene_id": f"sc_{n:03d}", "chapter_type": (chapters or {}).get(f"sc_{n:03d}", "PROBLEM"),
                        "sentences": [{"text": text, "start": start, "end": end}]}
                       for n, (start, end, text) in enumerate(sentences, 1)]}


def analyse(film: dict, *, sizes=SIZES, marks=None, layouts=None, story=None, drawn=None, cues=None) -> dict:
    return variety.analyse(film, sizes=sizes, marks=marks or {}, layouts=layouts or {}, cuts={}, timeline=story,
                           drawn=drawn, cues=cues)


class Alike:
    """A colour layout where every picture looks like every other."""

    def alike(self, _a: float, _b: float) -> bool:
        return True


class RunTests(unittest.TestCase):
    def test_aerial_runs_over_twelve_seconds_or_three_shots(self):
        report = analyse(plan(("src_01", 0, 5, 0), ("src_01", 20, 25, 5), ("src_01", 40, 45, 10),  # 15 s, 3 shots
                              ("src_03", 0, 4, 15),
                              *[("src_01", 60 + 10 * n, 62 + 10 * n, 19 + 2 * n) for n in range(4)],  # 8 s, 4 shots
                              ("map", 0, 3, 27),
                              ("src_01", 100, 104, 30), ("src_01", 104, 108, 34), ("src_01", 108, 112, 38)))  # one shot
        runs = report["aerial_runs"]
        self.assertEqual([(run["start"], run["end"], run["shots"], run["over"]) for run in runs],
                         [(0.0, 15.0, 3, ["seconds"]), (19.0, 27.0, 4, ["shots"])])
        self.assertEqual(runs[0]["slices"], ["sc_001:0", "sc_002:0", "sc_003:0"])
        # A slice going on with the one before it is the same shot: 12 s of one shot is no run.
        self.assertEqual(report["summary"]["aerial_runs"], 2)

    def test_water_only_aerials_more_than_two_in_a_row(self):
        report = analyse(plan(("src_02", 0, 3, 0), ("src_02", 10, 13, 3), ("src_02", 20, 23, 6), ("src_03", 0, 2, 9)))
        self.assertEqual([(run["start"], run["shots"]) for run in report["water_runs"]], [(0.0, 3)])
        self.assertEqual(report["aerial_runs"], [], "3 aerial shots in 9 s are within the aerial rule")
        two = analyse(plan(("src_02", 0, 3, 0), ("src_02", 10, 13, 3), ("src_01", 0, 2, 6)))
        self.assertEqual(two["water_runs"], [])

    def test_untagged_footage_ends_a_run_and_is_not_guessed(self):
        report = analyse(plan(("src_01", 0, 5, 0), ("src_01", 20, 25, 5), ("src_04", 0, 5, 10), ("src_01", 40, 45, 15),
                              ("src_01", 60, 65, 20)))
        self.assertEqual(report["aerial_runs"], [])
        self.assertEqual(report["numbers"]["untagged"], {"seconds": 5.0, "share": 0.2, "sources": ["src_04"]})


class SpecTests(unittest.TestCase):
    def test_a_spec_sentence_over_bare_aerials(self):
        film = plan(("src_01", 0, 5, 0), ("src_05", 0, 5, 5), ("src_03", 0, 4, 10))
        story = timeline((0.5, 9.5, SPEC), (10.2, 13.0, "It changed the river."))
        report = analyse(film, story=story, drawn=[])
        self.assertEqual(len(report["bare_spec"]), 1)
        self.assertEqual((report["bare_spec"][0]["bare"], report["bare_spec"][0]["seconds"]), ([0.5, 9.5], 9.0))
        self.assertEqual(report["numbers"]["spec"]["spec_sentences"], 1)
        self.assertEqual(report["numbers"]["spec"]["relief_share"], 0.0)
        # A number card over the middle breaks it into 2.5 s and 4.5 s: relief often enough.
        carded = analyse(film, story=story, drawn=[{"start": 3.0, "end": 5.0, "kind": "card"}])
        self.assertEqual(carded["bare_spec"], [])
        self.assertAlmostEqual(carded["numbers"]["spec"]["relief_share"], round(2.0 / 9.0, 3))
        # A caption is not relief; a close shot or a data slide is.
        self.assertEqual(len(analyse(film, story=story, drawn=[{"start": 3.0, "end": 5.0, "kind": "caption"}])["bare_spec"]), 1)
        for relief in (plan(("src_01", 0, 4, 0), ("src_03", 0, 2, 4), ("src_01", 10, 14, 6)),
                       plan(("src_01", 0, 4, 0), ("infographic", 0, 2, 4), ("src_01", 10, 14, 6))):
            self.assertEqual(analyse(relief, story=story, drawn=[])["bare_spec"], [])
        # A sentence with one number is not a spec sentence.
        self.assertEqual(analyse(film, story=timeline((0.5, 9.5, "The dam is 289 m high.")), drawn=[])["bare_spec"], [])

    def test_untagged_footage_is_not_bare(self):
        report = analyse(plan(("src_04", 0, 10, 0)), story=timeline((0.5, 9.5, SPEC)), drawn=[])
        self.assertEqual(report["bare_spec"], [])
        self.assertEqual(report["numbers"]["spec"]["untagged_seconds"], 9.0)

    def test_without_a_timeline_no_sentence_checks(self):
        report = analyse(plan(("src_01", 0, 10, 0)))
        self.assertEqual((report["bare_spec"], report["bare_pauses"], report["numbers"]["timeline"]), ([], [], False))


class PauseTests(unittest.TestCase):
    FILM = plan(("src_01", 0, 4.5, 0), ("src_01", 30, 34.5, 4.5), ("src_03", 0, 3, 9.0))
    STORY = timeline((0.3, 4.0, "The river runs north."), (5.0, 8.6, "Then it turns."), (9.1, 11.5, "A lock lifts boats."))

    def test_a_long_pause_on_a_cut_between_two_aerials(self):
        report = analyse(self.FILM, story=self.STORY, drawn=[], cues=[])
        self.assertEqual(report["bare_pauses"], [{"start": 4.0, "end": 5.0, "seconds": 1.0, "cut": 4.5,
                                                  "slices": ["sc_001:0", "sc_002:0"]}])
        self.assertEqual(report["numbers"]["long_pauses"]["count"], 1, "the 0.5 s pause before the lock is not long")

    def test_a_sound_effect_or_a_drawn_card_covers_the_cut(self):
        self.assertEqual(analyse(self.FILM, story=self.STORY, drawn=[], cues=[3.7])["bare_pauses"], [])
        self.assertEqual(analyse(self.FILM, story=self.STORY, drawn=[{"start": 4.2, "end": 7.0, "kind": "lower_third"}],
                                 cues=[])["bare_pauses"], [])
        # A cue long before the pause does not count.
        self.assertEqual(len(analyse(self.FILM, story=self.STORY, drawn=[], cues=[1.0])["bare_pauses"]), 1)

    def test_measured_pauses_count_the_clips_silent_edges(self):
        # The timeline's gap is 0.5 s, but the voice clips' own silent edges make it 0.9 s on the narration.
        story = timeline((0.3, 4.2, "The river runs north."), (4.7, 8.6, "Then it turns."))
        self.assertEqual(analyse(self.FILM, story=story, drawn=[], cues=[])["bare_pauses"], [])
        report = variety.analyse(self.FILM, sizes=SIZES, marks={}, layouts={}, cuts={}, timeline=story, drawn=[], cues=[],
                                 pauses=[[0.0, 0.3], [4.0, 4.9], [8.6, 12.0]])
        self.assertEqual([(item["start"], item["end"]) for item in report["bare_pauses"]], [(4.0, 4.9)])
        self.assertEqual(report["numbers"]["long_pauses"], {"count": 1, "seconds": 0.9, "per_minute": 5.0, "measured": True})

    def test_silences_from_ffmpeg_at_film_times(self):
        text = ("[silencedetect @ 0x1] silence_start: -0.002\n[silencedetect @ 0x1] silence_end: 0.41 | silence_duration: 0.41\n"
                "[silencedetect @ 0x1] silence_start: 10.5\n[silencedetect @ 0x1] silence_end: 11.4 | silence_duration: 0.9\n"
                "[silencedetect @ 0x1] silence_start: 30.2\n")
        self.assertEqual(variety.parse_silences(text), [[0.0, 0.41], [10.5, 11.4]])
        # A CTA's voice goes in at 11.0 s for 6 s: the pause is split there; everything after it is 6 s later.
        self.assertEqual(variety.film_pauses([[2.0, 3.0], [10.5, 11.4], [20.0, 21.0]], [(11.0, 6.0)]),
                         [[2.0, 3.0], [10.5, 11.0], [17.0, 17.4], [26.0, 27.0]])

    @unittest.skipUnless(FFMPEG, "needs FFmpeg")
    def test_silences_measured_on_a_real_narration(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "narration.wav"
            rate = 16000
            tone = [round(8000 * math.sin(2 * math.pi * 220 * n / rate)) for n in range(rate)]
            # 1 s of voice, 0.9 s of silence, 1 s of voice, 0.3 s of silence, 1 s of voice.
            samples = tone + [0] * round(0.9 * rate) + tone + [0] * round(0.3 * rate) + tone
            with wave.open(str(path), "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(rate)
                handle.writeframes(b"".join(int(value).to_bytes(2, "little", signed=True) for value in samples))
            found = variety.narration_silences(Path(FFMPEG), path)
        self.assertEqual(len(found), 1)
        self.assertAlmostEqual(found[0][0], 1.0, delta=0.02)
        self.assertAlmostEqual(found[0][1], 1.9, delta=0.02)

    def test_a_cut_to_a_close_shot_is_not_bare(self):
        film = plan(("src_01", 0, 4.5, 0), ("src_03", 30, 34.5, 4.5))
        self.assertEqual(analyse(film, story=self.STORY, drawn=[], cues=[])["bare_pauses"], [])


class MarkTests(unittest.TestCase):
    def test_insets_and_fog_at_film_times(self):
        marks = {"src_01": [[2.0, 3.0, "inset"]], "src_02": [[0.0, 1.5, "fog"], [10.0, 10.5, "fog"], [20.0, 21.0, "fog"]]}
        # src_02 20-22 plays at half speed: its 1 s of fog lasts 2 s on screen.
        film = plan(("src_01", 0, 5, 0), ("src_02", 0, 5, 5), ("src_02", 10, 15, 10), ("src_02", 20, 22, 15, 4.0))
        report = analyse(film, marks=marks)
        self.assertEqual(report["insets"], [{"start": 2.0, "end": 3.0, "seconds": 1.0, "slices": ["sc_001:0"]}])
        self.assertEqual([(item["start"], item["end"]) for item in report["fog"]], [(5.0, 6.5), (15.0, 17.0)])
        self.assertEqual(report["summary"]["fog"], 2, "half a second of fog is not held")

    def test_marks_are_tagged_apart_from_sizes(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            visual.set_shot_sizes(run, "src_01", [{"start": 0, "end": 10, "size": "aerial"}])
            done = visual.set_shot_sizes(run, "src_01", marks=[{"start": 0, "end": 3.2, "mark": "inset"},
                                                               {"start": 5, "end": 6, "mark": "fog"}])
            self.assertEqual(done["sizes"], [[0.0, 10.0, "aerial"]], "marks keep the sizes")
            self.assertEqual(done["marks"], [[0.0, 3.2, "inset"], [5.0, 6.0, "fog"]])
            again = visual.set_shot_sizes(run, "src_01", [{"start": 0, "end": 4, "size": "close"}],
                                          marks=[{"start": 5, "end": 6, "mark": None}])
            self.assertEqual(again["sizes"], [[0.0, 4.0, "close"], [4.0, 10.0, "aerial"]])
            self.assertEqual(visual.load_shot_marks(run), {"src_01": [[0.0, 3.2, "inset"]]})
            for bad in ([{"start": 0, "end": 2, "mark": "smoke"}], [{"start": 2, "end": 1, "mark": "fog"}], {"start": 0}):
                with self.assertRaises(DocuError):
                    visual.set_shot_sizes(run, "src_01", marks=bad)
            visual.set_shot_sizes(run, "src_01", clear=True)
            self.assertEqual((visual.load_shot_sizes(run), visual.load_shot_marks(run)), ({}, {}))
            saved = json.loads((work_dir(run) / visual.SHOT_SIZES).read_text(encoding="utf-8"))
            self.assertEqual(saved, {"schema_version": 1, "sources": {}, "marks": {}})


class ShareTests(unittest.TestCase):
    def test_aerial_share_per_film_and_chapter(self):
        film = plan(("src_01", 0, 6, 0), ("src_01", 20, 26, 6), ("src_03", 0, 4, 12), ("src_03", 10, 14, 16),
                    ("src_03", 20, 24, 20))
        story = timeline((0.2, 5.8, "A."), (6.2, 11.8, "B."), (12.2, 15.8, "C."), (16.2, 19.8, "D."), (20.2, 23.8, "E."),
                         chapters={"sc_001": "HOOK", "sc_002": "HOOK"})
        report = analyse(film, story=story, drawn=[])
        self.assertEqual(report["numbers"]["shares"]["aerial"], 0.5)
        self.assertEqual(report["numbers"]["shares"]["chapters"], {"HOOK": 1.0, "PROBLEM": 0.0})
        self.assertEqual(report["aerial_share"], [{"where": "HOOK", "share": 1.0, "limit": variety.CHAPTER_AERIAL}])
        more = analyse(plan(("src_01", 0, 6, 0), ("src_01", 20, 26, 6), ("src_03", 0, 4, 12)))
        self.assertEqual(more["aerial_share"], [{"where": "film", "share": 0.75, "limit": variety.FILM_AERIAL}])


class LookAlikeTests(unittest.TestCase):
    def test_another_take_that_looks_the_same_within_a_minute(self):
        film = plan(("src_01", 0, 4, 0), ("src_03", 0, 4, 4), ("src_01", 30, 34, 8), ("src_03", 50, 54, 80))
        report = analyse(film, layouts={"src_01": Alike(), "src_03": Alike()})
        self.assertEqual([(item["scene_id"], item["source_id"]) for item in report["look_alike"]], [("sc_003", "src_01")])
        self.assertEqual(analyse(film)["look_alike"], [], "no look scan: nothing to compare")


class CheckFilmTests(unittest.TestCase):
    def test_the_report_and_the_verdict(self):
        clean_report = analyse(plan(("src_03", 0, 4, 0)))
        bad = analyse(plan(("src_01", 0, 5, 0), ("src_01", 20, 25, 5), ("src_01", 40, 45, 10)))
        with TemporaryDirectory() as temp, mock.patch.object(filmqa.sheets, "build", return_value=[]) as sheet:
            for report, clean in ((clean_report, True), (bad, False)):
                result = filmqa.check(Path(temp) / "film.mp4", ffmpeg=Path("ffmpeg"), duration=15.0, readers=None,
                                      out=Path(temp) / "qa", checks=("variety",), variety=report)
                self.assertEqual(result["summary"]["clean"], clean)
                self.assertEqual(result["summary"]["aerial_runs"], len(report["aerial_runs"]))
                saved = json.loads((Path(temp) / "qa" / "check.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["variety"]["summary"], report["summary"])
            labels = [item.caption for item in sheet.call_args_list[-1].args[2]]
            self.assertEqual(labels, ["12.00s aerial run 15.0s 3 shots"])

    def test_check_film_reads_the_project(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            (run / roughcut.VIDEO).write_bytes(b"film")
            write_json(run / visual.PLAN, {"script_sha256": "s", "duration": 15.0, "sources": [{"id": "src_01"}, {"id": "src_02"}],
                                           "scenes": [{"scene_id": f"sc_{n:03d}", "slices": [
                                               {"source_id": "src_01", "start": 20.0 * n, "end": 20.0 * n + 5, "at": 5.0 * n}]}
                                               for n in range(3)]})
            visual.set_shot_sizes(run, "src_01", [{"start": 0, "end": 100, "size": "aerial"}],
                                  marks=[{"start": 40, "end": 41, "mark": "inset"}])
            with mock.patch.object(clean_tools, "probe_duration_ms", return_value=15000), \
                    mock.patch.object(filmqa.sheets, "build", return_value=[]):
                found = clean_tools.check_film(run, checks=["variety"], ffmpeg=Path("ffmpeg"), ffprobe=Path("ffprobe"),
                                               readers=None)
                skipped = clean_tools.check_film(run, checks=["continuity"], ffmpeg=Path("ffmpeg"), ffprobe=Path("ffprobe"),
                                                 readers=None)
            self.assertEqual([(run["start"], run["end"]) for run in found["variety"]["aerial_runs"]], [(0.0, 15.0)])
            self.assertEqual(found["variety"]["insets"], [{"start": 10.0, "end": 11.0, "seconds": 1.0, "slices": ["sc_002:0"]}])
            self.assertEqual((found["summary"]["aerial_runs"], found["summary"]["insets"], found["summary"]["clean"]), (1, 1, False))
            self.assertFalse(found["variety"]["numbers"]["timeline"], "no narration timeline in this project")
            self.assertNotIn("variety", skipped)
            self.assertNotIn("aerial_runs", skipped["summary"])

    def test_the_tools_offer_it(self):
        check = next(tool for tool in TOOLS if tool["name"] == "check_film")
        self.assertEqual(check["inputSchema"]["properties"]["checks"]["items"]["enum"], list(filmqa.CHECKS))
        sizes = next(tool for tool in TOOLS if tool["name"] == "set_shot_sizes")
        self.assertEqual(sizes["inputSchema"]["properties"]["marks"]["items"]["properties"]["mark"]["enum"], [*matcher.MARKS, None])
        self.assertEqual(variety.GENERATED, frozenset(roughcut.GENERATED))


if __name__ == "__main__":
    unittest.main()
