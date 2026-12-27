"""The rough cut: the visual plan and the narration as ``documentary.mp4`` (ADR-0049, phase 2b).

Every slice becomes its own short H.264 file (1920×1080, 30 fps, no sound),
frame-exact against the timeline and kept with a receipt so a cancelled or
repeated render only redoes what changed. The files are joined without
re-encoding and muxed with the narration, so the slice encode is the film's
only lossy video step: it runs at YouTube-upload quality (High profile, about
20 Mb/s, ``encoders.film_args``) on the best encoder that works here (#1075).
"""
from __future__ import annotations

import concurrent.futures as cf
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import threading
import traceback
from typing import Any, Callable, NamedTuple, Sequence

from engine.dubflow import resources
from engine.dubflow.media import encoders as h264
from engine.dubflow.media import hwdecode
from engine.dubflow.product.job import Cancelled, ProductError, run_ffmpeg
from . import (archives, audiolib, automix, clean, cta, graphics, infographic, mapgen, motion, overlays, routemap,
               safezone, soundscape, stills)
from . import labels as label_rule
from .narration import _Status
from .project import DocuError, Spec, replace, script_path, work_dir, write_json
from .script import CHAPTERS, load_draft

WIDTH, HEIGHT, FPS = 1920, 1080, 30
# v9 (#1075): slices encoded at the film's quality; the 8 Mb/s slices of earlier renders are made again.
RECIPE = "docu-roughcut-v9"
# The bundled LGPL FFmpeg has no `eq`: a gentle S-curve for contrast and +8 % saturation, the same on every source.
LOOK = "curves=all='0/0 0.25/0.235 0.75/0.77 1/1',huesaturation=saturation=0.08"
KEN_BURNS_SHOT = 6.0
KEN_BURNS_ZOOM = 0.04
# Footage shown earlier in the film ("reused" in the plan): a tighter, off-centre crop and the push reversed into a
# slow pull-out, 1.10x down to 1.04x of the planned framing, so the repeat does not read as the same shot. Never a
# mirror: signs and text in the picture would read backwards.
REUSED_PULL = (1.10, 1.04)
REUSED_STILL = 1.09
# Tier-3: a slice held this long gets the slow push too, whatever its shot's length.
KEN_BURNS_SLICE = 4.5
# Sources narrower than this are fitted over a blurred fill instead of cropped to 16:9.
WIDE = 1.5
# Resizing the framed picture (#980): lanczos keeps more detail than FFmpeg's default bicubic. A crop with fewer
# pixels than the film (overscan or a caption zoom on 1080p footage) also gets a light luma-only unsharp, which brings
# back the edge contrast the upscale softens without sharpening chroma noise; a crop of 4K footage is not sharpened.
SCALE_FLAGS = "flags=lanczos"
UPSCALE_SHARPEN = "unsharp=5:5:0.5:5:5:0.0"
# A scale factor above this counts as an upscale (rounding of even crop sizes stays below it).
UPSCALE = 1.005
END_CARD = 6.0
# Colour matrix: the film is BT.709. A source tagged BT.601 (SD and archival footage: smpte170m, bt470bg) used to keep
# its own matrix and tags, so the film changed matrix at its slices; players and YouTube read one matrix for the whole
# film and showed those shots colour-shifted (Tập 3 at 4:26 and 7:23, 12 cuts of Tập 4). Its slices are converted to
# BT.709 first and tagged so, in the frames and by the encoder. Untagged footage is left as it is: read as BT.709, as
# players read HD video.
BT601 = frozenset({"smpte170m", "bt470bg"})
SET_BT709 = graphics.SET_BT709
TO_BT709 = f"scale=in_color_matrix=bt601:out_color_matrix=bt709,{SET_BT709}"
BT709_TAGS = graphics.BT709_TAGS
VIDEO = "documentary.mp4"
CHAPTER_TITLES = {"HOOK": "The Hook", "PROBLEM": "The Problem", "ENGINEERING_SOLUTION": "The Engineering",
                  "CRITICAL_EVALUATION": "The Verdict"}
# A German film's chapter names and credit headings (#1184).
CHAPTER_TITLES_DE = {"HOOK": "Der Auftakt", "PROBLEM": "Das Problem", "ENGINEERING_SOLUTION": "Die Technik",
                     "CRITICAL_EVALUATION": "Die Bilanz"}


def chapter_titles(language: str = "en") -> dict[str, str]:
    return CHAPTER_TITLES_DE if language == "de" else CHAPTER_TITLES


class Display(NamedTuple):
    """A source's picture as FFmpeg's filters see it, and its colour matrix: "bt601" or "bt709"."""
    width: int
    height: int
    matrix: str = "bt709"


# (width, height) or a Display: a probe that gives no matrix reads the source as BT.709.
Probe = Callable[[Path], tuple[int, int] | Display]


@dataclass(frozen=True)
class Piece:
    index: int
    source_id: str
    start: float
    frames: int
    long_shot: bool


