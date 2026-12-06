"""ADR-0064: how a plan flows from slice to slice (A/B/A splits, jump cuts, short slices, repeats)."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from engine.dubflow.docu import continuity, filmqa


def _plan(*pieces: tuple) -> dict:
    """One scene of slices (source, start, end) laid end to end; a str piece is a generated picture of 3 s."""
    slices, at = [], 0.0
    for piece in pieces:
        if isinstance(piece, str):
            slices.append({"source_id": "", "start": 0.0, "end": 3.0, "at": at, "kind": piece})
            at += 3.0
            continue
        source_id, start, end = piece
        slices.append({"source_id": source_id, "start": start, "end": end, "at": at})
        at += end - start
    return {"scenes": [{"scene_id": "sc_001", "slices": slices}]}


# src_a: shots [0,10) [10,20) [20,30)…; src_b: shots every 5 s.
CUTS = {"src_a": [10.0, 20.0, 30.0, 40.0], "src_b": [5.0, 10.0, 15.0, 20.0, 25.0]}


class ContinuityTests(unittest.TestCase):
    def test_a_smooth_plan_has_nothing_to_report(self):
        report = continuity.analyse(_plan(("src_a", 0.5, 4.0), ("src_b", 1.0, 4.0), ("src_a", 11.0, 14.0),
                                          ("src_a", 14.0, 17.0), ("src_b", 6.0, 9.0)), CUTS)
        self.assertEqual(report["summary"], {"slices": 5, "splits": 0, "jump_cuts": 0, "short": 0, "repeats": 0, "reused": 0,
                                             "smooth": True})

    def test_a_shot_left_and_shown_again_is_a_split(self):
        # Oscar, 2026-12-03: one shot of a source cut apart by another shot breaks the flow.
        report = continuity.analyse(_plan(("src_a", 0.5, 3.5), ("src_b", 1.0, 4.0), ("src_a", 5.0, 8.0)), CUTS)
        self.assertEqual(report["summary"]["splits"], 1)
        split = report["splits"][0]
        self.assertEqual((split["first"]["start"], split["again"]["start"], split["gap"]), (0.5, 5.0, 3.0))
        self.assertFalse(report["summary"]["smooth"])

    def test_two_slices_of_one_shot_that_skip_are_a_jump_cut(self):
        report = continuity.analyse(_plan(("src_a", 0.5, 3.5), ("src_a", 6.0, 9.0)), CUTS)
        self.assertEqual(report["summary"]["jump_cuts"], 1)
        self.assertEqual(report["jump_cuts"][0]["skip"], 2.5)
        # Running on from where the last slice ended is one continuous shot, not a jump.
        self.assertEqual(continuity.analyse(_plan(("src_a", 0.5, 3.5), ("src_a", 3.5, 7.0)), CUTS)["summary"]["jump_cuts"], 0)

    def test_short_slices_repeats_and_reused_seconds(self):
        # src_a's first shot (film 0-4 s), a 1 s slice, five 4 s shots of src_b, then src_a's first shot again at 25 s.
        pieces = [("src_a", 0.5, 4.5), ("src_b", 1.0, 2.0)] + [("src_b", 5.0 * k + 0.5, 5.0 * k + 4.5) for k in range(1, 6)]
        pieces.append(("src_a", 1.0, 4.0))
        cuts = {"src_a": CUTS["src_a"], "src_b": [5.0, 10.0, 15.0, 20.0, 25.0, 30.0]}
        report = continuity.analyse(_plan(*pieces), cuts)
        self.assertEqual(report["summary"]["short"], 1)
        self.assertEqual(report["short"][0]["seconds"], 1.0)
        # Back 21 s after the film left it: a split (under SPLIT_GAP), and the same seconds shown twice.
        self.assertEqual((report["summary"]["splits"], report["summary"]["repeats"]), (1, 0))
        self.assertEqual(report["splits"][0]["gap"], 21.0)
        self.assertEqual(report["summary"]["reused"], 1)
        later = continuity.analyse(_plan(*pieces), cuts, split_gap=10.0)
        self.assertEqual((later["summary"]["splits"], later["summary"]["repeats"]), (0, 1))

    def test_a_generated_picture_breaks_the_run(self):
        # Before and after the map the same shot is a split (the film came back to it), never a jump cut.
        report = continuity.analyse(_plan(("src_a", 0.5, 3.5), "map", ("src_a", 3.5, 6.0)), CUTS)
        self.assertEqual((report["summary"]["jump_cuts"], report["summary"]["splits"]), (0, 1))
        self.assertEqual(report["summary"]["slices"], 2)

    def test_problem_times_label_every_problem(self):
        report = continuity.analyse(_plan(("src_a", 0.5, 3.5), ("src_b", 1.0, 2.0), ("src_a", 5.0, 8.0), ("src_a", 8.5, 9.5)), CUTS)
        labels = [label for _t, label in continuity.problem_times(report)]
        self.assertTrue(any(label.startswith("A/B/A") for label in labels), labels)
        self.assertTrue(any(label.startswith("jump cut") for label in labels), labels)
        self.assertTrue(any(label.startswith("short") for label in labels), labels)


    def test_check_film_reports_continuity_from_the_plan(self):
        with TemporaryDirectory() as temp, mock.patch.object(filmqa.sheets, "build", return_value=["sheet.jpg"]) as build:
            smooth = filmqa.check(Path("film.mp4"), ffmpeg=Path("ffmpeg"), duration=10.0, readers=None, out=Path(temp),
                                  checks=("continuity",), plan=_plan(("src_a", 0.5, 4.0), ("src_b", 1.0, 4.0)), cuts=CUTS)
            self.assertEqual((smooth["summary"]["splits"], smooth["summary"]["jump_cuts"]), (0, 0))
            self.assertTrue(smooth["summary"]["clean"])
            broken = filmqa.check(Path("film.mp4"), ffmpeg=Path("ffmpeg"), duration=10.0, readers=None, out=Path(temp),
                                  checks=("continuity",), plan=_plan(("src_a", 0.5, 3.5), ("src_b", 1.0, 4.0), ("src_a", 5.0, 8.0)),
                                  cuts=CUTS)
            self.assertEqual(broken["summary"]["splits"], 1)
            self.assertFalse(broken["summary"]["clean"])
            self.assertEqual(broken["sheets"]["continuity"], ["sheet.jpg"])
            items = build.call_args.args[2]
            self.assertTrue(items[0].caption.endswith("A/B/A src_a again after 3.0s"), items[0].caption)
            # Without a plan there is nothing to read the flow from.
            self.assertNotIn("continuity", filmqa.check(Path("film.mp4"), ffmpeg=Path("ffmpeg"), duration=10.0, readers=None,
                                                         out=Path(temp), checks=("continuity",)))

    def test_flashes_and_continuity_in_one_check_keep_the_source_cuts(self):
        # 1.2.24, German Mega Project films (2026-12-06): the flash pass put the film's own picture cuts (a list) in
        # ``cuts``, so the continuity check that ran after it crashed on ``list.get`` and no check.json was written.
        plan = _plan(("src_a", 0.5, 3.5), ("src_b", 1.0, 4.0), ("src_a", 5.0, 8.0))
        seen = []

        def analyse(plan_arg, cuts_arg):
            seen.append(cuts_arg)
            return continuity_analyse(plan_arg, cuts_arg)

        continuity_analyse = continuity.analyse
        with TemporaryDirectory() as temp, mock.patch.object(filmqa.sheets, "build", return_value=[]), \
                mock.patch.object(filmqa, "scene_cuts", return_value=[3.0, 3.1, 6.0]), \
                mock.patch.object(filmqa.continuity, "analyse", side_effect=analyse):
            result = filmqa.check(Path("film.mp4"), ffmpeg=Path("ffmpeg"), duration=10.0, readers=None, out=Path(temp),
                                  checks=("flashes", "continuity"), plan=plan, cuts=CUTS)
            self.assertTrue((Path(temp) / "check.json").is_file())
        self.assertEqual(seen, [CUTS], "continuity reads each source's shot cuts, not the film's")
        self.assertEqual(result["flashes"], [[3.0, 3.1]])
        self.assertEqual(result["summary"]["splits"], 1)


if __name__ == "__main__":
    unittest.main()
