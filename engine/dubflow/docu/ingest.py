"""What a source's footage holds that a clean film never shows, found once per source at ingest (ADR-0076).

The first plan used to be cleaned after the fact: render, check the film, replace the dirty slices, check again. The
checks that found the dirt are made here instead, once per source, and the plan, its repairs and every hand pick
keep to them as hard rules (``matcher``, ``clean``, ``mcp_tools.replace_clip``).

``scan`` decodes every frame of a source once, grey at ``FRAME_W`` × ``FRAME_H`` (one FFmpeg pass, cached as
``frame_scan.json`` by the video's identity), and keeps:

* per frame, from a 32 × 18 thumbnail, its brightness ``Y``, its contrast ``S`` and how much it changed from the frame
  before ``D`` (the ``signal``); ``banned`` reads, against the source's shot cuts:

  - ``flat``: black or white frames (a fade to black, an end card) and the fade ramp into and out of them;
  - ``flash`` and ``dip``: up to ``FLASH_MAX`` s much brighter or darker than the frames either side, which agree;
  - ``jump``: a one-frame change far above the frames around it that is not a shot cut (a glitch, a dropped stretch);
  - ``transition``: a short run of fast change inside a shot between two steady stretches (a zoom blur, a whip pan,
    a dissolve the cut detector missed);
  - ``judder``: a second of picture that moves in steps and stands still between them (a stepped time-lapse);

* ``marks``: boxes of the picture whose edges stay put while the picture changes around them (a channel's logo, a
  floating watermark, a fixed corner tag), drawn or written. The OCR scan (``clean``) finds written ones; a drawn
  mark (a calligraphy seal, a bug) is found only here. A crop keeps every mark out.

``faces_in_view`` turns a face scan (``faces``) into the stretches where a face fills ``FACE_SHOWN`` of the picture
the film shows (through its clean window's crop): workers far away are fine, a face filling a tenth of the picture is
a person, kept for the scenes that ask for people.

Everything is a pure function of the decoded pixels: the same source always gives the same scan.
"""
from __future__ import annotations

import base64
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Sequence

from engine.dubflow.media import hwdecode

FRAME_SCAN = "frame_scan.json"
FRAME_RECIPE = "frame-scan-v2"
FRAME_W, FRAME_H = 384, 216
TINY_W, TINY_H = 32, 18
# Every this many decoded frames, one is kept for the marks (about one a second; the frame rate is known only after).
MARK_EVERY = 25

# Flat frames: contrast under FLAT_STD and brightness under DARK_Y or over WHITE_Y (0-255).
FLAT_STD, DARK_Y, WHITE_Y = 6.0, 16.0, 240.0
# A fade into or out of a flat run is followed at most this long.
FADE = 2.0
# A flash or a dip: this much brighter or darker than both sides, which agree within FLASH_SIDES, at most FLASH_MAX s.
FLASH, FLASH_SIDES, FLASH_MAX = 25.0, 10.0, 0.4
# A jump: a change of JUMP or more, JUMP_RATIO times the median change of the second around it.
JUMP, JUMP_RATIO = 20.0, 4.0
# A transition: TRANSITION_FRAMES or more frames changing TRANSITION_RATIO times faster than the two seconds around
# them (and at least TRANSITION_D), for at most TRANSITION_MAX s.
TRANSITION_FRAMES, TRANSITION_MAX, TRANSITION_D, TRANSITION_RATIO = 3, 1.5, 6.0, 3.0
# Judder: a second with JUDDER_STEPS steps of STEP_D or more and still frames (under STILL_D) in JUDDER_STILL of it.
STEP_D, STILL_D, JUDDER_STEPS, JUDDER_STILL = 8.0, 1.5, 3, 0.4
# Frames this close to a shot cut are the cut, not a jump or a step.
CUT_FRAMES = 2
# Every banned stretch is widened this much each side (a frame or two of timing, the decoder's own drift).
PAD = 0.25

