"""Kho ứng viên (#1133, #1137), for MCP: the products the desktop app's "Quét danh sách trên trang" keeps.

The store is ``<data root>\\control\\affiliate-candidates\\candidates.jsonl``, one product per line, written by
``affiliate_candidates.rs`` (scans, the user's marks) and by :func:`mark` (an agent's marks) under the lock file both
take. Every line is normalised the same way on both sides (:func:`normalize`), held together by
``tests/product/fixtures/candidates_*``. MCP only reads the store and writes a judgement (status, note, project
folder): it never scans a page, adds a product or deletes one. The store never holds a cookie, key or token.

A product is one shop's listing of one item (``candidate_key``: ``shopee:<item id>``, ``tiktok_shop:<product id>``, else
``<platform>:url:<host><path>``), never its title: ten shops selling one model are ten products.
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
SORTS = ("est_commission_desc", "commission_desc", "sold_desc", "price_desc", "scanned_desc")
PLATFORMS = ("shopee", "tiktok_shop")
BADGES = ("mall", "preferred_plus", "preferred", "normal")
MAX_COUNT = 1_000_000_000_000
ID_LIMIT = 24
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
FIELDS = ("candidate_key", "platform", "shop_id", "item_id", "title", "price_text", "price_vnd", "commission_rate_text",
          "commission_rate_pct", "commission_amount_text", "est_commission_vnd", "is_xtra", "shop_badge", "sold_text", "sold_count",
          "rating_text", "shop_name", "product_url", "image_url", "source_page_url", "scanned_at", "first_seen_at", "status",
          "note_vi", "project_dir", "status_updated_at", "status_by")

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


def _short(value: str) -> bool:
    return 0 < len(value) <= ID_LIMIT


def _shopee_ids(path: str) -> tuple[str, str] | None:
    """``affiliate_candidates.rs::shopee_ids``: (shop id, item id) of ``…-i.<shop>.<item>``, ``/product/<shop>/<item>`` or
    ``/offer/product_offer/<item>`` (or ``…/<shop>/<item>``); the shop is ``""`` where the link does not show it."""
    at = path.find("-i.")
    while at >= 0:
        rest = path[at + 3:]
        shop = _leading_digits(rest)
        if _short(shop) and rest[len(shop):].startswith("."):
            item = _leading_digits(rest[len(shop) + 1:])
            if _short(item):
                return shop, item
        at = path.find("-i.", at + 3)
    if path.startswith("/product/"):
        rest = path[len("/product/"):]
        shop = _leading_digits(rest)
        after = rest[len(shop):]
        item = _leading_digits(after[1:]) if after.startswith("/") else ""
        return (shop, item) if _short(shop) and _short(item) else None
    if not path.startswith("/offer/product_offer/"):
        return None
    rest = path[len("/offer/product_offer/"):]
    first = _leading_digits(rest)
    if not _short(first):
        return None
    after = rest[len(first):]
    if after.startswith("/"):
        item = _leading_digits(after[1:])
        if _short(item):
            return first, item
    return "", first


def _shopee_item(path: str) -> str | None:
    found = _shopee_ids(path)
    return found[1] if found else None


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


def _tiktok_page(path: str) -> bool:
    """``/product/<something>`` or ``/pdp/<something>``."""
    return any(mark in path and path.split(mark, 1)[1].strip("/") != "" for mark in ("/product/", "/pdp/"))


def candidate_link(value: Any) -> str | None:
    """``affiliate_candidates.rs::candidate_link``: a product page on the Shopee / TikTok allowlists, the host in lower
    case, without ``?…`` / ``#…`` (TikTok's ``?product_id=`` kept when the id is only there; a TikTok product page without
    a readable id kept by its link)."""
    link = allowed_url(value, PRODUCT_HOSTS)
    if not link:
        return None
    host, path, query = _split(link)
    if host_allowed(host, SHOPEE_HOSTS):
        return f"https://{host}{path}" if _shopee_item(path) else None
    if not host_allowed(host, TIKTOK_HOSTS):
        return None
    found = _tiktok_id("", query)
    if found and (_last_long_number(path) is None or not _tiktok_page(path)):
        return f"https://{host}{path}?product_id={found}"
    return f"https://{host}{path}" if _tiktok_page(path) else None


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
    return f"{_platform(link) or 'url'}:url:{host}{path}"


def link_ids(link: str) -> tuple[str, str]:
    """``affiliate_candidates.rs::link_ids``: (shop id, item id) a link shows; ``""`` for what it does not show."""
    host, path, query = _split(link)
    if host_allowed(host, SHOPEE_HOSTS):
        return _shopee_ids(path) or ("", "")
    return "", _tiktok_id(path, query) or ""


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


def _whole(value: Any, high: int) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= high else None


def _round(number: float) -> int:
    """Rust's ``f64::round`` of a number that is not negative: half away from zero."""
    low = math.floor(number)
    return low + 1 if number - low >= 0.5 else low


