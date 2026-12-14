"""Licensed archive pictures and films for documentaries (ADR-0071): Wikimedia Commons and the Internet Archive.

Only the archives' official public APIs are used, with no key and a DubFlow User-Agent that gives its contact link:

- Wikimedia Commons: the MediaWiki Action API (``action=query``, ``generator=search``, ``prop=imageinfo`` with the
  file's ``extmetadata``: its licence, author, credit and description);
- Internet Archive: ``advancedsearch.php`` to search and ``/metadata/<id>`` for an item's files and licence; files
  come from ``/download/<id>/<file>``.

Only reusable licences are offered or downloaded: public domain, CC0, CC BY and CC BY-SA (any version, ported ones
included). NC, ND, GFDL-only and unknown licences never are. What is downloaded keeps its attribution (title, author,
licence and source: TASL) in ``info.json``, which ``create_project`` / ``add_sources`` turn into the source's credit.
"""
from __future__ import annotations

import contextlib
from dataclasses import dataclass
import html
import json
from pathlib import Path
import re
import stat
import time
from typing import Any, Callable
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .project import IMAGE_SUFFIXES, DocuError, replace, write_json

SOURCES = ("commons", "archive")
MEDIA = ("image", "video")
PLATFORMS = {"commons": "Wikimedia Commons", "archive": "Internet Archive"}
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
ARCHIVE_SEARCH = "https://archive.org/advancedsearch.php"
ARCHIVE_METADATA = "https://archive.org/metadata/"
ARCHIVE_DOWNLOAD = "https://archive.org/download/"
# Exact hosts for Commons; the Internet Archive serves files from its own numbered servers (ia800….us.archive.org).
COMMONS_HOSTS = ("commons.wikimedia.org", "upload.wikimedia.org")
ARCHIVE_HOSTS = ("archive.org",)
# The Wikimedia User-Agent policy's form, with the contact link it asks for (#1307): since 2026 a client without one is
# "unidentified", held to 10 requests a minute per IP address, used up by others behind a shared (CGNAT) address.
USER_AGENT = ("DubFlow/1.2 (https://github.com/thanhtuyen662002/DubFlow; desktop documentary editor using the Wikimedia "
              "Commons and Internet Archive APIs)")
DEFAULT_LIMIT, MAX_LIMIT = 20, 50
# Narrower pictures are left out unless asked for; the Bundesarchiv's Commons scans are about 800 px wide.
DEFAULT_MIN_WIDTH = 640
MAX_FILES_LOOKUPS = 10
MAX_IMAGE_BYTES = 100 * 1024 * 1024
MAX_VIDEO_BYTES = 4 * 1024 * 1024 * 1024
API_BYTES = 8 * 1024 * 1024
TIMEOUT = 30
RETRY_WAIT, RETRY_WAIT_MAX = 5, 30
TEXT_CHARS = 400
VIDEO_SUFFIXES = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpg", ".mpeg", ".ogv")
LICENCE_KINDS = ("pd", "cc0", "by", "by-sa")
_CC = re.compile(r"cc-(by|by-sa)-(\d(?:\.\d)?)(?:-([a-z]{2,3}))?")
_CC_SHORT = re.compile(r"cc (by|by-sa) (\d(?:\.\d)?)(?: ([a-z]{2,3}))?", re.I)
_CC_URL = re.compile(r"https?://creativecommons\.org/licenses/(by|by-sa)/(\d(?:\.\d)?)(?:/([a-z]{2,3}))?/?", re.I)
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


class ArchiveError(DocuError):
    """An archive answer or file DubFlow will not use; the message is shown to the user."""


# ------------------------------------------------------------------------------------------------------------ licences
def _licence(kind: str, name: str, url: str) -> dict[str, Any]:
    return {"kind": kind, "name": name, "url": url, "attribution": kind in ("by", "by-sa")}


def _cc(kind: str, version: str, port: str | None) -> dict[str, Any]:
    version = version if "." in version else f"{version}.0"
    name = f"CC {kind.upper()} {version}" + (f" {port.upper()}" if port else "")
    url = f"https://creativecommons.org/licenses/{kind}/{version}/" + (f"{port.lower()}/" if port else "")
    return _licence(kind, name, url)


