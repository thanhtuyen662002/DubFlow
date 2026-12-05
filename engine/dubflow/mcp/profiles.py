"""MCP tools for settings profiles, one per project or channel (ADR-0061, Issue #1044).

The desktop app keeps each channel's choices (job defaults, folders, subtitle and cover look, AI, glossaries, cloud
voice, …) in a profile under ``<data root>\\control\\profiles``: ``index.json`` names the active one and each
``p-<8 hex>.json`` holds a profile's ``settings``, the app's own local-storage strings (``profiles.rs`` writes the same
files). These tools read and change them with full access: every setting has a friendly name, a JSON Schema and a
description (``describe_settings``), and ``raw`` writes reach any profile key. A save is compare-and-swap on the
profile's revision, so a change the app made meanwhile is re-read, never overwritten. The open app applies a change
within seconds; ``queue_dubbing_job`` takes a profile for its video.

A profile's note is that project's working memory (cách làm): how the channel's videos are made, what worked, what
to avoid. It is as long as it needs to be (a technical cap of 1 MiB); ``get_profile`` returns it whole, and
``update_profile_note`` replaces it or appends a lesson to it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, Callable

from engine.dubflow.docu.project import DocuError, write_json

SCHEMA_VERSION = 1
MAX_PROFILES = 50
MAX_NAME = 60
MAX_NOTE = 1024 * 1024  # bytes of UTF-8 text, a few hundred pages; the note is the project's memory, not a caption
NOTE_PREVIEW = 300  # characters of each note list_profiles shows; get_profile has all of it
MAX_KEYS = 64
MAX_VALUE = 256 * 1024
MAX_SETTINGS = 2 * 1024 * 1024
MAX_FILE = 5 * 1024 * 1024  # settings, the note and JSON's escapes; a write that would not fit is refused
PROFILE_ID = re.compile(r"^p-[0-9a-f]{8}$")
KEY = re.compile(r"^dubflow\.[A-Za-z0-9._-]{1,80}$")
FIRST_NAME = "Hồ sơ chính"

_COLOR = {"type": "string", "pattern": r"^#[0-9A-Fa-f]{6}$"}
_FRACTION = {"type": "number", "minimum": 0, "maximum": 1}
_PATH = {"type": ["string", "null"], "maxLength": 1024}
_FONTS = ["Arial", "Segoe UI", "Tahoma", "Verdana", "Times New Roman", "Calibri", "Cambria", "Palatino Linotype", "Constantia",
          "Corbel", "Candara", "Segoe UI Black"]
_PROVIDERS = ["claude", "gemini", "openai", "deepseek", "qwen", "kimi", "glm", "grok", "openrouter", "groq", "mistral", "custom"]
_ACCENTS = ["blue", "teal", "green", "violet", "pink", "orange", "red"]


def _object(properties: dict[str, Any], required: list[str] | None = None, **extra: Any) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False, "properties": properties, "required": required or [], **extra}


_VOICE_SETTINGS = _object({
    "provider": {"enum": ["elevenlabs", "minimax"]},
    "service": {"enum": ["vibi", "elevenlabs"], "description": "vibi (default): through Vibi.pro; elevenlabs: the user's own "
                "ElevenLabs keys (provider elevenlabs only)"},
    "voice_id": {"type": "string", "pattern": r"^[A-Za-z0-9_.:()\- ]{1,128}$"},
    "owner_id": {"type": "string", "pattern": r"^[A-Za-z0-9]{1,128}$"},
    "voice_name": {"type": "string", "maxLength": 120},
    "model_id": {"type": "string", "pattern": r"^[A-Za-z0-9_.:()\- ]{1,80}$"},
    "language_code": {"type": "string", "pattern": r"^[A-Za-z ()-]{2,40}$"},
    "stability": _FRACTION, "similarity_boost": _FRACTION, "style": _FRACTION,
    "use_speaker_boost": {"type": "boolean"},
    "speed": {"type": "number", "minimum": 0.5, "maximum": 2},
    "pitch": {"type": "integer", "minimum": -12, "maximum": 12},
    "vol": {"type": "number", "minimum": 0.01, "maximum": 10},
    "preview_url": {"type": "string", "pattern": r"^https://", "maxLength": 2000},
}, ["provider", "voice_id"])
_TERM = _object({"source": {"type": "string", "maxLength": 200}, "target": {"type": "string", "maxLength": 200},
                 "mandatory": {"type": "boolean"}, "note": {"type": "string", "maxLength": 300}}, ["source", "target"])


@dataclass(frozen=True)
class Setting:
    name: str
    key: str
    # json | text | path | enum | flag
    kind: str
    description: str
    default: Any
    schema: dict[str, Any]
    # flag only: the stored string for true and for false (None: the key is absent)
    on: str | None = "1"
    off: str | None = None


SETTINGS: tuple[Setting, ...] = (
    Setting("dubbing_defaults", "dubflow.defaults.v2", "json",
            "Options every new video in Hàng đợi starts with, while remember_defaults is on (the app also saves them "
            "whenever the user starts a video). voiceId comes from list_vietnamese_voices; blurRegions are fractions of "
            "the frame; mastering is Tối ưu hậu kỳ (absent: off).",
            {"dubbing": True, "voiceId": None, "burnIn": True, "blurAuto": True, "separateBackground": True, "multiVoice": False},
            _object({"dubbing": {"type": "boolean"}, "voiceId": {"type": ["string", "null"], "pattern": r"^[a-z0-9-]{1,96}$"},
                     "burnIn": {"type": "boolean"}, "blurAuto": {"type": "boolean"}, "separateBackground": {"type": "boolean"},
                     "multiVoice": {"type": "boolean"}, "sourceLanguage": {"enum": ["zh", "en"]},
                     "translationEngine": {"enum": ["hachimi"]}, "mastering": {"enum": ["light", "balanced", "dynamic"]},
                     "blurRegions": {"type": "array", "maxItems": 16, "items": _object(
                         {"x": _FRACTION, "y": _FRACTION, "w": _FRACTION, "h": _FRACTION}, ["x", "y", "w", "h"])}},
                    ["dubbing", "burnIn"])),
    Setting("remember_defaults", "dubflow.rememberDefaults.v1", "flag",
            "Ghi nhớ lựa chọn: new videos start with dubbing_defaults (false: with the first-run defaults).", True,
            {"type": "boolean"}, on=None, off="0"),
    Setting("auto_start", "dubflow.autoStart.v1", "flag", "Tự chạy: a video added to Hàng đợi starts by itself.", False,
            {"type": "boolean"}),
    Setting("output_folder", "dubflow.outputRoot.v1", "path",
            "Thư mục kết quả: where finished videos go; null puts each result next to its source.", None, _PATH),
    Setting("download_folder", "dubflow.downloadDir.v1", "path",
            "Where the app saves downloaded links; null is the app's default download folder.", None, _PATH),
    Setting("subtitle_style", "dubflow.subtitleStyle.v1", "json",
            "The look of burned-in subtitles for new videos: font, size (×, 0.6–2), primary and outline colours, box colour "
            "(null: no box) and opacity, outline width (0–8), bold, align; x and y (0–1, both or neither) place a dragged block. "
            "null: the built-in look.",
            None, _object({"font": {"enum": _FONTS}, "size": {"type": "number", "minimum": 0.6, "maximum": 2}, "primary": _COLOR,
                           "outline": _COLOR, "box": {**_COLOR, "type": ["string", "null"]}, "box_opacity": _FRACTION,
                           "outline_width": {"type": "number", "minimum": 0, "maximum": 8}, "bold": {"type": "boolean"},
                           "align": {"enum": ["bottom", "middle", "top"]}, "x": _FRACTION, "y": _FRACTION},
                          ["font", "size", "primary", "outline", "box", "box_opacity", "outline_width", "bold", "align"])),
    Setting("cover_style", "dubflow.coverStyle.v1", "json",
            "How burned-in source captions are covered on new videos: stretch (edge pixels, the default), blur, color or "
            "mosaic, with its strip, colour, block and feather. null: edge stretch.",
            None, _object({"mode": {"enum": ["stretch", "blur", "color", "mosaic"]}, "direction": {"enum": ["top", "bottom", "both"]},
                           "strip_px": {"type": "integer", "minimum": 2, "maximum": 12}, "color": _COLOR,
                           "block": {"type": "integer", "minimum": 8, "maximum": 64},
                           "feather": {"type": "integer", "minimum": 0, "maximum": 8}}, ["mode"])),
    Setting("ai_provider", "dubflow.aiProvider.v1", "enum",
            "The AI used for translation in context, titles and posts (its key is set in the app, shared by every profile).",
            "claude", {"enum": _PROVIDERS}),
    Setting("ai_options", "dubflow.aiOptions.v1", "json",
            "Per provider: the model and, for providers that take one, the base URL.", {},
            {"type": "object", "maxProperties": len(_PROVIDERS), "propertyNames": {"enum": _PROVIDERS},
             "additionalProperties": _object({"model": {"type": "string", "maxLength": 200},
                                              "baseUrl": {"type": "string", "maxLength": 500}})}),
    Setting("ai_translation", "dubflow.aiContext.v1", "enum",
            "Dịch phụ đề bằng AI theo ngữ cảnh: on, off, or ask (the app asks before a video; an agent's video then runs "
            "without AI).", "ask", {"enum": ["ask", "on", "off"]}),
    Setting("sensitive_words", "dubflow.translationPrefs.v1", "json",
            "Từ nhạy cảm: off, variant (each word replaced by its variant) or beep (covered by a sound), the word list, and "
            "the beep sound (custom: beepFile, an absolute audio path).",
            None, _object({"sensitiveMode": {"enum": ["off", "variant", "beep"]},
                           "words": {"type": "array", "maxItems": 500, "items": _object(
                               {"from": {"type": "string", "maxLength": 80}, "to": {"type": "string", "maxLength": 80}}, ["from", "to"])},
                           "beepSound": {"enum": ["beep", "bird", "dog", "custom"]}, "beepFile": _PATH}, ["sensitiveMode"])),
    Setting("glossaries", "dubflow.glossaries.v1", "json",
            "Thuật ngữ: shared glossaries (auto: used for every video) with their terms (mandatory: always translated so).",
            [], {"type": "array", "maxItems": 50, "items": _object({
                "id": {"type": "string", "pattern": r"^[A-Za-z0-9]{1,40}$"}, "name": {"type": "string", "maxLength": 60},
                "auto": {"type": "boolean"}, "terms": {"type": "array", "maxItems": 2000, "items": _TERM}}, ["name"])}),
    Setting("cloud_voice", "dubflow.vibiVoice.v1", "json",
            "The cloud voice (Vibi.pro, or ElevenLabs with the user's own keys) and where it is used: dubbing (Lồng tiếng) "
            "and documentary narration. settings null: the built-in voices. Voices and models come from the app's voice "
            "studio; ElevenLabs settings are fractions (stability ~0.45, similarity_boost ~0.78, style ~0.15). key_choice "
            "(Issue #1146): auto (default) starts each job with the first saved key whose credits cover it, reading an "
            "ElevenLabs voice through the other service when its own keys are short; same_service never changes service; "
            "in_order uses the saved order (the next key only when one runs dry). get_voice_credits shows every key's credits. "
            "use.product, use.compilation, use.package (Issue #1147): Bán hàng, Tổng hợp and Gói đăng bài read with it too "
            "(off: VieNeu on this computer, as before). settings.language_code (#1175): documentary narration reads in it "
            "when it names a Latin-script language (de, fr, es, it, pt, nl, pl…; MiniMax: German, French…), else in English "
            "(Multilingual v2 reads the script's own language); every other use reads Vietnamese. The script must be in "
            "that language.",
            {"settings": None, "use": {"dubbing": False, "documentary": False, "product": False, "compilation": False, "package": False},
             "key_choice": "auto"},
            _object({"settings": {"anyOf": [{"type": "null"}, _VOICE_SETTINGS]},
                     "use": _object({"dubbing": {"type": "boolean"}, "documentary": {"type": "boolean"}, "product": {"type": "boolean"},
                                     "compilation": {"type": "boolean"}, "package": {"type": "boolean"}}, ["dubbing", "documentary"]),
                     "key_choice": {"enum": ["auto", "same_service", "in_order"]}},
                    ["settings", "use"])),
    Setting("export_loudness", "dubflow.edit.loudness", "flag",
            "Chỉnh sửa › Xuất video: normalise loudness by default.", False, {"type": "boolean"}, on="1", off="0"),
    Setting("edit_motion", "dubflow.edit.motion.v1", "json",
            "Chỉnh sửa › Nhịp dựng: the last seed and limits (maxZoom, maxTilt).", None,
            _object({"seed": {"type": "integer", "minimum": 0, "maximum": 4294967295}, "maxZoom": {"type": "number"},
                     "maxTilt": {"type": "number"}}, ["seed", "maxZoom", "maxTilt"])),
    Setting("youtube_filter", "dubflow.discoverYoutubeFilter.v1", "enum", "Khám phá: YouTube quality filter.", "4k",
            {"enum": ["4k", "hd", "any", "cc"]}),
    Setting("translate_chinese_titles", "dubflow.discoverAutoZh.v1", "flag",
            "Khám phá › “Tự dịch tiếng Việt sang tiếng Trung khi tìm”: translate a Vietnamese search phrase to Chinese "
            "(to English for YouTube) before searching. The name is historical: it never translates video titles.", True,
            {"type": "boolean"}, on="1", off="0"),
    Setting("product_backgrounds", "dubflow.product.backgrounds.v1", "json",
            "Bán hàng: the background chosen per template and the focus per photo (sha256 ids from the app).", None,
            {"type": "object", "additionalProperties": False,
             "properties": {"choice": {"type": "object"}, "focus": {"type": "object"}}}),
    Setting("audio_folder", "dubflow.audioFolder.v1", "path", "The folder of the user's own music and sounds.", None, _PATH),
    Setting("accent", "dubflow.accent.v1", "enum", "The app's accent colour, handy to tell channels apart.", "blue", {"enum": _ACCENTS}),
)
BY_NAME = {setting.name: setting for setting in SETTINGS}
# Profile keys the catalogue does not describe, still writable as raw: the old job defaults.
LEGACY_KEYS = ("dubflow.defaults.v1",)
PROFILE_KEYS = frozenset(setting.key for setting in SETTINGS) | frozenset(LEGACY_KEYS)


# --- a small JSON Schema check: the subset the catalogue uses ---------------------------------------------------------

_TYPES: dict[str, Callable[[Any], bool]] = {
    "string": lambda value: isinstance(value, str),
    "number": lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
    "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
    "boolean": lambda value: isinstance(value, bool),
    "object": lambda value: isinstance(value, dict),
    "array": lambda value: isinstance(value, list),
    "null": lambda value: value is None,
}


def check(value: Any, schema: dict[str, Any], where: str) -> None:
    """Raises DocuError naming the first place where ``value`` breaks ``schema``."""
    if "anyOf" in schema:
        errors = []
        for option in schema["anyOf"]:
            try:
                return check(value, option, where)
            except DocuError as error:
                errors.append(str(error))
        raise DocuError(errors[-1])
    if "enum" in schema and value not in schema["enum"]:
        raise DocuError(f"{where}: phải là một trong {', '.join(json.dumps(item, ensure_ascii=False) for item in schema['enum'])}")
    types = schema.get("type")
    if types is not None:
        names = [types] if isinstance(types, str) else types
        if not any(_TYPES[name](value) for name in names):
            raise DocuError(f"{where}: cần kiểu {' hoặc '.join(names)}")
    if isinstance(value, str):
        if len(value) > schema.get("maxLength", MAX_VALUE):
            raise DocuError(f"{where}: dài quá {schema.get('maxLength')} ký tự")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            raise DocuError(f"{where}: không đúng dạng ({schema['pattern']})")
    if _TYPES["number"](value):
        if "minimum" in schema and value < schema["minimum"]:
            raise DocuError(f"{where}: nhỏ nhất là {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            raise DocuError(f"{where}: lớn nhất là {schema['maximum']}")
    if isinstance(value, list):
        if len(value) > schema.get("maxItems", 10_000):
            raise DocuError(f"{where}: tối đa {schema['maxItems']} mục")
        for index, item in enumerate(value):
            if "items" in schema:
                check(item, schema["items"], f"{where}[{index}]")
    if isinstance(value, dict):
        if len(value) > schema.get("maxProperties", 10_000):
            raise DocuError(f"{where}: quá nhiều mục")
        for name in schema.get("required", []):
            if name not in value:
                raise DocuError(f"{where}: thiếu {name}")
        properties = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for name, item in value.items():
            if "propertyNames" in schema:
                check(name, schema["propertyNames"], f"{where} (tên mục {name})")
            if name in properties:
                check(item, properties[name], f"{where}.{name}")
            elif extra is False:
                raise DocuError(f"{where}: không có mục {name}")
            elif isinstance(extra, dict):
                check(item, extra, f"{where}.{name}")


def encode(setting: Setting, value: Any) -> str | None:
    """The stored string for ``value`` (None: the key is removed, so the app uses its default)."""
    if value is None:
        return None
    check(value, setting.schema, setting.name)
    if setting.kind == "json":
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if setting.kind == "flag":
        return setting.on if value else setting.off
    if setting.kind == "path":
        text = str(value).strip()
        if any(ord(ch) < 32 for ch in text) or not (PureWindowsPath(text).is_absolute() or text.startswith("/")):
            raise DocuError(f"{setting.name}: cần một đường dẫn thư mục đầy đủ (vd. D:\\Kenh A\\Ket qua)")
        return text
    return str(value)


def decode(setting: Setting, raw: str | None) -> Any:
    if raw is None:
        return setting.default
    if setting.kind == "json":
        try:
            return json.loads(raw)
        except ValueError:
            return setting.default
    if setting.kind == "flag":
        if setting.on is not None:
            return raw == setting.on
        return raw != setting.off
    return raw


def describe() -> list[dict[str, Any]]:
    return [{"name": setting.name, "storage_key": setting.key, "kind": setting.kind, "default": setting.default,
             "description": setting.description, "schema": setting.schema} for setting in SETTINGS]


# --- the store (the same files as apps/desktop/src-tauri/src/profiles.rs) ----------------------------------------------

def profiles_dir(data_root: Path) -> Path:
    return data_root / "control" / "profiles"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _read(path: Path) -> Any:
    try:
        if path.stat().st_size > MAX_FILE:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_profile(folder: Path, profile_id: str) -> dict[str, Any] | None:
    if not PROFILE_ID.match(profile_id or ""):
        return None
    value = _read(folder / f"{profile_id}.json")
    if not isinstance(value, dict) or value.get("id") != profile_id or value.get("schema_version") != SCHEMA_VERSION:
        return None
    if not isinstance(value.get("name"), str) or not isinstance(value.get("revision"), int):
        return None
    settings = value.get("settings") or {}
    if not isinstance(settings, dict) or not all(isinstance(item, str) for item in settings.values()):
        return None
    return {**value, "note": value.get("note") if isinstance(value.get("note"), str) else "", "settings": settings}


def _state(folder: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    index = _read(folder / "index.json")
    index = index if isinstance(index, dict) and index.get("schema_version") == SCHEMA_VERSION else {}
    order = [item for item in index.get("order") or [] if isinstance(item, str)]
    found = []
    if folder.is_dir():
        for path in folder.glob("p-*.json"):
            profile = read_profile(folder, path.stem)
            if profile:
                found.append(profile)
    found.sort(key=lambda item: (order.index(item["id"]) if item["id"] in order else 1 << 30, item.get("created_at") or 0, item["id"]))
    found = found[:MAX_PROFILES]
    ids = [item["id"] for item in found]
    active = index.get("active") if index.get("active") in ids else (ids[0] if ids else "")
    return {"schema_version": SCHEMA_VERSION, "active": active, "order": ids}, found


def _summary(profile: dict[str, Any], active: str, *, whole_note: bool = False) -> dict[str, Any]:
    note = profile.get("note") or ""
    shown = note if whole_note or len(note) <= NOTE_PREVIEW else note[:NOTE_PREVIEW].rstrip() + "…"
    return {"id": profile["id"], "name": profile["name"], "note": shown, "note_chars": len(note), "active": profile["id"] == active,
            "revision": profile["revision"], "updated_at": profile.get("updated_at"), "updated_by": profile.get("updated_by") or "",
            "settings_set": len(profile["settings"])}


def _check_settings(settings: dict[str, str]) -> None:
    if len(settings) > MAX_KEYS:
        raise DocuError(f"Hồ sơ có tối đa {MAX_KEYS} mục cài đặt")
    total = 0
    for key, value in settings.items():
        if not KEY.match(key) or not isinstance(value, str):
            raise DocuError(f"Mục cài đặt không hợp lệ: {key[:60]}")
        if len(value.encode("utf-8")) > MAX_VALUE:
            raise DocuError(f"Mục {key} quá lớn (tối đa 256 KiB)")
        total += len(key) + len(value.encode("utf-8"))
    if total > MAX_SETTINGS:
        raise DocuError("Cài đặt của hồ sơ quá lớn (tối đa 2 MiB)")


def _clean_name(value: Any) -> str:
    name = " ".join(str(value or "").split())
    if not name or len(name) > MAX_NAME or any(ord(ch) < 32 for ch in name):
        raise DocuError("Tên hồ sơ cần 1–60 ký tự")
    return name


def _clean_note(value: Any) -> str:
    """A note of many lines (Windows line ends become ``\\n``; tabs are kept), up to ``MAX_NOTE`` bytes."""
    note = str(value or "").replace("\r\n", "\n").strip()
    if len(note.encode("utf-8")) > MAX_NOTE:
        raise DocuError("Ghi chú quá dài (tối đa 1 MiB, khoảng vài trăm trang)")
    if any(ch not in "\n\t" and unicodedata.category(ch) == "Cc" for ch in note):
        raise DocuError("Ghi chú có ký tự điều khiển không hợp lệ")
    return note


def _new_id(folder: Path) -> str:
    while True:
        seed = f"{time.time_ns()}:{os.getpid()}:{os.urandom(8).hex()}"
        profile_id = "p-" + hashlib.sha256(seed.encode()).hexdigest()[:8]
        if not (folder / f"{profile_id}.json").exists():
            return profile_id


def resolve(folder: Path, value: Any) -> dict[str, Any]:
    """A profile by id or by name (case does not matter); none given: the active one."""
    index, found = _state(folder)
    if not found:
        raise DocuError("Chưa có hồ sơ nào; mở DubFlow một lần hoặc dùng create_profile")
    if value is None or value == "":
        return next(item for item in found if item["id"] == index["active"])
    text = str(value).strip()
    for item in found:
        if item["id"] == text or item["name"].casefold() == text.casefold():
            return item
    raise DocuError(f"Không có hồ sơ “{text[:60]}”; xem list_profiles")


def _write_profile(folder: Path, profile: dict[str, Any]) -> None:
    _check_settings(profile["settings"])
    # write_json's own form (UTF-8, indent 1): what reaches the disk must stay readable (MAX_FILE).
    if len(json.dumps(profile, ensure_ascii=False, indent=1).encode("utf-8")) + 1 > MAX_FILE:
        raise DocuError("Hồ sơ quá lớn để lưu (cài đặt và ghi chú tối đa 5 MiB)")
    write_json(folder / f"{profile['id']}.json", profile)


def _save(folder: Path, profile_id: str, change: Callable[[dict[str, str]], dict[str, str]]) -> dict[str, Any]:
    """Applies ``change`` to the profile's settings, re-reading it when another writer moved it on meanwhile."""
    for _ in range(5):
        current = read_profile(folder, profile_id)
        if current is None:
            raise DocuError("Không tìm thấy hồ sơ này")
        settings = change(dict(current["settings"]))
        if settings == current["settings"]:
            return current
        _check_settings(settings)
        latest = read_profile(folder, profile_id)
        if latest is None or latest["revision"] != current["revision"]:
            continue
        saved = {**current, "settings": settings, "revision": current["revision"] + 1, "updated_at": _now_ms(), "updated_by": "mcp"}
        _write_profile(folder, saved)
        return saved
    raise DocuError("Hồ sơ đang được thay đổi liên tục; thử lại sau giây lát")


