"""check_film re-checks only the slices changed since the last saved check (#1216, ADR-0072)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from engine.dubflow.docu import clean, clean_tools, filmqa, overlays, roughcut, visual
from engine.dubflow.docu.project import DocuError, work_dir, write_json

try:
    from test_docu import make_run
except ModuleNotFoundError:  # run from the repository root
    from tests.docu.test_docu import make_run

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")


def _plan(*pieces: tuple[str, float, float, float], duration: float = 60.0) -> dict:
    """A plan with one scene per slice: (source, start, end, at)."""
    return {"script_sha256": "s", "duration": duration, "sources": [{"id": "src_01"}, {"id": "src_02"}],
            "scenes": [{"scene_id": f"sc_{n:03d}", "slices": [{"source_id": source, "start": start, "end": end, "at": at}]}
                       for n, (source, start, end, at) in enumerate(pieces, 1)]}


# Six 10 s slices over a 60 s film.
PIECES = [("src_01", 0.0, 10.0, 0.0), ("src_02", 0.0, 10.0, 10.0), ("src_01", 20.0, 30.0, 20.0),
          ("src_02", 20.0, 30.0, 30.0), ("src_01", 40.0, 50.0, 40.0), ("src_02", 40.0, 50.0, 50.0)]


class RegionTests(unittest.TestCase):
    def test_regions_widen_join_and_clip(self):
        answered, read = filmqa.regions([[10.0, 12.0], [12.5, 14.0], [40.0, 41.0]], 100.0)
        self.assertEqual(answered, [[9.5, 14.5], [39.5, 41.5]])
        self.assertEqual(read, [[9.0, 15.0], [39.0, 42.0]])
        # Windows less than a second apart are read as one; nothing past the film's ends.
        self.assertEqual(filmqa.regions([[0.2, 3.0], [4.5, 6.0], [59.5, 60.0]], 60.0)[1], [[0.0, 7.0], [58.5, 60.0]])
        self.assertEqual(filmqa.regions([], 60.0), ([], []))

    def test_merge_keeps_earlier_findings_outside_and_new_ones_inside(self):
        region = [[9.5, 14.5]]
        # Flashes go by their middle: the earlier one inside the region is gone, the new one stands.
        self.assertEqual(filmqa.merge_findings([[5.0, 5.1], [10.5, 10.6], [50.0, 50.1]], [[10.2, 10.3]], region, 60.0),
                         [[5.0, 5.1], [10.2, 10.3], [50.0, 50.1]])
        # A bar across the region's edge is cut there: the earlier part outside stands, the new part inside.
        bars = filmqa.merge_findings([{"start": 0.0, "end": 12.0, "edges": {"top": 20}}],
                                     [{"start": 9.0, "end": 11.0, "edges": {"top": 24}}, {"start": 20.0, "end": 21.0, "edges": {}}],
                                     region, 60.0)
        self.assertEqual(bars, [{"start": 0.0, "end": 9.5, "edges": {"top": 20}}, {"start": 9.5, "end": 11.0, "edges": {"top": 24}}])
        # Readings are points; an earlier finding past the (shorter) film's end is dropped.
        reads = filmqa.merge_findings([{"time": 3.0}, {"time": 10.0}, {"time": 70.0}], [{"time": 11.0}, {"time": 30.0}], region, 60.0)
        self.assertEqual(reads, [{"time": 3.0}, {"time": 11.0}])


class PartialCheckTests(unittest.TestCase):
    """filmqa.check in partial mode, with the frame readers stubbed."""

    def run_check(self, temp: Path, partial=None, *, cuts=(), text=(), bars=(), reads=None, norm_seen=None):
        readers = mock.Mock()
        calls: dict[str, list] = {"windows": [], "times": [], "blur": []}

        def scene_cuts(_ffmpeg, _film, threshold=filmqa.CUT_THRESHOLD, windows=None):
            calls["windows"].append(windows)
            return list(cuts)

        def read_text(_ffmpeg, _film, times, *_args, **_kwargs):
            calls["times"].append(list(times))
            return [dict(item) for item in (reads or [])]

        def blur(_ffmpeg, _film, spans, _skip, _cancelled, windows=None, film_norm=None):
            calls["blur"].append((list(spans), windows, film_norm))
            return {"norm": film_norm, "frames": 3, "slices": [], "intervals": [
                {"start": spans[0][0] + 1.0, "end": spans[0][0] + 1.5, "kind": "blocky", "frames": 3, "blocks": 2.0,
                 "detail": 3.0}] if spans else []}

        with mock.patch.object(filmqa, "scene_cuts", side_effect=scene_cuts), \
                mock.patch.object(filmqa, "_decoder", return_value=object()), \
                mock.patch.object(filmqa, "every_frame_text", return_value=(10, [list(item) for item in text])), \
                mock.patch.object(filmqa, "read_text", side_effect=read_text), \
                mock.patch.object(filmqa, "black_bars", return_value=[dict(item) for item in bars]), \
                mock.patch.object(filmqa, "blur", side_effect=blur if partial is not None else None,
                                  return_value={"norm": 0.5, "frames": 1800, "slices": [], "intervals": [
                                      {"start": 45.0, "end": 45.5, "kind": "soft", "frames": 15, "blocks": 1.0, "detail": 2.0}]}), \
                mock.patch.object(filmqa.sheets, "build", return_value=[]):
            result = filmqa.check(Path("film.mp4"), ffmpeg=Path("ffmpeg"), duration=60.0, readers=readers, out=temp,
                                  plan=_plan(*PIECES), cuts={}, partial=partial, basis={"film": "f", "slices": []})
        return result, calls

    def test_a_partial_check_reads_around_the_changed_slice_and_keeps_the_rest(self):
        with TemporaryDirectory() as temp:
            out = Path(temp)
            full, _ = self.run_check(out, cuts=[5.0, 5.1, 25.0, 25.1], text=[[5.0, 5.2, 1, [[0, 0, 0.1, 0.1]]]],
                                     bars=[{"start": 0.0, "end": 31.0, "edges": {"top": 20}}],
                                     reads=[{"time": 5.5, "reads": [{"kind": "overlay", "text": "LOGO", "box": [0, 0, 0.1, 0.1]}]},
                                            {"time": 25.5, "reads": [{"kind": "overlay", "text": "OLD", "box": [0, 0, 0.1, 0.1]}]}])
            self.assertEqual(full["flashes"], [[5.0, 5.1], [25.0, 25.1]])
            self.assertEqual(json.loads((out / "check.json").read_text(encoding="utf-8"))["basis"], {"film": "f", "slices": []})
            # The slice at 20-30 s changed: the new render has no flash, text or bar there, a new flash at its joint.
            partial = {"spans": [[20.0, 30.0]], "previous": full, "report": {"since": "qa/documentary/check.json", "changed": []}}
            result, calls = self.run_check(out, partial, cuts=[29.9, 30.0], text=[], bars=[], reads=[])
        self.assertEqual(calls["windows"], [[[19.0, 31.0]]])
        self.assertTrue(calls["times"][0] and all(19.5 <= t < 30.5 for t in calls["times"][0]), calls["times"])
        self.assertEqual(result["flashes"], [[5.0, 5.1], [29.9, 30.0]])
        self.assertEqual(result["text"]["intervals"], [[5.0, 5.2, 1]])
        self.assertEqual([item["time"] for item in result["reads"]], [5.5])
        # The bar ran over 0-31 s: the parts outside the re-checked span stand.
        self.assertEqual(result["bars"], [{"start": 0.0, "end": 19.5, "edges": {"top": 20}},
                                          {"start": 30.5, "end": 31.0, "edges": {"top": 20}}])
        # Blur judges the changed slice only, against the film's sharpness from the earlier check.
        self.assertEqual(calls["blur"], [([(20.0, 30.0)], [[19.0, 31.0]], 0.5)])
        self.assertEqual([item["start"] for item in result["blur"]["intervals"]], [21.0, 45.0])
        self.assertEqual(result["partial"]["spans"], [[19.5, 30.5]])
        self.assertEqual(result["partial"]["seconds"], 11.0)
        self.assertEqual(result["summary"]["overlay_text"], 1)
        self.assertEqual(result["summary"]["flashes"], 2)

    def test_nothing_changed_reads_nothing_and_keeps_the_report(self):
        with TemporaryDirectory() as temp:
            full, _ = self.run_check(Path(temp), cuts=[5.0, 5.1])
            result, calls = self.run_check(Path(temp), {"spans": [], "previous": full}, cuts=[])
        self.assertEqual(calls["windows"], [[]])
        self.assertEqual(calls["times"], [[]])
        self.assertEqual(result["flashes"], [[5.0, 5.1]])
        self.assertEqual(result["partial"]["seconds"], 0)


class CheckFilmTests(unittest.TestCase):
    """clean_tools.check_film end to end on a project, the frame readers stubbed."""

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.run_dir = make_run(Path(self.temp.name))
        (self.run_dir / roughcut.VIDEO).write_bytes(b"film")
        self.save_plan(_plan(*PIECES))
        self.windows: list = []

    def tearDown(self):
        self.temp.cleanup()

    def save_plan(self, plan: dict) -> None:
        write_json(self.run_dir / visual.PLAN, plan)

    def check(self, cuts=(), **options):
        def scene_cuts(_ffmpeg, _film, threshold=filmqa.CUT_THRESHOLD, windows=None):
            self.windows.append(windows)
            return list(cuts)

        with mock.patch.object(clean_tools, "probe_duration_ms", return_value=60000), \
                mock.patch.object(filmqa, "scene_cuts", side_effect=scene_cuts), \
                mock.patch.object(filmqa.sheets, "build", return_value=[]):
            return clean_tools.check_film(self.run_dir, checks=["flashes", "continuity"], ffmpeg=Path("ffmpeg"),
                                          ffprobe=Path("ffprobe"), readers=None, **options)

    def test_only_changed_rechecks_the_changed_slice_and_merges_the_report(self):
        first = self.check(cuts=[5.0, 5.1, 25.0, 25.1], only_changed=True)
        # No saved check yet: the whole film, and why.
        self.assertEqual(first["mode"], "full")
        self.assertEqual(first["full_because"], clean_tools.FULL_BECAUSE["none"])
        self.assertEqual(self.windows, [None])
        # verify_clean_plan replaced the third slice (same place and length, other footage).
        plan = _plan(*PIECES)
        plan["scenes"][2]["slices"][0].update(start=60.0, end=70.0, crop=[0.1, 0.1, 0.8])
        self.save_plan(plan)
        second = self.check(cuts=[29.9, 30.0], only_changed=True)
        self.assertEqual(second["mode"], "partial")
        self.assertEqual(self.windows[-1], [[19.0, 31.0]])
        self.assertEqual(second["partial"]["checked"], [[19.5, 30.5]])
        self.assertEqual(second["partial"]["slices"], [{"scene_id": "sc_003", "index": 0, "at": 20.0, "until": 30.0}])
        self.assertEqual(second["partial"]["changed_slices"], 1)
        self.assertEqual(second["flashes"], [[5.0, 5.1], [29.9, 30.0]])
        report = json.loads(Path(second["report"]).read_text(encoding="utf-8"))
        self.assertEqual(report["flashes"], [[5.0, 5.1], [29.9, 30.0]])
        # The merged report is the new basis: nothing changed since, nothing is read.
        third = self.check(cuts=[], only_changed=True)
        self.assertEqual((third["mode"], self.windows[-1], third["flashes"]), ("partial", [], [[5.0, 5.1], [29.9, 30.0]]))
        # Chosen slices are read again too.
        fourth = self.check(cuts=[], slices=[{"scene_id": "sc_001", "index": 0}])
        self.assertEqual(fourth["mode"], "partial")
        self.assertEqual(self.windows[-1], [[0.0, 11.0]])
        self.assertEqual(fourth["partial"]["slices"][0]["named"], True)
        self.assertEqual(fourth["flashes"], [[29.9, 30.0]])

    def change_third_slice(self):
        plan = _plan(*PIECES)
        plan["scenes"][2]["slices"][0].update(start=60.0, end=70.0)
        self.save_plan(plan)

    def test_only_changed_false_reads_the_whole_film_again(self):
        self.check(cuts=[5.0, 5.1])
        self.change_third_slice()
        result = self.check(cuts=[5.0, 5.1], only_changed=False)
        self.assertEqual((result["mode"], self.windows[-1]), ("full", None))
        self.assertNotIn("full_because", result)

    def test_told_nothing_a_second_check_reads_only_what_changed(self):
        """ADR-0078: the films' checks ran in full again and again because nobody asked for only_changed."""
        first = self.check(cuts=[5.0, 5.1])
        self.assertEqual((first["mode"], first["full_because"]), ("full", clean_tools.FULL_BECAUSE["none"]))
        self.change_third_slice()
        second = self.check(cuts=[])
        self.assertEqual((second["mode"], self.windows[-1]), ("partial", [[19.0, 31.0]]))
        self.assertEqual(second["flashes"], [[5.0, 5.1]])
        # The merged report is compared with in turn.
        self.assertEqual((self.check(cuts=[])["mode"], self.windows[-1]), ("partial", []))

    def test_a_film_rendered_again_has_its_flashes_read_again(self):
        self.check(cuts=[5.0, 5.1])
        (self.run_dir / roughcut.VIDEO).write_bytes(b"film rendered again")
        result = self.check(cuts=[])
        self.assertEqual((result["mode"], result["flashes"]), ("partial", []))
        self.assertEqual(self.windows[-1], [[0.0, 11.0]])

    def test_a_check_by_an_older_recipe_or_with_wider_steps_is_not_built_on(self):
        self.check(cuts=[], every=2)
        because = clean_tools.FULL_BECAUSE["recipe"]
        self.assertEqual(self.check(cuts=[])["full_because"], because)
        with mock.patch.object(clean_tools, "CHECK_RECIPE", 99):
            self.assertEqual(self.check(cuts=[])["full_because"], because)
            # Asked for by name it is compared with, and what it kept stays marked as the older recipe's.
        with mock.patch.object(clean_tools, "CHECK_RECIPE", 100):
            self.assertEqual(self.check(cuts=[], only_changed=True)["mode"], "partial")
            self.assertEqual(self.check(cuts=[])["full_because"], because)

    def test_a_change_over_the_whole_film_runs_the_full_check(self):
        self.check(cuts=[5.0, 5.1])
        # Graphics switched off: cards and lower thirds are gone everywhere, not only in changed slices.
        overlays.save_options(self.run_dir, graphics=False)
        result = self.check(only_changed=True)
        self.assertEqual((result["mode"], result["full_because"]), ("full", clean_tools.FULL_BECAUSE["film"]))
        self.assertEqual(self.windows[-1], None)
        # Most of the film changed (a new plan): no point reading it in windows.
        self.save_plan(_plan(*[(source, start + 100, end + 100, at) for source, start, end, at in PIECES]))
        result = self.check(only_changed=True)
        self.assertEqual(result["mode"], "full")
        self.assertTrue(result["full_because"].startswith("phần lớn phim"), result["full_because"])
        self.assertIn("lát cắt khác lần kiểm tra trước, như sc_001#0", result["full_because"])

    def test_a_new_tier_or_flag_is_not_a_change_of_picture(self):
        # The Fehmarnbelt film (2026-12-12): only_changed re-read most of the film after a new plan.
        self.check(cuts=[5.0, 5.1])
        plan = _plan(*PIECES)
        for scene in plan["scenes"]:
            for piece in scene["slices"]:
                piece.update(tier=3, flags=["held"], duration=round(piece["end"] - piece["start"], 3))
        self.save_plan(plan)
        result = self.check(cuts=[], only_changed=True)
        self.assertEqual((result["mode"], result["partial"]["changed_slices"]), ("partial", 0))

    def test_a_check_the_last_report_did_not_run_is_run_on_the_whole_film(self):
        self.check(cuts=[5.0, 5.1])
        with mock.patch.object(clean_tools, "probe_duration_ms", return_value=60000), \
                mock.patch.object(filmqa, "black_bars", return_value=[]) as bars, \
                mock.patch.object(filmqa.sheets, "build", return_value=[]):
            result = clean_tools.check_film(self.run_dir, checks=["bars"], only_changed=True, ffmpeg=Path("ffmpeg"),
                                            ffprobe=Path("ffprobe"), readers=None)
        self.assertEqual(result["mode"], "full")
        self.assertEqual(result["full_because"], clean_tools.FULL_BECAUSE["checks"].format(checks="bars"))
        self.assertIsNone(bars.call_args.kwargs.get("windows"))

    def test_an_unknown_slice_is_refused(self):
        with self.assertRaises(DocuError):
            self.check(slices=[{"scene_id": "sc_009", "index": 0}])
        with self.assertRaises(DocuError):
            self.check(slices=[{"scene_id": "sc_001"}])

    def test_the_newest_saved_check_of_any_render_is_the_basis(self):
        self.check(cuts=[5.0, 5.1])
        older = self.run_dir / clean_tools.QA / "v1" / "check.json"
        older.parent.mkdir(parents=True)
        older.write_text(json.dumps({"basis": {"film": "x", "slices": []}, "checked_at": "2000-01-01T00:00:00+00:00"}),
                         encoding="utf-8")
        path, report = clean_tools.last_check(self.run_dir)
        self.assertEqual(path.parent.name, "documentary")
        self.assertEqual(report["flashes"], [[5.0, 5.1]])
        # A report from before this feature (no basis) is never one.
        older.write_text(json.dumps({"flashes": [], "checked_at": "2999-01-01T00:00:00+00:00"}), encoding="utf-8")
        self.assertEqual(clean_tools.last_check(self.run_dir)[0].parent.name, "documentary")


