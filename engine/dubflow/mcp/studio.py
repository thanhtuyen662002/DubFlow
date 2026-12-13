"""MCP tools for DubFlow's other makers (#996): Bán hàng (product videos) first.

A tool makes exactly the run the app's page makes: ``<base>\\DubFlow Output\\Ban hang - <name>\\run-<id>`` with
``.dubflow-work\\spec.json`` and ``status.json``, the app's run record, and ``python -m engine.dubflow.product`` started
in the background with its output in ``engine-stdout.log`` / ``engine-stderr.log``. The app lists such runs by
scanning, so a video an agent starts shows up in Bán hàng with its progress, and opens in Chỉnh sửa as DubFlow's own.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from engine.dubflow.docu.project import DocuError, write_json
from engine.dubflow.mcp import appseen, voices as cloud_voices

PRODUCT_PREFIX = "Ban hang - "
_RUN = re.compile(r"^run-[0-9a-f]{12}$")
VOICE_MANIFEST = Path("models") / "manifests" / "production-vieneu-v1.json"
TEMPLATES = {"ban-tin": "Bản tin: ảnh/clip ở trên, bảng xanh ở dưới với tên, phụ đề và giá trên ô đỏ",
             "toan-man-hinh": "Toàn màn hình: ảnh/clip phủ kín khung dọc",
             "chi-chu": "Chỉ chữ: không ảnh, chữ trên nền màu hoặc ảnh nền"}
# The page's choices (#1115), as product.rs checks them: product/project.py LEVELS and CLEAN_MODES, product.rs
# MAX_CLIP_SOUND and CTA_MAX_CHARS.
MASTERING_LEVELS = ("off", "light", "balanced", "dynamic")
# "strong" (the name in the Product-First brief) is "dynamic" (Mạnh), as product.json reads it
LEVEL_ALIASES = {"strong": "dynamic"}
CLEAN_MODES = ("off", "cover", "crop")
MAX_CLIP_SOUND = 0.3
CTA_MAX_CHARS = 80
CLIP_EXTENSIONS = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v")
# Hiệu ứng phụ đề (#1141): create_product_video's arguments and the subtitle_options key each one sets (product/subtitles.py)
SUBTITLE_ARGS = {"subtitle_style": "style", "subtitle_text_color": "text_color", "subtitle_highlight_color": "highlight_color",
                 "subtitle_position": "position", "subtitle_font_scale": "font_scale", "emphasize_keywords": "emphasize_keywords",
                 "subtitle_backdrop": "backdrop"}
# #1168: when the red price box shows, and Toàn màn hình's 9:16 safe area (product.json's look_options)
PRICE_DISPLAYS = ("always", "ending", "hidden")
_PRICE_TEXT = ("When the red price box shows: always (the whole video), ending (only the last 6 s, or the last quarter of a video "
               "under 24 s, fading in; choose it for products from 500K up so the price does not scare viewers off in the first "
               "seconds), hidden (never: the price is said in the narration or captions)")
_SAFE_TEXT = ("Toàn màn hình only: keep the captions, the price and the bottom CTA label inside the 9:16 safe area (their bottom at "
              "least 400 px above the frame's bottom, 120 px clear on the right) so TikTok, Reels and Shorts do not cover them; "
              "recommended for every toan-man-hinh video")
_BACKDROP_TEXT = ("Nền tối mờ sau chữ: a translucent black box behind each animated caption chunk so white and highlighted words "
                  "read on white or busy footage (animated styles only)")
_COLOUR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_STYLE_TEXT = ("classic: the captions of before (up to 2 lines, no animation); karaoke_pop: 3-5 words a line, the spoken word "
               "turns the highlight colour and pops a little; word_box: a box in the highlight colour moves under the spoken word; "
               "pop_chunk: each 3-5 word group bounces in, numbers coloured; slide_fade: 4-6 word groups slide up and fade in")
_POSITION_TEXT = ("Toàn màn hình only (Bản tin keeps them in its panel between the name and the price, Chỉ chữ under the price): "
                  "auto and lower above the price box, center, upper")
_KEYWORD_TEXT = ("Colour numbers, prices and units (at most 40 % of a line) in the highlight colour; words written **like this** in a "
                 "script are coloured anyway (the voice and the .srt never see the stars)")


def _tool(name: str, description: str, properties: dict[str, Any], required: list[str], *, read_only: bool = False) -> dict[str, Any]:
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties, "required": required, "additionalProperties": False},
            "annotations": {"readOnlyHint": read_only}}


_RUN_ARG = {"type": "string", "description": "The run folder (…\\DubFlow Output\\Ban hang - <name>\\run-<id>) from create_product_video "
            "or list_product_videos"}


def project_schema() -> dict[str, Any]:
    """The fields of a SKU project a client may set (``product/project.py::EDITABLE``), with the app's limits."""
    from engine.dubflow.product import project as sku

    text = lambda limit, description: {"type": "string", "maxLength": limit, "description": description}  # noqa: E731
    properties = {
        "sku_id": text(64, "The shop's SKU code"),
        "source_platform": {"type": "string", "enum": list(sku.PLATFORMS)},
        "product_url": {"type": "string", "maxLength": 2048, "description": "https link of the product on Shopee VN / TikTok Shop, or of "
                        "its 1688 / Taobao / Tmall listing"},
        "affiliate_link": {"type": "string", "maxLength": 2048, "description": "The user's own https affiliate link (Shopee VN, shope.ee, "
                           "shp.ee, TikTok Shop); goes in the post's pinned comment"},
        "shop_name": text(120, "Shop name"), "commission_rate": text(20, "As the affiliate page shows it, e.g. '12%'"),
        "price": text(60, "e.g. '299.000đ'"), "name": text(120, "Product name, shown on screen"),
        "features": {"type": "array", "maxItems": sku.MAX_FEATURES, "items": {"type": "string", "maxLength": 200}},
        "target_audience": text(200, "Who it is for"), "extra_notes": text(500, "Notes for the scripts"),
        "source_text": text(12000, "The product page text the scripts are written from"),
        "source_keywords_zh": {"type": "array", "maxItems": sku.MAX_KEYWORDS, "items": {"type": "string", "maxLength": 100},
                               "description": "Chinese search words for footage (from the 1688/Taobao listing)"},
        "footage_items": {"type": "array", "maxItems": sku.MAX_FOOTAGE, "description": "Photos and clips, in order (replaces the list)",
                          "items": {"type": "object", "additionalProperties": False, "required": ["path"], "properties": {
                              "path": {"type": "string", "description": "Absolute path of a photo or clip"},
                              "origin": {"type": "string", "enum": list(sku.ORIGINS), "description": "Where it came from; default local"},
                              "page_url": {"type": "string", "description": "The page it was found on (https, a known source)"},
                              "use": {"type": "boolean", "description": "Used in the video; default true"}}}},
        "scripts": {"type": "array", "maxItems": sku.MAX_SCRIPTS, "items": {"type": "object", "additionalProperties": False,
                    "required": ["text"], "properties": {"text": {"type": "string", "maxLength": 3000}, "use": {"type": "boolean"}}}},
        "voice_id": {"type": "string", "description": "From list_vietnamese_voices"},
        "speed": {"type": "number", "minimum": 1.0, "maximum": 1.3}, "template": {"type": "string", "enum": list(TEMPLATES)},
        "background": {"type": "string", "description": "A background of the app's library (its 64-hex id); empty for none"},
        "background_focus": {"type": "object", "additionalProperties": False, "properties": {
            "x": {"type": "number", "minimum": 0, "maximum": 1}, "y": {"type": "number", "minimum": 0, "maximum": 1}}},
        "music": {"type": "string", "description": "Absolute path of a music file (MP3, M4A, AAC, WAV, OGG, FLAC)"},
        "music_volume": {"type": "number", "minimum": 0, "maximum": 1},
        "mastering_level": {"type": "string", "enum": [*sku.LEVELS, "strong"],
                            "description": "Tối ưu hậu kỳ tự động for the page's next render; strong is dynamic (Mạnh)"},
        "subtitle_options": subtitle_schema(),
        "look_options": look_schema(),
    }
    assert set(properties) == set(sku.EDITABLE), "the schema lists exactly the editable fields"
    return {"type": "object", "additionalProperties": False, "properties": properties}

