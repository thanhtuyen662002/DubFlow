"""One take: picture changes inside a source's camera shots that ``scdet`` does not cut (issue #1083, ADR-0065).

``shots.detect`` cuts a source where FFmpeg's ``scdet`` scores a frame change of 8.5 or more, plus whip pans. It misses
changes spread over several frames or too faint to score: a cross-dissolve, a fade to or from black or white, a flat
(black or white) frame, a hard cut between two similar-looking views. A slice planned across one of them shows two
views, or a dark dip, inside what should be one shot. ``scan`` reads the whole source once as ``WIDTH`` x ``HEIGHT``
grey frames at ``FPS`` frames a second and finds, as spans of source seconds:

* ``dissolve``: a frame that is a blend of the frames ``k`` before and after it (k = 4, 8 and 15 frames), C = B + a(A - B)
  with ``ALPHA`` < a < 1 - ``ALPHA``, where A and B differ (``BLEND_DIFF``) and the blend explains C much better than
  either neighbour does (``BLEND_FIT``). A pan, a fly-through, fog or water can also look like a blend of its
  neighbours, so two more things must hold: A and B are two different pictures, not one picture moved or relit (their
  best block-wise match, each frame normalised to zero mean and unit spread, stays over ``OTHER_VIEW``), and C is
  closer to the blend than to either neighbour moved by the best block shift (``MOTION_FIT``). A dissolve is two
  images overlaid; a pan is one image moving;
* ``fade``: a run of flat frames (spread under ``FLAT_STD``, near black or near white: ``FLAT_LEVEL``) with the
  brightness ramp that leads into it or out of it, when the picture on either side is ``FLAT_CONTRAST`` brighter or
  darker. A dark, low-contrast scene (a starfield, a city at night) is not a fade;
* ``cut``: a frame change much bigger than the frames around it (``CUT_RATIO``) and alone among them (``CUT_ALONE``:
  a timelapse or a strobe changes every few frames) that no block shift explains (``CUT_OTHER``): two views back to
  back that scdet scored under its threshold. Its span is the two frames themselves.

Each source also keeps a small normalised thumbnail every ``VIEW_EVERY`` s (``views``) so a plan can tell when two
shots show the same view (two takes of one scene, one timelapse uploaded twice): ``same_views``. ``SAME_VIEW`` is
high on purpose: two different views with one layout (a horizon, a bridge across a valley) correlate at 0.9 too.

Everything is a pure function of the pixels FFmpeg decodes, numpy only (the runtime has no OpenCV); the result is
cached next to the source's context as ``take_scan.json``.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence

FPS = 30
WIDTH, HEIGHT = 96, 54
RECIPE = "takes-v1"
CHUNK = 900                 # frames analysed at once (30 s)
# Dissolves: blend fit.
STEPS = (4, 8, 15)          # frames between C and A, C and B: short, medium and long dissolves
BLEND_DIFF = 12.0           # mean |A - B| (grey levels) for a change worth a look
ALPHA = 0.15
BLEND_FIT = 0.45            # blend residual under this share of C's distance to its nearest neighbour
OTHER_VIEW = 0.55           # best block match between A and B (normalised frames) at least this far apart
MOTION_FIT = 0.6            # blend residual under this share of C's best motion-compensated match
BLOCK = 6
SEARCH = 3                  # block shift searched around the global (phase correlation) shift, pixels
# Fades and flat frames.
FLAT_STD = 6.0
FLAT_LEVEL = 20.0           # a flat frame is near black (mean under this) or near white (over 255 minus this)
FLAT_CONTRAST = 10.0        # grey levels between the flat frames and the picture on one side at least
RAMP_STEP = 0.4             # grey levels per frame that still count as ramping into or out of a flat run
RAMP_MAX = 45               # frames
# Hard cuts scdet missed.
CUT_MIN = 10.0
CUT_RATIO = 3.0             # times the median change of the CUT_AROUND frames on either side
CUT_AROUND = 7
CUT_ALONE = 0.9             # every other change within CUT_AROUND frames stays under this share of the cut's
CUT_OTHER = 0.36            # the two frames' best block match (normalised) at least this far apart
# Spans: dissolve hits closer than this many frames are one transition (at least MIN_HITS of them); dissolve and fade
# spans are padded by PAD frames.
JOIN = 4
MIN_HITS = 2
PAD = 3
REACH = 16                  # frames of context each analysed frame needs on either side
# Views.
VIEW_EVERY = 1.0
VIEW_W, VIEW_H = 32, 18
SAME_VIEW = 0.95            # normalised correlation of two thumbnails that show one view
VIEW_FLAT = 4.0             # thumbnails flatter than this (grey spread) say nothing about the view
VIEW_MARGIN = 0.3           # s kept from a cut or a picture change
VIEW_PER_SHOT = 12          # thumbnails compared per shot at most


# ------------------------------------------------------------------------------------------------------- measures
def _norm(frame: Any) -> Any:
    import numpy as np

    x = np.asarray(frame, np.float32)
    return (x - x.mean()) / max(float(x.std()), 1.0)


def global_shift(before: Any, after: Any) -> tuple[int, int]:
    """Whole-pixel (dy, dx) that best moves ``before`` onto ``after`` (phase correlation)."""
    import numpy as np

    a = np.asarray(before, np.float32)
    b = np.asarray(after, np.float32)
    window = np.hanning(a.shape[0])[:, None] * np.hanning(a.shape[1])[None, :]
    fa = np.fft.fft2((a - a.mean()) * window)
    fb = np.fft.fft2((b - b.mean()) * window)
    cross = fb * np.conj(fa)
    cross /= np.maximum(np.abs(cross), 1e-6)
    surface = np.abs(np.fft.ifft2(cross))
    row, col = np.unravel_index(int(np.argmax(surface)), surface.shape)
    rows, cols = surface.shape
    return (int(row if row <= rows // 2 else row - rows), int(col if col <= cols // 2 else col - cols))


def motion_residual(target: Any, reference: Any, shift: tuple[int, int] | None = None, search: int = SEARCH,
                    block: int = BLOCK) -> float:
    """Mean over ``block`` x ``block`` blocks of the smallest mean |target - reference moved| over shifts within
    ``search`` pixels of ``shift`` (the global shift when None): how well motion alone explains ``target``."""
    import numpy as np

    t = np.asarray(target, np.float32)
    r = np.asarray(reference, np.float32)
    if shift is None:
        shift = global_shift(r, t)
    rows, cols = t.shape
    rows_b, cols_b = rows // block, cols // block
    height, width = rows_b * block, cols_b * block
    t = t[:height, :width]
    reach = search + max(abs(shift[0]), abs(shift[1]))
    padded = np.pad(r, reach, mode="edge")
    best = None
    for dy in range(shift[0] - search, shift[0] + search + 1):
        for dx in range(shift[1] - search, shift[1] + search + 1):
            moved = padded[reach - dy:reach - dy + height, reach - dx:reach - dx + width]
            cost = np.abs(t - moved).reshape(rows_b, block, cols_b, block).sum(axis=(1, 3))
            best = cost if best is None else np.minimum(best, cost)
    return float(best.mean()) / (block * block)


def aligned_correlation(a: Any, b: Any) -> float:
    """Normalised correlation of ``a`` and ``b`` where they overlap once ``b`` is moved back by the global shift:
    near 1 for one picture moved or relit, low for two different pictures."""
    import numpy as np

    a = np.asarray(a, np.float32)
    b = np.asarray(b, np.float32)
    dy, dx = global_shift(a, b)
    rows, cols = a.shape
    if abs(dy) >= rows // 2 or abs(dx) >= cols // 2:
        return 0.0
    pa = a[max(0, -dy):rows - max(0, dy), max(0, -dx):cols - max(0, dx)]
    pb = b[max(0, dy):rows - max(0, -dy), max(0, dx):cols - max(0, -dx)]
    pa = pa - pa.mean()
    pb = pb - pb.mean()
    scale = float(np.sqrt((pa * pa).sum() * (pb * pb).sum()))
    return float((pa * pb).sum() / scale) if scale > 1e-3 else 0.0


def blend_candidates(f: Any, k: int) -> Any:
    """For frames t in [k, n - k): (t, alpha, |A - B|, blend residual, nearest-neighbour distance) where C = f[t]
    fits B + alpha (A - B) with A = f[t - k], B = f[t + k], filtered by the blend tests."""
    import numpy as np

    n = len(f)
    if n <= 2 * k:
        return np.zeros((0, 5), np.float32)
    flat = f.reshape(n, -1)
    a, c, b = flat[:-2 * k], flat[k:-k], flat[2 * k:]
    d = a - b
    dab = np.abs(d).mean(1)
    energy = np.maximum((d * d).sum(1), 1e-6)
    alpha = ((c - b) * d).sum(1) / energy
    rb = np.abs(c - b - alpha[:, None] * d).mean(1)
    rs = np.minimum(np.abs(c - a).mean(1), np.abs(c - b).mean(1))
    keep = (dab >= BLEND_DIFF) & (alpha > ALPHA) & (alpha < 1 - ALPHA) & (rb < BLEND_FIT * rs)
    index = np.nonzero(keep)[0]
    return np.stack([index + k, alpha[index], dab[index], rb[index], rs[index]], axis=1).astype(np.float32)


def dissolve_features(f: Any, t: int, k: int, alpha: float, rb: float) -> tuple[float, float]:
    """(how different A and B are as pictures, blend residual over the best motion match) at frame t."""
    a, c, b = f[t - k], f[t], f[t + k]
    other = min(motion_residual(_norm(b), _norm(a)), motion_residual(_norm(a), _norm(b)))
    moved = min(motion_residual(c, a), motion_residual(c, b))
    return other, rb / max(moved, 1e-3)


# ------------------------------------------------------------------------------------------------------------ scan
def frames(ffmpeg: Path, video: Path, chunk: int = CHUNK) -> Iterator[Any]:
    """``video`` as ``WIDTH`` x ``HEIGHT`` grey frames at ``FPS``, ``chunk`` frames at a time (uint8, n x H x W)."""
    import subprocess
    import sys
    import numpy as np

    size = WIDTH * HEIGHT
    command = [str(ffmpeg), "-nostdin", "-v", "error", "-i", str(video), "-an", "-sn", "-dn", "-vf",
               f"fps={FPS},scale={WIDTH}:{HEIGHT}:flags=area,format=gray", "-f", "rawvideo", "pipe:1"]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0)
    try:
        while True:
            data = process.stdout.read(size * chunk)
            count = len(data) // size
            if count:
                yield np.frombuffer(data[:count * size], np.uint8).reshape(count, HEIGHT, WIDTH)
            if count < chunk:
                break
    finally:
        process.stdout.close()
        process.kill()
        process.wait()


class _Reader:
    """Everything ``scan`` keeps, read chunk by chunk with ``REACH`` frames of context on each side."""

    def __init__(self) -> None:
        import numpy as np

        self.np = np
        self.buffer = np.zeros((0, HEIGHT, WIDTH), np.float32)
        self.base = 0          # frame index of buffer[0]
        self.done = 0          # frames analysed so far
        self.mean: list[Any] = []
        self.spread: list[Any] = []
        self.blends: list[tuple[int, int, float, float, float]] = []   # t, k, alpha, other, ratio
        self.cuts: list[tuple[int, float, float]] = []                  # t, change, other
        self.thumbs = bytearray()

    def feed(self, chunk: Any, final: bool = False) -> None:
        np = self.np
        if len(chunk):
            data = np.asarray(chunk, np.float32)
            flat = data.reshape(len(data), -1)
            self.mean.append(flat.mean(1))
            self.spread.append(flat.std(1))
            start = self.base + len(self.buffer)
            for i in range(len(data)):
                if (start + i) % (FPS * VIEW_EVERY) == 0:
                    small = data[i].reshape(VIEW_H, HEIGHT // VIEW_H, VIEW_W, WIDTH // VIEW_W).mean(axis=(1, 3))
                    self.thumbs += np.clip(np.rint(small), 0, 255).astype(np.uint8).tobytes()
            self.buffer = np.concatenate([self.buffer, data])
        total = self.base + len(self.buffer)
        limit = total if final else total - REACH
        if limit > self.done:
            self._analyse(self.done, limit, total)
            self.done = limit
        keep = max(self.base, self.done - REACH)
        self.buffer = self.buffer[keep - self.base:]
        self.base = keep

    def _analyse(self, low: int, high: int, total: int) -> None:
        np = self.np
        f = self.buffer
        base = self.base
        for k in STEPS:
            for t, alpha, _dab, rb, _rs in blend_candidates(f, k):
                g = int(t) + base
                if not low <= g < high:
                    continue
                other, ratio = dissolve_features(f, int(t), k, float(alpha), float(rb))
                self.blends.append((g, k, round(float(alpha), 3), round(other, 3), round(ratio, 3)))
        if len(f) > 1:
            flat = f.reshape(len(f), -1)
            change = np.abs(flat[1:] - flat[:-1]).mean(1)
            for i in range(len(change)):
                g = base + i + 1
                if not low <= g < high or change[i] < CUT_MIN:
                    continue
                around = np.concatenate([change[max(0, i - CUT_AROUND):i], change[i + 1:i + 1 + CUT_AROUND]])
                if len(around) < CUT_AROUND or change[i] < CUT_RATIO * max(float(np.median(around)), 1.0):
                    continue
                if float(around.max()) >= CUT_ALONE * float(change[i]):
                    continue
                a, b = _norm(f[i]), _norm(f[i + 1])
                other = min(motion_residual(b, a, search=1, block=12), motion_residual(a, b, search=1, block=12))
                self.cuts.append((g, round(float(change[i]), 2), round(other, 3)))

    def result(self) -> dict[str, Any]:
        np = self.np
        mean = np.concatenate(self.mean) if self.mean else np.zeros(0, np.float32)
        spread = np.concatenate(self.spread) if self.spread else np.zeros(0, np.float32)
        found = judge(mean, spread, self.blends, self.cuts)
        return {"frames": int(len(mean)), "spans": found,
                "flat_frames": int(flat_frames(mean, spread).sum()),
                "views": {"every": VIEW_EVERY, "size": [VIEW_W, VIEW_H], "count": len(self.thumbs) // (VIEW_W * VIEW_H),
                          "data": base64.b64encode(bytes(self.thumbs)).decode("ascii")}}


def _group(times: Sequence[int], join: int) -> list[list[int]]:
    """Runs of frame indexes no more than ``join`` apart: [first, last, count]."""
    runs: list[list[int]] = []
    for t in sorted(times):
        if runs and t - runs[-1][1] <= join:
            runs[-1][1] = t
            runs[-1][2] += 1
        else:
            runs.append([t, t, 1])
    return runs


def flat_frames(mean: Any, spread: Any) -> Any:
    """Which frames are flat: one level, near black or near white."""
    import numpy as np

    mean = np.asarray(mean, np.float32)
    return (np.asarray(spread, np.float32) < FLAT_STD) & ((mean < FLAT_LEVEL) | (mean > 255.0 - FLAT_LEVEL))


def judge(mean: Any, spread: Any, blends: Sequence[Sequence[Any]], cuts: Sequence[Sequence[Any]]) -> list[list[Any]]:
    """The picture changes, [start s, end s, kind], merged where they overlap (the longest one's kind)."""
    import numpy as np

    found: list[tuple[float, float, str]] = []
    hits = [int(t) for t, _k, _alpha, other, ratio in blends if other >= OTHER_VIEW and ratio <= MOTION_FIT]
    for first, last, count in _group(hits, JOIN):
        if count >= MIN_HITS:
            found.append(((first - PAD) / FPS, (last + PAD) / FPS, "dissolve"))
    n = len(mean)
    flat = np.nonzero(flat_frames(mean, spread))[0]
    for first, last, _count in _group(flat.tolist(), 1):
        level = float(mean[first])
        low, high = first, last
        for direction in (-1, 1):
            j = low if direction < 0 else high
            for _ in range(RAMP_MAX):
                nxt = j + direction
                if not 0 <= nxt < n or abs(float(mean[nxt]) - float(mean[j])) < RAMP_STEP:
                    break
                if abs(float(mean[nxt]) - level) <= abs(float(mean[j]) - level):
                    break
                j = nxt
            if direction < 0:
                low = j
            else:
                high = j
        edges = [abs(float(mean[j]) - level) for j in (low - 1, low, high, high + 1) if 0 <= j < n]
        if max(edges) < FLAT_CONTRAST:
            continue
        found.append(((low - PAD) / FPS, (high + PAD) / FPS, "fade"))
    for t, _change, other in cuts:
        if other >= CUT_OTHER:
            found.append(((int(t) - 1) / FPS, int(t) / FPS, "cut"))
    merged: list[list[Any]] = []
    for a, b, kind in sorted(found):
        a, b = max(0.0, a), min(b, n / FPS) if n else b
        if merged and a <= merged[-1][1]:
            if b - a > merged[-1][3]:
                merged[-1][2], merged[-1][3] = kind, b - a
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b, kind, b - a])
    return [[round(a, 3), round(b, 3), kind] for a, b, kind, _length in merged]


