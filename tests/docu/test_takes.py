"""Issue #1083 / ADR-0065: the one-take scan finds dissolves, fades, flat frames and faint cuts inside a shot, leaves
a pan alone, and tells two shots of one view apart from two views."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from engine.dubflow.docu import continuity, matcher, shots, takes

H, W = takes.HEIGHT, takes.WIDTH
FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")


def _texture(seed: int, height: int = H, width: int = W) -> np.ndarray:
    """A grey picture with detail at several scales (blobs and edges), 0-255."""
    rng = np.random.default_rng(seed)
    picture = np.zeros((height, width), np.float32)
    for size in (24, 12, 6, 3):
        coarse = rng.random((height // size + 2, width // size + 2)).astype(np.float32)
        picture += np.kron(coarse, np.ones((size, size), np.float32))[:height, :width] * size
    picture -= picture.min()
    return picture / picture.max() * 200 + 25


def _hold(picture: np.ndarray, count: int, seed: int = 0) -> list[np.ndarray]:
    """``count`` frames of one still picture with a little sensor noise."""
    rng = np.random.default_rng(seed)
    return [np.clip(picture + rng.normal(0, 1.5, picture.shape), 0, 255) for _ in range(count)]


def _scan(frames: list[np.ndarray], folder: Path, name: str = "take_scan.json") -> dict:
    video = folder / "source.mp4"
    video.write_bytes(b"x")
    stack = np.clip(np.rint(np.stack(frames)), 0, 255).astype(np.uint8)

    def source(_ffmpeg, _video):
        for start in range(0, len(stack), 97):   # chunks that do not line up with anything
            yield stack[start:start + 97]
    return takes.scan(video, ffmpeg=Path("ffmpeg"), cache=folder / name, identity=takes.identity_of(video),
                      frame_source=source)


def _inside(found: list, start: float, end: float, kind: str | None = None) -> bool:
    return any(a < end and b > start and (kind is None or k == kind) for a, b, k in found)


class OneTakeScanTests(unittest.TestCase):
    def test_a_cross_dissolve_is_found(self):
        one, two = _texture(1), _texture(2)
        blend = [one + (two - one) * (i + 1) / 21 for i in range(20)]
        frames = _hold(one, 60, 1) + blend + _hold(two, 60, 2)
        with TemporaryDirectory() as folder:
            found = takes.spans(_scan(frames, Path(folder)))
        self.assertTrue(_inside(found, 60 / 30, 80 / 30, "dissolve"), found)
        # Nothing in the steady parts on either side.
        self.assertFalse(_inside(found, 0.2, 1.5), found)
        self.assertFalse(_inside(found, 3.2, 4.5), found)

    def test_a_fade_through_black_is_found_with_its_ramps(self):
        one, two = _texture(3), _texture(4)
        down = [one * (1 - (i + 1) / 16) for i in range(15)]
        up = [two * (i + 1) / 16 for i in range(15)]
        frames = _hold(one, 60, 3) + down + [np.zeros((H, W), np.float32)] * 10 + up + _hold(two, 60, 4)
        with TemporaryDirectory() as folder:
            found = takes.spans(_scan(frames, Path(folder)))
        fades = [span for span in found if span[2] == "fade"]
        self.assertTrue(fades, found)
        # The span covers the darkening and the brightening, not only the black frames.
        self.assertLessEqual(min(a for a, _, _ in fades), (60 + 5) / 30)
        self.assertGreaterEqual(max(b for _, b, _ in fades), (85 + 10) / 30)
        self.assertFalse(_inside(found, 0.2, 1.5), found)

    def test_a_flat_frame_is_found(self):
        one = _texture(5)
        frames = _hold(one, 60, 5) + [np.full((H, W), 250.0, np.float32)] * 2 + _hold(one, 60, 6)
        with TemporaryDirectory() as folder:
            found = takes.spans(_scan(frames, Path(folder)))
        self.assertTrue(_inside(found, 60 / 30, 62 / 30), found)

    def test_a_dark_low_contrast_scene_is_not_a_fade(self):
        # A starfield or a night sky: little spread, but not black, and no ramp into or out of it.
        dim = _texture(6) / 200 * 14 + 38
        with TemporaryDirectory() as folder:
            found = takes.spans(_scan(_hold(dim, 120, 6), Path(folder)))
        self.assertEqual(found, [])
        # A city at night: near black and flat, but nothing around it is brighter: no fade either.
        night = _texture(16) / 200 * 6 + 6
        with TemporaryDirectory() as folder:
            found = takes.spans(_scan(_hold(night, 120, 16), Path(folder)))
        self.assertEqual(found, [])

    def test_a_faint_hard_cut_is_found(self):
        # Two different pictures of the same brightness back to back: scdet can score it under its threshold.
        one, two = _texture(7), _texture(8)
        frames = _hold(one, 60, 7) + _hold(two, 60, 8)
        with TemporaryDirectory() as folder:
            found = takes.spans(_scan(frames, Path(folder)))
        self.assertTrue(_inside(found, 59 / 30, 61 / 30, "cut"), found)

    def test_a_pan_is_one_take(self):
        # One picture moving 1 px a frame for 5 s: every frame is a mix of its neighbours' pixels, but it is one view.
        wide = _texture(9, H + 8, W + 160)
        rng = np.random.default_rng(9)
        frames = [np.clip(wide[4:4 + H, i:i + W] + rng.normal(0, 1.5, (H, W)), 0, 255) for i in range(150)]
        with TemporaryDirectory() as folder:
            found = takes.spans(_scan(frames, Path(folder)))
        self.assertEqual(found, [])

    def test_the_scan_is_cached_by_the_video(self):
        one = _texture(10)
        with TemporaryDirectory() as folder:
            first = _scan(_hold(one, 40), Path(folder))
            again = takes.load(Path(folder) / "take_scan.json", first["identity"])
            self.assertEqual(again, first)
            self.assertIsNone(takes.load(Path(folder) / "take_scan.json", {**first["identity"], "recipe": "old"}))
        self.assertEqual(first["frames"], 40)
        times, thumbs = takes.thumbnails(first)
        self.assertEqual(times, [0.0, 1.0])
        self.assertEqual(thumbs.shape, (2, takes.VIEW_W * takes.VIEW_H))

    def test_cut_times_are_both_ends_of_each_change(self):
        value = {"spans": [[1.0, 1.5, "dissolve"], [4.0, 4.1, "cut"]]}
        self.assertEqual(takes.cut_times(value), [1.0, 1.5, 4.0, 4.1])
        self.assertEqual(takes.summary(value), {"spans": 2, "seconds": 0.6, "dissolve": 1, "cut": 1})


class CrashZoomTests(unittest.TestCase):
    def test_a_crash_zoom_between_two_steady_views_is_cut(self):
        # A crash zoom is one picture scaled 3.5 times in 0.4 s. The shot scan's gradual-change rule (shots.slow_cuts,
        # the whip-pan rule: a big change between two steady sides) cuts it on both sides, so the one-take scan does not
        # look for it again.
        big = _texture(21, shots.SLOW_H * 8, shots.SLOW_W * 8)

        def zoomed(factor: float) -> np.ndarray:
            rows, cols = int(big.shape[0] / factor), int(big.shape[1] / factor)
            top, left = (big.shape[0] - rows) // 2, (big.shape[1] - cols) // 2
            ys = top + (np.arange(shots.SLOW_H) * rows / shots.SLOW_H).astype(int)
            xs = left + (np.arange(shots.SLOW_W) * cols / shots.SLOW_W).astype(int)
            return big[np.ix_(ys, xs)]
        rng = np.random.default_rng(21)
        samples = [zoomed(1.0)] * 10 + [zoomed(1.6), zoomed(2.6)] + [zoomed(3.5)] * 10   # 5 a second
        raw = np.clip(np.rint(np.stack([s + rng.normal(0, 1, s.shape) for s in samples])), 0, 255).astype(np.uint8)
        cuts = shots.slow_cuts(raw.tobytes(), len(samples) / shots.SLOW_FPS)
        self.assertEqual(len(cuts), 2, cuts)
        self.assertLess(cuts[0], 2.0)
        self.assertGreater(cuts[1], 2.4)


@unittest.skipUnless(FFMPEG, "needs FFmpeg")
class RealVideoTests(unittest.TestCase):
    def test_a_dissolve_and_a_fade_out_decoded_by_ffmpeg(self):
        # 2 s of a test card, a 0.6 s cross-dissolve into a slow Mandelbrot zoom, then a 0.4 s fade to black at 4.2 s.
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            video = folder / "clip.mkv"
            graph = "[0:v][1:v]xfade=transition=fade:duration=0.6:offset=2,fade=t=out:st=4.2:d=0.4,format=yuv420p[v]"
            subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=30:duration=3",
                            "-f", "lavfi", "-i", "mandelbrot=size=320x180:rate=30,trim=duration=3,setpts=PTS-STARTPTS",
                            "-filter_complex", graph, "-map", "[v]", "-c:v", "ffv1", str(video)], check=True, capture_output=True)
            value = takes.scan(video, ffmpeg=Path(FFMPEG), cache=folder / "take_scan.json", identity=takes.identity_of(video),
                               duration=5.0)
        found = takes.spans(value)
        self.assertTrue(_inside(found, 2.0, 2.6, "dissolve"), found)
        self.assertTrue(_inside(found, 4.2, 5.0, "fade"), found)
        self.assertFalse(_inside(found, 0.3, 1.7), found)
        self.assertEqual(value["frames"], 150)


class SameViewTests(unittest.TestCase):
    @staticmethod
    def _value(pictures: list[np.ndarray]) -> dict:
        rows = [p.reshape(takes.VIEW_H, H // takes.VIEW_H, takes.VIEW_W, W // takes.VIEW_W).mean(axis=(1, 3)) for p in pictures]
        import base64
        data = np.clip(np.rint(np.stack(rows)), 0, 255).astype(np.uint8).tobytes()
        return {"spans": [], "views": {"every": 1.0, "size": [takes.VIEW_W, takes.VIEW_H], "count": len(rows),
                                       "data": base64.b64encode(data).decode("ascii")}}

    def test_two_uploads_of_one_shot_are_one_view(self):
        one, two, three = _texture(11), _texture(12), _texture(13)
        # src_a: shot 0 = one (0-4 s), shot 1 = two (5-9 s); src_b: shot 0 = three, shot 1 = one again, uploaded a
        # second time: re-encoded, a little darker and with a stronger contrast.
        moved = np.clip(one * 1.1 - 12 + np.random.default_rng(14).normal(0, 3, one.shape), 0, 255)
        a = self._value([one] * 5 + [two] * 5)
        b = self._value([three] * 5 + [moved] * 5)
        views = takes.same_views({"src_a": ([4.5], a), "src_b": ([4.5], b)})
        self.assertIn(("src_b", 1), views.get(("src_a", 0), ()))
        self.assertIn(("src_a", 0), views.get(("src_b", 1), ()))
        self.assertNotIn(("src_b", 0), views.get(("src_a", 0), ()))
        self.assertNotIn(("src_a", 1), views)

    def test_the_plan_never_swaps_a_repeat_for_the_same_view(self):
        # src_02's only shot shows the same view as src_01's first shot (the same footage uploaded twice).
        first = matcher.Source("src_01", 60.0, (20.0, 40.0))
        twin = matcher.Source("src_02", 20.0, ())
        views = {("src_01", 0): (("src_02", 0),), ("src_02", 0): (("src_01", 0),)}
        scenes = [matcher.Scene("sc_001", 0.0, 6.0, (matcher.Ref("src_01", 0.0, 6.0),)),
                  matcher.Scene("sc_002", 6.0, 12.0, (matcher.Ref("src_02", 0.0, 6.0),))]
        planned = matcher.plan(scenes, [first, twin], views)
        shown = [(piece.source_id, (first if piece.source_id == "src_01" else twin).shot((piece.start + piece.end) / 2))
                 for _, pieces, _ in planned for piece in pieces]
        self.assertIn(("src_01", 0), shown)
        self.assertNotIn(("src_02", 0), shown, shown)
        # Without the view link the citation would have been used.
        plain = matcher.plan(scenes, [first, twin])
        self.assertIn("src_02", [piece.source_id for _, pieces, _ in plain for piece in pieces])


class BreaksInThePlanTests(unittest.TestCase):
    def test_no_slice_shows_a_dissolve_inside_a_shot(self):
        # One 30 s shot with a dissolve at 10.0-10.7 s: slices stay out of it (and SHOT_MARGIN around it).
        source = matcher.Source("src_01", 30.0, (10.0, 10.7), breaks=((10.0, 10.7),))
        self.assertEqual(source.windows, ((0.0, 9.88), (10.82, 30.0)))
        planned = matcher.plan([matcher.Scene("sc_001", 0.0, 20.0, (matcher.Ref("src_01", 0.0, 30.0),))], [source])
        for _, pieces, _ in planned:
            for piece in pieces:
                self.assertFalse(piece.start < 10.7 + 0.12 and piece.end > 10.0 - 0.12, piece)

    def test_clean_windows_lose_their_breaks_too(self):
        source = matcher.Source("src_01", 30.0, (), clean=((2.0, 20.0),), breaks=((8.0, 8.5),))
        self.assertEqual(source.windows, ((2.0, 7.88), (8.62, 20.0)))

    def test_continuity_reports_a_slice_across_a_change(self):
        plan = {"scenes": [{"scene_id": "sc_001", "slices": [
            {"source_id": "src_01", "start": 8.0, "end": 12.0, "at": 0.0},
            {"source_id": "src_02", "start": 0.0, "end": 3.0, "at": 4.0}]}]}
        report = continuity.analyse(plan, {"src_01": [10.0, 10.7], "src_02": []},
                                    breaks={"src_01": [(10.0, 10.7, "dissolve")]})
        self.assertEqual(report["summary"]["crossed"], 1)
        self.assertEqual(report["crossed"][0]["kind"], "dissolve")
        self.assertFalse(report["summary"]["smooth"])
        labels = [label for _, label in continuity.problem_times(report)]
        self.assertTrue(any("dissolve inside src_01" in label for label in labels), labels)
        # A slice that only ends on the change is not across it.
        edge = {"scenes": [{"scene_id": "sc_001", "slices": [{"source_id": "src_01", "start": 6.0, "end": 10.0, "at": 0.0}]}]}
        self.assertEqual(continuity.analyse(edge, {"src_01": [10.0, 10.7]},
                                            breaks={"src_01": [(10.0, 10.7, "dissolve")]})["summary"]["crossed"], 0)

    def test_continuity_counts_two_shots_of_one_view_as_one(self):
        plan = {"scenes": [{"scene_id": "sc_001", "slices": [
            {"source_id": "src_01", "start": 0.0, "end": 3.0, "at": 0.0},
            {"source_id": "src_03", "start": 0.0, "end": 3.0, "at": 3.0},
            {"source_id": "src_02", "start": 0.0, "end": 3.0, "at": 6.0},
            {"source_id": "src_01", "start": 30.0, "end": 33.0, "at": 9.0}]}]}
        cuts = {"src_01": [20.0], "src_02": [], "src_03": []}
        views = {("src_01", 0): [("src_02", 0)], ("src_02", 0): [("src_01", 0)]}
        report = continuity.analyse(plan, cuts, views=views)
        self.assertEqual(report["summary"]["splits"], 1, report)
        self.assertTrue(report["splits"][0]["view"])
        # Straight after it, the same view is a jump.
        jump = {"scenes": [{"scene_id": "sc_001", "slices": [
            {"source_id": "src_01", "start": 0.0, "end": 3.0, "at": 0.0},
            {"source_id": "src_02", "start": 5.0, "end": 8.0, "at": 3.0}]}]}
        report = continuity.analyse(jump, cuts, views=views)
        self.assertEqual(report["summary"]["jump_cuts"], 1)
        self.assertTrue(report["jump_cuts"][0]["view"])


if __name__ == "__main__":
    unittest.main()
