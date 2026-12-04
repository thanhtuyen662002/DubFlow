"""Kho ứng viên (#1133), for MCP: the products the desktop app's "Quét danh sách trên trang" keeps.

The store is ``<data root>\\control\\affiliate-candidates\\candidates.jsonl``, one product per line, written by
``affiliate_candidates.rs`` (scans, the user's marks) and by :func:`mark` (an agent's marks) under the lock file both
take. Every line is normalised the same way on both sides (:func:`normalize`), held together by
``tests/product/fixtures/candidates_*``. MCP only reads the store and writes a judgement (status, note, project
folder): it never scans a page, adds a product or deletes one. The store never holds a cookie, key or token.
"""
from __future__ import annotations

import json
import math
import os
import re
import stat
import time
from pathlib import Path
from typing import Any

from engine.dubflow.docu.project import DocuError, replace
from engine.dubflow.product.project import (MEDIA_HOSTS, SHOPEE_HOSTS, TIKTOK_HOSTS, _U64_MAX, _WHITE_SPACE, _choice, _control,
                                            _redirects, _trim, allowed_url, host_allowed)

FOLDER = "affiliate-candidates"
FILE = "candidates.jsonl"
LOCK_FILE = ".candidates.lock"
MAX_LINE = 64 * 1024
STATUSES = ("new", "shortlisted", "rejected", "project_created")
WRITERS = ("", "app", "mcp")
SORTS = ("commission_desc", "price_desc", "scanned_desc")
PLATFORMS = ("shopee", "tiktok_shop")
TITLE_LIMIT = 300
PRICE_LIMIT = 60
RATE_LIMIT = 40
AMOUNT_LIMIT = 60
SOLD_LIMIT = 60
RATING_LIMIT = 20
SHOP_LIMIT = 120
NOTE_LIMIT = 500
PATH_LIMIT = 1024
KEYWORD_LIMIT = 100
MAX_PRICE = 1_000_000_000_000
DEFAULT_LIMIT = 50
MAX_LIMIT = 200
PRODUCT_HOSTS = SHOPEE_HOSTS + TIKTOK_HOSTS
FIELDS = ("key", "platform", "title", "price_text", "price_vnd", "commission_rate_text", "commission_rate_pct",
          "commission_amount_text", "sold_text", "rating_text", "shop_name", "product_url", "image_url", "source_page_url",
          "scanned_at", "first_seen_at", "status", "note_vi", "project_dir", "status_updated_at", "status_by")

_DIGITS = re.compile(r"[0-9]*")
_RUNS = re.compile(r"[0-9]+")


def _direction(ch: str) -> bool:
    """``affiliate.rs::direction_mark``: characters that change the direction text is shown in."""
    return ch in "\u200e\u200f\u061c\ufeff" or "\u202a" <= ch <= "\u202e" or "\u2066" <= ch <= "\u2069"


def line_text(value: Any, limit: int) -> str:
    """``affiliate.rs::text`` on one line: control and direction characters dropped, words joined by one space, at most
    ``limit`` characters."""
    text = (value if isinstance(value, str) else "").replace("\r\n", "\n")
    kept = "".join(ch for ch in text if not _direction(ch) and not _control(ch))
    words: list[str] = []
    current: list[str] = []
    for ch in kept:
        if ch in _WHITE_SPACE:
            if current:
                words.append("".join(current))
                current = []
        else:
            current.append(ch)
    if current:
        words.append("".join(current))
    return _trim(_trim(" ".join(words))[:limit])


def _split(url: str) -> tuple[str, str, str]:
    rest = url[8:]
    host = re.split(r"[/?#]", rest, maxsplit=1)[0]
    after = rest[len(host):].split("#", 1)[0]
    path, _, query = after.partition("?")
    return host.lower(), path, query


def _leading_digits(text: str) -> str:
    return _DIGITS.match(text).group(0)  # type: ignore[union-attr]


def _shopee_item(path: str) -> str | None:
    at = path.find("-i.")
    while at >= 0:
        rest = path[at + 3:]
        shop = _leading_digits(rest)
        if shop and rest[len(shop):].startswith("."):
            item = _leading_digits(rest[len(shop) + 1:])
            if item:
                return item
        at = path.find("-i.", at + 3)
    if path.startswith("/product/"):
        rest = path[len("/product/"):]
        shop = _leading_digits(rest)
        after = rest[len(shop):]
        item = _leading_digits(after[1:]) if after.startswith("/") else ""
        return item if shop and item else None
    if path.startswith("/offer/product_offer/"):
        item = _leading_digits(path[len("/offer/product_offer/"):])
        return item or None
    return None


