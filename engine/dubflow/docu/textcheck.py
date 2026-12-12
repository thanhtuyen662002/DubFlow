"""Reading the text a crop window really shows, at the source's own resolution (ADR-0062).

The plan-time scan (``clean.scan``) samples the whole frame twice a second at 960 px with the detector alone; a faint
semi-transparent credit wandering across the picture for a second, a disclaimer on the bottom rows, a sliding title,
an archive label (资料) or a subtitle that starts in the middle of a shot can slip under it. This check decodes only
the window a slice shows, four times a second at source resolution, detects text and reads it (``Recognizer``):
anything that reads as Chinese characters, or as two or more letters or digits with confidence, counts.

``verify_plan`` runs it on every footage slice of a plan, densely enough that a tag flashed for half a second is caught
(#1215): every frame (at most ``EVERY_MAX`` a second) of a slice under ``SHORT_SLICE`` s, ``SLICE_FPS`` frames a second
of a longer one. With ``fix`` the stretches where text was read are blocked for their source (``visual.CLEAN_BLOCKS``)
and only the slices that read text are replaced, each with clean footage of the same length that no other slice shows
(``visual.run`` with ``repair``), until a round reads nothing or the rounds run out. A slice with nothing unused and
clean left is kept and reported: a fix never repeats footage.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

from . import clean
from .project import DocuError, load_spec, spec_path, work_dir, write_json

CHECK_FPS = 4.0      # check_clean_window (up to 120 s of a source)
SLICE_FPS = 6.0      # a planned slice of SHORT_SLICE s or longer: a 0.5 s tag is on three of its frames
SHORT_SLICE = 3.0    # a shorter slice is read at every frame
EVERY_MAX = 30.0     # "every frame", at most this many a second (a 50 or 60 fps source: every other frame)
MIN_SCORE = 0.5
MAX_SIDE = 1920
CHECKS = "clean_checks.json"
RECIPE = "crop-read-v2"
BLOCK_PAD = 0.5


class Readers:
    """The detector and the recogniser, made on first use (each loads an ONNX model). ``frame_detector``: the
    detector check_film runs on every frame of a film (#1295: on the GPU and the CPU at once), the detector itself
    when not given."""

    def __init__(self, detector: Callable[[], Any], recognizer: Callable[[], Any],
                 frame_detector: Callable[[], Any] | None = None) -> None:
        self._detector, self._recognizer, self._frame_detector = detector, recognizer, frame_detector
        self._made: dict[str, Any] = {}

    @property
    def detector(self) -> Any:
        if "det" not in self._made:
            self._made["det"] = self._detector()
        return self._made["det"]

    @property
    def frame_detector(self) -> Any:
        if self._frame_detector is None:
            return self.detector
        if "frame" not in self._made:
            self._made["frame"] = self._frame_detector()
        return self._made["frame"]

    @property
    def recognizer(self) -> Any:
        if "rec" not in self._made:
            self._made["rec"] = self._recognizer()
        return self._made["rec"]

    @property
    def workers(self) -> int:
        """Frames read at once: the detector's sessions (ADR-0077). Each read runs in its own thread."""
        return max(1, int(getattr(self.detector, "workers", 1)))

    def read(self, rgb: Any, min_score: float = MIN_SCORE) -> list[list[Any]]:
        """[text, score, [x0, y0, x1, y1] px] of every real reading in one frame."""
        from engine.dubflow.ocr.recognize import meaningful

        boxes = clean.detect(self.detector, rgb)
        if not boxes:
            return []
        height, width = rgb.shape[:2]
        found = []
        for (x, y, w, h), (text, score) in zip(boxes, self.recognizer.read(rgb, boxes)):
            if score >= min_score and meaningful(text):
                found.append([text.strip(), round(float(score), 2),
                              [int(x * width), int(y * height), int((x + w) * width), int((y + h) * height)]])
        return found


def frame_box(box: Sequence[float], size: Sequence[int], crop: Sequence[float] | None) -> list[float]:
    """A reading's box ([x0, y0, x1, y1] pixels of the window read, ``window_filter``) as [x, y, w, h] fractions of the
    source frame."""
    width, height = int(size[0]), int(size[1])
    w, h, x, y = clean.crop_pixels(width, height, crop or [0.0, 0.0, 1.0])
    scale = w / MAX_SIDE if w > MAX_SIDE else 1.0
    x0, y0, x1, y1 = (float(value) for value in box[:4])
    return [(x + x0 * scale) / width, (y + y0 * scale) / height, (x1 - x0) * scale / width, (y1 - y0) * scale / height]


def overlay_reads(rows: Sequence[Sequence[Any]], size: Sequence[int], crop: Sequence[float] | None) -> list[list[Any]]:
    """``rows`` without the readings that sit where text in the picture itself does (``clean.physical_spot``): for a
    stretch tagged physical_text (#1272)."""
    return [[t, [reading for reading in readings
                 if len(reading) < 3 or not clean.physical_spot(frame_box(reading[2], size, crop))]] for t, readings in rows]


def slice_rate(seconds: float) -> float | None:
    """How densely a planned slice is read: every frame (None) under ``SHORT_SLICE`` s, else ``SLICE_FPS`` a second."""
    return None if seconds < SHORT_SLICE else SLICE_FPS


def window_parts(width: int, height: int, crop: Sequence[float] | None, fps: float | None) -> tuple[str, str]:
    """(the frames chosen, the picture read) of ``window_filter``: choosing frames by their times only, the first part
    may run before the second, on the GPU's frames (#1289)."""
    w, h, x, y = clean.crop_pixels(width, height, crop or [0.0, 0.0, 1.0])
    scale = f",scale={MAX_SIDE}:-2" if w > MAX_SIDE else ""
    if fps is None:
        gap = 1 / EVERY_MAX - 0.004
        return f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,{gap:.4f})'", f"crop={w}:{h}:{x}:{y}{scale}"
    return f"fps={fps:g}", f"crop={w}:{h}:{x}:{y}{scale}"


