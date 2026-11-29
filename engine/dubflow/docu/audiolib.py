"""The documentary's real-audio library: 62 music tracks and sound effects, and where the render finds them (Issue #1026).

``scripts/build_docu_audio_library.py`` fills it (Freesound CC0 downloads or the user's own files), normalises
every file to 48 kHz stereo 16-bit WAV and measures it into a ``manifest.json``:

    <library>/music/manifest.json, <library>/music/01_hook_tension/*.wav … 06_outro_open_loop/*.wav
    <library>/sfx/manifest.json,   <library>/sfx/ambient/<tag>.wav, sfx/transitions/<name>.wav, sfx/ui/<name>.wav

The render looks in, first to last (a file found earlier wins):

1. the project's ``.dubflow-work/assets`` and then its ``assets`` folder (the older place);
2. the shared library: ``DUBFLOW_AUDIO_LIBRARY``, or ``<DubFlow data root>/assets`` in an installed app, which an
   update does not replace;
3. the app's own ``assets`` folder.

Nothing here is required. A tag, hit or mood with no file falls back to the synthesised sound (``soundscape``,
``overlays``), so a project without the library renders exactly as before. Large media stays out of Git.
"""
from __future__ import annotations

from array import array
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Sequence

APP_ROOT = Path(__file__).resolve().parents[3]
LIBRARY_ENV = "DUBFLOW_AUDIO_LIBRARY"
SUFFIXES = (".wav", ".flac", ".mp3", ".ogg")
RATE = 48_000
MANIFEST = "manifest.json"

# -- the catalogue (62 assets) ---------------------------------------------------------------------------------------

# Music: folder -> how many tracks, duration range in seconds, the spec's Freesound queries (CC0), then shorter ones.
# Freesound matches every word, so the long queries rarely find anything; queries naming "music" find music rather than
# field recordings (Issue #1032). Each track of a folder starts from a different fallback, so they differ.
MUSIC: dict[str, dict[str, Any]] = {
    "01_hook_tension": {"count": 3, "duration": (90, 300),
                        "queries": ["cinematic tension drone", "documentary ticking suspense", "dark sci-fi opener ambient"],
                        "fallbacks": ["tension music", "drone music", "suspense music", "cinematic tension"]},
    "02_problem_crisis": {"count": 4, "duration": (90, 300),
                          "queries": ["dark suspense documentary", "ominous cello underscore", "investigative tension dark",
                                      "somber ambient drone"],
                          "fallbacks": ["suspense music", "dark ambient music", "cello", "dark orchestral"]},
    "03_engineering_pulse": {"count": 4, "duration": (90, 300),
                             "queries": ["minimalist tech pulse", "science documentary groove", "marimba electronic minimal",
                                         "corporate investigative pulse"],
                             "fallbacks": ["electronic minute", "synth arpeggio", "technology music", "electronic loop",
                                           "corporate background"]},
    "04_dark_engineering": {"count": 4, "duration": (90, 300),
                            "queries": ["dystopian industrial ambient", "dark tech suspense", "ominous mechanical tension",
                                        "dark synth drone industrial"],
                            "fallbacks": ["dark synth drone", "drone music", "industrial music", "dark ambient music"]},
    "05_verdict_reflective": {"count": 3, "duration": (90, 300),
                              "queries": ["reflective documentary piano", "melancholic ambient underscore", "thoughtful investigative ambient"],
                              "fallbacks": ["piano ambient", "ambient piano", "sad piano", "reflective piano"]},
    "06_outro_open_loop": {"count": 2, "duration": (30, 90),
                           "queries": ["unresolved suspense pad", "lingering dark ambient chord"],
                           "fallbacks": ["ambient pad", "pad loop", "dark pad", "suspense pad"]},
}
# The script's moods and the library folder each one plays from. The four first moods keep their names
# (projects written before stay valid); epic_build and hopeful_rise, older too, borrow the nearest folder.
MOOD_FOLDERS: dict[str, str] = {
    "cinematic_tension_drone": "01_hook_tension",
    "dark_suspense": "02_problem_crisis",
    "curious_pulse": "03_engineering_pulse",
    "dark_engineering": "04_dark_engineering",
    "reflective_ambient": "05_verdict_reflective",
    "outro_open_loop": "06_outro_open_loop",
    "epic_build": "03_engineering_pulse",
    "hopeful_rise": "05_verdict_reflective",
}

