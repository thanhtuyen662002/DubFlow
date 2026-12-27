"""The MCP side of the clean framing, the film check, named renders and the upload package (ADR-0062).

* ``find_windows``: a source's clean windows (stretches whose text, logos and black bars a crop of at most 1.3x, 1.5x
  on 4K, keeps out), with a contact sheet of each window drawn on its source frame;
* ``check_window``: what a crop window really shows, read at the source's own resolution;
* ``verify``: every footage slice of the plan read that way, and (``fix``) the slices that read text replaced with
  unused clean footage, never with footage another slice shows (#1215);
* ``check_film``: a rendered film checked frame by frame (``filmqa``), or (``only_changed``, ``slices``, #1216) only
  around the slices that changed since the project's last saved check, whose findings stand everywhere else;
* ``save_render``: keep a render under its own name (``renders/<name>.mp4``), as the next render replaces documentary.mp4;
* ``upload_package``: the YouTube folder of a render; a source without a recorded creator is credited by its title,
  platform and link and reported as a warning, never a refusal. Credits too long for the description go to a pinned
  comment (#1244).
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Callable, Sequence
from urllib.parse import urlsplit

from engine.dubflow.product.job import probe_duration_ms, run_ffmpeg
from . import (archives, automix, clean, cta, filmqa, filmvoice, ingest, look, overlays, owntext, prescan, risks, roughcut, sheets, shots,
               textcheck, variety, visual)
from . import labels as label_rule
from .project import DocuError, captions_name, context_path, load_spec, script_path, spec_path, work_dir, write_json

RENDERS = "renders"
QA = "qa"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,59}")


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _source(run: Path, source_id: Any) -> Any:
    spec = load_spec(spec_path(run))
    source = next((item for item in spec.sources if item.id == source_id), None)
    if source is None:
        raise DocuError(f"Không có nguồn {source_id}; inspect_timeline_state liệt kê các nguồn")
    if not source.video.is_file():
        raise DocuError(f"Không tìm thấy video của {source.id}: {source.video.name}")
    return source


def new_source_windows(run: Path, added: Sequence[str], find: Callable[[str], dict[str, Any]] | None,
                       warm: Callable[[list[prescan.Item]], None] | None = None) -> list[dict[str, Any]]:
    """find_clean_windows on each newly added video source of a project in the clean framing (#1295), so a slice can
    point at it at once: per source its clean seconds, window count and watermarks or tags, or why it has none.
    ``find`` is None when the text detector is missing; ``warm`` scans several of them at once first (ADR-0078)."""
    spec = load_spec(spec_path(run))
    if spec.cinematic_framing_preset != "clean":
        return []
    kinds = {source.id: source.kind for source in spec.sources}
    if warm is not None:
        warm([prescan.Item(source.id, source.video, _duration(run, source.id), text=True, people=False)
              for source in spec.sources if source.id in added and source.kind == "video"])
    found = []
    for source_id in added:
        if kinds.get(source_id) != "video":
            continue
        if find is None:
            found.append({"source_id": source_id, "error": "Thiếu model dò chữ (OCR): chạy find_clean_windows sau khi cài lại"})
            continue
        try:
            result = find(source_id)
        except DocuError as error:
            found.append({"source_id": source_id, "error": str(error)})
            continue
        row = {"source_id": source_id, "seconds": result.get("seconds"), "windows": len(result.get("windows") or []),
               "soft_seconds": result.get("soft_seconds")}
        for key in ("watermarks", "recurring_tags", "warning"):
            if result.get(key):
                row[key] = result[key]
        found.append(row)
    return found


def _duration(run: Path, source_id: str) -> float:
    found = _json(context_path(run, source_id))
    if not isinstance(found, dict) or not found.get("duration"):
        raise DocuError("Dự án chưa có ngữ cảnh nguồn; tạo lại dự án (create_project)")
    return float(found["duration"])


def frame_box(size: Sequence[int] | None, crop: Sequence[float]) -> list[float]:
    """A crop ([x, y, size] of the source's 16:9 base) as [x0, y0, x1, y1] fractions of the whole frame."""
    width, height = size or (16, 9)
    left, top, rw, rh = clean.base_rect(float(width) / float(height))
    x, y, side = (float(v) for v in crop)
    return [round(left + x * rw, 4), round(top + y * rh, 4), round(left + (x + side) * rw, 4), round(top + (y + side) * rh, 4)]


# ------------------------------------------------------------------------------------------------------- clean windows
def find_windows(run: Path, source_id: Any, *, ffmpeg: Path, scanner: Callable[[], Any], identity: dict[str, Any],
                 sheet: bool = False, cancelled: Callable[[], bool] = lambda: False,
                 looker: visual.Looker | None = None, framer: visual.Framer | None = None) -> dict[str, Any]:
    source = _source(run, source_id)
    duration = _duration(run, source.id)
    cuts = shots.detect(source.video, duration, context_path(run, source.id).with_name("shots.json"), ffmpeg=ffmpeg,
                        run=run_ffmpeg, cancelled=cancelled)
    blocked = visual.load_blocks(run).get(source.id, [])
    # The same ingest scan the plan keeps to (ADR-0076): its marks out of every crop, its banned stretches out of windows.
    banned, marks = (visual.source_ingest(run, source.id, source.video, duration, cuts, framer, cancelled)
                     if source.kind == "video" else ([], []))
    windows, size = visual.clean_source(run, source.id, source.video, duration, list(cuts), ffmpeg=ffmpeg, scanner=scanner,
                                        identity=identity, blocked=blocked, cancelled=cancelled, marks=marks, banned=banned)
    # How each window will look in the 1080p film (ADR-0064): soft, upscaled or blocky ones rank last.
    scan = visual.look_source(run, source.id, source.video, duration, looker, cancelled)
    judged = size or (scan or {}).get("analysed")
    rows, crops = [], {}
    for a, b, zoom, x, y, side in windows:
        quality = look.window_quality(scan, a, b, [x, y, side], judged)
        rows.append({"start": round(a, 2), "end": round(b, 2), "seconds": round(b - a, 2), "zoom": round(zoom, 3),
                     "crop": clean.crop_json([x, y, side]), "soft": quality["soft"],
                     "look": {key: quality[key] for key in ("upscale", "edge", "block", "reasons")}})
        crops[id(rows[-1])] = [x, y, side]
    rows.sort(key=lambda row: (row["soft"], row["start"]))
    soft_seconds = round(sum(row["seconds"] for row in rows if row["soft"]), 1)
    result: dict[str, Any] = {"source_id": source.id, "duration": round(duration, 2), "size": size,
                              "zmax": clean.zmax_for(*(size or (None, None)), visual.zoom_cap(run)), "seconds": clean.tiers(windows),
                              "soft_seconds": soft_seconds, "windows": rows, "blocked": blocked}
    if banned:
        result["banned"] = {"seconds": round(sum(b - a for a, b in ingest.union(banned)), 1),
                            "spans": [list(span) for span in banned[:60]]}
    if marks:
        result["marks"] = marks
    samples = [(float(t), list(boxes)) for t, boxes in (visual.load_clean_scan(run, source.id) or {}).get("samples") or []]
    tags = clean.recurring(samples)
    marked = clean.stamps(samples, visual._source_cuts(run, source.id))
    if marked:
        # A watermark anywhere in the frame (#1295): every window keeps its crop away from it, physical_text or not.
        result["watermarks"] = [{"box": box, "shots": shots} for box, shots in marked[:10]]
    if tags:
        # Text that comes and goes at one spot (an uploader's tag, a channel logo, a date stamp, #1215): every window
        # keeps its crop away from it, or is cut around its appearances where no crop can.
        result["recurring_tags"] = [{"box": box, "appearances": len(spans), "first": spans[0][0], "last": spans[-1][1]}
                                    for box, spans in tags[:20]]
    if scan is not None:
        result["look"] = {"baseline": scan.get("baseline"), "analysed": scan.get("analysed")}
    if sheet and windows:
        folder = run / QA / "clean_windows" / source.id
        items = [sheets.Item((row["start"] + row["end"]) / 2, f"{row['start']:.1f}-{row['end']:.1f}s x{row['zoom']:.2f}"
                             + (" SOFT " + ", ".join(row["look"]["reasons"]) if row["soft"] else ""),
                             window=frame_box(size, crops[id(row)]))
                 for row in rows[:48]]
        result["sheets"] = sheets.build(ffmpeg, source.video, items, folder, "windows")
    if not windows:
        result["note"] = visual.no_clean_warning(source.id, visual.zoom_cap(run), clean.zmax_for(*(size or (None, None))))
    elif soft_seconds:
        result["note"] = (f"{soft_seconds:.0f} s cửa sổ sạch của {source.id} sẽ mờ/phóng to/nén khối trên phim 1080p (soft): "
                          "kế hoạch chỉ dùng chúng sau mọi cảnh nét, xếp cuối danh sách")
    return result


def check_window(run: Path, source_id: Any, start: Any, end: Any, crop: Any, *, ffmpeg: Path, readers: textcheck.Readers,
                 probe: Callable[[Path], tuple[int, int]], cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    source = _source(run, source_id)
    if not isinstance(start, (int, float)) or not isinstance(end, (int, float)) or not 0 <= start < end:
        raise DocuError("start và end là giây trong nguồn, start < end")
    if end - start > 120:
        raise DocuError("Mỗi lần kiểm tra tối đa 120 giây nguồn")
    chosen = clean.checked_crop(crop) if crop is not None else None
    scan = visual.load_clean_scan(run, source.id) or {}
    size = scan.get("source") or probe(source.video)
    rows = textcheck.read_window(source.video, size, float(start), float(end), chosen, ffmpeg=ffmpeg, readers=readers,
                                 cancelled=cancelled)
    hits = [[t, readings] for t, readings in rows if readings]
    return {"source_id": source.id, "start": start, "end": end, "crop": clean.crop_json(chosen) if chosen else None,
            "frames": len(rows), "clean": not hits,
            "reads": [{"time": t, "text": " | ".join(r[0] for r in readings)} for t, readings in hits[:30]],
            "text_spans": textcheck.text_spans(rows), "clean_stretches": textcheck.clean_stretches(rows)}


def verify(run: Path, *, ffmpeg: Path, readers: textcheck.Readers, probe: Callable[[Path], tuple[int, int]],
           repair: Callable[[Path, list[dict[str, Any]]], dict[str, Any]], fix: bool = True, rounds: int = 3,
           cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    plan = _json(run / visual.PLAN)
    if not isinstance(plan, dict):
        raise DocuError("Dự án chưa có kế hoạch hình ảnh: gọi plan_visuals trước")
    clean_mode = plan.get("cinematic_framing_preset") == "clean"
    result = textcheck.verify_and_fix(run, ffmpeg=ffmpeg, readers=readers, probe=probe, repair=repair, rounds=rounds,
                                      fix=fix and clean_mode, cancelled=cancelled)
    hand = [item for item in result["dirty"] if item["hand_picked"]]
    kept = {(item["scene_id"], item["index"]) for item in result["kept"]}
    left = [item for item in result["dirty"] if not item["hand_picked"] and (item["scene_id"], item["index"]) not in kept]
    notes = []
    if not clean_mode:
        notes.append("Khung hiện tại không phải clean: chỉ báo, không tự sửa (vùng che vẫn che chữ khi dựng)")
    if hand:
        notes.append(f"{len(hand)} lát cắt chọn tay còn chữ: sửa bằng edit_scene_cuts/replace_timeline_clip (crop hoặc start khác)")
    if kept:
        notes.append(f"{len(kept)} lát cắt còn chữ được giữ nguyên (kept) vì không còn cảnh sạch chưa dùng đủ dài: không lặp "
                     "cảnh. Thêm nguồn sạch (add_sources) rồi chạy lại, hoặc chọn tay bằng replace_timeline_clip")
    if left and clean_mode:
        notes.append("Vẫn còn chữ sau các vòng sửa: tăng rounds hoặc thêm nguồn sạch (add_sources)")
    return {**result, "clean": not result["dirty"], "notes": notes}


# ---------------------------------------------------------------------------------------------------------- the film
def _film(run: Path, render: Any) -> Path:
    if render in (None, ""):
        film = run / roughcut.VIDEO
    else:
        film = run / RENDERS / f"{checked_name(render)}.mp4"
    if not film.is_file():
        raise DocuError(f"Chưa có {film.name}: dựng bản nháp (render_rough_cut) trước")
    return film


def _intended(run: Path, film: Path | None = None) -> list[str]:
    """The film's own words: number cards and lower thirds, labels, the end card's credits, the title, and the words
    of the CTA cards ``film`` drew (#1223)."""
    words: list[str] = []
    script = _json(script_path(run)) or {}
    words.append(str(script.get("project_title") or ""))
    for chapter in script.get("chapters", []):
        for scene in chapter.get("scenes", []):
            graphic = scene.get("on_screen_graphic")
            if isinstance(graphic, dict):
                words += [str(graphic.get(key) or "") for key in ("title", "value", "subtext")]
                if graphic.get("type") == "STEP":
                    # The tutorial's step banner (#1201): "STEP 3" / "SCHRITT 3".
                    words += list(overlays.STEP_WORD.values())
    words += [str(label.get("text") or "") for label in roughcut.load_labels(run)]
    spec = load_spec(spec_path(run))
    words += [roughcut.credit_line(item, language=spec.language) for item in roughcut.credits(spec)] + ["Footage", "Bildmaterial"]
    words += cta.card_words(run, film)
    return [word for word in words if word.strip()]


def _receipt(film: Path) -> dict[str, Any] | None:
    """A kept render's receipt (``renders/<name>.json``)."""
    saved = _json(film.with_suffix(".json")) if film.parent.name == RENDERS else None
    return saved if isinstance(saved, dict) else None


def render_parts(run: Path, film: Path) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """(the plan ``film`` was rendered from, without the CTA inserts: a kept render's own copy, else the project's
    plan; the inserts it placed; its CTA record)."""
    plan = (_receipt(film) or {}).get("plan")
    plan = plan if isinstance(plan, dict) else _json(run / visual.PLAN) or {}
    return plan, cta.placed(run, film), cta.record_of(run, film)


def _render_plan(run: Path, film: Path) -> dict[str, Any]:
    """The plan ``film`` was rendered from, at the film's times: a kept render's own copy, else the project's plan,
    with the CTA inserts the render placed (#1223) as slices of kind ``cta`` and everything after them moved on."""
    plan, inserts, _record = render_parts(run, film)
    return cta.film_plan(plan, inserts) if plan else plan


def _cuts(run: Path, plan: dict[str, Any]) -> dict[str, list[float]]:
    """Each planned source's shot cuts (``shots.json``)."""
    return {source["id"]: visual._source_cuts(run, source["id"]) for source in plan.get("sources", []) if isinstance(source, dict)
            and isinstance(source.get("id"), str)}


def _skip(run: Path, film: Path, duration: float) -> list[list[float]]:
    """Where the film shows a generated picture (map, data slide), and its end card."""
    plan = _render_plan(run, film)
    spans = [[round(a, 3), round(b, 3)] for a, b in roughcut.generated_spans(plan)]
    spec = load_spec(spec_path(run))
    narration = float(plan.get("duration") or 0)
    if spec.burn_end_credits and duration > narration + 1:
        spans.append([round(narration, 3), round(duration, 3)])
    return spans


# A partial check that would read more than this share of the film runs as a full check (#1216).
PARTIAL_MOST = 0.6
FULL_BECAUSE = {
    "none": "chưa có lần kiểm tra nào lưu lại những gì nó đã xem (các lần kiểm tra trước tính năng này không lưu)",
    "film": "tùy chọn dựng (đồ họa, phụ đề), chữ của phim, kịch bản hoặc độ dài phim đã đổi từ lần kiểm tra trước",
    "checks": "lần kiểm tra trước không chạy {checks}",
    "most": "phần lớn phim đã đổi ({share:.0%}){detail}",
    "plan": "bản dựng này không có kế hoạch hình ảnh",
    "recipe": "lần kiểm tra trước dùng cách kiểm tra cũ hơn, hoặc đọc chữ thưa hơn lần này",
}


def _mark(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:16]


def _length(piece: dict[str, Any]) -> float:
    """A slice's length in the film (a generated picture may give only its duration)."""
    try:
        return float(piece.get("duration") or float(piece["end"]) - float(piece["start"]))
    except (KeyError, TypeError, ValueError):
        return 0.0


def label_rule_of(run: Path, film: Path) -> int | None:
    """The rule ``film`` placed its lower thirds by (#1285, ``labels.RULE``): a kept render's receipt says it, and
    documentary.mp4's is the last finished render's status; None for a render made before (every label in its usual
    window)."""
    receipt = _receipt(film)
    if receipt is not None:
        rule = receipt.get("label_rule")
    else:
        status = _json(work_dir(run) / "render" / "status.json")
        rule = status.get("label_rule") if isinstance(status, dict) and status.get("state") == "COMPLETED" else None
    return rule if isinstance(rule, int) and not isinstance(rule, bool) else None


def _render_options(run: Path, film: Path) -> dict[str, Any]:
    """The overlay options ``film`` was drawn with, and the rule it placed its lower thirds by (``label_rule``)."""
    options = (_receipt(film) or {}).get("options")
    options = options if isinstance(options, dict) else overlays.load_options(run)
    return {**options, "label_rule": label_rule_of(run, film)}


def _shifted(entry: dict[str, Any], moved: Sequence[tuple[float, float]]) -> dict[str, Any]:
    """A label entry (``labels.Placement.to_dict``) at the film's times, past the CTA inserts."""
    def at(value: Any) -> Any:
        return round(cta.shift(float(value), moved, frames=True), 3) if isinstance(value, (int, float)) else value
    return {**entry, "start": at(entry.get("start")), "end": at(entry.get("end")),
            "usual": [at(value) for value in entry.get("usual", [])],
            "under": [{**item, "start": at(item["start"]), "end": at(item["end"])} for item in entry.get("under", [])]}


def film_labels(run: Path, film: Path, raw: dict[str, Any], inserts: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """check_film's labels check (#1285): where ``film`` drew each lower third (moved, held, or in its usual window by
    a render made before the rule), the findings (a label over footage of a source its scene does not cite, a label
    held), and the slices showing a stretch marked off_topic; all at the film's times."""
    path = run / "master_audio_timeline.json"
    timeline, script = _json(path), _json(script_path(run))
    marks = visual.load_shot_marks(run)
    off = label_rule.off_topic(cta.film_plan(raw, inserts), marks) if raw else []
    if not raw or not isinstance(timeline, dict) or not isinstance(script, dict) or (
            raw.get("timeline_sha256") and raw["timeline_sha256"] != hashlib.sha256(path.read_bytes()).hexdigest()):
        return {"placements": [], "findings": [], "off_topic": off, "rule": None, "known": False}
    options = _render_options(run, film)
    rule = options.get("label_rule")
    if not options.get("graphics"):
        return {"placements": [], "findings": [], "off_topic": off, "rule": rule, "known": True}
    opening = overlays.opening(raw)
    placed = (label_rule.place(script, timeline, raw, opening) if rule
              else label_rule.drawn_as_before(script, timeline, raw, opening))
    moved = cta.shifts_of(inserts)
    return {"placements": [_shifted(item.to_dict(), moved) for item in placed.values()],
            "findings": [_shifted(item, moved) for item in label_rule.findings(placed)], "off_topic": off, "rule": rule,
            "known": True}


def check_basis(run: Path, film: Path, plan: dict[str, Any], duration: float, intended: Sequence[str]) -> dict[str, Any]:
    """What a check of ``film`` sees, for the next partial check to compare with (#1216): one mark for what lies over
    the whole film (the script, the graphics, the render options that draw on the picture, the film's own words, its
    length) and one per slice (its whole entry in the plan: source, start, end, crop, kind, time…)."""
    options = _render_options(run, film)
    whole = {"script": plan.get("script_sha256"), "graphics": plan.get("graphics"), "narration": plan.get("duration"),
             "film": round(float(duration), 2), "intended": sorted(intended),
             "options": {key: options.get(key) for key in ("graphics", "captions", "caption_size")}}
    pieces = [piece for scene in plan.get("scenes", []) for piece in scene.get("slices", []) if isinstance(piece, dict)]
    # "pictures": the entries that decide what a slice shows (PICTURE), so its tier or a flag does not make it new.
    return {"film": _mark(whole), "slices": sorted(_mark(piece) for piece in pieces),
            "pictures": sorted(_picture_mark(piece) for piece in pieces), "recipe": CHECK_RECIPE}


# How the frames are judged: raise it when a check changes what it finds, so that a check which was not told what to
# compare with (``plan_auto``) does not keep findings of the older one.
CHECK_RECIPE = 1


def _faulty_slices(plan: dict[str, Any], report: dict[str, Any]) -> list[tuple[str, int]]:
    """The slices of ``plan`` where ``report`` found what a render can cause or cure: flashes, bars, blur."""
    spans = [(float(item[0]), float(item[1])) for item in report.get("flashes") or []]
    spans += [(float(item["start"]), float(item["end"])) for item in [*(report.get("bars") or []),
              *((report.get("blur") or {}).get("intervals") or []), *((report.get("blur") or {}).get("slices") or [])]]
    return [(scene["scene_id"], index) for scene in plan.get("scenes", []) if isinstance(scene.get("scene_id"), str)
            for index, piece in enumerate(scene.get("slices", [])) if isinstance(piece, dict)
            and any(a < float(piece.get("at") or 0.0) + _length(piece) and b > float(piece.get("at") or 0.0) for a, b in spans)]


def plan_auto(run: Path, film: Path, plan: dict[str, Any], basis: dict[str, Any],
              partial: Callable[[Sequence[tuple[str, int]]], Any], baseline: Callable[[Path, str], Any]
              ) -> tuple[dict[str, Any] | None, str | None, bool]:
    """What a ``check_film`` told nothing compares with (ADR-0078): the project's last saved check, as ``only_changed``;
    where that cannot be used and it was of another kept render, that render as the ``baseline``. (the partial check or
    None, why the whole film is checked, whether it is a baseline check). A film rendered again since then has its
    slices with flashes, bars or blur read again too: the same plan may show them cured."""
    last = last_check(run)
    if last is None:
        return None, FULL_BECAUSE["none"], False
    path, report = last
    if report["basis"].get("recipe") != CHECK_RECIPE or not float(report["basis"].get("every") or math.inf) <= basis["every"]:
        return None, FULL_BECAUSE["recipe"], False
    found, because = partial([] if report["basis"].get("file") == basis["file"] else _faulty_slices(plan, report))
    if found is not None:
        return found, None, False
    kept = run / RENDERS / f"{path.parent.name}.mp4"
    if kept.is_file() and kept != film:
        found, _why = baseline(run, path.parent.name)
        if found is not None:
            return found, None, True
    return None, because, False


def _picture_mark(piece: dict[str, Any]) -> str:
    """The mark of what a slice shows (``PICTURE``): its tier, duration (end - start) or flags left out (the
    Fehmarnbelt film, 2026-12-12: only_changed re-read most of the film)."""
    return _mark({key: piece.get(key) for key in PICTURE})


def last_check(run: Path) -> tuple[Path, dict[str, Any]] | None:
    """The project's newest saved check that recorded what it saw (any render's)."""
    newest: tuple[str, Path, dict[str, Any]] | None = None
    for path in sorted((run / QA).glob("*/check.json")) if (run / QA).is_dir() else []:
        report = _json(path)
        if not isinstance(report, dict) or not isinstance(report.get("basis"), dict):
            continue
        stamp = str(report.get("checked_at") or "")
        if newest is None or stamp > newest[0]:
            newest = (stamp, path, report)
    return (newest[1], newest[2]) if newest is not None else None


def _slice_refs(value: Any) -> list[tuple[str, int]]:
    if value in (None, ""):
        return []
    if not isinstance(value, list) or len(value) > 400:
        raise DocuError("slices: danh sách tối đa 400 {scene_id, index}")
    refs = []
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get("scene_id"), str) or type(item.get("index")) is not int:
            raise DocuError("slices: mỗi mục là {scene_id, index} (inspect_timeline_state)")
        refs.append((item["scene_id"], item["index"]))
    return refs


def plan_partial(run: Path, plan: dict[str, Any], basis: dict[str, Any], checks: Sequence[str], duration: float,
                 named: Sequence[tuple[str, int]] = (), reads: bool = True) -> tuple[dict[str, Any] | None, str | None]:
    """The partial check ``check_film`` runs (#1216): the slices whose entry in the plan is not one the project's last
    saved check saw, and the ``named`` ones, with that check's report; or (None, why the whole film is checked)."""
    pieces = [(scene.get("scene_id"), index, piece) for scene in plan.get("scenes", [])
              for index, piece in enumerate(scene.get("slices", [])) if isinstance(piece, dict)]
    known = {(scene_id, index) for scene_id, index, _piece in pieces}
    missing = [f"{scene_id}#{index}" for scene_id, index in named if (scene_id, index) not in known]
    if missing:
        raise DocuError(f"Không có lát cắt {', '.join(missing[:5])} trong kế hoạch của bản dựng này (inspect_timeline_state)")
    if not pieces:
        return None, FULL_BECAUSE["plan"]
    last = last_check(run)
    if last is None:
        return None, FULL_BECAUSE["none"]
    path, report = last
    before = report["basis"]
    if before.get("film") != basis["film"]:
        return None, FULL_BECAUSE["film"]
    needed = [name for name in checks if name in filmqa.REPORT_KEYS and (reads or name not in ("text", "read"))]
    absent = [name for name in needed if filmqa.REPORT_KEYS[name] not in report]
    if absent:
        return None, FULL_BECAUSE["checks"].format(checks=", ".join(absent))
    # A check saved before "pictures" was recorded compares whole entries, as it did then.
    marker = _picture_mark if isinstance(before.get("pictures"), list) else _mark
    seen = set(before.get("pictures") if marker is _picture_mark else before.get("slices") or [])
    wanted = set(named)
    changed = []
    for scene_id, index, piece in sorted(pieces, key=lambda item: float(item[2].get("at") or 0.0)):
        if marker(piece) in seen and (scene_id, index) not in wanted:
            continue
        at = float(piece.get("at") or 0.0)
        changed.append({"scene_id": scene_id, "index": index, "at": round(at, 3), "until": round(at + _length(piece), 3),
                        **({"named": True} if (scene_id, index) in wanted else {})})
    spans = [[item["at"], item["until"]] for item in changed if item["until"] > item["at"]]
    answered, _read = filmqa.regions(spans, duration)
    share = sum(b - a for a, b in answered) / duration if duration > 0 else 1.0
    if share > PARTIAL_MOST:
        examples = ", ".join(f"{item['scene_id']}#{item['index']}" for item in changed[:6])
        return None, FULL_BECAUSE["most"].format(share=share, detail=(
            f": {len(changed)}/{len(pieces)} lát cắt khác lần kiểm tra trước, như {examples}; lập lại kế hoạch chọn lại cả "
            "các lát sau lát đầu tiên đổi"))
    return {"spans": spans, "previous": report,
            "report": {"since": str(path), "since_checked_at": report.get("checked_at"), "changed": changed[:400]}}, None


# --------------------------------------------------------------------------------------------------------- baseline
BASELINE_BECAUSE = {
    "receipt": "bản dựng nền {render} không có biên nhận kế hoạch (renders/<tên>.json) hoặc kế hoạch của nó",
    "check": "bản dựng nền {render} chưa được kiểm tra (không có {path})",
    "checks": "lần kiểm tra bản dựng nền không chạy {checks}",
    "stale": "bản dựng nền {render} đã được lưu lại sau lần kiểm tra của nó",
    "seen": "lần kiểm tra bản dựng nền đã xem một kế hoạch khác với biên nhận hiện có của nó",
    "count": "số lát cắt khác bản dựng nền ({mine} so với {theirs})",
    "setup": "khung hình chung khác bản dựng nền ({what})",
}
# A slice shows the same picture in two films when these entries of the plan are the same (with its source's framing,
# its video's name and size, and its frame count): what the render reads, crops and moves. Its time in the narration
# (at) is one of them: the render seeks its source on the film's frame grid from it.
PICTURE = ("kind", "ref", "source_id", "start", "end", "at", "crop", "speed", "motion", "cover", "reused")


def _video_of(spec: Any) -> dict[str, tuple[str, int | None]]:
    """Each source's video (a still's picture): its file name and size (None when the file is gone)."""
    found = {}
    for source in spec.sources:
        path = source.image if source.kind == "still" and source.image is not None else source.video
        try:
            size = path.stat().st_size
        except OSError:
            size = None
        found[source.id] = (path.name.casefold(), size)
    return found


def picture_key(item: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """What a slice's picture is made from (``PICTURE``, its source's framing, a generated slide's graphic)."""
    piece = item["piece"]
    key = {name: piece.get(name) for name in PICTURE}
    key["frames"] = item["frames"]
    key["framing"] = next((source.get("framing") for source in plan.get("sources", []) if isinstance(source, dict)
                           and source.get("id") == piece.get("source_id")), None)
    if piece.get("kind") in roughcut.GENERATED:
        key["graphic"] = (plan.get("graphics") or {}).get(str(piece.get("ref")))
    return key


def _same_video(a: tuple[str, int | None] | None, b: tuple[str, int | None] | None) -> bool:
    if a is None or b is None:
        return a == b
    return a[0] == b[0] and (a[1] is None or b[1] is None or a[1] == b[1])


def _setup(run: Path, spec: Any, plan: dict[str, Any]) -> dict[str, Any]:
    """What every slice's picture shares: the framing preset, the Ken Burns strength and the letterbox."""
    return {"preset": plan.get("cinematic_framing_preset") or spec.cinematic_framing_preset,
            "ken_burns": visual.load_pacing(run)["ken_burns"], "letterbox": owntext.letterbox(plan)}


def _when(value: Any) -> datetime | None:
    try:
        found = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=timezone.utc)


def baseline_ref(run: Path, film: Path, value: Any, resolve: Callable[[Any], Path]) -> tuple[Path, str | None, Path]:
    """(the baseline's project, its render name or None for documentary.mp4, its film) from ``{project?, render?}``."""
    if not isinstance(value, dict) or set(value) - {"project", "render"}:
        raise DocuError("baseline: {project?, render?}: project là thư mục run của dự án đã kiểm tra (mặc định dự án này), "
                        "render là tên bản dựng đã kiểm tra (mặc định documentary.mp4)")
    other = run if value.get("project") in (None, "") else resolve(value["project"])
    name = None if value.get("render") in (None, "") else checked_name(value["render"])
    other_film = other / RENDERS / f"{name}.mp4" if name else other / roughcut.VIDEO
    if other.resolve() == run.resolve() and other_film == film:
        raise DocuError("baseline là chính bản dựng đang kiểm tra: dùng only_changed: true để chỉ đọc lại phần đã đổi")
    return other, name, other_film


def plan_baseline(run: Path, film: Path, *, plan: dict[str, Any], inserts: Sequence[dict[str, Any]],
                  slices: Sequence[dict[str, Any]], own: Sequence[dict[str, Any]], other: Path, name: str | None,
                  checks: Sequence[str], duration: float, named: Sequence[tuple[str, int]] = (),
                  reads: bool = True) -> tuple[dict[str, Any] | None, str | None]:
    """The partial check ``check_film {baseline}`` runs (#1233): ``film`` against an already-checked render ``name`` of
    project ``other`` (see ADR-0075); or (None, why the whole film is checked).

    ``plan``/``inserts``/``slices``/``own``: this render's plan without the CTA inserts, the inserts, its slices
    (``owntext.film_slices``) and its own words (``owntext.items``)."""
    known = {(item["scene_id"], item["index"]) for item in slices}
    missing = [f"{scene_id}#{index}" for scene_id, index in named if (scene_id, index) not in known]
    if missing:
        raise DocuError(f"Không có lát cắt {', '.join(missing[:5])} trong kế hoạch của bản dựng này (inspect_timeline_state)")
    label = name or roughcut.VIDEO
    other_film = other / RENDERS / f"{name}.mp4" if name else other / roughcut.VIDEO
    receipt = _receipt(other_film) if name else None
    if name and (receipt is None or not isinstance(receipt.get("plan"), dict)):
        return None, BASELINE_BECAUSE["receipt"].format(render=label)
    their_plan, their_inserts, their_record = render_parts(other, other_film)
    if not their_plan:
        return None, BASELINE_BECAUSE["receipt"].format(render=label)
    path = other / QA / (name or "documentary") / "check.json"
    report = _json(path)
    if not isinstance(report, dict):
        return None, BASELINE_BECAUSE["check"].format(render=label, path=path)
    needed = [item for item in checks if item in filmqa.REPORT_KEYS and (reads or item not in ("text", "read"))]
    absent = [item for item in needed if filmqa.REPORT_KEYS[item] not in report]
    if absent:
        return None, BASELINE_BECAUSE["checks"].format(checks=", ".join(absent))
    saved, checked = _when((receipt or {}).get("saved_at")), _when(report.get("checked_at"))
    if saved is not None and checked is not None and saved > checked:
        return None, BASELINE_BECAUSE["stale"].format(render=label)
    their_film_plan = cta.film_plan(their_plan, their_inserts)
    seen = (report.get("basis") or {}).get("slices") if isinstance(report.get("basis"), dict) else None
    if isinstance(seen, list) and sorted(seen) != sorted(_mark(piece) for scene in their_film_plan.get("scenes", [])
                                                         for piece in scene.get("slices", []) if isinstance(piece, dict)):
        return None, BASELINE_BECAUSE["seen"]
    theirs = owntext.film_slices(their_plan, their_inserts)
    if not slices or not theirs:
        return None, FULL_BECAUSE["plan"]
    if len(theirs) != len(slices):
        return None, BASELINE_BECAUSE["count"].format(mine=len(slices), theirs=len(theirs))
    spec, their_spec = load_spec(spec_path(run)), load_spec(spec_path(other))
    mine_setup, their_setup = _setup(run, spec, plan), _setup(other, their_spec, their_plan)
    if mine_setup != their_setup:
        return None, BASELINE_BECAUSE["setup"].format(what=", ".join(key for key in mine_setup if mine_setup[key] != their_setup[key]))
    videos, their_videos = _video_of(spec), _video_of(their_spec)
    wanted = set(named)
    changed, segments, points = [], [], []
    previous_by: float | None = None
    for mine, their in zip(slices, theirs):
        piece = mine["piece"]
        same = (picture_key(mine, plan) == picture_key(their, their_plan)
                and _same_video(videos.get(str(piece.get("source_id"))), their_videos.get(str(their["piece"].get("source_id")))))
        generated = piece.get("kind") in roughcut.GENERATED
        if not same or generated or (mine["scene_id"], mine["index"]) in wanted:
            why = "named" if (mine["scene_id"], mine["index"]) in wanted else "slide" if generated else "picture"
            changed.append({"scene_id": mine["scene_id"], "index": mine["index"], "at": round(mine["film_start"], 3),
                            "until": round(mine["film_end"], 3), "why": why})
            previous_by = None
            continue
        by = round(mine["film_start"] - their["film_start"], 6)
        if previous_by is not None and abs(by - previous_by) > 1e-6:
            # The two films join these slices differently (a CTA insert between them in one): read the joint again.
            points.append([mine["film_start"], mine["film_start"]])
        if segments and abs(segments[-1][2] - by) < 1e-6 and abs(segments[-1][1] - their["film_start"]) < 1e-6:
            segments[-1][1] = their["film_end"]
        else:
            segments.append([their["film_start"], their["film_end"], by])
        previous_by = by
    inserted = [[round(start, 3), round(end, 3)] for _kind, start, end in cta.film_spans(inserts)]
    spans = [[item["at"], item["until"]] for item in changed] + inserted + points
    # Words drawn over a picture that is the same, in either film: the text checks read them again.
    their_own = owntext.items(other, their_plan, their_inserts, their_record, _render_options(other, other_film),
                              their_spec.language, theirs)
    words = [[item["start"], item["end"]] for item in own if item["kind"] in owntext.TEXT_KINDS]
    words += [list(part[:2]) for part in filmqa.carried([[item["start"], item["end"]] for item in their_own
                                                         if item["kind"] in owntext.TEXT_KINDS], segments, mark=False)]
    answered, _read = filmqa.regions(filmqa.joined([*spans, *words]), duration)
    share = sum(b - a for a, b in answered) / duration if duration > 0 else 1.0
    if share > PARTIAL_MOST:
        return None, FULL_BECAUSE["most"].format(share=share, detail="")
    mapped = [[round(lo + by, 3), round(hi + by, 3)] for lo, hi, by in segments]
    inherited = [[round(a, 3), round(b, 3)] for lo, hi in mapped for a, b in filmqa._parts(lo, hi, answered, False) if b - a > 1e-3]
    return {"spans": spans, "text_spans": words, "previous": {**filmqa.carried_report(report, segments), "basis": report.get("basis")},
            "report": {"since": str(path), "since_checked_at": report.get("checked_at"),
                       "baseline": {"project": str(other), "render": name}, "changed": changed[:400],
                       "inherited": {"seconds": round(sum(b - a for a, b in inherited), 3), "spans": inherited[:400]}}}, None


def own_text(run: Path, film: Path, *, plan: dict[str, Any], inserts: Sequence[dict[str, Any]], record: dict[str, Any],
             slices: Sequence[dict[str, Any]], duration: float, language: Any = None) -> dict[str, Any]:
    """What ``filmqa.check`` needs to know of the film's own words (#1233): where it drew them, its language and, on a
    German film, what to read and look for (the engine's English words)."""
    spec = load_spec(spec_path(run))
    film_language, source = owntext.film_language(run, language)
    found = owntext.items(run, plan, inserts, record, _render_options(run, film), spec.language, slices)
    own: dict[str, Any] = {"items": found, "language": film_language, "language_from": source}
    if film_language == "de":
        narration = float(cta.film_plan(plan, inserts).get("duration") or 0.0) if plan else 0.0
        own.update(foreign=owntext.english_words,
                   slides=[{"start": item["start"], "end": item["end"], "where": item["where"]} for item in found
                           if item["kind"] in ("map", "slide")],
                   fixed=owntext.fixed_findings(run, record, film_language, cta.film_spans(inserts), duration, narration))
    return own


def _mix_cues(run: Path, film: Path) -> list[float] | None:
    """The film times of the render's sound effects (transition and UI cues of its audio mix report); None without a
    report that lists them."""
    receipt = _receipt(film)
    report = receipt.get("audio_mix") if receipt else None
    for path in () if isinstance(report, dict) else (work_dir(run) / "render" / automix.REPORT, run / "render" / automix.REPORT):
        report = _json(path)
        if isinstance(report, dict):
            break
    if not isinstance(report, dict) or not any(isinstance(report.get(bus), list) for bus in ("transitions", "ui")):
        return None
    return sorted(float(cue["at"]) for bus in ("transitions", "ui") for cue in report.get(bus) or []
                  if isinstance(cue, dict) and isinstance(cue.get("at"), (int, float)) and not isinstance(cue.get("at"), bool))


def film_variety(run: Path, film: Path, *, raw: dict[str, Any], inserts: Sequence[dict[str, Any]], plan: dict[str, Any],
                 own: dict[str, Any], cuts: dict[str, list[float]], ffmpeg: Path) -> dict[str, Any]:
    """check_film's variety check (#1259): ``variety.analyse`` of the film's plan (``plan``, CTA inserts in) with the
    project's shot sizes and marks, the look scans' layouts, the narration as the film plays it and its measured
    pauses (neither when the timeline changed since the plan), what the film drew (``own``) and its mix's sound
    effects."""
    path = run / "master_audio_timeline.json"
    timeline = _json(path)
    if isinstance(timeline, dict) and raw.get("timeline_sha256") and \
            raw["timeline_sha256"] != hashlib.sha256(path.read_bytes()).hexdigest():
        timeline = None
    pauses = None
    if isinstance(timeline, dict) and (run / "narration.wav").is_file():
        try:
            pauses = variety.film_pauses(variety.narration_silences(ffmpeg, run / "narration.wav"),
                                         cta.shifts_of(inserts, audio=True))
        except (OSError, subprocess.SubprocessError):
            pauses = None
    ids = [source["id"] for source in plan.get("sources", []) if isinstance(source, dict) and isinstance(source.get("id"), str)]
    return variety.analyse(plan, sizes=visual.load_shot_sizes(run), marks=visual.load_shot_marks(run),
                           layouts=risks._layouts(run, ids), cuts=cuts,
                           timeline=cta.film_timeline(timeline, inserts) if isinstance(timeline, dict) else None,
                           drawn=own.get("items"), cues=_mix_cues(run, film), language=str(own.get("language") or "en"),
                           pauses=pauses)


def check_film(run: Path, *, render: Any = None, checks: Any = None, every: Any = None, only_changed: Any = None,
               slices: Any = None, baseline: Any = None, language: Any = None, ffmpeg: Path, ffprobe: Path,
               readers: textcheck.Readers | None, cancelled: Callable[[], bool] = lambda: False,
               resolve: Callable[[Any], Path] | None = None) -> dict[str, Any]:
    """Check a render (``filmqa``): the slices changed since the last check (``only_changed`` True, ``slices``, #1216),
    what differs from an already-checked render (``baseline``, #1233), the whole film (``only_changed`` False), or, told
    none of these, only what changed when there is a check to compare with (``plan_auto``). ``language``: the film's
    language when the project's is not it (default: the project's, or German narration). ``resolve``: a baseline
    project's folder from its argument (the MCP server's checked project paths)."""
    film = _film(run, render)
    chosen = tuple(checks) if checks else filmqa.CHECKS
    if any(item not in filmqa.CHECKS for item in chosen):
        raise DocuError(f"checks chỉ gồm {', '.join(filmqa.CHECKS)}")
    if language not in (None, "", "en", "de"):
        raise DocuError("language: en hoặc de (mặc định theo dự án, hoặc de khi lời đọc là tiếng Đức)")
    named = _slice_refs(slices)
    reference = (baseline_ref(run, film, baseline, resolve or (lambda value: Path(str(value))))
                 if baseline not in (None, False) else None)
    duration = probe_duration_ms(ffprobe, film) / 1000
    out = run / QA / (film.stem if film.parent.name == RENDERS else "documentary")
    raw, inserts, record = render_parts(run, film)
    plan = cta.film_plan(raw, inserts) if raw else raw
    slices_in_film = owntext.film_slices(raw, inserts)
    own = own_text(run, film, plan=raw, inserts=inserts, record=record, slices=slices_in_film, duration=duration,
                   language=language or None)
    intended = _intended(run, film)
    step = float(every or filmqa.READ_EVERY)
    stat = film.stat()
    basis = {**check_basis(run, film, plan, duration, intended), "every": step, "file": [stat.st_size, stat.st_mtime_ns]}
    partial, full_because, compared = None, None, reference is not None

    def against(other: Path, name: str | None) -> tuple[dict[str, Any] | None, str | None]:
        return plan_baseline(run, film, plan=raw, inserts=inserts, slices=slices_in_film, own=own["items"], other=other,
                             name=name, checks=chosen, duration=duration, named=named, reads=readers is not None)

    def since(again: Sequence[tuple[str, int]] = ()) -> tuple[dict[str, Any] | None, str | None]:
        return plan_partial(run, plan, basis, chosen, duration, [*named, *again], reads=readers is not None)

    if reference is not None:
        partial, full_because = against(reference[0], reference[1])
    elif only_changed is True or named:
        partial, full_because = since()
    elif only_changed is not False:
        partial, full_because, compared = plan_auto(run, film, plan, basis, since, against)
    if partial is not None:
        # The findings kept are only as close as the check they come from read, and by its recipe.
        before = partial["previous"].get("basis") or {}
        basis.update(every=max(step, float(before["every"])) if before.get("every") else None, recipe=before.get("recipe"))
    cuts = _cuts(run, plan)
    # The variety check (#1259) reads the plan, like continuity: always the whole film's.
    found = (film_variety(run, film, raw=raw, inserts=inserts, plan=plan, own=own, cuts=cuts, ffmpeg=ffmpeg)
             if "variety" in chosen and plan else None)
    result = filmqa.check(film, ffmpeg=ffmpeg, duration=duration, readers=readers, out=out, skip=_skip(run, film, duration),
                          checks=chosen, every=step, intended=intended, cancelled=cancelled,
                          plan=plan or None, cuts=cuts, partial=partial, basis=basis, own=own, variety=found)
    flow = result.get("continuity") or {}
    summary = dict(result["summary"])
    # Footage whose licence forbids commercial use (#1229): the film is not clean while any slice shows it.
    licensed = visual.nc_sources(load_spec(spec_path(run)), plan or {})
    if licensed:
        summary.update(nc_sources=licensed, clean=False)
    # What each CTA insert shows (#1243), judged by the rules every slice is judged by: a face, a presenter or an
    # interview, a banned stretch, a mark, text a check read there. Read from the plan, so always the whole film's.
    pictures = cta.picture_checks(run, raw, inserts) if raw else []
    faulty = [item for item in pictures if item["reasons"]]
    if faulty:
        summary.update(cta_pictures=len(faulty), clean=False)
    # The narration's voice (#1281): the wrong language, or not the project profile's voice, leaves the film unclean.
    voiced = filmvoice.report(run, load_spec(spec_path(run)).language)
    if voiced["voice_findings"]:
        summary.update(voice=len(voiced["voice_findings"]), clean=False)
    # Lower thirds over footage of another source, or held (#1285), and slices showing an off_topic stretch.
    labelled = film_labels(run, film, raw, inserts) if "labels" in chosen else None
    if labelled is not None:
        summary.update(labels=len(labelled["findings"]), off_topic=len(labelled["off_topic"]))
        if labelled["findings"] or labelled["off_topic"]:
            summary["clean"] = False
    flagged = [{"time": item["time"], "reads": [r for r in item["reads"] if r["kind"] in ("overlay", "unsure")],
                **({"inherited": True} if item.get("inherited") else {})}
               for item in result.get("reads", [])]
    flagged = [item for item in flagged if item["reads"]]
    scope: dict[str, Any] = {"mode": "full"}
    if full_because is not None:
        scope["full_because"] = full_because
    if partial is not None and compared:
        done = result["partial"]
        scope = {"mode": "baseline", "baseline": {
            **done["baseline"], "check": done["since"], "checked": done["spans"][:60], "seconds": done["seconds"],
            "picture_seconds": done.get("picture_seconds", done["seconds"]), "of": round(duration, 3),
            "changed_slices": len(done["changed"]), "slices": done["changed"][:60],
            "inherited": {"seconds": done["inherited"]["seconds"], "spans": done["inherited"]["spans"][:60]}}}
    elif partial is not None:
        done = result["partial"]
        scope = {"mode": "partial", "partial": {
            "since": done["since"], "checked": done["spans"][:60], "seconds": done["seconds"], "of": round(duration, 3),
            "changed_slices": len(done["changed"]), "slices": done["changed"][:60]}}
    english = result.get("english_text")
    return {"film": str(film), "summary": summary, "flashes": result.get("flashes", [])[:60],
            "steps": result.get("steps", [])[:60],
            "text_reads": flagged[:60], "bars": result.get("bars", [])[:60],
            "text_intervals": (result.get("text") or {}).get("intervals", [])[:60], "skipped": result["skipped"],
            "blur": (result.get("blur") or {}).get("intervals", [])[:60],
            "soft_slices": (result.get("blur") or {}).get("slices", [])[:60],
            "continuity": {key: flow.get(key, [])[:60] for key in ("splits", "jump_cuts", "short", "repeats")} if flow else {},
            **({"variety": {**{key: found[key][:60] for key in variety.KEYS}, "numbers": found["numbers"]}} if found else {}),
            "language": result.get("language"), **({"english_text": english[:60]} if english is not None else {}),
            **({"cta_pictures": pictures} if pictures else {}),
            **({"labels": {"findings": labelled["findings"][:60], "off_topic": labelled["off_topic"][:60],
                           "drawn": len(labelled["placements"]),
                           "moved": sum(1 for item in labelled["placements"] if item["status"] == "moved"),
                           "rule": labelled["rule"], **({} if labelled["known"] else {"unknown": True})}}
               if labelled is not None else {}),
            "narration_voice": voiced["narration_voice"], "project_voice": voiced["project_voice"],
            **({"voice_findings": voiced["voice_findings"]} if voiced["voice_findings"] else {}),
            "report": str(out / "check.json"), "sheets": result["sheets"], **scope,
            "note": ("baseline: chỉ đọc lại phần khác bản dựng nền (checked: lát có hình khác, bản đồ, slide số liệu, CTA, "
                     "chỗ nối lệch; chữ của phim như thẻ số, lower third chỉ đọc chữ), phần còn lại mang kết quả của lần "
                     "kiểm tra bản nền sang, đã dời theo CTA (inherited). " if partial is not None and compared
                     else "partial: chỉ đọc lại quanh các lát đã đổi (checked), phần còn lại giữ kết quả của lần kiểm tra "
                     "trước (since); báo cáo đã gộp nên lần sau so với bản này; only_changed: false đọc lại cả phim. " if partial is not None else "")
            + ("english_text: chữ tiếng Anh của chính phim (tiêu đề slide số liệu, HUD bản đồ, nút CTA, thẻ kết) trên "
               "phim tiếng Đức: phải sửa rồi dựng lại. " if english else "")
            + ("overlay: chữ in đè (phụ đề, credit, watermark) phải bỏ; unsure: xem ảnh; physical: chữ trên vật thật "
                     "(biển hiệu, tên tàu) thường giữ được. flashes: khung chớp ở chỗ nối, phải sửa; steps: chuỗi cảnh nhảy đều nhịp "
                     "(timelapse, hyperlapse của nguồn), không tính là lỗi, chỉ xem ảnh nếu nguồn không phải timelapse. "
                     "blur: blocky là khối nén 8 px do bản dựng (dựng lại lát đó), soft là khung/lát nhòe hơn chuẩn của "
                     "lát/phim (đổi cảnh). continuity: splits (A/B/A một cú máy), jump_cuts (nhảy trong một cú máy), short "
                     "(lát quá ngắn), repeats (cú máy chiếu lại) — lập lại kế hoạch hoặc thêm nguồn. "
                     "variety: aerial_runs (chuỗi cảnh flycam quá 12 s hoặc quá 3 cú), water_runs (quá 2 cú flycam toàn "
                     "nước), bare_spec (câu nhiều số liệu quá 6 s không có cảnh trung/cận, thẻ số hay slide), look_alike "
                     "(cảnh trông như cảnh đã chiếu trong 60 s), bare_pauses (khoảng lặng quá 0,6 s trên chỗ nối hai "
                     "cảnh flycam trần), insets/fog (đoạn nguồn gắn nhãn inset, fog), aerial_share (flycam quá 50 % "
                     "phim hoặc 60 % một chương); cảnh chưa gắn cỡ (numbers.untagged) không được đoán: gắn bằng "
                     "set_shot_sizes. "
                     "Sửa bằng edit_scene_cuts (crop/start khác) rồi dựng và kiểm tra lại"
                     + (". summary.nc_sources: lát dùng nguồn có giấy phép cấm dùng thương mại (NonCommercial); kênh có "
                        "kiếm tiền thì phải thay hết (plan_visuals {replace}, replace_timeline_clip)" if licensed else "")
                     + (". labels: lower third trên cảnh của nguồn cảnh đó không trích dẫn (over_other: other_sources; "
                        "bản dựng trước 1.2.38 không có rule, nhãn luôn ở khung thường) hoặc bị hoãn (held: không có "
                        "đoạn ≥ 2,5 s của nguồn đúng); off_topic: lát chiếu đoạn nguồn gắn off_topic. Lập lại kế hoạch "
                        "(plan_visuals) rồi dựng lại, thêm nguồn đúng chủ thể, hoặc đặt tay lát của nguồn được gợi ý "
                        "(replace_timeline_clip)" if labelled and (labelled["findings"] or labelled["off_topic"]) else "")
                     + (". voice_findings: lời đọc sai ngôn ngữ phim hoặc không phải giọng của hồ sơ dự án: narrate lại "
                        "(profile nếu cần), rồi set_cta và dựng lại" if voiced["voice_findings"] else "")
                     + (". cta_pictures: hình dưới CTA phạm luật như một lát cắt (reasons: face/presenter là người, phỏng "
                        "vấn; banned, mark, blocked, crossed, nc, no_crop): dựng lại để CTA chọn cảnh khác, hoặc đổi lát "
                        "ngay trước CTA (replace_timeline_clip) để CTA nối tiếp cú máy đó" if faulty else ""))}


# ------------------------------------------------------------------------------------------------------------ renders
def checked_name(value: Any) -> str:
    if not isinstance(value, str) or not _NAME.fullmatch(value.strip()) or ".." in value:
        raise DocuError("Tên bản dựng: 1-60 ký tự chữ, số, khoảng trắng, _ . - (không bắt đầu bằng dấu)")
    return value.strip()


def save_render(run: Path, name: Any, status: dict[str, Any]) -> dict[str, Any]:
    """Keep the render just made as ``renders/<name>.mp4`` (a hard link, a copy where links are not possible) with what
    made it, so the next render, which replaces documentary.mp4, cannot lose it."""
    chosen = checked_name(name)
    folder = run / RENDERS
    folder.mkdir(exist_ok=True)
    target = folder / f"{chosen}.mp4"
    target.unlink(missing_ok=True)
    source = run / roughcut.VIDEO
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)
    report = work_dir(run) / "render" / "audio_mix_report.json"
    if not report.is_file():
        report = run / "render" / "audio_mix_report.json"
    write_json(folder / f"{chosen}.json", {
        "schema_version": 1, "name": chosen, "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "duration": status.get("duration"), "options": overlays.load_options(run), "plan": _json(run / visual.PLAN),
        **({"label_rule": status["label_rule"]} if isinstance(status.get("label_rule"), int) else {}),
        "audio_mix": _json(report), "description": (run / "description.txt").read_text(encoding="utf-8")
        if (run / "description.txt").is_file() else None, "cta": _json(cta.record_path(run))})
    return {"name": chosen, "video": str(target)}


def list_renders(run: Path) -> list[dict[str, Any]]:
    folder = run / RENDERS
    found = []
    for video in sorted(folder.glob("*.mp4")) if folder.is_dir() else []:
        info = _json(video.with_suffix(".json")) or {}
        found.append({"name": video.stem, "video": str(video), "saved_at": info.get("saved_at"), "duration": info.get("duration")})
    return found


# ------------------------------------------------------------------------------------------------------ upload package
FORBIDDEN = re.compile(r"suno|elevenlabs|eleven labs|ai voice|ai-generated|text-to-speech|synthetic voice|kokoro", re.I)
CLOSING = "Figures are converted to US units and checked against the sources."
# A German film's package (#1184): its headings and closing line. When the full credits make the description too long
# for YouTube (#1244), the description lists each creator once under ``footage_compact`` and the pinned comment holds
# the full credits under ``footage_full``.
HEADINGS = {"en": {"chapters": "CHAPTERS", "numbers": "KEY NUMBERS", "footage": "FOOTAGE", "closing": CLOSING,
                   "footage_compact": "FOOTAGE (full credits with titles, licences and links in the pinned comment)",
                   "footage_full": "FOOTAGE CREDITS"},
            "de": {"chapters": "KAPITEL", "numbers": "DIE WICHTIGSTEN ZAHLEN", "footage": "BILDMATERIAL",
                   "closing": "Alle Zahlen sind in metrische Einheiten und Euro umgerechnet und mit den Quellen abgeglichen.",
                   "footage_compact": "BILDMATERIAL (vollständige Angaben mit Titeln, Lizenzen und Links im angepinnten Kommentar)",
                   "footage_full": "BILDMATERIAL"}}
DESCRIPTION_MAX = 5000  # YouTube's description limit
COMMENT_MAX = 10000  # YouTube's comment limit
PINNED_COMMENT = "05_pinned_comment.txt"


def _stamp(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 60}:{s % 60:02d}" if s < 3600 else f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


_PLAN_SOURCE_ID = re.compile(r"src_[0-9]{2}")


def _used_sources(plan: dict[str, Any]) -> list[str]:
    """The sources the film's pictures show, in order: footage slices, CTA inserts (#1223) and the footage behind a
    data slide (#1299, ``visual.shown_source``). A slice names a project source id (src_NN); any other value is a
    damaged plan, refused before it can become part of a path."""
    order: list[str] = []
    graphics = plan.get("graphics")
    for scene in plan.get("scenes", []):
        for piece in sorted(scene.get("slices", []), key=lambda item: float(item.get("at") or 0)):
            source_id = visual.shown_source(piece, graphics)
            if source_id is None or source_id == "":
                continue
            if type(source_id) is not str or not _PLAN_SOURCE_ID.fullmatch(source_id):
                raise DocuError(f"Kế hoạch hình ảnh của bản dựng này hỏng: cảnh {str(scene.get('scene_id'))[:40]} dùng nguồn "
                                f"{repr(source_id)[:60]}, không phải mã nguồn của dự án (src_01…). Dựng lại phim rồi tạo gói lại")
            if source_id not in order:
                order.append(source_id)
    return order


def _platform(link: str) -> str:
    """The site of a link, as set_source_credit names it (bilibili.com -> Bilibili)."""
    host = (urlsplit(link).hostname or "").removeprefix("www.").removeprefix("m.")
    known = {"youtu.be": "YouTube", "youtube.com": "YouTube", "bilibili.com": "Bilibili", "b23.tv": "Bilibili",
             "skypixel.com": "SkyPixel"}
    return known.get(host) or host.split(".")[0].capitalize()


def footage_line(source: Any, language: str = "en") -> str:
    """One FOOTAGE line: the creator (platform) and link, or, when no creator is recorded, the source's own title,
    platform and link. Never a placeholder name such as "Unknown". A licensed source (an archive picture, ADR-0071)
    is credited title, author, licence with its link, and source: the TASL attribution its licence asks for."""
    credit = source.credit if isinstance(source.credit, dict) else {}
    creator = str(credit.get("creator") or "").strip()
    url = str(credit.get("url") or source.origin_url or "").strip()
    site = str(credit.get("platform") or "").strip() or (_platform(url) if url else "")
    licence = archives.licence_line(credit.get("licence"), link=True, language=language)
    if creator and licence:
        title = " ".join(str(source.title or "").split())[:120]
        head = f"\u201c{title}\u201d – {creator}" if title and title.casefold() != creator.casefold() else creator
        return f"• {head} ({site or 'Web'}), {licence}" + (f": {url}" if url else "")
    if creator:
        return f"• {creator} ({site or 'Web'})" + (f": {url}" if url else "")
    title = " ".join(str(source.title or "").split())[:120]
    head = f"{title} ({site})" if title and site else title or site
    return "• " + ": ".join(part for part in (head, url) if part)


def compact_footage(sources: Sequence[Any], language: str = "en") -> list[str]:
    """The description's FOOTAGE when the full credits do not fit (#1244): each credit group once, in film order,
    ``• Creator (Platform[, licence name])``, grouped by creator, platform and licence. A source without a creator is
    named by its title (or its site), as ``footage_line`` names it; one with nothing to name it by is left out."""
    lines: list[str] = []
    seen: set[tuple[str, str, str]] = set()
    for source in sources:
        credit = source.credit if isinstance(source.credit, dict) else {}
        creator = str(credit.get("creator") or "").strip()
        url = str(credit.get("url") or source.origin_url or "").strip()
        site = str(credit.get("platform") or "").strip() or (_platform(url) if url else "")
        licence = archives.licence_line(credit.get("licence"), language=language)
        if creator:
            name, site = creator, site or "Web"
        else:
            title = " ".join(str(source.title or "").split())[:120]
            name, site = (title, site) if title else (site, "")
        key = (name.casefold(), site.casefold(), licence.casefold())
        if not name or key in seen:
            continue
        seen.add(key)
        inside = ", ".join(part for part in (site, licence) if part)
        lines.append(f"• {name} ({inside})" if inside else f"• {name}")
    return lines


def _former_source(run: Path, source_id: str) -> Any:
    """A source the plan shows that the project no longer lists: its title from the source_context.json kept in the
    project (no creator or link is recorded there). Only a file really inside this project's sources folder is read:
    a link (symlink, junction) on the way that leads anywhere else is refused before reading."""
    from types import SimpleNamespace
    path = context_path(run, source_id)
    try:
        real = path.resolve(strict=True)
        inside = work_dir(run).resolve(strict=True) / "sources" / source_id / path.name
    except OSError:  # nothing kept for it
        real = inside = None
    if real is not None and os.path.normcase(real) != os.path.normcase(inside):
        raise DocuError(f"Thư mục nguồn {source_id} trong .dubflow-work/sources là liên kết trỏ ra ngoài dự án nên không đọc. "
                        "Bỏ liên kết đó (hoặc thêm lại nguồn bằng add_sources) rồi tạo gói lại")
    found = _json(real) if real is not None else None
    title = str(found.get("title") or "").strip() if isinstance(found, dict) else ""
    return SimpleNamespace(id=source_id, title=title, credit=None, origin_url=None)


def upload_package(run: Path, args: dict[str, Any]) -> dict[str, Any]:
    """``<project folder>/youtube_upload``: the film, titles, description (chapters, footage credits), tags, captions.
    Always built: a source without a recorded creator is credited by its title, platform and link, and reported in
    ``credit_missing`` (a warning; set_source_credit adds the name for the next package). When the full credits make
    the description longer than YouTube's 5000 characters (#1244), the description lists each creator once and
    ``05_pinned_comment.txt`` holds the full credits, to post and pin under the video (``credits: "compact"``)."""
    film = _film(run, args.get("render"))
    saved = _json(film.with_suffix(".json")) if film.parent.name == RENDERS else None
    plan = (saved or {}).get("plan") if isinstance(saved, dict) and isinstance(saved.get("plan"), dict) else _json(run / visual.PLAN)
    if not isinstance(plan, dict):
        raise DocuError("Dự án chưa có kế hoạch hình ảnh")
    # The film's CTA inserts (#1223): its chapters and captions come after them.
    inserts = cta.placed(run, film)
    plan = cta.film_plan(plan, inserts)
    spec = load_spec(spec_path(run))
    by_id: dict[str, Any] = {source.id: source for source in spec.sources}
    used = _used_sources(plan)
    # The render may be older than a change of the project's sources: the film still shows such a source, so it is
    # credited by the title the project kept and reported, never dropped.
    gone = [source_id for source_id in used if source_id not in by_id]
    for source_id in gone:
        by_id[source_id] = _former_source(run, source_id)
    missing = [source_id for source_id in used if source_id not in gone
               and not str((by_id[source_id].credit or {}).get("creator") or "").strip()]
    titles = [str(item).strip() for item in args.get("titles") or [] if str(item).strip()]
    if not 1 <= len(titles) <= 2:
        raise DocuError("titles: 1 hoặc 2 tiêu đề (A/B)")
    problems = [f"tiêu đề dài {len(title)} ký tự (YouTube tối đa 100, nên ≤ 65): {title}" for title in titles if len(title) > 65]
    if any(len(title) > 100 for title in titles):
        raise DocuError("Tiêu đề YouTube tối đa 100 ký tự")
    timeline = cta.film_timeline(_json(run / visual.TIMELINE) or {}, inserts)
    starts = {scene["scene_id"]: float(scene["start"]) for scene in timeline.get("scenes", []) if "start" in scene
              and not scene.get("cta")}
    chapters = args.get("chapters")
    lines = []
    if chapters:
        for index, item in enumerate(chapters):
            scene_id, label = str(item.get("scene_id") or ""), str(item.get("label") or "").strip()
            if scene_id not in starts or not label:
                raise DocuError(f"chapters[{index}]: scene_id phải có trong lời đọc và label không rỗng")
            lines.append((0.0 if not lines else starts[scene_id], label))
    else:
        named = roughcut.chapter_titles(spec.language)
        for index, chapter in enumerate(item for item in timeline.get("chapters", []) if item.get("chapter_type") in named):
            lines.append((0.0 if index == 0 else float(chapter["start"]), named[chapter["chapter_type"]]))
    for (a, _), (b, label) in zip(lines, lines[1:]):
        if b - a < 10:
            problems.append(f"chương {label} chỉ cách chương trước {b - a:.1f} s (YouTube cần ≥ 10 s)")
    footage = [line for line in (footage_line(by_id[source_id], spec.language) for source_id in used) if line != "• "]
    if gone:
        problems.append(f"Phim có cảnh từ {', '.join(gone)} nhưng dự án không còn nguồn đó: FOOTAGE ghi tên video đã lưu "
                        "(không có tác giả hay link). Thêm lại nguồn (add_sources) hoặc dựng lại phim rồi tạo gói lại")
    if missing:
        problems.append(f"Chưa ghi tác giả của {', '.join(missing)}: phần FOOTAGE ghi tên video, nền tảng và link của nguồn đó. "
                        "Muốn ghi tên kênh thì gọi set_source_credit rồi tạo gói lại (không bắt buộc)")
    # Footage under a licence that forbids commercial use (#1229): never on a monetized channel.
    licensed = visual.nc_sources(spec, plan)
    for item in licensed:
        problems.append(f"{item['source_id']} có giấy phép cấm dùng thương mại ({item['licence']}) mà phim dùng ở "
                        f"{len(item['slices'])} lát ({', '.join(item['slices'][:12])}{'…' if len(item['slices']) > 12 else ''}): "
                        "kênh có kiếm tiền thì thay các lát đó (plan_visuals {replace}, replace_timeline_clip), dựng và "
                        "kiểm tra lại rồi tạo gói lại")
    parts = [str(item).strip() for item in args.get("intro") or [] if str(item).strip()]
    heading = HEADINGS["de" if spec.language == "de" else "en"]
    parts.append(f"{heading['chapters']}\n" + "\n".join(f"{_stamp(at)} {label}" for at, label in lines))
    numbers = [str(item).strip() for item in args.get("key_numbers") or [] if str(item).strip()]
    if numbers:
        parts.append(f"{heading['numbers']}\n" + "\n".join(f"• {item}" for item in numbers))
    if str(args.get("question") or "").strip():
        parts.append(str(args["question"]).strip())
    ending = [heading["closing"]]
    if str(args.get("hashtags") or "").strip():
        ending.append(str(args["hashtags"]).strip())

    def described(title: str, credits: list[str]) -> str:
        return "\n\n".join([*parts, f"{title}\n" + "\n".join(credits), *ending]) + "\n"

    description = described(heading["footage"], footage)
    if FORBIDDEN.search(description) or any(FORBIDDEN.search(title) for title in titles):
        raise DocuError("Mô tả/tiêu đề nhắc tới công cụ tạo giọng hay nhạc (Suno, ElevenLabs, Kokoro, AI voice…): bỏ đi rồi tạo lại")
    # Full credits too long for YouTube's description (#1244): the description lists each creator once and the full
    # credits (title, author, licence with its link, source link) go to a comment to post and pin.
    comment = None
    if len(description) > DESCRIPTION_MAX:
        full = len(description)
        description = described(heading["footage_compact"], compact_footage([by_id[source_id] for source_id in used], spec.language))
        if len(description) > DESCRIPTION_MAX:
            raise DocuError(f"Mô tả dài {len(description)} ký tự (YouTube tối đa {DESCRIPTION_MAX}) dù phần FOOTAGE đã rút gọn "
                            f"(đủ thì {full}): bớt intro, key_numbers hoặc question rồi tạo lại")
        comment = f"{heading['footage_full']}\n" + "\n".join(footage) + "\n"
        if len(comment) > COMMENT_MAX:
            problems.append(f"Bình luận ghim {PINNED_COMMENT} dài {len(comment)} ký tự (YouTube tối đa {COMMENT_MAX}): đăng "
                            "phần vượt quá thành bình luận trả lời ngay dưới bình luận ghim")
    tags = ", ".join(str(item).strip() for item in args.get("tags") or [] if str(item).strip())
    if len(tags) > 500:
        raise DocuError(f"Tags dài {len(tags)} ký tự (YouTube tối đa 500)")
    out = run.parent / "youtube_upload"
    out.mkdir(exist_ok=True)
    (out / "01_title.txt").write_text("\n\n".join(f"TITLE {'AB'[i]}\n{title}" for i, title in enumerate(titles)) + "\n", encoding="utf-8")
    (out / "02_description.txt").write_text(description, encoding="utf-8")
    # The full credits to post and pin; a pinned comment left by an earlier, longer package is taken away.
    if comment is None:
        (out / PINNED_COMMENT).unlink(missing_ok=True)
    else:
        (out / PINNED_COMMENT).write_text(comment, encoding="utf-8")
    (out / "03_tags.txt").write_text(tags + "\n", encoding="utf-8")
    # The film's own captions: 04_captions_de.srt for a German film (#1184). A captions file of the other language
    # left from an earlier package is taken away, so the folder holds one track.
    name = captions_name(spec.language)
    captions = run / name
    for stale in out.glob("04_captions_*.srt"):
        if stale.name != f"04_{name}":
            stale.unlink(missing_ok=True)
    if captions.is_file() and inserts:
        (out / f"04_{name}").write_text(cta.captions_for(run, spec.language, inserts) or "", encoding="utf-8", newline="\n")
    elif captions.is_file():
        shutil.copy2(captions, out / f"04_{name}")
    video = out / "00_video.mp4"
    video.unlink(missing_ok=True)
    try:
        os.link(film, video)
    except OSError:
        shutil.copy2(film, video)
    write_json(out / "credits.json", {"schema_version": 1, "film": str(film),
                                      "sources": [{"source_id": source_id, "title": by_id[source_id].title or None,
                                                   "credit": by_id[source_id].credit, "origin_url": by_id[source_id].origin_url,
                                                   **({"in_project": False} if source_id in gone else {})}
                                                  for source_id in used]})
    result = {"folder": str(out), "video": str(video), "sources_used": used, "description_chars": len(description),
              "credits": "full" if comment is None else "compact", "tags_chars": len(tags), "problems": problems}
    if comment is not None:
        result.update(pinned_comment=str(out / PINNED_COMMENT), pinned_comment_chars=len(comment))
    if missing:
        result["credit_missing"] = missing
    if gone:
        result["sources_not_in_project"] = gone
    if licensed:
        result["nc_sources"] = licensed
    return result
