"""Route maps (ADR-0070, #1193): a script's ``ROUTE`` drawn as a 5.5–8 s satellite map with the journey on it.

* Esri World Imagery tiles (the fly-in's source and tile folder, ``mapgen``) covering the 1920×1080 view at the
  largest zoom, at most 15, where every stop fits (``charts.route_zoom``); graded like the fly-in and drawn at half
  size. The stops sit a little below the middle of the frame, under the header.
* libass draws the rest:
  - the header: ROUTE // RAIL (ROUTE // BAHN), the title and, at the top right, the script's value;
  - the legs drawing themselves at an even speed: straight lines, an arc for a flight, dashed for a ship or a walk;
  - each stop's marker and name popping in as the line reaches it, the last stop in amber with a pulse;
  - the length of the straight legs from stop to stop, labelled as such (STRAIGHT-LINE ≈ 727 MI; in German
    LUFTLINIE ≈ 1.170 KM), and the imagery credit.

No routing or geocoding service is called: the stops are the script's own coordinates, and the legs are straight
because DubFlow does not know the road, track or sea lane between them.

Offline (no tiles at plan or render time) the same route is drawn on a dark chart with lines of latitude and
longitude, so a render never fails for want of a network.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Callable, Sequence

try:  # in the shipped runtime; the CI lanes that only plan have no numpy, and nothing here runs there
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]

from . import charts, graphics, mapgen
from .graphics import HEIGHT, WIDTH, colour, drawing, escape, event, rect

MIN_SECONDS, MAX_SECONDS = 5.5, 8.0
LENGTHS = (7.0, 6.5, 7.5, 6.0, MAX_SECONDS, MIN_SECONDS)
MAX_ROUTES = 3
TILE = charts.TILE
# Where the middle of the stops lands in the frame: below the header.
CENTRE_X, CENTRE_Y = WIDTH / 2, 620
TEAL, AMBER, WHITE, DARK = "#5FE3D8", "#FAC822", "#FFFFFF", "#0B101B"
SHADE = mapgen.SHADE
# How far a flight's arc bows out, as a share of the leg.
ARC = 0.18
WORDS = {
    "en": {"route": "ROUTE", "modes": {"road": "ROAD", "rail": "RAIL", "ship": "SEA", "flight": "AIR", "walk": "ON FOOT"},
           "length": "STRAIGHT-LINE ≈ {} MI", "chart": "VECTOR CHART  //  OFFLINE"},
    "de": {"route": "ROUTE", "modes": {"road": "STRASSE", "rail": "BAHN", "ship": "SEEWEG", "flight": "FLUG", "walk": "ZU FUSS"},
           "length": "LUFTLINIE ≈ {} KM", "chart": "VEKTORKARTE  //  OFFLINE"},
}


def view(stops: Sequence[dict[str, Any]]) -> tuple[int, float, float]:
    """(zoom, left, top): the zoom and the frame's top-left corner in that zoom's world pixels."""
    zoom = charts.route_zoom(stops)
    if zoom is None:
        raise ValueError("the route does not fit one map")
    points = [charts.pixel(float(stop["lat"]), float(stop["lng"]), zoom) for stop in stops]
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return zoom, (min(xs) + max(xs)) / 2 - CENTRE_X, (min(ys) + max(ys)) / 2 - CENTRE_Y


def positions(stops: Sequence[dict[str, Any]]) -> list[tuple[float, float]]:
    """Each stop's place in the 1920×1080 frame."""
    zoom, left, top = view(stops)
    return [(x - left, y - top) for x, y in (charts.pixel(float(stop["lat"]), float(stop["lng"]), zoom) for stop in stops)]


def tiles(stops: Sequence[dict[str, Any]]) -> tuple[int, int, int, list[tuple[int, int, int | None, int | None]]]:
    """(zoom, first column, first row, [(column, row, x, y)]) of the tiles under the frame. ``x`` wraps around the
    world; ``x`` and ``y`` are None above the north or below the south edge of the map."""
    zoom, left, top = view(stops)
    count = 2 ** zoom
    first_x, first_y = math.floor(left / TILE), math.floor(top / TILE)
    last_x, last_y = math.floor((left + WIDTH - 1) / TILE), math.floor((top + HEIGHT - 1) / TILE)
    found = []
    for row, y in enumerate(range(first_y, last_y + 1)):
        for column, x in enumerate(range(first_x, last_x + 1)):
            inside = 0 <= y < count
            found.append((column, row, x % count if inside else None, y if inside else None))
    return zoom, first_x, first_y, found


