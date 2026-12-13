"""Nguồn sản phẩm for agents (Issue #1303, ADR-0065 amendment): the open app opens a page and scans what it shows.

Kho ứng viên is filled by "Quét danh sách trên trang" in Bán hàng → Nguồn sản phẩm. An agent may now ask the open app,
through its inbox (the narrate / credits pattern), to:

* ``open_affiliate_source``: open the dialog if it is closed and load one page of the Shopee / Shopee Affiliate / TikTok
  Shop / TikTok Creator Center allowlist in it, shown, once, as if the user had pasted the link (``affiliate_open``);
* ``scan_affiliate_page``: run the same read-only scan as the button on the page shown, and only when it is on that
  allowlist (``affiliate_scan``); it writes Kho ứng viên as the button does, writer "app";
* ``get_affiliate_source_state``: say whether the dialog is open, which page it shows and whether a scan may read it
  (``affiliate_state``), with the last scan's record (``<store>/last-scan.json``, read here).

Never: scrolling, paging, a loop of keywords, a hidden window, a Shopee / TikTok API call or a captcha. Scrolling stays
with the user, so the agent opens a page, the user scrolls, then the agent scans. The URL is checked here and again by
the app (``inbox.rs::parse_affiliate``, ``affiliate.rs::agent_page``); each request expires after ``TTL_SECONDS``, so a
page is never opened or scanned long after the agent asked.
"""
from __future__ import annotations

import json
import re
import secrets
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from engine.dubflow.docu.project import DocuError, write_json
from engine.dubflow.mcp import appseen
from engine.dubflow.product.project import SHOPEE_HOSTS, TIKTOK_HOSTS, allowed_url

SCHEMA_VERSION = 1
ID = re.compile(r"^mcp-[0-9a-z-]{8,64}$")
# inbox.rs AFFILIATE_TTL_S allows at most 15 minutes ahead
TTL_SECONDS = 600
OPEN_WAIT = 20.0
SCAN_WAIT = 90.0
STATE_WAIT = 10.0
MAX_KEYWORD = 100
LAST_SCAN = "last-scan.json"  # affiliate.rs LAST_SCAN, in control/affiliate-candidates
# affiliate.rs SITES: the store tabs an agent may open (never 1688 / Taobao)
SITES = {"shopee": "https://shopee.vn/", "shopee_affiliate": "https://affiliate.shopee.vn/",
         "tiktok_shop": "https://www.tiktok.com/shop", "tiktok_creator": "https://affiliate.tiktok.com/"}
# The site's own search page, for the sites whose search address is a fixed, public one
SEARCH = {"shopee": "https://shopee.vn/search?keyword={}"}
# affiliate.rs SHORT_LINK_HOSTS: opening the user's own affiliate link would count as a click on it
SHORT_LINK_HOSTS = ("s.shopee.vn", "shope.ee", "shp.ee", "vn.shp.ee", "vt.tiktok.com", "vm.tiktok.com")
KINDS = {"open_affiliate_source": "affiliate_open", "scan_affiliate_page": "affiliate_scan", "get_affiliate_source_state": "affiliate_state"}
_SITE_LIST = ", ".join(SITES)
_WAITING_MESSAGE = "DubFlow chưa trả lời (ứng dụng phải đang mở); gọi lại {tool} với request này"

_REQUEST_ARG = {"type": "string", "description": "A request id an earlier call returned while the app had not answered yet: its answer"}

