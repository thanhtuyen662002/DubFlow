"""Contact sheets for review: frames side by side, flagged boxes drawn in red, a caption under each (ADR-0062).

The bundled runtime has no imaging library, so frames come from FFmpeg as raw RGB, the boxes are drawn with numpy
and the captions are rendered by FFmpeg's own ``subtitles`` filter (libass) while the sheet is encoded as JPEG. The
subtitle file is passed by its bare name with FFmpeg run in its folder: a filter argument holding a drive letter
(``C:``) breaks FFmpeg's filter parsing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import subprocess
import sys
from typing import Any, Callable, Sequence

TILE_W, TILE_H, CAPTION = 640, 360, 30
COLS, ROWS = 3, 4
# Frames grabbed at once (#1295): each is its own FFmpeg seek, mostly waiting on decoding from the keyframe before.
GRABS = 4
RED = (230, 30, 30)


@dataclass(frozen=True)
class Item:
    time: float
    caption: str
    # Boxes [x0, y0, x1, y1] as fractions of the frame.
    boxes: Sequence[Sequence[float]] = field(default_factory=tuple)
    # Crop window [x0, y0, x1, y1] (fractions) drawn in yellow, e.g. a clean window on its source frame.
    window: Sequence[float] | None = None


def _flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def grab(ffmpeg: Path, video: Path, time: float, width: int = TILE_W, height: int = TILE_H) -> Any:
    """One frame scaled to width x height (RGB array), black when it cannot be read."""
    import numpy as np

    done = subprocess.run([str(ffmpeg), "-nostdin", "-v", "error", "-ss", f"{max(0.0, time):.3f}", "-i", str(video), "-frames:v", "1",
                           "-vf", f"scale={width}:{height}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                          capture_output=True, timeout=120, creationflags=_flags())
    if len(done.stdout) < width * height * 3:
        return np.zeros((height, width, 3), np.uint8)
    return np.frombuffer(done.stdout[:width * height * 3], np.uint8).reshape(height, width, 3).copy()


def draw_box(image: Any, box: Sequence[float], color: Sequence[int] = RED, thickness: int = 3) -> None:
    height, width = image.shape[:2]
    x0, y0 = max(0, int(box[0] * width)), max(0, int(box[1] * height))
    x1, y1 = min(width - 1, int(box[2] * width)), min(height - 1, int(box[3] * height))
    if x1 <= x0 or y1 <= y0:
        return
    image[y0:y0 + thickness, x0:x1 + 1] = color
    image[max(y0, y1 - thickness + 1):y1 + 1, x0:x1 + 1] = color
    image[y0:y1 + 1, x0:x0 + thickness] = color
    image[y0:y1 + 1, max(x0, x1 - thickness + 1):x1 + 1] = color


def _ass_text(text: str) -> str:
    return text.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")


def _ass(captions: Sequence[tuple[int, int, str]], width: int, height: int) -> str:
    head = ("[Script Info]\nScriptType: v4.00+\n"
            f"PlayResX: {width}\nPlayResY: {height}\nWrapStyle: 2\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, "
            "Shadow, Alignment, MarginL, MarginR, MarginV\n"
            "Style: Cap,Segoe UI,20,&H00000000,&H00FFFFFF,&H00FFFFFF,0,0,1,0,0,7,0,0,0\n\n[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    rows = [f"Dialogue: 0,0:00:00.00,0:00:05.00,Cap,,0,0,0,,{{\\pos({x},{y})}}{_ass_text(text)[:90]}\n" for x, y, text in captions]
    return head + "".join(rows)


def build(ffmpeg: Path, video: Path, items: Sequence[Item], folder: Path, stem: str, *, cols: int = COLS,
          rows: int = ROWS, tile: tuple[int, int] = (TILE_W, TILE_H),
          frames: Callable[[Path, Path, Sequence[float], tuple[int, int]], dict[float, Any]] | None = None) -> list[str]:
    """Sheets ``<stem>_01.jpg``… of ``items`` in ``folder``, each frame ``tile`` (width, height); returns their paths.
    ``frames(ffmpeg, video, times, tile)`` reads a page's frames together (what it leaves out is grabbed on its own);
    without it they are grabbed ``GRABS`` at a time."""
    from concurrent.futures import ThreadPoolExecutor

    import numpy as np

    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob(f"{stem}_*.jpg"):
        old.unlink(missing_ok=True)
    per = cols * rows
    made = []
    for number, first in enumerate(range(0, len(items), per), 1):
        group = list(items[first:first + per])
        lines = (len(group) + cols - 1) // cols
        tile_w, tile_h = tile
        width, height = cols * tile_w, lines * (tile_h + CAPTION)
        page = np.full((height, width, 3), 255, np.uint8)
        captions = []
        with ThreadPoolExecutor(max_workers=max(1, min(GRABS, len(group)))) as pool:
            ready = frames(ffmpeg, video, [item.time for item in group], tile) if frames is not None else {}
            grabbed = list(pool.map(lambda item: ready[item.time].copy() if item.time in ready
                                    else grab(ffmpeg, video, item.time, tile_w, tile_h), group))
        for i, (item, frame) in enumerate(zip(group, grabbed)):
            if item.window:
                draw_box(frame, item.window, (250, 210, 0), 3)
            for box in item.boxes:
                draw_box(frame, box)
            x, y = (i % cols) * tile_w, (i // cols) * (tile_h + CAPTION)
            page[y:y + tile_h, x:x + tile_w] = frame
            captions.append((x + 6, y + tile_h + 4, item.caption))
        ass = folder / f"{stem}_{number:02d}.ass"
        ass.write_text(_ass(captions, width, height), encoding="utf-8")
        out = folder / f"{stem}_{number:02d}.jpg"
        done = subprocess.run([str(ffmpeg), "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s",
                               f"{width}x{height}", "-i", "-", "-vf", f"subtitles={ass.name}", "-frames:v", "1", "-q:v", "3",
                               out.name], input=page.tobytes(), cwd=folder, capture_output=True, timeout=300,
                              creationflags=_flags())
        ass.unlink(missing_ok=True)
        if done.returncode == 0 and out.is_file():
            made.append(str(out))
    return made
