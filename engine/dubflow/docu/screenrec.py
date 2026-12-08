"""Screen recordings for tutorials (ADR-0071, #1201): the bundled FFmpeg's ``gdigrab``, with step marks.

One recording at a time per MCP server. It records the whole desktop, a region of it or one window (by its title),
at a chosen frame rate, with or without the mouse pointer, and stops by itself at a hard length limit. Frames are
encoded with the first H.264 encoder that starts (``encoders.h264_encoders``: the working hardware ones, then
OpenH264 and Media Foundation) into a Matroska file, which survives a crash, and are copied into an MP4 when the
recording stops.

Each step mark ("Open Settings") is written to ``steps.srt``: step N runs from its mark to the next one. The film's
script cites those ranges, and the planner plays a cited step in order (``visual.step_order``). ``info.json`` marks
the folder's video as a ``screen`` source, which ``create_project`` and ``add_sources`` take without speech
recognition.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any, Callable, Sequence

from engine.dubflow.media import encoders as h264

from . import archives
from .project import DocuError, write_json

AREAS = ("desktop", "region", "window")
FPS_DEFAULT, FPS_MIN, FPS_MAX = 30, 5, 60
MINUTES_DEFAULT, MINUTES_MAX = 30, 120
MARKS_MAX = 200
LABEL_CHARS = 120
NAME_CHARS = 60
BITRATE = 12_000_000
# Seconds a new FFmpeg gets to fail on an encoder that does not start before the next one is tried.
SETTLE = 2.0
STOP_WAIT = 30.0
REGION_MIN = 64
TAGS = ("-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709")
VIDEO, STEPS, INFO, RAW = "recording.mp4", "steps.srt", "info.json", "recording.mkv"
_SAFE = re.compile(r"[^\w .-]+")


def capture_args(area: str, *, fps: int, mouse: bool, region: Sequence[int] | None = None, window: str | None = None) -> list[str]:
    """gdigrab's input options for the whole desktop, a region of it or one window."""
    argv = ["-f", "gdigrab", "-framerate", str(fps), "-draw_mouse", "1" if mouse else "0"]
    if area == "region":
        x, y, w, h = (int(part) for part in region or ())
        argv += ["-offset_x", str(x), "-offset_y", str(y), "-video_size", f"{w}x{h}"]
    return argv + ["-i", f"title={window}" if area == "window" else "desktop"]


def record_argv(ffmpeg: Path, capture: list[str], encoder: str, seconds: float, output: Path) -> list[str]:
    """The recording: even sides, BT.709 4:2:0, ``encoder`` at ``BITRATE``, stopped by FFmpeg at ``seconds``."""
    return [str(ffmpeg), "-hide_banner", "-v", "error", "-y", *capture, "-t", f"{seconds:.0f}",
            "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2:out_color_matrix=bt709:out_range=tv,format=yuv420p",
            *h264.rate_args(encoder, BITRATE), *TAGS, "-f", "matroska", str(output)]


def copy_argv(ffmpeg: Path, raw: Path, output: Path) -> list[str]:
    return [str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", str(raw), "-map", "0:v", "-c", "copy",
            "-movflags", "+faststart", "-f", "mp4", str(output)]


def steps_srt(marks: Sequence[dict[str, Any]], end: float) -> str:
    """Step N from its mark to the next one (the last to the recording's end), numbered in order."""
    rows = []
    for number, mark in enumerate(marks, 1):
        start = float(mark["at"])
        stop = float(marks[number]["at"]) if number < len(marks) else end
        if stop - start < 0.05:
            continue
        rows.append(f"{len(rows) + 1}\n{_clock(start)} --> {_clock(stop)}\nStep {number}: {mark['label']}\n")
    return "\n".join(rows)


def _clock(seconds: float) -> str:
    millis = int(round(max(0.0, seconds) * 1000))
    return f"{millis // 3_600_000:02d}:{millis // 60_000 % 60:02d}:{millis // 1000 % 60:02d},{millis % 1000:03d}"