TOOLS = [
    {"name": "open_affiliate_source",
     "description": "Asks the open DubFlow app to open Bán hàng → Nguồn sản phẩm (if closed) and load one page there, shown "
                    "and once, as if the user had pasted the link. Give url (an https page of Shopee, Shopee Affiliate, TikTok "
                    "Shop or TikTok Creator Center; never a short affiliate link such as s.shopee.vn or vt.tiktok.com, and never "
                    "1688 / Taobao), or site (shopee, shopee_affiliate, tiktok_shop, tiktok_creator: its start page) with an "
                    "optional keyword (shopee only: Shopee's own search page). It never scrolls, clicks, pages through results "
                    "or calls a Shopee / TikTok API: after it opens, ask the user to scroll the page (and log in if needed) until "
                    "the product cards they want are on it, then call scan_affiliate_page. The request waits at most 10 minutes "
                    "for the app; WAITING_FOR_APP says whether DubFlow is open, stuck or closed.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": [], "properties": {
         "url": {"type": "string", "maxLength": 2048, "description": "The page to open (https, on the allowlist above)"},
         "site": {"type": "string", "enum": list(SITES), "description": "Instead of url: this site's start page, or its search with keyword"},
         "keyword": {"type": "string", "minLength": 1, "maxLength": MAX_KEYWORD,
                     "description": "With site shopee: open Shopee's search page for these words"},
         "request": _REQUEST_ARG}},
     "annotations": {"readOnlyHint": False, "openWorldHint": True}},
    {"name": "scan_affiliate_page",
     "description": "Asks the open DubFlow app to run \"Quét danh sách trên trang\" on the page Nguồn sản phẩm shows now: the "
                    "same read-only scan as the button (it reads the product cards already on the page; it never scrolls, "
                    "clicks or fetches), only on an https Shopee / TikTok page of the allowlist, checked right before it runs. "
                    "The products go into Kho ứng viên exactly as the button puts them (new ones status new; known ones get "
                    "the newest price and commission and keep their judgement). Returns page_url, platform, read (cards on "
                    "the page), added, updated, skipped_off_allowlist (cards whose link is not a product page of the allowlist), "
                    "remaining, store_total and new_candidate_keys; then list_affiliate_candidates and mark_affiliate_candidate "
                    "to score them. Only the cards the user scrolled into the page are there: ask the user to scroll for more and "
                    "scan again. When the dialog is closed or shows no readable page, the error says so in Vietnamese.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": [], "properties": {"request": _REQUEST_ARG}},
     "annotations": {"readOnlyHint": False}},
    {"name": "get_affiliate_source_state",
     "description": "What Nguồn sản phẩm shows now, read only: window_open, page_shown (false while a review covers the page), "
                    "page_url, platform (shopee, tiktok_shop, 1688, taobao or \"\"), readable (a scan may read it), and "
                    "last_scan (when, who asked: user or agent, the page and its counts; read from the store even while DubFlow is "
                    "closed). When DubFlow does not answer, app says whether it is open, stuck or closed.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": [], "properties": {}},
     "annotations": {"readOnlyHint": True}},
]
TOOL_NAMES = frozenset(KINDS)


def agent_page(value: Any) -> str | None:
    """A page an agent may open (``affiliate.rs::agent_page``): an https page on the Shopee / TikTok allowlist that is not a
    short affiliate link; None for anything else."""
    link = allowed_url(value, SHOPEE_HOSTS + TIKTOK_HOSTS) if isinstance(value, str) else None
    if not link:
        return None
    host = re.split(r"[/?#]", link[8:], maxsplit=1)[0].lower()
    return None if host in SHORT_LINK_HOSTS else link


def page_url(args: dict[str, Any]) -> str:
    """The page ``open_affiliate_source`` asks for: ``url`` as it is, or ``site``'s start page or search page."""
    url, site, keyword = args.get("url"), args.get("site"), args.get("keyword")
    if url is not None and (site is not None or keyword is not None):
        raise DocuError("Chỉ dùng url, hoặc site (kèm keyword), không dùng cả hai")
    if url is not None:
        found = agent_page(url)
        if found is None:
            raise DocuError("url phải là trang https của Shopee, Shopee Affiliate, TikTok Shop hoặc TikTok Creator Center. Không mở "
                            "link rút gọn affiliate (s.shopee.vn, shope.ee, vt.tiktok.com…): mở link affiliate sẽ bị tính là một lượt "
                            "bấm; cũng không mở 1688 / Taobao")
        return found
    if site is None:
        raise DocuError(f"Cần url hoặc site ({_SITE_LIST})")
    if site not in SITES:
        raise DocuError(f"site phải là một trong: {_SITE_LIST}")
    if keyword is None:
        return SITES[site]
    if not isinstance(keyword, str) or not keyword.strip() or len(keyword) > MAX_KEYWORD \
            or any(ord(ch) < 32 or 0x7f <= ord(ch) < 0xa0 for ch in keyword):
        raise DocuError(f"keyword phải là chữ, 1–{MAX_KEYWORD} ký tự")
    if site not in SEARCH:
        raise DocuError(f"{site} chưa có trang tìm kiếm cố định: mở site không kèm keyword rồi nhờ người dùng tự tìm trên trang, "
                        "hoặc dùng site shopee với keyword")
    return SEARCH[site].format(quote(" ".join(keyword.split()), safe=""))


def _inbox(data_root: Path) -> Path:
    return data_root / "control" / "inbox"


