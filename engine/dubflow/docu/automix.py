"""The dynamic auto-mix (Issue #1026): every bus's level follows the narrator, the act and the pauses.

The narration (Kokoro, normalised to -16 LUFS) is measured, L_VO, and the four other buses are set from it:

1. **Relative anchor with a vocal-masking penalty.** A sound with much energy in the speech band (800-4000 Hz,
   ``R_vocal`` from the library manifest or measured here) is pulled down further:
   ``P_mask = clip((R_vocal - 0.20) * 12, 0, 6) dB``; music ``L_VO - 15 - P_mask + delta_act``, ambience
   ``L_VO - 17 - P_mask``. Hits are set by their loudest 400 ms to -21 LUFS (true peak at most -6 dBTP), 7 dB lower
   over the voice; UI clicks by their sample peak to -21 dBFS over the voice, -17 dBFS in a pause (EBU R128 does not
   measure a 0.2 s click).
2. **Act energy.** The music sits +1.5 dB in the hook, 0 in the problem, -1 dB while act 3 explains, +1 dB in its dark
   part (3C, ``dark_engineering``), +0.5 dB in the verdict, crossfading over 2.5 s.
3. **Vocal pocket.** LGPL EQ carves room for the voice: the voice loses its sub-80 Hz rumble, the music dips at
   2.2 kHz and 350 Hz, the ambience is band-limited and dips at 2 kHz.
4. **Timeline-aware swell.** In every pause of at least 0.85 s (``master_audio_timeline.json``) the music rises 6 dB
   over 450 ms, then falls over 150 ms, back 120 ms before the next words; a soft sidechain keyed by the voice
   still guards the consonants. The five buses meet in a -1 dB limiter, and one corrective pass brings the master
   into -16 to -15.5 LUFS when it lands outside.

Real files come from ``audiolib`` (the library). A mood, tag or hit without one falls back to the synthesised sound,
so a project without the library still renders.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import re
from typing import Any, Callable, Sequence

from . import audiolib, cta, overlays, soundscape
from .project import work_dir, write_json

L_VO_DEFAULT = -16.0
MUSIC_BASE_DB = 15.0
AMBIENT_BASE_DB = 17.0
HIT_TARGET_LUFS = -21.0
HIT_TRUE_PEAK = -6.0
HIT_UNDER_VOICE_DB = -7.0
UI_PEAK_VOICE = -21.0
UI_PEAK_PAUSE = -17.0
ACT_DELTA = {"HOOK": 1.5, "PROBLEM": 0.0, "ENGINEERING_SOLUTION": -1.0, "ENGINEERING_DARK": 1.0, "CRITICAL_EVALUATION": 0.5}
PAUSE_MIN = 0.85
SWELL_DB = 6.0
RELEASE = 0.45
ATTACK = 0.15
LOOKAHEAD = 0.12
CROSSFADE = 2.5
# Act 3 turns to its dark side (3C) for its last 30 %, or from a scene of strong conflict, when it has 10 scenes or more.
DARK_MIN_SCENES = 10
DARK_SHARE = 0.30
CONFLICT_WORDS = ("weakness", "flaw", "collapse", "risk", "catastroph", "deadly", "trap", "outbreak")
# A scene that turns: "But …", "Yet …", "However, …" (a whole word, so not "Butter").
TWIST = re.compile(r"(But|Yet|However)\b")
MAX_TWISTS = 4
# Transition hits scale with the film (#1258): about one every TRANSITION_EVERY s, so a long film allows more twists.
TRANSITION_EVERY = 65.0
POWER_WORDS = ("blackout", "outage", "power fail", "lost power", "power cut", "grid fail", "crash", "plunge", "bankrupt",
               "losses", "lost money", "at a loss")
WARNING_WORDS = ("risk", "danger", "warning", "threat", "deadly", "catastroph", "fail")
NEGATIVE_WORDS = ("loss", "deficit", "decline", "drop", "lost", "debt", "down ")
HUNTING_MOODS = ("cinematic_tension_drone", "dark_suspense", "dark_engineering")

VOICE_EQ = "highpass=f=80"
MUSIC_EQ = "equalizer=f=2200:t=q:w=1.2:g=-3.5,equalizer=f=350:t=q:w=1.5:g=-2.0"
AMBIENT_EQ = "highpass=f=60,lowpass=f=6500,equalizer=f=2000:t=q:w=1.0:g=-4.0"
# The spec's soft guard, with the threshold raised from 0.015 to 0.15 (-16.5 dBFS). Measured on 20 s of continuous
# speech-band noise at -16 LUFS over a -31 LUFS bed (bundled FFmpeg): 0.015 pulled the bed to -47.9 LUFS, 17 dB under
# formula 1's own target and a 23 dB jump into every pause; 0.15 takes about 3 dB, a guard on the consonants only.
SIDECHAIN = "sidechaincompress=threshold=0.15:ratio=3.5:attack=80:release=550:makeup=1:knee=6"
LIMITER = "alimiter=limit=0.891:level=disabled"  # -1.0 dB, no auto level
MASTER_RANGE = (-16.0, -15.5)
MASTER_TARGET = -15.75
MAX_CORRECTION_DB = 6.0
RATE = 48_000
REPORT = "audio_mix_report.json"
# The library tracks the music took, by stretch (``Planner.music``), in the project's work folder (#1299).
MUSIC_PLAN = "music_plan.json"

# Sounds the library may lack, and the synthesised sound standing in (the old mix's), else nothing.
UI_FALLBACK = {"map_radar_sweep": "telemetry_sweep", "hero_card_slide": "hud_slide_tick", "chart_bar_rise": "hud_slide_tick",
               "subscribe_click": "cta_click"}
HIT_FALLBACK = ("act_sub_drop", "reverse_cymbal_swell")
DEFAULT_LENGTHS = {"riser_tension_3s": 3.0, "reverse_cymbal_swell": 2.0, "silence_vacuum_suck": 1.2}
# The synthesised stand-ins as they are placed (stereo, at their old gains), measured with the bundled FFmpeg
# (ebur128): the formulas set them too, so a project without the library is mixed by the same rules.
SYNTH_LEVELS: dict[str, dict[str, float]] = {
    "act_hit": {"max_momentary_lufs": -14.1, "true_peak_dbtp": -7.7},
    "telemetry_sweep": {"sample_peak_dbfs": -10.9},
    "hud_slide_tick": {"sample_peak_dbfs": -1.6},
    "cta_click": {"sample_peak_dbfs": -27.0},
}


# -- formula 1 ------------------------------------------------------------------------------------------------------------

def mask_penalty(r_vocal: float) -> float:
    """P_mask = clip((R_vocal - 0.20) * 12, 0, 6) dB."""
    return round(min(6.0, max(0.0, (float(r_vocal) - 0.20) * 12.0)), 3)


def music_target(l_vo: float, r_vocal: float, delta_act: float = 0.0) -> float:
    return round(l_vo - MUSIC_BASE_DB - mask_penalty(r_vocal) + delta_act, 2)


def ambient_target(l_vo: float, r_vocal: float) -> float:
    return round(l_vo - AMBIENT_BASE_DB - mask_penalty(r_vocal), 2)


def hit_gain_db(max_momentary: float, true_peak: float, over_voice: bool) -> float:
    """A transition hit's gain: its loudest 400 ms to -21 LUFS, true peak kept at -6 dBTP, 7 dB less over the voice."""
    gain = min(HIT_TARGET_LUFS - max_momentary, HIT_TRUE_PEAK - true_peak)
    return round(gain + (HIT_UNDER_VOICE_DB if over_voice else 0.0), 2)