def subtitle_schema() -> dict[str, Any]:
    """product.json's ``subtitle_options`` (Hiệu ứng phụ đề, #1141), as ``product/subtitles.py::normalize`` keeps it."""
    from engine.dubflow.product import subtitles

    colour = lambda description: {"type": "string", "pattern": _COLOUR.pattern, "description": description}  # noqa: E731
    return {"type": "object", "additionalProperties": False,
            "description": "Hiệu ứng phụ đề for the page's next render (and create_product_video with product_project); only the "
                           "keys given change",
            "properties": {
                "style": {"type": "string", "enum": list(subtitles.STYLES), "description": _STYLE_TEXT},
                "text_color": colour("#RRGGBB; default #FFFFFF"),
                "highlight_color": colour("#RRGGBB; default #FFD400"),
                "position": {"type": "string", "enum": list(subtitles.POSITIONS), "description": _POSITION_TEXT},
                "font_scale": {"type": "number", "minimum": subtitles.MIN_SCALE, "maximum": subtitles.MAX_SCALE,
                               "description": "Caption size, 0.85-1.3 (2 decimals); default 1"},
                "emphasize_keywords": {"type": "boolean", "description": _KEYWORD_TEXT + "; default true"},
                "backdrop": {"type": "boolean", "description": _BACKDROP_TEXT + "; default true for a new project"}}}


def look_schema() -> dict[str, Any]:
    """product.json's ``look_options`` a client may set (#1168): when the price shows and the 9:16 safe area."""
    return {"type": "object", "additionalProperties": False,
            "description": "For the page's next render (and create_product_video with product_project); only the keys given change",
            "properties": {"price_display": {"type": "string", "enum": list(PRICE_DISPLAYS), "description": _PRICE_TEXT},
                           "safe_area": {"type": "boolean", "description": _SAFE_TEXT + "; default true for a new project"}}}


def _subtitle_properties() -> dict[str, Any]:
    from engine.dubflow.product import subtitles

    return {
        "subtitle_style": {"type": "string", "enum": list(subtitles.STYLES), "description": "Hiệu ứng phụ đề; default classic (or the "
                           "product_project's). " + _STYLE_TEXT},
        "subtitle_text_color": {"type": "string", "pattern": _COLOUR.pattern, "description": "Caption colour #RRGGBB; default #FFFFFF"},
        "subtitle_highlight_color": {"type": "string", "pattern": _COLOUR.pattern,
                                     "description": "Colour of the spoken word, the box and coloured words, #RRGGBB; default #FFD400"},
        "subtitle_position": {"type": "string", "enum": list(subtitles.POSITIONS), "description": _POSITION_TEXT + "; default auto"},
        "subtitle_font_scale": {"type": "number", "minimum": subtitles.MIN_SCALE, "maximum": subtitles.MAX_SCALE,
                                "description": "Caption size, 0.85-1.3; default 1"},
        "emphasize_keywords": {"type": "boolean", "description": _KEYWORD_TEXT + "; default true"},
        "subtitle_backdrop": {"type": "boolean", "description": _BACKDROP_TEXT + "; default the product_project's, else false"},
    }