def commons_licence(meta: dict[str, Any]) -> dict[str, Any] | None:
    """The reusable licence of a Commons file from its ``extmetadata``, or None (NC, ND, GFDL-only, unknown)."""
    code = _value(meta, "License").casefold()
    short = _value(meta, "LicenseShortName")
    found = _CC.fullmatch(code)
    if found:
        return _cc(found[1], found[2], found[3])
    found = _CC_SHORT.fullmatch(short.strip())
    if found:
        return _cc(found[1].casefold(), found[2], found[3])
    if code in ("cc0", "cc-zero") or short.strip().casefold() in ("cc0", "cc0 1.0", "cc-zero"):
        return _licence("cc0", "CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/")
    if code == "pd" or code.startswith("pd-") or short.strip().casefold() == "public domain":
        return _licence("pd", "Public domain", _value(meta, "LicenseUrl") or "https://commons.wikimedia.org/wiki/Commons:Public_domain")
    return None


def archive_licence(url: Any) -> dict[str, Any] | None:
    """The reusable licence an Internet Archive item's ``licenseurl`` names, or None."""
    text = str(url or "").strip()
    found = _CC_URL.fullmatch(text)
    if found:
        return _cc(found[1].casefold(), found[2], found[3])
    lowered = text.casefold()
    if not lowered.startswith(("http://creativecommons.org/", "https://creativecommons.org/")):
        return None
    if "/publicdomain/zero/" in lowered:
        return _licence("cc0", "CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/")
    if "/publicdomain/mark/" in lowered or lowered.rstrip("/").endswith("/licenses/publicdomain"):
        return _licence("pd", "Public domain", text.replace("http://", "https://", 1))
    return None