def ui_gain_db(sample_peak: float, over_voice: bool) -> float:
    """A UI click's gain by its sample peak (never by integrated loudness): -21 dBFS over the voice, -17 in a pause."""
    return round((UI_PEAK_VOICE if over_voice else UI_PEAK_PAUSE) - sample_peak, 2)


# -- the narration's timing ------------------------------------------------------------------------------------------------

def voice_spans(timeline: dict[str, Any]) -> list[tuple[float, float]]:
    """When the narrator speaks: each sentence (each scene's narrated part when there are no sentences), merged."""
    spans: list[tuple[float, float]] = []
    for scene in sorted(timeline.get("scenes", []), key=lambda item: float(item.get("start") or 0.0)):
        sentences = [item for item in scene.get("sentences") or [] if isinstance(item, dict)]
        for item in sentences or [scene]:
            try:
                start, end = float(item["start"]), float(item["end"])
            except (KeyError, TypeError, ValueError):
                continue
            if end > start:
                spans.append((start, end))
    spans.sort()
    merged: list[list[float]] = []
    for start, end in spans:
        if merged and start - merged[-1][1] < 0.05:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(round(a, 3), round(b, 3)) for a, b in merged]


def pauses(spans: Sequence[tuple[float, float]], total: float, minimum: float = PAUSE_MIN) -> list[tuple[float, float]]:
    """Gaps without narration at least ``minimum`` long: before the first words, between sentences, after the last."""
    if not spans:
        return [(0.0, round(total, 3))] if total > 0 else []
    gaps = [(0.0, spans[0][0])] + [(a[1], b[0]) for a, b in zip(spans, spans[1:])] + [(spans[-1][1], total)]
    return [(round(a, 3), round(b, 3)) for a, b in gaps if b - a >= minimum - 1e-6]


def speaking(at: float, spans: Sequence[tuple[float, float]], margin: float = 0.05) -> bool:
    return any(a - margin <= at <= b + margin for a, b in spans)


def over_voice(at: float, spans: Sequence[tuple[float, float]], length: float = 0.5) -> bool:
    """Whether a sound starting at ``at`` meets the narration in its first half second (a hit that starts as the last
    word ends plays in the pause, not over the voice)."""
    start, end = at + 0.05, at + max(0.1, min(length, 0.5))
    return any(a < end and b > start for a, b in spans)


def _swell_terms(gaps: Sequence[tuple[float, float]], total: float) -> list[tuple[float | None, float | None]]:
    """Per pause: when the rise starts (None: already up, the film's opening) and when the fall ends (None: never, the tail)."""
    terms = []
    for a, b in gaps:
        rise = None if a <= 1e-6 else a
        fall = None if b >= total - 1e-6 else b - LOOKAHEAD
        terms.append((rise, fall))
    return terms


def swell_db(t: float, gaps: Sequence[tuple[float, float]], total: float) -> float:
    """The swell at ``t`` in dB: 0 under the voice, +6 in a long pause (450 ms up; down over 150 ms, 120 ms before speech)."""
    value = 0.0
    for rise, fall in _swell_terms(gaps, total):
        up = 1.0 if rise is None else min(1.0, max(0.0, (t - rise) / RELEASE))
        down = 1.0 if fall is None else min(1.0, max(0.0, (fall - t) / ATTACK))
        value += SWELL_DB * up * down
    return round(value, 4)


