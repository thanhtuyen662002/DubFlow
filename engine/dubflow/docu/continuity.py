"""How a picture plan flows from slice to slice (ADR-0064).

A viewer feels the cut break when the film leaves a camera shot and comes back to it (A/B/A), when two slices in a
row jump inside one shot (a jump cut), when a slice is too short to read, or when a shot is shown again later. All of
it can be read from the plan alone: each footage slice is placed in its source's camera shot (``shots.json`` cuts) by
its middle.

* ``splits``: a shot shown again less than ``SPLIT_GAP`` film seconds after the film left it for another shot;
* ``jump_cuts``: two slices in a row from one shot that do not continue each other (the second does not start where
  the first ended);
* ``short``: footage slices under ``MIN_READ`` seconds;
* ``repeats``: a shot shown again later in the film (further than ``SPLIT_GAP``), and ``reused``: the same source
  seconds shown twice.

Generated pictures (the satellite map, data slides) are not footage and break a run of slices: a shot before and after
a map is a split only if the film comes back to it within ``SPLIT_GAP``.
"""
from __future__ import annotations

from bisect import bisect_right
from typing import Any, Iterable, Sequence

SPLIT_GAP = 30.0
MIN_READ = 1.5
# The next slice continues the last one when it starts within about a frame of where that one ended.
JOIN = 0.05
OVERLAP = 0.2


def shot_index(cuts: Sequence[float], t: float) -> int:
    return bisect_right(list(cuts), t)


def footage(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Every slice in film order, each with its scene id and index; generated pictures keep ``kind``."""
    found = []
    for scene in plan.get("scenes", []):
        for index, piece in enumerate(scene.get("slices", [])):
            found.append({**piece, "scene_id": scene.get("scene_id"), "index": index})
    return sorted(found, key=lambda item: float(item.get("at") or 0.0))


def _where(piece: dict[str, Any]) -> dict[str, Any]:
    at = float(piece.get("at") or 0.0)
    length = float(piece["end"]) - float(piece["start"])
    return {"scene_id": piece["scene_id"], "index": piece["index"], "at": round(at, 3), "until": round(at + length, 3),
            "source_id": piece["source_id"], "start": round(float(piece["start"]), 3), "end": round(float(piece["end"]), 3)}


def analyse(plan: dict[str, Any], cuts: dict[str, Sequence[float]], *, split_gap: float = SPLIT_GAP,
            min_read: float = MIN_READ) -> dict[str, Any]:
    """Splits, jump cuts, short slices, repeated shots and reused seconds of a plan, with a summary of counts."""
    pieces = footage(plan)
    splits: list[dict[str, Any]] = []
    jumps: list[dict[str, Any]] = []
    short: list[dict[str, Any]] = []
    repeats: list[dict[str, Any]] = []
    reused: list[dict[str, Any]] = []
    # (source, shot) -> (film time its last run ended, the last slice of that run)
    last_run: dict[tuple[str, int], tuple[float, dict[str, Any]]] = {}
    shown: dict[str, list[tuple[float, float, dict[str, Any]]]] = {}
    previous: dict[str, Any] | None = None
    previous_shot: tuple[str, int] | None = None
    footage_count = 0
    for piece in pieces:
        if piece.get("kind") == "cta":
            # A CTA insert (#1223) is the film's own beat: the footage either side of it is judged as if it were not there.
            continue
        if piece.get("kind"):
            previous, previous_shot = None, None
            continue
        footage_count += 1
        source_id = str(piece.get("source_id") or "")
        start, end = float(piece["start"]), float(piece["end"])
        at = float(piece.get("at") or 0.0)
        shot = (source_id, shot_index(cuts.get(source_id, ()), (start + end) / 2))
        if end - start < min_read - 1e-6:
            short.append({**_where(piece), "seconds": round(end - start, 3)})
        for a, b, other in shown.get(source_id, ()):
            if min(b, end) - max(a, start) > OVERLAP:
                reused.append({"first": _where(other), "again": _where(piece), "seconds": round(min(b, end) - max(a, start), 3)})
                break
        if shot == previous_shot and previous is not None:
            if abs(start - float(previous["end"])) > JOIN:
                jumps.append({"first": _where(previous), "next": _where(piece),
                              "skip": round(start - float(previous["end"]), 3)})
        elif shot in last_run:
            left, other = last_run[shot]
            gap = round(at - left, 3)
            item = {"first": _where(other), "again": _where(piece), "gap": gap}
            (splits if gap <= split_gap else repeats).append(item)
        last_run[shot] = (at + end - start, piece)
        shown.setdefault(source_id, []).append((start, end, piece))
        previous, previous_shot = piece, shot
    return {"slices": footage_count, "splits": splits, "jump_cuts": jumps, "short": short, "repeats": repeats,
            "reused": reused,
            "summary": {"slices": footage_count, "splits": len(splits), "jump_cuts": len(jumps), "short": len(short),
                        "repeats": len(repeats), "reused": len(reused),
                        "smooth": not (splits or jumps or short)}}


def problem_times(report: dict[str, Any]) -> Iterable[tuple[float, str]]:
    """(film time, label) of each problem, for a contact sheet."""
    for item in report.get("splits", []):
        yield item["again"]["at"], f"A/B/A {item['again']['source_id']} again after {item['gap']:.1f}s"
    for item in report.get("jump_cuts", []):
        yield item["next"]["at"], f"jump cut {item['next']['source_id']} skips {item['skip']:+.1f}s"
    for item in report.get("short", []):
        yield item["at"], f"short {item['seconds']:.2f}s {item['source_id']}"
    for item in report.get("repeats", []):
        yield item["again"]["at"], f"repeat {item['again']['source_id']} (first at {item['first']['at']:.1f}s)"
