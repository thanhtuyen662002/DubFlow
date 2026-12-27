"""What the MCP server can do to a documentary project (ADR-0049, phase 4b).

Every tool names a project by its run folder and touches nothing outside
documentary run folders, CapCut's draft folder (``sync_to_capcut_draft``) and
the bundled FFmpeg. A run folder counts only directly under a DubFlow Output
root the server was given (the default ones, in Videos and in the
user's chosen results folder, or one passed to ``list_projects``), and only while no symlink or junction inside it leads
elsewhere. Tools return plain data; the server turns it into MCP results.
"""
from __future__ import annotations

import base64
import copy
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from typing import Any, Callable

from . import archives, capcut_draft, clean, filmvoice, infographic, matcher, planopts, risks, roughcut, routemap, sheets, visual
from . import script as docu_script
from . import labels as label_rule, overlays
from .project import DocuError, load_spec, script_path, spec_path, work_dir, write_json
from .script import CHAPTERS

_RUN = re.compile(r"run-[0-9a-f]{12}")
PREFIX = "Phim tai lieu - "
MAX_LABELS = 300
MAX_LABEL_TEXT = 160
# IsReparseTagNameSurrogate: the reparse point names another file (symlink, junction, mount point),
# unlike a OneDrive placeholder or an app execution alias.
_NAME_SURROGATE = 0x20000000


@dataclass(frozen=True)
class Install:
    """Where the bundled runtime keeps FFmpeg and the models."""

    app_root: Path
    ffmpeg: Path
    ffprobe: Path
    model_root: Path

    @classmethod
    def here(cls) -> "Install":
        return cls.at(Path(__file__).resolve().parents[3])

    @classmethod
    def at(cls, app: Path) -> "Install":
        """The install whose release ``app`` folder this is. An installed release (``<root>\\versions\\<v>\\app``) keeps
        its models, and every tool its data (``model_root.parent``: control requests, profiles, downloads), in the
        install folder ``<root>``, as the desktop host does (``data_root``), whether or not ``<root>\\models`` is there
        yet; never in the release folder, which must hold its signed manifest's files only (#1307: on a fresh install,
        before the app had made ``models``, MCP wrote its control files there and every download refused the bundle).
        A development checkout keeps its old places."""
        media = app.parent / "runtime" / "media"
        root = install_root(app)
        if root is not None:
            models = root / "models"
        else:
            control = app.parent.parent.parent
            models = control / "models" if (control / "models").is_dir() else app.parent / "models"
        ffmpeg = Path(os.environ.get("DUBFLOW_FFMPEG") or media / "ffmpeg.exe")
        ffprobe = Path(os.environ.get("DUBFLOW_FFPROBE") or media / "ffprobe.exe")
        return cls(app, ffmpeg, ffprobe, models)


def install_root(app: Path) -> Path | None:
    """``<root>`` of a release's ``app`` folder at ``<root>\\versions\\<v>\\app``, else None (the desktop host's
    ``updater::install_root``)."""
    version = app.parent
    if app.name.casefold() != "app" or version.parent.name.casefold() != "versions" or not version.name:
        return None
    return version.parent.parent


def redirects(info: os.stat_result) -> bool:
    """Whether an lstat result is a symlink, junction or other link to another place."""
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                and getattr(info, "st_reparse_tag", 0) & _NAME_SURROGATE)


def linked(path: Path) -> bool:
    try:
        return redirects(path.lstat())
    except OSError:
        return False


def output_root(value: Any) -> Path:
    """A DubFlow Output folder, canonical, for the server to look for projects in."""
    if not isinstance(value, str) or not value.strip():
        raise DocuError("Cần đường dẫn thư mục DubFlow Output (root)")
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise DocuError("root phải là đường dẫn đầy đủ tới thư mục DubFlow Output")
    try:
        path = path.resolve(strict=True)
    except OSError:
        raise DocuError("Không tìm thấy thư mục DubFlow Output đó") from None
    if not path.is_dir():
        raise DocuError("root phải là một thư mục")
    return path


def _no_links(run: Path) -> None:
    """Refuse a run holding a symlink or junction: a read or write through it would leave the project."""
    pending = [run]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                if redirects(info):
                    inside = Path(entry.path).relative_to(run)
                    raise DocuError(f"Dự án có liên kết (symlink/junction) trỏ ra nơi khác: {inside}. DubFlow không đọc hay ghi qua liên kết")
                if stat.S_ISDIR(info.st_mode):
                    pending.append(Path(entry.path))


def project(value: Any, roots: list[Path]) -> Path:
    """A documentary run folder ``<root>\\Phim tai lieu - <title>\\run-<12 hex>`` with its request, ``root`` one of ``roots`` (canonical)."""
    if not isinstance(value, str) or not value.strip():
        raise DocuError("Cần đường dẫn thư mục dự án (project)")
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise DocuError("project phải là đường dẫn đầy đủ tới thư mục run-… của dự án")
    try:
        real = path.resolve(strict=True)
    except OSError:
        real = None
    if real is None or not (_RUN.fullmatch(real.name) and real.parent.name.startswith(PREFIX)):
        raise DocuError("Không phải thư mục dự án Phim tài liệu (…\\Phim tai lieu - <tên>\\run-<id>)")
    if real.parent.parent not in roots:
        raise DocuError("Dự án nằm ngoài thư mục DubFlow Output đang dùng. Nếu dự án ở thư mục DubFlow Output khác, "
                        "gọi list_projects với root là thư mục đó trước")
    if linked(path) or linked(path.parent):
        raise DocuError("Đường dẫn dự án đi qua liên kết (symlink/junction); hãy dùng đường dẫn từ list_projects")
    _no_links(real)
    if not spec_path(real).is_file():
        raise DocuError("Không phải thư mục dự án Phim tài liệu (…\\Phim tai lieu - <tên>\\run-<id>)")
    return real


def _publish(path: Path, value: Any) -> None:
    # write_json writes <name>.partial first; drop a leftover one so a hard link planted there cannot take the write elsewhere.
    path.with_name(path.name + ".partial").unlink(missing_ok=True)
    write_json(path, value)


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def list_projects(roots: list[Path]) -> list[dict[str, Any]]:
    """Projects directly under ``roots``; a linked title or run folder is skipped, not followed."""
    found = []
    for base in roots:
        try:
            base = output_root(str(base))
        except DocuError:
            continue
        for folder in sorted(base.glob(f"{PREFIX}*")):
            if linked(folder):
                continue
            for run in folder.glob("run-*"):
                try:
                    run = project(str(run), [base])
                except DocuError:
                    continue
                script = _json(script_path(run)) or {}
                found.append({"project": str(run), "title": script.get("project_title") or (_json(spec_path(run)) or {}).get("title"),
                              "script": script_path(run).is_file(), "narration": (run / "narration.wav").is_file(),
                              "plan": (run / "visual_plan.json").is_file(), "rough_cut": (run / roughcut.VIDEO).is_file(),
                              "modified": int(run.stat().st_mtime)})
    return sorted(found, key=lambda item: -item["modified"])


def default_roots(results: Path | None = None) -> list[Path]:
    """The DubFlow Output folders the tools open without a ``root``: the one in the user's chosen results folder
    (``results``, the active profile's output_folder) first, then the default one in Videos."""
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    chosen = [results / "DubFlow Output"] if results is not None else []
    return chosen + [home / "Videos" / "DubFlow Output"]