# Freesound matches every word of a query, so each sound has a few short queries, most specific first (Issue #1030:
# the first catalogue's long queries found nothing for half the sounds).
# Ambient beds (sfx/ambient, loopable 30-60 s): the ten tags scripts already use, and eight more.
AMBIENT: dict[str, list[str]] = {
    "wind_high_altitude": ["mountain wind", "strong wind", "wind howling", "wind"],
    "heavy_machinery_hum": ["machinery hum", "factory hum", "machine drone", "machinery"],
    "water_turbine_roar": ["hydroelectric", "dam spillway", "waterfall roar", "water turbine"],
    "data_beeps": ["computer beeps", "data processing", "electronic beeps", "beeps"],
    "construction_site": ["construction site", "building site", "construction"],
    "city_traffic": ["city traffic", "traffic ambience", "traffic"],
    "flowing_water": ["river stream", "flowing water", "stream"],
    "rain": ["steady rain", "rain ambience", "rain"],
    "crowd_murmur": ["crowd murmur", "crowd walla", "crowd talking", "crowd"],
    "industrial_metal": ["metal factory", "industrial ambience", "factory ambience", "metal clanks"],
    "desert_wind_sand": ["desert wind", "sand wind", "dry wind"],
    "electrical_hv_hum": ["transformer hum", "electrical hum", "power line hum", "electric hum"],
    "underground_cavern_rumble": ["cave ambience", "underground rumble", "deep rumble", "cave"],
    "server_room_cooling": ["server room", "computer fans", "server fan"],
    "ocean_waves_offshore": ["ocean waves", "sea waves", "ocean"],
    "steel_bridge_creak": ["metal creak", "metal stress", "creaking metal", "creak"],
    "steam_pressure_hiss": ["steam hiss", "steam pipe", "steam"],
    "sub_zero_ice_crack": ["ice cracking", "arctic wind", "blizzard", "ice"],
}
# Names a request may use for an older tag.
ALIASES = {"water_turbine": "water_turbine_roar", "traffic": "city_traffic", "crowd": "crowd_murmur"}

