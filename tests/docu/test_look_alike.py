"""#1255: windows of one take that look the same (colour layout) count as one shot for revisits and showings."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from engine.dubflow.docu import look, matcher, risks, visual
from engine.dubflow.docu.project import context_path, write_json
from test_docu import make_run

NUMPY = importlib.util.find_spec("numpy") is not None
SIZE = look.LAYOUT_W * look.LAYOUT_H * 3


def picture(seed: int) -> bytes:
    """One layout thumbnail: random colours, so two seeds never correlate."""
    return random.Random(seed).randbytes(SIZE)


def frames(pictures: list[int]) -> bytes:
    """A source whose second ``t`` shows picture ``pictures[t]``."""
    return b"".join(picture(seed) for seed in pictures)


def _flat(planned) -> list[matcher.Slice]:
    return [piece for _, pieces, _ in planned for piece in pieces if piece.kind == matcher.FOOTAGE]


@unittest.skipUnless(NUMPY, "numpy not available")
class LayoutTests(unittest.TestCase):
    def test_the_same_picture_is_alike_and_others_are_not(self):
        layout = look.Layout(frames([1, 1, 2, 3, 1]) + bytes(SIZE) + b"\x07" * 5)
        self.assertEqual(layout.count, 6, "a partial frame at the end is left out")
        self.assertTrue(layout.alike(0.0, 4.2))
        self.assertAlmostEqual(layout.correlation(0.0, 1.0), 1.0, places=4)
        self.assertFalse(layout.alike(0.0, 2.0))
        self.assertFalse(layout.alike(2.0, 3.0))
        # A flat picture is like nothing, not even itself; times past the end are the last frame.
        self.assertFalse(layout.alike(5.0, 5.0))
        self.assertFalse(layout.alike(0.0, 99.0))
        self.assertFalse(look.Layout(b"").alike(0.0, 0.0))
        # A brighter copy of a picture is the same picture.
        darker = bytes(value // 2 for value in picture(9))
        self.assertTrue(look.Layout(picture(9) + darker).alike(0.0, 1.0))

    def test_the_scan_is_cached_by_the_video(self):
        with TemporaryDirectory() as temp:
            video = Path(temp) / "a.mp4"
            video.write_bytes(b"video")
            cache = Path(temp) / look.LAYOUT_SCAN
            reads = []

            def reader(ffmpeg, path, cancelled):
                reads.append(path)
                return frames([1, 2])
            identity = look.layout_identity(video)
            self.assertEqual(look.layout_scan(video, ffmpeg=Path("ffmpeg"), cache=cache, identity=identity,
                                              frame_reader=reader), frames([1, 2]))
            self.assertEqual(look.layout_scan(video, ffmpeg=Path("ffmpeg"), cache=cache, identity=identity,
                                              frame_reader=reader), frames([1, 2]))
            self.assertEqual(len(reads), 1)
            self.assertEqual(look.load_layout(cache), frames([1, 2]))
            self.assertIsNone(look.load_layout(cache, {**identity, "size": 99}))
            write_json(cache, {"schema_version": 1, "size": [16, 9], "frames": "not base64!"})
            self.assertIsNone(look.load_layout(cache))
            write_json(cache, {"schema_version": 1, "size": [32, 18], "frames": ""})
            self.assertIsNone(look.load_layout(cache))
            self.assertIsNone(look.layout_of(None))

    def test_the_looker_keeps_going_when_the_layout_fails(self):
        with TemporaryDirectory() as temp:
            video = Path(temp) / "a.mp4"
            video.write_bytes(b"video")
            scanned = {"samples": [], "baseline": {}}
            with mock.patch.object(look, "scan", return_value=scanned), \
                    mock.patch.object(look, "layout_scan", side_effect=OSError("no ffmpeg")) as layout:
                self.assertIs(look.looker(Path("ffmpeg"))(video, 10.0, Path(temp) / "look_scan.json", lambda: False), scanned)
            self.assertEqual(layout.call_args.kwargs["cache"].name, look.LAYOUT_SCAN)


@unittest.skipUnless(NUMPY, "numpy not available")
class FlowTests(unittest.TestCase):
    def test_a_look_alike_shot_is_a_revisit(self):
        # Shots of 10 s; shot 0 and shot 6 show the same picture.
        pictures = [n // 10 for n in range(120)]
        pictures[60:70] = [0] * 10
        source = matcher.Source("src_01", 120.0, tuple(float(t) for t in range(10, 120, 10)),
                                layout=look.Layout(frames(pictures)))
        flow = matcher._Flow()
        flow.sources = {"src_01": source}
        flow.add(source, matcher.Slice("src_01", 1.0, 5.0, 0.0, 0))
        check = dict(revisit_ok=False, strict=True)
        self.assertEqual(flow.check("src_01", (6,), 61.0, 65.0, 4.0, **check), (False, True))
        self.assertEqual(flow.check("src_01", (3,), 31.0, 35.0, 4.0, **check), (True, False))
        # 60 s later, in a round that allows revisits, it may come back once; then shot 0 has had its two showings.
        self.assertEqual(flow.check("src_01", (6,), 61.0, 65.0, 65.0, revisit_ok=True, strict=True), (True, True))
        flow.add(source, matcher.Slice("src_01", 61.0, 65.0, 65.0, 0))
        self.assertEqual(flow.shows[("src_01", 0)], 2)
        self.assertEqual(flow.check("src_01", (0,), 6.0, 9.0, 200.0, revisit_ok=True, strict=True, hard=True)[0], False)
        # Without a layout the two shots are strangers.
        plain = matcher._Flow()
        bare = matcher.Source("src_01", 120.0, source.cuts)
        plain.sources = {"src_01": bare}
        plain.add(bare, matcher.Slice("src_01", 1.0, 5.0, 0.0, 0))
        self.assertEqual(plain.check("src_01", (6,), 61.0, 65.0, 4.0, **check), (True, False))

    def test_a_take_carried_on_across_a_cut_is_no_repeat(self):
        # A hover cut into shots 0, 1 and 2 (cuts at 10 and 20), all the same picture.
        source = matcher.Source("src_01", 40.0, (10.0, 20.0, 30.0), layout=look.Layout(frames([0] * 30 + [5] * 10)))
        flow = matcher._Flow()
        flow.sources = {"src_01": source}
        check = dict(revisit_ok=False, strict=True)
        flow.add(source, matcher.Slice("src_01", 6.0, 9.6, 0.0, 0))
        self.assertTrue(flow.check("src_01", (1,), 10.4, 14.0, 3.6, **check)[0], "carries the take on")
        flow.add(source, matcher.Slice("src_01", 10.4, 14.0, 3.6, 0))
        self.assertTrue(flow.check("src_01", (1,), 14.0, 18.0, 7.2, **check)[0], "continues the shot")
        flow.add(source, matcher.Slice("src_01", 14.0, 18.0, 7.2, 0))
        self.assertTrue(flow.check("src_01", (2,), 18.8, 22.0, 11.2, **check)[0], "still the same take")
        # Coming back to the take after another source is a revisit of it.
        other = matcher.Source("src_02", 10.0, ())
        flow.add(other, matcher.Slice("src_02", 0.0, 4.0, 11.2, 0))
        self.assertEqual(flow.check("src_01", (2,), 22.0, 26.0, 15.2, **check), (False, True))

    def test_the_plan_keeps_look_alike_shots_apart(self):
        pictures = [n // 10 for n in range(120)]
        pictures[60:70] = [0] * 10
        cuts = tuple(float(t) for t in range(10, 120, 10))
        scene = matcher.Scene("sc_001", 0.0, 60.0, (matcher.Ref("src_01", 0, 120),))

        def shots_of(planned) -> set[int]:
            return {int((piece.start + piece.end) / 2 // 10) for piece in _flat(planned)}
        plain = matcher.plan([scene], [matcher.Source("src_01", 120.0, cuts)])
        self.assertTrue({0, 6} <= shots_of(plain), "without layouts both shots come within a minute")
        planned = matcher.plan([scene], [matcher.Source("src_01", 120.0, cuts, layout=look.Layout(frames(pictures)))])
        self.assertFalse({0, 6} <= shots_of(planned), shots_of(planned))
        self.assertAlmostEqual(sum(piece.duration for piece in _flat(planned)), 60.0, places=3)

    def test_a_repair_never_brings_back_a_look_alike_picture(self):
        # Shots of 10 s; every shot but shot 9 shows the same picture.
        pictures = [0] * 90 + [9] * 10
        cuts = tuple(float(t) for t in range(10, 100, 10))
        scene = matcher.Scene("sc_001", 0.0, 8.0, ())
        # The kept slice sits mid-shot, so nothing can carry its take on (or lead into it) without crossing a cut.
        for at_old, at_kept in ((0.0, 4.0), (4.0, 0.0)):
            placed = sorted([("sc_001", 0, matcher.Slice("src_01", 72.0, 76.0, at_kept, 0)),
                             ("sc_001", 1, matcher.Slice("src_01", 1.0, 5.0, at_old, 0))], key=lambda item: item[2].at)
            plain = matcher.repair([scene], [matcher.Source("src_01", 100.0, cuts)], placed, [("sc_001", 1)])[("sc_001", 1)]
            self.assertLess(plain.start, 90.0, "without a layout any fresh shot does")
            source = matcher.Source("src_01", 100.0, cuts, layout=look.Layout(frames(pictures)))
            new = matcher.repair([scene], [source], placed, [("sc_001", 1)])[("sc_001", 1)]
            self.assertIsNotNone(new)
            self.assertGreaterEqual(new.start, 90.0, (at_old, new))


@unittest.skipUnless(NUMPY, "numpy not available")
class RiskTests(unittest.TestCase):
    def plan(self, slices):
        return {"sources": [{"id": "src_01", "duration": 120.0}], "scenes": [{"scene_id": "sc_001", "slices": [
            {"source_id": "src_01", "start": start, "end": end, "at": at} for start, end, at in slices]}]}

    def test_a_look_alike_back_within_a_minute_is_named(self):
        pictures = [n // 10 for n in range(120)]
        pictures[60:70] = [0] * 10
        layouts = {"src_01": look.Layout(frames(pictures))}
        cuts = {"src_01": [float(t) for t in range(10, 120, 10)]}
        report = risks.assess(self.plan([(1.0, 5.0, 0.0), (31.0, 35.0, 4.0), (61.0, 65.0, 8.0)]), cuts=cuts, layouts=layouts)
        self.assertEqual([(item["index"], item["reasons"]) for item in report["slices"]], [(2, ["look_alike"])])
        self.assertEqual(report["summary"]["reasons"], {"look_alike": 1})
        # A minute later it is a fair second showing; without layouts nothing is named.
        later = self.plan([(1.0, 5.0, 0.0), (31.0, 35.0, 4.0), (61.0, 65.0, 70.0)])
        self.assertEqual(risks.assess(later, cuts=cuts, layouts=layouts)["slices"], [])
        self.assertEqual(risks.assess(self.plan([(1.0, 5.0, 0.0), (61.0, 65.0, 8.0)]), cuts=cuts, layouts={})["slices"], [])

    def test_a_take_carried_on_is_not_a_look_alike(self):
        layouts = {"src_01": look.Layout(frames([0] * 30 + [5] * 90))}
        cuts = {"src_01": [10.0, 20.0, 30.0]}
        carried = self.plan([(6.0, 9.6, 0.0), (10.4, 14.0, 3.6), (14.0, 18.0, 7.6)])
        self.assertEqual(risks.assess(carried, cuts=cuts, layouts=layouts)["slices"], [])

    def test_the_project_layouts_are_read(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            cache = context_path(run, "src_01").with_name(look.LAYOUT_SCAN)
            cache.parent.mkdir(parents=True, exist_ok=True)
            video = Path(temp) / "v.mp4"
            video.write_bytes(b"v")
            look.layout_scan(video, ffmpeg=Path("ffmpeg"), cache=cache, identity=look.layout_identity(video),
                             frame_reader=lambda *_: frames([1] * 20))
            self.assertEqual(set(risks._layouts(run, ["src_01", "src_02"])), {"src_01"})
            sources = visual.with_sizes(run, [matcher.Source("src_01", 20.0, ()), matcher.Source("src_02", 20.0, ())])
            self.assertIsNotNone(sources[0].layout)
            self.assertIsNone(sources[1].layout)
            # A source with a layout still compares equal to one without (the layout is not part of its identity).
            self.assertEqual(sources[0], matcher.Source("src_01", 20.0, ()))


if __name__ == "__main__":
    unittest.main()