def swell_expression(gaps: Sequence[tuple[float, float]], total: float) -> str:
    """``swell_db`` as an FFmpeg expression of ``t`` (dB)."""
    terms = []
    for rise, fall in _swell_terms(gaps, total):
        parts = [f"{SWELL_DB:g}"]
        if rise is not None:
            parts.append(f"clip((t-{rise:.3f})/{RELEASE},0,1)")
        if fall is not None:
            parts.append(f"clip(({fall:.3f}-t)/{ATTACK},0,1)")
        terms.append("*".join(parts))
    return "+".join(terms) or "0"


# -- formula 2 and the music plan --------------------------------------------------------------------------------------------

@dataclass
class Segment:
    """One stretch of the film for the music: its act key (for delta_act) and mood."""
    act: str
    mood: str
    start: float
    end: float


def _chapters(script: dict[str, Any], timeline: dict[str, Any], total: float) -> list[Segment]:
    moods = {chapter.get("chapter_type"): chapter.get("recommended_bgm_mood") for chapter in script.get("chapters", [])}
    found = []
    for chapter in sorted(timeline.get("chapters", []), key=lambda item: float(item.get("start") or 0.0)):
        kind = str(chapter.get("chapter_type") or "")
        start = float(chapter.get("start") or 0.0)
        end = float(chapter.get("slot_end") or chapter.get("end") or total)
        found.append(Segment(kind, str(moods.get(kind) or "reflective_ambient"), start, max(start, end)))
    if not found:
        return [Segment("CRITICAL_EVALUATION", "reflective_ambient", 0.0, total)]
    found[0].start, found[-1].end = 0.0, total
    return found