TOOLS = [
    _tool("list_vietnamese_voices", "DubFlow's Vietnamese voices (VieNeu, on this computer) for product videos and dubbing: voice_id, name, "
          "gender, accent, style.", {}, [], read_only=True),
    _tool("create_product_video", "Make vertical sales videos (Bán hàng) like the app's page: one video per script (1-5 scripts, you write "
          "them in Vietnamese: hook, benefits, price, call to action), spoken by a Vietnamese voice over the product's photos and clips "
          "with captions and the price (chi-chu also shows up to 8 highlight cards). Captions are the classic ones unless "
          "subtitle_style picks an animated style (karaoke_pop, word_box, pop_chunk, slide_fade); **words** in a script are "
          "highlighted on screen and never read aloud. For TikTok/Reels/Shorts use toan-man-hinh with safe_area true; "
          "price_display ending for products from 500K up; subtitle_backdrop keeps animated captions readable on white footage. Write prices, numbers and units in digits (169K, 299.000đ, 1,5 triệu, 15%, "
          "3s, 65W, 2000mAh, 4K): captions show the digits and the VieNeu voice reads them in Vietnamese words. "
          "[display|spoken] shows display and reads spoken (e.g. [Baseus|Bây sớt], also inside **…**). "
          "Starts in the background (a minute or more per video); poll "
          "get_product_video. The run appears in the app's Bán hàng list and opens in Chỉnh sửa.",
          {"name": {"type": "string", "maxLength": 120, "description": "Product name, shown on screen"},
           "price": {"type": "string", "maxLength": 60, "description": "e.g. '299.000đ'"},
           "scripts": {"type": "array", "minItems": 1, "maxItems": 5, "items": {"type": "string", "maxLength": 3000},
                       "description": "Narration scripts, one video each"},
           "visuals": {"type": "array", "maxItems": 30, "items": {"type": "string"},
                       "description": "Absolute paths of photos (JPG, PNG, WEBP, BMP) or clips (MP4, MOV, MKV, WEBM, AVI, M4V); "
                                      "1-30, none for chi-chu"},
           "template": {"type": "string", "enum": list(TEMPLATES), "description": "; ".join(f"{key}: {text}" for key, text in TEMPLATES.items())},
           "features": {"type": "array", "maxItems": 8, "items": {"type": "string", "maxLength": 200},
                        "description": "Highlights, shown as animated cards by chi-chu only (ban-tin and toan-man-hinh do not show them)"},
           "voice_id": {"type": "string", "description": "From list_vietnamese_voices"},
           "speed": {"type": "number", "minimum": 1.0, "maximum": 1.3, "description": "Default 1.0"},
           "music": {"type": "string", "description": "Absolute path of a music file (MP3, M4A, AAC, WAV, OGG, FLAC)"},
           "music_volume": {"type": "number", "minimum": 0, "maximum": 1, "description": "Default 0.15"},
           "background": {"type": "string", "description": "Absolute path of a background image: the panel under the media for "
                          "ban-tin (an image at least 1.2× taller than wide fills the whole frame), the whole frame for chi-chu; "
                          "toan-man-hinh uses none"},
           "output_root": {"type": "string", "description": "Folder that gets 'DubFlow Output'; default the active profile's "
                           "output_folder (Thư mục kết quả), else next to the first visual, or Videos"},
           # Product-First (#1115): each one left out keeps the render exactly as before.
           "product_project": {"type": "string", "description": "A SKU project (project_dir from list_product_projects or "
                               "create_product_project): the run is made in its folder and recorded in its renders, and its post "
                               "package (export_product_post_package) is written when the run finishes. Photos and clips from "
                               "Khám phá, 1688, Taobao, Shopee or Hàng đợi must have passed verify_product_match (or been confirmed by the "
                               "user in the app) when the project has reference photos. output_root is not used with it."},
           "mastering_level": {"type": "string", "enum": [*MASTERING_LEVELS, *LEVEL_ALIASES], "description": "Tối ưu hậu kỳ tự động; default off; strong is dynamic (Mạnh). "
                               "Anything but off is handed to the DubFlow app (it must be open), which adds the vision AI chosen in "
                               "Bán hàng with the user's own key: the answer is a request id, and get_product_video with request "
                               "gives its run. Not for chi-chu."},
           "clean_footage_mode": {"type": "string", "enum": list(CLEAN_MODES), "description": "Làm sạch hình; default off. cover: "
                                  "cover the source's text and logos on each clip; crop: crop a clean frame from each clip. Photos "
                                  "are left as they are. Not for chi-chu."},
           "auto_ducking": {"type": "boolean", "description": "Tự giảm nhạc khi có giọng đọc: lower the music under the voice "
                            "(needs music); default false"},
           "clip_sfx_volume": {"type": "number", "minimum": 0, "maximum": MAX_CLIP_SOUND, "description": "Tiếng gốc của clip: "
                               "each clip's own sound under the voice, 0-0.3 (0-30 %); default 0 (silent). Photos have none."},
           "cta_text": {"type": "string", "maxLength": CTA_MAX_CHARS, "description": "Nhãn CTA: a label at the bottom of the "
                        "frame for the whole video, e.g. 'Link mua ở bình luận'; default none"},
           "background_crop": {"type": "object", "additionalProperties": False, "required": ["x", "y"],
                               "properties": {"x": {"type": "number", "minimum": 0, "maximum": 1},
                                              "y": {"type": "number", "minimum": 0, "maximum": 1}},
                               "description": "The part of background kept when it is cropped to the frame (0-1 across and "
                                              "down); default the centre"},
           # Hiệu ứng phụ đề (#1141): each one left out takes the product_project's subtitle_options, else the classic default
           **_subtitle_properties(),
           # #1168: each one left out takes the product_project's look_options, else the render of before
           "price_display": {"type": "string", "enum": list(PRICE_DISPLAYS), "description": _PRICE_TEXT
                             + "; default the product_project's, else always"},
           "safe_area": {"type": "boolean", "description": _SAFE_TEXT + "; default the product_project's, else false"},
           # Issue #1147: the profile's cloud voice (VieNeu voice_id stays the voice read when no key can read it)
           "voice_service": cloud_voices.RUN_VOICE_SERVICE_ARG, "voice_key": cloud_voices.VOICE_KEY_ARG},
          ["name", "scripts", "voice_id"]),
    _tool("get_product_video", "Progress and results of a product video run: state (RUNNING, COMPLETED, FAILED, CANCELLED), how many "
          "videos are done, the message, and the finished MP4 files. Give run, or request (the id create_product_video returned when "
          "it handed the render to the app): then request_state is WAITING_FOR_APP, IN_APP, STARTED (with the run), REJECTED or "
          "FAILED.",
          {"run": _RUN_ARG, "request": {"type": "string", "description": "An id create_product_video returned (mcp-…)"}}, [],
          read_only=True),
    _tool("list_product_videos", "Product video runs (Bán hàng), newest first, with their state.",
          {"root": {"type": "string", "description": "A 'DubFlow Output' folder; default the one in the active profile's "
                    "output_folder and the user's Videos\\DubFlow Output"}}, [],
          read_only=True),
    _tool("list_product_projects", "SKU projects of Bán hàng (one product each, kept between sessions in "
          "…\\DubFlow Output\\Ban hang - <name> [<sku>]\\product.json), last changed first: project_dir, name, sku_id, revision, and how "
          "many footage items, reference photos and renders each has.",
          {"root": {"type": "string", "description": "A 'DubFlow Output' folder; default the one in the active profile's "
                    "output_folder and the user's Videos\\DubFlow Output"}}, [], read_only=True),
    _tool("get_product_project", "One SKU project as the app keeps it (product.json): the product, links, scripts, footage with each "
          "clip's match check, voice and music choices, and its renders. Use its revision as base_revision for update_product_project. "
          "match_check is the progress of the last match check (verify_product_match); with match_request, that request's state too.",
          {"project_dir": {"type": "string", "description": "From list_product_projects or create_product_project"},
           "match_request": {"type": "string", "description": "An id verify_product_match returned"}}, ["project_dir"],
          read_only=True),
    _tool("create_product_project", "Start a SKU project (it then shows in the app's Bán hàng project list). Links must be https on "
          "Shopee VN / TikTok Shop (product_url may also be the 1688/Taobao/Tmall listing); every text is trimmed and capped as the app "
          "does. Never put a key, cookie or token in it.",
          {"project": {**project_schema(), "description": "The fields to start with (all optional; name and sku_id name the folder)"},
           "output_root": {"type": "string", "description": "Folder that gets 'DubFlow Output'; default the active profile's "
                           "output_folder (Thư mục kết quả), else Videos"}},
          ["project"]),
    _tool("update_product_project", "Change some fields of a SKU project. Saved only when the project is still at base_revision; "
          "otherwise nothing is saved and the current project comes back (saved: false) to apply your change to. footage_items replaces "
          "the list; a file already in it keeps its match check (a client never sets one).",
          {"project_dir": {"type": "string", "description": "From list_product_projects or create_product_project"},
           "base_revision": {"type": "integer", "minimum": 1, "description": "The revision get_product_project returned"},
           "changes": {**project_schema(), "minProperties": 1, "description": "Only the fields to change"}},
          ["project_dir", "base_revision", "changes"]),
    _tool("verify_product_match", "Ask the DubFlow app to check a SKU project's photos and clips against its reference photos with the "
          "user's vision AI (the key stays in the app; reference photos are added in the app). Each item gets MATCH, WARNING or MISMATCH with "
          "a Vietnamese reason; a MISMATCH is unticked from the video. Before a render, footage from Khám phá, 1688, Taobao, Shopee or Hàng đợi must "
          "be MATCH or WARNING (or confirmed by the user in the app). The app must be open. Follow it with get_product_project "
          "(match_request: the id returned).",
          {"project_dir": {"type": "string", "description": "From list_product_projects or create_product_project"},
           "footage_ids": {"type": "array", "minItems": 1, "maxItems": 200, "items": {"type": "string", "pattern": "^f-[0-9a-f]{8}$"},
                           "description": "Only these footage items (ids from get_product_project); default all"}},
          ["project_dir"]),
    _tool("export_product_post_package", "Gói đăng bài of a finished run of a SKU project, in <project>\\post_package\\<run>\\: "
          "titles A and B, a description and hashtags for TikTok, Facebook Reels and YouTube Shorts (tiktok.txt, "
          "facebook_reels.txt, youtube_shorts.txt), and pinned_comment.txt with the SKU name, price and affiliate link exactly as "
          "the project has them. A run's package is written when it finishes; this returns it, makes it again (remake), or "
          "writes your own draft. Every package keeps the rules: no link outside the pinned comment (Facebook Reels' description "
          "never has one), no call to 'the link below' on YouTube Shorts, no mention of an AI voice or a tool, no medical claim; "
          "a draft that breaks one is refused with the reason.",
          {"project_dir": {"type": "string", "description": "From list_product_projects or create_product_project"},
           "run": {"type": "string", "description": "The run: run-<12 hex> (get_product_project's renders[].run) or its folder"},
           "draft": {"type": "object", "additionalProperties": False, "required": ["tiktok", "facebook", "youtube"],
                     "description": "Your own text instead of DubFlow's offline one; the pinned comment is always DubFlow's",
                     "properties": {platform: {"type": "object", "additionalProperties": False,
                                               "required": ["titles", "description", "hashtags"],
                                               "properties": {"titles": {"type": "array", "minItems": 2, "maxItems": 2,
                                                                         "items": {"type": "string"}},
                                                              "description": {"type": "string"},
                                                              "hashtags": {"type": "array", "maxItems": 8, "items": {"type": "string"}}}}
                                    for platform in ("tiktok", "facebook", "youtube")}},
           "remake": {"type": "boolean", "description": "Make DubFlow's offline package again (replacing the one there); default "
                      "false: the package already written is returned as it is"}},
          ["project_dir", "run"]),
    # #1133 / #1137: Kho ứng viên, filled by "Quét danh sách trên trang" in the app (#1303: also at an agent's request).
    _tool("list_affiliate_candidates", "Kho ứng viên: the products collected in DubFlow with \"Quét danh sách trên trang\" (Bán "
          "hàng → Nguồn sản phẩm…, on Shopee, Shopee Affiliate, TikTok Shop or TikTok Creator Center pages the user scrolled "
          "themselves), pressed by the user or run at an agent's request with scan_affiliate_page (open_affiliate_source opens "
          "the page first). Read only: this tool never opens, scans or fetches a page. One item is one shop's listing of one "
          "product (candidate_key: shopee:<item id>, tiktok_shop:<product id>, else <platform>:url:<link>), never merged by title: "
          "ten shops selling one model are ten items, so group look-alikes yourself (the cluster rule of the affiliate playbook). "
          "Each item: candidate_key, platform, shop_id / item_id (\"\" when the link did not show them), title, price_text / "
          "price_vnd, commission_rate_text / commission_rate_pct, commission_amount_text, est_commission_vnd (the card's commission "
          "per order, else round(price × rate / 100)), is_xtra (the card showed HOA HỒNG XTRA), shop_badge (mall, preferred_plus "
          "= Yêu thích+, preferred = Yêu thích, normal), sold_text / sold_count (\"10k+ lượt bán\" → 10000), rating_text, "
          "shop_name, product_url (the Shopee Affiliate / TikTok Creator Center page once seen), image_url, source_page_url, "
          "scanned_at / first_seen_at (ms since 1970), status, note_vi, project_dir. A value the page did not show is empty or null "
          "(a shopee.vn search page shows no commission): say so instead of guessing. The store has no size limit: page through it "
          "with offset and limit while has_more.",
          {"platform": {"type": "string", "enum": ["all", "shopee", "tiktok_shop"], "description": "Default all"},
           "status": {"type": "string", "enum": ["all", "new", "shortlisted", "rejected", "project_created"],
                      "description": "Default new (not judged yet); all for every status"},
           "min_commission_pct": {"type": "number", "minimum": 0, "maximum": 100,
                                  "description": "Only products whose commission rate is known and at least this (percent)"},
           "min_est_commission_vnd": {"type": "integer", "minimum": 0,
                                      "description": "Only products whose estimated commission per order is known and at least this (đồng)"},
           "min_price_vnd": {"type": "integer", "minimum": 0, "description": "Only products whose price is known and at least this (đồng)"},
           "max_price_vnd": {"type": "integer", "minimum": 0, "description": "Only products whose price is known and at most this (đồng)"},
           "shop_badge": {"type": "string", "enum": ["all", "mall", "preferred_plus", "preferred", "normal"],
                          "description": "Default all; mall = Shopee Mall, preferred_plus = Yêu thích+, preferred = Yêu thích"},
           "is_xtra": {"type": "boolean", "description": "true: only HOA HỒNG XTRA products; false: only the others; omit for both"},
           "keyword": {"type": "string", "maxLength": 100, "description": "In the title, shop name or note (case ignored)"},
           "sort_by": {"type": "string", "enum": ["est_commission_desc", "commission_desc", "sold_desc", "price_desc", "scanned_desc"],
                       "description": "Default est_commission_desc (largest commission per order first); an unknown value sorts last"},
           "offset": {"type": "integer", "minimum": 0, "description": "Default 0"},
           "limit": {"type": "integer", "minimum": 1, "maximum": 200, "description": "Default 50"}},
          [], read_only=True),
    _tool("mark_affiliate_candidate", "Records judgements on products of Kho ứng viên (candidate_key from list_affiliate_candidates): "
          "status new, shortlisted, rejected or project_created, and when given note_vi (a short Vietnamese note the user reads in "
          "the app, e.g. \"Dự phòng cho …\" or \"Trùng mẫu — chỉ số kém hơn\") and project_dir (the SKU project made for it, from "
          "create_product_project). One product: candidate_key + status (+ note_vi, project_dir). Several, each its own status (the "
          "cluster rule: one project_created, the rest rejected with a note): updates. Applied in order, a later one for the same "
          "product winning. Only the judgement is written: no product is added, removed or otherwise changed, and a product "
          "scanned again keeps it. Returns updated, the keys not found (missing) and the marked items.",
          {"candidate_key": {"type": "string", "minLength": 1, "maxLength": 200,
                             "description": "One product's candidate_key (with status); omit when using updates"},
           "status": {"type": "string", "enum": ["new", "shortlisted", "rejected", "project_created"]},
           "note_vi": {"type": "string", "maxLength": 500, "description": "Replaces the note; \"\" clears it; omit to keep it"},
           "project_dir": {"type": "string", "description": "A SKU project folder (…\\DubFlow Output\\Ban hang - …) from "
                           "list_product_projects or create_product_project; \"\" clears it; omit to keep it"},
           "updates": {"type": "array", "minItems": 1, "maxItems": 200, "description": "Several judgements at once (instead of candidate_key)",
                       "items": {"type": "object", "additionalProperties": False, "required": ["candidate_key", "status"], "properties": {
                           "candidate_key": {"type": "string", "minLength": 1, "maxLength": 200},
                           "status": {"type": "string", "enum": ["new", "shortlisted", "rejected", "project_created"]},
                           "note_vi": {"type": "string", "maxLength": 500},
                           "project_dir": {"type": "string"}}}}},
          []),
]


