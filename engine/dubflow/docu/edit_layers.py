"""A documentary as a layered Chỉnh sửa draft, built from two named renders (ADR-0063, Issue #1074).

The full render (graphics, music and sound effects on, the auto mix of #1026) bakes every layer into the film, so the
editor cannot change any of them. The picture+voice render has none. This module puts back, over the clean film, what
the full render had baked in, each as an item the editor can move, trim, mute or restyle:

* audio clips (Âm thanh):
  - the auto mix's music, one clip per act span: the same library track (or the synthesised pad), the engine's EQ
    pocket baked into a working copy, its level ``target + act delta - measured`` and its cross-fades;
  - each ambience stretch: the tag's file through the engine's ambience EQ, at ``L_VO - 17 - P_mask``, 0.5 s fades,
    playing the same part of the loop the full render played;
  - every transition and UI cue at its time and gain (from the render's ``audio_mix_report.json``);
* texts (Chữ): the number cards, the hero card and the lower thirds at their film times;
* subtitles (Phụ đề): the English captions as an editable track, never burned on export;
* markers: the acts, act 3's dark turn and every scene.

No clip ducks the narration (the editor's ``duck_db`` lowers the main sound under a clip, and music plays under the
whole film). What the editor cannot do is left out and said in the report: the music's swell in pauses and the soft
sidechain on consonants.

The draft's sound is then mixed down offline with the editor's own export chain (trim, fades, volume, delay, a sum
without normalisation and the -1 dB limiter) and measured (EBU R128). A uniform trim brings it into -16 to -15.5 LUFS,
as the full render's master correction did. The user's previous draft is kept as a version (Phiên bản), and so is the
new one, before it replaces ``.dubflow-work/edit/project.json``. Its ``agent`` mark tells an open Chỉnh sửa to load it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any, Callable, Sequence

from . import audiolib, automix, cta, overlays, roughcut, soundscape, visual
from . import labels as label_rule
from .project import LANGUAGE_NAMES, DocuError, captions_name, project_language, work_dir, write_json

RENDERS = "renders"
LAYERS = ("layers", "edit")
REPORT = "layers_report.json"
VERSIONS = "versions"
MAX_VERSIONS = 30
# The editor's limits (features/edit/model.ts).
MAX_AUDIO = 100
MAX_TEXTS = 50
MAX_MARKERS = 100
MAX_MARKER_CHARS = 60
MAX_TEXT_CHARS = 300
MAX_VOLUME = 2.0
MAX_FADE = 3.0
# The editor's export (edit.rs): every sound as 48 kHz stereo float, summed without normalisation, then this limiter.
EXPORT_FORMAT = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
EXPORT_LIMITER = "alimiter=limit=0.891:level=0:latency=1"
MAX_TRIM_DB = 6.0
TRIM_ROUNDS = 2
RATE = 48_000
CLEAN = {"graphics": False, "captions": False, "sfx": False, "music": "none"}

ACT_VI = {"HOOK": "Mở đầu", "PROBLEM": "Vấn đề", "ENGINEERING_SOLUTION": "Giải pháp kỹ thuật", "ENGINEERING_DARK": "Mặt tối kỹ thuật",
          "CRITICAL_EVALUATION": "Đánh giá", "ALL": "Cả phim"}
TAG_VI = {"wind_high_altitude": "Gió trên cao", "heavy_machinery_hum": "Ù máy móc", "water_turbine_roar": "Tua-bin nước",
          "data_beeps": "Phòng điều khiển", "construction_site": "Công trường", "city_traffic": "Giao thông", "flowing_water": "Nước chảy",
          "rain": "Mưa", "crowd_murmur": "Đám đông", "industrial_metal": "Kim loại công nghiệp", "desert_wind_sand": "Gió cát",
          "electrical_hv_hum": "Ù điện cao thế", "underground_cavern_rumble": "Rung trầm dưới lòng đất",
          "server_room_cooling": "Quạt làm mát", "ocean_waves_offshore": "Sóng biển", "steel_bridge_creak": "Thép cầu kẽo kẹt",
          "steam_pressure_hiss": "Hơi nước áp suất", "sub_zero_ice_crack": "Băng nứt"}
# The looks of the film's graphics as Chữ texts (x, y: the box's centre as a share of the frame).
CARD = {"font": "Segoe UI", "color": "#FFFFFF", "outline": "#38BDF8", "outline_width": 2, "box": "#0F172A", "box_opacity": 0.9,
        "bold": True, "italic": False, "animation": "pop", "anim_duration": 0.4, "size": 54, "align": "center",
        "x": 0.76, "y": 0.2, "w": 0.36, "shadow": 0}
HERO = {**CARD, "size": 64, "x": 0.27, "y": 0.5, "w": 0.4, "animation": "slide-up"}
# A tutorial's STEP banner (#1201), top left as the render draws it.
STEP = {**CARD, "outline": "#FAC822", "size": 56, "align": "left", "x": 0.25, "y": 0.14, "w": 0.46, "animation": "fade"}
THIRD = {"font": "Segoe UI", "color": "#FFFFFF", "outline": "#000000", "outline_width": 0, "box": "#0F172A", "box_opacity": 0.85,
         "bold": True, "italic": False, "animation": "fade", "anim_duration": 0.25, "size": 40, "align": "left", "shadow": 0}
SUB_STYLE = {"font": "Segoe UI", "size": 1, "primary": "#FFFFFF", "outline": "#000000", "box": "#000000", "box_opacity": 0.65,
             "outline_width": 0, "bold": False, "align": "bottom"}
_TIME = re.compile(r"(\d+):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d+):(\d{2}):(\d{2})[,.](\d{3})")

Runner = Callable[[list[str]], "tuple[int, str]"]
Probe = Callable[[Path], float]


@dataclass
class Work:
    """A file the draft plays that has to be made first: FFmpeg ``inputs`` through ``graph`` (ending in ``[out]``)."""
    path: Path
    inputs: list[str]
    graph: str
    seconds: float


@dataclass
class Clip:
    kind: str  # music, ambience, transitions, ui
    file: Path
    title: str
    at: float
    start: float
    end: float
    gain_db: float
    fade_in: float = 0.0
    fade_out: float = 0.0
    work: Work | None = None
    duration: float | None = None  # the file's length, when known without probing


@dataclass
class Layers:
    clips: list[Clip] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# ----------------------------------------------------------------------------------------------------------- inputs
def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _render(run: Path, name: Any) -> tuple[Path, dict[str, Any]]:
    from .clean_tools import checked_name
    chosen = checked_name(name)
    film = run / RENDERS / f"{chosen}.mp4"
    info = _json(film.with_suffix(".json"))
    if not film.is_file() or not isinstance(info, dict):
        raise DocuError(f"Không có bản render “{chosen}”: dựng nó với render_rough_cut save_as (xem list_renders)")
    return film, info


def _burned(options: dict[str, Any]) -> list[str]:
    words = {"graphics": "số liệu", "captions": "phụ đề", "sfx": "âm thanh môi trường", "music": "nhạc nền"}
    return [words[key] for key, clean in CLEAN.items() if options.get(key, clean) != clean]


def srt_lines(text: str) -> list[tuple[int, int, str]]:
    """The cues of an SRT, each cue's own line breaks kept (YouTube captions: two short lines)."""
    found = []
    for block in re.split(r"\r?\n\s*\r?\n", text.replace("﻿", "").strip()):
        rows = [row.strip() for row in block.splitlines() if row.strip()]
        for index, row in enumerate(rows):
            match = _TIME.search(row)
            if match:
                words = "\n".join(re.sub(r"<[^>]+>", "", value) for value in rows[index + 1:]).strip()
                h1, m1, s1, f1, h2, m2, s2, f2 = (int(value) for value in match.groups())
                start, end = ((h1 * 60 + m1) * 60 + s1) * 1000 + f1, ((h2 * 60 + m2) * 60 + s2) * 1000 + f2
                if words and end > start:
                    found.append((start, end, words))
                break
    return found


