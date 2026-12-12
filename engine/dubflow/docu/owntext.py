"""The film's own burned text (#1233, ADR-0075): where and when a render drew words, the film's language, and the
engine's English words that a German film must not show.

* ``items``: every place a render drew words over the picture, in film time.
  - Number cards, hero cards, lower thirds, STEP banners and burned captions come from the same events the render
    drew (``overlays``), moved past the CTA inserts.
  - Label boxes cover their slices.
  - The CTA button (and the comment chip of the end CTA) covers its insert.
  - Each data slide and map is a whole generated picture.
  Each item has a box (frame fractions) estimated from the style's font size and the text's length, with a margin; a
  slide's box is the whole frame. ``check_film`` classes a reading inside such a box, while its text is on screen, as
  the film's own words (``intended``), however the OCR misread it. It also re-reads the text items' spans when a
  baseline check is reused (``check_film {baseline}``), because their words differ between the two films.
* ``film_language``: ``de`` when asked for, when the project's language is German, or when the narration reads as
  German. The Mega Project German films run with the engine language ``en``, so the narration decides.
* ``english_words``: the engine's own English words that have a German form (data-slide headers, the map HUD, route
  legends, the CTA button, STEP), as found in a reading. On a German film they are a fault: DE 06–09 shipped
  "DATA  //  OVERVIEW" on their bar charts.
"""
from __future__ import annotations

from difflib import SequenceMatcher
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any, Iterable, Sequence

from . import cta, infographic, mapgen, overlays, roughcut, routemap
from . import labels as label_rule
from .project import load_spec, script_path, spec_path

WIDTH, HEIGHT, FPS = overlays.WIDTH, overlays.HEIGHT, roughcut.FPS
# A Segoe UI character is about this many font sizes wide (bold capitals), a line this many tall. The box is only an
# estimate of libass's real metrics, so it is MARGIN (frame fractions) wider on every side.
CHAR = 0.62
LINE = 1.25
MARGIN = 0.02
# A reading is the film's own when at least this share of its box lies inside an item's box.
INSIDE = 0.5
# An item is on screen from its start to its end, give or take this (s): fades and the 1 s reading grid.
SLACK = 0.1
TEXT_KINDS = ("card", "hero", "lower_third", "step", "caption", "label", "cta")
_STYLE_KIND = {"Card": "card", "Hero": "hero", "Third": "lower_third", "Step": "step", "Caption": "caption"}


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------------------- boxes
def styles(bar: int) -> dict[str, tuple[int, float, int, int, int, int]]:
    """Each overlay style's (font size, outline, alignment, margin left, right, vertical), from ``overlays.styles``."""
    found = {}
    for line in overlays.styles(bar).splitlines():
        if not line.startswith("Style: "):
            continue
        parts = line[len("Style: "):].split(",")
        found[parts[0]] = (int(parts[2]), float(parts[9]), int(parts[11]), int(parts[12]), int(parts[13]), int(parts[14]))
    return found


def _fraction(x0: float, y0: float, x1: float, y1: float) -> list[float]:
    return [round(max(0.0, x0 / WIDTH - MARGIN), 4), round(max(0.0, y0 / HEIGHT - MARGIN), 4),
            round(min(1.0, x1 / WIDTH + MARGIN), 4), round(min(1.0, y1 / HEIGHT + MARGIN), 4)]


def text_box(text: str, size: int, border: float, align: int, x: float, y: float, *, room: float = WIDTH,
             slide: int = 0) -> list[float]:
    """The box (frame fractions) of ``text`` set at ``size`` px with ASS alignment ``align`` at (x, y); wrapped to
    ``room`` px; ``slide``: it slides in from that many px to the side."""
    lines = text.split("\n")
    width = max(len(line) for line in lines) * size * CHAR
    rows = sum(max(1, math.ceil(len(line) * size * CHAR / room)) for line in lines)
    width = min(width, room) + 2 * border
    height = rows * size * LINE + 2 * border
    column, row = (align - 1) % 3, (align - 1) // 3
    x0 = x if column == 0 else x - width / 2 if column == 1 else x - width
    y0 = y - height if row == 0 else y - height / 2 if row == 1 else y
    return _fraction(x0 + min(0, slide), y0, x0 + width + max(0, slide), y0 + height)


