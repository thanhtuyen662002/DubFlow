"""Chart slides (ADR-0070): a script's ``CHART`` drawn as a data slide, in the blueprint look of ``infographic``.

* ``line``: a scaled axis (round ticks, from zero when the values are not far from it), the line drawing itself
  point to point at an even speed, each point popping in as the line reaches it, the last one in amber; the area
  under the line fades in once it is drawn. Every value is written beside its point up to 6 points; past that the
  first, the highest and the last.
* ``bar``: bars growing one after the other with their values counting up, the largest in amber. Bars stand when
  every label is short (8 characters or fewer, such as years) and lie with the labels at the left otherwise.
* ``table``: the header row, then the rows one after the other; a column of figures is aligned right.

Only ASS events: the backdrop, the grid and the header are the data slides' own (``infographic``). The chart's
value, when the script gives one with a title, sits in amber at the top right; its subtext (a source, a note) at the
bottom left; the unit's words over the axis. No word is cut (#1269): a label, a cell or a note too long for its room
goes onto a second line and is set smaller (``graphics.fit_text``).
"""
from __future__ import annotations

import math
import re
from typing import Any, Sequence

from . import charts, graphics
from .graphics import WIDTH, colour, drawing, escape, event, fit_text, rect

TEAL, AMBER, WHITE, GREY, BACKGROUND = "#5FE3D8", "#FAC822", "#FFFFFF", "#8A94A6", "#0B101B"
SHORT_LABEL = charts.SHORT_LABEL
# The value at the top right may take this much of the header's width; the note at the bottom the frame's less margins.
VALUE_ROOM, NOTE_ROOM = 720, WIDTH - 240
# A cell that starts with a figure ("55 km", "≈ 1.200", "$2.8 billion", "−3 %"): its column is aligned right.
_FIGURE = re.compile(r"^[\s≈~<>+\-−–]*[$€£¥]?\s?\d")


def _german(slide: dict[str, Any]) -> bool:
    return slide.get("language") == "de"


def _ms(seconds: float) -> int:
    return int(round(seconds * 1000))


def axis(values: Sequence[float]) -> list[float]:
    """Round, evenly spaced ticks (at most 7) covering the values: from zero when they are all of one sign and the
    nearest is within half of the farthest from it, else around them with 8 % room."""
    low, high = min(values), max(values)
    if 0 <= low <= 0.5 * high:
        low = 0.0
    elif 0.5 * low <= high <= 0:
        high = 0.0
    else:
        room = (high - low) * 0.08 or abs(high) * 0.1 or 1.0
        low, high = low - room, high + room
    if high == low:
        high = low + 1.0
    raw = (high - low) / 4
    magnitude = 10 ** math.floor(math.log10(raw))
    step = next(m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw * (1 - 1e-9))
    first = math.floor(low / step + 1e-9) * step
    last = math.ceil(high / step - 1e-9) * step
    return [round(first + k * step, 10) for k in range(int(round((last - first) / step)) + 1)]


def _extras(slide: dict[str, Any], seconds: float, top: int, bottom: int) -> list[str]:
    """The script's value at the top right (the header shows it instead when there is no title) and the subtext."""
    rows = []
    if slide.get("title") and slide.get("value"):
        text, size = fit_text(slide["value"], 64, VALUE_ROOM, lines=1, smallest=0.6, bold=True)
        rows.append(event(0.5, seconds, f"{{\\an9\\pos({WIDTH - 120},{top + 30})\\fs{size}\\1c{colour(AMBER)}\\fad(250,150)}}"
                                        f"{text}", "Head", 4))
    if slide.get("subtext"):
        # Anchored at its bottom: a second line goes up.
        text, size = fit_text(slide["subtext"], 26, NOTE_ROOM, smallest=0.85)
        rows.append(event(0.8, seconds, f"{{\\an1\\pos(120,{bottom - 4})\\fs{size}\\1c{colour(GREY)}\\fad(250,150)}}"
                                        f"{text}", "Body", 4))
    return rows