def inspect(run: Path) -> dict[str, Any]:
    spec = load_spec(spec_path(run))
    script = _json(script_path(run)) or {"chapters": []}
    timeline = _json(run / "master_audio_timeline.json") or {}
    plan = _json(run / "visual_plan.json") or {}
    times = {scene["scene_id"]: scene for scene in timeline.get("scenes", [])}
    planned = {scene["scene_id"]: scene for scene in plan.get("scenes", [])}
    labels = roughcut.load_labels(run)
    # Where the next render draws each lower third (#1285): its usual window, moved onto cited footage, or held.
    fresh = bool(plan.get("scenes")) and bool(timeline) and plan.get("script_sha256") == script.get("script_sha256")
    thirds = label_rule.place(script, timeline, plan, overlays.opening(plan)) if fresh else {}
    # What in the plan breaks a hard rule of the clean film (ADR-0076), per slice and in all.
    report = risks.assess(plan, run=run, nc=visual.nc_ids(spec)) if plan.get("scenes") else None
    at_risk = {(item["scene_id"], item["index"]): item["reasons"] for item in (report or {}).get("slices", [])}
    chapters = []
    for chapter in script.get("chapters", []):
        scenes = []
        for scene in chapter.get("scenes", []):
            timed, slots = times.get(scene["scene_id"], {}), planned.get(scene["scene_id"], {})
            scenes.append({"scene_id": scene["scene_id"], "narration": scene.get("narration_text"),
                           "start": timed.get("start"), "end": timed.get("slot_end"),
                           "cut_from": slots.get("start"), "cut_to": slots.get("end"),
                           **({"revision": scene_revision(slots)} if slots else {}),
                           "slices": [{**_slice_state(i, piece),
                                       **({"risks": at_risk[(scene["scene_id"], i)]} if (scene["scene_id"], i) in at_risk else {})}
                                      for i, piece in enumerate(slots.get("slices", []))],
                           "plan_warnings": slots.get("warnings", []), "on_screen_graphic": scene.get("on_screen_graphic"),
                           "needs_review": scene.get("needs_review"), "review_notes": scene.get("review_notes", []),
                           "labels": [label for label in labels if label.get("scene_id") == scene["scene_id"]],
                           **({"lower_third": thirds[scene["scene_id"]].to_dict()} if scene["scene_id"] in thirds else {})})
        chapters.append({"chapter_type": chapter.get("chapter_type"), "scenes": scenes})
    render = _json(work_dir(run) / "render" / "status.json") or {}
    planned_ids = {item["id"] for item in plan.get("sources", [])}
    # Every project source (#1229): one added after the plan too, marked in_plan false (its entry is made when a slice
    # is first pointed at it), each with its licence; nc_sources lists those forbidding commercial use and their slices.
    later = [{"source_id": source.id, "in_plan": False, **({"kind": source.kind} if source.kind != "video" else {}),
              **_credit_state(spec, source.id)} for source in spec.sources if source.id not in planned_ids]
    flagged = visual.nc_sources(spec, plan)
    return {"project": str(run), "title": script.get("project_title") or spec.title, "framing": spec.cinematic_framing_preset,
            "narration_seconds": timeline.get("duration"),
            **({"narration_pace": timeline["pace"]} if isinstance(timeline.get("pace"), dict) else {}),
            # #1281: the voice that read the narration beside the project's own profile voice, and what differs.
            **filmvoice.report(run, spec.language),
            "sources": [{"source_id": item["id"], "duration": item["duration"], "framing": item.get("framing"),
                         **({"kind": item["kind"]} if item.get("kind") else {}),
                         **({"picture_size": item["still"]["size"]} if isinstance(item.get("still"), dict) else {}),
                         **_credit_state(spec, item["id"])} for item in plan.get("sources", [])] + later,
            **({"nc_sources": flagged} if flagged else {}),
            **({"risks": {**report["summary"], "slices": report["slices"][:RISK_LIST]}} if report is not None else {}),
            "plan_warnings": plan.get("warnings", []), "plan_flow": plan.get("flow"), "subjects": plan.get("subjects"),
            **({"cold_open": plan["cold_open"]} if isinstance(plan.get("cold_open"), dict) else {}),
            **({"cold_open_skipped": plan["cold_open_skipped"]} if plan.get("cold_open_skipped") else {}),
            **({"lower_thirds": _thirds_state(thirds, plan, visual.load_shot_marks(run))} if fresh else {}),
            "unplaced_graphics": roughcut.unplaced_graphics(plan), "pacing": visual.load_pacing(run),
            "plan_options": planopts.load(run), **_replan_state(run, plan), "chapters": chapters,
            "rough_cut": str(run / roughcut.VIDEO) if (run / roughcut.VIDEO).is_file() else None,
            "render_state": render.get("state"), "capcut": _json(work_dir(run) / "capcut.json")}


# inspect_timeline_state lists at most this many slices at risk (the summary counts them all).
RISK_LIST = 150


def _thirds_state(thirds: dict[str, label_rule.Placement], plan: dict[str, Any],
                  marks: dict[str, list[list[Any]]]) -> dict[str, Any]:
    """The lower thirds in all (#1285): how many, which the render moves or holds, and the slices showing a stretch
    marked off_topic."""
    moved = [item.scene_id for item in thirds.values() if item.status == "moved"]
    held = [item.scene_id for item in thirds.values() if item.status == "held"]
    off = label_rule.off_topic(plan, marks)
    return {"count": len(thirds), "moved": moved, "held": held, **({"off_topic": off[:RISK_LIST]} if off else {}),
            **({"note": label_rule.NOTE_HELD} if held else {})}


def _replan_state(run: Path, plan: dict[str, Any]) -> dict[str, Any]:
    """Why the plan needs plan_visuals again (#1202): a scene graphic changed, or the plan options; nothing when fresh."""
    if not plan.get("scenes"):
        return {}
    reasons = [str(item) for item in plan.get("replan_needed") or [] if isinstance(item, str)]
    if (plan.get("options") or {}) != planopts.changed(planopts.load(run)):
        reasons.append("tùy chọn kế hoạch (set_plan_options) đã đổi")
    return {"replan_needed": reasons} if reasons else {}


def set_plan_options(run: Path, changes: dict[str, Any], *, replan: bool | None,
                     replanner: Callable[[Path], dict[str, Any]]) -> dict[str, Any]:
    """The project's plan options (#1202), then a new plan when it has one (``replan`` false: later)."""
    options = planopts.save(run, changes)
    plan = _json(run / "visual_plan.json")
    planned = isinstance(plan, dict) and isinstance(plan.get("scenes"), list)
    result: dict[str, Any] = {"options": options, "changed": planopts.changed(options)}
    if planned and replan is not False:
        status = replanner(run)
        if status.get("state") != "COMPLETED":
            raise DocuError(f"Lập lại kế hoạch hình ảnh không thành công: {status.get('message')}")
        plan = _json(run / "visual_plan.json") or {}
        result.update({"replanned": True, "plan_warnings": plan.get("warnings", []), **_unplaced(plan),
                       "note": "Kế hoạch đã lập lại; dựng lại bản nháp (render_rough_cut) để thấy thay đổi"})
    else:
        result.update({"replanned": False, "note": "plan_visuals sẽ dùng các tùy chọn này" if not planned else
                       "Lập lại kế hoạch (plan_visuals) để áp dụng"})
    return result


def _slide_key(graphic: Any, narration: str, language: str) -> tuple[Any, ...] | None:
    """What decides whether and where a scene's data slide goes (``infographic.select``, ``placement``): its kind and,
    for a scale, whether it is a weak picture; None when the graphic makes no slide."""
    slide = infographic.classify(graphic, narration, language)
    if slide is None:
        return None
    weak = slide["kind"] == "scale" and (slide["count"] != int(slide["count"]) or slide["count"] < 6)
    return slide["kind"], weak