# ----------------------------------------------------------------------------------------------------------- audio
def _key(*parts: Any) -> str:
    return hashlib.sha256("|".join(str(part) for part in parts).encode("utf-8")).hexdigest()[:10]


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_")[:40] or "track"


def _span_window(index: int, count: int, start: float, end: float, total: float) -> tuple[float, float, float, float]:
    """Where a music span plays (half a cross-fade into its neighbours) and its fades, as the auto mix's music bus."""
    first, last = index == 0, index == count - 1
    half = automix.CROSSFADE / 2
    a = max(0.0, start - (0.0 if first else half))
    b = min(total, end + (0.0 if last else half))
    length = max(0.5, b - a)
    fade_in = min(1.0 if first else automix.CROSSFADE, length / 2)
    fade_out = min(min(4.0, length / 3) if last else automix.CROSSFADE, length)
    return a, length, fade_in, fade_out


def music_layers(run: Path, report: dict[str, Any], options: dict[str, Any], total: float, folder: Path,
                 measure: Callable[[Path], dict[str, float] | None]) -> Layers:
    """One clip per music span of the full render's auto mix."""
    out = Layers()
    music = report.get("music") if isinstance(report.get("music"), dict) else {}
    spans, acts = music.get("spans") or [], music.get("acts") or []
    for number, span in enumerate(spans):
        mood, start, end = str(span.get("mood") or ""), float(span.get("start") or 0.0), float(span.get("end") or 0.0)
        a, length, fade_in, fade_out = _span_window(number, len(spans), start, end, total)
        act = next((item for item in acts if abs(float(item.get("start") or 0.0) - start) < 0.01 and item.get("mood") == mood), None) \
            or next((item for item in acts if abs(float(item.get("start") or 0.0) - start) < 0.01), None) or {}
        delta = float(act.get("delta_act_db") or 0.0)
        label = "Kết mở" if mood == "outro_open_loop" else ACT_VI.get(str(act.get("act") or ""), str(act.get("act") or mood))
        target = float(span.get("target_lufs") if isinstance(span.get("target_lufs"), (int, float)) else automix.L_VO_DEFAULT - automix.MUSIC_BASE_DB)
        track: Path | None = None
        if mood == "file":
            track = Path(str(options.get("music_path") or ""))
            track = track if track.is_file() else None
        elif span.get("track"):
            track = next((path for path, _entry in audiolib.music_tracks(mood, run) if path.name == span["track"]), None)
        if track is not None:
            measured = span.get("measured_lufs") if isinstance(span.get("measured_lufs"), (int, float)) else None
            if measured is None:
                measured = (measure(track) or {}).get("integrated_lufs")
            if measured is None:
                out.notes.append(f"Không đo được độ to của nhạc {track.name}; bỏ qua đoạn nhạc này")
                continue
            work = Work(folder / f"music_{number + 1:02d}_{_slug(track.stem)}_{_key(track, length, automix.MUSIC_EQ)}.flac",
                        ["-stream_loop", "-1", "-i", str(track)],
                        f"[0:a]aformat=sample_rates={RATE}:channel_layouts=stereo,atrim=0:{length:.3f},asetpts=PTS-STARTPTS,"
                        f"{automix.MUSIC_EQ}[out]", length)
            title = f"Nhạc – {label}: {track.stem}"
            gain = target + delta - float(measured)
        else:
            if span.get("track"):
                out.notes.append(f"Không còn bản nhạc {span['track']} trong thư viện: dùng nhạc tổng hợp thay")
            cutoff = overlays.MOODS.get(mood, overlays.MOODS["reflective_ambient"])[1]
            source = mood if mood in overlays.MOODS else "reflective_ambient"
            work = Work(folder / f"music_{number + 1:02d}_synth_{_slug(source)}_{_key(source, length, target)}.flac",
                        ["-f", "lavfi", "-i", f"aevalsrc=exprs='{overlays.mood_expression(source)}':s={overlays.BED_RATE}:c=mono:d={length:.3f}",
                         "-f", "lavfi", "-i", f"aevalsrc=exprs='{overlays.pulse_expression(source)}':s={overlays.BED_RATE}:c=mono:d={length:.3f}"],
                        f"[0:a]lowpass=f={cutoff},lowpass=f={cutoff * 2}[pad];[1:a]lowpass=f=140[sub];"
                        f"[pad][sub]amix=inputs=2:normalize=0,aresample={RATE},pan=stereo|c0=c0|c1=c0,aecho=0.8:0.6:90|170:0.25|0.15,"
                        f"loudnorm=I={target:g}:TP=-8:LRA=6,aresample={RATE},{automix.MUSIC_EQ}[out]", length)
            title = f"Nhạc – {label}: nhạc tổng hợp ({source})"
            gain = delta
        out.clips.append(Clip("music", work.path, title, a, 0.0, length, gain, fade_in, fade_out, work, length))
    return out


