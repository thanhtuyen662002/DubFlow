"""DubFlow's Model Context Protocol server over stdio (ADR-0049, phase 4b).

Newline-delimited JSON-RPC 2.0 on stdin/stdout, standard library only, so the
bundled runtime needs no extra package. Logs go to stderr; stdout carries
protocol messages only.
"""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import Any, Callable, TextIO

from engine.dubflow.mcp import affiliate_source, dubbing, editing, outputs, profiles, sources, studio, voices as cloud_voices
from engine.dubflow.mcp.activity import Activity, client_name, default_path
from engine.dubflow.docu import (archives, capcut_draft, clean_tools, edit_layers, filmvoice, intake, mcp_tools, motion, narration,
                                 overlays, planopts, prescan, roughcut, screenrec, stagetime, stills, visual)
from engine.dubflow.docu import script as docu_script
from engine.dubflow.docu.project import DocuError, load_spec, script_path, set_language, spec_path

PROTOCOL = "2025-06-18"
SUPPORTED = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER = {"name": "dubflow", "title": "DubFlow", "version": "2"}
INSTRUCTIONS = ("Tools for DubFlow, the video studio on this computer. Finding footage: search_sources (Bilibili, YouTube and SkyPixel at "
                "once; add list_footage_suffixes such as 空镜 or 航拍 4K for clean B-roll; get_trends for topics) -> download_video "
                "(reports the quality it got). Sales videos (Bán hàng): list_vietnamese_voices -> write 1-5 Vietnamese scripts yourself "
                "-> create_product_video with the product's photos/clips -> get_product_video until COMPLETED. A product the user keeps "
                "between sessions is a SKU project (list_product_projects, create_product_project, get_product_project, then "
                "update_product_project with its revision as base_revision; verify_product_match has the app check its footage against "
                "the reference photos; create_product_video with product_project renders into it, and export_product_post_package "
                "gives a finished run's titles, descriptions, hashtags and pinned comment for TikTok, Facebook Reels and YouTube "
                "Shorts). Products to choose from: list_affiliate_candidates reads Kho ứng viên, which the app's "
                "\"Quét danh sách trên trang\" fills: the user presses it, or open_affiliate_source opens a Shopee / TikTok page in "
                "the open app, the user scrolls it, and scan_affiliate_page scans what it shows (never scroll, page or loop keywords "
                "yourself; get_affiliate_source_state says what is open) (status new and the largest estimated commission per order first by default; filter "
                "by commission, estimated commission, price, shop badge, Xtra, keyword; page with offset while has_more); one item is "
                "one shop's listing, never merged by title; mark_affiliate_candidate records shortlisted / rejected / project_created "
                "with a note, for one product or several (updates). "
                "Dubbing (lồng tiếng) a video into Vietnamese: download_video if it is a link -> queue_dubbing_job (the DubFlow app "
                "must be open; it runs the job in its queue) -> get_dubbing_job until COMPLETED. "
                "From a dubbed video (list_dubbed_videos, get_dubbed_video for its subtitles): make_shorts, make_landscape_16x9 "
                "(a vertical video to 16:9), package_video (spoken intro/outro and music), suggest_post, then get_video_job; "
                "create_compilation joins 2-30 dubbed videos (get_compilation). "
                "Editing a dubbed video in Chỉnh sửa: get_edit -> change the draft (parts, transitions, texts, overlays, sounds, "
                "frame) -> save_edit with export true -> get_edit_job until COMPLETED (the app must be open). "
                "Documentary projects (Phim tài liệu): "
                "search_sources -> download_video (2-15 sources, 6-12 give the richest B-roll; search_archives -> "
                "download_archive_item adds licensed archive photos and films from Wikimedia Commons and the Internet Archive, "
                "credited with their licence; a picture becomes a still with Ken Burns motion; a tutorial records the screen with "
                "record_screen, marking each step, and adds it as a screen source) -> "
                "create_project (speech is recognised when a source has no .srt; music-only B-roll is fine) -> get_script_brief -> "
                "write the script yourself and "
                "save_script -> narrate -> plan_visuals -> render_rough_cut. An existing one: list_projects, then inspect_timeline_state. "
                "A German film (create_project language de, or set_film_language) gets a German brief and number checks and is "
                "narrated with a cloud voice. "
                "Clean picture (no burned-in text, no blur covers): framing clean crops every slice to its own text-free window "
                "(zoom up to 1.3x, 1.5x on 4K); find_clean_windows shows a source's windows, check_clean_window reads what a crop "
                "shows at source resolution, verify_clean_plan reads every slice and replaces the ones with text by unused clean footage, "
                "plan_visuals {replace: [{scene_id, index}]} does the same for slices you choose (never footage another slice "
                "shows; prefer it to a hand pick with replace_timeline_clip), add_sources grows the "
                "pool (up to 80; point slices at a new source, no new plan needed; NonCommercial licences are flagged), check_film checks a render frame by frame (flash frames, text, black bars, blur and compression blocks, and the plan's continuity: A/B/A splits, jump cuts, short slices, repeated shots) before anyone sees it; after a few slices change, check_film again re-reads only around them; check_film {baseline: {project, render}} checks a German version or a final render only where it differs from an already-checked one. plan_visuals keeps presenter and interview stretches (found with a face detector) for scenes that ask for a person; set_source_subject says what a source shows (another bridge, a presenter's stretches) so plan_visuals keeps it out of the wrong scenes. "
                "render_rough_cut save_as keeps a render by name; make_edit_draft turns a full render and a picture+voice render into the "
                "layered Chỉnh sửa draft the user edits (the hand-off; never a CapCut export); export_upload_package builds the YouTube "
                "folder (a source's creator comes from download_video or set_source_credit; one without is credited by its title and link; "
                "credits too long for the description go to 05_pinned_comment.txt, which the user posts and pins under the video). "
                "Plan edits (replace_timeline_clip, apply_smart_label_overlay, adjust_pacing_and_transitions, set_framing) take effect after "
                "render_rough_cut. Not limited to the planned slices: edit_scene_cuts cuts a scene freely (any number of cuts, any "
                "length, source and start, each with its own cover), edit_timeline_cuts lays cuts along the film's time across "
                "scenes, set_source_cover sets a source's caption band and logo boxes, reset_scene_cuts gives scenes back to the plan. "
                "Use get_frame to look at a moment, e.g. to read a foreign label before covering it. "
                "set_cta adds a like-and-subscribe line mid-film and a comment-and-subscribe line at the end, in the narrator's "
                "voice, as inserts: the checked picture stays as it was and everything after an insert shifts with it. "
                "Settings profiles (one per project or channel: job defaults, folders, subtitle and cover look, AI, glossaries, "
                "cloud voice…): list_profiles, get_profile, describe_settings, update_profile_settings (full access), "
                "create_profile, set_active_profile; queue_dubbing_job takes profile. A profile's note is that project's working "
                "memory (how its videos are made, any length): read it with get_profile before working for a channel, and keep "
                "it current with update_profile_note (append a lesson, or replace it).")

# #1281: the settings profile a documentary is narrated with.
_FILM_PROFILE = {"type": "string", "description": "The settings profile (id p-… or name, from list_profiles) whose cloud voice "
                                                  "narrates this film, kept with the project; default the active profile"}
# A cloud voice's own speed range (ElevenLabs voice_settings, Vibi.pro), as the app's agent runs keep to it.
CLOUD_SPEEDS = {"elevenlabs": (0.7, 1.2), "vibi": (0.5, 2.0)}
_PROJECT = {"type": "string", "description": "The project's run folder (…\\Phim tai lieu - <title>\\run-<id>), from list_projects; "
            "it must be in a default DubFlow Output folder (the active profile's output_folder or Videos) or one passed to "
            "list_projects as root"}


def _tool(name: str, description: str, properties: dict[str, Any], required: list[str], *, read_only: bool = False) -> dict[str, Any]:
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties, "required": required, "additionalProperties": False},
            "annotations": {"readOnlyHint": read_only}}


_BAND = {"type": ["object", "null"], "additionalProperties": False, "required": ["top", "bottom"],
         "description": "The burned-in caption band, as fractions of the source frame's height (top above bottom); null: no band",
         "properties": {"top": {"type": "number", "minimum": 0, "maximum": 1}, "bottom": {"type": "number", "minimum": 0, "maximum": 1}}}
_LOGOS = {"type": "array", "maxItems": 16, "description": "Logo / watermark boxes [x, y, width, height], fractions of the source frame",
          "items": {"type": "array", "minItems": 4, "maxItems": 4, "items": {"type": "number", "minimum": 0, "maximum": 1}}}
_COVER = {"type": ["object", "null"], "additionalProperties": False, "properties": {"band": _BAND, "logos": _LOGOS},
          "description": "This cut's own cover (blurred and darkened in place), for footage whose captions or logos differ from the "
                         "rest of its source; omit or null for the source's cover"}
_CROP = {"type": ["object", "null"], "additionalProperties": False, "required": ["x", "y", "size"],
         "description": "This cut's own window of the source (clean framing, ADR-0062): x, y and size as fractions of the "
                        "source's largest centred 16:9 rectangle; zoom = 1/size, at most 1.3 (1.5 on 4K). Shown whole, never "
                        "covered. Omit: in the clean framing the text-free one the scan allows; null: the whole frame",
         "properties": {"x": {"type": "number", "minimum": 0, "maximum": 1}, "y": {"type": "number", "minimum": 0, "maximum": 1},
                        "size": {"type": "number", "minimum": 0.6, "maximum": 1}}}
_WINDOW = {"type": "object", "additionalProperties": False, "description": "A 16:9 window over the picture: centre x and y "
           "(fractions of its width and height) and zoom (1 = the largest 16:9 window that fits, 2 = half as wide)",
           "properties": {"x": {"type": "number", "minimum": 0, "maximum": 1}, "y": {"type": "number", "minimum": 0, "maximum": 1},
                          "zoom": {"type": "number", "minimum": 1, "maximum": motion.MAX_ZOOM}}}
_MOTION = {"type": ["object", "null"], "additionalProperties": False,
           "description": "The slice's motion (ADR-0071): a preset, or from/to windows. A still is never shown frozen: without "
                          "one it gets the planner's Ken Burns move (a pan along a panorama, a tilt up a tall picture, else "
                          f"zoom in, pan right, zoom out, pan left in turn, {motion.STILL_AMOUNT * 100:g} %); a video slice keeps "
                          "the plan's gentle push. "
                          "Windows never leave the picture. null gives the slice back to the planner",
           "properties": {
               "preset": {"type": "string", "enum": list(motion.PRESETS)},
               "amount": {"type": "number", "minimum": 0, "maximum": motion.MAX_AMOUNT,
                          "description": f"Strength: a zoom's push or a pan's zoom (0.12 = 12 %); default {motion.STILL_AMOUNT:g}"},
               "focus": {"type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "number", "minimum": 0, "maximum": 1},
                         "description": "Where a zoom goes in, or the middle of a pan: [x, y] of the picture; default [0.5, 0.5]"},
               "from": _WINDOW, "to": _WINDOW,
               "ease": {"type": "string", "enum": list(motion.EASES), "description": "Default smooth (eases in and out)"},
               "start": {"type": "number", "minimum": 0, "maximum": 60, "description": "Seconds into the slice the move starts; default 0"},
               "length": {"type": "number", "minimum": 0.1, "maximum": 60,
                          "description": "Seconds the move takes, then it holds (e.g. 0.8 for a focus zoom); default to the slice's end"}}}
_CUT_SOURCE = {"type": "string", "description": "src_01… (inspect_timeline_state lists the sources and their durations)"}
# Shot sizes a source stretch is tagged with (#1254, ``matcher.SIZES``).
SHOT_SIZES = ("aerial", "aerial_water", "ground_wide", "medium", "close")
SHOT_MARKS = ("inset", "fog", "physical_text", "off_topic")
def _option(name: str) -> dict[str, Any]:
    about = {key: value for key, value in planopts.ABOUT[name].items() if key != "about"}
    kind = about.pop("type")
    if kind == "array":
        low, high = about.pop("minimum"), about.pop("maximum")
        about["items"] = {"type": "number", "minimum": low, "maximum": high}
    types = kind if isinstance(kind, list) else [kind]
    if "enum" in about:
        about["enum"] = [*about["enum"], None]
    return {"type": [*types, *([] if "null" in types else ["null"])], **about,
            "description": f"{planopts.ABOUT[name]['about']}. Default {json.dumps(planopts.DEFAULTS[name])}; null: the default"}


_PLAN_OPTIONS = {name: _option(name) for name in planopts.DEFAULTS}
_GRAPHIC = {"type": ["object", "null"], "additionalProperties": False, "required": ["type"],
            "description": "on_screen_graphic in the format of get_script_brief; null removes the scene's graphic",
            "properties": {"type": {"type": "string", "enum": list(docu_script.GRAPHIC_TYPES)},
                           "title": {"type": "string", "maxLength": 60}, "value": {"type": "string", "maxLength": 60},
                           "subtext": {"type": "string", "maxLength": 120},
                           "chart": {"type": "object", "description": "CHART: kind line|bar|table and its data (get_script_brief)"},
                           "route": {"type": "object", "description": "ROUTE: mode and stops [{name, lat, lng}] (get_script_brief)"}}}
_SPEED = {"type": "number", "minimum": visual.SPEED_RANGE[0], "maximum": visual.SPEED_RANGE[1],
          "description": f"Playback speed of the footage ({visual.SPEED_RANGE[0]:g}-{visual.SPEED_RANGE[1]:g}x; 1 its own pace): the "
                         "cut reads speed x its length of its source; a screen step sped up or slowed down"}
