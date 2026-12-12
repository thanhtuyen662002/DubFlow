"""Call-to-action inserts (Issue #1223, ADR-0073): "like and subscribe" mid-film, "comment and subscribe" at the end.

A finished film is frame-checked before anyone adds a CTA, so a CTA never changes the picture that was checked: it is an
**insert**. The mid CTA lasts as long as its spoken line (a short beat either side, 2.8 s or more) at a scene boundary;
the end CTA is one after the last scene, before the end card. Every slice keeps its own encode; the film after an
insert simply starts that much later, and everything timed against the film (captions, the music and its ducking,
chapters, the edit draft, check_film) is shifted here with ``shift`` / ``film_timeline`` / ``film_plan``.

* Options (``.dubflow-work/cta.json``, MCP ``set_cta``): ``{enabled, mid: {after_scene: "sc_NNN" | "auto", text},
  end: {text, label}}``. ``after_scene`` takes any scene: the editor picks the one that has just explained an
  interesting technical detail (#1227). ``auto`` is the fallback: within 40-60 % of the runtime, nearest the middle, a chapter
  boundary (#1258), else right after a scene with a number card or a data slide, else any scene boundary; never inside the
  hook (the first ``HOOK_SECONDS`` and the hook chapter).
* Voice: each line in the narration's own voice and settings (the timeline's producer, voice and speed), cached by
  what it says (``.dubflow-work/cta/voice``), so a render never pays twice. A cloud voice reads through the open app,
  which holds the keys (``python -m engine.dubflow.docu cta-voice``); its loudness is brought to the narration's.
* Picture: never a freeze or black. In order: the previous slice's shot continued past its end (same crop, the push
  going on from where it was), the next scene's first shot started earlier (held still into it), a clean window of a
  source of that chapter, of the film; never footage another slice shows (``REUSE_MARGIN`` s either side). Every tier
  keeps the clean film's rules like any slice (#1243, ``picture_rules``): never a face, a presenter or an interview,
  a banned stretch, a mark or text read there; ``check_film`` judges the placed pictures the same way. The picture also
  keeps the variety rules with the slices either side (#1295, ``breaks_run``): an aerial or water run through the
  insert stays within ``matcher.MAX_AERIAL_RUN`` shots and ``matcher.AERIAL_SECONDS`` (``MAX_WATER_RUN``); only when no
  fresh picture does are the four tiers tried again without it.
* Graphic (ASS, like the HUD), minimal and on screen only while the line plays (#1227): a small pill button in the lower
  left that a cursor presses, SUBSCRIBE turning to a grey SUBSCRIBED; at the end a small comment chip ("Tell us in the
  comments") over it. Drawn only when the render's graphics are on; a clean render keeps the insert, its picture and
  its voice.
"""
from __future__ import annotations

from array import array
from dataclasses import asdict, dataclass, field, replace
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Callable, Iterable, Sequence
import wave

from .project import DocuError, captions_name, work_dir, write_json

FPS = 30
RATE = 48_000
SAMPLES_PER_FRAME = RATE // FPS
OPTIONS = "cta.json"
FOLDER = "cta"
VOICE = "voice"
# What the render placed, next to its slices (and copied into a kept render's json by save_render).
RECORD = "cta.json"
KINDS = ("mid", "end")
VOICE_RECIPE = "cta-voice-v2"  # v2: a soft limiter brings a peaky line to the loudness
# The insert's own encode (its footage, motion and card), next to the slices' recipe in its receipt.
PICTURE_RECIPE = "cta-picture-v1"
MAX_TEXT = 200
MAX_LABEL = 48
# The mid CTA is never inside the hook: not before this, and not before the hook chapter ends.
HOOK_SECONDS = 60.0
# The hook's chapter ends where its last line's pause does, a few milliseconds after the picture cuts to the next
# scene: a boundary this close to the hook's end is after the hook.
HOOK_SLACK = 0.5
# auto looks for the mid CTA within this share of the runtime, nearest its middle (#1227).
AUTO_WINDOW = (0.40, 0.60)
# A boundary is a cut between two slices within this of the scene's end.
SNAP = 1.0
# The insert lasts as long as its line (#1227): a short beat before the voice and after it, and at least long enough
# for the button's press. A mid line over LONG_VOICE, or an end insert over LONG_END, gets a warning; a line over
# MAX_VOICE is refused.
LEAD = 0.20
TAIL = {"mid": 0.35, "end": 0.60}
MIN_SECONDS = {"mid": 2.8, "end": 3.4}
LONG_VOICE = 7.5
LONG_END = 8.0
MAX_VOICE = 10.0
# The insert's picture: a gentle push (zoom from -> to), never more than PUSH_MOST past where it starts.
PUSH = 0.03
PUSH_LEAST, PUSH_MOST = 0.02, 0.045
REPEAT_PULL = (1.10, 1.04)
REUSE_MARGIN = 1.0
SHOT_MARGIN = 0.12
# Voice: silence under this (-50 dBFS) at either end is trimmed, keeping TRIM_KEEP of it.
SILENCE = 0.0032
TRIM_KEEP = 0.04
TRUE_PEAK = -1.5
# A line whose peaks stop the gain short of the narration's loudness goes through a soft limiter, taking at most
# LIMIT_MOST dB off its peaks (beyond it the line stays that much quieter); its sample ceiling leaves room for the
# true peak between samples.
LIMIT_MOST = 6.0
LIMIT_CEILING = TRUE_PEAK - 0.5
DEFAULT_LUFS = -16.0

LABELS = {"en": {"subscribe": "SUBSCRIBE", "subscribed": "SUBSCRIBED", "comment": "Tell us in the comments"},
          "de": {"subscribe": "ABONNIEREN", "subscribed": "ABONNIERT", "comment": "Schreib's in die Kommentare"}}
KIND_VI = {"mid": "CTA giữa phim", "end": "CTA cuối phim"}
_SCENE = re.compile(r"sc_[0-9]{1,5}")


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _clean_text(value: Any, name: str, limit: int) -> str:
    if not isinstance(value, str) or not " ".join(value.split()):
        raise DocuError(f"{name}: câu chữ không được để trống")
    text = " ".join(value.split())
    if len(text) > limit:
        raise DocuError(f"{name}: tối đa {limit} ký tự (một câu ngắn, 3-5 giây đọc)")
    if any(ord(ch) < 32 for ch in text):
        raise DocuError(f"{name}: không được có ký tự điều khiển")
    return text


# ---------------------------------------------------------------------------------------------------------- options
def load_options(run_dir: Path) -> dict[str, Any]:
    """The project's CTAs: ``{enabled, mid: {after_scene, text} | None, end: {text, label} | None}``."""
    value = read_json(work_dir(run_dir) / OPTIONS)
    options: dict[str, Any] = {"enabled": False, "mid": None, "end": None}
    if not isinstance(value, dict):
        return options
    options["enabled"] = value.get("enabled") is True
    mid, end = value.get("mid"), value.get("end")
    if isinstance(mid, dict) and isinstance(mid.get("text"), str) and mid["text"].strip():
        after = mid.get("after_scene")
        options["mid"] = {"after_scene": after if isinstance(after, str) and (after == "auto" or _SCENE.fullmatch(after)) else "auto",
                          "text": " ".join(mid["text"].split())[:MAX_TEXT]}
    if isinstance(end, dict) and isinstance(end.get("text"), str) and end["text"].strip():
        options["end"] = {"text": " ".join(end["text"].split())[:MAX_TEXT]}
        if isinstance(end.get("label"), str) and end["label"].strip():
            options["end"]["label"] = " ".join(end["label"].split())[:MAX_LABEL]
    return options


UNSET: Any = object()


def save_options(run_dir: Path, *, enabled: Any = UNSET, mid: Any = UNSET, end: Any = UNSET,
                 scenes: Sequence[str] | None = None) -> dict[str, Any]:
    """Change the project's CTAs. ``mid`` / ``end``: an object (merged over what is set: ``after_scene``, ``text``,
    ``label``) or None to take that CTA away. ``scenes``: the narrated scenes, to refuse an unknown ``after_scene``."""
    options = load_options(run_dir)
    if enabled is not UNSET:
        if not isinstance(enabled, bool):
            raise DocuError("enabled phải là true hoặc false")
        options["enabled"] = enabled
    if mid is not UNSET:
        if mid is None:
            options["mid"] = None
        elif not isinstance(mid, dict) or set(mid) - {"after_scene", "text"}:
            raise DocuError("mid là {after_scene: \"auto\" hoặc \"sc_NNN\", text} hoặc null để bỏ")
        else:
            merged = {**(options["mid"] or {"after_scene": "auto"}), **mid}
            after = merged.get("after_scene")
            if after is None:
                after = "auto"
            if not isinstance(after, str) or not (after == "auto" or _SCENE.fullmatch(after)):
                raise DocuError("mid.after_scene phải là \"auto\" hoặc mã cảnh như sc_012")
            if after != "auto" and scenes is not None and after not in scenes:
                raise DocuError(f"mid.after_scene: không có cảnh {after} trong lời đọc")
            if after != "auto" and scenes and after == scenes[-1]:
                raise DocuError("mid.after_scene: cảnh cuối dành cho CTA cuối phim (end); chọn một cảnh trước đó")
            options["mid"] = {"after_scene": after, "text": _clean_text(merged.get("text"), "mid.text", MAX_TEXT)}
    if end is not UNSET:
        if end is None:
            options["end"] = None
        elif not isinstance(end, dict) or set(end) - {"text", "label"}:
            raise DocuError("end là {text, label?} hoặc null để bỏ")
        else:
            merged = {**(options["end"] or {}), **end}
            chosen: dict[str, Any] = {"text": _clean_text(merged.get("text"), "end.text", MAX_TEXT)}
            if merged.get("label") not in (None, ""):
                chosen["label"] = _clean_text(merged.get("label"), "end.label", MAX_LABEL)
            options["end"] = chosen
    if options["enabled"] and not (options["mid"] or options["end"]):
        raise DocuError("Bật CTA cần ít nhất mid hoặc end có câu đọc (text)")
    write_json(work_dir(run_dir) / OPTIONS, {"schema_version": 1, **options})
    return options


def wanted(options: dict[str, Any]) -> list[tuple[str, str]]:
    """(kind, text) of each CTA the film gets."""
    if not options.get("enabled"):
        return []
    return [(kind, options[kind]["text"]) for kind in KINDS if isinstance(options.get(kind), dict) and options[kind].get("text")]


# ------------------------------------------------------------------------------------------------------------ voice
def said(text: str, language: str) -> str:
    """What the voice reads: a German line gets its numbers in words, as the narration does (#1183)."""
    if language == "de":
        from . import german
        return german.spoken(text)
    return text


def voice_identity(timeline: dict[str, Any]) -> dict[str, Any]:
    """The narration's voice: who made it (``producer``), the voice and its speed."""
    return {"producer": str(timeline.get("producer") or ""), "voice_id": str(timeline.get("voice_id") or ""),
            "speed": timeline.get("speed") if isinstance(timeline.get("speed"), (int, float)) else 1.0}


def is_cloud(timeline: dict[str, Any]) -> bool:
    return str(timeline.get("producer") or "").startswith("vibi:")


def voice_key(identity: dict[str, Any], spoken: str) -> str:
    raw = json.dumps([VOICE_RECIPE, identity.get("producer"), identity.get("voice_id"), identity.get("speed"), spoken],
                     ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]


def voice_dir(run_dir: Path) -> Path:
    return work_dir(run_dir) / FOLDER / VOICE


def voice_file(run_dir: Path, timeline: dict[str, Any], text: str, language: str) -> Path:
    return voice_dir(run_dir) / f"{voice_key(voice_identity(timeline), said(text, language))}.wav"


def voice_info(path: Path) -> dict[str, Any] | None:
    """A cached line's facts (its seconds, loudness, gain), or None when it is not made."""
    info = read_json(path.with_suffix(".json"))
    if not path.is_file() or not isinstance(info, dict) or not isinstance(info.get("seconds"), (int, float)):
        return None
    return info


def missing(run_dir: Path, timeline: dict[str, Any], options: dict[str, Any], language: str) -> list[tuple[str, str]]:
    """The CTA lines whose voice is not made yet."""
    return [(kind, text) for kind, text in wanted(options) if voice_info(voice_file(run_dir, timeline, text, language)) is None]


def trim_silence(samples: Sequence[float], rate: int = RATE, threshold: float = SILENCE, keep: float = TRIM_KEEP) -> list[float]:
    """The voice without the silence a service puts before and after it (``keep`` s of it stays)."""
    loud = [index for index, value in enumerate(samples) if abs(value) > threshold]
    if not loud:
        return list(samples)
    pad = round(keep * rate)
    return list(samples[max(0, loud[0] - pad): min(len(samples), loud[-1] + 1 + pad)])


def match_gain(measured: dict[str, float] | None, target: float) -> tuple[float, float]:
    """(the gain in dB that brings a line to the narration's loudness, the dB the limiter must take off its peaks for
    the true peak to stay at ``TRUE_PEAK``: 0 when none). The limiter takes at most ``LIMIT_MOST``; the gain is less
    by what it cannot take."""
    if not measured or not isinstance(measured.get("integrated_lufs"), (int, float)) or not math.isfinite(measured["integrated_lufs"]):
        return 0.0, 0.0
    gain = target - float(measured["integrated_lufs"])
    peak = measured.get("true_peak_dbtp")
    if not isinstance(peak, (int, float)) or not math.isfinite(peak):
        return round(gain, 2), 0.0
    over = float(peak) + gain - TRUE_PEAK
    if over > LIMIT_MOST:
        gain -= over - LIMIT_MOST
        over = LIMIT_MOST
    return round(gain, 2), round(max(0.0, over), 2)