def fetch_tiles(route: dict[str, Any], folder: Path, fetch: mapgen.Fetch | None = None, *,
                cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """Every tile under the route's frame into ``folder`` (the fly-in's: fetched once); {zoom: tiles present} and
    whether the satellite picture can be drawn (three quarters of the tiles on the map)."""
    fetch = fetch or mapgen._http
    zoom, _, _, found = tiles(route["stops"])
    wanted = [(x, y) for _, _, x, y in found if x is not None]
    present = misses = 0
    offline = False
    for x, y in wanted:
        path = folder / str(zoom) / f"{x}_{y}.jpg"
        if path.is_file() and path.stat().st_size > 0:
            present += 1
            continue
        if offline or cancelled():
            continue
        try:
            data = fetch(mapgen.TILE_URL.format(z=zoom, y=y, x=x), mapgen.TIMEOUT)
        except Exception:  # noqa: BLE001 (no network, a refused tile: the map falls back, never fails)
            misses += 1
            offline = misses >= mapgen.GIVE_UP and present == 0
            continue
        if not data.startswith(b"\xff\xd8"):
            continue
        misses = 0
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".partial")
        partial.write_bytes(data)
        partial.replace(path)
        present += 1
    return {"tiles": {str(zoom): present}, "satellite": bool(wanted) and present >= len(wanted) * 3 // 4}


def mosaic_argv(ffmpeg: Path, folder: Path, route: dict[str, Any], output: Path) -> list[str] | None:
    """One FFmpeg call: the tiles stacked (dark where one is missing), cut to the frame and halved, as raw RGB."""
    zoom, first_x, first_y, found = tiles(route["stops"])
    _, left, top = view(route["stops"])
    argv = [str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error", "-y"]
    graph, labels, layout, have = [], [], [], 0
    for index, (column, row, x, y) in enumerate(found):
        path = folder / str(zoom) / f"{x}_{y}.jpg" if x is not None else None
        if path is not None and path.is_file() and path.stat().st_size > 0:
            argv += ["-i", str(path)]
            have += 1
        else:
            argv += ["-f", "lavfi", "-i", f"color=c=0x0b141a:s={TILE}x{TILE}:d=1"]
        graph.append(f"[{index}:v]scale={TILE}:{TILE},format=rgb24,setsar=1[t{index}]")
        labels.append(f"[t{index}]")
        layout.append(f"{column * TILE}_{row * TILE}")
    if not have:
        return None
    # The frame is 1920 pixels wide, so it always spans several tiles.
    crop_x, crop_y = math.floor(left - first_x * TILE), math.floor(top - first_y * TILE)
    graph.append(f"{''.join(labels)}xstack=inputs={len(found)}:layout={'|'.join(layout)},"
                 f"crop={WIDTH}:{HEIGHT}:{crop_x}:{crop_y},scale={mapgen.DRAW_W}:{mapgen.DRAW_H}:flags=lanczos[out]")
    return argv + ["-filter_complex", ";".join(graph), "-map", "[out]", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24",
                   str(output)]


def satellite_picture(ffmpeg: Path, work: Path, route: dict[str, Any], run: Callable, cancelled: Callable[[], bool]) -> np.ndarray | None:
    """The graded frame (DRAW_W × DRAW_H) under the route, or None without tiles."""
    raw = work / "map" / "route-mosaic.rgb"
    argv = mosaic_argv(ffmpeg, mapgen.tile_folder(work), route, raw)
    if argv is None:
        return None
    raw.parent.mkdir(parents=True, exist_ok=True)
    try:
        run(argv, work, cancelled)
        data = np.frombuffer(raw.read_bytes(), dtype=np.uint8)
    except Exception:  # noqa: BLE001 (a broken tile: drawn as the offline chart)
        return None
    finally:
        raw.unlink(missing_ok=True)
    if data.size != mapgen.DRAW_W * mapgen.DRAW_H * 3:
        return None
    picture = mapgen.grade(data.reshape(mapgen.DRAW_H, mapgen.DRAW_W, 3))
    return np.clip(picture * graphics.vignette(0.5, mapgen.DRAW_W, mapgen.DRAW_H), 0, 255).astype(np.uint8)


def chart_picture() -> np.ndarray:
    """The offline chart: dark blue-black, a faint glow in the middle; the graticule comes from the ASS."""
    ys = (np.arange(mapgen.DRAW_H, dtype=np.float32) - mapgen.DRAW_H / 2)[:, None]
    xs = (np.arange(mapgen.DRAW_W, dtype=np.float32) - mapgen.DRAW_W / 2)[None, :]
    glow = np.clip(1 - np.sqrt(xs ** 2 + ys ** 2) / (mapgen.DRAW_W / 2), 0, 1)[:, :, None]
    base = graphics.solid("#060D13") + glow * (graphics.solid("#10262E") - graphics.solid("#060D13"))
    return np.clip(base, 0, 255).astype(np.uint8)


# ---- the drawing -------------------------------------------------------------------------------------------------

def _path(points: Sequence[tuple[float, float]], mode: str) -> tuple[list[tuple[float, float]], list[int]]:
    """The line through the stops (each flight leg an arc of 24 steps) and where each stop is on it."""
    if mode != "flight":
        return list(points), list(range(len(points)))
    path, marks = [points[0]], [0]
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        length = math.hypot(bx - ax, by - ay)
        # Bowed towards the top of the frame (the normal with a negative y), like a flight path on a flat map.
        nx, ny = (by - ay, ax - bx) if ax <= bx else (ay - by, bx - ax)
        scale = ARC * length / (math.hypot(nx, ny) or 1.0)
        cx, cy = (ax + bx) / 2 + nx * scale, (ay + by) / 2 + ny * scale
        for step in range(1, 25):
            t = step / 24
            path.append(((1 - t) ** 2 * ax + 2 * (1 - t) * t * cx + t * t * bx, (1 - t) ** 2 * ay + 2 * (1 - t) * t * cy + t * t * by))
        marks.append(len(path) - 1)
    return path, marks


def distance_text(stops: Sequence[dict[str, Any]], language: str) -> str:
    """The straight legs' length: miles for an English film, km for a German one."""
    km = charts.straight_km(stops)
    if language == "de":
        return WORDS["de"]["length"].format(charts.number(km, 1 if km < 10 else 0, True))
    miles = km / charts.KM_PER_MILE
    return WORDS["en"]["length"].format(charts.number(miles, 1 if miles < 10 else 0, False))


def graticule(stops: Sequence[dict[str, Any]], seconds: float) -> list[str]:
    """Lines of latitude and longitude over the offline chart, every 0.1° to 30° so that 4–8 cross the frame."""
    zoom, left, top = view(stops)
    world = TILE * 2 ** zoom
    span = WIDTH / world * 360
    step = next((value for value in (0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30) if span / value <= 8), 30)
    lines = []
    lng = math.ceil((left / world * 360 - 180) / step) * step
    while (lng + 180) / 360 * world - left <= WIDTH:
        lines.append(rect((lng + 180) / 360 * world - left, 0, 1, HEIGHT))
        lng += step
    north = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * max(0.0, top) / world))))
    lat = math.floor(min(85.0, north) / step) * step
    while lat > -85:
        y = charts.pixel(lat, 0.0, zoom)[1] - top
        if y > HEIGHT:
            break
        if y >= 0:
            lines.append(rect(0, y, WIDTH, 1))
        lat -= step
    return [event(0, seconds, drawing(" ".join(lines), f"\\an7\\pos(0,0)\\1c{colour(TEAL)}\\1a&HC8&\\fad(300,200)"), layer=1)] if lines else []