_CUT_START = {"type": "number", "minimum": 0, "description": "Seconds into the source where the cut's footage starts"}
_SCENE_CUT = {"type": "object", "additionalProperties": False, "properties": {
    "source_id": _CUT_SOURCE, "start": _CUT_START,
    "at": {"type": "number", "minimum": 0, "description": "Film seconds where this cut starts; default right after the cut before "
           "(the first cut always starts with the scene)"},
    "length": {"type": "number", "minimum": 0.5, "description": "How long this cut lasts (sets where the next one starts); the last "
               "cut runs to the end of the scene"},
    "planned": {"type": "integer", "minimum": 0, "description": "Keep the plan's slice with this index as planned (its footage, or "
                "the satellite map / data slide drawn there). Give its source_id (and start) too to pin it: a slice that "
                "shows something else by now is refused"},
    "graphic": {"type": "integer", "minimum": 0, "description": "Instead of planned: the scene's satellite map or data slide by "
                "its number among them (0 the first), wherever the plan put it; length defaults to its planned length"},
    "cover": _COVER, "crop": _CROP, "motion": _MOTION, "speed": _SPEED}}
_TIMELINE_CUT = {"type": "object", "additionalProperties": False, "required": ["at", "source_id", "start"], "properties": {
    "at": {"type": "number", "minimum": 0, "description": "Film seconds where the cut starts; it runs until the next cut's at"},
    "source_id": _CUT_SOURCE, "start": _CUT_START, "cover": _COVER, "crop": _CROP, "motion": _MOTION, "speed": _SPEED}}

_SOURCE = {"type": "object", "additionalProperties": False, "properties": {
    "video": {"type": "string", "description": "Absolute path of the video (e.g. from download_video), or of a still picture"},
    "image": {"type": "string", "description": "Absolute path of a still picture (" + ", ".join(s.lstrip(".").upper() for s in
              stills.SUFFIXES) + f"; short side at least {stills.MIN_SIDE} px, at most {stills.MAX_PIXELS // 1_000_000} "
              "megapixels) instead of video: shown with Ken Burns motion from the original picture, no speech recognised"},
    "description": {"type": "string", "maxLength": 2000, "description": "A still's caption (what, where, when): its one source line, "
                    "so the script can cite the photo and its facts; without it the still is speechless B-roll"},
    "subtitles": {"type": "string", "description": "Optional .srt of its speech; without it DubFlow recognises the speech (minutes)"},
    "title": {"type": "string", "maxLength": 120}, "url": {"type": "string"}, "creator": {"type": "string"},
    "licence": {"type": ["string", "object"], "description": "Its licence for the credits, e.g. CC BY-SA 4.0, or {name, url}; "
                "download_archive_item's file brings its own"},
    "text_free": {"type": "boolean", "description": "true (add_sources): you looked at every shot of this video and none shows "
                  "burned-in words, a logo, a watermark or black bars, e.g. clean windows cut out beforehand. Its text scan is "
                  "skipped (the slowest one); check_film still reads every frame of the film. Leave it out when unsure"},
    "kind": {"type": "string", "enum": ["video", "screen"], "description": "screen: a screen recording (record_screen's comes "
             "marked): no speech recognised, never cropped or covered, shown whole; a scene citing one of its steps plays that "
             "range in order. A video with no sound track is never sent to speech recognition either"}}}
_ARCHIVE_SOURCE = {"type": "string", "enum": ["commons", "archive"],
                   "description": "commons: Wikimedia Commons; archive: the Internet Archive"}

