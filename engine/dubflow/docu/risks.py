"""What in a picture plan breaks the clean film's hard rules (ADR-0076), slice by slice, read from the plan alone.

The planner keeps to these rules; a slice still breaks one when nothing else fitted (the matcher's rescue, flagged),
when a hand pick put it there (``replace_timeline_clip`` with ``force``), or when the plan was made before the rules.
``assess`` names every such slice and why, for ``inspect_timeline_state``, ``replace_timeline_clip`` (which refuses a
pick that breaks one) and ``verify_clean_plan`` (which replaces the automatic ones):

* ``nc``: the source's licence forbids commercial use;
* ``banned``: the slice shows a stretch the ingest scan banned (``ingest``: a flash, a fade, a transition, a jump,
  a stepped time-lapse), named with its kind;
* ``face``: a face fills ``ingest.FACE_SHOWN`` of the picture and the scene does not ask for people;
* ``presenter``: a presenter or an interviewee (faces scan or hand marks) and the scene does not ask for an interview;
* ``no_crop``: in the clean framing, a video slice shown whole (its full frame: watermarks, subtitles and all);
* ``mark``: in the clean framing, the slice's crop shows one of the ingest scan's marks (a logo, a floating watermark);
* ``crossed``: the slice runs across a cut of its source, or starts or ends within ``matcher.SHOT_MARGIN`` of one;
* ``split``: the film comes back to a shot it left less than ``continuity.SPLIT_GAP`` s before (A/B/A);
* ``jump_cut``: two slices in a row from one shot that do not continue each other;
* ``repeat``: a shot on screen more than ``matcher.MAX_SHOWINGS`` times, or footage shown again less than
  ``matcher.FAR_REPEAT`` s after;
* ``look_alike``: the same picture as an earlier slice of the source, another shot (a long hover cut into several, a
  take used twice), back less than ``matcher.REVISIT_GAP`` s after it (#1255, the colour layouts of ``look``; the take a
  slice carries on is not a repeat of itself);
* ``off_subject``: footage of another subject the scene does not name (the planner's rescue).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import clean, continuity, look, matcher
from .project import context_path

REASONS = ("nc", "banned", "face", "presenter", "no_crop", "mark", "crossed", "split", "jump_cut", "repeat", "look_alike",
           "off_subject")
# The reasons ``verify_clean_plan`` replaces an automatic slice for (every one: the planner made it, a repair may do
# better now that the footage around it changed).
REPAIRABLE = REASONS
EPSILON = 0.05


def _hits(spans: Iterable[Sequence[Any]], start: float, end: float) -> list[Sequence[Any]]:
    return [span for span in spans if start < float(span[1]) - EPSILON and end > float(span[0]) + EPSILON]


def _cuts(run: Path | None, source_ids: Iterable[str]) -> dict[str, list[float] | None]:
    """Each source's shot cuts (``shots.json``); None for a source never cut into shots (its shots are unknown)."""
    found: dict[str, list[float] | None] = {}
    for source_id in source_ids:
        if run is None:
            found[source_id] = None
            continue
        try:
            found[source_id] = [float(cut) for cut in json.loads(
                context_path(run, source_id).with_name("shots.json").read_text(encoding="utf-8"))["cuts"]]
        except (OSError, ValueError, KeyError, TypeError):
            found[source_id] = None
    return found


def _layouts(run: Path | None, source_ids: Iterable[str]) -> dict[str, Any]:
    """Each source's colour layout (``look.Layout``) from its cached layout scan; none without a scan or numpy."""
    if run is None:
        return {}
    found = {}
    for source_id in source_ids:
        layout = look.layout_of(look.load_layout(context_path(run, source_id).with_name(look.LAYOUT_SCAN)))
        if layout is not None:
            found[source_id] = layout
    return found


def mark_shown(crop: Sequence[float] | None, marks: Sequence[Sequence[float]], size: Sequence[int] | None) -> bool:
    """Whether a crop [x, y, size] of the source's 16:9 base shows any mark box [x, y, w, h] (frame fractions)."""
    if not marks:
        return False
    width, height = size if size and len(size) == 2 and size[0] and size[1] else (16, 9)
    rect = clean.base_rect(float(width) / float(height))
    x, y, side = (float(v) for v in (crop or (0.0, 0.0, 1.0)))
    for box in marks:
        bx, by, bw, bh = clean.to_base([float(v) for v in box[:4]], rect)
        if bx < x + side and bx + bw > x and by < y + side and by + bh > y:
            return True
    return False


