"""Gói đăng bài (#1114): what to paste when a finished product video is posted, per platform, and the pinned comment
that carries the project's affiliate link.

A package is the folder ``<project>\\post_package\\<run>\\`` beside the run it is for:

* ``tiktok.txt``, ``facebook_reels.txt``, ``youtube_shorts.txt``: titles A and B, the description and the hashtags;
* ``pinned_comment.txt``: the SKU name, its price and the project's affiliate link, exactly as ``product.json`` has them;
* ``post_package.json``: the same, for the app and MCP.

The offline package is made from the project's own data (name, price, features, who it is for); an AI draft
(``--draft``) is held to the same rules and its pinned comment is always the one made here. The rules:

* the affiliate link is only ever in the pinned comment, never in a title, description or hashtag (so Facebook
  Reels' description has none);
* YouTube Shorts never asks for "the link below" (links in Shorts comments and descriptions cannot be clicked);
* no word about how the video was made (an AI voice, a tool's name) and no medical claim the shop did not make
  (``BANNED``): a feature that has one is left out of the offline package, and a name or a draft that has one is
  refused.

Run in the project's folder only (never through a symlink or junction); writes nothing else.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import stat
import sys
import time
from typing import Any
import unicodedata

from engine.dubflow.docu.project import DocuError, replace
from . import project as projects

PACKAGE_DIR = "post_package"
MANIFEST = "post_package.json"
PINNED = "pinned_comment.txt"
SCHEMA_VERSION = 1
PLATFORMS = ("tiktok", "facebook", "youtube")
LABELS = {"tiktok": "TikTok", "facebook": "Facebook Reels", "youtube": "YouTube Shorts"}
FILES = {"tiktok": "tiktok.txt", "facebook": "facebook_reels.txt", "youtube": "youtube_shorts.txt"}
# seo/platforms.ts PLATFORM_RULES: (title max, description max, hashtags min, hashtags max)
RULES = {"tiktok": (100, 2200, 4, 8), "facebook": (120, 2000, 3, 5), "youtube": (100, 5000, 3, 5)}
# the offline titles' length: short enough not to be cut in the feed
TITLE_LENGTH = {"tiktok": 80, "facebook": 120, "youtube": 70}
TITLES = 2  # A and B
MAX_FEATURES = 5
MAX_DRAFT = 64 * 1024
MAX_STATUS = 1024 * 1024
CTA = {
    "tiktok": "Link mua ở bình luận ghim.",
    "facebook": "Link mua ở bình luận ghim.",
    # Shorts: no "link below"; the description names the product and its price.
    "youtube": "Theo dõi kênh để xem thêm sản phẩm hay mỗi ngày.",
}
QUESTION = {"facebook": "Bạn thấy sản phẩm này thế nào? Bình luận cho mình biết nhé."}
EXTRA_TAGS = {
    "tiktok": ("#review", "#reviewsanpham", "#muasamonline", "#xuhuong"),
    "facebook": ("#review", "#reviewsanpham", "#reels"),
    "youtube": ("#shorts", "#review", "#reviewsanpham"),
}
# (phrase, why), matched on lower-case text as whole words.
BANNED = (
    *((phrase, "nhắc tới giọng đọc AI") for phrase in (
        "giọng ai", "giọng đọc ai", "lồng tiếng ai", "giọng nhân tạo", "giọng máy", "giọng robot", "ai voice", "voice ai",
        "text to speech", "text-to-speech", "tts")),
    *((phrase, "tên công cụ làm video") for phrase in (
        "dubflow", "elevenlabs", "eleven labs", "vieneu", "capcut", "chatgpt", "openai", "gemini", "claude", "anthropic",
        "edge tts", "vbee", "fpt.ai", "minimax", "deepseek")),
    *((phrase, "công bố y tế") for phrase in (
        "chữa bệnh", "chữa khỏi", "chữa trị", "điều trị", "đặc trị", "trị bệnh", "trị dứt điểm", "khỏi bệnh", "khỏi hẳn bệnh",
        "thay thế thuốc", "thay thuốc", "ung thư", "tiểu đường", "cao huyết áp", "hạ huyết áp")),
)
_BANNED = [(re.compile(r"(?<![\w])" + re.escape(phrase) + r"(?![\w])"), phrase, why) for phrase, why in BANNED]
# Any web address: the link lives in the pinned comment only.
_LINK = re.compile(r"https?://|www\.|\b(?:[a-z0-9-]+\.)+(?:com|vn|ee|net|org|io|co|me|ly|gl|cn|asia|shop)\b(?!\.\d)")
# YouTube Shorts: no "click the link", "link below", "in the (pinned) comments" ("liên kết Bluetooth" is fine).
_LINK_BELOW = re.compile(
    r"(?<![\w])(?:bấm|nhấn|ấn|click|chạm)\s+(?:vào\s+)?(?:link|liên kết)(?![\w])"
    r"|(?<![\w])(?:link|liên kết)\s+(?:xanh|ở dưới|bên dưới|phía dưới|dưới|trong|ở|tại)(?![\w])"
    r"|bình luận ghim|dưới bình luận|(?:ở|trong|phần) bình luận|(?:comment|cmt) ghim|dưới (?:comment|cmt)|link (?:in )?bio")
_HASHTAG = re.compile(r"#[a-z0-9_]{2,40}")
_RUN = re.compile(r"run-[0-9a-f]{12}")


class PostError(DocuError):
    """A package that cannot be made, with the reason in Vietnamese and a code for MCP."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# --- text --------------------------------------------------------------------------------------------------------------