# Transition and twist hits (sfx/transitions, 0.4-3.5 s, measured by their loudest 400 ms).
TRANSITIONS: dict[str, list[str]] = {
    "act_sub_drop": ["sub drop", "sub boom", "low boom", "boom"],
    "cinematic_braam_dark": ["braam", "cinematic brass", "trailer hit", "cinematic impact"],
    "whoosh_deep_air": ["deep whoosh", "whoosh"],
    "whoosh_metallic_fast": ["metallic whoosh", "fast whoosh", "swoosh"],
    "riser_tension_3s": ["riser", "tension riser", "uplifter"],
    "silence_vacuum_suck": ["reverse whoosh", "reverse suck", "vacuum suck", "suck"],
    "power_down_failure": ["power down", "shutdown", "power failure"],
    "heartbeat_double_thump": ["heartbeat", "heart beat"],
    "metal_gate_slam": ["gate slam", "metal door slam", "slam"],
    "warning_sonar_ping": ["sonar ping", "sonar", "ping"],
    "glitch_static_burst": ["glitch static", "glitch", "static burst"],
    "reverse_cymbal_swell": ["reverse cymbal", "cymbal swell", "reverse swell"],
}
# UI / HUD / map micro-sounds (sfx/ui, 0.1-1.5 s, measured by sample peak: too short for EBU R128).
UI: dict[str, list[str]] = {
    "map_radar_sweep": ["radar sweep", "radar", "scanner sweep"],
    "map_gps_lock_beep": ["lock on beep", "target lock", "confirm beep", "beep"],
    "hero_card_slide": ["ui slide", "interface whoosh", "swoosh"],
    "stat_card_pop": ["ui pop", "pop", "bubble pop"],
    "lower_third_swipe": ["swipe", "ui swoosh", "swoosh"],
    "digital_counter_tick": ["counter tick", "digital tick", "tick"],
    "blueprint_grid_draw": ["digital scan", "hologram", "data scan", "scan"],
    "chart_bar_rise": ["rising blip", "ascending beep", "power up", "rise"],
    "alert_red_subtle": ["alert beep", "warning beep", "alert"],
    "camera_shutter_sat": ["camera shutter", "shutter"],
    "stamp_classified_thud": ["rubber stamp", "stamp", "thud"],
    "hud_type_click": ["keyboard click", "typewriter key", "key click", "click"],
}
# Words that disqualify a result for one sound (the crowd must murmur, not scream).
AVOID: dict[str, tuple[str, ...]] = {
    "crowd_murmur": ("scream", "screaming", "screams", "cheer", "cheering", "applause", "riot"),
    "stat_card_pop": ("water", "balloon", "gun"),
    "rain": ("thunder",),
    "heartbeat_double_thump": ("music", "song"),
    "water_turbine_roar": ("jet", "plane", "aircraft", "airplane", "flyby", "flybys", "helicopter"),
    "steam_pressure_hiss": ("train", "locomotive", "kettle"),
    "city_traffic": ("dog", "dogs", "barking", "siren"),
    "silence_vacuum_suck": ("paper", "tube", "cleaner"),
}
# Music is underscore for a documentary: no sound effects or field recordings, no beats, rap or jazz.
MUSIC_AVOID = ("sfx", "foley", "field", "rap", "hip-hop", "hiphop", "trap", "beat", "beats", "techno", "jazz", "jazzy", "ethno", "cuban",
               "crackle", "vinyl", "noise", "vox", "song", "hop")
AVOID.update({folder: MUSIC_AVOID for folder in MUSIC})
GROUPS: dict[str, dict[str, list[str]]] = {"ambient": AMBIENT, "transitions": TRANSITIONS, "ui": UI}
GROUP_DURATIONS: dict[str, tuple[float, float]] = {"ambient": (30, 180), "transitions": (0.4, 3.5), "ui": (0.1, 1.5)}
# A second, wider search when nothing fits: a longer hit or click is cut to its group's length, a short bed looped.
WIDE_DURATIONS: dict[str, tuple[float, float]] = {"music": (30, 600), "ambient": (15, 600), "transitions": (0.4, 8.0), "ui": (0.1, 3.0)}
TRIM_SECONDS: dict[str, float] = {"transitions": 3.5, "ui": 1.5}
# How each kind is measured: steady sound by integrated loudness, a hit by its loudest 400 ms, a click by its peak.
MODES = {"music": "integrated_lufs", "ambient": "integrated_lufs", "transitions": "max_momentary_lufs", "ui": "sample_peak_dbfs"}
VOCAL_BAND = (800.0, 4000.0)


def total_assets() -> int:
    return sum(item["count"] for item in MUSIC.values()) + sum(len(names) for names in GROUPS.values())


def canonical(name: str) -> str:
    return ALIASES.get(name, name)


def group_of(name: str) -> str | None:
    name = canonical(name)
    return next((group for group, names in GROUPS.items() if name in names), None)


# -- where the files are -------------------------------------------------------------------------------------------------

def shared_root() -> Path | None:
    """The library every project shares: ``DUBFLOW_AUDIO_LIBRARY``, or ``<data root>/assets`` in an installed app."""
    chosen = os.environ.get(LIBRARY_ENV)
    if chosen:
        return Path(chosen)
    if APP_ROOT.parent.parent.name.casefold() == "versions":  # <data root>\versions\<version>\app
        return APP_ROOT.parent.parent.parent / "assets"
    return None


def roots(run_dir: Path | None) -> list[Path]:
    """Library roots, first wins: the project's, the shared one, the app's."""
    found = [run_dir / ".dubflow-work" / "assets", run_dir / "assets"] if run_dir is not None else []
    shared = shared_root()
    if shared is not None:
        found.append(shared)
    found.append(APP_ROOT / "assets")
    unique: list[Path] = []
    for root in found:
        if root not in unique:
            unique.append(root)
    return unique


