"""Data slides (Tier-3): a full-screen "engineering blueprint" for the film's key figures.

Explaining a loss per pig or a market share over yet another shot of pens is
weak and burns source footage. So up to four scenes per film whose number card
says something comparable become a 3.5–4.5 s slide instead of footage, mostly
in the Problem and Verdict acts (a pattern interrupt where viewers drift):

* ``compare`` — two amounts in the card ("cost $238, price $168"): two bars,
  the larger in red, the gap between them called out;
* ``share`` — a percentage ("58%"): a 10×10 grid filling up to it;
* ``scale`` — a count of a familiar thing ("about 150 American football
  fields", "about 60 truckloads"): that many little silhouettes appearing;
* ``figure`` — a big sum of money ("$560 million"): the number counting up;
* ``measure`` — any other figure a titled card puts first (#1295: "1,208 m", "2,000 t", "350 m", "91"; a script's
  ``g:`` line): the number counting up with its unit, ranked after the other kinds.

The picture is a dark blue-black canvas (``#0B101B``) with a faint CAD grid
drifting across it and the scene's own footage blurred behind at 15 %; bars,
icons and text are drawn by libass and animate in. The scene's number card is
not drawn over the slide (the slide is the card).

Since ADR-0070 a script's own ``CHART`` (a line, bars or a table of figures
from the sources, ``chartslides``) is a 5–7.5 s slide too, placed before the
slides made from number cards, and a longer film gets more slides: 4 up to
5 minutes of narration, one more for every full 75 s after that, at most 10, at
most half of them in one act.
"""
from __future__ import annotations

import math
import re
from typing import Any, Sequence

try:  # in the shipped runtime; the CI lanes that only plan have no numpy, and nothing here runs there
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]

from . import charts, chartslides, graphics, textfit
from .graphics import FPS, HEIGHT, WIDTH, colour, drawing, escape, event, rect

KINDS = ("compare", "share", "scale", "figure", "measure")
CHART_KINDS = charts.CHART_STYLES
MIN_SECONDS, MAX_SECONDS, SECONDS = 3.5, 4.5, 4.0
# A chart takes longer to read than one figure.
CHART_MIN, CHART_MAX = 5.0, 7.5
CHART_LENGTHS = (6.5, 7.0, 6.0, 7.5, 5.5, CHART_MIN)
MAX_SLIDES = 4
PER_ACT = 2
# Longer films get more slides (ADR-0070): one more for every full EXTRA_EVERY seconds past SHORT_FILM, at most MOST_SLIDES.
SHORT_FILM, EXTRA_EVERY, MOST_SLIDES = 300.0, 75.0, 10
# A film dense with figures may have one slide for every SPEC_PER_SLIDE spec sentences (#1258, ``spec``: two or more
# numbers), up to SPEC_MOST, when that is more than its length gives.
SPEC_PER_SLIDE, SPEC_MOST = 2, 20
SCORES = {"compare": 4.0, "share": 3.0, "scale": 3.0, "figure": 1.5, "measure": 1.0}
# A measure's value (#1295): a figure and its unit in at most MEASURE_CHARS characters; a year alone is not one.
MEASURE_CHARS = 24
_YEAR = re.compile(r"^(?:1[89]|20)\d\d$")
ACT_BONUS = {"PROBLEM": 1.5, "CRITICAL_EVALUATION": 1.5}
BACKGROUND = "#0B101B"
# The big number fades in and out once, in ms, over its whole count (#1311).
NUMBER_FADE = (150, 150)
RED, GREY, TEAL, AMBER, WHITE = "#E5484D", "#8A94A6", "#5FE3D8", "#FAC822", "#FFFFFF"
DRAW_W, DRAW_H = WIDTH // 2, HEIGHT // 2
BACKDROP = 0.15