def estimate(amount: int | None, price: int | None, rate: float | None) -> int | None:
    """``affiliate_candidates.rs::estimate``: the commission per order, the card's amount, else round(price × rate / 100)."""
    if amount is not None:
        return amount
    if price is None or rate is None:
        return None
    found = _round(float(price) * rate / 100.0)
    return found if found <= MAX_PRICE else None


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
    link_shop, item_id = link_ids(product_url)
    stored_shop = string("shop_id")  # kept when this link (a Shopee Affiliate offer) does not show the shop
    shop_id = link_shop or (stored_shop if _short(stored_shop) and stored_shop.isascii() and stored_shop.isdigit() else "")
    price, rate = _price(value.get("price_vnd")), _rate(value.get("commission_rate_pct"))
    estimated = _price(value.get("est_commission_vnd"))
    return {
        "candidate_key": candidate_key(product_url),
        "platform": platform,
        "shop_id": shop_id,
        "item_id": item_id,
        "title": line_text(string("title"), TITLE_LIMIT),
        "price_text": line_text(string("price_text"), PRICE_LIMIT),
        "price_vnd": price,
        "commission_rate_text": line_text(string("commission_rate_text"), RATE_LIMIT),
        "commission_rate_pct": rate,
        "commission_amount_text": line_text(string("commission_amount_text"), AMOUNT_LIMIT),
        "est_commission_vnd": estimated if estimated is not None else estimate(None, price, rate),  # a 1.2.18 line has none
        "is_xtra": value.get("is_xtra") is True,
        "shop_badge": _choice(value.get("shop_badge"), BADGES, "normal"),
        "sold_text": line_text(string("sold_text"), SOLD_LIMIT),
        "sold_count": _whole(value.get("sold_count"), MAX_COUNT),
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
        if found is not None and found["candidate_key"] not in keys:
            keys.add(found["candidate_key"])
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
    """The filters, order and page of ``list_affiliate_candidates`` (status ``new`` and the largest estimated commission
    first by default); a value it does not know is refused."""
    def pick(key: str, allowed: tuple[str, ...], fallback: str, *, everything: bool = True) -> str:
        value = args.get(key, fallback)
        if value is None:
            return fallback
        if not isinstance(value, str) or not (value in allowed or (everything and value == "all")):
            raise DocuError(f"{key} không hợp lệ (dùng một trong: {', '.join((['all'] if everything else []) + list(allowed))})")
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
    xtra = args.get("is_xtra")
    if xtra is not None and not isinstance(xtra, bool):
        raise DocuError("is_xtra phải là true hoặc false")
    found = {
        "platform": pick("platform", PLATFORMS, "all"),
        "status": pick("status", STATUSES, "new"),
        "min_commission_pct": float(rate),
        "min_est_commission_vnd": whole("min_est_commission_vnd", 0, MAX_PRICE, None),
        "min_price_vnd": whole("min_price_vnd", 0, MAX_PRICE, None),
        "max_price_vnd": whole("max_price_vnd", 0, MAX_PRICE, None),
        "shop_badge": pick("shop_badge", BADGES, "all"),
        "is_xtra": xtra,
        "keyword": line_text(keyword or "", KEYWORD_LIMIT),
        "sort_by": pick("sort_by", SORTS, "est_commission_desc", everything=False),
        "offset": whole("offset", 0, _U64_MAX, 0),
        "limit": whole("limit", 1, MAX_LIMIT, DEFAULT_LIMIT),
    }
    if found["min_price_vnd"] is not None and found["max_price_vnd"] is not None and found["min_price_vnd"] > found["max_price_vnd"]:
        raise DocuError("min_price_vnd lớn hơn max_price_vnd")
    return found


def _passes(item: dict[str, Any], wanted: dict[str, Any], keyword: str) -> bool:
    rate, price, estimated = item["commission_rate_pct"], item["price_vnd"], item["est_commission_vnd"]
    return ((wanted["platform"] == "all" or item["platform"] == wanted["platform"])
            and (wanted["status"] == "all" or item["status"] == wanted["status"])
            and (wanted["min_commission_pct"] <= 0 or (rate is not None and rate >= wanted["min_commission_pct"]))
            and (wanted["min_est_commission_vnd"] is None or (estimated is not None and estimated >= wanted["min_est_commission_vnd"]))
            and (wanted["min_price_vnd"] is None or (price is not None and price >= wanted["min_price_vnd"]))
            and (wanted["max_price_vnd"] is None or (price is not None and price <= wanted["max_price_vnd"]))
            and (wanted["shop_badge"] == "all" or item["shop_badge"] == wanted["shop_badge"])
            and (wanted["is_xtra"] is None or item["is_xtra"] is wanted["is_xtra"])
            and (not keyword or any(keyword in item[field].lower() for field in ("title", "shop_name", "note_vi"))))


def list_page(items: list[dict[str, Any]], wanted: dict[str, Any]) -> dict[str, Any]:
    """``affiliate_candidates.rs::list``: filtered, sorted (estimated commission, rate, sold count or price with unknown
    last, else the last scan; ties by the newest scan, then by key) and paged."""
    keyword = wanted["keyword"].lower()
    found = [item for item in items if _passes(item, wanted, keyword)]
    field = {"est_commission_desc": "est_commission_vnd", "commission_desc": "commission_rate_pct", "sold_desc": "sold_count",
             "price_desc": "price_vnd"}.get(wanted["sort_by"])

    def order(item: dict[str, Any]) -> tuple[Any, ...]:
        tail = (-item["scanned_at"], item["candidate_key"])
        if field is None:
            return tail
        value = item[field]
        return (value is None, -(value or 0)) + tail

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


def mark_items(items: list[dict[str, Any]], marks: list[dict[str, Any]], now: int, by: str) -> tuple[list[int], list[str]]:
    """``affiliate_candidates.rs::mark_items``: the judgements (``candidate_key``, ``status``, ``note_vi`` / ``project_dir``
    or None to keep them) applied in order, a later one for the same product winning: (indexes changed, keys not in the
    store)."""
    index = {item["candidate_key"]: at for at, item in enumerate(items)}
    changed: list[int] = []
    missing: list[str] = []
    for mark_ in marks:
        key = mark_["candidate_key"]
        at = index.get(key)
        if at is None:
            if key not in missing:
                missing.append(key)
            continue
        if at not in changed:
            changed.append(at)
        item = items[at]
        item["status"] = _choice(mark_["status"], STATUSES, item["status"])
        if mark_.get("note_vi") is not None:
            item["note_vi"] = line_text(mark_["note_vi"], NOTE_LIMIT)
        if mark_.get("project_dir") is not None:
            item["project_dir"] = folder_text(mark_["project_dir"])
        item["status_updated_at"] = now
        item["status_by"] = _choice(by, WRITERS, "")
    return changed, missing


def _one_mark(value: Any, where: str, project_folder: Any) -> dict[str, Any]:
    """One judgement of ``mark_affiliate_candidate``, checked: its project folder (when given) is checked by
    ``project_folder`` and kept as its real path; ``""`` clears a note or a project folder."""
    if not isinstance(value, dict):
        raise DocuError(f"{where} phải là một đối tượng {{candidate_key, status, note_vi?, project_dir?}}")
    unknown = sorted(set(value) - {"candidate_key", "status", "note_vi", "project_dir"})
    if unknown:
        raise DocuError(f"{where}: không có trường {', '.join(unknown)}")
    key = value.get("candidate_key")
    if not isinstance(key, str) or not 0 < len(key) <= 200:
        raise DocuError(f"{where}.candidate_key phải là khóa ứng viên lấy từ list_affiliate_candidates")
    status = value.get("status")
    if status not in STATUSES:
        raise DocuError(f"{where}.status phải là một trong: {', '.join(STATUSES)}")
    note = value.get("note_vi")
    if note is not None and (not isinstance(note, str) or len(note) > NOTE_LIMIT):
        raise DocuError(f"{where}.note_vi phải là chữ (tối đa 500 ký tự)")
    folder_value = value.get("project_dir")
    project_text = None
    if folder_value is not None:
        if not isinstance(folder_value, str):
            raise DocuError(f"{where}.project_dir phải là đường dẫn thư mục dự án")
        if folder_value.strip():
            if project_folder is None:
                raise DocuError("Không kiểm tra được thư mục dự án")
            project_text = str(project_folder(folder_value))
        else:
            project_text = ""  # clears the link to a project
    return {"candidate_key": key, "status": status, "note_vi": note, "project_dir": project_text}


def mark(data_root: Path, args: dict[str, Any], *, project_folder: Any = None, now: Any = None) -> dict[str, Any]:
    """``mark_affiliate_candidate``: the agent's judgement on one product (``candidate_key``, ``status``, ``note_vi``,
    ``project_dir``) or on several, each its own (``updates``: 1–200 of those), applied in order. Nothing is deleted; a
    product scanned again keeps its judgement. ``project_folder`` checks a project folder (``product/project.py::project_dir``
    with the session's roots) and returns its real path."""
    updates = args.get("updates")
    single = {key: args[key] for key in ("candidate_key", "status", "note_vi", "project_dir") if key in args}
    if updates is not None and single:
        raise DocuError("Dùng updates hoặc candidate_key + status, không dùng cả hai")
    if updates is None:
        if not single:
            raise DocuError("Cần candidate_key + status (một sản phẩm) hoặc updates (nhiều sản phẩm)")
        marks = [_one_mark(single, "mark", project_folder)]
    else:
        if not isinstance(updates, list) or not 1 <= len(updates) <= MAX_LIMIT:
            raise DocuError("updates phải là 1–200 đánh giá {candidate_key, status, note_vi?, project_dir?}")
        marks = [_one_mark(value, f"updates[{at}]", project_folder) for at, value in enumerate(updates)]
    folder = store_folder(data_root)
    if folder is None:
        raise DocuError("Kho ứng viên đang trống; hãy quét danh sách sản phẩm trong DubFlow trước")
    with _Lock(folder):
        items, _ = read_items(folder)
        changed, missing = mark_items(items, marks, (now or (lambda: time.time_ns() // 1_000_000))(), "mcp")
        if not changed:
            raise DocuError("Không có ứng viên nào khớp các khóa đã cho; hãy lấy candidate_key từ list_affiliate_candidates")
        _write(folder, items)
    return {"updated": len(changed), "missing": missing, "items": [items[at] for at in changed]}


__all__ = ["BADGES", "FILE", "FOLDER", "SORTS", "STATUSES", "candidate_key", "candidate_link", "estimate", "folder_text", "line_text",
           "link_ids", "list_candidates", "list_page", "mark", "mark_items", "normalize", "parse_lines", "query", "read_items",
           "source_link", "store_folder"]
