"""ADR-0063: how sharp and how steady a source looks (``look``) and the film's blur check (``filmqa``)."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from engine.dubflow.docu import filmqa, look


def _texture(seed: int = 3, size: tuple[int, int] = (540, 960)) -> np.ndarray:
    """A sharp synthetic frame: random 11 px tiles of flat grey with hard edges (like rooftops and girders), off the codec's
    8 px grid."""
    rng = np.random.default_rng(seed)
    small = rng.integers(20, 235, size=(size[0] // 11 + 1, size[1] // 11 + 1)).astype(np.float32)
    return np.kron(small, np.ones((11, 11), np.float32))[: size[0], : size[1]]


def _blur(image: np.ndarray, radius: int) -> np.ndarray:
    """A box blur over (2 * radius + 1) pixels each way."""
    out = image.astype(np.float32)
    for axis in (0, 1):
        padded = np.pad(out, [(radius, radius) if a == axis else (0, 0) for a in range(2)], mode="edge")
        summed = np.cumsum(padded, axis=axis, dtype=np.float64)
        summed = np.concatenate([np.zeros_like(summed.take([0], axis=axis)), summed], axis=axis)
        width = 2 * radius + 1
        out = ((summed.take(range(width, summed.shape[axis]), axis=axis) - summed.take(range(0, summed.shape[axis] - width), axis=axis))
               / width).astype(np.float32)
    return out


def _blocky(image: np.ndarray) -> np.ndarray:
    """Every 8x8 block flattened to its mean, like a starved encoder."""
    h, w = (image.shape[0] // 8) * 8, (image.shape[1] // 8) * 8
    blocks = image[:h, :w].reshape(h // 8, 8, w // 8, 8).mean(axis=(1, 3))
    return np.kron(blocks, np.ones((8, 8), np.float32))


class MeasureTests(unittest.TestCase):
    def test_blur_widens_edges_and_lowers_detail(self):
        sharp = _texture().astype(np.uint8)
        soft = _blur(_texture(), 2).astype(np.uint8)
        sharp_width, count = look.edge_width(sharp)
        soft_width, _ = look.edge_width(soft)
        self.assertGreater(count, look.MIN_EDGES)
        self.assertLess(sharp_width, 2.0)
        self.assertGreater(soft_width, sharp_width + 1.5)
        self.assertGreater(look.texture_and_blocks(sharp)[0], look.texture_and_blocks(soft)[0])

    def test_a_flat_frame_has_no_edge_width(self):
        width, count = look.edge_width(np.full((540, 960), 128, np.uint8))
        self.assertIsNone(width)
        self.assertEqual(count, 0)

    def test_eight_pixel_blocks_are_found(self):
        smooth = _blur(np.random.default_rng(5).integers(0, 255, (544, 960)).astype(np.float32), 6) * 3 - 200
        smooth = np.clip(smooth, 0, 255)
        _tex, clean_blocks = look.texture_and_blocks(smooth.astype(np.uint8))
        _tex, blocks = look.texture_and_blocks(_blocky(smooth).astype(np.uint8))
        self.assertLess(clean_blocks, 1.3)
        self.assertGreater(blocks, look.BLOCKY)

    def test_shift_reads_a_pan(self):
        frame = _texture(9)
        moved = np.roll(frame, -24, axis=1)
        dx, dy = look.shift(look.thumbnail(frame), look.thumbnail(moved))
        self.assertAlmostEqual(dx, -24 / frame.shape[1], delta=0.02)
        self.assertAlmostEqual(dy, 0.0, delta=0.02)


class ScanTests(unittest.TestCase):
    def test_scan_is_cached_by_identity_and_judges_windows(self):
        sharp = _texture().astype(np.uint8)
        soft = _blur(_texture(), 3).astype(np.uint8)
        frames = [sharp] * 6 + [soft] * 4

        def source(ffmpeg, video, fps, width):
            yield from frames

        with TemporaryDirectory() as temp:
            cache = Path(temp) / "look_scan.json"
            identity = {"recipe": look.LOOK_RECIPE, "video": "v"}
            value = look.scan(Path("v.mp4"), ffmpeg=Path("ffmpeg"), cache=cache, identity=identity, frame_source=source)
            self.assertEqual(len(value["samples"]), 10)
            self.assertEqual(value["analysed"], [960, 540])
            again = look.scan(Path("v.mp4"), ffmpeg=Path("ffmpeg"), cache=cache, identity=identity,
                              frame_source=lambda *args: iter(()))
            self.assertEqual(again["samples"], value["samples"], "the cache answers while the video is unchanged")
            self.assertIsNone(look.load(cache, {**identity, "video": "other"}))
            # A 960 px source fills 1920 px: twice upscaled, soft whatever its pixels say.
            self.assertTrue(look.window_quality(value, 0.0, 5.0, None, [960, 540])["soft"])
            # Seen as if it were 1080p (the same pixels from a 1920 px source), the sharp part passes and the blurred
            # part is softer than its own source.
            value["analysed"] = [1920, 1080]
            good = look.window_quality(value, 0.0, 5.0, [0.0, 0.0, 1.0], [1920, 1080])
            self.assertFalse(good["soft"], good)
            bad = look.window_quality(value, 6.0, 9.0, [0.0, 0.0, 1.0], [1920, 1080])
            self.assertTrue(bad["soft"], bad)
            self.assertTrue(any("edge" in reason or "softer" in reason for reason in bad["reasons"]), bad)

    def test_upscale_counts_the_crop(self):
        self.assertEqual(look.upscale([1920, 1080], [0, 0, 1.0]), 1.0)
        self.assertAlmostEqual(look.upscale([1920, 1080], [0.1, 0.1, 0.77]), 1.299, places=2)
        self.assertEqual(look.upscale([1280, 720], None), 1.5)
        self.assertTrue(look.window_quality(None, 0, 4, [0.1, 0.1, 0.8], [1280, 720])["soft"], "1.88x upscale")
        self.assertFalse(look.window_quality(None, 0, 4, [0.1, 0.1, 0.8], [3840, 2160])["soft"])


class FilmBlurTests(unittest.TestCase):
    def test_frame_look_tells_sharp_soft_and_blocky(self):
        sharp = np.kron(_texture(4, (270, 480)), np.ones((4, 4), np.float32))[:1080, :1920]
        sharp = np.clip(sharp + np.random.default_rng(1).normal(0, 6, sharp.shape), 0, 255)
        soft = _blur(sharp, 3)
        a, b, c = filmqa.frame_look(sharp.astype(np.uint8)), filmqa.frame_look(soft.astype(np.uint8)), \
            filmqa.frame_look(_blocky(soft).astype(np.uint8))
        self.assertGreater(a[0], b[0], "sharpness")
        self.assertGreater(a[1], b[1], "detail")
        self.assertLess(b[2], filmqa.BLOCKY_FILM)
        self.assertGreater(c[2], filmqa.BLOCKY_FILM)

    def test_judge_flags_blocks_soft_frames_and_soft_slices(self):
        fps = filmqa.FPS
        samples = []
        for n in range(6 * fps):  # slice one: 0-3 s; slice two: 3-6 s
            t = n / fps
            sharp, detail, blocks = 0.60, 14.0, 1.05
            if 2.0 <= t < 2.5:  # the encoder starves: detail and sharpness drop, 8-px blocks show (Tập 3 at 7:28)
                sharp, detail, blocks = 0.52, 5.0, 2.05
            if 1.0 <= t < 1.2:  # a soft moment without blocks
                sharp, detail, blocks = 0.53, 6.0, 1.1
            samples.append([round(t, 3), sharp, detail, blocks])
        spans = [(0.0, 3.0), (3.0, 6.0)]
        found = filmqa.judge_blur(samples, spans)
        kinds = [(item["kind"], round(item["start"], 1)) for item in found["intervals"]]
        self.assertEqual(kinds, [("soft", 1.0), ("blocky", 2.0)])
        self.assertEqual(found["slices"], [])
        # A whole slice far less sharp than the film is reported as a soft slice.
        dull = [[t, 0.50 if t >= 3.0 else s, d, b] for t, s, d, b in samples]
        more = dull + [[6.0 + n / fps, 0.62, 14.0, 1.0] for n in range(3 * fps)]
        slices = filmqa.judge_blur(more, spans + [(6.0, 9.0)])["slices"]
        self.assertEqual([item["start"] for item in slices], [3.0])
        # Skipped spans (the map, data slides) are not judged.
        self.assertEqual(filmqa.judge_blur(samples, spans, skip=[[1.9, 2.6], [0.9, 1.3]])["intervals"], [])


if __name__ == "__main__":
    unittest.main()