def _last_long_number(path: str) -> str | None:
    for run in reversed(_RUNS.findall(path)):
        if len(run) >= 6:
            return run
    return None


def _tiktok_id(path: str, query: str) -> str | None:
    if "/product/" in path or "/pdp/" in path:
        found = _last_long_number(path)
        if found:
            return found
    for pair in query.split("&"):
        if pair.startswith("product_id="):
            value = pair[len("product_id="):]
            if 6 <= len(value) <= 32 and value.isascii() and value.isdigit():
                return value
    return None


def candidate_link(value: Any) -> str | None:
    """``affiliate_candidates.rs::candidate_link``: a product page with an id on the Shopee / TikTok allowlists, the host
    in lower case, without ``?…`` / ``#…`` (TikTok's ``?product_id=`` kept when the id is only there)."""
    link = allowed_url(value, PRODUCT_HOSTS)
    if not link:
        return None
    host, path, query = _split(link)
    if host_allowed(host, SHOPEE_HOSTS):
        return f"https://{host}{path}" if _shopee_item(path) else None
    if not host_allowed(host, TIKTOK_HOSTS):
        return None
    if ("/product/" in path or "/pdp/" in path) and _last_long_number(path):
        return f"https://{host}{path}"
    found = _tiktok_id("", query)
    return f"https://{host}{path}?product_id={found}" if found else None


def candidate_key(link: str) -> str:
    host, path, query = _split(link)
    if host_allowed(host, SHOPEE_HOSTS):
        item = _shopee_item(path)
        if item:
            return f"shopee:{item}"
    else:
        found = _tiktok_id(path, query)
        if found:
            return f"tiktok_shop:{found}"
    return f"url:{host}{path}"


def _platform(link: str) -> str | None:
    host = _split(link)[0]
    if host_allowed(host, SHOPEE_HOSTS):
        return "shopee"
    if host_allowed(host, TIKTOK_HOSTS):
        return "tiktok_shop"
    return None


def source_link(value: Any) -> str:
    """The page a product was found on, keeping only its ``keyword`` / ``q`` search words."""
    link = allowed_url(value, PRODUCT_HOSTS)
    if not link:
        return ""
    host, path, query = _split(link)
    kept = [pair for pair in query.split("&") if pair.startswith("keyword=") or pair.startswith("q=")][:2]
    return f"https://{host}{path}" + (f"?{'&'.join(kept)}" if kept else "")


def folder_text(value: Any) -> str:
    """``affiliate_candidates.rs::folder_text``: a rooted path (``X:\\…``, ``\\\\server\\…`` or ``/…``) read on the text
    alone, without ``.`` / ``..`` parts, control or direction characters or ``<>"|?*``; else ``""``."""
    text = _trim(value if isinstance(value, str) else "")
    drive = len(text) >= 3 and text[0].isascii() and text[0].isalpha() and text[1] == ":" and text[2] in "\\/"
    rooted = drive or text.startswith("\\\\") or text.startswith("/")
    body = text[2:] if drive else text
    plain = (rooted and len(text) <= PATH_LIMIT
             and not any(_control(ch) or _direction(ch) or ch in '<>"|?*' for ch in text)
             and ":" not in body
             and not any(part in (".", "..") for part in re.split(r"[\\/]", body)))
    return text if plain else ""


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= _U64_MAX else 0