def voices(app_root: Path) -> list[dict[str, Any]]:
    path = app_root / VOICE_MANIFEST
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise DocuError("Danh mục giọng tiếng Việt chưa được cài đặt") from error
    return [{key: voice.get(key) for key in ("voice_id", "name", "gender", "accent", "style", "description")}
            for voice in manifest.get("voices") or [] if isinstance(voice, dict) and voice.get("approved")]


def _folder_title(name: str) -> str:
    cleaned = " ".join("".join(" " if ord(c) < 32 or c in '<>:"/\\|?*' else c for c in name).split())
    return cleaned[:40].rstrip(" .") or "san pham"  # product.rs NAME_CHARS


def _absolute_file(value: Any, what: str) -> str:
    path = Path(str(value or ""))
    if not path.is_absolute() or not path.is_file():
        raise DocuError(f"{what}: cần đường dẫn đầy đủ tới một file có thật ({value})")
    return str(path)


def _run_dir(value: Any) -> Path:
    """A product run folder: …\\DubFlow Output\\Ban hang - <name>\\run-<12 hex> with its work folder, not a link."""
    path = Path(str(value or ""))
    if not path.is_absolute():
        raise DocuError("run phải là đường dẫn đầy đủ của thư mục run-…")
    path = path.resolve()
    if (not _RUN.match(path.name) or not path.parent.name.startswith(PRODUCT_PREFIX) or path.parent.parent.name != "DubFlow Output"
            or not (path / ".dubflow-work" / "spec.json").is_file()):
        raise DocuError("Không phải thư mục video bán hàng của DubFlow")
    return path


