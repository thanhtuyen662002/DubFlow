"""Bán hàng SKU projects (ADR-0065), for MCP: the same ``product.json`` the desktop app keeps.

A project is the folder ``<base>\\DubFlow Output\\Ban hang - <name> [<sku>]`` holding ``product.json``, ``reference\\``,
``footage\\`` and the project's ``run-<id>`` folders. Every value is normalised the way ``product_project.rs`` does it
(:func:`normalize`); both are held to the shared fixtures in ``tests/product/fixtures/``. ``product.json`` never holds a
key, cookie or token. Saves are compare-and-swap on ``revision`` under the lock file both writers take, so an MCP
change and the page's autosave never overwrite each other silently.
"""
from __future__ import annotations

import hashlib
import json
import math
import ntpath
import os
from pathlib import Path
import re
import time
import unicodedata
from typing import Any, Callable

from engine.dubflow.docu.project import DocuError, write_json
from engine.dubflow.product import subtitles

PROJECT_FILE = "product.json"
LOCK_FILE = ".product.lock"
SCHEMA_VERSION = 1
MAX_FILE = 2 * 1024 * 1024
PREFIX = "Ban hang - "
OUTPUT = "DubFlow Output"

MAX_FOOTAGE = 200
MAX_REFERENCES = 10
MAX_SCRIPTS = 10
MAX_RENDERS = 200
MAX_KEYWORDS = 10
MAX_FEATURES = 8

SHOPEE_HOSTS = ("shopee.vn", "*.shopee.vn", "s.shopee.vn", "shope.ee", "shp.ee", "vn.shp.ee", "coll.shopee.vn", "affiliate.shopee.vn",
                "shopee.com.vn")
TIKTOK_HOSTS = ("*.tiktok.com", "vt.tiktok.com", "vm.tiktok.com", "shop.tiktok.com", "seller-vn.tiktok.com", "affiliate.tiktok.com",
                "affiliate-vn.tiktok.com")
SOURCE_HOSTS = ("1688.com", "*.1688.com", "taobao.com", "*.taobao.com", "tmall.com", "*.tmall.com")
MEDIA_HOSTS = ("*.susercontent.com", "cf.shopee.vn", "*.tiktokcdn.com", "*.tiktokcdn-us.com", "*.tiktokcdn-eu.com", "*.ibyteimg.com",
               "*.ttwstatic.com", "*.alicdn.com", "cloud.video.taobao.com")
FOOTAGE_PAGE_HOSTS = ("douyin.com", "*.douyin.com", "bilibili.com", "*.bilibili.com", "kuaishou.com", "*.kuaishou.com", "xinpianchang.com",
                      "*.xinpianchang.com", "youtube.com", "*.youtube.com", "youtu.be", "skypixel.com", "*.skypixel.com")

PLATFORMS = ("shopee", "tiktok_shop", "manual")
TEMPLATES = ("ban-tin", "toan-man-hinh", "chi-chu")
LEVELS = ("off", "light", "balanced", "dynamic")
CLEAN_MODES = ("off", "cover", "crop")
ORIGINS = ("local", "discover", "1688", "taobao", "queue", "shopee")
MATCH_STATES = ("UNCHECKED", "MATCH", "WARNING", "MISMATCH", "ERROR", "SKIPPED")
RENDER_STATES = ("RUNNING", "COMPLETED", "FAILED", "CANCELLED", "UNKNOWN")
CTA_POSITIONS = ("bottom", "end")
PRICE_DISPLAYS = ("always", "ending", "hidden")
IMAGE_EXTENSIONS = ("jpg", "jpeg", "png", "webp", "bmp")
CLIP_EXTENSIONS = ("mp4", "mov", "mkv", "webm", "avi", "m4v")
MUSIC_EXTENSIONS = ("mp3", "m4a", "aac", "wav", "ogg", "flac")

# Rust's ``char::is_whitespace`` (the Unicode White_Space property), so both sides trim and refuse the same characters.
_WHITE_SPACE = frozenset("\t\n\x0b\x0c\r \x85\xa0            "
                         "    　")
