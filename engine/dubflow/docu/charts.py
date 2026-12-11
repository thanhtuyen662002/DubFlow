"""Charts and routes in a documentary script (ADR-0070): the data a ``CHART`` or ``ROUTE`` graphic carries.

A ``CHART`` holds a series of figures from the sources:

* ``line``: 2–12 points over time (``{"label": "2015", "value": 3.1}``);
* ``bar``: 2–8 items to compare, values of 0 or more;
* ``table``: 2–4 named columns and 2–6 rows, one cell per column.

A ``ROUTE`` holds a journey: its mode and 2–8 named stops with coordinates, in travel order, that fit on one map.

``script.check`` keeps what is usable and notes what it dropped; the picture planner draws charts as data slides
(``chartslides``) and routes as route maps. Nothing here draws or reads files, so the script check stays light.

A label, a cell or a stop's name longer than its limit is shortened at a word with "…" and noted, never cut mid-word
(#1269); ``label_room`` is where a slide draws a point's label, so the check warns about a label too long for it.
"""
from __future__ import annotations

import math
import re
from typing import Any, Sequence
import unicodedata

from . import textfit

CHART_STYLES = ("line", "bar", "table")
ROUTE_MODES = ("road", "rail", "ship", "flight", "walk")
MIN_POINTS = 2
MAX_POINTS = {"line": 12, "bar": 8}
MIN_COLUMNS, MAX_COLUMNS = 2, 4
MIN_ROWS, MAX_ROWS = 2, 6
MIN_STOPS, MAX_STOPS = 2, 8
LABEL_CHARS, UNIT_CHARS, CELL_CHARS, STOP_CHARS = 40, 24, 40, 40
# Where chartslides draws a point's label (#1269): a line chart's points span LINE_SPAN px, standing bars BAR_SPAN px,
# a lying bar's label has ROW_ROOM px at the left; labels this short or shorter let the bars stand.
FRAME_W = 1920
LINE_SPAN, BAR_SPAN, ROW_ROOM, SHORT_LABEL = FRAME_W - 550, FRAME_W - 440, 510, 8
# A route is drawn on one Web Mercator view: at a zoom from 2 to 15, every stop within this many pixels across and
# down (the 1920×1080 frame less the header above and room for the stop names around the line).
MIN_ZOOM, MAX_ZOOM = 2, 15
FIT_W, FIT_H = 1180, 520
TILE = 256
EARTH_KM = 6371.0088
KM_PER_MILE = 1.609344


def _text(value: Any, limit: int) -> str:
    """A cell, a label or a name: numbers written as they are, control characters and runs of spaces removed."""
    if type(value) in (int, float) and math.isfinite(value):
        value = str(int(value)) if value == int(value) and abs(value) < 1e15 else format(value, ".12g")
    if type(value) is not str:
        return ""
    value = "".join(" " if unicodedata.category(c) == "Cc" else c for c in value)
    return textfit.cut_words(re.sub(r"\s+", " ", value).strip(), limit)[0]


def _long(value: Any, limit: int) -> bool:
    """Whether a label, a cell or a name is longer than ``limit`` (``_text`` shortens it)."""
    return len(_text(value, 10 ** 6)) > limit


def label_room(style: str, labels: Sequence[str]) -> tuple[int, float, int]:
    """(size px, room px, at most lines) of a ``line`` or ``bar`` chart's point label as chartslides draws it."""
    count = max(1, len(labels))
    if style == "line":
        return 28, LINE_SPAN / max(1, count - 1) * (1 if count <= SHORT_LABEL else 2) * 0.92, 2
    if all(len(label) <= SHORT_LABEL for label in labels):
        return (32 if count <= 6 else 28), BAR_SPAN / count * 0.92, 2
    return (34 if count <= 6 else 30), float(ROW_ROOM), 2


def _number(value: Any) -> float | None:
    if type(value) in (int, float) and math.isfinite(value):
        return float(value)
    return None


