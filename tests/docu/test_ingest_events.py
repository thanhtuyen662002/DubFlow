"""ingest.events, whose frame-by-frame loops were most of a re-plan (#1289), against a frozen copy of the loops it
replaced: the same events, in the same order, on signals built to hold every kind of event."""
from __future__ import annotations

from typing import Any, Sequence
import unittest

import numpy as np

from engine.dubflow.docu import ingest


# The events() of 1.2.38, kept here verbatim (constants from the module) as the reference.
def old_events(y: Any, s: Any, d: Any, fps: float, cuts: Sequence[float] = (), times: Any = None
           ) -> list[tuple[int, int, str]]:
    """(first frame, last frame, kind) of every flat run with its fade, flash, dip, jump, transition and judder.
    ``times``: each frame's source time (``timing``), to find the cuts' frames; by default frame i is at i / fps."""
    import numpy as np

    count = len(y)
    if count < 3 or fps <= 0:
        return []
    found: list[tuple[int, int, str]] = []
    at_cut = np.zeros(count, bool)
    for cut in cuts:
        # The first frame shown at or after the cut (half a frame early: scdet's time is that frame's own).
        frame = (int(np.searchsorted(times, float(cut) - 0.5 / fps)) if times is not None
                 else int(round(float(cut) * fps)))
        at_cut[max(0, frame - ingest.CUT_FRAMES):max(0, frame + ingest.CUT_FRAMES + 1)] = True
    flat = (s < ingest.FLAT_STD) & ((y < ingest.DARK_Y) | (y > ingest.WHITE_Y))
    reach = int(round(ingest.FADE * fps))
    for first, last in ingest._runs(flat):
        level = float(np.median(y[first:last + 1]))
        # The ramp into the run: going back, frames that get flatter and closer to its level towards it.
        low = first
        while low > 0 and first - low < reach and s[low - 1] <= s[low] * 1.05 + 0.5 + (ingest.FLAT_STD if low == first else 0) \
                and abs(y[low - 1] - level) > abs(y[low] - level) - 1.0 and d[low] > 0.3:
            low -= 1
        high = last
        while high < count - 1 and high - last < reach and s[high + 1] <= s[high] * 1.05 + 0.5 + (ingest.FLAT_STD if high == last else 0) \
                and abs(y[high + 1] - level) > abs(y[high] - level) - 1.0 and d[high + 1] > 0.3:
            high += 1
        found.append((low, high, "flat"))
    widest = max(1, int(round(ingest.FLASH_MAX * fps)))
    for width in range(1, widest + 1):
        for first in range(1, count - width):
            left, right = y[first - 1], y[first + width]
            if abs(left - right) > ingest.FLASH_SIDES:
                continue
            off = y[first:first + width] - (left + right) / 2
            if (off > ingest.FLASH).all():
                found.append((first, first + width - 1, "flash"))
            elif (off < -ingest.FLASH).all():
                found.append((first, first + width - 1, "dip"))
    # A jump into or out of a flat run, a flash or a dip is that event's own edge.
    edged = np.zeros(count + 1, bool)
    for first, last, _kind in found:
        edged[first:last + 2] = True
    half = max(1, int(round(fps / 2)))
    around = np.array([np.median(d[max(1, i - half):i + half + 1]) for i in range(count)], np.float32)
    for index in range(1, count):
        if d[index] >= ingest.JUMP and d[index] >= ingest.JUMP_RATIO * max(float(around[index]), 1.0) and not at_cut[index] \
                and not edged[index]:
            found.append((index, index, "jump"))
    span = max(3, int(round(2 * fps)))
    calm = np.array([np.median(np.concatenate([d[max(1, i - span):max(1, i - 3)], d[i + 3:i + span]]) if count > 6 else [0.0])
                     for i in range(count)], np.float32)
    fast = d >= np.maximum(ingest.TRANSITION_D, ingest.TRANSITION_RATIO * calm)
    longest = ingest.TRANSITION_MAX * fps
    for first, last in ingest._runs(fast):
        if ingest.TRANSITION_FRAMES <= last - first + 1 <= longest:
            found.append((first, last, "transition"))
    second = max(2, int(round(fps)))
    for first in range(1, count - second + 1, max(1, second // 2)):
        if at_cut[first:first + second].any():
            continue
        window = d[first:first + second]
        if int((window >= ingest.STEP_D).sum()) >= ingest.JUDDER_STEPS and int((window < ingest.STILL_D).sum()) >= ingest.JUDDER_STILL * second:
            found.append((first, first + second - 1, "judder"))
    return found


def signal(seed: int, count: int, fps: float) -> tuple[Any, Any, Any]:
    """Grey-thumbnail signals with flat runs and fades, flashes, dips, jumps, transitions and judder, at the byte steps
    ``ingest.unpack`` gives (float32)."""
    rng = np.random.default_rng(seed)
    y = np.clip(110 + np.cumsum(rng.normal(0, 1.5, count)), 20, 235)
    s = np.clip(30 + rng.normal(0, 4, count), 0, 127)
    d = np.abs(rng.normal(1.5, 1.2, count))
    for _ in range(count // 200):
        at = int(rng.integers(5, count - 40))
        kind = int(rng.integers(0, 6))
        width = int(rng.integers(1, max(2, int(0.5 * fps))))
        if kind == 0:  # a flash or a dip
            y[at:at + width] += rng.choice([-1, 1]) * rng.uniform(26, 60)
        elif kind == 1:  # a fade to black and back
            y[at:at + 3 * width] = rng.uniform(2, 15)
            s[at:at + 3 * width] = rng.uniform(0, 3)
        elif kind == 2:  # a jump
            d[at] = rng.uniform(20, 60)
        elif kind == 3:  # a transition
            d[at:at + width + 3] = rng.uniform(8, 30)
        elif kind == 4:  # judder
            d[at:at + int(fps)] = np.where(np.arange(int(fps)) % 3 == 0, rng.uniform(4, 12), 0.1)
        else:  # a white flat run
            y[at:at + width] = rng.uniform(245, 255)
            s[at:at + width] = 0.5
    y = np.clip(np.round(y), 0, 255)
    s, d = np.clip(np.round(s * 2), 0, 255) / 2, np.clip(np.round(d * 2), 0, 255) / 2
    return y.astype(np.float32), s.astype(np.float32), d.astype(np.float32)


class EventsTests(unittest.TestCase):
    def test_the_same_events_as_the_frame_loops(self) -> None:
        kinds: set[str] = set()
        for seed, count, fps in ((1, 3000, 25.0), (2, 4000, 59.94), (3, 1500, 30.0), (4, 9, 25.0), (5, 40, 60.0),
                                 (6, 2500, 23.976)):
            y, s, d = signal(seed, count, fps)
            cuts = sorted(float(t) for t in np.random.default_rng(seed).uniform(0, count / fps, count // 300))
            for times in (None, np.arange(count) / fps + 0.013):
                with self.subTest(seed=seed, times=times is not None):
                    found = ingest.events(y, s, d, fps, cuts, times)
                    self.assertEqual(found, old_events(y, s, d, fps, cuts, times))
                    kinds |= {kind for *_, kind in found}
        self.assertEqual(kinds, {"flat", "flash", "dip", "jump", "transition", "judder"})

    def test_window_medians_match_one_window_at_a_time(self) -> None:
        d = np.abs(np.random.default_rng(7).normal(2, 2, 997)).astype(np.float32)
        for half in (1, 12, 30):
            got = ingest._window_medians(d, len(d), lambda i: (max(1, i - half), i + half + 1), rows=128)
            want = np.array([np.median(d[max(1, i - half):i + half + 1]) for i in range(len(d))], np.float32)
            self.assertTrue(np.array_equal(got, want), half)
        span = 50
        got = ingest._window_medians(d, len(d), lambda i: (max(1, i - span), max(1, i - 3)), lambda i: (i + 3, i + span))
        want = np.array([np.median(np.concatenate([d[max(1, i - span):max(1, i - 3)], d[i + 3:i + span]]))
                         for i in range(len(d))], np.float32)
        self.assertTrue(np.array_equal(got, want))


if __name__ == "__main__":
    unittest.main()
