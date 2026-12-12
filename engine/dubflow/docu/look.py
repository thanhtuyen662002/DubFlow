"""How sharp and how steady a source looks, measured from its pixels (ADR-0064).

A clean window can still look bad on a 1080p film: a source upscaled from 720p, a stretch smeared by a fast pan, an
out-of-focus moment, a heavily compressed upload whose 8-pixel blocks show on water or foliage. ``scan`` samples a
source ``LOOK_FPS`` times a second at its own resolution (at most ``LOOK_WIDTH`` wide) and keeps, per sample:

* ``edge``: the median width in pixels of its strong edges (contrast over ``EDGE_CONTRAST`` within 9 pixels, the
  steepest one-pixel step at the window's centre): 1.9–3.2 on the medians of 13 sharp 1080p sources measured for
  ADR-0064, 4 and more on soft or upscaled footage at the film's scale;
* ``tex``: the mean two-pixel difference (how much detail there is at all: sky, fog and water have little, and their
  edge width says little);
* ``block``: how much stronger the one-pixel steps on the 8-pixel grid are than elsewhere (1.0 none, 1.6 and up:
  visible compression blocks);
* ``dx, dy``: the global motion since the previous sample (phase correlation of small grey thumbnails), as frame
  fractions per second (a pan to the right moves the picture left: ``dx`` < 0).

The looker also keeps each source's colour layout (#1255, ``layout_scan.json``): a 16 × 9 RGB thumbnail once a second.
Two moments whose layouts correlate ``ALIKE`` or more show the same picture (``Layout``): a long hover cut into several
shots, or one take used twice minutes apart in its source, which the matcher then counts as one shot.

``window_quality`` turns the samples of a stretch and the crop the film shows of it into what the film will look like:
how many source pixels span the 1920-pixel output (``upscale``), the edge width at the output's scale, the blocks,
and whether the stretch is ``soft`` against an absolute limit and against its own source's baseline.

Everything is a pure function of the pixels FFmpeg decodes: the same source always gives the same scan.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

LOOK_FPS = 1.0
LOOK_WIDTH = 1920
LOOK_RECIPE = "look-v1"
OUTPUT_WIDTH = 1920
EDGE_CONTRAST = 24.0
STEP = 8             # every 8th row and column is measured for edges (4th for texture and blocks)
MIN_EDGES = 400      # fewer strong edges than this: a flat frame (sky, fog), its edge width is not judged
FLAT_TEX = 1.5
THUMB = (64, 36)
# The colour layout (#1255): a LAYOUT_W x LAYOUT_H RGB thumbnail LAYOUT_FPS times a second, cached as LAYOUT_SCAN.
LAYOUT_SCAN = "layout_scan.json"
LAYOUT_RECIPE = "layout-v1"
LAYOUT_W, LAYOUT_H = 16, 9
LAYOUT_FPS = 1.0
# Two layouts whose correlation (each standardised over its 432 values) is this or more show the same picture: the
# measure of the feedback analysis on films 01-06 (epic #1253).
ALIKE = 0.9
# A stretch is soft when its edge width at the film's scale passes SOFT_EDGE, when it is SOFT_REL times its source's
# usual width, or when fewer than 1920 / MAX_UPSCALE source pixels span the output.
SOFT_EDGE = 4.0
SOFT_REL = 1.45
MAX_UPSCALE = 1.6
BLOCKY = 1.6


# --------------------------------------------------------------------------------------------------------- measures
def edge_width(gray: Any, step: int = STEP, contrast: float = EDGE_CONTRAST) -> tuple[float | None, int]:
    """(median edge width in pixels, number of strong edges) of one grey frame, rows and columns every ``step``."""
    import numpy as np

    frame = np.asarray(gray)
    widths = []
    for lines in (frame[step // 2::step, :], frame[:, step // 2::step].T):
        lines = np.ascontiguousarray(lines, dtype=np.int16)
        count = lines.shape[1] - 8
        if count < 2:
            continue
        # The 9-pixel window starting at each x: its spread (max - min) and its steepest one-pixel step.
        high = lines[:, :count].copy()
        low = lines[:, :count].copy()
        for k in range(1, 9):
            np.maximum(high, lines[:, k:k + count], out=high)
            np.minimum(low, lines[:, k:k + count], out=low)
        spread = high - low
        steps = np.abs(lines[:, 1:] - lines[:, :-1])
        steepest = steps[:, :count].copy()
        for k in range(1, 8):
            np.maximum(steepest, steps[:, k:k + count], out=steepest)
        # Counted once per edge: the steepest step sits at the window's centre.
        centred = (steps[:, 3:3 + count] == steepest) | (steps[:, 4:4 + count] == steepest)
        keep = centred & (spread >= contrast)
        widths.append(spread[keep].astype(np.float32) / np.maximum(steepest[keep], 1).astype(np.float32))
    found = np.concatenate(widths) if widths else np.zeros(0, np.float32)
    if len(found) < MIN_EDGES:
        return None, int(len(found))
    return round(float(np.median(found)), 3), int(len(found))


def texture_and_blocks(gray: Any, step: int = 4) -> tuple[float, float]:
    """(mean two-pixel difference, 8-pixel grid step strength) of one grey frame."""
    import numpy as np

    frame = np.asarray(gray)
    texture, blocks = [], []
    for lines in (frame[step // 2::step, :], frame[:, step // 2::step].T):
        lines = lines.astype(np.int16)
        if lines.shape[1] < 17:
            continue
        one = np.abs(lines[:, 1:] - lines[:, :-1]).mean(axis=0)
        two = np.abs(lines[:, 2:] - lines[:, :-2])
        texture.append(float(two.mean()))
        grid = one[7::8]
        rest = (one.sum() - grid.sum()) / max(1, len(one) - len(grid))
        blocks.append(float(grid.mean() / max(rest, 1e-3)))
    if not texture:
        return 0.0, 1.0
    return round(sum(texture) / len(texture), 3), round(max(blocks), 3)


def thumbnail(gray: Any, size: tuple[int, int] = THUMB) -> Any:
    """A small grey picture (area average), for motion between samples."""
    import numpy as np

    frame = np.asarray(gray, dtype=np.float32)
    height, width = frame.shape[:2]
    cols, rows = size
    ys = (np.arange(rows + 1) * height // rows).astype(int)
    xs = (np.arange(cols + 1) * width // cols).astype(int)
    summed = np.add.reduceat(np.add.reduceat(frame, ys[:-1], axis=0), xs[:-1], axis=1)
    counts = np.outer(np.diff(ys), np.diff(xs)).astype(np.float32)
    return summed / np.maximum(counts, 1)


def shift(before: Any, after: Any) -> tuple[float, float]:
    """How far the picture moved from ``before`` to ``after`` (phase correlation), as frame fractions (dx, dy)."""
    import numpy as np

    a = np.asarray(before, dtype=np.float32)
    b = np.asarray(after, dtype=np.float32)
    a = (a - a.mean()) * np.hanning(a.shape[0])[:, None] * np.hanning(a.shape[1])[None, :]
    b = (b - b.mean()) * np.hanning(b.shape[0])[:, None] * np.hanning(b.shape[1])[None, :]
    cross = np.fft.fft2(b) * np.conj(np.fft.fft2(a))
    cross /= np.maximum(np.abs(cross), 1e-6)
    surface = np.abs(np.fft.ifft2(cross))
    row, col = np.unravel_index(int(np.argmax(surface)), surface.shape)
    rows, cols = surface.shape
    dy = row if row <= rows // 2 else row - rows
    dx = col if col <= cols // 2 else col - cols
    return round(dx / cols, 4), round(dy / rows, 4)


def measure(gray: Any) -> dict[str, Any]:
    edge, edges = edge_width(gray)
    texture, blocks = texture_and_blocks(gray)
    return {"edge": edge, "edges": edges, "tex": texture, "block": blocks}


# -------------------------------------------------------------------------------------------------------------- scan
def read_pgm_header(stream: Any) -> tuple[int, int] | None:
    """Width and height from a binary PGM (P5) header, or None at the end of the stream."""
    fields: list[bytes] = []
    token = b""
    while len(fields) < 4:
        char = stream.read(1)
        if not char:
            return None
        if char.isspace():
            if token:
                fields.append(token)
                token = b""
        else:
            token += char
    if fields[0] != b"P5" or fields[3] != b"255":
        raise ValueError("unexpected frame format from FFmpeg")
    return int(fields[1]), int(fields[2])


def frames(ffmpeg: Path, video: Path, fps: float, width: int) -> Iterator[Any]:
    """Grey frames of ``video``, ``fps`` a second, at most ``width`` wide (never upscaled); decoded on the GPU when it
    gives the same frames (#1289)."""
    from engine.dubflow.media import hwdecode

    yield from hwdecode.resilient(lambda decode: _frames(ffmpeg, video, fps, width, decode),
                                  hwdecode.for_video(ffmpeg, video))


def _frames(ffmpeg: Path, video: Path, fps: float, width: int, decode: Any) -> Iterator[Any]:
    import numpy as np
    from engine.dubflow.media import hwdecode

    command = [str(ffmpeg), "-nostdin", "-v", "error", *hwdecode.inputs(decode), "-i", str(video), "-an", "-sn", "-dn",
               "-vf", hwdecode.chain(decode, f"scale='min(iw,{width})':-2:flags=area,format=gray", drop=f"fps={fps:g}"),
               "-c:v", "pgm", "-f", "image2pipe", "pipe:1"]

    def take(stream: Any) -> Any:
        header = read_pgm_header(stream)
        if header is None:
            return None
        w, h = header
        data = stream.read(w * h)
        return np.frombuffer(data, np.uint8).reshape(h, w) if len(data) == w * h else None

    yield from hwdecode.read(command, decode, take)


def identity_of(video: Path) -> dict[str, Any]:
    stat = video.stat()
    return {"recipe": LOOK_RECIPE, "video": str(video), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
            "fps": LOOK_FPS, "width": LOOK_WIDTH}


def load(cache: Path, identity: dict[str, Any] | None = None) -> dict[str, Any] | None:
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(saved, dict) or not isinstance(saved.get("samples"), list):
        return None
    if identity is not None and saved.get("identity") != identity:
        return None
    return saved


def scan(video: Path, *, ffmpeg: Path, cache: Path, identity: dict[str, Any], frame_source: Callable[..., Iterator[Any]] = frames,
         cancelled: Callable[[], bool] = lambda: False, progress: Callable[[float], None] | None = None,
         duration: float | None = None) -> dict[str, Any]:
    """Every ``1/LOOK_FPS`` s of the source: [t, edge, edges, tex, block, dx, dy]. Cached by the video's identity."""
    from engine.dubflow.product.job import Cancelled
    from .project import write_json

    saved = load(cache, identity)
    if saved is not None:
        return saved
    samples: list[list[Any]] = []
    previous = None
    size: list[int] | None = None
    expected = max(1.0, (duration or 0) * LOOK_FPS)
    for index, gray in enumerate(frame_source(ffmpeg, video, LOOK_FPS, LOOK_WIDTH)):
        if cancelled():
            raise Cancelled()
        size = size or [int(gray.shape[1]), int(gray.shape[0])]
        found = measure(gray)
        thumb = thumbnail(gray)
        dx, dy = shift(previous, thumb) if previous is not None else (0.0, 0.0)
        previous = thumb
        samples.append([round(index / LOOK_FPS, 3), found["edge"], found["edges"], found["tex"], found["block"],
                        round(dx * LOOK_FPS, 4), round(dy * LOOK_FPS, 4)])
        if progress and index % 20 == 0:
            progress(min(1.0, (index + 1) / expected))
    value = {"schema_version": 1, "identity": identity, "analysed": size, "samples": samples, "baseline": baseline(samples)}
    write_json(cache, value)
    return value


def looker(ffmpeg: Path) -> Callable[[Path, float, Path, Callable[[], bool]], dict[str, Any]]:
    """The plan's look scanner (``visual.Looker``) over the bundled FFmpeg; it also caches the source's colour layout
    next to its look scan (``LAYOUT_SCAN``), which a failure leaves out."""
    import subprocess

    def run(video: Path, duration: float, cache: Path, cancelled: Callable[[], bool]) -> dict[str, Any]:
        value = scan(video, ffmpeg=ffmpeg, cache=cache, identity=identity_of(video), cancelled=cancelled, duration=duration)
        try:
            layout_scan(video, ffmpeg=ffmpeg, cache=cache.with_name(LAYOUT_SCAN), identity=layout_identity(video),
                        cancelled=cancelled)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        return value
    return run


# ----------------------------------------------------------------------------------------------------- the layout
class Layout:
    """A source's colour layout once a second (#1255): whether two of its moments show the same picture."""

    def __init__(self, frames: bytes) -> None:
        import numpy as np

        size = LAYOUT_W * LAYOUT_H * 3
        self.count = len(frames) // size
        data = np.frombuffer(frames[:self.count * size], np.uint8).reshape(self.count, size).astype(np.float32)
        data -= data.mean(axis=1, keepdims=True)
        data /= data.std(axis=1, keepdims=True) + 1e-6
        self._data = data
        self._rows: dict[int, Any] = {}

    def index(self, t: float) -> int:
        return min(self.count - 1, max(0, int(round(t * LAYOUT_FPS))))

    def _row(self, index: int) -> Any:
        row = self._rows.get(index)
        if row is None:
            row = self._rows[index] = (self._data @ self._data[index]) / self._data.shape[1]
        return row

    def correlation(self, a: float, b: float) -> float:
        """How alike the pictures at source times ``a`` and ``b`` are, -1 to 1."""
        return float(self._row(self.index(a))[self.index(b)]) if self.count else 0.0

    def alike(self, a: float, b: float) -> bool:
        """Whether the source shows the same picture at ``a`` and at ``b`` (correlation ``ALIKE`` or more)."""
        return self.count > 0 and self.correlation(a, b) >= ALIKE - 1e-9


def layout_identity(video: Path) -> dict[str, Any]:
    stat = video.stat()
    return {"recipe": LAYOUT_RECIPE, "video": str(video), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
            "fps": LAYOUT_FPS, "layout": [LAYOUT_W, LAYOUT_H]}


def load_layout(cache: Path, identity: dict[str, Any] | None = None) -> bytes | None:
    """The cached layout frames (``LAYOUT_W`` x ``LAYOUT_H`` x 3 bytes each), or None (none, unreadable, stale)."""
    import base64
    import binascii

    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(saved, dict) or not isinstance(saved.get("frames"), str):
        return None
    if saved.get("size") != [LAYOUT_W, LAYOUT_H] or (identity is not None and saved.get("identity") != identity):
        return None
    try:
        return base64.b64decode(saved["frames"], validate=True)
    except (binascii.Error, ValueError):
        return None


def layout_of(frames: bytes | None) -> Layout | None:
    """The ``Layout`` of cached frames; None without frames or without numpy."""
    if not frames:
        return None
    try:
        return Layout(frames)
    except ImportError:
        return None


def layout_frames(ffmpeg: Path, video: Path, cancelled: Callable[[], bool]) -> bytes:
    """``video``'s RGB layout thumbnails, ``LAYOUT_FPS`` a second, concatenated; ValueError when FFmpeg fails or
    decodes nothing (never cached). Decoded on the GPU when it gives the same frames (#1289)."""
    from engine.dubflow.media import hwdecode

    return hwdecode.run_or_cpu(lambda decode: _layout_frames(ffmpeg, video, cancelled, decode),
                               hwdecode.for_video(ffmpeg, video))


def _layout_frames(ffmpeg: Path, video: Path, cancelled: Callable[[], bool], decode: Any) -> bytes:
    from engine.dubflow.media import hwdecode
    from engine.dubflow.product.job import Cancelled

    command = [str(ffmpeg), "-nostdin", "-v", "error", *hwdecode.inputs(decode), "-i", str(video), "-an", "-sn", "-dn",
               "-vf", hwdecode.chain(decode, f"scale={LAYOUT_W}:{LAYOUT_H}:flags=area,format=rgb24",
                                     drop=f"fps={LAYOUT_FPS:g}"), "-f", "rawvideo", "pipe:1"]
    if cancelled():
        raise Cancelled()
    chunks: list[bytes] = []
    try:
        for chunk in hwdecode.read(command, decode, lambda stream: stream.read(LAYOUT_W * LAYOUT_H * 3 * 64) or None,
                                   check=True, name=video.name):
            chunks.append(chunk)
            if cancelled():
                raise Cancelled()
    except RuntimeError as error:
        raise ValueError(f"FFmpeg gave no colour layout for {video.name} ({error})") from error
    data = b"".join(chunks)
    if len(data) < LAYOUT_W * LAYOUT_H * 3:
        raise ValueError(f"FFmpeg gave no colour layout for {video.name}")
    return data


def layout_scan(video: Path, *, ffmpeg: Path, cache: Path, identity: dict[str, Any],
                cancelled: Callable[[], bool] = lambda: False,
                frame_reader: Callable[[Path, Path, Callable[[], bool]], bytes] = layout_frames) -> bytes:
    """The source's layout frames, cached by the video's identity."""
    import base64
    from .project import write_json

    saved = load_layout(cache, identity)
    if saved is not None:
        return saved
    frames = frame_reader(ffmpeg, video, cancelled)
    write_json(cache, {"schema_version": 1, "identity": identity, "fps": LAYOUT_FPS, "size": [LAYOUT_W, LAYOUT_H],
                       "frames": base64.b64encode(frames).decode("ascii")})
    return frames


# ------------------------------------------------------------------------------------------------------- judgement
def _median(values: Sequence[float]) -> float | None:
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def baseline(samples: Sequence[Sequence[Any]]) -> dict[str, Any]:
    """The source's usual edge width (median of its judged samples) and texture."""
    edges = [float(s[1]) for s in samples if s[1] is not None and float(s[3]) >= FLAT_TEX]
    texture = [float(s[3]) for s in samples]
    return {"edge": round(_median(edges), 3) if edges else None, "tex": round(_median(texture), 3) if texture else None,
            "judged": len(edges)}


def between(samples: Sequence[Sequence[Any]], start: float, end: float) -> list[Sequence[Any]]:
    return [s for s in samples if start - 1e-6 <= float(s[0]) <= end + 1e-6]


def upscale(source_size: Sequence[int] | None, crop: Sequence[float] | None) -> float:
    """How many times the film enlarges the source: 1920 over the source pixels across the crop (or the 16:9 frame)."""
    if not source_size:
        return 1.0
    from .clean import base_rect

    width, height = float(source_size[0]), float(source_size[1])
    base_width = base_rect(width / height)[2] * width
    across = base_width * (float(crop[2]) if crop else 1.0)
    return round(OUTPUT_WIDTH / max(across, 1.0), 3)


def window_quality(scan_value: dict[str, Any] | None, start: float, end: float, crop: Sequence[float] | None,
                   source_size: Sequence[int] | None) -> dict[str, Any]:
    """What the film shows of [start, end] through ``crop``: upscale, edge width at the film's scale, blocks, motion,
    and ``soft`` with its reasons. Without a scan only the upscale is known."""
    factor = upscale(source_size, crop)
    result: dict[str, Any] = {"upscale": factor, "edge": None, "block": None, "soft": False, "reasons": []}
    if factor > MAX_UPSCALE:
        result["soft"] = True
        result["reasons"].append(f"upscale {factor:.2f}x")
    if not scan_value:
        return result
    samples = between(scan_value.get("samples") or [], start, end)
    if not samples:
        return result
    analysed = scan_value.get("analysed") or source_size
    # The analysis copy may be smaller than the source (4K is measured at 1920): edges are measured at its scale.
    measured = upscale(analysed, crop) if analysed else factor
    judged = [float(s[1]) for s in samples if s[1] is not None and float(s[3]) >= FLAT_TEX]
    blocks = [float(s[4]) for s in samples if float(s[3]) >= FLAT_TEX]
    motion = [(float(s[5]), float(s[6])) for s in samples[1:]]
    if motion:
        result["motion"] = [round(_median([m[0] for m in motion]), 4), round(_median([m[1] for m in motion]), 4)]
    if blocks:
        result["block"] = round(_median(blocks), 3)
        if result["block"] >= BLOCKY:
            result["soft"] = True
            result["reasons"].append(f"compression blocks {result['block']:.2f}")
    if judged:
        width = _median(judged)
        result["edge"] = round(width * max(1.0, measured), 3)
        usual = (scan_value.get("baseline") or {}).get("edge")
        if result["edge"] > SOFT_EDGE:
            result["soft"] = True
            result["reasons"].append(f"edges {result['edge']:.1f}px at 1080p")
        elif usual and width > SOFT_REL * float(usual):
            result["soft"] = True
            result["reasons"].append(f"softer than its source ({width:.1f} vs {float(usual):.1f}px)")
    return result