def output_folder(data_root: Path) -> Path | None:
    """The active profile's Thư mục kết quả (``output_folder``), the base the app's pages give a new result.

    None when no profile is stored or the setting is unset, as the app then uses its own default. The path is returned
    as written; whether it is a folder that can be used is the caller's check.
    """
    index, found = _state(profiles_dir(data_root))
    profile = next((item for item in found if item["id"] == index["active"]), None)
    if profile is None:
        return None
    value = decode(BY_NAME["output_folder"], profile["settings"].get(BY_NAME["output_folder"].key))
    text = value.strip() if isinstance(value, str) else ""
    return Path(text) if text else None


def _decoded(profile: dict[str, Any]) -> dict[str, Any]:
    settings = profile["settings"]
    return {setting.name: decode(setting, settings.get(setting.key)) for setting in SETTINGS}


def _view(profile: dict[str, Any], active: str) -> dict[str, Any]:
    settings = profile["settings"]
    known = {setting.key for setting in SETTINGS}
    return {**_summary(profile, active, whole_note=True), "settings": _decoded(profile),
            "using_default": [setting.name for setting in SETTINGS if setting.key not in settings],
            "other_keys": {key: value for key, value in settings.items() if key not in known}}


def _changes(set_values: Any, reset: Any, raw: Any) -> Callable[[dict[str, str]], dict[str, str]]:
    if set_values is not None and not isinstance(set_values, dict):
        raise DocuError("set phải là một đối tượng {tên cài đặt: giá trị}")
    if reset is not None and not isinstance(reset, list):
        raise DocuError("reset phải là danh sách tên cài đặt")
    if raw is not None and not isinstance(raw, dict):
        raise DocuError("raw phải là một đối tượng {storage_key: chuỗi hoặc null}")
    stored: dict[str, str | None] = {}
    for name, value in (set_values or {}).items():
        setting = BY_NAME.get(name)
        if setting is None:
            raise DocuError(f"Không có cài đặt {name}; xem describe_settings")
        stored[setting.key] = encode(setting, value)
    for name in reset or []:
        setting = BY_NAME.get(str(name))
        if setting is None:
            raise DocuError(f"Không có cài đặt {name}; xem describe_settings")
        stored[setting.key] = None
    for key, value in (raw or {}).items():
        if key not in PROFILE_KEYS:
            raise DocuError(f"{key} không thuộc hồ sơ; các khóa: {', '.join(sorted(PROFILE_KEYS))}")
        if value is not None and not isinstance(value, str):
            raise DocuError(f"raw.{key}: cần một chuỗi (giá trị đã lưu) hoặc null")
        stored[key] = value
    if not stored:
        raise DocuError("Không có gì để đổi: dùng set, reset hoặc raw")

    def change(settings: dict[str, str]) -> dict[str, str]:
        for key, value in stored.items():
            if value is None:
                settings.pop(key, None)
            else:
                settings[key] = value
        return settings
    return change


