"""The motion of one slice (ADR-0071): a 16:9 window that moves and zooms over the picture while the slice plays.

A still photo is never shown frozen: it gets Ken Burns motion, drawn from the original image. A video slice gets the
gentle centred push it always had (``roughcut.KEN_BURNS_ZOOM``) unless MCP gives it its own motion, for example a
focus zoom onto the button a screen-recorded tutorial clicks.

A motion is either a preset with its strength and focus, or two explicit windows::

    {"preset": "zoom_in", "amount": 0.12, "focus": [0.5, 0.4], "ease": "smooth"}
    {"from": {"x": 0.5, "y": 0.5, "zoom": 1.0}, "to": {"x": 0.7, "y": 0.3, "zoom": 2.0}, "start": 0.5, "length": 0.8}

A window is its centre (fractions of the picture's width and height) and its zoom: 1 is the largest 16:9 window that
fits in the picture, 2 is half as wide. ``start`` and ``length`` (seconds into the slice) say when the move happens;
before it the slice holds the first window, after it the last. Windows never leave the picture, so no edge shows.
"""
from __future__ import annotations

import math
from typing import Any

PRESETS = ("zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down", "none")
EASES = ("linear", "smooth")
# A still's default strength: a 12 % push, or a pan inside a frame zoomed 12 %. A video slice keeps its 4 % push.
STILL_AMOUNT = 0.12
MAX_AMOUNT = 0.5
MAX_ZOOM = 4.0
# A pan crosses at most this share of its window's width (or height): along a panorama, not across all of it.
PAN_TRAVEL = 0.6
# The planner's choice for a still (``auto``): a pan along a panorama, a tilt up a tall picture, else zooms and pans
# in turn.
PANORAMA = 2.0
TALL = 1.0
CYCLE = ("zoom_in", "pan_right", "zoom_out", "pan_left")
WIDE = 16 / 9
FPS = 30
# zoompan refuses zooms past 10: a canvas never needs more than this.
CANVAS_ZOOM = 9.5


class MotionError(ValueError):
    """A motion that cannot be used; the message is shown to the user."""