def chart(value: Any) -> tuple[dict[str, Any] | None, list[str]]:
    """The chart a ``CHART`` graphic carries, repaired, and notes on what was dropped; None when none is usable (the
    last note says why)."""
    if type(value) is not dict or value.get("style") not in CHART_STYLES:
        return None, ["Biểu đồ cần chart.style là line, bar hoặc table"]
    style = value["style"]
    notes: list[str] = []
    if style == "table":
        raw_columns = value.get("columns") if type(value.get("columns")) is list else []
        columns = [_text(column, LABEL_CHARS) for column in raw_columns]
        long = sum(_long(column, LABEL_CHARS) for column in raw_columns[:MAX_COLUMNS])
        if len(columns) > MAX_COLUMNS:
            notes.append(f"Bảng có tối đa {MAX_COLUMNS} cột; đã bỏ các cột sau")
            columns = columns[:MAX_COLUMNS]
        if len(columns) < MIN_COLUMNS or not all(columns):
            return None, notes + [f"Bảng cần {MIN_COLUMNS}–{MAX_COLUMNS} cột có tên"]
        rows, dropped = [], 0
        for raw in value.get("rows") if type(value.get("rows")) is list else []:
            cells = [_text(cell, CELL_CHARS) for cell in raw] if type(raw) is list else []
            long += sum(_long(cell, CELL_CHARS) for cell in raw) if type(raw) is list else 0
            # A row longer than the header lost its extra cells to the column cut above.
            cells = cells[:len(columns)] if len(raw_columns) > MAX_COLUMNS and type(raw) is list else cells
            if len(cells) != len(columns) or not any(cells):
                dropped += 1
                continue
            rows.append(cells)
        if dropped:
            notes.append(f"Đã bỏ {dropped} hàng của bảng không đúng {len(columns)} ô")
        if len(rows) > MAX_ROWS:
            notes.append(f"Bảng có tối đa {MAX_ROWS} hàng; đã bỏ các hàng sau")
            rows = rows[:MAX_ROWS]
        if len(rows) < MIN_ROWS:
            return None, notes + [f"Bảng cần ít nhất {MIN_ROWS} hàng"]
        if long:
            notes.append(f"{long} tên cột hoặc ô của bảng dài quá {LABEL_CHARS} ký tự; đã rút gọn ở ranh giới từ (…): hãy viết ngắn hơn")
        return {"style": "table", "columns": columns, "rows": rows}, notes
    points, dropped, negative, long = [], 0, 0, 0
    for raw in value.get("points") if type(value.get("points")) is list else []:
        label = _text(raw.get("label"), LABEL_CHARS) if type(raw) is dict else ""
        long += type(raw) is dict and _long(raw.get("label"), LABEL_CHARS)
        number = _number(raw.get("value")) if type(raw) is dict else None
        if not label or number is None:
            dropped += 1
        elif style == "bar" and number < 0:
            negative += 1
        else:
            points.append({"label": label, "value": number})
    if dropped:
        notes.append(f"Đã bỏ {dropped} điểm của biểu đồ thiếu nhãn hoặc giá trị số")
    if negative:
        notes.append(f"Biểu đồ cột không vẽ giá trị âm; đã bỏ {negative} điểm (hãy dùng biểu đồ đường)")
    most = MAX_POINTS[style]
    if len(points) > most:
        notes.append(f"Biểu đồ {'đường' if style == 'line' else 'cột'} có tối đa {most} điểm; đã bỏ các điểm sau")
        points = points[:most]
    if len(points) < MIN_POINTS:
        return None, notes + [f"Biểu đồ cần ít nhất {MIN_POINTS} điểm dữ liệu"]
    if long:
        notes.append(f"{long} nhãn của biểu đồ dài quá {LABEL_CHARS} ký tự; đã rút gọn ở ranh giới từ (…): hãy viết ngắn hơn")
    labels = [point["label"] for point in points]
    size, room, lines = label_room(style, labels)
    crowded = [label for label in labels if textfit.lines_needed(label, size, room, smallest=0.75) > lines]
    if crowded:
        # The slide still draws them whole, on more lines and smaller (#1269); shorter labels read better.
        notes.append(f"Nhãn biểu đồ quá dài cho chỗ của nó trên slide ({', '.join(crowded[:3])}): sẽ xuống thêm dòng và nhỏ lại; "
                     "hãy viết ngắn hơn hoặc bớt điểm")
    result: dict[str, Any] = {"style": style, "points": points}
    unit = _text(value.get("unit"), UNIT_CHARS)
    if unit:
        result["unit"] = unit
    return result, notes


def pixel(lat: float, lng: float, zoom: int) -> tuple[float, float]:
    """The point in pixels of the Web Mercator map at ``zoom`` (256-pixel tiles)."""
    scale = TILE * 2 ** zoom
    rad = math.radians(lat)
    return (lng + 180.0) / 360.0 * scale, (1 - math.log(math.tan(rad) + 1 / math.cos(rad)) / math.pi) / 2 * scale


def route_zoom(stops: Sequence[dict[str, Any]]) -> int | None:
    """The largest zoom (``MIN_ZOOM``..``MAX_ZOOM``) at which every stop fits in ``FIT_W`` × ``FIT_H`` pixels, or None."""
    for zoom in range(MAX_ZOOM, MIN_ZOOM - 1, -1):
        points = [pixel(float(stop["lat"]), float(stop["lng"]), zoom) for stop in stops]
        xs, ys = [x for x, _ in points], [y for _, y in points]
        if max(xs) - min(xs) <= FIT_W and max(ys) - min(ys) <= FIT_H:
            return zoom
    return None


