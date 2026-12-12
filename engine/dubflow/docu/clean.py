"""Clean picture without covers (ADR-0062): a free 16:9 crop per slice that shows no text at all.

Covers (a blurred caption band, a blurred logo) read as patches. The clean framing never draws one: every footage
slice shows a window of its source, at most ``ZMAX`` times closer than the full 16:9 frame (``ZMAX_SHARP`` on
sources sharp enough to stay native 1080p), placed so no text detected anywhere in that stretch of the shot falls
inside it, and kept inside the source's real picture (letterbox and pillarbox bars measured per shot).

Geometry: a crop is ``[x, y, size]``, fractions of the source's *16:9 frame* (the largest centred 16:9 rectangle of
the source): ``x, y`` its top-left corner, ``size`` its width and height as a share of that frame (zoom = 1/size).

The scan (``scan``) samples the whole frame at ``SCAN_FPS`` with DubFlow's PP-OCRv4 detector, and measures each
sample's picture box from its brightness profile (column and row means over the middle band, so a channel logo
printed on a bar does not widen the box the way FFmpeg's cropdetect would). ``runs`` turns that into clean windows:
stretches of one shot where one fixed crop avoids every text box, every logo-like region (text seen in at least
``PRESENCE`` of the samples: faint watermarks the detector misses now and then) and the shot's bars.

A tag that comes and goes (an uploader's name, a channel logo, a date stamp flashed now and then, #1215) is under
``PRESENCE`` and between samples most of the time. ``recurring`` finds one by its spot: text at the same place near an
edge or corner in at least ``RECUR`` separate appearances. Every window of the source keeps its crop away from it; where
no crop within the zoom cap can, the windows are cut ``TAG_PAD`` s around every appearance the scan saw.

A watermark anywhere, the middle of the frame too (#1295: a faint ©CLOUDPEAK the detector caught on a quarter of the
samples), is found by ``stamps``: small text at one spot in ``STAMP_SHOTS`` or more different shots, at least
``STAMP_SHARE`` of the source's shots, and on ``STAMP_RATE`` of the samples of those shots. The picture changes at every
cut and the words stay where they were, so they are on the frame, not in the scene (a sign on a tower that lands at the
same spot in two or three views of a montage is seen in few of its shots, now and then). Every window keeps its crop
away from it, a ``physical_text`` stretch too; where no crop can, the source has no clean window.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

ZMAX = 1.3
ZMAX_SHARP = 1.5
OUTPUT_WIDTH = 1920
SCAN_FPS = 2.0
SCAN_WIDTH = 960
SCAN_RECIPE = "clean-scan-v1"
WINDOWS_RECIPE = "clean-windows-v5"  # v5: watermarks anywhere in the frame (stamps, #1295)
STEP = 0.01          # crop positions are searched on this grid (frame fractions)
MARGIN = 0.012       # a crop keeps this far from any text box
PAD = 0.5            # text this close before or after a stretch still counts against it
EDGE = 0.35          # a window keeps this far from a picture change
MIN_RUN = 1.5        # the shortest clean window kept
PRESENCE = 0.12      # text in this share of a source's samples counts as always there (a faint watermark)
DARK = 12            # mean brightness (0-255) at or below which a row or column is a black bar
MIN_PICTURE = 0.6    # a frame whose picture box is smaller than this share is a dark scene, not bars
BAR_MIN = 0.002      # a bar narrower than this share of the frame is rounding, not a bar
RECUR = 3            # text at one spot in this many separate appearances is a recurring tag (#1215)
RECUR_GAP = 4.0      # samples of one spot less than this many seconds apart are one appearance
TAG_PAD = 2.0        # where no crop keeps a recurring tag out, windows keep this far from each of its appearances
# A stretch tagged physical_text (#1272, ``set_shot_sizes`` marks): text in the picture itself (NASA and BOEING painted on
# a rocket, NO STEP on a panel) may show where it sits inside PHYSICAL_BOX [x0, y0, x1, y1]. Text and marks reaching
# the frame's edges and corners (an uploader's tag, a channel logo, a camera id, a date) or its bottom band (captions,
# lower thirds) are still kept out.
PHYSICAL_BOX = (0.08, 0.08, 0.92, 0.78)
# A watermark (#1295, ``stamps``): text at one spot in this many shots and this share of the source's shots, on this
# share of the samples of those shots, no wider or taller than this (frame fractions).
STAMP_SHOTS, STAMP_SHARE, STAMP_RATE = 3, 0.3, 0.4
STAMP_W, STAMP_H = 0.3, 0.1

Crop = tuple[float, float, float]
Box = Sequence[float]


# ---------------------------------------------------------------------------------------------------------- geometry
def base_rect(aspect: float, target: float = 16 / 9) -> tuple[float, float, float, float]:
    """The largest centred 16:9 rectangle (or ``target`` width/height: a product video's 9:16 frame or 1080×1200 media
    area, #1110) of a frame with this width/height ratio, as (left, top, width, height) fractions."""
    if aspect >= target:
        width = target / aspect
        return (1 - width) / 2, 0.0, width, 1.0
    height = aspect / target
    return 0.0, (1 - height) / 2, 1.0, height


def to_base(box: Box, rect: Sequence[float]) -> list[float]:
    """A frame box [x, y, w, h] in the 16:9 frame's own fractions."""
    left, top, width, height = rect
    x, y, w, h = box
    return [(x - left) / width, (y - top) / height, w / width, h / height]


def zmax_for(width: int | None, height: int | None, cap: float | None = None) -> float:
    """How close a crop may get: 1.3, or up to 1.5 when the source's 16:9 frame is wide enough to stay native 1080p;
    never past ``cap`` (the project's max_zoom, #1271) when one is given."""
    if not width or not height:
        natural = ZMAX
    else:
        base_width = min(float(width), float(height) * 16 / 9)
        natural = round(min(ZMAX_SHARP, max(ZMAX, base_width / OUTPUT_WIDTH)), 3)
    return round(min(natural, float(cap)), 3) if cap else natural


def physical_spot(box: Sequence[float]) -> bool:
    """Whether a box [x, y, w, h] (frame fractions) lies where text in the picture itself sits, away from where overlays
    go (``PHYSICAL_BOX``)."""
    x, y, w, h = (float(value) for value in box[:4])
    x0, y0, x1, y1 = PHYSICAL_BOX
    return x >= x0 and y >= y0 and x + w <= x1 and y + h <= y1


def in_spans(t: float, spans: Sequence[Sequence[float]]) -> bool:
    return any(float(span[0]) <= t <= float(span[1]) for span in spans)


def overlays_only(boxes: Sequence[Sequence[float]]) -> list[list[float]]:
    """``boxes`` without those where text in the picture sits (``physical_spot``)."""
    return [list(box) for box in boxes if not physical_spot(box)]


def best_crop(boxes: Sequence[Box], zmax: float) -> tuple[float, float, float, float] | None:
    """(zoom, x, y, size) of the least zoomed 16:9 crop of the frame avoiding every box (the most centred among
    equals), or None when only a crop closer than ``zmax`` would."""
    import numpy as np

    if not boxes:
        return 1.0, 0.0, 0.0, 1.0
    found = np.array([list(box) for box in boxes], dtype=np.float32)
    x0, y0 = found[:, 0] - MARGIN, found[:, 1] - MARGIN
    x1, y1 = found[:, 0] + found[:, 2] + MARGIN, found[:, 1] + found[:, 3] + MARGIN
    zoom = 1.0
    while zoom <= zmax + 1e-6:
        size = 1 / zoom
        spots = np.arange(0, 1 - size + 1e-6, STEP, dtype=np.float32)
        if len(spots) == 0:
            spots = np.array([0.0], np.float32)
        xs, ys = np.meshgrid(spots, spots, indexing="xy")
        hit = np.zeros(xs.shape, bool)
        for i in range(len(found)):
            hit |= (xs < x1[i]) & (xs + size > x0[i]) & (ys < y1[i]) & (ys + size > y0[i])
        free = ~hit
        if free.any():
            cx, cy = xs + size / 2 - 0.5, ys + size / 2 - 0.5
            distance = np.where(free, cx * cx + cy * cy, 9)
            k = np.unravel_index(np.argmin(distance), distance.shape)
            return round(zoom, 3), round(float(xs[k]), 4), round(float(ys[k]), 4), round(size, 4)
        zoom = round(zoom + 0.02, 3)
    return None


def persistent(samples: Sequence[tuple[float, Sequence[Box]]], presence: float = PRESENCE, cols: int = 64,
               rows: int = 36) -> list[list[float]]:
    """Logo-like regions: grid cells covered by text in at least ``presence`` of the samples (the detector misses a
    faint watermark on some frames, so it counts as present on all of them), grouped into boxes. The centred lower
    band (captions come and go with speech), regions in the middle of the frame (titles and labels that recur, not a
    channel's mark: the frames that show them already hold their boxes) and big areas are left out."""
    import numpy as np

    if not samples:
        return []
    grid = np.zeros((rows, cols), np.float32)
    for _, boxes in samples:
        seen = np.zeros((rows, cols), bool)
        for x, y, w, h in boxes:
            c0, r0 = max(0, int(x * cols)), max(0, int(y * rows))
            c1, r1 = min(cols, int(np.ceil((x + w) * cols))), min(rows, int(np.ceil((y + h) * rows)))
            seen[r0:r1, c0:c1] = True
        grid += seen
    hot = grid >= presence * len(samples)
    done = np.zeros_like(hot)
    found = []
    for j in range(rows):
        for i in range(cols):
            if not hot[j, i] or done[j, i]:
                continue
            stack, cells = [(j, i)], []
            done[j, i] = True
            while stack:
                a, b = stack.pop()
                cells.append((a, b))
                for da, db in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    na, nb = a + da, b + db
                    if 0 <= na < rows and 0 <= nb < cols and hot[na, nb] and not done[na, nb]:
                        done[na, nb] = True
                        stack.append((na, nb))
            ys, xs = [c[0] for c in cells], [c[1] for c in cells]
            x, y = min(xs) / cols, min(ys) / rows
            w, h = (max(xs) + 1) / cols - x, (max(ys) + 1) / rows - y
            centre, middle = x + w / 2, y + h / 2
            if y > 0.6 and 0.3 < centre < 0.7:
                continue
            if 0.25 < centre < 0.75 and 0.2 < middle < 0.8:
                continue
            if w > 0.5 or h > 0.35:
                continue
            found.append([round(x - 0.01, 4), round(y - 0.01, 4), round(w + 0.02, 4), round(h + 0.02, 4)])
    return found


def _tag_spot(box: Box) -> bool:
    """Where an uploader's tag, a channel logo or a date stamp sits: not the centred caption band (captions come and go
    with speech), not the middle of the frame (signs and labels in the picture), not a big area (a title card)."""
    x, y, w, h = box
    centre, middle = x + w / 2, y + h / 2
    if y > 0.6 and 0.3 < centre < 0.7:
        return False
    if 0.25 < centre < 0.75 and 0.2 < middle < 0.8:
        return False
    return w <= 0.5 and h <= 0.35


def _same_spot(a: Box, b: Box) -> bool:
    """Two text boxes at one spot: the same height and line, overlapping across at least half the narrower one (a
    tag's box widens and narrows with what the detector sees of it)."""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    if abs((ay + ah / 2) - (by + bh / 2)) > 0.02 or not 0.6 <= bh / max(ah, 1e-6) <= 1.6:
        return False
    return min(ax + aw, bx + bw) - max(ax, bx) >= 0.5 * min(aw, bw)


def appearances(times: Sequence[float], gap: float = RECUR_GAP, step: float = 1 / SCAN_FPS) -> list[list[float]]:
    """The separate stretches [first, last + step] of sample times less than ``gap`` apart."""
    spans: list[list[float]] = []
    for t in sorted(times):
        if spans and t - spans[-1][1] + step <= gap:
            spans[-1][1] = t + step
        else:
            spans.append([t, t + step])
    return [[round(a, 3), round(b, 3)] for a, b in spans]


def recurring(samples: Sequence[tuple[float, Sequence[Box]]], least: int = RECUR,
              gap: float = RECUR_GAP) -> list[tuple[list[float], list[list[float]]]]:
    """Tags that come and go (#1215): (box [x, y, w, h], appearances) of text seen at one spot near an edge or corner in
    at least ``least`` separate appearances, most appearances first. A tag shown now and then is missed between the
    scan's samples, so the spot counts against every window of the source, not only the samples that caught it."""
    clusters: list[tuple[list[float], list[float], list[float]]] = []  # (first box, union [x0, y0, x1, y1], times)
    rows: dict[int, list[int]] = {}
    for t, boxes in samples:
        for box in boxes:
            if not _tag_spot(box):
                continue
            x, y, w, h = (float(v) for v in box)
            row = int((y + h / 2) / 0.02)
            match = next((k for near in (row - 1, row, row + 1) for k in rows.get(near, ())
                          if _same_spot(clusters[k][0], (x, y, w, h))), None)
            if match is None:
                rows.setdefault(row, []).append(len(clusters))
                clusters.append(([x, y, w, h], [x, y, x + w, y + h], [float(t)]))
                continue
            _, union, times = clusters[match]
            union[:] = [min(union[0], x), min(union[1], y), max(union[2], x + w), max(union[3], y + h)]
            if times[-1] != float(t):
                times.append(float(t))
    found = []
    for _, (x0, y0, x1, y1), times in clusters:
        spans = appearances(times, gap)
        if len(spans) >= least:
            found.append(([round(x0 - 0.01, 4), round(y0 - 0.01, 4), round(x1 - x0 + 0.02, 4), round(y1 - y0 + 0.02, 4)], spans))
    return sorted(found, key=lambda item: (-len(item[1]), item[0]))


def _caption_spot(box: Box) -> bool:
    """The centred lower band, where captions come and go with speech (each counts by its own samples)."""
    x, y, w, _h = box
    return y > 0.6 and 0.3 < x + w / 2 < 0.7


def stamps(samples: Sequence[tuple[float, Sequence[Box]]], cuts: Sequence[float], least: int = STAMP_SHOTS,
           share: float = STAMP_SHARE, rate: float = STAMP_RATE) -> list[tuple[list[float], int]]:
    """Watermarks (#1295): (box [x, y, w, h], shots) of small text seen at one spot (``_same_spot``) in at least
    ``least`` different shots and ``share`` of the source's shots (those the scan sampled), on ``rate`` of the samples
    of those shots, anywhere but the caption band. The detector misses a faint mark on some frames but sees it in shot
    after shot; text in the scene does not stay at one spot of the frame when the picture cuts to another view."""
    import bisect

    bounds = sorted(float(cut) for cut in cuts)
    clusters: list[tuple[list[float], list[float], set[int], set[float]]] = []  # (first box, union, shots, times)
    rows: dict[int, list[int]] = {}
    per_shot: dict[int, int] = {}
    for t, boxes in samples:
        shot = bisect.bisect_right(bounds, float(t))
        per_shot[shot] = per_shot.get(shot, 0) + 1
        for box in boxes:
            x, y, w, h = (float(v) for v in box[:4])
            if w > STAMP_W or h > STAMP_H or _caption_spot((x, y, w, h)):
                continue
            row = int((y + h / 2) / 0.02)
            match = next((k for near in (row - 1, row, row + 1) for k in rows.get(near, ())
                          if _same_spot(clusters[k][0], (x, y, w, h))), None)
            if match is None:
                rows.setdefault(row, []).append(len(clusters))
                clusters.append(([x, y, w, h], [x, y, x + w, y + h], {shot}, {float(t)}))
                continue
            _, union, seen, times = clusters[match]
            union[:] = [min(union[0], x), min(union[1], y), max(union[2], x + w), max(union[3], y + h)]
            seen.add(shot)
            times.add(float(t))
    found = []
    for _, (x0, y0, x1, y1), seen, times in clusters:
        sampled = sum(per_shot[shot] for shot in seen)
        if len(seen) >= least and len(seen) >= share * len(per_shot) and len(times) >= rate * sampled:
            found.append(([round(x0 - 0.01, 4), round(y0 - 0.01, 4), round(x1 - x0 + 0.02, 4), round(y1 - y0 + 0.02, 4)],
                          len(seen)))
    return sorted(found, key=lambda item: (-item[1], item[0]))


def _with_tags(fixed: list[list[float]], tags: Sequence[tuple[list[float], list[list[float]]]], rect: Sequence[float],
               zmax: float, low: float, high: float) -> tuple[list[list[float]], list[list[float]]]:
    """``fixed`` (16:9-frame boxes a crop keeps out) with every recurring tag a crop within ``zmax`` can also keep out,
    and the spans [a, b] around the appearances of those it cannot, between ``low`` and ``high``."""
    cut: list[list[float]] = []
    for box, spans in tags:
        seen = _visible([to_base(box, rect)])
        if not seen:
            continue
        if best_crop(fixed + seen, zmax) is not None:
            fixed = fixed + seen
            continue
        cut += [[a - TAG_PAD, b + TAG_PAD] for a, b in spans if a - TAG_PAD < high and b + TAG_PAD > low]
    return fixed, cut


def picture_box(gray: Any, dark: float = DARK) -> list[float] | None:
    """The picture's box [x1, y1, x2, y2] (frame fractions, right and bottom exclusive) in one grey frame: columns and
    rows whose mean brightness over the middle 70 % of the frame is above ``dark``. None for a dark frame."""
    import numpy as np

    frame = np.asarray(gray, dtype=np.float32)
    height, width = frame.shape[:2]
    if height < 8 or width < 8:
        return None
    cols = frame[int(height * 0.15):int(height * 0.85)].mean(axis=0)
    rows = frame[:, int(width * 0.15):int(width * 0.85)].mean(axis=1)
    xs, ys = np.nonzero(cols > dark)[0], np.nonzero(rows > dark)[0]
    if not len(xs) or not len(ys):
        return None
    x1, x2, y1, y2 = int(xs[0]), int(xs[-1]) + 1, int(ys[0]), int(ys[-1]) + 1
    if (x2 - x1) * (y2 - y1) < MIN_PICTURE * width * height:
        return None
    return [round(x1 / width, 4), round(y1 / height, 4), round(x2 / width, 4), round(y2 / height, 4)]


def _quantile(values: Sequence[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def shot_box(boxes: Sequence[Sequence[float] | None]) -> list[float] | None:
    """What nearly every frame of a shot shows: the 90th percentile of the left and top edges, the 10th of the right
    and bottom (some sources zoom their own picture inside the bars, so the box moves)."""
    seen = [box for box in boxes if box]
    if not seen:
        return None
    return [_quantile([b[0] for b in seen], 0.9), _quantile([b[1] for b in seen], 0.9),
            _quantile([b[2] for b in seen], 0.1), _quantile([b[3] for b in seen], 0.1)]


def bar_boxes(picture: Sequence[float] | None) -> list[list[float]]:
    """The black bars around a picture box, as frame boxes [x, y, w, h] a crop must stay out of."""
    if not picture:
        return []
    x1, y1, x2, y2 = picture
    bars = []
    if y1 > BAR_MIN:
        bars.append([0.0, 0.0, 1.0, y1])
    if 1 - y2 > BAR_MIN:
        bars.append([0.0, y2, 1.0, 1 - y2])
    if x1 > BAR_MIN:
        bars.append([0.0, 0.0, x1, 1.0])
    if 1 - x2 > BAR_MIN:
        bars.append([x2, 0.0, 1 - x2, 1.0])
    return bars


def _visible(boxes: Sequence[Box]) -> list[list[float]]:
    """Boxes (16:9-frame fractions) that reach into the 16:9 frame at all."""
    return [list(box) for box in boxes if box[0] < 1 and box[1] < 1 and box[0] + box[2] > 0 and box[1] + box[3] > 0]


def _shots(cuts: Sequence[float], duration: float) -> list[tuple[float, float]]:
    bounds = [0.0] + sorted(cut for cut in cuts if 0 < cut < duration) + [duration]
    return [(a, b) for a, b in zip(bounds, bounds[1:]) if b > a]


def _shot_pictures(scan: dict[str, Any], shots: Sequence[tuple[float, float]]) -> list[list[float] | None]:
    pictures = scan.get("pictures") or []
    return [shot_box([box for t, box in pictures if a <= t < b]) for a, b in shots]


def runs(scan: dict[str, Any], cuts: Sequence[float], duration: float, zmax: float = ZMAX,
         minimum: float = MIN_RUN, blocked: Sequence[Sequence[float]] = (),
         marks: Sequence[Box] = (), physical: Sequence[Sequence[float]] = ()) -> list[list[float]]:
    """Clean windows ``[start, end, zoom, x, y, size]``: for each shot, stretches where one fixed crop (at most
    ``zmax``) shows no text, no logo-like region, no recurring tag, no mark of the ingest scan (``marks``, frame boxes,
    ADR-0076) and none of the shot's bars. A recurring tag no crop can keep out cuts the windows around its appearances
    instead. ``blocked`` spans (text read inside a window after the plan, ``verify``; a flash, a fade or a transition
    the ingest scan banned) are left out. In ``physical`` spans (#1272) text, logo-like regions and marks inside the
    picture (``physical_spot``) may show; a shot counts by its middle. A watermark (``stamps``) stays out everywhere."""
    seen = [(float(t), list(boxes)) for t, boxes in scan.get("samples") or []]
    # The logo-like regions and tags are the whole source's; a sample's own text counts by its time.
    samples = [(t, overlays_only(boxes) if in_spans(t, physical) else boxes) for t, boxes in seen]
    width, height = scan.get("frame") or (16, 9)
    rect = base_rect(float(width) / float(height))
    times = [t for t, _ in samples]
    logos = persistent(seen) + [list(box) for box in marks]
    on_frame = [box for box, _shots in stamps(seen, cuts)]
    every_tag = recurring(seen)
    shots = _shots(cuts, duration)
    bars = [bar_boxes(box) for box in _shot_pictures(scan, shots)]
    found: list[list[float]] = []
    for (a, b), shot_bars in zip(shots, bars):
        low = a + (EDGE if a > 0 else 0.15)
        high = b - (EDGE if b < duration else 0.15)
        if high - low < minimum:
            continue
        index = [i for i, t in enumerate(times) if low - PAD <= t <= high + PAD]
        if not index:
            continue
        inside = in_spans((a + b) / 2, physical)
        shot_logos = (overlays_only(logos) if inside else logos) + on_frame
        tags = [tag for tag in every_tag if not physical_spot(tag[0])] if inside else every_tag
        fixed = _visible([to_base(box, rect) for box in shot_logos + shot_bars])
        if best_crop(fixed, zmax) is None:
            continue  # the bars or a watermark alone need a closer crop than allowed
        fixed, cut = _with_tags(fixed, tags, rect, zmax, low, high)
        boxes = [_visible([to_base(box, rect) for box in samples[i][1]]) for i in index]
        start, union, crop = 0, list(fixed), best_crop(fixed, zmax)
        k = 0
        pending: list[list[float]] = []

        def close(first: int, last_time: float, chosen: tuple[float, float, float, float]) -> None:
            begin = low if first == 0 else times[index[first]] - 0.25 + PAD
            begin, finish = max(low, begin), min(high, last_time)
            if finish - begin >= minimum:
                pending.append([round(begin, 2), round(finish, 2), *chosen])

        while k < len(index):
            trial = union + boxes[k]
            chosen = best_crop(trial, zmax)
            if chosen is not None:
                union, crop = trial, chosen
                k += 1
                continue
            if k > start and crop is not None:
                close(start, times[index[k]] - PAD, crop)
            start, union, crop = k + 1, list(fixed), best_crop(fixed, zmax)
            k += 1
        if crop is not None and start < len(index):
            close(start, high, crop)
        found += _cut_blocked(pending, cut, minimum)
    return _cut_blocked(found, blocked, minimum)


def _cut_blocked(windows: list[list[float]], blocked: Sequence[Sequence[float]], minimum: float) -> list[list[float]]:
    if not blocked:
        return windows
    result = []
    for window in windows:
        pieces = [(window[0], window[1])]
        for a, b in blocked:
            nxt = []
            for lo, hi in pieces:
                if b <= lo or a >= hi:
                    nxt.append((lo, hi))
                    continue
                if a - lo >= minimum:
                    nxt.append((lo, a))
                if hi - b >= minimum:
                    nxt.append((b, hi))
            pieces = nxt
        result += [[round(lo, 2), round(hi, 2), *window[2:]] for lo, hi in pieces if hi - lo >= minimum]
    return result


def tiers(windows: Sequence[Sequence[float]]) -> dict[str, float]:
    """Clean seconds by zoom: how much of the source shows clean at little or no zoom."""
    found = {"<=1.08": 0.0, "<=1.2": 0.0, "<=1.3": 0.0, ">1.3": 0.0}
    for a, b, zoom, *_ in windows:
        key = "<=1.08" if zoom <= 1.08 else "<=1.2" if zoom <= 1.2 else "<=1.3" if zoom <= 1.3 + 1e-6 else ">1.3"
        found[key] += b - a
    return {key: round(value, 1) for key, value in found.items()}


def crop_for_span(scan: dict[str, Any], cuts: Sequence[float], duration: float, start: float, end: float,
                  zmax: float = ZMAX, marks: Sequence[Box] = (),
                  physical: Sequence[Sequence[float]] = ()) -> list[float] | None:
    """The least zoomed crop ``[x, y, size]`` that keeps every text box seen over [start, end] (give or take ``PAD``),
    the source's logo-like regions, recurring tags and ingest marks (``marks``) and the bars of the shots it spans out
    of the picture; None when none within ``zmax`` does (the stretch is not clean), or when the stretch is near an
    appearance of a recurring tag no crop can keep out. In ``physical`` spans (#1272) text inside the picture may show;
    a watermark (``stamps``) never does."""
    inside = in_spans((float(start) + float(end)) / 2, physical)
    seen = [(float(t), list(boxes)) for t, boxes in scan.get("samples") or []]
    samples = [(t, overlays_only(boxes) if in_spans(t, physical) else boxes) for t, boxes in seen]
    width, height = scan.get("frame") or (16, 9)
    rect = base_rect(float(width) / float(height))
    shots = _shots(cuts, duration)
    pictures = _shot_pictures(scan, shots)
    boxes = [box for box in persistent(seen)] + [list(box) for box in marks]
    tags = recurring(seen)
    if inside:
        boxes = overlays_only(boxes)
        tags = [tag for tag in tags if not physical_spot(tag[0])]
    boxes += [box for box, _shots in stamps(seen, cuts)]
    for (a, b), picture in zip(shots, pictures):
        if a < end and b > start:
            boxes += bar_boxes(picture)
    fixed = _visible([to_base(box, rect) for box in boxes])
    if best_crop(fixed, zmax) is None:
        return None
    # The recurring tags as ``runs`` weighs them: against the logos and bars, before the stretch's own text.
    fixed, cut = _with_tags(fixed, tags, rect, zmax, start, end)
    if cut:
        return None
    for t, found in samples:
        if start - PAD <= t <= end + PAD:
            fixed += _visible([to_base(box, rect) for box in found])
    chosen = best_crop(fixed, zmax)
    return None if chosen is None else [chosen[1], chosen[2], chosen[3]]


def window_crop(windows: Sequence[Sequence[float]], start: float, end: float) -> list[float] | None:
    """The crop of the clean window holding [start, end], or None."""
    for a, b, _zoom, x, y, size in windows:
        if a - 0.02 <= start and end <= b + 0.02:
            return [x, y, size]
    return None


def checked_crop(value: Any, zmax: float = ZMAX_SHARP) -> list[float] | None:
    """A crop from a client: ``{x, y, size}`` (or ``[x, y, size]``) inside the 16:9 frame, size at least 1/zmax."""
    from .project import DocuError

    if value is None:
        return None
    if isinstance(value, dict):
        parts = [value.get("x"), value.get("y"), value.get("size")]
    elif isinstance(value, (list, tuple)) and len(value) == 3:
        parts = list(value)
    else:
        raise DocuError("crop phải là {x, y, size}: góc trên trái và cỡ khung, tỉ lệ của khung 16:9 nguồn")
    if not all(isinstance(part, (int, float)) and not isinstance(part, bool) for part in parts):
        raise DocuError("crop cần x, y, size là số")
    x, y, size = (float(part) for part in parts)
    if not 1 / zmax - 1e-6 <= size <= 1.0:
        raise DocuError(f"crop size phải từ {1 / zmax:.3f} (phóng {zmax:g}x) đến 1")
    if x < -1e-6 or y < -1e-6 or x + size > 1 + 1e-4 or y + size > 1 + 1e-4:
        raise DocuError("Khung crop phải nằm trong khung 16:9 của nguồn (x + size ≤ 1, y + size ≤ 1)")
    return [round(max(0.0, min(x, 1 - size)), 4), round(max(0.0, min(y, 1 - size)), 4), round(size, 4)]


def crop_pixels(width: int, height: int, crop: Sequence[float], target: float = 16 / 9) -> tuple[int, int, int, int]:
    """The crop as (w, h, x, y) pixels of a ``width``×``height`` source, even sizes, inside the picture (``target`` as
    in :func:`base_rect`)."""
    left, top, base_w, base_h = base_rect(width / height, target)
    x, y, size = (float(part) for part in crop)
    even = lambda value: max(2, int(round(value / 2)) * 2)  # noqa: E731
    w, h = min(width, even(base_w * size * width)), min(height, even(base_h * size * height))
    px = max(0, min(width - w, int(round((left + base_w * x) * width))))
    py = max(0, min(height - h, int(round((top + base_h * y) * height))))
    return w, h, px, py


def crop_json(crop: Sequence[float] | None) -> dict[str, float] | None:
    if crop is None:
        return None
    x, y, size = crop
    return {"x": round(x, 4), "y": round(y, 4), "size": round(size, 4), "zoom": round(1 / size, 3)}


# -------------------------------------------------------------------------------------------------------------- scan
def read_ppm_header(stream: Any) -> tuple[int, int] | None:
    from engine.dubflow.ocr.caption_scan import _read_ppm_header

    return _read_ppm_header(stream)


def frames(ffmpeg: Path, video: Path, vf: str, *, start: float | None = None, length: float | None = None,
           passthrough: bool = False, inputs: Sequence[str] = (), check: bool = False, drop: str = "",
           gpu: bool = False) -> Iterator[Any]:
    """RGB frames (numpy arrays) of ``video`` through the filter ``drop`` then ``vf``, as FFmpeg decodes them.
    ``passthrough``: each frame the filter keeps once, never repeated to fill a constant rate (``vf`` drops frames with
    ``select``). ``inputs``: FFmpeg input options (before ``-i``). ``check``: an FFmpeg that fails (a filter it
    refuses, a video it cannot open) raises ``RuntimeError`` when its frames end, instead of ending them as if the
    video had. ``gpu``: decoded on the GPU when that gives the same frames (#1289, ``hwdecode``); ``drop`` (frame
    choosing filters only: fps, select on times) then runs before the frames come back from the GPU."""
    from engine.dubflow.media import hwdecode

    decode = hwdecode.for_video(ffmpeg, video) if gpu else None
    yield from hwdecode.resilient(
        lambda chosen: _frames(ffmpeg, video, hwdecode.chain(chosen, vf, drop=drop), start=start, length=length,
                               passthrough=passthrough, inputs=[*inputs, *hwdecode.inputs(chosen)], check=check,
                               decode=chosen), decode)


def _frames(ffmpeg: Path, video: Path, vf: str, *, start: float | None, length: float | None, passthrough: bool,
            inputs: Sequence[str], check: bool, decode: Any) -> Iterator[Any]:
    import numpy as np
    from engine.dubflow.media import hwdecode

    command = [str(ffmpeg), "-nostdin", "-v", "error", *inputs]
    if start is not None:
        command += ["-ss", f"{start:.3f}"]
    command += ["-i", str(video)]
    if length is not None:
        command += ["-t", f"{length:.3f}"]
    command += ["-an", "-sn", "-dn", "-vf", vf]
    if passthrough:
        command += ["-fps_mode", "passthrough"]
    command += ["-c:v", "ppm", "-f", "image2pipe", "pipe:1"]

    def take(stream: Any) -> Any:
        header = read_ppm_header(stream)
        if header is None:
            return None
        width, height = header
        data = stream.read(width * height * 3)
        return np.frombuffer(data, np.uint8).reshape(height, width, 3) if len(data) == width * height * 3 else None

    # FFmpeg's messages go to a file when kept: it never waits on a full pipe.
    yield from hwdecode.read(command, decode, take, check=check, name=video.name)


def detect(scanner: Any, rgb: Any) -> list[list[float]]:
    """Text boxes [x, y, w, h] (frame fractions) in one RGB frame, padded to the detector's multiple of 32."""
    import numpy as np

    if hasattr(scanner, "boxes"):
        return scanner.boxes(rgb)  # ocr.textdet.TextDetector: the same boxes with less work per frame (ADR-0077)
    height, width = rgb.shape[:2]
    pad_h, pad_w = (height + 31) // 32 * 32, (width + 31) // 32 * 32
    if (pad_h, pad_w) != (height, width):
        canvas = np.zeros((pad_h, pad_w, 3), np.uint8)
        canvas[:height, :width] = rgb
        rgb = canvas
    found = []
    for box in scanner.detect(rgb, 0.0, pad_h / height):
        x, w = box.x * pad_w / width, box.w * pad_w / width
        if x >= 1 or box.y >= 1:
            continue
        found.append([round(x, 4), round(box.y, 4), round(min(w, 1 - x), 4), round(min(box.h, 1 - box.y), 4)])
    return found


def identity_of(video: Path, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    stat = video.stat()
    return {"recipe": SCAN_RECIPE, "video": str(video), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
            "fps": SCAN_FPS, "width": SCAN_WIDTH, **(extra or {})}


def scan(video: Path, *, ffmpeg: Path, scanner: Callable[[], Any], cache: Path, identity: dict[str, Any],
         cancelled: Callable[[], bool] = lambda: False, progress: Callable[[float], None] | None = None,
         duration: float | None = None) -> dict[str, Any]:
    """Every ``1/SCAN_FPS`` s of the source: its text boxes and picture box. Cached by the video's identity."""
    from engine.dubflow.product.job import Cancelled

    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
        if saved.get("identity") == identity:
            return saved
    except (OSError, ValueError):
        pass
    from engine.dubflow.ocr.runtime import ordered_map

    detector = scanner()
    first = next(frames(ffmpeg, video, "null", length=0.2), None)
    source = [int(first.shape[1]), int(first.shape[0])] if first is not None else None
    samples: list[list[Any]] = []
    pictures: list[list[Any]] = []
    frame: list[int] | None = None
    expected = max(1.0, (duration or 0) * SCAN_FPS)

    def sampled() -> Iterator[Any]:
        for rgb in frames(ffmpeg, video, f"scale={SCAN_WIDTH}:-2", drop=f"fps={SCAN_FPS:g}", gpu=True):
            if cancelled():
                raise Cancelled()
            yield rgb

    def looked(rgb: Any) -> tuple[list[int], list[list[float]], list[float] | None]:
        return [int(rgb.shape[1]), int(rgb.shape[0])], detect(detector, rgb), picture_box(rgb.mean(axis=2))

    for index, (size, boxes, picture) in enumerate(ordered_map(looked, sampled(), getattr(detector, "workers", 1))):
        t = round(index / SCAN_FPS, 3)
        frame = frame or size
        samples.append([t, boxes])
        pictures.append([t, picture])
        if progress and index % 20 == 0:
            progress(min(1.0, (index + 1) / expected))
    value = {"identity": identity, "source": source or frame or [16, 9], "frame": frame or [16, 9], "samples": samples,
             "pictures": pictures}
    from .project import write_json

    write_json(cache, value)
    return value


def windows_key(identity: dict[str, Any], cuts: Sequence[float], duration: float, zmax: float,
                blocked: Sequence[Sequence[float]], marks: Sequence[Box] = (),
                physical: Sequence[Sequence[float]] = ()) -> str:
    raw = json.dumps({"recipe": WINDOWS_RECIPE, "scan": identity, "cuts": list(cuts), "duration": duration, "zmax": zmax,
                      "blocked": [list(item)[:2] for item in blocked], "marks": [list(box) for box in marks],
                      **({"physical": [list(span)[:2] for span in physical]} if physical else {})}, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