# ---------------------------------------------------------------------------------------------------------------- text
def _plain(value: Any, limit: int = TEXT_CHARS) -> str:
    """Text from the archives' HTML fields: tags dropped, entities read, spaces joined, cut on a word."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", str(value or "")))
    text = " ".join(text.replace("‎", "").replace("‏", "").split())
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0] + "…"
    return text


def _value(meta: dict[str, Any], key: str) -> str:
    item = meta.get(key) if isinstance(meta, dict) else None
    value = item.get("value") if isinstance(item, dict) else item
    return value if isinstance(value, str) else ""


def _first(value: Any) -> str:
    """One text from an Internet Archive field that may be a list."""
    if isinstance(value, list):
        value = next((item for item in value if isinstance(item, str) and item.strip()), "")
    return value if isinstance(value, str) else ""


# ------------------------------------------------------------------------------------------------------------- network
def allowed(url: str, hosts: tuple[str, ...]) -> bool:
    """Whether ``url`` is https on one of ``hosts`` (an Internet Archive host also on its subdomains), without a user
    name or another port."""
    parts = urlsplit(url)
    host = (parts.hostname or "").casefold()
    if parts.scheme != "https" or parts.username or parts.password or parts.port not in (None, 443) or not host:
        return False
    return any(host == name or (name == "archive.org" and host.endswith(".archive.org")) for name in hosts)


class _Redirects(HTTPRedirectHandler):
    """Follows a redirect only to an allowed host, hop by hop."""

    def __init__(self, hosts: tuple[str, ...]) -> None:
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001 - urllib's signature
        if not allowed(newurl, self.hosts):
            raise ArchiveError(f"Kho lưu trữ chuyển hướng tới nơi không được phép: {urlsplit(newurl).hostname}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def retry_wait(value: Any) -> float:
    """Seconds to wait before the one more try a busy archive gets: its ``Retry-After`` in seconds (Wikimedia has sent
    ``11.000``), at most ``RETRY_WAIT_MAX``; ``RETRY_WAIT`` when it gives none (or a date)."""
    try:
        seconds = float(str(value).strip())
    except (TypeError, ValueError):
        return RETRY_WAIT
    return min(float(RETRY_WAIT_MAX), seconds) if seconds == seconds and seconds >= 0 else RETRY_WAIT


@dataclass
class Http:
    """The archives' HTTPS, read in bounded pieces; tests replace it."""
    timeout: float = TIMEOUT

    sleep: Callable[[float], None] = time.sleep

    def _open(self, url: str, hosts: tuple[str, ...]) -> Any:
        if not allowed(url, hosts):
            raise ArchiveError("Chỉ tải từ máy chủ chính thức của Wikimedia Commons hoặc Internet Archive qua https")
        opener = build_opener(_Redirects(hosts))
        request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        try:
            return opener.open(request, timeout=self.timeout)
        except HTTPError as error:
            if error.code not in (429, 503):
                raise ArchiveError(f"Kho lưu trữ trả lời HTTP {error.code}") from error
            # Busy (Wikimedia limits requests per client): one more try after the wait it asks for, at most 30 s.
            self.sleep(retry_wait(error.headers.get("Retry-After") if error.headers else None))
        try:
            return opener.open(request, timeout=self.timeout)
        except HTTPError as error:
            raise ArchiveError(f"Kho lưu trữ đang bận (HTTP {error.code}); thử lại sau ít phút") from error

    def json(self, url: str, hosts: tuple[str, ...]) -> Any:
        try:
            with self._open(url, hosts) as response:
                data = response.read(API_BYTES + 1)
        except ArchiveError:
            raise
        except OSError as error:
            raise ArchiveError(f"Không kết nối được kho lưu trữ ({type(error).__name__})") from error
        if len(data) > API_BYTES:
            raise ArchiveError("Câu trả lời của kho lưu trữ quá lớn")
        try:
            return json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as error:
            raise ArchiveError("Kho lưu trữ trả về dữ liệu không đọc được") from error

    def save(self, url: str, hosts: tuple[str, ...], target: Path, limit: int,
             cancelled: Callable[[], bool] = lambda: False) -> int:
        size = 0
        try:
            with self._open(url, hosts) as response, open(target, "xb") as handle:
                length = response.headers.get("Content-Length")
                if length and length.isdigit() and int(length) > limit:
                    raise ArchiveError(f"File quá lớn ({int(length) // (1024 * 1024)} MB; tối đa {limit // (1024 * 1024)} MB)")
                while True:
                    if cancelled():
                        raise ArchiveError("Đã hủy tải")
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > limit:
                        raise ArchiveError(f"File vượt quá {limit // (1024 * 1024)} MB")
                    handle.write(chunk)
        except ArchiveError:
            raise
        except OSError as error:
            raise ArchiveError(f"Tải file từ kho lưu trữ không thành công ({type(error).__name__})") from error
        return size


# -------------------------------------------------------------------------------------------------------------- search
_COMMONS_META = ("License|LicenseShortName|LicenseUrl|Artist|Credit|AttributionRequired|ImageDescription|DateTimeOriginal|"
                 "ObjectName|Restrictions")


def _commons_url(params: dict[str, Any]) -> str:
    base = {"action": "query", "format": "json", "formatversion": "2", "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata", "iiurlwidth": "480", "iiextmetadatafilter": _COMMONS_META,
            "iiextmetadatalanguage": "en"}
    return COMMONS_API + "?" + urlencode({**base, **params})