# Marks: an edge is a step of MARK_EDGE (0-255) between neighbouring pixels. Samples whose thumbnails differ by less
# than MARK_LOOK are one look of the picture; an edge held in MARK_HELD of a look's samples is that look's. A pixel
# whose edge is in MARK_PRESENCE of the looks, over at least MARK_LOOKS looks, is a mark.
MARK_EDGE, MARK_LOOK, MARK_HELD, MARK_PRESENCE, MARK_LOOKS = 24, 10.0, 0.5, 0.6, 6
# Marks are grouped on cells of MARK_CELL pixels; a group smaller than MARK_MIN or larger than MARK_MAX of the frame,
# or wider or taller than MARK_SIDE of it, is not a mark (noise; a fixed camera's scene; a bar's edge), and when the
# marks together cover more than MARK_TOTAL of the frame the camera stood still: no marks are kept.
MARK_CELL, MARK_MIN, MARK_MAX, MARK_SIDE, MARK_TOTAL = 4, 0.0003, 0.05, 0.45, 0.1
# A mark sits on a changing picture (#1272): its strokes are dense (MARK_STROKES of its box held in MARK_PRESENCE of the
# looks) and its surroundings are not (at most MARK_RING_HELD of a ring MARK_RING_GAP to MARK_RING_GAP + MARK_RING_WIDTH
# pixels around it held in MARK_RING_LOOKS of the looks), or its surroundings barely ever hold (MARK_RING_CALM: a faint
# logo). Dense texture (girders and railings of a 4K factory floor) and a still camera's scene hold edges around the box
# too: they are the picture. Measured on the Artemis and ITER films' 64 marks: the 16 channel logos and camera ids
# kept, the 48 boxes on girders, railings, ground and still scenes dropped.
MARK_STROKES, MARK_RING_LOOKS, MARK_RING_HELD, MARK_RING_CALM = 0.10, 0.3, 0.27, 0.025
MARK_RING_GAP, MARK_RING_WIDTH = 2, 6

# A face filling this much of the picture's height as the film shows it is a person in the picture (ADR-0076).
FACE_SHOWN = 0.10
# Seconds each face sample counts around it (the face scan samples once a second).
FACE_PAD = 1.0

KINDS = ("flat", "flash", "dip", "jump", "transition", "judder")


