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
  platform and link and reported as a warning, never a refusal.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from typing import Any, Callable, Sequence
from urllib.parse import urlsplit

from engine.dubflow.product.job import probe_duration_ms, run_ffmpeg
from . import archives, clean, cta, filmqa, ingest, look, overlays, roughcut, sheets, shots, textcheck, visual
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
                              "zmax": clean.zmax_for(*(size or (None, None))), "seconds": clean.tiers(windows),
                              "soft_seconds": soft_seconds, "windows": rows, "blocked": blocked}
    if banned:
        result["banned"] = {"seconds": round(sum(b - a for a, b in ingest.union(banned)), 1),
                            "spans": [list(span) for span in banned[:60]]}
    if marks:
        result["marks"] = marks
    tags = clean.recurring([(float(t), list(boxes)) for t, boxes in (visual.load_clean_scan(run, source.id) or {}).get("samples") or []])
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
        result["note"] = visual.no_clean_warning(source.id)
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


def _render_plan(run: Path, film: Path) -> dict[str, Any]:
    """The plan ``film`` was rendered from, at the film's times: a kept render's own copy, else the project's plan,
    with the CTA inserts the render placed (#1223) as slices of kind ``cta`` and everything after them moved on."""
    saved = _json(film.with_suffix(".json")) if film.parent.name == RENDERS else None
    plan = (saved or {}).get("plan") if isinstance(saved, dict) else None
    plan = plan if isinstance(plan, dict) else _json(run / visual.PLAN) or {}
    return cta.film_plan(plan, cta.placed(run, film)) if plan else plan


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
    "most": "phần lớn phim đã đổi ({share:.0%})",
    "plan": "bản dựng này không có kế hoạch hình ảnh",
}


def _mark(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:16]


def _length(piece: dict[str, Any]) -> float:
    """A slice's length in the film (a generated picture may give only its duration)."""
    try:
        return float(piece.get("duration") or float(piece["end"]) - float(piece["start"]))
    except (KeyError, TypeError, ValueError):
        return 0.0


def _render_options(run: Path, film: Path) -> dict[str, Any]:
    saved = _json(film.with_suffix(".json")) if film.parent.name == RENDERS else None
    options = saved.get("options") if isinstance(saved, dict) else None
    return options if isinstance(options, dict) else overlays.load_options(run)


def check_basis(run: Path, film: Path, plan: dict[str, Any], duration: float, intended: Sequence[str]) -> dict[str, Any]:
    """What a check of ``film`` sees, for the next partial check to compare with (#1216): one mark for what lies over
    the whole film (the script, the graphics, the render options that draw on the picture, the film's own words, its
    length) and one per slice (its whole entry in the plan: source, start, end, crop, kind, time…)."""
    options = _render_options(run, film)
    whole = {"script": plan.get("script_sha256"), "graphics": plan.get("graphics"), "narration": plan.get("duration"),
             "film": round(float(duration), 2), "intended": sorted(intended),
             "options": {key: options.get(key) for key in ("graphics", "captions", "caption_size")}}
    marks = sorted(_mark(piece) for scene in plan.get("scenes", []) for piece in scene.get("slices", []) if isinstance(piece, dict))
    return {"film": _mark(whole), "slices": marks}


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
    seen = set(before.get("slices") or [])
    wanted = set(named)
    changed = []
    for scene_id, index, piece in sorted(pieces, key=lambda item: float(item[2].get("at") or 0.0)):
        if _mark(piece) in seen and (scene_id, index) not in wanted:
            continue
        at = float(piece.get("at") or 0.0)
        changed.append({"scene_id": scene_id, "index": index, "at": round(at, 3), "until": round(at + _length(piece), 3),
                        **({"named": True} if (scene_id, index) in wanted else {})})
    spans = [[item["at"], item["until"]] for item in changed if item["until"] > item["at"]]
    answered, _read = filmqa.regions(spans, duration)
    share = sum(b - a for a, b in answered) / duration if duration > 0 else 1.0
    if share > PARTIAL_MOST:
        return None, FULL_BECAUSE["most"].format(share=share)
    return {"spans": spans, "previous": report,
            "report": {"since": str(path), "since_checked_at": report.get("checked_at"), "changed": changed[:400]}}, None


