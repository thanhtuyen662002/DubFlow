"""What an MCP client (Claude, Codex, Antigravity) is doing in DubFlow, for the desktop app to show.

The server writes ``<data root>/control/mcp-activity.json`` around every tool
call: the call running now (with its project, so the page can follow that
project's narration, plan or render progress, and the client that sent it)
and the last calls with how they ended. The app reads it every few seconds;
nothing reads it back here.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
from typing import Any, Callable

FILE = "mcp-activity.json"
KEEP = 30


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _folder(video: Any) -> str:
    """A dubbed video by its folder's title: <title> of …/<title> - vi/run-…/final_vi.mp4."""
    parts = Path(str(video or "")).parts
    name = parts[-3] if len(parts) >= 3 else (parts[-1] if parts else "")
    return (name[:-len(" - vi")] if name.endswith(" - vi") else name)[:80]


# Kho ứng viên's statuses (#1133), as the app shows them.
_CANDIDATE_STATUS = {"new": "Mới", "shortlisted": "Đã chọn", "rejected": "Loại", "project_created": "Đã tạo dự án"}


def _candidate_marks(args: dict[str, Any]) -> str:
    """"Đánh dấu 1 ứng viên là “Đã chọn”", or for ``updates`` "Đánh dấu 5 ứng viên: 1 “Đã tạo dự án”, 4 “Loại”"."""
    def name(status: Any) -> str:
        return _CANDIDATE_STATUS.get(str(status), str(status)[:20])

    updates = args.get("updates")
    if not isinstance(updates, list):
        return f"Đánh dấu 1 ứng viên là “{name(args.get('status'))}”"
    counts: dict[str, int] = {}
    for update in updates:
        status = name(update.get("status") if isinstance(update, dict) else None)
        counts[status] = counts.get(status, 0) + 1
    if len(counts) == 1:
        return f"Đánh dấu {len(updates)} ứng viên là “{next(iter(counts))}”"
    return f"Đánh dấu {len(updates)} ứng viên: " + ", ".join(f"{count} “{status}”" for status, count in counts.items())


def _folder_name(value: Any) -> str:
    """A SKU project by its folder: <name> [<sku>] of …/Ban hang - <name> [<sku>] (ADR-0065)."""
    name = Path(str(value or "").replace("\\", "/")).name
    return (name[len("Ban hang - "):] if name.startswith("Ban hang - ") else name)[:80]


def client_name(info: Any) -> str:
    """The agent by the ``clientInfo`` it sent on initialize: "Codex" (``codex-mcp-client``: the Codex CLI, its IDE
    extension and the ChatGPT desktop app), "Antigravity" (``antigravity-client``: the Antigravity app, CLI and IDE),
    "Claude" (Claude Code, Claude Desktop), else its own title or name."""
    info = info if isinstance(info, dict) else {}
    said = [" ".join(str(info.get(key) or "").split()) for key in ("title", "name")]
    words = " ".join(said).lower()
    if "codex" in words or "chatgpt" in words:
        return "Codex"
    if "antigravity" in words:
        return "Antigravity"
    if "claude" in words:
        return "Claude"
    return next((text for text in said if text), "")[:40]