def list_profiles(data_root: Path) -> dict[str, Any]:
    index, found = _state(profiles_dir(data_root))
    return {"active": index["active"] or None, "profiles": [_summary(item, index["active"]) for item in found],
            "note": "Mỗi hồ sơ là bộ cài đặt riêng của một dự án/kênh; xem get_profile và describe_settings"}


def get_profile(data_root: Path, profile: Any) -> dict[str, Any]:
    folder = profiles_dir(data_root)
    found = resolve(folder, profile)
    return _view(found, _state(folder)[0]["active"])


def update_settings(data_root: Path, args: dict[str, Any]) -> dict[str, Any]:
    folder = profiles_dir(data_root)
    target = resolve(folder, args.get("profile"))
    saved = _save(folder, target["id"], _changes(args.get("set"), args.get("reset"), args.get("raw")))
    view = _view(saved, _state(folder)[0]["active"])
    return {**view, "message": f"Đã lưu hồ sơ “{saved['name']}”" + (
        "; DubFlow áp dụng trong vài giây" if view["active"] else "; áp dụng cho video gửi kèm hồ sơ này hoặc khi chuyển sang nó")}


def create_profile(data_root: Path, args: dict[str, Any]) -> dict[str, Any]:
    folder = profiles_dir(data_root)
    name = _clean_name(args.get("name"))
    note = _clean_note(args.get("note"))
    index, found = _state(folder)
    if len(found) >= MAX_PROFILES:
        raise DocuError(f"Tối đa {MAX_PROFILES} hồ sơ")
    if any(item["name"].casefold() == name.casefold() for item in found):
        raise DocuError("Đã có hồ sơ cùng tên")
    settings = dict(resolve(folder, args["copy_from"])["settings"]) if args.get("copy_from") else {}
    if args.get("set") or args.get("raw"):
        settings = _changes(args.get("set"), None, args.get("raw"))(settings)
    now = _now_ms()
    profile = {"schema_version": SCHEMA_VERSION, "id": _new_id(folder), "name": name, "note": note, "created_at": now, "updated_at": now,
               "revision": 1, "updated_by": "mcp", "settings": settings}
    _write_profile(folder, profile)
    order = index["order"] + [profile["id"]]
    active = profile["id"] if args.get("activate") or not index["active"] else index["active"]
    write_json(folder / "index.json", {"schema_version": SCHEMA_VERSION, "active": active, "order": order})
    return {**_view(profile, active), "message": f"Đã tạo hồ sơ “{name}”" + ("; DubFlow chuyển sang hồ sơ này trong vài giây"
                                                                            if active == profile["id"] else "")}


