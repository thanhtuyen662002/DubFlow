"""Reading the text a crop window really shows, at the source's own resolution (ADR-0062).

The plan-time scan (``clean.scan``) samples the whole frame twice a second at 960 px with the detector alone; a faint
semi-transparent credit wandering across the picture for a second, a disclaimer on the bottom rows, a sliding title,
an archive label (资料) or a subtitle that starts in the middle of a shot can slip under it. This check decodes only
the window a slice shows, four times a second at source resolution, detects text and reads it (``Recognizer``):
anything that reads as Chinese characters, or as two or more letters or digits with confidence, counts.

``verify_plan`` runs it on every footage slice of a plan. With ``fix`` the stretches where text was read are blocked
for their source (``visual.CLEAN_BLOCKS``) and the plan is made again, until a round reads nothing or the rounds run out.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Sequence

from . import clean
from .project import DocuError, load_spec, spec_path, work_dir, write_json

CHECK_FPS = 4.0
MIN_SCORE = 0.5
MAX_SIDE = 1920
CHECKS = "clean_checks.json"
RECIPE = "crop-read-v1"
BLOCK_PAD = 0.5


class Readers:
    """The detector and the recogniser, made on first use (each loads an ONNX model)."""

    def __init__(self, detector: Callable[[], Any], recognizer: Callable[[], Any]) -> None:
        self._detector, self._recognizer = detector, recognizer
        self._made: dict[str, Any] = {}

    @property
    def detector(self) -> Any:
        if "det" not in self._made:
            self._made["det"] = self._detector()
        return self._made["det"]

    @property
    def recognizer(self) -> Any:
        if "rec" not in self._made:
            self._made["rec"] = self._recognizer()
        return self._made["rec"]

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


def window_filter(width: int, height: int, crop: Sequence[float] | None, fps: float) -> str:
    """Only the crop window (the whole 16:9 frame without one), at most ``MAX_SIDE`` wide, ``fps`` frames a second."""
    w, h, x, y = clean.crop_pixels(width, height, crop or [0.0, 0.0, 1.0])
    scale = f",scale={MAX_SIDE}:-2" if w > MAX_SIDE else ""
    return f"crop={w}:{h}:{x}:{y}{scale},fps={fps:g}"


def read_window(video: Path, size: Sequence[int], start: float, end: float, crop: Sequence[float] | None, *,
                ffmpeg: Path, readers: Readers, fps: float = CHECK_FPS, min_score: float = MIN_SCORE,
                cancelled: Callable[[], bool] = lambda: False) -> list[list[Any]]:
    """[source time, readings] for each frame of [start, end] the window shows (``fps`` a second)."""
    from engine.dubflow.product.job import Cancelled

    rows = []
    vf = window_filter(int(size[0]), int(size[1]), crop, fps)
    for index, rgb in enumerate(clean.frames(ffmpeg, video, vf, start=max(0.0, start), length=max(0.05, end - start))):
        if cancelled():
            raise Cancelled()
        rows.append([round(start + index / fps, 3), readers.read(rgb, min_score)])
    return rows


def clean_stretches(rows: Sequence[Sequence[Any]], fps: float = CHECK_FPS, least: float = 1.0) -> list[list[float]]:
    """The stretches (at least ``least`` s) where the window read nothing."""
    found, current = [], None
    for t, readings in rows:
        if not readings:
            current = [t, t] if current is None else [current[0], t]
            continue
        if current and current[1] - current[0] + 1 / fps >= least:
            found.append([round(current[0], 2), round(current[1] + 1 / fps, 2)])
        current = None
    if current and current[1] - current[0] + 1 / fps >= least:
        found.append([round(current[0], 2), round(current[1] + 1 / fps, 2)])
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


def _key(video: Path, start: float, end: float, crop: Sequence[float] | None, fps: float) -> str:
    stat = video.stat()
    raw = json.dumps([RECIPE, str(video), stat.st_size, stat.st_mtime_ns, round(start, 3), round(end, 3),
                      [round(float(v), 4) for v in (crop or [0, 0, 1])], fps])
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
                fps: float = CHECK_FPS, min_score: float = MIN_SCORE, scene_ids: Sequence[str] | None = None,
                cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """Read every footage slice's window; the slices that show text, with what was read and where (source time)."""
    try:
        plan = json.loads((run / "visual_plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise DocuError("Dự án chưa có kế hoạch hình ảnh: gọi plan_visuals trước") from error
    spec = load_spec(spec_path(run))
    videos = {source.id: source.video for source in spec.sources}
    sizes = _sizes(run, plan, probe, videos)
    cache_path = work_dir(run) / CHECKS
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8")).get("checks", {})
    except (OSError, ValueError, AttributeError):
        cache = {}
    dirty, checked, read_frames = [], 0, 0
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
            key = _key(video, start, end, crop, fps)
            rows = cache.get(key)
            if rows is None:
                rows = read_window(video, sizes[source_id], start, end, crop, ffmpeg=ffmpeg, readers=readers, fps=fps,
                                   min_score=min_score, cancelled=cancelled)
                cache[key] = rows
                read_frames += len(rows)
                if read_frames and read_frames % 200 < len(rows):
                    write_json(cache_path, {"schema_version": 1, "checks": cache})
            checked += 1
            hits = [[t, readings] for t, readings in rows if readings]
            if hits:
                dirty.append({"scene_id": scene["scene_id"], "index": index, "source_id": source_id, "start": start, "end": end,
                              "at": piece.get("at"), "crop": clean.crop_json(crop), "hand_picked": piece.get("tier") == -1,
                              "reads": [{"time": t, "text": " | ".join(r[0] for r in readings)} for t, readings in hits[:8]],
                              "text_spans": text_spans(rows), "clean_stretches": clean_stretches(rows, fps)})
    write_json(cache_path, {"schema_version": 1, "checks": cache})
    return {"checked": checked, "dirty": dirty, "frames_read": read_frames}


def verify_and_fix(run: Path, *, ffmpeg: Path, readers: Readers, probe: Callable[[Path], tuple[int, int]],
                   replan: Callable[[Path], dict[str, Any]], rounds: int = 3, fix: bool = True,
                   cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """``verify_plan``; with ``fix``, block what was read in automatic slices and plan again, at most ``rounds`` times
    (hand-picked slices are only reported: they are the user's call)."""
    from .visual import load_blocks, save_blocks

    history = []
    result = verify_plan(run, ffmpeg=ffmpeg, readers=readers, probe=probe, cancelled=cancelled)
    history.append(len(result["dirty"]))
    for _ in range(max(0, rounds) if fix else 0):
        automatic = [item for item in result["dirty"] if not item["hand_picked"]]
        if not automatic:
            break
        blocks = load_blocks(run)
        for item in automatic:
            blocks.setdefault(item["source_id"], []).extend(item["text_spans"])
        save_blocks(run, blocks)
        status = replan(run)
        if status.get("state") != "COMPLETED":
            raise DocuError(f"Lập lại kế hoạch hình ảnh không thành công: {status.get('message')}")
        result = verify_plan(run, ffmpeg=ffmpeg, readers=readers, probe=probe, cancelled=cancelled)
        history.append(len(result["dirty"]))
    result["rounds"] = history
    return result
