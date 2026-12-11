"""The film's picture variety, read from the plan it was rendered from (#1259, ADR-0064, epic #1253).

The rules come from the owner's feedback on films 01–06. Each finding makes the film not clean:

* **aerial runs**: aerial shots in a row (``aerial``, ``aerial_water``) lasting over ``matcher.AERIAL_SECONDS`` or
  more than ``matcher.MAX_AERIAL_RUN`` shots; water-only aerials more than ``matcher.MAX_WATER_RUN`` shots in a row
  (``water_runs``). A slice that goes on with the one before it (same source, ``matcher.JOIN``) is the same shot;
* **bare spec sentences**: a sentence with 2 or more numbers (``spec.is_spec``) that goes more than
  ``matcher.SPEC_RELIEF`` s without relief: a medium or close shot, a generated picture (map, data slide) or a card
  the film drew (number card, hero card, step banner);
* **look-alike repeats**: another take of a source whose picture matches one shown less than ``matcher.REVISIT_GAP`` s
  before (``risks.look_alike``, the look scans' colour layouts);
* **bare pauses**: a narration pause over ``LONG_PAUSE`` s whose cut joins two aerial shots with nothing drawn over it
  (a card, lower third, step, map or slide) and no sound effect. The pauses are measured on the narration
  (``narration_silences``: below ``SILENCE_DB`` for ``LONG_PAUSE`` s), since a voice clip's own silent edges lengthen
  the timeline's gaps; without the narration file, the gaps between the timeline's sentences;
* **insets** and **fog**: footage marked ``inset`` (a burned-in inset, picture in picture or map strip at the frame
  edge) or ``fog`` (a grey cloud or fog fly-through) with ``set_shot_sizes`` marks: every inset, fog held over
  ``FOG_HOLD`` s;
* **aerial share**: aerial footage over ``FILM_AERIAL`` of the film's picture time, or ``CHAPTER_AERIAL`` of a
  chapter's.

Shot sizes and marks are tagged by hand or by an agent (``set_shot_sizes``). Footage without a size is ``untagged`` and
never guessed: it ends a run and a bare stretch, and is neither aerial nor relief. Footage without marks shows no inset
and no fog as far as the check knows; ``untagged`` says how much of the film that is.
"""
from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Iterable, Sequence

from . import continuity, matcher, risks
from .spec import is_spec

LONG_PAUSE = 0.6
# Narration quieter than this is a pause (the level the owner's feedback measured pauses at).
SILENCE_DB = -40.0
FOG_HOLD = 1.0
FILM_AERIAL = 0.5
CHAPTER_AERIAL = 0.6
# The slice kinds the film draws itself (``roughcut.GENERATED``: the satellite map, a data slide).
GENERATED = frozenset(("map", "infographic"))
# What the film drew that counts as relief over a spec sentence, and what makes a cut not bare.
RELIEF_DRAWN = frozenset(("card", "hero", "step", "map", "slide"))
DRAWN_OVER_CUT = frozenset(("card", "hero", "step", "map", "slide", "lower_third", "label"))
# A sound effect this long before a pause still covers its cut (a hit leads into it).
SFX_LEAD = 0.5
EPS = 1e-6
KEYS = ("aerial_runs", "water_runs", "bare_spec", "look_alike", "bare_pauses", "insets", "fog", "aerial_share")


def covering(spans: Sequence[Sequence[Any]], start: float, end: float) -> str:
    """The tag over most of [start, end] of ``spans`` ([a, b, tag]); "" when no tag covers half of it."""
    if end <= start:
        return ""
    cover: dict[str, float] = {}
    for a, b, tag in spans:
        if a < end and b > start:
            cover[tag] = cover.get(tag, 0.0) + min(b, end) - max(a, start)
    best = max(cover.items(), key=lambda item: item[1], default=("", 0.0))
    return str(best[0]) if best[1] > (end - start) / 2 else ""


def _joined(spans: Iterable[Sequence[float]], gap: float = 0.05) -> list[list[float]]:
    found: list[list[float]] = []
    for a, b in sorted((float(a), float(b)) for a, b in spans if b - a > EPS):
        if found and a - found[-1][1] <= gap:
            found[-1][1] = max(found[-1][1], b)
        else:
            found.append([a, b])
    return found