def _route(graphic: Any) -> dict[str, Any] | None:
    """The route a scene's graphic draws (``routemap.select``, whatever its slot), or None."""
    return routemap.select([{"on_screen_graphic": graphic, "slot": 1e9}]).get(0)


def graphic_in_place(plan: dict[str, Any], scene_id: str, old: Any, new: Any, narration: str, language: str) -> bool:
    """Whether ``plan`` can take a scene's new graphic without plan_visuals (#1270): nothing it places can move. A data
    slide keeps its kind (and a scale its weight), a route stays drawable or not; number cards, lower-thirds and STEP
    banners are drawn from the script at the render. The scene's planned slide or route takes the new words here."""
    if _slide_key(old, narration, language) != _slide_key(new, narration, language):
        return False
    route = _route(new)
    if (_route(old) is None) != (route is None):
        return False
    slide = infographic.classify(new, narration, language)
    for ref, planned in list((plan.get("graphics") or {}).items()):
        if not isinstance(planned, dict) or planned.get("scene_id") != scene_id:
            continue
        if ref.startswith("info_") and slide is not None:
            plan["graphics"][ref] = {**slide, "scene_id": scene_id, "backdrop": planned.get("backdrop")}
        elif ref.startswith("route_") and route is not None:
            keep = {key: planned[key] for key in ("language", "look") if key in planned}
            plan["graphics"][ref] = {**route, "scene_id": scene_id, **keep}
    return True


def set_scene_graphic(run: Path, scene_id: Any, graphic: Any, *, replan: bool | None,
                      replanner: Callable[[Path], dict[str, Any]]) -> dict[str, Any]:
    """Change or remove one scene's on_screen_graphic (#1202), checked like a saved script; the narration stays valid.
    When the change cannot move anything the plan places, its slide or route takes the new words at once and the hand
    cuts stay (#1270); otherwise the plan is marked for plan_visuals (``replan`` true: at once)."""
    saved = _json(script_path(run))
    if not isinstance(saved, dict) or not isinstance(saved.get("chapters"), list):
        raise DocuError("Dự án chưa có kịch bản: save_script trước")
    if graphic is not None and not isinstance(graphic, dict):
        raise DocuError("graphic là một object (định dạng on_screen_graphic của get_script_brief) hoặc null để bỏ")
    draft = json.loads(json.dumps(saved))
    target = next((scene for chapter in draft["chapters"] for scene in chapter.get("scenes", [])
                   if isinstance(scene, dict) and scene.get("scene_id") == scene_id), None)
    if target is None:
        raise DocuError(f"Không có cảnh {scene_id} (inspect_timeline_state liệt kê các cảnh)")
    before = next((scene.get("on_screen_graphic") for chapter in saved["chapters"] for scene in chapter.get("scenes", [])
                   if isinstance(scene, dict) and scene.get("scene_id") == scene_id), None)
    target["on_screen_graphic"] = graphic
    spec = load_spec(spec_path(run))
    checked = docu_script.check(draft, spec, docu_script.load_contexts(run, spec))
    ids = [scene.get("scene_id") for chapter in saved["chapters"] for scene in chapter.get("scenes", [])]
    if checked["script_sha256"] != saved.get("script_sha256") or ids != [scene["scene_id"] for scene in docu_script.scenes(checked)]:
        raise DocuError("Kịch bản đã lưu khác bản DubFlow kiểm tra lại (lời đọc hoặc cảnh sẽ đổi); lưu lại bằng save_script trước")
    _publish(script_path(run), checked)
    scene = next(item for item in docu_script.scenes(checked) if item["scene_id"] == scene_id)
    result: dict[str, Any] = {"scene_id": scene_id, "on_screen_graphic": scene["on_screen_graphic"],
                              "needs_review": scene["needs_review"], "review_notes": scene["review_notes"]}
    plan = _json(run / "visual_plan.json")
    if isinstance(plan, dict) and isinstance(plan.get("scenes"), list):
        if replan:
            status = replanner(run)
            if status.get("state") != "COMPLETED":
                raise DocuError(f"Lập lại kế hoạch hình ảnh không thành công: {status.get('message')}")
            plan = _json(run / "visual_plan.json") or {}
            result.update({"replanned": True, **_unplaced(plan), "note": "Kế hoạch đã lập lại; dựng lại bản nháp (render_rough_cut)"})
        elif graphic_in_place(plan, str(scene_id), before, scene["on_screen_graphic"], scene["narration_text"], spec.language):
            _publish(run / "visual_plan.json", plan)
            # Reasons an earlier change left stay until plan_visuals runs.
            earlier = [item for item in plan.get("replan_needed") or [] if isinstance(item, str)]
            result.update({"replanned": False, "replan_needed": earlier,
                           "note": "Đồ họa mới không đổi chỗ nào trong kế hoạch, không cần lập lại vì nó (cắt tay giữ nguyên); "
                                   "thẻ số, slide hay lộ trình của cảnh đổi chữ ở lần dựng sau"})
        else:
            reasons = [item for item in plan.get("replan_needed") or [] if isinstance(item, str)]
            reason = f"đồ họa cảnh {scene_id} đã đổi"
            plan["replan_needed"] = reasons + ([reason] if reason not in reasons else [])
            _publish(run / "visual_plan.json", plan)
            result.update({"replanned": False, "replan_needed": plan["replan_needed"],
                           "note": "Đồ họa mới đổi chỗ trong kế hoạch (loại slide số liệu hoặc lộ trình): lập lại kế hoạch "
                                   "(plan_visuals) để bản đồ, lộ trình và slide theo; thẻ số, lower-third và STEP đổi ngay ở lần dựng sau"})
    return result


def _slice_state(index: int, piece: dict[str, Any]) -> dict[str, Any]:
    state = {"index": index, "source_id": piece["source_id"], "start": piece["start"], "end": piece["end"], "at": piece["at"],
             "from_cited_footage": piece.get("tier", 0) <= 0, "hand_picked": piece.get("tier") == -1}
    if piece.get("kind"):
        state["graphic"] = piece["kind"]  # a satellite map or data slide drawn over this time, not the footage
    if piece.get("cover"):
        state["cover"] = piece["cover"]
    if piece.get("crop"):
        # Its own window of the source (ADR-0062): x, y, size of the source's 16:9 frame; never covered.
        state["crop"] = clean.crop_json(piece["crop"])
    if piece.get("flags"):
        # What the plan needed for it when fresh, sharp, on-subject footage ran out (ADR-0064).
        state["flags"] = piece["flags"]
    if piece.get("motion"):
        # Its own motion (ADR-0071): a still's Ken Burns move or a hand-set one (set_slice_motion).
        state["motion"] = piece["motion"]
    if piece.get("speed"):
        # Its own pace (#1201): a tutorial step's, or one set by hand.
        state["speed"] = piece["speed"]
    if piece.get("step"):
        state["step"] = True
    return state


def _credit_state(spec: Any, source_id: str) -> dict[str, Any]:
    """Who made a source, for the film's credits; ``credit_missing`` when nobody is recorded (ADR-0062)."""
    source = next((item for item in spec.sources if item.id == source_id), None)
    credit = source.credit if source is not None and isinstance(source.credit, dict) else {}
    creator = str(credit.get("creator") or "").strip()
    state: dict[str, Any] = {"creator": creator or None}
    if not creator:
        state["credit_missing"] = True
    if isinstance(credit.get("licence"), dict):
        state["licence"] = credit["licence"].get("name")
        if archives.noncommercial(credit["licence"]):
            # Forbids commercial use (#1229): never in a film for a monetized channel.
            state["noncommercial"] = True
    return state