def _commons_item(page: dict[str, Any]) -> dict[str, Any] | None:
    info = (page.get("imageinfo") or [None])[0] if isinstance(page.get("imageinfo"), list) else None
    if not isinstance(info, dict):
        return None
    meta = info.get("extmetadata") if isinstance(info.get("extmetadata"), dict) else {}
    licence = commons_licence(meta)
    mime = str(info.get("mime") or "")
    media = "image" if mime in ("image/jpeg", "image/png", "image/webp", "image/tiff", "image/bmp") else \
        "video" if mime in ("video/webm", "video/ogg", "video/mpeg", "video/mp4") else None
    title = str(page.get("title") or "")
    if licence is None or media is None or not title.startswith("File:"):
        return None
    name = _plain(_value(meta, "ObjectName"), 120) or Path(title[5:]).stem.replace("_", " ")
    restrictions = [part for part in _value(meta, "Restrictions").split("|") if part.strip()]
    item = {"source": "commons", "id": title, "media": media, "title": name, "creator": _plain(_value(meta, "Artist"), 120),
            "credit_line": _plain(_value(meta, "Credit"), 200), "date": _plain(_value(meta, "DateTimeOriginal"), 40),
            "description": _plain(_value(meta, "ImageDescription")), "licence": licence,
            "width": info.get("width"), "height": info.get("height"), "mime": mime, "bytes": info.get("size"),
            "thumbnail": info.get("thumburl") or None, "page_url": info.get("descriptionurl") or
            f"https://commons.wikimedia.org/wiki/{quote(title.replace(' ', '_'))}", "file_url": info.get("url")}
    if info.get("duration"):
        item["seconds"] = round(float(info["duration"]), 1)
    if restrictions:
        # Personality rights, trademarks…: the licence covers the photo, not every use of who or what it shows.
        item["restrictions"] = restrictions
    return item


def search_commons(query: str, media: str, limit: int, min_width: int, http: Http) -> list[dict[str, Any]]:
    kind = "bitmap" if media == "image" else "video"
    answer = http.json(_commons_url({"generator": "search", "gsrsearch": f"{query} filetype:{kind}", "gsrnamespace": "6",
                                     "gsrlimit": str(min(MAX_LIMIT, limit * 2))}), COMMONS_HOSTS)
    pages = (answer.get("query") or {}).get("pages") if isinstance(answer, dict) else None
    pages = sorted((page for page in pages or [] if isinstance(page, dict)), key=lambda page: page.get("index", 0))
    found = []
    for page in pages:
        item = _commons_item(page)
        if item and item["media"] == media and (media == "video" or int(item.get("width") or 0) >= min_width):
            found.append(item)
    return found[:limit]


def _archive_item(doc: dict[str, Any], media: str) -> dict[str, Any] | None:
    identifier = doc.get("identifier")
    licence = archive_licence(_first(doc.get("licenseurl")))
    if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", identifier) or licence is None:
        return None
    return {"source": "archive", "id": identifier, "media": media, "title": _plain(_first(doc.get("title")), 120) or identifier,
            "creator": _plain(_first(doc.get("creator")), 120), "date": _plain(str(doc.get("year") or _first(doc.get("date")) or ""), 40),
            "description": _plain(_first(doc.get("description"))), "licence": licence,
            "page_url": f"https://archive.org/details/{identifier}", "thumbnail": f"https://archive.org/services/img/{identifier}"}


def search_archive(query: str, media: str, limit: int, http: Http) -> list[dict[str, Any]]:
    mediatype = "image" if media == "image" else "movies"
    # Only items with a Creative Commons or public-domain URL; which of those are reusable is decided here, not there.
    params = [("q", f"({query}) AND mediatype:({mediatype}) AND licenseurl:(*publicdomain* OR *creativecommons*)"),
              *[("fl[]", field) for field in ("identifier", "title", "creator", "year", "date", "licenseurl", "description")],
              ("rows", str(min(100, limit * 3))), ("output", "json")]
    answer = http.json(ARCHIVE_SEARCH + "?" + urlencode(params), ARCHIVE_HOSTS)
    docs = (answer.get("response") or {}).get("docs") if isinstance(answer, dict) else None
    found = [item for item in (_archive_item(doc, media) for doc in docs or [] if isinstance(doc, dict)) if item]
    return found[:limit]