def window_filter(width: int, height: int, crop: Sequence[float] | None, fps: float | None) -> str:
    """Only the crop window (the whole 16:9 frame without one), at most ``MAX_SIDE`` wide, ``fps`` frames a second
    (None: every frame, at most ``EVERY_MAX`` a second)."""
    drop, picture = window_parts(width, height, crop, fps)
    return f"{picture},{drop}"


def read_window(video: Path, size: Sequence[int], start: float, end: float, crop: Sequence[float] | None, *,
                ffmpeg: Path, readers: Readers, fps: float | None = CHECK_FPS, min_score: float = MIN_SCORE,
                cancelled: Callable[[], bool] = lambda: False) -> list[list[Any]]:
    """[source time, readings] for each frame of [start, end] the window shows: ``fps`` a second, or every frame (None,
    their times spread evenly over the stretch)."""
    from engine.dubflow.ocr.runtime import ordered_map
    from engine.dubflow.product.job import Cancelled

    drop, picture = window_parts(int(size[0]), int(size[1]), crop, fps)

    def shown() -> Iterator[Any]:
        for rgb in clean.frames(ffmpeg, video, picture, drop=drop, gpu=True, start=max(0.0, start),
                                length=max(0.05, end - start), passthrough=fps is None):
            if cancelled():
                raise Cancelled()
            yield rgb

    found = list(ordered_map(lambda rgb: readers.read(rgb, min_score), shown(), readers.workers))
    step = (end - start) / len(found) if fps is None and found else 1 / (fps or EVERY_MAX)
    return [[round(start + index * step, 3), readings] for index, readings in enumerate(found)]


def _step(rows: Sequence[Sequence[Any]], fps: float | None) -> float:
    """The time between two read frames: ``1/fps``, or for every-frame rows the spacing of their times."""
    if fps is not None or len(rows) < 2:
        return 1 / (fps or CHECK_FPS)
    return (float(rows[-1][0]) - float(rows[0][0])) / (len(rows) - 1)


def clean_stretches(rows: Sequence[Sequence[Any]], fps: float | None = CHECK_FPS, least: float = 1.0) -> list[list[float]]:
    """The stretches (at least ``least`` s) where the window read nothing."""
    step = _step(rows, fps)
    found, current = [], None
    for t, readings in rows:
        if not readings:
            current = [t, t] if current is None else [current[0], t]
            continue
        if current and current[1] - current[0] + step >= least:
            found.append([round(current[0], 2), round(current[1] + step, 2)])
        current = None
    if current and current[1] - current[0] + step >= least:
        found.append([round(current[0], 2), round(current[1] + step, 2)])
    return found


