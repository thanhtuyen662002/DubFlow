"""Still images as documentary sources (ADR-0071).

An archive photo joins the pool like a video. At intake it gets a short still clip (``CLIP_SECONDS`` of the picture
filling 1920x1080), so the shot, text, look and face scans, the matcher and the cut editor all treat it like any
other source. The film never shows that clip: a still slice is drawn from the original picture with Ken Burns
motion (``motion.still_graph``).

A still says nothing, so no speech is recognised. Its description, when given (an archive's caption, or one the
MCP client writes), becomes its one source line, so the script can cite the photo and its facts. Without one it is
speechless B-roll.
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
from typing import Any, Callable, Sequence

from engine.dubflow.media import encoders as h264
from .project import IMAGE_SUFFIXES, DocuError, replace, work_dir, write_json

SUFFIXES = IMAGE_SUFFIXES
CLIP_SECONDS = 8.0
FPS = 30
# Smaller than this on its short side is a thumbnail, not a picture for a 1080p film.
MIN_SIDE = 240
# Larger than this (a scanned map, a gigapixel panorama) is refused: decoding it would take gigabytes.
MAX_PIXELS = 150_000_000
# Narrower than this, a picture shown full frame is visibly soft; it is used, with a note.
SOFT_WIDTH = 1280
DESCRIPTION_CHARS = 400
INFO = "still.json"
CLIP = "still.mp4"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def is_still(path: Path) -> bool:
    return path.suffix.casefold() in SUFFIXES


def probe(ffprobe: Path, image: Path) -> tuple[int, int]:
    """The picture's width and height as FFmpeg shows it (an EXIF-rotated photo comes out turned)."""
    result = subprocess.run([str(ffprobe), "-v", "error", "-select_streams", "v:0", "-show_entries",
                             "stream=width,height:stream_side_data=rotation:stream_tags=rotate", "-of", "json", str(image)],
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=60, creationflags=_NO_WINDOW)
    try:
        stream = json.loads(result.stdout)["streams"][0]
        width, height = int(stream["width"]), int(stream["height"])
        rotation = stream.get("tags", {}).get("rotate") or next(
            (item.get("rotation") for item in stream.get("side_data_list", []) if "rotation" in item), 0)
        if abs(int(float(rotation))) % 180 == 90:
            width, height = height, width
        if result.returncode or width <= 0 or height <= 0:
            raise ValueError("probe failed")
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise DocuError(f"Không đọc được ảnh {image.name} (JPG, PNG, WEBP, BMP hoặc TIFF)") from error
    return width, height


def checked_size(width: int, height: int, name: str) -> list[str]:
    """Refuses a thumbnail or a picture too large to decode; returns notes for a soft one."""
    if min(width, height) < MIN_SIDE:
        raise DocuError(f"Ảnh {name} quá nhỏ ({width}×{height}); cần cạnh ngắn ít nhất {MIN_SIDE} px")
    if width * height > MAX_PIXELS:
        raise DocuError(f"Ảnh {name} quá lớn ({width}×{height}); tối đa {MAX_PIXELS // 1_000_000} megapixel")
    if width < SOFT_WIDTH:
        return [f"Ảnh {name} chỉ rộng {width} px: sẽ hơi mờ khi lấp khung 1080p"]
    return []


def clip_argv(ffmpeg: Path, image: Path, encoder: str, output: Path) -> list[str]:
    """The still clip: the picture filling 1920x1080 (cropped to 16:9 round its middle) for ``CLIP_SECONDS``."""
    return [str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error", "-y", "-loop", "1", "-framerate", str(FPS),
            "-t", f"{CLIP_SECONDS:g}", "-i", str(image),
            "-vf", "scale=1920:1080:force_original_aspect_ratio=increase:flags=lanczos:out_color_matrix=bt709:out_range=tv,"
                   "crop=1920:1080,format=yuv420p,setsar=1",
            "-an", *h264.film_args(encoder), "-r", str(FPS), "-movflags", "+faststart", "-f", "mp4", str(output)]


def _run(argv: list[str]) -> int:
    return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=600, creationflags=_NO_WINDOW).returncode


def _identity(image: Path) -> list[Any]:
    stat = image.stat()
    return [str(image), stat.st_size, stat.st_mtime_ns]


def caption(description: str) -> str:
    """A still's one source line: its description, cut to ``DESCRIPTION_CHARS`` on a word."""
    text = " ".join(str(description or "").split())
    if len(text) > DESCRIPTION_CHARS:
        text = text[:DESCRIPTION_CHARS].rsplit(" ", 1)[0] + "…"
    return text


def _srt(text: str) -> str:
    end = int(CLIP_SECONDS * 1000)
    return f"1\n00:00:00,000 --> 00:00:{end // 1000:02d},{end % 1000:03d}\n{text}\n"


def prepare(run: Path, source_id: str, image: Path, *, ffmpeg: Path, ffprobe: Path, description: str = "",
            subtitles: Path | None = None, encoders: Sequence[str] | None = None,
            runner: Callable[[list[str]], int] = _run) -> dict[str, Any]:
    """The still clip, the transcript and ``still.json`` of one still source in ``.dubflow-work/sources/<id>``.

    Returns ``video`` (the clip), ``transcript``, ``width``, ``height`` and ``notes``. A clip made from the same file
    is kept."""
    if not image.is_absolute() or not is_still(image) or not image.is_file():
        raise DocuError(f"Ảnh {image.name}: cần đường dẫn đầy đủ tới một ảnh JPG, PNG, WEBP, BMP hoặc TIFF có thật")
    width, height = probe(ffprobe, image)
    notes = checked_size(width, height, image.name)
    folder = work_dir(run) / "sources" / source_id
    folder.mkdir(parents=True, exist_ok=True)
    clip = folder / CLIP
    identity = _identity(image)
    saved = info(run, source_id)
    if not (clip.is_file() and saved and saved.get("identity") == identity):
        partial = folder / f"{CLIP}.partial.mp4"
        for encoder in encoders or h264.h264_encoders(ffmpeg):
            partial.unlink(missing_ok=True)
            if runner(clip_argv(ffmpeg, image, encoder, partial)) == 0 and partial.is_file() and partial.stat().st_size > 0:
                replace(partial, clip)
                break
        else:
            partial.unlink(missing_ok=True)
            raise DocuError(f"Không tạo được đoạn hình từ ảnh {image.name}")
    if subtitles is not None:
        transcript = subtitles
    else:
        text = caption(description)
        if text:
            transcript = folder / "caption.srt"
            transcript.write_text(_srt(text), encoding="utf-8")
        else:
            # No speech recognised on a picture: a speechless source, as a music-only video's (``context.read_lines``).
            transcript = folder / "transcript.json"
            write_json(transcript, {"schema_version": 1, "source": "still", "language": "", "identity": {"image": identity},
                                    "speech": False, "cues": []})
    write_json(folder / INFO, {"schema_version": 1, "image": str(image), "identity": identity, "size": [width, height],
                               "clip": str(clip), "clip_seconds": CLIP_SECONDS})
    return {"video": clip, "transcript": transcript, "width": width, "height": height, "notes": notes}


def info(run: Path, source_id: str) -> dict[str, Any] | None:
    """What ``prepare`` recorded for a still source (``still.json``), or nothing."""
    try:
        value = json.loads((work_dir(run) / "sources" / source_id / INFO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    size = value.get("size") if isinstance(value, dict) else None
    if not (isinstance(size, list) and len(size) == 2 and all(type(side) is int and side > 0 for side in size)):
        return None
    return value