def _status(run: Path) -> dict[str, Any]:
    try:
        value = json.loads((run / ".dubflow-work" / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        value = {}
    return value if isinstance(value, dict) else {}


def _python(app_root: Path) -> Path:
    bundled = app_root.parent / "runtime" / "python.exe"
    return bundled if bundled.is_file() else Path(sys.executable)


def _spawn(argv: list[str], work: Path, cwd: Path, env: dict[str, str] | None = None) -> None:
    """Start an engine in the background; it outlives this MCP process (the app does the same from its own)."""
    stdout = open(work / "engine-stdout.log", "wb")  # noqa: SIM115 - handed to the child
    stderr = open(work / "engine-stderr.log", "wb")  # noqa: SIM115
    attempts = [0]
    if sys.platform == "win32":
        base = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        # Out of the MCP client's job object when it allows that, so closing the client does not stop the render.
        attempts = [base | 0x01000000, base]  # CREATE_BREAKAWAY_FROM_JOB
    try:
        for index, flags in enumerate(attempts):
            try:
                subprocess.Popen(argv, cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, creationflags=flags,
                                 close_fds=True, env=env)
                return
            except OSError:
                if index == len(attempts) - 1:
                    raise
    finally:
        stdout.close()
        stderr.close()


def _options(args: dict[str, Any], template: str, visuals: list[str], music: str | None) -> dict[str, Any]:
    """The Product-First options (#1115) as the spec keys product.rs writes; each one left out (or off) adds nothing."""
    level = args.get("mastering_level", "off")
    level = LEVEL_ALIASES.get(level, level) if isinstance(level, str) else level
    if level not in MASTERING_LEVELS:
        raise DocuError("mastering_level phải là " + ", ".join(MASTERING_LEVELS))
    clean = args.get("clean_footage_mode", "off")
    if clean not in CLEAN_MODES:
        raise DocuError("clean_footage_mode phải là " + ", ".join(CLEAN_MODES))
    ducking = args.get("auto_ducking", False)
    if not isinstance(ducking, bool):
        raise DocuError("auto_ducking phải là true hoặc false")
    volume = args.get("clip_sfx_volume", 0)
    if isinstance(volume, bool) or not isinstance(volume, (int, float)) or not 0 <= volume <= MAX_CLIP_SOUND:
        raise DocuError("Âm lượng tiếng clip không hợp lệ (0–30%)")
    cta = args.get("cta_text")
    if cta is not None:
        if not isinstance(cta, str) or any(ord(ch) < 32 or ord(ch) == 127 for ch in cta):
            raise DocuError("Nhãn CTA không hợp lệ")
        cta = " ".join(cta.split())
        if len(cta) > CTA_MAX_CHARS:
            raise DocuError(f"Nhãn CTA tối đa {CTA_MAX_CHARS} ký tự")
    crop = args.get("background_crop")
    focus = {"x": 0.5, "y": 0.5}
    if crop is not None:
        if not isinstance(crop, dict) or set(crop) != {"x", "y"} or not all(
                isinstance(crop[key], (int, float)) and not isinstance(crop[key], bool) and 0 <= crop[key] <= 1 for key in ("x", "y")):
            raise DocuError("background_crop phải là {x, y} trong 0–1")
        focus = {"x": float(crop["x"]), "y": float(crop["y"])}
    found: dict[str, Any] = {"focus": focus}
    if level != "off" and template != "chi-chu":
        found["mastering"] = level
    if clean != "off" and template != "chi-chu":
        found["clean_footage"] = {"mode": clean, "cover_style": None, "photos": []}
    # product.rs::audio_options: one level per visual (photos are silent), ducking only with music
    levels = [round(float(volume), 3) if Path(path).suffix.lower() in CLIP_EXTENSIONS else 0.0 for path in visuals]
    heard = template != "chi-chu" and any(levels)
    ducked = ducking and music is not None
    if ducked or heard:
        found["audio"] = {"ducking": ducked, "clip_volumes": levels if heard else []}
    if cta:
        found["cta"] = {"text": cta, "position": "bottom"}
    return found


def _subtitles(args: dict[str, Any], project: dict[str, Any] | None) -> dict[str, Any] | None:
    """Hiệu ứng phụ đề (#1141) as the spec's ``subtitles`` (product.rs::subtitle_options): each argument left out takes the
    SKU project's ``subtitle_options``, else the default; None when everything is the default (the captions of before)."""
    from engine.dubflow.product import subtitles

    chosen = subtitles.normalize((project or {}).get("subtitle_options"))
    for name, key in SUBTITLE_ARGS.items():
        if name not in args:
            continue
        value = args[name]
        if key == "style" and value not in subtitles.STYLES:
            raise DocuError("subtitle_style phải là " + ", ".join(subtitles.STYLES))
        if key == "position" and value not in subtitles.POSITIONS:
            raise DocuError("subtitle_position phải là " + ", ".join(subtitles.POSITIONS))
        if key in ("text_color", "highlight_color") and not (isinstance(value, str) and _COLOUR.match(value)):
            raise DocuError(f"{name} phải là màu dạng #RRGGBB")
        if key == "font_scale" and (isinstance(value, bool) or not isinstance(value, (int, float))
                                    or not subtitles.MIN_SCALE <= value <= subtitles.MAX_SCALE):
            raise DocuError(f"subtitle_font_scale phải trong {subtitles.MIN_SCALE}–{subtitles.MAX_SCALE}")
        if key == "emphasize_keywords" and not isinstance(value, bool):
            raise DocuError("emphasize_keywords phải là true hoặc false")
        if key == "backdrop" and not isinstance(value, bool):
            raise DocuError("subtitle_backdrop phải là true hoặc false")
        chosen[key] = value
    chosen = subtitles.normalize(chosen)
    if chosen["style"] == "classic":
        chosen["backdrop"] = False  # only the animated styles draw it (product.rs::subtitle_options)
    if chosen == subtitles.Options().to_dict():
        return None
    if not chosen["backdrop"]:
        del chosen["backdrop"]  # a spec without it is the one of before #1168
    return chosen


def _look(args: dict[str, Any], project: dict[str, Any] | None, template: str) -> dict[str, Any]:
    """#1168 as spec keys (product.rs::product_render): ``price_display`` when not "always", ``safe_area`` when on for
    Toàn màn hình; each argument left out takes the SKU project's ``look_options``, else the render of before."""
    look = (project or {}).get("look_options") or {}
    display = args.get("price_display", look.get("price_display", "always"))
    if display not in PRICE_DISPLAYS:
        raise DocuError("price_display phải là " + ", ".join(PRICE_DISPLAYS))
    safe = args.get("safe_area", look.get("safe_area", False))
    if not isinstance(safe, bool):
        raise DocuError("safe_area phải là true hoặc false")
    found: dict[str, Any] = {}
    if display != "always":
        found["price_display"] = display
    if safe and template == "toan-man-hinh":
        found["safe_area"] = True
    return found


def _app_request(request: dict[str, Any], data_root: Path, now: Any, token: Any, voice: dict[str, Any] | None = None) -> dict[str, Any]:
    """A render with Tối ưu hậu kỳ or the cloud voice (Issue #1147) handed to the running app (the app adds the AI chosen in
    Bán hàng, the profile's cloud voice and their keys)."""
    import secrets
    when = now()
    job_id = f"mcp-{time.strftime('%Y%m%d-%H%M%S', time.gmtime(when))}-{(token or (lambda: secrets.token_hex(4)))()}"
    write_json(data_root / "control" / "inbox" / f"{job_id}.json",
               {"schema_version": 1, "kind": "product_render", "id": job_id,
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when)), "request": request,
                **{name: value for name, value in (voice or {}).items() if value is not None}})
    what = " and ".join(part for part in ("the AI chosen in Bán hàng" if "mastering" in request else "",
                                          "the profile's cloud voice (the key whose credits cover the run)" if voice else "") if part)
    return {"request": job_id, "state": "WAITING_FOR_APP", "videos_planned": len(request["variants"]), "template": request["template"],
            **appseen.submitted(data_root),
            "next": f"get_product_video with request: this id. DubFlow must be open; it starts the render within seconds with {what} "
                    "(the keys stay in the app), then request_state is STARTED with the run."}