def archive_files(identifier: str, http: Http) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """An Internet Archive item's metadata and its usable picture and video files, the best first."""
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", str(identifier or "")):
        raise ArchiveError("Mã mục Internet Archive không hợp lệ")
    answer = http.json(ARCHIVE_METADATA + quote(identifier), ARCHIVE_HOSTS)
    if not isinstance(answer, dict) or not isinstance(answer.get("metadata"), dict):
        raise ArchiveError(f"Không có mục {identifier} trên Internet Archive")
    files = []
    for entry in answer.get("files") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            continue
        name = entry["name"]
        suffix = Path(name).suffix.casefold()
        if "/" in name or "\\" in name or str(entry.get("format") or "") in ("Thumbnail", "Item Tile", "Animated GIF"):
            continue
        media = "image" if suffix in IMAGE_SUFFIXES else "video" if suffix in VIDEO_SUFFIXES else None
        if media is None:
            continue
        number = lambda key: float(entry[key]) if re.fullmatch(r"\d+(?:\.\d+)?", str(entry.get(key) or "")) else None  # noqa: E731
        files.append({"name": name, "media": media, "format": str(entry.get("format") or ""), "original": entry.get("source") == "original",
                      "bytes": int(number("size") or 0), "width": int(number("width") or 0), "height": int(number("height") or 0),
                      **({"seconds": round(number("length"), 1)} if number("length") else {})})
    # The most pixels first; an original before a copy; an MP4 before other containers.
    files.sort(key=lambda item: (-(item["width"] * item["height"]), not item["original"], Path(item["name"]).suffix.casefold() != ".mp4",
                                 item["bytes"]))
    return answer["metadata"], files


def search(query: Any, *, source: Any = "all", media: Any = "image", limit: Any = DEFAULT_LIMIT, min_width: Any = DEFAULT_MIN_WIDTH,
           with_files: Any = False, http: Http | None = None) -> dict[str, Any]:
    """Licensed pictures or films for ``query`` from Commons and/or the Internet Archive (``source``: commons, archive,
    all)."""
    text = " ".join(str(query or "").split())
    if not 2 <= len(text) <= 200 or any(ord(char) < 32 for char in text):
        raise ArchiveError("query: 2-200 ký tự")
    if source not in (*SOURCES, "all") or media not in MEDIA:
        raise ArchiveError("source phải là commons, archive hoặc all; media là image hoặc video")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
        raise ArchiveError(f"limit phải từ 1 đến {MAX_LIMIT}")
    if isinstance(min_width, bool) or not isinstance(min_width, int) or not 0 <= min_width <= 8000:
        raise ArchiveError("min_width phải từ 0 đến 8000 px")
    http = http or Http()
    results: list[dict[str, Any]] = []
    errors: dict[str, str] = {}
    for name in (SOURCES if source == "all" else (source,)):
        try:
            if name == "commons":
                results += search_commons(text, media, limit, min_width, http)
            else:
                found = search_archive(text, media, limit, http)
                for item in found[:MAX_FILES_LOOKUPS] if with_files is True else ():
                    try:
                        _meta, files = archive_files(item["id"], http)
                    except ArchiveError as error:
                        item["files_error"] = error.message
                        continue
                    item["files"] = [entry for entry in files if entry["media"] == media][:8]
                results += found
        except ArchiveError as error:
            errors[name] = error.message
    if errors and not results:
        raise ArchiveError("; ".join(f"{PLATFORMS[key]}: {value}" for key, value in errors.items()))
    answer: dict[str, Any] = {"query": text, "media": media, "results": results,
                              "licences": "public domain, CC0, CC BY, CC BY-SA only (no NC, ND, GFDL-only)",
                              "next": "download_archive_item(source, id) then create_project / add_sources with what it returns"}
    if errors:
        answer["errors"] = errors
    return answer


