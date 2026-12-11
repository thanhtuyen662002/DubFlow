"""The voice a documentary is narrated in (#1281).

A project keeps its own settings profile (``film_voice.json`` in its work folder): the one named at create_project,
set_film_language or narrate, else the profile that was active when it was made. narrate reads that profile's cloud
voice, never whichever profile the app has active now. German films DE 06–10 of the Mega Project were narrated by the
English profile's voice because the app had it active.

A voice must speak the film's language: an English voice (language_code en, not an ElevenLabs Multilingual model) never
narrates a German film, and a script whose text is plainly in English or German is narrated only by a voice of that
language. inspect_timeline_state and check_film report the narration's voice beside the project's and say when the two
differ.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from . import script
from .project import work_dir, write_json

FILE = "film_voice.json"
SCHEMA_VERSION = 1
VOICE_KEYS = ("provider", "voice_id", "voice_name", "model_id", "language_code", "service")
# Words that only one of the two film languages uses often (short function words; none is a word of the other).
_EN_WORDS = frozenset("the and of is are was were that this with from which have has been would their there it's these "
                      "those into about what when where".split())
_DE_WORDS = frozenset("der die das und ist sind war nicht mit sich auf für ein eine einen dem den des zu von im auch wird "
                      "werden wurde über bei nach aus noch nur wie oder aber schon dieser diese".split())
# A script is "plainly" in one language when at least TEXT_HITS of these words are found and TEXT_RATIO times as many
# of its own as of the other's.
TEXT_HITS, TEXT_RATIO = 12, 4.0
_WORD = re.compile(r"[A-Za-zÄÖÜäöüß']+")
NAMES = {"en": "tiếng Anh", "de": "tiếng Đức"}


def path(run_dir: Path) -> Path:
    return work_dir(run_dir) / FILE


def load(run_dir: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path(run_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or value.get("schema_version") != SCHEMA_VERSION or not isinstance(value.get("profile"), str):
        return None
    return value


def voice_of(choice: Any) -> dict[str, Any] | None:
    """A profile's cloud voice (its decoded ``cloud_voice`` setting) as the fields that name it; None: no cloud voice."""
    settings = choice.get("settings") if isinstance(choice, dict) else None
    if not isinstance(settings, dict) or not isinstance(settings.get("voice_id"), str):
        return None
    return {key: settings[key] for key in VOICE_KEYS if isinstance(settings.get(key), str) and settings[key]}


def narrates(choice: Any) -> bool:
    """Whether documentary narration reads with the profile's cloud voice (its switch for lời đọc phim tài liệu)."""
    use = choice.get("use") if isinstance(choice, dict) else None
    return voice_of(choice) is not None and isinstance(use, dict) and use.get("documentary") is True