def event_item(event: overlays.Event, found: dict[str, tuple[int, float, int, int, int, int]]) -> dict[str, Any] | None:
    """An overlay event as an item; None for a drawing (the accent bar)."""
    style = found.get(event.style)
    if style is None or event.style == "Accent" or not event.text.strip():
        return None
    size, border, align, left, right, vertical = style
    # Set smaller than its style when its words needed it (#1269).
    size = event.size or size
    if event.pos is not None:
        x, y = event.pos
        room = WIDTH
    else:
        column, row = (align - 1) % 3, (align - 1) // 3
        x = left if column == 0 else WIDTH - right if column == 2 else WIDTH / 2
        y = HEIGHT - vertical if row == 0 else vertical if row == 2 else HEIGHT / 2
        room = WIDTH - left - right
    kind = next((name for prefix, name in _STYLE_KIND.items() if event.style.startswith(prefix)), "card")
    return {"start": round(event.start, 3), "end": round(event.end, 3), "kind": kind, "text": event.text,
            "box": text_box(event.text, size, border, align, x, y, room=room, slide=event.slide)}


def letterbox(plan: dict[str, Any]) -> int:
    """The letterbox bar the render kept the overlays above (as ``roughcut.run`` works it out from the framings)."""
    framings = [source.get("framing") for source in plan.get("sources", []) if isinstance(source, dict)]
    return max((roughcut._even(float(item.get("letterbox") or 0.0) * HEIGHT) if isinstance(item, dict) and item.get("letterbox")
                else 0 for item in framings), default=0)


def events(run: Path, plan: dict[str, Any], inserts: Sequence[dict[str, Any]], options: dict[str, Any],
           language: str) -> list[overlays.Event] | None:
    """The overlay events a render of ``plan`` drew, at film times; None when the narration timeline is no longer the
    one the plan was made from (the events' times are then unknown)."""
    timeline_path = run / "master_audio_timeline.json"
    timeline = _json(timeline_path)
    script = _json(script_path(run))
    if not isinstance(timeline, dict) or not isinstance(script, dict):
        return None
    if plan.get("timeline_sha256") and plan["timeline_sha256"] != hashlib.sha256(timeline_path.read_bytes()).hexdigest():
        return None
    # A render that placed its labels by #1285's rule (``label_rule``) drew each where ``labels.place`` puts it; an
    # older one drew every lower third in its usual window.
    placed = label_rule.place(script, timeline, plan, overlays.opening(plan)) if options.get("label_rule") else None
    # A receipt's options as the render read them (an older receipt may lack a key).
    options = {"graphics": bool(options.get("graphics")), "captions": bool(options.get("captions")),
               "caption_size": options.get("caption_size") or "normal"}
    drawn = overlays.clear_spans(overlays.all_events(run, script, timeline, options, letterbox(plan), roughcut.slide_scenes(plan),
                                                     language, overlays.opening(plan), placed),
                                 roughcut.generated_spans(plan))
    return cta.film_events(drawn, inserts)