def _read(path: Path, limit: int = 64 * 1024) -> dict[str, Any] | None:
    try:
        if path.is_symlink() or path.stat().st_size > limit:
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def last_scan(data_root: Path) -> dict[str, Any] | None:
    """The last scan of Kho ứng viên (``affiliate.rs::write_last_scan``), checked; None when there was none."""
    value = _read(data_root / "control" / "affiliate-candidates" / LAST_SCAN, 16 * 1024)
    if value is None or value.get("schema_version") != 1:
        return None
    count = lambda key: value.get(key) if type(value.get(key)) is int and value[key] >= 0 else None  # noqa: E731
    at = count("at_ms")
    return {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at / 1000)) if at else None, "at_ms": at,
            "by": value.get("by") if value.get("by") in ("user", "agent") else None,
            "page_url": agent_page(value.get("url")) or "", "platform": value.get("platform") if value.get("platform") in ("shopee", "tiktok_shop") else "",
            "read": count("page_total"), "added": count("added"), "updated": count("updated"),
            "skipped_off_allowlist": count("dropped"), "remaining": count("remaining"), "store_total": count("total")}


def _text(value: Any, limit: int) -> str:
    return str(value or "")[:limit]


def _answer(inbox: Path, job_id: str, kind: str) -> dict[str, Any] | None:
    """The app's answer to a request (its fields for this tool), or its refusal; None while there is none."""
    rejected = inbox / "rejected" / f"{job_id}.json"
    if rejected.is_file():
        try:
            reason = (inbox / "rejected" / f"{job_id}.json.reason.txt").read_text(encoding="utf-8").strip()[:400]
        except OSError:
            reason = ""
        return {"request": job_id, "request_state": "REJECTED", "message": reason or "Ứng dụng không nhận yêu cầu này"}
    answer = _read(inbox / "results" / f"{job_id}.json")
    if answer is None:
        return None
    if answer.get("state") != "ANSWERED":
        return {"request": job_id, "request_state": "REJECTED" if answer.get("state") == "REJECTED" else "FAILED",
                "message": _text(answer.get("message"), 400)}
    found: dict[str, Any] = {"request": job_id, "request_state": "ANSWERED", "message": _text(answer.get("message"), 400)}
    platform = answer.get("platform") if answer.get("platform") in ("shopee", "tiktok_shop", "1688", "taobao") else ""
    if kind == "affiliate_open":
        found.update(page_url=_text(answer.get("url"), 2048), platform=platform)
    elif kind == "affiliate_scan":
        count = lambda key: answer.get(key) if type(answer.get(key)) is int and answer[key] >= 0 else 0  # noqa: E731
        keys = [key for key in answer.get("new_keys") or [] if isinstance(key, str) and 0 < len(key) <= 200][:500] \
            if isinstance(answer.get("new_keys"), list) else []
        found.update(page_url=_text(answer.get("url"), 2048), platform=platform, read=count("page_total"), added=count("added"),
                     updated=count("updated"), skipped_off_allowlist=count("dropped"), remaining=count("remaining"),
                     store_total=count("total"), new_candidate_keys=keys, new_candidate_keys_more=count("new_keys_more"))
    else:
        flag = lambda key: answer.get(key) is True  # noqa: E731
        found.update(window_open=flag("window_open"), page_shown=flag("page_shown"), page_url=_text(answer.get("url"), 2048),
                     platform=platform, readable=flag("readable"))
    return found


def _request_kind(inbox: Path, job_id: str) -> str | None:
    for path in (inbox / f"{job_id}.json", inbox / "accepted" / f"{job_id}.json", inbox / "rejected" / f"{job_id}.json"):
        value = _read(path)
        if value is not None:
            return value.get("kind") if isinstance(value.get("kind"), str) else None
    return None


def _withdraw_if_expired(inbox: Path, job_id: str, now: float) -> bool:
    """A request still waiting past its deadline is taken out, so the app never runs it late (it would refuse it anyway)."""
    path = inbox / f"{job_id}.json"
    value = _read(path)
    if value is None or not isinstance(value.get("expires_at_s"), int) or value["expires_at_s"] > now:
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True


def _state(inbox: Path, job_id: str, kind: str, *, data_root: Path, tool: str, now: Callable[[], float]) -> dict[str, Any]:
    """Where a request stands now: its answer, WAITING_FOR_APP (with what the app's last look says), EXPIRED or IN_APP."""
    found = _answer(inbox, job_id, kind)
    if found is not None:
        return found
    if (inbox / f"{job_id}.json").is_file():
        if _withdraw_if_expired(inbox, job_id, now()):
            return {"request": job_id, "request_state": "EXPIRED", **{k: v for k, v in appseen.waiting(data_root, now).items() if k != "message"},
                    "message": "DubFlow không nhận yêu cầu trong 10 phút nên yêu cầu đã hủy; hãy mở ứng dụng DubFlow rồi gọi lại"}
        return {"request": job_id, "request_state": "WAITING_FOR_APP", **appseen.waiting(data_root, now)}
    if (inbox / "accepted" / f"{job_id}.json").is_file():
        return {"request": job_id, "request_state": "IN_APP", "message": _WAITING_MESSAGE.format(tool=tool)}
    raise DocuError("Không có yêu cầu này")