def _price(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_PRICE else None


def _rate(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        rate = float(value)
    except OverflowError:
        return None
    return rate if math.isfinite(rate) and 0.0 <= rate <= 100.0 else None


def normalize(value: Any) -> dict[str, Any] | None:
    """One stored product, checked (``affiliate_candidates.rs::normalize``); None when it is not a product page of the
    allowlists."""
    if not isinstance(value, dict):
        return None

    def string(key: str) -> str:
        found = value.get(key)
        return found if isinstance(found, str) else ""

    product_url = candidate_link(string("product_url"))
    if product_url is None:
        return None
    platform = _platform(product_url)
    if platform is None:
        return None
    return {
        "key": candidate_key(product_url),
        "platform": platform,
        "title": line_text(string("title"), TITLE_LIMIT),
        "price_text": line_text(string("price_text"), PRICE_LIMIT),
        "price_vnd": _price(value.get("price_vnd")),
        "commission_rate_text": line_text(string("commission_rate_text"), RATE_LIMIT),
        "commission_rate_pct": _rate(value.get("commission_rate_pct")),
        "commission_amount_text": line_text(string("commission_amount_text"), AMOUNT_LIMIT),
        "sold_text": line_text(string("sold_text"), SOLD_LIMIT),
        "rating_text": line_text(string("rating_text"), RATING_LIMIT),
        "shop_name": line_text(string("shop_name"), SHOP_LIMIT),
        "product_url": product_url,
        "image_url": allowed_url(string("image_url"), MEDIA_HOSTS) or "",
        "source_page_url": source_link(string("source_page_url")),
        "scanned_at": _count(value.get("scanned_at")),
        "first_seen_at": _count(value.get("first_seen_at")),
        "status": _choice(value.get("status"), STATUSES, "new"),
        "note_vi": line_text(string("note_vi"), NOTE_LIMIT),
        "project_dir": folder_text(string("project_dir")),
        "status_updated_at": _count(value.get("status_updated_at")),
        "status_by": _choice(value.get("status_by"), WRITERS, ""),
    }


def _refuse(name: str) -> Any:
    raise ValueError(name)  # NaN / Infinity: serde_json reads no such number


def parse_lines(text: str) -> tuple[list[dict[str, Any]], int]:
    """The products of a store's text, in order, and how many lines were skipped (not a product, or a key again)."""
    items: list[dict[str, Any]] = []
    keys: set[str] = set()
    skipped = 0
    for raw in text.split("\n"):
        line = _trim(raw[:-1] if raw.endswith("\r") else raw)
        if not line:
            continue
        found = None
        if len(line.encode("utf-8", "surrogatepass")) <= MAX_LINE:
            try:
                found = normalize(json.loads(line, parse_constant=_refuse))
                if found is not None:
                    json.dumps(found, ensure_ascii=False).encode("utf-8")  # a lone surrogate: serde_json reads no such line
            except (ValueError, UnicodeError, RecursionError):
                found = None
        if found is not None and found["key"] not in keys:
            keys.add(found["key"])
            items.append(found)
        else:
            skipped += 1
    return items, skipped


# --- the store --------------------------------------------------------------------------------------------------------

def store_folder(data_root: Path) -> Path | None:
    """The store's folder, or None when nothing was scanned yet; refused when it or ``control`` is a link."""
    control = data_root / "control"
    folder = control / FOLDER
    for path in (control, folder):
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        except OSError as error:
            raise DocuError(f"Không đọc được kho ứng viên: {error}") from None
        if not stat.S_ISDIR(info.st_mode) or _redirects(path):
            raise DocuError("Thư mục kho ứng viên là liên kết (symlink/junction); DubFlow không đọc hay ghi vào đó")
    return folder


def read_items(folder: Path | None) -> tuple[list[dict[str, Any]], int]:
    if folder is None:
        return [], 0
    path = folder / FILE
    try:
        info = path.lstat()
    except FileNotFoundError:
        return [], 0
    except OSError as error:
        raise DocuError(f"Không đọc được kho ứng viên: {error}") from None
    if not stat.S_ISREG(info.st_mode) or _redirects(path):
        raise DocuError("Kho ứng viên không phải tệp thường (symlink/junction); DubFlow không đọc tệp này")
    try:
        data = path.read_bytes()
    except OSError as error:
        raise DocuError(f"Không đọc được kho ứng viên: {error}") from None
    return parse_lines(data.decode("utf-8", "replace"))


def _write(folder: Path, items: list[dict[str, Any]]) -> None:
    data = "".join(json.dumps({field: item[field] for field in FIELDS}, ensure_ascii=False, separators=(",", ":")) + "\n"
                   for item in items).encode("utf-8")
    partial = folder / f"{FILE}.partial"
    try:
        partial.lstat()
        partial.unlink()  # left by a stopped writer (a link itself, never its target)
    except FileNotFoundError:
        pass
    handle = os.open(partial, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0))
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        try:
            partial.unlink()
        except OSError:
            pass
        raise
    replace(partial, folder / FILE)


class _Lock:
    """The lock file ``affiliate_candidates.rs::locked`` takes: one writer at a time; a lock older than 10 s is removed."""

    def __init__(self, folder: Path) -> None:
        self.path = folder / LOCK_FILE

    def __enter__(self) -> "_Lock":
        for _ in range(250):
            try:
                os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return self
            except FileExistsError:
                try:
                    stale = time.time() - self.path.lstat().st_mtime > 10
                except OSError:
                    stale = False
                if stale:
                    try:
                        self.path.unlink()
                    except OSError:
                        pass
                else:
                    time.sleep(0.02)
        raise DocuError("Kho ứng viên đang được ghi ở nơi khác; thử lại sau giây lát")

    def __exit__(self, *_: Any) -> None:
        try:
            self.path.unlink()
        except OSError:
            pass


# --- listing and marking ----------------------------------------------------------------------------------------------

def query(args: dict[str, Any]) -> dict[str, Any]:
    """The filters, order and page of ``list_affiliate_candidates``; a value it does not know is refused."""
    def pick(key: str, allowed: tuple[str, ...], fallback: str) -> str:
        value = args.get(key, fallback)
        if value is None:
            return fallback
        if not isinstance(value, str) or (value != "all" and value not in allowed) or (value == "all" and fallback != "all"):
            raise DocuError(f"{key} không hợp lệ (dùng một trong: {', '.join(([] if fallback != 'all' else ['all']) + list(allowed))})")
        return value

    def whole(key: str, low: int, high: int, fallback: int | None) -> int | None:
        value = args.get(key)
        if value is None:
            return fallback
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise DocuError(f"{key} phải là số nguyên từ {low} đến {high}")
        return value

    rate = args.get("min_commission_pct")
    if rate is None:
        rate = 0.0
    elif isinstance(rate, bool) or not isinstance(rate, (int, float)) or not math.isfinite(float(rate)) or not 0 <= rate <= 100:
        raise DocuError("min_commission_pct phải là số từ 0 đến 100")
    keyword = args.get("keyword")
    if keyword is not None and not isinstance(keyword, str):
        raise DocuError("keyword phải là chữ")
    found = {
        "platform": pick("platform", PLATFORMS, "all"),
        "status": pick("status", STATUSES, "all"),
        "min_commission_pct": float(rate),
        "min_price_vnd": whole("min_price_vnd", 0, MAX_PRICE, None),
        "max_price_vnd": whole("max_price_vnd", 0, MAX_PRICE, None),
        "keyword": line_text(keyword or "", KEYWORD_LIMIT),
        "sort_by": pick("sort_by", SORTS, "scanned_desc"),
        "offset": whole("offset", 0, _U64_MAX, 0),
        "limit": whole("limit", 1, MAX_LIMIT, DEFAULT_LIMIT),
    }
    if found["min_price_vnd"] is not None and found["max_price_vnd"] is not None and found["min_price_vnd"] > found["max_price_vnd"]:
        raise DocuError("min_price_vnd lớn hơn max_price_vnd")
    return found


def _passes(item: dict[str, Any], wanted: dict[str, Any], keyword: str) -> bool:
    rate, price = item["commission_rate_pct"], item["price_vnd"]
    return ((wanted["platform"] == "all" or item["platform"] == wanted["platform"])
            and (wanted["status"] == "all" or item["status"] == wanted["status"])
            and (wanted["min_commission_pct"] <= 0 or (rate is not None and rate >= wanted["min_commission_pct"]))
            and (wanted["min_price_vnd"] is None or (price is not None and price >= wanted["min_price_vnd"]))
            and (wanted["max_price_vnd"] is None or (price is not None and price <= wanted["max_price_vnd"]))
            and (not keyword or any(keyword in item[field].lower() for field in ("title", "shop_name", "note_vi"))))


def list_page(items: list[dict[str, Any]], wanted: dict[str, Any]) -> dict[str, Any]:
    """``affiliate_candidates.rs::list``: filtered, sorted (commission or price with unknown last, else the last scan;
    ties by the newest scan, then by key) and paged."""
    keyword = wanted["keyword"].lower()
    found = [item for item in items if _passes(item, wanted, keyword)]

    def order(item: dict[str, Any]) -> tuple[Any, ...]:
        tail = (-item["scanned_at"], item["key"])
        if wanted["sort_by"] == "commission_desc":
            rate = item["commission_rate_pct"]
            return (rate is None, -(rate or 0.0)) + tail
        if wanted["sort_by"] == "price_desc":
            price = item["price_vnd"]
            return (price is None, -(price or 0)) + tail
        return tail

    found.sort(key=order)
    offset, limit = wanted["offset"], wanted["limit"]
    page = found[offset:offset + limit]
    return {"total_count": len(items), "filtered_count": len(found), "offset": offset, "limit": limit,
            "has_more": offset + len(page) < len(found), "items": page}


def list_candidates(data_root: Path, args: dict[str, Any]) -> dict[str, Any]:
    """``list_affiliate_candidates``: a page of the store (read only)."""
    wanted = query(args)
    items, skipped = read_items(store_folder(data_root))
    page = list_page(items, wanted)
    page["skipped"] = skipped
    if not items:
        page["next"] = ("Kho ứng viên đang trống: trong DubFlow, mở Bán hàng → Nguồn sản phẩm…, tìm sản phẩm trên Shopee / Shopee "
                        "Affiliate / TikTok Shop rồi bấm \"Quét danh sách trên trang\".")
    return page


def mark_items(items: list[dict[str, Any]], keys: list[str], status: str, note: str | None, project_dir: str | None,
               now: int, by: str) -> tuple[list[int], list[str]]:
    """``affiliate_candidates.rs::mark_items``: (indexes changed, keys not in the store)."""
    index = {item["key"]: at for at, item in enumerate(items)}
    changed: list[int] = []
    missing: list[str] = []
    for key in keys:
        at = index.get(key)
        if at is None:
            if key not in missing:
                missing.append(key)
        elif at not in changed:
            changed.append(at)
    for at in changed:
        item = items[at]
        item["status"] = _choice(status, STATUSES, item["status"])
        if note is not None:
            item["note_vi"] = line_text(note, NOTE_LIMIT)
        if project_dir is not None:
            item["project_dir"] = folder_text(project_dir)
        item["status_updated_at"] = now
        item["status_by"] = _choice(by, WRITERS, "")
    return changed, missing


def mark(data_root: Path, args: dict[str, Any], *, project_folder: Any = None, now: Any = None) -> dict[str, Any]:
    """``mark_affiliate_candidate``: the agent's judgement on one or more products (status, and a note or project folder
    when given). Nothing is deleted; a product scanned again keeps it. ``project_folder`` checks a project folder
    (``product/project.py::project_dir`` with the session's roots) and returns its real path."""
    keys = args.get("keys")
    if not isinstance(keys, list) or not 1 <= len(keys) <= MAX_LIMIT \
            or not all(isinstance(key, str) and 0 < len(key) <= 200 for key in keys):
        raise DocuError("keys phải là 1–200 khóa ứng viên (key) lấy từ list_affiliate_candidates")
    status = args.get("status")
    if status not in STATUSES:
        raise DocuError(f"status phải là một trong: {', '.join(STATUSES)}")
    note = args.get("note_vi")
    if note is not None and (not isinstance(note, str) or len(note) > NOTE_LIMIT):
        raise DocuError("note_vi phải là chữ (tối đa 500 ký tự)")
    folder_value = args.get("project_dir")
    project_text = None
    if folder_value is not None:
        if not isinstance(folder_value, str):
            raise DocuError("project_dir phải là đường dẫn thư mục dự án")
        if folder_value.strip():
            if project_folder is None:
                raise DocuError("Không kiểm tra được thư mục dự án")
            project_text = str(project_folder(folder_value))
        else:
            project_text = ""  # clears the link to a project
    folder = store_folder(data_root)
    if folder is None:
        raise DocuError("Kho ứng viên đang trống; hãy quét danh sách sản phẩm trong DubFlow trước")
    with _Lock(folder):
        items, _ = read_items(folder)
        changed, missing = mark_items(items, list(dict.fromkeys(keys)), status, note, project_text,
                                      (now or (lambda: time.time_ns() // 1_000_000))(), "mcp")
        if not changed:
            raise DocuError("Không có ứng viên nào khớp các khóa đã cho; hãy lấy key từ list_affiliate_candidates")
        _write(folder, items)
    return {"updated": len(changed), "missing": missing, "items": [items[at] for at in changed]}


__all__ = ["FILE", "FOLDER", "STATUSES", "candidate_key", "candidate_link", "folder_text", "line_text", "list_candidates", "list_page",
           "mark", "mark_items", "normalize", "parse_lines", "query", "read_items", "source_link", "store_folder"]