def _minus(spans: Sequence[Sequence[float]], holes: Sequence[Sequence[float]]) -> list[list[float]]:
    """``spans`` without what ``holes`` cover."""
    left = [[float(a), float(b)] for a, b in spans]
    for low, high in holes:
        kept = []
        for a, b in left:
            if high <= a or low >= b:
                kept.append([a, b])
                continue
            if low > a:
                kept.append([a, low])
            if high < b:
                kept.append([high, b])
        left = kept
    return [span for span in left if span[1] - span[0] > EPS]


def _clip(spans: Iterable[Sequence[float]], start: float, end: float) -> list[list[float]]:
    return [[max(float(a), start), min(float(b), end)] for a, b in spans if min(float(b), end) - max(float(a), start) > EPS]


def _seconds(spans: Iterable[Sequence[float]]) -> float:
    return sum(b - a for a, b in spans)


class Picture:
    """The film's slices in order, each with its film span, shot size and marks."""

    def __init__(self, plan: dict[str, Any], sizes: dict[str, Sequence[Sequence[Any]]],
                 marks: dict[str, Sequence[Sequence[Any]]]) -> None:
        self.pieces: list[dict[str, Any]] = []
        for piece in continuity.footage(plan):
            try:
                at, start, end = float(piece.get("at") or 0.0), float(piece["start"]), float(piece["end"])
            except (KeyError, TypeError, ValueError):
                continue
            length = float(piece.get("duration") or end - start)
            if length <= EPS:
                continue
            kind = str(piece.get("kind") or "")
            footage = kind in ("", "cta") and bool(piece.get("source_id")) and end > start
            source = str(piece.get("source_id") or "")
            size = covering(sizes.get(source, ()), start, end) if footage else ""
            shown: dict[str, list[list[float]]] = {}
            if footage:
                rate = length / (end - start)
                for a, b, mark in marks.get(source, ()):
                    if a < end and b > start:
                        shown.setdefault(str(mark), []).append([at + (max(a, start) - start) * rate, at + (min(b, end) - start) * rate])
            self.pieces.append({"scene_id": piece.get("scene_id"), "index": piece.get("index"), "at": at, "until": at + length,
                                "kind": kind, "footage": footage, "source_id": source, "start": start, "end": end,
                                "size": size, "marks": shown})

    def where(self, piece: dict[str, Any]) -> str:
        return f"{piece['scene_id']}:{piece['index']}"

    def spans(self, test: Any) -> list[list[float]]:
        return _joined([piece["at"], piece["until"]] for piece in self.pieces if test(piece))

    def continues(self, before: dict[str, Any] | None, piece: dict[str, Any]) -> bool:
        return (before is not None and before["footage"] and piece["footage"] and before["source_id"] == piece["source_id"]
                and abs(before["end"] - piece["start"]) <= matcher.JOIN + EPS)


def _runs(picture: Picture, sizes: frozenset[str], most_shots: int, most_seconds: float | None) -> list[dict[str, Any]]:
    """Runs of shots whose size is in ``sizes`` with more than ``most_shots`` shots or (``most_seconds``) longer."""
    found: list[dict[str, Any]] = []
    run: dict[str, Any] | None = None
    before: dict[str, Any] | None = None

    def close() -> None:
        if run is None:
            return
        seconds = run["until"] - run["at"]
        over = [name for name, bad in (("shots", run["shots"] > most_shots),
                                       ("seconds", most_seconds is not None and seconds > most_seconds + EPS)) if bad]
        if over:
            found.append({"start": round(run["at"], 3), "end": round(run["until"], 3), "seconds": round(seconds, 2),
                          "shots": run["shots"], "slices": run["slices"], "over": over})
    for piece in picture.pieces:
        if piece["size"] in sizes:
            if run is None:
                run = {"at": piece["at"], "until": piece["until"], "shots": 1, "slices": [picture.where(piece)]}
            else:
                run["until"] = piece["until"]
                run["shots"] += 0 if picture.continues(before, piece) else 1
                run["slices"].append(picture.where(piece))
        else:
            close()
            run = None
        before = piece
    close()
    return found