def _caption(unit: str, x: int, y: int, seconds: float) -> list[str]:
    words = charts.caption(unit)
    return [event(0.3, seconds, f"{{\\an1\\pos({x},{y})\\fs26\\1c{colour(TEAL)}\\fad(250,150)}}{escape(words)}", "Mono", 4)] if words else []


def line(slide: dict[str, Any], seconds: float, top: int, bottom: int) -> list[str]:
    german, unit = _german(slide), str(slide.get("unit") or "")
    points = slide["points"]
    values = [float(point["value"]) for point in points]
    ticks = axis(values)
    low, high = ticks[0], ticks[-1]
    left, right, upper, lower = 300, WIDTH - 250, top + 250, bottom - 150
    count = len(points)
    xs = [left + (right - left) * index / (count - 1) for index in range(count)]
    ys = [lower - (lower - upper) * (value - low) / (high - low) for value in values]
    rows = _extras(slide, seconds, top, bottom) + _caption(unit, left, upper - 44, seconds)
    tick_places = charts.decimals([ticks[1] - ticks[0]] if len(ticks) > 1 else ticks)
    heights = [lower - (lower - upper) * (tick - low) / (high - low) for tick in ticks]
    rows.append(event(0.2, seconds, drawing(" ".join(rect(left, y - 1, right - left, 2) for y in heights),
                                            f"\\an7\\pos(0,0)\\1c{colour(TEAL)}\\1a&HC8&\\fad(250,150)"), layer=2))
    for tick, y in zip(ticks, heights):
        rows.append(event(0.25, seconds, f"{{\\an6\\pos({left - 24},{y:.0f})\\fs26\\1c{colour(GREY)}\\fad(250,150)}}"
                                         f"{escape(charts.compact(tick, unit, german, tick_places))}", "Mono", 4))
    start = 0.7
    finish = max(start + 0.8, min(start + max(1.6, 0.3 * (count - 1)), seconds - 2.4))
    path = list(zip(xs, ys))
    glow, _ = graphics.pen(path, start, finish, seconds, 18, f"\\1c{colour(TEAL)}\\1a&HC0&\\blur5", layer=2)
    drawn, reached = graphics.pen(path, start, finish, seconds, 6, f"\\1c{colour(TEAL)}\\blur0.6", layer=3)
    area = f"m {xs[0]:.1f} {lower} l " + " ".join(f"{x:.1f} {y:.1f}" for x, y in path) + f" {xs[-1]:.1f} {lower}"
    rows += glow + drawn
    rows.append(event(finish, seconds, drawing(area, f"\\an7\\pos(0,0)\\1c{colour(TEAL)}\\1a&HE6&\\fad(500,0)"), layer=2))
    places = charts.decimals(values)
    highest = values.index(max(values))
    for index, (x, y) in enumerate(path):
        at, last = reached[index], index == count - 1
        dot = f"\\an7\\pos(0,0)\\1c{colour(AMBER if last else WHITE)}\\3c{colour(BACKGROUND)}\\bord3\\fad(120,0)"
        rows.append(event(at, seconds, drawing(graphics.circle(11 if last else 8, x, y), dot), layer=4))
        if count <= SHORT_LABEL or (count - 1 - index) % 2 == 0:
            # As wide as the gap to the next label shown (every other one past SHORT_LABEL points).
            size, room, most = charts.label_room("line", [point["label"] for point in points])
            text, size = fit_text(points[index]["label"], size, room, lines=most)
            rows.append(event(at, seconds, f"{{\\an8\\pos({x:.0f},{lower + 18})\\fs{size}\\fad(200,150)}}{text}", "Body", 4))
        if count <= 6 or index in (0, highest, count - 1):
            text = escape(charts.compact(values[index], unit, german, places))
            look = f"\\fs46\\1c{colour(AMBER)}" if last else "\\fs30"
            rows.append(event(at + 0.05, seconds, f"{{\\an2\\pos({x:.0f},{y - 20:.0f}){look}\\fad(200,150)}}{text}",
                              "Head" if last else "Body", 4))
    pulse = f"\\an5\\pos({xs[-1]:.0f},{ys[-1]:.0f})\\1a&HFF&\\3c{colour(AMBER)}\\bord3\\t(0,700,\\fscx320\\fscy320\\3a&HFF&)"
    rows.append(event(reached[-1], min(seconds, reached[-1] + 0.7), drawing(graphics.circle(14), pulse), layer=4))
    return rows