def create_product_video(args: dict[str, Any], install: Any, *, record_run: Any, base_default: Path,
                         spawn: Any = _spawn, allowed: list[Path] | None = None, data_root: Path | None = None,
                         now: Any = time.time, token: Any = None) -> dict[str, Any]:
    """``allowed`` are the DubFlow Output folders a ``product_project`` may be in; ``data_root`` holds the app's inbox
    (a render with Tối ưu hậu kỳ)."""
    from engine.dubflow.product.job import ProductError, load_spec

    name = " ".join(str(args.get("name") or "").split())[:120]
    if not name:
        raise DocuError("Cần tên sản phẩm")
    scripts = args.get("scripts")
    if not isinstance(scripts, list) or not 1 <= len(scripts) <= 5 or not all(isinstance(text, str) and text.strip() for text in scripts):
        raise DocuError("Cần 1–5 kịch bản (mỗi kịch bản một video)")
    template = args.get("template") or "ban-tin"
    if template not in TEMPLATES:
        raise DocuError("Mẫu video phải là " + ", ".join(TEMPLATES))
    visuals = [] if template == "chi-chu" else [_absolute_file(item, "Ảnh/clip") for item in (args.get("visuals") or [])]
    if template != "chi-chu" and not 1 <= len(visuals) <= 30:
        raise DocuError("Cần 1–30 ảnh hoặc clip của sản phẩm")
    voice_id = str(args.get("voice_id") or "")
    if voice_id not in {voice["voice_id"] for voice in voices(install.app_root)}:
        raise DocuError("Giọng không có trong danh mục; xem list_vietnamese_voices")
    music = _absolute_file(args["music"], "Nhạc nền") if args.get("music") else None
    background = _absolute_file(args["background"], "Ảnh nền") if args.get("background") else None
    options = _options(args, template, visuals, music)
    project_dir = None
    project = None
    if args.get("product_project"):
        from engine.dubflow.product import project as sku
        project_dir = sku.project_dir(args["product_project"], allowed or [])
        project = sku.read_project(project_dir)
        # the SKU match gate (product_match.rs::gate); only the user confirms in the app
        stopped = sku.blocked(project, visuals)
        if stopped:
            names = ", ".join(item["name"] for item in stopped[:3]) + (f" và {len(stopped) - 3} mục khác" if len(stopped) > 3 else "")
            raise DocuError(f"{len(stopped)} ảnh/clip lấy từ nguồn ngoài chưa được xác nhận khớp mẫu SKU ({names}). Hãy chạy "
                            "verify_product_match, bỏ clip không khớp khỏi visuals, hoặc nhờ người dùng xác nhận trong app.")
    subtitle_options = _subtitles(args, project)
    if subtitle_options is not None:
        options["subtitles"] = subtitle_options
    options.update(_look(args, project, template))
    price = " ".join(str(args.get("price") or "").split())[:60]
    features = [" ".join(str(item).split()) for item in (args.get("features") or [])]
    # Issue #1147: a run with the profile's cloud voice goes to the app, which holds the keys
    voice = cloud_voices.tool_voice(args, data_root=data_root, use="product")
    if "mastering" in options or voice is not None:
        if data_root is None:
            raise DocuError("Không tìm thấy hộp thư của DubFlow")
        # product.rs ProductRequest; the app adds cpuOnly, the vision AI chosen in Bán hàng and the cloud voice
        request: dict[str, Any] = {
            "name": name, "price": price, "voiceId": voice_id, "variants": [text.strip() for text in scripts], "visuals": visuals,
            "music": music, "musicVolume": float(args.get("music_volume", 0.15)), "background": background, "template": template,
            "features": features, "focus": options["focus"], "speed": float(args.get("speed") or 1.0),
            "outputRoot": None if project_dir else args.get("output_root") or None,
        }
        if "mastering" in options:
            request["mastering"] = options["mastering"]
        if project_dir is not None:
            request["projectDir"] = str(project_dir)
        if "clean_footage" in options:
            request["cleanFootage"] = {"mode": options["clean_footage"]["mode"], "photos": []}
        if "audio" in options:
            request["audio"] = {"ducking": options["audio"]["ducking"], "clipVolumes": options["audio"]["clip_volumes"]}
        if "cta" in options:
            request["cta"] = options["cta"]
        if "subtitles" in options:  # product.rs SubtitleOptions
            chosen = options["subtitles"]
            request["subtitles"] = {"style": chosen["style"], "textColor": chosen["text_color"], "highlightColor": chosen["highlight_color"],
                                    "position": chosen["position"], "fontScale": chosen["font_scale"],
                                    "emphasizeKeywords": chosen["emphasize_keywords"], "backdrop": bool(chosen.get("backdrop"))}
        if "price_display" in options:
            request["priceDisplay"] = options["price_display"]
        if "safe_area" in options:
            request["safeArea"] = True
        return _app_request(request, data_root, now, token, voice)
    if args.get("output_root") and project_dir is None:
        base = Path(str(args["output_root"]))
        if not base.is_absolute() or not base.is_dir():
            raise DocuError("output_root phải là thư mục có thật (đường dẫn đầy đủ)")
    else:
        base = Path(visuals[0]).parent if visuals else base_default
    seed = f"{time.time_ns()}:{os.getpid()}:{name}"
    run_name = f"run-{hashlib.sha256(seed.encode()).hexdigest()[:12]}"
    # A project's runs sit in the project's folder (ADR-0065)
    run = project_dir / run_name if project_dir is not None else base / "DubFlow Output" / f"{PRODUCT_PREFIX}{_folder_title(name)}" / run_name
    work = run / ".dubflow-work"
    spec = {"schema_version": 1, "name": name, "price": price, "voice_id": voice_id,
            "variants": [text.strip() for text in scripts], "visuals": visuals, "music": music,
            "music_volume": float(args.get("music_volume", 0.15)), "background": background, "template": template,
            "speed": float(args.get("speed") or 1.0), "features": features, "focus": options["focus"], "reuse_audio_from": None}
    for key in ("clean_footage", "audio", "cta", "subtitles", "price_display", "safe_area"):
        if key in options:
            spec[key] = options[key]
    work.mkdir(parents=True, exist_ok=False)
    spec_path = work / "spec.json"
    write_json(spec_path, spec)
    try:
        load_spec(spec_path)  # the engine's own check, before anything starts
    except ProductError as error:
        write_json(work / "status.json", {"schema_version": 1, "state": "FAILED", "done": 0, "total": 0, "message": error.message, "videos": []})
        raise DocuError(error.message) from error
    write_json(work / "status.json", {"schema_version": 1, "state": "RUNNING", "done": 0, "total": len(scripts),
                                      "message": "Đang khởi động…", "videos": []})
    record_run("product", run)
    spawn([str(_python(install.app_root)), "-B", "-m", "engine.dubflow.product", "--spec", str(spec_path), "--output-dir", str(run),
           "--app-root", str(install.app_root), "--model-root", str(install.model_root), "--ffmpeg", str(install.ffmpeg),
           "--ffprobe", str(install.ffprobe)], work, install.app_root)
    made = {"run": str(run), "videos_planned": len(scripts), "template": template,
            "next": "get_product_video until state is COMPLETED (about a minute or more per video)"}
    if project_dir is not None:
        from engine.dubflow.product import project as sku
        sku.record_render(project_dir, run.name, len(scripts), "RUNNING", "mcp")
        made["project_dir"] = str(project_dir)
        made["next"] += "; its post package is then in export_product_post_package"
    return made