def load_manifest(path: Path) -> dict[str, dict[str, Any]]:
    """``{relative file: entry}`` from a manifest, empty when there is none or it cannot be read."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    entries = value.get("files") if isinstance(value, dict) else None
    if not isinstance(entries, list):
        return {}
    return {str(entry["file"]).replace("\\", "/"): entry for entry in entries if isinstance(entry, dict) and isinstance(entry.get("file"), str)}


def _entry(root: Path, kind: str, path: Path) -> dict[str, Any] | None:
    manifest = load_manifest(root / kind / MANIFEST)
    try:
        relative = path.relative_to(root / kind).as_posix()
    except ValueError:
        return None
    return manifest.get(relative)


def find_sfx(name: str, run_dir: Path | None, extra: Sequence[Path] = ()) -> tuple[Path, dict[str, Any] | None] | None:
    """A sound effect's file and its manifest entry (None when unmeasured), or None when no library has it.

    Besides ``sfx/<group>/<name>.*`` a flat ``sfx/<name>.*`` (and any folder in ``extra``) counts, as before.
    """
    names = [name, *(alias for alias, target in ALIASES.items() if target == canonical(name)), canonical(name)]
    group = group_of(name)
    for root in roots(run_dir):
        places = ([root / "sfx" / group] if group else []) + [root / "sfx"]
        for folder in places:
            for stem in dict.fromkeys(names):
                for suffix in SUFFIXES:
                    path = folder / f"{stem}{suffix}"
                    if path.is_file():
                        return path, _entry(root, "sfx", path)
    for folder in extra:
        for stem in dict.fromkeys(names):
            for suffix in SUFFIXES:
                path = folder / f"{stem}{suffix}"
                if path.is_file():
                    return path, None
    return None


def music_tracks(mood: str, run_dir: Path | None) -> list[tuple[Path, dict[str, Any] | None]]:
    """A mood's tracks from the first library that has any, sorted by name, with their manifest entries."""
    folder = MOOD_FOLDERS.get(mood)
    if folder is None:
        return []
    for root in roots(run_dir):
        place = root / "music" / folder
        if not place.is_dir():
            continue
        files = sorted(path for path in place.iterdir() if path.is_file() and path.suffix.casefold() in SUFFIXES)
        if files:
            return [(path, _entry(root, "music", path)) for path in files]
    return []


# -- measuring ------------------------------------------------------------------------------------------------------------

def vocal_ratio(samples: Sequence[float], rate: int = RATE) -> float:
    """Share of the signal's energy in the speech band (800-4000 Hz): R_vocal = E(800-4000 Hz) / E(total)."""
    import numpy

    data = numpy.asarray(samples, dtype=numpy.float64)
    if data.ndim > 1:
        data = data.mean(axis=1)
    if data.size < 2:
        return 0.0
    spectrum = numpy.abs(numpy.fft.rfft(data * numpy.hanning(data.size))) ** 2
    frequencies = numpy.fft.rfftfreq(data.size, 1.0 / rate)
    total = float(spectrum[1:].sum())
    if total <= 0 or not math.isfinite(total):
        return 0.0
    band = float(spectrum[(frequencies >= VOCAL_BAND[0]) & (frequencies <= VOCAL_BAND[1])].sum())
    return round(min(1.0, max(0.0, band / total)), 4)


def vocal_ratio_chunked(samples: Sequence[float], rate: int = RATE, window: float = 4.0) -> float:
    """R_vocal over a long file: the energy-weighted ratio of 4 s windows (one FFT over minutes would be huge)."""
    import numpy

    data = numpy.asarray(samples, dtype=numpy.float64)
    size = max(2, int(rate * window))
    if data.size <= size:
        return vocal_ratio(data, rate)
    band = total = 0.0
    for start in range(0, data.size - size + 1, size):
        chunk = data[start:start + size]
        spectrum = numpy.abs(numpy.fft.rfft(chunk * numpy.hanning(chunk.size))) ** 2
        frequencies = numpy.fft.rfftfreq(chunk.size, 1.0 / rate)
        total += float(spectrum[1:].sum())
        band += float(spectrum[(frequencies >= VOCAL_BAND[0]) & (frequencies <= VOCAL_BAND[1])].sum())
    return round(min(1.0, max(0.0, band / total)), 4) if total > 0 else 0.0