def ambience_layers(run: Path, report: dict[str, Any], script: dict[str, Any], timeline: dict[str, Any], folder: Path,
                    probe: Probe, measure: Callable[[Path], dict[str, float] | None]) -> Layers:
    """One clip per ambience stretch: the part of the tag's loop the full render played there, at its level."""
    out = Layers()
    ambient = report.get("ambient") if isinstance(report.get("ambient"), dict) else {}
    targets = {str(item.get("tag")): item for item in ambient.get("tags") or [] if isinstance(item, dict)}
    stretches = soundscape.stretches(script, timeline)
    scenes = sorted(timeline.get("scenes", []), key=lambda item: float(item.get("start") or 0.0))
    longest: dict[str, float] = {}
    for tag, a, b in stretches:
        longest[tag] = max(longest.get(tag, 0.0), b - a)
    made: dict[str, tuple[Work, float | None, float]] = {}
    for tag, a, b in stretches:
        if tag not in targets:
            continue
        target = float(targets[tag].get("target_lufs") or automix.ambient_target(automix.L_VO_DEFAULT, 0.2))
        if tag not in made:
            found = audiolib.find_sfx(tag, run) if targets[tag].get("source") != "synth" else None
            if found is not None:
                file, entry = found
                measured = audiolib.level_of(entry, "integrated_lufs")
                if measured is None:
                    measured = (measure(file) or {}).get("integrated_lufs")
                if measured is None:
                    out.notes.append(f"Không đo được độ to của {file.name}; bỏ qua tiếng nền {tag}")
                    made[tag] = (None, None, 0.0)  # type: ignore[assignment]
                    continue
                try:
                    period = probe(file)
                except Exception:  # noqa: BLE001 - an unreadable length: each stretch starts the loop again
                    period = 0.0
                size = (period if period > 0.5 else 0.0) + longest[tag] + 1.0
                work = Work(folder / f"amb_{_slug(tag)}_{_key(file, size, automix.AMBIENT_EQ)}.flac",
                            ["-stream_loop", "-1", "-i", str(file)],
                            f"[0:a]aformat=sample_rates={RATE}:channel_layouts=mono,atrim=0:{size:.3f},asetpts=PTS-STARTPTS,"
                            f"pan=stereo|c0=0.7071*c0|c1=0.7071*c0,{automix.AMBIENT_EQ}[out]", size)
                made[tag] = (work, period if period > 0.5 else None, target - float(measured))
            elif tag in soundscape.RECIPES:
                source, filters = soundscape.RECIPES[tag]
                size = longest[tag] + 1.0
                work = Work(folder / f"amb_{_slug(tag)}_synth_{_key(tag, size)}.flac", ["-f", "lavfi", "-i", f"{source}:d={size:.3f}"],
                            f"[0:a]{filters},volume={soundscape.GAINS[tag]:.4f},aresample={RATE},"
                            f"pan=stereo|c0=0.7071*c0|c1=0.7071*c0,{automix.AMBIENT_EQ}[out]", size)
                made[tag] = (work, None, target - soundscape.SFX_LUFS)
            else:
                continue
        work, period, gain = made[tag]
        if work is None:
            continue
        offset = (a % period) if period else 0.0
        inside = [str(item["scene_id"]) for item in scenes if float(item["start"]) >= a - 0.01 and float(item["end"]) <= b + 0.01]
        where = f"{inside[0]}–{inside[-1]}" if len(inside) > 1 else (inside[0] if inside else f"{a:.0f}s")
        fade = min(soundscape.FADE, (b - a) / 2)
        out.clips.append(Clip("ambience", work.path, f"SFX nền – {TAG_VI.get(tag, tag)} ({where})", a, offset, offset + (b - a), gain,
                              fade, fade, work, work.seconds))
    return out


def cue_layers(run: Path, report: dict[str, Any], folder: Path, probe: Probe) -> Layers:
    """Every transition and UI cue the full render placed, at its time and gain."""
    out = Layers()
    for bus, word in (("transitions", "SFX chuyển"), ("ui", "SFX giao diện")):
        for cue in report.get(bus) or []:
            if not isinstance(cue, dict) or not isinstance(cue.get("gain_db"), (int, float)):
                continue
            name, at, gain = str(cue.get("name") or ""), float(cue.get("at") or 0.0), float(cue["gain_db"])
            source = str(cue.get("source") or "")
            title = f"{word} – {name}" + (f" ({cue['reason']})" if cue.get("reason") else "")
            found = audiolib.find_sfx(name, run) if source == "library" else None
            if found is not None:
                file, entry = found
                listed = entry.get("duration_sec") if isinstance(entry, dict) else None
                length = min(max(float(listed), 0.1), 4.0) if isinstance(listed, (int, float)) and listed > 0 else 4.0
                try:
                    seconds = probe(file)
                except Exception:  # noqa: BLE001
                    out.notes.append(f"Không đọc được {file.name}; bỏ qua {name}")
                    continue
                end = min(seconds, length + 0.5)
                work = None
                if gain > 20 * math.log10(MAX_VOLUME):
                    # Louder than the editor's volume reaches: the rest goes into a working copy.
                    extra = gain - 6.0
                    work = Work(folder / f"cue_{_slug(name)}_{_key(file, extra)}.flac", ["-i", str(file)],
                                f"[0:a]aformat=sample_rates={RATE}:channel_layouts=stereo,volume={extra:.2f}dB[out]", seconds)
                    file, gain = work.path, 6.0
                out.clips.append(Clip(bus, file, title, at, 0.0, end, gain, 0.0, min(0.25, end / 5), work, seconds))
                continue
            fallback = source.removeprefix("synth:") if source.startswith("synth:") else None
            if fallback == "act_hit":
                seconds = soundscape.HIT_SECONDS
                work = Work(folder / f"cue_act_hit_{_key(soundscape.HIT, soundscape.WHOOSH)}.flac",
                            ["-f", "lavfi", "-i", soundscape.HIT[0], "-f", "lavfi", "-i", soundscape.WHOOSH[0]],
                            f"[0:a]{soundscape.HIT[1]},volume={soundscape.HIT_GAIN:.4f}[h];[1:a]{soundscape.WHOOSH[1]},"
                            f"volume={soundscape.WHOOSH_GAIN:.4f}[w];[h][w]amix=inputs=2:normalize=0,aresample={RATE},pan=stereo|c0=c0|c1=c0[out]",
                            seconds)
            elif fallback in soundscape.UI_SOUNDS:
                lavfi, level, seconds = soundscape.UI_SOUNDS[fallback]
                work = Work(folder / f"cue_{_slug(fallback)}_{_key(lavfi, level)}.flac", ["-f", "lavfi", "-i", lavfi],
                            f"[0:a]highpass=f=60,lowpass=f=7000,volume={level:.4f},aresample={RATE},pan=stereo|c0=c0|c1=c0[out]", seconds)
            else:
                out.notes.append(f"Không có tiếng {name} trong thư viện; bỏ qua")
                continue
            out.clips.append(Clip(bus, work.path, title + " (tổng hợp)", at, 0.0, seconds, gain, 0.0, min(0.25, seconds / 5), work, seconds))
    return out


