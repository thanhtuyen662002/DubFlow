"""Lower-third labels only over footage of what they name (#1285).

A LOWER_THIRD names a place, a structure, a company or a machine ("Niederfinow ship lift"). It is drawn for the first
``SECONDS`` of its scene, just after the scene's first picture. When the scene's cited footage ran out, the plan filled
it from another source, and the label stood over a picture of something else: an ice-cream robot under "Niederfinow
ship lift", ITER footage under "Wendelstein 7-X".

* The plan (``matcher``) fills a label's window from the scene's cited sources first, through every round that keeps
  the hard rules, before any other source (``Scene.label``).
* The render draws each label where ``place`` puts it: its usual window when every slice under it is cited footage;
  else the scene's first run of cited footage long enough to read (``LABEL_MIN``, "moved"); else nowhere ("held"),
  reported by check_film's ``labels`` check and inspect_timeline_state.
* A stretch of a mixed source marked ``off_topic`` (``set_shot_sizes``) is never shown (``matcher.Source.off``).

Cited footage is footage of a source the scene's ``matched_source_refs`` name, anywhere in that source.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from .matcher import EPSILON, LABEL_SLACK

# The rule a render placed its labels by (its status and receipt say ``label_rule``); a render without one drew every
# label in its usual window, whatever the footage.
RULE = 1
# A label slides in this long after its scene's (or its run's) first picture, and stays this long.
OFFSET = 0.4
SECONDS = 5.0
# The shortest label worth drawing once it is moved off its usual window.
LABEL_MIN = 2.5
# A slice joins a run of cited footage when it starts within this of where the run ends.
JOIN = 0.05
STATUS = ("default", "moved", "held")
NOTE_HELD = ("Nhãn lower-third bị hoãn vì cảnh không có đoạn nào ≥ 2,5 s lấy từ nguồn được gợi ý: thêm nguồn đúng chủ "
             "thể (add_sources) rồi lập lại kế hoạch, hoặc đặt tay một lát của nguồn đúng (replace_timeline_clip)")


@dataclass(frozen=True)
class Placement:
    """Where a scene's lower third is drawn: ``start``–``end`` (film seconds, without CTA inserts), or nowhere (held)."""
    scene_id: str
    text: str
    status: str
    start: float | None
    end: float | None
    usual: tuple[float, float]
    cited: tuple[str, ...]
    # (source, film start, film end, cited) of each picture under the label as drawn (or, held, its usual window).
    under: tuple[tuple[str, float, float, bool], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"scene_id": self.scene_id, "label": self.text, "status": self.status,
                "start": None if self.start is None else round(self.start, 3),
                "end": None if self.end is None else round(self.end, 3),
                "usual": [round(self.usual[0], 3), round(self.usual[1], 3)], "cited_sources": list(self.cited),
                "under": [{"source_id": source, "start": round(a, 3), "end": round(b, 3), "cited": ok}
                          for source, a, b, ok in self.under]}


def window(begin: float, stop: float) -> tuple[float, float]:
    """A label's usual window in a scene narrated from ``begin`` to ``stop``."""
    return begin + OFFSET, min(stop, begin + OFFSET + SECONDS)


def _graphic(scene: dict[str, Any]) -> dict[str, Any] | None:
    graphic = scene.get("on_screen_graphic")
    if not isinstance(graphic, dict) or graphic.get("type") != "LOWER_THIRD":
        return None
    if not any(str(graphic.get(key) or "").strip() for key in ("title", "value")):
        return None
    return graphic


def thirds(script: dict[str, Any]) -> dict[str, tuple[str, tuple[str, ...]]]:
    """{scene: (label text, cited sources)} of every scene with a lower third."""
    found = {}
    for chapter in script.get("chapters", []) if isinstance(script, dict) else ():
        for scene in chapter.get("scenes", []) if isinstance(chapter, dict) else ():
            graphic = _graphic(scene) if isinstance(scene, dict) else None
            if graphic is None:
                continue
            text = " — ".join(part for part in (str(graphic.get(key) or "").strip() for key in ("title", "value")) if part)
            refs = scene.get("matched_source_refs") or []
            cited = tuple(dict.fromkeys(str(ref.get("source_id")) for ref in refs
                                        if isinstance(ref, dict) and ref.get("source_id")))
            found[str(scene.get("scene_id"))] = (text, cited)
    return found


def windows(script: dict[str, Any], timeline: dict[str, Any], opening: float = 0.0) -> dict[str, tuple[float, float]]:
    """{scene: usual label window} at the times ``overlays.graphic_events`` draws them (after the cold open's cut)."""
    labelled = thirds(script)
    found = {}
    for timed in timeline.get("scenes", []) if isinstance(timeline, dict) else ():
        scene_id = str(timed.get("scene_id"))
        if scene_id not in labelled:
            continue
        begin = max(float(timed["start"]), opening)
        found[scene_id] = window(begin, float(timed.get("slot_end") or timed["end"]))
    return found


def _pictures(plan: dict[str, Any]) -> list[tuple[str, float, float, str]]:
    """(source, film start, film end, kind) of every slice of the plan, in film order ("" kind: footage)."""
    found = []
    for scene in plan.get("scenes", []) if isinstance(plan, dict) else ():
        for piece in scene.get("slices", []):
            try:
                at = float(piece["at"])
                length = float(piece.get("duration") or float(piece["end"]) - float(piece["start"]))
            except (KeyError, TypeError, ValueError):
                continue
            found.append((str(piece.get("source_id") or ""), at, at + length, str(piece.get("kind") or "")))
    return sorted(found, key=lambda item: item[1])