def check_film(run: Path, *, render: Any = None, checks: Any = None, every: Any = None, only_changed: Any = False,
               slices: Any = None, ffmpeg: Path, ffprobe: Path, readers: textcheck.Readers | None,
               cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    film = _film(run, render)
    chosen = tuple(checks) if checks else filmqa.CHECKS
    if any(item not in filmqa.CHECKS for item in chosen):
        raise DocuError(f"checks chỉ gồm {', '.join(filmqa.CHECKS)}")
    named = _slice_refs(slices)
    duration = probe_duration_ms(ffprobe, film) / 1000
    out = run / QA / (film.stem if film.parent.name == RENDERS else "documentary")
    plan = _render_plan(run, film)
    intended = _intended(run, film)
    basis = check_basis(run, film, plan, duration, intended)
    partial, full_because = None, None
    if only_changed is True or named:
        partial, full_because = plan_partial(run, plan, basis, chosen, duration, named, reads=readers is not None)
    result = filmqa.check(film, ffmpeg=ffmpeg, duration=duration, readers=readers, out=out, skip=_skip(run, film, duration),
                          checks=chosen, every=float(every or filmqa.READ_EVERY), intended=intended, cancelled=cancelled,
                          plan=plan or None, cuts=_cuts(run, plan), partial=partial, basis=basis)
    flow = result.get("continuity") or {}
    summary = dict(result["summary"])
    # Footage whose licence forbids commercial use (#1229): the film is not clean while any slice shows it.
    licensed = visual.nc_sources(load_spec(spec_path(run)), plan or {})
    if licensed:
        summary.update(nc_sources=licensed, clean=False)
    flagged = [{"time": item["time"], "reads": [r for r in item["reads"] if r["kind"] in ("overlay", "unsure")]}
               for item in result.get("reads", [])]
    flagged = [item for item in flagged if item["reads"]]
    scope: dict[str, Any] = {"mode": "full"}
    if full_because is not None:
        scope["full_because"] = full_because
    if partial is not None:
        done = result["partial"]
        scope = {"mode": "partial", "partial": {
            "since": done["since"], "checked": done["spans"][:60], "seconds": done["seconds"], "of": round(duration, 3),
            "changed_slices": len(done["changed"]), "slices": done["changed"][:60]}}
    return {"film": str(film), "summary": summary, "flashes": result.get("flashes", [])[:60],
            "steps": result.get("steps", [])[:60],
            "text_reads": flagged[:60], "bars": result.get("bars", [])[:60],
            "text_intervals": (result.get("text") or {}).get("intervals", [])[:60], "skipped": result["skipped"],
            "blur": (result.get("blur") or {}).get("intervals", [])[:60],
            "soft_slices": (result.get("blur") or {}).get("slices", [])[:60],
            "continuity": {key: flow.get(key, [])[:60] for key in ("splits", "jump_cuts", "short", "repeats")} if flow else {},
            "report": str(out / "check.json"), "sheets": result["sheets"], **scope,
            "note": ("partial: chỉ đọc lại quanh các lát đã đổi (checked), phần còn lại giữ kết quả của lần kiểm tra "
                     "trước (since); báo cáo đã gộp nên lần only_changed sau so với bản này. " if partial is not None else "")
            + ("overlay: chữ in đè (phụ đề, credit, watermark) phải bỏ; unsure: xem ảnh; physical: chữ trên vật thật "
                     "(biển hiệu, tên tàu) thường giữ được. flashes: khung chớp ở chỗ nối, phải sửa; steps: chuỗi cảnh nhảy đều nhịp "
                     "(timelapse, hyperlapse của nguồn), không tính là lỗi, chỉ xem ảnh nếu nguồn không phải timelapse. "
                     "blur: blocky là khối nén 8 px do bản dựng (dựng lại lát đó), soft là khung/lát nhòe hơn chuẩn của "
                     "lát/phim (đổi cảnh). continuity: splits (A/B/A một cú máy), jump_cuts (nhảy trong một cú máy), short "
                     "(lát quá ngắn), repeats (cú máy chiếu lại) — lập lại kế hoạch hoặc thêm nguồn. "
                     "Sửa bằng edit_scene_cuts (crop/start khác) rồi dựng và kiểm tra lại"
                     + (". summary.nc_sources: lát dùng nguồn có giấy phép cấm dùng thương mại (NonCommercial); kênh có "
                        "kiếm tiền thì phải thay hết (plan_visuals {replace}, replace_timeline_clip)" if licensed else ""))}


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
# A German film's package (#1184): its headings and closing line.
HEADINGS = {"en": {"chapters": "CHAPTERS", "numbers": "KEY NUMBERS", "footage": "FOOTAGE", "closing": CLOSING},
            "de": {"chapters": "KAPITEL", "numbers": "DIE WICHTIGSTEN ZAHLEN", "footage": "BILDMATERIAL",
                   "closing": "Alle Zahlen sind in metrische Einheiten und Euro umgerechnet und mit den Quellen abgeglichen."}}


def _stamp(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 60}:{s % 60:02d}" if s < 3600 else f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


_PLAN_SOURCE_ID = re.compile(r"src_[0-9]{2}")


def _used_sources(plan: dict[str, Any]) -> list[str]:
    """The sources the film's footage slices show, in order. A slice names a project source id (src_NN); any other
    value is a damaged plan, refused before it can become part of a path."""
    order: list[str] = []
    for scene in plan.get("scenes", []):
        for piece in sorted(scene.get("slices", []), key=lambda item: float(item.get("at") or 0)):
            source_id = piece.get("source_id")
            # A CTA insert (#1223) shows footage of a source too.
            if source_id is None or source_id == "" or piece.get("kind") not in (None, "cta"):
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
    ``credit_missing`` (a warning; set_source_credit adds the name for the next package)."""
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
    parts += [f"{heading['footage']}\n" + "\n".join(footage), heading["closing"]]
    if str(args.get("hashtags") or "").strip():
        parts.append(str(args["hashtags"]).strip())
    description = "\n\n".join(parts) + "\n"
    if FORBIDDEN.search(description) or any(FORBIDDEN.search(title) for title in titles):
        raise DocuError("Mô tả/tiêu đề nhắc tới công cụ tạo giọng hay nhạc (Suno, ElevenLabs, Kokoro, AI voice…): bỏ đi rồi tạo lại")
    if len(description) > 5000:
        raise DocuError(f"Mô tả dài {len(description)} ký tự (YouTube tối đa 5000)")
    tags = ", ".join(str(item).strip() for item in args.get("tags") or [] if str(item).strip())
    if len(tags) > 500:
        raise DocuError(f"Tags dài {len(tags)} ký tự (YouTube tối đa 500)")
    out = run.parent / "youtube_upload"
    out.mkdir(exist_ok=True)
    (out / "01_title.txt").write_text("\n\n".join(f"TITLE {'AB'[i]}\n{title}" for i, title in enumerate(titles)) + "\n", encoding="utf-8")
    (out / "02_description.txt").write_text(description, encoding="utf-8")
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
              "tags_chars": len(tags), "problems": problems}
    if missing:
        result["credit_missing"] = missing
    if gone:
        result["sources_not_in_project"] = gone
    if licensed:
        result["nc_sources"] = licensed
    return result