# ----------------------------------------------------------------------------------------------------------- texts
def graphic_events(script: dict[str, Any], timeline: dict[str, Any], plan: dict[str, Any], language: str = "en",
                   rule: Any = label_rule.RULE) -> list[overlays.Event]:
    """The number cards, hero card and lower thirds the full render drew, at their film times (roughcut.run's events).
    ``rule``: the render's ``label_rule`` (#1285); a render without one drew every lower third in its usual window."""
    bar = max((roughcut._even(float(item["framing"].get("letterbox") or 0.0) * roughcut.HEIGHT)
               for item in plan.get("sources", []) if isinstance(item.get("framing"), dict) and item["framing"].get("letterbox")), default=0)
    # A scene shown as a data slide a slice still draws gets no card, as in the render (#1173).
    return overlays.clear_spans(overlays.graphic_events(script, timeline, bar, roughcut.slide_scenes(plan), language,
                                                        overlays.opening(plan),
                                                        label_rule.place(script, timeline, plan, overlays.opening(plan))
                                                        if rule else None),
                                roughcut.generated_spans(plan))


def text_items(events: Sequence[overlays.Event]) -> list[dict[str, Any]]:
    """The film's graphics as Chữ texts (without ids): one per card, hero card or lower third."""
    groups: list[dict[str, Any]] = []
    for event in sorted(events, key=lambda item: (item.start, item.style)):
        kind = ("hero" if event.style.startswith("Hero") else "card" if event.style.startswith("Card")
                else "third" if event.style.startswith("Third") else "step" if event.style.startswith("Step") else None)
        if kind is None:
            continue
        group = next((item for item in groups if item["kind"] == kind and abs(item["at"] - event.start) < 0.02), None)
        if group is None:
            group = {"kind": kind, "at": event.start, "end": event.end, "parts": {}, "pos": None}
            groups.append(group)
        group["end"] = max(group["end"], event.end)
        group["parts"][event.style] = event.text
        if event.style == "ThirdTitle" and event.pos is not None:
            group["pos"] = event.pos
        if event.style == "ThirdValue" and event.pos is not None and group["pos"] is None:
            group["pos"] = event.pos
    texts = []
    for group in sorted(groups, key=lambda item: item["at"]):
        parts = group["parts"]
        if group["kind"] == "step":
            text = "\n".join(value for value in (parts.get("StepTag"), parts.get("StepText")) if value)
            look = dict(STEP)
        elif group["kind"] == "third":
            text = "\n".join(value for value in (parts.get("ThirdTitle"), parts.get("ThirdValue")) if value)
            width = min(0.6, max(0.12, 0.012 * max(len(row) for row in text.split("\n")) + 0.04))
            x, y = group["pos"] or (110, roughcut.HEIGHT - 120)
            look = {**THIRD, "w": round(width, 3), "x": round(min(0.95, x / roughcut.WIDTH + width / 2), 3), "y": round(y / roughcut.HEIGHT, 3)}
        else:
            prefix = "Hero" if group["kind"] == "hero" else "Card"
            text = "\n".join(value for value in (parts.get(f"{prefix}Value"), parts.get(f"{prefix}Title"), parts.get(f"{prefix}Sub")) if value)
            look = dict(HERO if group["kind"] == "hero" else CARD)
        if text.strip():
            texts.append({"text": text[:MAX_TEXT_CHARS], "at": round(group["at"], 3), "duration": round(max(1.0, group["end"] - group["at"]), 3),
                          "kind": group["kind"], **look})
    return texts


def marker_items(script: dict[str, Any], timeline: dict[str, Any], report: dict[str, Any]) -> list[dict[str, Any]]:
    """The acts, act 3's dark turn and every scene, as markers (without ids), at most the editor's limit."""
    acts = []
    for index, chapter in enumerate(sorted(timeline.get("chapters", []), key=lambda item: float(item.get("start") or 0.0))):
        name = ACT_VI.get(str(chapter.get("chapter_type") or ""), str(chapter.get("chapter_type") or ""))
        acts.append({"at": round(float(chapter["start"]), 3), "label": f"Hồi {index + 1}: {name}"[:MAX_MARKER_CHARS]})
    music = report.get("music") if isinstance(report.get("music"), dict) else {}
    dark = next((float(item["start"]) for item in music.get("acts") or [] if item.get("act") == "ENGINEERING_DARK"), None)
    if dark is not None:
        acts.append({"at": round(dark, 3), "label": "Hồi 3C: Mặt tối kỹ thuật"})
    said = {scene.get("scene_id"): str(scene.get("narration_text") or "") for chapter in script.get("chapters", [])
            for scene in chapter.get("scenes", [])}
    scenes = []
    for scene in sorted(timeline.get("scenes", []), key=lambda item: float(item.get("start") or 0.0)):
        if scene.get("cta") in cta.KIND_VI:
            # A CTA insert (#1223): marked where it starts, before its line.
            acts.append({"at": round(max(0.0, float(scene["start"]) - cta.LEAD), 3), "label": cta.KIND_VI[scene["cta"]]})
            continue
        label = " ".join(f"{scene['scene_id']} · {said.get(scene['scene_id'], '')}".split())
        scenes.append({"at": round(float(scene["start"]), 3),
                       "label": label if len(label) <= MAX_MARKER_CHARS else label[:MAX_MARKER_CHARS - 3] + "…"})
    kept = acts + scenes[:max(0, MAX_MARKERS - len(acts))]
    return sorted(kept, key=lambda item: item["at"])


