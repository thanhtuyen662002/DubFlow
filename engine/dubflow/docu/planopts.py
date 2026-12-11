"""Per-project plan options (#1202, ADR-0071): what ``plan_visuals`` draws, and how, set over MCP.

The options are kept in ``plan_options.json`` in the project's work folder. Without that file every option has the
code's own default, so a plan is exactly as before. ``describe`` gives each option's value, default, limits and
meaning, for ``get_plan_options`` and ``inspect_timeline_state``.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from . import clean, infographic, motion, routemap
from .project import DocuError, work_dir, write_json

FILE = "plan_options.json"
ROUTE_LOOKS = ("satellite", "chart")
STILL_MOTIONS = ("auto",) + motion.PRESETS
# A tutorial step's speed range (#1201) and any slice's (``set_slice_motion``).
SCREEN_SPEED = (0.5, 3.0)
SPEED_LIMITS = (0.25, 4.0)
MAX_ROUTES_LIMIT = 6
# The cold open (#1257): a take of COLD_OPEN_LENGTH s at 0.0, before the hook's establishing shot.
COLD_OPEN_LENGTH = (3.0, 5.0)
COLD_OPEN_MODES = ("off", "auto")
STILL_AMOUNT_RANGE = (0.02, motion.MAX_AMOUNT)
# How close the clean framing's crops may zoom (#1271): never past what a sharp source allows (clean.zmax_for).
ZOOM_RANGE = (1.0, clean.ZMAX_SHARP)

DEFAULTS: dict[str, Any] = {"fly_in": True, "max_slides": None, "card_slides": True, "max_routes": routemap.MAX_ROUTES,
                            "route_look": "satellite", "still_motion": "auto", "still_amount": motion.STILL_AMOUNT,
                            "screen_speed": list(SCREEN_SPEED), "cold_open": "off", "max_zoom": clean.ZMAX}

ABOUT: dict[str, dict[str, Any]] = {
    "fly_in": {"type": "boolean",
               "about": "The satellite fly-in to the film's place (the script's target_Coordinates_3D)"},
    "max_slides": {"type": ["integer", "null"], "minimum": 0, "maximum": infographic.SPEC_MOST,
                   "about": f"Most data slides in the film; null: by its length ({infographic.MAX_SLIDES} up to "
                            f"{infographic.SHORT_FILM / 60:g} min, one more every {infographic.EXTRA_EVERY:g} s, at most "
                            f"{infographic.MOST_SLIDES}) or one per {infographic.SPEC_PER_SLIDE} sentences with two or "
                            f"more numbers (at most {infographic.SPEC_MOST}), whichever is more; card slides go first to "
                            f"scenes with {infographic.SPEC_PER_SLIDE} or more such sentences. At most half of them in "
                            f"one chapter. 0: none"},
    "card_slides": {"type": "boolean",
                    "about": "Number cards may become data slides; false: only the script's CHART graphics do"},
    "max_routes": {"type": "integer", "minimum": 0, "maximum": MAX_ROUTES_LIMIT,
                   "about": "Most route maps (the script's ROUTE graphics, in narration order). 0: none, the ROUTE "
                            "stays a number card"},
    "route_look": {"type": "string", "enum": list(ROUTE_LOOKS),
                   "about": "A route map on satellite pictures (a vector chart when the tiles cannot be fetched) or "
                            "always the vector chart"},
    "still_motion": {"type": "string", "enum": list(STILL_MOTIONS),
                     "about": "The planner's motion for a still: auto (a pan along a panorama, a tilt up a tall picture, "
                              "else zooms and pans in turn) or one preset for every still. set_slice_motion overrides it"},
    "still_amount": {"type": "number", "minimum": STILL_AMOUNT_RANGE[0], "maximum": STILL_AMOUNT_RANGE[1],
                     "about": "The strength of the planner's still motion: the zoom, or the zoom a pan moves inside"},
    "screen_speed": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2,
                     "minimum": SPEED_LIMITS[0], "maximum": SPEED_LIMITS[1],
                     "about": "[slowest, fastest] a tutorial step plays at to fit its narration: shorter steps hold their "
                              "last frame, longer ones are cut"},
    "cold_open": {"type": ["string", "object"],
                  "properties": {"source_id": {"type": "string"}, "start": {"type": "number", "minimum": 0},
                                 "length": {"type": "number", "minimum": COLD_OPEN_LENGTH[0],
                                            "maximum": COLD_OPEN_LENGTH[1]}},
                  "required": ["source_id", "start", "length"], "additionalProperties": False,
                  "about": "A 3-5 s take played at 0.0, before the hook's held establishing shot; the braam hits on the "
                           "cut after it, and the hero card and the satellite fly-in come after it. off: none; auto: "
                           "the hook's cited footage, the clean non-aerial take with the most camera motion (the look "
                           "scan's motion, the shot sizes of set_shot_sizes), widened to its shot; or {source_id, "
                           "start, length} in source seconds"},
    "max_zoom": {"type": "number", "minimum": ZOOM_RANGE[0], "maximum": ZOOM_RANGE[1],
                 "about": f"The closest the clean framing's crops may zoom (the channel's cap): automatic crops of plan_visuals "
                          f"and hand cuts never go past it, even where a sharp 4K source would allow up to "
                          f"{clean.ZMAX_SHARP:g}x; a source with no clean window under it is reported with how far it would "
                          f"need. A crop given by hand past it is kept, with a warning"},
}


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def checked(name: str, value: Any) -> Any:
    """One option's value checked against its limits; None is its default."""
    if name not in DEFAULTS:
        raise DocuError(f"Không có tùy chọn {name} (có: {', '.join(DEFAULTS)})")
    if value is None:
        return list(DEFAULTS[name]) if isinstance(DEFAULTS[name], list) else DEFAULTS[name]
    about = ABOUT[name]
    if about["type"] == "boolean":
        if not isinstance(value, bool):
            raise DocuError(f"{name} phải là true hoặc false")
        return value
    if name == "cold_open":
        return _cold_open(value)
    if "enum" in about:
        if value not in about["enum"]:
            raise DocuError(f"{name} phải là một trong {', '.join(about['enum'])}")
        return value
    if name == "screen_speed":
        if not isinstance(value, (list, tuple)) or len(value) != 2 or not all(_number(part) for part in value):
            raise DocuError("screen_speed là [chậm nhất, nhanh nhất]")
        low, high = (round(float(part), 3) for part in value)
        if not SPEED_LIMITS[0] <= low <= high <= SPEED_LIMITS[1]:
            raise DocuError(f"screen_speed: {SPEED_LIMITS[0]:g} ≤ chậm nhất ≤ nhanh nhất ≤ {SPEED_LIMITS[1]:g}")
        return [low, high]
    if not _number(value) or not about["minimum"] <= value <= about["maximum"]:
        raise DocuError(f"{name} phải từ {about['minimum']:g} đến {about['maximum']:g}")
    if "integer" in about["type"]:
        if int(value) != value:
            raise DocuError(f"{name} phải là số nguyên")
        return int(value)
    return round(float(value), 4)