def _labels(points: Sequence[tuple[float, float]], names: Sequence[str]) -> list[tuple[int, int, int]]:
    """(alignment, x, y) of each stop's name: beside its marker, away from the legs that meet there and inside the
    frame, moved above or below one that would cover a name already placed."""
    placed: list[tuple[float, float, float, float]] = []
    out = []
    for index, ((x, y), name) in enumerate(zip(points, names)):
        width, height = 0.55 * 34 * len(name) + 10, 44
        # Which way the legs leave this stop, left or right: the name goes the other way.
        pull = sum((nx - x) / (math.hypot(nx - x, ny - y) or 1.0)
                   for nx, ny in (points[other] for other in (index - 1, index + 1) if 0 <= other < len(points)))
        right = (pull <= 0 and x + 22 + width <= WIDTH - 60) or x - 22 - width < 60
        choices = [(4 if right else 6, x + 22 if right else x - 22, y), (1 if right else 3, x + 14 if right else x - 14, y - 16),
                   (7 if right else 9, x + 14 if right else x - 14, y + 16)]
        for align, lx, ly in choices:
            left_edge = lx if align in (1, 4, 7) else lx - width
            top_edge = {4: ly - height / 2, 6: ly - height / 2, 1: ly - height, 3: ly - height, 7: ly, 9: ly}[align]
            box = (left_edge, top_edge, left_edge + width, top_edge + height)
            if not any(box[0] < other[2] and other[0] < box[2] and box[1] < other[3] and other[1] < box[3] for other in placed):
                break
        placed.append(box)
        out.append((align, round(lx), round(ly)))
    return out