_U64_MAX = 2 ** 64 - 1
_HOST = re.compile(r"[A-Za-z0-9.-]+")
_RUN = re.compile(r"run-[0-9A-Fa-f]{12}")
_FOOTAGE_ID = re.compile(r"f-[0-9A-Fa-f]{8}")
_PROJECT_ID = re.compile(r"sku-[0-9A-Fa-f]{12}")
_VOICE = re.compile(r"[A-Za-z0-9._-]*")
_REFERENCE = re.compile(r"[A-Za-z0-9._-]+")
_PACKAGE = re.compile(r"post_package/[A-Za-z0-9-]*")


def _trim(text: str) -> str:
    start, end = 0, len(text)
    while start < end and text[start] in _WHITE_SPACE:
        start += 1
    while end > start and text[end - 1] in _WHITE_SPACE:
        end -= 1
    return text[start:end]


def _control(ch: str) -> bool:
    return unicodedata.category(ch) == "Cc"


def _get(value: Any, key: str) -> Any:
    return value.get(key) if isinstance(value, dict) else None


def host_allowed(host: str, patterns: tuple[str, ...]) -> bool:
    """Whether ``host`` (lower case) is allowed: ``*.x`` is any subdomain of ``x`` (not ``x``); ``x`` is exactly ``x``."""
    for pattern in patterns:
        if pattern.startswith("*."):
            base = pattern[2:]
            if len(host) > len(base) + 1 and host.endswith("." + base):
                return True
        elif host == pattern:
            return True
    return False


def allowed_url(value: Any, patterns: tuple[str, ...]) -> str | None:
    """An https link on ``patterns`` read on the text (``product_project.rs::allowed_url``); ``""`` stays empty."""
    text = _trim(value if isinstance(value, str) else "")
    if not text:
        return ""
    if len(text.encode("utf-8")) > 2048 or any(ch in _WHITE_SPACE or _control(ch) or ch == "\\" for ch in text):
        return None
    if text[:8].lower() != "https://":
        return None
    host = re.split(r"[/?#]", text[8:], maxsplit=1)[0]
    if not host or not _HOST.fullmatch(host):
        return None
    return text if host_allowed(host.lower(), patterns) else None


def clean_text(value: Any, limit: int, lines: bool = False) -> str:
    text = value if isinstance(value, str) else ""
    text = text.replace("\r\n", "\n")
    kept = "".join(ch for ch in text if not _control(ch) or (lines and ch in "\n\t"))
    return _trim(_trim(kept)[:limit])


def _choice(value: Any, allowed: tuple[str, ...], fallback: str) -> str:
    return value if isinstance(value, str) and value in allowed else fallback


def _round3(number: float) -> float:
    scaled = number * 1000.0
    return math.copysign(math.floor(abs(scaled) + 0.5), scaled) / 1000.0  # Rust f64::round: half away from zero


def _number(value: Any, low: float, high: float, fallback: float) -> float:
    try:
        number = float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else fallback
    except OverflowError:  # an integer past f64: serde_json never reads one
        number = fallback
    if not math.isfinite(number):
        number = fallback
    return float(_round3(min(max(number, low), high)))