TOOLS = [
    _tool("discover_videos", "Search one of Bilibili, Douyin or Kuaishou (Chinese keywords). Prefer search_sources, which searches "
          "Bilibili, YouTube and SkyPixel at once. Douyin and Kuaishou, and Bilibili when it asks for verification, need the in-app "
          "Khám phá browser instead.",
          {"platform": {"type": "string", "enum": ["bilibili", "douyin", "kuaishou"]}, "query": {"type": "string"},
           "page": {"type": "integer", "minimum": 1}}, ["platform", "query"], read_only=True),
    _tool("download_video", "Download one video through DubFlow's verified downloader into Videos\\DubFlow Sources: Bilibili (1080p, "
          "4K for a 大会员 login saved in DubFlow), YouTube (up to 2160p), SkyPixel pages (their 1080p MP4, with the licence), Douyin "
          "with a saved session, direct media links. Returns the file and its width, height and quality. Only use footage you have the "
          "right to use.",
          {"url": {"type": "string"}}, ["url"]),
    _tool("search_archives", "Search licensed archive pictures and films for a documentary: Wikimedia Commons (photos, maps, "
          "scans, some films) and the Internet Archive (public-domain films, newsreels, photos), through their official public "
          "APIs. Only public domain, CC0, CC BY and CC BY-SA come back (never NC, ND or GFDL-only); each result has its licence, "
          "author, date, size, description and page. download_archive_item fetches one; its credit and licence then go into "
          "the film's credits and upload package (title, author, source, licence).",
          {"query": {"type": "string", "minLength": 2, "maxLength": 200,
                     "description": "Words to search; English finds most (e.g. Berlin Wall 1989, Hoover Dam construction)"},
           "source": {"type": "string", "enum": ["all", "commons", "archive"], "description": "Default all: both archives"},
           "media": {"type": "string", "enum": ["image", "video"], "description": "Default image"},
           "limit": {"type": "integer", "minimum": 1, "maximum": archives.MAX_LIMIT,
                     "description": f"Results per archive, default {archives.DEFAULT_LIMIT}"},
           "min_width": {"type": "integer", "minimum": 0, "maximum": 8000,
                         "description": f"Commons pictures narrower than this are left out (default {archives.DEFAULT_MIN_WIDTH} px)"},
           "with_files": {"type": "boolean", "description": "Internet Archive: also list each item's picture or video files, "
                          f"the best first (the first {archives.MAX_FILES_LOOKUPS} items)"}},
          ["query"], read_only=True),
    _tool("download_archive_item", "Download one licensed picture or film found with search_archives into Videos\\DubFlow "
          "Sources\\<source>-<id> (or folder), with info.json: title, author, licence, page. The licence is read again from the "
          "archive, never taken from the caller. Returns source, ready for create_project / add_sources (a picture as image, "
          f"with its description). Pictures up to {archives.MAX_IMAGE_BYTES // (1024 * 1024)} MB, films up to "
          f"{archives.MAX_VIDEO_BYTES // (1024 ** 3)} GB.",
          {"source": _ARCHIVE_SOURCE,
           "id": {"type": "string", "maxLength": 250, "description": "search_archives' id: File:… on Commons, the item "
                  "identifier on the Internet Archive"},
           "file": {"type": "string", "maxLength": 300, "description": "Internet Archive: which file (a name from with_files); "
                    "default the item's largest picture or film"},
           "folder": {"type": "string", "description": "An existing folder to save into instead of Videos\\DubFlow Sources"}},
          ["source", "id"]),
    _tool("record_screen", "Record the screen for a tutorial (one recording at a time) with the bundled FFmpeg's gdigrab: "
          "start (area desktop, region [x, y, width, height] or window by its title; fps, mouse pointer, max_minutes as a hard "
          "limit), mark (label: one step, e.g. Open Settings; step N runs from its mark to the next), status, stop, windows (the "
          "open windows to record). stop writes recording.mp4, steps.srt and info.json into Videos\\DubFlow Recordings\\<name> "
          "<time> (or folder) and returns source for create_project / add_sources: a screen source whose steps the script cites.",
          {"action": {"type": "string", "enum": ["start", "mark", "stop", "status", "windows"]},
           "area": {"type": "string", "enum": list(screenrec.AREAS), "description": "start: default desktop (every screen)"},
           "region": {"type": "array", "minItems": 4, "maxItems": 4, "items": {"type": "integer"},
                      "description": "start with area region: x, y, width, height in screen pixels"},
           "window": {"type": "string", "maxLength": 200, "description": "start with area window: its exact title (action windows)"},
           "fps": {"type": "integer", "minimum": screenrec.FPS_MIN, "maximum": screenrec.FPS_MAX,
                   "description": f"start: default {screenrec.FPS_DEFAULT}"},
           "mouse": {"type": "boolean", "description": "start: draw the mouse pointer (default true)"},
           "max_minutes": {"type": "integer", "minimum": 1, "maximum": screenrec.MINUTES_MAX,
                           "description": f"start: FFmpeg stops by itself after this (default {screenrec.MINUTES_DEFAULT})"},
           "name": {"type": "string", "maxLength": screenrec.NAME_CHARS, "description": "start: the recording's name"},
           "folder": {"type": "string", "description": "start: an existing folder instead of Videos\\DubFlow Recordings"},
           "label": {"type": "string", "maxLength": screenrec.LABEL_CHARS, "description": "mark: the step's name"}},
          ["action"]),
    _tool("create_project", "Create a documentary project from 2-15 local videos or still pictures (6-12 give a rich B-roll pool), like "
          "the page's Tạo dự án. A still (image, e.g. an archive photo) gets Ken Burns motion from its original picture; its "
          "description is its one source line. "
          "A source without subtitles has its speech recognised (faster-whisper on this computer, a few minutes per video). "
          "Music-only B-roll (drone, stock, timelapse) needs no .srt: a source with no speech is kept as pictures, marked "
          "speech false in the result's sources (with a note), and has no source lines to cite or numbers to vouch for. "
          "Credits come from download_video's record (creator) or the creator given here; add more later with add_sources. "
          "The project keeps a settings profile (profile, default the active one) whose cloud voice narrates it (#1281); "
          "voice_warning says when that voice does not speak the film's language.",
          {"title": {"type": "string", "maxLength": 120}, "topic": {"type": "string", "maxLength": 600},
           "target_minutes": {"type": "integer", "minimum": 3, "maximum": 20},
           "framing": {"type": "string", "enum": ["none", "letterbox_235", "overscan_108", "clean"],
                       "description": "Default none (full 16:9 frame), like the page's Tạo dự án. clean: every slice cropped to "
                                      "its own text-free window, nothing covered (best for footage with captions, credits or "
                                      "watermarks); letterbox_235 adds 2.35:1 bars that hide low captions"},
           "burn_end_credits": {"type": "boolean", "description": "Burn an end-credits card into the film; default false, like "
                                "the page (sources are credited in the description either way)"},
           "source_language": {"type": "string", "enum": ["zh", "en"]},
           "language": {"type": "string", "enum": ["en", "de"],
                        "description": "The film's language (#1183): en (default) or de, a German film for a DACH audience: "
                                       "German brief (122 words a minute, metric units, euros, DACH comparisons), number "
                                       "checks on German text, narration with a cloud voice and captions_de.srt"},
           "sources": {"type": "array", "minItems": 2, "maxItems": 15, "items": _SOURCE},
           "output_root": {"type": "string", "description": "Folder that gets 'DubFlow Output' (absolute, existing). Default: the "
                           "active profile's output_folder (Thư mục kết quả), else the user's Videos"},
           "profile": _FILM_PROFILE},
          ["title", "target_minutes", "sources"]),
    _tool("get_script_brief", "What to write the script from: the rules, each chapter's purpose and word budget, the timed source lines "
          "and the quantity facts with US conversions (a German film: metric, euros and DACH comparisons, German rules), and "
          "the graphics a scene may carry: number cards, place names, CHART (a line, bars or a table of figures from the "
          "sources) and ROUTE (a journey through named stops with coordinates). A source "
          "with speech false has no lines; plan_visuals still uses its pictures as B-roll.", {"project": _PROJECT}, ["project"],
          read_only=True),
    _tool("save_script", "Check and save a script you wrote (format in get_script_brief). Numbers the sources do not support are "
          "flagged, not removed; add them to a scene's acknowledged_numbers once checked. A German film's numbers are read in "
          "German format (1.200 Meter, 2,8 Milliarden Euro). A CHART's values (with its unit) and table cells are checked the "
          "same way; chart or route data that cannot be drawn is dropped with a review note, its title and value kept as a "
          "number card.",
          {"project": _PROJECT, "script": {"type": "object"}}, ["project", "script"]),
    _tool("set_film_language", "Switch a project's film language (#1183): de makes a German version for a DACH audience (German "
          "brief, checks, narration with a cloud voice, captions_de.srt), en goes back to English. The script is kept: rewrite "
          "it from get_script_brief, save_script, then narrate. Without profile, the project keeps its profile when that "
          "profile's narration voice speaks the new language, else takes the active profile when its voice does; else "
          "voice_warning says to name one.",
          {"project": _PROJECT, "language": {"type": "string", "enum": ["en", "de"]}, "profile": _FILM_PROFILE},
          ["project", "language"]),
    _tool("list_voices", "The English narration voices (Kokoro, on this computer). A German film is narrated with a cloud voice "
          "(narrate with voice_service, e.g. a German voice and language_code de in the profile).", {}, [], read_only=True),
    _tool("narrate", "Speak the saved script into narration.wav (-16 LUFS), the captions (captions_en.srt, captions_de.srt for a "
          "German film) and the timeline. The first Kokoro run downloads the voice (about 370 MB); a German film needs a cloud "
          "voice, and its numbers are spoken as German words. Unchanged lines are not spoken again. Each clip's silent "
          "head and tail (below -45 dBFS) is cut to 30 ms, so every voice times the same; pace in the result and the "
          "timeline gives the words, the speech seconds and words per minute against the script's target (150 en, 122 de). "
          "The cloud voice is the project's own profile's (#1281: the profile named at create_project, set_film_language or "
          "here, never just the app's active one), and a voice that does not speak the film's language (an English voice on "
          "a German film) or the script's is refused. A narration more than 5% off the project's target_minutes comes back "
          "with pace_warning: the words to add or cut at the pace read (word_delta) and the speed that would read these "
          "words in that time (suggested_speed), for narrate again with speed.",
          {"project": _PROJECT, "profile": _FILM_PROFILE,
           "voice": {"type": "string", "description": "voice_id from list_voices, e.g. am_michael"},
           "speed": {"type": "number", "minimum": 0.5, "maximum": 2.0, "description": "Kokoro 0.8-1.2. A cloud voice reads at "
                     "it instead of its profile's speed: ElevenLabs 0.7-1.2, Vibi 0.5-2.0; 1 or none keeps the profile's"},
           # Issue #1147: the profile's cloud voice (documentary switch, or a service named here) is read by the open app
           "voice_service": cloud_voices.RUN_VOICE_SERVICE_ARG, "voice_key": cloud_voices.VOICE_KEY_ARG,
           "request": {"type": "string", "description": "The request id a narration with the cloud voice returned: its state "
                                                        "(WAITING_FOR_APP, IN_APP, STARTED with the narration's state, then COMPLETED, FAILED "
                                                        "or CANCELLED once it ended; REJECTED)"}},
          ["project", "voice"]),
    _tool("plan_visuals", "Cut the sources into B-roll slices for every scene (shots, burned-in captions, logos), like the page's "
          "Lập kế hoạch hình ảnh: each slice inside one camera shot (1.8-6.5 s), logos cropped away where possible, heavily "
          "watermarked sources last, plus the script's ROUTE graphics as route maps opening their scenes (at most 3 route "
          "maps, 5.5-8 s each, the stops joined on satellite imagery, a dark chart offline), a satellite fly-in at the "
          "script's coordinates (never in a route's scene) and data slides: the script's CHART "
          "graphics first (5-7.5 s each), then the best number cards (3.5-4.5 s); 4 slides up to 5 minutes of narration, one "
          "more for every full 75 s after that, at most 10, or one per 2 sentences with two or more numbers (at most 20) "
          "when that is more, card slides first in such scenes, at most half in one act. Smooth and "
          "subject-true: every camera shot is shown once (never A/B/A, never a jump inside one shot), footage of another "
          "named subject only in the scenes that name it (a scene citing it without naming it loses that citation), presenter "
          "stretches only where a scene asks for an interview, soft/upscaled/blocky stretches after sharp ones (measured from the "
          "pixels, cached; a minute or two per source the first time). Hard rules from each source's ingest scan "
          "(scan_sources, made here when missing): no non-commercial (NC) source, no flash, fade, transition, jump or stepped "
          "time-lapse, no logo or watermark in a crop (marks), no face filling a tenth of the picture unless the scene asks for "
          "people, a shot on screen at most twice (the second time 150 s or more after its footage was shown, never within "
          "36 s: no A/B/A), no stretch marked off_topic. Under a scene's LOWER_THIRD (its first 5.4 s) footage of the "
          "sources the scene cites comes first, soft, short, revisited or repeated if need be, before any other source's; "
          "where none is left the render moves the label onto the scene's first run of cited footage of 2.5 s or more, or "
          "holds it (inspect_timeline_state lower_thirds, check_film labels). "
          "Each slice says what it needed (flags: soft, short, revisit, off_subject, person, banned, rescue; "
          "the last three only when nothing clean was left); when the pool runs short the warnings ask for more sources "
          "(add_sources). The plan's flow gives A/B/A splits, jump cuts, short slices and repeats; subjects gives each "
          "source's subject; inspect_timeline_state's risks lists every slice that breaks a hard rule. "
          "A still source fills its slices from its original picture with a Ken Burns motion (motion on the slice; "
          "set_slice_motion changes it). A screen source is shown whole, never cropped or covered; a scene citing its steps plays "
          "the cited ranges in order as one piece, at 0.5-3x to fit the narration (speed and step on the slice), and the "
          "script's STEP graphic draws a large step banner for the whole scene. Hand-picked slices, motions and speeds are "
          "kept. set_plan_options changes the fly-in, how many slides and routes, card slides, the route look, the stills' "
          "motion and the steps' speed range. replace: [{scene_id, index}] replans nothing else: it replaces only those "
          "slices (a check_film finding, a shot the user dislikes) with fresh footage at the same place and length, under "
          "the same rules and in the clean framing, never footage another slice shows (1 s of source margin) and never a "
          "repeat; replaced lists each change, kept the slices nothing unused fits (add sources or pick by hand), skipped "
          "what this cannot replace (hand-picked slices, stills, screen recordings, maps and slides) and why. Render and "
          "check_film {only_changed: true} after it. "
          "scenes: a cut map made beforehand (cuts as edit_scene_cuts takes them, every scene once; graphic: 0 for a scene's "
          "map or data slide): the sources are scanned and the maps and slides planned as always, but no footage is chosen, "
          "your cuts are the plan. Refused cuts leave the plan as it was. Use it instead of planning and then replacing the "
          "plan with edit_scene_cuts.",
          {"project": _PROJECT, "replace": {"type": "array", "minItems": 1, "maxItems": 400,
                                            "description": "Only these slices ({scene_id, index} as inspect_timeline_state "
                                                           "lists them), each with fresh clean footage",
                                            "items": {"type": "object", "additionalProperties": False,
                                                      "required": ["scene_id", "index"],
                                                      "properties": {"scene_id": {"type": "string"},
                                                                     "index": {"type": "integer", "minimum": 0}}}},
           "scenes": {"type": "array", "minItems": 1, "items": {
              "type": "object", "additionalProperties": False, "required": ["scene_id", "cuts"], "properties": {
                  "scene_id": {"type": "string"}, "cuts": {"type": "array", "minItems": 1, "maxItems": 400, "items": _SCENE_CUT}}},
                      "description": "Every scene of the narration with its cuts: the plan is these"}},
          ["project"]),
    _tool("get_plan_options", "Every plan option plan_visuals reads (#1202): its value, default, limits and what it does. "
          "inspect_timeline_state shows the values too, and replan_needed when the plan was made with others.",
          {"project": _PROJECT}, ["project"], read_only=True),
    _tool("set_plan_options", "Set the project's plan options for plan_visuals (#1202); each is optional, null gives it back its "
          "default, and a project without any plans as before: fly_in (the satellite fly-in), max_slides (null: by the film's "
          "length and its figures, up to 20), card_slides (number cards may become slides), max_routes, route_look (satellite or chart), still_motion "
          "(auto or one preset for every still) and still_amount, screen_speed ([slowest, fastest] for tutorial steps). Re-plans "
          "at once when the project has a plan (hand cuts, motions and speeds are kept); replan false: later.",
          {"project": _PROJECT, **_PLAN_OPTIONS,
           "replan": {"type": "boolean", "description": "Re-plan now when there is a plan (default true)"}}, ["project"]),
    _tool("set_scene_graphic", "Change or remove (graphic null) one scene's on_screen_graphic: METRIC_CALLOUT, LOWER_THIRD, "
          "LABEL, CHART, ROUTE or STEP, in get_script_brief's format (#1202). Checked like save_script: figures the sources do "
          "not support flag the scene for review, chart or route data that cannot be drawn becomes a number card. The narration "
          "stays valid (a graphic is not spoken). Number cards, lower-thirds and STEP banners change at the next render. When "
          "the edit cannot move anything the plan places (a data slide keeps its kind, a route stays drawable or not), the "
          "scene's planned slide or route takes the new words at once and every hand cut stays (replan_needed false); else "
          "the plan is marked for plan_visuals (replan_needed true) so maps, routes and data slides follow (replan true: at once).",
          {"project": _PROJECT, "scene_id": {"type": "string"}, "graphic": _GRAPHIC,
           "replan": {"type": "boolean", "description": "Re-plan now (default false)"}}, ["project", "scene_id", "graphic"]),
    _tool("set_source_subject", "Say by hand what a source shows, for the next plan_visuals: names (e.g. [\"Beipanjiang\"] for "
          "a video of another bridge no scene cites; its footage then fills only scenes that name it; [] makes it footage of "
          "the film's main subject), and people: the [start, end] stretches (source seconds) showing a presenter or an "
          "interviewee, used only by scenes that ask for a person. plan_visuals finds these by itself with a face "
          "detector; people given here replace what it found in that source ([] says it shows nobody). clear forgets "
          "the hand marks. Wins over what the script's citations say.",
          {"project": _PROJECT, "source_id": _CUT_SOURCE,
           "names": {"type": "array", "items": {"type": "string", "maxLength": 40}, "maxItems": 12},
           "people": {"type": "array", "maxItems": 200, "items": {"type": "array", "items": {"type": "number", "minimum": 0},
                                                                  "minItems": 2, "maxItems": 2}},
           "clear": {"type": "boolean"}}, ["project", "source_id"]),
    _tool("set_shot_sizes", "Tag stretches of a video source with a shot size, for the next plan_visuals and check_film: "
          "aerial (aerial wide), aerial_water (aerial over water only), ground_wide (wide on the ground: interiors, "
          "caverns, archive), medium, close (close-up or detail). sizes are [{start, end, size}] in source seconds; a "
          "later tag replaces what it covers of an older one, size null untags, clear forgets the source's tags first. "
          "The plan then keeps aerial runs to 3 shots and 12 s, water-only aerial runs to 2, and puts a medium or close "
          "shot (or a graphic) at least every 6 s over sentences with 2 or more numbers; untagged footage has no size. "
          "marks are [{start, end, mark}]: inset (a burned-in inset, picture in picture or map strip at the frame edge) or "
          "fog (a grey cloud or fog fly-through), which check_film's variety check reports; or physical_text: text in the "
          "picture itself (a logo painted on a rocket, NO STEP on a panel, a sign), which the clean framing's crops, "
          "replace_timeline_clip's mark check and verify_clean_plan then allow inside the picture (away from the frame's "
          "edges, corners and bottom band, where tags, camera ids and captions still count); re-plan to use it; or "
          "off_topic: a clip of something else inside a mixed source (a compilation's ice-cream robot in a dam film), "
          "which no slice ever shows (not even the plan's last-resort rescue or a repair) and check_film's labels check "
          "reports where a slice still shows it. mark null unmarks. Read the shots with get_source_sheet.",
          {"project": _PROJECT, "source_id": _CUT_SOURCE,
           "sizes": {"type": "array", "maxItems": 2000, "items": {
               "type": "object", "properties": {"start": {"type": "number", "minimum": 0}, "end": {"type": "number", "minimum": 0},
                                                "size": {"type": ["string", "null"], "enum": [*SHOT_SIZES, None]}},
               "required": ["start", "end", "size"], "additionalProperties": False}},
           "marks": {"type": "array", "maxItems": 2000, "items": {
               "type": "object", "properties": {"start": {"type": "number", "minimum": 0}, "end": {"type": "number", "minimum": 0},
                                                "mark": {"type": ["string", "null"], "enum": [*SHOT_MARKS, None]}},
               "required": ["start", "end", "mark"], "additionalProperties": False}},
           "clear": {"type": "boolean"}}, ["project", "source_id"]),
    _tool("get_source_sheet", "A contact sheet (JPEG) of one page of a video source's shots, 20 per page: each shot's "
          "middle frame captioned with its number, its source start-end seconds and the size tagged over it (? when "
          "none), plus the same as text. Needs the source's shots (scan_sources or plan_visuals). Use it to tag sizes "
          "with set_shot_sizes.",
          {"project": _PROJECT, "source_id": _CUT_SOURCE, "page": {"type": "integer", "minimum": 1}},
          ["project", "source_id"], read_only=True),
    _tool("list_projects", "List DubFlow documentary projects, newest first, with what each has (script, narration, plan, rough cut).",
          {"root": {"type": "string", "description": "A 'DubFlow Output' folder to search (absolute path); its projects "
                            "can then be used in this session. Default: the DubFlow Output in the active profile's "
                            "output_folder (Thư mục kết quả) and the user's Videos\\DubFlow Output"}}, [],
          read_only=True),
    _tool("inspect_timeline_state", "The project's timeline: chapters, scenes with narration and times, the B-roll slices of each scene, "
          "labels, plan warnings (e.g. burned-in captions), review flags, pacing and the rough cut / CapCut state. "
          "narration_voice, project_voice and voice_findings: the voice that read the narration, the project's profile "
          "voice and what does not match (#1281). sources lists "
          "every project source with its creator and licence (noncommercial true when the licence forbids commercial use; "
          "in_plan false for one added after the plan); nc_sources lists those the plan shows, with the slices "
          "(scene_id:index) that show them. risks: how many slices break a hard rule of the clean film and why (nc, banned "
          "with its kind, face, presenter, no_crop, mark, crossed, split, jump_cut, repeat, look_alike: the same picture as "
          "another shot of its source less than 60 s before, off_subject), each slice at risk "
          "with its reasons (also on the slice). unplaced_graphics: "
          "planned maps and data slides no slice draws (e.g. a cut edit took them out); they are not in the film, and a "
          "data slide's scene shows its number card instead. narration_pace: the narration's words per minute. "
          "cold_open: the take the film opens on (plan option cold_open: source, start, length, how, size, motion). "
          "lower_third (on a scene with a LOWER_THIRD): where the next render draws it, status default (its usual window, "
          "0.4-5.4 s into the scene), moved (onto the scene's first run of footage from the sources it cites, 2.5 s or "
          "more) or held (not drawn: no such run), with the pictures under it and whether each is cited footage; "
          "lower_thirds: how many, which are moved or held, and the slices showing a stretch marked off_topic.",
          {"project": _PROJECT}, ["project"], read_only=True),
    _tool("replace_timeline_clip", "Point one B-roll slice of a scene at other footage (another source or time). The slice keeps its "
          "length, set by the narration. The choice survives a new plan (pacing, framing). A source added after the plan "
          "(add_sources) works too: its plan entry is added (sources_added) and nothing else changes; in the clean framing "
          "run find_clean_windows on it first. A pick that breaks a hard rule of the clean film (non-commercial footage, a "
          "banned flash/fade/transition, a face or presenter the scene does not ask for, a full frame or a logo in the crop, "
          "a cut, an A/B/A split, a jump cut, a repeat within 150 s) is refused (applied false) with its problems and up to "
          "5 clean alternatives that fit; force true keeps it anyway (listed in risks). Re-render to see it.",
          {"project": _PROJECT, "scene_id": {"type": "string"}, "clip_index": {"type": "integer", "minimum": 0},
           "new_source_id": {"type": "string", "description": "src_01…"},
           "start_time": {"type": "number", "minimum": 0, "description": "Seconds into the source"}, "crop": _CROP,
           "force": {"type": "boolean", "description": "Keep a pick that breaks a hard rule"}},
          ["project", "scene_id", "clip_index", "new_source_id", "start_time"]),
    _tool("edit_scene_cuts", "Cut one or more scenes freely, not limited to the planned slices, as the editor's cut view does: any "
          "number of cuts (each at least 0.5 s), any length, any source and start, each with its own cover if needed; a cut "
          "may keep a planned slice (planned) such as the satellite map. The narration sets each scene's span "
          "(inspect_timeline_state: cut_from, cut_to). Kept across a new plan while the scene's narration timing stands. "
          "Returns each edited scene's cuts. Re-render to see it.",
          {"project": _PROJECT, "scenes": {"type": "array", "minItems": 1, "items": {
              "type": "object", "additionalProperties": False, "required": ["scene_id", "cuts"], "properties": {
                  "scene_id": {"type": "string"}, "cuts": {"type": "array", "minItems": 1, "maxItems": 400, "items": _SCENE_CUT},
                  "revision": {"type": "string", "description": "The scene's revision from inspect_timeline_state (or the last "
                               "edit's result) the cuts were made on: refused if the scene's slices changed since"}}}}},
          ["project", "scenes"]),
    _tool("edit_timeline_cuts", "Lay cuts along the film's own time, across scenes, free of the planned slices and of scene "
          "boundaries: each cut runs from its at until the next cut's, the last until until (default: the end of the film). The "
          "span must start where a scene starts and end where one ends (cut_from / cut_to); every scene inside is replaced, and a "
          "cut across a scene boundary keeps playing on through it. Kept across a new plan like edit_scene_cuts. Re-render to see it.",
          {"project": _PROJECT, "cuts": {"type": "array", "minItems": 1, "maxItems": 400, "items": _TIMELINE_CUT},
           "until": {"type": "number", "minimum": 0, "description": "Film seconds where the last cut ends: the end of a scene"}},
          ["project", "cuts"]),
    _tool("set_slice_motion", "Set one slice's motion and/or speed (ADR-0071): a still's Ken Burns move (zoom_in, zoom_out, "
          "pan_left/right/up/down with amount and focus, or explicit from/to windows) or a video or screen slice's own move, such as "
          "a quick focus zoom onto the button that matters (to {x, y, zoom: 2}, start 0.3, length 0.8). preset none holds a still; "
          "motion null gives the slice back to the planner. speed plays a video or screen slice faster or slower (it then reads "
          "speed x its length of the source; null or 1 its own pace). Give motion, speed or both; the other stays. Kept across a "
          "new plan while the slice shows the same source. Check the windows with get_frame on the source; re-render to see it.",
          {"project": _PROJECT, "scene_id": {"type": "string"}, "clip_index": {"type": "integer", "minimum": 0},
           "motion": _MOTION, "speed": {**_SPEED, "type": ["number", "null"]}}, ["project", "scene_id", "clip_index"]),
    _tool("reset_scene_cuts", "Give scenes back to the automatic plan: forget their hand cuts (edit_scene_cuts, edit_timeline_cuts, "
          "the editor), replaced slices (replace_timeline_clip) and slice motions (set_slice_motion), then plan again.",
          {"project": _PROJECT, "scene_ids": {"type": "array", "items": {"type": "string"}, "description": "Omit for every scene"}},
          ["project"]),
    _tool("set_source_cover", "Set one source's burned-in caption band and logo boxes by hand, as the editor's cover tool does; "
          "they win over the automatic scans, are blurred and darkened in place on every cut of that source (a cut's own cover "
          "wins), and survive a new plan. Check positions with get_frame on the source. Re-render to see it.",
          {"project": _PROJECT, "source_id": _CUT_SOURCE, "band": _BAND, "logos": _LOGOS}, ["project", "source_id", "band"]),
    _tool("apply_smart_label_overlay", "Put an English label box (dark slate, white words) over the picture during one B-roll slice "
          "(clip_index) or the whole scene, e.g. over a Chinese label in a technical graphic. Positions are fractions of the 16:9 output "
          "frame (centre x/y, width): check them with get_frame on the rough cut. The box hugs the words (leading and trailing spaces "
          "are dropped); width only sets where they wrap, the box never grows to fill it. "
          "Returns the label with an id that stays unique (a removed label's id is not reused); pass it to remove_label. Burned into "
          "the rough cut on the next render and offered in the editor's first draft.",
          {"project": _PROJECT, "scene_id": {"type": "string"},
           "clip_index": {"type": "integer", "minimum": 0, "description": "Only during this slice of the scene (recommended); omit for the whole scene"},
           "text_en": {"type": "string", "maxLength": 160},
           "pos_x": {"type": "number", "minimum": 0, "maximum": 1}, "pos_y": {"type": "number", "minimum": 0, "maximum": 1},
           "width": {"type": "number", "minimum": 0.05, "maximum": 1}},
          ["project", "scene_id", "text_en", "pos_x", "pos_y", "width"]),
    _tool("set_labels", "Set all the project's label boxes in one call: the list replaces every label there is (an empty list "
          "removes them all), up to 300. Each is as in apply_smart_label_overlay. All are checked first: when one is wrong nothing "
          "changes and the error names the wrong ones by their place in the list. A label that was there already keeps its id. "
          "Use it instead of many apply_smart_label_overlay and remove_label calls.",
          {"project": _PROJECT, "labels": {"type": "array", "maxItems": 300, "items": {
              "type": "object", "additionalProperties": False, "required": ["scene_id", "text_en", "pos_x", "pos_y", "width"],
              "properties": {"scene_id": {"type": "string"},
                             "clip_index": {"type": "integer", "minimum": 0, "description": "Only during this slice of the scene"},
                             "text_en": {"type": "string", "maxLength": 160},
                             "pos_x": {"type": "number", "minimum": 0, "maximum": 1}, "pos_y": {"type": "number", "minimum": 0, "maximum": 1},
                             "width": {"type": "number", "minimum": 0.05, "maximum": 1}}}}},
          ["project", "labels"]),
    _tool("remove_label", "Remove a label added with apply_smart_label_overlay.", {"project": _PROJECT, "label_id": {"type": "string"}},
          ["project", "label_id"]),
    _tool("adjust_pacing_and_transitions", "Change the longest B-roll slice for one chapter (or all) and the Ken Burns push, then rebuild "
          "the visual plan (shots and caption scans are cached). Transitions are hard cuts.",
          {"project": _PROJECT, "chapter": {"type": "string", "enum": ["all", "HOOK", "PROBLEM", "ENGINEERING_SOLUTION", "CRITICAL_EVALUATION"]},
           "max_clip_duration": {"type": "number", "minimum": 2, "maximum": 8},
           "ken_burns_intensity": {"type": "number", "minimum": 0, "maximum": 0.1, "description": "0 turns it off; 0.04 is the default"}},
          ["project"]),
    _tool("set_framing", "Change the project's framing look without redoing narration, scans or hand-picked slices: none, "
          "letterbox_235 (2.35:1 bars, hides low captions best), overscan_108, or clean (each slice cropped to its own text-free "
          "window, nothing covered; switching to or from clean needs plan_visuals again). Returns which sources still need their "
          "caption band blurred and darkened in place. Re-render to see it.",
          {"project": _PROJECT, "preset": {"type": "string", "enum": ["none", "letterbox_235", "overscan_108", "clean"]}}, ["project", "preset"]),
    _tool("set_render_options", "What the next render_rough_cut draws and plays: the script's number cards and lower-thirds "
          "(graphics, on by default), the film's captions burned in (captions, off by default: YouTube takes captions_en.srt, "
          "captions_de.srt for a German film), "
          "the music bed (music: generated per chapter mood, file with music_path, or none; the tracks the library gave each "
          "stretch are kept in .dubflow-work/music_plan.json, so an edited script keeps the film's music: delete that file to "
          "pick again), ducked under the narration, "
          "each scene's ambient sound with a hit between acts (sfx, on by default), and the mix: auto (default) sets the music, "
          "ambience, transition hits and UI sounds from the narrator's loudness, the act and the pauses, with the real-audio "
          "library when installed (render/audio_mix_report.json lists every level); standard and mega are the earlier mixes.",
          {"project": _PROJECT, "graphics": {"type": "boolean"}, "captions": {"type": "boolean"}, "sfx": {"type": "boolean"},
           "mix": {"type": "string", "enum": ["auto", "standard", "mega"]},
           "caption_size": {"type": "string", "enum": list(overlays.CAPTION_SIZES), "description": "Burned captions: normal, or "
                            "large (66 px on a solid box, for viewers of 50 and over); default normal"},
           "music": {"type": "string", "enum": ["generated", "file", "none"]},
           "music_path": {"type": "string", "description": "Absolute path of the user's own music file (MP3, WAV, M4A, AAC, FLAC, OGG, OPUS)"}},
          ["project"]),
    # Issue #1223 (ADR-0073): calls to action as inserts, so the checked picture never changes.
    _tool("set_cta", "The film's calls to action, spoken by its narrator in the narration's own voice and settings, each an "
          "insert that never changes the checked picture, as long as its line (a short beat either side): mid (after_scene: "
          "any scene, best the one that has just explained an interesting technical detail; or auto = within 40-60 % of the "
          "runtime, nearest the middle, at a chapter boundary, else right after a scene with a number card or data slide, else "
          "any scene boundary; never in the hook) and end (after the last scene, before the end card; keep it under about 8 s). "
          "The film after an insert starts that much later and everything follows: captions (the line is captioned), the "
          "music (kept under it, ducked for the voice), export_upload_package's chapters, make_edit_draft (the CTA has its "
          "own layer) and check_film. Under an insert the footage keeps running: the previous shot continued past its cut "
          "(same crop, a gentle push-in), else the next scene's first shot started earlier, else unused clean footage of "
          "that chapter; never a freeze or black. With graphics on, only while the line plays, a small pill button in the "
          "lower left that a cursor presses (SUBSCRIBE turns to a grey SUBSCRIBED; German ABONNIEREN, ABONNIERT) and at the "
          "end a small comment chip over it (Tell us in the comments / Schreib's in die Kommentare); with sfx, a soft click "
          "under the voice; graphics false keeps the insert and its voice without the button. Each line is written per film "
          "in its language: objective, tied to the engineering, one sentence of about 3-7 s (up to about 130 characters). "
          "Setting a line reads it at once, cached by its text (an unchanged line costs nothing again); a cloud narration's "
          "line is read by the open DubFlow app, which holds the keys: a request id comes back, call set_cta with it until "
          "voice.ready. With only project it shows the options, each line's voice and where each insert would go (with "
          "warnings). Then render_rough_cut.",
          {"project": _PROJECT, "enabled": {"type": "boolean", "description": "false keeps the lines but renders no CTA"},
           "mid": {"type": ["object", "null"], "additionalProperties": False, "description": "The mid-film CTA (null removes it)",
                   "properties": {"after_scene": {"type": "string", "description": "auto (default) or the scene it follows, e.g. sc_034"},
                                  "text": {"type": "string", "maxLength": 200, "description": "e.g. If you're enjoying this, "
                                           "like the video and subscribe for more."}}},
           "end": {"type": ["object", "null"], "additionalProperties": False, "description": "The end CTA (null removes it)",
                   "properties": {"text": {"type": "string", "maxLength": 200, "description": "e.g. Tell us in the comments "
                                           "which project we should visit next, and subscribe."},
                                  "label": {"type": "string", "maxLength": 48, "description": "The bubble's words; default Tell "
                                            "us in the comments (German: Schreib's in die Kommentare)"}}},
           "request": {"type": "string", "description": "The request id a cloud-voice reading returned: its state and the lines' voice"}},
          ["project"]),
    _tool("render_rough_cut", "Render documentary.mp4 from the plan and narration (unchanged slices are reused). Can take minutes. "
          "Each render replaces documentary.mp4: save_as also keeps this one as renders\\<name>.mp4 with its plan, options and mix "
          "report (list_renders; check_film and export_upload_package take the name).",
          {"project": _PROJECT, "save_as": {"type": "string", "maxLength": 60, "description": "e.g. final-full or picture-voice"}},
          ["project"]),
    _tool("list_renders", "The renders kept with render_rough_cut save_as.", {"project": _PROJECT}, ["project"], read_only=True),
    _tool("make_edit_draft", "Build and install the film's layered Chỉnh sửa draft (the hand-off format): from a full render "
          "(graphics, music and sfx on, mix auto) and a picture+voice render (graphics, captions and sfx off, music none), both "
          "kept with render_rough_cut save_as. Puts back as editable items over the clean film: the auto mix's music per act "
          "(same tracks, engine EQ, its levels and cross-fades), every ambience stretch, transition and UI cue at the auto-mix "
          "levels, the number cards, hero card and lower thirds as Chữ texts, the film's captions (English, or German for a German film) as a Phụ đề track that is "
          "never burned, and act and scene markers. documentary.mp4 becomes the picture+voice render. The draft's mixdown is "
          "measured with the editor's export chain and trimmed into -16 to -15.5 LUFS (loudness in the result). The previous "
          "draft is kept in Phiên bản; an open Chỉnh sửa loads the new one by itself. Takes a minute or two.",
          {"project": _PROJECT, "full_render": {"type": "string", "description": "A name from list_renders, e.g. final-full"},
           "clean_render": {"type": "string", "description": "A name from list_renders, e.g. picture-voice; default: the current "
                            "documentary.mp4 when it was rendered clean"},
           "install": {"type": "boolean", "description": "Default true; false only writes the draft and its report"}},
          ["project", "full_render"]),
    _tool("add_sources", "Add videos or still pictures to a project's B-roll pool (up to 80 sources in all) without starting over: they get the next "
          "source ids, speech is recognised when no .srt is given; script, narration and hand cuts stay. In the clean framing "
          "find_clean_windows runs on every new video (clean_windows: its clean seconds, windows, watermarks and tags; "
          "clean_windows false skips it, a few minutes per hour of footage). Use them without a new "
          "plan by pointing slices at them (replace_timeline_clip, edit_scene_cuts, edit_timeline_cuts, plan_visuals replace): "
          "the plan gets the source's entry then and nothing else changes. plan_visuals again re-plans the whole film with them. A source whose licence forbids "
          "commercial use (NonCommercial, CC BY-NC…) is still added and named in warnings and nc_sources: a monetized "
          "channel must not show it.",
          {"project": _PROJECT, "sources": {"type": "array", "minItems": 1, "maxItems": 25, "items": _SOURCE},
           "source_language": {"type": "string", "enum": ["zh", "en"]}, "clean_windows": {"type": "boolean"}}, ["project", "sources"]),
    _tool("set_source_credit", "Set who made a source (the original channel or uploader) for the film's credits; "
          "inspect_timeline_state marks sources with credit_missing (information only: export_upload_package still builds the "
          "package and credits such a source by its title, platform and link). licence adds the source's licence to its "
          "credit (title, author, licence, link); \"\" removes it.",
          {"project": _PROJECT, "source_id": _CUT_SOURCE, "creator": {"type": "string", "maxLength": 120},
           "platform": {"type": "string", "maxLength": 40}, "url": {"type": "string"},
           "licence": {"type": ["string", "object"], "description": "e.g. CC BY-SA 4.0, Public domain, or {name, url}"}},
          ["project", "source_id", "creator"]),
    _tool("find_clean_windows", "A source's clean windows: the stretches whose burned-in text, logos and black bars a crop of "
          "at most 1.3x (1.5x on 4K) keeps out, each with its crop, from a whole-frame text scan (cached; minutes the first "
          "time). Text that comes and goes at one spot near an edge or corner (an uploader's tag, a channel logo, a date "
          "stamp: recurring_tags) is kept out of every window's crop, or the windows are cut 2 s around each of its "
          "appearances where no crop can. Small text at one spot in 3 or more shots (a third of the source's shots, on 40% of "
          "their samples), the middle of the frame too, is a watermark (watermarks): no crop shows it, even in a physical_text "
          "stretch, so a source with one in the middle has no window. Also how each window will look in the 1080p film (look: upscale, edge width, compression blocks; soft ones are "
          "listed last and plan_visuals uses them after every sharp one). sheet true also draws each window on its frame "
          "(contact sheets under the project's qa folder).",
          {"project": _PROJECT, "source_id": _CUT_SOURCE, "sheet": {"type": "boolean"}}, ["project", "source_id"]),
    _tool("scan_sources", "The ingest scan of the project's video sources (all, or source_ids), made once per source and cached, "
          "which plan_visuals, verify_clean_plan and replace_timeline_clip keep to as hard rules: shot cuts; every frame's "
          "flashes, dips, fades to black or white, transitions inside a shot, jumps and stepped time-lapse (banned: no slice "
          "shows them); logos and watermarks that stay put while the picture changes, drawn ones too (marks: every crop "
          "keeps them out); faces (a face filling a tenth of the picture is only for scenes that ask for people); the "
          "licence (NC sources never enter a plan). About a minute per hour of 1080p footage; plan_visuals makes any scan "
          "that is missing. Returns per source: banned seconds by kind, marks, face and presenter seconds, nc, and in the "
          "clean framing its clean seconds under these rules (needs find_clean_windows or a plan's text scan first) and "
          "watermarks found by that text scan anywhere in the frame (summary.watermarks lists the sources). "
          "refresh: true redoes the frame scans made before 1.2.36, whose marks still count dense texture and a still "
          "camera's scene (girders, railings, a tree line) as logos; picture_marks then lists the boxes found to be the "
          "picture.",
          {"project": _PROJECT, "source_ids": {"type": "array", "items": _CUT_SOURCE, "maxItems": 200},
           "refresh": {"type": "boolean"}}, ["project"]),
    _tool("check_clean_window", "Read the text a crop window of a source really shows, 4 frames a second at the source's own "
          "resolution (detector and recogniser): faint credits, disclaimers, sliding titles, labels and subtitles that start "
          "mid-shot. Returns what was read and when, and the clean stretches. At most 120 s per call.",
          {"project": _PROJECT, "source_id": _CUT_SOURCE, "start": {"type": "number", "minimum": 0},
           "end": {"type": "number", "minimum": 0}, "crop": _CROP}, ["project", "source_id", "start", "end"], read_only=True),
    _tool("verify_clean_plan", "Read every footage slice of the plan inside its crop window at source resolution: every frame "
          "(at most 30 a second) of a slice under 3 s, 6 frames a second of a longer one, so a tag flashed for half a second "
          "is caught. In the clean framing with fix (default), the stretches that read text are left out and only the "
          "slices that read text are replaced, each with clean footage of the same length that no other slice shows (1 s "
          "margin), up to rounds times; the rest of the plan stays as it is. A slice with no unused clean footage left is "
          "kept and listed in kept (never put on footage already shown: add sources or pick by hand); replaced lists each "
          "change. With fix, automatic slices that break a hard rule (inspect_timeline_state risks: NC, banned, face, full "
          "frame, mark, split…) are replaced in the same rounds; when footage another slice shows is all that is left, one "
          "far repeat (150 s away) is used rather than keeping a dirty slice; risky lists what still breaks one. "
          "Hand-picked slices are only reported. Can take many minutes on a long film.",
          {"project": _PROJECT, "fix": {"type": "boolean"}, "rounds": {"type": "integer", "minimum": 0, "maximum": 5}}, ["project"]),
    _tool("check_film", "Check a render frame by frame before anyone sees it: flash frames (cuts under 0.45 s apart; 3 or more "
          "such short shots back to back are a timelapse's or hyperlapse's steps, reported apart and not a fault; a cut whose "
          "frame is mostly the frame before it, moved, is the camera's own jump, e.g. fast 25 fps drone footage at 30 fps, "
          "listed in camera_moves and not counted), text on any "
          "frame (detector on every frame), text read at 1080p classed overlay (burned on: captions, credits, watermarks, "
          "semi-transparent too) / physical (signs, a ship's name) / unsure, black bars, blur (every frame: 8-px compression "
          "blocks, frames much softer than their slice, slices much softer than the film) and continuity (from the plan the "
          "film was rendered from: A/B/A splits of one source shot, jump cuts inside a shot, slices too short to read, shots "
          "shown again) and variety (#1259, from the plan, the narration and set_shot_sizes' sizes and marks: aerial runs "
          "over 12 s or 3 shots, water-only aerial runs over 2 shots, sentences with 2 or more numbers that go over 6 s "
          "without a medium or close shot, a map, data slide or card, look-alike takes back within 60 s, narration "
          "pauses over 0.6 s on a cut between two aerials with nothing drawn and no sound effect, inset marks, fog "
          "marks held over 1 s, aerial share over 50 % of the film or 60 % of a chapter; footage without a size is "
          "reported as numbers.untagged, never guessed). The map, data slides, number cards, "
          "labels and the end card are the film's own and not flagged. narration_voice names the voice that read the "
          "narration (name, id, provider, model, language) beside project_voice, the project's profile voice; "
          "voice_findings (the narration in another language than the film, or not the project profile's voice, #1281) "
          "leave the film unclean (summary.voice). Writes check.json and contact sheets under qa. Takes "
          "several minutes; a 16-minute film on a busy PC can take hours. After the first check it compares by itself with the "
          "project's last saved check (only_changed, or that check's render as baseline) and reads only what changed; "
          "only_changed: false reads the whole film again. After a few slices change (replace_timeline_clip, "
          "edit_scene_cuts, verify_clean_plan's fixes), re-render and check again to re-read only the film "
          "around the slices whose plan entry changed since the project's last saved check (1 s either side) and keep that "
          "check's findings elsewhere; the report is merged, so the next only_changed compares with it. mode says what ran: "
          "partial (partial.checked lists the spans read) or full, with full_because when only_changed could not be "
          "honoured (no saved check yet, the render options, on-screen words, script or film length changed, a chosen "
          "check missing from the last report, or most of the film changed). Continuity and variety always cover the whole plan. "
          "baseline: {project, render} checks only what differs from a render already checked: the English film for its "
          "German version (project: the English run folder, render: its checked render; call list_projects {root} for "
          "the other DubFlow Output first), or the checked qa render for the final one ({render: \"qa\"}, same project). "
          "Slices are paired in film order and their frames mapped across both films' CTA inserts. It re-reads the slices "
          "whose picture differs (source, in/out, crop, speed, framing), every map, data slide and CTA insert, joints the "
          "two films join differently, and with the text checks only every card, lower third and label of either film. "
          "Everything else carries the baseline's findings over at this film's times (inherited: true on readings, bars, "
          "blur; baseline.inherited lists the spans). mode baseline; baseline.checked/seconds/of/slices say what was "
          "read. It falls back to the whole film with full_because when the baseline has no receipt or check.json, its "
          "check missed a chosen check or saw another plan, its render was saved again after it, the slice count or "
          "framing differs, or most of the film would be read. "
          "Readings inside words the film drew itself (a card, lower third, label, caption, the CTA button), while they "
          "are on screen, are intended (own: what drew them), never overlay/unsure. On a German film (language, or a "
          "German project or narration) each map and data slide is read once and english_text lists the engine's "
          "English words the film still shows (DATA // OVERVIEW, SATELLITE RECON, TARGET LOCK, SUBSCRIBE, the end card's "
          "Footage); the film is then not clean. "
          "summary.nc_sources lists the slices (scene_id:index) showing a source whose licence forbids commercial use, and "
          "the film is then not clean: a monetized channel must replace them. cta_pictures judges what each CTA insert "
          "shows by the rules every slice keeps (reasons: face, presenter for a talking head or interview, banned, mark, "
          "blocked, crossed, nc, no_crop); a picture with reasons is counted in summary.cta_pictures and the film is not "
          "clean. labels (read from the film's plan, the whole film): each LOWER_THIRD drawn over footage of a source its "
          "scene does not cite (kind over_other, other_sources) or held for lack of cited footage (kind held), with scene, "
          "label, film start/end, its usual window and every picture under it; off_topic lists slices showing a stretch "
          "marked off_topic. A render made before 1.2.38 drew every label in its usual window (labels.rule null). Any of "
          "them leaves the film unclean (summary.labels, summary.off_topic).",
          {"project": _PROJECT, "render": {"type": "string", "description": "A name from list_renders; default documentary.mp4"},
           "checks": {"type": "array", "items": {"type": "string",
                                                 "enum": ["flashes", "text", "read", "bars", "blur", "continuity", "variety",
                                                          "labels"]},
                      "description": "Default all eight"},
           "every": {"type": "number", "minimum": 0.25, "maximum": 5, "description": "Seconds between 1080p reads (default 1)"},
           "only_changed": {"type": "boolean", "description": "true: re-check only around the slices changed since the "
                            "project's last saved check. false: read the whole film again. Default: only what changed when the "
                            "last check can be compared with, else the whole film"},
           "slices": {"type": "array", "maxItems": 400, "description": "Also re-check these slices ({scene_id, index} as "
                      "inspect_timeline_state lists them), with the changed ones; implies only_changed",
                      "items": {"type": "object", "additionalProperties": False, "required": ["scene_id", "index"],
                                "properties": {"scene_id": {"type": "string"}, "index": {"type": "integer", "minimum": 0}}}},
           "baseline": {"type": "object", "additionalProperties": False,
                        "description": "An already-checked render to check against: only what differs is read again",
                        "properties": {"project": {"type": "string", "description": "Its run folder (default this project), "
                                                                                     "e.g. the English film of a German one"},
                                       "render": {"type": "string", "description": "Its render name from list_renders "
                                                                                    "(default documentary.mp4), e.g. qa"}}},
           "language": {"type": "string", "enum": ["en", "de"], "description": "The film's language when the project's "
                        "engine language is not it (default: the project's, or de when the narration is German)"}},
          # Not read-only: it writes check.json and contact sheets under qa.
          ["project"]),
    _tool("export_upload_package", "Build the YouTube upload folder (youtube_upload next to the run): 00_video.mp4, titles (A/B), "
          "description (intro paragraphs, chapters, key numbers, question, footage credits of the sources the film shows, "
          "hashtags), tags and the film's captions (04_captions_en.srt, 04_captions_de.srt with German headings for a German "
          "film). Always built for any credits: a source without a recorded creator is listed by "
          "its title, platform and link (no name) and returned in credit_missing as a warning; a source the render shows that "
          "the project no longer lists is credited by its kept title and returned in sources_not_in_project; footage of a "
          "source whose licence forbids commercial use is a problem and returned in nc_sources. When the full footage "
          "credits (a licensed still: title, author, licence with link, source link) would make the description longer "
          "than YouTube's 5000 characters, the description lists each creator once (Creator (Platform, licence)) and "
          "05_pinned_comment.txt holds the full credits: the result then has credits: \"compact\", pinned_comment and "
          "pinned_comment_chars, and the user must post 05_pinned_comment.txt as a comment under the video and pin it (a "
          "comment over YouTube's 10,000 characters is a problem). Refused only when the text names voice or music "
          "generators, or when even the compact description is over 5000 characters.",
          {"project": _PROJECT, "render": {"type": "string"},
           "titles": {"type": "array", "minItems": 1, "maxItems": 2, "items": {"type": "string", "maxLength": 100}},
           "intro": {"type": "array", "maxItems": 4, "items": {"type": "string"}},
           "chapters": {"type": "array", "maxItems": 30, "items": {"type": "object", "additionalProperties": False,
                        "required": ["scene_id", "label"], "properties": {"scene_id": {"type": "string"}, "label": {"type": "string"}}},
                        "description": "Default: the four acts"},
           "key_numbers": {"type": "array", "maxItems": 12, "items": {"type": "string"}}, "question": {"type": "string"},
           "hashtags": {"type": "string"}, "tags": {"type": "array", "maxItems": 60, "items": {"type": "string"}}},
          ["project", "titles"]),
    _tool("sync_to_capcut_draft", "Write the rough cut as a CapCut PC draft (one clip per slice plus the narration) and list it first in "
          "CapCut's projects. CapCut must be closed.",
          {"project": _PROJECT, "capcut_drafts_dir": {"type": "string", "description": "Default: CapCut's own draft folder"}}, ["project"]),
    _tool("get_frame", "One frame (PNG, 960 px wide) of the rough cut, or of a source when source_id is given, at a time in seconds.",
          {"project": _PROJECT, "time": {"type": "number", "minimum": 0}, "source_id": {"type": "string"}}, ["project", "time"],
          read_only=True),
    *sources.TOOLS,
    *studio.TOOLS,
    *affiliate_source.TOOLS,
    *dubbing.TOOLS,
    *cloud_voices.TOOLS,
    *outputs.TOOLS,
    *editing.TOOLS,
    *profiles.TOOLS,
]
_SOURCE_TOOLS = {tool["name"] for tool in sources.TOOLS}
_STUDIO_TOOLS = {tool["name"] for tool in studio.TOOLS}
_OUTPUT_TOOLS = {tool["name"] for tool in outputs.TOOLS}