_MONEY = re.compile(r"\$\s?(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?:\s*(million|billion|thousand|bn|m|k)\b)?", re.I)
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent\b)", re.I)
_COUNT = re.compile(r"^(?:about|roughly|nearly|almost|over|more than|≈|~)?\s*(\d[\d,]*(?:\.\d+)?)\s+([A-Za-z][A-Za-z' -]{2,39})$", re.I)
_SCALE = {"million": 1e6, "m": 1e6, "billion": 1e9, "bn": 1e9, "thousand": 1e3, "k": 1e3}
_FILLER = {"about", "roughly", "around", "nearly", "almost", "a", "an", "the", "for", "of", "at", "and", "to", "is", "was"}
# A German film's cards (#1184): "2,8 Mrd. €", "12.000 Tonnen", "58 %", "etwa 40 Fußballfelder".
_DE_NUMBER = r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?"
_MONEY_DE = re.compile(rf"(?<![\d.,])({_DE_NUMBER})\s*(Tausend|Tsd\.|Millionen|Million|Mio\.|Milliarden|Milliarde|Mrd\.|"
                       r"Billionen|Billion|Bio\.)?\s*(€|Euro\b|EUR\b|US-Dollar\b|Dollar\b|USD\b|\$|Yuan\b)", re.I)
_PERCENT_DE = re.compile(r"(\d+(?:,\d+)?)\s*(?:%|Prozent\b)", re.I)
_COUNT_DE = re.compile(rf"^(?:etwa|rund|ungefähr|fast|knapp|über|mehr als|ca\.|≈|~)?\s*({_DE_NUMBER})\s+"
                       r"([A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß' -]{2,39})$", re.I)
_SCALE_DE = {"tausend": 1e3, "tsd.": 1e3, "million": 1e6, "millionen": 1e6, "mio.": 1e6, "milliarde": 1e9,
             "milliarden": 1e9, "mrd.": 1e9, "billion": 1e12, "billionen": 1e12, "bio.": 1e12}
_FILLER_DE = {"etwa", "rund", "ungefähr", "fast", "knapp", "ein", "eine", "einen", "der", "die", "das", "den", "für", "von",
              "bei", "und", "zu", "ist", "war", "je", "pro", "ca"}
_ABOUT_DE = ("etwa ", "Etwa ", "rund ", "Rund ", "ungefähr ", "Ungefähr ", "ca. ", "Ca. ")
# The slide's kind on its header: DATA  //  COMPARE, DATEN  //  VERGLEICH.
HEADER = {"en": ("DATA", {**{kind: kind.upper() for kind in KINDS}, "measure": "FIGURE", "line": "TREND", "bar": "OVERVIEW",
                           "table": "SPECS"}),
          "de": ("DATEN", {"compare": "VERGLEICH", "share": "ANTEIL", "scale": "GRÖSSENORDNUNG", "figure": "KENNZAHL",
                           "measure": "KENNZAHL",
                           "line": "VERLAUF", "bar": "ÜBERSICHT", "table": "ECKDATEN"})}


def _number(text: str, german: bool) -> float:
    return float(text.replace(".", "").replace(",", ".")) if german else float(text.replace(",", ""))


def _amount(match: re.Match[str], german: bool = False) -> float:
    scales = _SCALE_DE if german else _SCALE
    return _number(match.group(1), german) * scales.get((match.group(2) or "").casefold(), 1.0)


def _label_before(text: str, position: int, german: bool = False) -> str:
    if german:
        words = [word for word in re.findall(r"[A-Za-zÄÖÜäöüß][\wÄÖÜäöüß'-]*", text[:position])[-3:]
                 if word.casefold() not in _FILLER_DE]
        # German nouns keep their own capitals ("US-Dollar"), so only the first letter is raised.
        return (words[-1][:1].upper() + words[-1][1:]) if words else ""
    words = [word for word in re.findall(r"[A-Za-z][A-Za-z'-]*", text[:position])[-3:] if word.casefold() not in _FILLER]
    return (words[-1] if words else "").capitalize()