def identity_of(video: Path) -> dict[str, Any]:
    stat = video.stat()
    return {"recipe": RECIPE, "video": str(video), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def load(cache: Path, identity: dict[str, Any] | None = None) -> dict[str, Any] | None:
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(saved, dict) or not isinstance(saved.get("spans"), list):
        return None
    if identity is not None and saved.get("identity") != identity:
        return None
    return saved


def scan(video: Path, *, ffmpeg: Path, cache: Path, identity: dict[str, Any], frame_source: Callable[..., Iterator[Any]] = frames,
         cancelled: Callable[[], bool] = lambda: False, progress: Callable[[float], None] | None = None,
         duration: float | None = None) -> dict[str, Any]:
    """The source's picture changes inside its shots and its view thumbnails, cached by the video's identity."""
    from engine.dubflow.product.job import Cancelled
    from .project import write_json

    saved = load(cache, identity)
    if saved is not None:
        return saved
    reader = _Reader()
    expected = max(1.0, (duration or 0) * FPS)
    for chunk in frame_source(ffmpeg, video):
        if cancelled():
            raise Cancelled()
        reader.feed(chunk)
        if progress:
            progress(min(1.0, reader.base / expected))
    reader.feed(reader.np.zeros((0, HEIGHT, WIDTH), reader.np.uint8), final=True)
    value = {"schema_version": 1, "identity": identity, "fps": FPS, **reader.result()}
    write_json(cache, value)
    return value


def taker(ffmpeg: Path) -> Callable[[Path, float, Path, Callable[[], bool]], dict[str, Any]]:
    """The plan's one-take scanner (``visual.Taker``) over the bundled FFmpeg."""
    def run(video: Path, duration: float, cache: Path, cancelled: Callable[[], bool]) -> dict[str, Any]:
        return scan(video, ffmpeg=ffmpeg, cache=cache, identity=identity_of(video), cancelled=cancelled, duration=duration)
    return run


# ------------------------------------------------------------------------------------------------------- read back
def spans(scan_value: dict[str, Any] | None) -> list[tuple[float, float, str]]:
    """The scan's picture changes as (start, end, kind), in source seconds."""
    found = []
    for item in (scan_value or {}).get("spans") or []:
        try:
            found.append((float(item[0]), float(item[1]), str(item[2])))
        except (IndexError, TypeError, ValueError):
            continue
    return sorted(found)


def cut_times(scan_value: dict[str, Any] | None) -> list[float]:
    """Both ends of every picture change: the shot cuts they add."""
    return sorted({t for a, b, _kind in spans(scan_value) for t in (a, b)})


def summary(scan_value: dict[str, Any] | None) -> dict[str, Any]:
    found = spans(scan_value)
    kinds: dict[str, int] = {}
    for _a, _b, kind in found:
        kinds[kind] = kinds.get(kind, 0) + 1
    return {"spans": len(found), "seconds": round(sum(b - a for a, b, _ in found), 2), **kinds}


def thumbnails(scan_value: dict[str, Any] | None) -> tuple[list[float], Any]:
    """(time of each view thumbnail, the thumbnails as rows of VIEW_W x VIEW_H grey values)."""
    import numpy as np

    views = (scan_value or {}).get("views") or {}
    try:
        width, height = (int(v) for v in views.get("size") or (VIEW_W, VIEW_H))
        data = np.frombuffer(base64.b64decode(views.get("data") or ""), np.uint8)
        every = float(views.get("every") or VIEW_EVERY)
    except (TypeError, ValueError):
        return [], np.zeros((0, VIEW_W * VIEW_H), np.float32)
    count = len(data) // (width * height)
    rows = data[:count * width * height].reshape(count, width * height).astype(np.float32)
    return [round(i * every, 3) for i in range(count)], rows


def _unit(rows: Any) -> Any:
    """Rows made zero-mean and unit-length (normalised correlation becomes a dot product)."""
    import numpy as np

    rows = np.asarray(rows, np.float32)
    rows = rows - rows.mean(axis=1, keepdims=True)
    return rows / np.maximum(np.linalg.norm(rows, axis=1, keepdims=True), 1e-3)


def same_views(sources: Mapping[str, tuple[Sequence[float], dict[str, Any] | None]], *, threshold: float = SAME_VIEW
               ) -> dict[tuple[str, int], tuple[tuple[str, int], ...]]:
    """For each (source, shot), the other shots that show the same view: a pair of their thumbnails (``VIEW_EVERY``
    apart, away from the cuts and the picture changes, not flat) correlates at ``threshold`` or more. ``sources``:
    source id -> (its cuts, its one-take scan)."""
    import numpy as np
    from bisect import bisect_right

    keys: list[tuple[str, int]] = []
    rows: list[Any] = []
    for source_id in sorted(sources):
        cuts, scan_value = sources[source_id]
        times, thumbs = thumbnails(scan_value)
        if not times:
            continue
        ordered = sorted(float(cut) for cut in cuts)
        changes = spans(scan_value)
        per_shot: dict[int, list[Any]] = {}
        for t, row in zip(times, thumbs):
            if float(row.std()) < VIEW_FLAT:
                continue
            if any(a - VIEW_MARGIN <= t <= b + VIEW_MARGIN for a, b, _kind in changes):
                continue
            index = bisect_right(ordered, t)
            if (index and t - ordered[index - 1] < VIEW_MARGIN) or (index < len(ordered) and ordered[index] - t < VIEW_MARGIN):
                continue
            per_shot.setdefault(index, []).append(row)
        for shot, found in per_shot.items():
            step = max(1, -(-len(found) // VIEW_PER_SHOT))
            for row in found[::step]:
                keys.append((source_id, shot))
                rows.append(row)
    if len(rows) < 2:
        return {}
    unit = _unit(np.stack(rows))
    pairs: dict[tuple[str, int], set[tuple[str, int]]] = {}
    for start in range(0, len(unit), 1024):
        block = unit[start:start + 1024] @ unit.T
        for i, j in zip(*np.nonzero(block >= threshold)):
            a, b = keys[start + int(i)], keys[int(j)]
            if a != b:
                pairs.setdefault(a, set()).add(b)
                pairs.setdefault(b, set()).add(a)
    return {key: tuple(sorted(value)) for key, value in sorted(pairs.items())}