def _columns(slide: dict[str, Any], seconds: float, top: int, bottom: int) -> list[str]:
    german, unit = _german(slide), str(slide.get("unit") or "")
    points = slide["points"]
    values = [float(point["value"]) for point in points]
    big, places, count = max(values) or 1.0, charts.decimals(values), len(points)
    left, right, base = 220, WIDTH - 220, bottom - 120
    tallest = base - (top + 300)
    pitch = (right - left) / count
    width = min(200.0, pitch * 0.62)
    rows = _caption(unit, left, top + 206, seconds)
    rows.append(event(0.2, seconds, drawing(rect(left - 20, base, right - left + 40, 3),
                                            f"\\an7\\pos(0,0)\\1c{colour(WHITE)}\\1a&H90&\\fad(250,150)"), layer=3))
    for index, (point, value) in enumerate(zip(points, values)):
        centre = left + pitch * (index + 0.5)
        height = max(3.0, tallest * value / big) if value > 0 else 0.0
        begin = 0.5 + index * min(0.22, 1.6 / count)
        top_bar = value == max(values)
        fill = colour(AMBER) if top_bar else colour(TEAL) + "\\1a&H30&"
        if height:
            rows.append(event(0, seconds, drawing(rect(0, 0, width, height),
                                                  f"\\an1\\pos({centre - width / 2:.0f},{base})\\1c{fill}\\fscy0"
                                                  f"\\t({_ms(begin)},{_ms(begin + 0.7)},0.5,\\fscy100)"), layer=3))
        tags = f"\\fs{48 if count <= 5 else 38}\\1c{colour(AMBER if top_bar else WHITE)}"
        rows += graphics.count_up(begin + 0.35, seconds, charts.compact(value, unit, german, places), int(centre),
                                  int(base - height - 14), "Head", tags, seconds=0.8, german=german, align=2)
        size, room, most = charts.label_room("bar", [item["label"] for item in points])
        text, size = fit_text(point["label"], size, room, lines=most)
        rows.append(event(begin, seconds, f"{{\\an8\\pos({centre:.0f},{base + 16})\\fs{size}\\fad(200,150)}}"
                                          f"{text}", "Body", 4))
    return rows


def _rows(slide: dict[str, Any], seconds: float, top: int, bottom: int) -> list[str]:
    german, unit = _german(slide), str(slide.get("unit") or "")
    points = slide["points"]
    values = [float(point["value"]) for point in points]
    big, places, count = max(values) or 1.0, charts.decimals(values), len(points)
    label_right, start_x = 640, 680
    longest = WIDTH - 140 - start_x - 240
    area_top, area_bottom = top + 230, bottom - 80
    pitch = min(116.0, (area_bottom - area_top) / count)
    thick = min(64.0, pitch * 0.58)
    rows = _caption(unit, start_x, area_top - 20, seconds)
    for index, (point, value) in enumerate(zip(points, values)):
        y = area_top + pitch * index + (pitch - thick) / 2
        length = max(3.0, longest * value / big) if value > 0 else 0.0
        begin = 0.5 + index * min(0.22, 1.6 / count)
        top_bar = value == max(values)
        fill = colour(AMBER) if top_bar else colour(TEAL) + "\\1a&H30&"
        # Right of the frame's margin up to the bars; a second line when the row has room for it.
        size, room, most = charts.label_room("bar", [item["label"] for item in points])
        text, size = fit_text(point["label"], size, room, lines=most if pitch >= 80 else 1, smallest=0.7)
        rows.append(event(begin, seconds, f"{{\\an6\\pos({label_right},{y + thick / 2:.0f})\\fs{size}\\fad(200,150)}}"
                                          f"{text}", "Body", 4))
        if length:
            rows.append(event(0, seconds, drawing(rect(0, 0, length, thick),
                                                  f"\\an7\\pos({start_x},{y:.0f})\\1c{fill}\\fscx0"
                                                  f"\\t({_ms(begin)},{_ms(begin + 0.7)},0.5,\\fscx100)"), layer=3))
        tags = f"\\fs{40 if count <= 6 else 34}\\1c{colour(AMBER if top_bar else WHITE)}"
        rows += graphics.count_up(begin + 0.35, seconds, charts.compact(value, unit, german, places), int(start_x + length + 22),
                                  int(y + thick / 2), "Head", tags, seconds=0.8, german=german, align=4)
    return rows