def _counter_film(folder: Path, seconds: float = 3.0) -> Path:
    """A 30 fps film whose frame n shows a white column at x = 10 n in its bottom third (frame n's number, read back
    from the picture), with a 2-frame red flash over the top two thirds at 1.5 s."""
    film = folder / "counter.mp4"
    graph = ("[0:v]geq=lum='if(between(X,10*N,10*N+5),235,16)':cb=128:cr=128,"
             "drawbox=x=0:y=0:w=960:h=60:color=red:t=fill:enable='between(n,45,46)',format=yuv420p[v]")
    encoders = subprocess.run([FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    # Lossless H.264 where FFmpeg has it; the bundled FFmpeg has MPEG-4 part 2 at its best quality. Keyframes every
    # half second, so a window's seek lands between them.
    codec = ["libx264", "-qp", "0"] if " libx264 " in encoders else ["mpeg4", "-q:v", "1"]
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=black:size=960x90:rate=30:duration={seconds}",
                    "-filter_complex", graph, "-map", "[v]", "-c:v", *codec, "-g", "15", str(film)],
                   check=True, capture_output=True)
    return film


@unittest.skipUnless(FFMPEG, "needs FFmpeg")
class WindowMediaTests(unittest.TestCase):
    """The windows are read from an exact seek: frame times stay on the film's own grid."""

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.film = _counter_film(Path(self.temp.name))

    def tearDown(self):
        self.temp.cleanup()

    def frame_numbers(self, frames) -> list[int]:
        import numpy as np
        numbers = []
        for frame in frames:
            values = np.asarray(frame, dtype=np.float32)
            columns = (values.sum(axis=2) if values.ndim == 3 else values)[60:].mean(axis=0)
            numbers.append(int(round(float(np.argmax(columns)) / 10)))
        return numbers

    def test_a_window_starts_on_its_first_frame(self):
        for start, end in ((1.0, 1.5), (0.95, 1.3), (2.017, 2.5)):
            first, seek, length = filmqa._grid(start, end)
            numbers = self.frame_numbers(filmqa.gray_frames(Path(FFMPEG), self.film, 960, 90, start=seek, length=length))
            self.assertEqual(numbers[0], round(first * filmqa.FPS), (start, numbers))
            self.assertEqual(numbers, list(range(numbers[0], numbers[0] + len(numbers))))
            self.assertGreaterEqual((numbers[-1] + 1) / filmqa.FPS, end - 1e-6, (start, end, numbers))
            rgb = self.frame_numbers(clean.frames(Path(FFMPEG), self.film, "null", start=seek, length=length))
            self.assertEqual(rgb[0], numbers[0])

    def test_text_and_cuts_in_a_window_keep_the_film_times(self):
        import numpy as np

        def red(_detector, rgb):
            frame = np.asarray(rgb, dtype=np.float32)
            return [[0.0, 0.0, 1.0, 0.5]] if frame[:40, :, 0].mean() > 150 and frame[:40, :, 1].mean() < 100 else []

        with mock.patch.object(filmqa.clean, "detect", side_effect=red):
            whole = filmqa.every_frame_text(Path(FFMPEG), self.film, None)
            window = filmqa.every_frame_text(Path(FFMPEG), self.film, None, windows=[[1.2, 1.9]])
        self.assertEqual(whole[1][0][:2], [1.5, round(46 / 30, 3)])
        self.assertEqual(window[1][0][:2], whole[1][0][:2])
        self.assertLess(window[0], whole[0])
        cuts = filmqa.scene_cuts(Path(FFMPEG), self.film)
        found = filmqa.scene_cuts(Path(FFMPEG), self.film, windows=[[1.2, 1.9]])
        self.assertEqual(found, [t for t in cuts if 1.2 <= t <= 1.9])
        self.assertTrue(any(abs(t - 1.5) < 0.02 for t in found), found)


if __name__ == "__main__":
    unittest.main()
