"""Checking a rendered film frame by frame before anyone else sees it (ADR-0062, ADR-0064).

Seven checks, each returning time intervals of the film (seconds) and a contact sheet to review:

* **flash frames**: picture cuts closer together than ``FLASH_GAP`` (scdet at threshold ``CUT_THRESHOLD`` on a 480 px
  copy): a slice that starts or ends on the frames of another shot. ``STEP_RUN`` or more such short shots back to back
  are a timelapse's or hyperlapse's own cadence (the picture jumps every few frames), reported as ``steps``, not flashes.
  Since #1299, a short shot's cut is not counted when its frame is mostly the frame before it, moved
  (``coherence``); such a cut is a ``camera_moves`` entry instead. EN 14's 25 fps drone flight through a steel truss
  repeats a frame every 0.2 s at 30 fps, and the jump after each repeat passed scdet's threshold. A run of steps
  with some short shots left stays a run of steps (``steps``);
* **text on any frame**: the PP-OCRv4 detector on every frame at 640 px, so nothing big shows even for one frame;
* **text read at 1080p**: detection and recognition (``Recognizer``) every ``READ_EVERY`` s and in each interval the
  first check found. Each reading is classed by looking 0.4 s either side: the same words at the same place while the
  picture right around them changes is an ``overlay`` (a caption, credit or watermark burned onto the frame,
  semi-transparent ones included: their words read the same wherever the picture shows through), words that move with
  the picture are ``physical`` (a sign, a ship's name, a machine's logo), anything else ``unsure``. Since #1295 the box's
  edges decide: words whose box moved as a whole, even by a few pixels, are ``physical`` (a crane's sign under a slow
  orbit, a plate on a passing car), and words that stayed put while the picture right around them did not change (a
  ferry the camera follows, a plate on a tracked car) are ``unsure``, not ``overlay``;
* **black bars**: a straight dark edge (2–120 px at 1080p) on any side of a frame whose picture is otherwise lit,
  from row and column brightness (the bundled FFmpeg has no cropdetect, and cropdetect takes a logo on a bar for
  picture). Night and dark CG shots can still look like bars: review the sheet;
* **blur** (ADR-0064): every frame at 1080p, three numbers from every fourth row and column: the detail (mean
  two-pixel difference), the sharpness (one-pixel over two-pixel differences: low when edges are smeared over several
  pixels) and the 8-pixel blocks (one-pixel steps on the codec's 8-pixel grid over those elsewhere). A frame is
  ``blocky`` when its blocks pass ``BLOCKY_FILM`` with detail to show them (the Tập 3 7:28 seals on rippling water:
  2.0 against 1.0–1.6 elsewhere), ``soft`` when it lost most of its slice's detail and sharpness (an encoder starving,
  a focus pull), and a whole slice is ``soft`` when it is much less sharp than the film's own norm (an upscaled or
  out-of-focus source). Each slice of the plan is one judged stretch; without a plan the film is;
* **continuity** (ADR-0064): from the plan the film was rendered from, A/B/A splits of one source shot, jump cuts
  inside one shot, slices too short to read and shots shown again (``continuity``);
* **variety** (#1259): from the plan, the narration and the tagged shot sizes and marks, aerial runs, spec sentences
  without relief, look-alike repeats, long pauses on bare aerial cuts, insets, fog and the aerial share
  (``variety``, worked out by the caller and passed in).

**Speed** (#1295, DE 12: 25-28 min for a 9:49 film; ``stagetime.part`` times each check). The film is decoded on the
CPU (``GPU_DECODE``): on the Iris Xe the GPU decoder took 3.4 times the CPU's wall time for the cut scan, and it shares
the GPU with the detector. The every-frame detector runs on the GPU and the CPU at once (``Readers.frame_detector``:
twice the frames a second, the same boxes), the 1080p reads run ``READ_WORKERS`` frames at once, and the contact sheets
read a page's frames together (``_sheet_frames``). The cuts, the bars and the blur of a whole film come from one decode
(``picture_pass``, ADR-0078), beside the text checks where the PC has cores to spare.

Spans where the film shows a generated picture (the satellite map, data slides) and, on a render with graphics on,
the number cards and lower thirds, are skipped: their text is meant to be there.

A **partial** check (#1216, ADR-0072) re-reads only the film around the slices that changed since an earlier check:
the frame checks read ``AROUND`` s either side of each changed slice and answer for ``EDGE`` s of that (the rest is
context: a cut's previous frame, a reading's neighbours, a bar's run); everywhere else the earlier check's findings
stand. Continuity is read from the plan, so it always covers the whole film.

A **baseline** check (#1233, ADR-0075) is a partial check against another film's check (the English film for its
German version, the ``qa`` render for the final one). Its findings are first moved to this film's times, slice by
slice (``carried``): the two films show the same slices, but CTA inserts move their frames. They stand as
``inherited`` on the slices whose picture is the same. Spans where only the burned words differ (cards, lower thirds)
are re-read by the text checks only (``text_spans``).

**Own text** (#1233): a reading inside the box of words the film drew itself (``owntext.items``), while they are on
screen, is the film's own (``intended``, with ``own`` saying what drew it), however the OCR misread it. On a German
film each map and data slide is read once too, and the engine's English words in the film's own text are reported
(``english_text``).
"""
from __future__ import annotations

from concurrent import futures
from datetime import datetime, timezone
from difflib import SequenceMatcher
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
from typing import Any, Callable, Iterable, Iterator, Sequence

from engine.dubflow import resources
from engine.dubflow.media import hwdecode
from engine.dubflow.ocr.runtime import ordered_map

from . import clean, continuity, sheets, stagetime
from .variety import problem_times as variety_times
from .textcheck import Readers

FLASH_GAP = 0.45
STEP_RUN = 3
CUT_THRESHOLD = 9.0
# A cut the camera made (#1299). Both frames are taken grey at MOTION_W x MOTION_H. Each block of MOTION_BLOCK px with
# MOTION_TEXTURE of detail (mean deviation) is searched for in the frame before, within MOTION_REACH px. It counts as
# found when its best match differs by under MOTION_MATCH of its detail. When at least COHERENT of the blocks are
# found, the camera moved. EN 14: true cuts found at most 0.19 of their blocks, the truss jumps 0.56 to 0.9.
MOTION_W, MOTION_H = 192, 108
MOTION_BLOCK, MOTION_REACH = 12, 16
MOTION_TEXTURE, MOTION_MATCH = 4.0, 0.35
COHERENT = 0.5
TEXT_WIDTH = 640
READ_EVERY = 1.0
NEIGHBOUR = 0.4
# The film is decoded on the CPU (#1295): see the module notes.
GPU_DECODE = False
# Frames read at 1080p at once (#1295): while some wait on the detector, the others are being recognised on the CPU.
READ_WORKERS = 8
# The classing (#1295): thumbnails of every THUMB-th pixel, grey. Around words that stayed put, a RING of their height (at
# least RING_MIN px) is compared with the neighbour frame's: still under RING_STILL (mean grey difference). A box edge
# within EDGE_STILL of the frame width stayed; one shifted EDGE_MOVED or more moved.
THUMB = 4
RING_MIN, RING_STILL = 12, 3.0
EDGE_STILL, EDGE_MOVED = 0.002, 0.0025
BAR_FPS = 10
BAR_MIN, BAR_MAX = 2, 120
FPS = 30
# "labels" (#1285): lower thirds over footage of another source, read from the plan by check_film (``labels``).
CHECKS = ("flashes", "text", "read", "bars", "blur", "continuity", "variety", "labels")
# Where each frame check keeps its findings in check.json (a partial check needs the earlier ones).
REPORT_KEYS = {"flashes": "flashes", "text": "text", "read": "reads", "bars": "bars", "blur": "blur"}
# A partial check reads this many seconds either side of a changed slice and answers for EDGE s of them.
AROUND = 1.0
EDGE = 0.5
# blur: a frame with 8-pixel blocks this strong and at least BLOCK_TEX of detail is blocky.
BLOCKY_FILM = 1.8
BLOCK_TEX = 2.5
# A frame under SOFT_TEX of its slice's median detail and SOFT_SHARP under its slice's sharpness is soft…
SOFT_TEX = 0.6
SOFT_SHARP = 0.04
# …a slice is soft when its median sharpness is SLICE_SOFT under the film's; only frames with JUDGE_TEX of detail count.
SLICE_SOFT = 0.05
JUDGE_TEX = 2.0
# Flagged frames closer than this (s) make one interval; intervals shorter than BLUR_MIN are dropped.
BLUR_JOIN = 0.2
BLUR_MIN = 0.1
# read: frames to read less than BLOCK_GAP s apart come from one FFmpeg (a new one costs a seek from a keyframe); at
# most BLOCK_FRAMES frames per FFmpeg: FFmpeg refuses a select expression of about 100 terms or more (fewer with
# longer numbers), so a block stays well under that.
BLOCK_GAP = 4.0
BLOCK_FRAMES = 48
# blur: frames measured at once (numpy; the measure is light enough that more threads mostly wait for each other).
LOOK_WORKERS = 3