def label(tool: str, args: dict[str, Any]) -> str:
    """The call in the app's words."""
    def arg(name: str, limit: int = 80) -> str:
        return " ".join(str(args.get(name) or "").split())[:limit]
    labels: dict[str, Callable[[], str]] = {
        "discover_videos": lambda: f"Tìm video trên {arg('platform')}: {arg('query', 60)}",
        "download_video": lambda: f"Tải video {arg('url', 120)}",
        "search_archives": lambda: f"Tìm ảnh/phim có giấy phép: {arg('query', 80)}",
        "record_screen": lambda: {"start": "Bắt đầu quay màn hình", "mark": f"Đánh dấu bước: {arg('label', 80)}",
                                  "stop": "Dừng quay màn hình", "status": "Xem bản quay màn hình",
                                  "windows": "Liệt kê cửa sổ để quay"}.get(arg("action", 10), "Quay màn hình"),
        "download_archive_item": lambda: f"Tải {arg('id', 100)} từ {arg('source', 10)}",
        "create_project": lambda: f"Tạo dự án “{arg('title', 100)}” ({len(args.get('sources') or [])} nguồn)",
        "get_script_brief": lambda: "Đọc lời gốc và số liệu của các nguồn",
        "save_script": lambda: "Lưu kịch bản",
        "set_film_language": lambda: "Đổi ngôn ngữ phim sang " + ("tiếng Đức" if args.get("language") == "de" else "tiếng Anh"),
        "list_voices": lambda: "Xem danh sách giọng đọc",
        "narrate": lambda: f"Tạo lời đọc (giọng {arg('voice', 30)})",
        "plan_visuals": lambda: (f"Thay {len(args['replace'])} lát cắt bằng cảnh sạch chưa dùng"
                                 if isinstance(args.get("replace"), list) else
                                 f"Lập kế hoạch từ bản đồ cắt {len(args['scenes'])} cảnh"
                                 if isinstance(args.get("scenes"), list) else "Lập kế hoạch hình ảnh"),
        "list_projects": lambda: "Xem danh sách dự án",
        "inspect_timeline_state": lambda: "Xem dòng thời gian",
        "replace_timeline_clip": lambda: f"Thay lát cắt {arg('scene_id', 20)} #{arg('clip_index', 4)} bằng {arg('new_source_id', 10)} từ {arg('start_time', 10)} s",
        "edit_scene_cuts": lambda: f"Cắt lại {len(args.get('scenes') or [])} cảnh theo ý agent",
        "set_slice_motion": lambda: f"Đặt chuyển động cho lát cắt {arg('scene_id', 20)} #{arg('clip_index', 4)}",
        "edit_timeline_cuts": lambda: f"Đặt {len(args.get('cuts') or [])} đoạn cắt theo thời gian phim",
        "reset_scene_cuts": lambda: "Trả " + (f"{len(args.get('scene_ids') or [])} cảnh" if args.get("scene_ids") else "mọi cảnh")
                                    + " về kế hoạch tự động",
        "set_source_cover": lambda: f"Đặt vùng che phụ đề, logo cho {arg('source_id', 10)}",
        "apply_smart_label_overlay": lambda: f"Thêm nhãn “{arg('text_en', 60)}” ở {arg('scene_id', 20)}",
        "set_labels": lambda: f"Đặt lại toàn bộ nhãn ({len(args.get('labels') or [])})",
        "remove_label": lambda: f"Bỏ nhãn {arg('label_id', 20)}",
        "adjust_pacing_and_transitions": lambda: "Đổi nhịp cắt và lập lại kế hoạch",
        "set_framing": lambda: f"Đổi khung hình: {arg('preset', 20)}",
        "set_render_options": lambda: "Đổi thẻ số liệu, phụ đề hoặc nhạc nền của bản nháp",
        "set_cta": lambda: "Xem lời kêu gọi (CTA) của phim" if not any(key in args for key in ("enabled", "mid", "end", "request"))
                           else "Đặt lời kêu gọi đăng ký, bình luận (CTA) của phim",
        "get_plan_options": lambda: "Xem tùy chọn kế hoạch hình ảnh",
        "set_plan_options": lambda: "Đổi tùy chọn kế hoạch hình ảnh",
        "set_scene_graphic": lambda: f"Đổi đồ họa của cảnh {arg('scene_id', 20)}",
        "render_rough_cut": lambda: "Dựng bản nháp" + (f" và lưu thành “{arg('save_as', 60)}”" if args.get("save_as") else ""),
        "sync_to_capcut_draft": lambda: "Xuất sang CapCut",
        "get_frame": lambda: f"Xem khung hình ở {arg('time', 10)} s" + (f" của {arg('source_id', 10)}" if args.get("source_id") else ""),
        # ADR-0062: clean picture, the film check, sources and credits.
        "add_sources": lambda: f"Thêm {len(args.get('sources') or [])} nguồn vào dự án",
        "set_source_credit": lambda: f"Ghi tác giả {arg('creator', 60)} cho {arg('source_id', 10)}",
        "set_source_subject": lambda: f"Đặt chủ thể cho {arg('source_id', 10)}",
        # #1254: shot sizes.
        "set_shot_sizes": lambda: f"Gắn cỡ cảnh cho {arg('source_id', 10)}",
        "get_source_sheet": lambda: f"Xem bảng cảnh của {arg('source_id', 10)}" + (f" (trang {arg('page', 4)})" if args.get("page") else ""),
        "find_clean_windows": lambda: f"Tìm đoạn sạch chữ của {arg('source_id', 10)}",
        # ADR-0076: the ingest scan.
        "scan_sources": lambda: (f"Quét {len(args.get('source_ids') or [])} nguồn (chớp, chuyển cảnh, logo, mặt người)"
                                 if args.get("source_ids") else "Quét mọi nguồn (chớp, chuyển cảnh, logo, mặt người)"),
        "check_clean_window": lambda: f"Đọc chữ trong khung {arg('source_id', 10)} {arg('start', 10)}-{arg('end', 10)} s",
        "verify_clean_plan": lambda: "Đọc chữ mọi lát cắt" + (" và sửa kế hoạch" if args.get("fix", True) else ""),
        "check_film": lambda: (f"Kiểm tra phần {arg('render', 60) or 'bản nháp'} khác bản đã kiểm tra"
                               if isinstance(args.get("baseline"), dict)
                               else f"Kiểm tra lại phần đã đổi của {arg('render', 60) or 'bản nháp'}"
                               if args.get("only_changed") is True or args.get("slices")
                               else f"Kiểm tra từng khung hình của {arg('render', 60) or 'bản nháp'}"),
        "list_renders": lambda: "Xem các bản dựng đã lưu",
        "make_edit_draft": lambda: f"Dựng bản nháp nhiều lớp cho Chỉnh sửa từ “{arg('full_render', 60)}”",
        "export_upload_package": lambda: f"Tạo gói đăng YouTube từ {arg('render', 60) or 'bản nháp'}",
        # #994: finding footage on every source.
        "search_sources": lambda: f"Tìm footage trên {', '.join(args.get('sources') or ['Bilibili', 'YouTube', 'SkyPixel'])[:60]}: "
                                  + " ".join([arg('query', 60), *(str(item) for item in (args.get('suffixes') or []))])[:90],
        "list_footage_suffixes": lambda: "Xem các hậu tố tìm footage",
        "get_trends": lambda: f"Xem đề tài hot trên {arg('platform', 20)}",
        "suggest_keywords": lambda: f"Gợi ý từ khóa {arg('platform', 20)}: {arg('query', 60)}",
        # #996: Bán hàng.
        "list_vietnamese_voices": lambda: "Xem giọng đọc tiếng Việt",
        "create_product_video": lambda: f"Tạo video bán hàng “{arg('name', 80)}” ({len(args.get('scripts') or [])} kịch bản)"
                                        + (f" trong dự án {_folder_name(args.get('product_project'))}" if args.get("product_project") else "")
                                        + (" (hậu kỳ, qua app)" if args.get("mastering_level") not in (None, "off") else ""),
        "get_product_video": lambda: "Xem tiến độ video bán hàng",
        "list_product_videos": lambda: "Xem danh sách video bán hàng",
        # ADR-0065: SKU projects.
        "list_product_projects": lambda: "Xem các dự án sản phẩm (SKU)",
        "get_product_project": lambda: f"Mở dự án sản phẩm {_folder_name(args.get('project_dir'))}",
        "create_product_project": lambda: f"Tạo dự án sản phẩm “{str((args.get('project') or {}).get('name') or '')[:80]}”"
                                          if isinstance(args.get("project"), dict) else "Tạo dự án sản phẩm",
        "update_product_project": lambda: f"Sửa dự án sản phẩm {_folder_name(args.get('project_dir'))}: "
                                          + ", ".join(sorted(args.get("changes") or {}) if isinstance(args.get("changes"), dict) else [])[:80],
        "verify_product_match": lambda: f"Kiểm định khớp mẫu dự án sản phẩm {_folder_name(args.get('project_dir'))}",
        "export_product_post_package": lambda: f"Xuất gói đăng bài của dự án sản phẩm {_folder_name(args.get('project_dir'))}",
        # #1133 / #1137: Kho ứng viên.
        "list_affiliate_candidates": lambda: "Xem kho ứng viên sản phẩm"
                                             + (f" (từ khóa “{arg('keyword', 40)}”)" if args.get("keyword") else ""),
        "mark_affiliate_candidate": lambda: _candidate_marks(args),
        # #1303: Nguồn sản phẩm through the open app (scrolling stays with the user).
        "open_affiliate_source": lambda: "Mở trang trong Nguồn sản phẩm: " + (arg("url", 100) if args.get("url") else
                                         (f"tìm “{arg('keyword', 40)}” trên {arg('site', 20)}" if args.get("keyword") else arg("site", 20)))
                                         if not args.get("request") else f"Xem yêu cầu mở trang {arg('request', 40)}",
        "scan_affiliate_page": lambda: "Quét danh sách sản phẩm trên trang Nguồn sản phẩm đang mở"
                                       if not args.get("request") else f"Xem kết quả quét {arg('request', 40)}",
        "get_affiliate_source_state": lambda: "Xem trang Nguồn sản phẩm đang mở",
        # #998: lồng tiếng through the app's queue.
        "queue_dubbing_job": lambda: f"Gửi video vào Hàng đợi lồng tiếng: {Path(str(args.get('video') or '')).name[:100]}",
        "get_dubbing_job": lambda: f"Xem tiến độ lồng tiếng {arg('id', 40)}",
        "list_dubbing_jobs": lambda: "Xem các video lồng tiếng do agent gửi",
        # #1146: the cloud voice keys' credits (masked keys only).
        "get_voice_credits": lambda: "Xem số credit còn lại của các khóa giọng đọc"
                                     + (f" cho {args['characters']} ký tự" if isinstance(args.get("characters"), int) else ""),
        # #1000: what DubFlow makes from a dubbed video.
        "list_dubbed_videos": lambda: "Xem các video đã lồng tiếng xong",
        "get_dubbed_video": lambda: f"Xem video đã lồng tiếng {_folder(args.get('video'))}",
        "make_shorts": lambda: f"Cắt {len(args.get('items') or [])} Shorts từ {_folder(args.get('video'))}",
        "make_landscape_16x9": lambda: f"Đổi khung 16:9 ({arg('mode', 20)}): {_folder(args.get('video'))}",
        "package_video": lambda: f"Đóng gói đăng bài: {_folder(args.get('video'))}",
        "get_video_job": lambda: f"Xem tiến độ {arg('kind', 10)}: {_folder(args.get('video'))}",
        "cancel_video_job": lambda: f"Hủy {arg('kind', 10)}: {_folder(args.get('video'))}",
        "suggest_post": lambda: f"Gợi ý bài đăng cho {_folder(args.get('video'))}",
        "create_compilation": lambda: f"Ghép video “{arg('title', 80)}” ({len(args.get('items') or [])} phần)",
        "get_compilation": lambda: "Xem tiến độ ghép video",
        "list_compilations": lambda: "Xem danh sách video ghép",
        # #1002: Chỉnh sửa.
        "get_edit": lambda: f"Mở bản nháp Chỉnh sửa của {_folder(args.get('video'))}",
        "save_edit": lambda: ("Lưu và xuất" if args.get("export") else "Lưu") + f" bản chỉnh sửa của {_folder(args.get('video'))}",
        "get_edit_job": lambda: f"Xem kết quả chỉnh sửa {arg('id', 40)}",
        "list_profiles": lambda: "Xem danh sách hồ sơ",
        "get_profile": lambda: f"Xem hồ sơ {arg('profile', 60) or 'đang dùng'}",
        "describe_settings": lambda: "Xem các mục cài đặt",
        "update_profile_settings": lambda: f"Đổi cài đặt hồ sơ {arg('profile', 60) or 'đang dùng'}",
        "create_profile": lambda: f"Tạo hồ sơ {arg('name', 60)}",
        "rename_profile": lambda: f"Đổi tên hồ sơ {arg('profile', 60)}",
        "update_profile_note": lambda: ("Ghi thêm vào" if args.get("append") is not None else "Sửa")
        + f" ghi chú hồ sơ {arg('profile', 60) or 'đang dùng'}",
        "set_active_profile": lambda: f"Chuyển sang hồ sơ {arg('profile', 60)}",
        "delete_profile": lambda: f"Xóa hồ sơ {arg('profile', 60)}",
    }
    return labels.get(tool, lambda: tool)()