def rename_profile(data_root: Path, args: dict[str, Any]) -> dict[str, Any]:
    folder = profiles_dir(data_root)
    target = resolve(folder, args.get("profile"))
    name = _clean_name(args.get("name") or target["name"])
    index, found = _state(folder)
    if any(item["id"] != target["id"] and item["name"].casefold() == name.casefold() for item in found):
        raise DocuError("Đã có hồ sơ cùng tên")
    renamed = {**target, "name": name, "updated_at": _now_ms(), "updated_by": "mcp"}
    if args.get("note") is not None:
        renamed["note"] = _clean_note(args["note"])
    _write_profile(folder, renamed)
    return _summary(renamed, index["active"])


def update_note(data_root: Path, args: dict[str, Any]) -> dict[str, Any]:
    """Replace the note (``note``) or add to its end (``append``, as a new paragraph)."""
    folder = profiles_dir(data_root)
    has_note, has_append = args.get("note") is not None, args.get("append") is not None
    if has_note == has_append:
        raise DocuError("Cần đúng một trong hai: note (thay cả ghi chú) hoặc append (ghi thêm vào cuối)")
    target = resolve(folder, args.get("profile"))
    # The latest copy of the file, so a settings save or note the app wrote meanwhile is kept (a note is no settings
    # revision: the app does not reload for it).
    latest = read_profile(folder, target["id"]) or target
    if has_note:
        note = _clean_note(args["note"])
    else:
        addition = _clean_note(args["append"])
        if not addition:
            raise DocuError("append trống: không có gì để ghi thêm")
        current = (latest.get("note") or "").rstrip()
        note = _clean_note(f"{current}\n\n{addition}" if current else addition)
    saved = {**latest, "note": note, "updated_at": _now_ms(), "updated_by": "mcp"}
    _write_profile(folder, saved)
    index, _ = _state(folder)
    return {**_summary(saved, index["active"]), "message": f"Đã lưu ghi chú của “{saved['name']}” ({len(note)} ký tự)"}