def _sentences(timeline: dict[str, Any]) -> list[dict[str, Any]]:
    found = []
    for scene in timeline.get("scenes", []):
        for sentence in scene.get("sentences") or []:
            try:
                start, end = float(sentence["start"]), float(sentence["end"])
            except (KeyError, TypeError, ValueError):
                continue
            if end > start:
                found.append({"scene_id": scene.get("scene_id"), "cta": bool(scene.get("cta")), "start": start, "end": end,
                              "text": str(sentence.get("text") or "")})
    return sorted(found, key=lambda item: item["start"])


def _bare_spec(picture: Picture, sentences: list[dict[str, Any]], drawn: list[list[float]],
               language: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    relief = _joined([*picture.spans(lambda piece: piece["kind"] in GENERATED or piece["size"] in matcher.RELIEF),
                      *drawn])
    known = picture.spans(lambda piece: piece["footage"] and piece["size"] and piece["size"] not in matcher.RELIEF)
    untagged = picture.spans(lambda piece: piece["footage"] and not piece["size"])
    found = []
    spec_seconds = relief_seconds = untagged_seconds = 0.0
    count = 0
    for sentence in sentences:
        if sentence["cta"] or not is_spec(sentence["text"], language):
            continue
        count += 1
        start, end = sentence["start"], sentence["end"]
        spec_seconds += end - start
        relief_seconds += _seconds(_clip(relief, start, end))
        untagged_seconds += _seconds(_minus(_clip(untagged, start, end), relief))
        bare = _joined(_minus(_clip(known, start, end), relief), gap=EPS)
        longest = max(bare, key=lambda span: span[1] - span[0], default=None)
        if longest is not None and longest[1] - longest[0] > matcher.SPEC_RELIEF + EPS:
            found.append({"start": round(start, 3), "end": round(end, 3), "scene_id": sentence["scene_id"],
                          "text": sentence["text"][:90], "bare": [round(longest[0], 3), round(longest[1], 3)],
                          "seconds": round(longest[1] - longest[0], 2)})
    share = round(relief_seconds / spec_seconds, 3) if spec_seconds else None
    return found, {"spec_sentences": count, "spec_seconds": round(spec_seconds, 1), "relief_share": share,
                   "untagged_seconds": round(untagged_seconds, 1)}


def parse_silences(text: str) -> list[list[float]]:
    """[start, end] of each silence FFmpeg's silencedetect printed (a silence still open at the end is left out)."""
    found, start = [], None
    for name, value in re.findall(r"silence_(start|end): (-?[0-9.]+)", text):
        if name == "start":
            start = float(value)
        elif start is not None:
            found.append([round(max(0.0, start), 3), round(float(value), 3)])
            start = None
    return found


def narration_silences(ffmpeg: Path, narration: Path) -> list[list[float]]:
    """The narration's pauses of ``LONG_PAUSE`` s or more below ``SILENCE_DB`` (narration seconds)."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    result = subprocess.run([str(ffmpeg), "-nostdin", "-hide_banner", "-nostats", "-v", "info", "-i", str(narration), "-af",
                             f"silencedetect=noise={SILENCE_DB:g}dB:d={LONG_PAUSE:g}", "-f", "null", "-"],
                            check=True, capture_output=True, creationflags=flags)
    return parse_silences(result.stderr.decode("utf-8", errors="replace"))


def film_pauses(silences: Iterable[Sequence[float]], shifts: Sequence[tuple[float, float]]) -> list[list[float]]:
    """``silences`` (narration seconds) at film times: ``shifts`` are the CTA inserts' (where its sound goes in, how
    long), ``cta.shifts_of(inserts, audio=True)``; a silence an insert's voice goes into is split there."""
    found = []
    for a, b in silences:
        a, b = float(a), float(b)
        points = [at for at, _ in shifts if a + EPS < at < b - EPS]
        for low, high in zip([a, *points], [*points, b]):
            moved = sum(seconds for at, seconds in shifts if at <= low + 1e-6)
            found.append([round(low + moved, 3), round(high + moved, 3)])
    return found