def route_ass(route: dict[str, Any], seconds: float, *, satellite: bool) -> str:
    """The route's HUD, line, stops and readouts, worded in the film's language."""
    language = "de" if route.get("language") == "de" else "en"
    words = WORDS[language]
    stops = route["stops"]
    mode = route.get("mode") if route.get("mode") in charts.ROUTE_MODES else "road"
    points = positions(stops)
    rows: list[str] = []
    if not satellite:
        rows += graticule(stops, seconds)
    # A soft dark band behind the header keeps it legible over bright ground.
    rows.append(event(0, seconds, drawing(rect(0, -40, WIDTH, 260), f"\\an7\\pos(0,0)\\1c&H000000&\\1a&H70&\\blur40\\fad(300,200)"), layer=1))
    rows.append(event(0.05, seconds, f"{{\\an7\\pos(120,44)\\fs24\\1c{colour(TEAL)}{SHADE}\\fad(200,150)}}{words['route']}  //  "
                                     f"{words['modes'][mode]}", "Mono", 4))
    title = str(route.get("title") or "").upper() or f"{stops[0]['name']} → {stops[-1]['name']}".upper()
    value = str(route.get("value") or "")
    size = 44 if value and len(title) > 30 else 56
    rows.append(event(0.12, seconds, f"{{\\an7\\pos(120,80)\\fs{size}{SHADE}\\fad(250,150)}}{escape(title)}", "Head", 4))
    rows.append(event(0.15, seconds, drawing(rect(0, 0, 90, 5), f"\\an7\\pos(120,156)\\1c{colour(AMBER)}\\fscx0\\t(150,600,\\fscx100)"), layer=4))
    if value:
        rows.append(event(0.5, seconds, f"{{\\an9\\pos({WIDTH - 120},74)\\fs64\\1c{colour(AMBER)}{SHADE}\\fad(250,150)}}{escape(value)}", "Head", 4))
    path, marks = _path(points, mode)
    start = 0.9
    finish = max(start + 1.5, seconds - 1.8)
    dashed = mode in ("ship", "walk")
    glow, _ = graphics.pen(path, start, finish, seconds, 18, f"\\1c{colour(AMBER)}\\1a&HB0&\\blur6", dashed=dashed, layer=2)
    line, reached = graphics.pen(path, start, finish, seconds, 7, f"\\1c{colour(AMBER)}\\blur0.6", dashed=dashed, layer=3)
    rows += glow + line
    labels = _labels(points, [stop["name"] for stop in stops])
    for index, ((x, y), stop, (align, lx, ly)) in enumerate(zip(points, stops, labels)):
        at = start - 0.3 if index == 0 else reached[marks[index]]
        last = index == len(stops) - 1
        rows.append(event(at, seconds, drawing(graphics.circle(13 if last else 10, x, y),
                                               f"\\an7\\pos(0,0)\\1c{colour(AMBER if last else WHITE)}\\3c{colour(DARK)}\\bord3\\fad(120,0)"), layer=4))
        rows.append(event(at + 0.05, seconds, f"{{\\an{align}\\pos({lx},{ly})\\fs34\\b1{SHADE}\\fad(200,150)}}{escape(stop['name'])}", "Body", 4))
        if last:
            pulse = f"\\an5\\pos({x:.0f},{y:.0f})\\1a&HFF&\\3c{colour(AMBER)}\\bord3\\t(0,700,\\fscx320\\fscy320\\3a&HFF&)"
            rows.append(event(at, min(seconds, at + 0.7), drawing(graphics.circle(16), pulse), layer=4))
    rows.append(event(finish, seconds, f"{{\\an1\\pos(120,{HEIGHT - 64})\\fs34\\1c{colour(AMBER)}{SHADE}\\fad(300,150)}}"
                                       f"{escape(distance_text(stops, language))}", "Mono", 4))
    credit = mapgen.CREDIT if satellite else (words["chart"] + "  ·  " + mapgen.HUD_WORDS[language]["coordinates"])
    rows.append(event(0.5, seconds, f"{{\\an3\\pos({WIDTH - 96},{HEIGHT - 18})\\fs22\\1c&HC0C8C8&{SHADE}\\fad(300,200)}}{escape(credit)}", "Mono", 4))
    return graphics.ass_head() + "".join(rows)