def decode_mono(ffmpeg: Path | str, path: Path, rate: int = 16_000, seconds: float | None = None) -> list[float] | None:
    """Mono float samples of an audio file through FFmpeg (16 kHz is enough for the 800-4000 Hz band); None if it fails."""
    argv = [str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error", "-i", str(path),
            *(["-t", f"{seconds:.3f}"] if seconds else []), "-ac", "1", "-ar", str(rate), "-f", "s16le", "pipe:1"]
    try:
        result = subprocess.run(argv, capture_output=True, timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0 or len(result.stdout) < 4:
        return None
    pcm = array("h")
    pcm.frombytes(result.stdout[: len(result.stdout) // 2 * 2])
    if sys.byteorder != "little":
        pcm.byteswap()
    return [value / 32768.0 for value in pcm]


def measure(ffmpeg: Path | str, path: Path) -> dict[str, float] | None:
    """Loudness of a file (FFmpeg ``ebur128``, LGPL): integrated LUFS, loudest momentary (400 ms) LUFS, true and sample peak.

    None when FFmpeg cannot read it (or is not there)."""
    argv = [str(ffmpeg), "-nostdin", "-hide_banner", "-v", "info", "-i", str(path), "-map", "0:a:0",
            "-af", "ebur128=peak=true+sample:framelog=info", "-f", "null", "-"]
    try:
        result = subprocess.run(argv, capture_output=True, timeout=900, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return parse_ebur128(result.stderr.decode("utf-8", "replace"))


def parse_ebur128(text: str) -> dict[str, float] | None:
    momentary: list[float] = []
    integrated = true_peak = sample_peak = None
    section = ""
    for line in text.splitlines():
        stripped = line.strip()
        if " M:" in line and "TARGET" in line:
            try:
                momentary.append(float(line.split(" M:")[1].split()[0]))
            except (IndexError, ValueError):
                pass
            continue
        if stripped.startswith("Integrated loudness"):
            section = "integrated"
        elif stripped.startswith("True peak"):
            section = "true"
        elif stripped.startswith("Sample peak"):
            section = "sample"
        elif stripped.startswith("Loudness range"):
            section = "range"
        elif stripped.startswith("I:") and section == "integrated":
            integrated = _number(stripped[2:])
        elif stripped.startswith("Peak:") and section == "true":
            true_peak = _number(stripped[5:])
        elif stripped.startswith("Peak:") and section == "sample":
            sample_peak = _number(stripped[5:])
    if integrated is None:
        return None
    values = [value for value in momentary if math.isfinite(value) and value > -120]
    return {"integrated_lufs": integrated, "max_momentary_lufs": max(values) if values else integrated,
            "true_peak_dbtp": true_peak if true_peak is not None else 0.0,
            "sample_peak_dbfs": sample_peak if sample_peak is not None else (true_peak if true_peak is not None else 0.0)}


def _number(text: str) -> float | None:
    try:
        value = float(text.split()[0])
    except (IndexError, ValueError):
        return None
    return value if math.isfinite(value) else -120.0


def level_of(entry: dict[str, Any] | None, mode: str) -> float | None:
    """A manifest entry's measured level in ``mode``, when it was measured that way."""
    if not isinstance(entry, dict) or entry.get("measurement_mode") != mode:
        return None
    level = entry.get("measured_level")
    return float(level) if isinstance(level, (int, float)) and math.isfinite(level) else None


__all__ = ["ALIASES", "AMBIENT", "GROUPS", "MODES", "MOOD_FOLDERS", "MUSIC", "TRANSITIONS", "UI", "find_sfx", "measure",
           "music_tracks", "roots", "vocal_ratio"]