# ------------------------------------------------------------------------------------------------------------ download
_MAGIC: dict[str, Callable[[bytes], bool]] = {
    ".jpg": lambda head: head.startswith(b"\xff\xd8\xff"),
    ".png": lambda head: head.startswith(b"\x89PNG\r\n\x1a\n"),
    ".webp": lambda head: head[:4] == b"RIFF" and head[8:12] == b"WEBP",
    ".bmp": lambda head: head.startswith(b"BM"),
    ".tif": lambda head: head[:4] in (b"II*\x00", b"MM\x00*"),
    ".mp4": lambda head: head[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip"),
    ".webm": lambda head: head.startswith(b"\x1a\x45\xdf\xa3"),
    ".avi": lambda head: head[:4] == b"RIFF" and head[8:11] == b"AVI",
    ".mpg": lambda head: head[:4] in (b"\x00\x00\x01\xba", b"\x00\x00\x01\xb3") or head[:1] == b"\x47",
    ".ogv": lambda head: head.startswith(b"OggS"),
}
_SAME = {".jpeg": ".jpg", ".tiff": ".tif", ".mov": ".mp4", ".m4v": ".mp4", ".mkv": ".webm", ".mpeg": ".mpg"}


def looks_like(path: Path, suffix: str | None = None) -> bool:
    """Whether the file starts the way its suffix (or ``suffix``) says."""
    suffix = (suffix or path.suffix).casefold()
    check = _MAGIC.get(_SAME.get(suffix, suffix))
    try:
        with open(path, "rb") as handle:
            head = handle.read(16)
    except OSError:
        return False
    return bool(check and check(head))


def _linked(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def safe_folder(base: Path, name: str) -> Path:
    """``base``\\``name``, created, with no link (symlink or junction) on the way from ``base``."""
    if not base.is_absolute():
        raise ArchiveError("folder phải là đường dẫn thư mục đầy đủ")
    for part in (base, *base.parents):
        if _linked(part) and part != part.anchor:
            raise ArchiveError(f"Thư mục tải về đi qua liên kết (symlink/junction): {part}")
    target = base / name
    if _linked(target):
        raise ArchiveError(f"{target} là liên kết (symlink/junction); DubFlow không ghi qua liên kết")
    target.mkdir(parents=True, exist_ok=True)
    if _linked(target) or not target.is_dir():
        raise ArchiveError(f"Không tạo được thư mục {target}")
    return target


def _safe_name(name: str) -> str:
    stem, suffix = Path(name).stem, Path(name).suffix.casefold()
    return (_SAFE.sub("_", stem).strip("._")[:100] or "file") + suffix


def download(source: Any, item_id: Any, *, folder: Path, file: Any = None, http: Http | None = None,
             cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """One archive item's file into ``folder``\\<source>-<id>, with ``info.json`` (its attribution). The licence is
    read again from the archive, never taken from the caller."""
    http = http or Http()
    if source == "commons":
        title = str(item_id or "")
        if not title.startswith("File:") or len(title) > 250 or any(ord(char) < 32 for char in title):
            raise ArchiveError("id của Commons là tên trang file, ví dụ File:Bundesarchiv Bild 183-1989-1016-022.jpg")
        answer = http.json(_commons_url({"titles": title}), COMMONS_HOSTS)
        pages = (answer.get("query") or {}).get("pages") if isinstance(answer, dict) else None
        page = next((page for page in pages or [] if isinstance(page, dict) and not page.get("missing")), None)
        meta = (((page or {}).get("imageinfo") or [{}])[0] or {}).get("extmetadata") or {}
        if page is not None and commons_licence(meta) is None:
            raise ArchiveError(f"{title}: giấy phép không cho dùng lại tự do (chỉ public domain, CC0, CC BY, CC BY-SA)")
        item = _commons_item(page) if page else None
        if item is None or not isinstance(item.get("file_url"), str):
            raise ArchiveError(f"Không có file {title} dùng được trên Wikimedia Commons")
        url, hosts, name = item["file_url"], COMMONS_HOSTS, Path(unquote(urlsplit(item["file_url"]).path)).name
        limit = MAX_IMAGE_BYTES if item["media"] == "image" else MAX_VIDEO_BYTES
        if isinstance(item.get("bytes"), int) and item["bytes"] > limit:
            raise ArchiveError(f"File quá lớn ({item['bytes'] // (1024 * 1024)} MB)")
    elif source == "archive":
        meta, files = archive_files(str(item_id or ""), http)
        licence = archive_licence(_first(meta.get("licenseurl")))
        if licence is None:
            raise ArchiveError(f"{item_id}: giấy phép không cho dùng lại tự do (chỉ public domain, CC0, CC BY, CC BY-SA)")
        if file is not None:
            chosen = next((entry for entry in files if entry["name"] == file), None)
            if chosen is None:
                raise ArchiveError(f"Mục {item_id} không có file ảnh/video {str(file)[:120]}")
        else:
            limits = {"image": MAX_IMAGE_BYTES, "video": MAX_VIDEO_BYTES}
            chosen = next((entry for entry in files if entry["bytes"] <= limits[entry["media"]]), None)
            if chosen is None:
                raise ArchiveError(f"Mục {item_id} không có file ảnh hay video nào tải được")
        media = chosen["media"]
        limit = MAX_IMAGE_BYTES if media == "image" else MAX_VIDEO_BYTES
        item = {"source": "archive", "id": str(item_id), "media": media, "title": _plain(_first(meta.get("title")), 120) or str(item_id),
                "creator": _plain(_first(meta.get("creator")), 120), "date": _plain(_first(meta.get("date") or meta.get("year")), 40),
                "description": _plain(_first(meta.get("description"))), "licence": licence,
                "page_url": f"https://archive.org/details/{item_id}"}
        name, hosts = chosen["name"], ARCHIVE_HOSTS
        url = ARCHIVE_DOWNLOAD + quote(str(item_id)) + "/" + quote(name)
    else:
        raise ArchiveError("source phải là commons hoặc archive")
    suffix = Path(name).suffix.casefold()
    if suffix not in IMAGE_SUFFIXES + VIDEO_SUFFIXES:
        raise ArchiveError(f"DubFlow không dùng được file {suffix or 'không đuôi'}")
    target = safe_folder(folder, f"{source}-{_SAFE.sub('_', str(item_id).removeprefix('File:'))[:80].strip('._') or 'item'}")
    try:
        return _save_item(item, url, hosts, name, suffix, limit, target, source, http, cancelled)
    except BaseException:
        # A failed download leaves no empty folder behind (#1307); one holding an earlier file stays as it was.
        with contextlib.suppress(OSError):
            target.rmdir()
        raise


def _save_item(item: dict[str, Any], url: str, hosts: tuple[str, ...], name: str, suffix: str, limit: int, target: Path,
               source: str, http: Http, cancelled: Callable[[], bool]) -> dict[str, Any]:
    path = target / _safe_name(name)
    if _linked(path):
        raise ArchiveError(f"{path.name} là liên kết; DubFlow không ghi qua liên kết")
    partial = target / (path.name + ".partial")
    partial.unlink(missing_ok=True)
    try:
        size = http.save(url, hosts, partial, limit, cancelled)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    if not looks_like(partial, suffix):
        partial.unlink(missing_ok=True)
        raise ArchiveError(f"File tải về không phải {suffix.lstrip('.').upper()} như tên của nó; đã bỏ")
    replace(partial, path)
    info = {"url": item["page_url"], "page_url": item["page_url"], "provider": PLATFORMS[source], "source_id": item["id"],
            "title": item["title"], "creator": item["creator"] or PLATFORMS[source], "platform": PLATFORMS[source],
            "licence": item["licence"], "description": item.get("description") or "", "date": item.get("date") or "",
            "file_url": url, "media": item["media"], "size_bytes": size}
    if item.get("restrictions"):
        info["restrictions"] = item["restrictions"]
    write_json(target / "info.json", info)
    key = "image" if item["media"] == "image" else "video"
    use: dict[str, Any] = {key: str(path), "title": item["title"][:120], "url": item["page_url"], "creator": info["creator"]}
    if key == "image" and info["description"]:
        use["description"] = info["description"]
    result = {"path": str(path), "media": item["media"], "size_bytes": size, "licence": item["licence"], "info": info, "source": use,
              "note": "Truyền source vào create_project / add_sources; ghi nguồn (tác giả, giấy phép, link) đi theo file"}
    if item.get("restrictions"):
        result["warning"] = ("Ảnh có hạn chế ngoài bản quyền (" + ", ".join(item["restrictions"]) + "): giấy phép không cho dùng "
                             "hình người/nhãn hiệu trong mọi ngữ cảnh")
    return result


def licence_line(licence: Any, *, link: bool = False, language: str = "en") -> str:
    """A credit's licence as written in the credits: its name (public domain in the film's language), and its link
    when asked."""
    if not isinstance(licence, dict):
        return ""
    name = " ".join(str(licence.get("name") or "").split())[:40]
    if licence.get("kind") == "pd" or name.casefold() == "public domain":
        name = "Gemeinfrei" if language == "de" else "Public domain"
    url = str(licence.get("url") or "").strip()[:300]
    return f"{name} ({url})" if name and url and link else name


def checked_licence(value: Any) -> dict[str, Any] | None:
    """A licence given by MCP or kept in ``info.json``: ``{name, url}`` and, when known, its kind."""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        value = {"name": value}
    if not isinstance(value, dict):
        raise DocuError("licence: tên giấy phép (vd. CC BY-SA 4.0) hoặc {name, url}")
    name = " ".join(str(value.get("name") or "").split())
    url = str(value.get("url") or "").strip()
    if not 2 <= len(name) <= 40 or any(ord(char) < 32 for char in name):
        raise DocuError("Tên giấy phép: 2-40 ký tự (vd. CC BY-SA 4.0, Public domain)")
    if url and (len(url) > 300 or urlsplit(url).scheme not in ("http", "https")):
        raise DocuError("Link giấy phép phải là http(s)")
    result: dict[str, Any] = {"name": name, "url": url}
    kind = value.get("kind") if value.get("kind") in LICENCE_KINDS else _kind(name)
    if kind:
        result["kind"] = kind
    return result


# A licence that forbids commercial use (#1229, ADR-0074). The films go to a monetized channel, so footage under one
# must never end up in a film. "NonCommercial" / "Non-Commercial" / "Non commercial" (German "Nicht kommerziell"),
# BY-NC (-SA, -ND), and NC as an element of a CC licence ("CC NC 2.0", "CC-BY-NC 4.0", "NC-SA"); case does not matter.
_NON_COMMERCIAL = re.compile(r"non[\s_-]*commercial|nicht[\s_-]*kommerziell|(?<![a-z0-9])by[\s_-]*nc(?![a-z0-9])",
                             re.IGNORECASE)
_CC_MARK = re.compile(r"(?<![a-z0-9])cc(?![a-z0-9])|creative[\s_-]*commons", re.IGNORECASE)
# The elements a CC licence is written with; a name of only these and a version ("NC-SA 2.0") is a CC licence.
_CC_ELEMENTS = frozenset({"cc", "by", "nc", "sa", "nd"})


def noncommercial(licence: Any) -> bool:
    """Whether a licence (its name, or a ``{name, url}`` credit licence) forbids commercial use. "Attribution CC",
    "CC BY-SA 4.0" or a site's own terms ("SkyPixel Use") do not; "Attribution-NonCommercial CC", "CC BY-NC 4.0" do."""
    name = licence.get("name") if isinstance(licence, dict) else licence
    if not isinstance(name, str) or not name.strip():
        return False
    if _NON_COMMERCIAL.search(name):
        return True
    tokens = [token for token in re.split(r"[^a-z0-9.]+", name.casefold()) if token]
    if "nc" not in tokens:
        return False
    return bool(_CC_MARK.search(name)) or all(token in _CC_ELEMENTS or re.fullmatch(r"\d+(\.\d+)*", token) for token in tokens)


def _kind(name: str) -> str | None:
    """The reusable licence a name says (CC BY 4.0, CC BY-SA 3.0 DE, CC0, Public domain), or None (NC, ND, others)."""
    found = _CC_SHORT.fullmatch(name.strip())
    if found:
        return found[1].casefold()
    lowered = name.strip().casefold()
    if lowered in ("cc0", "cc0 1.0", "cc-zero"):
        return "cc0"
    return "pd" if lowered in ("public domain", "pd", "gemeinfrei", "public domain mark") else None