def _scene_spans(run: Path, plan: dict[str, Any], inserts: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Without the events: every scene with a graphic, whole, as an item without a box."""
    script = _json(script_path(run)) or {}
    graphic = {scene.get("scene_id") for chapter in script.get("chapters", []) for scene in chapter.get("scenes", [])
               if isinstance(scene.get("on_screen_graphic"), dict)}
    moved = cta.shifts_of(inserts)
    found = []
    for scene in plan.get("scenes", []):
        if scene.get("scene_id") in graphic and isinstance(scene.get("start"), (int, float)) and isinstance(scene.get("end"), (int, float)):
            found.append({"start": round(cta.shift(float(scene["start"]), moved, frames=True), 3),
                          "end": round(cta.shift(float(scene["end"]), moved, frames=True) + 1.0, 3), "kind": "card", "text": "",
                          "box": None})
    return found


def label_items(run: Path, slices: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Label boxes over their slices (``slices``: ``film_slices``)."""
    found = []
    size, border = 44, 14
    for label in roughcut.load_labels(run):
        try:
            x, y, w = float(label["x"]) * WIDTH, float(label["y"]) * HEIGHT, float(label["w"]) * WIDTH
        except (KeyError, TypeError, ValueError):
            continue
        for item in slices:
            if item["scene_id"] == label.get("scene_id") and label.get("clip_index", item["index"]) == item["index"]:
                found.append({"start": item["film_start"], "end": item["film_end"], "kind": "label", "text": str(label["text"]),
                              "box": text_box(str(label["text"]), size, border, 5, x, y, room=max(w, size))})
    return found


def cta_items(record: dict[str, Any], options: dict[str, Any], bar: int) -> list[dict[str, Any]]:
    """The CTA button (and the end CTA's comment chip) over each insert, when the render drew them."""
    if not record.get("graphics"):
        return []
    spans = {kind: (float(start), float(end)) for kind, start, end in cta.film_spans(cta_inserts(record))}
    language = str(record.get("language") or "en")
    found = []
    for item in cta_inserts(record):
        label = str(item.get("label") or "") or None
        shape = cta._geometry(str(item["kind"]), language, bar=bar, captions=bool(options.get("captions")), label=label)
        words = cta.labels(language, label)
        start, end = spans[str(item["kind"])]
        text = " ".join([words["subscribe"], words["subscribed"]] + ([words["comment"]] if item["kind"] == "end" else []))
        found.append({"start": round(start, 3), "end": round(end, 3), "kind": "cta", "where": f"cta {item['kind']}", "text": text,
                      "box": _fraction(shape["pill_x"], shape["top"], shape["pill_x"] + shape["width"],
                                       shape["pill_y"] + cta.PILL_H + cta.RISE)})
    return found


def cta_inserts(record: dict[str, Any]) -> list[dict[str, Any]]:
    inserts = record.get("inserts")
    return [item for item in inserts if isinstance(item, dict) and isinstance(item.get("frame"), int)
            and isinstance(item.get("frames"), int) and item.get("kind") in cta.KINDS] if isinstance(inserts, list) else []


def slide_items(plan: dict[str, Any], slices: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each map and data slide, a whole generated picture (``slices``: ``film_slices``)."""
    drawn = plan.get("graphics") if isinstance(plan.get("graphics"), dict) else {}
    found = []
    for item in slices:
        piece = item["piece"]
        if piece.get("kind") not in roughcut.GENERATED:
            continue
        graphic = drawn.get(str(piece.get("ref"))) if isinstance(drawn.get(str(piece.get("ref"))), dict) else {}
        what = "map" if piece.get("kind") == "map" else "slide"
        found.append({"start": item["film_start"], "end": item["film_end"], "kind": what, "box": [0.0, 0.0, 1.0, 1.0],
                      "where": f"{what} {piece.get('ref')} ({graphic.get('kind') or piece.get('kind')})", "text": ""})
    return found


def film_slices(plan: dict[str, Any], inserts: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each slice of ``plan`` in render order with its film frames, as ``roughcut.run`` places them: its narration
    frames from the rounded slice starts (``frame_counts``), moved on by every CTA insert at or before its first frame.
    Each: {scene_id, index, piece, frame (narration), first (film frame), frames, film_start, film_end}."""
    pieces = [(scene.get("scene_id"), index, piece) for scene in plan.get("scenes", [])
              for index, piece in enumerate(scene.get("slices", [])) if isinstance(piece, dict)]
    if not pieces:
        return []
    try:
        starts = [float(piece["at"]) for _scene, _index, piece in pieces]
        total = float(plan["duration"])
    except (KeyError, TypeError, ValueError):
        return []
    counts = roughcut.frame_counts(starts, total)
    added = sorted((int(item["frame"]), int(item["frames"])) for item in inserts)
    found = []
    for (scene_id, index, piece), at, count in zip(pieces, starts, counts):
        frame = round(at * FPS)
        first = frame + sum(frames for where, frames in added if where <= frame)
        found.append({"scene_id": scene_id, "index": index, "piece": piece, "frame": frame, "first": first, "frames": count,
                      "film_start": round(first / FPS, 6), "film_end": round((first + count) / FPS, 6)})
    return found


def items(run: Path, plan: dict[str, Any], inserts: Sequence[dict[str, Any]], record: dict[str, Any],
          options: dict[str, Any], language: str, slices: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every place a render of ``plan`` drew words (see the module notes), in film time and order."""
    bar = letterbox(plan)
    drawn = events(run, plan, inserts, options, language)
    if drawn is None:
        found = _scene_spans(run, plan, inserts) if options.get("graphics") or options.get("captions") else []
        if options.get("captions"):
            found.append({"start": 0.0, "end": slices[-1]["film_end"] if slices else 0.0, "kind": "caption", "text": "", "box": None})
    else:
        table = styles(bar)
        found = [item for item in (event_item(event, table) for event in drawn) if item is not None]
    found += label_items(run, slices) + cta_items(record, options, bar) + slide_items(plan, slices)
    return sorted(found, key=lambda item: (item["start"], item["end"]))


def at(t: float, box: Sequence[float], found: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    """The item on screen at ``t`` whose box holds most of ``box`` (frame fractions), if at least ``INSIDE`` of it."""
    x0, y0, x1, y1 = (float(v) for v in box)
    area = max(1e-9, (x1 - x0) * (y1 - y0))
    best, share = None, INSIDE
    for item in found:
        if item.get("box") is None or not item["start"] - SLACK <= t <= item["end"] + SLACK:
            continue
        a0, b0, a1, b1 = item["box"]
        inside = max(0.0, min(x1, a1) - max(x0, a0)) * max(0.0, min(y1, b1) - max(y0, b0)) / area
        if inside >= share:
            best, share = item, inside
    return best


# ---------------------------------------------------------------------------------------------------------- language
_GERMAN = frozenset("der die das und ist nicht mit ein eine einen einem auf für sich den dem zu von wird werden sind "
                    "auch noch über aus bei nach wie als oder wurde wurden hat haben".split())
_ENGLISH = frozenset("the and is of to with for that on it was are this by from at which its were has have".split())


def narration_language(script: dict[str, Any]) -> str | None:
    """``de`` or ``en`` from the narration's commonest words, or None when it has too few to say."""
    words = [word.casefold() for chapter in script.get("chapters", []) for scene in chapter.get("scenes", [])
             for word in re.findall(r"[^\W\d_]+", str(scene.get("narration_text") or ""))]
    german = sum(word in _GERMAN for word in words)
    english = sum(word in _ENGLISH for word in words)
    if german >= 20 and german > 2 * english:
        return "de"
    if english >= 20 and english > 2 * german:
        return "en"
    return None


def film_language(run: Path, given: Any = None) -> tuple[str, str]:
    """(language, where it came from): ``argument``, ``spec`` (the project's language) or ``narration``."""
    if given in ("en", "de"):
        return str(given), "argument"
    language = load_spec(spec_path(run)).language or "en"
    if language == "de":
        return "de", "spec"
    spoken = narration_language(_json(script_path(run)) or {})
    if spoken == "de":
        return "de", "narration"
    return language, "spec"


def _values(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [text for item in value.values() for text in _values(item)]
    if isinstance(value, (list, tuple)):
        return [text for item in value for text in _values(item)]
    return [value] if isinstance(value, str) else []


def _tokens(text: str) -> list[str]:
    return [word.upper() for word in re.findall(r"[A-Za-zÄÖÜäöüß]+", text)]


def vocabulary() -> tuple[frozenset[str], frozenset[str]]:
    """(the engine's English words that have a German form, those of them that are German words too): from the map
    HUD, the route legend, the data-slide headers, the CTA button and the STEP banner; words under four letters out."""
    english = [mapgen.HUD_WORDS["en"], routemap.WORDS["en"], infographic.HEADER["en"], cta.LABELS["en"], overlays.STEP_WORD["en"]]
    german = [mapgen.HUD_WORDS["de"], routemap.WORDS["de"], infographic.HEADER["de"], cta.LABELS["de"], overlays.STEP_WORD["de"]]
    theirs = {word for text in _values(german) for word in _tokens(text)}
    ours = frozenset(word for text in _values(english) for word in _tokens(text) if len(word) >= 4 and word not in theirs)
    # "Trend", "Chart" and "Line" are German words as well: alone they are not a fault.
    return ours, frozenset(word for word in ours if word in {"TREND", "CHART", "LINE"})


ENGLISH, SHARED = vocabulary()


def _glued(token: str) -> list[str] | None:
    """``token`` as two or three vocabulary words run together ("DATAOVERVIEW"), or None."""
    for cut in range(4, len(token) - 3):
        head, tail = token[:cut], token[cut:]
        if head in ENGLISH:
            if tail in ENGLISH:
                return [head, tail]
            rest = next(([tail[:second], tail[second:]] for second in range(4, len(tail) - 3)
                         if tail[:second] in ENGLISH and tail[second:] in ENGLISH), None)
            if rest:
                return [head, *rest]
    return None


def english_words(text: str) -> list[str]:
    """The engine's English words (``ENGLISH``) in a reading: whole words, a word with one misread letter (five letters
    or more, same length), or words run together. A word that is German too counts only beside another one."""
    found: list[str] = []
    for token in _tokens(text):
        if token in ENGLISH:
            found.append(token)
        elif len(token) >= 5 and (near := next((word for word in sorted(ENGLISH) if len(word) == len(token)
                                                and SequenceMatcher(None, word, token).ratio() >= 0.8), None)):
            found.append(near)
        elif len(token) >= 8 and (glued := _glued(token)):
            found += glued
    found = list(dict.fromkeys(found))
    return found if any(word not in SHARED for word in found) else []


def fixed_findings(run: Path, record: dict[str, Any], film_language_: str, spans: Sequence[tuple[str, float, float]],
                   duration: float, narration: float) -> list[dict[str, Any]]:
    """The English words a German film shows that its render's own receipt already tells: the CTA button drawn in the
    render's engine language, and the end card's "Footage" title."""
    if film_language_ != "de":
        return []
    found = []
    language = str(record.get("language") or "en")
    if record.get("graphics") and language != "de":
        where = {kind: (start, end) for kind, start, end in spans}
        for item in cta_inserts(record):
            words = cta.labels(language, str(item.get("label") or "") or None)
            drawn = [words["subscribe"], words["subscribed"]] + ([words["comment"]] if item["kind"] == "end" else [])
            english = [word for text in drawn for word in english_words(text)]
            if english and str(item["kind"]) in where:
                start, end = where[str(item["kind"])]
                found.append({"where": f"cta {item['kind']}", "start": round(start, 3), "end": round(end, 3),
                              "text": " / ".join(drawn), "words": english, "from": "receipt"})
    spec = load_spec(spec_path(run))
    if spec.burn_end_credits and spec.language != "de" and duration > narration + 1:
        found.append({"where": "end card", "start": round(narration, 3), "end": round(duration, 3), "text": "Footage",
                      "words": ["FOOTAGE"], "from": "receipt"})
    return found


__all__ = ["ENGLISH", "at", "english_words", "film_language", "film_slices", "fixed_findings", "items", "narration_language"]