def classify(graphic: Any, narration: str = "", language: str = "en") -> dict[str, Any] | None:
    """The slide a number card makes, or None when it is not a comparable figure. A German film's card is read in
    German format and its slide is marked ``"language": "de"`` (an English slide has no such key)."""
    if not isinstance(graphic, dict) or graphic.get("type") == "LOWER_THIRD":
        return None
    title, value, subtext = (str(graphic.get(key) or "").strip() for key in ("title", "value", "subtext"))
    german = language == "de"
    # As the script keeps them (title and value 60 characters, subtext 120): the slide wraps and sets them smaller (#1269).
    base = {"title": title, "value": value, "subtext": subtext, **({"language": "de"} if german else {})}
    data = graphic.get("chart")
    if graphic.get("type") == "CHART" and isinstance(data, dict) and data.get("style") in CHART_KINDS:
        # The script's own chart (ADR-0070): drawn as it is, the figures checked with the script.
        return {"kind": data["style"], **base, **{key: item for key, item in data.items() if key != "style"}}
    if not value:
        return None
    money_re, percent_re, count_re = (_MONEY_DE, _PERCENT_DE, _COUNT_DE) if german else (_MONEY, _PERCENT, _COUNT)
    amounts = list(money_re.finditer(subtext))
    if len(amounts) >= 2:
        items = [{"label": _label_before(subtext, match.start(), german) or f"{'Posten' if german else 'Item'} {index + 1}",
                  "amount": _amount(match, german), "text": match.group(0).strip()}
                 for index, match in enumerate(amounts[:2])]
        if all(item["amount"] > 0 for item in items) and items[0]["amount"] != items[1]["amount"]:
            return {"kind": "compare", **base, "items": items}
    percent = percent_re.search(value)
    if percent and 0 < _number(percent.group(1), german) <= 100:
        return {"kind": "share", **base, "percent": _number(percent.group(1), german)}
    count = count_re.match(subtext)
    if count:
        number = _number(count.group(1), german)
        unit = count.group(2).strip().rstrip(".")
        joining = {"bis", "oder", "und", "pro", "je", "von", "mal"} if german else {"to", "or", "and", "per", "of"}
        if unit.casefold().split()[0] in joining:
            return None
        if (number >= 2 and number <= 300 and number == int(number)) or (1 < number <= 12):
            return {"kind": "scale", **base, "count": number, "unit": unit, "icon": icon_for(unit)}
    money = money_re.search(value)
    if money and _amount(money, german) >= 1e6:
        return {"kind": "figure", **base}
    if (graphic.get("type", "METRIC_CALLOUT") == "METRIC_CALLOUT" and title and not money and len(value) <= MEASURE_CHARS
            and re.search(r"\d", value)
            and not _YEAR.match(re.sub(r"\s", "", value))):
        return {"kind": "measure", **base}
    return None


def icon_for(unit: str) -> str:
    words = unit.casefold()
    if "field" in words or "pitch" in words or "court" in words or "feld" in words or "platz" in words:
        return "field"
    if ("truck" in words or "lorry" in words or "load" in words or "lkw" in words or "lastwagen" in words
            or "laster" in words or "ladung" in words):
        return "truck"
    if "elephant" in words or "whale" in words or "bus" in words or "car" in words:
        return "block"
    return "block"