def _under(pictures: Sequence[tuple[str, float, float, str]], start: float, end: float,
           cited: Iterable[str]) -> tuple[tuple[str, float, float, bool], ...]:
    """The pictures under [start, end] by more than ``LABEL_SLACK`` (a fade), each with whether it is cited footage."""
    allowed = set(cited)
    return tuple((source, a, b, not kind and source in allowed) for source, a, b, kind in pictures
                 if min(b, end) - max(a, start) > LABEL_SLACK + 1e-9)


def _runs(pictures: Sequence[tuple[str, float, float, str]], low: float, high: float,
          cited: Iterable[str]) -> list[tuple[float, float]]:
    """The runs of cited footage between ``low`` and ``high``, in film order."""
    allowed = set(cited)
    found: list[list[float]] = []
    for source, a, b, kind in pictures:
        a, b = max(a, low), min(b, high)
        if b - a <= EPSILON or kind or source not in allowed:
            continue
        if found and abs(a - found[-1][1]) <= JOIN:
            found[-1][1] = max(found[-1][1], b)
        else:
            found.append([a, b])
    return [(a, b) for a, b in found]


def place(script: dict[str, Any], timeline: dict[str, Any], plan: dict[str, Any],
          opening: float = 0.0) -> dict[str, Placement]:
    """{scene: where its lower third is drawn} over ``plan``'s slices (#1285)."""
    labelled = thirds(script)
    pictures = _pictures(plan)
    found = {}
    for timed in timeline.get("scenes", []) if isinstance(timeline, dict) else ():
        scene_id = str(timed.get("scene_id"))
        if scene_id not in labelled:
            continue
        text, cited = labelled[scene_id]
        begin = max(float(timed["start"]), opening)
        stop = float(timed.get("slot_end") or timed["end"])
        usual = window(begin, stop)
        under = _under(pictures, *usual, cited)
        if under and all(ok for *_rest, ok in under):
            found[scene_id] = Placement(scene_id, text, "default", usual[0], usual[1], usual, cited, under)
            continue
        placed = None
        for a, b in _runs(pictures, begin, stop, cited):
            start = a + OFFSET
            end = min(b, start + SECONDS)
            if end - start >= LABEL_MIN - 1e-9:
                placed = (start, end)
                break
        if placed is None:
            found[scene_id] = Placement(scene_id, text, "held", None, None, usual, cited, under)
        else:
            found[scene_id] = Placement(scene_id, text, "moved", placed[0], placed[1], usual, cited,
                                        _under(pictures, *placed, cited))
    return found


def drawn_as_before(script: dict[str, Any], timeline: dict[str, Any], plan: dict[str, Any],
                    opening: float = 0.0) -> dict[str, Placement]:
    """Where a render made before ``RULE`` drew each label: its usual window, whatever the footage."""
    labelled = thirds(script)
    pictures = _pictures(plan)
    found = {}
    for scene_id, usual in windows(script, timeline, opening).items():
        text, cited = labelled[scene_id]
        under = _under(pictures, *usual, cited)
        found[scene_id] = Placement(scene_id, text, "default", usual[0], usual[1], usual, cited, under)
    return found


def findings(placements: dict[str, Placement]) -> list[dict[str, Any]]:
    """check_film's ``labels`` findings: a label drawn over footage from another source ("over_other"), or held
    ("held"); each with its scene, label, film times and the sources under it."""
    found = []
    for item in placements.values():
        wrong = [source for source, _a, _b, ok in item.under if not ok]
        if item.status == "held":
            found.append({"kind": "held", **item.to_dict()})
        elif wrong:
            found.append({"kind": "over_other", "other_sources": sorted(set(wrong)), **item.to_dict()})
    return sorted(found, key=lambda entry: entry["usual"][0])


def off_topic(plan: dict[str, Any], marks: dict[str, list[list[Any]]]) -> list[dict[str, Any]]:
    """The slices showing a stretch marked ``off_topic`` (``set_shot_sizes``): source, its stretch, film time."""
    found = []
    for scene in plan.get("scenes", []) if isinstance(plan, dict) else ():
        for index, piece in enumerate(scene.get("slices", [])):
            if piece.get("kind"):
                continue
            spans = [(a, b) for a, b, mark in marks.get(str(piece.get("source_id")), []) if mark == "off_topic"]
            try:
                start, end = float(piece["start"]), float(piece["end"])
            except (KeyError, TypeError, ValueError):
                continue
            if any(start < b - EPSILON and end > a + EPSILON for a, b in spans):
                found.append({"scene_id": scene.get("scene_id"), "index": index, "source_id": piece.get("source_id"),
                              "start": round(start, 3), "end": round(end, 3), "at": round(float(piece.get("at") or 0.0), 3)})
    return found


__all__ = ["LABEL_MIN", "NOTE_HELD", "OFFSET", "Placement", "RULE", "SECONDS", "drawn_as_before", "findings",
           "off_topic", "place", "thirds", "window", "windows"]