def _gaps(sentences: list[dict[str, Any]], pauses: Sequence[Sequence[float]] | None) -> list[list[float]]:
    """The long pauses inside the narration: ``pauses`` measured, else the gaps between sentences."""
    if pauses is None:
        return [[before["end"], after["start"]] for before, after in zip(sentences, sentences[1:])
                if after["start"] - before["end"] > LONG_PAUSE + EPS]
    if not sentences:
        return []
    first, last = sentences[0]["start"], max(item["end"] for item in sentences)
    return [[float(a), float(b)] for a, b in pauses if float(b) - float(a) > LONG_PAUSE + EPS
            and float(a) > first - EPS and float(b) < last + EPS]


def _bare_pauses(picture: Picture, gaps: list[list[float]], drawn: list[list[float]],
                 cues: Sequence[float] | None) -> list[dict[str, Any]]:
    found = []
    for a, b in gaps:
        for left, right in zip(picture.pieces, picture.pieces[1:]):
            cut = right["at"]
            if not a - EPS <= cut <= b + EPS:
                continue
            if left["size"] not in matcher.AERIAL or right["size"] not in matcher.AERIAL:
                continue
            if any(low < b and high > a for low, high in drawn):
                continue
            if cues and any(a - SFX_LEAD <= at <= b + EPS for at in cues):
                continue
            found.append({"start": round(a, 3), "end": round(b, 3), "seconds": round(b - a, 2), "cut": round(cut, 3),
                          "slices": [picture.where(left), picture.where(right)]})
            break
    return found


def _marked(picture: Picture, mark: str) -> list[dict[str, Any]]:
    spans = [span for piece in picture.pieces for span in piece["marks"].get(mark, ())]
    found = []
    for a, b in _joined(spans):
        slices = sorted({picture.where(piece) for piece in picture.pieces if piece["marks"].get(mark)
                         and piece["at"] < b - EPS and piece["until"] > a + EPS})
        found.append({"start": round(a, 3), "end": round(b, 3), "seconds": round(b - a, 2), "slices": slices})
    return found