# --------------------------------------------------------------------------------------------------------- signals
def tiny(frame: Any) -> Any:
    """The 32 × 18 thumbnail (block means) of a ``FRAME_H`` × ``FRAME_W`` grey frame."""
    import numpy as np

    data = np.asarray(frame, dtype=np.float32)
    return data.reshape(TINY_H, data.shape[0] // TINY_H, TINY_W, data.shape[1] // TINY_W).mean(axis=(1, 3))


def signals(thumbs: Sequence[Any]) -> tuple[Any, Any, Any]:
    """(Y, S, D) per frame: mean brightness, contrast (standard deviation), mean absolute change from the frame before."""
    import numpy as np

    stack = np.asarray(thumbs, dtype=np.float32)
    if not len(stack):
        empty = np.zeros(0, np.float32)
        return empty, empty, empty
    flat = stack.reshape(len(stack), -1)
    change = np.abs(np.diff(flat, axis=0)).mean(axis=1) if len(stack) > 1 else np.zeros(0, np.float32)
    return flat.mean(axis=1), flat.std(axis=1), np.concatenate([[0.0], change]).astype(np.float32)


def pack(y: Any, s: Any, d: Any) -> str:
    """The three signals as one base64 string: Y, S × 2 and D × 2, one byte each per frame (S and D kept up to 127.5,
    far past every threshold)."""
    import numpy as np

    data = np.stack([np.clip(np.round(y), 0, 255), np.clip(np.round(s * 2), 0, 255), np.clip(np.round(d * 2), 0, 255)])
    return base64.b64encode(data.astype(np.uint8).tobytes()).decode("ascii")


def unpack(text: str, frames: int) -> tuple[Any, Any, Any]:
    import numpy as np

    data = np.frombuffer(base64.b64decode(text), np.uint8).reshape(3, frames).astype(np.float32)
    return data[0], data[1] / 2, data[2] / 2


def _runs(mask: Sequence[bool]) -> list[tuple[int, int]]:
    """(first, last) index of every run of True."""
    found: list[tuple[int, int]] = []
    start = None
    for index, on in enumerate(mask):
        if on and start is None:
            start = index
        elif not on and start is not None:
            found.append((start, index - 1))
            start = None
    if start is not None:
        found.append((start, len(mask) - 1))
    return found


def _window_medians(d: Any, count: int, one: Callable[[int], tuple[int, int]],
                    two: Callable[[int], tuple[int, int]] | None = None, rows: int = 4096) -> Any:
    """float32 median of ``d[one(i)]`` (joined with ``d[two(i)]``) for each frame i: where every window has its full
    length, whole blocks of windows at once (``np.median`` along an axis gives each row's median as it gives one
    window's); near the ends, one window at a time as before (#1289)."""
    import numpy as np
    from numpy.lib.stride_tricks import sliding_window_view

    def single(i: int) -> Any:
        a, b = one(i)
        part = d[a:b]
        if two is not None:
            c, e = two(i)
            part = np.concatenate([part, d[c:e]])
        return np.median(part)

    middle = count // 2
    a, b = one(middle)
    widths = [b - a] + ([two(middle)[1] - two(middle)[0]] if two is not None else [])
    full = [i for i in range(count)
            if one(i)[1] - one(i)[0] == widths[0] and one(i)[0] >= 0 and one(i)[1] <= count
            and (two is None or (two(i)[1] - two(i)[0] == widths[1] and two(i)[1] <= count))]
    out = np.empty(count, np.float32)
    inside = np.zeros(count, bool)
    if full and min(widths) > 0:
        lo, hi = full[0], full[-1]
        if full == list(range(lo, hi + 1)):
            views = [sliding_window_view(d, widths[0])] + ([sliding_window_view(d, widths[1])] if two is not None else [])
            for start in range(lo, hi + 1, rows):
                block = range(start, min(hi + 1, start + rows))
                parts = [views[0][[one(i)[0] for i in block]]]
                if two is not None:
                    parts.append(views[1][[two(i)[0] for i in block]])
                out[start:block.stop] = np.median(np.concatenate(parts, axis=1) if len(parts) > 1 else parts[0], axis=1)
            inside[lo:hi + 1] = True
    for i in np.flatnonzero(~inside):
        out[i] = single(int(i))
    return out


def events(y: Any, s: Any, d: Any, fps: float, cuts: Sequence[float] = (), times: Any = None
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
        at_cut[max(0, frame - CUT_FRAMES):max(0, frame + CUT_FRAMES + 1)] = True
    flat = (s < FLAT_STD) & ((y < DARK_Y) | (y > WHITE_Y))
    reach = int(round(FADE * fps))
    for first, last in _runs(flat):
        level = float(np.median(y[first:last + 1]))
        # The ramp into the run: going back, frames that get flatter and closer to its level towards it.
        low = first
        while low > 0 and first - low < reach and s[low - 1] <= s[low] * 1.05 + 0.5 + (FLAT_STD if low == first else 0) \
                and abs(y[low - 1] - level) > abs(y[low] - level) - 1.0 and d[low] > 0.3:
            low -= 1
        high = last
        while high < count - 1 and high - last < reach and s[high + 1] <= s[high] * 1.05 + 0.5 + (FLAT_STD if high == last else 0) \
                and abs(y[high + 1] - level) > abs(y[high] - level) - 1.0 and d[high + 1] > 0.3:
            high += 1
        found.append((low, high, "flat"))
    widest = max(1, int(round(FLASH_MAX * fps)))
    # Every window of ``width`` frames between two frames of about the same brightness, all brighter (a flash) or all
    # darker (a dip) than their middle: whole arrays per width, in the order the frame-by-frame loop found them (#1289:
    # that loop was most of a re-plan). y - mid rounds the same way for every y, so the window's lowest (highest) frame
    # decides "all": the same events, bit for bit.
    low_run = high_run = None
    for width in range(1, widest + 1):
        if count - width <= 1:
            break
        tail = y[width - 1:count - 1]  # frame first + width - 1 for each first in 0..count - width - 1
        low_run = tail.copy() if low_run is None else np.minimum(low_run[:len(tail)], tail)
        high_run = tail.copy() if high_run is None else np.maximum(high_run[:len(tail)], tail)
        firsts = np.arange(1, count - width)
        left, right = y[firsts - 1], y[firsts + width]
        middle = (left + right) / 2
        sided = ~(np.abs(left - right) > FLASH_SIDES)
        flash = sided & ((low_run[firsts] - middle) > FLASH)
        dip = sided & ~flash & ((high_run[firsts] - middle) < -FLASH)
        for first in np.flatnonzero(flash | dip):
            at = int(firsts[first])
            found.append((at, at + width - 1, "flash" if flash[first] else "dip"))
    # A jump into or out of a flat run, a flash or a dip is that event's own edge.
    edged = np.zeros(count + 1, bool)
    for first, last, _kind in found:
        edged[first:last + 2] = True
    half = max(1, int(round(fps / 2)))
    around = _window_medians(d, count, lambda i: (max(1, i - half), i + half + 1))
    for index in range(1, count):
        if d[index] >= JUMP and d[index] >= JUMP_RATIO * max(float(around[index]), 1.0) and not at_cut[index] \
                and not edged[index]:
            found.append((index, index, "jump"))
    span = max(3, int(round(2 * fps)))
    if count > 6:
        calm = _window_medians(d, count, lambda i: (max(1, i - span), max(1, i - 3)), lambda i: (i + 3, i + span))
    else:
        calm = np.zeros(count, np.float32)
    fast = d >= np.maximum(TRANSITION_D, TRANSITION_RATIO * calm)
    longest = TRANSITION_MAX * fps
    for first, last in _runs(fast):
        if TRANSITION_FRAMES <= last - first + 1 <= longest:
            found.append((first, last, "transition"))
    second = max(2, int(round(fps)))
    for first in range(1, count - second + 1, max(1, second // 2)):
        if at_cut[first:first + second].any():
            continue
        window = d[first:first + second]
        if int((window >= STEP_D).sum()) >= JUDDER_STEPS and int((window < STILL_D).sum()) >= JUDDER_STILL * second:
            found.append((first, first + second - 1, "judder"))
    return found


def spans(found: Iterable[tuple[int, int, str]], fps: float, duration: float, pad: float = PAD, times: Any = None
          ) -> list[list[Any]]:
    """Frame events as source spans [start, end, kind], widened by ``pad``, those of one kind that touch merged.
    ``times``: each frame's source time (``timing``); by default frame i is at i / fps."""
    def at(index: int) -> float:
        return float(times[index]) if times is not None else index / fps

    by_kind: dict[str, list[list[float]]] = {}
    for first, last, kind in found:
        by_kind.setdefault(kind, []).append([max(0.0, at(first) - pad), min(duration, at(last) + 1 / fps + pad)])
    result: list[list[Any]] = []
    for kind in KINDS:
        merged: list[list[float]] = []
        for start, end in sorted(by_kind.get(kind, [])):
            if merged and start <= merged[-1][1] + 0.05:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        result += [[round(a, 2), round(b, 2), kind] for a, b in merged]
    return sorted(result, key=lambda item: (item[0], item[1]))


def union(items: Iterable[Sequence[Any]]) -> list[tuple[float, float]]:
    """The spans of ``items`` ([start, end, ...]) merged where they touch."""
    merged: list[list[float]] = []
    for start, end, *_ in sorted((float(item[0]), float(item[1])) for item in items):
        if merged and start <= merged[-1][1] + 0.05:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(round(a, 3), round(b, 3)) for a, b in merged]


# ----------------------------------------------------------------------------------------------------------- marks
class MarkCounter:
    """Collects the 1-a-second frames of a source into looks and counts, per pixel, the looks its edge holds in."""

    def __init__(self) -> None:
        self.look_sum: Any = None
        self.look_count = 0
        self.reference: Any = None
        self.held: Any = None
        self.looks = 0

    def add(self, frame: Any) -> None:
        import numpy as np

        data = np.asarray(frame, dtype=np.int16)
        thumb = tiny(data)
        if self.reference is not None and float(np.abs(thumb - self.reference).mean()) >= MARK_LOOK:
            self._close()
        if self.reference is None:
            self.reference = thumb
        across = np.abs(data[:, 1:] - data[:, :-1])[:-1, :]
        down = np.abs(data[1:, :] - data[:-1, :])[:, :-1]
        edges = np.maximum(across, down) >= MARK_EDGE
        self.look_sum = edges.astype(np.uint16) if self.look_sum is None else self.look_sum + edges
        self.look_count += 1

    def _close(self) -> None:
        import numpy as np

        if self.look_count:
            held = self.look_sum >= MARK_HELD * self.look_count
            self.held = held.astype(np.uint16) if self.held is None else self.held + held
            self.looks += 1
        self.look_sum, self.look_count, self.reference = None, 0, None

    def result(self) -> tuple[list[list[float]], int]:
        """(mark boxes [x, y, w, h] as frame fractions, looks seen)."""
        found, _picture, looks = self.sorted()
        return found, looks

    def sorted(self) -> tuple[list[list[float]], list[list[float]], int]:
        """(mark boxes, held boxes that are the picture itself (``overlay_like``), looks seen)."""
        self._close()
        if self.held is None or self.looks < MARK_LOOKS:
            return [], [], self.looks
        share = self.held / float(self.looks)
        found, picture = [], []
        for box in boxes(share >= MARK_PRESENCE):
            (found if overlay_like(share, box) else picture).append(box)
        return found, picture, self.looks


def overlay_like(share: Any, box: Sequence[float]) -> bool:
    """Whether a held box ([x, y, w, h], fractions of ``share``: per pixel, the share of looks its edge held in) is an
    overlay on a changing picture rather than the picture: dense strokes over calm surroundings, or surroundings that
    barely ever hold (see ``MARK_STROKES``)."""
    import math

    import numpy as np

    height, width = share.shape
    x, y, w, h = (float(value) for value in box[:4])
    left, top = max(0, int(x * width)), max(0, int(y * height))
    right, bottom = min(width, math.ceil((x + w) * width)), min(height, math.ceil((y + h) * height))
    inner = share[top:bottom, left:right]
    if not inner.size:
        return False
    strokes = float((inner >= MARK_PRESENCE).mean())
    gap, reach = MARK_RING_GAP, MARK_RING_GAP + MARK_RING_WIDTH
    ring = np.zeros(share.shape, bool)
    ring[max(0, top - reach):bottom + reach, max(0, left - reach):right + reach] = True
    ring[max(0, top - gap):bottom + gap, max(0, left - gap):right + gap] = False
    around = share[ring]
    if not around.size:
        return True
    held = float((around >= MARK_RING_LOOKS).mean())
    return held <= MARK_RING_CALM or (strokes >= MARK_STROKES and held <= MARK_RING_HELD)


def boxes(mask: Any) -> list[list[float]]:
    """Mark boxes [x, y, w, h] (frame fractions) of a pixel mask of held edges (see ``MarkCounter``)."""
    import numpy as np

    data = np.asarray(mask, bool)
    height, width = data.shape
    rows, cols = height // MARK_CELL, width // MARK_CELL
    if not rows or not cols:
        return []
    cells = data[:rows * MARK_CELL, :cols * MARK_CELL].reshape(rows, MARK_CELL, cols, MARK_CELL).sum(axis=(1, 3)) >= 2
    # Strokes of one mark a cell apart are one mark.
    grown = cells.copy()
    grown[1:, :] |= cells[:-1, :]
    grown[:-1, :] |= cells[1:, :]
    grown[:, 1:] |= cells[:, :-1]
    grown[:, :-1] |= cells[:, 1:]
    seen = np.zeros_like(grown)
    found: list[list[float]] = []
    for row in range(rows):
        for col in range(cols):
            if not grown[row, col] or seen[row, col]:
                continue
            stack, top, left, bottom, right, hot = [(row, col)], row, col, row, col, 0
            seen[row, col] = True
            while stack:
                r, c = stack.pop()
                hot += int(cells[r, c])
                top, left, bottom, right = min(top, r), min(left, c), max(bottom, r), max(right, c)
                for nr, nc in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
                    if 0 <= nr < rows and 0 <= nc < cols and grown[nr, nc] and not seen[nr, nc]:
                        seen[nr, nc] = True
                        stack.append((nr, nc))
            box = [left / cols, top / rows, (right - left + 1) / cols, (bottom - top + 1) / rows]
            area = box[2] * box[3]
            if hot < 2 or area < MARK_MIN or area > MARK_MAX or box[2] > MARK_SIDE or box[3] > MARK_SIDE:
                continue
            found.append([round(value, 4) for value in box])
    if sum(box[2] * box[3] for box in found) > MARK_TOTAL:
        return []
    return found


# ------------------------------------------------------------------------------------------------------------ scan
def gray_frames(ffmpeg: Path, video: Path) -> Iterator[Any]:
    """Every frame of ``video`` as FFmpeg decodes it, grey, ``FRAME_W`` × ``FRAME_H`` (one output, one pipe); decoded
    on the GPU when it gives the same frames (#1289, ``hwdecode``)."""
    yield from hwdecode.resilient(lambda decode: _gray_frames(ffmpeg, video, decode), hwdecode.for_video(ffmpeg, video))


def _gray_frames(ffmpeg: Path, video: Path, decode: hwdecode.Decode | None) -> Iterator[Any]:
    import numpy as np

    command = [str(ffmpeg), "-nostdin", "-v", "error", *hwdecode.inputs(decode), "-i", str(video), "-an", "-sn", "-dn",
               "-vf", hwdecode.chain(decode, f"scale={FRAME_W}:{FRAME_H}:flags=area,format=gray"),
               "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"]
    size = FRAME_W * FRAME_H

    def take(stream: Any) -> Any:
        data = stream.read(size)
        return np.frombuffer(data, np.uint8).reshape(FRAME_H, FRAME_W) if len(data) == size else None

    yield from hwdecode.read(command, decode, take, bufsize=size * 4)


def frame_times(ffmpeg: Path, video: Path) -> list[float] | None:
    """Every video frame's presentation time (s), in order, from the container's packets (no decoding: a quick read of
    the file). None when FFmpeg cannot list them. A container's duration often runs past its video (an audio tail), so
    a frame rate guessed from it drifts by tenths of a second over minutes."""
    command = [str(ffmpeg), "-nostdin", "-v", "error", "-i", str(video), "-map", "0:v:0", "-c", "copy", "-f", "framecrc",
               "pipe:1"]
    try:
        done = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, timeout=600,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    base: float | None = None
    found: list[float] = []
    for line in done.stdout.decode("utf-8", "replace").splitlines():
        if line.startswith("#tb 0:"):
            top, _, bottom = line.split(":", 1)[1].strip().partition("/")
            try:
                base = int(top) / int(bottom or 1)
            except (ValueError, ZeroDivisionError):
                return None
        elif line and not line.startswith("#") and base is not None:
            fields = [field.strip() for field in line.split(",")]
            if len(fields) >= 3 and fields[0] == "0":
                try:
                    found.append(int(fields[2]) * base)
                except ValueError:
                    continue
    return sorted(found) or None


def timing(frames: int, times: Sequence[float] | None, duration: float) -> dict[str, Any]:
    """How the scan maps frames to source time: ``{start, fps}`` for frames at a steady rate, plus ``times`` (each
    frame's time in ms, packed) where they are not; the old frames ÷ duration when the packets were not read or do not
    match the decoded frames."""
    import numpy as np

    if not times or len(times) != frames or frames < 2 or times[-1] <= times[0]:
        return {"start": 0.0, "fps": round(frames / duration, 4) if duration > 0 else 0.0}
    array = np.asarray(times, np.float64)
    fps = (frames - 1) / (array[-1] - array[0])
    value: dict[str, Any] = {"start": round(float(array[0]), 4), "fps": round(float(fps), 4)}
    steady = array[0] + np.arange(frames) / fps
    if float(np.abs(array - steady).max()) > 0.5 / fps:
        value["times"] = base64.b64encode(np.round(array * 1000).astype("<u4").tobytes()).decode("ascii")
    return value


def times_of(scan_value: dict[str, Any]) -> Any:
    """Each frame's source time in a frame scan (``timing``)."""
    import numpy as np

    frames = int(scan_value["frames"])
    if isinstance(scan_value.get("times"), str):
        return np.frombuffer(base64.b64decode(scan_value["times"]), "<u4").astype(np.float64)[:frames] / 1000
    fps = float(scan_value.get("fps") or 0.0)
    return float(scan_value.get("start") or 0.0) + np.arange(frames) / fps


def identity_of(video: Path) -> dict[str, Any]:
    stat = video.stat()
    return {"recipe": FRAME_RECIPE, "video": str(video), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
            "frame": [FRAME_W, FRAME_H]}


def load(cache: Path, identity: dict[str, Any] | None = None) -> dict[str, Any] | None:
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(saved, dict) or not isinstance(saved.get("frames"), int) or not isinstance(saved.get("signal"), str):
        return None
    if identity is not None and saved.get("identity") != identity:
        return None
    return saved


def scan(video: Path, *, ffmpeg: Path, cache: Path, identity: dict[str, Any], duration: float,
         cancelled: Callable[[], bool] = lambda: False, frame_source: Callable[..., Iterator[Any]] = gray_frames,
         timer: Callable[[Path, Path], list[float] | None] = frame_times) -> dict[str, Any]:
    """The source's frame scan: its per-frame signal and its marks. Cached by the video's identity."""
    from engine.dubflow.product.job import Cancelled
    from .project import write_json

    saved = load(cache, identity)
    if saved is not None:
        return saved
    thumbs = []
    marks = MarkCounter()
    for index, frame in enumerate(frame_source(ffmpeg, video)):
        if index % 250 == 0 and cancelled():
            raise Cancelled()
        thumbs.append(tiny(frame))
        if index % MARK_EVERY == 0:
            marks.add(frame)
    frames = len(thumbs)
    y, s, d = signals(thumbs)
    found, picture, looks = marks.sorted()
    value = {"schema_version": 1, "identity": identity, "duration": duration, "frames": frames,
             **timing(frames, timer(ffmpeg, video), duration), "signal": pack(y, s, d), "marks": found, "looks": looks,
             "picture_marks": picture}
    write_json(cache, value)
    return value


def banned(scan_value: dict[str, Any] | None, cuts: Sequence[float] = ()) -> list[list[Any]]:
    """The source spans [start, end, kind] a slice never shows, read from a frame scan against the source's cuts."""
    if not scan_value or not scan_value.get("frames"):
        return []
    frames, duration = int(scan_value["frames"]), float(scan_value.get("duration") or 0.0)
    fps = float(scan_value.get("fps") or 0.0) or (frames / duration if duration > 0 else 0.0)
    if duration <= 0 or fps <= 0:
        return []
    times = times_of({**scan_value, "fps": fps})
    y, s, d = unpack(scan_value["signal"], frames)
    return spans(events(y, s, d, fps, cuts, times), fps, duration, times=times)


def marks_of(scan_value: dict[str, Any] | None) -> list[list[float]]:
    """The frame scan's mark boxes [x, y, w, h] (frame fractions)."""
    found = (scan_value or {}).get("marks")
    return [[float(v) for v in box[:4]] for box in found if isinstance(box, list) and len(box) >= 4] if isinstance(found, list) else []


# ----------------------------------------------------------------------------------------------------------- faces
def _crop_at(windows: Sequence[Sequence[float]] | None, t: float) -> list[float]:
    for window in windows or ():
        if window[0] - 0.02 <= t <= window[1] + 0.02:
            return [float(window[3]), float(window[4]), float(window[5])]
    return [0.0, 0.0, 1.0]


def faces_in_view(face_scan: dict[str, Any] | None, windows: Sequence[Sequence[float]] | None = None, *,
                  shown: float = FACE_SHOWN, pad: float = FACE_PAD) -> list[tuple[float, float]]:
    """The source stretches where the largest face fills ``shown`` of the picture's height as the film frames it.

    ``windows`` are the source's clean windows ([start, end, zoom, x, y, size], ``clean``): a sample inside one is
    judged through its crop (a crop zooms the face, and a face beside the crop is not shown); elsewhere through the
    whole 16:9 frame. Each sample counts ``pad`` s either side (the face scan samples once a second)."""
    from .clean import base_rect

    samples = (face_scan or {}).get("samples") or []
    size = (face_scan or {}).get("analysed") or [16, 9]
    try:
        left, top, width, height = base_rect(float(size[0]) / float(size[1]))
    except (TypeError, ValueError, ZeroDivisionError, IndexError):
        left, top, width, height = 0.0, 0.0, 1.0, 1.0
    found: list[list[float]] = []
    for sample in samples:
        if len(sample) < 3:
            continue
        t, face = float(sample[0]), float(sample[2])
        x, _y, crop = _crop_at(windows, t)
        if face / (height * crop) < shown - 1e-9:
            continue
        if len(sample) >= 5:
            centre = (float(sample[4]) - left) / width
            if not x - 0.02 <= centre <= x + crop + 0.02:
                continue
        start, end = max(0.0, t - pad), t + pad
        if found and start <= found[-1][1] + 1e-6:
            found[-1][1] = max(found[-1][1], end)
        else:
            found.append([start, end])
    return [(round(a, 3), round(b, 3)) for a, b in found]


def framer(ffmpeg: Path) -> Callable[[Path, float, Path, Callable[[], bool]], dict[str, Any]]:
    """The plan's frame scanner (``visual.Framer``) over the given FFmpeg."""
    def run(video: Path, duration: float, cache: Path, cancelled: Callable[[], bool]) -> dict[str, Any]:
        return scan(video, ffmpeg=ffmpeg, cache=cache, identity=identity_of(video), duration=duration, cancelled=cancelled)
    return run