def _flat(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def _lines(text: str) -> str:
    """Kept line breaks, no control characters, no runs of blank lines."""
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(ch for ch in text if ch == "\n" or unicodedata.category(ch) != "Cc")
    lines = [" ".join(line.split()) for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def clip(text: str, limit: int) -> str:
    """``seo/platforms.ts::clip``: at most ``limit`` characters, cut at a word with an ellipsis."""
    clean = _flat(text)
    if len(clean) <= limit:
        return clean
    cut = clean[:limit - 1]
    space = cut.rfind(" ")
    return re.sub(r"[\s,;:|.-]+$", "", cut[:space] if space > limit * 0.6 else cut) + "…"


def to_hashtag(text: str) -> str:
    """``seo/platforms.ts::toHashtag``: no accents, no spaces, lower case; "" when that is not a hashtag."""
    body = unicodedata.normalize("NFD", text.lstrip("#"))
    body = "".join(ch for ch in body if not unicodedata.combining(ch)).replace("đ", "d").replace("Đ", "D")
    tag = "#" + re.sub(r"[^A-Za-z0-9_]", "", body).lower()
    return tag if _HASHTAG.fullmatch(tag) else ""


def banned(text: str) -> tuple[str, str] | None:
    """The first banned phrase in ``text`` and why, or None."""
    lower = unicodedata.normalize("NFC", text).lower()
    for pattern, phrase, why in _BANNED:
        if pattern.search(lower):
            return phrase, why
    return None


def has_link(text: str) -> bool:
    return bool(_LINK.search(unicodedata.normalize("NFC", text).lower()))


def link_below(text: str) -> str | None:
    match = _LINK_BELOW.search(unicodedata.normalize("NFC", text).lower())
    return match.group(0) if match else None


def _hashtags(items: list[str], platform: str) -> list[str]:
    """Unique valid hashtags, topped up with the platform's own up to its maximum (each platform has at least its
    minimum of its own)."""
    high = RULES[platform][3]
    tags: list[str] = []
    for tag in [to_hashtag(item) for item in items] + list(EXTRA_TAGS[platform]):
        if tag and tag not in tags and len(tags) < high:
            tags.append(tag)
    return tags


def _name_tags(name: str) -> list[str]:
    """What the product is (the name up to its brand, size or model: "Nồi chiên không dầu" of "Nồi chiên không dầu
    Lock&Lock 5.2L"), its first two words, then the whole name."""
    words = name.split()
    kind = words[:1]
    for word in words[1:]:
        if word[0].isupper() or not word.isalpha():
            break
        kind.append(word)
    return [" ".join(kind), " ".join(kind[:2]), name]


# --- the package --------------------------------------------------------------------------------------------------------

def _product(project: dict[str, Any]) -> tuple[str, str, list[str], list[str]]:
    """The name, price and features a package may use, and what was left out. Refused without a name, or with a name
    or price that has a banned word or a link."""
    name, price = _flat(project.get("name") or ""), _flat(project.get("price") or "")
    if not name:
        raise PostError("NO_NAME", "Dự án chưa có tên sản phẩm; hãy nhập tên rồi tạo gói đăng bài")
    for what, text in (("Tên sản phẩm", name), ("Giá", price)):
        found = banned(text)
        if found:
            raise PostError("BANNED_WORD", f"{what} có cụm từ không được dùng khi đăng bài: “{found[0]}” ({found[1]}). Hãy sửa trong dự án.")
        if has_link(text):
            raise PostError("LINK_IN_TEXT", f"{what} có link; link chỉ nằm trong bình luận ghim. Hãy sửa trong dự án.")
    features, warnings = [], []
    for feature in project.get("features") or []:
        text = clip(feature, 120)
        found = banned(text)
        if found:
            warnings.append(f"Bỏ tính năng “{clip(text, 40)}”: có “{found[0]}” ({found[1]}).")
        elif has_link(text):
            warnings.append(f"Bỏ tính năng “{clip(text, 40)}”: có link.")
        elif text:
            features.append(text)
    return name, price, features[:MAX_FEATURES], warnings


def pinned_comment(project: dict[str, Any]) -> str:
    """The SKU name, its price and the affiliate link, exactly as the project has them."""
    name, price, link = _flat(project.get("name") or ""), _flat(project.get("price") or ""), project.get("affiliate_link") or ""
    lines = [name]
    if price:
        lines.append(f"Giá: {price}")
    if link:
        lines.append(f"Link mua: {link}")
    return "\n".join(lines)


def offline(project: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """The package's per-platform posts from the project's data alone, and its warnings."""
    name, price, features, warnings = _product(project)
    audience = _flat(project.get("target_audience") or "")
    if audience and (banned(audience) or has_link(audience)):
        warnings.append("Bỏ dòng “Phù hợp cho”: có từ không được dùng khi đăng bài hoặc link.")
        audience = ""
    priced = f"{name} – giá {price}" if price else name
    bullets = [f"✔ {feature}" for feature in features]
    tags = _name_tags(name)
    posts: dict[str, dict[str, Any]] = {}
    for platform in PLATFORMS:
        length = TITLE_LENGTH[platform]
        first = clip(f"{name}: {features[0]}", length) if features else clip(name, length)
        second = clip(f"{name}{f' giá {price}' if price else ''} có đáng mua không?", length)
        titles = [first, second] if second != first else [first, clip(f"Review nhanh {name}", length)]
        if platform == "tiktok":
            body = [clip(features[0], 100) if features else priced, priced if features else "", *bullets[1:3], CTA[platform]]
        else:
            body = [priced, *bullets, f"Phù hợp cho: {audience}" if audience else "", CTA[platform], QUESTION.get(platform, "")]
        description = _lines("\n".join(line for line in body if line))[:RULES[platform][1]]
        posts[platform] = {"titles": titles, "description": description, "hashtags": _hashtags(tags, platform)}
    if not project.get("affiliate_link"):
        warnings.append("Dự án chưa có link affiliate: bình luận ghim chưa có link mua. Hãy dán link rồi tạo lại gói.")
    return posts, warnings


def from_draft(value: Any) -> dict[str, dict[str, Any]]:
    """An AI draft (``{"tiktok": {"titles", "description", "hashtags"}, "facebook": …, "youtube": …}``) held to each
    platform's limits; titles past A and B are dropped. Refused when a platform lacks two titles or a description."""
    if not isinstance(value, dict):
        raise PostError("INVALID_DRAFT", "Bản nháp gói đăng bài không hợp lệ")
    posts: dict[str, dict[str, Any]] = {}
    for platform in PLATFORMS:
        item = value.get(platform)
        item = item if isinstance(item, dict) else {}
        title_max, description_max, _, _ = RULES[platform]
        titles: list[str] = []
        for title in item.get("titles") if isinstance(item.get("titles"), list) else []:
            text = clip(re.sub(r"#[^\s#]+", " ", title), title_max) if isinstance(title, str) else ""
            if text and text not in titles:
                titles.append(text)
        description = item.get("description")
        description = _lines(description)[:description_max] if isinstance(description, str) else ""
        description = "\n".join(line for line in description.split("\n") if not re.fullmatch(r"\s*(#\S+\s*)+", line)).strip()
        if len(titles) < TITLES or not description:
            raise PostError("INVALID_DRAFT", f"Bản nháp thiếu 2 tiêu đề hoặc mô tả cho {LABELS[platform]}")
        raw = item.get("hashtags") if isinstance(item.get("hashtags"), list) else []
        posts[platform] = {"titles": titles[:TITLES], "description": description,
                           "hashtags": _hashtags([tag for tag in raw if isinstance(tag, str)], platform)}
    return posts


def check(posts: dict[str, dict[str, Any]]) -> None:
    """The rules every package keeps, whoever wrote it."""
    for platform in PLATFORMS:
        post = posts[platform]
        label = LABELS[platform]
        for text in [*post["titles"], post["description"], " ".join(post["hashtags"])]:
            found = banned(text)
            if found:
                raise PostError("BANNED_WORD", f"{label}: có cụm từ không được dùng khi đăng bài: “{found[0]}” ({found[1]})")
            if has_link(text):
                raise PostError("LINK_IN_TEXT", f"{label}: tiêu đề, mô tả và hashtag không được có link; link chỉ nằm trong bình luận ghim")
            if platform == "youtube":
                below = link_below(text)
                if below:
                    raise PostError("SHORTS_CTA", f"YouTube Shorts không dùng lời kêu gọi kiểu “bấm link xanh dưới bình luận”: “{below}”")


def platform_text(platform: str, post: dict[str, Any]) -> str:
    """One platform's file."""
    return "\n".join([
        LABELS[platform], "",
        "Tiêu đề A:", post["titles"][0], "",
        "Tiêu đề B:", post["titles"][1], "",
        "Mô tả:", post["description"], "",
        "Hashtag:", " ".join(post["hashtags"]), "",
    ])


# --- on disk -------------------------------------------------------------------------------------------------------------

def _plain_dir(path: Path, make: bool) -> None:
    """``path`` as a folder of its own (made when ``make``), never a symlink, junction or file."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        if not make:
            raise PostError("NOT_FOUND", "Không tìm thấy thư mục của gói đăng bài") from None
        path.mkdir()
        info = path.lstat()
    except OSError:
        raise PostError("BAD_FOLDER", "Không đọc được thư mục của gói đăng bài") from None
    if not stat.S_ISDIR(info.st_mode) or projects._redirects(path):
        raise PostError("BAD_FOLDER", "Thư mục của gói đăng bài không hợp lệ (không được là liên kết hay junction)")


def _write_text(path: Path, text: str) -> None:
    if path.exists() or path.is_symlink():
        if projects._redirects(path) or not path.is_file():
            raise PostError("BAD_FOLDER", f"{path.name} trong gói đăng bài không hợp lệ")
    partial = path.with_name(path.name + ".partial")
    if partial.is_symlink() or partial.exists():
        partial.unlink()  # a link left there is removed, never written through
    with partial.open("x", encoding="utf-8", newline="\r\n" if path.suffix == ".txt" else "\n") as handle:
        handle.write(text)
    replace(partial, path)


def _run_status(run: Path) -> dict[str, Any]:
    status = run / ".dubflow-work" / "status.json"
    try:
        info = status.lstat()
        if not stat.S_ISREG(info.st_mode) or projects._redirects(status) or info.st_size > MAX_STATUS:
            return {}
        value = json.loads(status.read_bytes())
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def run_folder(folder: Path, run: str, finished: bool = True) -> Path:
    """``<project>\\<run>``: a run of this project, finished with at least one video (unless the job itself asks, as its
    last step: ``finished=False``)."""
    if not isinstance(run, str) or not _RUN.fullmatch(run):
        raise PostError("BAD_RUN", "Mã lần tạo không hợp lệ (cần run-<12 ký tự>)")
    path = folder / run
    _plain_dir(path, make=False)
    if not finished:
        return path
    status = _run_status(path)
    videos = status.get("videos") if isinstance(status.get("videos"), list) else []
    if status.get("state") not in ("COMPLETED", "FAILED", "CANCELLED") or not any(isinstance(video, dict) and video.get("ok") for video in videos):
        raise PostError("RUN_NOT_FINISHED", "Lần tạo này chưa có video nào xong; gói đăng bài chỉ tạo cho video đã xong")
    return path


def read_package(folder: Path, run: str) -> dict[str, Any] | None:
    """The run's package as written, or None."""
    path = folder / PACKAGE_DIR / run / MANIFEST
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or projects._redirects(path) or info.st_size > 4 * MAX_DRAFT:
            return None
        value = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) and value.get("schema_version") == SCHEMA_VERSION else None


def export(folder: Path, run: str, *, draft: Any = None, keep: bool = False, by: str = "app", finished: bool = True) -> dict[str, Any]:
    """Writes ``<project>\\post_package\\<run>\\`` and records it in the project's render history; returns the package.
    ``draft`` is an AI draft (else the offline package); ``keep`` leaves a package already written as it is;
    ``finished=False`` is the job's own last step (its status is not final yet)."""
    _plain_dir(folder, make=False)
    current = projects.read_project(folder)
    run_folder(folder, run, finished)
    if keep:
        known = read_package(folder, run)
        if known is not None:
            return known
    if draft is None:
        posts, warnings = offline(current)
        source = "offline"
    else:
        _product(current)
        posts, warnings = from_draft(draft), []
        source = "ai"
        if not current["affiliate_link"]:
            warnings.append("Dự án chưa có link affiliate: bình luận ghim chưa có link mua. Hãy dán link rồi tạo lại gói.")
    check(posts)
    pinned = pinned_comment(current)
    package = {
        "schema_version": SCHEMA_VERSION, "run": run, "created_at": time.time_ns() // 1_000_000, "source": source,
        "name": _flat(current["name"]), "price": _flat(current["price"]), "affiliate_link": current["affiliate_link"],
        "platforms": {platform: {"label": LABELS[platform], "file": FILES[platform], **posts[platform]} for platform in PLATFORMS},
        "pinned_comment": pinned, "warnings": warnings,
    }
    base = folder / PACKAGE_DIR
    _plain_dir(base, make=True)
    target = base / run
    _plain_dir(target, make=True)
    for platform in PLATFORMS:
        _write_text(target / FILES[platform], platform_text(platform, posts[platform]))
    _write_text(target / PINNED, pinned + "\n")
    _write_text(target / MANIFEST, json.dumps(package, ensure_ascii=False, indent=1) + "\n")
    projects.record_package(folder, run, f"{PACKAGE_DIR}/{run}", by)
    return package


def after_render(output: Path) -> dict[str, Any] | None:
    """The job's last step when it made videos: a project's run gets its package (an earlier one is kept); None when
    the run is not a project's. Never raises: a package that cannot be made is reported, the videos stay made."""
    folder = output.parent
    if not (folder / projects.PROJECT_FILE).is_file():
        return None
    try:
        package = export(folder, output.name, keep=True, finished=False)
    except DocuError as error:
        return {"ok": False, "code": getattr(error, "code", "ERROR"), "message": str(error)}
    except OSError as error:
        return {"ok": False, "code": "WRITE_ERROR", "message": f"Không ghi được gói đăng bài: {error.strerror or error}"}
    return {"ok": True, "path": f"{PACKAGE_DIR}/{output.name}", "warnings": package.get("warnings", [])}


def main(argv: list[str] | None = None) -> int:
    """``python -m engine.dubflow.product.post --project <folder> --run <run> [--draft-stdin]``: the last stdout line is
    ``{"ok": true, "package": …}`` or ``{"ok": false, "code", "message"}``."""
    parser = argparse.ArgumentParser(prog="python -m engine.dubflow.product.post")
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--run", required=True)
    parser.add_argument("--draft-stdin", action="store_true", help="read an AI draft (JSON) from stdin")
    args = parser.parse_args(argv)
    try:
        draft = None
        if args.draft_stdin:
            raw = sys.stdin.buffer.read(MAX_DRAFT + 1)
            if len(raw) > MAX_DRAFT:
                raise PostError("INVALID_DRAFT", "Bản nháp gói đăng bài quá lớn")
            try:
                draft = json.loads(raw.decode("utf-8"))
            except (UnicodeError, ValueError):
                raise PostError("INVALID_DRAFT", "Bản nháp gói đăng bài không hợp lệ") from None
        result = {"ok": True, "package": export(args.project.absolute(), args.run, draft=draft)}
    except DocuError as error:
        result = {"ok": False, "code": getattr(error, "code", "ERROR"), "message": str(error)}
    except OSError as error:
        result = {"ok": False, "code": "WRITE_ERROR", "message": f"Không ghi được gói đăng bài: {error.strerror or error}"}
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
