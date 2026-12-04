"""Clean footage for a product video (ADR-0065, #1110): source captions and logos covered, or a clean frame cropped.

"Làm sạch hình" on the Bán hàng page:

- ``off`` (Tắt, the default): nothing is scanned and the render command is exactly the one before this option.
- ``cover`` (Tự động che chữ & logo): the text found on the part of a clip each segment uses, and the clip's logo-like
  marks, are covered for that segment in the profile's cover style (the editor's Che: edge stretch unless changed).
- ``crop`` (Cắt khung sạch): each clip segment shows the least zoomed window of the media area's shape (9:16 for
  Toàn màn hình, 1080×1200 for Bản tin) with no text, logo or black bar in it, at most ``ZMAX`` closer than the
  usual centre crop; a segment no such window fits is covered instead.

Photos are left as they are unless the user chose them (``photos``, by their place among the spec's visuals); a chosen
photo is covered, in either mode.

Text is found by DubFlow's text detector (PP-OCRv4) as in the documentary's clean framing (``docu/clean.py``): the
whole frame twice a second at 960 px, with each sample's picture box. A file is scanned once, cached by its content
(``<sha256 32 hex>.json``) in the project's ``.clean`` folder, or in the run's work folder outside a project.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
from pathlib import Path
from typing import Any, Callable, Sequence

from engine.dubflow.docu import clean as framing
from engine.dubflow.media.adapter import BlurRegion, CoverStyle, MediaAdapterError, _merge_groups, cover_filtergraph

MODES = ("off", "cover", "crop")
LABELS = {"off": "Tắt", "cover": "Tự động che chữ & logo", "crop": "Cắt khung sạch"}
SCAN_RECIPE = "product-clean-v1"
CACHE_DIR = ".clean"
ZMAX = framing.ZMAX          # a clean crop is at most this much closer than the usual centre crop
MARGIN = 0.012               # a cover reaches this far past the text it hides (frame fractions)
MAX_REGIONS = 48             # covered rectangles per segment; more are merged into shared ones
READ_PAST_S = 0.2            # render.READ_PAST_MS: a segment reads this far past its end
# The app's cover style for new videos (cover.ts DEFAULT_COVER_STYLE): the edge above the text stretched over it.
DEFAULT_STYLE = CoverStyle("stretch", "top", 4, "#000000", 24, 0)


class CleanError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class Options:
    mode: str
    style: CoverStyle = DEFAULT_STYLE
    # the photos to cover, by their index in the spec's visuals
    photos: frozenset[int] = frozenset()


def options_from(value: Any, visuals: int) -> Options | None:
    """The spec's ``clean_footage`` (``{mode, cover_style?, photos?}``); None when absent or off."""
    if value is None:
        return None
    if type(value) is not dict or not set(value) <= {"mode", "cover_style", "photos"} or value.get("mode") not in MODES:
        raise CleanError("Tùy chọn làm sạch hình không hợp lệ")
    if value["mode"] == "off":
        return None
    style = DEFAULT_STYLE
    if value.get("cover_style") is not None:
        try:
            style = CoverStyle.from_mapping(value["cover_style"])
        except MediaAdapterError as error:
            raise CleanError("Kiểu che chữ không hợp lệ") from error
    photos = value.get("photos", [])
    if type(photos) is not list or len(photos) > visuals or any(type(n) is not int or not 0 <= n < visuals for n in photos):
        raise CleanError("Danh sách ảnh cần che chữ không hợp lệ")
    return Options(value["mode"], style, frozenset(photos))


def content_digest(path: Path, chunk: int = 1 << 20) -> str:
    found = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(chunk):
            found.update(block)
    return found.hexdigest()


# ---------------------------------------------------------------------------------------------------------- geometry
def spans(start_s: float, end_s: float, length_s: float | None) -> list[tuple[float, float]]:
    """The stretches of a clip a segment reads (a clip read past its end starts over: ``-stream_loop``)."""
    if length_s is None or end_s <= length_s:
        return [(start_s, end_s)]
    return [(start_s, length_s), (0.0, round(min(length_s, end_s - length_s), 3))]