def route(value: Any) -> tuple[dict[str, Any] | None, list[str]]:
    """The route a ``ROUTE`` graphic carries, repaired, and notes on what was dropped; None when none is usable (the
    last note says why)."""
    if type(value) is not dict:
        return None, ["Lộ trình cần route.stops"]
    mode = value.get("mode") if value.get("mode") in ROUTE_MODES else "road"
    stops: list[dict[str, Any]] = []
    dropped = 0
    for raw in value.get("stops") if type(value.get("stops")) is list else []:
        if type(raw) is not dict:
            dropped += 1
            continue
        name = _text(raw.get("name"), STOP_CHARS)
        lat, lng = _number(raw.get("lat")), _number(raw.get("lng", raw.get("lon")))
        if not name or lat is None or lng is None or not -85 <= lat <= 85 or not -180 <= lng <= 180:
            dropped += 1
            continue
        stop = {"name": name, "lat": round(lat, 5), "lng": round(lng, 5)}
        # The same place twice in a row is one stop.
        if stops and (stops[-1]["lat"], stops[-1]["lng"]) == (stop["lat"], stop["lng"]):
            continue
        stops.append(stop)
    notes: list[str] = []
    if dropped:
        notes.append(f"Đã bỏ {dropped} điểm dừng thiếu tên hoặc tọa độ hợp lệ")
    if len(stops) > MAX_STOPS:
        notes.append(f"Lộ trình có tối đa {MAX_STOPS} điểm dừng; đã bỏ các điểm sau")
        stops = stops[:MAX_STOPS]
    if len(stops) < MIN_STOPS:
        return None, notes + [f"Lộ trình cần ít nhất {MIN_STOPS} điểm dừng có tên và tọa độ"]
    # A leg more than 180° of longitude long goes the short way across the 180° meridian: not on one map.
    if any(abs(a["lng"] - b["lng"]) > 180 for a, b in zip(stops, stops[1:])) or route_zoom(stops) is None:
        return None, notes + ["Lộ trình quá rộng để vẽ trên một bản đồ (vắt qua kinh tuyến 180° hoặc trải quá nhiều vĩ độ)"]
    return {"mode": mode, "stops": stops}, notes


def leg_km(a: dict[str, Any], b: dict[str, Any]) -> float:
    """The great-circle distance between two stops."""
    lat1, lat2 = math.radians(float(a["lat"])), math.radians(float(b["lat"]))
    dlat, dlng = lat2 - lat1, math.radians(float(b["lng"]) - float(a["lng"]))
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return 2 * EARTH_KM * math.asin(min(1.0, math.sqrt(h)))


def straight_km(stops: Sequence[dict[str, Any]]) -> float:
    """The route's length as straight lines between its stops (not the road, track or sea lane)."""
    return sum(leg_km(a, b) for a, b in zip(stops, stops[1:]))


# ---- numbers as the film writes them -------------------------------------------------------------------------------

def decimals(values: Sequence[float]) -> int:
    """How many decimals show every value as written (at most 3)."""
    most = 0
    for value in values:
        text = f"{abs(value):.3f}".rstrip("0").rstrip(".")
        most = max(most, len(text.split(".")[1]) if "." in text else 0)
    return most


def number(value: float, places: int, german: bool) -> str:
    """``1,250.5`` / ``−3.2``; German ``1.250,5``."""
    text = f"{abs(value):,.{places}f}"
    if german:
        text = text.replace(",", "\u0000").replace(".", ",").replace("\u0000", ".")
    return ("−" if value < 0 else "") + text


def figure(value: float, unit: str = "", german: bool = False, places: int | None = None) -> str:
    """A chart value with its unit: ``12.5 million passengers``, ``$2.8 billion`` (a unit starting with ``$`` goes
    first), ``58%``; German ``12,5 Mio. Fahrgäste``, ``58 %``."""
    shown = number(value, decimals([value]) if places is None else places, german)
    unit = unit.strip()
    if unit.startswith("$"):
        rest = unit[1:].strip()
        sign, digits = ("−", shown[1:]) if shown.startswith("−") else ("", shown)
        return f"{sign}${digits}" + (f" {rest}" if rest else "")
    if unit == "%":
        return f"{shown} %" if german else f"{shown}%"
    return f"{shown} {unit}" if unit else shown


def compact(value: float, unit: str = "", german: bool = False, places: int | None = None) -> str:
    """A value on the chart itself: only ``$`` and ``%`` stay with the number; the unit's words are the axis caption."""
    unit = unit.strip()
    if unit.startswith("$"):
        return figure(value, "$", german, places)
    return figure(value, "%" if unit == "%" else "", german, places)


def caption(unit: str) -> str:
    """The unit's words over the axis (``MILLION PASSENGERS``, ``$ BILLION``), or nothing for ``%``."""
    unit = unit.strip()
    return "" if unit in ("", "%") else unit.upper()


def figures(graphic: dict[str, Any], language: str = "en") -> list[str]:
    """The chart's figures as the film writes them, for the number check: each value with its unit, each table cell.
    Point labels (years, names) are not figures."""
    data = graphic.get("chart") if isinstance(graphic, dict) else None
    if not isinstance(data, dict):
        return []
    if data.get("style") == "table":
        return [cell for row in data.get("rows", []) for cell in row if cell]
    german = language == "de"
    return [figure(float(point["value"]), str(data.get("unit") or ""), german) for point in data.get("points", [])]


__all__ = ["CHART_STYLES", "ROUTE_MODES", "chart", "label_room", "compact", "caption", "figure", "figures", "route", "route_zoom",
           "straight_km"]
