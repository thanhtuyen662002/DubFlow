"""ADR-0076: the ingest scan finds, once per source, what a clean film never shows (flashes, fades, transitions,
jumps, stepped time-lapse, marks that stay put, faces that fill the framed picture)."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from engine.dubflow.docu import clean, ingest

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")
FPS = 25.0


def _texture(seed: int, shift: float = 0.0) -> np.ndarray:
    """An 18 × 32 thumbnail of a smooth textured scene, moved ``shift`` thumbnail pixels sideways."""
    rng = np.random.default_rng(seed)
    waves = rng.uniform(0.15, 0.6, size=(3, 2))
    ys, xs = np.mgrid[0:ingest.TINY_H, 0:ingest.TINY_W].astype(np.float32)
    image = np.full((ingest.TINY_H, ingest.TINY_W), 110.0, np.float32)
    for (fx, fy), phase in zip(waves, (0.0, 1.3, 2.1)):
        image += 35 * np.sin((xs + shift) * fx + ys * fy + phase)
    return np.clip(image, 0, 255)


def _scene(seed: int, frames: int, pan: float = 0.05) -> list[np.ndarray]:
    return [_texture(seed, pan * index) for index in range(frames)]


def _kinds(thumbs: list[np.ndarray], cuts=()) -> list[tuple[float, float, str]]:
    y, s, d = ingest.signals(thumbs)
    return [(a, b, kind) for a, b, kind in ingest.spans(ingest.events(y, s, d, FPS, cuts), FPS, len(thumbs) / FPS)]


class EventTests(unittest.TestCase):
    def test_a_steady_pan_and_a_dark_textured_night_are_left_alone(self):
        self.assertEqual(_kinds(_scene(1, 200)), [])
        night = [np.clip(frame * 0.25, 0, 255) for frame in _scene(2, 200)]
        self.assertGreater(float(np.mean([frame.std() for frame in night])), ingest.FLAT_STD)
        self.assertEqual(_kinds(night), [], "a dark scene with detail is footage, not a fade")

    def test_a_fade_to_black_bans_the_black_and_its_ramp(self):
        scene = _scene(3, 100)
        ramp = [scene[-1] * (1 - k / 20) for k in range(1, 21)]
        black = [np.zeros((ingest.TINY_H, ingest.TINY_W), np.float32)] * 30
        found = _kinds(scene + ramp + black + _scene(4, 100))
        flat = [item for item in found if item[2] == "flat"]
        self.assertEqual(len(flat), 1, found)
        start, end, _kind = flat[0]
        # The black run is 4.8-6.0 s; the fade starts at 4.0 s.
        self.assertLess(start, 4.6)
        self.assertGreaterEqual(end, 6.0)
        self.assertGreater(start, 3.0, "the steady scene before the fade stays usable")

    def test_a_white_end_card_is_flat(self):
        card = [np.full((ingest.TINY_H, ingest.TINY_W), 250.0, np.float32)] * 50
        found = _kinds(_scene(5, 75) + card)
        self.assertEqual([item[2] for item in found], ["flat"])

    def test_a_flash_frame_and_a_dip(self):
        scene = _scene(6, 120)
        flashed = list(scene)
        flashed[60] = np.clip(scene[60] + 90, 0, 255)
        self.assertEqual([item[2] for item in _kinds(flashed)], ["flash"])
        dipped = list(scene)
        for index in (80, 81, 82):
            dipped[index] = scene[index] * 0.3
        self.assertIn("dip", [item[2] for item in _kinds(dipped)])

    def test_a_jump_inside_a_shot_but_not_at_its_cut(self):
        thumbs = _scene(7, 100) + _scene(8, 100)
        found = _kinds(thumbs)
        self.assertIn("jump", [item[2] for item in found])
        self.assertNotIn("jump", [item[2] for item in _kinds(thumbs, cuts=(4.0,))], "a cut is not a jump")

    def test_a_short_transition_between_steady_stretches(self):
        before, after = _scene(9, 100), _scene(10, 100)
        # A 0.4 s zoom blur: ten frames each far from the one before, then the scene settles.
        blur = [_texture(100 + k) for k in range(10)]
        found = _kinds(before + blur + after, cuts=())
        transitions = [item for item in found if item[2] == "transition"]
        self.assertTrue(transitions, found)
        self.assertTrue(all(3.5 <= item[0] and item[1] <= 4.9 for item in transitions), transitions)

    def test_a_stepped_time_lapse_is_judder_and_a_fast_smooth_one_is_not(self):
        stepped = []
        for step in range(70):
            stepped += [_texture(200 + step)] + [_texture(200 + step)] * 2
        found = _kinds(_scene(11, 50) + stepped)
        self.assertIn("judder", [item[2] for item in found])
        smooth = _scene(12, 200, pan=1.0)
        self.assertNotIn("judder", [item[2] for item in _kinds(smooth)])

    def test_the_signal_round_trips_and_banned_reads_it(self):
        thumbs = _scene(13, 75) + [np.full((ingest.TINY_H, ingest.TINY_W), 250.0, np.float32)] * 25
        y, s, d = ingest.signals(thumbs)
        packed = ingest.pack(y, s, d)
        y2, s2, d2 = ingest.unpack(packed, len(thumbs))
        self.assertLess(float(np.abs(y - y2).max()), 0.51)
        self.assertLess(float(np.abs(np.minimum(d, 127.5) - d2).max()), 0.26)
        value = {"frames": len(thumbs), "duration": len(thumbs) / FPS, "signal": packed}
        self.assertEqual([item[2] for item in ingest.banned(value)], ["flat"])
        self.assertEqual(ingest.banned(None), [])
        self.assertEqual(ingest.union([[1.0, 2.0, "flash"], [1.9, 3.0, "jump"], [5.0, 6.0]]), [(1.0, 3.0), (5.0, 6.0)])


def _frame(seed: int, mark: bool = True) -> np.ndarray:
    """A 216 × 384 grey frame of a random scene, with a fixed white mark in the top-right corner."""
    rng = np.random.default_rng(seed)
    small = rng.integers(20, 230, size=(28, 49)).astype(np.uint8)
    # Blocks of the scene land somewhere else in every look: only the mark's edges stay put.
    offset = int(rng.integers(0, 8))
    frame = np.ascontiguousarray(np.kron(small, np.ones((8, 8), np.uint8))[offset:offset + 216, offset:offset + 384])
    if mark:
        frame[10:30, 330:370] = 40
        frame[14:26, 334:366] = 235
    return frame


class MarkTests(unittest.TestCase):
    def test_a_corner_logo_that_stays_while_the_picture_changes(self):
        counter = ingest.MarkCounter()
        for seed in range(12):
            for _ in range(3):
                counter.add(_frame(seed))
        marks, looks = counter.result()
        self.assertEqual(looks, 12)
        self.assertEqual(len(marks), 1, marks)
        x, y, w, h = marks[0]
        self.assertLessEqual(x, 330 / 384)
        self.assertGreaterEqual(x + w, 370 / 384)
        self.assertLessEqual(y, 10 / 216)
        self.assertGreaterEqual(y + h, 30 / 216)

    def test_no_marks_from_few_looks_or_a_clean_source(self):
        counter = ingest.MarkCounter()
        for _ in range(30):
            counter.add(_frame(1))
        self.assertEqual(counter.result(), ([], 1), "one look (a still camera) says nothing about marks")
        counter = ingest.MarkCounter()
        for seed in range(12):
            counter.add(_frame(seed, mark=False))
        self.assertEqual(counter.result()[0], [])

    def test_bar_edges_and_a_still_cameras_scene_are_not_marks(self):
        mask = np.zeros((216, 384), bool)
        mask[20, :] = True  # a letterbox bar's edge: a line across the frame
        self.assertEqual(ingest.boxes(mask), [])
        mask = np.zeros((216, 384), bool)
        mask[::3, ::3] = True  # a whole scene held still
        self.assertEqual(ingest.boxes(mask), [])

    def test_a_crop_keeps_a_mark_out(self):
        scan = {"frame": [960, 540], "samples": [[float(t) / 2, []] for t in range(40)], "pictures": []}
        windows = clean.runs(scan, [], 20.0, marks=[[0.86, 0.04, 0.1, 0.1]])
        self.assertTrue(windows)
        for start, end, zoom, x, y, size in windows:
            self.assertGreater(zoom, 1.0)
            self.assertLessEqual(x + size, 0.86 + 1e-6)
        banned = clean.runs(scan, [], 20.0, blocked=[[8.0, 10.0]])
        self.assertTrue(all(end <= 8.0 or start >= 10.0 for start, end, *_ in banned), banned)
        self.assertNotEqual(clean.windows_key({}, [], 20.0, 1.3, [], [[0.86, 0.04, 0.1, 0.1]]),
                            clean.windows_key({}, [], 20.0, 1.3, []))


class FaceTests(unittest.TestCase):
    def test_a_face_counts_as_the_film_frames_it(self):
        # A face 8 % of the frame's height, right of centre.
        scan = {"analysed": [640, 360], "samples": [[float(t), 1, 0.08, 0.9, 0.7] for t in range(10, 15)]}
        self.assertEqual(ingest.faces_in_view(scan), [], "under a tenth of the whole frame")
        zoomed = [[0.0, 30.0, 1.3, 0.2, 0.1, 0.77]]
        self.assertEqual(ingest.faces_in_view(scan, zoomed), [(9.0, 15.0)], "a 1.3x crop makes it a tenth")
        aside = [[0.0, 30.0, 1.3, 0.0, 0.1, 0.6]]
        self.assertEqual(ingest.faces_in_view(scan, aside), [], "a crop that leaves the face out does not show it")
        self.assertEqual(ingest.faces_in_view(None), [])


class ScanTests(unittest.TestCase):
    def test_the_scan_is_made_once_and_cached(self):
        calls = []

        def frames(ffmpeg, video):
            calls.append(video)
            for seed in range(6):
                for _ in range(ingest.MARK_EVERY * 2):
                    yield _frame(seed)
        with TemporaryDirectory() as temp:
            video = Path(temp) / "a.mp4"
            video.write_bytes(b"v")
            cache = Path(temp) / ingest.FRAME_SCAN
            identity = ingest.identity_of(video)
            value = ingest.scan(video, ffmpeg=Path("ffmpeg"), cache=cache, identity=identity, duration=12.0,
                                frame_source=frames, timer=lambda ffmpeg, video: None)
            self.assertEqual(value["frames"], 300)
            self.assertAlmostEqual(value["fps"], 25.0)
            again = ingest.scan(video, ffmpeg=Path("ffmpeg"), cache=cache, identity=identity, duration=12.0,
                                frame_source=frames, timer=lambda ffmpeg, video: None)
            self.assertEqual(len(calls), 1)
            self.assertEqual(again["signal"], value["signal"])
            self.assertIsNone(ingest.load(cache, {**identity, "size": 2}))


class TimingTests(unittest.TestCase):
    def test_frames_are_timed_by_their_own_clock(self):
        # 6000 frames at 60 fps in a container 0.25 s longer (an audio tail): frames / duration would say 59.85 fps and
        # put frame 5033 at 84.10 s instead of 83.88 s.
        steady = ingest.timing(6000, [n / 60 for n in range(6000)], 100.25)
        self.assertEqual((steady["start"], steady["fps"], "times" in steady), (0.0, 60.0, False))
        self.assertAlmostEqual(float(ingest.times_of({"frames": 6000, **steady})[5033]), 83.883, places=3)
        self.assertEqual(ingest.timing(6000, None, 100.25), {"start": 0.0, "fps": 59.8504})
        self.assertEqual(ingest.timing(5999, [n / 60 for n in range(6000)], 100.25)["start"], 0.0)
        # A variable rate keeps every frame's time.
        uneven = [n / 30 for n in range(300)] + [10 + n / 60 for n in range(1, 301)]
        varied = ingest.timing(600, uneven, 15.0)
        self.assertIn("times", varied)
        self.assertAlmostEqual(float(ingest.times_of({"frames": 600, **varied})[450]), 10 + 151 / 60, places=3)

    def test_a_cut_is_found_at_its_frame_whatever_the_rate_guess(self):
        thumbs = _scene(20, 120) + _scene(21, 120)
        y, s, d = ingest.signals(thumbs)
        value = {"frames": 240, "duration": 8.25, "start": 0.0, "fps": 30.0, "signal": ingest.pack(y, s, d)}
        self.assertEqual(ingest.banned(value, [4.0]), [], "the cut at 4.0 s is frame 120 at 30 fps")
        self.assertEqual([kind for *_span, kind in ingest.banned(value)], ["jump"])
        start, end, _kind = ingest.banned(value)[0]
        self.assertLess(start, 4.0)
        self.assertGreater(end, 4.0)


@unittest.skipUnless(FFMPEG, "needs FFmpeg")
class MediaTests(unittest.TestCase):
    def test_a_real_clip_with_a_flash_and_a_corner_logo(self):
        with TemporaryDirectory() as temp:
            video = Path(temp) / "clip.mp4"
            subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=8",
                            "-vf", "drawbox=x=560:y=12:w=60:h=30:color=white:t=fill,"
                                   "drawbox=x=0:y=0:w=640:h=360:color=white:t=fill:enable='eq(n,100)'",
                            "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", str(video)], check=True, capture_output=True)
            value = ingest.scan(video, ffmpeg=Path(FFMPEG), cache=Path(temp) / ingest.FRAME_SCAN,
                                identity=ingest.identity_of(video), duration=8.0)
            self.assertEqual(value["frames"], 200)
            # The rate comes from the frames' own times, not the container's duration.
            self.assertEqual((value["start"], value["fps"], "times" in value), (0.0, 25.0, False))
            found = ingest.banned(value)
            self.assertTrue(any(kind in ("flash", "flat") and start <= 4.0 <= end for start, end, kind in found), found)


if __name__ == "__main__":
    unittest.main()