# ----------------------------------------------------------------------------------------------------------- the draft
def volume_of(gain_db: float) -> float:
    return round(min(MAX_VOLUME, 10 ** (gain_db / 20)), 4)


def assemble(*, film: Path, title: str, duration: float, clips: Sequence[Clip], texts: Sequence[dict[str, Any]],
             lines: Sequence[tuple[int, int, str]], markers: Sequence[dict[str, Any]], previous: dict[str, Any] | None,
             mark: dict[str, Any], main_volume: float = 1.0, language: str = "en", cuts: Sequence[float] = (),
             stills: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    """The editor's draft (schema 4) of the clean film with every layer, ids numbered as the editor numbers them. The
    Phụ đề track is the film's language (#1184): "Phụ đề tiếng Đức" (``de``) for a German film. ``cuts``: where the
    film's one segment is split (a CTA insert is a segment of its own, #1223); ``stills``: pictures laid over the film
    (``path``, ``title``, ``width``, ``height``, ``at``, ``length``, ``x``, ``y``, ``w``, ``fade_in``, ``fade_out``)."""
    counter = 0

    def new_id(letter: str) -> str:
        nonlocal counter
        counter += 1
        return f"{letter}{counter}"

    audio = []
    for clip in clips:
        length = clip.duration if clip.duration is not None else clip.end
        audio.append({"id": new_id("a"), "source": {"kind": "file", "path": str(clip.file)}, "title": clip.title[:300],
                      "duration": round(max(length, clip.end), 3), "at": round(max(0.0, clip.at), 3), "start": round(clip.start, 3),
                      "end": round(clip.end, 3), "volume": volume_of(clip.gain_db), "fade_in": round(min(MAX_FADE, max(0.0, clip.fade_in)), 3),
                      "fade_out": round(min(MAX_FADE, max(0.0, clip.fade_out)), 3), "duck_db": 0})
    shown = [{"id": new_id("t"), **{key: value for key, value in item.items() if key != "kind"}} for item in texts]
    marked = [{"id": new_id("k"), **item} for item in markers]
    rows = [{"id": f"c{index + 1}", "start_ms": start, "end_ms": end, "text": words} for index, (start, end, words) in enumerate(lines)]
    lang = "de" if language == "de" else "en"
    track = {"id": f"t-{lang}", "name": f"Phụ đề {LANGUAGE_NAMES[lang]}", "lang": lang, "hidden": False, "burn": False,
             "style": SUB_STYLE, "lines": rows}
    bounds = [0.0] + sorted(round(at, 3) for at in cuts if 0.05 < at < duration - 0.05) + [round(duration, 3)]
    segments = [{"id": new_id("s"), "mediaId": "main", "start": a, "end": b, "speed": 1, "volume": 1}
                for a, b in zip(bounds, bounds[1:]) if b - a > 1e-3]
    segment = segments[0]
    media_items, laid = [], []
    for still in stills:
        media_id = new_id("m")
        media_items.append({"id": media_id, "kind": "file", "path": str(still["path"]), "title": str(still["title"])[:300],
                            "duration": 3600.0, "width": int(still["width"]), "height": int(still["height"]), "fps": 30,
                            "hasAudio": False})
        laid.append({"id": new_id("o"), "mediaId": media_id, "at": round(float(still["at"]), 3), "start": 0.0,
                     "end": round(float(still["length"]), 3), "x": round(float(still["x"]), 4), "y": round(float(still["y"]), 4),
                     "w": round(float(still["w"]), 4), "volume": 0, "fadeIn": round(float(still.get("fade_in") or 0.0), 1),
                     "fadeOut": round(float(still.get("fade_out") or 0.0), 1)})
    old = previous or {}
    main = next((dict(item) for item in old.get("media") or [] if isinstance(item, dict) and item.get("id") == "main"), None) or {
        "id": "main", "kind": "main", "path": str(film), "title": title, "fps": 30, "hasAudio": True, "width": roughcut.WIDTH,
        "height": roughcut.HEIGHT}
    main.update({"path": str(film), "duration": round(duration, 3)})
    draft = {"schema_version": 4, "duration": round(duration, 3), "changes": int(old.get("changes") or 0) + 1 if isinstance(old.get("changes"), int) else 1,
             "cover": old.get("cover"), "main_volume": round(min(MAX_VOLUME, main_volume), 4), "markers": marked,
             "media": [main, *media_items], "next_id": counter + 1, "overlays": laid, "segments": segments, "selected": segment["id"],
             "texts": shown, "transitions": {},
             "audio": audio, "subtitles": {"burn": False, "style": SUB_STYLE, "lines": rows, "tracks": [track], "active": track["id"]},
             "agent": mark}
    for key in ("canvas", "thumbnail"):
        if old.get(key) is not None:
            draft[key] = old[key]
    return draft


# ----------------------------------------------------------------------------------------------------------- FFmpeg
def run_quiet(argv: list[str]) -> tuple[int, str]:
    try:
        done = subprocess.run(argv, capture_output=True, timeout=1800, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as error:
        return 1, type(error).__name__
    return done.returncode, done.stderr.decode("utf-8", "replace")


def make(work: Work, ffmpeg: Path, runner: Runner) -> None:
    """The working copy, unless one with the same recipe is there already (its name carries the recipe's hash)."""
    if work.path.is_file() and work.path.stat().st_size > 0:
        return
    work.path.parent.mkdir(parents=True, exist_ok=True)
    partial = work.path.with_name(work.path.stem + ".partial.flac")
    argv = [str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error", "-y", *work.inputs, "-filter_complex", work.graph, "-map", "[out]",
            "-t", f"{work.seconds:.3f}", "-ar", str(RATE), "-ac", "2", "-c:a", "flac", "-sample_fmt", "s16", str(partial)]
    code, errors = runner(argv)
    if code != 0 or not partial.is_file():
        raise DocuError(f"Không tạo được lớp âm thanh {work.path.name}: {' '.join(errors.split())[-240:]}")
    os.replace(partial, work.path)


def mixdown_argv(ffmpeg: Path, film: Path, draft: dict[str, Any]) -> list[str]:
    """The draft's sound as the editor exports it (edit.rs mixed_script), measured with ebur128 instead of written."""
    total = float(draft["duration"])
    files: list[str] = []
    uses: dict[str, list[int]] = {}
    for index, clip in enumerate(draft["audio"]):
        path = clip["source"]["path"]
        if path not in uses:
            files.append(path)
            uses[path] = []
        uses[path].append(index)
    argv = [str(ffmpeg), "-nostdin", "-hide_banner", "-i", str(film)]
    for path in files:
        argv += ["-i", path]
    graph = [f"[0:a]{EXPORT_FORMAT},volume={float(draft.get('main_volume') or 1.0):.4f}[main]"]
    labels = ["[main]"]
    for number, path in enumerate(files, start=1):
        indexes = uses[path]
        if len(indexes) > 1:
            graph.append(f"[{number}:a]asplit={len(indexes)}" + "".join(f"[u{index}]" for index in indexes))
        else:
            graph.append(f"[{number}:a]anull[u{indexes[0]}]")
    for index, clip in enumerate(draft["audio"]):
        shown = max(0.0, min(clip["end"] - clip["start"], total - clip["at"]))
        if shown <= 0:
            graph.append(f"[u{index}]anullsink")
            continue
        chain = [f"atrim=start={clip['start']:.3f}:end={clip['start'] + shown:.3f}", "asetpts=PTS-STARTPTS", EXPORT_FORMAT]
        fade_in = min(clip["fade_in"], shown)
        fade_out = min(clip["fade_out"], shown - fade_in)
        if fade_in > 0:
            chain.append(f"afade=t=in:st=0:d={fade_in:.3f}")
        if fade_out > 0:
            chain.append(f"afade=t=out:st={shown - fade_out:.3f}:d={fade_out:.3f}")
        chain.append(f"volume={clip['volume']:.4f}")
        delay = int(round(clip["at"] * 1000))
        if delay > 0:
            chain.append(f"adelay={delay}:all=1")
        graph.append(f"[u{index}]{','.join(chain)}[s{index}]")
        labels.append(f"[s{index}]")
    graph.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:normalize=0,{EXPORT_LIMITER},ebur128=peak=true[out]")
    return argv + ["-filter_complex", ";".join(graph), "-map", "[out]", "-f", "null", "-"]


def measure_draft(ffmpeg: Path, film: Path, draft: dict[str, Any], runner: Runner) -> dict[str, float]:
    code, errors = runner(mixdown_argv(ffmpeg, film, draft))
    found = audiolib.parse_ebur128(errors) if code == 0 else None
    if not found:
        raise DocuError(f"Không đo được âm lượng bản trộn của bản nháp: {' '.join(errors.split())[-240:]}")
    return {"integrated_lufs": round(found["integrated_lufs"], 2), "true_peak_dbtp": round(found["true_peak_dbtp"], 2)}


def scale(draft: dict[str, Any], gain_db: float) -> bool:
    """Every level of the draft moved by ``gain_db``; True when one hit the editor's maximum."""
    factor = 10 ** (gain_db / 20)
    capped = False
    for holder, key in [(draft, "main_volume"), *((clip, "volume") for clip in draft["audio"])]:
        value = float(holder[key]) * factor
        capped |= value > MAX_VOLUME
        holder[key] = round(min(MAX_VOLUME, value), 4)
    return capped


# ----------------------------------------------------------------------------------------------------------- install
def _write_atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".layers.tmp")
    with partial.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    for attempt in range(20):
        try:
            os.replace(partial, path)
            return
        except PermissionError:
            # The editor is reading or writing the draft this instant.
            if attempt == 19:
                raise DocuError("Bản nháp đang được Chỉnh sửa ghi; thử lại sau giây lát") from None
            time.sleep(0.25)


def save_version(edit: Path, name: str, project: dict[str, Any]) -> str:
    """A version in Phiên bản (edit.rs saved_write's format: versions/v-<ms>.json {name, saved_at, project})."""
    folder = edit / VERSIONS
    folder.mkdir(parents=True, exist_ok=True)
    stamp = int(time.time() * 1000)
    while (folder / f"v-{stamp}.json").exists():
        stamp += 1
    write_json(folder / f"v-{stamp}.json", {"name": name[:80], "saved_at": stamp // 1000, "project": project})
    kept = sorted((path for path in folder.glob("v-*.json") if path.stem[2:].isdigit()), key=lambda path: int(path.stem[2:]), reverse=True)
    for old in kept[MAX_VERSIONS:]:
        old.unlink(missing_ok=True)
    return f"v-{stamp}"


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.samefile(b)
    except OSError:
        return False


def use_clean_film(run: Path, clean: Path, options: dict[str, Any], seconds: float) -> bool:
    """documentary.mp4 becomes the named clean render (Chỉnh sửa edits documentary.mp4); False when it already was."""
    film = run / roughcut.VIDEO
    if _same_file(film, clean):
        return False
    status_path = work_dir(run) / "render" / "status.json"
    status = _json(status_path)
    if isinstance(status, dict) and status.get("state") == "RUNNING":
        raise DocuError("Phim đang được dựng; đợi dựng xong rồi tạo bản nháp nhiều lớp")
    partial = film.with_name("documentary.layers.partial.mp4")
    partial.unlink(missing_ok=True)
    try:
        os.link(clean, partial)
    except OSError:
        shutil.copy2(clean, partial)
    try:
        os.replace(partial, film)
    except PermissionError as error:
        partial.unlink(missing_ok=True)
        raise DocuError("documentary.mp4 đang mở ở chỗ khác (trình phát hay Chỉnh sửa): đóng nó, hoặc dựng bản hình + giọng sau cùng") from error
    if isinstance(status, dict):
        status.update({"state": "COMPLETED", "path": str(film), "duration": round(seconds, 3), "overlays": overlays.describe(options)})
        write_json(status_path, status)
    return True


def _cta_stills(run: Path, inserts: Sequence[dict[str, Any]], options: dict[str, Any], folder: Path, ffmpeg: Path,
                notes: list[str]) -> list[dict[str, Any]]:
    """Each CTA card the full render drew, as a still over its insert (the editor has no animated card: the still is
    the card once its button is pressed)."""
    record = cta.record_of(run)
    language = str(record.get("language") or project_language(run))
    spans = {kind: (a, b) for kind, a, b in cta.film_spans(inserts)}
    bar = 0
    plan = _json(run / visual.PLAN) or {}
    for item in plan.get("sources", []):
        framing = item.get("framing") if isinstance(item, dict) else None
        if isinstance(framing, dict) and framing.get("letterbox"):
            bar = max(bar, roughcut._even(float(framing.get("letterbox") or 0.0) * roughcut.HEIGHT))
    stills = []
    for item in inserts:
        kind = str(item.get("kind"))
        a, b = spans[kind]
        try:
            path, (x, y, w, h) = cta.card_png(ffmpeg, folder, kind, language, b - a, bar=bar, label=str(item.get("label") or "") or None)
        except DocuError as error:
            notes.append(f"{cta.KIND_VI[kind]}: {error.message}")
            continue
        stills.append({"path": path, "title": f"Thẻ {cta.KIND_VI[kind]}", "width": w, "height": h, "at": a + cta.CARD_IN,
                       "length": max(0.5, b - a - 2 * cta.CARD_IN), "x": x / roughcut.WIDTH, "y": y / roughcut.HEIGHT,
                       "w": max(0.2, w / roughcut.WIDTH), "fade_in": cta.FADE_IN, "fade_out": cta.FADE_OUT})
    if stills:
        notes.append("Thẻ CTA trong Chỉnh sửa là ảnh tĩnh (nút đã bấm); bản đầy đủ có hoạt hình con trỏ bấm nút")
    return stills


# ----------------------------------------------------------------------------------------------------------- the step
def build(run: Path, *, full: Any, clean: Any = None, ffmpeg: Path, ffprobe: Path, install: bool = True,
          runner: Runner = run_quiet, probe: Probe | None = None,
          measure: Callable[[Path], dict[str, float] | None] | None = None) -> dict[str, Any]:
    """Build (and install) the layered Chỉnh sửa draft of ``run`` from its named full render and its clean film."""
    from engine.dubflow.product.job import probe_duration_ms
    probe = probe or (lambda path: probe_duration_ms(ffprobe, path) / 1000)
    measure = measure or (lambda path: audiolib.measure(ffmpeg, path))
    full_film, full_info = _render(run, full)
    report = full_info.get("audio_mix")
    full_options = {**overlays.DEFAULTS, **(full_info.get("options") or {})}
    if not _burned(full_options):
        raise DocuError(f"Bản “{full_info.get('name', full)}” không in sẵn lớp nào (số liệu, nhạc, âm thanh): đó là bản sạch, không phải bản đầy đủ")
    if not isinstance(report, dict) or report.get("mode") != "auto":
        raise DocuError(f"Bản “{full_info.get('name', full)}” không dùng mix auto: đặt set_render_options mix auto rồi dựng lại bản đầy đủ")
    if clean in (None, ""):
        film = run / roughcut.VIDEO
        status = _json(work_dir(run) / "render" / "status.json")
        if not film.is_file() or not isinstance(status, dict) or status.get("state") != "COMPLETED" or not isinstance(status.get("overlays"), dict):
            raise DocuError("Chưa có bản hình + giọng: dựng một bản với graphics, captions, sfx tắt và music none (save_as picture-voice)")
        clean_film, clean_options, clean_name = film, {**overlays.DEFAULTS, **status["overlays"]}, None
    else:
        clean_film, clean_info = _render(run, clean)
        clean_options, clean_name = {**overlays.DEFAULTS, **(clean_info.get("options") or {})}, clean_info.get("name", clean)
    still = _burned(clean_options)
    if still:
        raise DocuError(f"Bản hình + giọng vẫn in sẵn {', '.join(still)}: dựng lại với graphics, captions, sfx tắt và music none")
    duration = probe(clean_film)
    # The CTA inserts (#1223): both films must have them at the same places, or their layers would not line up.
    inserts = cta.placed(run, clean_film if clean_name else None)
    if cta.layout_key(cta.placed(run, full_film)) != cta.layout_key(inserts):
        raise DocuError("Bản đầy đủ và bản hình + giọng có CTA khác nhau (chỗ chèn hay độ dài): dựng lại cả hai sau cùng một set_cta")
    full_seconds = float(full_info.get("duration") or probe(full_film))
    if abs(duration - full_seconds) > 0.5:
        raise DocuError(f"Hai bản render dài khác nhau ({full_seconds:.1f} s và {duration:.1f} s): dựng lại cả hai từ cùng lời đọc")
    script = _json(run / "documentary_script.json")
    timeline = _json(run / visual.TIMELINE)
    if not isinstance(script, dict) or not isinstance(timeline, dict):
        raise DocuError("Dự án thiếu kịch bản hoặc lời đọc")
    plan = full_info.get("plan") if isinstance(full_info.get("plan"), dict) else _json(run / visual.PLAN) or {}
    timeline = cta.film_timeline(timeline, inserts)
    plan = cta.film_plan(plan, inserts)
    folder = run.joinpath(*LAYERS)
    notes: list[str] = []
    clips: list[Clip] = []
    if full_options["music"] != "none":
        found = music_layers(run, report, full_options, duration, folder, measure)
        clips += found.clips
        notes += found.notes
    if full_options["sfx"]:
        for found in (ambience_layers(run, report, script, timeline, folder, probe, measure), cue_layers(run, report, folder, probe)):
            clips += found.clips
            notes += found.notes
    clips = [clip for clip in clips if clip.at < duration - 0.05 and clip.end - clip.start >= 0.05]
    if len(clips) > MAX_AUDIO:
        # The editor keeps 100 sounds: the quietest UI clicks go first, then the quietest hits.
        order = sorted(range(len(clips)), key=lambda i: ({"ui": 0, "transitions": 1}.get(clips[i].kind, 2), clips[i].gain_db))
        dropped = set(order[:len(clips) - MAX_AUDIO])
        notes.append(f"Chỉnh sửa giữ tối đa {MAX_AUDIO} âm thanh: bỏ {len(dropped)} tiếng nhỏ nhất")
        clips = [clip for index, clip in enumerate(clips) if index not in dropped]
    texts = (text_items(graphic_events(script, timeline, plan, project_language(run), full_info.get("label_rule")))
             if full_options["graphics"] else [])
    if len(texts) > MAX_TEXTS:
        notes.append(f"Chỉnh sửa giữ tối đa {MAX_TEXTS} chữ: bỏ {len(texts) - MAX_TEXTS} thẻ cuối")
        texts = texts[:MAX_TEXTS]
    # The film's captions (#1184): the upload package's copy when there is one, else the project's.
    language = project_language(run)
    name = captions_name(language)
    upload = run.parent / "youtube_upload" / f"04_{name}"
    captions = upload if upload.is_file() else run / name
    try:
        if inserts:
            # Shifted past the CTAs, their lines captioned (an upload package's copy may be of another render).
            text = cta.captions_for(run, language, inserts)
            if text is None:
                raise OSError(name)
            lines = srt_lines(text)
        else:
            lines = srt_lines(captions.read_text(encoding="utf-8-sig"))
    except OSError:
        lines = []
        notes.append(f"Không có phụ đề {LANGUAGE_NAMES[language]} ({name})")
    stills = _cta_stills(run, inserts, full_options, folder, ffmpeg, notes) if full_options["graphics"] else []
    markers = marker_items(script, timeline, report)
    started = time.monotonic()
    for clip in clips:
        if clip.work is not None:
            make(clip.work, ffmpeg, runner)
        if clip.duration is None:
            clip.duration = probe(clip.file)
    edit = work_dir(run) / "edit"
    previous = _json(edit / "project.json")
    previous = previous if isinstance(previous, dict) else None
    stamp = datetime.now(timezone.utc)
    mark = {"id": f"layers-{int(stamp.timestamp() * 1000)}", "saved": stamp.isoformat(timespec="seconds"), "by": "make_edit_draft"}
    title = str(script.get("project_title") or run.parent.name)
    film = run / roughcut.VIDEO
    spans = cta.film_spans(inserts)
    draft = assemble(film=film, title=title, duration=duration, clips=clips, texts=texts, lines=lines, markers=markers,
                     previous=previous, mark=mark, language=language, cuts=[at for _kind, a, b in spans for at in (a, b)],
                     stills=stills)
    # documentary.mp4 must be the clean film before its sound is measured and the editor opens it.
    swapped = use_clean_film(run, clean_film, clean_options, duration) if install and clean_name else False
    before = measure_draft(ffmpeg, clean_film, draft, runner)
    low, high = automix.MASTER_RANGE
    trim = 0.0
    after = before
    for _round in range(TRIM_ROUNDS):
        # The limiter holds the loudest moments back, so a lift can land short: a second, smaller one finishes it.
        if low <= after["integrated_lufs"] <= high:
            break
        step = round(max(-MAX_TRIM_DB - trim, min(MAX_TRIM_DB - trim, automix.MASTER_TARGET - after["integrated_lufs"])), 2)
        if abs(step) < 0.01:
            break
        scale(draft, step)
        trim = round(trim + step, 2)
        after = measure_draft(ffmpeg, clean_film, draft, runner)
    full_master = (report.get("master") or {}) if isinstance(report.get("master"), dict) else {}
    kinds: dict[str, int] = {}
    for clip in clips:
        kinds[clip.kind] = kinds.get(clip.kind, 0) + 1
    loudness = {"before_trim": before, "trim_db": trim, "integrated_lufs": after["integrated_lufs"], "true_peak_dbtp": after["true_peak_dbtp"],
                "target_lufs": list(automix.MASTER_RANGE), "in_range": low - 0.05 <= after["integrated_lufs"] <= high + 0.05,
                "true_peak_ok": after["true_peak_dbtp"] <= -1.0 + 0.05,
                "full_render": {"final_lufs": full_master.get("final_lufs"), "correction_db": full_master.get("correction_db")},
                "chain": "the editor's export: main volume, every clip trimmed, faded, set in volume and delayed, summed without "
                         "normalisation, alimiter -1 dB; measured with ebur128"}
    notes.append("Chỉnh sửa không có nhạc dâng lên trong quãng nghỉ và nén nhẹ theo giọng như bản tự trộn: nhạc dưới giọng giữ mức mục tiêu")
    result: dict[str, Any] = {
        "schema_version": 1, "project": str(run), "full_render": full_info.get("name", full), "clean_render": clean_name or roughcut.VIDEO,
        "film": str(film), "duration": round(duration, 3), "audio": len(draft["audio"]), "by_kind": kinds, "texts": len(draft["texts"]),
        "subtitle_lines": len(lines), "markers": len(draft["markers"]), "main_volume": draft["main_volume"], "loudness": loudness,
        "cta": [{"kind": kind, "start": a, "end": b} for kind, a, b in spans], "overlays": len(draft["overlays"]),
        "layers_folder": str(folder), "notes": notes, "seconds": round(time.monotonic() - started, 1), "mark": mark["id"],
        "installed": False, "film_replaced": swapped}
    out = edit / REPORT
    if install:
        # The draft as it is now: the user may have edited while the layers were made and measured.
        latest = _json(edit / "project.json")
        if isinstance(latest, dict) and latest != previous:
            previous = latest
            draft["changes"] = int(latest["changes"]) + 1 if isinstance(latest.get("changes"), int) else 1
            for key in ("cover", "canvas", "thumbnail"):
                if latest.get(key) is not None:
                    draft[key] = latest[key]
        # A layered draft nobody edited since (the editor's own saves drop the mark) is in Phiên bản already.
        untouched = isinstance((previous or {}).get("agent"), dict) and str(previous["agent"].get("id", "")).startswith("layers-")
        if previous is not None and not untouched:
            result["previous_version"] = save_version(edit, f"Trước khi dựng lớp {stamp.astimezone().strftime('%d/%m %H:%M')}", previous)
        result["version"] = save_version(edit, f"Bản nhiều lớp từ {result['full_render']} {stamp.astimezone().strftime('%d/%m %H:%M')}", draft)
        _write_atomic(edit / "project.json", draft)
        result["installed"] = True
        result["draft"] = str(edit / "project.json")
        result["note"] = ("Đã cài bản nháp nhiều lớp. Chỉnh sửa đang mở phim này sẽ tự nạp lại; bản nháp cũ nằm trong Phiên bản."
                          if not swapped else "Đã cài bản nháp nhiều lớp; documentary.mp4 giờ là bản hình + giọng. Bản nháp cũ nằm trong Phiên bản.")
    else:
        write_json(edit / "layers_draft.json", draft)
        result["draft"] = str(edit / "layers_draft.json")
    write_json(out, result)
    result["report"] = str(out)
    return result


__all__ = ["assemble", "build", "graphic_events", "marker_items", "mixdown_argv", "srt_lines", "text_items"]