def product_render_request(data_root: Path, value: Any) -> dict[str, Any]:
    """A render handed to the app (create_product_video with mastering_level): its state, and its run once started."""
    job_id = str(value or "")
    if not _REQUEST_ID.fullmatch(job_id):
        raise DocuError("request phải là mã mcp-… mà create_product_video trả về")
    inbox = data_root / "control" / "inbox"
    if (inbox / f"{job_id}.json").is_file():
        return {"request": job_id, "request_state": "WAITING_FOR_APP", **appseen.waiting(data_root)}
    if (inbox / "rejected" / f"{job_id}.json").is_file():
        try:
            reason = (inbox / "rejected" / f"{job_id}.json.reason.txt").read_text(encoding="utf-8").strip()[:400]
        except OSError:
            reason = ""
        return {"request": job_id, "request_state": "REJECTED", "message": reason or "Ứng dụng không nhận yêu cầu này"}
    if not (inbox / "accepted" / f"{job_id}.json").is_file():
        raise DocuError("Không có yêu cầu tạo video này")
    answer = _small_json(inbox / "results" / f"{job_id}.json") or {}
    state = answer.get("state") if answer.get("state") in ("STARTED", "REJECTED", "FAILED") else "IN_APP"
    found = {"request": job_id, "request_state": state, "message": str(answer.get("message") or "DubFlow đang nhận yêu cầu")[:400]}
    if state == "STARTED" and isinstance(answer.get("run"), str):
        found.update(product_video(answer["run"]))
    return found


def product_video(run_value: Any) -> dict[str, Any]:
    run = _run_dir(run_value)
    status = _status(run)
    videos = sorted(str(path) for path in run.glob("*.mp4"))
    return {"run": str(run), "state": status.get("state"), "done": status.get("done"), "total": status.get("total"),
            "message": status.get("message"), "videos": videos}


def list_product_videos(roots: list[Path]) -> list[dict[str, Any]]:
    found = []
    for root in roots:
        for title in sorted(root.glob(PRODUCT_PREFIX + "*")):
            for run in title.glob("run-*"):
                if _RUN.match(run.name) and (run / ".dubflow-work" / "spec.json").is_file():
                    status = _status(run)
                    found.append({"run": str(run), "name": title.name[len(PRODUCT_PREFIX):], "state": status.get("state"),
                                  "created": run.stat().st_mtime, "videos": len(list(run.glob("*.mp4")))})
    return sorted(found, key=lambda item: -item["created"])[:60]


def record_run(data_root: Path):
    """The app's run record (edit.rs record_run_in) for a run of ``kind``."""
    def write(kind: str, run: Path) -> None:
        folder = run.resolve()
        key = hashlib.sha256(str(folder).lower().encode("utf-8")).hexdigest()[:20]
        path = data_root / "control" / "runs" / f"{key}.json"
        write_json(path, {"schema_version": 1, "kind": kind, "dir": str(folder)})
    return write


CANDIDATE_TOOLS = frozenset({"list_affiliate_candidates", "mark_affiliate_candidate"})
PROJECT_TOOLS = frozenset({"list_product_projects", "get_product_project", "create_product_project", "update_product_project",
                           "verify_product_match", "export_product_post_package"})
_FOOTAGE_ID = re.compile(r"f-[0-9a-f]{8}")
_REQUEST_ID = re.compile(r"mcp-[0-9a-z-]{8,64}")  # dubbing.ID: the ids the inbox accepts