def set_active(data_root: Path, profile: Any) -> dict[str, Any]:
    folder = profiles_dir(data_root)
    target = resolve(folder, profile)
    index, _ = _state(folder)
    write_json(folder / "index.json", {**index, "active": target["id"]})
    return {**_summary(target, target["id"]), "message": f"Đã chọn hồ sơ “{target['name']}”; DubFlow (nếu đang mở) chuyển sang "
                                                           "trong vài giây"}


def delete_profile(data_root: Path, profile: Any) -> dict[str, Any]:
    folder = profiles_dir(data_root)
    if profile is None or profile == "":
        raise DocuError("Cần profile (id hoặc tên) để xóa")
    target = resolve(folder, profile)
    index, found = _state(folder)
    if target["id"] == index["active"]:
        raise DocuError("Không xóa được hồ sơ đang dùng; set_active_profile sang hồ sơ khác trước")
    if len(found) <= 1:
        raise DocuError("Cần giữ lại ít nhất một hồ sơ")
    deleted = folder / "deleted"
    deleted.mkdir(parents=True, exist_ok=True)
    os.replace(folder / f"{target['id']}.json", deleted / f"{target['id']}-{_now_ms()}.json")
    write_json(folder / "index.json", {**index, "order": [item for item in index["order"] if item != target["id"]]})
    return {"deleted": target["id"], "name": target["name"],
            "message": f"Đã xóa hồ sơ “{target['name']}” (còn bản lưu trong profiles\\deleted)"}