def boxes_in(scan: dict[str, Any], stretches: Sequence[tuple[float, float]] | None) -> list[list[float]]:
    """Text boxes ``[x, y, w, h]`` (frame fractions) seen over ``stretches`` (give or take ``framing.PAD``; all of them
    for None, a photo) and the file's logo-like marks (``framing.persistent``)."""
    samples = [(float(t), list(found)) for t, found in scan.get("samples") or []]
    seen = [list(box) for t, found in samples for box in found
            if stretches is None or any(a - framing.PAD <= t <= b + framing.PAD for a, b in stretches)]
    return framing.persistent(samples) + seen


def merged(boxes: Sequence[Sequence[float]]) -> list[list[float]]:
    """The boxes grown by ``MARGIN`` and joined where they touch, as ``[x0, y0, x1, y1]`` inside the frame."""
    rects = [[max(0.0, x - MARGIN), max(0.0, y - MARGIN), min(1.0, x + w + MARGIN), min(1.0, y + h + MARGIN)] for x, y, w, h in boxes]
    changed = True
    while changed:
        changed = False
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                a, b = rects[i], rects[j]
                if a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]:
                    rects[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    del rects[j]
                    changed = True
                    break
            if changed:
                break
    if len(rects) > MAX_REGIONS:
        rects = [group[:4] for group in _merge_groups([[*rect, None] for rect in rects], MAX_REGIONS)]
    return sorted(rects, key=lambda rect: (rect[1], rect[0]))


def regions(boxes: Sequence[Sequence[float]]) -> list[BlurRegion]:
    """Rectangles to cover for a whole segment, at least 1% wide and tall (``BlurRegion``'s own rule)."""
    found = []
    for x0, y0, x1, y1 in merged(boxes):
        w, h = max(0.01, x1 - x0), max(0.01, y1 - y0)
        x, y = min(x0, 1 - w), min(y0, 1 - h)
        found.append(BlurRegion(round(x, 6), round(y, 6), round(w, 6), round(h, 6)))
    return found


def clean_crop(scan: dict[str, Any], stretches: Sequence[tuple[float, float]], target: float,
               zmax: float = ZMAX) -> tuple[int, int, int, int] | None:
    """(w, h, x, y) source pixels of the least zoomed ``target``-shaped window (width/height) clear of every text box seen
    over ``stretches``, the clip's logo-like marks and its black bars; None when only a window closer than ``zmax``
    would be (most centred among equals)."""
    width, height = scan.get("frame") or (16, 9)
    rect = framing.base_rect(float(width) / float(height), target)
    picture = framing.shot_box([box for _, box in scan.get("pictures") or []])
    avoid = boxes_in(scan, stretches) + framing.bar_boxes(picture)
    chosen = framing.best_crop(framing._visible([framing.to_base(box, rect) for box in avoid]), zmax)
    if chosen is None:
        return None
    source_w, source_h = scan.get("source") or (width, height)
    return framing.crop_pixels(int(source_w), int(source_h), chosen[1:], target)


# ------------------------------------------------------------------------------------------------------------- apply
class Cleaner:
    """Scans each photo and clip once (cached by content) and gives each segment its cover or crop."""

    def __init__(self, options: Options, visuals: Sequence[Path], *, ffmpeg: Path, scanner: Callable[[], Any] | None,
                 identity: dict[str, Any] | None, cache: Path, cancelled: Callable[[], bool] = lambda: False,
                 progress: Callable[[str], None] = lambda message: None) -> None:
        self.options, self.ffmpeg, self.scanner, self.identity, self.cache = options, ffmpeg, scanner, identity, cache
        self.cancelled, self.progress = cancelled, progress
        self.chosen = {str(visuals[index]).lower() for index in options.photos}
        self.scans: dict[str, dict[str, Any] | None] = {}
        self.warnings: list[str] = []
        self._detector: Any = None

    def _detector_once(self) -> Any:
        if self._detector is None:
            self._detector = self.scanner()
        return self._detector

    def scan_of(self, path: Path, number: int, total: int) -> dict[str, Any] | None:
        """The file's text scan, or None (a warning) when it cannot be read; never stops the video."""
        key = str(path).lower()
        if key in self.scans:
            return self.scans[key]
        self.progress(f"Đang dò chữ và logo trong ảnh/clip {number}/{total}…")
        found = None
        try:
            digest = content_digest(path)
            identity = {"recipe": SCAN_RECIPE, "scan": framing.SCAN_RECIPE, "sha256": digest, "fps": framing.SCAN_FPS,
                        "width": framing.SCAN_WIDTH, "detector": self.identity}
            found = framing.scan(path, ffmpeg=self.ffmpeg, scanner=self._detector_once, cache=self.cache / f"{digest[:32]}.json",
                                 identity=identity, cancelled=self.cancelled)
        except OSError as error:
            self.warnings.append(f"Không dò được chữ trong {path.name} ({error.strerror or error}); đoạn dùng file này giữ nguyên.")
        self.scans[key] = found
        return found

    def apply(self, segments: Sequence[Any], target: float) -> tuple[list[Any], dict[str, Any]]:
        """The segments with their covers (``cover``, an FFmpeg fragment) or crops (``crop``), and what was done."""
        report: dict[str, Any] = {"mode": self.options.mode, "covered": 0, "cropped": 0, "clean": 0, "fallback": 0}
        if self.scanner is None or self.identity is None:
            report["warnings"] = ["Bản cài chưa có bộ dò chữ: video được dựng không làm sạch hình."]
            return list(segments), report
        wanted = [segment.visual.path for segment in segments
                  if segment.visual.duration_ms is not None or str(segment.visual.path).lower() in self.chosen]
        order = list(dict.fromkeys(str(path).lower() for path in wanted))
        out = []
        for index, segment in enumerate(segments):
            visual = segment.visual
            photo = visual.duration_ms is None
            if photo and str(visual.path).lower() not in self.chosen:
                out.append(segment)
                continue
            scan = self.scan_of(visual.path, order.index(str(visual.path).lower()) + 1, len(order))
            if scan is None:
                out.append(segment)
                continue
            stretches = None if photo else spans(segment.offset_ms / 1000, (segment.offset_ms + segment.duration_ms) / 1000 + READ_PAST_S,
                                                 visual.duration_ms / 1000)
            if self.options.mode == "crop" and not photo:
                crop = clean_crop(scan, stretches, target)
                if crop is not None:
                    report["cropped"] += 1
                    out.append(replace(segment, crop=crop, focus=None))
                    continue
                report["fallback"] += 1
            found = regions(boxes_in(scan, stretches))
            if not found:
                report["clean"] += 1
                out.append(segment)
                continue
            report["covered"] += 1
            out.append(replace(segment, cover=cover_filtergraph(found, self.options.style, prefix=f"s{index}")))
        warnings = list(self.warnings)
        if report["fallback"]:
            warnings.append(f"{report['fallback']} đoạn không cắt được khung sạch (chữ phủ quá rộng); đã che chữ thay vào đó.")
        if warnings:
            report["warnings"] = warnings
        return out, report


def cache_folder(output_dir: Path, redirect: Callable[[Path], bool]) -> Path:
    """Where scans are kept: the project's ``.clean`` (a run inside a SKU project), else the run's own work folder."""
    project = output_dir.parent
    folder = project / CACHE_DIR if (project / "product.json").is_file() else output_dir / ".dubflow-work" / "clean"
    folder.mkdir(parents=True, exist_ok=True)
    if redirect(folder):
        raise CleanError("Thư mục dò chữ là liên kết (symlink/junction); không dùng.")
    return folder