def _flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _skipped(t: float, skip: Sequence[Sequence[float]]) -> bool:
    return any(a <= t <= b for a, b in skip)


def merge(times: Sequence[float], gap: float, step: float) -> list[list[float]]:
    """Intervals [a, b] joining times less than ``gap`` apart; a lone time is one ``step`` long."""
    found: list[list[float]] = []
    for t in sorted(times):
        if found and t - found[-1][1] <= gap:
            found[-1][1] = t
        else:
            found.append([t, t])
    return [[round(a, 3), round(b + step, 3)] for a, b in found]


# ---------------------------------------------------------------------------------------------------------- partial
def joined(spans: Iterable[Sequence[float]], gap: float = 0.0) -> list[list[float]]:
    """Spans [a, b] in order, the ones less than ``gap`` apart (or overlapping) made one."""
    found: list[list[float]] = []
    for a, b in sorted((float(span[0]), float(span[1])) for span in spans):
        if found and a - found[-1][1] <= gap:
            found[-1][1] = max(found[-1][1], b)
        else:
            found.append([a, b])
    return found


def regions(spans: Sequence[Sequence[float]], duration: float) -> tuple[list[list[float]], list[list[float]]]:
    """(answered, read) of a partial check of the film spans ``spans`` (the changed slices): what it answers for, each
    span ``EDGE`` s wider, and what it reads, ``AROUND`` s wider, windows less than a second apart read as one."""
    def widened(by: float, gap: float) -> list[list[float]]:
        found = joined([(float(a) - by, float(b) + by) for a, b, *_ in spans], gap)
        return [[round(max(0.0, a), 3), round(min(duration, b), 3)] for a, b in found if min(duration, b) > max(0.0, a)]
    return widened(EDGE, 0.0), widened(AROUND, 1.0)


def _bounds(item: Any) -> tuple[float, float]:
    if isinstance(item, dict):
        if "time" in item:
            return float(item["time"]), float(item["time"])
        return float(item["start"]), float(item["end"])
    return float(item[0]), float(item[1])


def _bounded(item: Any, a: float, b: float) -> Any:
    if isinstance(item, dict):
        return {**item, "start": round(a, 3), "end": round(b, 3)}
    return [round(a, 3), round(b, 3), *item[2:]]


def _within(t: float, region: Sequence[Sequence[float]]) -> bool:
    return any(lo <= t < hi for lo, hi in region)


def _parts(a: float, b: float, region: Sequence[Sequence[float]], inside: bool) -> list[tuple[float, float]]:
    """The parts of [a, b] inside ``region`` (disjoint spans in order), or outside it."""
    if inside:
        return [(max(a, lo), min(b, hi)) for lo, hi in region if min(b, hi) > max(a, lo)]
    found, cursor = [], a
    for lo, hi in region:
        if hi <= cursor or lo >= b:
            continue
        if lo > cursor:
            found.append((cursor, lo))
        cursor = max(cursor, hi)
    if cursor < b:
        found.append((cursor, b))
    return found


def merge_findings(old: Sequence[Any], new: Sequence[Any], region: Sequence[Sequence[float]], duration: float) -> list[Any]:
    """A partial check's findings: the earlier check's (``old``) outside ``region``, the new ones inside it, in time
    order. A finding shorter than ``EDGE`` s (a flash, a reading) goes by its middle; a longer one (a bar, a blur run)
    is cut at the region's edges. Earlier findings past the film's end are dropped."""
    def kept(item: Any, inside: bool) -> list[Any]:
        a, b = _bounds(item)
        if b - a < EDGE:
            return [item] if _within((a + b) / 2, region) == inside else []
        return [_bounded(item, x, y) for x, y in _parts(a, b, region, inside) if y - x > 1e-3]

    found = [part for item in old if _bounds(item)[0] < duration for part in kept(item, False)]
    found += [part for item in new for part in kept(item, True)]
    return sorted(found, key=lambda item: _bounds(item))


# ---------------------------------------------------------------------------------------------------------- baseline
def _moved(item: Any, by: float, mark: bool) -> Any:
    if isinstance(item, dict):
        moved = dict(item)
        for key in ("time", "start", "end"):
            if key in moved:
                moved[key] = round(float(moved[key]) + by, 3)
        if mark:
            moved["inherited"] = True
        return moved
    return [round(float(item[0]) + by, 3), round(float(item[1]) + by, 3), *item[2:]]


def carried(items: Sequence[Any], segments: Sequence[Sequence[float]], mark: bool = True) -> list[Any]:
    """Another film's findings at this film's times: ``segments`` are [lo, hi, by], the stretches of the other film
    (its times) that this film shows too, ``by`` s later. A finding shorter than ``EDGE`` s goes by its middle; a longer
    one is cut at the segments' edges. Findings outside every segment are dropped (this film re-reads those parts).
    ``mark``: dict findings say ``inherited``."""
    found = []
    for item in items:
        a, b = _bounds(item)
        if b - a < EDGE:
            middle = (a + b) / 2
            segment = next((s for s in segments if float(s[0]) <= middle < float(s[1])), None)
            if segment is not None:
                found.append(_moved(item, float(segment[2]), mark))
            continue
        for lo, hi, by in segments:
            x, y = max(a, float(lo)), min(b, float(hi))
            if y - x > 1e-3:
                found.append(_moved(_bounded(item, x, y), float(by), mark))
    return sorted(found, key=lambda item: _bounds(item))


def carried_report(report: dict[str, Any], segments: Sequence[Sequence[float]]) -> dict[str, Any]:
    """The frame checks' findings of ``report`` (another film's check) at this film's times (``carried``)."""
    found: dict[str, Any] = {}
    for key in ("flashes", "steps", "camera_moves", "reads", "bars"):
        if key in report:
            found[key] = carried(report.get(key) or [], segments)
    if isinstance(report.get("text"), dict):
        found["text"] = {"intervals": carried(report["text"].get("intervals") or [], segments)}
    if isinstance(report.get("blur"), dict):
        found["blur"] = {"norm": report["blur"].get("norm"), "slices": carried(report["blur"].get("slices") or [], segments),
                         "intervals": carried(report["blur"].get("intervals") or [], segments)}
    return found


def _grid(start: float, end: float) -> tuple[float, float, float]:
    """(first frame's time, seek, length) to decode the film from ``start`` to ``end``: the seek sits half a frame
    before the first frame on the film's grid, so FFmpeg's exact seek keeps that frame and frame times stay exact. The
    seek is given to FFmpeg to the millisecond, and times FFmpeg reports from it are added to that same value."""
    first = math.floor(float(start) * FPS + 1e-6) / FPS
    seek = round(max(0.0, first - 0.5 / FPS), 3)
    return first, seek, round(float(end) - seek, 3)


# ---------------------------------------------------------------------------------------------------------- flashes
def parse_scdet(text: str) -> list[float]:
    """Cut times from ``metadata=print`` output (one ``lavfi.scd.time=`` per cut), in order, each once."""
    return sorted({float(t) for t in re.findall(r"lavfi\.scd\.time=([\d.]+)", text)})


def _decoder(ffmpeg: Path, film: Path) -> hwdecode.Decode | None:
    """How the checks decode the film: on the GPU when ``GPU_DECODE`` and it gives the same frames (#1289), else None
    (the CPU)."""
    return hwdecode.for_video(ffmpeg, film) if GPU_DECODE else None


def scene_cuts(ffmpeg: Path, film: Path, threshold: float = CUT_THRESHOLD,
               windows: Sequence[Sequence[float]] | None = None) -> list[float]:
    """The film's picture cuts (s), read from FFmpeg's log; with ``windows`` (a partial check), only inside those.

    Not from a ``metadata`` file: when the film's colour tags change mid-stream (a BT.601 slice among BT.709 ones),
    FFmpeg rebuilds the filters, which empties that file, so only the cuts after the last change were found (Tập 3,
    2026-12-03: 26 of 130). ``-reinit_filter 0`` keeps one filter chain over such a change, so the cut at the change
    itself is found too: a rebuilt ``scdet`` has no frame before it to compare with.

    A window is read from an exact seek; FFmpeg gives its cut times from the seek point.
    """
    found: set[float] = set()
    for seek, length in ([(None, None)] if windows is None else [_grid(a, b)[1:] for a, b, *_ in windows]):
        span = [] if seek is None else ["-ss", f"{seek:.3f}", "-t", f"{length:.3f}"]

        def log(chosen: hwdecode.Decode | None) -> str:
            try:
                result = subprocess.run([str(ffmpeg), "-nostdin", "-hide_banner", "-nostats", "-v", "info", "-reinit_filter",
                                         "0", *hwdecode.inputs(chosen), *span, "-i", str(film), "-an", "-vf",
                                         hwdecode.chain(chosen, f"scale=480:-2,scdet=threshold={threshold:g}:sc_pass=1,"
                                                                "metadata=print"), "-f", "null", "-"],
                                        check=True, capture_output=True, creationflags=_flags())
            except subprocess.CalledProcessError as error:
                if chosen is None:
                    raise
                raise hwdecode.Failed(str(error)) from error
            if chosen is not None and hwdecode.CHANGE in result.stderr:
                # The GPU decoder changed part-way: FFmpeg rebuilt scdet there, so the CPU reads it again.
                raise hwdecode.Failed("the GPU decoder changed")
            return result.stderr.decode("utf-8", errors="replace")

        # Decoded on the GPU when it gives the same frames (#1289): the same cuts.
        found |= {round((seek or 0.0) + t, 3) for t in parse_scdet(hwdecode.run_or_cpu(log, _decoder(ffmpeg, film)))}
    return sorted(found)