def slice_reasons(piece: dict[str, Any], entry: dict[str, Any] | None, scene: dict[str, Any], *, preset: str,
                  cuts: Sequence[float], nc: bool) -> list[str]:
    """The reasons one footage slice breaks a rule on its own (the flow's are ``assess``'s)."""
    reasons: list[str] = []
    entry = entry or {}
    found = entry.get("ingest") if isinstance(entry.get("ingest"), dict) else {}
    start, end = float(piece["start"]), float(piece["end"])
    if nc or found.get("nc"):
        reasons.append("nc")
    hit = _hits(found.get("banned") or [], start, end)
    if hit:
        kinds = sorted({str(span[2]) for span in hit if len(span) > 2})
        reasons.append("banned" + (":" + "+".join(kinds) if kinds else ""))
    if not scene.get("people_ok") and _hits(found.get("faces") or [], start, end):
        reasons.append("face")
    if not scene.get("heads_ok") and _hits(entry.get("people") or [], start, end):
        reasons.append("presenter")
    video = not entry.get("kind")
    if preset == "clean" and video:
        crop = piece.get("crop")
        if crop is None:
            reasons.append("no_crop")
        framing = entry.get("framing") if isinstance(entry.get("framing"), dict) else {}
        marks = found.get("marks") or []
        if clean.in_spans((start + end) / 2, found.get("physical") or []):
            # A stretch tagged physical_text (#1272): a mark inside the picture is the picture.
            marks = clean.overlays_only(marks)
        if mark_shown(crop, marks, framing.get("frame_size")):
            reasons.append("mark")
    if video and cuts:
        inside = [cut for cut in cuts if start - matcher.SHOT_MARGIN + 1e-3 < cut < end + matcher.SHOT_MARGIN - 1e-3]
        if inside:
            reasons.append("crossed")
    if "off_subject" in (piece.get("flags") or []):
        reasons.append("off_subject")
    return reasons


def assess(plan: dict[str, Any], *, run: Path | None = None, nc: Iterable[str] = (),
           cuts: dict[str, list[float] | None] | None = None, layouts: dict[str, Any] | None = None) -> dict[str, Any]:
    """Every footage slice that breaks a hard rule, with why, and a summary: ``{summary: {slices, at_risk, reasons:
    {reason: count}}, slices: [{scene_id, index, at, source_id, start, end, reasons, hand_picked}]}``. ``cuts`` (per
    source) are read from the project's ``shots.json`` files when not given; the shot rules (crossed, split, jump_cut,
    the showings) are judged only for a source whose cuts are known; ``layouts`` (``look.Layout`` per source, read from
    the project's layout scans when not given) give the look-alike repeats."""
    entries = {item.get("id"): item for item in plan.get("sources", []) if isinstance(item, dict)}
    preset = str(plan.get("cinematic_framing_preset") or "")
    flagged = set(nc)
    cuts = cuts if cuts is not None else _cuts(run, [key for key in entries if isinstance(key, str)])
    found: dict[tuple[str, int], list[str]] = {}
    where: dict[tuple[str, int], dict[str, Any]] = {}
    footage = 0
    for scene in plan.get("scenes", []):
        for index, piece in enumerate(scene.get("slices", [])):
            if piece.get("kind"):
                continue
            footage += 1
            source_id = str(piece.get("source_id") or "")
            key = (str(scene.get("scene_id")), index)
            where[key] = {"scene_id": key[0], "index": index, "at": piece.get("at"), "source_id": source_id,
                          "start": piece.get("start"), "end": piece.get("end"), "hand_picked": piece.get("tier") == -1}
            reasons = slice_reasons(piece, entries.get(source_id), scene, preset=preset, cuts=cuts.get(source_id) or [],
                                    nc=source_id in flagged)
            if reasons:
                found[key] = reasons
    known = {key: value for key, value in cuts.items() if value is not None}
    flow = continuity.analyse(plan, known)
    for item in flow["splits"]:
        if item["again"]["source_id"] in known:
            _add(found, item["again"], "split")
    for item in flow["jump_cuts"]:
        if item["next"]["source_id"] in known:
            _add(found, item["next"], "jump_cut")
    for item in flow["reused"]:
        if float(item["again"]["at"]) - float(item["first"]["until"]) < matcher.FAR_REPEAT - 1e-6:
            _add(found, item["again"], "repeat")
    for item in _over_shown(plan, known):
        if item["source_id"] in known:
            _add(found, item, "repeat")
    layouts = layouts if layouts is not None else _layouts(run, [key for key in entries if isinstance(key, str)])
    for item in look_alike(plan, layouts, known):
        _add(found, item, "look_alike")
    slices = [{**where[key], "reasons": reasons} for key, reasons in found.items() if key in where]
    slices.sort(key=lambda item: float(item.get("at") or 0.0))
    counts: dict[str, int] = {}
    for item in slices:
        for reason in item["reasons"]:
            name = reason.split(":")[0]
            counts[name] = counts.get(name, 0) + 1
    return {"summary": {"slices": footage, "at_risk": len(slices), "hand_picked": sum(1 for item in slices if item["hand_picked"]),
                        "reasons": {name: counts[name] for name in REASONS if name in counts}},
            "slices": slices}