def text_spans(rows: Sequence[Sequence[Any]], pad: float = BLOCK_PAD) -> list[list[float]]:
    """Source spans around the frames that read text, joined."""
    spans: list[list[float]] = []
    for t, readings in rows:
        if not readings:
            continue
        a, b = float(t) - pad, float(t) + pad
        if spans and a <= spans[-1][1]:
            spans[-1][1] = b
        else:
            spans.append([a, b])
    return [[round(a, 3), round(b, 3)] for a, b in spans]


def _key(video: Path, start: float, end: float, crop: Sequence[float] | None, fps: float | None) -> str:
    stat = video.stat()
    raw = json.dumps([RECIPE, str(video), stat.st_size, stat.st_mtime_ns, round(start, 3), round(end, 3),
                      [round(float(v), 4) for v in (crop or [0, 0, 1])], fps if fps is not None else "every"])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _sizes(run: Path, plan: dict[str, Any], probe: Callable[[Path], tuple[int, int]], videos: dict[str, Path]) -> dict[str, tuple[int, int]]:
    from .visual import load_clean_scan

    found = {}
    for source_id, video in videos.items():
        scan = load_clean_scan(run, source_id)
        size = (scan or {}).get("source")
        found[source_id] = (int(size[0]), int(size[1])) if size else None
    return found