# --- tools ---------------------------------------------------------------------------------------------------------------

def _tool(name: str, description: str, properties: dict[str, Any], required: list[str], *, read_only: bool = False) -> dict[str, Any]:
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties, "required": required, "additionalProperties": False},
            "annotations": {"readOnlyHint": read_only}}


PROFILE_ARG = {"type": "string", "description": "A profile's id (p-…) or name, from list_profiles; default the active profile"}
_SET = {"type": "object", "description": "{setting name: value}, names and value schemas from describe_settings; null resets a "
        "setting to the app's default", "additionalProperties": True}
_RAW = {"type": "object", "description": "Advanced: {storage_key: stored string or null}, written as is to any profile key "
        "(describe_settings lists them)", "additionalProperties": {"type": ["string", "null"]}}
_NOTE = {"type": "string", "description": "The project's working memory: as many lines as it needs (up to 1 MiB of text)"}

TOOLS = [
    _tool("list_profiles", "Settings profiles (one per project or channel): id, name, the start of its note (note_chars is "
          "the whole length), which one is active, revision. Each holds that channel's own job defaults, folders, subtitle and "
          "cover look, AI, glossaries, cloud voice and more.", {}, [], read_only=True),
    _tool("get_profile", "A profile's whole note, the project's working memory (how its videos are made: read it before "
          "working for that channel), and its settings by friendly name (using_default lists the ones at the app's default).",
          {"profile": PROFILE_ARG}, [], read_only=True),
    _tool("describe_settings", "Every profile setting: name, storage key, kind, default, description and JSON Schema of its value.",
          {}, [], read_only=True),
    _tool("update_profile_settings", "Change a profile's settings (full access): set values by name, reset names to the app's "
          "default, or write raw stored strings. Values are checked against describe_settings' schemas. The open app applies "
          "a change to the active profile within seconds; queued videos of a profile use its settings when they start.",
          {"profile": PROFILE_ARG, "set": _SET, "reset": {"type": "array", "items": {"type": "string"}, "maxItems": 64,
                                                          "description": "Setting names to put back to the app's default"},
           "raw": _RAW}, []),
    _tool("create_profile", "Create a profile for a project or channel: blank (every setting at its default), or a copy of "
          "another profile, then optionally set values (same as update_profile_settings) and make it active.",
          {"name": {"type": "string", "maxLength": MAX_NAME, "description": "1–60 characters, unique"},
           "note": _NOTE, "copy_from": {**PROFILE_ARG, "description": "A profile to copy (id or name); default none: blank"},
           "set": _SET, "raw": _RAW, "activate": {"type": "boolean", "description": "Make it the active profile (default false)"}},
          ["name"]),
    _tool("rename_profile", "Rename a profile and/or replace its note.",
          {"profile": PROFILE_ARG, "name": {"type": "string", "maxLength": MAX_NAME}, "note": _NOTE},
          ["profile"]),
    _tool("update_profile_note", "Keep a project's working memory current: replace the profile's note (note) or add a new "
          "paragraph at its end (append), e.g. a step that worked, a rule of the channel, a mistake to avoid. Give exactly one.",
          {"profile": PROFILE_ARG, "note": _NOTE, "append": {"type": "string", "description": "Text added as a new paragraph at "
                                                                             "the end of the note"}}, []),
    _tool("set_active_profile", "Switch DubFlow to a profile: the app (if open) applies it within seconds and new videos use it.",
          {"profile": PROFILE_ARG}, ["profile"]),
    _tool("delete_profile", "Delete a profile (not the active one, not the last one); a copy stays in profiles\\deleted.",
          {"profile": PROFILE_ARG}, ["profile"]),
]
NAMES = frozenset(tool["name"] for tool in TOOLS)


def call(name: str, args: dict[str, Any], *, data_root: Path) -> Any:
    if name == "list_profiles":
        return list_profiles(data_root)
    if name == "get_profile":
        return get_profile(data_root, args.get("profile"))
    if name == "describe_settings":
        return {"settings": describe(), "raw_keys": sorted(PROFILE_KEYS),
                "shared": "API keys, the machine's CPU/performance choices, the queue and caches are shared by every profile"}
    if name == "update_profile_settings":
        return update_settings(data_root, args)
    if name == "create_profile":
        return create_profile(data_root, args)
    if name == "rename_profile":
        return rename_profile(data_root, args)
    if name == "update_profile_note":
        return update_note(data_root, args)
    if name == "set_active_profile":
        return set_active(data_root, args.get("profile"))
    if name == "delete_profile":
        return delete_profile(data_root, args.get("profile"))
    raise KeyError(name)