def _cold_open(value: Any) -> Any:
    if value in COLD_OPEN_MODES:
        return value
    if (isinstance(value, dict) and set(value) == {"source_id", "start", "length"} and isinstance(value["source_id"], str)
            and value["source_id"] and _number(value["start"]) and value["start"] >= 0 and _number(value["length"])
            and COLD_OPEN_LENGTH[0] <= value["length"] <= COLD_OPEN_LENGTH[1]):
        return {"source_id": value["source_id"], "start": round(float(value["start"]), 3),
                "length": round(float(value["length"]), 3)}
    raise DocuError(f"cold_open là off, auto hoặc {{source_id, start, length {COLD_OPEN_LENGTH[0]:g}–"
                    f"{COLD_OPEN_LENGTH[1]:g} s}}")


def load(run_dir: Path) -> dict[str, Any]:
    """Every option: the saved value, else its default. A saved value that is no longer valid is its default."""
    try:
        value = json.loads((work_dir(run_dir) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        value = {}
    options = {key: (list(item) if isinstance(item, list) else item) for key, item in DEFAULTS.items()}
    for key in DEFAULTS:
        if isinstance(value, dict) and key in value:
            try:
                options[key] = checked(key, value[key])
            except DocuError:
                pass
    return options


def save(run_dir: Path, changes: dict[str, Any]) -> dict[str, Any]:
    """Change some options (None gives one back its default); returns every option."""
    if not isinstance(changes, dict) or not changes:
        raise DocuError(f"Cần ít nhất một tùy chọn: {', '.join(DEFAULTS)}")
    options = load(run_dir)
    for key, value in changes.items():
        options[key] = checked(key, value)
    write_json(work_dir(run_dir) / FILE, {"schema_version": 1, **changed(options)})
    return options


def changed(options: dict[str, Any]) -> dict[str, Any]:
    """The options that differ from their defaults (what a plan records)."""
    return {key: value for key, value in options.items() if value != DEFAULTS[key]}


def describe(run_dir: Path) -> dict[str, Any]:
    """Each option: its value, its default, its limits and what it does."""
    options = load(run_dir)
    return {key: {"value": options[key], "default": DEFAULTS[key], **ABOUT[key]} for key in DEFAULTS}


def still_motion(options: dict[str, Any], width: int, height: int, index: int) -> dict[str, Any]:
    """The planner's motion for a still under these options (``motion.auto`` by default)."""
    amount = float(options.get("still_amount", motion.STILL_AMOUNT))
    preset = options.get("still_motion", "auto")
    if preset == "auto":
        return motion.auto(width, height, index, amount=amount)
    if preset == "none":
        return {"preset": "none", "ease": "smooth"}
    return {"preset": preset, "amount": amount, "ease": "smooth"}