def _scenes_of(script: dict[str, Any], timeline: dict[str, Any], kind: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """(timed scene, script scene) of one act, in time order."""
    written = {scene.get("scene_id"): scene for chapter in script.get("chapters", []) if chapter.get("chapter_type") == kind
               for scene in chapter.get("scenes", [])}
    timed = sorted((scene for scene in timeline.get("scenes", []) if scene.get("scene_id") in written),
                   key=lambda item: float(item.get("start") or 0.0))
    return [(scene, written[scene["scene_id"]]) for scene in timed]


def dark_split(script: dict[str, Any], timeline: dict[str, Any], minimum: int = DARK_MIN_SCENES) -> float | None:
    """Where act 3 turns to its dark side (3C): the scene at 70 %, or an earlier strong-conflict scene in its second half."""
    scenes = _scenes_of(script, timeline, "ENGINEERING_SOLUTION")
    if len(scenes) < max(1, minimum):
        return None
    split = min(len(scenes) - 1, math.ceil(len(scenes) * (1.0 - DARK_SHARE)))
    for index in range(len(scenes) // 2, split):
        words = str(scenes[index][1].get("narration_text") or "").casefold()
        if any(word in words for word in CONFLICT_WORDS):
            split = index
            break
    return round(float(scenes[split][0]["start"]), 3)


def segments(script: dict[str, Any], timeline: dict[str, Any], total: float, *, dark: bool, outro: bool) -> list[Segment]:
    """The music's stretches: one per act, act 3 split at its dark side (``dark``), the last scene on the outro pad (``outro``)."""
    found = _chapters(script, timeline, total)
    split = dark_split(script, timeline) if dark else None
    result: list[Segment] = []
    for segment in found:
        if segment.act == "ENGINEERING_SOLUTION" and split is not None and segment.start + CROSSFADE < split < segment.end - CROSSFADE \
                and segment.mood != "dark_engineering":
            result.append(Segment(segment.act, segment.mood, segment.start, split))
            result.append(Segment("ENGINEERING_DARK", "dark_engineering", split, segment.end))
        elif segment.act == "ENGINEERING_SOLUTION" and segment.mood == "dark_engineering":
            result.append(Segment("ENGINEERING_DARK", segment.mood, segment.start, segment.end))
        else:
            result.append(segment)
    if outro and result:
        verdict = _scenes_of(script, timeline, "CRITICAL_EVALUATION")
        last = result[-1]
        if verdict and last.act == "CRITICAL_EVALUATION" and last.mood != "outro_open_loop":
            start = float(verdict[-1][0]["start"])
            if last.start + CROSSFADE < start < last.end - 1.0:
                result[-1] = Segment(last.act, last.mood, last.start, start)
                result.append(Segment(last.act, "outro_open_loop", start, last.end))
    return [segment for segment in result if segment.end - segment.start >= 1.0] or found


def act_db(t: float, parts: Sequence[Segment]) -> float:
    """delta_act at ``t``: each act's modifier, crossfading over 2.5 s around its boundaries."""
    return round(sum(ACT_DELTA.get(part.act, 0.0) * _window(t, part, index == 0, index == len(parts) - 1)
                     for index, part in enumerate(parts)), 4)


def _window(t: float, part: Segment, first: bool, last: bool) -> float:
    up = 1.0 if first else min(1.0, max(0.0, (t - part.start) / CROSSFADE + 0.5))
    down = 1.0 if last else min(1.0, max(0.0, (part.end - t) / CROSSFADE + 0.5))
    return up * down


def act_expression(parts: Sequence[Segment]) -> str:
    terms = []
    for index, part in enumerate(parts):
        delta = ACT_DELTA.get(part.act, 0.0)
        if not delta:
            continue
        factors = [f"{delta:g}"]
        if index:
            factors.append(f"clip((t-{part.start:.3f})/{CROSSFADE}+0.5,0,1)")
        if index < len(parts) - 1:
            factors.append(f"clip(({part.end:.3f}-t)/{CROSSFADE}+0.5,0,1)")
        terms.append("*".join(factors))
    return "+".join(terms) or "0"


# -- what plays where ----------------------------------------------------------------------------------------------------------

@dataclass
class MusicSpan:
    mood: str
    act: str
    start: float
    end: float
    track: Path | None
    entry: dict[str, Any] | None
    r_vocal: float
    level: float
    measured: float | None = None


@dataclass
class Cue:
    name: str
    at: float
    bus: str  # "transitions" or "ui"
    over_voice: bool
    file: Path | None = None
    entry: dict[str, Any] | None = None
    fallback: str | None = None  # the synthesised sound standing in when there is no file
    gain_db: float | None = None
    length: float = 1.5
    reason: str = ""


def twist_budget(total: float, fixed: int) -> int:
    """How many twist hits a film of ``total`` s may have next to its ``fixed`` other transition hits: ``MAX_TWISTS``,
    or more in a long film, so the hits come about every ``TRANSITION_EVERY`` s (#1258)."""
    return max(MAX_TWISTS, round(max(0.0, total) / TRANSITION_EVERY) - fixed)


def music_plan(run_dir: Path | None) -> dict[str, str]:
    """The tracks the music took last time, by stretch ("act|mood|n": a library file's name), from ``MUSIC_PLAN``.
    Empty without one. The file is read only when it is really inside the project's work folder: a link (symlink,
    junction) on the way that leads anywhere else is not read. Its names are only matched against the library's
    files, never made into a path."""
    if run_dir is None:
        return {}
    path = work_dir(run_dir) / MUSIC_PLAN
    try:
        inside = os.path.normcase(path.resolve(strict=True)) == os.path.normcase(work_dir(run_dir).resolve(strict=True) / MUSIC_PLAN)
        saved = json.loads(path.read_text(encoding="utf-8")) if inside else None
    except (OSError, ValueError):
        return {}
    tracks = saved.get("tracks") if isinstance(saved, dict) else None
    if not isinstance(tracks, dict):
        return {}
    return {key: name for key, name in tracks.items() if isinstance(key, str) and isinstance(name, str)}


@dataclass
class Planner:
    """Plans the auto mix of one render. ``measure`` and ``r_vocal_of`` read files (FFmpeg); tests pass stand-ins."""
    run_dir: Path | None
    script: dict[str, Any]
    timeline: dict[str, Any]
    total: float
    l_vo: float = L_VO_DEFAULT
    measure: Callable[[Path], dict[str, float] | None] = lambda _path: None
    r_vocal_of: Callable[[Path], float | None] = lambda _path: None
    notes: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.spans = voice_spans(self.timeline)
        self.gaps = pauses(self.spans, self.total)

    # music
    def music(self, file: Path | None = None) -> tuple[list[Segment], list[MusicSpan]]:
        has = lambda mood: bool(audiolib.music_tracks(mood, self.run_dir))  # noqa: E731
        parts = segments(self.script, self.timeline, self.total, dark=file is None and has("dark_engineering"),
                         outro=file is None and has("outro_open_loop"))
        if file is not None:
            r = self._r(file, None, 0.2)
            return parts, [MusicSpan("file", "ALL", 0.0, self.total, file, None, r, music_target(self.l_vo, r))]
        # A stretch keeps the track it took last time (#1299). Before, the pick hashed the script, so a single-word
        # edit swapped every track of the film. A new stretch, or a track gone from the library, is picked as before;
        # the project's first pick is therefore the same.
        seed = str(self.script.get("script_sha256") or self.script.get("project_title") or "")
        kept = music_plan(self.run_dir)
        chosen: dict[str, str] = {}
        seen: dict[tuple[str, str], int] = {}
        planned = []
        for index, part in enumerate(parts):
            tracks = audiolib.music_tracks(part.mood, self.run_dir)
            key = f"{part.act}|{part.mood}|{seen.get((part.act, part.mood), 0)}"
            seen[(part.act, part.mood)] = seen.get((part.act, part.mood), 0) + 1
            track, entry = (None, None)
            if tracks:
                named = {path.name: (path, item) for path, item in tracks}
                if kept.get(key) in named:
                    track, entry = named[kept[key]]
                else:
                    pick = int(hashlib.sha256(f"{seed}|{part.mood}|{index}".encode()).hexdigest(), 16) % len(tracks)
                    track, entry = tracks[pick]
                chosen[key] = track.name
            r = self._r(track, entry, 0.0) if track else 0.0
            measured = audiolib.level_of(entry, "integrated_lufs") if track else None
            planned.append(MusicSpan(part.mood, part.act, part.start, part.end, track, entry, r, music_target(self.l_vo, r), measured))
        if self.run_dir is not None and chosen and chosen != kept:
            write_json(work_dir(self.run_dir) / MUSIC_PLAN, {"schema_version": 1, "tracks": chosen})
        return parts, planned

    def _r(self, path: Path | None, entry: dict[str, Any] | None, default: float) -> float:
        if isinstance(entry, dict) and isinstance(entry.get("r_vocal"), (int, float)):
            return float(entry["r_vocal"])
        value = self.r_vocal_of(path) if path is not None else None
        return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else default

    # ambience
    def ambience(self) -> list[dict[str, Any]]:
        """Per tag: its stretches, its file (or the synthesised sound), R_vocal and target loudness."""
        by_tag: dict[str, list[tuple[float, float]]] = {}
        for tag, start, end in soundscape.stretches(self.script, self.timeline):
            by_tag.setdefault(tag, []).append((start, end))
        layers = []
        for tag in sorted(by_tag):
            found = audiolib.find_sfx(tag, self.run_dir)
            file, entry = found if found else (None, None)
            r = self._r(file, entry, soundscape.R_VOCAL.get(tag, 0.2)) if file else soundscape.R_VOCAL.get(tag, 0.2)
            layers.append({"tag": tag, "spans": by_tag[tag], "file": file, "entry": entry, "r_vocal": r,
                           "penalty_db": mask_penalty(r), "target_lufs": ambient_target(self.l_vo, r),
                           "measured": audiolib.level_of(entry, "integrated_lufs") if file else None})
        return layers

    # transitions and UI
    def cues(self, plan: dict[str, Any], events: Sequence[overlays.Event]) -> list[Cue]:
        found: list[Cue] = []
        add = lambda name, at, bus, reason: found.append(self._cue(name, at, bus, reason))  # noqa: E731
        chapters = sorted(self.timeline.get("chapters", []), key=lambda item: float(item.get("start") or 0.0))
        moods = {chapter.get("chapter_type"): chapter.get("recommended_bgm_mood") for chapter in self.script.get("chapters", [])}
        if chapters and chapters[0].get("chapter_type") == "HOOK":
            if moods.get("HOOK") in HUNTING_MOODS:
                # On the cut after the cold open (#1257) when the film opens on one.
                cut = overlays.opening(plan)
                add("cinematic_braam_dark", cut, "transitions", "the cut after the cold open" if cut else "the hook opens")
            hook_end = float(chapters[0].get("end") or chapters[0].get("slot_end") or 0.0)
            length = self._length("riser_tension_3s")
            if hook_end > length + 1.0:
                add("riser_tension_3s", hook_end - length, "transitions", "3 s before the hook's question ends")
        for index in range(1, len(chapters)):
            pause = round(float(chapters[index - 1].get("end") or chapters[index]["start"]), 3)
            if chapters[index].get("chapter_type") == "CRITICAL_EVALUATION":
                # The swell peaks on act 4's first word, so a long one starts over act 3's last words (7 dB lower there).
                length = self._length("reverse_cymbal_swell")
                at = float(chapters[index]["start"]) - length if self._has("reverse_cymbal_swell") else pause
                add("reverse_cymbal_swell", at, "transitions", "act 3 to 4")
            else:
                add("act_sub_drop", pause, "transitions", f"act {index} to {index + 1}")
        found += self._twists(twist_budget(self.total, sum(1 for cue in found if cue.bus == "transitions")))
        for scene in plan.get("scenes", []):
            for piece in scene.get("slices", []):
                at = float(piece.get("at") or 0.0)
                if piece.get("kind") == "map":
                    add("map_radar_sweep", at, "ui", "the satellite map cuts in")
                    add("map_gps_lock_beep", at + 1.0, "ui", "the map locks on")
                elif piece.get("kind") == "infographic":
                    add("chart_bar_rise", at + 0.05, "ui", "a data slide opens")
                elif piece.get("kind") == "cta" and isinstance(piece.get("click"), (int, float)):
                    # The CTA card's cursor presses its button (#1223): a click well under the voice.
                    click = self._cue("subscribe_click", at + float(piece["click"]), "ui", "the CTA's cursor clicks subscribe")
                    click.gain_db = round((click.gain_db or 0.0) + cta.CLICK_DB, 2)
                    found.append(click)
        for start in overlays.hero_starts(events):
            add("hero_card_slide", start, "ui", "a hero card slides in")
            add("digital_counter_tick", start + overlays.SLIDE_MS / 1000, "ui", "the hero number lands")
        for start, negative in _cards(events):
            add("alert_red_subtle" if negative else "stat_card_pop", start, "ui", "a number card appears")
        for start in sorted({round(event.start, 3) for event in events if event.style in ("ThirdTitle", "ThirdValue")}):
            add("lower_third_swipe", start, "ui", "a lower third appears")
        kept = [cue for cue in found if 0.0 <= cue.at < self.total - 0.1 and (cue.file is not None or cue.fallback is not None)]
        return sorted(kept, key=lambda cue: (cue.at, cue.name))

    def _twists(self, most: int = MAX_TWISTS) -> list[Cue]:
        """A twist sound on a scene that turns ("But…", "Yet…", "However…") in act 3's dark part or the verdict, at most
        ``most`` (``twist_budget``)."""
        act3 = _scenes_of(self.script, self.timeline, "ENGINEERING_SOLUTION")
        from_index = min(len(act3), math.ceil(len(act3) * (1.0 - DARK_SHARE))) if act3 else 0
        split = dark_split(self.script, self.timeline, minimum=1)
        candidates = [pair for pair in act3[from_index:] if split is None or float(pair[0]["start"]) >= split - 1e-6]
        candidates += _scenes_of(self.script, self.timeline, "CRITICAL_EVALUATION")
        found = []
        for timed, written in candidates:
            text = str(written.get("narration_text") or "").lstrip()
            if not TWIST.match(text):
                continue
            words = text.casefold()
            name = ("power_down_failure" if any(word in words for word in POWER_WORDS)
                    else "warning_sonar_ping" if any(word in words for word in WARNING_WORDS) else "silence_vacuum_suck")
            start = float(timed["start"])
            at = max(0.0, start - self._length(name)) if name == "silence_vacuum_suck" else start
            cue = self._cue(name, at, "transitions", f"twist: {text[:40]}")
            if cue.file is not None:
                found.append(cue)
            if len(found) >= most:
                break
        return found

    def _has(self, name: str) -> bool:
        return audiolib.find_sfx(name, self.run_dir) is not None

    def _length(self, name: str) -> float:
        found = audiolib.find_sfx(name, self.run_dir)
        entry = found[1] if found else None
        value = entry.get("duration_sec") if isinstance(entry, dict) else None
        return float(value) if isinstance(value, (int, float)) and value > 0 else DEFAULT_LENGTHS.get(name, 1.0)

    def _cue(self, name: str, at: float, bus: str, reason: str) -> Cue:
        at = round(max(0.0, at), 3)
        over = over_voice(at, self.spans)
        found = audiolib.find_sfx(name, self.run_dir)
        if found is None:
            fallback = (UI_FALLBACK.get(name) if bus == "ui" else ("act_hit" if name in HIT_FALLBACK else None))
            levels = SYNTH_LEVELS.get(fallback or "")
            gain = None
            if levels and bus == "transitions":
                gain = hit_gain_db(levels["max_momentary_lufs"], levels["true_peak_dbtp"], over)
            elif levels:
                gain = ui_gain_db(levels["sample_peak_dbfs"], over)
            return Cue(name, at, bus, over, None, None, fallback, gain, 1.5, reason)
        file, entry = found
        length = float(entry["duration_sec"]) if isinstance(entry, dict) and isinstance(entry.get("duration_sec"), (int, float)) else 4.0
        if bus == "transitions":
            momentary, peak = audiolib.level_of(entry, "max_momentary_lufs"), entry.get("true_peak_dbtp") if isinstance(entry, dict) else None
            if momentary is None or not isinstance(peak, (int, float)):
                measured = self.measure(file) or {}
                momentary = measured.get("max_momentary_lufs", -14.0) if momentary is None else momentary
                peak = measured.get("true_peak_dbtp", -1.0) if not isinstance(peak, (int, float)) else peak
            gain = hit_gain_db(momentary, float(peak), over)
        else:
            peak = audiolib.level_of(entry, "sample_peak_dbfs")
            if peak is None:
                peak = (self.measure(file) or {}).get("sample_peak_dbfs", -1.0)
            gain = ui_gain_db(peak, over)
        return Cue(name, at, bus, over, file, entry, None, gain, min(max(length, 0.1), 4.0), reason)


def _cards(events: Sequence[overlays.Event]) -> list[tuple[float, bool]]:
    """Each ordinary number card's start, and whether its number is a loss (shown with the subtle alert instead)."""
    starts = sorted({round(event.start, 3) for event in events if event.style == "Accent" and event.slide == overlays.CARD_SLIDE})
    found = []
    for start in starts:
        words = " ".join(event.text for event in events if event.style in ("CardTitle", "CardValue", "CardSub")
                         and abs(event.start - start) < 1e-3).casefold()
        value = " ".join(event.text for event in events if event.style == "CardValue" and abs(event.start - start) < 1e-3).strip()
        negative = value.startswith(("-", "−")) or any(word in words for word in NEGATIVE_WORDS)
        found.append((start, negative))
    return found


# -- FFmpeg ------------------------------------------------------------------------------------------------------------------

def _head(ffmpeg: Path) -> list[str]:
    return [str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error", "-y"]


def _tail(label: str, output: Path) -> list[str]:
    return ["-map", f"[{label}]", "-ar", str(RATE), "-ac", "2", "-c:a", "pcm_s16le", str(output)]


def music_argv(ffmpeg: Path, spans: Sequence[MusicSpan], parts: Sequence[Segment], gaps: Sequence[tuple[float, float]],
               total: float, output: Path) -> tuple[list[str], list[Path]]:
    """The music bus: each stretch's track (or the synthesised pad) at its target, crossfaded; the EQ pocket; act and swell."""
    argv, graph, labels, files = _head(ffmpeg), [], [], []
    index = 0
    half = CROSSFADE / 2
    for number, span in enumerate(spans):
        first, last = number == 0, number == len(spans) - 1
        start = max(0.0, span.start - (0.0 if first else half))
        end = min(total, span.end + (0.0 if last else half))
        length = max(0.5, end - start)
        fade_in = 1.0 if first else CROSSFADE
        fade_out = min(4.0, length / 3) if last else CROSSFADE
        fades = f"afade=t=in:d={min(fade_in, length / 2):.3f},afade=t=out:st={max(0.0, length - fade_out):.3f}:d={min(fade_out, length):.3f}"
        if span.track is not None:
            files.append(span.track)
            argv += ["-stream_loop", "-1", "-i", str(span.track)]
            level = (f"volume={span.level - span.measured:.2f}dB" if span.measured is not None
                     else f"loudnorm=I={span.level:g}:TP=-8:LRA=7")
            graph.append(f"[{index}:a]aformat=sample_rates={RATE}:channel_layouts=stereo,atrim=0:{length:.3f},asetpts=PTS-STARTPTS,"
                         f"{level},{fades},adelay={int(round(start * 1000))}:all=1[m{number}]")
            index += 1
        else:
            mood = span.mood
            cutoff = overlays.MOODS.get(mood, overlays.MOODS["reflective_ambient"])[1]
            argv += ["-f", "lavfi", "-i", f"aevalsrc=exprs='{overlays.mood_expression(mood)}':s={overlays.BED_RATE}:c=mono:d={length:.3f}",
                     "-f", "lavfi", "-i", f"aevalsrc=exprs='{overlays.pulse_expression(mood)}':s={overlays.BED_RATE}:c=mono:d={length:.3f}"]
            graph.append(f"[{index}:a]lowpass=f={cutoff},lowpass=f={cutoff * 2}[pad{number}];[{index + 1}:a]lowpass=f=140[sub{number}];"
                         f"[pad{number}][sub{number}]amix=inputs=2:normalize=0,aresample={RATE},pan=stereo|c0=c0|c1=c0,"
                         f"aecho=0.8:0.6:90|170:0.25|0.15,loudnorm=I={span.level:g}:TP=-8:LRA=6,{fades},"
                         f"adelay={int(round(start * 1000))}:all=1[m{number}]")
            index += 2
        labels.append(f"[m{number}]")
    shape = f"pow(10,(({act_expression(parts)})+({swell_expression(gaps, total)}))/20)"
    silence, mix = soundscape.full_length_mix(labels, index, total, "stereo")
    argv += silence
    graph.append(f"{mix},{MUSIC_EQ},volume='{shape}':eval=frame[bed]")
    return argv + ["-filter_complex", ";".join(graph)] + _tail("bed", output), files


def ambience_argv(ffmpeg: Path, layers: Sequence[dict[str, Any]], l_vo: float, total: float, output: Path) -> tuple[list[str], list[Path]] | None:
    """The ambient bus: each tag's stretches at L_VO - 17 - P_mask, faded; band-limited with its 2 kHz pocket."""
    if not layers:
        return None
    argv, graph, labels, files = _head(ffmpeg), [], [], []
    for index, layer in enumerate(layers):
        spans, tag = layer["spans"], layer["tag"]
        stop = min(total, max(end for _, end in spans) + soundscape.FADE)
        file = layer["file"]
        if file is not None:
            files.append(file)
            argv += ["-stream_loop", "-1", "-i", str(file)]
            level = (f"volume={layer['target_lufs'] - layer['measured']:.2f}dB" if layer.get("measured") is not None
                     else f"loudnorm=I={layer['target_lufs']:g}:TP=-9:LRA=7")
            chain = f"[{index}:a]aformat=sample_rates={RATE}:channel_layouts=mono,atrim=0:{stop:.3f},asetpts=PTS-STARTPTS,{level}"
        else:
            source, filters = soundscape.RECIPES[tag]
            argv += ["-f", "lavfi", "-i", f"{source}:d={stop:.3f}"]
            # The recipe's gain brings it to -31 LUFS; the rest of the way to its target.
            chain = f"[{index}:a]{filters},volume={soundscape.GAINS[tag]:.4f},volume={layer['target_lufs'] - soundscape.SFX_LUFS:.2f}dB"
        graph.append(f"{chain},volume='{soundscape.envelope(spans)}':eval=frame[s{index}]")
        labels.append(f"[s{index}]")
    silence, mix = soundscape.full_length_mix(labels, len(layers), total, "mono")
    argv += silence
    graph.append(f"{mix},pan=stereo|c0=0.7071*c0|c1=0.7071*c0,{AMBIENT_EQ}[room]")
    return argv + ["-filter_complex", ";".join(graph)] + _tail("room", output), files


def cues_argv(ffmpeg: Path, cues: Sequence[Cue], total: float, output: Path, label: str) -> tuple[list[str], list[Path]] | None:
    """One bus of hits or clicks, each at its moment and gain; a missing file plays its synthesised stand-in, if any."""
    if not cues:
        return None
    argv, graph, labels, files = _head(ffmpeg), [], [], []
    index = 0
    for number, cue in enumerate(cues):
        delay = int(round(cue.at * 1000))
        if cue.file is not None:
            files.append(cue.file)
            argv += ["-i", str(cue.file)]
            graph.append(f"[{index}:a]aformat=sample_rates={RATE}:channel_layouts=stereo,atrim=0:{cue.length + 0.5:.3f},"
                         f"volume={cue.gain_db or 0.0:.2f}dB,adelay={delay}:all=1[c{number}]")
            index += 1
        elif cue.fallback == "act_hit":
            # The old mix's act hit (a sub-drop and a soft whoosh), set by the hit formula like a library file.
            argv += ["-f", "lavfi", "-i", soundscape.HIT[0], "-f", "lavfi", "-i", soundscape.WHOOSH[0]]
            graph.append(f"[{index}:a]{soundscape.HIT[1]},volume={soundscape.HIT_GAIN:.4f}[h{number}];"
                         f"[{index + 1}:a]{soundscape.WHOOSH[1]},volume={soundscape.WHOOSH_GAIN:.4f}[w{number}];"
                         f"[h{number}][w{number}]amix=inputs=2:normalize=0,pan=stereo|c0=c0|c1=c0,volume={cue.gain_db or 0.0:.2f}dB,"
                         f"adelay={delay}:all=1[c{number}]")
            index += 2
        elif cue.fallback in soundscape.UI_SOUNDS:
            source, gain, _length = soundscape.UI_SOUNDS[cue.fallback]
            argv += ["-f", "lavfi", "-i", source]
            graph.append(f"[{index}:a]highpass=f=60,lowpass=f=7000,volume={gain:.4f},pan=stereo|c0=c0|c1=c0,volume={cue.gain_db or 0.0:.2f}dB,"
                         f"adelay={delay}:all=1[c{number}]")
            index += 1
        else:
            continue
        labels.append(f"[c{number}]")
    if not labels:
        return None
    silence, mix = soundscape.full_length_mix(labels, index, total, "stereo")
    argv += silence
    graph.append(f"{mix}[{label}]")
    return argv + ["-filter_complex", ";".join(graph)] + _tail(label, output), files


def master_filter(buses: Sequence[str], gain_db: float = 0.0) -> str:
    """Input 1 is the voice, then each bus in ``buses`` order (music first when there is music): the voice's high-pass,
    the soft voice-keyed sidechain on the music, all five summed into the -1 dB limiter."""
    music = "music" in buses
    parts = [f"[1:a]{VOICE_EQ},apad" + (",asplit=2[voice][key]" if music else "[voice]")]
    layers = ["[voice]"]
    for offset, name in enumerate(buses, start=2):
        if name == "music":
            parts.append(f"[{offset}:a][key]{SIDECHAIN}[music]")
        else:
            parts.append(f"[{offset}:a]anull[{name}]")
        layers.append(f"[{name}]")
    trim = f",volume={gain_db:.2f}dB" if abs(gain_db) >= 0.01 else ""
    parts.append(f"{''.join(layers)}amix=inputs={len(layers)}:normalize=0:duration=first{trim},{LIMITER}[audio]")
    return ";".join(parts)


def correction_db(measured: float | None) -> float:
    """The corrective gain for a master outside -16 to -15.5 LUFS (0 inside, or when it could not be measured)."""
    if measured is None or not math.isfinite(measured) or measured < -60:
        return 0.0
    if MASTER_RANGE[0] <= measured <= MASTER_RANGE[1]:
        return 0.0
    return round(max(-MAX_CORRECTION_DB, min(MAX_CORRECTION_DB, MASTER_TARGET - measured)), 2)


def narration_level(measured: dict[str, float] | None) -> tuple[float, bool]:
    """L_VO: the narration's measured loudness, or -16 LUFS when it could not be measured (or is silence)."""
    value = (measured or {}).get("integrated_lufs")
    if isinstance(value, (int, float)) and math.isfinite(value) and -40.0 <= value <= -6.0:
        return round(float(value), 2), True
    return L_VO_DEFAULT, False


def report(planner: Planner, spans: Sequence[MusicSpan], parts: Sequence[Segment], layers: Sequence[dict[str, Any]],
           cues: Sequence[Cue], measured_vo: bool) -> dict[str, Any]:
    return {
        "schema_version": 1, "mode": "auto", "l_vo_lufs": planner.l_vo, "l_vo_measured": measured_vo,
        "formulas": {"music": "L_VO - 15 - P_mask + delta_act", "ambient": "L_VO - 17 - P_mask", "p_mask": "clip((R_vocal - 0.20) * 12, 0, 6)",
                     "transitions": "max momentary -21 LUFS, TP <= -6 dBTP, -7 dB over the voice",
                     "ui": "sample peak -21 dBFS over the voice, -17 dBFS in a pause"},
        "music": {"eq": MUSIC_EQ, "sidechain": SIDECHAIN,
                  "acts": [{"act": part.act, "mood": part.mood, "start": part.start, "end": part.end,
                            "delta_act_db": ACT_DELTA.get(part.act, 0.0)} for part in parts],
                  "spans": [{"mood": span.mood, "start": round(span.start, 3), "end": round(span.end, 3),
                             "track": span.track.name if span.track else None, "source": "library" if span.track else "synth",
                             "r_vocal": span.r_vocal, "p_mask_db": mask_penalty(span.r_vocal), "target_lufs": span.level,
                             "measured_lufs": span.measured} for span in spans],
                  "swell": {"pauses": [list(gap) for gap in planner.gaps], "db": SWELL_DB, "release_s": RELEASE, "attack_s": ATTACK,
                            "lookahead_s": LOOKAHEAD}},
        "ambient": {"eq": AMBIENT_EQ, "tags": [{"tag": layer["tag"], "source": "library" if layer["file"] else "synth",
                                                 "r_vocal": layer["r_vocal"], "p_mask_db": layer["penalty_db"],
                                                 "target_lufs": layer["target_lufs"]} for layer in layers]},
        "transitions": [_cue_report(cue) for cue in cues if cue.bus == "transitions"],
        "ui": [_cue_report(cue) for cue in cues if cue.bus == "ui"],
        "voice": {"eq": VOICE_EQ}, "master": {"limiter": LIMITER, "range_lufs": list(MASTER_RANGE)},
        "notes": list(planner.notes),
    }


def _cue_report(cue: Cue) -> dict[str, Any]:
    return {"name": cue.name, "at": cue.at, "over_voice": cue.over_voice, "source": "library" if cue.file else f"synth:{cue.fallback}",
            "gain_db": cue.gain_db, "reason": cue.reason}


__all__ = ["Planner", "act_db", "ambient_target", "correction_db", "dark_split", "hit_gain_db", "mask_penalty", "master_filter",
           "music_target", "pauses", "segments", "swell_db", "ui_gain_db", "voice_spans"]