def probe_display(ffprobe: Path, video: Path) -> Display:
    """The picture's size as FFmpeg's filters see it (phone videos tagged as rotated come out turned) and its colour
    matrix: "bt601" when the stream is tagged smpte170m or bt470bg, else "bt709"."""
    result = subprocess.run([str(ffprobe), "-v", "error", "-select_streams", "v:0", "-show_entries",
                             "stream=width,height,color_space:stream_side_data=rotation:stream_tags=rotate", "-of", "json", str(video)],
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        stream = json.loads(result.stdout)["streams"][0]
        width, height = int(stream["width"]), int(stream["height"])
        rotation = stream.get("tags", {}).get("rotate") or next(
            (item.get("rotation") for item in stream.get("side_data_list", []) if "rotation" in item), 0)
        if abs(int(float(rotation))) % 180 == 90:
            width, height = height, width
        if result.returncode or width <= 0 or height <= 0:
            raise ValueError("probe failed")
        return Display(width, height, "bt601" if stream.get("color_space") in BT601 else "bt709")
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise DocuError(f"Không đọc được kích thước video {video.name}") from error


def seek_time(start: float, at: float) -> float:
    """Where to seek a slice's source so its frames sit on the film's frame grid (ADR-0062).

    The slice's first frame is shown at film frame round(at x FPS), not at ``at``: the source time that belongs
    there is ``start`` moved by the same rounding. FFmpeg then keeps the first frame at or after the seek, so the seek
    is half a frame early, which picks the source frame nearest that time. Two slices that continue each other in a
    source (or two cuts of one butt-joined reel) then show every frame once: a seek left on the raw ``start`` showed
    one frame twice, or skipped one, at joints whose times fell between frames.
    """
    return max(0.0, float(start) + (round(float(at) * FPS) / FPS - float(at)) - 0.5 / FPS)


def render_framings(run_dir: Path, spec: Spec, plan: dict[str, Any]) -> dict[str, Any]:
    """Each planned source's framing. A source a footage slice shows that the plan does not list (added after the
    plan, #1229) gets its entry first, kept in the plan; one that cannot be built yet (no scan) is framed as before:
    its slice's own crop, else the whole frame."""
    from .visual import PLAN, ensure_sources
    known = {source.id for source in spec.sources}
    shown = [piece.get("source_id") for scene in plan.get("scenes", []) for piece in scene.get("slices", [])
             if isinstance(piece, dict) and not piece.get("kind")]
    added = []
    for source_id in dict.fromkeys(item for item in shown if isinstance(item, str) and item in known):
        try:
            added += ensure_sources(run_dir, plan, [source_id], spec)
        except DocuError:
            continue
    if added:
        write_json(run_dir / PLAN, plan)
    return {source["id"]: source["framing"] for source in plan["sources"]}


def frame_counts(starts: Sequence[float], total: float) -> list[int]:
    """Frames per slice from rounded boundaries, so the sum is exactly the film's frames."""
    bounds = [round(start * FPS) for start in starts] + [round(total * FPS)]
    return [max(1, bounds[i + 1] - bounds[i]) for i in range(len(starts))]


def _even(value: float) -> int:
    return max(2, int(round(value / 2)) * 2)


def _alt_crop(x: int, y: int, crop_w: int, crop_h: int, zoom: float, side: int) -> tuple[int, int, int, int]:
    """A crop ``zoom`` times tighter inside the planned one: nudged up (away from a caption band) and to one side.

    It stays inside the planned crop, so what the safe framing left out (captions, a cut-off logo) stays out.
    """
    inner_w, inner_h = _even(crop_w / zoom), _even(crop_h / zoom)
    spare_w, spare_h = crop_w - inner_w, crop_h - inner_h
    return x + int(round(spare_w * (0.5 + 0.3 * side))), y + int(round(spare_h * 0.25)), inner_w, inner_h


def _visible_box(framed: "safezone.Framing", logo: Sequence[float]) -> tuple[tuple[float, float, float, float], tuple[float, float]]:
    """The logo box cut to what shows ([x, y, w, h] frame fractions) with sides on the picture's edge pushed to the
    frame's edge, and the (width, height) of the visible part alone."""
    left, top, right, bottom = safezone.window(framed)
    x, y, w, h = (float(part) for part in logo)
    a, b = max(left, x), max(top, y)
    c, d = min(right, x + w), min(bottom, y + h)
    seen = (max(0.0, c - a), max(0.0, d - b))
    edge = 1e-4
    a = 0.0 if a <= left + edge else a
    b = 0.0 if b <= top + edge else b
    c = 1.0 if c >= right - edge else c
    d = 1.0 if d >= bottom - edge else d
    return (a, b, max(0.0, c - a), max(0.0, d - b)), seen


def video_filter(width: int, height: int, framing: dict[str, Any], *, frames: int, ken_burns: bool,
                 zoom_push: float = KEN_BURNS_ZOOM, labels: str | None = None, reused: int = 0, matrix: str = "bt709",
                 moved: dict[str, Any] | None = None) -> str:
    """One slice's picture: cover the caption band if framing cannot clear it, frame, fill 1080p, look, motion, bars.

    ``reused``: 0 for fresh footage; 1 or -1 for a repeat, framed with ``_alt_crop`` to that side. ``matrix``: the
    source's colour matrix; a "bt601" source is converted to BT.709 before anything else (``TO_BT709``). ``moved``: the
    slice's own motion (ADR-0071, MCP ``set_slice_motion``) instead of the planned push.
    """
    steps: list[str] = []
    graph: list[str] = []
    band = framing.get("band")
    label = "0:v"
    if matrix == "bt601":
        graph.append(f"[0:v]{TO_BT709}[bt709]")
        label = "bt709"
    # Another channel's logo or watermark: blurred where it sits (the bundled LGPL FFmpeg has no delogo). The blur
    # grows with the box, so bold white text like "太空记" cannot be read through it, and it fades out over a margin
    # round the box instead of ending on a hard edge (#556).
    framed = safezone.Framing(float(framing.get("zoom", 1.0)), float(framing.get("shift", 0.0)), float(framing.get("letterbox") or 0.0),
                              bool(framing.get("clear", True)), float(framing.get("shift_x") or 0.0))
    for number, logo in enumerate(framing.get("logos") or ()):
        if safezone.logo_on_screen(framed, logo) == (0.0, 0.0):
            # Cropped out of the picture by the framing (Tier-3): nothing to blur.
            continue
        # Only the part that shows is blurred (Tier-3): a box the framing half crops away leaves a thin strip, not a
        # blot the size of the whole box; where it meets the picture's edge it runs on to the frame's edge, so the
        # fade never starts inside the picture.
        box, short = _visible_box(framed, logo)
        x, y = _even(box[0] * width) - 2 if box[0] else 0, _even(box[1] * height) - 2 if box[1] else 0
        x, y = max(0, x), max(0, y)
        w, h = min(width - x, _even(box[2] * width)), min(height - y, _even(box[3] * height))
        short_px = min(min(width - x, _even(short[0] * width)), min(height - y, _even(short[1] * height)))
        if w < 4 or h < 4 or short_px < 3:
            continue
        margin = _even(max(8.0, safezone.LOGO_FEATHER * short_px))
        left, top = max(0, x - margin), max(0, y - margin)
        right, bottom = min(width, x + w + margin), min(height, y + h + margin)
        outer_w, outer_h = right - left, bottom - top
        # Fully opaque over the whole box (its edge is three mask sigmas inside the drawn area, so thin logo graphics
        # at the box edge such as the 太空记 triangle apex stay hidden), then a slow fade over the margin; along the
        # frame's own edges it stays opaque to the border (#565).
        reach = margin // 2
        inner_x, inner_y = max(0, (x - left) - reach), max(0, (y - top) - reach)
        inner_r = outer_w - max(0, (right - x - w) - reach)
        inner_b = outer_h - max(0, (bottom - y - h) - reach)
        sigma = max(safezone.LOGO_SIGMA_MIN, int(round(short_px * safezone.LOGO_SIGMA)))
        graph.append(f"[{label}]split=2[logo{number}base][logo{number}cut];[logo{number}cut]crop={outer_w}:{outer_h}:{left}:{top},"
                     f"gblur=sigma={sigma}:steps=3,format=yuva420p[logo{number}soft];"
                     f"color=c=black:s={outer_w}x{outer_h},drawbox=x={inner_x}:y={inner_y}:w={inner_r - inner_x}:h={inner_b - inner_y}"
                     f":color=white:t=fill,gblur=sigma={max(2, margin // 6)}:steps=3,format=gray[logo{number}mask];"
                     f"[logo{number}soft][logo{number}mask]alphamerge[logo{number}blur];"
                     f"[logo{number}base][logo{number}blur]overlay={left}:{top}:shortest=1[logo{number}]")
        label = f"logo{number}"
    if band and not framing.get("clear", True):
        # What framing cannot clear: blurred and darkened in place, its top edge feathered into the picture (#548).
        box = safezone.cover_box(safezone.Band(float(band["top"]), float(band["bottom"]), float(band.get("share", 1.0))), height)
        if box:
            top, feather, strip = box
            graph.append(f"[{label}]split=2[base][band];[band]crop=iw:{strip}:0:{top},"
                         f"gblur=sigma={safezone.COVER_SIGMA}:steps={safezone.COVER_STEPS},"
                         f"curves=all='0/0 1/{1 - safezone.COVER_DARKEN:g}',format=yuva420p[soft];"
                         f"gradients=s={width}x{strip}:c0=black:c1=white:x0=0:y0=0:x1=0:y1={feather}:d=0.1:r=10,format=gray[mask];"
                         f"[soft][mask]alphamerge[strip];[base][strip]overlay=0:{top}[covered]")
            label = "covered"
    zoom, shift = float(framing.get("zoom", 1.0)), float(framing.get("shift", 0.0))
    crop_w, crop_h = _even(width / zoom), _even(height / zoom)
    x = max(0, min(width - crop_w, int(round((width - crop_w) / 2 + float(framing.get("shift_x") or 0.0) * width))))
    y = max(0, min(height - crop_h, int(round((height - crop_h) / 2 - shift * height))))
    pull = 0.0
    if reused and moved is None:
        # With motion (a long enough shot and Ken Burns on): the extra crop is the pull-out's end point and zoompan
        # supplies the rest; without, a still crop.
        start_zoom, end_zoom = REUSED_PULL
        pull = start_zoom / end_zoom - 1 if ken_burns and zoom_push > 0 else 0.0
        x, y, crop_w, crop_h = _alt_crop(x, y, crop_w, crop_h, end_zoom if pull else REUSED_STILL, reused)
    steps.append(f"crop={crop_w}:{crop_h}:{x}:{y}")
    if crop_w / crop_h >= WIDE:
        # Filling the frame scales by the larger factor.
        sharpen = f",{UPSCALE_SHARPEN}" if max(WIDTH / crop_w, HEIGHT / crop_h) > UPSCALE else ""
        steps.append(f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase:{SCALE_FLAGS},crop={WIDTH}:{HEIGHT}{sharpen},setsar=1")
        picture = ",".join(steps)
        graph.append(f"[{label}]{picture}[framed]")
    else:
        # Fitting a narrow picture scales by the smaller factor; its blurred fill needs no detail.
        sharpen = f",{UPSCALE_SHARPEN}" if min(WIDTH / crop_w, HEIGHT / crop_h) > UPSCALE else ""
        graph.append(f"[{label}]{','.join(steps)},split=2[back][front];"
                     f"[back]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},gblur=sigma=24,setsar=1[fill];"
                     f"[front]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease:{SCALE_FLAGS}{sharpen},setsar=1[fit];"
                     f"[fill][fit]overlay=(W-w)/2:(H-h)/2[framed]")
    after = [LOOK]
    # zoompan (d=1) turns each input frame into one output frame: it gets the film's rate first, or 25 fps footage plays
    # 1.2x fast and runs on into the next shot.
    if moved is not None:
        if motion.moves(moved):
            after.append(motion.video_step(moved, frames))
    elif pull:
        # The reverse of the first appearance's push: start tight, ease back out.
        after.append(f"fps={FPS},scale={WIDTH * 2}:{HEIGHT * 2},zoompan=z='{1 + pull:.4f}-{pull:.4f}*on/{max(1, frames - 1)}':d=1"
                     f":x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':s={WIDTH}x{HEIGHT}:fps={FPS}")
    elif ken_burns and zoom_push > 0:
        # Upscaled first, so the slow push does not step from pixel to pixel.
        after.append(f"fps={FPS},scale={WIDTH * 2}:{HEIGHT * 2},zoompan=z='1+{zoom_push:g}*on/{max(1, frames - 1)}':d=1"
                     f":x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':s={WIDTH}x{HEIGHT}:fps={FPS}")
    bar = _even(float(framing.get("letterbox") or 0.0) * HEIGHT) if framing.get("letterbox") else 0
    if bar:
        after.append(f"drawbox=x=0:y=0:w=iw:h={bar}:color=black:t=fill,drawbox=x=0:y=ih-{bar}:w=iw:h={bar}:color=black:t=fill")
    if labels:
        # English labels over foreign text in the picture (MCP apply_smart_label_overlay), drawn last.
        after.append(f"subtitles={labels}")
    after.append(f"fps={FPS},format=yuv420p,setsar=1")
    graph.append(f"[framed]{','.join(after)}[video]")
    return ";".join(graph)


def clean_filter(width: int, height: int, crop: Sequence[float], *, frames: int, ken_burns: bool,
                 zoom_push: float = KEN_BURNS_ZOOM, labels: str | None = None, matrix: str = "bt709",
                 moved: dict[str, Any] | None = None) -> str:
    """One slice in the clean framing (ADR-0062): its own crop window of the source filling 1080p, never a cover,
    a blur or a bar. ``crop`` is ``[x, y, size]`` of the source's 16:9 frame (``clean.crop_pixels``); a "bt601"
    ``matrix`` is converted to BT.709 first (``TO_BT709``)."""
    crop_w, crop_h, x, y = clean.crop_pixels(width, height, crop)
    sharpen = f",{UPSCALE_SHARPEN}" if max(WIDTH / crop_w, HEIGHT / crop_h) > UPSCALE else ""
    steps = [TO_BT709] if matrix == "bt601" else []
    steps += [f"crop={crop_w}:{crop_h}:{x}:{y}",
              f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase:{SCALE_FLAGS},crop={WIDTH}:{HEIGHT}{sharpen},setsar=1",
              LOOK]
    if moved is not None:
        if motion.moves(moved):
            steps.append(motion.video_step(moved, frames))
    elif ken_burns and zoom_push > 0:
        steps.append(f"fps={FPS},scale={WIDTH * 2}:{HEIGHT * 2},zoompan=z='1+{zoom_push:g}*on/{max(1, frames - 1)}':d=1"
                     f":x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':s={WIDTH}x{HEIGHT}:fps={FPS}")
    if labels:
        steps.append(f"subtitles={labels}")
    steps.append(f"fps={FPS},format=yuv420p,setsar=1")
    return f"[0:v]{','.join(steps)}[video]"


# A screen recording's frame round the fitted picture (#1201): a dark slate, not black, so the screen's own edge shows.
SCREEN_PAD = "0x14161A"


def screen_filter(width: int, height: int, *, frames: int, labels: str | None = None, bar: int = 0, matrix: str = "bt709",
                  moved: dict[str, Any] | None = None) -> str:
    """One slice of a screen recording (#1201): the whole screen fitted into the frame between any letterbox bars,
    never cropped, covered or graded; its own motion (a focus zoom) when it has one."""
    steps = [TO_BT709] if matrix == "bt601" else []
    steps += [f"scale={WIDTH}:{HEIGHT - 2 * bar}:force_original_aspect_ratio=decrease:{SCALE_FLAGS}",
              f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:color={SCREEN_PAD}", "setsar=1"]
    if moved is not None and motion.moves(moved):
        steps.append(motion.video_step(moved, frames))
    if bar:
        steps.append(f"drawbox=x=0:y=0:w=iw:h={bar}:color=black:t=fill,drawbox=x=0:y=ih-{bar}:w=iw:h={bar}:color=black:t=fill")
    if labels:
        steps.append(f"subtitles={labels}")
    steps.append(f"fps={FPS},format=yuv420p,setsar=1")
    return f"[0:v]{','.join(steps)}[video]"


def paced(graph: str, speed: float, frames: int) -> str:
    """A slice's graph at ``speed`` (#1201): its source sped up or slowed down, the last frame held when the source
    range runs out before the slice does. The held frames go through the rest of the graph, so labels, banners and
    a focus zoom go on over them."""
    if graph.count("[0:v]") != 1 or not graph.endswith("[video]"):
        raise ValueError("a slice graph reads [0:v] and ends in [video]")
    hold = f"tpad=stop_mode=clone:stop_duration={frames / FPS:.3f}"
    return graph.replace("[0:v]", f"[0:v]setpts=(PTS-STARTPTS)/{speed:.4f},{hold},", 1)


def still_argv(ffmpeg: Path, image: Path, frames: int, graph: str, encoder: str, output: Path) -> list[str]:
    """One still slice's encode from the original picture (ADR-0071); the graph converts it to BT.709 itself."""
    return [str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", str(image),
            "-filter_complex", graph, "-map", "[video]", "-an", "-frames:v", str(frames),
            *h264.film_args(encoder), *BT709_TAGS, *resources.ffmpeg_thread_args(), "-r", str(FPS), "-video_track_timescale", "15360",
            "-movflags", "+faststart", "-f", "mp4", str(output)]


def still_bounds(width: int, height: int, crop: Sequence[float] | None) -> tuple[float, float, float, float] | None:
    """The part of a still's picture a clean-framing crop allows (``crop`` is of its still clip, the picture's middle
    16:9 window); None for the whole picture."""
    if crop is None or [float(part) for part in crop] == [0.0, 0.0, 1.0]:
        return None
    frame_w, frame_h = motion.frame_size(width, height)
    crop_w, crop_h, x, y = clean.crop_pixels(WIDTH, HEIGHT, crop)
    scale = frame_w / WIDTH
    left, top = (width - frame_w) / 2 + x * scale, (height - frame_h) / 2 + y * scale
    return left, top, left + crop_w * scale, top + crop_h * scale


def still_graph(width: int, height: int, moved: dict[str, Any], *, frames: int, crop: Sequence[float] | None,
                labels: str | None, bar: int) -> str:
    """One still slice: the original picture moved over (``motion.still_graph``), then the look, labels and bars."""
    after = [LOOK]
    if bar:
        after.append(f"drawbox=x=0:y=0:w=iw:h={bar}:color=black:t=fill,drawbox=x=0:y=ih-{bar}:w=iw:h={bar}:color=black:t=fill")
    if labels:
        after.append(f"subtitles={labels}")
    after.append(f"fps={FPS},format=yuv420p,setsar=1")
    return motion.still_graph(width, height, moved, frames, bounds=still_bounds(width, height, crop), after=",".join(after))


def slice_argv(ffmpeg: Path, video: Path, start: float, frames: int, graph: str, encoder: str, output: Path,
               span: float | None = None) -> list[str]:
    """One slice's encode. A graph that converts to BT.709 (``TO_BT709``) has the encoder tag the stream BT.709 too.
    ``span``: the seconds of source a paced slice reads (#1201)."""
    tags = BT709_TAGS if TO_BT709 in graph else ()
    limit = ["-t", f"{span:.6f}"] if span is not None else []
    # Decoded on the GPU when that gives the CPU decoder's frames (#1289): the same picture into the same encoder. NVENC
    # keeps its own CUDA decode.
    decode = None if encoder == h264.NVENC else hwdecode.for_video(ffmpeg, video)
    if decode is not None:
        graph = graph.replace("[0:v]", f"[0:v]{decode.download()},", 1)
    # On the GPU, FFmpeg logs at info level: a decoder change part-way shows in its log (``_encode``).
    return [str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error" if decode is None else "info", "-y", *h264.decode_args(encoder),
            *hwdecode.inputs(decode), "-ss", f"{start:.6f}", *limit, "-i", str(video),
            "-filter_complex", graph, "-map", "[video]", "-an", "-frames:v", str(frames),
            *h264.film_args(encoder), *tags, *resources.ffmpeg_thread_args(), "-r", str(FPS), "-video_track_timescale", "15360",
            "-movflags", "+faststart", "-f", "mp4", str(output)]


def card_argv(ffmpeg: Path, ass: str, frames: int, encoder: str, output: Path) -> list[str]:
    """The end card: white and grey text on black. Greys are the same in BT.601 and BT.709, so only its tags change
    (BT.709, like the rest of the film, #1089)."""
    return [str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=black:s={WIDTH}x{HEIGHT}:r={FPS}",
            "-vf", f"subtitles={ass},format=yuv420p,{SET_BT709},setsar=1", "-frames:v", str(frames), "-an",
            *h264.film_args(encoder), *BT709_TAGS, *resources.ffmpeg_thread_args(), "-r", str(FPS), "-video_track_timescale", "15360",
            "-f", "mp4", str(output)]


def mux_argv(ffmpeg: Path, concat: str, narration: Path, seconds: float, output: Path, bed: Path | None = None,
             ambience: Path | None = None, mega: bool = False) -> list[str]:
    """Picture, narration and, when given, the ducked music bed and the scenes' room tone with the act hits."""
    head = [str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", concat, "-i", str(narration)]
    if bed is None and ambience is None and not mega:
        audio = ["-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-af", "apad"]
    else:
        inputs = [path for path in (bed, ambience) if path is not None]
        for path in inputs:
            head += ["-i", str(path)]
        audio = ["-filter_complex", overlays.ducked_mix(bed=bed is not None, ambience=(2 + int(bed is not None)) if ambience else None,
                                                             mega=mega),
                 "-map", "0:v:0", "-map", "[audio]", "-c:v", "copy"]
    return head + audio + ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-t", f"{seconds:.3f}",
                           "-movflags", "+faststart", "-f", "mp4", str(output)]


def auto_mux_argv(ffmpeg: Path, concat: str, narration: Path, seconds: float, output: Path, buses: Sequence[tuple[str, Path]],
                  gain_db: float = 0.0) -> list[str]:
    """Picture and the auto mix (#1026): the voice and each bus (music, ambience, transitions, UI) into the -1 dB limiter."""
    head = [str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", concat, "-i", str(narration)]
    for _name, path in buses:
        head += ["-i", str(path)]
    return head + ["-filter_complex", automix.master_filter([name for name, _ in buses], gain_db), "-map", "0:v:0", "-map", "[audio]",
                   "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-t", f"{seconds:.3f}",
                   "-movflags", "+faststart", "-f", "mp4", str(output)]


def _bus(name: str, built: tuple[list[str], list[Path]] | None, work: Path, runner: Callable, cancelled: Callable[[], bool],
         status: Any, message: str) -> Path | None:
    """One bus WAV, made again only when its recipe or one of its files changed."""
    if built is None:
        return None
    argv, files = built
    key = {"argv": argv[1:], "files": [[str(path), path.stat().st_size, path.stat().st_mtime_ns] for path in files if path.is_file()]}
    out = work / f"{name}.wav"
    if _receipt(work / f"{name}.json") != {"key": key} or not out.is_file():
        status.write(message=message)
        runner(argv, work, cancelled)
        (work / f"{name}.partial.wav").replace(out)
        write_json(work / f"{name}.json", {"key": key})
    return out


def _auto_mix(run_dir: Path, work: Path, *, ffmpeg: Path, runner: Callable, cancelled: Callable[[], bool], status: Any,
              measure: Callable[[Path], dict[str, float] | None], script: dict[str, Any], timeline: dict[str, Any],
              plan: dict[str, Any], events: Sequence[overlays.Event], options: dict[str, Any], narration: Path, seconds: float,
              output: Path) -> None:
    """Build the auto mix's buses, mux them under the picture, bring the master into range and write the report."""
    l_vo, measured_vo = automix.narration_level(measure(narration))

    def r_vocal_of(path: Path) -> float | None:
        samples = audiolib.decode_mono(ffmpeg, path, seconds=60)
        return audiolib.vocal_ratio_chunked(samples, 16_000) if samples else None
    planner = automix.Planner(run_dir, script, timeline, seconds, l_vo, measure, r_vocal_of)
    buses: list[tuple[str, Path]] = []
    parts: list[automix.Segment] = []
    spans: list[automix.MusicSpan] = []
    layers: list[dict[str, Any]] = []
    cues: list[automix.Cue] = []
    if options["music"] != "none":
        file = None
        if options["music"] == "file":
            file = Path(options["music_path"])
            if not file.is_file():
                raise DocuError(f"Không tìm thấy file nhạc nền: {file.name}")
        parts, spans = planner.music(file)
        bed = _bus("bed", automix.music_argv(ffmpeg, spans, parts, planner.gaps, seconds, work / "bed.partial.wav"), work, runner,
                   cancelled, status, "Đang tạo nhạc nền theo giọng đọc…")
        if bed is not None:
            buses.append(("music", bed))
    if options["sfx"]:
        layers = planner.ambience()
        room = _bus("ambience", automix.ambience_argv(ffmpeg, layers, l_vo, seconds, work / "ambience.partial.wav"), work, runner,
                    cancelled, status, "Đang tạo âm thanh môi trường…")
        cues = planner.cues(plan, events)
        hits = _bus("hits", automix.cues_argv(ffmpeg, [cue for cue in cues if cue.bus == "transitions"], seconds, work / "hits.partial.wav",
                                              "hits"), work, runner, cancelled, status, "Đang đặt tiếng nhấn chuyển hồi…")
        ui = _bus("ui", automix.cues_argv(ffmpeg, [cue for cue in cues if cue.bus == "ui"], seconds, work / "ui.partial.wav", "ui"),
                  work, runner, cancelled, status, "Đang đặt âm thanh đồ họa…")
        buses += [(name, path) for name, path in (("ambience", room), ("transitions", hits), ("ui", ui)) if path is not None]
    status.write(message="Đang ghép hình với lời đọc…")
    if not buses:
        runner(mux_argv(ffmpeg, "concat.txt", narration, seconds, output), work, cancelled)
    else:
        runner(auto_mux_argv(ffmpeg, "concat.txt", narration, seconds, output, buses), work, cancelled)
    first = (measure(output) or {}).get("integrated_lufs")
    gain = automix.correction_db(first) if buses else 0.0
    final = first
    if gain:
        status.write(message="Đang chỉnh âm lượng tổng…")
        runner(auto_mux_argv(ffmpeg, "concat.txt", narration, seconds, output, buses, gain), work, cancelled)
        final = (measure(output) or {}).get("integrated_lufs")
    value = automix.report(planner, spans, parts, layers, cues, measured_vo)
    value["buses_measured_lufs"] = {"voice": l_vo if measured_vo else None,
                                    **{name: (measure(path) or {}).get("integrated_lufs") for name, path in buses}}
    value["master"].update({"measured_lufs": first, "correction_db": gain, "final_lufs": final})
    write_json(work / automix.REPORT, value)


def _clock(seconds: float) -> str:
    total = int(seconds)
    return f"{total // 3600}:{total // 60 % 60:02d}:{total % 60:02d}" if total >= 3600 else f"{total // 60}:{total % 60:02d}"


LABELS = "labels.json"


def load_labels(run_dir: Path) -> list[dict[str, Any]]:
    """Label boxes set over MCP: scene, words and normalized centre and width."""
    try:
        value = json.loads((work_dir(run_dir) / LABELS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = value.get("labels") if isinstance(value, dict) else None
    return [item for item in items if isinstance(item, dict) and isinstance(item.get("text"), str)] if isinstance(items, list) else []


def labels_ass(labels: Sequence[dict[str, Any]], seconds: float, overlay: Sequence[str] = (), bar: int = 0) -> str:
    """Dark slate boxes (90 % opaque) with white words, each at its centre, wrapped to its width; then the
    slice's number cards, lower-thirds and captions (``overlay``: rows from ``overlays.overlay_rows``)."""
    head = ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1920\nPlayResY: 1080\nWrapStyle: 0\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV\n"
            "Style: Label,Segoe UI,44,&H00FFFFFF,&H192A170F,&H192A170F,1,0,3,14,0,5,0,0,0\n"
            + (overlays.styles(bar) if overlay else "") + "\n[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    end = f"0:{int(seconds) // 60:02d}:{seconds % 60:05.2f}"
    rows = []
    for label in labels:
        x, y, w = float(label["x"]) * WIDTH, float(label["y"]) * HEIGHT, float(label["w"]) * WIDTH
        margin = max(0, round((WIDTH - w) / 2))
        rows.append(f"Dialogue: 0,0:00:00.00,{end},Label,,{margin},{margin},0,,{{\\pos({round(x)},{round(y)})}}{_ass_text(label['text'])}\n")
    return head + "".join(rows) + "".join(overlay)


def credits(spec: Spec) -> list[dict[str, Any]]:
    return [{"source_id": source.id, "title": source.title, "origin_url": source.origin_url, "credit": source.credit}
            for source in spec.sources]


def credit_line(item: dict[str, Any], *, language: str = "en", licence_link: bool = False) -> str:
    """A source's credit: its author (platform) and link; a licensed one (an archive picture, ADR-0071) also its title
    and licence, the TASL attribution its licence asks for, with the licence's link when ``licence_link``."""
    credit = item.get("credit") if isinstance(item.get("credit"), dict) else {}
    creator = str(credit.get("creator") or "").strip()[:120]
    platform = str(credit.get("platform") or "").strip()[:40]
    url = str(credit.get("url") or item.get("origin_url") or "").strip()[:500]
    author = f"{creator} ({platform})" if creator and platform else creator or platform or str(item["title"])[:120]
    licence = archives.licence_line(credit.get("licence"), link=licence_link, language=language)
    if licence:
        title = " ".join(str(item.get("title") or "").split())[:120]
        if title and creator and title.casefold() != creator.casefold():
            author = f"\u201c{title}\u201d – {author}"
        return " – ".join(part for part in (author, licence, url) if part)
    return " – ".join(part for part in (author, url) if part)


def description(script: dict[str, Any], timeline: dict[str, Any], spec: Spec) -> str:
    lines = [str(script.get("project_title") or spec.title), ""]
    chapters = [chapter for chapter in timeline.get("chapters", []) if chapter.get("chapter_type") in CHAPTERS]
    titles = chapter_titles(spec.language)
    for index, chapter in enumerate(chapters):
        # YouTube reads chapters only when the first one starts at 0:00.
        lines.append(f"{_clock(0 if index == 0 else chapter['start'])} {titles[chapter['chapter_type']]}")
    if spec.language == "de":
        lines += ["", "Bildmaterial:"] + [f"- {credit_line(item, language='de', licence_link=True)}" for item in credits(spec)]
        lines += ["", "Zahlen in metrische Einheiten und Euro umgerechnet und mit den Quellen abgeglichen."]
        return "\n".join(lines) + "\n"
    lines += ["", "Footage:"] + [f"- {credit_line(item, licence_link=True)}" for item in credits(spec)]
    lines += ["", "Narration: synthetic voice (Kokoro). Figures converted to US units and checked against the sources."]
    return "\n".join(lines) + "\n"


def _ass_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", "\\N")


def end_card(spec: Spec) -> str:
    rows = "\\N".join(_ass_text(credit_line(item, language=spec.language)) for item in credits(spec))
    return ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1920\nPlayResY: 1080\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV\n"
            "Style: Title,Arial,64,&H00FFFFFF,&H00000000,&H00000000,1,0,1,0,0,8,120,120,300\n"
            "Style: Body,Arial,38,&H00DDDDDD,&H00000000,&H00000000,0,0,1,0,0,8,120,120,420\n\n[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            f"Dialogue: 0,0:00:00.00,0:00:{END_CARD:05.2f},Title,,0,0,0,,{'Bildmaterial' if spec.language == 'de' else 'Footage'}\n"
            f"Dialogue: 0,0:00:00.00,0:00:{END_CARD:05.2f},Body,,0,0,0,,{rows}\n")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _receipt(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


GENERATED = ("map", "infographic")


def generated_spans(plan: dict[str, Any]) -> list[tuple[float, float]]:
    """Where the film shows a generated picture (the satellite map, a data slide)."""
    return [(float(piece["at"]), float(piece["at"]) + float(piece.get("duration") or float(piece["end"]) - float(piece["start"])))
            for scene in plan.get("scenes", []) for piece in scene.get("slices", []) if piece.get("kind") in GENERATED]


def _drawn(plan: dict[str, Any]) -> dict[str, Any]:
    return plan.get("graphics") if isinstance(plan.get("graphics"), dict) else {}


def _placed_refs(plan: dict[str, Any]) -> set[str]:
    """The graphics a slice of the plan draws (its ``ref``, on a slice of a generated kind)."""
    return {str(piece.get("ref")) for scene in plan.get("scenes", []) for piece in scene.get("slices", [])
            if piece.get("kind") in GENERATED}


def slide_scenes(plan: dict[str, Any]) -> frozenset[str]:
    """The scenes whose figure the film shows as a data slide (Tier-3), so they get no number card.

    Only slides a slice still draws count (#1173): a cut edit can take the slide's slice out of the plan and leave its
    graphic behind in ``graphics``, and that scene then shows its card again."""
    drawn, placed = _drawn(plan), _placed_refs(plan)
    return frozenset(str(item.get("scene_id")) for ref, item in drawn.items()
                     if ref in placed and isinstance(item, dict) and item.get("kind") != "map")


def unplaced_graphics(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """The planned graphics no slice draws (e.g. a cut edit took their slice out): not in the film."""
    drawn, placed = _drawn(plan), _placed_refs(plan)
    return [{"ref": ref, "kind": item.get("kind"), "scene_id": item.get("scene_id")}
            for ref, item in drawn.items() if ref not in placed and isinstance(item, dict)]


def ui_cues(plan: dict[str, Any], events: Sequence[overlays.Event]) -> list[tuple[str, float]]:
    """The UI micro-sounds: a telemetry sweep as the map cuts in, a slide tick as a data slide or a hero card appears, a
    soft click as a CTA's cursor presses its button (``plan``: the film's, ``cta.film_plan``)."""
    cues = []
    for scene in plan.get("scenes", []):
        for piece in scene.get("slices", []):
            if piece.get("kind") == "map":
                cues.append(("telemetry_sweep", float(piece["at"])))
            elif piece.get("kind") == "infographic":
                cues.append(("hud_slide_tick", float(piece["at"]) + 0.05))
            elif piece.get("kind") == "cta" and isinstance(piece.get("click"), (int, float)):
                cues.append(("cta_click", float(piece["at"]) + float(piece["click"])))
    cues += [("hud_slide_tick", start) for start in overlays.hero_starts(events)]
    return sorted(cues, key=lambda cue: (cue[1], cue[0]))


def _generated(kind: str, graphic: dict[str, Any], *, index: int, count: int, bar: int, overlay_ass: str | None, work: Path,
               ffmpeg: Path, videos: dict[str, Path], runner: Callable, cancelled: Callable[[], bool]) -> tuple[graphics.FrameSource, list[str], dict[str, Any]]:
    """The frames and ASS files of one generated slice, and what its receipt depends on."""
    hud = f"slice-{index:04d}-hud.ass"
    if kind == "map" and graphic.get("kind") == "route":
        # A script's route (ADR-0070): the route drawn on satellite imagery.
        source, name, info = routemap.build(ffmpeg, work, graphic, count, runner, cancelled)
        (work / hud).write_text((work / name).read_text(encoding="utf-8"), encoding="utf-8")
        (work / name).unlink(missing_ok=True)
        detail = {"map": info}
    elif kind == "map":
        source, name, info = mapgen.build(ffmpeg, work, graphic, count, bar, runner, cancelled)
        (work / hud).write_text((work / name).read_text(encoding="utf-8"), encoding="utf-8")
        (work / name).unlink(missing_ok=True)
        detail = {"map": info}
    else:
        backdrop = graphic.get("backdrop") if isinstance(graphic.get("backdrop"), dict) else None
        footage, detail = None, {"backdrop": None}
        video = videos.get(str(backdrop.get("source_id"))) if backdrop else None
        if video is not None and video.is_file():
            footage = graphics.read_frame(ffmpeg, video, float(backdrop.get("at") or 0.0), runner, work, cancelled)
            stat = video.stat()
            detail = {"backdrop": [str(video), stat.st_size, stat.st_mtime_ns, backdrop.get("at")]}
        (work / hud).write_text(infographic.slide_ass(graphic, count / FPS, bar), encoding="utf-8")
        source = infographic.frames(footage, count)
    return source, [hud] + ([overlay_ass] if overlay_ass else []), detail


def run(run_dir: Path, spec: Spec, *, ffmpeg: Path, probe: Probe, ffmpeg_runner: Callable = run_ffmpeg,
        encoders: Sequence[str] | None = None, pipe: Callable[[graphics.FrameSource], Callable] = graphics.pipe_runner,
        measure: Callable[[Path], dict[str, float] | None] | None = None, at_once: int | None = None) -> dict[str, Any]:
    """Render documentary.mp4. ``at_once``: how many slices are encoded side by side (default ``lanes``). ``measure`` reads a file's loudness for the auto mix (default: FFmpeg ``ebur128``).

    ``encoders`` default: the encoders that work with this FFmpeg (``encoders.h264_encoders``), the hardware ones
    first; with an injected ``ffmpeg_runner`` (a test double) only the CPU encoders, without probing a GPU.
    """
    if at_once is None:
        at_once = lanes() if ffmpeg_runner is run_ffmpeg else 1
    if not encoders:
        encoders = h264.h264_encoders(ffmpeg) if ffmpeg_runner is run_ffmpeg else h264.CPU_ENCODERS
    work = work_dir(run_dir) / "render"
    work.mkdir(parents=True, exist_ok=True)
    cancel = work / "cancel"
    cancel.unlink(missing_ok=True)
    status = _Status(work / "status.json", 1, message="Đang chuẩn bị dựng bản nháp…")
    try:
        script = load_draft(script_path(run_dir))
        try:
            timeline_path = run_dir / "master_audio_timeline.json"
            timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
            plan = json.loads((run_dir / "visual_plan.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise DocuError("Hãy tạo lời đọc và lập kế hoạch hình ảnh trước khi dựng bản nháp") from error
        if plan.get("script_sha256") != script.get("script_sha256") or plan.get("timeline_sha256") != _sha256(timeline_path):
            raise DocuError("Kế hoạch hình ảnh đã cũ so với kịch bản hoặc lời đọc; hãy lập lại kế hoạch")
        narration = run_dir / "narration.wav"
        if not narration.is_file():
            raise DocuError("Không tìm thấy narration.wav; hãy tạo lại lời đọc")
        videos = {source.id: source.video for source in spec.sources}
        pictures = {source.id: source.image for source in spec.sources if source.kind == "still" and source.image is not None}
        screens = {source.id for source in spec.sources if source.kind == "screen"}
        still_count = 0
        framings = render_framings(run_dir, spec, plan)
        preset = plan.get("cinematic_framing_preset") or spec.cinematic_framing_preset
        cuts: dict[str, list[float]] = {}
        for source in spec.sources:
            shots_file = work_dir(run_dir) / "sources" / source.id / "shots.json"
            try:
                cuts[source.id] = [0.0, *json.loads(shots_file.read_text(encoding="utf-8"))["cuts"]]
            except (OSError, ValueError, KeyError):
                cuts[source.id] = [0.0]
        slices = [piece for scene in plan["scenes"] for piece in scene["slices"]]
        if not slices:
            raise DocuError("Kế hoạch hình ảnh chưa có lát cắt nào")
        total = float(plan["duration"])
        frames = frame_counts([float(piece["at"]) for piece in slices], total)
        card = spec.burn_end_credits
        # The CTAs (#1223): inserts at slice boundaries, which leave every slice's encode as it is.
        inserts = cta.layout(run_dir, plan, timeline, cta.load_options(run_dir), spec.language)
        status.write(total=len(slices) + len(inserts) + int(card) + 1)
        sizes: dict[str, tuple[int, int]] = {}
        from .visual import cover_framing, load_pacing
        pace = load_pacing(run_dir)["ken_burns"]
        push = KEN_BURNS_ZOOM if pace is None else pace
        labels = load_labels(run_dir)
        options = overlays.load_options(run_dir)
        # The letterbox is the same for every source; overlays sit inside the picture, above the bars.
        bar = max((_even(float(item.get("letterbox") or 0.0) * HEIGHT) if item.get("letterbox") else 0 for item in framings.values()),
                  default=0)
        drawn = _drawn(plan)
        # A scene shown as a data slide does not also get its number card (Tier-3).
        events = overlays.clear_spans(overlays.all_events(run_dir, script, timeline, options, bar, slide_scenes(plan), spec.language,
                                                          overlays.opening(plan), label_rule.place(script, timeline, plan,
                                                                                               overlays.opening(plan))),
                                      generated_spans(plan))
        scene_of = {id(piece): (scene["scene_id"], index) for scene in plan["scenes"] for index, piece in enumerate(scene["slices"])}
        encoder = encoders[0]
        parts: list[str] = []
        made: list[tuple[str, Callable[[str], list[str]], Path, dict[str, Any], str, Callable]] = []
        # Slices of footage to encode: after the loop, side by side (ADR-0078).
        waiting: list[_Waiting] = []

        def encode_waiting(current: str, reached: int) -> str:
            """Encode them (``reached``: the slices looked at so far); returns the encoder that made them."""
            items = list(waiting)
            waiting.clear()
            return _encode_waiting(items, made, at_once, encoders=encoders, encoder=current, work=work, cancelled=cancel.exists,
                                   told=lambda left: status.write(done=reached - left, message=(
                                       f"Đang dựng lát cắt {reached - left}/{len(slices)}")))

        for index, (piece, count) in enumerate(zip(slices, frames), 1):
            if cancel.exists():
                raise Cancelled()
            kind = piece.get("kind")
            graphic = drawn.get(str(piece.get("ref"))) if kind in GENERATED else None
            if isinstance(graphic, dict):
                name = f"slice-{index:04d}.mp4"
                overlay = overlays.overlay_rows(events, float(piece["at"]), count / FPS)
                overlay_ass = None
                if overlay:
                    overlay_ass = f"slice-{index:04d}.ass"
                    (work / overlay_ass).write_text(labels_ass([], count / FPS, overlay, bar), encoding="utf-8")
                output, receipt = work / name, work / f"slice-{index:04d}.json"
                # Coded BT.709 since #1089: a slice whose receipt has no matrix is an older BT.601 one, drawn again once.
                key = {"recipe": RECIPE, "kind": kind, "graphic": graphic, "frames": count, "bar": bar, "overlay": overlay, "matrix": "bt709"}
                route = kind == "map" and graphic.get("kind") == "route"
                if route:
                    key["tiles"] = routemap.fetch_tiles(graphic, mapgen.tile_folder(work), cancelled=cancel.exists)["tiles"]
                elif kind == "map":
                    key["tiles"] = mapgen.fetch_tiles(float(graphic["lat"]), float(graphic["lon"]), mapgen.tile_folder(work),
                                                      cancelled=cancel.exists)["tiles"]
                else:
                    # What the slide draws (#1311): one an older version drew otherwise is drawn again once.
                    key["ass"] = hashlib.sha256(infographic.slide_ass(graphic, count / FPS, bar).encode("utf-8")).hexdigest()
                saved = _receipt(receipt)
                what = ("bản đồ lộ trình" if route else "bản đồ vệ tinh" if kind == "map" else
                        "biểu đồ" if graphic.get("kind") in infographic.CHART_KINDS else "đồ họa số liệu")
                status.write(done=index - 1 - len(waiting), message=f"Đang dựng {what} ({index}/{len(slices)})")
                if waiting and saved and saved.get("key") == key and saved.get("encoder") != encoder:
                    # Drawn on another encoder than the first: the footage before it shows which one works here.
                    encoder = encode_waiting(encoder, index - 1)
                source, ass_files, detail = None, [], {}
                if not (output.is_file() and saved and saved.get("key") == key and saved.get("encoder") == encoder):
                    source, ass_files, detail = _generated(kind, graphic, index=index, count=count, bar=bar, overlay_ass=overlay_ass, work=work,
                                                           ffmpeg=ffmpeg, videos=videos, runner=ffmpeg_runner, cancelled=cancel.exists)
                    make = (lambda chosen, count=count, ass_files=ass_files, name=name:
                            graphics.encode_argv(ffmpeg, count, chosen, work / f"{name}.partial.mp4", ass=ass_files, bar=bar,
                                                 size=(mapgen.DRAW_W, mapgen.DRAW_H)))
                    runner = pipe(source)
                    encoder = _encode(runner, encoders, encoder, work, cancel.exists, make, work / f"{name}.partial.mp4", output)
                    write_json(receipt, {"key": key, "encoder": encoder, "drawn": detail})
                    made.append((name, make, receipt, key, encoder, runner))
                else:
                    made.append((name, None, receipt, key, saved.get("encoder"), None))
                parts.append(name)
                status.write(done=index - len(waiting), message=f"Đang dựng lát cắt {index}/{len(slices)}")
                continue
            source_id = piece["source_id"]
            if source_id in pictures:
                # A still (ADR-0071): drawn from its original picture with its motion, never from its still clip.
                image = pictures[source_id]
                if not image.is_file():
                    raise DocuError(f"Không tìm thấy ảnh của {source_id}: {image.name}")
                if source_id not in sizes:
                    found = stills.info(run_dir, source_id)
                    sizes[source_id] = tuple(found["size"]) if found else probe(image)[:2]
                width, height = sizes[source_id][:2]
                name = f"slice-{index:04d}.mp4"
                scene_id, position = scene_of[id(piece)]
                shown = [label for label in labels if label.get("scene_id") == scene_id
                         and label.get("clip_index", position) == position]
                overlay = overlays.overlay_rows(events, float(piece["at"]), count / FPS)
                ass = None
                if shown or overlay:
                    ass = f"slice-{index:04d}.ass"
                    (work / ass).write_text(labels_ass(shown, count / FPS, overlay, bar), encoding="utf-8")
                moved = piece.get("motion") or motion.auto(width, height, still_count)
                still_count += 1
                graph = still_graph(width, height, moved, frames=count, crop=piece.get("crop"), labels=ass, bar=bar)
                stat = image.stat()
                output = work / name
                key = {"recipe": RECIPE, "image": [str(image), stat.st_size, stat.st_mtime_ns], "frames": count, "graph": graph,
                       "labels": shown, "overlay": overlay}
                receipt = work / f"slice-{index:04d}.json"
                saved = _receipt(receipt)
                make = (lambda chosen, image=image, count=count, graph=graph, name=name:
                        still_argv(ffmpeg, image, count, graph, chosen, work / f"{name}.partial.mp4"))
                if not (output.is_file() and saved and saved.get("key") == key and saved.get("encoder") == encoder):
                    waiting.append(_Waiting(len(made), name, make, ass))
                made.append((name, make, receipt, key, encoder, ffmpeg_runner))
                parts.append(name)
                status.write(done=index - len(waiting), message=f"Đang dựng lát cắt {index}/{len(slices)}")
                continue
            video = videos.get(source_id)
            if video is None or not video.is_file():
                raise DocuError(f"Không tìm thấy video của {source_id}")
            if source_id not in sizes:
                sizes[source_id] = probe(video)
            width, height, *rest = sizes[source_id]
            matrix = rest[0] if rest else "bt709"
            start = float(piece["start"])
            shot_start = max(cut for cut in cuts[source_id] if cut <= start + 1e-3)
            later = [cut for cut in cuts[source_id] if cut > start + 1e-3]
            shot_end = later[0] if later else math.inf
            name = f"slice-{index:04d}.mp4"
            scene_id, position = scene_of[id(piece)]
            shown = [label for label in labels if label.get("scene_id") == scene_id
                     and label.get("clip_index", position) == position]
            overlay = overlays.overlay_rows(events, float(piece["at"]), count / FPS)
            ass = None
            if shown or overlay:
                ass = f"slice-{index:04d}.ass"
                (work / ass).write_text(labels_ass(shown, count / FPS, overlay, bar), encoding="utf-8")
            moving = shot_end - shot_start >= KEN_BURNS_SHOT or count / FPS >= KEN_BURNS_SLICE
            crop = piece.get("crop")
            if crop is None and preset == "clean":
                # The clean framing never covers: a slice without its own window shows the whole 16:9 frame.
                crop = [0.0, 0.0, 1.0]
            moved = piece.get("motion") if isinstance(piece.get("motion"), dict) else None
            if source_id in screens:
                # A screen recording (#1201): the whole screen, fitted, never cropped or covered.
                graph = screen_filter(width, height, frames=count, labels=ass, bar=bar, matrix=matrix, moved=moved)
            elif crop is not None:
                graph = clean_filter(width, height, crop, frames=count, ken_burns=moving, zoom_push=push, labels=ass, matrix=matrix,
                                     moved=moved)
            else:
                # A cut with its own cover (#630) is framed with it; the others with their source's.
                framing = cover_framing(framings.get(source_id, {}), piece.get("cover"), preset)
                graph = video_filter(width, height, framing, frames=count, ken_burns=moving, zoom_push=push, labels=ass,
                                     reused=(1 if index % 2 else -1) if piece.get("reused") else 0, matrix=matrix, moved=moved)
            span = None
            speed = piece.get("speed")
            if isinstance(speed, (int, float)) and not isinstance(speed, bool) and speed > 0 and abs(float(speed) - 1.0) > 1e-6:
                # Its own pace (#1201): it reads its source range at that speed and holds the last frame after it.
                graph = paced(graph, float(speed), count)
                span = max(1.0 / FPS, float(piece["end"]) - float(piece["start"]))
            # Seeking on the film's frame grid (ADR-0062): every source frame of a joint shows once.
            start = seek_time(start, float(piece["at"]))
            stat = video.stat()
            output = work / name
            key = {"recipe": RECIPE, "video": [str(video), stat.st_size, stat.st_mtime_ns], "start": round(start, 6),
                   "frames": count, "graph": graph, "labels": shown, "overlay": overlay}
            if span is not None:
                key["span"] = round(span, 6)
            if piece.get("reused"):
                # Only repeats carry it, so the slices of a 1.1.75 plan keep their receipts and are not rendered again.
                key["variation"] = "alt_crop"
            receipt = work / f"slice-{index:04d}.json"
            saved = _receipt(receipt)
            make = (lambda chosen, video=video, start=start, count=count, graph=graph, name=name, span=span:
                    slice_argv(ffmpeg, video, start, count, graph, chosen, work / f"{name}.partial.mp4", span))
            # Slices are joined without re-encoding, so they must all come from one encoder.
            if not (output.is_file() and saved and saved.get("key") == key and saved.get("encoder") == encoder):
                waiting.append(_Waiting(len(made), name, make, ass))
            made.append((name, make, receipt, key, encoder, ffmpeg_runner))
            parts.append(name)
            status.write(done=index - len(waiting), message=f"Đang dựng lát cắt {index}/{len(slices)}")
        encoder = encode_waiting(encoder, len(slices))
        after, encoder = _insert_parts(run_dir, work, plan, timeline, spec, inserts, slices, frames, videos=videos, sizes=sizes,
                                       probe=probe, framings=framings, preset=preset, push=push, bar=bar, options=options,
                                       ffmpeg=ffmpeg, runner=ffmpeg_runner, encoders=encoders, encoder=encoder, made=made,
                                       status=status, cancelled=cancel.exists)
        for position, (name, make, receipt, key, used, runner) in enumerate(made):
            # A GPU that failed part-way: redo the slices it made on the encoder that finished.
            if used != encoder:
                if cancel.exists():
                    raise Cancelled()
                if make is None or runner is not ffmpeg_runner:
                    # A generated slice: draw it again (its frames were streamed, not kept).
                    piece = slices[position]
                    index, count = position + 1, frames[position]
                    graphic = drawn[str(piece.get("ref"))]
                    overlay_ass = f"slice-{index:04d}.ass" if (work / f"slice-{index:04d}.ass").is_file() and key.get("overlay") else None
                    source, ass_files, _ = _generated(str(piece.get("kind")), graphic, index=index, count=count, bar=bar, overlay_ass=overlay_ass,
                                                      work=work, ffmpeg=ffmpeg, videos=videos, runner=ffmpeg_runner, cancelled=cancel.exists)
                    make = (lambda chosen, count=count, ass_files=ass_files, name=name:
                            graphics.encode_argv(ffmpeg, count, chosen, work / f"{name}.partial.mp4", ass=ass_files, bar=bar,
                                                 size=(mapgen.DRAW_W, mapgen.DRAW_H)))
                    runner = pipe(source)
                encoder = _encode(runner, encoders, encoder, work, cancel.exists, make, work / f"{name}.partial.mp4", work / name)
                write_json(receipt, {"key": key, "encoder": encoder})
        # Each insert's part goes in after the slice it follows.
        parts = [name for index, part in enumerate(parts) for name in (part, *after.get(index, []))]
        seconds = total + sum(item.seconds for item in inserts)
        narration = _film_narration(narration, inserts, work)
        timeline = cta.film_timeline(timeline, inserts)
        plan = cta.film_plan(plan, inserts, click=bool(options["graphics"] and options["sfx"]))
        events = cta.film_events(events, inserts)
        if card:
            (work / "credits.ass").write_text(end_card(spec), encoding="utf-8")
            count = round(END_CARD * FPS)
            encoder = _encode(ffmpeg_runner, encoders, encoder, work, cancel.exists,
                              lambda chosen: card_argv(ffmpeg, "credits.ass", count, chosen, work / "card.partial.mp4"),
                              work / "card.partial.mp4", work / "card.mp4")
            parts.append("card.mp4")
            seconds += END_CARD
        (work / "concat.txt").write_text("".join(f"file '{part}'\n" for part in parts), encoding="utf-8")
        if options.get("mix") == "auto":
            partial = work / "documentary.partial.mp4"
            _auto_mix(run_dir, work, ffmpeg=ffmpeg, runner=ffmpeg_runner, cancelled=cancel.exists, status=status,
                      measure=measure or (lambda path: audiolib.measure(ffmpeg, path)), script=script, timeline=timeline, plan=plan,
                      events=events, options=options, narration=narration, seconds=seconds, output=partial)
            return _finish(run_dir, spec, script, timeline, status, partial, seconds, options, inserts)
        bed = None
        mega = options.get("mix") == "mega"
        bed_lufs = overlays.MEGA_BED_LUFS if mega else overlays.BED_LUFS
        if options["music"] != "none":
            status.write(message="Đang tạo nhạc nền…")
            if options["music"] == "file":
                music = Path(options["music_path"])
                if not music.is_file():
                    raise DocuError(f"Không tìm thấy file nhạc nền: {music.name}")
                argv = overlays.file_bed_argv(ffmpeg, music, seconds, work / "bed.partial.wav", bed_lufs)
                stat = music.stat()
                key = {"argv": argv[1:], "music": [stat.st_size, stat.st_mtime_ns]}
            else:
                argv = overlays.bed_argv(ffmpeg, overlays.chapter_moods(script, timeline, seconds), seconds, work / "bed.partial.wav", bed_lufs)
                key = {"argv": argv[1:]}
            bed = work / "bed.wav"
            if _receipt(work / "bed.json") != {"key": key} or not bed.is_file():
                ffmpeg_runner(argv, work, cancel.exists)
                (work / "bed.partial.wav").replace(bed)
                write_json(work / "bed.json", {"key": key})
        ambience = None
        if options["sfx"]:
            built = soundscape.ambience_argv(ffmpeg, script, timeline, seconds, work / "ambience.partial.wav",
                                             soundscape.folders(run_dir), ui_cues(plan, events))
            if built is not None:
                status.write(message="Đang tạo âm thanh môi trường…")
                argv, files = built
                key = {"argv": argv[1:], "files": [[str(path), path.stat().st_size, path.stat().st_mtime_ns] for path in files]}
                ambience = work / "ambience.wav"
                if _receipt(work / "ambience.json") != {"key": key} or not ambience.is_file():
                    ffmpeg_runner(argv, work, cancel.exists)
                    (work / "ambience.partial.wav").replace(ambience)
                    write_json(work / "ambience.json", {"key": key})
        status.write(message="Đang ghép hình với lời đọc…")
        partial = work / "documentary.partial.mp4"
        ffmpeg_runner(mux_argv(ffmpeg, "concat.txt", narration, seconds, partial, bed, ambience, mega), work, cancel.exists)
        return _finish(run_dir, spec, script, timeline, status, partial, seconds, options, inserts)
    except Cancelled:
        status.write(state="CANCELLED", message="Đã hủy dựng bản nháp")
        return status.value
    except (DocuError, ProductError) as error:
        status.write(state="FAILED", message=getattr(error, "message", str(error)))
        return status.value
    except Exception as error:  # a source that will not decode, a full disk…: say so instead of dying
        traceback.print_exc()
        status.write(state="FAILED", message=f"Không dựng được bản nháp ({type(error).__name__}: {str(error)[:200]}); hãy thử lại")
        return status.value


def _insert_seek(picture: dict[str, Any], slices: Sequence[dict[str, Any]], frames: Sequence[int], index: int, count: int) -> float:
    """Where an insert's encode seeks its source: on from the exact frame after the slice it continues, back from the
    exact frame before the slice it leads into, else the frame nearest its start (``index``: the slice it follows)."""
    tier, source = picture.get("tier"), str(picture.get("source_id"))
    if tier == "continue" and str(slices[index].get("source_id")) == source:
        piece = slices[index]
        return seek_time(float(piece["start"]), float(piece["at"])) + frames[index] / FPS
    if tier == "lead_in" and index + 1 < len(slices) and str(slices[index + 1].get("source_id")) == source:
        piece = slices[index + 1]
        return max(0.0, seek_time(float(piece["start"]), float(piece["at"])) - count / FPS)
    return max(0.0, float(picture["start"]) - 0.5 / FPS)


def _insert_parts(run_dir: Path, work: Path, plan: dict[str, Any], timeline: dict[str, Any], spec: Spec, inserts: Sequence[cta.Insert],
                  slices: Sequence[dict[str, Any]], frames: Sequence[int], *, videos: dict[str, Path], sizes: dict[str, Any],
                  probe: Probe, framings: dict[str, Any], preset: str, push: float, bar: int, options: dict[str, Any], ffmpeg: Path,
                  runner: Callable, encoders: Sequence[str], encoder: str, made: list, status: Any,
                  cancelled: Callable[[], bool]) -> tuple[dict[int, list[str]], str]:
    """Encode each CTA insert (#1223): its footage (``cta.pick_picture``), its gentle push and its card. Returns the
    parts to put after each slice (by its index) and the encoder used; each part joins ``made`` like a slice."""
    after: dict[int, list[str]] = {}
    if not inserts:
        return after, encoder
    from .visual import cover_framing
    ends: dict[int, int] = {}
    position = 0
    for index, count in enumerate(frames):
        position += count
        ends[position] = index
    footage = cta.footage_of(run_dir, plan, still_ids=[source.id for source in spec.sources if source.kind == "still"],
                             screen_ids=[source.id for source in spec.sources if source.kind == "screen"], push=push,
                             ken_burns_shot=KEN_BURNS_SHOT, ken_burns_slice=KEN_BURNS_SLICE)
    for number, item in enumerate(inserts):
        if cancelled():
            raise Cancelled()
        index = ends.get(item.frame)
        if index is None:
            raise DocuError(f"{cta.KIND_VI[item.kind]} không rơi đúng chỗ nối hai lát cắt; hãy lập lại kế hoạch hình ảnh")
        status.write(done=len(slices) + number, message=f"Đang dựng {cta.KIND_VI[item.kind]}…")
        item.picture = picture = cta.pick_picture(plan, item, footage, timeline, taken=[earlier.picture for earlier in inserts[:number]])
        source_id = str(picture["source_id"])
        video = videos.get(source_id)
        if video is None or not video.is_file():
            raise DocuError(f"Không tìm thấy video của {source_id}")
        if source_id not in sizes:
            sizes[source_id] = probe(video)
        width, height, *rest = sizes[source_id]
        matrix = rest[0] if rest else "bt709"
        count = item.frames
        rows = cta.caption_rows(item, spec.language, options.get("caption_size", "normal")) if options.get("captions") else []
        text = cta.insert_ass(item.kind, spec.language, count / FPS, bar=bar, label=item.label or None,
                              graphic=bool(options.get("graphics")), caption_rows=rows)
        file = f"cta-{item.kind}.mp4"
        ass = None
        if text is not None:
            ass = f"cta-{item.kind}.ass"
            (work / ass).write_text(text, encoding="utf-8")
        crop = picture.get("crop")
        if crop is None and preset == "clean":
            crop = [0.0, 0.0, 1.0]
        zoom_from, zoom_to = (float(value) for value in (picture.get("zoom") or (1.0, 1.0)))
        moved = {"from": {"x": 0.5, "y": 0.5, "zoom": zoom_from}, "to": {"x": 0.5, "y": 0.5, "zoom": zoom_to}, "ease": "linear"}
        if crop is not None:
            graph = clean_filter(width, height, crop, frames=count, ken_burns=False, labels=ass, matrix=matrix, moved=moved)
        else:
            framing = cover_framing(framings.get(source_id, {}), None, preset)
            graph = video_filter(width, height, framing, frames=count, ken_burns=True, zoom_push=cta.PUSH, labels=ass, matrix=matrix,
                                 reused=1 if picture.get("tier") in ("repeat", "rescue") else 0)
        seek = _insert_seek(picture, slices, frames, index, count)
        stat = video.stat()
        key = {"recipe": RECIPE, "cta": cta.PICTURE_RECIPE, "video": [str(video), stat.st_size, stat.st_mtime_ns],
               "start": round(seek, 6), "frames": count, "graph": graph,
               "ass": hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None}
        output, receipt, partial = work / file, work / f"cta-{item.kind}.json", work / f"{file}.partial.mp4"
        saved = _receipt(receipt)
        make = (lambda chosen, video=video, seek=seek, count=count, graph=graph, partial=partial:
                slice_argv(ffmpeg, video, seek, count, graph, chosen, partial))
        if not (output.is_file() and saved and saved.get("key") == key and saved.get("encoder") == encoder):
            encoder = _encode(runner, encoders, encoder, work, cancelled, make, partial, output)
            write_json(receipt, {"key": key, "encoder": encoder, "picture": picture})
        made.append((file, make, receipt, key, encoder, runner))
        after.setdefault(index, []).append(file)
    return after, encoder


def _film_narration(narration: Path, inserts: Sequence[cta.Insert], work: Path) -> Path:
    """The narration as the film plays it: with each CTA's span (its line in the narrator's voice) put in."""
    if not inserts:
        return narration
    output = work / "narration-cta.wav"
    key = cta.splice_key(narration, inserts)
    if _receipt(work / "narration-cta.json") != {"key": key} or not output.is_file():
        cta.splice(narration, inserts, output)
        write_json(work / "narration-cta.json", {"key": key})
    return output


def _finish(run_dir: Path, spec: Spec, script: dict[str, Any], timeline: dict[str, Any], status: Any, partial: Path, seconds: float,
            options: dict[str, Any], inserts: Sequence[cta.Insert] = ()) -> dict[str, Any]:
    """``timeline``: the film's (``cta.film_timeline``), so the description's chapters fall where the film has them."""
    try:
        replace(partial, run_dir / VIDEO)
    except PermissionError as error:
        raise DocuError("documentary.mp4 đang mở ở chỗ khác (trình phát hay trình chỉnh sửa); hãy đóng nó rồi dựng lại") from error
    write_json(run_dir / "source_credit.json", {"schema_version": 1, "sources": credits(spec)})
    (run_dir / "description.txt").write_text(description(script, timeline, spec), encoding="utf-8", newline="\n")
    record = cta.write_record(run_dir, inserts, graphics=bool(options.get("graphics")), language=spec.language)
    status.write(state="COMPLETED", done=status.value["total"], message="Đã dựng bản nháp", path=str(run_dir / VIDEO),
                 duration=round(seconds, 3), overlays=overlays.describe(options), cta=cta.summary(record),
                 label_rule=label_rule.RULE)
    return status.value


class _Waiting(NamedTuple):
    """A slice to encode: its place in ``made``, its file, its FFmpeg argv by encoder and the subtitle file it draws."""
    place: int
    name: str
    make: Callable[[str], list[str]]
    ass: str | None


def lanes() -> int:
    """How many slices are encoded at once: a slice's filters run on about one core, its encode mostly on the GPU."""
    return resources.parallel_renders(gpu=True)


def _encode_waiting(waiting: Sequence[_Waiting], made: list[Any], at_once: int, *, encoders: Sequence[str], encoder: str,
                    work: Path, cancelled: Callable[[], bool], told: Callable[[int], None]) -> str:
    """Encode the slices of ``waiting``, ``at_once`` side by side, write their receipts and put the encoder of each into
    ``made``; returns the encoder the film goes on with. Each slice is the file it would be on its own.

    FFmpeg runs in a folder per slice, with the slice's subtitle file: ``run_ffmpeg`` keeps its log and progress in the
    folder it runs in. A slice that fails among the others is encoded once more alone, after them, and only then with the
    next encoder: too many at once for the GPU must not turn the whole film over to another encoder."""
    left = len(waiting)

    def keep(item: _Waiting, used: str) -> None:
        nonlocal left
        name, make, receipt, key, _encoder, runner = made[item.place]
        write_json(receipt, {"key": key, "encoder": used})
        made[item.place] = (name, make, receipt, key, used, runner)
        left -= 1
        told(left)

    again = list(waiting)
    if at_once > 1 and len(waiting) > 1:
        again = []
        stop = threading.Event()
        halted = lambda: stop.is_set() or cancelled()  # noqa: E731
        folders = work / "lanes"

        def one(item: _Waiting) -> bool:
            folder = folders / Path(item.name).stem
            folder.mkdir(parents=True, exist_ok=True)
            if item.ass:
                shutil.copyfile(work / item.ass, folder / item.ass)
            try:
                _encode(made[item.place][5], [encoder], encoder, folder, halted, item.make,
                        work / f"{item.name}.partial.mp4", work / item.name)
            except DocuError:
                return False
            return True

        with cf.ThreadPoolExecutor(at_once, thread_name_prefix="dubflow-slice") as executor:
            running = {executor.submit(one, item): item for item in waiting}
            try:
                for future in cf.as_completed(running):
                    if future.result():
                        keep(running[future], encoder)
                    else:
                        again.append(running[future])
            finally:
                stop.set()
                for future in running:
                    future.cancel()
        shutil.rmtree(folders, ignore_errors=True)
    for item in sorted(again, key=lambda one: one.place):
        if cancelled():
            raise Cancelled()
        encoder = _encode(made[item.place][5], encoders, encoder, work, cancelled, item.make, work / f"{item.name}.partial.mp4",
                          work / item.name)
        keep(item, encoder)
    return encoder


def _encode(runner: Callable, encoders: Sequence[str], current: str, work: Path, cancelled: Callable[[], bool],
            argv: Callable[[str], list[str]], partial: Path, output: Path) -> str:
    """Encode with the current encoder; on a failure, the next one (Media Foundation is missing on some systems). A
    failure decoding on the GPU first tries the same encoder again with the CPU decoding (#1289), and so does a GPU
    run whose decoder changed part-way (``hwdecode.changed``: its frames after that may differ from the CPU's)."""
    order = [current] + [name for name in encoders if name != current]
    last: Exception | None = None
    for name in order:
        command = argv(name)
        while True:
            try:
                runner(command, work, cancelled)
            except ProductError as error:
                last = error
                partial.unlink(missing_ok=True)
                if hwdecode.drop_gpu(command):
                    command = argv(name)
                    continue
                break
            if hwdecode.changed(command, work / "ffmpeg-error.log") and hwdecode.drop_gpu(command):
                partial.unlink(missing_ok=True)
                command = argv(name)
                continue
            partial.replace(output)
            return name
    raise DocuError("Không mã hóa được video bản nháp") from last