class Activity:
    """The activity file of one server process; a failed write never fails a tool."""

    def __init__(self, path: Path | None, *, clock: Callable[[], str] = _now) -> None:
        self.path = path
        self.clock = clock
        self.session = f"{os.getpid()}-{int(time.time())}"
        self.client = ""  # set from the client's initialize (client_name)
        self.recent: list[dict[str, Any]] = []
        self.current: dict[str, Any] | None = None
        try:
            saved = json.loads(path.read_text(encoding="utf-8")) if path else {}
            if isinstance(saved.get("recent"), list):
                self.recent = [item for item in saved["recent"] if isinstance(item, dict)][:KEEP]
        except (OSError, ValueError, AttributeError):
            pass

    def start(self, tool: str, args: dict[str, Any]) -> None:
        self.current = {"tool": tool, "label": label(tool, args), "project": args.get("project") if isinstance(args.get("project"), str) else None,
                        "started": self.clock(), **({"client": self.client} if self.client else {})}
        self._write()

    def finish(self, ok: bool, message: str = "", project: str | None = None) -> None:
        if self.current is None:
            return
        done = {**self.current, "finished": self.clock(), "state": "done" if ok else "failed", "message": " ".join(message.split())[:300]}
        if project and not done.get("project"):
            done["project"] = project
        self.recent = [done, *self.recent][:KEEP]
        self.current = None
        self._write()

    def _write(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            partial = self.path.with_name(self.path.name + ".partial")
            partial.write_text(json.dumps({"schema_version": 1, "session": self.session, "updated": self.clock(),
                                           "current": self.current, "recent": self.recent}, ensure_ascii=False), encoding="utf-8")
            partial.replace(self.path)
        except OSError:
            pass


def default_path(model_root: Path) -> Path:
    """``<data root>/control/mcp-activity.json``, next to the app's job status files."""
    return model_root.parent / "control" / FILE
