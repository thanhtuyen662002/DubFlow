"""Validate and normalise ``documentary_script.json`` (ADR-0049).

Only an unusable draft is an error. Everything else is repaired and noted, and
numbers are never removed: a number that the sources, the conversions or the
benchmark table do not explain marks its scene ``needs_review`` for the user.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any, Sequence
import unicodedata

from . import charts, textfit, units
from .project import DocuError, Spec, context_path

CHAPTERS = ("HOOK", "PROBLEM", "ENGINEERING_SOLUTION", "CRITICAL_EVALUATION")
CHAPTER_NAMES = {"HOOK": "Mở đầu", "PROBLEM": "Vấn đề", "ENGINEERING_SOLUTION": "Giải pháp kỹ thuật",
                 "CRITICAL_EVALUATION": "Đánh giá"}
# #1026 adds dark_engineering (act 3's dark side) and outro_open_loop (the closing question's held chord).
MOODS = ("cinematic_tension_drone", "epic_build", "curious_pulse", "reflective_ambient", "hopeful_rise", "dark_suspense",
         "dark_engineering", "outro_open_loop")
DEFAULT_MOODS = {"HOOK": "cinematic_tension_drone", "PROBLEM": "dark_suspense",
                 "ENGINEERING_SOLUTION": "curious_pulse", "CRITICAL_EVALUATION": "reflective_ambient"}
SFX_TAGS = ("wind_high_altitude", "heavy_machinery_hum", "water_turbine_roar", "data_beeps", "construction_site",
            "city_traffic", "flowing_water", "rain", "crowd_murmur", "industrial_metal",
            # #1026
            "desert_wind_sand", "electrical_hv_hum", "underground_cavern_rumble", "server_room_cooling", "ocean_waves_offshore",
            "steel_bridge_creak", "steam_pressure_hiss", "sub_zero_ice_crack")
# CHART and ROUTE carry data (ADR-0070): a chart of figures from the sources, a journey through named stops.
GRAPHIC_TYPES = ("METRIC_CALLOUT", "LOWER_THIRD", "LABEL", "CHART", "ROUTE", "STEP")
MAX_SCENES = 160
MAX_NARRATION = 600
MAX_REFS = 6
MAX_TAGS = 6
MAX_ACKNOWLEDGED = 30
MIN_REF_SECONDS = 0.5
SCRIPT_LIMIT = 4 * 1024 * 1024
CONTEXT_LIMIT = 64 * 1024 * 1024
# Stock AI phrasing the prompt bans (features/docu/ai.ts STORY_RULES); a scene that still uses it is marked for review.
_CLICHES = re.compile(r"\b(delv(?:e|es|ed|ing)|testament|marvel(?:s|ed|ous)?|tapestry|in conclusion|to sum up|in summary"
                      r"|the verdict|final verdict|the bottom line|all in all|at the end of the day)\b", re.IGNORECASE)
# A label such as "The verdict:" at the start of a sentence tells the viewer the film is ending; the last act loses it.
_SIGNPOST = re.compile(r"(^|[.!?]\s+)(?:the |final |my )?(?:verdict|bottom line)\s*[:\u2014\u2013-]\s*", re.IGNORECASE)


# The same for a German film (#1183): stock phrasing, and "Fazit:" / "Unterm Strich:" announcing the end. The DACH
# channel's tone rules ban one-sided verdicts on whole countries as well.
_CLICHES_DE = re.compile(r"(?<![\wäöüß])(zusammenfassend|abschließend|alles in allem|unterm strich|am ende des tages"
                         r"|lassen sie uns eintauchen|tauchen wir ein|schnallen sie sich an|game-?changer|wahres wunderwerk"
                         r"|meisterwerk der ingenieurskunst|ein zeugnis|ist unaufhaltsam|der westen hat verloren"
                         r"|kann es nicht mehr)(?![\wäöüß])", re.IGNORECASE)
_SIGNPOST_DE = re.compile(r"(^|[.!?]\s+)(?:das |mein |unser )?(?:fazit|urteil|unterm strich)\s*[:—–-]\s*",
                          re.IGNORECASE)


def cliches(text: str, language: str = "en") -> list[str]:
    """The banned stock phrases in a narration, lower-cased, each once, in order."""
    pattern = _CLICHES_DE if language == "de" else _CLICHES
    return list(dict.fromkeys(match.group(1).casefold() for match in pattern.finditer(text)))


def strip_signposts(text: str, language: str = "en") -> str:
    """The narration without an ending label opening any of its sentences; the next word starts with a capital."""
    pattern = _SIGNPOST_DE if language == "de" else _SIGNPOST
    return pattern.sub(lambda match: match.group(1), text).strip() if pattern.search(text) else text


def _capitalise(text: str) -> str:
    return re.sub(r"(^|[.!?]\s+)([a-zäöü])", lambda match: match.group(1) + match.group(2).upper(), text)


def _text(value: Any, limit: int) -> str:
    if type(value) is not str:
        return ""
    value = "".join(" " if unicodedata.category(c) == "Cc" else c for c in value)
    return re.sub(r"\s+", " ", value).strip()[:limit]


def _number(value: Any) -> float | None:
    if type(value) in (int, float) and math.isfinite(value):
        return float(value)
    return None


def load_contexts(run_dir: Path, spec: Spec) -> dict[str, dict[str, Any]]:
    contexts = {}
    for source in spec.sources:
        path = context_path(run_dir, source.id)
        try:
            if path.stat().st_size > CONTEXT_LIMIT:
                raise ValueError("too large")
            contexts[source.id] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise DocuError(f"Chưa có ngữ cảnh của {source.id}; hãy tạo lại dự án") from error
    return contexts


def source_quantities(contexts: dict[str, dict[str, Any]]) -> list[units.Quantity]:
    """Recomputed from the source lines, so a stale or edited context cannot vouch for a number."""
    found: list[units.Quantity] = []
    for context in contexts.values():
        for segment in context.get("segments", []):
            if type(segment) is dict and type(segment.get("original_text")) is str:
                found.extend(units.extract(segment["original_text"]))
    return found


def _refs(value: Any, durations: dict[str, float]) -> tuple[list[dict[str, Any]], int]:
    """Valid refs clamped to their video, and how many were dropped."""
    refs: list[dict[str, Any]] = []
    dropped = 0
    for item in value if type(value) is list else []:
        if type(item) is not dict or item.get("source_id") not in durations:
            dropped += 1
            continue
        start, end = _number(item.get("start")), _number(item.get("end"))
        duration = durations[item["source_id"]]
        if start is None or end is None:
            dropped += 1
            continue
        start, end = max(0.0, start), min(end, duration)
        if end - start < MIN_REF_SECONDS:
            dropped += 1
            continue
        ref = {"source_id": item["source_id"], "start": round(start, 3), "end": round(end, 3)}
        if ref not in refs:
            refs.append(ref)
    return refs[:MAX_REFS], dropped


# A graphic's words (#1269): longer ones are shortened at a word with "…" and noted, never cut mid-word.
GRAPHIC_CHARS = {"title": 60, "value": 60, "subtext": 120}
GRAPHIC_FIELDS = {"title": "tiêu đề", "value": "giá trị", "subtext": "dòng phụ"}


def _card_fit(graphic: dict[str, Any]) -> list[str]:
    """Notes on a number card's words that will not fit its room as the render sets them (``overlays.fitted``): the
    title in 2 lines, the value in 1, the subtext in 2, each as small as the render may set it."""
    from . import overlays  # the render's own sizes and rooms
    notes = []
    for field, style, words in (("title", "CardTitle", graphic["title"].upper()), ("value", "CardValue", graphic["value"]),
                                ("subtext", "CardSub", graphic["subtext"])):
        size, bold, lines, smallest, _ = overlays.FITS[style]
        if words and textfit.lines_needed(words, size, overlays.CARD_ROOM, smallest=smallest, bold=bold) > lines:
            notes.append(f"{GRAPHIC_FIELDS[field].capitalize()} của thẻ số quá dài cho thẻ ({lines} dòng): DubFlow vẫn vẽ "
                         "đủ chữ nhưng thêm dòng và nhỏ lại; hãy viết ngắn hơn")
    return notes


def _graphic(value: Any, notes: list[str] | None = None) -> dict[str, Any] | None:
    """The scene's graphic, or None. A CHART or ROUTE keeps its data, repaired (``charts``); data that cannot be drawn
    is dropped with a note in ``notes``, and its title and value stay as a number card. Words too long are shortened
    at a word and noted, and a number card whose words will not fit it is noted (#1269)."""
    if type(value) is not dict:
        return None
    graphic: dict[str, Any] = {"type": value.get("type") if value.get("type") in GRAPHIC_TYPES else "METRIC_CALLOUT"}
    found: list[str] = []
    for field, limit in GRAPHIC_CHARS.items():
        whole = _text(value.get(field), 10 ** 6)
        graphic[field], cut = textfit.cut_words(whole, limit)
        if cut:
            found.append(f"{GRAPHIC_FIELDS[field].capitalize()} của đồ họa dài quá {limit} ký tự; đã rút gọn ở ranh giới "
                         "từ (…): hãy viết ngắn hơn")
    if graphic["type"] in ("METRIC_CALLOUT", "CHART", "ROUTE"):
        found += _card_fit(graphic)
    if notes is not None:
        notes.extend(found)
    card = bool(graphic["title"] or graphic["value"])
    if graphic["type"] in ("CHART", "ROUTE"):
        key = graphic["type"].lower()
        data, found = (charts.chart if key == "chart" else charts.route)(value.get(key))
        if data is None:
            graphic["type"] = "METRIC_CALLOUT"
            found[-1] += "; đã chuyển thành thẻ số liệu" if card else "; đã bỏ đồ họa này"
        else:
            graphic[key] = data
        if notes is not None:
            notes.extend(found)
        return graphic if card or data is not None else None
    return graphic if card else None


def _coordinates(value: Any) -> dict[str, Any] | None:
    if type(value) is not dict:
        return None
    lat, lng = _number(value.get("lat")), _number(value.get("lng"))
    name = _text(value.get("location_name"), 120)
    if lat is None or lng is None or not -90 <= lat <= 90 or not -180 <= lng <= 180 or not name:
        return None
    return {"lat": round(lat, 6), "lng": round(lng, 6), "location_name": name}


def check(draft: Any, spec: Spec, contexts: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if type(draft) is not dict or type(draft.get("chapters")) is not list:
        raise DocuError("Kịch bản không đúng định dạng")
    durations = {source_id: float(context.get("duration") or 0) for source_id, context in contexts.items()}
    quantities = source_quantities(contexts)
    # A German film (#1183) is checked in German: its numbers, its letters, its stock phrases, and US units noted.
    language = spec.language
    german = language == "de"
    notes: list[str] = []
    grouped: dict[str, list[Any]] = {chapter: [] for chapter in CHAPTERS}
    moods: dict[str, str] = {}
    unknown = 0
    for chapter in draft["chapters"]:
        kind = chapter.get("chapter_type") if type(chapter) is dict else None
        if kind not in grouped:
            unknown += 1
            continue
        grouped[kind].extend(chapter.get("scenes") if type(chapter.get("scenes")) is list else [])
        mood = chapter.get("recommended_bgm_mood")
        if kind not in moods:
            moods[kind] = mood if mood in MOODS else DEFAULT_MOODS[kind]
    if unknown:
        notes.append(f"Đã bỏ {unknown} chương không rõ loại")
    chapters: list[dict[str, Any]] = []
    total = dropped_refs = signposts = 0
    for kind in CHAPTERS:
        if kind not in moods:
            notes.append(f"Thiếu chương “{CHAPTER_NAMES[kind]}”")
            continue
        scenes = []
        for raw in grouped[kind]:
            if type(raw) is not dict:
                continue
            narration = _text(raw.get("narration_text"), MAX_NARRATION + 1)
            if kind == "CRITICAL_EVALUATION":
                stripped = strip_signposts(narration, language)
                if stripped != narration:
                    signposts += 1
                    narration = _capitalise(stripped)
            if not narration:
                continue
            if total >= MAX_SCENES:
                notes.append(f"Kịch bản dài quá {MAX_SCENES} cảnh; đã bỏ các cảnh sau")
                break
            total += 1
            scene_notes: list[str] = []
            if len(narration) > MAX_NARRATION:
                narration = narration[:MAX_NARRATION].rsplit(" ", 1)[0]
                scene_notes.append(f"Lời đọc dài quá {MAX_NARRATION} ký tự; đã cắt bớt")
            refs, dropped = _refs(raw.get("matched_source_refs"), durations)
            dropped_refs += dropped
            if not refs:
                scene_notes.append("Chưa có đoạn video nguồn nào khớp với cảnh này")
            graphic = _graphic(raw.get("on_screen_graphic"), scene_notes)
            sfx = raw.get("ambient_sfx_tag")
            if sfx is not None and sfx not in SFX_TAGS:
                sfx = None
            acknowledged = [_text(value, 60) for value in raw.get("acknowledged_numbers", [])
                            if type(value) is str and _text(value, 60)][:MAX_ACKNOWLEDGED] \
                if type(raw.get("acknowledged_numbers")) is list else []
            # A chart's values (with their unit, in the film's number format) and table cells are checked like the
            # narration (ADR-0070); its point labels and a route's coordinates are not figures.
            # A STEP's value is the step's number (#1201), not a figure.
            spoken = " ".join([narration] + ([graphic["title"], "" if graphic["type"] == "STEP" else graphic["value"], graphic["subtext"],
                                              "; ".join(charts.figures(graphic, language))] if graphic else []))
            flagged = units.unverified(spoken, quantities, acknowledged, language)
            for number in flagged:
                scene_notes.append(f"Số liệu “{number}” không thấy trong nguồn hay bảng quy đổi; hãy kiểm tra")
            if german:
                if not fits_language(narration, GERMAN) or looks_english(narration):
                    scene_notes.append("Lời đọc không phải tiếng Đức; hãy viết lại cảnh này bằng tiếng Đức")
            elif not is_english(narration):
                scene_notes.append("Lời đọc không phải tiếng Anh; hãy viết lại cảnh này bằng tiếng Anh")
            stock = cliches(narration, language)
            if stock:
                scene_notes.append("Lời đọc có từ sáo rỗng (" + ", ".join(stock) + "); hãy viết lại tự nhiên hơn")
            if german:
                us = units.us_units(narration)
                if us:
                    scene_notes.append("Còn đơn vị Mỹ (" + ", ".join(us) + "); khán giả Đức dùng mét, km, kg, tấn và °C")
            else:
                metric = units.metric_units(narration)
                if metric:
                    scene_notes.append("Còn đơn vị hệ mét (" + ", ".join(metric) + "); khán giả Mỹ quen feet, miles, pounds")
            tags = [_text(tag, 60) for tag in raw.get("visual_search_tags", []) if type(tag) is str and _text(tag, 60)] \
                if type(raw.get("visual_search_tags")) is list else []
            scenes.append({"scene_id": f"sc_{total:03d}", "narration_text": narration, "matched_source_refs": refs,
                           "visual_search_tags": tags[:MAX_TAGS], "on_screen_graphic": graphic,
                           "ambient_sfx_tag": sfx, "acknowledged_numbers": acknowledged,
                           "needs_review": bool(scene_notes), "review_notes": scene_notes, "review_numbers": flagged})
        chapters.append({"chapter_type": kind, "recommended_bgm_mood": moods[kind], "scenes": scenes})
    if signposts:
        notes.append(f"Đã bỏ nhãn báo kết phim (như “The verdict:”) ở đầu câu của {signposts} cảnh phần Đánh giá")
    if dropped_refs:
        notes.append(f"Đã bỏ {dropped_refs} đoạn nguồn không hợp lệ hoặc ngoài thời lượng video")
    if not total:
        raise DocuError("Kịch bản chưa có cảnh nào có lời đọc")
    result = {"schema_version": 1, "project_title": _text(draft.get("project_title"), 100) or spec.title,
              "target_Coordinates_3D": _coordinates(draft.get("target_Coordinates_3D")), "chapters": chapters,
              "review_notes": notes}
    # The narration's timeline carries the same hash; a difference means it is out of date.
    result["script_sha256"] = script_sha256(result)
    return result


@dataclass(frozen=True)
class NarrationLanguage:
    """What a documentary narration is written in (#1175): English, one Latin-script language, or (code "") whichever
    Latin-script language the text is in, for a voice that reads the text's own language."""

    code: str
    # In Vietnamese, for messages.
    name: str


ENGLISH = NarrationLanguage("en", "tiếng Anh")
GERMAN = NarrationLanguage("de", "tiếng Đức")
ANY_LATIN = NarrationLanguage("", "tiếng Anh hoặc một tiếng viết bằng chữ Latinh (Đức, Pháp…)")
# The Latin-script languages a voice's language_code may name: (ISO 639-1 code as ElevenLabs takes it, English name as
# MiniMax takes it, Vietnamese name). The page has the same list (apps/desktop/src/features/docu/language.ts).
LATIN_LANGUAGES = (
    ("en", "English", "tiếng Anh"), ("de", "German", "tiếng Đức"), ("fr", "French", "tiếng Pháp"),
    ("es", "Spanish", "tiếng Tây Ban Nha"), ("it", "Italian", "tiếng Ý"), ("pt", "Portuguese", "tiếng Bồ Đào Nha"),
    ("nl", "Dutch", "tiếng Hà Lan"), ("pl", "Polish", "tiếng Ba Lan"), ("cs", "Czech", "tiếng Séc"),
    ("sk", "Slovak", "tiếng Slovakia"), ("ro", "Romanian", "tiếng Romania"), ("hu", "Hungarian", "tiếng Hungary"),
    ("hr", "Croatian", "tiếng Croatia"), ("sv", "Swedish", "tiếng Thụy Điển"), ("da", "Danish", "tiếng Đan Mạch"),
    ("no", "Norwegian", "tiếng Na Uy"), ("fi", "Finnish", "tiếng Phần Lan"), ("tr", "Turkish", "tiếng Thổ Nhĩ Kỳ"),
    ("id", "Indonesian", "tiếng Indonesia"), ("ms", "Malay", "tiếng Mã Lai"),
)
# ElevenLabs models that take no language_code (tts/elevenlabs.py NO_LANGUAGE_CODE, less the English-only one): they
# read the text's own language.
AUTO_LANGUAGE_MODELS = frozenset({"eleven_multilingual_v2", "eleven_multilingual_v1"})
# Vietnamese tone letters outside Latin Extended Additional; no other Latin-script language uses them.
_HORNED = frozenset("ƠơƯư")


def latin_language(language_code: Any) -> NarrationLanguage | None:
    """The Latin-script language a language_code names ("de", "de-DE", "German"), or None."""
    wanted = " ".join(str(language_code or "").split()).casefold()
    base = wanted.split("-")[0]
    for code, english, name in LATIN_LANGUAGES:
        if code in (wanted, base) or english.casefold() == wanted:
            return NarrationLanguage(code, name)
    return None


def film_language(language: str) -> NarrationLanguage:
    """The narration language a film's own language asks for (#1183): German for a ``de`` project, else English."""
    return GERMAN if language == "de" else ENGLISH


def narration_language(language_code: Any = "en", model_id: Any = "") -> NarrationLanguage:
    """The language a voice narrates in: its language_code when that names a Latin-script language other than English,
    else the text's own for a model that takes no language code (ElevenLabs Multilingual), else English (Kokoro, and a
    Vietnamese, Chinese or unknown code, as before)."""
    named = latin_language(language_code)
    if named is not None and named.code != ENGLISH.code:
        return named
    return ANY_LATIN if model_id in AUTO_LANGUAGE_MODELS else ENGLISH


def _latin(char: str) -> bool:
    """A letter of a Latin-script language: ASCII, Latin-1, Latin Extended-A/B (äöüß, éèàç, łšő…), but not a
    Vietnamese tone letter (Latin Extended Additional, ơ, ư)."""
    return char.isascii() or ("\u00c0" <= char <= "\u024f" and char not in _HORNED)


def fits_language(text: str, language: NarrationLanguage = ENGLISH) -> bool:
    """At least 95 % of the letters are the language's: plain a–z for English, any Latin letter for another Latin-script
    language. Either way Vietnamese and Chinese fail (the page uses the same rule)."""
    letters = [char for char in unicodedata.normalize("NFC", text) if char.isalpha()]
    if not letters:
        return True
    own = sum(1 for char in letters if (char.isascii() if language.code == ENGLISH.code else _latin(char)))
    return own / len(letters) >= 0.95


# Function words only one of the two languages has ("was", "in", "an", "so" are both, so they count for neither).
_ENGLISH_WORDS = frozenset("the and of is are were with that this which from into their they have has had been would "
                           "could not but for at by on it to its".split())
_GERMAN_WORDS = frozenset("der die das und ist sind war waren mit ein eine einen einem einer nicht sich zu von den dem des "
                          "auf im für als auch wie bei nach wird wurde noch nur über".split())


def looks_english(text: str) -> bool:
    """English written where German was asked for (#1183): both are plain Latin letters, so fits_language cannot tell
    them apart; English function words outnumbering German ones can. A German line naming "One World Trade Center"
    or "The Line" stays German."""
    words = re.findall(r"[a-zäöüß]+", text.casefold())
    english = sum(1 for word in words if word in _ENGLISH_WORDS)
    german = sum(1 for word in words if word in _GERMAN_WORDS)
    return english >= 3 and english > 2 * german


def is_english(text: str) -> bool:
    """Mostly plain Latin letters: English, not Vietnamese or Chinese (the page uses the same rule)."""
    return fits_language(text, ENGLISH)


def script_sha256(script: dict[str, Any]) -> str:
    """The spoken content only: flags and tags do not make a narration stale."""
    spoken = [[chapter.get("chapter_type"), [[scene.get("scene_id"), scene.get("narration_text")] for scene in chapter.get("scenes", [])]]
              for chapter in script.get("chapters", [])]
    return hashlib.sha256(json.dumps(spoken, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def load_draft(path: Path) -> Any:
    try:
        if path.stat().st_size > SCRIPT_LIMIT:
            raise ValueError("too large")
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise DocuError("Không đọc được kịch bản") from error


def scenes(script: dict[str, Any]) -> Sequence[dict[str, Any]]:
    return [scene for chapter in script["chapters"] for scene in chapter["scenes"]]