def _number(value: Any, name: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise MotionError(f"{name} phải từ {low:g} đến {high:g}")
    return float(value)


def _window(value: Any, name: str) -> dict[str, float]:
    if not isinstance(value, dict) or set(value) - {"x", "y", "zoom"}:
        raise MotionError(f"{name} cần x, y (0-1) và zoom (1-{MAX_ZOOM:g})")
    return {"x": round(_number(value.get("x", 0.5), f"{name}.x", 0.0, 1.0), 4),
            "y": round(_number(value.get("y", 0.5), f"{name}.y", 0.0, 1.0), 4),
            "zoom": round(_number(value.get("zoom", 1.0), f"{name}.zoom", 1.0, MAX_ZOOM), 4)}


def checked(value: Any) -> dict[str, Any] | None:
    """A motion from MCP or the cut editor, checked and with its defaults written out; ``None`` stays ``None``."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise MotionError("motion phải là một object")
    keys = set(value)
    timing = {"ease", "start", "length"}
    if "preset" in value:
        if keys - {"preset", "amount", "focus"} - timing:
            raise MotionError("motion theo preset chỉ có preset, amount, focus, ease, start, length")
        if value["preset"] not in PRESETS:
            raise MotionError(f"preset phải là một trong {', '.join(PRESETS)}")
        result: dict[str, Any] = {"preset": value["preset"]}
        if "amount" in value:
            result["amount"] = round(_number(value["amount"], "amount", 0.0, MAX_AMOUNT), 4)
        if "focus" in value:
            focus = value["focus"]
            if not isinstance(focus, (list, tuple)) or len(focus) != 2:
                raise MotionError("focus là [x, y], mỗi số từ 0 đến 1")
            result["focus"] = [round(_number(focus[0], "focus x", 0.0, 1.0), 4), round(_number(focus[1], "focus y", 0.0, 1.0), 4)]
    elif "from" in value or "to" in value:
        if keys - {"from", "to"} - timing:
            raise MotionError("motion theo khung chỉ có from, to, ease, start, length")
        first = _window(value.get("from", {}), "from")
        result = {"from": first, "to": _window(value.get("to", first), "to")}
    else:
        raise MotionError("motion cần preset hoặc from/to")
    ease = value.get("ease", "smooth")
    if ease not in EASES:
        raise MotionError("ease phải là linear hoặc smooth")
    result["ease"] = ease
    if "start" in value:
        result["start"] = round(_number(value["start"], "start", 0.0, 60.0), 3)
    if "length" in value:
        result["length"] = round(_number(value["length"], "length", 0.1, 60.0), 3)
    return result


def auto(width: int, height: int, index: int, amount: float = STILL_AMOUNT) -> dict[str, Any]:
    """The planner's motion for a still from its shape; ``index`` counts the film's still slices, ``amount`` is its
    strength (the project's plan option ``still_amount``, #1202)."""
    aspect = width / height
    if aspect >= PANORAMA:
        preset = "pan_right" if index % 2 == 0 else "pan_left"
        return {"preset": preset, "amount": amount, "ease": "smooth"}
    if aspect <= TALL:
        # Up a tall picture to its upper part, where faces and roofs usually are.
        return {"preset": "pan_up", "amount": amount, "focus": [0.5, 0.4], "ease": "smooth"}
    return {"preset": CYCLE[index % len(CYCLE)], "amount": amount, "ease": "smooth"}


def frame_size(width: float, height: float) -> tuple[float, float]:
    """The largest 16:9 window in a picture (zoom 1)."""
    if width / height >= WIDE:
        return height * WIDE, height
    return width, width / WIDE


def _place(cx: float, cy: float, w: float, bounds: tuple[float, float, float, float]) -> tuple[float, float, float]:
    """A window of width ``w`` centred as near (cx, cy) as it can be while it stays inside ``bounds``."""
    left, top, right, bottom = bounds
    h = w / WIDE
    cx = min(max(cx, left + w / 2), right - w / 2) if right - left > w else (left + right) / 2
    cy = min(max(cy, top + h / 2), bottom - h / 2) if bottom - top > h else (top + bottom) / 2
    return cx, cy, w


Window = tuple[float, float, float]  # centre x, centre y and width, in the picture's pixels


def windows(motion: dict[str, Any], bounds: tuple[float, float, float, float], amount: float = STILL_AMOUNT) -> tuple[Window, Window]:
    """Where the motion starts and ends inside ``bounds`` (left, top, right, bottom in pixels)."""
    left, top, right, bottom = bounds
    width, height = right - left, bottom - top
    full_w, _full_h = frame_size(width, height)
    if "from" in motion:
        ends = []
        for key in ("from", "to"):
            window = motion[key]
            ends.append(_place(left + window["x"] * width, top + window["y"] * height, full_w / window["zoom"], bounds))
        return ends[0], ends[1]
    preset = motion.get("preset", "none")
    push = float(motion.get("amount", amount))
    fx, fy = motion.get("focus", [0.5, 0.5])
    cx, cy = left + fx * width, top + fy * height
    if preset in ("zoom_in", "zoom_out"):
        wide = _place(cx, cy, full_w, bounds)
        tight = _place(cx, cy, full_w / (1 + push), bounds)
        return (wide, tight) if preset == "zoom_in" else (tight, wide)
    if preset in ("pan_left", "pan_right", "pan_up", "pan_down"):
        w = full_w / (1 + push)
        h = w / WIDE
        if preset in ("pan_left", "pan_right"):
            travel = min(width - w, PAN_TRAVEL * w)
            a, b = _place(cx - travel / 2, cy, w, bounds), _place(cx + travel / 2, cy, w, bounds)
        else:
            travel = min(height - h, PAN_TRAVEL * h)
            a, b = _place(cx, cy - travel / 2, w, bounds), _place(cx, cy + travel / 2, w, bounds)
        # Right and down move the window right and down; left and up the other way.
        return (a, b) if preset in ("pan_right", "pan_down") else (b, a)
    still = _place(cx, cy, full_w, bounds)
    return still, still


def moves(motion: dict[str, Any] | None) -> bool:
    return bool(motion) and motion.get("preset") != "none" and not (
        "from" in motion and motion["from"] == motion.get("to"))


def _progress(motion: dict[str, Any], frames: int) -> str:
    """The eased progress 0..1 of output frame ``on`` as an FFmpeg expression."""
    start = float(motion.get("start", 0.0))
    total = max(1, frames - 1) / FPS
    length = float(motion.get("length", max(1 / FPS, total - start)))
    raw = f"clip((on/{FPS}-{start:g})/{max(1 / FPS, length):.6f},0,1)"
    if motion.get("ease", "smooth") == "smooth":
        return f"({raw}*{raw}*(3-2*{raw}))"
    return raw


def zoompan(first: Window, last: Window, canvas: tuple[int, int], motion: dict[str, Any], frames: int, *,
            duration: int = 1) -> str:
    """``zoompan`` moving a 16:9 window from ``first`` to ``last`` (canvas pixels) over the slice; its width changes
    at an even rate on a log scale, so a zoom feels steady. ``duration`` is zoompan's ``d``: 1 for a video (one output
    frame per input frame), the slice's frames for a single still frame."""
    canvas_w, _canvas_h = canvas
    e = _progress(motion, frames)
    (x0, y0, w0), (x1, y1, w1) = first, last
    ratio = w1 / w0
    width = f"{w0:.4f}" if abs(ratio - 1) < 1e-9 else f"{w0:.4f}*pow({ratio:.8f},{e})"
    dx, dy = x1 - x0, y1 - y0
    x = f"{x0:.4f}" + (f"{dx:+.4f}*{e}" if abs(dx) > 1e-6 else "")
    y = f"{y0:.4f}" + (f"{dy:+.4f}*{e}" if abs(dy) > 1e-6 else "")
    return (f"zoompan=z='{canvas_w}/({width})':x='{x}-iw/zoom/2':y='{y}-ih/zoom/2':d={duration}"
            f":s=1920x1080:fps={FPS}")


def _even(value: float) -> int:
    return max(2, int(round(value / 2)) * 2)


def still_graph(width: int, height: int, motion: dict[str, Any], frames: int, *,
                bounds: tuple[float, float, float, float] | None = None, after: str = "") -> str:
    """One still slice from the original picture (``width`` x ``height``): the part the motion crosses, scaled so the
    tightest window is twice the film's width (a slow move then never steps a whole pixel), padded to 16:9 (the
    padding is never shown), and moved over by zoompan. ``after`` is the rest of the chain (look, labels, rate)."""
    box = bounds or (0.0, 0.0, float(width), float(height))
    first, last = windows(motion, box)
    first, last = _within_canvas(first, last, box)
    # The part of the picture either window touches.
    left = math.floor(min(c - w / 2 for c, _y, w in (first, last)))
    right = math.ceil(max(c + w / 2 for c, _y, w in (first, last)))
    top = math.floor(min(y - w / WIDE / 2 for _c, y, w in (first, last)))
    bottom = math.ceil(max(y + w / WIDE / 2 for _c, y, w in (first, last)))
    left, top = max(0, left), max(0, top)
    right, bottom = min(width, max(right, left + 2)), min(height, max(bottom, top + 2))
    part_w, part_h = right - left, bottom - top
    # The 16:9 canvas around that part.
    canvas_w0 = max(part_w, part_h * WIDE)
    tightest = min(first[2], last[2])
    scale = min(3840 / tightest, 8192 / canvas_w0, 4608 / (canvas_w0 / WIDE))
    canvas_w = _even(canvas_w0 * scale)
    canvas_h = _even(canvas_w / WIDE)
    scaled_w, scaled_h = min(canvas_w, _even(part_w * scale)), min(canvas_h, _even(part_h * scale))
    pad_x, pad_y = (canvas_w - scaled_w) // 2, (canvas_h - scaled_h) // 2
    # Window centres in canvas pixels.
    sx, sy = scaled_w / part_w, scaled_h / part_h

    def canvas(window: Window) -> Window:
        cx, cy, w = window
        return pad_x + (cx - left) * sx, pad_y + (cy - top) * sy, w * sx

    # One frame more than the slice needs: the film's rate filter may hold back the last one; -frames:v cuts the spare.
    pan = zoompan(canvas(first), canvas(last), (canvas_w, canvas_h), motion, frames, duration=frames + 1)
    steps = [f"crop={part_w}:{part_h}:{left}:{top}",
             f"scale={scaled_w}:{scaled_h}:flags=lanczos:out_color_matrix=bt709:out_range=tv",
             "format=yuv420p",
             f"pad={canvas_w}:{canvas_h}:{pad_x}:{pad_y}:black",
             pan]
    if after:
        steps.append(after)
    return f"[0:v]{','.join(steps)}[video]"


def _within_canvas(first: Window, last: Window, bounds: tuple[float, float, float, float]) -> tuple[Window, Window]:
    """Two windows drawn together toward their middle until the canvas around both needs no zoom past zoompan's."""
    for _ in range(40):
        left = min(c - w / 2 for c, _y, w in (first, last))
        right = max(c + w / 2 for c, _y, w in (first, last))
        top = min(y - w / WIDE / 2 for _c, y, w in (first, last))
        bottom = max(y + w / WIDE / 2 for _c, y, w in (first, last))
        canvas = max(right - left, (bottom - top) * WIDE)
        if canvas / min(first[2], last[2]) <= CANVAS_ZOOM:
            break
        mx, my = (first[0] + last[0]) / 2, (first[1] + last[1]) / 2
        first = _place(mx + (first[0] - mx) * 0.85, my + (first[1] - my) * 0.85, first[2], bounds)
        last = _place(mx + (last[0] - mx) * 0.85, my + (last[1] - my) * 0.85, last[2], bounds)
    return first, last


def video_step(motion: dict[str, Any], frames: int) -> str:
    """A video slice's motion over its 1920x1080 frame, upscaled first like the push (``roughcut``)."""
    first, last = windows(motion, (0.0, 0.0, 3840.0, 2160.0))
    return f"fps={FPS},scale=3840:2160," + zoompan(first, last, (3840, 2160), motion, frames)


def describe(motion: dict[str, Any] | None) -> str:
    """A short Vietnamese name for the plan and MCP."""
    if not motion:
        return "đẩy nhẹ"
    names = {"zoom_in": "phóng vào", "zoom_out": "thu ra", "pan_left": "lia trái", "pan_right": "lia phải",
             "pan_up": "lia lên", "pan_down": "lia xuống", "none": "đứng yên"}
    return names.get(motion.get("preset", ""), "khung tự chọn")