def _add(found: dict[tuple[str, int], list[str]], item: dict[str, Any], reason: str) -> None:
    key = (str(item["scene_id"]), int(item["index"]))
    reasons = found.setdefault(key, [])
    if reason not in reasons:
        reasons.append(reason)


def _over_shown(plan: dict[str, Any], cuts: dict[str, list[float]]) -> list[dict[str, Any]]:
    """The slices that bring a shot on screen past its ``matcher.MAX_SHOWINGS``-th time."""
    shows: dict[tuple[str, int], int] = {}
    previous: tuple[str, int, float] | None = None
    over: list[dict[str, Any]] = []
    for piece in continuity.footage(plan):
        if piece.get("kind") == "cta":
            continue
        if piece.get("kind"):
            previous = None
            continue
        source_id = str(piece.get("source_id") or "")
        start, end = float(piece["start"]), float(piece["end"])
        shot = (source_id, continuity.shot_index(cuts.get(source_id, ()), (start + end) / 2))
        continues = previous is not None and previous[:2] == shot and abs(start - previous[2]) <= continuity.JOIN
        if not continues:
            shows[shot] = shows.get(shot, 0) + 1
            if shows[shot] > matcher.MAX_SHOWINGS:
                over.append(piece)
        previous = (shot[0], shot[1], end)
    return over


def look_alike(plan: dict[str, Any], layouts: dict[str, Any], cuts: dict[str, list[float]]) -> list[dict[str, Any]]:
    """The slices showing the same picture as an earlier slice of their source (``layouts``), of another shot when the
    source's ``cuts`` are known and of another take, less than ``matcher.REVISIT_GAP`` s after it left the screen."""
    shown: dict[str, list[tuple[float, float, float, int | None, int]]] = {}
    found: list[dict[str, Any]] = []
    previous: tuple[str, float, int] | None = None
    takes = 0
    for piece in continuity.footage(plan):
        if piece.get("kind") == "cta":
            continue
        if piece.get("kind"):
            previous = None
            continue
        source_id = str(piece.get("source_id") or "")
        start, end = float(piece["start"]), float(piece["end"])
        at = float(piece.get("at") or 0.0)
        if previous is not None and previous[0] == source_id and \
                matcher.TAKE_GAP[0] - 1e-6 <= start - previous[1] <= matcher.TAKE_GAP[1] + 1e-6:
            take = previous[2]
        else:
            takes += 1
            take = takes
        layout = layouts.get(source_id)
        if layout is not None:
            shot = continuity.shot_index(cuts[source_id], (start + end) / 2) if source_id in cuts else None
            for low, high, left, other_shot, other_take in shown.get(source_id, ()):
                if other_take == take or (shot is not None and other_shot == shot):
                    continue
                if at - left < matcher.REVISIT_GAP - 1e-6 and layout.alike((start + end) / 2, (low + high) / 2):
                    found.append(piece)
                    break
            shown.setdefault(source_id, []).append((start, end, at + end - start, shot, take))
        previous = (source_id, end, take)
    return found


def of_slice(report: dict[str, Any], scene_id: str, index: int) -> list[str]:
    return next((item["reasons"] for item in report["slices"] if item["scene_id"] == scene_id and item["index"] == index), [])
