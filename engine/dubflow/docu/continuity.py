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
  seconds shown twice;
* ``crossed``: a slice that shows a cut, or a picture change scdet does not cut (``takes``, issue #1083: a dissolve,
  a fade or flat frames, a faint hard cut), more than ``EDGE`` inside its ends.

Two shots that show the same view (``views``: another take of the scene, one timelapse in two uploads) count as one
shot for splits, jump cuts and repeats; such an item says ``"view": true``.

Generated pictures (the satellite map, data slides) are not footage and break a run of slices: a shot before and after
a map is a split only if the film comes back to it within ``SPLIT_GAP``.
"""
from __future__ import annotations

from bisect import bisect_right
from typing import Any, Iterable, Mapping, Sequence

SPLIT_GAP = 30.0
MIN_READ = 1.5
# The next slice continues the last one when it starts within about a frame of where that one ended.
JOIN = 0.05
OVERLAP = 0.2
# A cut or a picture change this far inside a slice's ends is shown by it (closer is the cut the slice ends on).
EDGE = 0.05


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


def crossing(piece: dict[str, Any], cuts: Sequence[float], breaks: Sequence[Sequence[Any]] = ()) -> dict[str, Any] | None:
    """The first cut or picture change (``takes`` span: [start, end, kind]) the slice shows inside its ends, or None."""
    start, end = float(piece["start"]) + EDGE, float(piece["end"]) - EDGE
    if end <= start:
        return None
    for item in breaks:
        a, b = float(item[0]), float(item[1])
        if a < end and b > start:
            return {"kind": str(item[2]) if len(item) > 2 else "cut", "source": [round(a, 3), round(b, 3)]}
    for cut in cuts:
        if start < float(cut) < end:
            return {"kind": "cut", "source": [round(float(cut), 3), round(float(cut), 3)]}
    return None


def analyse(plan: dict[str, Any], cuts: dict[str, Sequence[float]], *, split_gap: float = SPLIT_GAP,
            min_read: float = MIN_READ, breaks: Mapping[str, Sequence[Sequence[Any]]] | None = None,
            views: Mapping[tuple[str, int], Iterable[tuple[str, int]]] | None = None) -> dict[str, Any]:
    """Splits, jump cuts, short slices, repeated shots, reused seconds and slices across a cut or a picture change
    (``breaks``: each source's ``takes`` spans) of a plan, with a summary of counts. ``views``: for a (source, shot),
    the other shots showing the same view."""
    breaks = breaks or {}
    near = {key: frozenset(value) for key, value in (views or {}).items()}
    pieces = footage(plan)
    splits: list[dict[str, Any]] = []
    jumps: list[dict[str, Any]] = []
    short: list[dict[str, Any]] = []
    repeats: list[dict[str, Any]] = []
    reused: list[dict[str, Any]] = []
    crossed: list[dict[str, Any]] = []
    # (source, shot) -> (film time its last run ended, the last slice of that run)
    last_run: dict[tuple[str, int], tuple[float, dict[str, Any]]] = {}
    shown: dict[str, list[tuple[float, float, dict[str, Any]]]] = {}
    previous: dict[str, Any] | None = None
    previous_shot: tuple[str, int] | None = None
    footage_count = 0
    for piece in pieces:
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
        across = crossing(piece, cuts.get(source_id, ()), breaks.get(source_id, ()))
        if across is not None:
            crossed.append({**_where(piece), **across})
        for a, b, other in shown.get(source_id, ()):
            if min(b, end) - max(a, start) > OVERLAP:
                reused.append({"first": _where(other), "again": _where(piece), "seconds": round(min(b, end) - max(a, start), 3)})
                break
        if shot == previous_shot and previous is not None:
            if abs(start - float(previous["end"])) > JOIN:
                jumps.append({"first": _where(previous), "next": _where(piece),
                              "skip": round(start - float(previous["end"]), 3)})
        elif previous is not None and previous_shot is not None and shot in near.get(previous_shot, ()):
            jumps.append({"first": _where(previous), "next": _where(piece), "skip": None, "view": True})
        else:
            # The latest run of this shot, or of a shot showing the same view.
            seen = [(last_run[key][0], key != shot, last_run[key][1]) for key in (shot, *near.get(shot, ()))
                    if key in last_run and key != previous_shot]
            if seen:
                left, by_view, other = max(seen, key=lambda item: item[0])
                gap = round(at - left, 3)
                item = {"first": _where(other), "again": _where(piece), "gap": gap, **({"view": True} if by_view else {})}
                (splits if gap <= split_gap else repeats).append(item)
        last_run[shot] = (at + end - start, piece)
        shown.setdefault(source_id, []).append((start, end, piece))
        previous, previous_shot = piece, shot
    return {"slices": footage_count, "splits": splits, "jump_cuts": jumps, "short": short, "repeats": repeats,
            "reused": reused, "crossed": crossed,
            "summary": {"slices": footage_count, "splits": len(splits), "jump_cuts": len(jumps), "short": len(short),
                        "repeats": len(repeats), "reused": len(reused), "crossed": len(crossed),
                        "smooth": not (splits or jumps or short or crossed)}}


def problem_times(report: dict[str, Any]) -> Iterable[tuple[float, str]]:
    """(film time, label) of each problem, for a contact sheet."""
    for item in report.get("splits", []):
        yield item["again"]["at"], f"A/B/A {item['again']['source_id']} again after {item['gap']:.1f}s"
    for item in report.get("jump_cuts", []):
        if item.get("view"):
            yield item["next"]["at"], f"jump cut {item['next']['source_id']}: same view as the slice before"
        else:
            yield item["next"]["at"], f"jump cut {item['next']['source_id']} skips {item['skip']:+.1f}s"
    for item in report.get("short", []):
        yield item["at"], f"short {item['seconds']:.2f}s {item['source_id']}"
    for item in report.get("repeats", []):
        yield item["again"]["at"], f"repeat {item['again']['source_id']} (first at {item['first']['at']:.1f}s)"
    for item in report.get("crossed", []):
        inside = float(item["source"][0]) - float(item["start"])
        yield item["at"] + max(0.0, inside), f"{item['kind']} inside {item['source_id']} at src {item['source'][0]:.2f}s"