def short_runs(cuts: Sequence[float], skip: Sequence[Sequence[float]] = (), gap: float = FLASH_GAP) -> list[list[list[float]]]:
    """The short shots (cuts less than ``gap`` apart), grouped into runs of shots back to back."""
    kept = [t for t in cuts if not _skipped(t, skip)]
    runs: list[list[list[float]]] = []
    for a, b in zip(kept, kept[1:]):
        if b - a >= gap:
            continue
        shot = [round(a, 3), round(b, 3)]
        if runs and runs[-1][-1][1] == shot[0]:
            runs[-1].append(shot)
        else:
            runs.append([shot])
    return runs


def _left(run: list[list[float]], moves: set[float], gap: float) -> list[list[float]]:
    """A run's short shots once the camera's own jumps (``moves``) are not cuts: two shots either side of one are one."""
    kept = [t for t in [run[0][0], *(shot[1] for shot in run)] if t not in moves]
    return [[a, b] for a, b in zip(kept, kept[1:]) if b - a < gap]


def flashes(cuts: Sequence[float], skip: Sequence[Sequence[float]] = (), gap: float = FLASH_GAP,
            moves: Iterable[float] = ()) -> list[list[float]]:
    """Short shots alone or in pairs: frames of another shot at a joint. ``moves`` (#1299): cuts the camera made
    (``camera_moves``), which are not cuts."""
    moved = set(moves)
    return [shot for run in short_runs(cuts, skip, gap) if len(run) < STEP_RUN for shot in _left(run, moved, gap)]


def steps(cuts: Sequence[float], skip: Sequence[Sequence[float]] = (), gap: float = FLASH_GAP,
          moves: Iterable[float] = ()) -> list[list[float]]:
    """Runs of ``STEP_RUN`` or more short shots back to back, as [first cut, last cut, shots]: a timelapse or hyperlapse
    in the source jumping every few frames (a tunnel drive, a build site day by day), not flash frames. Look at the sheet
    when the footage is not a timelapse. A run whose every short shot goes once the camera's jumps (``moves``) are not
    cuts is not one. A run with some left stays a run, as it was: the Shenzhen film's time-lapse at 407 s found 0.41 to
    0.59 of its blocks, and the shots left between its cuts under ``COHERENT`` would otherwise be pairs, flashes."""
    moved = set(moves)
    return [[run[0][0], run[-1][1], len(run)] for run in short_runs(cuts, skip, gap)
            if len(run) >= STEP_RUN and _left(run, moved, gap)]


def coherence(before: Any, after: Any) -> float | None:
    """The share of ``after``'s detailed blocks found in ``before`` within ``MOTION_REACH`` px (both grey float
    frames of one size), or None when ``after`` has no detailed block (black, a flat colour). Near 1 when the camera
    moved, near 0 across a cut."""
    import numpy as np

    rows, cols = after.shape[0] // MOTION_BLOCK, after.shape[1] // MOTION_BLOCK
    height, width = rows * MOTION_BLOCK, cols * MOTION_BLOCK
    shown = after[:height, :width]
    blocks = shown.reshape(rows, MOTION_BLOCK, cols, MOTION_BLOCK)
    detail = np.abs(blocks - blocks.mean(axis=(1, 3), keepdims=True)).mean(axis=(1, 3))
    detailed = detail > MOTION_TEXTURE
    if not detailed.any():
        return None
    reach = MOTION_REACH
    padded = np.pad(before, reach, mode="edge")
    best = np.full((rows, cols), np.inf, np.float32)
    for dy in range(-reach, reach + 1):
        for dx in range(-reach, reach + 1):
            moved = padded[reach + dy:reach + dy + height, reach + dx:reach + dx + width]
            np.minimum(best, np.abs(shown - moved).reshape(rows, MOTION_BLOCK, cols, MOTION_BLOCK).mean(axis=(1, 3)), out=best)
    return float((best[detailed] < MOTION_MATCH * detail[detailed]).mean())


def camera_moves(ffmpeg: Path, film: Path, cuts: Sequence[float], skip: Sequence[Sequence[float]] = (),
                 cancelled: Callable[[], bool] = lambda: False) -> list[float]:
    """The cuts of short shots (``short_runs``) the camera made: their frame is mostly the frame before it, moved
    (``coherence`` at least ``COHERENT``). Only those cuts can make a flash or a step, so only their frames are read.
    Frames that cannot be read keep every cut, as before #1299."""
    import numpy as np

    asked = sorted({t for run in short_runs(cuts, skip) for shot in run for t in shot})
    if not asked:
        return []
    grey = np.array([0.299, 0.587, 0.114], np.float32)
    try:
        frames = {n: rgb.astype(np.float32) @ grey for n, rgb in
                  frames_at(ffmpeg, film, {n for t in asked for n in (round(t * FPS) - 1, round(t * FPS)) if n > 0},
                            cancelled, size=(MOTION_W, MOTION_H))}
    except (RuntimeError, OSError):
        return []
    found = []
    for t in asked:
        n = round(t * FPS)
        if n - 1 in frames and n in frames:
            share = coherence(frames[n - 1], frames[n])
            if share is not None and share >= COHERENT:
                found.append(t)
    return found


# ------------------------------------------------------------------------------------------------------------- text
def _spans(windows: Sequence[Sequence[float]] | None) -> list[tuple[float, float | None, float | None]]:
    """(first frame's time, seek, length) of each window to decode; the whole film without ``windows``."""
    return [(0.0, None, None)] if windows is None else [_grid(a, b) for a, b, *_ in windows]


def every_frame_text(ffmpeg: Path, film: Path, detector: Any, skip: Sequence[Sequence[float]] = (),
                     cancelled: Callable[[], bool] = lambda: False, windows: Sequence[Sequence[float]] | None = None
                     ) -> tuple[int, list[list[Any]]]:
    """(frames seen, intervals [a, b, most boxes, boxes of the last frame]) where the detector finds text; with
    ``windows`` (a partial check), only inside those."""
    from engine.dubflow.product.job import Cancelled

    hits: list[tuple[float, list[list[float]]]] = []
    count = 0

    def shown(first: float, seek: float | None, length: float | None) -> Iterator[tuple[float, Any]]:
        for index, rgb in enumerate(clean.frames(ffmpeg, film, f"scale={TEXT_WIDTH}:-2", start=seek, length=length,
                                                 gpu=GPU_DECODE)):
            if cancelled():
                raise Cancelled()
            yield first + index / FPS, rgb

    def detected(item: tuple[float, Any]) -> tuple[float, list[list[float]] | None]:
        t, rgb = item
        return t, None if _skipped(t, skip) else clean.detect(detector, rgb)

    for first, seek, length in _spans(windows):
        for t, boxes in ordered_map(detected, shown(first, seek, length), getattr(detector, "workers", 1)):
            count += 1
            if boxes:
                hits.append((t, boxes))
    intervals: list[list[Any]] = []
    for t, boxes in hits:
        if intervals and t - intervals[-1][1] <= 0.1:
            intervals[-1][1] = round(t, 3)
            intervals[-1][2] = max(intervals[-1][2], len(boxes))
            intervals[-1][3] = boxes
        else:
            intervals.append([round(t, 3), round(t, 3), len(boxes), boxes])
    return count, intervals


def frame_at(ffmpeg: Path, film: Path, t: float) -> Any:
    return next(clean.frames(ffmpeg, film, "null", start=max(0.0, t), length=0.05), None)


def frame_index(t: float) -> int:
    """The number of the film frame ``frame_at(t)`` reads: the first frame at or after its seek (``t`` to the
    millisecond, as FFmpeg is given it) on the ``FPS`` grid."""
    return max(0, math.ceil(float(f"{max(0.0, float(t)):.3f}") * FPS - 1e-6))


def _blocks(indexes: Iterable[int], gap: float = BLOCK_GAP, most: int = BLOCK_FRAMES) -> list[list[int]]:
    blocks: list[list[int]] = []
    for n in sorted(set(indexes)):
        if blocks and n - blocks[-1][-1] <= gap * FPS and len(blocks[-1]) < most:
            blocks[-1].append(n)
        else:
            blocks.append([n])
    return blocks