def _shares(picture: Picture, timeline: dict[str, Any] | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    total = sum(piece["until"] - piece["at"] for piece in picture.pieces)
    aerial = sum(piece["until"] - piece["at"] for piece in picture.pieces if piece["size"] in matcher.AERIAL)
    tagged = sum(piece["until"] - piece["at"] for piece in picture.pieces if piece["size"])
    footage = sum(piece["until"] - piece["at"] for piece in picture.pieces if piece["footage"])
    film = {"aerial": round(aerial / total, 3) if total else 0.0, "tagged": round(tagged / footage, 3) if footage else 0.0}
    over = []
    if total and aerial / total > FILM_AERIAL + EPS:
        over.append({"where": "film", "share": film["aerial"], "limit": FILM_AERIAL})
    chapters: dict[str, list[float]] = {}
    of = {scene.get("scene_id"): str(scene.get("chapter_type") or "") for scene in (timeline or {}).get("scenes", [])}
    for piece in picture.pieces:
        chapter = of.get(piece["scene_id"], "")
        if not chapter:
            continue
        row = chapters.setdefault(chapter, [0.0, 0.0])
        row[0] += piece["until"] - piece["at"]
        row[1] += piece["until"] - piece["at"] if piece["size"] in matcher.AERIAL else 0.0
    film["chapters"] = {name: round(row[1] / row[0], 3) for name, row in chapters.items() if row[0]}
    for name, share in film["chapters"].items():
        if share > CHAPTER_AERIAL + EPS:
            over.append({"where": name, "share": share, "limit": CHAPTER_AERIAL})
    return film, over


def analyse(plan: dict[str, Any], *, sizes: dict[str, Sequence[Sequence[Any]]], marks: dict[str, Sequence[Sequence[Any]]],
            layouts: dict[str, Any], cuts: dict[str, list[float]], timeline: dict[str, Any] | None,
            drawn: Sequence[dict[str, Any]] | None, cues: Sequence[float] | None, language: str = "en",
            pauses: Sequence[Sequence[float]] | None = None) -> dict[str, Any]:
    """The variety report of the film ``plan`` (film times, CTA inserts included): findings under ``KEYS`` and the
    numbers behind them. ``timeline``: the narration as the film plays it (``cta.film_timeline``), None when it is not
    the one the plan was made from (no spec, pause or chapter checks then). ``drawn``: what the film drew over its
    picture (``owntext.items``), None when unknown. ``cues``: the times of the mix's sound effects, None when unknown.
    ``pauses``: the narration's measured silences at film times (``film_pauses``), None to use the timeline's gaps."""
    picture = Picture(plan, sizes, marks)
    relief_drawn = [[float(item["start"]), float(item["end"])] for item in drawn or () if item.get("kind") in RELIEF_DRAWN]
    over_cut = [[float(item["start"]), float(item["end"])] for item in drawn or () if item.get("kind") in DRAWN_OVER_CUT]
    report: dict[str, Any] = {
        "aerial_runs": _runs(picture, matcher.AERIAL, matcher.MAX_AERIAL_RUN, matcher.AERIAL_SECONDS),
        "water_runs": _runs(picture, frozenset(("aerial_water",)), matcher.MAX_WATER_RUN, None),
        "look_alike": [continuity._where(piece) for piece in risks.look_alike(plan, layouts, cuts)],
        "insets": _marked(picture, "inset"),
        "fog": [item for item in _marked(picture, "fog") if item["seconds"] > FOG_HOLD + EPS]}
    numbers: dict[str, Any] = {}
    if timeline is not None:
        sentences = _sentences(timeline)
        report["bare_spec"], numbers["spec"] = _bare_spec(picture, sentences, relief_drawn, language)
        gaps = _gaps(sentences, pauses)
        report["bare_pauses"] = _bare_pauses(picture, gaps, over_cut, cues)
        minutes = (picture.pieces[-1]["until"] if picture.pieces else 0.0) / 60.0
        numbers["long_pauses"] = {"count": len(gaps), "seconds": round(_seconds(gaps), 1),
                                  "per_minute": round(len(gaps) / minutes, 2) if minutes else 0.0,
                                  "measured": pauses is not None}
    else:
        report["bare_spec"], report["bare_pauses"] = [], []
    numbers["shares"], report["aerial_share"] = _shares(picture, timeline)
    footage = sum(piece["until"] - piece["at"] for piece in picture.pieces if piece["footage"])
    untagged = sum(piece["until"] - piece["at"] for piece in picture.pieces if piece["footage"] and not piece["size"])
    numbers["untagged"] = {"seconds": round(untagged, 1), "share": round(untagged / footage, 3) if footage else 0.0,
                           "sources": sorted({piece["source_id"] for piece in picture.pieces if piece["footage"]
                                              and piece["source_id"] not in sizes})}
    numbers["timeline"] = timeline is not None
    numbers["drawn"] = drawn is not None
    numbers["sfx"] = cues is not None
    report["numbers"] = numbers
    report["summary"] = {key: len(report[key]) for key in KEYS}
    return report


def problem_times(report: dict[str, Any]) -> Iterable[tuple[float, str]]:
    """(film time, label) of each finding, for a contact sheet."""
    for item in report.get("aerial_runs", []):
        yield item["start"] + min(item["seconds"], matcher.AERIAL_SECONDS), f"aerial run {item['seconds']:.1f}s {item['shots']} shots"
    for item in report.get("water_runs", []):
        yield item["start"], f"water run {item['shots']} shots"
    for item in report.get("bare_spec", []):
        yield (item["bare"][0] + item["bare"][1]) / 2, f"spec bare {item['seconds']:.1f}s"
    for item in report.get("look_alike", []):
        yield item["at"], f"look-alike {item['source_id']} {item['start']:.1f}s"
    for item in report.get("bare_pauses", []):
        yield item["cut"], f"pause {item['seconds']:.2f}s on aerial cut"
    for item in report.get("insets", []):
        yield (item["start"] + item["end"]) / 2, "inset"
    for item in report.get("fog", []):
        yield (item["start"] + item["end"]) / 2, f"fog {item['seconds']:.1f}s"