def build(ffmpeg: Path, work: Path, route: dict[str, Any], frames: int, run: Callable, cancelled: Callable[[], bool], *,
          fetch: mapgen.Fetch | None = None) -> tuple[graphics.FrameSource, str, dict[str, Any]]:
    """The frames, the HUD file name (in ``work``) and a description of what was drawn, for one route slice. A route
    with ``look: chart`` (the plan option ``route_look``, #1202) is the vector chart, with no tiles fetched."""
    if route.get("look") == "chart":
        state: dict[str, Any] = {"tiles": {}, "satellite": False}
    else:
        state = fetch_tiles(route, mapgen.tile_folder(work), fetch, cancelled=cancelled)
    picture = satellite_picture(ffmpeg, work, route, run, cancelled) if state["satellite"] else None
    satellite = picture is not None
    name = "route-hud.ass"
    (work / name).write_text(route_ass(route, frames / graphics.FPS, satellite=satellite), encoding="utf-8")
    still = picture if satellite else chart_picture()
    return graphics.frames_of(lambda index: still, frames), name, {"satellite": satellite, "tiles": state["tiles"]}


def placement(slot: float, minimum: float) -> tuple[float, float] | None:
    """(offset, length) of the map in a scene's slot: it opens the scene; footage after it makes a whole slice."""
    for length in LENGTHS:
        for before in (0.0, minimum, 2.2, 2.6, 3.0):
            after = slot - before - length
            if (before == 0.0 or before >= minimum) and (abs(after) < 1e-6 or after >= minimum):
                return before, length
    if MIN_SECONDS <= slot <= MAX_SECONDS + 1e-6:
        return 0.0, slot
    return None


def select(scenes: Sequence[dict[str, Any]], most: int = MAX_ROUTES) -> dict[int, dict[str, Any]]:
    """{scene index: route} for the first ``most`` (``MAX_ROUTES``, or the project's plan option, #1202) scenes
    (narration order) whose graphic is a drawable ROUTE and whose slot holds at least ``MIN_SECONDS``."""
    chosen: dict[int, dict[str, Any]] = {}
    for index, scene in enumerate(scenes):
        graphic = scene.get("on_screen_graphic")
        data = graphic.get("route") if isinstance(graphic, dict) and graphic.get("type") == "ROUTE" else None
        if not isinstance(data, dict) or float(scene.get("slot") or 0.0) < MIN_SECONDS or len(chosen) >= most:
            continue
        stops = data.get("stops") or []
        if len(stops) < charts.MIN_STOPS or charts.route_zoom(stops) is None:
            continue
        chosen[index] = {"kind": "route", "mode": data.get("mode") or "road", "stops": stops,
                         "title": str(graphic.get("title") or ""), "value": str(graphic.get("value") or "")}
    return chosen


__all__ = ["MAX_ROUTES", "build", "distance_text", "fetch_tiles", "placement", "positions", "route_ass", "select", "tiles", "view"]