def frames_at(ffmpeg: Path, film: Path, indexes: Iterable[int], cancelled: Callable[[], bool] = lambda: False,
              size: tuple[int, int] | None = None, gap: float = BLOCK_GAP) -> Iterator[tuple[int, Any]]:
    """(number, RGB frame) of each film frame in ``indexes``, in order, at full size (or ``size``, width and height,
    scaled by area): the frames ``frame_at`` reads,
    from one FFmpeg per block of frames close together (``_blocks``) instead of one seek per frame (ADR-0077). Each
    block is read from an exact seek half a frame before its first frame, its frames kept by number (``select``, one
    filter chain over a colour-tag change so the count holds). A frame past the film's end is not yielded; an FFmpeg
    that fails raises ``RuntimeError`` (a lost block must not read as a block without text)."""
    from engine.dubflow.product.job import Cancelled

    for block in _blocks(indexes, gap):
        first = block[0]
        seek = round(max(0.0, (first - 0.5) / FPS), 3)
        base = round(seek * FPS + 0.5)  # the number of the first frame the seek keeps
        terms = "+".join(f"eq(n,{n - base})" for n in block)
        # The length limits what is read (an input option): ``select`` passes too few frames for an output limit.
        length = round((block[-1] + 1) / FPS - seek, 3)
        vf = "null" if size is None else f"scale={size[0]}:{size[1]}:flags=area"
        frames = clean.frames(ffmpeg, film, vf, drop=f"select='{terms}'", gpu=GPU_DECODE, start=seek, passthrough=True,
                              inputs=("-reinit_filter", "0", "-t", f"{length:.3f}"), check=True)
        try:
            for got, rgb in enumerate(frames):
                if cancelled():
                    raise Cancelled()
                yield block[got], rgb
                if got + 1 >= len(block):
                    break
        finally:
            frames.close()


def _similar(a: str, b: str) -> bool:
    return SequenceMatcher(None, a, b).ratio() >= 0.6


def _plain(text: str) -> str:
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def is_intended(text: str, intended: Sequence[str]) -> bool:
    """Whether a reading is one of the film's own words (a number card, a lower third, a label, the credits)."""
    plain = _plain(text)
    if not plain:
        return False
    return any(plain in other or SequenceMatcher(None, plain, other).ratio() >= 0.7 for other in intended)


def thumb(rgb: Any) -> Any:
    """The classing's grey thumbnail of a frame: every ``THUMB``-th pixel."""
    import numpy as np

    small = rgb[::THUMB, ::THUMB]
    return small.mean(axis=2).astype(np.float32) if small.ndim == 3 else small.astype(np.float32)


def classify(reading: Sequence[Any], here: Any, neighbours: Sequence[tuple[Any, list[list[Any]]]],
             intended: Sequence[str] = ()) -> str:
    """intended, overlay, physical or unsure (see the module notes)."""
    return _classify(reading, here.shape[:2], thumb(here), [(thumb(frame), found) for frame, found in neighbours],
                     intended)


def _ring(frame: Any, box: Sequence[int], pad: int, dx: int = 0, dy: int = 0) -> Any:
    """The pixels of ``frame`` (a thumbnail) around ``box`` (thumbnail px) out to ``pad``, the box itself left out,
    moved by (``dx``, ``dy``); None when the ring leaves the frame."""
    import numpy as np

    x0, y0, x1, y1 = box
    height, width = frame.shape[:2]
    a0, b0, a1, b1 = x0 - pad + dx, y0 - pad + dy, x1 + pad + dx, y1 + pad + dy
    if a0 < 0 or b0 < 0 or a1 > width or b1 > height or a1 - a0 < 3 or b1 - b0 < 3:
        return None
    patch = frame[b0:b1, a0:a1].astype(np.float32)
    mask = np.ones(patch.shape, bool)
    mask[pad:pad + (y1 - y0), pad:pad + (x1 - x0)] = False
    return patch[mask]


def _move(a: float, b: float, still: float, moved: float) -> int:
    """How two edge shifts (px) of a matched reading agree: 0 when both are within ``still``, 1 when both moved at least
    ``moved`` the same way by about as much (the box went with the picture), -1 otherwise."""
    if abs(a) <= still and abs(b) <= still:
        return 0
    if min(abs(a), abs(b)) >= moved and a * b > 0 and abs(a - b) <= max(2 * still, 0.5 * max(abs(a), abs(b))):
        return 1
    return -1