def _project_of(content: list[dict[str, Any]]) -> str | None:
    """The project a call created (create_project returns it)."""
    try:
        value = json.loads(content[0]["text"])
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    return value.get("project") if isinstance(value, dict) and isinstance(value.get("project"), str) else None


def _summary(tool: str, content: list[dict[str, Any]]) -> str:
    """A few words on how a call ended, for the app's activity list."""
    try:
        value = json.loads(content[0]["text"])
    except (KeyError, IndexError, TypeError, ValueError):
        return "Đã xong"
    if isinstance(value, list):
        return f"{len(value)} kết quả"
    if not isinstance(value, dict):
        return "Đã xong"
    if tool == "discover_videos":
        return f"{len(value.get('items') or [])} video"
    if tool == "search_sources":
        answered = [name for name, state in (value.get("sources") or {}).items() if state.get("count")]
        return f"{len(value.get('items') or [])} video từ {len(answered)} nguồn"
    if tool == "download_video":
        return f"Đã tải: {value.get('title') or value.get('video')}"
    if tool == "search_archives":
        return f"{len(value.get('results') or [])} ảnh/phim có giấy phép dùng lại"
    if tool == "download_archive_item":
        return f"Đã tải: {(value.get('info') or {}).get('title') or value.get('path')} ({(value.get('licence') or {}).get('name')})"
    if tool == "save_script":
        return f"{value.get('scenes')} cảnh, {value.get('words')} từ, {len(value.get('needs_review') or [])} cảnh cần kiểm tra"
    if tool == "check_film" and isinstance(value.get("summary"), dict):
        verdict = "sạch" if value["summary"].get("clean") else "có lỗi cần xem"
        done = value.get("partial") if value.get("mode") == "partial" else None
        if isinstance(done, dict):
            return (f"Kiểm tra lại {float(done.get('seconds') or 0):.0f}/{float(done.get('of') or 0):.0f} s quanh "
                    f"{done.get('changed_slices')} lát đã đổi: {verdict}")
        against = value.get("baseline") if value.get("mode") == "baseline" else None
        if isinstance(against, dict):
            return (f"Kiểm tra {float(against.get('seconds') or 0):.0f}/{float(against.get('of') or 0):.0f} s khác "
                    f"bản nền {against.get('render') or 'documentary.mp4'}: {verdict}")
        return f"Kiểm tra toàn phim: {verdict}"
    if tool == "export_upload_package" and value.get("credits") == "compact":
        return ("Đã tạo gói đăng YouTube. Phần FOOTAGE quá dài nên mô tả chỉ ghi tên tác giả: đăng nội dung "
                "05_pinned_comment.txt thành bình luận dưới video rồi ghim bình luận đó")
    return str(value.get("message") or value.get("note") or "Đã xong")