def call(name: str, args: dict[str, Any], *, data_root: Path, wait: float | None = None, now: Callable[[], float] = time.time,
         sleep: Callable[[float], None] = time.sleep, token: Callable[[], str] = lambda: secrets.token_hex(4)) -> dict[str, Any]:
    """One of the three tools."""
    kind = KINDS[name]
    inbox = _inbox(data_root)
    if name == "get_affiliate_source_state":
        return _source_state(inbox, data_root=data_root, wait=STATE_WAIT if wait is None else wait, now=now, sleep=sleep, token=token)
    if args.get("request") is not None:
        job_id = str(args["request"])
        if not ID.fullmatch(job_id):
            raise DocuError(f"request phải là mã mcp-… mà {name} trả về")
        if _request_kind(inbox, job_id) not in (None, kind):
            raise DocuError(f"Yêu cầu này không phải của {name}")
        return _state(inbox, job_id, kind, data_root=data_root, tool=name, now=now)
    extra = {"url": page_url(args)} if kind == "affiliate_open" else {}
    job_id = _submit(inbox, kind, extra, now=now, token=token)
    # an app that is not looking at its inbox (never opened, stuck or closed) is named at once, without waiting
    app = appseen.submitted(data_root, now)
    found = _poll(inbox, job_id, kind, data_root=data_root, tool=name, now=now, sleep=sleep,
                  wait=0.0 if app else (OPEN_WAIT if kind == "affiliate_open" else SCAN_WAIT) if wait is None else wait)
    if found.get("request_state") == "WAITING_FOR_APP":
        found = {**found, **app, "message": _WAITING_MESSAGE.format(tool=name)}
    if kind == "affiliate_open":
        found.setdefault("next", "Nhờ người dùng cuộn trang (và đăng nhập nếu cần) đến khi các thẻ sản phẩm cần xem hiện ra, rồi gọi "
                                 "scan_affiliate_page")
    return found


def _submit(inbox: Path, kind: str, extra: dict[str, Any], *, now: Callable[[], float], token: Callable[[], str]) -> str:
    when = now()
    job_id = f"mcp-{time.strftime('%Y%m%d-%H%M%S', time.gmtime(when))}-{token()}"
    write_json(inbox / f"{job_id}.json", {"schema_version": SCHEMA_VERSION, "kind": kind, "id": job_id,
                                          "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when)),
                                          "expires_at_s": int(when) + TTL_SECONDS, **extra})
    return job_id


def _poll(inbox: Path, job_id: str, kind: str, *, data_root: Path, tool: str, now: Callable[[], float],
          sleep: Callable[[float], None], wait: float) -> dict[str, Any]:
    deadline = now() + wait
    while True:
        found = _answer(inbox, job_id, kind)
        if found is not None or now() >= deadline:
            return found or _state(inbox, job_id, kind, data_root=data_root, tool=tool, now=now)
        sleep(0.5)


def _source_state(inbox: Path, *, data_root: Path, wait: float, now: Callable[[], float], sleep: Callable[[float], None],
                  token: Callable[[], str]) -> dict[str, Any]:
    """The dialog's state from the app, with the last scan; while the app does not look at its inbox, no request is left."""
    scan = last_scan(data_root)
    app = appseen.submitted(data_root, now)
    if app:
        return {"request_state": "WAITING_FOR_APP", **app, "window_open": None, "last_scan": scan,
                "message": app["app"].get("message", appseen.OPEN_MESSAGE)}
    job_id = _submit(inbox, "affiliate_state", {}, now=now, token=token)
    found = _poll(inbox, job_id, "affiliate_state", data_root=data_root, tool="get_affiliate_source_state", now=now, sleep=sleep, wait=wait)
    if found.get("request_state") == "WAITING_FOR_APP":
        # a question nobody answered in time is not left for later
        try:
            (inbox / f"{job_id}.json").unlink()
            found = {**found, "request_state": "NOT_ANSWERED", "window_open": None}
            found.pop("request", None)
        except OSError:
            pass
    return {**found, "last_scan": scan}
