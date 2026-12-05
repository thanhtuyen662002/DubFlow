"""Render every script variant of one product into its own narrated video."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import wave
from typing import Any, Callable, Protocol, Sequence

from . import layout, render, reuse, script, speech, subtitles

MAX_VARIANTS = 5
MIN_SPEED, MAX_SPEED = 1.0, 1.3
MAX_SCRIPT_CHARS = 3000
MAX_VISUALS = 30
MAX_FEATURES = 8
MAX_FEATURE_CHARS = 200
SPEC_LIMIT = 256 * 1024


CANCEL_FILE = "cancel"


class Cancelled(Exception):
    """The desktop asked to stop (``.dubflow-work/cancel`` exists)."""


class ProductError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class Spec:
    name: str
    price: str
    voice_id: str
    variants: tuple[str, ...]
    visuals: tuple[Path, ...]
    music: Path | None
    music_volume: float
    # The user's image behind the template (render.background decides frame or panel).
    background: Path | None = None
    template: str = "ban-tin"
    # VieNeu's tempo for the narration.
    speed: float = 1.0
    # The highlights "Chỉ chữ" shows one card at a time.
    features: tuple[str, ...] = ()
    # The part of the background kept when it is cropped to fit (0–1 across, 0–1 down).
    focus: tuple[float, float] = (0.5, 0.5)
    # An earlier run whose narration is reused for a script spoken the same way (Mẫu, #426).
    reuse_from: Path | None = None
    # Tối ưu hậu kỳ tự động (ADR-0052): None or level "off" renders exactly as before.
    mastering: Any = None
    # What the user says about the footage and how they changed the choice (ADR-0054); used only with mastering.
    editorial: Any = None
    # Render again only these videos (1-based) of the run, in place; the others keep their finished files.
    only: tuple[int, ...] = ()
    # "Làm sạch hình" (#1110): a ``clean.Options`` (cover or crop); None (absent or "off") renders exactly as before.
    clean: Any = None
    # #1113, each absent by default (the render exactly as before): "Tự giảm nhạc khi có giọng" (music under the voice,
    # faded over the last second), each visual's own sound (0–0.3; a photo's is 0), Bản tin's colours, a CTA label.
    ducking: bool = False
    clip_sound: tuple[float, ...] = ()
    look: Any = None
    cta: Any = None
    # "Hiệu ứng phụ đề" (#1141): a ``subtitles.Options``; None (absent) keeps the classic captions of before.
    subtitles: Any = None
    # #1168, each absent by default (the render as before): when the price box shows ("always", "ending": the last 6 s or
    # last quarter, "hidden") and Toàn màn hình's 9:16 safe area (captions, price and bottom CTA above the platforms' bar).
    price_display: str = "always"
    safe_area: bool = False


class Speaker(Protocol):
    sample_rate: int

    def speak(self, text: str) -> Sequence[float]: ...

    def close(self) -> None: ...


def _string(value: Any, name: str, limit: int, *, required: bool = False) -> str:
    if value is None and not required:
        return ""
    if type(value) is not str or len(value) > limit or "\x00" in value or (required and not value.strip()):
        raise ProductError(f"{name} không hợp lệ")
    return value.strip()


def _file(value: Any, suffixes: frozenset[str], name: str) -> Path:
    if type(value) is not str or not value or len(value) > 1024:
        raise ProductError(f"{name} không hợp lệ")
    path = Path(value)
    if not path.is_absolute() or path.suffix.casefold() not in suffixes or not path.is_file():
        raise ProductError(f"Không mở được {name}: {path.name}")
    return path


# Windows: the reparse-tag bit of a name surrogate (a symlink, a junction or a mount point), a way to somewhere else.
# Other reparse points (OneDrive Files-On-Demand placeholders, deduplicated files) are the file itself.
_NAME_SURROGATE = 0x20000000
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _redirect(info: os.stat_result) -> bool:
    """A symlink, or on Windows a junction or other name-surrogate reparse point (``os.lstat`` opens those themselves)."""
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT and getattr(info, "st_reparse_tag", 0) & _NAME_SURROGATE)


def _plain_file(value: Any, suffixes: frozenset[str], name: str) -> Path:
    """A file the user chose as a source, by the desktop's one source rule (Issue #816, ``product.rs::check_source``).

    Checked again here, when the worker reads the spec, because a re-render, a Mẫu run or an older spec reaches the
    worker without the desktop's check, and because the file may have changed since that check:
    - an absolute path with no ``.`` or ``..`` part (read on the text: ``Path`` hides an inner ``.``);
    - one of ``suffixes``;
    - the path itself is a regular file, never a symlink or junction;
    - no folder on the way to it is a symlink or junction, all the way up. The one exception is not made here: a
      background proven to be the app's own library copy (``_library_file``).
    A hard link is the file itself and is accepted; a real file anywhere on the machine is allowed (no containment rule).
    The messages are the desktop's, so the user reads the same reason from both.

    Not closed: FFmpeg opens the file by its path after this check, so a file swapped in that last window is read. It
    is the user's own folder (the same user could change the file itself), outside the threat model. ``_file`` keeps its
    meaning for the finished ``final_vi.mp4`` that Đóng gói and the first Tổng hợp
    read, which are the app's own outputs and not sources (their music is: ``_picked_music``).
    """
    if type(value) is not str or not value or len(value) > 1024:
        raise ProductError(f"{name} không hợp lệ")
    path = Path(value)
    kind = name[:1].upper() + name[1:]
    parts = value.replace("\\", "/").split("/") if os.name == "nt" else value.split("/")
    if "\x00" in value or not path.is_absolute() or any(part in (".", "..") for part in parts):
        raise ProductError(f"Đường dẫn {name} không hợp lệ: {path.name}")
    if path.suffix.casefold() not in suffixes:
        raise ProductError(f"Không mở được {name}: {path.name}")
    try:
        info = os.lstat(path)
    except (OSError, ValueError):
        raise ProductError(f"Không tìm thấy {name}: {path.name}") from None
    if _redirect(info) or not stat.S_ISREG(info.st_mode):
        raise ProductError(f"{kind} phải là tệp thật trên máy, không phải lối tắt: {path.name}")
    for folder in path.parents:
        try:
            linked = _redirect(os.lstat(folder))
        except (OSError, ValueError):
            linked = True  # a folder that cannot be read cannot be shown to be a plain one
        if linked:
            raise ProductError(f"{kind} nằm trong thư mục là lối tắt (symlink/junction), hãy chọn tệp ở vị trí thật: {path.name}")
    return path


# The desktop's background library (``product.rs``): ``<sha256>.<extension>`` files beside ``index.json``.
_LIBRARY_NAME = re.compile(r"([0-9a-f]{64})\.(jpg|jpeg|png|webp|bmp)")
_LIBRARY_INDEX = "index.json"
_LIBRARY_INDEX_LIMIT = 4 * 1024 * 1024
MAX_BACKGROUND_BYTES = 40 * 1024 * 1024


def _library_file(value: Any, library: Path | None) -> Path | None:
    """``value`` as a background of the desktop's library, when it is proven to be the app's own copy; else None.

    The same proof as the desktop's ``library_file`` (Issue #816), against the library folder the desktop names on the
    command line (``--library-dir``; never a folder the spec names, which sits in the user's folder):
    - an absolute path with no ``.`` or ``..`` part, named ``<sha256>.<extension>``;
    - directly in ``library``, compared part by part and exactly (another spelling of that folder is not recognised and
      follows the user's rule, the safe direction), a plain folder: there, a folder, no link or reparse point;
    - the path itself is a regular file, never a link, no larger than the library takes;
    - the library's index lists it, and its bytes hash to its name: still the image the app copied.

    Only such a copy skips the folders above the library, because the data folder may itself be reached through a
    junction. Every other background, also one merely named like an entry, is a file of the user's (``_plain_file``).
    """
    if library is None or type(value) is not str or not value or len(value) > 1024 or "\x00" in value:
        return None
    path = Path(value)
    parts = value.replace("\\", "/").split("/") if os.name == "nt" else value.split("/")
    name = _LIBRARY_NAME.fullmatch(path.name)
    if name is None or not path.is_absolute() or not library.is_absolute() or any(part in (".", "..") for part in parts):
        return None
    if path.parent.parts != library.parts:
        return None
    try:
        folder, info = os.lstat(library), os.lstat(path)
    except (OSError, ValueError):
        return None
    if not stat.S_ISDIR(folder.st_mode) or stat.S_ISLNK(folder.st_mode) or getattr(folder, "st_file_attributes", 0) & _REPARSE_POINT:
        return None
    if _redirect(info) or not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BACKGROUND_BYTES:
        return None
    try:
        index = library / _LIBRARY_INDEX
        if os.lstat(index).st_size > _LIBRARY_INDEX_LIMIT:
            return None
        items = json.loads(index.read_bytes().decode("utf-8"))["items"]
        listed = any(type(item) is dict and item.get("id") == name[1] and item.get("extension") == name[2] for item in items)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not listed:
        return None
    # the bytes are read last, and only for a file the index names; never past the library's size limit
    digest, left = hashlib.sha256(), MAX_BACKGROUND_BYTES + 1
    try:
        with open(path, "rb") as handle:
            while left > 0 and (block := handle.read(min(left, 1024 * 1024))):
                digest.update(block)
                left -= len(block)
    except OSError:
        return None
    return path if left > 0 and digest.hexdigest() == name[1] else None


def _background(value: Any, library: Path | None) -> Path:
    """A spec's background: the app's own library copy (``_library_file``), or a file of the user's by the whole rule."""
    return _library_file(value, library) or _plain_file(value, render.IMAGE_SUFFIXES, "ảnh nền")


def _picked_music(value: Any) -> Path:
    """The music the user picks for Đóng gói and for Tổng hợp from finished videos: the same source rule.

    ``_file`` first, so what those workers already refused keeps its text; the rule then adds what they followed
    before: a ``.`` or ``..`` part, a link, a file below a linked folder.
    """
    _file(value, render.MUSIC_SUFFIXES, "nhạc nền")
    return _plain_file(value, render.MUSIC_SUFFIXES, "nhạc nền")


def _visual(value: Any) -> Path:
    """A photo or a clip; a clip is a "video nguồn", as in Tổng hợp."""
    clip = type(value) is str and Path(value).suffix.casefold() in render.VIDEO_SUFFIXES
    return _plain_file(value, render.IMAGE_SUFFIXES | render.VIDEO_SUFFIXES, "video nguồn" if clip else "ảnh")


def load_spec(path: Path, library: Path | None = None) -> Spec:
    """Read and check a render request. ``library`` is the desktop's background library folder (``--library-dir``):
    without it no background is taken for the app's own copy, and each follows the whole source rule."""
    try:
        data = path.read_bytes()
        if len(data) > SPEC_LIMIT:
            raise ValueError("too large")
        value = json.loads(data.decode("utf-8"))
    except (OSError, ValueError) as error:
        raise ProductError("Không đọc được yêu cầu render") from error
    if type(value) is not dict or value.get("schema_version") != 1:
        raise ProductError("Yêu cầu render không đúng phiên bản")
    variants = value.get("variants")
    if type(variants) is not list or not 1 <= len(variants) <= MAX_VARIANTS:
        raise ProductError(f"Cần từ 1 đến {MAX_VARIANTS} kịch bản")
    texts = tuple(_string(item, "Kịch bản", MAX_SCRIPT_CHARS, required=True) for item in variants)
    if any(not speech.lines(text, read_numbers=False) for text in texts):
        raise ProductError("Có kịch bản không có câu nào để đọc")
    template = value.get("template", "ban-tin")
    if template not in layout.TEMPLATES:
        raise ProductError("Mẫu video không hợp lệ")
    visuals = value.get("visuals", [])
    # "Chỉ chữ" needs no photos or clips and ignores any it is given.
    fewest = 0 if template == layout.TEXT_ONLY else 1
    if type(visuals) is not list or not fewest <= len(visuals) <= MAX_VISUALS:
        raise ProductError(f"Cần từ 1 đến {MAX_VISUALS} ảnh hoặc clip")
    if template == layout.TEXT_ONLY:
        visuals = []
    features = value.get("features", [])
    if type(features) is not list or len(features) > MAX_FEATURES:
        raise ProductError("Điểm nổi bật không hợp lệ")
    focus = value.get("focus", {"x": 0.5, "y": 0.5})
    if type(focus) is not dict or any(isinstance(focus.get(axis), bool) or not isinstance(focus.get(axis), (int, float))
                                      or not 0 <= focus[axis] <= 1 for axis in ("x", "y")):
        raise ProductError("Vị trí ảnh nền không hợp lệ")
    music = value.get("music")
    volume = value.get("music_volume", 0.15)
    if isinstance(volume, bool) or not isinstance(volume, (int, float)) or not 0 <= volume <= 1:
        raise ProductError("Âm lượng nhạc nền không hợp lệ")
    voice = _string(value.get("voice_id"), "Giọng đọc", 96, required=True)
    speed = value.get("speed", 1.0)
    if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not MIN_SPEED <= speed <= MAX_SPEED:
        raise ProductError("Tốc độ đọc không hợp lệ")
    reuse_from = value.get("reuse_audio_from")
    if reuse_from is not None and (type(reuse_from) is not str or len(reuse_from) > 1024 or "\x00" in reuse_from):
        raise ProductError("Bản cũ để dùng lại giọng đọc không hợp lệ")
    # Reusing is only a shortcut: a run that is gone is simply spoken again.
    reuse_dir = Path(reuse_from) if reuse_from and Path(reuse_from).is_absolute() and Path(reuse_from).is_dir() else None
    mastering = None
    if value.get("mastering") is not None:
        from engine.dubflow.mastering import plan as mastering_plan
        try:
            mastering = mastering_plan.Options.from_dict(value["mastering"])
        except mastering_plan.PlanError as error:
            raise ProductError("Tùy chọn tối ưu hậu kỳ không hợp lệ") from error
        if not mastering.enabled:
            mastering = None
    editorial = _editorial(value.get("editorial"), len(visuals)) if mastering is not None else None
    only = value.get("only", [])
    if type(only) is not list or len(only) > len(texts) or any(type(n) is not int or not 1 <= n <= len(texts) for n in only):
        raise ProductError("Danh sách video cần render lại không hợp lệ")
    from . import clean
    try:
        cleaning = clean.options_from(value.get("clean_footage"), len(visuals))
    except clean.CleanError as error:
        raise ProductError(error.message) from error
    ducking, clip_sound = _audio(value.get("audio"), len(visuals))
    look = _look(value.get("look"), template)
    cta = _cta(value.get("cta"))
    try:
        subtitle_options = subtitles.from_spec(value.get("subtitles"))
    except ValueError:
        raise ProductError("Tùy chọn phụ đề không hợp lệ") from None
    price_display = value.get("price_display", "always")
    if price_display not in layout.PRICE_DISPLAYS:
        raise ProductError("Cách hiện giá không hợp lệ")
    safe_area = value.get("safe_area", False)
    if type(safe_area) is not bool:
        raise ProductError("Vùng an toàn không hợp lệ")
    return Spec(
        name=_string(value.get("name"), "Tên sản phẩm", 120),
        price=_string(value.get("price"), "Giá", 60),
        voice_id=voice,
        variants=texts,
        visuals=tuple(_visual(item) for item in visuals),
        music=None if music is None else _plain_file(music, render.MUSIC_SUFFIXES, "nhạc nền"),
        music_volume=float(volume),
        background=None if value.get("background") is None else _background(value["background"], library),
        template=template,
        speed=float(speed),
        features=tuple(text for text in (" ".join(_string(item, "Điểm nổi bật", MAX_FEATURE_CHARS).split()) for item in features) if text),
        focus=(float(focus["x"]), float(focus["y"])),
        reuse_from=reuse_dir,
        mastering=mastering,
        editorial=editorial,
        only=tuple(sorted(set(only))),
        clean=cleaning,
        ducking=ducking,
        clip_sound=clip_sound,
        look=look,
        cta=cta,
        subtitles=subtitle_options,
        price_display=price_display,
        safe_area=safe_area and template == "toan-man-hinh",
    )


def _audio(value: Any, visuals: int) -> tuple[bool, tuple[float, ...]]:
    """``audio`` (#1113): ``{"ducking": bool, "clip_volumes": [0–0.3 per visual]}``; absent is off."""
    if value is None:
        return False, ()
    if type(value) is not dict or set(value) - {"ducking", "clip_volumes"} or type(value.get("ducking", False)) is not bool:
        raise ProductError("Tùy chọn âm thanh không hợp lệ")
    volumes = value.get("clip_volumes", [])
    if type(volumes) is not list or len(volumes) not in (0, visuals) or any(
            isinstance(level, bool) or not isinstance(level, (int, float)) or not 0 <= level <= render.MAX_CLIP_SOUND for level in volumes):
        raise ProductError("Âm lượng tiếng clip không hợp lệ (0–30%)")
    return value.get("ducking", False), tuple(float(level) for level in volumes) if any(volumes) else ()


def _look(value: Any, template: str) -> Any:
    """``look`` (#1113): Bản tin's ``panel_color`` and ``accent_color`` ("#RRGGBB"); None when absent, Bản tin's own or
    another template."""
    if value is None:
        return None
    if type(value) is not dict or set(value) != {"panel_color", "accent_color"}:
        raise ProductError("Màu mẫu Bản tin không hợp lệ")
    try:
        look = layout.Look.parse(value["panel_color"], value["accent_color"])
    except ValueError:
        raise ProductError("Màu mẫu Bản tin không hợp lệ") from None
    return look if template == "ban-tin" else None


def _cta(value: Any) -> Any:
    """``cta`` (#1113): ``{"text": ≤80 characters, "position": "bottom"|"end"}``; None when absent."""
    if value is None:
        return None
    if type(value) is not dict or set(value) != {"text", "position"} or value["position"] not in layout.CTA_POSITIONS:
        raise ProductError("Nhãn CTA không hợp lệ")
    text = " ".join(_string(value["text"], "Nhãn CTA", layout.CTA_MAX_CHARS, required=True).split())
    return layout.Cta(text, value["position"])


@dataclass(frozen=True)
class Editorial:
    """``editorial`` of a product spec: a note per visual, the user's edits and the AI used to look at the footage."""

    notes: tuple[str, ...] = ()
    edits: Any = None
    ai: dict[str, str] | None = None
    vision_budget: int = 60

    def digest_input(self) -> dict[str, Any]:
        return {"notes": list(self.notes), "edits": None if self.edits is None else self.edits.to_dict(),
                "ai": self.ai, "vision_budget": self.vision_budget}


def _editorial(value: Any, visuals: int) -> Editorial:
    if value is None:
        return Editorial()
    from engine.dubflow.mastering import align
    if type(value) is not dict or set(value) - {"notes", "edits", "ai", "vision_budget"}:
        raise ProductError("Thông tin biên tập không hợp lệ")
    notes = value.get("notes", [])
    if type(notes) is not list or len(notes) > visuals or any(item is not None and type(item) is not str for item in notes):
        raise ProductError("Ghi chú clip không hợp lệ")
    clean = tuple(_string(item, "Ghi chú clip", 300) if item is not None else "" for item in notes)
    try:
        edits = align.Edits.from_dict(value.get("edits"))
    except ValueError as error:
        raise ProductError("Chỉnh sửa lựa chọn cảnh không hợp lệ") from error
    ai = value.get("ai")
    if ai is not None:
        if type(ai) is not dict or set(ai) - {"provider", "model", "base_url"} or type(ai.get("provider")) is not str \
                or any(v is not None and (type(v) is not str or len(v) > 300) for v in ai.values()):
            raise ProductError("Cài đặt AI xem hình không hợp lệ")
        ai = {k: v for k, v in ai.items() if v}
    budget = value.get("vision_budget", 60)
    if type(budget) is not int or not 0 <= budget <= 400:
        raise ProductError("Giới hạn khung hình cho AI không hợp lệ")
    return Editorial(clean, edits, ai, budget)


# Windows refuses to replace a file another process holds open (the desktop polling it, an antivirus or a backup
# tool): ERROR_ACCESS_DENIED (5), ERROR_SHARING_VIOLATION (32), ERROR_LOCK_VIOLATION (33). Such a refusal passes.
_BUSY_WINERRORS = frozenset({5, 32, 33})
REPLACE_ATTEMPTS = 6       # ~1.6 s of backoff: a progress line can wait for the next one
FINAL_ATTEMPTS = 12        # ~8 s: the last state of a job is worth waiting for
TERMINAL = ("COMPLETED", "FAILED", "CANCELLED")


def _busy(error: OSError) -> bool:
    return isinstance(error, PermissionError) or getattr(error, "winerror", None) in _BUSY_WINERRORS


def _atomic_text(path: Path, text: str, *, attempts: int = REPLACE_ATTEMPTS, first_delay: float = 0.05,
                 sleep: Callable[[float], None] | None = None) -> None:
    """Write ``text`` to ``path`` whole or not at all: a partial file, flushed to disk, then renamed over ``path``.

    A rename refused because the file is held open is tried again with a growing pause, ``attempts`` times in all
    (#766: rc7 D1, the engine died on the first WinError 5). Anything else (a full disk) fails at once. On failure
    the partial file is removed and ``path`` keeps its previous content.
    """
    partial = path.with_name(path.name + ".partial")
    try:
        with partial.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        delay = first_delay
        for attempt in range(max(1, attempts)):
            try:
                os.replace(partial, path)
                return
            except OSError as error:
                if not _busy(error) or attempt == attempts - 1:
                    raise
                (sleep or time.sleep)(delay)
                delay = min(delay * 2, 1.0)
    except BaseException:
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass
        raise


class Status:
    """``.dubflow-work/status.json``, which the desktop polls.

    Writing it never ends the job (#766): a progress line that cannot be written is skipped (the next one carries
    it), the final state is tried for longer, and a write that still fails is said on stderr and counted in
    ``status_write_failures``. The job's result is also its last stdout line, which the desktop reads when the
    file still says RUNNING after the engine has ended.
    """

    def __init__(self, path: Path, total: int) -> None:
        self.path = path
        self.failures = 0
        self.value: dict[str, Any] = {"schema_version": 1, "state": "RUNNING", "done": 0, "total": total, "message": "Đang chuẩn bị giọng đọc (lần đầu cần tải mô hình giọng khoảng 520 MB)…", "videos": []}
        self.write()

    def write(self, **changes: Any) -> bool:
        """Update the state and write it; False when the file could not be written (the state is kept)."""
        self.value.update(changes)
        if self.failures:
            self.value["status_write_failures"] = self.failures
        terminal = self.value.get("state") in TERMINAL
        try:
            _atomic_text(self.path, json.dumps(self.value, ensure_ascii=False),
                         attempts=FINAL_ATTEMPTS if terminal else REPLACE_ATTEMPTS)
            return True
        except OSError as error:
            self.failures += 1
            self.value["status_write_failures"] = self.failures
            code = getattr(error, "winerror", None) or error.errno
            print(f"dubflow: status.json not written ({type(error).__name__} {code}; state {self.value.get('state')})",
                  file=sys.stderr, flush=True)
            return False


FFMPEG_DEADLINE_SECONDS = 3600
# An FFmpeg whose progress report has not moved (frame, output time, output bytes) for this long is stuck (#1164): a
# graph can wait for good at 0 % CPU. It is stopped then instead of at the hour. Long enough for a slow machine's first
# frame and for ``+faststart`` rewriting a long film once encoding is over.
FFMPEG_STALL_SECONDS = 180.0
# Where ``run_ffmpeg`` has FFmpeg write its ``-progress`` report, in the folder it runs in.
FFMPEG_PROGRESS = "ffmpeg-progress.txt"
_PROGRESS_KEYS = ("frame", "out_time_us", "total_size")


def _progress_mark(path: Path) -> tuple[str, ...] | None:
    """What FFmpeg's ``-progress`` report last said about the output (frame, time, bytes); None before any report."""
    try:
        with path.open("rb") as report:
            report.seek(0, os.SEEK_END)
            report.seek(max(0, report.tell() - 4096))
            text = report.read().decode("ascii", "replace")
    except OSError:
        return None
    found: dict[str, str] = {}
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key in _PROGRESS_KEYS:
            found[key] = value.strip()
    return tuple(found.get(key, "") for key in _PROGRESS_KEYS) if found else None


def run_ffmpeg(argv: list[str], cwd: Path, cancelled: Callable[[], bool] = lambda: False, *, poll_seconds: float = 0.5,
               stall_seconds: float | None = FFMPEG_STALL_SECONDS, deadline_seconds: float = FFMPEG_DEADLINE_SECONDS) -> None:
    """Run FFmpeg, ending it early when ``cancelled()`` turns true, when it makes no progress for ``stall_seconds``
    (#1164; None: never) or after ``deadline_seconds``.

    Progress is what FFmpeg reports with ``-progress``: the frame, output time and output size. An FFmpeg argv without
    it gets one into ``FFMPEG_PROGRESS``; an argv that already names a report file is watched through that file; any
    other (a pipe, not FFmpeg) has the deadline only. The clock starts with the run, so an FFmpeg that never reports
    is stopped after ``stall_seconds`` too.
    """
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    # A file, not a pipe: nobody reads a pipe while this waits.
    log = cwd / "ffmpeg-error.log"
    progress, added = None, False
    if stall_seconds is not None and argv:
        if "-progress" in argv[:-1]:
            named = argv[argv.index("-progress") + 1]
            progress = None if named.startswith("pipe:") or named == "-" else cwd / named
        elif Path(argv[0]).stem.lower() == "ffmpeg":
            progress, added = cwd / FFMPEG_PROGRESS, True
            progress.unlink(missing_ok=True)
            argv = [argv[0], "-progress", str(progress), "-stats_period", "1", *argv[1:]]
    with log.open("wb") as errors:
        process = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors, creationflags=flags)
        started = time.monotonic()
        deadline = started + deadline_seconds
        mark, moved = None, started
        while process.poll() is None:
            now = time.monotonic()
            stalled = False
            if progress is not None and stall_seconds is not None:
                current = _progress_mark(progress)
                if current != mark:
                    mark, moved = current, now
                stalled = now - moved > stall_seconds
            if cancelled() or stalled or now > deadline:
                process.kill()
                process.wait()
                if cancelled():
                    raise Cancelled()
                if stalled:
                    raise ProductError(f"FFmpeg bị treo (không chạy tiếp trong {round(stall_seconds or 0)} giây) nên đã dừng. "
                                       "Hãy render lại video này.")
                raise ProductError("Render video quá lâu nên đã dừng")
            try:
                process.wait(timeout=poll_seconds)
            except subprocess.TimeoutExpired:
                pass
    if added and progress is not None:
        progress.unlink(missing_ok=True)
    if process.returncode != 0:
        detail = " ".join(log.read_bytes().decode("utf-8", "replace").split())[-300:]
        raise ProductError(f"Render video thất bại: {detail or 'FFmpeg lỗi'}")


def probe_duration_ms(ffprobe: Path, path: Path) -> int:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run([str(ffprobe), "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, creationflags=flags, timeout=120)
    try:
        duration = round(float(result.stdout.strip()) * 1000)
    except ValueError:
        duration = 0
    if result.returncode != 0 or duration <= 0:
        raise ProductError(f"Không đọc được clip: {path.name}")
    return duration


def probe_has_sound(ffprobe: Path, path: Path) -> bool:
    """Whether a clip has a sound track ("Tiếng gốc của clip", #1113)."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run([str(ffprobe), "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index", "-of", "csv=p=0",
                             str(path)], stdin=subprocess.DEVNULL, capture_output=True, text=True, creationflags=flags, timeout=120)
    return result.returncode == 0 and bool(result.stdout.strip())


def probe_size(ffprobe: Path, path: Path) -> tuple[int, int]:
    """An image's width and height in pixels."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run([str(ffprobe), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                             "-of", "csv=p=0:s=x", str(path)],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, creationflags=flags, timeout=120)
    try:
        width, height = (int(value) for value in result.stdout.strip().split("x")[:2])
    except ValueError:
        width = height = 0
    if result.returncode != 0 or width <= 0 or height <= 0:
        raise ProductError(f"Không đọc được ảnh nền: {path.name}")
    return width, height


def _wav_rate(path: Path) -> int:
    with wave.open(str(path), "rb") as reader:
        return reader.getframerate()


def _mastered(spec: Spec, visuals: Sequence[render.Visual], total_ms: int, work: Path, number: int, *,
              spoken: Sequence[tuple[str, int]] = (),
              inspect: Callable[[Path], Any] | None, measure: Callable[[Path], tuple[int, int]] | None, ffmpeg: Path,
              ffmpeg_runner: Callable[[list[str], Path, Callable[[], bool]], None],
              cancelled: Callable[[], bool], vision: Callable[..., Any] | None = None) -> dict[str, Any]:
    """Segments chosen by the shared editorial planner (ADR-0052/0054), or None segments and a warning.

    Each sentence of the narration gets the footage that matches it best: the seller's notes and file names, and
    what the user's AI saw on each shot when a vision model is available. The plan is saved as
    ``mastering_plan-<n>.json`` and its decision log (chosen shots, the next best, why) as ``editorial-<n>.json``;
    made again from the same files, script and settings, both are loaded instead. Anything that fails falls back
    to the usual segments.
    """
    from dataclasses import replace
    from engine.dubflow.mastering import analysis as scene, candidates as shots, plan as mastering_plan
    from engine.dubflow.mastering import align, frames as more
    from engine.dubflow.mastering import vision as seeing
    from engine.dubflow.mastering.candidates import duplicate_groups
    from engine.dubflow.mastering.planners import product as planner

    options = spec.mastering
    editorial = spec.editorial or Editorial()
    name = f"mastering_plan-{number}.json"
    log_name = f"editorial-{number}.json"
    path = work / name
    report: dict[str, Any] = {"level": options.level, "style": options.style, "plan": name, "editorial": log_name, "segments": None}
    folder = work / "mastering"
    from engine.dubflow.mastering import review as reviewing
    review_path = reviewing.path_for(work, number)
    try:
        decisions = reviewing.load(review_path)
    except (reviewing.ReviewError, ValueError, OSError):
        decisions = reviewing.Review()  # unreadable decisions: plan without them, never stop the video
    try:
        facts = " ".join([spec.name, spec.price, *spec.features, *editorial.notes])
        # the user's review (pins and exclusions in review-<n>.json) on top of the edits the spec carries
        edits = decisions.edits(editorial.edits)
        wanted = planner.inputs([v.path for v in visuals], total_ms, options, spoken=spoken, template=spec.template,
                                editorial={**editorial.digest_input(), "edits": edits.to_dict(), **align.ranges_digest_input(edits), "facts": facts,
                                           "vision": vision is not None})
        saved = mastering_plan.load_matching(path, workflow=planner.WORKFLOW, options=options, planner_version=planner.VERSION,
                                             inputs=wanted)
        if saved is not None and not (work / log_name).is_file():
            saved = None
        if saved is not None:
            # the log must be the one made with this plan: a failed write between the two (the log first) followed by
            # an undo would otherwise pair an older plan with the newer log (P2-N5). Older logs carry no key.
            try:
                made_from = json.loads((work / log_name).read_text(encoding="utf-8")).get("plan_inputs")
            except (OSError, ValueError, AttributeError):
                made_from = ""
            if made_from is not None and made_from != mastering_plan.digest_json(sorted(wanted.items())):
                saved = None
        report["reused"] = saved is not None
        if saved is None:
            if inspect is None:
                raise scene.AnalysisError("no analyser")
            inputs, found = [], {}
            for index, visual in enumerate(visuals):
                if cancelled():
                    raise Cancelled()
                source_id = f"v{index + 1}"
                if visual.duration_ms is None:
                    width, height = measure(visual.path) if measure is not None else (1, 1)
                    inputs.append(planner.Visual(visual.path, None, width, height))
                    found[index] = [shots.still(source_id, visual.path, folder, ffmpeg=ffmpeg, run=ffmpeg_runner, cancelled=cancelled)]
                    continue
                info = replace(inspect(visual.path), duration_ms=visual.duration_ms)
                result = scene.analyse(visual.path, info, scene.cache_path(folder, visual.path), ffmpeg=ffmpeg,
                                       run=ffmpeg_runner, cancelled=cancelled)
                inputs.append(planner.Visual(visual.path, visual.duration_ms, info.width, info.height, result))
                found[index] = shots.extract(visual.path, source_id, result, folder, ffmpeg=ffmpeg, run=ffmpeg_runner, cancelled=cancelled)
            pool = [c for mine in found.values() for c in mine]
            evidence = planner.gather_evidence([v.path for v in visuals], found, editorial.notes)
            vision_report = None
            if vision is not None:
                describer = vision(folder / "vision", context=f"Video bán hàng: {spec.name}".strip())
                everything = seeing.frames_for(pool, folder)
                # Adaptive sampling: spread over every clip, a third of the budget kept for uncovered sentences.
                room = describer.budget - describer.budget // 3 if len(everything) > describer.budget else describer.budget
                first = seeing.broad(pool, folder, room)
                looked = {candidate_id for candidate_id, _ in first}
                seen = describer.describe(first, cancelled)
                if cancelled():
                    raise Cancelled()
                seeing.apply(seen, evidence, f"AI {describer.provider}/{describer.used_model}")
                vision_report = {"provider": describer.provider, "model": describer.used_model, "frames": len(seen),
                                 "asked": describer.asked, "warnings": describer.warnings, "broad": len(first), "targeted": 0}
                if len(everything) > describer.budget:
                    describer.warnings.append(f"Giới hạn {describer.budget} khung hình cho AI nhìn: {len(first)} cảnh trải đều các clip, "
                                              f"phần còn lại dành cho câu thiếu hình.")

            def make():
                return planner.plan_editorial(inputs, spoken, total_ms, options, lead_ms=script.LEAD_MS, gap_ms=script.GAP_MS,
                                              candidates=found, evidence=evidence, groups=duplicate_groups(pool),
                                              edits=edits, facts=facts, inputs=wanted, notes=editorial.notes,
                                              plan_id=f"product-{number}")
            saved, log = make()
            if vision_report is not None and describer.budget - describer.taken > 0:
                # Targeted look: unseen shots that may show what an uncovered sentence says, then plan again.
                # never a look at footage the user left out (#805): the frames go to shots that can still be used
                ids = seeing.targets(log["units"], align.usable_pool(edits, pool), evidence, looked,
                                     describer.budget - describer.taken, forward_only=False)
                if ids:
                    by_id = {c.candidate_id: c for c in pool}
                    extra = describer.describe([(i, folder / by_id[i].keyframe) for i in ids], cancelled)
                    if cancelled():
                        raise Cancelled()
                    seeing.apply(extra, evidence, f"AI {describer.provider}/{describer.used_model}")
                    vision_report.update(frames=vision_report["frames"] + len(extra), targeted=len(extra), asked=describer.asked)
                    if extra:
                        saved, log = make()
            if vision_report is not None and describer.budget - describer.taken >= 2:
                # More frames of the shots one frame does not represent (long takes, unsure answers), then plan again.
                # the user's shots keep their ids: pinned, excluded and approved (P2-N5) are never split
                locked = {i for ids in edits.pin.values() for i in ids} | set(edits.exclude) \
                    | {p[0] for pieces in edits.keep.values() for p in pieces}
                again = {more.parent(i) for i in locked if more.parent(i) != i}
                ids = more.wanted(log["units"], align.usable_pool(edits, pool, again=again), evidence, (),
                                  limit=min(more.EXTRA_SHOTS, (describer.budget - describer.taken) // 2),
                                  locked={i for i in locked if more.parent(i) == i}, again=again)
                if ids:
                    video_of = {f"v{i + 1}": v.path for i, v in enumerate(visuals) if v.duration_ms is not None}
                    found, described = more.look_again(
                        ids, found, evidence, describer, folder, video_of,
                        grab=lambda video, at, jpeg, grey: ffmpeg_runner(shots.grab_argv(ffmpeg, video, at, jpeg, grey), folder, cancelled),
                        measure=shots.measure, detail=f"AI {describer.provider}/{describer.used_model}", cancelled=cancelled)
                    if cancelled():
                        raise Cancelled()
                    pool = [c for mine in found.values() for c in mine]
                    vision_report.update(frames=vision_report["frames"] + described, multi_frame=described, asked=describer.asked)
                    if described:
                        saved, log = make()
            log["vision"] = vision_report
            if vision_report and vision_report["warnings"]:
                log["warnings"] = list(log["warnings"]) + vision_report["warnings"]
            reviewing.annotate(log, saved.to_dict())
            # the log before the plan (P2-N5, transactional replan): a plan is reused only with a log beside it, so a
            # failure between the two writes plans again next time, never pairs a new plan with an old log
            log["plan_inputs"] = mastering_plan.digest_json(sorted(wanted.items()))  # which plan this log goes with
            _atomic_text(work / log_name, json.dumps(log, ensure_ascii=False, indent=1))
            mastering_plan.save(path, saved)
        log = json.loads((work / log_name).read_text(encoding="utf-8"))
        if "review_summary" not in log:  # a log from before the review states
            reviewing.annotate(log, saved.to_dict())
        invalidated = decisions.reconcile(log, run=work.parent.name)
        if invalidated or decisions.plan_id != log.get("plan_id"):
            decisions.plan_id = str(log.get("plan_id") or "")
            reviewing.save(review_path, decisions)
        report["review_states"] = log.get("review_summary") or {}
        report["unreviewed"] = len(reviewing.unreviewed(log, decisions))
        # what the user settled is said as theirs, never as "passed the automatic check" (P1-N3)
        report["user_settled"] = len(reviewing.settled_by_user(log, decisions))
        report["segments"] = [render.Segment(visuals[p.visual], p.offset_ms, p.duration_ms, p.focus) for p in planner.pieces(saved)]
        report["count"] = len(saved.segments)
        report["review"] = sum(segment.needs_review for segment in saved.segments)
        report["mode"] = log.get("mode")
        if log.get("vision"):
            report["vision"] = {k: log["vision"][k] for k in ("provider", "model", "frames")}
        warnings = list(dict.fromkeys([*saved.warnings, *log.get("warnings", []), *invalidated]))
        if warnings:
            report["warnings"] = warnings
    except Cancelled:
        raise
    except Exception as error:  # noqa: BLE001 - mastering never stops a video the usual plan can make
        report["segments"] = None
        report["fallback"] = f"Không lập được kế hoạch hậu kỳ ({getattr(error, 'message', type(error).__name__)}: {str(error)[:160]}); dùng cách ghép thường."
        # the plain join is not chosen by content: never presented as reviewed footage
        report["needs_review"] = True
        report["warnings"] = list(dict.fromkeys([*report.get("warnings", []), report["fallback"]]))
    return report


def run(spec: Spec, output_dir: Path, *, speaker: Callable[[Status], Speaker], probe: Callable[[Path], int],
        measure: Callable[[Path], tuple[int, int]] | None = None, has_sound: Callable[[Path], bool] | None = None,
        ffmpeg: Path, ffmpeg_runner: Callable[[list[str], Path, Callable[[], bool]], None] = run_ffmpeg,
        encoder: str = render.ENCODER, inspect: Callable[[Path], Any] | None = None,
        vision: Callable[..., Any] | None = None, scanner: Callable[[], Any] | None = None,
        ocr_identity: dict[str, Any] | None = None, after: Callable[[], Any] | None = None,
        voice_identity: str | None = None) -> dict[str, Any]:
    """Render every variant; one variant's failure does not stop the next.

    A cancel request stops at the next sentence or video and ends a running
    render; finished videos are kept. ``scanner`` makes the text detector "Làm sạch hình" uses (``clean.py``) and
    ``ocr_identity`` names it in the scan cache; without them a clean option renders as it is, with a warning.
    ``has_sound`` says whether a clip has a sound track; a clip given a sound level (#1113) without one stays silent.
    ``voice_identity`` names a cloud voice (Issue #1147) where narration is reused, in place of the VieNeu ``voice_id``.
    """
    work = output_dir / ".dubflow-work"
    work.mkdir(parents=True, exist_ok=True)
    earlier: dict[int, dict[str, Any]] = {}
    if spec.only:  # a re-render in place: the videos not asked for stay as they were
        try:
            for video in json.loads((work / "status.json").read_text(encoding="utf-8")).get("videos") or ():
                if isinstance(video, dict) and type(video.get("index")) is int:
                    earlier[video["index"]] = video
        except (OSError, ValueError):
            earlier = {}
    status = Status(work / "status.json", len(spec.variants))
    visuals, cache, videos = [], {}, []
    voice = None
    partial = None
    cleaner = None

    def cancelled() -> bool:
        return (work / CANCEL_FILE).exists()

    def check() -> None:
        if cancelled():
            raise Cancelled()
    try:
        for index, path in enumerate(spec.visuals):
            photo = path.suffix.casefold() in render.IMAGE_SUFFIXES
            level = 0.0 if photo or not spec.clip_sound else spec.clip_sound[index]
            if level > 0 and (has_sound is None or not has_sound(path)):
                level = 0.0
            visuals.append(render.Visual(path, None if photo else probe(path), level))
        backdrop = None
        # Full-screen media leaves nothing of a background visible; "Chỉ chữ" always fills the frame.
        if spec.background is not None and spec.template == layout.TEXT_ONLY:
            backdrop = render.Background(spec.background, True, spec.focus)
        elif spec.background is not None and spec.template == "ban-tin":
            if measure is None:
                raise ProductError("Không đọc được ảnh nền")
            backdrop = render.background(spec.background, *measure(spec.background), spec.focus)
        check()
        if spec.clean is not None and spec.template != layout.TEXT_ONLY:
            from . import clean
            try:
                folder = clean.cache_folder(output_dir, lambda path: _redirect(os.lstat(path)))
            except (OSError, clean.CleanError) as error:
                raise ProductError(getattr(error, "message", "Không tạo được thư mục dò chữ")) from error
            cleaner = clean.Cleaner(spec.clean, spec.visuals, ffmpeg=ffmpeg, scanner=scanner, identity=ocr_identity, cache=folder,
                                    cancelled=cancelled, progress=lambda message: status.write(message=message))
        for number, text in enumerate(spec.variants, start=1):
            check()
            if spec.only and number not in spec.only:
                if number in earlier and (output_dir / f"video-{number}.mp4").is_file():
                    videos.append(earlier[number])
                status.write(done=number, videos=videos)
                continue
            narration = work / f"narration-{number}.wav"
            # What the voice reads: the script without the ``**`` of its marked words (#1141), each [display|spoken] as
            # its spoken part and, for VieNeu, numbers and units in words (#1153); ``said`` keeps what each sentence shows.
            plain = subtitles.unmarked(text)
            said = speech.lines(text, read_numbers=voice_identity is None)
            sentences = [line.spoken for line in said]
            shows_other = speech.special(said)
            # The same script, voice and speed as in the earlier run: its narration, not the voice model.
            reused = (reuse.find(spec.reuse_from, plain, voice_identity or spec.voice_id, spec.speed, sentences=sentences)
                      if spec.reuse_from is not None else None)
            if reused is not None:
                try:
                    reuse.copy(reused, narration)
                except OSError:
                    reused = None
            if reused is None and voice is None:
                # Outside the variant's own errors: a voice that cannot start fails the batch.
                voice = speaker(status)
            status.write(message=f"Dùng lại giọng đọc cũ cho video {number}/{len(spec.variants)}…" if reused
                         else f"Đang đọc kịch bản {number}/{len(spec.variants)}…")
            try:
                if reused is not None:
                    spoken = list(reused.spoken)
                    rate = _wav_rate(narration)
                else:
                    read = []
                    for sentence in sentences:
                        check()
                        if sentence not in cache:
                            try:
                                cache[sentence] = voice.speak(sentence)
                            except ProductError:  # a cloud voice's own reason (no credits left, …)
                                raise
                            except Exception as error:
                                raise ProductError(f"Không đọc được câu “{sentence[:80]}”. Hãy sửa câu này rồi thử lại.") from error
                        read.append((sentence, cache[sentence]))
                    spoken = [(sentence, len(samples) * 1000 // voice.sample_rate) for sentence, samples in read]
                    rate = voice.sample_rate
                    render.write_narration(narration, [samples for _, samples in read], rate,
                                           lead_ms=script.LEAD_MS, gap_ms=script.GAP_MS, tail_ms=script.TAIL_MS)
                # What this narration says, so a later Mẫu change can reuse it too.
                reuse.write_sidecar(work, number, voice_id=voice_identity or spec.voice_id, speed=spec.speed, text=plain, sample_rate=rate,
                                    spoken=spoken)
                # Captions show each sentence as written (169K, Baseus), timed by what is read.
                captions, total_ms = script.captions(spoken, [line.caption_chunks() for line in said] if shows_other else None)
                shown = speech.shown(text)
                status.write(message=f"Đang render video {number}/{len(spec.variants)}…")
                final = output_dir / f"video-{number}.mp4"
                partial = work / f"video-{number}.partial.mp4"
                mastered = None
                if spec.mastering is not None and spec.template != layout.TEXT_ONLY:
                    status.write(message=f"Đang phân tích cảnh cho video {number}/{len(spec.variants)}…")
                    mastered = _mastered(spec, visuals, total_ms, work, number, spoken=spoken, inspect=inspect, measure=measure,
                                         ffmpeg=ffmpeg, ffmpeg_runner=ffmpeg_runner, cancelled=cancelled, vision=vision)
                    status.write(message=f"Đang render video {number}/{len(spec.variants)}…")
                if mastered is not None and mastered["segments"] is not None:
                    segments = mastered.pop("segments")
                else:
                    segments = [] if spec.template == layout.TEXT_ONLY else render.plan(visuals, total_ms)
                    if mastered is not None:
                        mastered.pop("segments")
                # #1168: no slice shorter than 0.8 s, no clip looped into a flash
                segments = render.tidy(segments)
                cleaned = None
                if cleaner is not None and segments:
                    segments, cleaned = cleaner.apply(segments, render.WIDTH / layout.media_height(spec.template))
                    check()
                    status.write(message=f"Đang render video {number}/{len(spec.variants)}…")
                # the captions once the cuts are known (#1168: a dynamic chunk never lingers into the next shot)
                safe = None
                if spec.safe_area and spec.template == "toan-man-hinh":
                    safe = layout.safe_places(bool(spec.price.strip()) and spec.price_display != "hidden",
                                              spec.cta is not None and spec.cta.position == "bottom")
                kinetic = None
                if spec.subtitles is not None or subtitles.has_marks(shown):
                    options = spec.subtitles or subtitles.Options()
                    voiced = subtitles.voiced_spans(narration, spoken) if options.dynamic else None
                    kinetic = subtitles.track(options, shown, spoken, captions, total_ms, template=spec.template, look=spec.look,
                                              outlined=backdrop is not None, voiced=voiced, lines=said if shows_other else None,
                                              safe=safe, cuts=render.cuts(segments))
                _atomic_text(work / "captions.ass", layout.ass_document(spec.name, spec.price, captions, total_ms, outlined=backdrop is not None,
                                                                             template=spec.template, features=spec.features,
                                                                             look=spec.look, cta=spec.cta, kinetic=kinetic,
                                                                             price_display=spec.price_display, safe=safe))
                # the sound first, on its own, then the picture over it (#1164: one graph for both could stall)
                sound = work / f"sound-{number}.wav"
                ffmpeg_runner(render.sound_argv(ffmpeg, segments, narration, spec.music, spec.music_volume, total_ms, sound,
                                                ducking=spec.ducking), work, cancelled)
                check()
                ffmpeg_runner(render.picture_argv(ffmpeg, segments, sound, total_ms, partial, encoder=encoder, backdrop=backdrop,
                                                  media_height=layout.media_height(spec.template),
                                                  **({"panel_color": f"0x{spec.look.panel:06X}"} if spec.look is not None else {})),
                              work, cancelled)
                check()
                sound.unlink(missing_ok=True)
                os.replace(partial, final)
                partial = None
                _atomic_text(output_dir / f"script-{number}.txt", subtitles.unmarked(shown).strip() + "\n")
                _atomic_text(output_dir / f"captions-{number}.srt", layout.srt_document(captions))
                videos.append({"index": number, "ok": True, "path": str(final), "duration_ms": total_ms, "reused_voice": reused is not None,
                               **({"mastering": mastered} if mastered is not None else {}),
                               **({"clean": cleaned} if cleaned is not None else {})})
            except ProductError as error:
                videos.append({"index": number, "ok": False, "message": error.message})
            status.write(done=number, videos=videos)
    except Cancelled:
        if partial is not None:
            partial.unlink(missing_ok=True)
        made = sum(1 for video in videos if video["ok"])
        status.write(state="CANCELLED", message=f"Đã hủy. Giữ lại {made} video đã xong." if made else "Đã hủy.", videos=videos)
        return status.value
    except ProductError as error:
        status.write(state="FAILED", message=error.message, videos=videos)
        return status.value
    except Exception as error:  # noqa: BLE001 - the desktop shows the reason
        status.write(state="FAILED", message=f"Lỗi khi tạo video: {getattr(error, 'code', type(error).__name__)}: {str(error)[:200]}", videos=videos)
        return status.value
    finally:
        if voice is not None:
            voice.close()
    made = sum(1 for video in videos if video["ok"])
    state = "COMPLETED" if made else "FAILED"
    message = f"Đã tạo {made}/{len(videos)} video" if made else "Không tạo được video nào"
    if made and after is not None:
        after()  # #1114: the post package is there before the run shows as finished
    status.write(state=state, message=message)
    return status.value