def _small_json(path: Path) -> dict[str, Any] | None:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 256 * 1024:
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def match_check(folder: Path) -> dict[str, Any] | None:
    """The last match check's progress (``.match\\status.json``), as the app shows it."""
    value = _small_json(folder / ".match" / "status.json")
    if value is None:
        return None
    return {key: value[key] for key in ("state", "done", "total", "message", "counts", "request_id", "error_code") if key in value}


def match_request(data_root: Path, value: Any) -> dict[str, Any]:
    """The state of a verify_product_match request in the app's inbox."""
    job_id = str(value or "")
    if not _REQUEST_ID.fullmatch(job_id):
        raise DocuError("match_request phải là mã mcp-… mà verify_product_match trả về")
    inbox = data_root / "control" / "inbox"
    if (inbox / f"{job_id}.json").is_file():
        return {"id": job_id, "state": "WAITING_FOR_APP", **appseen.waiting(data_root)}
    if (inbox / "rejected" / f"{job_id}.json").is_file():
        try:
            reason = (inbox / "rejected" / f"{job_id}.json.reason.txt").read_text(encoding="utf-8").strip()[:400]
        except OSError:
            reason = ""
        return {"id": job_id, "state": "REJECTED", "message": reason or "Ứng dụng không nhận yêu cầu này"}
    if not (inbox / "accepted" / f"{job_id}.json").is_file():
        raise DocuError("Không có yêu cầu kiểm định này")
    answer = _small_json(inbox / "results" / f"{job_id}.json") or {}
    state = answer.get("state") if answer.get("state") in ("STARTED", "REJECTED", "FAILED") else "IN_APP"
    return {"id": job_id, "state": state, "message": str(answer.get("message") or "DubFlow đang nhận yêu cầu")[:400]}


def verify_product_match(folder: Path, project: dict[str, Any], ids: Any, *, data_root: Path,
                         now: Any = time.time, token: Any = None) -> dict[str, Any]:
    """Hands a match check to the running app through its inbox (the app holds the AI key)."""
    import secrets
    if not project["reference_images"]:
        raise DocuError("Dự án chưa có ảnh mẫu SKU; hãy thêm ảnh mẫu trong app (Bán hàng → Thêm ảnh mẫu…) trước khi kiểm định.")
    if not project["footage_items"]:
        raise DocuError("Dự án chưa có ảnh hoặc clip để kiểm định.")
    if ids is not None:
        known = {item["id"] for item in project["footage_items"]}
        if not isinstance(ids, list) or not 1 <= len(ids) <= 200 \
                or not all(isinstance(item, str) and _FOOTAGE_ID.fullmatch(item) and item in known for item in ids):
            raise DocuError("footage_ids phải là các id f-… có trong footage_items của dự án")
        ids = list(dict.fromkeys(ids))
    when = now()
    job_id = f"mcp-{time.strftime('%Y%m%d-%H%M%S', time.gmtime(when))}-{(token or (lambda: secrets.token_hex(4)))()}"
    write_json(data_root / "control" / "inbox" / f"{job_id}.json",
               {"schema_version": 1, "kind": "product_match", "id": job_id, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when)),
                "project_dir": str(folder), "footage_ids": ids})
    return {"id": job_id, "state": "WAITING_FOR_APP", **appseen.submitted(data_root),
            "next": "get_product_project with match_request: this id. DubFlow must be open; it starts the check within seconds "
                    "with the AI chosen in Bán hàng, then match_check shows the progress and footage_items[].match the results."}


def export_post_package(folder: Path, args: dict[str, Any]) -> dict[str, Any]:
    """Gói đăng bài (#1114) of one of the project's runs: the one written, DubFlow's offline one again (remake), or the
    client's draft held to the same rules."""
    from engine.dubflow.product import post
    run = args.get("run")
    if not isinstance(run, str) or not run.strip():
        raise DocuError("Cần run: run-<12 ký tự> của dự án")
    name = run.strip()
    if "\\" in name or "/" in name:
        path = Path(name)
        if not path.is_absolute() or path.resolve().parent != folder:
            raise DocuError("run phải là thư mục run-… nằm trong dự án này")
        name = path.name
    draft, remake = args.get("draft"), args.get("remake", False)
    if not isinstance(remake, bool):
        raise DocuError("remake phải là true hoặc false")
    if draft is not None and remake:
        raise DocuError("Chọn draft hoặc remake, không dùng cả hai")
    try:
        package = post.export(folder, name, draft=draft, keep=draft is None and not remake, by="mcp")
    except post.PostError as error:
        raise DocuError(f"{error.code}: {error.message}") from None
    target = folder / post.PACKAGE_DIR / name
    files = [*(post.FILES[platform] for platform in post.PLATFORMS), post.PINNED, post.MANIFEST]
    return {"project_dir": str(folder), "run": name, "folder": str(target), "files": [str(target / file) for file in files],
            "package": package}


def product_projects(name: str, args: dict[str, Any], *, roots: list[Path], allowed: list[Path], base: Path,
                     remember: Any, data_root: Path | None = None) -> Any:
    """The SKU project tools (ADR-0065). ``roots`` are the folders to list, ``allowed`` the DubFlow Output folders a
    project may be opened in, ``base`` where a new one goes; ``remember`` lets this session open a folder it just made;
    ``data_root`` holds the app's inbox (verify_product_match)."""
    from engine.dubflow.product import project as sku

    if name == "list_product_projects":
        return sku.list_projects(roots)
    if name == "create_product_project":
        folder, made = sku.create_in(base, args.get("project"), "mcp")
        remember(folder.parent.resolve())
        return {"project_dir": str(folder), "project": made,
                "next": "update_product_project with base_revision 1 to add scripts, footage or links; the app lists it in Bán hàng"}
    folder = sku.project_dir(args.get("project_dir"), allowed)
    if name == "get_product_project":
        found = {"project_dir": str(folder), "project": sku.read_project(folder), "match_check": match_check(folder)}
        if args.get("match_request") is not None and data_root is not None:
            found["match_request"] = match_request(data_root, args["match_request"])
        return found
    if name == "verify_product_match":
        if data_root is None:
            raise DocuError("Không tìm thấy hộp thư của DubFlow")
        return verify_product_match(folder, sku.read_project(folder), args.get("footage_ids"), data_root=data_root)
    if name == "export_product_post_package":
        return export_post_package(folder, args)
    return sku.update_in(folder, args.get("changes"), args.get("base_revision"), "mcp")


def affiliate_candidates(name: str, args: dict[str, Any], *, data_root: Path, allowed: list[Path]) -> Any:
    """Kho ứng viên (#1133): ``list_affiliate_candidates`` reads the store the app's scans fill; ``mark_affiliate_candidate``
    writes a judgement, with a project folder checked like the SKU project tools (one of ``allowed``)."""
    from engine.dubflow.product import candidates, project as sku

    if name == "list_affiliate_candidates":
        return candidates.list_candidates(data_root, args)
    return candidates.mark(data_root, args, project_folder=lambda value: sku.project_dir(value, allowed))


__all__ = ["CANDIDATE_TOOLS", "PROJECT_TOOLS", "TOOLS", "affiliate_candidates", "create_product_video", "export_post_package", "list_product_videos", "product_projects",
           "product_render_request", "product_video", "project_schema", "record_run", "voices"]