def limit_argv(ffmpeg: Path, source: Path, gain: float) -> list[str]:
    """The line with ``gain`` and a soft look-ahead limiter at ``LIMIT_CEILING`` (no delay, no auto level), as 48 kHz
    mono 16-bit PCM on stdout."""
    ceiling = 10 ** (LIMIT_CEILING / 20)
    return [str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error", "-i", str(source), "-af",
            f"volume={gain:.2f}dB,alimiter=limit={ceiling:.4f}:attack=5:release=60:level=disabled:latency=1",
            "-ac", "1", "-ar", str(RATE), "-f", "s16le", "pipe:1"]


def _limited(ffmpeg: Path, source: Path, gain: float) -> list[float]:
    import subprocess
    try:
        result = subprocess.run(limit_argv(ffmpeg, source, gain), capture_output=True, timeout=120,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as error:
        raise DocuError("Không đưa được câu CTA về độ to của lời dẫn") from error
    if result.returncode != 0 or len(result.stdout) < 4:
        raise DocuError("Không đưa được câu CTA về độ to của lời dẫn")
    pcm = array("h")
    pcm.frombytes(result.stdout[: len(result.stdout) // 2 * 2])
    if sys.byteorder != "little":
        pcm.byteswap()
    return [value / 32768.0 for value in pcm]


def _write_wav(path: Path, samples: Iterable[float], rate: int = RATE) -> None:
    values = array("h", (max(-32768, min(32767, round(value * 32767))) for value in samples))
    if sys.byteorder != "little":
        values.byteswap()
    partial = path.with_name(path.name + ".partial")
    with wave.open(str(partial), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(values.tobytes())
    partial.replace(path)


def read_wav(path: Path) -> tuple[array, int]:
    """16-bit mono PCM samples and their rate."""
    with wave.open(str(path), "rb") as handle:
        if handle.getsampwidth() != 2 or handle.getnchannels() != 1:
            raise DocuError(f"{path.name} phải là WAV mono 16-bit")
        rate = handle.getframerate()
        samples = array("h")
        samples.frombytes(handle.readframes(handle.getnframes()))
    if sys.byteorder != "little":
        samples.byteswap()
    return samples, rate


def narration_level(run_dir: Path, measure: Callable[[Path], dict[str, float] | None] | None) -> float:
    """The narration's integrated loudness (measured once per narration.wav), the CTA lines' target."""
    narration = run_dir / "narration.wav"
    try:
        stat = narration.stat()
    except OSError:
        return DEFAULT_LUFS
    key = [stat.st_size, stat.st_mtime_ns]
    cache = work_dir(run_dir) / FOLDER / "narration_level.json"
    saved = read_json(cache)
    if isinstance(saved, dict) and saved.get("key") == key and isinstance(saved.get("lufs"), (int, float)):
        return float(saved["lufs"])
    found = (measure(narration) or {}).get("integrated_lufs") if measure is not None else None
    if not isinstance(found, (int, float)) or not math.isfinite(found):
        return DEFAULT_LUFS
    write_json(cache, {"schema_version": 1, "key": key, "lufs": round(float(found), 2)})
    return round(float(found), 2)


def speak(run_dir: Path, timeline: dict[str, Any], options: dict[str, Any], language: str, *,
          speaker: Callable[[], Any], ffmpeg: Path, measure: Callable[[Path], dict[str, float] | None],
          cancelled: Callable[[], bool] = lambda: False, report: Callable[[str], None] = lambda _message: None) -> list[dict[str, Any]]:
    """Make each CTA line not made yet with ``speaker()`` (a narration ``Speaker``: ``speak(text)`` gives float samples
    at its ``sample_rate``), trimmed and at the narration's loudness, into the voice cache. Returns each line's facts."""
    from . import audiolib
    from .narration import fade_tail

    folder = voice_dir(run_dir)
    folder.mkdir(parents=True, exist_ok=True)
    target = narration_level(run_dir, measure)
    identity = voice_identity(timeline)
    made: list[dict[str, Any]] = []
    voice = None
    try:
        for kind, text in wanted(options):
            path = voice_file(run_dir, timeline, text, language)
            info = voice_info(path)
            if info is not None:
                made.append({"kind": kind, "text": text, "cached": True, **{key: info.get(key) for key in ("seconds", "lufs", "gain_db")}})
                continue
            if cancelled():
                raise DocuError("Đã hủy tạo giọng CTA")
            report(f"Đang đọc câu {KIND_VI[kind]}…")
            if voice is None:
                voice = speaker()
            spoken = said(text, language)
            samples = voice.speak(spoken)
            if not samples:
                raise DocuError(f"Không đọc được câu CTA: {text[:60]}")
            rate = int(voice.sample_rate)
            raw = folder / f"{path.stem}.raw.wav"
            _write_wav(raw, samples, rate)
            if rate != RATE:
                resampled = audiolib.decode_mono(ffmpeg, raw, rate=RATE)
                if not resampled:
                    raise DocuError("Không chuyển được giọng CTA sang 48 kHz")
                samples = resampled
            samples = trim_silence(list(samples))
            _write_wav(raw, samples)
            gain, limit = match_gain(measure(raw), target)
            factor = 10 ** (gain / 20)
            if limit > 0:
                # Peaks would pass the ceiling at the gain the loudness needs: a soft limiter takes them off.
                samples, factor = _limited(ffmpeg, raw, gain), 1.0
                _write_wav(raw, samples)
                peak = (measure(raw) or {}).get("true_peak_dbtp")
                if isinstance(peak, (int, float)) and math.isfinite(peak) and peak > TRUE_PEAK:
                    factor = 10 ** ((TRUE_PEAK - float(peak)) / 20)
            pcm = array("h", (max(-32768, min(32767, round(value * factor * 32767))) for value in samples))
            if sys.byteorder != "little":
                pcm.byteswap()
            body = fade_tail(pcm.tobytes(), RATE)
            partial = path.with_name(path.name + ".partial")
            with wave.open(str(partial), "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(RATE)
                handle.writeframes(body)
            partial.replace(path)
            raw.unlink(missing_ok=True)
            seconds = round(len(samples) / RATE, 3)
            level = (measure(path) or {}).get("integrated_lufs")
            lufs = round(float(level), 1) if isinstance(level, (int, float)) and math.isfinite(level) else target
            info = {"schema_version": 1, "kind": kind, "text": text, "said": spoken, **identity, "seconds": seconds,
                    "lufs": lufs, "target_lufs": target, "gain_db": gain, "limited_db": limit, "characters": len(spoken)}
            write_json(path.with_suffix(".json"), info)
            made.append({"kind": kind, "text": text, "cached": False, "seconds": seconds, "lufs": lufs, "target_lufs": target,
                         "gain_db": gain, "limited_db": limit, "characters": len(spoken)})
    finally:
        if voice is not None and hasattr(voice, "close"):
            voice.close()
    return made


def status_path(run_dir: Path) -> Path:
    return work_dir(run_dir) / FOLDER / "status.json"


def voice_state(run_dir: Path, timeline: dict[str, Any], options: dict[str, Any], language: str) -> dict[str, Any]:
    """Whether each CTA line has its voice, and the last voice job's status."""
    lines = []
    for kind, text in wanted(options):
        info = voice_info(voice_file(run_dir, timeline, text, language))
        lines.append({"kind": kind, "text": text, "ready": info is not None,
                      **({"seconds": info["seconds"]} if info else {})})
    job = read_json(status_path(run_dir))
    return {"lines": lines, "ready": all(line["ready"] for line in lines), "cloud": is_cloud(timeline),
            **({"job": {key: job.get(key) for key in ("state", "message", "credits") if key in job}} if isinstance(job, dict) else {})}


class _NoKey:
    """The client of a cloud voice whose CTA lines are all cached already: never asked."""

    def speak(self, *_args: Any, **_kwargs: Any) -> bytes:
        raise DocuError("Câu CTA chưa có trong bộ nhớ giọng: cần mở DubFlow để đọc bằng giọng đám mây")


def needs_app(run_dir: Path, timeline: dict[str, Any], options: dict[str, Any], language: str, model_root: Path,
              settings_path: Path | None = None) -> bool:
    """True when a CTA line has to be read by the cloud voice through the app (the keys live there): its voice is not
    made and the shared cloud-voice cache (``models/vibi-cache``) does not hold it either."""
    lines = missing(run_dir, timeline, options, language)
    if not lines or not is_cloud(timeline):
        return False
    try:
        settings = _cloud_settings(run_dir, timeline, settings_path)[0]
    except DocuError:
        return True
    from engine.dubflow.tts import vibi
    cache = vibi.AudioCache(model_root / "vibi-cache")
    return any(not cache.path(settings, said(text, language)).is_file() for _kind, text in lines)


def _cloud_settings(run_dir: Path, timeline: dict[str, Any], settings_path: Path | None) -> tuple[Any, dict[str, Any]]:
    """The narration's own cloud voice (its ``vibi_voice.json``, or ``settings_path``), which must be the one that made
    the narration (the timeline's producer)."""
    from engine.dubflow.tts import vibi, voice_plan
    path = settings_path or work_dir(run_dir) / "narration" / "vibi_voice.json"
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        settings = vibi.VoiceSettings.from_mapping(document)
        options = voice_plan.job_options(document.get("plan") if isinstance(document, dict) else None)
        if "service" in options:
            settings = voice_plan.for_service(settings, options["service"])
    except (OSError, ValueError) as error:
        raise DocuError("Không đọc được cài đặt giọng đám mây của lời đọc; hãy tạo lại lời đọc") from error
    except vibi.VibiError as error:
        raise DocuError(error.message) from error
    if "vibi:" + settings.identity() != str(timeline.get("producer") or ""):
        raise DocuError("Cài đặt giọng đám mây không còn là giọng đã đọc lời dẫn; hãy tạo lại lời đọc rồi đặt CTA")
    return settings, options


def make_voice(run_dir: Path, *, ffmpeg: Path, model_root: Path, app_root: Path | None = None, settings_path: Path | None = None,
               cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """Read each CTA line not made yet in the narration's own voice (``status.json`` follows it). A cloud voice reads
    from the shared cache when the line is there (no key), else with the keys in the environment (the app's run);
    an on-device voice (Kokoro) needs ``app_root``. Returns the status, with each line and the credits it took."""
    from . import audiolib
    from .narration import _Status
    from .project import load_spec, spec_path
    status = _Status(status_path(run_dir), 0, message="Đang chuẩn bị giọng CTA…")
    try:
        timeline = json.loads((run_dir / "master_audio_timeline.json").read_text(encoding="utf-8"))
        language = load_spec(spec_path(run_dir)).language
        options = load_options(run_dir)
        lines = missing(run_dir, timeline, options, language)
        status.write(total=len(lines))
        measure = lambda path: audiolib.measure(ffmpeg, path)  # noqa: E731
        credits: dict[str, Any] | None = None
        if not lines:
            speaker: Callable[[], Any] = lambda: None  # noqa: E731
        elif is_cloud(timeline):
            from engine.dubflow.tts import vibi, voice_plan
            settings, plan_options = _cloud_settings(run_dir, timeline, settings_path)
            cache_root = model_root / "vibi-cache"
            cache = vibi.AudioCache(cache_root)
            unread = [said(text, language) for _kind, text in lines if not cache.path(settings, said(text, language)).is_file()]
            client: Any = _NoKey()
            if unread:
                keys = vibi.take_keys()
                if not any(keys.values()):
                    raise DocuError("Câu CTA cần giọng đám mây đã đọc lời dẫn nhưng không có khóa: DubFlow phải đang mở và có "
                                    "khóa đã lưu (Cài đặt › Giọng đọc); gọi lại set_cta để gửi yêu cầu")
                try:
                    planned = voice_plan.plan(settings, keys, unread, cache=cache, **plan_options,
                                              on_switch=lambda note: status.write(message=note[:300]))
                except vibi.VibiError as error:
                    raise DocuError(error.message) from error
                client = planned.client
                summary = planned.summary()
                rate = summary.get("credits_per_character")
                credits = {"characters": summary.get("characters"), "credits_per_character": rate,
                           "estimated_credits": math.ceil(summary["characters"] * rate) if isinstance(rate, (int, float))
                           and isinstance(summary.get("characters"), int) else None,
                           "service": summary.get("service"), "key": summary.get("key"), "keys": summary.get("keys"),
                           "credit_balance_before": summary.get("credit_balance")}

            class _Cloud:
                sample_rate = vibi.SAMPLE_RATE

                def __init__(self) -> None:
                    self.inner = vibi.VibiSpeaker(settings, "", ffmpeg, cache_root=cache_root, client=client, cancelled=cancelled)

                def speak(self, text: str) -> Any:
                    try:
                        return self.inner.speak(text)
                    except vibi.VibiError as error:
                        raise DocuError(error.message) from error

                def close(self) -> None:
                    self.inner.close()
            speaker = _Cloud
        else:
            if app_root is None:
                raise DocuError("Thiếu app_root cho giọng Kokoro")
            from engine.dubflow.tts import kokoro
            identity = voice_identity(timeline)

            def speaker() -> Any:
                try:
                    return kokoro.KokoroSpeaker(app_root, model_root, identity["voice_id"], speed=float(identity["speed"]))
                except kokoro.KokoroError as error:
                    raise DocuError(error.message) from error
        made = speak(run_dir, timeline, options, language, speaker=speaker, ffmpeg=ffmpeg, measure=measure, cancelled=cancelled,
                     report=lambda message: status.write(message=message)) if lines else []
        ready = voice_state(run_dir, timeline, options, language)
        status.write(state="COMPLETED", done=len(lines), message="Đã có giọng cho các câu CTA" if lines else "Các câu CTA đã có giọng",
                     lines=made, credits=credits, ready=ready["ready"])
    except DocuError as error:
        status.write(state="FAILED", message=error.message)
    except Exception as error:  # noqa: BLE001 - a voice that will not load, a full disk: say so
        status.write(state="FAILED", message=f"Không tạo được giọng CTA ({type(error).__name__}: {str(error)[:200]})")
    return status.value


# ---------------------------------------------------------------------------------------------------------- placing
@dataclass
class Insert:
    """One CTA in the film: ``frame`` is where it starts in the picture without inserts (``frame / FPS`` s), ``frames``
    its length. ``sample`` is where its audio goes into the narration (48 kHz): in the pause between two sentences
    nearest the cut, which can be a few milliseconds before it, so no word is split (``splice_sample``).
    ``picture`` is the footage under it (``pick_picture``)."""
    kind: str
    after_scene: str
    frame: int
    frames: int
    text: str
    voice: str
    voice_seconds: float
    lead: float
    rule: str
    chapter: str = ""
    picture: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    sample: int = -1
    label: str = ""

    @property
    def at(self) -> float:
        return self.frame / FPS

    @property
    def audio_at(self) -> float:
        return (self.sample if self.sample >= 0 else self.frame * SAMPLES_PER_FRAME) / RATE

    @property
    def seconds(self) -> float:
        return self.frames / FPS

    def to_json(self) -> dict[str, Any]:
        value = asdict(self)
        value.update(at=round(self.at, 6), seconds=round(self.seconds, 6), audio_at=round(self.audio_at, 6))
        return value


def insert_frames(kind: str, voice_seconds: float) -> int:
    return math.ceil(round(max(MIN_SECONDS[kind], LEAD + voice_seconds + TAIL[kind]) * FPS, 6))


def _footage(plan: dict[str, Any]) -> list[dict[str, Any]]:
    found = []
    for scene in plan.get("scenes", []):
        for index, piece in enumerate(scene.get("slices", [])):
            if isinstance(piece, dict):
                found.append({**piece, "scene_id": scene.get("scene_id"), "index": index})
    return sorted(found, key=lambda item: float(item.get("at") or 0.0))


def _length(piece: dict[str, Any]) -> float:
    try:
        return float(piece.get("duration") or float(piece["end"]) - float(piece["start"]))
    except (KeyError, TypeError, ValueError):
        return 0.0


def cut_frames(plan: dict[str, Any]) -> list[int]:
    """The film frames where one slice ends and the next begins (as ``roughcut.frame_counts`` rounds them)."""
    return sorted({round(float(piece.get("at") or 0.0) * FPS) for piece in _footage(plan)} - {0})


def _snap(plan: dict[str, Any], seconds: float) -> int | None:
    """The cut nearest ``seconds`` within ``SNAP`` s, as a frame."""
    cuts = cut_frames(plan)
    if not cuts:
        return None
    best = min(cuts, key=lambda frame: abs(frame / FPS - seconds))
    return best if abs(best / FPS - seconds) <= SNAP + 1e-6 else None


def _timed_scenes(timeline: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted((scene for scene in timeline.get("scenes", []) if isinstance(scene, dict) and scene.get("scene_id")),
                  key=lambda item: float(item.get("start") or 0.0))


def _hook_end(timeline: dict[str, Any]) -> float:
    chapters = sorted(timeline.get("chapters", []), key=lambda item: float(item.get("start") or 0.0))
    hook = next((float(item.get("slot_end") or item.get("end") or 0.0) for item in chapters if item.get("chapter_type") == "HOOK"), 0.0)
    return max(HOOK_SECONDS, hook)


def scene_boundary(plan: dict[str, Any], timeline: dict[str, Any], scene_id: str) -> int | None:
    """The cut that ends ``scene_id`` (its next scene's start, snapped to a slice boundary), or None."""
    scenes = _timed_scenes(timeline)
    ids = [str(scene["scene_id"]) for scene in scenes]
    if scene_id not in ids or ids.index(scene_id) == len(ids) - 1:
        return None
    following = scenes[ids.index(scene_id) + 1]
    planned = next((scene for scene in plan.get("scenes", []) if scene.get("scene_id") == following["scene_id"]), None)
    start = float(planned.get("start")) if isinstance(planned, dict) and isinstance(planned.get("start"), (int, float)) else float(following["start"])
    return _snap(plan, start)


def splits_shot(plan: dict[str, Any], frame: int) -> bool:
    """True when the cut at ``frame`` is inside one camera shot: the slices either side show the same source, the
    second going on where the first stops. An insert there would cut away and come back to the same shot."""
    bounds = [(round(float(piece.get("at") or 0.0) * FPS), piece) for piece in _footage(plan)]
    before = [piece for index, (start, piece) in enumerate(bounds)
              if start < frame and (index + 1 == len(bounds) or bounds[index + 1][0] >= frame)]
    after = [piece for start, piece in bounds if start == frame]
    if not before or not after or before[-1].get("kind") or after[0].get("kind"):
        return False
    first, second = before[-1], after[0]
    try:
        return first.get("source_id") == second.get("source_id") and abs(float(second["start"]) - float(first["end"])) < 0.15
    except (KeyError, TypeError, ValueError):
        return False


def technical_scenes(run_dir: Path | None, plan: dict[str, Any], script: dict[str, Any] | None = None) -> frozenset[str]:
    """The scenes whose narration explains a technical detail the film shows: a number card (a callout with a value or a
    title; not a lower third or a step banner) or a data slide (a chart or figure a slice draws; not a map)."""
    found: set[str] = set()
    if script is None and run_dir is not None:
        from .project import script_path
        from .script import load_draft
        try:
            script = load_draft(script_path(run_dir))
        except (OSError, ValueError, DocuError):
            script = None
    for chapter in (script or {}).get("chapters", []) if isinstance(script, dict) else []:
        for scene in chapter.get("scenes", []) if isinstance(chapter, dict) else []:
            graphic = scene.get("on_screen_graphic") if isinstance(scene, dict) else None
            if (isinstance(graphic, dict) and graphic.get("type") not in ("LOWER_THIRD", "STEP")
                    and (str(graphic.get("value") or "").strip() or str(graphic.get("title") or "").strip())):
                found.add(str(scene.get("scene_id")))
    from .roughcut import slide_scenes
    found |= set(slide_scenes(plan))
    return frozenset(found)


def auto_boundary(plan: dict[str, Any], timeline: dict[str, Any], technical: Iterable[str] = ()) -> tuple[str, int, str]:
    """``auto``: (the scene the mid CTA follows, its cut frame, the rule used), nearest the middle of the film within
    ``AUTO_WINDOW`` (40-60 %) of the runtime. First a chapter boundary (#1258: never in the middle of a chapter when
    one is in the window), then right after a scene that has just explained a technical detail (``technical``: a
    number card or a data slide, ``technical_scenes``), then any scene boundary; in each, a cut between two camera
    shots comes before one inside a shot (``splits_shot``). Outside the
    window, the same order anywhere after the hook. A boundary whose cut is inside a spoken line is never taken, nor
    one before ``HOOK_SECONDS`` or the hook chapter's end."""
    total = float(plan.get("duration") or timeline.get("duration") or 0.0)
    if total <= 0:
        raise DocuError("Kế hoạch hình ảnh chưa có độ dài phim")
    low, high = AUTO_WINDOW[0] * total, AUTO_WINDOW[1] * total
    middle = total / 2
    earliest = _hook_end(timeline)
    detail = set(technical)
    scenes = _timed_scenes(timeline)
    # (scene, frame, explains a technical detail, ends a chapter, between two shots)
    candidates: list[tuple[str, int, bool, bool, bool]] = []
    for index, scene in enumerate(scenes[:-1]):
        frame = scene_boundary(plan, timeline, str(scene["scene_id"]))
        if frame is None or frame / FPS < earliest - HOOK_SLACK or frame / FPS > total - 30.0:
            continue
        try:
            splice_sample(timeline, frame)
        except DocuError:
            continue
        chapter_change = scenes[index + 1].get("chapter_type") != scene.get("chapter_type")
        candidates.append((str(scene["scene_id"]), frame, str(scene["scene_id"]) in detail, chapter_change,
                           not splits_shot(plan, frame)))
    if not candidates:
        raise DocuError("Không tìm được chỗ nối cảnh nào sau phần mở đầu để chèn CTA giữa phim")
    window = f"{AUTO_WINDOW[0]:.0%}-{AUTO_WINDOW[1]:.0%}".replace("%", " %")
    inside = [item for item in candidates if low - 1e-6 <= item[1] / FPS <= high + 1e-6]
    ranks = ((lambda item: item[3] and item[4], "ranh giới chương"),
             (lambda item: item[3], "ranh giới chương, giữa một cú máy liền"),
             (lambda item: item[2] and item[4], "ngay sau cảnh vừa giải thích một chi tiết kỹ thuật (thẻ số hoặc biểu đồ)"),
             (lambda item: item[2], "ngay sau cảnh vừa giải thích một chi tiết kỹ thuật, giữa một cú máy liền"),
             (lambda item: item[4], "chỗ nối hai cú máy"),
             (lambda item: True, "chỗ nối cảnh, giữa một cú máy liền"))
    for pool, where in ((inside, f"trong {window} phim"), (candidates, f"ngoài {window} phim (trong khoảng này không có chỗ nối nào)")):
        for test, rule in ranks:
            chosen = [item for item in pool if test(item)]
            if chosen:
                scene_id, frame, *_ = min(chosen, key=lambda item: abs(item[1] / FPS - middle))
                return scene_id, frame, f"auto: {rule}, gần giữa phim nhất {where}"
    raise DocuError("Không tìm được chỗ nối cảnh nào sau phần mở đầu để chèn CTA giữa phim")  # pragma: no cover


def _chapter_at(timeline: dict[str, Any], seconds: float) -> str:
    chosen = ""
    for chapter in sorted(timeline.get("chapters", []), key=lambda item: float(item.get("start") or 0.0)):
        if float(chapter.get("start") or 0.0) <= seconds + 1e-6:
            chosen = str(chapter.get("chapter_type") or "")
    return chosen


# The audio goes in this far inside a pause, at least, so neither word next to it is touched.
PAUSE_MARGIN = 0.06
# A cut this far from every pause is inside speech: the CTA cannot go there.
PAUSE_REACH = 0.25


def _sentences(timeline: dict[str, Any]) -> list[tuple[float, float]]:
    found = []
    for scene in timeline.get("scenes", []):
        for sentence in (scene.get("sentences") or []) if isinstance(scene, dict) else []:
            if isinstance(sentence, dict) and isinstance(sentence.get("start"), (int, float)) and isinstance(sentence.get("end"), (int, float)):
                found.append((float(sentence["start"]), float(sentence["end"])))
    return sorted(found)


def splice_sample(timeline: dict[str, Any], frame: int) -> int:
    """Where an insert at picture ``frame`` goes into the narration: the cut itself when it is well inside a pause
    between sentences, else the nearest point ``PAUSE_MARGIN`` inside that pause (a scene's first word often starts a
    few milliseconds before the frame its picture cuts on). Raises when the cut is inside speech."""
    at = frame / FPS
    spoken = _sentences(timeline)
    pauses = [(0.0, spoken[0][0])] if spoken else [(0.0, math.inf)]
    pauses += [(a[1], b[0]) for a, b in zip(spoken, spoken[1:]) if b[0] > a[1]]
    if spoken:
        pauses.append((max(end for _start, end in spoken), math.inf))

    def distance(pause: tuple[float, float]) -> float:
        return 0.0 if pause[0] <= at <= pause[1] else min(abs(at - pause[0]), abs(at - pause[1]))
    pause = min(pauses, key=distance)
    if distance(pause) > PAUSE_REACH:
        raise DocuError(f"Chỗ chèn CTA ở {at:.2f} s nằm giữa câu đọc; chọn after_scene khác")
    margin = min(PAUSE_MARGIN, (pause[1] - pause[0]) / 3)
    chosen = min(max(at, pause[0] + margin), pause[1] - margin)
    return frame * SAMPLES_PER_FRAME if abs(chosen - at) < 1e-6 else round(chosen * RATE)


def layout(run_dir: Path, plan: dict[str, Any], timeline: dict[str, Any], options: dict[str, Any], language: str, *,
           need_voice: bool = True) -> list[Insert]:
    """Where each enabled CTA goes and how long it is (its picture is ``pick_picture``'s). ``need_voice``: refuse a line
    without its voice (a render); otherwise its length is estimated from its words (a preview)."""
    inserts: list[Insert] = []
    total = float(plan.get("duration") or 0.0)
    scenes = _timed_scenes(timeline)
    for kind, text in wanted(options):
        path = voice_file(run_dir, timeline, text, language)
        info = voice_info(path)
        if info is None and need_voice:
            raise DocuError(f"Chưa có giọng đọc cho {KIND_VI[kind]}: gọi set_cta để tạo giọng (đọc bằng giọng của lời dẫn) "
                            "rồi dựng lại; hoặc tắt CTA bằng set_cta {enabled: false}")
        seconds = float(info["seconds"]) if info else round(len(said(text, language)) / 15.0, 2)
        if seconds > MAX_VOICE:
            raise DocuError(f"Câu {KIND_VI[kind]} đọc mất {seconds:.1f} s; CTA phải gọn (tối đa khoảng 8 s): viết ngắn lại")
        warnings: list[str] = []
        if kind == "mid" and seconds > LONG_VOICE:
            warnings.append(f"Câu {KIND_VI[kind]} đọc mất {seconds:.1f} s, dài hơn {LONG_VOICE:g} s: nên viết gọn")
        if kind == "end" and insert_frames(kind, seconds) / FPS > LONG_END:
            warnings.append(f"{KIND_VI[kind]} dài {insert_frames(kind, seconds) / FPS:.1f} s, quá {LONG_END:g} s: nên viết gọn")
        if kind == "mid":
            after = options["mid"].get("after_scene", "auto")
            if after == "auto":
                scene_id, frame, rule = auto_boundary(plan, timeline, technical_scenes(run_dir, plan))
            else:
                frame = scene_boundary(plan, timeline, after)
                if frame is None:
                    raise DocuError(f"Không chèn được CTA sau {after}: cảnh này không có trong lời đọc, là cảnh cuối, hoặc không "
                                    "kết thúc ở chỗ nối hai lát cắt")
                scene_id, rule = after, "after_scene"
                if frame / FPS < _hook_end(timeline) - HOOK_SLACK:
                    warnings.append(f"CTA giữa phim sau {after} rơi vào phần mở đầu (trước {_hook_end(timeline):.0f} s)")
            if splits_shot(plan, frame):
                warnings.append(f"CTA giữa phim sau {scene_id} cắt ngang một cú máy liền (trước và sau đoạn chèn là cùng một cú "
                                "máy); chọn after_scene khác nếu muốn chỗ nối gọn hơn")
        else:
            if not scenes:
                raise DocuError("Lời đọc chưa có cảnh nào")
            scene_id, frame, rule = str(scenes[-1]["scene_id"]), round(total * FPS), "sau cảnh cuối, trước thẻ kết"
        inserts.append(Insert(kind, scene_id, frame, insert_frames(kind, seconds), text, str(path) if info else "",
                              round(seconds, 3), LEAD, rule, _chapter_at(timeline, max(0.0, frame / FPS - 0.01)),
                              warnings=warnings, sample=splice_sample(timeline, frame),
                              label=str((options.get("end") or {}).get("label") or "") if kind == "end" else ""))
    inserts.sort(key=lambda item: (item.frame, KINDS.index(item.kind)))
    for first, second in zip(inserts, inserts[1:]):
        if second.frame == first.frame:
            raise DocuError("CTA giữa phim và CTA cuối phim trùng chỗ: chọn after_scene khác")
    return inserts


# ---------------------------------------------------------------------------------------------------------- picture
# The insert's picture keeps the clean film's hard rules (ADR-0076) like any slice, as a scene that asks for neither
# people nor an interview (#1243): no face filling the picture, no presenter or interviewee, no banned stretch, no mark,
# no NonCommercial footage, no text a check read there (``blocked``), no shot cut inside. A last-resort ``rescue``
# picture may break the others, never these.
RESCUE_NEVER = frozenset({"face", "presenter", "nc"})


def _no_faults(_source: str, _start: float, _end: float, _crop: list[float] | None) -> list[str]:
    return []


def _nothing(_source: str, _crop: list[float] | None) -> list[tuple[float, float]]:
    return []


def _known(_source: str) -> bool:
    return True


def _no_size(_source: str, _start: float, _end: float) -> str:
    return ""


@dataclass
class Footage:
    """What ``pick_picture`` may know of the sources: clean windows, shot cuts and lengths, the ones it may not use, and
    what the clean film's rules say of a picture (#1243): ``faults(source, start, end, crop)``, the reasons it breaks
    one (``picture_rules``); ``avoid(source, crop)``, the stretches no picture of that source framed by that crop may
    show; ``known(source)``, whether its faces were scanned or marked by hand (a source never scanned may show anyone,
    so it comes last)."""
    windows: Callable[[str], list[list[float]]]
    cuts: Callable[[str], list[float]]
    durations: dict[str, float]
    unusable: frozenset[str] = frozenset()
    clean: bool = True
    push: float = 0.04
    ken_burns_shot: float = 6.0
    ken_burns_slice: float = 4.5
    faults: Callable[[str, float, float, list[float] | None], list[str]] = _no_faults
    avoid: Callable[[str, list[float] | None], list[tuple[float, float]]] = _nothing
    known: Callable[[str], bool] = _known
    # The tagged shot size of a stretch of a source ("" untagged, #1254), for the variety rules (#1295).
    size: Callable[[str, float, float], str] = _no_size


def _used(plan: dict[str, Any]) -> dict[str, list[tuple[float, float]]]:
    used: dict[str, list[tuple[float, float]]] = {}
    for piece in _footage(plan):
        if piece.get("kind") or not piece.get("source_id"):
            continue
        try:
            used.setdefault(str(piece["source_id"]), []).append((float(piece["start"]), float(piece["end"])))
        except (KeyError, TypeError, ValueError):
            continue
    return used


def _continuable(piece: dict[str, Any] | None, footage: Footage) -> bool:
    """A footage slice the insert may go on from (or lead into): no generated picture, still or screen, no motion or
    pace of its own. A repeat (``reused``) only when it is drawn through a crop (any slice with one, every slice of the
    clean framing): it then looks like any slice; the other framings draw it with an alternate crop and a pull-out the
    insert would jump from (#1243)."""
    if not piece or piece.get("kind") or not piece.get("source_id") or str(piece["source_id"]) in footage.unusable:
        return False
    speed = piece.get("speed")
    paced = isinstance(speed, (int, float)) and not isinstance(speed, bool) and abs(float(speed) - 1.0) > 1e-6
    if isinstance(piece.get("motion"), dict) or paced:
        return False
    return not piece.get("reused") or _crop_ok(piece.get("crop")) is not None or footage.clean


def _shot(cuts: Sequence[float], at: float) -> tuple[float, float]:
    bounds = [0.0, *[float(cut) for cut in cuts]]
    start = max(cut for cut in bounds if cut <= at + 1e-3)
    later = [cut for cut in bounds if cut > at + 1e-3]
    return start, later[0] if later else math.inf


def _inside(inner: Sequence[float], outer: Sequence[float]) -> bool:
    """Whether crop ``inner`` [x, y, size] lies within crop ``outer`` (both of the source's 16:9 base)."""
    x, y, size = (float(part) for part in inner)
    ox, oy, osize = (float(part) for part in outer)
    return ox - 1e-3 <= x and oy - 1e-3 <= y and x + size <= ox + osize + 1e-3 and y + size <= oy + osize + 1e-3


def _framed(windows: Sequence[Sequence[float]], a: float, b: float, crop: list[float] | None, clean: bool) -> bool:
    """Whether [a, b] of a source may be shown through ``crop``: inside one clean window whose own crop holds it (the
    text scan cleared that crop there; #1243: any window, not only the one the slice was cut from), and in the clean
    framing only through a crop. A source without windows only outside the clean framing."""
    if not windows:
        return not clean
    if crop is None and clean:
        return False
    for window in windows:
        if window[0] - 0.02 <= a and b <= window[1] + 0.02 and (crop is None or len(window) < 6 or _inside(crop, window[3:6])):
            return True
    return False


def _clear(used: Sequence[tuple[float, float]], a: float, b: float, *, before: bool = True, after: bool = True) -> bool:
    """No used range within ``REUSE_MARGIN`` of [a, b]. ``before=False``: footage ending at or before ``a`` (the shot
    this continues) does not count; ``after=False``: footage starting at or after ``b`` (the shot this leads into)."""
    for s, e in used:
        if not before and e <= a + 1e-3:
            continue
        if not after and s >= b - 1e-3:
            continue
        if s - REUSE_MARGIN < b and e + REUSE_MARGIN > a:
            return False
    return True


def _run_side(pieces: Sequence[dict[str, Any]], footage: Footage) -> tuple[float, int, float, int]:
    """(aerial seconds, aerial shots, water seconds, water shots) of the run the ``pieces`` (nearest first) start: a
    slice going on from the one before it (same source, ``matcher.JOIN``) is the same shot; a generated picture or a
    slice of another size ends the run."""
    from .matcher import AERIAL, JOIN

    totals = [0.0, 0, 0.0, 0]
    water = True
    before: dict[str, Any] | None = None
    for piece in pieces:
        if piece.get("kind") or not piece.get("source_id"):
            break
        try:
            start, end = float(piece["start"]), float(piece["end"])
        except (KeyError, TypeError, ValueError):
            break
        size = footage.size(str(piece["source_id"]), start, end)
        if size not in AERIAL:
            break
        joined = (before is not None and before["source_id"] == piece["source_id"]
                  and min(abs(float(before["start"]) - end), abs(float(before["end"]) - start)) <= JOIN + 1e-6)
        totals[0] += _length(piece)
        totals[1] += 0 if joined else 1
        water = water and size == "aerial_water"
        if water:
            totals[2] += _length(piece)
            totals[3] += 0 if joined else 1
        before = piece
    return totals[0], int(totals[1]), totals[2], int(totals[3])


def breaks_run(size: str, seconds: float, before: tuple[float, int, float, int], after: tuple[float, int, float, int], *,
               continues: bool = False, leads: bool = False) -> bool:
    """Whether an insert picture of ``size`` lasting ``seconds`` would make an aerial run past ``matcher.MAX_AERIAL_RUN``
    shots or ``matcher.AERIAL_SECONDS``, or a water run past ``matcher.MAX_WATER_RUN``, with the runs ``before`` and
    ``after`` it (``_run_side``). ``continues``: it goes on with the shot before (no shot added); ``leads``: it is the
    shot after, started earlier."""
    from .matcher import AERIAL, AERIAL_SECONDS, MAX_AERIAL_RUN, MAX_WATER_RUN

    if size not in AERIAL:
        return False
    own = 0 if continues or leads else 1
    shots = before[1] + own + after[1]
    if shots > MAX_AERIAL_RUN or before[0] + seconds + after[0] > AERIAL_SECONDS + 1e-9:
        return True
    if size == "aerial_water":
        return before[3] + own + after[3] > MAX_WATER_RUN
    return False


def _crop_ok(crop: Any) -> list[float] | None:
    return [float(part) for part in crop] if isinstance(crop, (list, tuple)) and len(crop) == 3 else None


WHOLE = [0.0, 0.0, 1.0]


def _drawn_crops(piece: dict[str, Any], footage: Footage, source: str, a: float, b: float) -> list[tuple[list[float] | None, bool]]:
    """The crops an insert may go on from (or lead into) ``piece`` with, best first, each with whether it is not the
    one the slice shows: its own crop; a slice without one in the clean framing (a hand cut, DE 12 #1295) shows the
    whole frame, so that, then the crop of the clean window holding [a, b] (a small punch in)."""
    crop = _crop_ok(piece.get("crop"))
    if crop is not None or not footage.clean:
        return [(crop, False)]
    found: list[tuple[list[float] | None, bool]] = [(list(WHOLE), False)]
    for window in footage.windows(source):
        if len(window) >= 6 and window[0] - 0.02 <= a and b <= window[1] + 0.02 and _crop_ok(window[3:6]) != WHOLE:
            found.append((_crop_ok(window[3:6]), True))
            break
    return found


def pick_picture(plan: dict[str, Any], insert: Insert, footage: Footage, timeline: dict[str, Any] | None = None,
                 taken: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    """The footage under one insert: ``{tier, source_id, start, end, crop, zoom: [from, to], note}``. Never footage
    another slice shows, nor another insert (``taken``: the pictures already chosen); never a freeze or black
    (``DocuError`` when the film has no footage at all). Every tier keeps the clean film's rules (``footage.faults``,
    #1243): no face, presenter or interview, no banned stretch, mark or text read there. Only when no footage keeps
    them all does a ``rescue`` repeat break one (``risks``, and a warning on the insert), and never ``RESCUE_NEVER``.
    The four fresh tiers first keep the variety rules with the slices either side (#1295, ``breaks_run``)."""
    pieces = _footage(plan)
    used = _used(plan)
    for picture in taken:
        if isinstance(picture.get("source_id"), str) and isinstance(picture.get("start"), (int, float)):
            used.setdefault(picture["source_id"], []).append((float(picture["start"]), float(picture["end"])))
    bounds = [(round(float(piece.get("at") or 0.0) * FPS), piece) for piece in pieces]
    prev = next((piece for index, (frame, piece) in enumerate(bounds)
                 if frame < insert.frame and (index + 1 == len(bounds) or bounds[index + 1][0] >= insert.frame)), None)
    nxt = next((piece for frame, piece in bounds if frame == insert.frame), None) if insert.kind != "end" else None
    # The runs either side (#1295): nearest slice first.
    before = _run_side([piece for frame, piece in reversed(bounds) if frame < insert.frame], footage)
    after = _run_side([piece for frame, piece in bounds if frame >= insert.frame], footage) if insert.kind != "end" else (0.0, 0, 0.0, 0)
    for varied in (False, True):
        found = _fresh(insert, footage, timeline, pieces, used, prev, nxt, before, after, varied)
        if found is not None:
            return found
    near = [piece for piece in pieces if not piece.get("kind") and piece.get("source_id")]
    beside = _beside(prev, nxt, footage)

    def avoid(source: str, crop: list[float] | None) -> list[tuple[float, float]]:
        return [*footage.avoid(source, crop), *beside.get(source, [])]
    return _repeat(insert, footage, near, avoid)


def _beside(prev: dict[str, Any] | None, nxt: dict[str, Any] | None, footage: Footage) -> dict[str, list[tuple[float, float]]]:
    """The shots of the slices either side of an insert: a picture cutting back into one would be a jump cut."""
    beside: dict[str, list[tuple[float, float]]] = {}
    for piece in (prev, nxt):
        if piece and not piece.get("kind") and piece.get("source_id"):
            beside.setdefault(str(piece["source_id"]), []).append(_shot(footage.cuts(str(piece["source_id"])), float(piece["start"])))
    return beside


def _fresh(insert: Insert, footage: Footage, timeline: dict[str, Any] | None, pieces: Sequence[dict[str, Any]],
           used: dict[str, list[tuple[float, float]]], prev: dict[str, Any] | None, nxt: dict[str, Any] | None,
           before: tuple[float, int, float, int], after: tuple[float, int, float, int], varied: bool) -> dict[str, Any] | None:
    """``pick_picture``'s four fresh tiers (continue, lead in, a clean window of the chapter, of the film); without
    ``varied``, only a picture that keeps the variety rules with the runs ``before`` and ``after`` it."""
    seconds = insert.seconds

    def runs_on(source: str, a: float, b: float, *, continues: bool = False, leads: bool = False) -> bool:
        return not varied and breaks_run(footage.size(source, a, b), b - a, before, after, continues=continues, leads=leads)
    # 1. The previous slice's shot, on past its end: the same crop, its push going on.
    if _continuable(prev, footage):
        source = str(prev["source_id"])
        a, b = float(prev["end"]), float(prev["end"]) + seconds
        shot_start, shot_end = _shot(footage.cuts(source), float(prev["start"]))
        fits = b <= min(shot_end - SHOT_MARGIN, footage.durations.get(source, math.inf) - 0.05)
        for crop, punched in _drawn_crops(prev, footage, source, a, b) if fits else ():
            if (_framed(footage.windows(source), a, b, crop, footage.clean) and _clear(used.get(source, []), a, b, before=False)
                    and not footage.faults(source, a, b, crop) and not runs_on(source, a, b, continues=True)):
                frames = max(1, round(_length(prev) * FPS))
                moving = shot_end - shot_start >= footage.ken_burns_shot or _length(prev) >= footage.ken_burns_slice
                z0 = 1.0 + footage.push if moving and footage.push > 0 and not punched else 1.0
                rate = footage.push / max(1, frames - 1) if moving and footage.push > 0 else 0.0
                z1 = z0 + min(PUSH_MOST, max(PUSH_LEAST, rate * insert.frames))
                note = f"nối tiếp cú máy của {prev['scene_id']}#{prev['index']}"
                return {"tier": "continue", "source_id": source, "start": round(a, 3), "end": round(b, 3), "crop": crop,
                        "zoom": [round(z0, 4), round(z1, 4)],
                        "note": note + (" (qua khung cửa sổ sạch: cú cắt tay không có crop)" if punched else "")}
    # 2. The next scene's first shot, started earlier and held still into it.
    if _continuable(nxt, footage):
        source = str(nxt["source_id"])
        a, b = float(nxt["start"]) - seconds, float(nxt["start"])
        shot_start, _shot_end = _shot(footage.cuts(source), b)
        fits = a >= shot_start + (SHOT_MARGIN if shot_start > 0 else 0.0) and a >= 0
        for crop, punched in _drawn_crops(nxt, footage, source, a, b) if fits else ():
            if (_framed(footage.windows(source), a, b, crop, footage.clean) and _clear(used.get(source, []), a, b, after=False)
                    and not footage.faults(source, a, b, crop) and not runs_on(source, a, b, leads=True)):
                note = f"mở sớm cú máy đầu của {nxt['scene_id']}"
                return {"tier": "lead_in", "source_id": source, "start": round(a, 3), "end": round(b, 3), "crop": crop,
                        "zoom": [1.0, 1.0],
                        "note": note + (" (qua khung cửa sổ sạch: cú cắt tay không có crop)" if punched else "")}
    # Below, never the shot of the slice either side either: cutting back into it would be a jump cut.
    beside = _beside(prev, nxt, footage)

    def avoid(source: str, crop: list[float] | None) -> list[tuple[float, float]]:
        return [*footage.avoid(source, crop), *beside.get(source, [])]
    # 3./4. A clean window no slice shows: a source of this chapter first, then any source of the film. Within each,
    # the sources whose faces were scanned come first; a window's stretches that break a rule are skipped.
    near = [piece for piece in pieces if not piece.get("kind") and piece.get("source_id")]
    chapter_sources: list[str] = []
    if timeline is not None and insert.chapter:
        spans = [(float(item.get("start") or 0.0), float(item.get("slot_end") or item.get("end") or 0.0))
                 for item in timeline.get("chapters", []) if item.get("chapter_type") == insert.chapter]
        for piece in sorted(near, key=lambda item: abs(float(item.get("at") or 0.0) - insert.at)):
            if any(a - 1e-3 <= float(piece.get("at") or 0.0) < b for a, b in spans) and str(piece["source_id"]) not in chapter_sources:
                chapter_sources.append(str(piece["source_id"]))
    all_sources = []
    for piece in sorted(near, key=lambda item: abs(float(item.get("at") or 0.0) - insert.at)):
        if str(piece["source_id"]) not in all_sources:
            all_sources.append(str(piece["source_id"]))
    for tier, sources in (("chapter", chapter_sources), ("film", [item for item in all_sources if item not in chapter_sources])):
        best: tuple[float, float, str, list[float] | None] | None = None
        for source in sorted(sources, key=lambda item: not footage.known(item)):
            if source in footage.unusable:
                continue
            for window in footage.windows(source):
                wa, wb = float(window[0]), float(window[1])
                crop = _crop_ok(window[3:6])
                start = _free_start(used.get(source, []), wa, wb, seconds, avoid(source, crop))
                if start is None or footage.faults(source, start, start + seconds, crop) or runs_on(source, start, start + seconds):
                    continue
                zoom = float(window[2]) if len(window) > 2 else 1.0
                if best is None or zoom < best[0] - 1e-6:
                    best = (zoom, start, source, crop)
            if best is not None and best[0] <= 1.08 + 1e-6:
                break
        if best is not None:
            zoom, start, source, crop = best
            return {"tier": tier, "source_id": source, "start": round(start, 3), "end": round(start + seconds, 3), "crop": crop,
                    "zoom": [1.0, 1.0 + PUSH], "note": "cửa sổ sạch chưa dùng của " + ("chương này" if tier == "chapter" else "phim")}
    return None


def _repeat(insert: Insert, footage: Footage, near: Sequence[dict[str, Any]],
            avoid: Callable[[str, list[float] | None], list[tuple[float, float]]]) -> dict[str, Any]:
    """``pick_picture``'s last tiers: footage shown before, the farthest first, framed tighter."""
    seconds = insert.seconds
    # 5. Last resort: the footage shown farthest from here, framed tighter with a slow pull-out (never a freeze), from
    # its slice's start or the first moment within the slice that keeps the rules (what the plan showed, checked).
    far = sorted((piece for piece in near if str(piece["source_id"]) not in footage.unusable),
                 key=lambda item: -abs(float(item.get("at") or 0.0) - insert.at))
    for piece in far:
        source = str(piece["source_id"])
        a = float(piece["start"])
        crop = _crop_ok(piece.get("crop"))
        _shot_start, shot_end = _shot(footage.cuts(source), a)
        start = _free_start((), a, min(shot_end - SHOT_MARGIN, footage.durations.get(source, math.inf)), seconds,
                            avoid(source, crop))
        if start is not None and start <= float(piece["end"]) + 1e-6 and not footage.faults(source, start, start + seconds, crop):
            return {"tier": "repeat", "source_id": source, "start": round(start, 3), "end": round(start + seconds, 3),
                    "crop": crop, "zoom": list(REPEAT_PULL),
                    "note": f"không còn cảnh sạch chưa dùng: lặp lại cảnh ở {float(piece.get('at') or 0.0):.0f} s, khung chặt hơn"}
    # 6. Then the same from the slice's start, the shot either side allowed (a jump cut, as before #1243); and when
    # nothing keeps every rule, the farthest footage that shows no person and is not NonCommercial, its faults said.
    people = False
    for relaxed in (False, True):
        for piece in far:
            source = str(piece["source_id"])
            a = float(piece["start"])
            crop = _crop_ok(piece.get("crop"))
            _shot_start, shot_end = _shot(footage.cuts(source), a)
            if a + seconds > min(shot_end, footage.durations.get(source, math.inf)):
                continue
            reasons = footage.faults(source, a, a + seconds, crop)
            never = any(reason.split(":")[0] in RESCUE_NEVER for reason in reasons)
            people = people or never
            if never or (reasons and not relaxed):
                continue
            if not reasons:
                return {"tier": "repeat", "source_id": source, "start": round(a, 3), "end": round(a + seconds, 3), "crop": crop,
                        "zoom": list(REPEAT_PULL),
                        "note": f"không còn cảnh sạch chưa dùng: lặp lại cảnh ở {float(piece.get('at') or 0.0):.0f} s, khung chặt hơn"}
            insert.warnings.append(f"{KIND_VI[insert.kind]}: không còn cảnh nào giữ đủ luật khung sạch; dùng lại {source} "
                                   f"{a:.1f}-{a + seconds:.1f} s ({', '.join(reasons)}): thêm nguồn hoặc đổi after_scene")
            return {"tier": "rescue", "source_id": source, "start": round(a, 3), "end": round(a + seconds, 3), "crop": crop,
                    "zoom": list(REPEAT_PULL), "risks": reasons,
                    "note": f"không còn cảnh nào giữ đủ luật: lặp lại cảnh ở {float(piece.get('at') or 0.0):.0f} s ({', '.join(reasons)})"}
    if people:
        raise DocuError(f"Không có cảnh quay nào đủ dài cho {KIND_VI[insert.kind]} mà không có người (mặt, người dẫn, phỏng vấn) "
                        "và được dùng thương mại: "
                        "thêm nguồn cảnh quay (add_sources) hoặc tắt CTA này bằng set_cta")
    raise DocuError("Không có cảnh quay nào đủ dài cho phần chèn CTA (phim chỉ có ảnh tĩnh, bản đồ hoặc đồ họa)")


def _free_start(used: Iterable[tuple[float, float]], a: float, b: float, length: float,
                avoid: Iterable[tuple[float, float]] = ()) -> float | None:
    """The earliest start in [a, b - length] whose span keeps ``REUSE_MARGIN`` from every used range and does not
    touch any ``avoid`` stretch (a face, a presenter, a banned stretch, a shot cut: ``Footage.avoid``)."""
    spans = sorted([(float(s) - REUSE_MARGIN, float(e) + REUSE_MARGIN) for s, e in used] + [(float(s), float(e)) for s, e in avoid])
    start = a
    for s, e in spans:
        if start + length <= s:
            break
        if e > start:
            start = max(start, e)
    return round(start, 3) if start + length <= b + 1e-6 else None


def footage_of(run_dir: Path, plan: dict[str, Any], *, still_ids: Iterable[str] = (), screen_ids: Iterable[str] = (),
               push: float = 0.04, ken_burns_shot: float = 6.0, ken_burns_slice: float = 4.5) -> Footage:
    from . import visual

    durations = {str(item["id"]): float(item.get("duration") or 0.0) or math.inf for item in plan.get("sources", [])
                 if isinstance(item, dict) and isinstance(item.get("id"), str)}
    windows: dict[str, list[list[float]]] = {}
    cuts: dict[str, list[float]] = {}

    def windows_of(source_id: str) -> list[list[float]]:
        if source_id not in windows:
            windows[source_id] = visual.load_clean_windows(run_dir, source_id)
        return windows[source_id]

    def cuts_of(source_id: str) -> list[float]:
        if source_id not in cuts:
            cuts[source_id] = visual._source_cuts(run_dir, source_id)
        return cuts[source_id]
    clean = (plan.get("cinematic_framing_preset") or "") == "clean"
    faults, avoid, known = picture_rules(run_dir, plan, cuts_of)
    sizes = visual.load_shot_sizes(run_dir)

    def size_of(source_id: str, start: float, end: float) -> str:
        from .variety import covering
        return covering(sizes.get(source_id, ()), start, end)
    return Footage(windows_of, cuts_of, durations, frozenset(still_ids) | frozenset(screen_ids), clean, push, ken_burns_shot,
                   ken_burns_slice, faults, avoid, known, size_of)


def _hits(spans: Iterable[Sequence[Any]], start: float, end: float) -> bool:
    from .risks import EPSILON
    return any(start < float(span[1]) - EPSILON and end > float(span[0]) + EPSILON for span in spans)


def picture_rules(run_dir: Path, plan: dict[str, Any], cuts_of: Callable[[str], list[float]]
                  ) -> tuple[Callable[[str, float, float, list[float] | None], list[str]],
                             Callable[[str, list[float] | None], list[tuple[float, float]]], Callable[[str], bool]]:
    """(``faults``, ``avoid``, ``known``) of ``Footage`` for a project (#1243): what the clean film's rules (ADR-0076)
    say of a picture of a source framed by a crop, as ``risks.slice_reasons`` says it of a slice of a scene that asks
    for neither people nor an interview, plus ``blocked`` (text ``verify_clean_plan`` read there).

    Faces are judged through the picture's own crop from the source's face scan (one sample a second across the
    span, ``ingest.faces_in_view``), else from the plan's; presenters and interviewees are the hand marks
    (``set_source_subject people``) where there are any, else the plan's and the face scan's. Banned stretches, marks
    and the licence come from the plan's ingest entry and the project."""
    from . import faces, ingest, matcher, risks, visual
    from .project import context_path, load_spec, spec_path

    entries = {item["id"]: item for item in plan.get("sources", []) if isinstance(item, dict) and isinstance(item.get("id"), str)}
    preset = str(plan.get("cinematic_framing_preset") or "")
    hand = visual.load_subjects(run_dir)
    blocks = visual.load_blocks(run_dir)
    try:
        nc = visual.nc_ids(load_spec(spec_path(run_dir)))
    except (OSError, ValueError, KeyError, TypeError, DocuError):
        nc = set()
    scans: dict[str, dict[str, Any] | None] = {}
    judged: dict[tuple[str, tuple[float, ...] | None], dict[str, Any]] = {}

    def scan_of(source_id: str) -> dict[str, Any] | None:
        if source_id not in scans:
            scans[source_id] = faces.load(context_path(run_dir, source_id).with_name(visual.FACE_SCAN))
        return scans[source_id]

    def entry_of(source_id: str, crop: list[float] | None) -> dict[str, Any]:
        key = (source_id, tuple(crop) if crop is not None else None)
        if key not in judged:
            entry = dict(entries.get(source_id) or {})
            found = dict(entry["ingest"]) if isinstance(entry.get("ingest"), dict) else {}
            scan = scan_of(source_id)
            if scan is not None:
                found["faces"] = [list(span) for span in ingest.faces_in_view(scan, [[0.0, math.inf, 1.0, *(crop or (0.0, 0.0, 1.0))]])]
            marked = (hand.get(source_id) or {}).get("people")
            if isinstance(marked, list):
                people = [[float(a), float(b)] for a, b in marked]
            else:
                people = [[float(a), float(b)] for a, b in entry.get("people") or []] + [list(span) for span in faces.person_spans(scan)]
            entry.update(ingest=found, people=people)
            judged[key] = entry
        return judged[key]

    def faults(source_id: str, start: float, end: float, crop: list[float] | None) -> list[str]:
        piece = {"source_id": source_id, "start": start, "end": end, "crop": crop}
        reasons = risks.slice_reasons(piece, entry_of(source_id, crop), {}, preset=preset, cuts=cuts_of(source_id),
                                      nc=source_id in nc)
        if _hits(blocks.get(source_id, []), start, end):
            reasons.append("blocked")
        return reasons

    def avoid(source_id: str, crop: list[float] | None) -> list[tuple[float, float]]:
        entry = entry_of(source_id, crop)
        found = entry["ingest"]
        spans = [(float(span[0]), float(span[1])) for span in found.get("banned") or []]
        spans += [(float(a), float(b)) for a, b in found.get("faces") or []]
        spans += [(float(a), float(b)) for a, b in entry["people"]]
        spans += [(float(a), float(b)) for a, b in blocks.get(source_id, [])]
        spans += [(cut - matcher.SHOT_MARGIN, cut + matcher.SHOT_MARGIN) for cut in cuts_of(source_id)]
        return spans

    def known(source_id: str) -> bool:
        return (scan_of(source_id) is not None or isinstance((hand.get(source_id) or {}).get("people"), list)
                or "people" in (entries.get(source_id) or {}) or "faces" in ((entries.get(source_id) or {}).get("ingest") or {}))
    return faults, avoid, known


def picture_checks(run_dir: Path, plan: dict[str, Any], inserts: Sequence[Insert | dict[str, Any]]) -> list[dict[str, Any]]:
    """What each insert a render placed shows, judged by the rules any slice is judged by (#1243, ``picture_rules``):
    ``[{kind, film_start, film_end, tier, source_id, start, end, reasons}]``, ``reasons`` empty when it keeps them.
    For ``check_film``: a picture with reasons is a finding, the film is not clean."""
    from . import visual

    if not inserts or not plan:
        return []
    faults, _avoid, _known = picture_rules(run_dir, plan, lambda source_id: visual._source_cuts(run_dir, source_id))
    spans = {kind: (start, end) for kind, start, end in film_spans(inserts)}
    found: list[dict[str, Any]] = []
    for item in inserts:
        kind = _field(item, "kind")
        picture = _field(item, "picture") or {}
        source_id = picture.get("source_id")
        if not isinstance(source_id, str) or not source_id or not all(isinstance(picture.get(key), (int, float)) for key in ("start", "end")):
            continue
        start, end = float(picture["start"]), float(picture["end"])
        film_start, film_end = spans.get(kind, (None, None))
        found.append({"kind": kind, "film_start": round(film_start, 3) if film_start is not None else None,
                      "film_end": round(film_end, 3) if film_end is not None else None, "tier": picture.get("tier"),
                      "source_id": source_id, "start": round(start, 3), "end": round(end, 3),
                      "reasons": faults(source_id, start, end, _crop_ok(picture.get("crop")))})
    return found


# ------------------------------------------------------------------------------------------------------ film times
Shifts = Sequence[tuple[float, float]]


def _audio_at(item: Insert | dict[str, Any]) -> float:
    if isinstance(item, Insert):
        return item.audio_at
    sample = item.get("sample")
    return (sample if isinstance(sample, int) and sample >= 0 else int(item["frame"]) * SAMPLES_PER_FRAME) / RATE


def shifts_of(inserts: Iterable[Insert | dict[str, Any]], *, audio: bool = False) -> list[tuple[float, float]]:
    """(where, how long) of each insert, in the film's time without inserts: where its picture goes in, or with
    ``audio`` where its sound goes into the narration (anything timed by the voice: sentences, captions, chapters)."""
    found = []
    for item in inserts:
        if isinstance(item, Insert):
            found.append((item.audio_at if audio else item.at, item.seconds))
        elif isinstance(item, dict):
            found.append((_audio_at(item) if audio else int(item["frame"]) / FPS, int(item["frames"]) / FPS))
    return sorted(found)


def shift(t: float, shifts: Shifts, *, frames: bool = False) -> float:
    """A time of the film without inserts as a time of the film with them: everything at or after an insert starts
    that much later (a scene's slot that ends where an insert starts runs on over it). ``frames``: ``t`` is a time of
    the picture, kept to the millisecond (a plan's ``at``), and the shifts are the pictures' (``shifts_of``), which go
    in at a frame; ``t`` counts as its nearest frame. EN 14 (#1299): a slice at 241.931 s starts on frame 7258, where
    the mid CTA goes in (241.9333 s); compared to the microsecond it stayed before the CTA while the render, which
    places inserts by frame, shows it after."""
    slack = 0.5 / FPS if frames else 1e-6
    return t + sum(seconds for at, seconds in shifts if at <= t + slack)


def unshift(t: float, shifts: Shifts) -> float | None:
    """The time without inserts of a film time, or None inside an insert."""
    passed = 0.0
    for at, seconds in sorted(shifts):
        start = at + passed
        if t < start - 1e-6:
            break
        if t < start + seconds - 1e-6:
            return None
        passed += seconds
    return t - passed


def film_spans(inserts: Iterable[Insert | dict[str, Any]]) -> list[tuple[str, float, float]]:
    """(kind, start, end) of each insert in film time."""
    found = []
    passed = 0.0
    items = sorted(inserts, key=lambda item: item.frame if isinstance(item, Insert) else int(item["frame"]))
    for item in items:
        kind = item.kind if isinstance(item, Insert) else str(item["kind"])
        at, seconds = (item.at, item.seconds) if isinstance(item, Insert) else (int(item["frame"]) / FPS, int(item["frames"]) / FPS)
        found.append((kind, round(at + passed, 6), round(at + passed + seconds, 6)))
        passed += seconds
    return found


def voice_spans(inserts: Iterable[Insert | dict[str, Any]]) -> list[tuple[Insert | dict[str, Any], float, float]]:
    """(insert, start, end) of each CTA line in film time: where its audio went in, plus its lead."""
    found = []
    passed = 0.0
    for item in sorted(inserts, key=_audio_at):
        lead = item.lead if isinstance(item, Insert) else float(item.get("lead") or LEAD)
        voice = item.voice_seconds if isinstance(item, Insert) else float(item.get("voice_seconds") or 0.0)
        start = _audio_at(item) + passed + lead
        found.append((item, round(start, 3), round(start + voice, 3)))
        passed += item.seconds if isinstance(item, Insert) else int(item["frames"]) / FPS
    return found


def _field(item: Insert | dict[str, Any], name: str) -> Any:
    return getattr(item, name) if isinstance(item, Insert) else item.get(name)


def film_timeline(timeline: dict[str, Any], inserts: Sequence[Insert | dict[str, Any]]) -> dict[str, Any]:
    """The narration's timeline as the film plays it: every time shifted past the inserts, and each CTA line as a
    narrated scene of its own (``cta``: its kind), so the music ducks under it and the captions show it."""
    if not inserts:
        return timeline
    moved = shifts_of(inserts, audio=True)
    out = json.loads(json.dumps(timeline))

    def times(item: dict[str, Any]) -> None:
        for key in ("start", "end", "slot_end"):
            if isinstance(item.get(key), (int, float)):
                item[key] = round(shift(float(item[key]), moved), 3)
    for chapter in out.get("chapters", []):
        times(chapter)
    # A CTA between two chapters is the old one's last beat: its pause (and the act hit there) comes after the CTA.
    chapters = sorted((item for item in out.get("chapters", []) if isinstance(item, dict)), key=lambda item: float(item.get("start") or 0.0))
    for item, a, _b in voice_spans(inserts):
        start = a - (item.lead if isinstance(item, Insert) else float(item.get("lead") or LEAD))
        stop = start + (item.seconds if isinstance(item, Insert) else int(item["frames"]) / FPS)
        for before, after in zip(chapters, chapters[1:]):
            ended = isinstance(before.get("end"), (int, float)) and float(before["end"]) <= start + 1e-3
            if ended and float(after.get("start") or 0.0) >= stop - 1e-3:
                before["end"] = round(stop, 3)
    for scene in out.get("scenes", []):
        times(scene)
        for sentence in scene.get("sentences") or []:
            if isinstance(sentence, dict):
                times(sentence)
    ends = {kind: end for kind, _start, end in film_spans(inserts)}
    for item, a, b in voice_spans(inserts):
        kind = str(_field(item, "kind"))
        text = str(_field(item, "text") or "")
        out.setdefault("scenes", []).append({"scene_id": f"cta_{kind}", "chapter_type": str(_field(item, "chapter") or ""),
                                             "start": a, "end": b, "slot_end": round(max(b, ends[kind]), 3), "cta": kind,
                                             "sentences": [{"text": text, "start": a, "end": b}] if b > a else []})
    out["scenes"] = sorted(out.get("scenes", []), key=lambda item: float(item.get("start") or 0.0))
    if isinstance(out.get("duration"), (int, float)):
        out["duration"] = round(float(out["duration"]) + sum(seconds for _at, seconds in moved), 3)
    out["cta"] = [{"kind": kind, "start": start, "end": end} for kind, start, end in film_spans(inserts)]
    return out


def film_plan(plan: dict[str, Any], inserts: Sequence[Insert | dict[str, Any]], *, click: bool = False) -> dict[str, Any]:
    """The visual plan as the film plays it: slices shifted past the inserts, each insert a scene ``cta_<kind>`` of one
    slice of kind ``cta`` (its footage, so the checks know what the film shows there). ``click``: the card is drawn, so
    the slice says when its cursor clicks (``click``, seconds into it) for the mix's soft click."""
    if not inserts:
        return plan
    moved = shifts_of(inserts)
    out = json.loads(json.dumps(plan))
    for scene in out.get("scenes", []):
        for key in ("start", "end"):
            if isinstance(scene.get(key), (int, float)):
                scene[key] = round(shift(float(scene[key]), moved, frames=True), 6)
        for piece in scene.get("slices", []):
            if isinstance(piece, dict) and isinstance(piece.get("at"), (int, float)):
                piece["at"] = round(shift(float(piece["at"]), moved, frames=True), 6)
    for kind, start, end in film_spans(inserts):
        item = next(entry for entry in inserts if _field(entry, "kind") == kind)
        picture = dict(_field(item, "picture") or {})
        piece = {"kind": "cta", "cta": kind, "at": round(start, 6), "duration": round(end - start, 6),
                 "source_id": picture.get("source_id") or "", "start": picture.get("start", 0.0),
                 "end": picture.get("end", round(end - start, 3)), "crop": picture.get("crop"), "tier": picture.get("tier")}
        if click:
            piece["click"] = CLICK[kind]
        out.setdefault("scenes", []).append({"scene_id": f"cta_{kind}", "start": round(start, 6), "end": round(end, 6),
                                             "slices": [piece]})
    out["scenes"] = sorted(out.get("scenes", []), key=lambda item: float(item.get("start") or 0.0))
    if isinstance(out.get("duration"), (int, float)):
        out["duration"] = round(float(out["duration"]) + sum(seconds for _at, seconds in moved), 6)
    return out


def film_events(events: Sequence[Any], inserts: Sequence[Insert | dict[str, Any]]) -> list[Any]:
    """Overlay events (``overlays.Event``) at their film times."""
    if not inserts:
        return list(events)
    moved = shifts_of(inserts)
    return [replace(event, start=shift(event.start, moved, frames=True), end=shift(event.end, moved, frames=True))
            for event in events]


def _srt_time(seconds: float) -> str:
    ms = max(0, round(seconds * 1000))
    return f"{ms // 3_600_000:02d}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def caption_cues(text: str, start: float, end: float, language: str = "en") -> list[tuple[float, float, str]]:
    """A CTA line as captions of at most two 42-character lines, timed by their share of the line (as the narration's)."""
    from .narration import CAPTION_CHARS, _wrap
    words = text.split()
    parts = math.ceil(len(text) / CAPTION_CHARS) or 1
    size = math.ceil(len(text) / parts)
    chunks, current = [], ""
    for word in words:
        if current and len(current) + 1 + len(word) > size + 8:
            chunks.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    if current:
        chunks.append(current)
    total = sum(len(chunk) for chunk in chunks) or 1
    cues, at = [], start
    for chunk in chunks:
        stop = at + (end - start) * len(chunk) / total
        cues.append((at, stop, _wrap(chunk, language)))
        at = stop
    return cues


def film_captions(srt: str, inserts: Sequence[Insert | dict[str, Any]], language: str = "en") -> str:
    """The film's captions: the narration's cues shifted past the inserts and each CTA line captioned."""
    moved = shifts_of(inserts, audio=True)
    cues = [(shift(start / 1000, moved), shift(end / 1000, moved), words) for start, end, words in _srt_lines(srt)]
    for item, a, b in voice_spans(inserts):
        if b > a:
            cues += caption_cues(str(_field(item, "text") or ""), a, b, language)
    cues.sort(key=lambda cue: cue[0])
    return "".join(f"{index}\n{_srt_time(a)} --> {_srt_time(b)}\n{words}\n\n" for index, (a, b, words) in enumerate(cues, 1))


_SRT_TIME = re.compile(r"(\d+):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d+):(\d{2}):(\d{2})[,.](\d{1,3})")


def _srt_lines(text: str) -> list[tuple[int, int, str]]:
    """An SRT's cues with their own line breaks kept."""
    found = []
    for block in re.split(r"\r?\n\s*\r?\n", text.replace("﻿", "").strip()):
        rows = [row.rstrip() for row in block.splitlines() if row.strip()]
        for index, row in enumerate(rows):
            match = _SRT_TIME.search(row)
            if match:
                words = "\n".join(value.strip() for value in rows[index + 1:]).strip()
                h1, m1, s1, f1, h2, m2, s2, f2 = match.groups()
                start = ((int(h1) * 60 + int(m1)) * 60 + int(s1)) * 1000 + int(f1.ljust(3, "0"))
                end = ((int(h2) * 60 + int(m2)) * 60 + int(s2)) * 1000 + int(f2.ljust(3, "0"))
                if words and end > start:
                    found.append((start, end, words))
                break
    return found


def caption_rows(item: Insert, language: str, size: str = "normal") -> list[str]:
    """Burned captions of the insert's line (when the render burns the narration's in), in the insert's own time."""
    from .overlays import Event, overlay_rows
    style = "CaptionLarge" if size == "large" else "Caption"
    start = item.lead - (item.at - item.audio_at)
    events = [Event(a, b, style, words) for a, b, words in caption_cues(item.text, start, start + item.voice_seconds, language)]
    return overlay_rows(events, 0.0, item.seconds) if item.voice_seconds > 0 else []


def captions_for(run_dir: Path, language: str, inserts: Sequence[Insert | dict[str, Any]]) -> str | None:
    """The project's captions as the film with ``inserts`` plays them; None when the project has none."""
    try:
        text = (run_dir / captions_name(language)).read_text(encoding="utf-8-sig")
    except OSError:
        return None
    return film_captions(text, inserts, language) if inserts else text


# ------------------------------------------------------------------------------------------------------------ audio
# The narration fades out and back in over this either side of an insert (it is in a pause there already).
SPLICE_FADE = 0.005


def _faded(chunk: bytes, *, out: bool) -> bytes:
    values = array("h")
    values.frombytes(chunk)
    if sys.byteorder != "little":
        values.byteswap()
    count = len(values)
    for index in range(count):
        weight = (count - index) / (count + 1) if out else (index + 1) / (count + 1)
        values[index] = round(values[index] * weight)
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def splice(narration: Path, inserts: Sequence[Insert], output: Path) -> None:
    """``narration`` (48 kHz mono 16-bit) with each insert's span put in at its ``sample``: silence, the CTA line after
    its lead, silence; ``frames`` x 1600 samples, so everything after it moves exactly as far as the picture does."""
    fade = round(SPLICE_FADE * RATE)
    with wave.open(str(narration), "rb") as source:
        if source.getframerate() != RATE or source.getnchannels() != 1 or source.getsampwidth() != 2:
            raise DocuError("narration.wav phải là 48 kHz mono 16-bit; hãy tạo lại lời đọc")
        partial = output.with_name(output.name + ".partial")
        available = source.getnframes()
        position = 0

        def copy(until: int, write: Callable[[bytes], None]) -> None:
            nonlocal position
            while position < until:
                take = min(until - position, 1 << 20)
                if position < available:
                    chunk = source.readframes(min(take, available - position))
                    if not chunk:
                        raise DocuError("narration.wav bị cắt cụt; hãy tạo lại lời đọc")
                    write(chunk)
                    position += len(chunk) // 2
                else:
                    write(b"\x00\x00" * take)
                    position += take

        with wave.open(str(partial), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(RATE)
            for item in sorted(inserts, key=lambda entry: entry.audio_at):
                target = item.sample if item.sample >= 0 else item.frame * SAMPLES_PER_FRAME
                copy(max(position, target - fade), out.writeframes)
                copy(target, lambda chunk: out.writeframes(_faded(chunk, out=True)))
                block = item.frames * SAMPLES_PER_FRAME
                lead = min(block, round(item.lead * RATE))
                body = b""
                if item.voice:
                    voice, rate = read_wav(Path(item.voice))
                    if rate != RATE:
                        raise DocuError("Giọng CTA phải là 48 kHz; hãy tạo lại giọng CTA (set_cta)")
                    if sys.byteorder != "little":
                        voice.byteswap()
                    body = voice.tobytes()[: (block - lead) * 2]
                out.writeframes(b"\x00\x00" * lead + body + b"\x00\x00" * (block - lead - len(body) // 2))
                copy(min(available, position + fade) if position < available else position,
                     lambda chunk: out.writeframes(_faded(chunk, out=False)))
            copy(available, out.writeframes)
    partial.replace(output)


def splice_key(narration: Path, inserts: Sequence[Insert]) -> dict[str, Any]:
    stat = narration.stat()
    voices = []
    for item in inserts:
        if item.voice and Path(item.voice).is_file():
            info = Path(item.voice).stat()
            voices.append([item.voice, info.st_size, info.st_mtime_ns])
    return {"recipe": "cta-splice-v1", "narration": [str(narration), stat.st_size, stat.st_mtime_ns],
            "inserts": [[item.kind, item.frame, item.frames, item.lead, item.sample] for item in inserts], "voices": voices}


# A click as the cursor presses the button (only when the graphic is drawn): the mix places it at its UI level and
# CLICK_DB lower still, well under the voice.
CLICK_DB = -6.0


def click_times(inserts: Sequence[Insert | dict[str, Any]]) -> list[float]:
    """When each insert's cursor clicks, in film time."""
    return [round(start + CLICK[kind], 3) for kind, start, _end in film_spans(inserts)]


# ---------------------------------------------------------------------------------------------------------- graphic
# When things happen in an insert (seconds from its start). The button is on screen while the line plays (#1227).
CARD_IN = 0.10
CARD_OUT = 0.10
SLIDE = 0.35
RISE = 18
FADE_IN, FADE_OUT = 0.25, 0.30
CURSOR_IN = {"mid": 0.45, "end": 1.20}
CURSOR_MOVE = 0.50
CLICK = {"mid": 1.00, "end": 1.85}
POP = {"end": 0.40}
# The button and the comment chip (1920x1080), lower left inside the safe area.
LEFT = 96
PILL_W, PILL_H, PILL_FONT = 260, 56, 27
CHIP_H, CHIP_FONT, CHIP_GAP = 52, 28, 14
# Colours (&HBBGGRR&): the HUD's slate, a red button turning grey, the HUD cyan bubble; a soft shadow under each.
SLATE = "&H2A170F&"
SLATE_ALPHA = "&H26&"
SHADOW_ALPHA = "&H90&"
CYAN = "&HF5D622&"
RED = "&H2B2DE0&"
GREY = "&H5A4E44&"
GREY_TEXT = "&HE0DAD3&"
WHITE = "&HFFFFFF&"
DARK = "&H1E140C&"
KAPPA = 0.5523


def _n(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".")


def rounded(w: float, h: float, r: float) -> str:
    """An ASS drawing: a ``w`` x ``h`` rectangle with corners of radius ``r``, its top-left at 0,0."""
    r = min(r, w / 2, h / 2)
    k = r * (1 - KAPPA)
    pts = [f"m {_n(r)} 0", f"l {_n(w - r)} 0", f"b {_n(w - k)} 0 {_n(w)} {_n(k)} {_n(w)} {_n(r)}", f"l {_n(w)} {_n(h - r)}",
           f"b {_n(w)} {_n(h - k)} {_n(w - k)} {_n(h)} {_n(w - r)} {_n(h)}", f"l {_n(r)} {_n(h)}",
           f"b {_n(k)} {_n(h)} 0 {_n(h - k)} 0 {_n(h - r)}", f"l 0 {_n(r)}", f"b 0 {_n(k)} {_n(k)} 0 {_n(r)} 0"]
    return " ".join(pts)


def _scaled(path: str, scale: float) -> str:
    return re.sub(r"-?\d+(?:\.\d+)?", lambda m: _n(float(m.group(0)) * scale), path)


# Icons on a 64-unit grid.
CURSOR = "m 0 0 l 0 40 l 10 31 l 17 47 l 24 44 l 17 28 l 30 28 l 0 0"
BUBBLE = ("m 10 4 l 54 4 b 59 4 62 7 62 12 l 62 38 b 62 43 59 46 54 46 l 28 46 l 15 58 l 17 46 l 10 46 "
          "b 5 46 2 43 2 38 l 2 12 b 2 7 5 4 10 4")
# libass centres a drawing on the box from 0,0 to its far corner, so the dots start at 0,0 and are placed on their own.
DOTS = "m 0 0 l 6 0 l 6 6 l 0 6 l 0 0 m 11 0 l 17 0 l 17 6 l 11 6 l 11 0 m 22 0 l 28 0 l 28 6 l 22 6 l 22 0"


def _ms(seconds: float) -> int:
    return max(0, round(seconds * 1000))


def _clock(seconds: float) -> str:
    seconds = max(0.0, seconds)
    return f"{int(seconds // 3600)}:{int(seconds // 60) % 60:02d}:{seconds % 60:05.2f}"


def labels(language: str, label: str | None = None) -> dict[str, str]:
    found = dict(LABELS.get(language, LABELS["en"]))
    if label:
        found["comment"] = label
    return found


def insert_ass(kind: str, language: str, seconds: float, *, bar: int = 0, label: str | None = None, graphic: bool = True,
               caption_rows: Sequence[str] = ()) -> str | None:
    """What the insert draws over its footage: the card when the render's graphics are on, and its line's captions
    when they are burned in (``overlays.overlay_rows``); None when it draws nothing."""
    if not graphic and not caption_rows:
        return None
    return graphic_ass(kind, language, seconds, bar=bar, captions=bool(caption_rows), label=label, draw=graphic,
                       rows=caption_rows)


def _geometry(kind: str, language: str, *, bar: int, captions: bool, label: str | None) -> dict[str, float]:
    """Where the button (and, at the end, the comment chip over it) sits: the pill's top-left and the chip's box."""
    words = labels(language, label)
    bottom = 1080 - bar - (196 if captions else 78)
    pill_x, pill_y = LEFT, bottom - PILL_H
    chip_w = 74 + round(0.42 * CHIP_FONT * len(words["comment"]))
    chip_y = pill_y - CHIP_GAP - CHIP_H
    return {"bottom": bottom, "pill_x": pill_x, "pill_y": pill_y, "chip_x": LEFT, "chip_y": chip_y, "chip_w": chip_w,
            "top": chip_y if kind == "end" else pill_y, "width": max(PILL_W, chip_w) if kind == "end" else PILL_W}


def graphic_ass(kind: str, language: str, seconds: float, *, bar: int = 0, captions: bool = False, label: str | None = None,
                draw: bool = True, rows: Sequence[str] = ()) -> str:
    """The insert's button as an ASS file (1920x1080) for ``seconds``, on screen while the line plays: a small pill in
    the lower left, inside the safe area and above any letterbox bar (and above burned captions when ``captions``). A
    cursor presses SUBSCRIBE and it turns to a grey SUBSCRIBED; at the end a small comment chip sits over it. ``rows``:
    more Dialogue rows (burned captions, in ``overlays.styles``); ``draw=False`` leaves the button out."""
    from .overlays import styles
    words = labels(language, label)
    shape = _geometry(kind, language, bar=bar, captions=captions, label=label)
    end = max(CARD_IN + FADE_IN + FADE_OUT, seconds - CARD_OUT)
    head = ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1920\nPlayResY: 1080\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
            "[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, "
            "Shadow, Alignment, MarginL, MarginR, MarginV\n"
            "Style: Cta,Segoe UI,30,&H00FFFFFF,&H00000000,&H00000000,1,0,1,0,0,7,0,0,0\n"
            + (styles(bar) if rows else "") +
            "\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    if not draw:
        return head + "".join(rows)
    start, stop = _clock(CARD_IN), _clock(end)
    drawn: list[str] = []

    def line(layer: int, x: float, y: float, body: str, *, an: int = 7, extra: str = "", drawing: bool = True) -> None:
        # The button rises into place (never from outside the safe area) as it fades in.
        move = f"\\move({_n(x)},{_n(y + RISE)},{_n(x)},{_n(y)},0,{_ms(SLIDE)})"
        fade = f"\\fad({_ms(FADE_IN)},{_ms(FADE_OUT)})"
        body_text = f"\\p1}}{body}{{\\p0}}" if drawing else f"}}{body}"
        drawn.append(f"Dialogue: {layer},{start},{stop},Cta,,0,0,0,,{{\\an{an}{move}{fade}\\bord0\\shad0{extra}{body_text}\n")

    def at(seconds_in: float) -> int:
        return _ms(seconds_in - CARD_IN)

    pill_x, pill_y = shape["pill_x"], shape["pill_y"]
    pill_cx, pill_cy = pill_x + PILL_W / 2, pill_y + PILL_H / 2
    pill = rounded(PILL_W, PILL_H, PILL_H / 2)
    # A soft shadow under the button keeps it readable over a bright sky.
    line(0, pill_cx, pill_cy + 3, pill, an=5, extra=f"\\1c{DARK}\\1a{SHADOW_ALPHA}\\blur6")
    if kind == "end":
        # The comment chip over the button: a small slate label, the cyan bubble, the words.
        chip_x, chip_y, chip_w = shape["chip_x"], shape["chip_y"], shape["chip_w"]
        pop = at(POP["end"])
        grow = f"\\fscx0\\fscy0\\t({pop},{pop + 160},\\fscx112\\fscy112)\\t({pop + 160},{pop + 300},\\fscx100\\fscy100)"
        line(0, chip_x, chip_y, rounded(chip_w, CHIP_H, CHIP_H / 2), extra=f"\\1c{SLATE}\\1a{SLATE_ALPHA}")
        bubble_x, bubble_y = chip_x + 34, chip_y + CHIP_H / 2 + 1
        line(3, bubble_x, bubble_y, _scaled(BUBBLE, 0.56), an=5, extra=f"\\1c{CYAN}{grow}")
        # The bubble is centred on 31,29 of its grid; its body's middle is 32,25.
        line(4, bubble_x + 0.56, bubble_y - 4 * 0.56, _scaled(DOTS, 0.56), an=5, extra=f"\\1c{DARK}{grow}")
        line(3, chip_x + 62, chip_y + CHIP_H / 2, words["comment"], an=4, drawing=False,
             extra=f"\\fs{CHIP_FONT}\\b1\\1c{WHITE}\\alpha&HFF&\\t({pop},{pop + 300},\\alpha&H00&)")
    click = at(CLICK[kind])
    press = f"\\t({click - 70},{click},\\fscx93\\fscy93)\\t({click},{click + 130},\\fscx100\\fscy100)"
    # The button: red SUBSCRIBE, pressed by the cursor, then grey SUBSCRIBED. The grey button is there, under the red
    # one, from the click; the red one fades off it. The words swap without both ever showing at once.
    under = f"\\alpha&HFF&\\t({click},{click + 1},\\alpha&H00&)"
    line(1, pill_cx, pill_cy, pill, an=5, extra=f"\\1c{GREY}{press}{under}")
    line(2, pill_cx, pill_cy, pill, an=5, extra=f"\\1c{RED}{press}\\t({click},{click + 140},\\alpha&HFF&)")
    line(3, pill_cx, pill_cy, words["subscribe"], an=5, drawing=False,
         extra=f"\\fs{PILL_FONT}\\fsp2\\1c{WHITE}{press}\\t({click},{click + 80},\\alpha&HFF&)")
    line(3, pill_cx, pill_cy, words["subscribed"], an=5, drawing=False,
         extra=f"\\fs{PILL_FONT}\\fsp2\\1c{GREY_TEXT}{press}\\alpha&HFF&\\t({click + 70},{click + 190},\\alpha&H00&)")
    # The cursor: in from just right of the button, onto it, a click, then away.
    cursor_in, cursor_at = CURSOR_IN[kind], pill_cx + 60
    cursor_y = pill_cy + 4
    cursor_out = min(end, CLICK[kind] + 0.75)
    drawn.append(f"Dialogue: 5,{_clock(cursor_in)},{_clock(cursor_out)},Cta,,0,0,0,,"
                f"{{\\an7\\move({_n(cursor_at + 110)},{_n(cursor_y + 6)},{_n(cursor_at)},{_n(cursor_y)},0,{_ms(CURSOR_MOVE)})"
                f"\\fad(150,200)\\bord2\\3c{DARK}\\shad0\\1c{WHITE}\\fscx84\\fscy84"
                f"\\t({_ms(CLICK[kind] - cursor_in) - 70},{_ms(CLICK[kind] - cursor_in)},\\fscx74\\fscy74)"
                f"\\t({_ms(CLICK[kind] - cursor_in)},{_ms(CLICK[kind] - cursor_in) + 130},\\fscx84\\fscy84)\\p1}}{CURSOR}{{\\p0}}\n")
    return head + "".join(drawn) + "".join(rows)


def card_box(kind: str, language: str, *, bar: int = 0, captions: bool = False, label: str | None = None) -> tuple[int, int, int, int]:
    """The button's box in the 1920x1080 frame (x, y, w, h), as ``graphic_ass`` draws it (with the comment chip at the
    end), with a few pixels round it for the shadow."""
    shape = _geometry(kind, language, bar=bar, captions=captions, label=label)
    margin = 9
    top = shape["top"]
    return (round(LEFT - margin), round(top - margin), round(shape["width"] + 2 * margin),
            round(shape["bottom"] - top + 2 * margin))


# The button as a still for the editor (pressed, the cursor gone), this far into the insert.
STILL_AT = {"mid": 2.0, "end": 2.8}


def card_png(ffmpeg: Path, folder: Path, kind: str, language: str, seconds: float, *, bar: int = 0, label: str | None = None,
             cancelled: Callable[[], bool] = lambda: False) -> tuple[Path, tuple[int, int, int, int]]:
    """The insert's card, pressed, as a PNG with its transparency (for the editor's layered draft, which lays stills
    over the film). Returns the file and the card's box in the frame."""
    import subprocess
    text = graphic_ass(kind, language, seconds, bar=bar, label=label)
    box = card_box(kind, language, bar=bar, label=label)
    key = hashlib.sha256(json.dumps([text, box, STILL_AT[kind]]).encode("utf-8")).hexdigest()[:10]
    out = folder / f"cta_{kind}_{key}.png"
    if out.is_file() and out.stat().st_size > 0:
        return out, box
    folder.mkdir(parents=True, exist_ok=True)
    ass = folder / f"cta_{kind}_{key}.ass"
    ass.write_text(text, encoding="utf-8")
    x, y, w, h = box
    at = min(STILL_AT[kind], max(0.0, seconds - 2 * CARD_IN - FADE_OUT))
    partial = folder / f"cta_{kind}_{key}.partial.png"
    if cancelled():
        raise DocuError("Đã hủy")
    # Run inside the folder with relative names: a filter's file name would need escaping (drive colons, quotes in a path).
    done = subprocess.run([str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                           f"color=c=black@0.0:s=1920x1080:r={FPS},format=rgba", "-vf",
                           f"subtitles={ass.name}:alpha=1,trim=start={at:.3f},setpts=PTS-STARTPTS,crop={w}:{h}:{x}:{y}",
                           "-frames:v", "1", partial.name], cwd=folder, capture_output=True, timeout=120,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    ass.unlink(missing_ok=True)
    if done.returncode != 0 or not partial.is_file():
        partial.unlink(missing_ok=True)
        raise DocuError("Không tạo được ảnh thẻ CTA: " + " ".join(done.stderr.decode("utf-8", "replace").split())[-200:])
    partial.replace(out)
    return out, box


def layout_key(inserts: Sequence[dict[str, Any]]) -> list[tuple[Any, ...]]:
    """What two renders' CTAs must share for their films to line up: where each goes in, and for how long."""
    return sorted((item.get("kind"), item.get("frame"), item.get("frames"), item.get("sample", -1)) for item in inserts)


# ----------------------------------------------------------------------------------------------------------- record
def record_path(run_dir: Path) -> Path:
    return work_dir(run_dir) / "render" / RECORD


def write_record(run_dir: Path, inserts: Sequence[Insert], *, graphics: bool, language: str) -> dict[str, Any]:
    value = {"schema_version": 1, "graphics": graphics, "language": language, "inserts": [item.to_json() for item in inserts],
             "spans": [[kind, start, end] for kind, start, end in film_spans(inserts)]}
    write_json(record_path(run_dir), value)
    return value


def record_of(run_dir: Path, film: Path | None = None) -> dict[str, Any]:
    """What a render placed: a kept render's own record (``renders/<name>.json`` key ``cta``), else the last render's;
    empty for a render from before CTAs."""
    if film is not None and film.parent.name == "renders":
        saved = read_json(film.with_suffix(".json"))
        record = saved.get("cta") if isinstance(saved, dict) else None
    else:
        record = read_json(record_path(run_dir))
    return record if isinstance(record, dict) else {}


def placed(run_dir: Path, film: Path | None = None) -> list[dict[str, Any]]:
    """The inserts a render placed (``record_of``)."""
    inserts = record_of(run_dir, film).get("inserts")
    return [item for item in inserts if isinstance(item, dict) and isinstance(item.get("frame"), int)
            and isinstance(item.get("frames"), int) and item.get("kind") in KINDS] if isinstance(inserts, list) else []


def card_words(run_dir: Path, film: Path | None = None) -> list[str]:
    """The words the CTA cards of a render draw (its own words for check_film, never flagged as burned-in text)."""
    record = record_of(run_dir, film)
    if not record.get("graphics"):
        return []
    words: list[str] = []
    for item in placed(run_dir, film):
        found = labels(str(record.get("language") or "en"), str(item.get("label") or "") or None)
        words += [found["subscribe"], found["subscribed"]] + ([found["comment"]] if item.get("kind") == "end" else [])
    return words


def summary(record: dict[str, Any]) -> list[dict[str, Any]]:
    """A render's CTAs for its status and MCP: where each starts in the film, how long, and what is under it."""
    spans = {kind: (start, end) for kind, start, end in (record.get("spans") or [])}
    found = []
    for item in record.get("inserts") or []:
        picture = item.get("picture") or {}
        start, end = spans.get(item.get("kind"), (None, None))
        found.append({"kind": item.get("kind"), "after_scene": item.get("after_scene"), "film_start": start, "film_end": end,
                      "seconds": item.get("seconds"), "picture": {key: picture.get(key) for key in ("tier", "source_id", "start", "end", "note")},
                      "graphics": record.get("graphics"), "warnings": item.get("warnings") or []})
    return found


def describe(run_dir: Path, plan: dict[str, Any] | None, timeline: dict[str, Any] | None, language: str) -> dict[str, Any]:
    """The project's CTAs for MCP: the options, each line's voice and, with a plan, where each goes and for how long."""
    options = load_options(run_dir)
    result: dict[str, Any] = {"options": options}
    if not isinstance(timeline, dict):
        return result
    result["voice"] = voice_state(run_dir, timeline, options, language)
    if isinstance(plan, dict) and wanted(options):
        try:
            inserts = layout(run_dir, plan, timeline, options, language, need_voice=False)
        except DocuError as error:
            result["placement_error"] = error.message
            return result
        spans = {kind: (start, end) for kind, start, end in film_spans(inserts)}
        total = float(plan.get("duration") or 0.0)
        result["placement"] = [{"kind": item.kind, "after_scene": item.after_scene, "rule": item.rule,
                                "film_start": round(spans[item.kind][0], 3), "seconds": round(item.seconds, 3),
                                "share_of_film": round(item.at / total, 3) if total else None,
                                "estimated": not bool(item.voice), "warnings": item.warnings} for item in inserts]
        result["added_seconds"] = round(sum(item.seconds for item in inserts), 3)
    return result


__all__ = ["Insert", "auto_boundary", "film_captions", "film_plan", "film_timeline", "graphic_ass", "layout", "load_options",
           "pick_picture", "placed", "save_options", "shift", "speak", "splice"]