def max_slides(seconds: float, spec: int = 0) -> int:
    """How many slides a film of ``seconds`` narration may show: 4 up to 5 minutes, one more for every full 75 s
    after that, at most 10; or one for every 2 of its ``spec`` sentences (#1258), at most 20, when that is more."""
    by_length = min(MOST_SLIDES, MAX_SLIDES + int(max(0.0, seconds - SHORT_FILM) // EXTRA_EVERY))
    return max(by_length, min(SPEC_MOST, max(0, int(spec)) // SPEC_PER_SLIDE))


def per_act(most: int) -> int:
    """At most half of a film's slides (and at least 2) in one act."""
    return max(PER_ACT, (most + 1) // 2)


def select(scenes: Sequence[dict[str, Any]], avoid: Sequence[int] = (), language: str = "en", *, most: int | None = None,
           cards: bool = True) -> dict[int, dict[str, Any]]:
    """{scene index: slide}: ``max_slides`` of the film's length (the scenes' slots added up), ``per_act`` of that in
    one act. The script's own charts come first, in narration order, in any scene but those in ``avoid``. Slides
    from number cards fill the rest, best first, never next to another slide or to ``avoid``.

    ``scenes`` are in narration order with ``chapter_type``, ``on_screen_graphic``, ``narration_text``, ``slot`` and
    ``spec`` (how many of its sentences carry two or more numbers, #1258): card slides go to scenes with 2 or more
    first. The project's plan options (#1202) may set ``most`` instead of the film's, and turn the card slides off
    (``cards``).
    """
    if most is None:
        most = max_slides(sum(float(scene.get("slot") or 0.0) for scene in scenes),
                          sum(int(scene.get("spec") or 0) for scene in scenes))
    act_most = per_act(most)
    chosen: dict[int, dict[str, Any]] = {}
    acts: dict[str, int] = {}
    blocked = set(avoid)
    ranked = []
    for index, scene in enumerate(scenes):
        slide = classify(scene.get("on_screen_graphic"), str(scene.get("narration_text") or ""), language)
        slot = float(scene.get("slot") or 0.0)
        if slide is None:
            continue
        if slide["kind"] in CHART_KINDS:
            act = str(scene.get("chapter_type"))
            if slot >= CHART_MIN and index not in avoid and len(chosen) < most and acts.get(act, 0) < act_most:
                chosen[index] = slide
                acts[act] = acts.get(act, 0) + 1
                blocked.add(index)
            continue
        if slot < MIN_SECONDS or not cards:
            continue
        score = SCORES[slide["kind"]] + ACT_BONUS.get(str(scene.get("chapter_type")), 0.0)
        if slide["kind"] == "scale" and (slide["count"] != int(slide["count"]) or slide["count"] < 6):
            # "1.7 elephants" is a weak picture: a few icons say less than a bar chart or a big number.
            score -= 1.0
        dense = int(scene.get("spec") or 0) >= SPEC_PER_SLIDE
        ranked.append((not dense, -score, index, slide))
    for _, _, index, slide in sorted(ranked, key=lambda item: (item[0], item[1], item[2])):
        act = str(scenes[index].get("chapter_type"))
        if len(chosen) >= most or acts.get(act, 0) >= act_most or {index - 1, index, index + 1} & blocked:
            continue
        chosen[index] = slide
        acts[act] = acts.get(act, 0) + 1
        blocked.add(index)
    return dict(sorted(chosen.items()))


def placement(slot: float, minimum: float, kind: str = "") -> tuple[float, float] | None:
    """(offset, length) of a slide in a scene's slot: it opens the scene; footage before or after makes a whole slice.
    A chart (``kind`` line, bar or table) lasts 5–7.5 s, a slide from a number card 3.5–4.5 s."""
    chart = kind in CHART_KINDS
    lengths, low, high = (CHART_LENGTHS, CHART_MIN, CHART_MAX) if chart else ((SECONDS, MAX_SECONDS, 3.8, 4.2, MIN_SECONDS), MIN_SECONDS, MAX_SECONDS)
    for length in lengths:
        for before in (0.0, minimum, 2.2, 2.6, 3.0):
            after = slot - before - length
            if (before == 0.0 or before >= minimum) and (abs(after) < 1e-6 or after >= minimum):
                return before, length
    if low <= slot <= high + 1e-6:
        return 0.0, slot
    return None


# ---- drawing ----------------------------------------------------------------------------------------------------

def backdrop(footage: np.ndarray | None) -> np.ndarray:
    """The still canvas (DRAW_W × DRAW_H): blue-black, the scene's footage blurred behind at 15 %, a vignette."""
    canvas = np.broadcast_to(graphics.solid(BACKGROUND), (DRAW_H, DRAW_W, 3)).astype(np.float32)
    if footage is not None:
        small = graphics.resize(footage, DRAW_W // 4, DRAW_H // 4)
        soft = graphics.resize(graphics.box_blur(small, 3), DRAW_W, DRAW_H)
        luma = soft @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
        tinted = luma[..., None] * np.array([0.55, 0.75, 1.0], dtype=np.float32)
        canvas = canvas * (1 - BACKDROP) + tinted * BACKDROP
    canvas = canvas * graphics.vignette(0.35, DRAW_W, DRAW_H)
    return np.clip(canvas, 0, 255).astype(np.uint8)


def _grid(seconds: float, bar: int) -> list[str]:
    """The CAD grid: fine lines every 48 px, strong every 240 px, drifting slowly down and right."""
    fine, strong = [], []
    for x in range(0, WIDTH + 481, 48):
        (strong if x % 240 == 0 else fine).append(rect(x, 0, 1 if x % 240 else 2, HEIGHT + 480))
    for y in range(0, HEIGHT + 481, 48):
        (strong if y % 240 == 0 else fine).append(rect(0, y, WIDTH + 480, 1 if y % 240 else 2))
    move = f"\\move(-240,-240,-204,-216,0,{int(seconds * 1000)})"
    return [event(0, seconds, drawing(" ".join(fine), f"\\an7{move}\\1c{colour(TEAL)}\\1a&HEE&\\fad(200,150)"), layer=1),
            event(0, seconds, drawing(" ".join(strong), f"\\an7{move}\\1c{colour(TEAL)}\\1a&HD8&\\fad(200,150)"), layer=1)]


def _german(slide: dict[str, Any]) -> bool:
    return slide.get("language") == "de"


def _header(slide: dict[str, Any], seconds: float, top: int) -> list[str]:
    data, kinds = HEADER["de" if _german(slide) else "en"]
    title = slide["title"].upper() or slide["value"]
    # A chart's value sits at the top right (ADR-0070): a long title beside it is set smaller, and kept short of it.
    beside = slide["kind"] in CHART_KINDS and slide["title"] and slide["value"]
    size = 44 if beside and len(title) > 30 else 56
    value = textfit.width(slide["value"], 64, bold=True) if beside else 0.0
    text, size = graphics.fit_text(title, size, WIDTH - 240 - (min(value, chartslides.VALUE_ROOM) + 60 if beside else 0), lines=1,
                                   smallest=0.6, bold=True)
    rows = [event(0.05, seconds, f"{{\\an7\\pos(120,{top})\\fs24\\1c{colour(TEAL)}\\fad(200,150)}}{data}  //  {escape(kinds[slide['kind']])}", "Mono", 4),
            event(0.12, seconds, f"{{\\an7\\pos(120,{top + 36})\\fs{size}\\fad(250,150)\\move(120,{top + 52},120,{top + 36},0,350)}}{text}", "Head", 4)]
    rows.append(event(0.15, seconds, drawing(rect(0, 0, 90, 5), f"\\an7\\pos(120,{top + 112})\\1c{colour(AMBER)}\\fscx0\\t(150,600,\\fscx100)"), layer=4))
    return rows


def _bar(x: int, base: int, width: int, height: int, fill: str, start: float, end: float, grow: float = 0.75) -> str:
    """A bar standing on ``base``, growing up from zero."""
    tags = f"\\an1\\pos({x},{base})\\1c{colour(fill)}\\fscy0\\t({int(start * 1000)},{int((start + grow) * 1000)},0.5,\\fscy100)"
    return event(0, end, drawing(rect(0, 0, width, max(2, height)), tags), layer=3)


def _compare(slide: dict[str, Any], seconds: float, top: int, bottom: int) -> list[str]:
    items = slide["items"]
    big = max(item["amount"] for item in items)
    base, tallest, width = bottom - 70, max(200, bottom - top - 330), 230
    rows: list[str] = []
    centres = (WIDTH // 2 - 230, WIDTH // 2 + 170)
    heights = []
    for index, (item, centre) in enumerate(zip(items, centres)):
        height = int(tallest * item["amount"] / big)
        heights.append(height)
        fill = RED if item["amount"] == big else GREY
        start = 0.35 + index * 0.25
        rows.append(_bar(centre - width // 2, base, width, height, fill, start, seconds))
        rows += graphics.count_up(start + 0.4, seconds, item["text"], centre - width // 2, base - height - 92, "Big", "\\fs76",
                                  german=_german(slide), fade=NUMBER_FADE)
        label, size = graphics.fit_text(item["label"].upper(), 34, 380)
        rows.append(event(start, seconds, f"{{\\an8\\pos({centre},{base + 14})\\fs{size}\\fad(200,150)}}{label}", "Body", 4))
    # The gap, called out beside the taller bar.
    gap_x = centres[1] + width // 2 + 60
    high, low = base - max(heights), base - min(heights)
    rows.append(event(1.35, seconds, drawing(rect(0, 0, 4, low - high) + " " + rect(-18, 0, 22, 4) + " " + rect(-18, low - high - 4, 22, 4),
                                             f"\\an7\\pos({gap_x},{high})\\1c{colour(RED)}\\fad(250,150)"), layer=4))
    room = WIDTH - 60 - (gap_x + 28)
    value, size = graphics.fit_text(slide["value"], 64, room, lines=1, smallest=0.6, bold=True)
    rows.append(event(1.45, seconds, f"{{\\an4\\pos({gap_x + 28},{(high + low) // 2})\\fs{size}\\1c{colour(RED)}\\fad(250,150)}}{value}", "Head", 4))
    if slide.get("title"):
        # German nouns keep their capitals ("Verlust pro Schwein").
        title, size = graphics.fit_text(slide["title"] if _german(slide) else slide["title"].lower(), 30, room, lines=3)
        rows.append(event(1.6, seconds, f"{{\\an7\\pos({gap_x + 28},{(high + low) // 2 + 40})\\fs{size}\\fad(250,150)}}{title}", "Body", 4))
    return rows


def _share(slide: dict[str, Any], seconds: float, top: int, bottom: int) -> list[str]:
    percent = float(slide["percent"])
    cell, gap = 34, 7
    size = 10 * cell + 9 * gap
    left, upper = 160, max(top + 150, (top + 150 + bottom - size) // 2)
    rows = [event(0.2, seconds, drawing(" ".join(rect(c * (cell + gap), r * (cell + gap), cell, cell) for r in range(10) for c in range(10)),
                                        f"\\an7\\pos({left},{upper})\\1c{colour(GREY)}\\1a&HC0&\\fad(250,150)"), layer=2)]
    filled = int(round(percent))
    for number in range(filled):
        # Fills from the bottom-left, row by row, like a gauge.
        r, c = 9 - number // 10, number % 10
        start = 0.45 + 1.3 * number / max(1, filled)
        rows.append(event(start, seconds, drawing(rect(0, 0, cell, cell), f"\\an7\\pos({left + c * (cell + gap)},{upper + r * (cell + gap)})\\1c{colour(AMBER)}\\fad(120,150)"), layer=3))
    text_x = left + size + 120
    rows += graphics.count_up(0.45, seconds, slide["value"], text_x, upper + 10, "Big", "\\fs190", seconds=1.3,
                              german=_german(slide), fade=NUMBER_FADE)
    if slide.get("subtext"):
        text, size = graphics.fit_text(slide["subtext"], 44, WIDTH - 120 - text_x)
        rows.append(event(1.2, seconds, f"{{\\an7\\pos({text_x},{upper + 240})\\fs{size}\\fad(250,150)}}{text}", "Body", 4))
    return rows


def _icon(kind: str, w: int, h: int) -> str:
    if kind == "field":
        return " ".join([rect(0, 0, w, h), ])
    if kind == "truck":
        return " ".join([rect(0, h * 0.15, w * 0.68, h * 0.6), rect(w * 0.72, h * 0.35, w * 0.28, h * 0.4),
                         graphics.circle(h * 0.13, w * 0.2, h * 0.86), graphics.circle(h * 0.13, w * 0.82, h * 0.86)])
    return rect(0, 0, w, h)


def _scale(slide: dict[str, Any], seconds: float, top: int, bottom: int) -> list[str]:
    count = float(slide["count"])
    whole = int(math.ceil(count))
    area_left, area_top = WIDTH // 2 - 60, top + 160
    area_w, area_h = WIDTH - 140 - area_left, bottom - 40 - area_top
    columns = max(1, int(math.ceil(math.sqrt(whole * area_w / area_h * 0.62))))
    rows_n = int(math.ceil(whole / columns))
    cell_w = min(area_w / columns, 200.0)
    cell_h = min(area_h / rows_n, cell_w * 0.62)
    icon_w, icon_h = max(6, int(cell_w * 0.82)), max(4, int(cell_h * 0.78))
    fill = TEAL if slide["icon"] != "truck" else AMBER
    rows: list[str] = []
    for number in range(whole):
        r, c = number // columns, number % columns
        x, y = int(area_left + c * cell_w), int(area_top + r * cell_h)
        start = 0.4 + 1.4 * number / max(1, whole)
        width = icon_w if number + 1 <= count + 1e-6 else max(2, int(icon_w * (count - int(count))))
        shape = _icon(slide["icon"], width, icon_h)
        tags = f"\\an7\\pos({x},{y})\\1c{colour(fill)}\\fad(120,150)"
        if slide["icon"] == "field":
            tags += "\\1a&H40&"
        rows.append(event(start, seconds, drawing(shape, tags), layer=3))
        if slide["icon"] == "field" and width > 10:
            rows.append(event(start, seconds, drawing(rect(width // 2, 2, 1, max(2, icon_h - 4)), f"\\an7\\pos({x},{y})\\1c&HFFFFFF&\\1a&H90&\\fad(120,150)"), layer=4))
    rows += graphics.count_up(0.4, seconds, slide["value"], 120, top + 190, "Big", "\\fs110", seconds=1.2,
                              german=_german(slide), fade=NUMBER_FADE)
    # "≈" says "about" ("etwa", "rund" in German).
    plain = slide["subtext"]
    for word in (_ABOUT_DE if _german(slide) else ("about ", "About ")):
        plain = plain.removeprefix(word)
    text, size = graphics.fit_text(f"≈ {plain}", 40, area_left - 180, lines=3)
    rows.append(event(1.0, seconds, f"{{\\an7\\pos(120,{top + 330})\\fs{size}\\1c{colour(fill)}\\fad(250,150)}}{text}", "Body", 4))
    return rows


def _figure(slide: dict[str, Any], seconds: float, top: int, bottom: int) -> list[str]:
    middle = (top + bottom) // 2
    rows = graphics.count_up(0.35, seconds, slide["value"], 120, middle - 110, "Big", "\\fs200", seconds=1.3,
                             german=_german(slide), fade=NUMBER_FADE)
    rows.append(event(0.3, seconds, drawing(rect(0, 0, WIDTH - 240, 8), f"\\an7\\pos(120,{middle + 120})\\1c{colour(AMBER)}\\fscx0\\t(300,1500,0.5,\\fscx100)"), layer=3))
    if slide.get("subtext"):
        text, size = graphics.fit_text(slide["subtext"], 44, WIDTH - 240)
        rows.append(event(1.1, seconds, f"{{\\an7\\pos(120,{middle + 150})\\fs{size}\\fad(250,150)}}{text}", "Body", 4))
    return rows


def slide_ass(slide: dict[str, Any], seconds: float, bar: int) -> str:
    top, bottom = bar + 44, HEIGHT - bar - 30
    rows = _grid(seconds, bar) + _header(slide, seconds, top)
    draw = {"compare": _compare, "share": _share, "scale": _scale, "figure": _figure, "measure": _figure,
            **chartslides.DRAW}[slide["kind"]]
    rows += draw(slide, seconds, top, bottom)
    return graphics.ass_head() + "".join(rows)


def frames(footage: np.ndarray | None, count: int) -> graphics.FrameSource:
    still = backdrop(footage)
    return graphics.frames_of(lambda index: still, count)


__all__ = ["CHART_KINDS", "KINDS", "classify", "frames", "max_slides", "placement", "select", "slide_ass"]