def bind(run_dir: Path, profile: dict[str, Any], choice: Any, *, by: str) -> dict[str, Any]:
    """The project's profile from now on, with its cloud voice as it is today."""
    value = {"schema_version": SCHEMA_VERSION, "profile": profile["id"], "profile_name": profile.get("name") or "",
             "voice": voice_of(choice), "documentary": narrates(choice), "bound_by": by,
             "bound_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    old = load(run_dir) or {}
    if "narrated" in old and old.get("profile") == profile["id"]:
        value["narrated"] = old["narrated"]
    write_json(path(run_dir), value)
    return value


def refresh(run_dir: Path, choice: Any) -> dict[str, Any] | None:
    """The bound profile's voice as it is now (the profile may have changed since it was bound)."""
    bound = load(run_dir)
    if bound is None:
        return None
    voice, documentary = voice_of(choice), narrates(choice)
    if bound.get("voice") != voice or bound.get("documentary") != documentary:
        bound.update(voice=voice, documentary=documentary)
        write_json(path(run_dir), bound)
    return bound


def remember(run_dir: Path, voice: dict[str, Any] | None) -> None:
    """The voice narrate handed on, kept beside the project's profile."""
    bound = load(run_dir)
    if bound is not None:
        bound["narrated"] = {"voice": voice, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        write_json(path(run_dir), bound)


def speaks(voice: dict[str, Any] | None) -> str:
    """The language a voice narrates in (``script.narration_language``): "en", "de", another Latin-script code, or "" for
    a voice that reads the text's own (ElevenLabs Multilingual). No cloud voice: the English voices on this computer."""
    if voice is None:
        return "en"
    return script.narration_language(voice.get("language_code"), voice.get("model_id")).code


def text_language(value: Any) -> str | None:
    """The language a script's narration is plainly written in ("en" or "de"), or None when it cannot be told."""
    words = [word.casefold() for chapter in (value or {}).get("chapters", []) if isinstance(chapter, dict)
             for scene in chapter.get("scenes", []) if isinstance(scene, dict)
             for word in _WORD.findall(str(scene.get("narration_text") or ""))]
    english, german = sum(word in _EN_WORDS for word in words), sum(word in _DE_WORDS for word in words)
    if max(english, german) < TEXT_HITS:
        return None
    if english >= TEXT_RATIO * max(german, 1):
        return "en"
    if german >= TEXT_RATIO * max(english, 1):
        return "de"
    return None


def name_of(voice: dict[str, Any] | None) -> str:
    if voice is None:
        return "giọng trên máy (Kokoro)"
    provider = {"elevenlabs": "ElevenLabs", "minimax": "MiniMax"}.get(str(voice.get("provider")), str(voice.get("provider") or ""))
    return f"{voice.get('voice_name') or voice.get('voice_id')} ({provider})"


def _language(code: str) -> str:
    found = script.latin_language(code)
    return NAMES.get(code) or (found.name if found else code)


def problem(voice: dict[str, Any] | None, film: str, value: Any = None, *, profile: str = "") -> str | None:
    """Why ``voice`` (None: the voices on this computer) may not narrate a film in ``film`` whose script is ``value``,
    or None. ``profile`` names where the voice comes from, for the message."""
    spoken = speaks(voice)
    where = f" của hồ sơ “{profile}”" if profile else ""
    fix = ("chọn hồ sơ có giọng đọc đúng ngôn ngữ (narrate hoặc set_film_language với profile), hoặc đặt language_code "
           "của giọng cho đúng (update_profile_settings cloud_voice)")
    if film != "en" and spoken not in (film, ""):
        return (f"Phim {_language(film)} nhưng giọng {name_of(voice)}{where} đọc {_language(spoken)}: {fix}")
    written = text_language(value)
    reads = film if spoken == "" else spoken
    if written is not None and reads in NAMES and written != reads:
        return (f"Kịch bản viết bằng {_language(written)} nhưng giọng {name_of(voice)}{where} đọc {_language(reads)}: "
                f"{fix}, hoặc đổi ngôn ngữ phim (set_film_language)")
    return None


def unfit(voice: dict[str, Any] | None, film: str, *, profile: str = "") -> str | None:
    """Why a profile's voice is not the one for a film in ``film`` (stricter than ``problem``, for choosing a profile:
    the voice must speak the film's own language, or read the text's own), or None."""
    spoken = speaks(voice)
    if spoken in (film, ""):
        return None
    where = f" của hồ sơ “{profile}”" if profile else ""
    return (f"Giọng {name_of(voice)}{where} đọc {_language(spoken)}, phim là {_language(film)}: chọn hồ sơ có giọng "
            f"{_language(film)} (profile)")


def narrated(run_dir: Path) -> dict[str, Any] | None:
    """The voice the project's narration was read in (its timeline, and a cloud narration's ``vibi_voice.json``)."""
    try:
        timeline = json.loads((run_dir / "master_audio_timeline.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(timeline, dict):
        return None
    label = str(timeline.get("voice_id") or "")
    if not str(timeline.get("producer") or "").startswith("vibi:"):
        return {"provider": "kokoro", "voice_id": label, "voice_name": label, "language": "en"}
    try:
        settings = json.loads((work_dir(run_dir) / "narration" / "vibi_voice.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        settings = None
    voice = voice_of({"settings": settings}) if isinstance(settings, dict) else None
    if voice is None:
        return {"voice_name": label, "language": None}
    plan = settings.get("plan") if isinstance(settings.get("plan"), dict) else {}
    found = {**voice, "language": speaks(voice)}
    if plan.get("service") in ("vibi", "elevenlabs"):
        found["read_through"] = plan["service"]
    return found


def report(run_dir: Path, film: str) -> dict[str, Any]:
    """The narration's voice, the project's profile voice, and what does not match (each a finding)."""
    voice, bound = narrated(run_dir), load(run_dir)
    project = None
    if bound is not None:
        project = {"profile": bound["profile"], "profile_name": bound.get("profile_name") or "",
                   "voice": bound.get("voice"), "documentary": bound.get("documentary") is True}
    findings: list[dict[str, str]] = []
    if voice is not None:
        spoken = voice.get("language")
        # A Latin-script language other than English or German on an English project is #1175's own choice.
        if spoken not in (None, "", film) and (film != "en" or spoken in NAMES):
            findings.append({"kind": "language", "message": f"Lời đọc bằng {_language(spoken)} ({name_of(voice)}) trên phim "
                                                            f"{_language(film)}: chọn đúng hồ sơ rồi narrate lại"})
        own = (project or {}).get("voice") if (project or {}).get("documentary") else None
        if own is not None and voice.get("voice_id") != own.get("voice_id"):
            findings.append({"kind": "profile", "message": f"Lời đọc dùng giọng {name_of(voice)}, nhưng hồ sơ của dự án "
                                                           f"(“{project['profile_name']}”) dùng {name_of(own)}: narrate lại"})
        elif project is not None and not project["documentary"] and voice.get("provider") not in ("kokoro", None):
            findings.append({"kind": "profile", "message": f"Lời đọc dùng giọng đám mây {name_of(voice)}, nhưng hồ sơ của dự "
                                                           f"án (“{project['profile_name']}”) không bật giọng đám mây cho lời "
                                                           f"đọc phim tài liệu"})
    return {"narration_voice": voice, "project_voice": project, "voice_findings": findings}