def windows() -> list[dict[str, Any]]:
    """The visible top-level windows with a title (Windows), for recording one of them; their position and size."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: list[dict[str, Any]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(handle, _param):  # noqa: ANN001 - a Win32 callback
        if not user32.IsWindowVisible(handle) or user32.IsIconic(handle):
            return True
        length = user32.GetWindowTextLengthW(handle)
        if length <= 0:
            return True
        text = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(handle, text, length + 1)
        rect = wintypes.RECT()
        user32.GetWindowRect(handle, ctypes.byref(rect))
        width, height = rect.right - rect.left, rect.bottom - rect.top
        if text.value.strip() and width >= REGION_MIN and height >= REGION_MIN:
            found.append({"title": text.value[:200], "x": rect.left, "y": rect.top, "width": width, "height": height})
        return len(found) < 100

    user32.EnumWindows(visit, 0)
    return found


def _name(value: Any) -> str:
    text = " ".join(_SAFE.sub(" ", str(value or "")).split())[:NAME_CHARS].strip(" .")
    return text or "Ghi man hinh"


def _int(value: Any, low: int, high: int, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise DocuError(f"{what} phải từ {low} đến {high}")
    return value


@dataclass
class Recording:
    folder: Path
    raw: Path
    process: Any
    started: float
    limit: float
    encoder: str
    request: dict[str, Any]
    marks: list[dict[str, Any]] = field(default_factory=list)
    # When stop asked FFmpeg to quit: the recording ends there, not when FFmpeg has flushed and exited.
    ended: float | None = None


class Recorder:
    """The MCP server's screen recorder: ``start``, ``mark``, ``stop`` and ``status`` of one recording at a time."""

    def __init__(self, ffmpeg: Path, ffprobe: Path, *, spawn: Callable[..., Any] | None = None,
                 run: Callable[[list[str]], int] | None = None, clock: Callable[[], float] = time.monotonic,
                 wait: Callable[[float], None] = time.sleep, encoders: Sequence[str] | None = None,
                 duration: Callable[[Path], float | None] | None = None) -> None:
        self.ffmpeg, self.ffprobe = ffmpeg, ffprobe
        self.spawn = spawn or (lambda argv: subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                                              stderr=subprocess.PIPE,
                                                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
        self.run = run or (lambda argv: subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode)
        self.clock, self.wait = clock, wait
        self.encoders = encoders
        self.duration = duration or self._probe
        self.current: Recording | None = None
        self.last: dict[str, Any] | None = None

    def _probe(self, video: Path) -> float | None:
        try:
            result = subprocess.run([str(self.ffprobe), "-v", "error", "-show_entries", "format=duration", "-of", "json", str(video)],
                                    capture_output=True, text=True, timeout=60,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return float(json.loads(result.stdout)["format"]["duration"])
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            return None

    def _alive(self) -> bool:
        return self.current is not None and self.current.process.poll() is None

    def start(self, base: Path, *, area: Any = "desktop", region: Any = None, window: Any = None, fps: Any = FPS_DEFAULT,
              mouse: Any = True, max_minutes: Any = MINUTES_DEFAULT, name: Any = None) -> dict[str, Any]:
        if self.current is not None:
            if self._alive():
                raise DocuError("Đang ghi màn hình: gọi record_screen stop trước khi ghi bản mới")
            try:
                # A recording that ended by itself (its length limit, or FFmpeg quit) is saved before the next.
                self._finish()
            except DocuError as error:
                self.last = {"error": str(error)}
        if area not in AREAS:
            raise DocuError("area phải là desktop, region hoặc window")
        fps = _int(fps, FPS_MIN, FPS_MAX, "fps")
        minutes = _int(max_minutes, 1, MINUTES_MAX, "max_minutes")
        if not isinstance(mouse, bool):
            raise DocuError("mouse phải là true hoặc false")
        box = None
        if area == "region":
            if not isinstance(region, list) or len(region) != 4 or any(isinstance(part, bool) or not isinstance(part, int) for part in region):
                raise DocuError("region: [x, y, width, height] theo pixel màn hình")
            x, y, w, h = region
            if w < REGION_MIN or h < REGION_MIN or w > 7680 or h > 4320 or not -16384 <= x <= 16384 or not -16384 <= y <= 16384:
                raise DocuError(f"region: rộng và cao {REGION_MIN}-7680 px")
            box = [x, y, w - w % 2, h - h % 2]
        title = None
        if area == "window":
            title = str(window or "").strip()
            if not title or len(title) > 200 or any(ord(char) < 32 for char in title):
                raise DocuError("window: tiêu đề cửa sổ (record_screen windows liệt kê các cửa sổ đang mở)")
            listed = windows()
            if listed and title not in {item["title"] for item in listed}:
                raise DocuError(f"Không có cửa sổ “{title[:80]}” đang mở (record_screen windows liệt kê các cửa sổ)")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        folder = archives.safe_folder(base, f"{_name(name)} {stamp}")
        if any(folder.iterdir()):
            raise DocuError(f"Thư mục {folder.name} đã có file; đặt tên khác (name)")
        raw = folder / RAW
        capture = capture_args(area, fps=fps, mouse=mouse, region=box, window=title)
        tried = []
        for encoder in self.encoders or h264.h264_encoders(self.ffmpeg):
            raw.unlink(missing_ok=True)
            process = self.spawn(record_argv(self.ffmpeg, capture, encoder, minutes * 60, raw))
            started = self.clock()
            self.wait(SETTLE)
            if process.poll() is None or (process.poll() == 0 and raw.is_file() and raw.stat().st_size > 0):
                request = {"area": area, "region": box, "window": title, "fps": fps, "mouse": mouse, "max_minutes": minutes,
                           "name": _name(name)}
                self.current = Recording(folder, raw, process, started, minutes * 60.0, encoder, request)
                return {"recording": True, "folder": str(folder), "encoder": encoder, **request,
                        "note": "record_screen mark (label) đánh dấu từng bước; record_screen stop để dừng"}
            tried.append(encoder)
        raise DocuError(f"Không ghi được màn hình (đã thử {', '.join(tried) or 'không có bộ mã hóa nào'})"
                        + (f": cửa sổ “{title[:80]}” có đang hiện không?" if title else ""))

    def mark(self, label: Any) -> dict[str, Any]:
        if self.current is None or not self._alive():
            raise DocuError("Chưa ghi màn hình: gọi record_screen start trước")
        text = " ".join(str(label or "").split())[:LABEL_CHARS]
        if not text:
            raise DocuError("label: tên bước, vd. Mở Cài đặt")
        if len(self.current.marks) >= MARKS_MAX:
            raise DocuError(f"Tối đa {MARKS_MAX} bước một bản ghi")
        at = round(self.clock() - self.current.started, 3)
        self.current.marks.append({"at": at, "label": text})
        return {"step": len(self.current.marks), "at": at, "label": text}

    def status(self) -> dict[str, Any]:
        if self.current is None:
            return {"recording": False, **({"last": self.last} if self.last else {})}
        elapsed = round(self.clock() - self.current.started, 1)
        return {"recording": self._alive(), "folder": str(self.current.folder), "seconds": elapsed,
                "limit_seconds": self.current.limit, "steps": list(self.current.marks), "encoder": self.current.encoder,
                **self.current.request}

    def stop(self) -> dict[str, Any]:
        if self.current is None:
            raise DocuError("Không có bản ghi màn hình nào đang chạy")
        process = self.current.process
        if process.poll() is None:
            self.current.ended = self.clock()
            try:
                # FFmpeg's own quit key: it closes the file properly.
                process.stdin.write(b"q")
                process.stdin.flush()
            except (OSError, ValueError, AttributeError):
                pass
            deadline = self.clock() + STOP_WAIT
            while process.poll() is None and self.clock() < deadline:
                self.wait(0.2)
            if process.poll() is None:
                process.terminate()
        return self._finish()

    def _finish(self) -> dict[str, Any]:
        recording, self.current = self.current, None
        assert recording is not None
        elapsed = (recording.ended if recording.ended is not None else self.clock()) - recording.started
        raw = recording.raw
        if not raw.is_file() or raw.stat().st_size == 0:
            raise DocuError("Bản ghi màn hình rỗng: FFmpeg không ghi được khung hình nào")
        video = recording.folder / VIDEO
        if self.run(copy_argv(self.ffmpeg, raw, video)) == 0 and video.is_file() and video.stat().st_size > 0:
            raw.unlink(missing_ok=True)
        else:
            video.unlink(missing_ok=True)
            video = raw
        seconds = self.duration(video) or min(elapsed, recording.limit)
        # FFmpeg's first frame comes a moment after the clock started: marks move back by that delay.
        delay = max(0.0, min(elapsed, recording.limit) - seconds)
        marks = [{"at": round(min(seconds, max(0.0, mark["at"] - delay)), 3), "label": mark["label"]} for mark in recording.marks]
        result: dict[str, Any] = {"video": str(video), "seconds": round(seconds, 3), "steps": marks, "encoder": recording.encoder}
        if marks:
            steps = recording.folder / STEPS
            steps.write_text(steps_srt(marks, seconds), encoding="utf-8")
            result["subtitles"] = str(steps)
        info = {"schema_version": 1, "kind": "screen", "title": recording.request["name"], "video": video.name,
                "seconds": round(seconds, 3), "steps": marks, **{key: recording.request[key] for key in ("area", "fps", "mouse")}}
        write_json(recording.folder / INFO, info)
        result["source"] = {"video": str(video), "kind": "screen", "title": recording.request["name"],
                            **({"subtitles": result["subtitles"]} if marks else {})}
        result["note"] = ("Truyền source vào create_project / add_sources: nguồn screen không nhận dạng lời, không bị cắt hay che, "
                          "và cảnh nào trích một bước sẽ chiếu đúng đoạn đó theo thứ tự")
        self.last = {key: result[key] for key in ("video", "seconds", "steps")}
        return result


def default_folder() -> Path:
    return Path(os.environ.get("USERPROFILE") or Path.home()) / "Videos" / "DubFlow Recordings"