def verify_plan(run: Path, *, ffmpeg: Path, readers: Readers, probe: Callable[[Path], tuple[int, int]],
                fps: float | None = None, min_score: float = MIN_SCORE, scene_ids: Sequence[str] | None = None,
                cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """Read every footage slice's window; the slices that show text, with what was read and where (source time). Each
    slice is read as densely as ``slice_rate`` says (``fps`` forces one rate). A screen recording is not read: its text
    is what it shows."""
    try:
        plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise DocuError("Dự án chưa có kế hoạch hình ảnh: gọi plan_visuals trước") from error
    spec = load_spec(spec_path(run))
    videos = {source.id: source.video for source in spec.sources if getattr(source, "kind", "video") != "screen"}
    sizes = _sizes(run, plan, probe, videos)
    cache_path = work_dir(run) / CHECKS
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8")).get("checks", {})
    except (OSError, ValueError, AttributeError):
        cache = {}
    # Stretches tagged physical_text (#1272, ``set_shot_sizes``): text read inside the picture there is the picture.
    physical = {item["id"]: (item.get("ingest") or {}).get("physical") or [] for item in plan.get("sources", [])
                if isinstance(item, dict) and isinstance(item.get("id"), str)}
    dirty, checked, read_frames, frames = [], 0, 0, 0
    for scene in plan.get("scenes", []):
        if scene_ids and scene["scene_id"] not in scene_ids:
            continue
        for index, piece in enumerate(scene.get("slices", [])):
            if piece.get("kind"):
                continue
            source_id = piece["source_id"]
            video = videos.get(source_id)
            if video is None or not video.is_file():
                continue
            if sizes.get(source_id) is None:
                sizes[source_id] = probe(video)
            start, end = float(piece["start"]), float(piece["end"])
            crop = piece.get("crop")
            rate = fps if fps is not None else slice_rate(end - start)
            key = _key(video, start, end, crop, rate)
            rows = cache.get(key)
            if rows is None:
                rows = read_window(video, sizes[source_id], start, end, crop, ffmpeg=ffmpeg, readers=readers, fps=rate,
                                   min_score=min_score, cancelled=cancelled)
                cache[key] = rows
                read_frames += len(rows)
                if read_frames and read_frames % 200 < len(rows):
                    write_json(cache_path, {"schema_version": 1, "checks": cache})
            checked += 1
            frames += len(rows)
            if clean.in_spans((start + end) / 2, physical.get(source_id) or []):
                rows = overlay_reads(rows, sizes[source_id], crop)
            hits = [[t, readings] for t, readings in rows if readings]
            if hits:
                dirty.append({"scene_id": scene["scene_id"], "index": index, "source_id": source_id, "start": start, "end": end,
                              "at": piece.get("at"), "crop": clean.crop_json(crop), "hand_picked": piece.get("tier") == -1,
                              "frames": len(rows), "frames_with_text": len(hits),
                              "reads": [{"time": t, "text": " | ".join(r[0] for r in readings)} for t, readings in hits[:8]],
                              "text_spans": text_spans(rows), "clean_stretches": clean_stretches(rows, rate)})
    write_json(cache_path, {"schema_version": 1, "checks": cache})
    return {"checked": checked, "dirty": dirty, "frames": frames, "frames_read": read_frames}


def verify_and_fix(run: Path, *, ffmpeg: Path, readers: Readers, probe: Callable[[Path], tuple[int, int]],
                   repair: Callable[[Path, list[dict[str, Any]]], dict[str, Any]], rounds: int = 3, fix: bool = True,
                   cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """``verify_plan``; with ``fix``, block what was read and replace the automatic slices that read text, at most
    ``rounds`` times. ``repair(run, [{scene_id, index}])`` replaces each with clean footage of the same length that no
    other slice shows (with a margin), keeps the rest of the plan as it is, and returns its status with ``repair``:
    ``{replaced: [...], kept: [...]}``. A slice ``repair`` cannot replace is kept and reported (``kept``), never put
    on footage another slice shows. Hand-picked slices are only reported: they are the user's call.

    The automatic slices that break a hard rule of the clean film (``risks``, ADR-0076: non-commercial footage, a
    banned stretch, a face, a full frame, an A/B/A split…) are replaced in the same rounds, each tried once."""
    from .visual import load_blocks, save_blocks

    history: list[int] = []
    replaced: list[dict[str, Any]] = []
    kept: dict[tuple[str, int], dict[str, Any]] = {}
    tried: set[tuple[str, int]] = set()
    result = verify_plan(run, ffmpeg=ffmpeg, readers=readers, probe=probe, cancelled=cancelled)
    history.append(len(result["dirty"]))
    for _ in range(max(0, rounds) if fix else 0):
        automatic = [item for item in result["dirty"] if not item["hand_picked"] and (item["scene_id"], item["index"]) not in kept]
        named = {(item["scene_id"], item["index"]) for item in automatic}
        risky = [item for item in _risky(run) if (item["scene_id"], item["index"]) not in named | tried | set(kept)]
        if not automatic and not risky:
            break
        tried |= {(item["scene_id"], item["index"]) for item in risky}
        blocks = load_blocks(run)
        for item in automatic:
            blocks.setdefault(item["source_id"], []).extend(item["text_spans"])
        save_blocks(run, blocks)
        status = repair(run, [{"scene_id": item["scene_id"], "index": item["index"]} for item in automatic + risky])
        if status.get("state") != "COMPLETED":
            raise DocuError(f"Không thay được các lát cắt còn chữ: {status.get('message')}")
        done = status.get("repair") or {}
        replaced += done.get("replaced", [])
        for item in done.get("kept", []):
            kept[(item["scene_id"], item["index"])] = item
        result = verify_plan(run, ffmpeg=ffmpeg, readers=readers, probe=probe, cancelled=cancelled)
        history.append(len(result["dirty"]))
    still = {(item["scene_id"], item["index"]) for item in result["dirty"]}
    result["rounds"] = history
    result["replaced"] = replaced
    result["kept"] = [item for key, item in kept.items() if key in still]
    left = _risky(run, automatic=False)
    if left:
        # What still breaks a hard rule after the repairs (ADR-0076): hand picks, and slices nothing clean fits.
        result["risky"] = left
    return result


def _risky(run: Path, automatic: bool = True) -> list[dict[str, Any]]:
    """The plan's slices that break a hard rule (``risks``): the automatic ones (a repair may replace them), or all."""
    from . import risks
    from .visual import nc_ids

    try:
        plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    report = risks.assess(plan, run=run, nc=nc_ids(load_spec(spec_path(run))))
    return [item for item in report["slices"] if not (automatic and item["hand_picked"])]