def _auto_crop(run: Path, plan: dict[str, Any], source_id: str, start: float, end: float, given: Any) -> list[float] | None:
    """The crop a hand cut shows: the one given, or in the clean framing the text-free one the scan allows."""
    crop = clean.checked_crop(given)
    if crop is None and plan.get("cinematic_framing_preset") == "clean":
        crop = visual.clean_crop(run, plan, source_id, start, end)
    return crop


def scene_revision(scene: dict[str, Any]) -> str:
    """The revision of a planned scene's slices: edit_scene_cuts refuses ``planned`` indices read from another (the
    Fehmarnbelt film, 2026-12-12: a cut list made on an older plan put a duplicate on the fly-in map's place)."""
    text = json.dumps(scene.get("slices", []), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _plan(run: Path) -> dict[str, Any]:
    plan = _json(run / "visual_plan.json")
    if not isinstance(plan, dict) or not isinstance(plan.get("scenes"), list):
        raise DocuError("Dự án chưa có kế hoạch hình ảnh: gọi plan_visuals trước")
    return plan


def _cut_result(run: Path, saved: dict[str, Any], scene_ids: list[str]) -> dict[str, Any]:
    plan = _plan(run)
    scenes = [{"scene_id": scene["scene_id"], "start": scene["start"], "end": scene["end"], "revision": scene_revision(scene),
               "slices": [_slice_state(i, piece) for i, piece in enumerate(scene["slices"])]}
              for scene in plan["scenes"] if scene["scene_id"] in scene_ids]
    return {**saved, "edited": scenes, **_unplaced(plan), "note": "Dựng lại bản nháp (render_rough_cut) để thấy thay đổi. Lập lại kế "
            "hoạch (nhịp, khung hình) vẫn giữ các cảnh này khi thời lượng lời đọc của cảnh không đổi; reset_scene_cuts trả cảnh về kế "
            "hoạch tự động"}


def _unplaced(plan: dict[str, Any]) -> dict[str, Any]:
    """The planned map and data slides no slice draws (#1173), when there are any: not in the film; a data slide's scene
    shows its number card instead."""
    gone = roughcut.unplaced_graphics(plan)
    return {"unplaced_graphics": gone} if gone else {}


def _zoom_said(run: Path, request: list[dict[str, Any]], result: dict[str, Any]) -> dict[str, Any]:
    """Hand cuts whose given crop zooms past the project's max_zoom (#1271) are kept, as asked, but said; the crops
    the clean framing fills in keep to it."""
    cap = visual.zoom_cap(run)
    over = [f"{item['scene_id']}#{index}" for item in request for index, piece in enumerate(item["slices"])
            if piece.get("crop") and visual.zooms_past(piece["crop"][2], cap)]
    if over:
        result["zoom_warning"] = (f"{len(over)} lát cắt có crop phóng quá max_zoom {cap:g}x ({', '.join(over[:8])}): hình có "
                                  "thể mềm; chọn khung lớn hơn nếu tránh được chữ")
    return result


def edit_scene_cuts(run: Path, scenes: Any) -> dict[str, Any]:
    """Cut whole scenes freely, as Chỉnh sửa's cut editor does (#630): any number of cuts, any length, source and start.

    ``scenes`` is ``[{"scene_id", "cuts": [{"source_id", "start", "at" | "length", "cover"} | {"planned": index}]}]``.
    A cut starts at ``at`` (film seconds) or right after the cut before it (the first one with the scene); ``length``
    sets where the next one starts, and the last cut runs to the end of the scene. ``{"planned": i}`` keeps the plan's
    slice ``i`` as it is (its footage, or the map / data slide drawn there). The narration sets each scene's span.
    """
    plan = _plan(run)
    by_id = {scene["scene_id"]: scene for scene in plan["scenes"]}
    if not isinstance(scenes, list) or not scenes:
        raise DocuError("scenes cần ít nhất một cảnh: [{scene_id, cuts: [...]}]")
    request = []
    for item in scenes:
        scene_id = item.get("scene_id") if isinstance(item, dict) else None
        scene = by_id.get(scene_id)
        if scene is None:
            raise DocuError(f"Không có cảnh {scene_id} trong kế hoạch hình ảnh (xem inspect_timeline_state)")
        cuts = item.get("cuts")
        if not isinstance(cuts, list) or not cuts or len(cuts) > visual.MAX_CUTS:
            raise DocuError(f"Cảnh {scene_id} cần 1–{visual.MAX_CUTS} đoạn cắt")
        revision = item.get("revision")
        if revision is not None and revision != scene_revision(scene):
            raise DocuError(f"Cảnh {scene_id} đã đổi từ lần đọc có revision {revision} (giờ là {scene_revision(scene)}): "
                            "đọc lại inspect_timeline_state rồi dựng lại danh sách cắt")
        at, after = float(scene["start"]), None
        pieces = []
        for number, cut in enumerate(cuts):
            if not isinstance(cut, dict):
                raise DocuError(f"Đoạn cắt {number} của cảnh {scene_id} không hợp lệ")
            given = cut.get("at")
            if number and isinstance(given, (int, float)) and not isinstance(given, bool):
                at = float(given)
            elif number and after is None:
                raise DocuError(f"Đoạn cắt {number - 1} của cảnh {scene_id} cần length, hoặc đoạn {number} cần at")
            elif number:
                at = after
            piece: dict[str, Any] = {"at": round(at, 3), "from": None, "cover": cut.get("cover")}
            planned = cut.get("planned")
            if cut.get("graphic") is not None:
                # The scene's map or data slide by its number, wherever the plan put it.
                drawn = [i for i, item in enumerate(scene["slices"]) if item.get("kind")]
                chosen = cut["graphic"]
                if planned is not None or type(chosen) is not int or not 0 <= chosen < len(drawn):
                    raise DocuError(f"graphic: cảnh {scene_id} có {len(drawn)} hình tạo ra (bản đồ, slide số liệu) trong kế hoạch, "
                                    "đánh số từ 0; không dùng cùng planned")
                planned = drawn[chosen]
            if planned is not None:
                if type(planned) is not int or not 0 <= planned < len(scene["slices"]):
                    raise DocuError(f"planned phải từ 0 đến {len(scene['slices']) - 1} (lát cắt của cảnh {scene_id} trong kế hoạch)")
                original = scene["slices"][planned]
                # A planned cut that also names its footage is pinned to it: a plan changed since is refused, not guessed.
                given_start = cut.get("start")
                if (cut.get("source_id") is not None and cut["source_id"] != original["source_id"]) or (
                        isinstance(given_start, (int, float)) and not isinstance(given_start, bool)
                        and abs(float(given_start) - float(original["start"])) > 0.05):
                    raise DocuError(f"Lát cắt {planned} của cảnh {scene_id} giờ là {original['source_id']} từ "
                                    f"{float(original['start']):g} s, không phải {cut.get('source_id') or original['source_id']}"
                                    f"{f' từ {float(given_start):g} s' if isinstance(given_start, (int, float)) else ''}: "
                                    "kế hoạch đã đổi, đọc lại inspect_timeline_state")
                piece.update({"source_id": original["source_id"], "start": original["start"], "from": [scene_id, planned]})
                if "cover" not in cut and original.get("cover"):
                    piece["cover"] = original["cover"]
            else:
                piece.update({"source_id": cut.get("source_id"), "start": cut.get("start")})
            if cut.get("crop") is not None:
                piece["crop"] = clean.checked_crop(cut.get("crop"))
            # Its own motion (ADR-0071) and speed (#1201).
            for key in ("motion", "speed"):
                if cut.get(key) is not None:
                    piece[key] = cut[key]
            pieces.append(piece)
            length = cut.get("length")
            if length is None and cut.get("graphic") is not None:
                length = float(original.get("duration") or float(original["end"]) - float(original["start"]))
            if length is None:
                after = None
            elif isinstance(length, bool) or not isinstance(length, (int, float)) or length < visual.MIN_CUT:
                raise DocuError(f"length phải từ {visual.MIN_CUT} giây")
            else:
                after = at + float(length)
        request.append({"scene_id": scene_id, "slices": pieces})
    _fill_clean_crops(run, plan, request)
    saved = visual.edit_slices(run, {"scenes": request})
    return _zoom_said(run, request, _cut_result(run, saved, [item["scene_id"] for item in request]))


def plan_from_cuts(run: Path, scenes: Any, replan: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    """A visual plan whose every scene is cut by hand (``plan_visuals {scenes}``, ADR-0078): the sources are scanned and
    the maps and slides planned as always, then ``scenes`` (as ``edit_scene_cuts`` takes them) are the cuts, without
    choosing footage first. When they are refused, the plan and the hand cuts there were stay as they were."""
    timeline = _json(run / "master_audio_timeline.json")
    wanted = [scene.get("scene_id") for scene in (timeline or {}).get("scenes") or [] if isinstance(scene, dict)]
    if not wanted:
        raise DocuError("Hãy tạo lời đọc trước khi lập kế hoạch hình ảnh")
    given = [item.get("scene_id") if isinstance(item, dict) else None for item in scenes] if isinstance(scenes, list) else []
    missing, unknown = [name for name in wanted if name not in given], [str(name) for name in given if name not in wanted]
    if missing or unknown or len(given) != len(set(given)):
        raise DocuError("scenes: mỗi cảnh của lời đọc đúng một lần với cuts của nó"
                        + (f"; thiếu {', '.join(missing[:12])}" if missing else "")
                        + (f"; không có {', '.join(unknown[:12])}" if unknown else ""))
    files = (run / "visual_plan.json", work_dir(run) / visual.OVERRIDES)
    before = [path.read_bytes() if path.is_file() else None for path in files]
    try:
        status = replan(run, by_hand=True)
        if status.get("state") != "COMPLETED":
            raise DocuError(str(status.get("message")))
        # Revisions are of the plan these cuts replace.
        found = edit_scene_cuts(run, [{key: value for key, value in item.items() if key != "revision"} for item in scenes])
    except BaseException:
        for path, data in zip(files, before):
            if data is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(data)
        raise
    plan = _plan(run)
    return {"state": "COMPLETED", "slices": sum(len(scene["slices"]) for scene in plan["scenes"]),
            "scenes": [{"scene_id": scene["scene_id"], "start": scene["start"], "end": scene["end"], "slices": len(scene["slices"])}
                       for scene in plan["scenes"]],
            **{key: found[key] for key in ("unplaced_graphics", "zoom_warning") if key in found},
            "warnings": plan.get("warnings") or [], "next": "render_rough_cut"}


def _fill_clean_crops(run: Path, plan: dict[str, Any], request: list[dict[str, Any]]) -> None:
    """In the clean framing, a hand cut without its own crop gets the text-free one its stretch of the source allows."""
    if plan.get("cinematic_framing_preset") != "clean":
        return
    for scene in request:
        pieces = scene["slices"]
        ends = [piece.get("at") for piece in pieces[1:]] + [next((item["end"] for item in plan["scenes"]
                                                                if item["scene_id"] == scene["scene_id"]), None)]
        for piece, end in zip(pieces, ends):
            if piece.get("crop") is not None or piece.get("from") or not isinstance(piece.get("start"), (int, float)):
                continue
            if not isinstance(end, (int, float)) or not isinstance(piece.get("at"), (int, float)):
                continue
            length = (float(end) - float(piece["at"])) * float(piece.get("speed") or 1.0)
            found = visual.clean_crop(run, plan, str(piece.get("source_id")), float(piece["start"]), float(piece["start"]) + length)
            if found is not None:
                piece["crop"] = found


def edit_timeline_cuts(run: Path, cuts: Any, until: Any = None) -> dict[str, Any]:
    """Lay cuts along the film's own time, across scenes, not tied to the plan's slices or scene boundaries.

    ``cuts`` is ``[{"at", "source_id", "start", "cover"}]`` in film seconds, each running until the next one; the last
    runs until ``until`` (default: the end of the film). The span must start where a scene starts and end where one
    ends; every scene inside it is replaced. A cut across a scene boundary is split there and keeps playing on.
    """
    plan = _plan(run)
    scenes = sorted(plan["scenes"], key=lambda scene: float(scene["start"]))
    if not scenes:
        raise DocuError("Kế hoạch hình ảnh chưa có cảnh nào")
    if not isinstance(cuts, list) or not cuts or len(cuts) > visual.MAX_CUTS:
        raise DocuError(f"cuts cần 1–{visual.MAX_CUTS} đoạn cắt")
    times = []
    for number, cut in enumerate(cuts):
        at = cut.get("at") if isinstance(cut, dict) else None
        if isinstance(at, bool) or not isinstance(at, (int, float)) or (times and float(at) <= times[-1]):
            raise DocuError(f"Đoạn cắt {number}: at phải là số giây trong phim, tăng dần")
        times.append(float(at))
    starts = [float(scene["start"]) for scene in scenes]
    ends = [float(scene["end"]) for scene in scenes]
    end = ends[-1] if until is None else until
    if isinstance(end, bool) or not isinstance(end, (int, float)):
        raise DocuError("until phải là số giây trong phim")
    first = min(range(len(starts)), key=lambda i: abs(starts[i] - times[0]))
    last = min(range(len(ends)), key=lambda i: abs(ends[i] - float(end)))
    if abs(starts[first] - times[0]) > 0.05 or abs(ends[last] - float(end)) > 0.05 or last < first or times[-1] >= ends[last]:
        bounds = ", ".join(f"{scene['scene_id']} {float(scene['start']):.2f}–{float(scene['end']):.2f}" for scene in scenes[:40])
        raise DocuError(f"Đoạn cắt phải bắt đầu ở đầu một cảnh và kết thúc ở cuối một cảnh (until). Các cảnh: {bounds}")
    times[0] = starts[first]
    finish = ends[last]
    spans = list(zip(times, times[1:] + [finish]))
    request = []
    for scene in scenes[first:last + 1]:
        begin, close = float(scene["start"]), float(scene["end"])
        pieces: list[dict[str, Any]] = []
        for cut, (left, right) in zip(cuts, spans):
            at, stop = max(left, begin), min(right, close)
            if stop - at <= 1e-6:
                continue
            start = cut.get("start")
            if isinstance(start, bool) or not isinstance(start, (int, float)):
                raise DocuError("Điểm bắt đầu trong video nguồn (start) không hợp lệ")
            speed = visual.checked_speed(cut.get("speed")) or 1.0
            # A cut across a scene boundary plays on: the next scene's part starts where this one's footage got to.
            piece = {"at": at, "stop": stop, "source_id": cut.get("source_id"), "start": float(start) + (at - left) * speed,
                     "from": None, "cover": cut.get("cover")}
            if cut.get("crop") is not None:
                piece["crop"] = clean.checked_crop(cut.get("crop"))
            for key in ("motion", "speed"):
                if cut.get(key) is not None:
                    piece[key] = cut[key]
            pieces.append(piece)
        # A sliver a boundary left (shorter than a cut may be) goes to its neighbour in the scene.
        if len(pieces) > 1 and pieces[0]["stop"] - pieces[0]["at"] < visual.MIN_CUT:
            sliver = pieces.pop(0)
            pieces[0]["start"] = max(0.0, pieces[0]["start"] - (pieces[0]["at"] - sliver["at"]) * float(pieces[0].get("speed") or 1.0))
            pieces[0]["at"] = sliver["at"]
        if len(pieces) > 1 and pieces[-1]["stop"] - pieces[-1]["at"] < visual.MIN_CUT:
            pieces.pop()
        request.append({"scene_id": scene["scene_id"], "slices": [{key: round(value, 3) if isinstance(value, float) else value
                                                                   for key, value in piece.items() if key != "stop"} for piece in pieces]})
    _fill_clean_crops(run, plan, request)
    saved = visual.edit_slices(run, {"scenes": request})
    return _zoom_said(run, request, _cut_result(run, saved, [item["scene_id"] for item in request]))


def reset_scene_cuts(run: Path, scene_ids: Any, replan: Callable[[Path], dict[str, Any]]) -> dict[str, Any]:
    """Give scenes (all: None) back to the automatic plan: their hand cuts and replaced slices are forgotten, then the plan is redone."""
    if scene_ids is not None and (not isinstance(scene_ids, list) or not all(isinstance(item, str) for item in scene_ids)):
        raise DocuError("scene_ids phải là danh sách mã cảnh, hoặc bỏ trống để trả mọi cảnh về kế hoạch tự động")
    _plan(run)
    count = visual.reset_cuts(run, scene_ids)
    status = replan(run)
    if status.get("state") != "COMPLETED":
        raise DocuError(f"Lập lại kế hoạch hình ảnh không thành công: {status.get('message')}")
    return {"reset": count, "note": "Kế hoạch đã lập lại; dựng lại bản nháp (render_rough_cut) để thấy thay đổi"}


def set_source_cover(run: Path, source_id: Any, band: Any, logos: Any) -> dict[str, Any]:
    """One source's caption band and logo boxes, set by hand like Chỉnh sửa's cover editor (#520); they win over the scans."""
    if not isinstance(source_id, str):
        raise DocuError("Cần source_id (src_01…)")
    result = visual.set_cover(run, source_id, band, [] if logos is None else logos)
    return {**result, "note": "Dựng lại bản nháp (render_rough_cut) để thấy vùng che mới; lập lại kế hoạch vẫn giữ nó"}


def replace_clip(run: Path, scene_id: str, slice_index: int, source_id: str, start: float, crop: Any = None,
                 force: bool = False) -> dict[str, Any]:
    """Point one planned slice at other footage, keeping its length (the narration sets it); ``crop`` shows its own
    window of the source (in the clean framing one is found when it is left out).

    The pick keeps to the plan's hard rules (ADR-0076, ``risks``): a pick that breaks one (non-commercial footage, a
    banned stretch, a face or a presenter the scene does not ask for, a full frame or a mark in the clean framing,
    a cut, an A/B/A split, a jump cut, a repeat too close) is refused, the plan left as it was, with its ``problems``
    and up to ``ALTERNATIVES`` clean picks that fit; ``force`` keeps it anyway (reported as ``risks``)."""
    plan_path = run / "visual_plan.json"
    plan = _json(plan_path)
    if not plan:
        raise DocuError("Dự án chưa có kế hoạch hình ảnh")
    scene = next((item for item in plan["scenes"] if item["scene_id"] == scene_id), None)
    if scene is None or not isinstance(slice_index, int) or not 0 <= slice_index < len(scene["slices"]):
        raise DocuError("Không có lát cắt đó trong cảnh")
    source = next((item for item in plan["sources"] if item["id"] == source_id), None)
    # A source added after planning (#1229) gets its plan entry here, built as plan_visuals builds it; nothing else of
    # the plan changes.
    added = visual.ensure_sources(run, plan, [source_id]) if source is None and isinstance(source_id, str) else []
    if added:
        source = plan["sources"][-1]
    if source is None:
        raise DocuError(f"Không có nguồn {source_id}")
    piece = scene["slices"][slice_index]
    length = float(piece["end"]) - float(piece["start"])
    if not isinstance(start, (int, float)) or start < 0 or start + length > float(source["duration"]) + 1e-3:
        raise DocuError(f"Đoạn {start}–{start + length:.3f} s nằm ngoài video {source_id} ({source['duration']} s)")
    chosen = _auto_crop(run, plan, source_id, float(start), float(start) + length, crop)
    spec = load_spec(spec_path(run))
    nc = visual.nc_ids(spec)
    cuts = risks._cuts(run, [item["id"] for item in plan["sources"] if isinstance(item.get("id"), str)])
    before = risks.assess(plan, nc=nc, cuts=cuts)
    problems = _pick_problems(plan, before, scene_id, slice_index, source_id, float(start), length, chosen, nc, cuts)
    if problems and not force:
        return {"scene_id": scene_id, "index": slice_index, "applied": False, "problems": problems,
                "alternatives": _alternatives(run, plan, before, scene_id, slice_index, source_id, float(start), length, nc,
                                              cuts),
                "note": "Không đổi: lựa chọn phạm luật cứng của phim sạch (problems). Chọn một alternatives, hoặc gửi lại "
                        "với force: true nếu chắc chắn muốn giữ"}
    piece.update({"source_id": source_id, "start": round(float(start), 3), "end": round(float(start) + length, 3), "tier": -1})
    # Hand-picked footage is framed as planned, not as a repeat, and replaces a generated picture (map, data slide) too.
    # It keeps the slice's speed (#1201): ``length`` is what it reads of its source.
    for key in ("reused", "variation", "kind", "ref", "crossed", "crop", "motion", "step"):
        piece.pop(key, None)
    if chosen is not None:
        piece["crop"] = chosen
    sizes = {item["id"]: tuple(item["still"]["size"]) for item in plan["sources"] if isinstance(item.get("still"), dict)}
    if sizes:
        # A still put here gets the planner's motion (ADR-0071).
        visual.still_motions(run, plan, sizes)
    visual.refresh_flow(run, plan)
    _publish(plan_path, plan)
    # Remembered, so a new plan (pacing, framing, a fresh scan) keeps the choice.
    work_dir(run).joinpath(visual.OVERRIDES + ".partial").unlink(missing_ok=True)
    visual.save_override(run, plan.get("script_sha256"), scene_id, slice_index, source_id, float(start), chosen)
    result = {"scene_id": scene_id, "slice": piece, "applied": True, **_unplaced(plan),
              **({"sources_added": added} if added else {}), **({"risks": problems} if problems else {}),
              "note": "Dựng lại bản nháp (render_rough_cut) để thấy thay đổi; lập lại kế hoạch vẫn giữ lựa chọn này"}
    cap = visual.zoom_cap(run)
    if chosen is not None and visual.zooms_past(chosen[2], cap):
        # A crop given by hand past the channel's cap (#1271): kept, as asked, but said.
        result["zoom_warning"] = (f"Crop phóng {1 / float(chosen[2]):.2f}x, quá max_zoom {cap:g}x của dự án: hình có thể mềm. "
                                  f"Chọn khung lớn hơn (size ≥ {1 / cap:.3f}) nếu tránh được chữ")
    if chosen is None and plan.get("cinematic_framing_preset") == "clean" and not source.get("kind"):
        # The Pinglu film (2026-12-09): five hand-picked slices showed their source's full frame, watermarks and all.
        result["warning"] = (f"Khung sạch: không khung ≤ {cap:g}x (max_zoom) nào tránh được chữ đã dò ở đoạn này, nên lát cắt hiện toàn khung "
                             "nguồn (còn chữ, logo). Chọn start trong find_clean_windows hoặc truyền crop, rồi kiểm tra bằng "
                             "check_clean_window")
    return result


# replace_timeline_clip offers at most this many clean picks when it refuses one.
ALTERNATIVES = 5
# Seconds between the starts it tries inside one clean window, and how many picks it checks against the flow at most.
ALTERNATIVE_STEP = 0.5
ALTERNATIVE_CHECKS = 120


def _trial(plan: dict[str, Any], scene_id: str, index: int, source_id: str, start: float, length: float,
           crop: list[float] | None) -> dict[str, Any]:
    """A copy of the plan with that slice pointed at [start, start + length] of ``source_id``."""
    trial = copy.deepcopy(plan)
    scene = next(item for item in trial["scenes"] if item["scene_id"] == scene_id)
    piece = scene["slices"][index]
    for key in ("reused", "variation", "kind", "ref", "crossed", "crop", "motion", "step", "flags"):
        piece.pop(key, None)
    piece.update({"source_id": source_id, "start": round(start, 3), "end": round(start + length, 3), "tier": -1})
    if crop is not None:
        piece["crop"] = crop
    return trial


def _pick_problems(plan: dict[str, Any], before: dict[str, Any], scene_id: str, index: int, source_id: str, start: float,
                   length: float, crop: list[float] | None, nc: set[str], cuts: dict[str, list[float]]
                   ) -> list[dict[str, Any]]:
    """The hard rules a pick breaks: the slice's own reasons, and what it breaks for the slices around it."""
    after = risks.assess(_trial(plan, scene_id, index, source_id, start, length, crop), nc=nc, cuts=cuts)
    had = {(item["scene_id"], item["index"]): set(item["reasons"]) for item in before["slices"]}
    found = []
    for item in after["slices"]:
        key = (item["scene_id"], item["index"])
        reasons = item["reasons"] if key == (scene_id, index) else [r for r in item["reasons"] if r not in had.get(key, set())]
        if reasons:
            found.append({"scene_id": key[0], "index": key[1], "reasons": reasons})
    return found


def _alternatives(run: Path, plan: dict[str, Any], before: dict[str, Any], scene_id: str, index: int, source_id: str,
                  start: float, length: float, nc: set[str], cuts: dict[str, list[float]]) -> list[dict[str, Any]]:
    """Up to ``ALTERNATIVES`` picks of that length that break no hard rule and show footage no other slice shows: in
    the source asked for first (its clean windows in the clean framing, its shots otherwise), closest to ``start``,
    then in the other sources of the plan."""
    clean_mode = plan.get("cinematic_framing_preset") == "clean"
    used: dict[str, list[tuple[float, float]]] = {}
    for scene in plan["scenes"]:
        for i, piece in enumerate(scene["slices"]):
            if not piece.get("kind") and (scene["scene_id"], i) != (scene_id, index):
                used.setdefault(str(piece["source_id"]), []).append((float(piece["start"]), float(piece["end"])))
    target = next(item for item in plan["scenes"] if item["scene_id"] == scene_id)
    checks = 0
    entries = [item for item in plan["sources"] if isinstance(item.get("id"), str) and not item.get("kind")]
    order = sorted(entries, key=lambda item: (item["id"] != source_id, item["id"]))
    found: list[dict[str, Any]] = []
    for entry in order:
        key = entry["id"]
        if key in nc:
            continue
        if clean_mode:
            windows = [(float(a), float(b), [float(x), float(y), float(w)])
                       for a, b, _zoom, x, y, w in visual.load_clean_windows(run, key)]
        else:
            windows = [(a, b, None) for a, b in matcher.Source(key, float(entry["duration"]), tuple(cuts.get(key) or ())).windows]
        tries: list[tuple[float, float, list[float] | None]] = []
        for a, b, crop in windows:
            if b - a < length - 1e-6:
                continue
            steps = int((b - a - length) / ALTERNATIVE_STEP) + 1
            tries += [(round(a + k * ALTERNATIVE_STEP, 3), abs(a + k * ALTERNATIVE_STEP - start), crop)
                      for k in range(min(steps, 40))]
        tries.sort(key=lambda item: (item[1] if key == source_id else 0.0, item[0]))
        taken = 0
        for at, _distance, crop in tries:
            if any(at - matcher.REUSE_MARGIN < b and at + length + matcher.REUSE_MARGIN > a for a, b in used.get(key, ())):
                continue
            if any(item["source_id"] == key and at < item["end"] and at + length > item["start"] for item in found):
                continue
            piece = {"source_id": key, "start": at, "end": at + length, **({"crop": crop} if crop is not None else {})}
            if risks.slice_reasons(piece, entry, target, preset=str(plan.get("cinematic_framing_preset") or ""),
                                   cuts=cuts.get(key) or [], nc=False):
                continue
            checks += 1
            if checks > ALTERNATIVE_CHECKS:
                return found
            if _pick_problems(plan, before, scene_id, index, key, at, length, crop, nc, cuts):
                continue
            found.append({"source_id": key, "start": at, "end": round(at + length, 3),
                          **({"crop": clean.crop_json(crop)} if crop is not None else {})})
            taken += 1
            if len(found) >= ALTERNATIVES or taken >= 3:
                break
        if len(found) >= ALTERNATIVES:
            break
    return found


def _checked_label(plan: dict[str, Any], scene_id: Any, text: Any, x: Any, y: Any, width: Any, clip_index: Any) -> dict[str, Any]:
    """A label as it is saved, without its id; refused when its scene, slice, words or place are not valid."""
    scene = next((item for item in plan.get("scenes", []) if item["scene_id"] == scene_id), None)
    if scene is None:
        raise DocuError(f"Không có cảnh {scene_id} trong kế hoạch hình ảnh")
    if clip_index is not None and (type(clip_index) is not int or not 0 <= clip_index < len(scene["slices"])):
        raise DocuError(f"clip_index phải từ 0 đến {len(scene['slices']) - 1} (lát cắt của cảnh)")
    words = " ".join(str(text or "").replace("\r", "").split(" ")).strip()
    if not words or len(words) > MAX_LABEL_TEXT or any(ord(c) < 32 and c != "\n" for c in words):
        raise DocuError(f"Nhãn cần 1–{MAX_LABEL_TEXT} ký tự")
    for name, value, low, high in (("pos_x", x, 0.0, 1.0), ("pos_y", y, 0.0, 1.0), ("width", width, 0.05, 1.0)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise DocuError(f"{name} phải từ {low} đến {high} (tỉ lệ khung hình)")
    label = {"scene_id": scene_id, "text": words, "x": round(float(x), 4), "y": round(float(y), 4), "w": round(float(width), 4)}
    if clip_index is not None:
        # Only while that slice is on screen: the foreign text belongs to one shot, not the whole scene.
        label["clip_index"] = clip_index
    return label


def apply_label(run: Path, scene_id: str, text: str, x: float, y: float, width: float, clip_index: int | None = None) -> dict[str, Any]:
    checked = _checked_label(_json(run / "visual_plan.json") or {}, scene_id, text, x, y, width, clip_index)
    labels = roughcut.load_labels(run)
    if len(labels) >= MAX_LABELS:
        raise DocuError(f"Tối đa {MAX_LABELS} nhãn mỗi dự án")
    number = _last_label_number(run, labels) + 1
    label = {"id": f"l{number:03d}", **checked}
    _publish(work_dir(run) / roughcut.LABELS, {"schema_version": 1, "last_id": number, "labels": labels + [label]})
    return {"label": label, "note": "Dựng lại bản nháp (render_rough_cut) để thấy nhãn"}


def set_labels(run: Path, items: Any) -> dict[str, Any]:
    """The project's whole set of labels at once (ADR-0078): ``items`` ([{scene_id, clip_index?, text_en, pos_x, pos_y,
    width}]) replace every label there is; an empty list removes them all. All of them are checked first: with one
    wrong, none changes and the answer names the wrong ones. A label that was there already keeps its id."""
    if not isinstance(items, list) or len(items) > MAX_LABELS:
        raise DocuError(f"labels: danh sách tối đa {MAX_LABELS} nhãn (danh sách rỗng bỏ hết nhãn)")
    plan = _json(run / "visual_plan.json") or {}
    checked, wrong = [], []
    for number, item in enumerate(items):
        try:
            if not isinstance(item, dict):
                raise DocuError("mỗi nhãn là {scene_id, clip_index, text_en, pos_x, pos_y, width}")
            checked.append(_checked_label(plan, *(item.get(key) for key in ("scene_id", "text_en", "pos_x", "pos_y", "width",
                                                                            "clip_index"))))
        except DocuError as error:
            wrong.append(f"nhãn {number}: {error}")
    if wrong:
        raise DocuError(f"{len(wrong)} nhãn sai nên chưa đổi nhãn nào. " + "; ".join(wrong[:10]))
    before = roughcut.load_labels(run)
    number = _last_label_number(run, before)
    ids = {json.dumps({key: value for key, value in label.items() if key != "id"}, sort_keys=True): label.get("id")
           for label in reversed(before)}
    labels = []
    for label in checked:
        known = ids.pop(json.dumps(label, sort_keys=True), None)
        if known is None:
            number += 1
        labels.append({"id": known or f"l{number:03d}", **label})
    _publish(work_dir(run) / roughcut.LABELS, {"schema_version": 1, "last_id": number, "labels": labels})
    kept = {label["id"] for label in labels} & {label.get("id") for label in before}
    return {"labels": [{key: label[key] for key in ("id", "scene_id", "clip_index", "text") if key in label} for label in labels],
            "added": len(labels) - len(kept), "kept": len(kept), "removed": len(before) - len(kept),
            "note": "Dựng lại bản nháp (render_rough_cut) để thấy nhãn"}


_LABEL_ID = re.compile(r"l(\d{1,9})")


def _last_label_number(run: Path, labels: list[dict[str, Any]]) -> int:
    """The highest label number ever given in this project: a removed label's id is never handed out again.

    Ids used to be the label count plus one, so after a removal the next label took an id still in use and
    ``remove_label`` then dropped both. Files from before the counter have only their labels' ids to go by.
    """
    saved = _json(work_dir(run) / roughcut.LABELS)
    last = saved.get("last_id") if isinstance(saved, dict) else None
    numbers = [int(match.group(1)) for label in labels
               if isinstance(label.get("id"), str) and (match := _LABEL_ID.fullmatch(label["id"]))]
    return max([last if type(last) is int and last >= 0 else 0, *numbers])


def remove_label(run: Path, label_id: str) -> dict[str, Any]:
    labels = roughcut.load_labels(run)
    kept = [label for label in labels if label.get("id") != label_id]
    if len(kept) == len(labels):
        raise DocuError(f"Không có nhãn {label_id}")
    _publish(work_dir(run) / roughcut.LABELS, {"schema_version": 1, "last_id": _last_label_number(run, labels), "labels": kept})
    return {"removed": label_id}


def adjust_pacing(run: Path, install: Install, *, chapter: str | None, max_clip_duration: float | None,
                  ken_burns_intensity: float | None, replan: Callable[[Path], dict[str, Any]]) -> dict[str, Any]:
    pacing = visual.load_pacing(run)
    paces = dict(pacing["max_slice"])
    if max_clip_duration is not None:
        if not isinstance(max_clip_duration, (int, float)) or not visual.MIN_PACE <= max_clip_duration <= visual.MAX_PACE:
            raise DocuError(f"max_clip_duration phải từ {visual.MIN_PACE} đến {visual.MAX_PACE} giây")
        targets = CHAPTERS if chapter in (None, "", "all") else (chapter,)
        if any(target not in CHAPTERS for target in targets):
            raise DocuError(f"chapter phải là all hoặc một trong {', '.join(CHAPTERS)}")
        for target in targets:
            paces[target] = float(max_clip_duration)
    burns = pacing["ken_burns"]
    if ken_burns_intensity is not None:
        if not isinstance(ken_burns_intensity, (int, float)) or not 0 <= ken_burns_intensity <= 0.1:
            raise DocuError("ken_burns_intensity phải từ 0 (tắt) đến 0.1 (phóng 10 %)")
        burns = float(ken_burns_intensity)
    _publish(work_dir(run) / visual.PACING, {"schema_version": 1, "max_slice": paces, "ken_burns": burns})
    status = replan(run)
    if status.get("state") != "COMPLETED":
        raise DocuError(f"Lập lại kế hoạch hình ảnh không thành công: {status.get('message')}")
    plan = _json(run / "visual_plan.json") or {}
    return {"pacing": {"max_slice": paces, "ken_burns": burns}, "slices": sum(len(scene["slices"]) for scene in plan.get("scenes", [])),
            "note": "Kế hoạch đã lập lại; dựng lại bản nháp (render_rough_cut) để thấy thay đổi"}


def frame(run: Path, install: Install, seconds: float, source_id: str | None) -> bytes:
    """One PNG frame, 960 px wide, of the rough cut or of a source."""
    if source_id:
        spec = load_spec(spec_path(run))
        video = next((source.video for source in spec.sources if source.id == source_id), None)
        if video is None:
            raise DocuError(f"Không có nguồn {source_id}")
    else:
        video = run / roughcut.VIDEO
    if not video.is_file():
        raise DocuError("Chưa có video để lấy khung hình (hãy dựng bản nháp hoặc chọn source_id)")
    if not isinstance(seconds, (int, float)) or seconds < 0:
        raise DocuError("time phải là số giây ≥ 0")
    result = subprocess.run([str(install.ffmpeg), "-nostdin", "-v", "error", "-ss", f"{float(seconds):.3f}", "-i", str(video),
                             "-frames:v", "1", "-vf", "scale=960:-2", "-f", "image2pipe", "-c:v", "png", "-"],
                            capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode or not result.stdout.startswith(b"\x89PNG"):
        raise DocuError("Không lấy được khung hình ở thời điểm đó")
    return result.stdout


def source_sheet(run: Path, install: Install, source_id: Any, page: Any = 1) -> tuple[dict[str, Any], bytes]:
    """A contact sheet of one page of a source's shots (#1254): each shot's middle frame captioned with its number,
    source times and tagged size, to tag sizes from (``set_shot_sizes``); (what is on it, the JPEG)."""
    info = visual.shot_sheet(run, source_id, 1 if page is None else page)
    folder = work_dir(run) / "sheets" / "shots"
    stem = f"{source_id}_p{info['page']:03d}"
    items = [sheets.Item(item["frame"], f"#{item['shot']} {item['start']:.1f}–{item['end']:.1f}s "
                                        f"{item['size'] or '?'}") for item in info["items"]]
    made = sheets.build(install.ffmpeg, Path(info.pop("video")), items, folder, stem, cols=visual.SHEET_COLS,
                        rows=visual.SHEET_ROWS, tile=visual.SHEET_TILE)
    if not made:
        raise DocuError("Không tạo được bảng cảnh của nguồn này")
    data = Path(made[0]).read_bytes()
    for path in made:
        Path(path).unlink(missing_ok=True)
    info["sizes"] = list(matcher.SIZES)
    return info, data


def png_base64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")