def _text(value: Any) -> list[dict[str, Any]]:
    return [{"type": "text", "text": json.dumps(value, ensure_ascii=False, indent=1)}]


class Server:
    def __init__(self, install: mcp_tools.Install, *, roots: Callable[[], list[Path]] | None = None,
                 activity: Path | None | bool = True) -> None:
        self.install = install
        # What the desktop app shows while a client works; False/None turns it off (tests).
        self.activity = Activity(default_path(install.model_root) if activity is True else (activity or None))
        # Read on every call, so a results folder changed in the app counts at once.
        self.roots = roots or self.default_roots
        self.chosen: list[Path] = []  # roots passed to list_projects or made by create_project, canonical
        self.recorder: screenrec.Recorder | None = None  # record_screen (#1201): one recording at a time

    def default_roots(self) -> list[Path]:
        """Videos\\DubFlow Output and, when the active profile sets one, <its output_folder>\\DubFlow Output."""
        return mcp_tools.default_roots(profiles.output_folder(self.install.model_root.parent))

    def _record(self, args: dict[str, Any]) -> dict[str, Any]:
        """``record_screen``: one recorder per server, so a recording outlives the call that started it (#1201)."""
        action = args.get("action")
        if action == "windows":
            return {"windows": screenrec.windows()}
        if self.recorder is None:
            self.recorder = screenrec.Recorder(self.install.ffmpeg, self.install.ffprobe)
        if action == "start":
            data_root = self.install.model_root.parent
            base = intake.results_base(args["folder"], store=data_root / "source-media", what="folder") if args.get("folder") \
                else screenrec.default_folder()
            return self.recorder.start(base, area=args.get("area", "desktop"), region=args.get("region"), window=args.get("window"),
                                       fps=args.get("fps", screenrec.FPS_DEFAULT), mouse=args.get("mouse", True),
                                       max_minutes=args.get("max_minutes", screenrec.MINUTES_DEFAULT), name=args.get("name"))
        if action == "mark":
            return self.recorder.mark(args.get("label"))
        if action == "stop":
            return self.recorder.stop()
        if action == "status":
            return self.recorder.status()
        raise DocuError("action phải là start, mark, stop, status hoặc windows")

    def results_base(self, given: Any = None) -> Path | None:
        """Where a new result goes (it gets ``DubFlow Output``), as the app's pages choose it: ``output_root`` when given,
        else the active profile's output_folder (Thư mục kết quả); None when neither is set, for the tool's own default.

        A folder that is set but cannot be used is refused, never swapped for Videos on the system drive the user
        moved away from, and never a folder in DubFlow's source-media store.
        """
        data_root = self.install.model_root.parent
        store = data_root / "source-media"
        if given:
            return intake.results_base(given, store=store, what="output_root")
        folder = profiles.output_folder(data_root)
        if folder is None:
            return None
        try:
            return intake.results_base(folder, store=store, what="Thư mục kết quả (output_folder) của hồ sơ đang dùng")
        except DocuError as error:
            raise DocuError(f"{error.message}. Sửa output_folder bằng update_profile_settings, hoặc truyền output_root") from None

    def _with_results_base(self, args: dict[str, Any]) -> dict[str, Any]:
        """A create call's arguments with output_root defaulting to the user's chosen results folder, as the app's
        Tổng hợp and Bán hàng pages pass it; without one the tool keeps its own default (beside its first input)."""
        if args.get("output_root"):
            return args
        base = self.results_base()
        return {**args, "output_root": str(base)} if base is not None else args

    def _bind_voice(self, run: Path, value: Any, *, by: str) -> dict[str, Any] | None:
        """The project's own profile from now on (#1281): ``value`` (id or name), else the active one. None when no
        profile is saved yet."""
        profile, choice = cloud_voices.profile_choice(self.install.model_root.parent, value)
        return filmvoice.bind(run, profile, choice, by=by) if profile is not None else None

    @staticmethod
    def _pace_said(run: Path) -> dict[str, Any]:
        """pace_warning when the narration misses the project's target_minutes (the Fehmarnbelt film, 2026-12-12)."""
        try:
            timeline = json.loads((run / "master_audio_timeline.json").read_text(encoding="utf-8"))
            warning = narration.pace_warning(timeline, load_spec(spec_path(run)).target_minutes)
        except (OSError, ValueError, DocuError, AttributeError):
            return {}
        return {"pace_warning": warning} if warning else {}

    def _film_voice(self, run: Path) -> dict[str, Any] | None:
        """The project's profile with its voice as it is today; None for a project that has none (made before #1281).
        A profile deleted since is refused."""
        bound = filmvoice.load(run)
        if bound is None:
            return None
        try:
            _profile, choice = cloud_voices.profile_choice(self.install.model_root.parent, bound["profile"])
        except DocuError as error:
            raise DocuError(f"Hồ sơ của dự án (“{bound.get('profile_name') or bound['profile']}”) không còn; gọi lại với "
                            f"profile") from error
        return filmvoice.refresh(run, choice)

    @staticmethod
    def _saved_script(run: Path) -> Any:
        """The saved script, for the voice checks; None before one is saved (the narration itself then refuses)."""
        try:
            return docu_script.load_draft(script_path(run)) if script_path(run).is_file() else None
        except DocuError:
            return None

    def _film_voice_quiet(self, run: Path) -> None:
        """The project's profile voice brought up to date for a report; a deleted profile is reported as it was."""
        try:
            self._film_voice(run)
        except DocuError:
            pass

    def _language_voice(self, run: Path, args: dict[str, Any]) -> dict[str, Any] | None:
        """set_film_language's profile (#1281): the one named; else the project's own while its voice speaks the new
        language; else the active one when its voice does; else the project's own, with voice_warning."""
        if args.get("profile") not in (None, ""):
            return self._bind_voice(run, args["profile"], by="set_film_language")
        film = load_spec(spec_path(run)).language
        try:
            bound = self._film_voice(run)
        except DocuError:
            bound = None
        if bound is not None and not filmvoice.unfit(bound.get("voice") if bound.get("documentary") else None, film):
            return bound
        profile, choice = cloud_voices.profile_choice(self.install.model_root.parent)
        if profile is not None and not filmvoice.unfit(filmvoice.voice_of(choice) if filmvoice.narrates(choice) else None, film):
            return filmvoice.bind(run, profile, choice, by="set_film_language")
        return bound or (filmvoice.bind(run, profile, choice, by="set_film_language") if profile is not None else None)

    def _voice_said(self, run: Path, bound: dict[str, Any] | None, film: str) -> dict[str, Any]:
        """What a tool that binds a profile says about it: the profile, the voice that will narrate, and a warning when
        that voice does not speak the film's language."""
        if bound is None:
            return {}
        voice = bound.get("voice") if bound.get("documentary") else None
        said: dict[str, Any] = {"film_voice": {"profile": bound["profile"], "profile_name": bound.get("profile_name") or "",
                                               "voice": filmvoice.name_of(voice), "speaks": filmvoice.speaks(voice)}}
        wrong = filmvoice.unfit(voice, film, profile=str(bound.get("profile_name") or ""))
        if wrong:
            said["voice_warning"] = wrong
        return said

    def _remember(self, run: Path) -> None:
        """Lets this session open a run just made, whichever DubFlow Output it is in."""
        root = mcp_tools.output_root(str(run.parent.parent))
        if root not in self.allowed_roots():
            self.chosen.append(root)

    def _outputs(self, name: str, args: dict[str, Any]) -> Any:
        install = self.install
        probe = lambda video: sources.probe_size(install.ffprobe, video)  # noqa: E731
        roots = lambda: [mcp_tools.output_root(args["root"])] if args.get("root") else self.allowed_roots()  # noqa: E731
        if name == "list_dubbed_videos":
            return outputs.list_dubbed_videos(install.model_root.parent, roots())
        if name == "get_dubbed_video":
            return outputs.dubbed_video(args, install, probe=probe)
        if name == "make_shorts":
            return outputs.make_shorts(args, install)
        if name == "make_landscape_16x9":
            return outputs.make_landscape(args, install, probe=probe)
        if name == "package_video":
            return outputs.package(args, install, data_root=install.model_root.parent)
        if name == "get_video_job":
            return outputs.video_job(args.get("video"), str(args.get("kind") or ""), request=args.get("request"),
                                     data_root=install.model_root.parent)
        if name == "cancel_video_job":
            return outputs.cancel_video_job(args.get("video"), str(args.get("kind") or ""))
        if name == "suggest_post":
            return outputs.suggest(args)
        if name == "create_compilation":
            return outputs.create_compilation(self._with_results_base(args), install,
                                              record_run=studio.record_run(install.model_root.parent),
                                              data_root=install.model_root.parent)
        if name == "get_compilation":
            return outputs.compilation(args.get("run"), request=args.get("request"), data_root=install.model_root.parent)
        return outputs.list_compilations(roots())

    def allowed_roots(self) -> list[Path]:
        """The canonical DubFlow Output folders whose projects the tools may open."""
        found = []
        for root in self.roots():
            try:
                found.append(mcp_tools.output_root(str(root)))
            except DocuError:
                continue
        return found + [root for root in self.chosen if root not in found]

    def _scanner(self, auto: str | None = None) -> tuple[Callable[[], Any] | None, dict[str, Any] | None]:
        """The text detector (made on first use) and its identity for the scan caches; (None, None) without its profile.
        ``auto``: where ``auto`` places it (``runtime.text_detector``)."""
        from engine.dubflow.ocr import caption_scan
        from engine.dubflow.models.runtime import ensure_model_profile
        import hashlib

        profile = self.install.app_root / visual.OCR_PROFILE
        if not profile.is_file():
            return None, None
        manifest = json.loads(profile.read_text(encoding="utf-8"))
        identity = {"recipe": caption_scan.SCAN_RECIPE, "profile": hashlib.sha256(profile.read_bytes()).hexdigest()}

        def scanner():
            ensure_model_profile(profile, self.install.model_root)
            from engine.dubflow.ocr import runtime
            return runtime.text_detector(self.install.model_root / manifest["model_path"], self.install.ffmpeg,
                                         app_root=self.install.app_root, model_root=self.install.model_root,
                                         **({"auto": auto} if auto else {}))
        # One model for all the sources a call scans, several at once (ADR-0078), instead of one loaded per source.
        return prescan.once(scanner), identity

    def _readers(self, every_frame: bool = False) -> Any:
        """The detector and the recogniser (ADR-0062), each downloaded and loaded on first use; ``every_frame``: with
        check_film's detector for every frame of a film (``runtime.FRAME_DETECTOR_AUTO``, #1295)."""
        from engine.dubflow.docu.textcheck import Readers
        from engine.dubflow.models.runtime import ensure_model_profile
        from engine.dubflow.ocr import recognize

        scanner, _identity = self._scanner()
        profile = self.install.app_root / recognize.PROFILE
        if scanner is None or not profile.is_file():
            raise DocuError("Thiếu model đọc chữ (OCR) của DubFlow; hãy cài lại DubFlow")

        def recognizer():
            ensure_model_profile(profile, self.install.model_root)
            from engine.dubflow.ocr import runtime
            manifest = json.loads(profile.read_text(encoding="utf-8"))
            return runtime.recognizer(self.install.model_root / manifest["model_path"], app_root=self.install.app_root,
                                      model_root=self.install.model_root)
        if every_frame:
            from engine.dubflow.ocr import runtime
            frames, _identity = self._scanner(runtime.FRAME_DETECTOR_AUTO)
            return Readers(scanner, recognizer, frames)
        return Readers(scanner, recognizer)

    def _probe(self, video: Path) -> tuple[int, int]:
        found = sources.probe_size(self.install.ffprobe, video)
        if not found.get("width") or not found.get("height"):
            raise DocuError(f"Không đọc được kích thước video {video.name}")
        return int(found["width"]), int(found["height"])

    def _set_cta(self, run: Path, args: dict[str, Any]) -> dict[str, Any]:
        """MCP ``set_cta`` (Issue #1223): change the CTAs, read their lines in the narration's voice (here from the cache or
        with the on-device voice, else through the open app, which holds the cloud keys) and say where they go."""
        from engine.dubflow.docu import cta

        data_root = self.install.model_root.parent
        spec = load_spec(spec_path(run))
        timeline = cta.read_json(run / "master_audio_timeline.json")
        timeline = timeline if isinstance(timeline, dict) else None
        plan = cta.read_json(run / "visual_plan.json")
        plan = plan if isinstance(plan, dict) else None
        if args.get("request") is not None:
            found = cloud_voices.run_state(data_root, args["request"])
            described = cta.describe(run, plan, timeline, spec.language)
            if (described.get("voice") or {}).get("ready"):
                found["next"] = "render_rough_cut"
            return {**found, "cta": described}
        changes = {key: args[key] for key in ("enabled", "mid", "end") if key in args}
        if changes:
            scenes = [str(scene.get("scene_id")) for scene in (timeline or {}).get("scenes") or [] if isinstance(scene, dict)]
            cta.save_options(run, **changes, scenes=scenes or None)
        options = cta.load_options(run)
        result: dict[str, Any] = {}
        if changes and timeline is not None and cta.missing(run, timeline, options, spec.language):
            if cta.needs_app(run, timeline, options, spec.language, self.install.model_root):
                result = cloud_voices.app_run("docu_cta", {"dir": str(run)}, {"voice_service": "profile"}, data_root=data_root,
                                              next_step="set_cta with this project and request: this id until voice.ready, "
                                                        "then render_rough_cut")
                result["message"] = ("DubFlow phải đang mở: ứng dụng đọc các câu CTA bằng giọng đã đọc lời dẫn trong vài giây "
                                     "(khóa không rời ứng dụng).")
            else:
                status = cta.make_voice(run, ffmpeg=self.install.ffmpeg, model_root=self.install.model_root,
                                        app_root=self.install.app_root)
                if status.get("state") != "COMPLETED":
                    raise DocuError(str(status.get("message")))
                result = {"voice_job": {key: status.get(key) for key in ("state", "message", "lines", "credits")}}
        described = cta.describe(run, plan, timeline, spec.language)
        if timeline is None and cta.wanted(options):
            result.setdefault("next", "narrate, then set_cta again to read the lines")
        elif (described.get("voice") or {}).get("ready"):
            result.setdefault("next", "render_rough_cut (save_as keeps it); the picture before each insert is unchanged")
        return {**result, "cta": described}

    def _replan(self, run: Path, repair: list[dict[str, Any]] | None = None, by_hand: bool = False) -> dict[str, Any]:
        """A new visual plan; with ``repair`` only those slices of the saved plan are replaced (#1215); ``by_hand``: one
        without footage, for the cuts that follow (ADR-0078)."""
        spec = load_spec(spec_path(run))
        scanner, identity = self._scanner()
        from engine.dubflow.docu import look
        return visual.run(run, spec, ffmpeg=self.install.ffmpeg, scanner=scanner, ocr_identity=identity,
                          looker=look.looker(self.install.ffmpeg), facer=self._facer(), repair=repair,
                          framer=self._framer(), by_hand=by_hand)

    def _framer(self) -> Any:
        """The frame scanner of the ingest scan (ADR-0076)."""
        from engine.dubflow.docu import ingest
        return ingest.framer(self.install.ffmpeg)

    def _facer(self) -> Any:
        """The face scanner (ADR-0064), its model downloaded and loaded on first use; None without its profile."""
        from engine.dubflow.docu import faces
        from engine.dubflow.models.runtime import ensure_model_profile

        profile = self.install.app_root / faces.PROFILE
        if not profile.is_file():
            return None

        def detector() -> Any:
            ensure_model_profile(profile, self.install.model_root)
            from engine.dubflow.ocr import runtime
            manifest = json.loads(profile.read_text(encoding="utf-8"))
            return runtime.face_detector(self.install.model_root / manifest["model_path"], app_root=self.install.app_root,
                                         model_root=self.install.model_root)
        return faces.facer(self.install.ffmpeg, detector)

    def call(self, name: str, args: dict[str, Any]) -> list[dict[str, Any]]:
        """One tool call; a documentary stage's result carries its wall and CPU seconds (#1289, ``stagetime``)."""
        if name not in stagetime.STAGES:
            return self._call(name, args)
        try:
            run: Path | None = mcp_tools.project(args.get("project"), self.allowed_roots())
        except (DocuError, OSError, TypeError, ValueError):
            run = None
        with stagetime.Stage(name, run) as stage:
            content = self._call(name, args)
        return stagetime.attach(content, stage.timing)

    def _call(self, name: str, args: dict[str, Any]) -> list[dict[str, Any]]:
        install = self.install
        if name == "discover_videos":
            return _text(intake.discover(args.get("platform"), args.get("query"), args.get("page") or 1))
        if name in _SOURCE_TOOLS:
            return _text(sources.call(name, args))
        if name == "list_vietnamese_voices":
            return _text(studio.voices(install.app_root))
        if name == "create_product_video":
            return _text(studio.create_product_video(self._with_results_base(args), install,
                                                     record_run=studio.record_run(install.model_root.parent),
                                                     base_default=intake.default_base(), allowed=self.allowed_roots(),
                                                     data_root=install.model_root.parent))
        if name == "get_product_video":
            if args.get("request") is not None:
                return _text(studio.product_render_request(install.model_root.parent, args["request"]))
            return _text(studio.product_video(args.get("run")))
        if name == "list_product_videos":
            roots = [mcp_tools.output_root(args["root"])] if args.get("root") else self.allowed_roots()
            return _text(studio.list_product_videos(roots))
        if name in studio.CANDIDATE_TOOLS:
            return _text(studio.affiliate_candidates(name, args, data_root=install.model_root.parent, allowed=self.allowed_roots()))
        if name in affiliate_source.TOOL_NAMES:
            return _text(affiliate_source.call(name, args, data_root=install.model_root.parent))
        if name in studio.PROJECT_TOOLS:
            roots = [mcp_tools.output_root(args["root"])] if args.get("root") else self.allowed_roots()
            for root in roots:  # a project listed from a given root can be opened next
                if root not in self.allowed_roots():
                    self.chosen.append(root)
            base = (self.results_base(args.get("output_root")) or intake.default_base()) if name == "create_product_project" else Path()
            return _text(studio.product_projects(name, args, roots=roots, allowed=self.allowed_roots(), base=base,
                                                 remember=lambda root: root in self.allowed_roots() or self.chosen.append(root),
                                                 data_root=install.model_root.parent))
        if name == "queue_dubbing_job":
            return _text(dubbing.queue_dubbing_job(args, data_root=install.model_root.parent,
                                                   voices=lambda: studio.voices(install.app_root)))
        if name == "get_dubbing_job":
            return _text(dubbing.dubbing_job(args.get("id"), data_root=install.model_root.parent))
        if name == "list_dubbing_jobs":
            return _text(dubbing.list_dubbing_jobs(data_root=install.model_root.parent))
        if name == "get_voice_credits":
            return _text(cloud_voices.voice_credits(args, data_root=install.model_root.parent))
        if name == "get_edit":
            return _text(editing.get_edit(args, ffprobe=install.ffprobe, data_root=install.model_root.parent))
        if name == "save_edit":
            return _text(editing.save_edit(args, data_root=install.model_root.parent,
                                           probe=lambda path: editing.probe_media(install.ffprobe, path)))
        if name == "get_edit_job":
            return _text(editing.edit_job(args.get("id"), data_root=install.model_root.parent))
        if name in _OUTPUT_TOOLS:
            return _text(self._outputs(name, args))
        if name in profiles.NAMES:
            return _text(profiles.call(name, args, data_root=install.model_root.parent))
        if name == "download_video":
            page = str(args.get("url") or "")
            fetch, extra = sources.resolve_download_url(page)
            # Who made it, recorded with the file for the film's credits (ADR-0062).
            credit = {"creator": extra["creator"], "platform": extra.get("platform", "")} if extra.get("creator") else sources.creator_of(page)
            # SkyPixel's licence goes with the file into the credits (ADR-0071).
            licence = {"licence": extra["license"]} if isinstance(extra.get("license"), str) and extra["license"].strip() else {}
            got = intake.download(fetch, version_root=install.app_root.parent, data_root=install.model_root.parent,
                                  folder=intake.default_base() / "DubFlow Sources", extra={"page_url": page, **credit, **licence})
            result = {**got, "page_url": page, **extra, **credit, **sources.probe_size(install.ffprobe, Path(got["video"]))}
            if not credit.get("creator"):
                result["credit_missing"] = True
                result["note"] = "Không tìm được tác giả gốc: truyền creator khi create_project/add_sources hoặc gọi set_source_credit"
            return _text(result)
        if name == "record_screen":
            return _text(self._record(args))
        if name == "search_archives":
            return _text(archives.search(args.get("query"), source=args.get("source", "all"), media=args.get("media", "image"),
                                         limit=args.get("limit", archives.DEFAULT_LIMIT),
                                         min_width=args.get("min_width", archives.DEFAULT_MIN_WIDTH), with_files=args.get("with_files", False)))
        if name == "download_archive_item":
            data_root = install.model_root.parent
            folder = intake.results_base(args["folder"], store=data_root / "source-media", what="folder") if args.get("folder") \
                else intake.default_base() / "DubFlow Sources"
            return _text(archives.download(args.get("source"), args.get("id"), folder=folder, file=args.get("file")))
        if name == "list_voices":
            return _text(intake.voices(install.app_root))
        if name == "create_project":
            # As the page's Tạo dự án: <chosen results folder or Videos>\DubFlow Output\Phim tai lieu - <title>\run-<id>.
            created = intake.create_project(title=str(args.get("title") or ""), topic=str(args.get("topic") or ""),
                                            target_minutes=args.get("target_minutes"), framing=args.get("framing") or "none",
                                            burn_end_credits=bool(args.get("burn_end_credits", False)), sources=args.get("sources"),
                                            app_root=install.app_root, model_root=install.model_root, ffmpeg=install.ffmpeg,
                                            ffprobe=install.ffprobe, base=self.results_base(args.get("output_root")),
                                            language=args.get("source_language") or "zh",
                                            film_language=args.get("language") or "en")
            run = Path(created["project"])
            intake.record_run(install.model_root.parent, run)
            self._remember(run)
            said = self._voice_said(run, self._bind_voice(run, args.get("profile"), by="create_project"),
                                    args.get("language") or "en")
            return _text({**created, **said, "next": "get_script_brief, then save_script"})
        if name == "list_projects":
            if args.get("root"):
                root = mcp_tools.output_root(args["root"])
                if root not in self.chosen:
                    self.chosen.append(root)
                return _text(mcp_tools.list_projects([root]))
            return _text(mcp_tools.list_projects(self.allowed_roots()))
        run = mcp_tools.project(args.get("project"), self.allowed_roots())
        intake.record_run(install.model_root.parent, run)  # also a project made before this record existed
        if name == "get_script_brief":
            return _text(intake.script_brief(run))
        if name == "save_script":
            return _text(intake.save_script(run, args.get("script")))
        if name == "set_film_language":
            if args.get("profile") not in (None, ""):
                cloud_voices.profile_choice(install.model_root.parent, args["profile"])  # an unknown profile changes nothing
            changed = set_language(run, args.get("language"))
            return _text({**changed, **self._voice_said(run, self._language_voice(run, args), changed["language"]),
                          "next": "get_script_brief, then save_script and narrate"})
        if name == "narrate":
            data_root = install.model_root.parent
            if args.get("request") is not None:  # Issue #1147: a narration the app reads with the cloud voice
                found = cloud_voices.run_state(data_root, args["request"])
                if found["request_state"] == "STARTED":
                    status = cloud_voices.narration_status(run)
                    found.update(state=status.get("state"), message=status.get("message") or found["message"])
                    # The app's answer says STARTED for good; the narration it started has ended (Fehmarnbelt film,
                    # 2026-12-12: request_state stayed STARTED after the job was COMPLETED).
                    if status.get("state") in ("COMPLETED", "FAILED", "CANCELLED"):
                        found["request_state"] = status["state"]
                    if status.get("state") == "COMPLETED":
                        found["next"] = "plan_visuals"
                        found.update(self._pace_said(run))
                return _text(found)
            # #1281: the project's own profile reads it (named here, kept from before, else the active one, kept now).
            bound = (self._bind_voice(run, args["profile"], by="narrate") if args.get("profile") not in (None, "")
                     else self._film_voice(run) or self._bind_voice(run, None, by="narrate"))
            profile_id = bound["profile"] if bound else None
            voice = cloud_voices.tool_voice(args, data_root=data_root, use="documentary", profile=profile_id)
            film = load_spec(spec_path(run)).language
            said = {"film_voice": {"profile": profile_id, "profile_name": (bound or {}).get("profile_name") or ""}} if bound else {}
            if voice is not None:
                _profile, choice = cloud_voices.profile_choice(data_root, profile_id)
                reader = filmvoice.voice_of(choice)
                wrong = filmvoice.problem(reader, film, self._saved_script(run),
                                          profile=str((bound or {}).get("profile_name") or ""))
                if wrong:
                    raise DocuError(wrong)
                filmvoice.remember(run, reader)
                if said:
                    said["film_voice"]["voice"] = filmvoice.name_of(reader)
                low, high = CLOUD_SPEEDS["elevenlabs" if (choice.get("settings") or {}).get("provider") == "elevenlabs" else "vibi"]
                if args.get("speed") is not None and not low <= float(args["speed"]) <= high:
                    raise DocuError(f"speed của giọng cloud này phải từ {low:g} đến {high:g}")
                request = {"dir": str(run), "voice": str(args.get("voice") or ""), "speed": float(args.get("speed") or 1.0)}
                return _text({**cloud_voices.app_run("docu_narrate", request, {**voice, "profile": profile_id}, data_root=data_root,
                                                     next_step="narrate with this project and request: this id until state "
                                                               "is COMPLETED, then plan_visuals"), **said})
            if args.get("speed") is not None and not 0.8 <= float(args["speed"]) <= 1.2:
                raise DocuError("speed của giọng Kokoro phải từ 0.8 đến 1.2")
            status = intake.narrate(run, app_root=install.app_root, model_root=install.model_root, ffmpeg=install.ffmpeg,
                                    voice=str(args.get("voice") or ""), speed=float(args.get("speed") or 1.0))
            if status.get("state") != "COMPLETED":
                raise DocuError(str(status.get("message")))
            filmvoice.remember(run, None)
            if said:
                said["film_voice"]["voice"] = filmvoice.name_of(None)
            return _text({**status, **said, **self._pace_said(run), "next": "plan_visuals"})
        if name == "plan_visuals" and args.get("scenes") is not None:
            if args.get("replace") is not None:
                raise DocuError("Chỉ dùng một trong hai: scenes (bản đồ cắt của cả phim) hoặc replace (vài lát cắt)")
            return _text(mcp_tools.plan_from_cuts(run, args["scenes"], self._replan))
        if name == "plan_visuals":
            replace = args.get("replace")
            if replace is not None and (not isinstance(replace, list) or not replace):
                raise DocuError("replace: danh sách {scene_id, index} các lát cần thay (inspect_timeline_state)")
            status = self._replan(run, repair=replace) if replace is not None else self._replan(run)
            if status.get("state") != "COMPLETED":
                raise DocuError(str(status.get("message")))
            if replace is not None:
                return _text({"state": status.get("state"), "message": status.get("message"), **(status.get("repair") or {}),
                              "next": "render_rough_cut, rồi check_film {only_changed: true}"})
            return _text({**status, "warnings": (mcp_tools.inspect(run).get("plan_warnings")), "next": "render_rough_cut"})
        if name == "inspect_timeline_state":
            self._film_voice_quiet(run)
            return _text(mcp_tools.inspect(run))
        if name == "replace_timeline_clip":
            return _text(mcp_tools.replace_clip(run, args.get("scene_id"), args.get("clip_index"), args.get("new_source_id"),
                                                args.get("start_time"), args.get("crop"), force=args.get("force") is True))
        if name == "edit_scene_cuts":
            return _text(mcp_tools.edit_scene_cuts(run, args.get("scenes")))
        if name == "edit_timeline_cuts":
            return _text(mcp_tools.edit_timeline_cuts(run, args.get("cuts"), args.get("until")))
        if name == "set_slice_motion":
            return _text({**visual.set_motion(run, args.get("scene_id"), args.get("clip_index"),
                                              args["motion"] if "motion" in args else visual.UNSET,
                                              args["speed"] if "speed" in args else visual.UNSET),
                          "note": "Dựng lại bản nháp (render_rough_cut) để thấy chuyển động; lập lại kế hoạch vẫn giữ nó"})
        if name == "reset_scene_cuts":
            return _text(mcp_tools.reset_scene_cuts(run, args.get("scene_ids"), replan=self._replan))
        if name == "set_source_cover":
            return _text(mcp_tools.set_source_cover(run, args.get("source_id"), args.get("band"), args.get("logos")))
        if name == "set_source_subject":
            return _text(visual.set_subject(run, args.get("source_id"), args.get("names"), args.get("people"),
                                            clear=bool(args.get("clear"))))
        if name == "set_shot_sizes":
            return _text(visual.set_shot_sizes(run, args.get("source_id"), args.get("sizes"), marks=args.get("marks"),
                                               clear=bool(args.get("clear"))))
        if name == "get_source_sheet":
            info, data = mcp_tools.source_sheet(run, self.install, args.get("source_id"), args.get("page"))
            return [{"type": "text", "text": json.dumps(info, ensure_ascii=False)},
                    {"type": "image", "data": mcp_tools.png_base64(data), "mimeType": "image/jpeg"}]
        if name == "apply_smart_label_overlay":
            return _text(mcp_tools.apply_label(run, args.get("scene_id"), args.get("text_en"), args.get("pos_x"), args.get("pos_y"),
                                               args.get("width"), args.get("clip_index")))
        if name == "set_render_options":
            chosen = overlays.save_options(run, graphics=args.get("graphics"), captions=args.get("captions"),
                                           music_path=args.get("music_path"), music=args.get("music"), sfx=args.get("sfx"),
                                           mix=args.get("mix"), caption_size=args.get("caption_size"))
            return _text({"options": overlays.describe(chosen), "note": "Dựng lại bản nháp (render_rough_cut) để áp dụng"})
        if name == "set_cta":
            return _text(self._set_cta(run, args))
        if name == "set_framing":
            return _text({**visual.reframe(run, args.get("preset")), "note": "Dựng lại bản nháp (render_rough_cut) để thấy khung mới"})
        if name == "get_plan_options":
            return _text({"options": planopts.describe(run)})
        if name == "set_plan_options":
            return _text(mcp_tools.set_plan_options(run, {key: args[key] for key in planopts.DEFAULTS if key in args},
                                                    replan=args.get("replan"), replanner=self._replan))
        if name == "set_scene_graphic":
            return _text(mcp_tools.set_scene_graphic(run, args.get("scene_id"), args.get("graphic"), replan=args.get("replan"),
                                                     replanner=self._replan))
        if name == "set_labels":
            return _text(mcp_tools.set_labels(run, args.get("labels")))
        if name == "remove_label":
            return _text(mcp_tools.remove_label(run, args.get("label_id")))
        if name == "adjust_pacing_and_transitions":
            return _text(mcp_tools.adjust_pacing(run, self.install, chapter=args.get("chapter"), max_clip_duration=args.get("max_clip_duration"),
                                                 ken_burns_intensity=args.get("ken_burns_intensity"), replan=self._replan))
        if name == "render_rough_cut":
            if args.get("save_as") is not None:
                clean_tools.checked_name(args.get("save_as"))
            status = roughcut.run(run, load_spec(spec_path(run)), ffmpeg=self.install.ffmpeg,
                                  probe=lambda video: roughcut.probe_display(self.install.ffprobe, video))
            if status.get("state") != "COMPLETED":
                raise DocuError(str(status.get("message")))
            if args.get("save_as") is not None:
                status = {**status, "saved": clean_tools.save_render(run, args.get("save_as"), status)}
            return _text(status)
        if name == "list_renders":
            return _text({"renders": clean_tools.list_renders(run)})
        if name == "make_edit_draft":
            return _text(edit_layers.build(run, full=args.get("full_render"), clean=args.get("clean_render"), ffmpeg=install.ffmpeg,
                                           ffprobe=install.ffprobe, install=args.get("install") is not False))
        if name == "add_sources":
            added = intake.add_sources(run, args.get("sources"), app_root=install.app_root, model_root=install.model_root,
                                       ffmpeg=install.ffmpeg, ffprobe=install.ffprobe, language=args.get("source_language") or "zh")
            new = [item["id"] for item in added.get("added") or []]
            if added.get("text_free"):
                # Clips their maker vouches for (ADR-0078): no text scan, everything else as for any source.
                _scanner, identity = self._scanner()
                for source_id in added["text_free"] if identity is not None else ():
                    visual.trust_text_free(run, source_id, ffmpeg=install.ffmpeg, identity=identity)
            if args.get("clean_windows", True) is not False:
                # The clean framing's windows of every new video (#1295): a slice can point at it at once.
                scanner, identity = self._scanner()
                from engine.dubflow.docu.look import looker
                find = (None if scanner is None or identity is None else
                        lambda source_id: clean_tools.find_windows(run, source_id, ffmpeg=install.ffmpeg, scanner=scanner,
                                                                   identity=identity, looker=looker(install.ffmpeg),
                                                                   framer=self._framer()))
                windows = clean_tools.new_source_windows(
                    run, new, find, warm=None if find is None else lambda items: visual.warm_scans(
                        run, items, ffmpeg=install.ffmpeg, framer=self._framer(), looker=looker(install.ffmpeg), scanner=scanner,
                        identity=identity))
                if windows:
                    added["clean_windows"] = windows
            return _text(added)
        if name == "set_source_credit":
            return _text(intake.set_source_credit(run, args.get("source_id"), args.get("creator"), args.get("platform"), args.get("url"),
                                                  args.get("licence")))
        if name == "find_clean_windows":
            scanner, identity = self._scanner()
            if scanner is None or identity is None:
                raise DocuError("Thiếu model dò chữ (OCR) của DubFlow; hãy cài lại DubFlow")
            from engine.dubflow.docu import look
            return _text(clean_tools.find_windows(run, args.get("source_id"), ffmpeg=install.ffmpeg, scanner=scanner, identity=identity,
                                                  sheet=bool(args.get("sheet")), looker=look.looker(install.ffmpeg),
                                                  framer=self._framer()))
        if name == "scan_sources":
            scanner, identity = self._scanner()
            return _text(visual.scan_sources(run, args.get("source_ids"), ffmpeg=install.ffmpeg, framer=self._framer(),
                                             facer=self._facer(), scanner=scanner, ocr_identity=identity,
                                             refresh=bool(args.get("refresh", False))))
        if name == "check_clean_window":
            return _text(clean_tools.check_window(run, args.get("source_id"), args.get("start"), args.get("end"), args.get("crop"),
                                                  ffmpeg=install.ffmpeg, readers=self._readers(), probe=self._probe))
        if name == "verify_clean_plan":
            return _text(clean_tools.verify(run, ffmpeg=install.ffmpeg, readers=self._readers(), probe=self._probe,
                                            repair=lambda project, slices: self._replan(project, repair=slices),
                                            fix=bool(args.get("fix", True)), rounds=int(args.get("rounds", 3))))
        if name == "check_film":
            self._film_voice_quiet(run)
            return _text(clean_tools.check_film(run, render=args.get("render"), checks=args.get("checks"), every=args.get("every"),
                                                only_changed=args.get("only_changed"), slices=args.get("slices"),
                                                baseline=args.get("baseline"), language=args.get("language"),
                                                ffmpeg=install.ffmpeg, ffprobe=install.ffprobe, readers=self._readers(every_frame=True),
                                                resolve=lambda value: mcp_tools.project(value, self.allowed_roots())))
        if name == "export_upload_package":
            return _text(clean_tools.upload_package(run, args))
        if name == "sync_to_capcut_draft":
            root = Path(args["capcut_drafts_dir"]) if args.get("capcut_drafts_dir") else capcut_draft.default_root()
            return _text(capcut_draft.export(run, load_spec(spec_path(run)), root=root))
        if name == "get_frame":
            data = mcp_tools.frame(run, self.install, args.get("time"), args.get("source_id"))
            return [{"type": "image", "data": mcp_tools.png_base64(data), "mimeType": "image/png"}]
        raise KeyError(name)

    def handle(self, message: Any) -> dict[str, Any] | None:
        """One JSON-RPC message in, its response out (None for notifications)."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
        method, ident = message.get("method"), message.get("id")
        if ident is None:
            return None
        params = message.get("params") if isinstance(message.get("params"), dict) else {}

        def ok(result: dict[str, Any]) -> dict[str, Any]:
            return {"jsonrpc": "2.0", "id": ident, "result": result}

        if method == "initialize":
            asked = params.get("protocolVersion")
            self.activity.client = client_name(params.get("clientInfo"))
            return ok({"protocolVersion": asked if asked in SUPPORTED else PROTOCOL, "capabilities": {"tools": {"listChanged": False}},
                       "serverInfo": SERVER, "instructions": INSTRUCTIONS})
        if method == "ping":
            return ok({})
        if method == "tools/list":
            return ok({"tools": TOOLS})
        if method == "tools/call":
            name, args = params.get("name"), params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            if name not in {tool["name"] for tool in TOOLS}:
                return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32602, "message": f"Unknown tool: {name}"}}
            self.activity.start(name, args)
            try:
                content = self.call(name, args)
            except DocuError as error:
                self.activity.finish(False, error.message)
                return ok({"content": [{"type": "text", "text": error.message}], "isError": True})
            except Exception as error:  # a tool failing must not end the session
                traceback.print_exc(file=sys.stderr)
                self.activity.finish(False, f"{type(error).__name__}: {error}")
                return ok({"content": [{"type": "text", "text": f"{type(error).__name__}: {error}"}], "isError": True})
            self.activity.finish(True, _summary(name, content), _project_of(content))
            return ok({"content": content, "isError": False})
        return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def serve(server: Server, stdin: TextIO, stdout: TextIO) -> None:
    for line in stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            reply: dict[str, Any] | None = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            reply = server.handle(message)
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()