def _count(value: Any, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > _U64_MAX:
        return 0
    return min(value, high)


def _bool(value: Any, fallback: bool) -> bool:
    return value if isinstance(value, bool) else fallback


def _extension(text: str) -> str | None:
    name = re.split(r"[\\/]", text.rstrip("\\/"))[-1]
    if name in ("", ".", ".."):
        return None
    stem, dot, extension = name.rpartition(".")
    return extension if dot and stem else None


def _has_extension(text: str, extensions: tuple[str, ...]) -> bool:
    extension = _extension(text)
    return extension is not None and extension.lower() in extensions


def plain_path(text: str) -> bool:
    """A Windows absolute path of plain names (``product.rs::plain_path``): a drive or share and a root, no ``.``/``..``."""
    drive, rest = ntpath.splitdrive(text)
    letter = len(drive) == 2 and drive[0].isascii() and drive[0].isalpha() and drive[1] == ":"
    share = drive[:2] == "\\\\" and len(drive) > 2
    if not (letter or share) or rest[:1] not in ("\\", "/"):
        return False
    return not any(part in (".", "..") for part in re.split(r"[\\/]", text))


def _file_path(value: Any, extensions: tuple[str, ...]) -> str | None:
    if not isinstance(value, str):
        return None
    text = _trim(value)
    if not text or len(text) > 1024 or any(_control(ch) for ch in text) or not plain_path(text):
        return None
    return text if _has_extension(text, extensions) else None


def _hex(value: Any, length: int) -> str | None:
    if isinstance(value, str) and len(value) == length and all(ch in "0123456789abcdefABCDEF" for ch in value):
        return value.lower()
    return None


def _colour(value: Any, fallback: str) -> str:
    if isinstance(value, str) and len(value) == 7 and value[0] == "#" and all(ch in "0123456789abcdefABCDEF" for ch in value[1:]):
        return value.upper()
    return fallback


def _link(value: Any, patterns: tuple[str, ...], what: str) -> str:
    found = allowed_url(value, patterns)
    if found is None:
        raise DocuError(f"{what} phải là link https của Shopee hoặc TikTok Shop (hoặc 1688/Taobao cho link nguồn)")
    return found


def _fnv(text: str) -> int:
    value = 0x811C9DC5
    for byte in text.encode("utf-8"):
        value = ((value ^ byte) * 0x01000193) & 0xFFFFFFFF
    return value


def _footage_item(value: Any, index: int) -> dict[str, Any] | None:
    path = _file_path(_get(value, "path"), IMAGE_EXTENSIONS + CLIP_EXTENSIONS)
    if path is None:
        return None
    kind = "photo" if _has_extension(path, IMAGE_EXTENSIONS) else "clip"
    given = _get(value, "id")
    item_id = given if isinstance(given, str) and _FOOTAGE_ID.fullmatch(given) else f"f-{_fnv(path):08x}"
    page = allowed_url(_get(value, "page_url"), SHOPEE_HOSTS + TIKTOK_HOSTS + SOURCE_HOSTS + FOOTAGE_PAGE_HOSTS) or ""
    check = _get(value, "match")
    sfx = _get(value, "sfx")
    sfx = None if isinstance(sfx, bool) or not isinstance(sfx, (int, float)) or not math.isfinite(float(sfx)) \
        else float(_round3(min(max(float(sfx), 0.0), 0.3)))
    return {
        "id": item_id, "path": path, "kind": kind, "origin": _choice(_get(value, "origin"), ORIGINS, "local"), "page_url": page,
        "use": _bool(_get(value, "use"), True), "order": index, "sfx": sfx,
        # "Làm sạch hình" (#1110): a photo is covered only when the user chose it
        "clean": _bool(_get(value, "clean"), False),
        "match": {
            "status": _choice(_get(check, "status"), MATCH_STATES, "UNCHECKED"), "reason_vi": clean_text(_get(check, "reason_vi"), 300),
            "confidence": _count(_get(check, "confidence"), 1000), "override": _bool(_get(check, "override"), False),
            "checked_at": _count(_get(check, "checked_at"), _U64_MAX), "cache_key": _hex(_get(check, "cache_key"), 64) or "",
        },
    }


def _reference(value: Any) -> dict[str, Any] | None:
    file = _get(value, "file")
    if not isinstance(file, str) or not file.startswith("reference/"):
        return None
    name = file[len("reference/"):]
    if not (name and len(name) <= 80 and _REFERENCE.fullmatch(name) and not name.startswith(".") and _has_extension(name, IMAGE_EXTENSIONS)):
        return None
    return {"file": file, "sha256": _hex(_get(value, "sha256"), 64) or "", "from_url": allowed_url(_get(value, "from_url"), MEDIA_HOSTS) or "",
            "w": _count(_get(value, "w"), 20_000), "h": _count(_get(value, "h"), 20_000)}


def _render(value: Any) -> dict[str, Any] | None:
    run = _get(value, "run")
    if not isinstance(run, str) or not _RUN.fullmatch(run):
        return None
    package = _get(value, "post_package")
    package = package if isinstance(package, str) and (not package or (len(package) <= 40 and _PACKAGE.fullmatch(package))) else ""
    return {"run": run, "created_at": _count(_get(value, "created_at"), _U64_MAX), "variants": _count(_get(value, "variants"), 5),
            "state": _choice(_get(value, "state"), RENDER_STATES, "UNKNOWN"), "post_package": package}


def _list(value: Any, limit: int, mapper: Callable[[Any], Any]) -> list[Any]:
    if not isinstance(value, list):
        return []
    found = [item for item in (mapper(entry) for entry in value) if item is not None]
    return found[:limit]


def _text_item(limit: int) -> Callable[[Any], str | None]:
    def mapper(item: Any) -> str | None:
        return clean_text(item, limit) or None
    return mapper


def normalize(value: Any) -> dict[str, Any]:
    """The project as stored (``product_project.rs::normalize``): every field present and checked; raises only for a link
    off the allowlist."""
    value = value if isinstance(value, dict) else {}
    audio, look, cta = _get(value, "audio_options"), _get(value, "look_options"), _get(value, "cta_options")
    level = "dynamic" if value.get("mastering_level") == "strong" else _choice(value.get("mastering_level"), LEVELS, "off")
    seen: set[str] = set()
    unique = []
    for item in value.get("footage_items") if isinstance(value.get("footage_items"), list) else []:
        path = _get(item, "path")
        if isinstance(path, str) and _trim(path).lower() not in seen:
            seen.add(_trim(path).lower())
            unique.append(item)
    footage = [entry for entry in (_footage_item(item, index) for index, item in enumerate(unique[:MAX_FOOTAGE])) if entry is not None]
    for index, entry in enumerate(footage):
        entry["order"] = index
    given_id = value.get("id")
    voice = value.get("voice_id")
    focus = _get(value, "background_focus")
    return {
        "schema_version": SCHEMA_VERSION,
        "id": given_id if isinstance(given_id, str) and _PROJECT_ID.fullmatch(given_id) else "",
        "revision": _count(value.get("revision"), _U64_MAX),
        "created_at": _count(value.get("created_at"), _U64_MAX),
        "updated_at": _count(value.get("updated_at"), _U64_MAX),
        "updated_by": _choice(value.get("updated_by"), ("app", "mcp"), "app"),
        "sku_id": clean_text(value.get("sku_id"), 64),
        "source_platform": _choice(value.get("source_platform"), PLATFORMS, "manual"),
        "product_url": _link(value.get("product_url"), SHOPEE_HOSTS + TIKTOK_HOSTS + SOURCE_HOSTS, "Link sản phẩm"),
        "affiliate_link": _link(value.get("affiliate_link"), SHOPEE_HOSTS + TIKTOK_HOSTS, "Link affiliate"),
        "shop_name": clean_text(value.get("shop_name"), 120),
        "commission_rate": clean_text(value.get("commission_rate"), 20),
        "price": clean_text(value.get("price"), 60),
        "name": clean_text(value.get("name"), 120),
        "features": _list(value.get("features"), MAX_FEATURES, _text_item(200)),
        "target_audience": clean_text(value.get("target_audience"), 200),
        "extra_notes": clean_text(value.get("extra_notes"), 500, True),
        "source_text": clean_text(value.get("source_text"), 12_000, True),
        "reference_images": _list(value.get("reference_images"), MAX_REFERENCES, _reference),
        "source_keywords_zh": _list(value.get("source_keywords_zh"), MAX_KEYWORDS, _text_item(100)),
        "footage_items": footage,
        "scripts": _list(value.get("scripts"), MAX_SCRIPTS,
                         lambda item: {"text": clean_text(_get(item, "text"), 3000, True), "use": _bool(_get(item, "use"), True)}),
        "voice_id": voice if isinstance(voice, str) and len(voice) <= 96 and _VOICE.fullmatch(voice) else "",
        "speed": _number(value.get("speed"), 1.0, 1.3, 1.0),
        "template": _choice(value.get("template"), TEMPLATES, "ban-tin"),
        "background": _hex(value.get("background"), 64),
        "background_focus": {"x": _number(_get(focus, "x"), 0.0, 1.0, 0.5), "y": _number(_get(focus, "y"), 0.0, 1.0, 0.5)},
        "music": _file_path(value.get("music"), MUSIC_EXTENSIONS),
        "music_volume": _number(value.get("music_volume"), 0.0, 1.0, 0.15),
        "mastering_level": level,
        "clean_footage_mode": _choice(value.get("clean_footage_mode"), CLEAN_MODES, "off"),
        "audio_options": {"auto_ducking": _bool(_get(audio, "auto_ducking"), False),
                          "clip_sfx_volume": _number(_get(audio, "clip_sfx_volume"), 0.0, 0.3, 0.0)},
        # price_display and safe_area (#1168): absent in a project from before, which keeps its render (always, off)
        "look_options": {"panel_color": _colour(_get(look, "panel_color"), "#0E7A3B"), "accent_color": _colour(_get(look, "accent_color"), "#FFD400"),
                         "price_display": _choice(_get(look, "price_display"), PRICE_DISPLAYS, "always"),
                         "safe_area": _bool(_get(look, "safe_area"), False)},
        "cta_options": {"enabled": _bool(_get(cta, "enabled"), False), "text": clean_text(_get(cta, "text"), 80),
                        "position": _choice(_get(cta, "position"), CTA_POSITIONS, "bottom")},
        "subtitle_options": subtitles.normalize(_get(value, "subtitle_options")),
        "renders": _list(value.get("renders"), MAX_RENDERS, _render),
    }


# --- on disk ---------------------------------------------------------------------------------------------------------

def _redirects(path: Path) -> bool:
    from engine.dubflow.docu.mcp_tools import redirects
    try:
        return redirects(path.lstat())
    except OSError:
        return True


def _plain_dir(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    from engine.dubflow.docu.mcp_tools import redirects
    import stat
    return stat.S_ISDIR(info.st_mode) and not redirects(info)


def project_dir(value: Any, roots: list[Path]) -> Path:
    """A project folder ``<root>\\Ban hang - …`` directly in one of ``roots`` (canonical DubFlow Output folders), with
    the output folder and the project plain folders (never a symlink or junction)."""
    bad = DocuError("Thư mục dự án sản phẩm không hợp lệ (cần …\\DubFlow Output\\Ban hang - …)")
    if not isinstance(value, str) or not value.strip():
        raise bad
    text = value.strip()
    path = Path(text)
    if not path.is_absolute() or any(part in (".", "..") for part in re.split(r"[\\/]", text)) or not path.name.startswith(PREFIX):
        raise bad
    if path.parent.name != OUTPUT or not _plain_dir(path.parent) or not _plain_dir(path):
        raise bad
    real = path.resolve()
    if real.parent not in roots:
        raise DocuError("Dự án sản phẩm này không nằm trong thư mục kết quả DubFlow đang dùng; truyền root của nó cho list_product_projects")
    return real


def read_project(folder: Path) -> dict[str, Any]:
    path = folder / PROJECT_FILE
    try:
        info = path.lstat()
    except OSError:
        raise DocuError("Thư mục này chưa có dự án sản phẩm (product.json)") from None
    import stat
    if not stat.S_ISREG(info.st_mode) or _redirects(path) or info.st_size > MAX_FILE:
        raise DocuError("product.json không hợp lệ")
    try:
        value = json.loads(path.read_bytes())
    except (OSError, ValueError):
        raise DocuError("product.json bị hỏng") from None
    version = value.get("schema_version") if isinstance(value, dict) else None
    if type(version) is not int or version != SCHEMA_VERSION:
        raise DocuError("product.json của phiên bản khác; hãy cập nhật DubFlow")
    return normalize(value)


def _write(folder: Path, project: dict[str, Any]) -> None:
    if len(json.dumps(project, ensure_ascii=False).encode("utf-8")) > MAX_FILE:
        raise DocuError("Dự án quá lớn để lưu")
    write_json(folder / PROJECT_FILE, project)


class _Lock:
    """The lock file ``product_project.rs::locked`` takes: one writer at a time; a lock older than 10 s is removed."""

    def __init__(self, folder: Path) -> None:
        self.path = folder / LOCK_FILE

    def __enter__(self) -> "_Lock":
        for _ in range(250):
            try:
                os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return self
            except FileExistsError:
                try:
                    stale = time.time() - self.path.stat().st_mtime > 10
                except OSError:
                    stale = False
                if stale:
                    try:
                        self.path.unlink()
                    except OSError:
                        pass
                else:
                    time.sleep(0.02)
        raise DocuError("Dự án đang được lưu ở nơi khác; thử lại sau giây lát")

    def __exit__(self, *_: Any) -> None:
        try:
            self.path.unlink()
        except OSError:
            pass


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _bookless(project: dict[str, Any]) -> dict[str, Any]:
    return {key: item for key, item in project.items() if key not in ("id", "revision", "created_at", "updated_at", "updated_by")}


def folder_title(name: str) -> str:
    """``product.rs::folder_title``: a name Windows accepts, at most 40 characters."""
    cleaned = "".join(" " if _control(ch) or ch in '<>:"/\\|?*' else ch for ch in name)
    title = " ".join(cleaned.split())[:40].rstrip(" .")
    return title or "san pham"


def folder_name(project: dict[str, Any]) -> str:
    sku = "".join(ch for ch in project.get("sku_id") or "" if ch.isascii() and ch.isalnum())[:12]
    tag = sku or str(project.get("id") or "").removeprefix("sku-")[:8]
    return f"{PREFIX}{folder_title(str(project.get('name') or ''))} [{tag}]"


def new_id(seed: str) -> str:
    return "sku-" + hashlib.sha256(f"{seed}:{_now_ms()}:{os.getpid()}".encode("utf-8")).hexdigest()[:12]


def create_in(base: Path, value: Any, by: str = "mcp") -> tuple[Path, dict[str, Any]]:
    """A new project in ``<base>\\DubFlow Output``; from a client (``by="mcp"``) only the :data:`EDITABLE` fields count."""
    if by == "mcp":
        value = value if isinstance(value, dict) else {}
        unknown = sorted(set(value) - set(EDITABLE))
        if unknown:
            raise DocuError("Không đặt được trường: " + ", ".join(unknown) + ". Các trường đặt được: " + ", ".join(EDITABLE))
        value = {**value, "footage_items": client_footage(value.get("footage_items"), [])}
    # a new project starts with the 9:16 safe area and the caption backdrop (#1168), as the page's new projects do
    value = value if isinstance(value, dict) else {}
    look, captions = _get(value, "look_options"), _get(value, "subtitle_options")
    value = {**value, "look_options": {"safe_area": True, **(look if isinstance(look, dict) else {})},
             "subtitle_options": {"backdrop": True, **(captions if isinstance(captions, dict) else {})}}
    project = normalize(value)
    project["renders"] = []
    now = _now_ms()
    project.update({"id": new_id(project["name"]), "revision": 1, "created_at": now, "updated_at": now, "updated_by": by})
    output = base / OUTPUT
    output.mkdir(parents=True, exist_ok=True)
    if not _plain_dir(output):
        raise DocuError("Thư mục DubFlow Output là liên kết (junction/symlink); hãy chọn một thư mục thường")
    name = folder_name(project)
    for number in range(1, 1000):
        folder = output / (name if number == 1 else f"{name} ({number})")
        try:
            folder.mkdir()
            break
        except FileExistsError:
            continue
    else:
        raise DocuError("Đã có quá nhiều dự án cùng tên")
    (folder / "reference").mkdir(exist_ok=True)
    (folder / "footage").mkdir(exist_ok=True)
    _write(folder, project)
    return folder, project


def _commit(folder: Path, current: dict[str, Any], project: dict[str, Any], by: str) -> dict[str, Any]:
    revision = current["revision"]
    if _bookless(project) == _bookless(current):
        return {"saved": True, "revision": revision}
    project.update({"id": current["id"], "created_at": current["created_at"], "revision": revision + 1, "updated_at": _now_ms(),
                    "updated_by": by})
    _write(folder, project)
    return {"saved": True, "revision": revision + 1}


UNCHECKED = {"status": "UNCHECKED", "reason_vi": "", "confidence": 0, "override": False, "checked_at": 0, "cache_key": ""}


def keep_host_fields(project: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """``product_project.rs::keep_host_fields``: what only the app's own steps write is taken from the stored project:
    the render history, the reference photos and each file's match check (by path; a new file is UNCHECKED)."""
    project["renders"] = current["renders"]
    project["reference_images"] = current["reference_images"]
    known = {_trim(item["path"]).lower(): item["match"] for item in current["footage_items"]}
    for item in project["footage_items"]:
        item["match"] = dict(known.get(_trim(item["path"]).lower(), UNCHECKED))
    return project


def save_in(folder: Path, value: Any, base_revision: int, by: str = "mcp") -> dict[str, Any]:
    """Saves when the project is still at ``base_revision``; else ``{"saved": False, "project": <as it is now>}``. The
    render history, reference photos and match checks are the app's own and are never taken from ``value``."""
    with _Lock(folder):
        current = read_project(folder)
        if current["revision"] != base_revision:
            return {"saved": False, "project": current}
        return _commit(folder, current, keep_host_fields(normalize(value), current), by)


def record_render(folder: Path, run: str, variants: int, state: str, by: str = "app") -> dict[str, Any]:
    """``product_project.rs::record_render``: adds or updates one render in the history (the newest
    :data:`MAX_RENDERS` are kept); its post package is kept."""
    with _Lock(folder):
        current = read_project(folder)
        project = json.loads(json.dumps(current))
        known = next((render for render in project["renders"] if render["run"] == run), None)
        if known is not None:
            known.update({"state": state, "variants": variants})
        else:
            project["renders"].append({"run": run, "created_at": _now_ms(), "variants": variants, "state": state, "post_package": ""})
            project["renders"] = project["renders"][-MAX_RENDERS:]
        return _commit(folder, current, normalize(project), by)


def blocked(project: dict[str, Any], visuals: list[str]) -> list[dict[str, str]]:
    """``product_match.rs::blocked``: with reference photos, the outside footage among ``visuals`` that is neither MATCH
    nor WARNING and not confirmed by the user (``{id, name}``)."""
    from .match import EXTERNAL_ORIGINS
    if not project["reference_images"]:
        return []
    wanted = {_trim(path).lower() for path in visuals}
    return [{"id": item["id"], "name": ntpath.basename(item["path"])} for item in project["footage_items"]
            if _trim(item["path"]).lower() in wanted and item["origin"] in EXTERNAL_ORIGINS
            and not item["match"]["override"] and item["match"]["status"] not in ("MATCH", "WARNING")]


def record_package(folder: Path, run: str, package: str, by: str = "app") -> dict[str, Any]:
    """A run's post package (``post.py``, #1114) in the render history. A run not in it yet is added as COMPLETED (the
    host's ``record_render`` then sets its state and keeps the package)."""
    with _Lock(folder):
        current = read_project(folder)
        project = json.loads(json.dumps(current))
        known = next((render for render in project["renders"] if render["run"] == run), None)
        if known is not None:
            known["post_package"] = package
        else:
            project["renders"].append({"run": run, "created_at": _now_ms(), "variants": 0, "state": "COMPLETED", "post_package": package})
            project["renders"] = project["renders"][-MAX_RENDERS:]
        return _commit(folder, current, normalize(project), by)


def record_matches(folder: Path, results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The match gate's results (``match.py``), by file path: each file's check is replaced, the user's override kept; a
    MISMATCH the user has not confirmed is unticked from the video. Files no longer in the project are skipped."""
    found = {_trim(path).lower(): result for path, result in results.items()}
    with _Lock(folder):
        current = read_project(folder)
        project = json.loads(json.dumps(current))
        for item in project["footage_items"]:
            result = found.get(_trim(item["path"]).lower())
            if result is None:
                continue
            override = item["match"]["override"]
            item["match"] = {**UNCHECKED, **{key: result[key] for key in UNCHECKED if key in result}, "override": override}
            if item["match"]["status"] == "MISMATCH" and not override:
                item["use"] = False
        project = normalize(project)
        project["renders"] = current["renders"]
        return _commit(folder, current, project, "app")


def update_in(folder: Path, changes: Any, base_revision: Any, by: str = "mcp") -> dict[str, Any]:
    """``changes`` (top-level fields of :data:`EDITABLE`) applied over the project at ``base_revision``; an option group
    (``background_focus``, ``subtitle_options``, ``look_options``) merges by key. A client's footage keeps the checks the app made for the same file."""
    if not isinstance(changes, dict) or not changes:
        raise DocuError("changes phải là một object các trường cần đổi")
    unknown = sorted(set(changes) - set(EDITABLE))
    if unknown:
        raise DocuError("Không đổi được trường: " + ", ".join(unknown) + ". Các trường đổi được: " + ", ".join(EDITABLE))
    if isinstance(base_revision, bool) or not isinstance(base_revision, int) or base_revision < 1:
        raise DocuError("base_revision phải là revision đọc từ get_product_project")
    with _Lock(folder):
        current = read_project(folder)
        if current["revision"] != base_revision:
            return {"saved": False, "project": current,
                    "note": "Dự án vừa được thay đổi (trong app hoặc bởi client khác). Đọc lại revision rồi gửi lại thay đổi."}
        merged = dict(current)
        for key, item in changes.items():
            if key in ("background_focus", "subtitle_options", "look_options") and isinstance(item, dict):
                merged[key] = {**current[key], **item}
            elif key == "footage_items":
                merged[key] = client_footage(item, current["footage_items"])
            else:
                merged[key] = item
        project = normalize(merged)
        project["renders"] = current["renders"]
        return _commit(folder, current, project, by)


# What an MCP client may set. The rest (reference photos, match checks, clean/audio/look/CTA options, renders) is set by
# the app's own steps; each later Product-First change adds its field here when the render uses it.
EDITABLE = ("sku_id", "source_platform", "product_url", "affiliate_link", "shop_name", "commission_rate", "price", "name", "features",
            "target_audience", "extra_notes", "source_text", "source_keywords_zh", "footage_items", "scripts", "voice_id", "speed",
            "template", "background", "background_focus", "music", "music_volume", "mastering_level", "subtitle_options", "look_options")
CLIENT_FOOTAGE_FIELDS = ("path", "origin", "page_url", "use")


def client_footage(items: Any, current: list[dict[str, Any]]) -> list[Any]:
    """A client's footage list: only :data:`CLIENT_FOOTAGE_FIELDS` from the client; the id, clip sound and match check of
    a file the project already has are kept (a client never marks a clip as matching, nor overrides a mismatch)."""
    known = {_trim(item["path"]).lower(): item for item in current}
    found = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        kept = {key: item[key] for key in CLIENT_FOOTAGE_FIELDS if key in item}
        path = item.get("path")
        previous = known.get(_trim(path).lower()) if isinstance(path, str) else None
        if previous is not None:
            kept = {"id": previous["id"], "sfx": previous["sfx"], "clean": previous["clean"], "match": previous["match"], **kept}
        found.append(kept)
    return found


def summary(folder: Path, project: dict[str, Any]) -> dict[str, Any]:
    return {"project_dir": str(folder), "id": project["id"], "name": project["name"], "sku_id": project["sku_id"],
            "source_platform": project["source_platform"], "revision": project["revision"], "updated_at": project["updated_at"],
            "footage": len(project["footage_items"]), "references": len(project["reference_images"]), "renders": len(project["renders"])}


def list_projects(roots: list[Path]) -> list[dict[str, Any]]:
    """Projects directly in the given DubFlow Output folders, the last changed first."""
    found = []
    for root in roots:
        try:
            entries = sorted(root.iterdir())[:2000]
        except OSError:
            continue
        for folder in entries:
            if not folder.name.startswith(PREFIX) or not _plain_dir(folder) or not (folder / PROJECT_FILE).is_file():
                continue
            try:
                found.append(summary(folder, read_project(folder)))
            except DocuError:
                continue
    return sorted(found, key=lambda item: -item["updated_at"])[:200]


__all__ = ["EDITABLE", "PROJECT_FILE", "allowed_url", "create_in", "host_allowed", "list_projects", "normalize", "project_dir",
           "read_project", "save_in", "summary", "update_in"]