def _verdict(here: Any, frame: Any, box: Sequence[int], background: float) -> str:
    """One neighbour's word on words that stayed put (thumbnail px ``box``): ``overlay`` when the picture right around
    them changed, ``unsure`` when it or the whole picture did not (a ferry the camera follows, a plate on a tracked car)."""
    import numpy as np

    if background < 3.0:
        return "unsure"
    x0, y0, x1, y1 = box
    pad = max(RING_MIN // THUMB, y1 - y0)
    own = _ring(here, box, pad)
    still = _ring(frame, box, pad)
    if own is None or still is None:
        return "overlay"
    return "overlay" if float(np.abs(own - still).mean()) >= RING_STILL else "unsure"


def _classify(reading: Sequence[Any], size: Sequence[int], here: Any, neighbours: Sequence[tuple[Any, list[list[Any]]]],
              intended: Sequence[str] = ()) -> str:
    """``classify`` from the frames' grey thumbnails (``thumb``) and the full frame's ``size`` (height, width).

    Per neighbour with the same words: top and bottom edges within ``EDGE_STILL`` of the width and one side too (a
    partial reading moves the other) is words that stayed put; both side edges, or top and bottom, shifted at least
    ``EDGE_MOVED`` the same way is words that moved with the picture; anything else is words that moved when their
    middle went further than 1.5 % of the width and no word when it did not. Overlay beats physical beats unsure."""
    import numpy as np

    text, _score, (x0, y0, x1, y1) = reading
    if is_intended(text, intended):
        return "intended"
    height, width = size
    centre, tall = ((x0 + x1) / 2, (y0 + y1) / 2), max(1, y1 - y0)
    still, moved = EDGE_STILL * width, EDGE_MOVED * width
    box = (int(x0) // THUMB, int(y0) // THUMB, -(-int(x1) // THUMB), -(-int(y1) // THUMB))
    verdicts = set()
    for frame, readings in neighbours:
        match = next((r for r in readings if _similar(r[0], text)), None)
        if match is None or frame is None:
            continue
        mx0, my0, mx1, my1 = match[2]
        sides = _move(mx0 - x0, mx1 - x1, still, moved)
        rows = _move(my0 - y0, my1 - y1, still, moved)
        stayed = rows == 0 and (sides == 0 or min(abs(mx0 - x0), abs(mx1 - x1)) <= still)
        if stayed and 0.7 <= (my1 - my0) / tall <= 1.4:
            mask = np.ones(here.shape[:2], bool)
            mask[max(0, box[1] - 1):box[3] + 1, max(0, box[0] - 1):box[2] + 1] = False
            background = float(np.abs(here - frame)[mask].mean()) if mask.any() else 0.0
            verdicts.add(_verdict(here, frame, box, background))
        elif sides == 1 or rows == 1 or max(abs((mx0 + mx1) / 2 - centre[0]), abs((my0 + my1) / 2 - centre[1])) > 0.015 * width:
            verdicts.add("physical")
    for kind in ("overlay", "physical"):
        if kind in verdicts:
            return kind
    return "unsure"


def own_at(t: float, box: Sequence[float], items: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """The film's own words on screen at ``t`` whose box holds most of ``box`` (``owntext.at``)."""
    from .owntext import at
    return at(t, box, items) if items else None


def reading(r: Sequence[Any], t: float, here: Any, neighbours: Sequence[tuple[Any, list[list[Any]]]],
            intended: Sequence[str], own: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """One reading as the report keeps it: its words, score, box (frame fractions) and kind; a reading inside words
    the film drew (``own``) is ``intended`` and says what drew it."""
    return _reading(r, t, here.shape[:2], thumb(here), [(thumb(frame), found) for frame, found in neighbours],
                    intended, own)


def _reading(r: Sequence[Any], t: float, size: Sequence[int], here: Any, neighbours: Sequence[tuple[Any, list[list[Any]]]],
             intended: Sequence[str], own: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """``reading`` from the frames' grey thumbnails (``thumb``) and the full frame's ``size`` (height, width)."""
    height, width = size
    box = [round(r[2][0] / width, 4), round(r[2][1] / height, 4), round(r[2][2] / width, 4), round(r[2][3] / height, 4)]
    found = {"text": r[0], "score": r[1], "box": box, "kind": _classify(r, size, here, neighbours, intended)}
    item = own_at(t, box, own)
    if item is not None:
        found.update(kind="intended", own=item["kind"])
    return found


def read_text(ffmpeg: Path, film: Path, times: Sequence[float], readers: Readers, duration: float,
              cancelled: Callable[[], bool] = lambda: False, intended: Sequence[str] = (),
              own: Sequence[dict[str, Any]] = ()) -> list[dict[str, Any]]:
    """Real readings at the given times, each classed against the frames ``NEIGHBOUR`` s either side and against the
    film's own words (``own``: ``owntext.items``).

    The frames are those ``frame_at`` reads, decoded in blocks (``frames_at``) and read ``READ_WORKERS`` (or
    ``readers.workers``, if more) at a time:
    first the given times, then the neighbours of the times that read something. Only a grey thumbnail (``thumb``)
    of a frame that read something is kept for the classing."""
    workers = max(int(getattr(readers, "workers", 1)), READ_WORKERS)

    def read(item: tuple[int, Any]) -> tuple[int, tuple[int, int], Any, list[list[Any]]]:
        n, rgb = item
        found = readers.read(rgb)
        return n, rgb.shape[:2], thumb(rgb) if found else None, found

    def read_all(indexes: Iterable[int]) -> dict[int, tuple[tuple[int, int], Any, list[list[Any]]]]:
        return {n: (size, small, readings)
                for n, size, small, readings in ordered_map(read, frames_at(ffmpeg, film, indexes, cancelled), workers)}

    main = read_all(frame_index(t) for t in times)
    hit = [t for t in times if main.get(frame_index(t)) and main[frame_index(t)][2]]
    around = {t: [other for other in (t - NEIGHBOUR, t + NEIGHBOUR) if 0 <= other < duration - 0.05] for t in hit}
    seen = read_all(frame_index(other) for others in around.values() for other in others
                    if frame_index(other) not in main) if around else {}
    seen.update(main)
    found = []
    for t in hit:
        size, here, readings = main[frame_index(t)]
        neighbours = [(seen[frame_index(other)][1], seen[frame_index(other)][2]) for other in around[t]
                      if frame_index(other) in seen]
        found.append({"time": round(t, 3), "reads": [_reading(r, t, size, here, neighbours, intended, own)
                                                      for r in readings]})
    return found


def slide_time(start: float, end: float) -> float:
    """When a map or data slide is read for its words: 60 % of the way in (every element has faded in), on the film's
    frame grid, at least half a second in and 0.3 s before its end."""
    seconds = end - start
    t = start + max(min(0.5, seconds / 2), min(seconds - 0.3, 0.6 * seconds))
    return round(math.floor(t * FPS + 1e-6) / FPS, 3)


def read_slides(ffmpeg: Path, film: Path, slides: Sequence[dict[str, Any]], readers: Readers,
                cancelled: Callable[[], bool] = lambda: False) -> list[dict[str, Any]]:
    """One reading of each map and data slide (``slides``: {start, end, where}): {time, where, texts}."""
    from engine.dubflow.product.job import Cancelled

    found = []
    for slide in slides:
        if cancelled():
            raise Cancelled()
        t = slide_time(float(slide["start"]), float(slide["end"]))
        frame = frame_at(ffmpeg, film, t)
        if frame is None:
            continue
        found.append({"time": t, "where": slide.get("where") or "slide", "texts": [r[0] for r in readers.read(frame)]})
    return found


def english_text(reads: Sequence[dict[str, Any]], slides: Sequence[dict[str, Any]], foreign: Callable[[str], list[str]],
                 fixed: Sequence[dict[str, Any]] = ()) -> list[dict[str, Any]]:
    """The engine's English words a German film shows (``foreign``: a reading's English words): what its receipt
    already tells (``fixed``), each map or data slide's reading, and the film's own words read on the 1080p readings
    (one finding per thing drawn and words, with every time it was read). Readings inside a ``fixed`` span are left to
    it."""
    found = [dict(item) for item in fixed]
    covered = [(float(item["start"]), float(item["end"])) for item in fixed if "start" in item and "end" in item]
    for item in slides:
        words = foreign(" | ".join(item.get("texts") or []))
        if words:
            found.append({"where": item["where"], "time": item["time"], "text": " | ".join(item["texts"])[:200], "words": words})
    grouped: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}
    for item in reads:
        t = float(item["time"])
        if _skipped(t, covered):
            continue
        for r in item.get("reads") or []:
            if r.get("kind") != "intended":
                continue
            words = foreign(str(r.get("text") or ""))
            if not words:
                continue
            key = (str(r.get("own") or "own words"), tuple(words))
            if key in grouped:
                grouped[key]["times"].append(round(t, 3))
            else:
                grouped[key] = {"where": key[0], "time": round(t, 3), "times": [round(t, 3)], "text": str(r["text"])[:200],
                                "words": words}
    found += grouped.values()
    return sorted(found, key=lambda item: float(item.get("time", item.get("start", 0.0))))


# ------------------------------------------------------------------------------------------------------------- bars
def bar_edges(gray: Any, dark: float = clean.DARK) -> dict[str, int]:
    """Black bars of one grey frame, in 1080p pixels per side: a dark straight edge with lit picture right inside it."""
    import numpy as np

    frame = np.asarray(gray, dtype=np.float32)
    height, width = frame.shape[:2]
    box = clean.picture_box(frame, dark)
    if box is None:
        return {}
    rows = frame[:, int(width * 0.15):int(width * 0.85)].mean(axis=1)
    cols = frame[int(height * 0.15):int(height * 0.85)].mean(axis=0)
    x1, y1 = int(round(box[0] * width)), int(round(box[1] * height))
    x2, y2 = int(round(box[2] * width)), int(round(box[3] * height))
    edges: dict[str, int] = {}

    def lit(values: Any) -> bool:
        return len(values) > 0 and float(values.mean()) >= 2 * dark

    if y1 > 0 and lit(rows[y1:y1 + 3]):
        edges["top"] = round(y1 * 1080 / height)
    if y2 < height and lit(rows[max(0, y2 - 3):y2]):
        edges["bottom"] = round((height - y2) * 1080 / height)
    if x1 > 0 and lit(cols[x1:x1 + 3]):
        edges["left"] = round(x1 * 1920 / width)
    if x2 < width and lit(cols[max(0, x2 - 3):x2]):
        edges["right"] = round((width - x2) * 1920 / width)
    return {side: px for side, px in edges.items() if BAR_MIN <= px <= BAR_MAX}


def bar_marks(edges: dict[str, int]) -> list[list[float]]:
    """Boxes [x0, y0, x1, y1] (frame fractions) over the bars, for the contact sheet."""
    sides = {"top": lambda px: [0, 0, 1, px / 1080], "bottom": lambda px: [0, 1 - px / 1080, 1, 1],
             "left": lambda px: [0, 0, px / 1920, 1], "right": lambda px: [1 - px / 1920, 0, 1, 1]}
    return [sides[side](px) for side, px in edges.items() if side in sides]


def black_bars(ffmpeg: Path, film: Path, skip: Sequence[Sequence[float]] = (),
               cancelled: Callable[[], bool] = lambda: False, windows: Sequence[Sequence[float]] | None = None
               ) -> list[dict[str, Any]]:
    """Black bar intervals {start, end, edges}; with ``windows`` (a partial check), only inside those."""
    import numpy as np
    from engine.dubflow.product.job import Cancelled

    width, height = 960, 540
    hits: list[tuple[float, dict[str, int]]] = []

    def bars(span: list[str], decode: hwdecode.Decode | None) -> Iterator[Any]:
        yield from hwdecode.read([str(ffmpeg), "-nostdin", "-v", "error", *hwdecode.inputs(decode), *span, "-i", str(film),
                                  "-an", "-vf", hwdecode.chain(decode, f"scale={width}:{height},format=gray",
                                                               drop=f"fps={BAR_FPS}"), "-f", "rawvideo", "-"],
                                 decode, lambda stream: (lambda data: data if len(data) == width * height else None)(
                                     stream.read(width * height)))

    for first, seek, length in _spans(windows):
        span = [] if seek is None else ["-ss", f"{seek:.3f}", "-t", f"{length:.3f}"]
        # Decoded on the GPU when it gives the same frames (#1289).
        for index, data in enumerate(hwdecode.resilient(lambda decode: bars(span, decode), _decoder(ffmpeg, film))):
            if cancelled():
                raise Cancelled()
            t = round(first + index / BAR_FPS, 3)
            if _skipped(t, skip):
                continue
            edges = bar_edges(np.frombuffer(data, np.uint8).reshape(height, width))
            if edges:
                hits.append((t, edges))
    return bar_intervals(hits)


def bar_intervals(hits: Sequence[tuple[float, dict[str, int]]]) -> list[dict[str, Any]]:
    """The intervals {start, end, edges} of the frames (time, edges) that show black bars, ``BAR_FPS`` a second."""
    intervals: list[dict[str, Any]] = []
    for t, edges in hits:
        if intervals and t - intervals[-1]["end"] <= 1.5 / BAR_FPS:
            intervals[-1]["end"] = round(t, 3)
            for side, px in edges.items():
                intervals[-1]["edges"][side] = max(intervals[-1]["edges"].get(side, 0), px)
        else:
            intervals.append({"start": round(t, 3), "end": round(t, 3), "edges": dict(edges)})
    for item in intervals:
        item["end"] = round(item["end"] + 1 / BAR_FPS, 3)
    return intervals


# ------------------------------------------------------------------------------------------------------------- blur
def frame_look(gray: Any) -> tuple[float, float, float]:
    """(sharpness, detail, blocks) of one grey 1080p frame from every fourth row and column (see the module notes).

    Each of the two directions gives: the one-pixel steps along its lines, their mean per position across the lines
    (the profile, whose every 8th value is the codec grid), and the two-pixel steps. The steps are taken in uint8
    (larger minus smaller) and summed as integers, so every mean is exact and the numbers are the ones a float mean of
    int16 differences gives, bit for bit (ADR-0077), at a third of the work."""
    import numpy as np

    def steps(a: Any, b: Any) -> Any:
        return np.maximum(a, b) - np.minimum(a, b)

    found = []
    rows, cols = gray[2::4], np.ascontiguousarray(gray[:, 2::4])
    # Along the rows the positions are columns (summed over axis 0); down the columns they are rows (axis 1).
    for one, two, lines in ((steps(rows[:, 1:], rows[:, :-1]), steps(rows[:, 2:], rows[:, :-2]), 0),
                            (steps(cols[1:], cols[:-1]), steps(cols[2:], cols[:-2]), 1)):
        sums = one.sum(axis=lines, dtype=np.int64)
        count = one.shape[lines]
        profile = sums / count
        grid = profile[7::8]
        rest = (profile.sum() - grid.sum()) / max(1, len(profile) - len(grid))
        off_grid = (int(sums.sum()) - int(sums[7::8].sum())) / (one.size - count * len(grid))
        detail = float(two.sum(dtype=np.int64) / two.size)
        found.append((float(off_grid) / max(detail, 1e-3), detail, float(grid.mean()) / max(float(rest), 1e-3)))
    return ((found[0][0] + found[1][0]) / 2, (found[0][1] + found[1][1]) / 2, max(found[0][2], found[1][2]))


def gray_frames(ffmpeg: Path, film: Path, width: int = 1920, height: int = 1080, *, start: float | None = None,
                length: float | None = None) -> Iterator[Any]:
    """Every frame of ``film`` (``length`` s of it from the seek ``start``) as a grey ``height`` x ``width`` array;
    decoded as the module notes say (``GPU_DECODE``)."""
    yield from hwdecode.resilient(lambda decode: _gray_frames(ffmpeg, film, width, height, start, length, decode),
                                  _decoder(ffmpeg, film))


def _gray_frames(ffmpeg: Path, film: Path, width: int, height: int, start: float | None, length: float | None,
                 decode: hwdecode.Decode | None) -> Iterator[Any]:
    import numpy as np

    span = [] if start is None else ["-ss", f"{start:.3f}", "-t", f"{length:.3f}"]

    def take(stream: Any) -> Any:
        data = stream.read(width * height)
        return np.frombuffer(data, np.uint8).reshape(height, width) if len(data) == width * height else None

    yield from hwdecode.read([str(ffmpeg), "-nostdin", "-v", "error", *hwdecode.inputs(decode), *span, "-i", str(film),
                              "-an", "-vf", hwdecode.chain(decode, f"scale={width}:{height}:flags=area,format=gray"),
                              "-f", "rawvideo", "-"], decode, take)


def _median(values: Sequence[float]) -> float | None:
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def judge_blur(samples: Sequence[Sequence[float]], spans: Sequence[Sequence[float]], skip: Sequence[Sequence[float]] = (),
               film_norm: float | None = None) -> dict[str, Any]:
    """Blocky and soft intervals from per-frame [t, sharpness, detail, blocks], judged per span (the plan's slices).
    ``film_norm``: the film's sharpness from an earlier, whole check (a partial check reads too little to know it).

    Returns {"norm": the film's median sharpness, "slices": soft slices, "intervals": [{start, end, kind, ...}]}."""
    kept = [s for s in samples if not _skipped(float(s[0]), skip)]
    judged = [float(s[1]) for s in kept if float(s[2]) >= JUDGE_TEX]
    norm = _median(judged) if film_norm is None else float(film_norm)
    stretches = [(float(a), float(b)) for a, b in spans] or ([(0.0, float(kept[-1][0]) + 1.0)] if kept else [])
    flagged: list[tuple[float, str, float, float, float]] = []
    soft_slices: list[dict[str, Any]] = []
    for low, high in stretches:
        inside = [s for s in kept if low <= float(s[0]) < high]
        if not inside:
            continue
        sharp = _median([float(s[1]) for s in inside if float(s[2]) >= JUDGE_TEX])
        detail = _median([float(s[2]) for s in inside]) or 0.0
        if sharp is not None and norm is not None and sharp < norm - SLICE_SOFT:
            soft_slices.append({"start": round(low, 3), "end": round(high, 3), "sharpness": round(sharp, 3),
                                "film_sharpness": round(norm, 3), "detail": round(detail, 2)})
        for t, frame_sharp, frame_detail, blocks in ((float(a), float(b), float(c), float(d)) for a, b, c, d in inside):
            if blocks >= BLOCKY_FILM and frame_detail >= BLOCK_TEX:
                flagged.append((t, "blocky", frame_sharp, frame_detail, blocks))
            elif (sharp is not None and detail >= 2 * JUDGE_TEX and frame_detail < SOFT_TEX * detail
                  and frame_sharp < sharp - SOFT_SHARP):
                flagged.append((t, "soft", frame_sharp, frame_detail, blocks))
    intervals: list[dict[str, Any]] = []
    for t, kind, frame_sharp, frame_detail, blocks in sorted(flagged):
        last = intervals[-1] if intervals else None
        if last is not None and t - last["end"] <= BLUR_JOIN:
            last["end"] = round(t, 3)
            last["frames"] += 1
            last["kinds"].add(kind)
            last["blocks"] = round(max(last["blocks"], blocks), 2)
            last["detail"] = round(min(last["detail"], frame_detail), 2)
        else:
            intervals.append({"start": round(t, 3), "end": round(t, 3), "frames": 1, "kinds": {kind},
                              "blocks": round(blocks, 2), "detail": round(frame_detail, 2)})
    found = []
    for item in intervals:
        item["end"] = round(item["end"] + 1 / FPS, 3)
        if item["end"] - item["start"] < BLUR_MIN - 1e-6:
            continue
        item["kind"] = "blocky" if "blocky" in item["kinds"] else "soft"
        del item["kinds"]
        found.append(item)
    return {"norm": round(norm, 3) if norm is not None else None, "slices": soft_slices, "intervals": found}


def blur(ffmpeg: Path, film: Path, spans: Sequence[Sequence[float]] = (), skip: Sequence[Sequence[float]] = (),
         cancelled: Callable[[], bool] = lambda: False, frame_source: Callable[..., Iterator[Any]] = gray_frames,
         windows: Sequence[Sequence[float]] | None = None, film_norm: float | None = None,
         workers: int = LOOK_WORKERS) -> dict[str, Any]:
    """The blur check over every frame of ``film`` (see ``judge_blur``); with ``windows`` (a partial check), over
    those only, judged against ``film_norm``. ``workers`` frames are measured at once."""
    from engine.dubflow.product.job import Cancelled

    samples: list[list[float]] = []

    def shown(first: float, seek: float | None, length: float | None) -> Iterator[tuple[float, Any]]:
        frames = frame_source(ffmpeg, film) if seek is None else frame_source(ffmpeg, film, start=seek, length=length)
        for index, gray in enumerate(frames):
            if cancelled():
                raise Cancelled()
            t = first + index / FPS
            if not _skipped(t, skip):
                yield t, gray

    for first, seek, length in _spans(windows):
        for t, look in ordered_map(lambda item: (item[0], frame_look(item[1])), shown(first, seek, length), workers):
            samples.append([round(t, 3), *(round(value, 4) for value in look)])
    result = judge_blur(samples, spans, skip, film_norm)
    result["frames"] = len(samples)
    return result


def _picture_beside() -> bool:
    """Whether the picture pass runs while the text is detected: on a PC with cores to spare in the user's budget (the
    detector mostly waits on the GPU)."""
    return (resources.configured() or resources.machine_threads()) >= 12


# --------------------------------------------------------------------------------------------------- one shared decode
BAR_W, BAR_H = 960, 540


def picture_pass(ffmpeg: Path, film: Path, skip: Sequence[Sequence[float]] = (),
                 cancelled: Callable[[], bool] = lambda: False, workers: int = LOOK_WORKERS) -> dict[str, Any]:
    """What ``scene_cuts``, ``black_bars`` and ``blur`` measure over a whole film, from one decode instead of three
    (ADR-0078): {"cuts", "bars": intervals, "looks": [t, sharpness, detail, blocks] per frame}.

    FFmpeg scales each frame for the three as they do on their own; the grey 1080p frame and the small one for the bars
    come stacked in one picture, the cuts in the log. ``fps=10`` keeps frames 1, 4, 7… of a 30 fps film, at 0, 0.1,
    0.2… s: the same frames are taken here."""
    import numpy as np
    from engine.dubflow.product.job import Cancelled

    width, height, every = 1920, 1080, FPS // BAR_FPS
    size = width * (height + BAR_H)
    graph = (f"[0:v]split=3[cut][look][bar];[cut]scale=480:-2,scdet=threshold={CUT_THRESHOLD:g}:sc_pass=1,metadata=print,nullsink;"
             f"[look]scale={width}:{height}:flags=area,format=gray[top];"
             f"[bar]scale={BAR_W}:{BAR_H},format=gray,pad={width}:{BAR_H}[low];[top][low]vstack[out]")
    bars: list[tuple[float, dict[str, int]]] = []
    looks: list[list[float]] = []

    def measure(item: tuple[int, bytes]) -> tuple[int, Any, Any]:
        n, data = item
        page = np.frombuffer(data, np.uint8).reshape(height + BAR_H, width)
        look = None if _skipped(n / FPS, skip) else frame_look(page[:height])
        edges = None
        if n % every == 1 and not _skipped(round(n // every / BAR_FPS, 3), skip):
            edges = bar_edges(page[height:, :BAR_W])
        return n, look, edges

    with tempfile.TemporaryFile() as log:  # a file: FFmpeg never waits on a full pipe
        process = subprocess.Popen([str(ffmpeg), "-nostdin", "-hide_banner", "-nostats", "-v", "info", "-reinit_filter", "0",
                                    "-i", str(film), "-an", "-filter_complex", graph, "-map", "[out]", "-f", "rawvideo", "-"],
                                   stdout=subprocess.PIPE, stderr=log, creationflags=_flags())

        def shown() -> Iterator[tuple[int, bytes]]:
            n = 0
            while len(data := process.stdout.read(size)) == size:
                if cancelled():
                    raise Cancelled()
                yield n, data
                n += 1

        try:
            for n, look, edges in ordered_map(measure, shown(), workers):
                if look is not None:
                    looks.append([round(n / FPS, 3), *(round(value, 4) for value in look)])
                if edges:
                    bars.append((round(n // every / BAR_FPS, 3), edges))
            code = process.wait()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()
        log.seek(0)
        text = log.read().decode("utf-8", errors="replace")
    if code:
        raise RuntimeError(f"FFmpeg: {text[-400:]}")
    return {"cuts": sorted({round(t, 3) for t in parse_scdet(text)}), "bars": bar_intervals(bars), "looks": looks}


# ------------------------------------------------------------------------------------------------------------ check
# Frames of a sheet up to this far apart come from one decode: a seek decodes from the keyframe before, seconds back.
SHEET_GAP = 8.0


def _sheet_frames(ffmpeg: Path, film: Path, times: Sequence[float], tile: tuple[int, int]) -> dict[float, Any]:
    """The film's frame at each of ``times`` at ``tile`` size; a time that cannot be read is left out."""
    asked: dict[int, list[float]] = {}
    for t in times:
        asked.setdefault(frame_index(t), []).append(t)
    try:
        return {t: rgb for n, rgb in frames_at(ffmpeg, film, asked, size=tile, gap=SHEET_GAP) for t in asked[n]}
    except (RuntimeError, OSError):
        return {}


def _sheets(*args: Any, **kwargs: Any) -> list[str]:
    """``sheets.build``, timed as check_film's "sheets" part (#1295)."""
    with stagetime.part("sheets"):
        return sheets.build(*args, frames=_sheet_frames, **kwargs)


def check(film: Path, *, ffmpeg: Path, duration: float, readers: Readers | None, out: Path,
          skip: Sequence[Sequence[float]] = (), checks: Sequence[str] = CHECKS, every: float = READ_EVERY,
          intended: Sequence[str] = (), cancelled: Callable[[], bool] = lambda: False,
          plan: dict[str, Any] | None = None, cuts: dict[str, Sequence[float]] | None = None,
          partial: dict[str, Any] | None = None, basis: dict[str, Any] | None = None,
          own: dict[str, Any] | None = None, variety: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run the chosen checks on ``film``; writes ``out/check.json`` and the contact sheets into ``out``. ``intended``:
    the film's own words (cards, lower thirds, labels, credits), read but not flagged. ``plan`` (the plan the film was
    rendered from) and ``cuts`` (each source's shot cuts) feed the blur check's slices and the continuity check.

    ``partial`` (#1216): {"spans": the film spans of the slices changed since an earlier check, "previous": that
    check's report, "report": what to say about it}: the frame checks read only around those spans and the earlier
    findings stand everywhere else (see the module notes). A baseline check (#1233) adds "text_spans" (spans the text
    checks alone read again: words drawn over a picture that is the same) and "judge" (the slices whose blur is judged
    again; default "spans"), and gives "previous" at this film's times (``carried_report``). ``basis``: what this check
    saw, kept in check.json for the next partial check to compare with.

    ``own`` (#1233): {"items": the film's own words (``owntext.items``), "language", "language_from", and on a German
    film "foreign" (a reading's English words), "slides" (the maps and data slides, {start, end, where}) and "fixed"
    (English words the receipt tells)}.

    ``variety`` (#1259): the plan's variety report (``variety.analyse``), kept in check.json with its contact sheet;
    its findings make the film not clean."""
    # A whole film's cuts, bars and blur come from one decode (ADR-0078), beside the text checks where there is room.
    ended = threading.Event()
    executor = shared = None
    if partial is None and {"flashes", "bars", "blur"} <= set(checks) and _decoder(ffmpeg, film) is None:
        executor = futures.ThreadPoolExecutor(1, thread_name_prefix="dubflow-picture")
        shared = executor.submit(picture_pass, ffmpeg, film, skip, lambda: ended.is_set() or cancelled())
    try:
        if shared is not None and not _picture_beside():
            with stagetime.part("picture"):
                futures.wait([shared])
        return _checked(film, ffmpeg=ffmpeg, duration=duration, readers=readers, out=out, skip=skip, checks=checks, every=every,
                        intended=intended, cancelled=cancelled, plan=plan, cuts=cuts, partial=partial, basis=basis, own=own,
                        variety=variety, shared=shared)
    finally:
        ended.set()
        if executor is not None:
            executor.shutdown(wait=True, cancel_futures=True)


def _checked(film: Path, *, ffmpeg: Path, duration: float, readers: Readers | None, out: Path, skip: Sequence[Sequence[float]],
             checks: Sequence[str], every: float, intended: Sequence[str], cancelled: Callable[[], bool],
             plan: dict[str, Any] | None, cuts: dict[str, Sequence[float]] | None, partial: dict[str, Any] | None,
             basis: dict[str, Any] | None, own: dict[str, Any] | None, variety: dict[str, Any] | None, shared: Any) -> dict[str, Any]:
    """``check``'s work; ``shared``: the running ``picture_pass`` of a whole film, or None."""
    intended = [plain for plain in (_plain(text) for text in intended) if len(plain) >= 2]
    own = own or {}
    out.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {"film": str(film), "duration": round(duration, 3), "skipped": [list(span) for span in skip]}
    previous = (partial or {}).get("previous") or {}
    changed = joined((partial or {}).get("spans", []))
    answered, windows = regions(changed, duration) if partial is not None else (None, None)
    # The text checks also read again where only the drawn words differ.
    worded = joined([*changed, *(partial or {}).get("text_spans", [])])
    answered_text, windows_text = regions(worded, duration) if partial is not None else (None, None)
    judged = joined((partial or {}).get("judge", changed))

    def merged(old: Any, new: Sequence[Any], region: Sequence[Sequence[float]] | None = None) -> list[Any]:
        if partial is None:
            return list(new)
        return merge_findings(old or [], new, answered if region is None else region, duration)

    made: dict[str, list[str]] = {}
    # [a, b, most boxes, boxes]: boxes only for what this check saw (check.json keeps [a, b, most boxes]).
    text_items: list[list[Any]] = []
    fresh: list[list[Any]] = []
    if "text" in checks and readers is not None:
        with stagetime.part("text"):
            detector = getattr(readers, "frame_detector", None) or readers.detector
            frames, fresh = every_frame_text(ffmpeg, film, detector, skip, cancelled, windows=windows_text)
        earlier = [[a, b, n, []] for a, b, n, *_ in (previous.get("text") or {}).get("intervals", [])]
        text_items = merged(earlier, fresh, answered_text)
        result["text"] = {"frames": frames, "frames_with_text": sum(round((b - a) * FPS) + 1 for a, b, *_ in text_items),
                          "intervals": [[a, b, n] for a, b, n, _boxes in text_items]}
    if "read" in checks and readers is not None:
        times = {round(k * every + every / 2, 3) for k in range(int(duration / every))}
        times |= {round((a + b) / 2, 3) for a, b, *_ in fresh}
        times = sorted(t for t in times if t < duration - 0.05 and not _skipped(t, skip)
                       and (answered_text is None or _within(t, answered_text)))
        with stagetime.part("read"):
            found_reads = read_text(ffmpeg, film, times, readers, duration, cancelled, intended, own.get("items") or ())
        result["reads"] = merged(previous.get("reads"), found_reads, answered_text)
        result["read_frames"] = len(times)
        if own.get("foreign") and own.get("slides"):
            # A German film's maps and data slides, read once each for the engine's English words.
            result["slide_reads"] = read_slides(ffmpeg, film, own["slides"], readers, cancelled)
    picture = None
    if shared is not None:
        with stagetime.part("picture"):
            picture = shared.result()
    if "flashes" in checks:
        # The film's own picture cuts; ``cuts`` stays each source's shot cuts for the continuity check.
        with stagetime.part("flashes"):
            film_cuts = scene_cuts(ffmpeg, film, windows=windows) if picture is None else picture["cuts"]
            # The camera's own jumps are not cuts (#1299).
            moves = camera_moves(ffmpeg, film, film_cuts, skip, cancelled)
        result["flashes"] = merged(previous.get("flashes"), flashes(film_cuts, skip, moves=moves))
        result["steps"] = merged(previous.get("steps"), steps(film_cuts, skip, moves=moves))
        result["camera_moves"] = merged(previous.get("camera_moves"), [[t, round(t + 1 / FPS, 3)] for t in moves])
    if "bars" in checks:
        with stagetime.part("bars"):
            result["bars"] = merged(previous.get("bars"), black_bars(ffmpeg, film, skip, cancelled, windows=windows)
                                    if picture is None else picture["bars"])
    if "blur" in checks:
        spans = [(float(piece["at"]), float(piece["at"]) + float(piece["end"]) - float(piece["start"]))
                 for piece in continuity.footage(plan or {}) if not piece.get("kind")]
        if partial is None:
            with stagetime.part("blur"):
                result["blur"] = (blur(ffmpeg, film, spans, skip, cancelled) if picture is None else
                                  {**judge_blur(picture["looks"], spans, skip), "frames": len(picture["looks"])})
        else:
            # Only the changed slices are judged, against the film's sharpness from the earlier check.
            before = previous.get("blur") or {}
            spans = [span for span in spans if any(min(span[1], hi) - max(span[0], lo) > 1e-3 for lo, hi in judged)]
            with stagetime.part("blur"):
                found = blur(ffmpeg, film, spans, skip, cancelled, windows=windows, film_norm=before.get("norm"))
            result["blur"] = {"norm": found["norm"], "frames": found["frames"],
                              "slices": merged(before.get("slices"), found["slices"], judged),
                              "intervals": merged(before.get("intervals"), found["intervals"], judged)}
    if "continuity" in checks and plan is not None:
        result["continuity"] = continuity.analyse(plan, cuts or {})
    if "variety" in checks and variety is not None:
        result["variety"] = variety
    if own.get("language"):
        result["language"] = {"film": own["language"], "from": own.get("language_from")}
    if own.get("foreign"):
        result["english_text"] = english_text(result.get("reads", []), result.get("slide_reads", []), own["foreign"],
                                              own.get("fixed") or ())
    if "flashes" in result:
        made["flashes"] = _sheets(ffmpeg, film, [sheets.Item((a + b) / 2, f"{a:.2f}-{b:.2f}s flash ({round((b - a) * FPS)} fr)")
                                                      for a, b in result["flashes"]], out, "flashes")
        made["steps"] = _sheets(ffmpeg, film, [sheets.Item((a + b) / 2, f"{a:.2f}-{b:.2f}s {n} steps (timelapse?)")
                                                    for a, b, n in result["steps"]], out, "steps")
    if "text" in result:
        made["text"] = _sheets(ffmpeg, film, [sheets.Item((a + b) / 2, f"{a:.2f}-{b:.2f}s ({round((b - a) * FPS) + 1} fr)",
                                                               [[x, y, x + w, y + h] for x, y, w, h in boxes])
                                                   for a, b, _n, boxes in text_items], out, "text")
    if "reads" in result:
        flagged = [item for item in result["reads"] if any(r["kind"] in ("overlay", "unsure") for r in item["reads"])]
        made["reads"] = _sheets(ffmpeg, film, [sheets.Item(item["time"], f"{item['time']:.2f}s " + " / ".join(
            f"{r['kind']}: {r['text']}" for r in item["reads"] if r["kind"] != "intended"),
            [r["box"] for r in item["reads"] if r["kind"] in ("overlay", "unsure")]) for item in flagged], out, "reads")
    if "bars" in result:
        made["bars"] = _sheets(ffmpeg, film, [sheets.Item((item["start"] + item["end"]) / 2,
                                                               f"{item['start']:.2f}-{item['end']:.2f}s {item['edges']}", bar_marks(item["edges"]))
                                                   for item in result["bars"]], out, "bars")
    if "blur" in result:
        found = result["blur"]
        made["blur"] = _sheets(ffmpeg, film, [
            *(sheets.Item((item["start"] + item["end"]) / 2, f"{item['start']:.2f}-{item['end']:.2f}s {item['kind']} "
                          f"blocks {item['blocks']:.2f} detail {item['detail']:.1f}") for item in found["intervals"]),
            *(sheets.Item((item["start"] + item["end"]) / 2, f"{item['start']:.2f}-{item['end']:.2f}s soft slice "
                          f"{item['sharpness']:.3f} < film {item['film_sharpness']:.3f}") for item in found["slices"])],
            out, "blur")
    if "continuity" in result:
        made["continuity"] = _sheets(ffmpeg, film, [sheets.Item(t + 0.2, f"{t:.2f}s {label}")
                                                         for t, label in continuity.problem_times(result["continuity"])],
                                          out, "continuity")
    if "variety" in result:
        made["variety"] = _sheets(ffmpeg, film, [sheets.Item(t, f"{t:.2f}s {label}")
                                                      for t, label in variety_times(result["variety"])], out, "variety")
    if result.get("english_text"):
        made["english_text"] = _sheets(ffmpeg, film, [
            sheets.Item(float(item.get("time", (float(item.get("start", 0.0)) + float(item.get("end", 0.0))) / 2)),
                        f"{item['where']}: {' '.join(item['words'])}") for item in result["english_text"]], out, "english_text")
    overlay = [r for item in result.get("reads", []) for r in item["reads"] if r["kind"] == "overlay"]
    unsure = [r for item in result.get("reads", []) for r in item["reads"] if r["kind"] == "unsure"]
    result["summary"] = {"flashes": len(result.get("flashes", [])), "steps": len(result.get("steps", [])),
                         "camera_moves": len(result.get("camera_moves", [])),
                         "text_intervals": len(text_items),
                         "overlay_text": len(overlay), "unsure_text": len(unsure),
                         "physical_text": sum(1 for item in result.get("reads", []) for r in item["reads"] if r["kind"] == "physical"),
                         "bars": len(result.get("bars", [])),
                         "blocky": sum(1 for item in (result.get("blur") or {}).get("intervals", []) if item["kind"] == "blocky"),
                         "soft": sum(1 for item in (result.get("blur") or {}).get("intervals", []) if item["kind"] == "soft"),
                         "soft_slices": len((result.get("blur") or {}).get("slices", [])),
                         **{key: (result.get("continuity") or {}).get("summary", {}).get(key, 0)
                            for key in ("splits", "jump_cuts", "short", "repeats")}}
    summary = result["summary"]
    if "english_text" in result:
        summary["english_text"] = len(result["english_text"])
    if "variety" in result:
        summary.update(result["variety"].get("summary") or {})
        summary["untagged_share"] = ((result["variety"].get("numbers") or {}).get("untagged") or {}).get("share", 0.0)
    summary["clean"] = not (result.get("flashes") or overlay or unsure or result.get("bars") or summary["blocky"]
                            or summary["soft"] or summary["soft_slices"] or summary["splits"] or summary["jump_cuts"]
                            or summary["short"] or summary["repeats"] or result.get("english_text")
                            or any((result.get("variety") or {}).get("summary", {}).values()))
    result["sheets"] = made
    result["checked_at"] = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    if partial is not None:
        result["partial"] = {**(partial.get("report") or {}), "spans": answered_text,
                             "seconds": round(sum(b - a for a, b in answered_text), 3)}
        if partial.get("text_spans"):
            result["partial"]["picture_spans"] = answered
            result["partial"]["picture_seconds"] = round(sum(b - a for a, b in answered), 3)
    if basis is not None:
        result["basis"] = basis
    (out / "check.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result