def bar(slide: dict[str, Any], seconds: float, top: int, bottom: int) -> list[str]:
    upright = all(len(point["label"]) <= SHORT_LABEL for point in slide["points"])
    return _extras(slide, seconds, top, bottom) + (_columns if upright else _rows)(slide, seconds, top, bottom)


def table(slide: dict[str, Any], seconds: float, top: int, bottom: int) -> list[str]:
    columns, body = slide["columns"], slide["rows"]
    left, total = 120, WIDTH - 240
    weights = [max(6, len(columns[j]), *(len(row[j]) for row in body)) for j in range(len(columns))]
    widths = [max(total * 0.14, total * weight / sum(weights)) for weight in weights]
    widths = [width * total / sum(widths) for width in widths]
    starts = [left + sum(widths[:j]) for j in range(len(columns))]
    numeric = [all(_FIGURE.match(row[j]) for row in body if row[j]) for j in range(len(columns))]
    header_y = top + 214
    first = header_y + 56
    pitch = min(112.0, (bottom - 70 - first) / len(body))
    size = 40 if len(body) <= 4 else 36
    rows = _extras(slide, seconds, top, bottom)
    for j, name in enumerate(columns):
        x = starts[j] + widths[j] - 20 if numeric[j] else starts[j] + 20
        # Anchored at its bottom: a second line goes up.
        text, size = fit_text(name.upper(), 26, widths[j] - 40, smallest=0.8, mono=True)
        rows.append(event(0.3, seconds, f"{{\\an{3 if numeric[j] else 1}\\pos({x:.0f},{header_y + 40})\\fs{size}\\1c{colour(TEAL)}"
                                        f"\\fad(250,150)}}{text}", "Mono", 4))
    rows.append(event(0, seconds, drawing(rect(0, 0, total, 3), f"\\an7\\pos({left},{first - 10})\\1c{colour(TEAL)}\\fscx0"
                                                                 "\\t(350,900,\\fscx100)"), layer=3))
    gap = min(0.45, max(0.15, (seconds - 3.2) / len(body)))
    for i, cells in enumerate(body):
        y, begin = first + pitch * i, 0.8 + i * gap
        if i % 2 == 0:
            rows.append(event(begin, seconds, drawing(rect(0, 0, total, pitch - 6),
                                                      f"\\an7\\pos({left},{y:.0f})\\1c&HFFFFFF&\\1a&HF0&\\fad(200,150)"), layer=2))
        for j, cell in enumerate(cells):
            if not cell:
                continue
            text, fs = fit_text(cell, size, widths[j] - 40, lines=2 if pitch >= 2 * size else 1, smallest=22 / size, bold=j == 0)
            x = starts[j] + widths[j] - 20 if numeric[j] else starts[j] + 20
            middle = y + (pitch - 6) / 2
            bold = "\\b1" if j == 0 else ""
            rows.append(event(begin, seconds, f"{{\\an{6 if numeric[j] else 4}\\move({x + 30:.0f},{middle:.0f},{x:.0f},{middle:.0f},0,300)"
                                              f"\\fs{fs}{bold}\\fad(200,150)}}{text}", "Body", 4))
    return rows


DRAW = {"line": line, "bar": bar, "table": table}

__all__ = ["DRAW", "axis", "bar", "line", "table"]
