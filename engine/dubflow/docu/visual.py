"""The visual plan: shots, safe framing and B-roll slices per scene (ADR-0049, phase 2b).

Reads the project, the source contexts, the saved script and the narration
timeline; writes ``visual_plan.json``, which phase 2b-2 renders.
"""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import traceback
from typing import Any, Callable, Iterable

from engine.dubflow.product.job import Cancelled, ProductError, run_ffmpeg
from . import (archives, clean, continuity, faces, infographic, ingest, keywords, labels, look, mapgen, matcher, motion,
               planopts, routemap, safezone, prescan, shots, stills, subject)
from .project import FRAMING_PRESETS, DocuError, Spec, context_path, load_spec, script_path, spec_path, work_dir, write_json
from .script import load_contexts, load_draft
from .narration import _Status
from .spec import spans as spec_spans

OCR_PROFILE = "models/manifests/production-ocr-det-v1.json"
TIMELINE = "master_audio_timeline.json"
PLAN = "visual_plan.json"

ScannerFactory = Callable[[], Any]
# (video, duration, cache file, cancelled) -> the source's look scan (``look.scan``); None skips the sharpness check.
Looker = Callable[[Path, float, Path, Callable[[], bool]], dict[str, Any]]
LOOK_SCAN = "look_scan.json"
# (video, duration, cache file, cancelled) -> the source's face scan (``faces.scan``); None leaves only hand marks.
Facer = Callable[[Path, float, Path, Callable[[], bool]], dict[str, Any]]
FACE_SCAN = "face_scan.json"
# (video, duration, cache file, cancelled) -> the source's frame scan (``ingest.scan``, ADR-0076); None uses only one
# an earlier plan or scan_sources left cached.
Framer = Callable[[Path, float, Path, Callable[[], bool]], dict[str, Any]]
FRAME_SCAN = ingest.FRAME_SCAN
SUBJECTS = "subjects.json"
# Shot sizes tagged by hand or by an agent (#1254, ``set_shot_sizes``).
SHOT_SIZES = "shot_sizes.json"
# The most tagged stretches kept per source.
MAX_SIZED = 2000


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def caption_warning(source_id: str, preset: str) -> str:
    """A caption band framing cannot clear: it is blurred and darkened in place; the letterbox would shrink it."""
    covered = f"Phụ đề gốc của {source_id} cao hơn mức phóng 114% che được; phần còn lại được làm mờ và phủ dải tối"
    return covered if preset == "letterbox_235" else f"{covered}. Chọn khung Viền đen điện ảnh 2,35:1 để vùng che nhỏ hơn"


def logo_first_warning(source_id: str) -> str:
    """Framing that crops a big logo away and covers the caption band instead (Tier-3)."""
    return (f"Logo của {source_id} quá to để làm mờ: khung hình đẩy logo ra ngoài, phụ đề gốc ở đáy được phủ dải tối "
            "sát viền đen")


def portrait_warning(source_id: str) -> str:
    return (f"{source_id} là video dọc: khung 16:9 chỉ giữ được một dải giữa hình, nên lát cắt chỉ lấy từ nguồn này "
            "khi không còn cảnh khác. Nên thay bằng video ngang")


def heavy_warning(source_id: str) -> str:
    return (f"{source_id} có logo/watermark lớn không cắt ra khỏi khung được: chỉ dùng khi các nguồn sạch đã hết cảnh")


def unusable_warning(source_id: str) -> str:
    return (f"{source_id} bị bỏ qua: logo/watermark lớn và chữ đồ họa chiếm hơn 60% thời lượng "
            "(chỉ dùng nếu không còn nguồn nào khác)")


def slice_json(piece: matcher.Slice) -> dict[str, Any]:
    value = {"source_id": piece.source_id, "start": piece.start, "end": piece.end, "at": piece.at,
             "duration": round(piece.duration, 3), "tier": piece.tier}
    if piece.kind != matcher.FOOTAGE:
        value.update({"kind": piece.kind, "ref": piece.ref})
    if piece.crossed:
        value["crossed"] = True
    if piece.reused:
        value.update({"reused": True, "variation": "alt_crop"})
    if piece.flags:
        value["flags"] = list(piece.flags)
    return value


PACING = "pacing.json"
MIN_PACE, MAX_PACE = 2.0, 8.0
# Slices pointed at other footage by hand (MCP replace_timeline_clip); a new plan keeps them.
OVERRIDES = "overrides.json"


def load_overrides(run_dir: Path) -> dict[str, Any]:
    """Hand edits kept across plans: replaced slices, hand-cut scenes and (ADR-0071) slice motions set by MCP."""
    try:
        value = json.loads((work_dir(run_dir) / OVERRIDES).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"schema_version": 1, "script_sha256": None, "slices": {}, "scenes": {}, "motions": {}}
    parts = {key: value.get(key) if isinstance(value, dict) and isinstance(value.get(key), dict) else {}
             for key in ("slices", "scenes", "motions")}
    return {"schema_version": 1, "script_sha256": value.get("script_sha256") if isinstance(value, dict) else None, **parts}


def save_override(run_dir: Path, script_sha256: str | None, scene_id: str, index: int, source_id: str, start: float,
                  crop: list[float] | None = None) -> None:
    saved = load_overrides(run_dir)
    if saved["script_sha256"] != script_sha256:
        saved = {"schema_version": 1, "script_sha256": script_sha256, "slices": {}, "scenes": {}, "motions": {}}
    cut = saved["scenes"].get(scene_id)
    if isinstance(cut, dict) and isinstance(cut.get("slices"), list) and 0 <= index < len(cut["slices"]):
        # The scene was cut by hand (#630): the new footage goes into that cut, at its length.
        piece = cut["slices"][index]
        length = float(piece["end"]) - float(piece["start"])
        piece.update({"source_id": source_id, "start": round(float(start), 3), "end": round(float(start) + length, 3), "tier": -1})
        for key in ("reused", "variation", "kind", "ref", "crossed", "crop", "motion", "step"):
            piece.pop(key, None)
        if crop is not None:
            piece["crop"] = crop
    else:
        chosen: dict[str, Any] = {"source_id": source_id, "start": round(float(start), 3)}
        if crop is not None:
            chosen["crop"] = crop
        saved["slices"].setdefault(scene_id, {})[str(index)] = chosen
    write_json(work_dir(run_dir) / OVERRIDES, saved)


def apply_overrides(run_dir: Path, plan: dict[str, Any]) -> list[str]:
    """Put hand-picked footage back into a new plan; the slice keeps the new plan's length. Returns warnings."""
    saved = load_overrides(run_dir)
    count = sum(len(items) for items in saved["slices"].values() if isinstance(items, dict))
    count += sum(len(cut.get("slices") or []) for cut in saved["scenes"].values() if isinstance(cut, dict))
    if not count:
        return []
    if saved["script_sha256"] != plan.get("script_sha256"):
        (work_dir(run_dir) / OVERRIDES).unlink(missing_ok=True)
        return [f"Kịch bản đã đổi nên {count} lát cắt đã thay tay không còn áp dụng"]
    durations = {source["id"]: float(source["duration"]) for source in plan["sources"]}
    scenes = {scene["scene_id"]: scene for scene in plan["scenes"]}
    dropped = 0
    for scene_id, items in saved["slices"].items():
        for index, chosen in (items.items() if isinstance(items, dict) else ()):
            scene = scenes.get(scene_id)
            position = int(index) if str(index).isdigit() else -1
            source_id = chosen.get("source_id") if isinstance(chosen, dict) else None
            if scene is None or not 0 <= position < len(scene["slices"]) or source_id not in durations:
                dropped += 1
                continue
            piece = scene["slices"][position]
            # Hand-picked footage plays at its own pace for the slice's film length (a tutorial step's speed goes).
            length = float(piece.get("duration") or float(piece["end"]) - float(piece["start"])) if piece.get("speed") else                 float(piece["end"]) - float(piece["start"])
            start = min(max(0.0, float(chosen.get("start") or 0.0)), durations[source_id] - length)
            if start < 0:
                dropped += 1
                continue
            piece.update({"source_id": source_id, "start": round(start, 3), "end": round(start + length, 3), "tier": -1})
            # Footage picked by hand is the user's call: framed as planned, not as a repeat; it replaces a generated
            # picture (map, data slide) too.
            for key in ("reused", "variation", "kind", "ref", "crossed", "crop", "motion", "speed", "step"):
                piece.pop(key, None)
            crop = chosen.get("crop")
            if isinstance(crop, list) and len(crop) == 3:
                piece["crop"] = crop
            elif plan.get("cinematic_framing_preset") == "clean":
                found = clean_crop(run_dir, plan, source_id, piece["start"], piece["end"])
                if found is not None:
                    piece["crop"] = found
    graphics = plan.get("graphics") if isinstance(plan.get("graphics"), dict) else {}
    for scene_id, cut in saved["scenes"].items():
        # A scene cut by hand in Chỉnh sửa (#630) comes back whole while its narration timing is unchanged.
        scene = scenes.get(scene_id)
        pieces = cut.get("slices") if isinstance(cut, dict) else None
        if (scene is None or not isinstance(pieces, list) or not pieces
                or abs(float(cut.get("start", -1)) - float(scene["start"])) > 1e-3 or abs(float(cut.get("end", -1)) - float(scene["end"])) > 1e-3):
            dropped += len(pieces) if isinstance(pieces, list) else 1
            continue
        # A map, route or data slide kept in the hand cut comes back as the picture drawn there, as when it was cut (a
        # satellite map has no source: the Fehmarnbelt film, 2026-12-12, lost its hand cuts of sc_002 and sc_004 on a
        # new plan), while the new plan still draws it.
        drawn = {("saved", index): piece for index, piece in enumerate(pieces) if isinstance(piece, dict)
                 and piece.get("kind") in GENERATED_KINDS and str(piece.get("ref")) in graphics}
        try:
            items = [{**piece, "from": ["saved", index] if ("saved", index) in drawn else None}
                     for index, piece in enumerate(pieces)]
            kept = _edited_scene(scene, items, drawn, durations)
        except (DocuError, AttributeError, TypeError, ValueError):
            dropped += len(pieces)
            continue
        for piece, before in zip(kept, pieces):
            piece["tier"] = before.get("tier", -1)
            piece.update({key: before[key] for key in PLANNED_KEYS if key in before})
            if piece.get("kind") and str(piece.get("ref")) not in graphics:
                for key in PLANNED_KEYS:
                    piece.pop(key, None)
        scene["slices"] = kept
    return [f"{dropped} lát cắt đã thay tay không còn chỗ trong kế hoạch mới"] if dropped else []


def join_stills(plan: dict[str, Any], stills_of: dict[str, tuple[int, int]]) -> None:
    """Back-to-back slices of one still in a scene become one slice (ADR-0071): one picture, one unbroken move."""
    durations = {source["id"]: float(source["duration"]) for source in plan["sources"]}
    for scene in plan["scenes"]:
        joined: list[dict[str, Any]] = []
        for piece in scene["slices"]:
            last = joined[-1] if joined else None
            if (last is not None and not piece.get("kind") and not last.get("kind") and piece["source_id"] in stills_of
                    and last["source_id"] == piece["source_id"]):
                duration = round(float(last["duration"]) + float(piece["duration"]), 3)
                last["duration"] = duration
                # Inside the still clip, which is as long as a still is ever shown.
                last["start"] = round(max(0.0, min(float(last["start"]), durations[piece["source_id"]] - duration)), 3)
                last["end"] = round(float(last["start"]) + duration, 3)
                for key in ("flags",):
                    if piece.get(key):
                        last[key] = sorted(set(last.get(key, [])) | set(piece[key]))
                continue
            joined.append(piece)
        scene["slices"] = joined


# Tutorials (#1201): a scene citing a screen recording plays the cited range in order, at 0.5-3x to fit its narration
# (the plan option ``screen_speed``, #1202).
STEP_SPEED = planopts.SCREEN_SPEED
# Any footage slice's own speed, set over MCP.
SPEED_RANGE = planopts.SPEED_LIMITS
# A screen source is shown whole: no caption band, logo or crop, and its own fitted frame in the render.
SCREEN_FRAMING = {"band": None, "zoom": 1.0, "shift": 0.0, "letterbox": 0.0, "clear": True, "shift_x": 0.0, "frame_size": None,
                  "portrait": False, "logos": [], "text_spans": [], "heavy_watermark": False, "usable": True, "fit": True}


def checked_speed(value: Any) -> float | None:
    """A slice's speed (``SPEED_RANGE``); None or 1 for its own pace."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not SPEED_RANGE[0] <= value <= SPEED_RANGE[1]:
        raise DocuError(f"speed phải từ {SPEED_RANGE[0]:g} đến {SPEED_RANGE[1]:g} (1 = tốc độ gốc)")
    return None if abs(float(value) - 1.0) < 1e-6 else round(float(value), 4)


def step_order(plan: dict[str, Any], script: dict[str, Any], screens: set[str],
               speeds: tuple[float, float] = STEP_SPEED) -> list[str]:
    """Each scene that cites a screen source shows the cited ranges in order, as one piece (#1201).

    The ranges play back to back, sped up or slowed down together to the scene's length within ``speeds``
    (``STEP_SPEED``, or the project's ``screen_speed``). A longer range is cut from its start (its end is not reached),
    a shorter one holds its last frame. The matcher's shot rules do not apply. A scene with a map or data slide keeps
    its plan. Returns warnings."""
    if not screens:
        return []
    slowest, fastest = float(speeds[0]), float(speeds[1])
    durations = {source["id"]: float(source["duration"]) for source in plan["sources"]}
    cited = {scene.get("scene_id"): scene.get("matched_source_refs") or [] for chapter in script.get("chapters", [])
             for scene in chapter.get("scenes", [])}
    warnings: list[str] = []
    for scene in plan["scenes"]:
        refs = []
        for ref in cited.get(scene["scene_id"], []):
            if not isinstance(ref, dict) or ref.get("source_id") not in screens:
                continue
            start = max(0.0, float(ref["start"]))
            end = min(float(ref["end"]), durations.get(ref["source_id"], 0.0))
            if end - start > 0.05:
                refs.append((ref["source_id"], start, end))
        if not refs:
            continue
        if any(piece.get("kind") for piece in scene["slices"]):
            warnings.append(f"{scene['scene_id']}: cảnh có bản đồ/biểu đồ nên không chiếu bước quay màn hình theo thứ tự")
            continue
        begin, finish = float(scene["start"]), float(scene["end"])
        length = finish - begin
        if length <= 0:
            continue
        total = sum(end - start for _, start, end in refs)
        speed = min(fastest, max(slowest, total / length))
        pieces: list[dict[str, Any]] = []
        at = begin
        for number, (source_id, start, end) in enumerate(refs):
            film = (end - start) / speed
            last = number == len(refs) - 1 or at + film >= finish - MIN_CUT
            if last:
                film = finish - at
            shown = min(end, start + film * speed)
            pieces.append({"source_id": source_id, "start": round(start, 3), "end": round(shown, 3), "at": round(at, 3),
                           "duration": round(film, 3), "tier": 0, "speed": round(speed, 4), "step": True})
            at += film
            if last:
                break
        scene["slices"] = pieces
        if total / length > fastest:
            warnings.append(f"{scene['scene_id']}: đoạn quay màn hình dài {total:.1f} s, lời đọc {length:.1f} s: chiếu nhanh "
                            f"{fastest:g} lần và cắt bớt phần cuối; viết lời dài hơn hoặc trích đoạn ngắn hơn")
    return warnings


def still_motions(run_dir: Path, plan: dict[str, Any], stills_of: dict[str, tuple[int, int]]) -> None:
    """Every still slice without a motion gets the planner's (``motion.auto``, or the project's ``still_motion`` and
    ``still_amount``, #1202), in film order (ADR-0071)."""
    options = planopts.load(run_dir)
    count = 0
    for scene in plan["scenes"]:
        for piece in scene["slices"]:
            size = stills_of.get(piece.get("source_id")) if not piece.get("kind") else None
            if size is None:
                continue
            if not piece.get("motion"):
                piece["motion"] = planopts.still_motion(options, size[0], size[1], count)
            count += 1


UNSET: Any = object()


def _paced(piece: dict[str, Any], speed: float | None, duration: float) -> None:
    """``piece`` at ``speed`` (None: its own pace): it reads speed x its length of its source from its start, moved
    earlier when that would run past the source's end."""
    length = float(piece.get("duration") or float(piece["end"]) - float(piece["start"]))
    reads = length * (speed or 1.0)
    if reads > duration + 1e-3:
        raise DocuError(f"Video {piece['source_id']} chỉ dài {duration:.1f} s: lát cắt {length:.1f} s ở tốc độ {speed:g} cần {reads:.1f} s")
    start = round(max(0.0, min(float(piece["start"]), duration - reads)), 3)
    piece.update({"start": start, "end": round(start + reads, 3), "duration": round(length, 3)})
    piece.pop("step", None)
    piece.pop("speed", None)
    if speed is not None:
        piece["speed"] = speed


def set_motion(run_dir: Path, scene_id: Any, index: Any, chosen: Any = UNSET, speed: Any = UNSET) -> dict[str, Any]:
    """One slice's motion and/or speed set by hand (MCP ``set_slice_motion``): kept in ``overrides.json``, so a new plan
    keeps them while the slice shows the same source. Motion ``None`` gives it back to the planner; speed ``None`` or 1
    plays the source at its own pace (#1201)."""
    if chosen is UNSET and speed is UNSET:
        raise DocuError("Cần motion hoặc speed")
    plan_path = run_dir / PLAN
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise DocuError("Dự án chưa có kế hoạch hình ảnh: gọi plan_visuals trước") from error
    scene = next((item for item in plan["scenes"] if item["scene_id"] == scene_id), None)
    if scene is None or type(index) is not int or not 0 <= index < len(scene["slices"]):
        raise DocuError("Không có lát cắt đó trong cảnh (scene_id, clip_index từ inspect_timeline_state)")
    piece = scene["slices"][index]
    if piece.get("kind"):
        raise DocuError("Lát cắt này là bản đồ/đồ họa, không có chuyển động khung hình")
    still = piece["source_id"] in {item["id"] for item in plan["sources"] if item.get("kind") == "still"}
    try:
        checked = motion.checked(chosen) if chosen is not UNSET else UNSET
    except motion.MotionError as error:
        raise DocuError(str(error)) from error
    pace = checked_speed(speed) if speed is not UNSET else UNSET
    if pace is not UNSET and pace is not None and still:
        raise DocuError("Ảnh tĩnh không có tốc độ: chuyển động của ảnh có start và length riêng")
    durations = {item["id"]: float(item["duration"]) for item in plan["sources"]}
    saved = load_overrides(run_dir)
    if saved["script_sha256"] != plan.get("script_sha256"):
        saved = {"schema_version": 1, "script_sha256": plan.get("script_sha256"), "slices": {}, "scenes": {}, "motions": {}}
    cut = saved["scenes"].get(scene_id)
    if pace is not UNSET:
        _paced(piece, pace, durations.get(piece["source_id"], 0.0))
    if isinstance(cut, dict) and isinstance(cut.get("slices"), list) and 0 <= index < len(cut["slices"]):
        # A scene cut by hand keeps its motions and speeds in its cut.
        target = cut["slices"][index]
        if checked is not UNSET:
            target.pop("motion", None)
            if checked is not None:
                target["motion"] = checked
        if pace is not UNSET:
            target.update({key: piece[key] for key in ("start", "end", "duration")})
            target.pop("speed", None)
            target.pop("step", None)
            if pace is not None:
                target["speed"] = pace
    else:
        entry = dict(saved["motions"].get(scene_id, {}).get(str(index)) or {})
        if entry.get("source_id") != piece["source_id"]:
            entry = {}
        if checked is not UNSET:
            entry.pop("motion", None)
            if checked is not None:
                entry["motion"] = checked
        if pace is not UNSET:
            entry.pop("speed", None)
            if pace is not None:
                entry["speed"] = pace
        if "motion" in entry or "speed" in entry:
            saved["motions"].setdefault(scene_id, {})[str(index)] = {**entry, "source_id": piece["source_id"]}
        else:
            saved["motions"].get(scene_id, {}).pop(str(index), None)
    if checked is not UNSET:
        piece.pop("motion", None)
        if checked is not None:
            piece["motion"] = checked
        else:
            sizes = {item["id"]: tuple(item["still"]["size"]) for item in plan["sources"] if isinstance(item.get("still"), dict)}
            still_motions(run_dir, plan, sizes)
    write_json(plan_path, plan)
    write_json(work_dir(run_dir) / OVERRIDES, saved)
    return {"scene_id": scene_id, "clip_index": index, "source_id": piece["source_id"], "motion": piece.get("motion"),
            "speed": piece.get("speed", 1.0), "start": piece["start"], "end": piece["end"], "still": still}


def apply_motions(run_dir: Path, plan: dict[str, Any]) -> list[str]:
    """Hand-set motions and speeds back on a new plan, on the slice that still shows the same source. Returns warnings."""
    saved = load_overrides(run_dir)
    if not saved["motions"] or saved["script_sha256"] != plan.get("script_sha256"):
        return []
    scenes = {scene["scene_id"]: scene for scene in plan["scenes"]}
    durations = {item["id"]: float(item["duration"]) for item in plan["sources"]}
    dropped = 0
    for scene_id, items in saved["motions"].items():
        for index, chosen in (items.items() if isinstance(items, dict) else ()):
            scene = scenes.get(scene_id)
            position = int(index) if str(index).isdigit() else -1
            piece = scene["slices"][position] if scene is not None and 0 <= position < len(scene["slices"]) else None
            try:
                checked = motion.checked(chosen.get("motion")) if isinstance(chosen, dict) else None
                pace = checked_speed(chosen.get("speed")) if isinstance(chosen, dict) else None
            except (motion.MotionError, DocuError):
                checked = pace = None
            if piece is None or piece.get("kind") or (checked is None and pace is None) or piece.get("source_id") != chosen.get("source_id"):
                dropped += 1
                continue
            if checked is not None:
                piece["motion"] = checked
            if pace is not None:
                try:
                    _paced(piece, pace, durations.get(piece["source_id"], 0.0))
                except DocuError:
                    dropped += 1
    return [f"{dropped} chuyển động/tốc độ đặt tay không còn khớp lát cắt trong kế hoạch mới"] if dropped else []


def load_subjects(run_dir: Path) -> dict[str, dict[str, Any]]:
    """Subjects set by hand per source (``set_source_subject``): {source: {"names": [...], "people": [[start, end]]}}."""
    try:
        value = json.loads((work_dir(run_dir) / SUBJECTS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    found = value.get("sources") if isinstance(value, dict) else None
    return {key: item for key, item in found.items() if isinstance(item, dict)} if isinstance(found, dict) else {}


def set_subject(run_dir: Path, source_id: Any, names: Any = None, people: Any = None, *, clear: bool = False) -> dict[str, Any]:
    """Name what a source shows (``names``; an empty list: the film's main subject) and the stretches showing a
    presenter or an interviewee (``people``), by hand; ``clear`` forgets both. Used by the next plan.

    Hand-marked ``people`` replace what the face scan found in that source; an empty list says it shows nobody."""
    spec = load_spec(spec_path(run_dir))
    if source_id not in {source.id for source in spec.sources}:
        raise DocuError(f"Không có nguồn {source_id} trong dự án")
    saved = load_subjects(run_dir)
    entry = {} if clear else dict(saved.get(source_id, {}))
    if names is not None:
        if not isinstance(names, list) or len(names) > 12 or not all(isinstance(name, str) and 0 < len(name.strip()) <= 40
                                                                     for name in names):
            raise DocuError("names phải là danh sách tối đa 12 tên (mỗi tên 1-40 ký tự)")
        entry["names"] = sorted({name.strip() for name in names})
    if people is not None:
        if not isinstance(people, list) or len(people) > 200:
            raise DocuError("people phải là danh sách tối đa 200 đoạn [start, end]")
        spans = []
        for item in people:
            if (not isinstance(item, list) or len(item) != 2 or not all(isinstance(t, (int, float)) and not isinstance(t, bool) for t in item)
                    or not 0 <= item[0] < item[1]):
                raise DocuError("Mỗi đoạn people là [start, end] tính bằng giây, start < end")
            spans.append([round(float(item[0]), 3), round(float(item[1]), 3)])
        entry["people"] = sorted(spans)
    if entry:
        saved[source_id] = entry
    else:
        saved.pop(source_id, None)
    write_json(work_dir(run_dir) / SUBJECTS, {"schema_version": 1, "sources": saved})
    return {"source_id": source_id, "subject": entry, "note": "Lập lại kế hoạch hình ảnh (plan_visuals) để áp dụng"}


def _shot_tags(run_dir: Path, key: str, allowed: tuple[str, ...]) -> dict[str, list[list[Any]]]:
    """``shot_sizes.json``'s ``key`` ("sources": sizes, "marks": marks): {source: [[start, end, tag], ...]} in time order,
    only tags in ``allowed``."""
    try:
        value = json.loads((work_dir(run_dir) / SHOT_SIZES).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    found = value.get(key) if isinstance(value, dict) else None
    result: dict[str, list[list[Any]]] = {}
    for source_id, items in (found.items() if isinstance(found, dict) else ()):
        kept = [[float(item[0]), float(item[1]), item[2]] for item in items if isinstance(item, list) and len(item) == 3
                and all(isinstance(t, (int, float)) and not isinstance(t, bool) for t in item[:2]) and item[0] < item[1]
                and item[2] in allowed] if isinstance(items, list) else []
        if kept:
            result[source_id] = sorted(kept)
    return result


def load_shot_sizes(run_dir: Path) -> dict[str, list[list[Any]]]:
    """The shot sizes tagged per source (``set_shot_sizes``): {source: [[start, end, size], ...]} in time order."""
    return _shot_tags(run_dir, "sources", matcher.SIZES)


def load_shot_marks(run_dir: Path) -> dict[str, list[list[Any]]]:
    """The marks tagged per source (``set_shot_sizes`` marks, #1259): {source: [[start, end, mark], ...]}."""
    return _shot_tags(run_dir, "marks", matcher.MARKS)


def physical_spans(run_dir: Path, source_id: str) -> list[list[float]]:
    """The stretches of a source tagged physical_text (#1272): there the clean framing may show text inside the picture
    (``clean.physical_spot``)."""
    return [[float(a), float(b)] for a, b, mark in load_shot_marks(run_dir).get(source_id, []) if mark == "physical_text"]


def _plan_physical(run_dir: Path, source_id: str, spans: list[list[float]]) -> None:
    """The saved plan's entry for a source learns its physical_text stretches at once (``ingest.physical``), so a hand
    pick's checks (``risks``) and verify_clean_plan keep to them before the next plan."""
    path = run_dir / PLAN
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    entry = next((item for item in plan.get("sources", []) if isinstance(item, dict) and item.get("id") == source_id), None)
    if entry is None:
        return
    found = dict(entry.get("ingest") or {})
    if spans:
        found["physical"] = spans
    else:
        found.pop("physical", None)
    if found == (entry.get("ingest") or {}):
        return
    if found:
        entry["ingest"] = found
    else:
        entry.pop("ingest", None)
    write_json(path, plan)


def _painted_all(spans: list[list[Any]], items: Any, field: str, allowed: tuple[str, ...]) -> list[list[Any]]:
    """``spans`` with each of ``items`` ([{start, end, <field>}]) painted over them (``_painted``), checked."""
    if items is not None and (not isinstance(items, list) or len(items) > MAX_SIZED):
        raise DocuError(f"{field}s phải là danh sách tối đa {MAX_SIZED} đoạn {{start, end, {field}}}")
    for item in items or []:
        if not isinstance(item, dict):
            raise DocuError(f"Mỗi đoạn {field}s là {{start, end, {field}}}")
        start, end, tag = item.get("start"), item.get("end"), item.get(field)
        if (not all(isinstance(t, (int, float)) and not isinstance(t, bool) for t in (start, end)) or not 0 <= start < end):
            raise DocuError(f"Mỗi đoạn {field}s cần start < end, tính bằng giây của nguồn")
        if tag is not None and tag not in allowed:
            raise DocuError(f"{field} phải là một trong {', '.join(allowed)} (hoặc null để bỏ gắn)")
        spans = _painted(spans, round(float(start), 3), round(float(end), 3), tag)
    if len(spans) > MAX_SIZED:
        raise DocuError(f"Tối đa {MAX_SIZED} đoạn mỗi nguồn; gộp các đoạn liền nhau cùng nhãn")
    return spans


def _painted(spans: list[list[Any]], start: float, end: float, size: str | None) -> list[list[Any]]:
    """``spans`` with [start, end] set to ``size`` (None: untagged), the parts of older spans outside it kept."""
    kept = []
    for a, b, old in spans:
        if b <= start or a >= end:
            kept.append([a, b, old])
            continue
        if a < start:
            kept.append([a, start, old])
        if b > end:
            kept.append([end, b, old])
    if size is not None:
        kept.append([start, end, size])
    # Touching stretches of one size are one stretch.
    merged: list[list[Any]] = []
    for a, b, value in sorted(kept):
        if merged and merged[-1][2] == value and abs(merged[-1][1] - a) < 1e-6:
            merged[-1][1] = b
        else:
            merged.append([a, b, value])
    return merged


def set_shot_sizes(run_dir: Path, source_id: Any, sizes: Any = None, *, marks: Any = None,
                   clear: bool = False) -> dict[str, Any]:
    """Tag stretches of a source with a shot size (#1254): ``sizes`` [{start, end, size}] in source seconds, ``size``
    one of ``matcher.SIZES`` or null to untag. ``marks`` [{start, end, mark}] (#1259): ``mark`` one of
    ``matcher.MARKS`` (inset, fog, physical_text, off_topic) or null. A later tag replaces what it covers of an older one;
    ``clear`` forgets the source's sizes and marks first. Sizes are used by the next plan (the matcher's aerial, water
    and relief rules); sizes and marks by check_film's variety check; physical_text by the clean framing (#1272);
    off_topic by the next plan, which never shows it, and check_film's labels check (#1285)."""
    spec = load_spec(spec_path(run_dir))
    if source_id not in {source.id for source in spec.sources}:
        raise DocuError(f"Không có nguồn {source_id} trong dự án")
    saved, saved_marks = load_shot_sizes(run_dir), load_shot_marks(run_dir)
    spans = _painted_all([] if clear else [list(item) for item in saved.get(source_id, [])], sizes, "size", matcher.SIZES)
    marked = _painted_all([] if clear else [list(item) for item in saved_marks.get(source_id, [])], marks, "mark",
                          matcher.MARKS)
    for kept, value in ((saved, spans), (saved_marks, marked)):
        if value:
            kept[source_id] = value
        else:
            kept.pop(source_id, None)
    write_json(work_dir(run_dir) / SHOT_SIZES, {"schema_version": 1, "sources": saved, "marks": saved_marks})
    _plan_physical(run_dir, source_id, [[a, b] for a, b, mark in marked if mark == "physical_text"])
    seconds = {size: round(sum(b - a for a, b, value in spans if value == size), 1) for size in matcher.SIZES}
    return {"source_id": source_id, "sizes": spans, "seconds": {key: value for key, value in seconds.items() if value},
            "marks": marked, "note": "Lập lại kế hoạch hình ảnh (plan_visuals) để áp dụng cỡ cảnh, physical_text và "
                                     "off_topic; check_film đọc cả cỡ cảnh và nhãn (inset, fog, off_topic)"}


def with_sizes(run_dir: Path, sources: list[matcher.Source]) -> list[matcher.Source]:
    """``sources`` with the shot sizes tagged for them (#1254), the colour layouts their look scans cached (#1255) and
    their stretches marked off_topic (#1285), which no slice shows."""
    tagged = load_shot_sizes(run_dir)
    marked = load_shot_marks(run_dir)
    result = []
    for source in sources:
        if source.id in tagged:
            source = replace(source, sizes=tuple((float(a), float(b), str(size)) for a, b, size in tagged[source.id]))
        off = tuple((float(a), float(b)) for a, b, mark in marked.get(source.id, []) if mark == "off_topic")
        if off:
            source = replace(source, off=off)
        layout = look.layout_of(look.load_layout(context_path(run_dir, source.id).with_name(look.LAYOUT_SCAN)))
        result.append(replace(source, layout=layout) if layout is not None else source)
    return result


# A shot sheet page (``get_source_sheet``): this many shots, each shown by its middle frame.
SHEET_COLS, SHEET_ROWS = 5, 4
SHEET_TILE = (384, 216)


def shot_sheet(run_dir: Path, source_id: Any, page: Any = 1) -> dict[str, Any]:
    """Page ``page`` of a source's shots for tagging their sizes (#1254): each shot's number, its source times, the
    time of its middle frame and the size tagged over most of it."""
    spec = load_spec(spec_path(run_dir))
    source = next((item for item in spec.sources if item.id == source_id), None)
    if source is None:
        raise DocuError(f"Không có nguồn {source_id} trong dự án")
    if source.kind in ("still", "screen"):
        raise DocuError(f"{source_id} là ảnh tĩnh hoặc video quay màn hình: không có cảnh để gắn cỡ")
    shots_path = context_path(run_dir, source_id).with_name("shots.json")
    try:
        saved = json.loads(shots_path.read_text(encoding="utf-8"))
        duration = float(saved["duration"]) if isinstance(saved, dict) and "duration" in saved else None
    except (OSError, ValueError, TypeError):
        saved, duration = None, None
    if saved is None:
        raise DocuError(f"Chưa tách cảnh {source_id}: gọi scan_sources hoặc plan_visuals trước")
    if duration is None:
        try:
            duration = float(load_contexts(run_dir, spec)[source_id]["duration"])
        except (DocuError, KeyError, TypeError, ValueError) as error:
            raise DocuError(f"Không đọc được thời lượng của {source_id}") from error
    cuts = sorted(cut for cut in _source_cuts(run_dir, source_id) if 0.0 < cut < duration)
    bounds = [0.0, *cuts, duration]
    sized = matcher.Source(source_id, duration, tuple(cuts), sizes=tuple((a, b, size) for a, b, size in
                                                                         load_shot_sizes(run_dir).get(source_id, [])))
    every = [{"shot": index, "start": round(a, 3), "end": round(b, 3), "frame": round((a + b) / 2, 3),
              "size": sized.size(a, b) or None} for index, (a, b) in enumerate(zip(bounds, bounds[1:])) if b - a > 0.05]
    per = SHEET_COLS * SHEET_ROWS
    pages = max(1, -(-len(every) // per))
    if not isinstance(page, int) or isinstance(page, bool) or not 1 <= page <= pages:
        raise DocuError(f"page phải từ 1 đến {pages}")
    return {"source_id": source_id, "video": str(source.video), "page": page, "pages": pages, "shots": len(every),
            "items": every[(page - 1) * per:page * per]}


def subjects_of(run_dir: Path, spec: Spec, script: dict[str, Any]) -> subject.Subjects:
    """What each source shows for every scene, from the script, the source titles and the hand marks."""
    hand = {key: item["names"] for key, item in load_subjects(run_dir).items() if isinstance(item.get("names"), list)}
    return subject.from_script(script, {source.id: source.title for source in spec.sources}, spec.topic, hand)


def look_source(run_dir: Path, source_id: str, video: Path, duration: float, looker: Looker | None,
                cancelled: Callable[[], bool]) -> dict[str, Any] | None:
    """The source's look scan (cached next to its context), or None without a looker or when it fails."""
    if looker is None:
        return None
    try:
        return looker(video, duration, context_path(run_dir, source_id).with_name(LOOK_SCAN), cancelled)
    except Cancelled:
        raise
    except Exception:  # a failed sharpness scan never stops the plan: the footage is just not ranked by it
        traceback.print_exc()
        return None


def face_source(run_dir: Path, source_id: str, video: Path, duration: float, facer: Facer | None,
                cancelled: Callable[[], bool]) -> dict[str, Any] | None:
    """The source's face scan (cached next to its context), or None without a facer or when it fails."""
    if facer is None:
        return None
    try:
        return facer(video, duration, context_path(run_dir, source_id).with_name(FACE_SCAN), cancelled)
    except Cancelled:
        raise
    except Exception:  # no model (offline) or a failed scan never stops the plan: only hand marks keep people out
        traceback.print_exc()
        return None


def frame_source(run_dir: Path, source_id: str, video: Path, duration: float, framer: Framer | None,
                 cancelled: Callable[[], bool]) -> dict[str, Any] | None:
    """The source's frame scan (``ingest``, cached next to its context): made by ``framer``, else the cached one when
    it still matches the video; None without either or when the scan fails (the plan then has no banned stretches or
    marks for it, as before ADR-0076)."""
    cache = context_path(run_dir, source_id).with_name(FRAME_SCAN)
    if framer is None:
        try:
            return ingest.load(cache, ingest.identity_of(video))
        except OSError:
            return None
    try:
        return framer(video, duration, cache, cancelled)
    except Cancelled:
        raise
    except Exception:  # a failed frame scan never stops the plan: only the OCR and face scans keep footage out
        traceback.print_exc()
        return None


def stale_marks(cache: Path) -> bool:
    """Whether a cached frame scan was made before #1272 (its marks may be the picture: no ``picture_marks``)."""
    saved = _saved(cache)
    return isinstance(saved, dict) and "picture_marks" not in saved


def source_ingest(run_dir: Path, source_id: str, video: Path, duration: float, cuts: Iterable[float],
                  framer: Framer | None, cancelled: Callable[[], bool] = lambda: False
                  ) -> tuple[list[list[Any]], list[list[float]]]:
    """(banned spans [start, end, kind], mark boxes) of one video source from its frame scan (ADR-0076)."""
    scan = frame_source(run_dir, source_id, video, duration, framer, cancelled)
    return ingest.banned(scan, list(cuts)), ingest.marks_of(scan)


def nc_ids(spec: Spec) -> set[str]:
    """The project sources whose licence forbids commercial use (``archives.noncommercial``): never in a plan's pool."""
    return {source.id for source in spec.sources
            if isinstance(source.credit, dict) and archives.noncommercial(source.credit.get("licence"))}


def pool(sources: list[matcher.Source], excluded: set[str]) -> list[matcher.Source]:
    """The sources a plan or a repair may cut from: all but ``excluded`` (non-commercial, ADR-0076), unless that leaves
    none."""
    return [source for source in sources if source.id not in excluded] or sources


def warm_scans(run_dir: Path, items: list[prescan.Item], *, ffmpeg: Path, framer: Framer | None = None,
               facer: Facer | None = None, looker: Looker | None = None, scanner: ScannerFactory | None = None,
               identity: dict[str, Any] | None = None, cancelled: Callable[[], bool] = lambda: False,
               ffmpeg_runner: Callable = run_ffmpeg, progress: Callable[[int, int], None] | None = None) -> None:
    """Fill the scan caches of several sources at once (``prescan``, ADR-0078): the shot cuts and what the given
    scanners make, as the callers below ask for it one source after another."""
    def steps(item: prescan.Item, halted: Callable[[], bool]) -> list[Callable[[], Any]]:
        folder = context_path(run_dir, item.id).parent
        found: list[Callable[[], Any]] = [
            lambda: shots.detect(item.video, item.duration, folder / "shots.json", ffmpeg=ffmpeg, run=ffmpeg_runner, cancelled=halted)]
        if framer is not None:
            found.append(lambda: framer(item.video, item.duration, folder / FRAME_SCAN, halted))
        if item.text and scanner is not None and identity is not None:
            found.append(lambda: clean.scan(item.video, ffmpeg=ffmpeg, scanner=scanner, cache=folder / CLEAN_SCAN,
                                            identity=clean.identity_of(item.video, identity), cancelled=halted, duration=item.duration))
        if looker is not None:
            found.append(lambda: looker(item.video, item.duration, folder / LOOK_SCAN, halted))
        if item.people and facer is not None:
            found.append(lambda: facer(item.video, item.duration, folder / FACE_SCAN, halted))
        return found
    prescan.warm(items, steps, cancelled=cancelled, progress=progress)


def trust_text_free(run_dir: Path, source_id: str, *, ffmpeg: Path, identity: dict[str, Any]) -> None:
    """Write the text scan of a source whose maker vouches that no frame shows burned-in words, a logo or bars
    (``text_free`` in add_sources, ADR-0078): every sample is clean and the picture fills the frame. It is the scan the
    text detector would have written, so everything after it is unchanged; check_film still reads every film frame."""
    source = next(item for item in load_spec(spec_path(run_dir)).sources if item.id == source_id)
    duration = float(json.loads(context_path(run_dir, source_id).read_text(encoding="utf-8"))["duration"])
    first = next(clean.frames(ffmpeg, source.video, "null", length=0.2), None)
    if first is None:
        raise DocuError(f"Không đọc được khung hình của {source_id}")
    size = [int(first.shape[1]), int(first.shape[0])]
    times = [round(index / clean.SCAN_FPS, 3) for index in range(max(1, math.ceil(duration * clean.SCAN_FPS - 1e-6)))]
    write_json(context_path(run_dir, source_id).with_name(CLEAN_SCAN), {
        "identity": clean.identity_of(source.video, identity), "source": size, "frame": size, "text_free": True,
        "samples": [[t, []] for t in times], "pictures": [[t, [0.0, 0.0, 1.0, 1.0]] for t in times]})


def scan_sources(run_dir: Path, source_ids: Any = None, *, ffmpeg: Path, framer: Framer | None, facer: Facer | None,
                 scanner: ScannerFactory | None = None, ocr_identity: dict[str, Any] | None = None,
                 cancelled: Callable[[], bool] = lambda: False, ffmpeg_runner: Callable = run_ffmpeg,
                 refresh: bool = False) -> dict[str, Any]:
    """The ingest scan (ADR-0076) of the project's video sources (all, or ``source_ids``), made where missing: what
    each source gives the plan under the hard rules. In the clean framing, a source whose text scan is cached also gets
    its clean seconds under these rules (its clean windows, redone with the marks and banned stretches)."""
    spec = load_spec(spec_path(run_dir))
    known = {source.id for source in spec.sources}
    if source_ids is not None:
        if not isinstance(source_ids, list) or not all(isinstance(item, str) for item in source_ids):
            raise DocuError("source_ids: danh sách mã nguồn (src_01…)")
        unknown = [item for item in source_ids if item not in known]
        if unknown:
            raise DocuError(f"Không có nguồn {unknown[0]}")
    wanted = set(source_ids) if source_ids else known
    contexts = load_contexts(run_dir, spec)
    excluded = nc_ids(spec)
    licences = {source.id: licence_name((source.credit or {}).get("licence")) for source in spec.sources
                if isinstance(source.credit, dict)}
    hand = load_subjects(run_dir)
    clean_mode = spec.cinematic_framing_preset == "clean"
    blocks = load_blocks(run_dir) if clean_mode else {}
    rows: list[dict[str, Any]] = []
    videos = [source for source in spec.sources if source.id in wanted and source.kind == "video" and source.video.is_file()]
    if not refresh:  # a refresh first drops the old frame scans, one source at a time below
        warm_scans(run_dir, [prescan.Item(source.id, source.video, float(contexts[source.id]["duration"])) for source in videos],
                   ffmpeg=ffmpeg, framer=framer, facer=facer, cancelled=cancelled, ffmpeg_runner=ffmpeg_runner)
    for source in spec.sources:
        if source.id not in wanted:
            continue
        nc = {"nc": True, "licence": licences.get(source.id)} if source.id in excluded else {}
        if source.kind != "video" or not source.video.is_file():
            rows.append({"source_id": source.id, "kind": source.kind, **nc,
                         **({"missing": True} if source.kind == "video" else {})})
            continue
        duration = float(contexts[source.id]["duration"])
        cuts = shots.detect(source.video, duration, context_path(run_dir, source.id).with_name("shots.json"), ffmpeg=ffmpeg,
                            run=ffmpeg_runner, cancelled=cancelled)
        frame_cache = context_path(run_dir, source.id).with_name(FRAME_SCAN)
        if refresh and framer is not None and stale_marks(frame_cache):
            # A frame scan made before #1272: its marks are redone with the rules that tell the picture from a logo.
            frame_cache.unlink(missing_ok=True)
        banned, marks = source_ingest(run_dir, source.id, source.video, duration, cuts, framer, cancelled)
        face = face_source(run_dir, source.id, source.video, duration, facer, cancelled) if facer is not None else \
            faces.load(context_path(run_dir, source.id).with_name(FACE_SCAN))
        entry = hand.get(source.id, {})
        presenter = ([(float(a), float(b)) for a, b in entry["people"]] if isinstance(entry.get("people"), list)
                     else faces.person_spans(face))
        kinds: dict[str, float] = {}
        for start, end, kind in banned:
            kinds[kind] = round(kinds.get(kind, 0.0) + end - start, 1)
        row: dict[str, Any] = {
            "source_id": source.id, "seconds": round(duration, 1), "shots": len(cuts) + 1,
            "banned_seconds": round(sum(b - a for a, b in ingest.union(banned)), 1), "banned": kinds,
            "marks": marks, **({"picture_marks": picture} if (picture := (_saved(frame_cache) or {}).get("picture_marks"))
                               else {}),
            "face_seconds": round(sum(b - a for a, b in ingest.faces_in_view(face)), 1),
            "presenter_seconds": round(sum(b - a for a, b in presenter), 1), **nc}
        if face is None:
            row["faces_unknown"] = True
        if clean_mode and scanner is not None and ocr_identity is not None and load_clean_scan(run_dir, source.id) is not None:
            found, _size = clean_source(run_dir, source.id, source.video, duration, list(cuts), ffmpeg=ffmpeg, scanner=scanner,
                                        identity=ocr_identity, blocked=blocks.get(source.id, []), cancelled=cancelled,
                                        marks=marks, banned=banned)
            seen = ingest.faces_in_view(face, found)
            total = sum(b - a for a, b, *_ in found)
            covered = sum(max(0.0, min(b, y) - max(a, x)) for a, b, *_ in found for x, y in seen)
            row["clean_seconds"] = round(total, 1)
            row["clean_without_faces"] = round(max(0.0, total - covered), 1)
            marked = clean.stamps([(float(t), list(boxes)) for t, boxes in (load_clean_scan(run_dir, source.id) or {}).get("samples") or []],
                                  list(cuts))
            if marked:
                # A watermark anywhere in the frame (#1295), the middle too: no window shows it.
                row["watermarks"] = [{"box": box, "shots": shots} for box, shots in marked[:10]]
        rows.append(row)
    usable = [row for row in rows if not row.get("nc") and "clean_seconds" in row]
    return {"sources": rows,
            "summary": {"sources": len(rows), "nc": sorted(row["source_id"] for row in rows if row.get("nc")),
                        "banned_seconds": round(sum(row.get("banned_seconds", 0.0) for row in rows), 1),
                        "with_marks": sum(1 for row in rows if row.get("marks")),
                        **({"watermarks": [row["source_id"] for row in rows if row.get("watermarks")]}
                           if any(row.get("watermarks") for row in rows) else {}),
                        **({"clean_seconds": round(sum(row["clean_seconds"] for row in usable), 1),
                            "clean_without_faces": round(sum(row["clean_without_faces"] for row in usable), 1)}
                           if usable else {})}}


NC_LEFT_OUT = ("Đã loại {sources} khỏi kế hoạch vì giấy phép không cho dùng thương mại (NC); thay bằng nguồn khác nếu "
               "cần cảnh của chúng")


def soft_spans(scan: dict[str, Any] | None, windows: list[tuple[float, float, list[float] | None]],
               size: list[int] | None) -> tuple[list[tuple[float, float]], list[dict[str, Any]]]:
    """The windows that look soft in the film (``look.window_quality``) and the quality of each soft one."""
    spans, found = [], []
    for start, end, crop in windows:
        quality = look.window_quality(scan, start, end, crop, size)
        if quality["soft"]:
            spans.append((start, end))
            found.append({"start": start, "end": end, **{key: quality[key] for key in ("upscale", "edge", "block", "reasons")}})
    return spans, found


FACES_FAILED = ("Không dò được người dẫn/phỏng vấn trong {sources} (thiếu model khuôn mặt hoặc lỗi khi quét); "
                "đánh dấu bằng set_source_subject people nếu nguồn có người dẫn")
POOL_LABELS = (("revisit", "cú máy chiếu lại"), ("reused", "lát dùng lại cảnh đã chiếu"),
               ("off_subject", "lát lấy nguồn khác chủ thể"), ("person", "lát có người dẫn/phỏng vấn"),
               ("soft", "lát mờ/phóng to"))


def pool_warning(planned: list[tuple[matcher.Scene, list[matcher.Slice], list[str]]]) -> str | None:
    """Ask for more sources when the plan had to show a shot again, repeat footage or use another subject's footage."""
    pieces = [piece for _, slices, _ in planned for piece in slices if piece.kind == matcher.FOOTAGE]
    counts = {key: sum(1 for piece in pieces if (piece.reused if key == "reused" else key in piece.flags)) for key, _ in POOL_LABELS}
    if not (counts["revisit"] or counts["reused"] or counts["off_subject"]):
        return None
    shown = [f"{counts[key]} {label}" for key, label in POOL_LABELS if counts[key]]
    return (f"Kho cảnh chưa đủ cho {len(pieces)} lát cắt: " + ", ".join(shown) + ". Tải thêm nguồn đúng chủ thể "
            "(search_sources) rồi add_sources và lập lại kế hoạch thay vì để phim lặp cảnh")


# The clean framing (ADR-0062): per source, the whole-frame text scan, its clean windows and the spans a check read
# text in after the plan (``verify_clean_plan``), which every later plan leaves out.
CLEAN_SCAN = "clean_scan.json"
CLEAN_WINDOWS = "clean_windows.json"
CLEAN_BLOCKS = "clean_blocks.json"


def load_blocks(run_dir: Path) -> dict[str, list[list[float]]]:
    try:
        value = json.loads((work_dir(run_dir) / CLEAN_BLOCKS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    found = value.get("sources") if isinstance(value, dict) else None
    if not isinstance(found, dict):
        return {}
    return {key: [[float(a), float(b)] for a, b in spans if isinstance(a, (int, float)) and isinstance(b, (int, float))]
            for key, spans in found.items() if isinstance(spans, list)}


def save_blocks(run_dir: Path, blocks: dict[str, list[list[float]]]) -> None:
    merged = {}
    for source_id, spans in blocks.items():
        joined: list[list[float]] = []
        for a, b in sorted(spans):
            if joined and a <= joined[-1][1] + 0.05:
                joined[-1][1] = max(joined[-1][1], b)
            else:
                joined.append([round(a, 3), round(b, 3)])
        merged[source_id] = joined
    write_json(work_dir(run_dir) / CLEAN_BLOCKS, {"schema_version": 1, "sources": merged})


def load_clean_scan(run_dir: Path, source_id: str) -> dict[str, Any] | None:
    try:
        value = json.loads((context_path(run_dir, source_id).with_name(CLEAN_SCAN)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) and isinstance(value.get("samples"), list) else None


def load_clean_windows(run_dir: Path, source_id: str) -> list[list[float]]:
    try:
        value = json.loads((context_path(run_dir, source_id).with_name(CLEAN_WINDOWS)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    windows = value.get("windows") if isinstance(value, dict) else None
    return [list(item) for item in windows if isinstance(item, list) and len(item) == 6] if isinstance(windows, list) else []


def _source_cuts(run_dir: Path, source_id: str) -> list[float]:
    try:
        return [float(cut) for cut in json.loads(context_path(run_dir, source_id).with_name("shots.json").read_text(encoding="utf-8"))["cuts"]]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def refresh_flow(run_dir: Path, plan: dict[str, Any]) -> None:
    """The plan's flow summary (splits, jumps, repeats) again after a hand edit, with the sources' shot cuts (the
    Fehmarnbelt film, 2026-12-12: inspect_timeline_state's plan_flow still counted the cuts edited away)."""
    if "flow" not in plan:
        return
    shown = {piece["source_id"] for scene in plan.get("scenes", []) for piece in scene.get("slices", [])
             if isinstance(piece, dict) and isinstance(piece.get("source_id"), str)}
    plan["flow"] = continuity.analyse(plan, {source_id: _source_cuts(run_dir, source_id) for source_id in shown})["summary"]


def zoom_cap(run_dir: Path) -> float:
    """The project's max_zoom plan option (#1271): no crop of the clean framing zooms closer."""
    return float(planopts.load(run_dir)["max_zoom"])


# A hand crop's size as written (4 decimals) for 1 / max_zoom: 0.7692 for 1.3x is 1.30005x, not past the cap (#1289's
# film, 2026-12-12: a false zoom_warning). Half a thousandth of zoom; the hint's 3-decimal size (0.769) is inside too.
ZOOM_SLACK = 5e-4


def zooms_past(size: float, cap: float) -> bool:
    """Whether a crop of ``size`` (its width as a fraction of the frame's) zooms past ``cap``."""
    return 1 / float(size) > cap + ZOOM_SLACK


def clean_crop(run_dir: Path, plan: dict[str, Any], source_id: str, start: float, end: float) -> list[float] | None:
    """A text-free crop for [start, end] of a source: its clean window's, else the least zoomed one the scan allows;
    None when there is no scan yet or no crop within the zoom limit (and the project's max_zoom) clears the text."""
    cap = zoom_cap(run_dir)
    # Windows saved under a looser limit than today's max_zoom do not count.
    windows = [window for window in load_clean_windows(run_dir, source_id) if float(window[2]) <= cap + 1e-6]
    crop = clean.window_crop(windows, float(start), float(end))
    if crop is not None:
        return crop
    scan = load_clean_scan(run_dir, source_id)
    if scan is None:
        return None
    duration = next((float(item["duration"]) for item in plan.get("sources", []) if item.get("id") == source_id), None)
    duration = duration or (float(scan["samples"][-1][0]) + 0.5 if scan["samples"] else float(end))
    width, height = scan.get("source") or scan.get("frame") or (1920, 1080)
    marks = ingest.marks_of(ingest.load(context_path(run_dir, source_id).with_name(FRAME_SCAN)))
    return clean.crop_for_span(scan, _source_cuts(run_dir, source_id), duration, float(start), float(end),
                               clean.zmax_for(width, height, cap), marks=marks, physical=physical_spans(run_dir, source_id))


def clean_source(run_dir: Path, source_id: str, video: Path, duration: float, cuts: list[float], *, ffmpeg: Path,
                 scanner: ScannerFactory, identity: dict[str, Any], blocked: list[list[float]],
                 cancelled: Callable[[], bool] = lambda: False, marks: list[list[float]] | None = None,
                 banned: list[list[Any]] | None = None) -> tuple[list[list[float]], list[int] | None]:
    """A source's clean windows ([start, end, zoom, x, y, size]) and its size, scanning it once (cached). The ingest
    scan's ``marks`` stay out of every crop and its ``banned`` stretches out of every window (ADR-0076)."""
    blocked = [[float(item[0]), float(item[1])] for item in blocked] + [list(span) for span in ingest.union(banned or [])]
    marks = [list(box) for box in marks or []]
    folder = context_path(run_dir, source_id).parent
    scan_identity = clean.identity_of(video, identity)
    scan = clean.scan(video, ffmpeg=ffmpeg, scanner=scanner, cache=folder / CLEAN_SCAN, identity=scan_identity,
                      cancelled=cancelled, duration=duration)
    width, height = scan.get("source") or scan.get("frame") or (None, None)
    zmax = clean.zmax_for(width, height, zoom_cap(run_dir))
    physical = physical_spans(run_dir, source_id)
    key = clean.windows_key(scan_identity, cuts, duration, zmax, blocked, marks, physical)
    path = folder / CLEAN_WINDOWS
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved.get("key") == key:
            return saved["windows"], [width, height] if width else None
    except (OSError, ValueError, KeyError):
        pass
    found = clean.runs(scan, cuts, duration, zmax, blocked=blocked, marks=marks, physical=physical)
    write_json(path, {"schema_version": 1, "key": key, "zmax": zmax, "source": [width, height], "tiers": clean.tiers(found),
                      "windows": found})
    return found, [width, height] if width else None


# Clean footage under this many times the narration means slices repeat: the plan says to add sources.
CLEAN_SHORT = 1.5


def clean_short_warning(seconds: float, duration: float) -> str:
    return (f"Chỉ có {seconds:.0f} s cảnh sạch chữ cho {duration:.0f} s lời đọc: nhiều cảnh sẽ lặp lại. Tải thêm nguồn sạch "
            "(search_sources với 空镜, 航拍 4K) rồi add_sources và lập lại kế hoạch")


def no_clean_warning(source_id: str, cap: float = clean.ZMAX, natural: float | None = None) -> str:
    """A source with no clean window under ``cap`` (max_zoom, #1271); ``natural``: how close its sharpness would allow."""
    more = (f"; nguồn đủ nét để phóng đến {natural:g}x: tăng max_zoom (set_plan_options) nếu kênh chấp nhận"
            if natural and natural > cap + 1e-6 else "")
    return (f"{source_id} không có đoạn nào sạch chữ trong khung ≤ {cap:g}x (max_zoom; chữ, logo hay viền đen khắp hình): khung "
            f"sạch không dùng nguồn này{more}")


def source_warnings(sources: list[dict[str, Any]], preset: str) -> list[str]:
    warnings = [caption_warning(source["id"], preset) for source in sources if not source["framing"].get("clear", True)]
    return warnings + [portrait_warning(source["id"]) for source in sources if source["framing"].get("portrait")]


def _clean_framing(found: list[list[float]], size: list[int] | None, cap: float | None = None) -> dict[str, Any]:
    """A source's framing in the clean framing (ADR-0062): never covered; how many clean windows it has, how long, and
    the zoom its crops may reach (``zmax``, under the project's max_zoom; ``zmax_source`` when the source would allow
    more, #1271)."""
    natural = clean.zmax_for(*(size or (None, None)))
    zmax = clean.zmax_for(*(size or (None, None)), cap)
    return {"band": None, "zoom": 1.0, "shift": 0.0, "letterbox": 0.0, "clear": True, "shift_x": 0.0,
            "frame_size": size, "portrait": safezone.is_portrait(size), "logos": [], "text_spans": [],
            "heavy_watermark": False, "usable": bool(found),
            "clean": {"windows": len(found), "seconds": clean.tiers(found), "zmax": zmax,
                      **({"zmax_source": natural} if natural > zmax + 1e-6 else {})}}


def _entry(source: matcher.Source, framing: dict[str, Any], kind: str, still: tuple[int, int] | None,
           looked: dict[str, Any] | None, found: dict[str, Any] | None = None) -> dict[str, Any]:
    """One item of the plan's ``sources``: what the render, the editor and every tool look a source up in. ``found``:
    what its ingest scan found (ADR-0076; ``banned`` spans with their kind, ``marks``, ``faces``, ``nc``). ``sizes``:
    its tagged shot sizes (#1254)."""
    return {"id": source.id, "duration": source.duration, "shots": len(source.cuts) + 1, "framing": framing,
            "heavy_watermark": source.heavy, "usable": source.usable,
            **({"kind": kind} if kind != "video" else {}),
            **({"still": {"size": list(still)}} if still is not None else {}),
            **({"look": looked} if looked is not None else {}),
            **({"people": [list(span) for span in source.people]} if source.people else {}),
            **({"sizes": [list(span) for span in source.sizes]} if source.sizes else {}),
            **({"ingest": found} if found else {})}


def ingest_entry(banned: list[list[Any]], marks: list[list[float]], face_spans: Iterable[tuple[float, float]],
                 nc: bool, physical: list[list[float]] | None = None) -> dict[str, Any] | None:
    """A source's plan ``ingest``: what a slice of it may not show (ADR-0076), and where text inside the picture may
    show (``physical``, #1272). None when nothing was found."""
    found: dict[str, Any] = {}
    if physical:
        found["physical"] = [list(span) for span in physical]
    if banned:
        found["banned"] = [list(span) for span in banned]
    if marks:
        found["marks"] = [list(box) for box in marks]
    face_list = [[a, b] for a, b in face_spans]
    if face_list:
        found["faces"] = face_list
    if nc:
        found["nc"] = True
    return found or None


def _saved(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def source_entry(run_dir: Path, spec: Spec, source_id: str, preset: str) -> dict[str, Any]:
    """The plan entry ``run`` writes for one project source, built from what earlier scans of it left cached, without
    reading any media (#1229): its shots (``shots.json``), its look and face scans when there are any, its hand marks
    and cover, and in the clean framing its clean windows (``find_clean_windows``, or an earlier plan's scan, is
    needed first); in the other framings its caption and logo scans when there are any (none: nothing is covered, as
    a plan made without OCR)."""
    source = next((item for item in spec.sources if item.id == source_id), None)
    if source is None:
        raise DocuError(f"Không có nguồn {source_id}")
    context = _saved(context_path(run_dir, source_id))
    try:
        duration = float(context["duration"])
    except (KeyError, TypeError, ValueError) as error:
        raise DocuError(f"Chưa có ngữ cảnh của nguồn {source_id}: thêm lại nguồn bằng add_sources") from error
    if source.kind == "screen":
        return _entry(matcher.Source(source_id, duration, ()), dict(SCREEN_FRAMING), "screen", None, None)
    folder = context_path(run_dir, source_id)
    cuts = tuple(_source_cuts(run_dir, source_id))
    found_still = stills.info(run_dir, source_id) if source.kind == "still" else None
    still = (int(found_still["size"][0]), int(found_still["size"][1])) if found_still is not None else None
    scan = look.load(folder.with_name(LOOK_SCAN))
    hand = load_subjects(run_dir).get(source_id, {})
    faced = faces.load(folder.with_name(FACE_SCAN))
    if isinstance(hand.get("people"), list):
        people = tuple((float(a), float(b)) for a, b in hand["people"])
    else:
        people = tuple(faces.person_spans(faced)) if faced is not None else ()
    # What an earlier frame scan of it found (ADR-0076): none is made here.
    banned, marks_found = (source_ingest(run_dir, source_id, source.video, duration, cuts, None)
                           if source.kind == "video" else ([], []))
    nc = source_id in nc_ids(spec)
    looks: dict[str, dict[str, Any]] = {}
    if preset == "clean":
        saved = _saved(folder.with_name(CLEAN_WINDOWS))
        if not isinstance(saved, dict) or not isinstance(saved.get("windows"), list):
            raise DocuError(f"Nguồn {source_id} chưa được dò chữ cho khung sạch: gọi find_clean_windows "
                            f"{{source_id: \"{source_id}\"}} trước, rồi chọn start trong các cửa sổ sạch của nó")
        found = load_clean_windows(run_dir, source_id)
        side = saved.get("source") if isinstance(saved.get("source"), list) and len(saved["source"]) == 2 else [None, None]
        size = [int(side[0]), int(side[1])] if side[0] and side[1] else None
        _looked(source_id, scan, size, [(float(a), float(b), [float(x), float(y), float(w)]) for a, b, _zoom, x, y, w in found],
                looks)
        seen = tuple(ingest.faces_in_view(faced, found))
        built = matcher.Source(source_id, duration, cuts, safezone.is_portrait(size), usable=bool(found), people=people,
                               faces=seen, banned=tuple(ingest.union(banned)))
        return _entry(built, _clean_framing(found, size), source.kind, still, looks.get(source_id),
                      ingest_entry(banned, marks_found, seen, nc, physical_spans(run_dir, source_id)))
    band, size, logos, texts = None, None, [], []
    if source.kind != "still":
        captions = _saved(folder.with_name("captions.json"))
        if isinstance(captions, dict):
            try:
                band = safezone.Band(**captions["band"]) if isinstance(captions.get("band"), dict) else None
            except TypeError:
                band = None
            frame = captions.get("frame_size")
            size = tuple(frame) if isinstance(frame, list) and len(frame) == 2 else None
        marks_saved = _saved(folder.with_name("logos.json"))
        if isinstance(marks_saved, dict) and isinstance(marks_saved.get("logos"), list) and isinstance(marks_saved.get("text_spans"), list):
            logos, texts = marks_saved["logos"], marks_saved["text_spans"]
    edit = load_cover_edits(run_dir).get(source_id)
    if edit is not None:
        band, logos = _checked_band(edit.get("band")), _checked_logos(edit.get("logos", []))
    framed = safezone.frame_logos(band, logos, preset)
    portrait = safezone.is_portrait(size)
    marks = safezone.watermark_state(framed, logos, texts, duration)
    framing = {"band": band.__dict__ if band else None, **framed.to_dict(), "frame_size": list(size) if size else None,
               "portrait": portrait, "logos": logos, "text_spans": texts, **marks}
    across = [0.0, 0.0, 1.0 / max(1.0, float(framed.zoom))]
    _looked(source_id, scan, None, [(a, b, across) for a, b in matcher.Source(source_id, duration, cuts).windows], looks)
    seen = tuple(ingest.faces_in_view(faced))
    built = matcher.Source(source_id, duration, cuts, portrait, tuple((a, b) for a, b in texts), (), marks["heavy_watermark"],
                           marks["usable"], people=people, faces=seen, banned=tuple(ingest.union(banned)))
    return _entry(built, framing, source.kind, still, looks.get(source_id), ingest_entry(banned, [], seen, nc))


def ensure_sources(run_dir: Path, plan: dict[str, Any], source_ids: Iterable[Any], spec: Spec | None = None, *,
                   strict: bool = True) -> list[str]:
    """Append to ``plan["sources"]`` the entry (``source_entry``) of each project source in ``source_ids`` the plan
    does not list yet, and return their ids (#1229): a source added after planning can then be cut in, rendered and
    checked without a new plan, which would change a picture already checked frame by frame. The entries already
    there are never touched, and ``plan`` changes only when every entry could be built (the caller writes it). A source
    the project does not have is refused (``strict``) or left for the caller to refuse."""
    have = {item.get("id") for item in plan.get("sources", []) if isinstance(item, dict)}
    missing = list(dict.fromkeys(item for item in source_ids if isinstance(item, str) and item and item not in have))
    if not missing:
        return []
    spec = spec or load_spec(spec_path(run_dir))
    known = {source.id for source in spec.sources}
    if strict and any(source_id not in known for source_id in missing):
        raise DocuError(f"Không có nguồn {next(source_id for source_id in missing if source_id not in known)}")
    missing = [source_id for source_id in missing if source_id in known]
    preset = plan.get("cinematic_framing_preset") or spec.cinematic_framing_preset
    entries = [source_entry(run_dir, spec, source_id, preset) for source_id in missing]
    plan.setdefault("sources", []).extend(entries)
    return missing


def shown_source(piece: dict[str, Any], graphics: Any) -> Any:
    """The project source a slice shows: a footage slice's or a CTA insert's own (#1223), or the source of a data
    slide's blurred backdrop (``graphics[ref]["backdrop"]``). EN 14 (#1299): src_31 showed only behind slide
    info_02 and was left out of the credits. None for a map or route, which is drawn on satellite imagery, and for a
    slide without a backdrop."""
    kind = piece.get("kind")
    if kind in (None, "cta"):
        return piece.get("source_id")
    if kind != "infographic" or not isinstance(graphics, dict):
        return None
    graphic = graphics.get(str(piece.get("ref")))
    backdrop = graphic.get("backdrop") if isinstance(graphic, dict) else None
    return backdrop.get("source_id") if isinstance(backdrop, dict) else None


def nc_sources(spec: Spec, plan: dict[str, Any]) -> list[dict[str, Any]]:
    """The project sources whose licence forbids commercial use (``archives.noncommercial``, #1229) that the plan's
    pictures show, each with its licence and the slices showing it ("scene_id:index"). That includes a CTA insert,
    and a data slide drawn over the source's footage (``shown_source``)."""
    licences = {source.id: (source.credit or {}).get("licence") for source in spec.sources if isinstance(source.credit, dict)}
    flagged = {source_id: licence for source_id, licence in licences.items() if archives.noncommercial(licence)}
    found: dict[str, list[str]] = {}
    graphics = plan.get("graphics") if isinstance(plan, dict) else None
    for scene in plan.get("scenes", []) if isinstance(plan, dict) else []:
        for index, piece in enumerate(scene.get("slices", []) if isinstance(scene, dict) else []):
            source_id = shown_source(piece, graphics) if isinstance(piece, dict) else None
            if isinstance(source_id, str) and source_id in flagged:
                found.setdefault(source_id, []).append(f"{scene.get('scene_id')}:{index}")
    return [{"source_id": source_id, "licence": licence_name(flagged[source_id]), "slices": found[source_id]}
            for source_id in sorted(found)]


def licence_name(licence: Any) -> str | None:
    """A credit's licence name (``{name, url}``, or a bare name)."""
    name = licence.get("name") if isinstance(licence, dict) else licence
    return name.strip() or None if isinstance(name, str) else None


def reframe(run_dir: Path, preset: str) -> dict[str, Any]:
    """Change the project's framing; the plan's slices, hand edits and scans stay, only each source's framing is redone."""
    if preset not in FRAMING_PRESETS:
        raise DocuError("Khung hình không hợp lệ")
    path = spec_path(run_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise DocuError("Không đọc được spec.json của phim tài liệu") from error
    raw["cinematic_framing_preset"] = preset
    write_json(path, raw)
    load_spec(path)
    plan_path = run_dir / PLAN
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"framing": preset, "plan": False, "warnings": []}
    for source in plan["sources"]:
        saved = source.get("framing") or {}
        band = safezone.Band(**saved["band"]) if saved.get("band") else None
        source["framing"] = {**saved, **safezone.frame_logos(band, saved.get("logos") or [], preset).to_dict()}
    was = plan.get("cinematic_framing_preset")
    plan["cinematic_framing_preset"] = preset
    others = [note for note in plan.get("warnings", []) if not note.startswith("Phụ đề gốc của") and "là video dọc" not in note]
    plan["warnings"] = source_warnings(plan["sources"], preset) + others
    write_json(plan_path, plan)
    result = {"framing": preset, "plan": True, "warnings": plan["warnings"],
              "sources": [{"source_id": source["id"], "clear": source["framing"]["clear"]} for source in plan["sources"]]}
    if (preset == "clean") != (was == "clean"):
        # The clean framing picks footage by its text-free windows, the others by covers: only a new plan matches it.
        result["replan"] = True
        result["note"] = "Hãy lập lại kế hoạch (plan_visuals) để chọn lại cảnh theo khung mới; các lát cắt chọn tay được giữ"
    return result


COVER_EDITS = "cover_edits.json"


def load_cover_edits(run_dir: Path) -> dict[str, dict[str, Any]]:
    """Per-source caption band and logo boxes set by hand in Chỉnh sửa (#520); they win over the scans."""
    try:
        value = json.loads((work_dir(run_dir) / COVER_EDITS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    edits = value.get("sources") if isinstance(value, dict) else None
    return {key: edit for key, edit in edits.items() if isinstance(edit, dict)} if isinstance(edits, dict) else {}


def _checked_band(band: Any) -> safezone.Band | None:
    if band is None:
        return None
    if not isinstance(band, dict) or not all(isinstance(band.get(key), (int, float)) for key in ("top", "bottom")):
        raise DocuError("Dải che không hợp lệ")
    top, bottom = float(band["top"]), float(band["bottom"])
    if not 0.0 <= top < bottom <= 1.0 or bottom - top < 0.01:
        raise DocuError("Dải che phải nằm trong khung hình, mép trên cao hơn mép dưới")
    return safezone.Band(round(top, 4), round(bottom, 4), float(band.get("share", 1.0)) if isinstance(band.get("share"), (int, float)) else 1.0)


def _checked_logos(logos: Any) -> list[list[float]]:
    if not isinstance(logos, list) or len(logos) > 16:
        raise DocuError("Danh sách logo không hợp lệ")
    result = []
    for logo in logos:
        if (not isinstance(logo, (list, tuple)) or len(logo) != 4 or not all(isinstance(part, (int, float)) for part in logo)):
            raise DocuError("Vùng logo không hợp lệ")
        x, y, w, h = (float(part) for part in logo)
        if not (0 <= x and 0 <= y and w >= 0.01 and h >= 0.01 and x + w <= 1.000001 and y + h <= 1.000001):
            raise DocuError("Vùng logo phải nằm trong khung hình")
        result.append([round(x, 4), round(y, 4), round(w, 4), round(h, 4)])
    return result


def _apply_cover(source: dict[str, Any], band: safezone.Band | None, logos: list[list[float]], preset: str) -> None:
    saved = source.get("framing") or {}
    source["framing"] = {**saved, "band": band.__dict__ if band else None, **safezone.frame_logos(band, logos, preset).to_dict(),
                         "logos": logos, "cover_edited": True}


def set_cover(run_dir: Path, source_id: str, band: Any, logos: Any) -> dict[str, Any]:
    """Set one source's caption band (None: no cover) and logo boxes by hand; kept across re-planning, applied on the next render."""
    checked_band, checked_logos = _checked_band(band), _checked_logos(logos)
    spec = load_spec(spec_path(run_dir))
    if source_id not in {source.id for source in spec.sources}:
        raise DocuError("Không có nguồn này trong phim tài liệu")
    edits = load_cover_edits(run_dir)
    edits[source_id] = {"band": checked_band.__dict__ if checked_band else None, "logos": checked_logos}
    write_json(work_dir(run_dir) / COVER_EDITS, {"schema_version": 1, "sources": edits})
    plan_path = run_dir / PLAN
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"plan": False, "warnings": []}
    preset = plan.get("cinematic_framing_preset") or spec.cinematic_framing_preset
    for source in plan["sources"]:
        if source.get("id") == source_id:
            _apply_cover(source, checked_band, checked_logos, preset)
    others = [note for note in plan.get("warnings", []) if not note.startswith("Phụ đề gốc của") and "là video dọc" not in note]
    plan["warnings"] = source_warnings(plan["sources"], preset) + others
    write_json(plan_path, plan)
    return {"plan": True, "warnings": plan["warnings"]}


# Cuts edited by hand in Chỉnh sửa (#630): the shortest a trimmed cut may get, and what a piece carries over
# from the plan only while it still shows the planned footage.
MIN_CUT = 0.5
MAX_CUTS = 400
PLANNED_KEYS = ("kind", "ref", "reused", "variation", "crossed", "flags", "motion", "speed", "step")
GENERATED_KINDS = ("map", "infographic")


def cover_framing(saved: dict[str, Any], cover: dict[str, Any] | None, preset: str) -> dict[str, Any]:
    """A source's framing with one cut's own caption band and logo boxes (#630); the source's when it has none."""
    if not isinstance(cover, dict):
        return saved
    band = cover.get("band")
    checked = safezone.Band(float(band["top"]), float(band["bottom"]), float(band.get("share", 1.0))) if isinstance(band, dict) else None
    logos = [list(logo) for logo in cover.get("logos") or []]
    return {**saved, "band": checked.__dict__ if checked else None, **safezone.frame_logos(checked, logos, preset).to_dict(), "logos": logos}


def _checked_cover(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise DocuError("Vùng che của lát cắt không hợp lệ")
    band = _checked_band(value.get("band"))
    return {"band": band.__dict__ if band else None, "logos": _checked_logos(value.get("logos") or [])}


def _edited_scene(scene: dict[str, Any], items: Any, originals: dict[tuple[str, int], dict[str, Any]],
                  durations: dict[str, float]) -> list[dict[str, Any]]:
    """One scene's cuts as edited: they tile the scene (its narration timing stays), each inside its source."""
    if not isinstance(items, list) or not items or len(items) > MAX_CUTS:
        raise DocuError(f"Cảnh {scene['scene_id']} cần ít nhất một lát cắt")
    begin, finish = float(scene["start"]), float(scene["end"])
    ats: list[float] = []
    for item in items:
        at = item.get("at") if isinstance(item, dict) else None
        if not isinstance(at, (int, float)):
            raise DocuError("Lát cắt thiếu thời điểm bắt đầu")
        ats.append(float(at))
    # The first cut starts with the scene, whatever the editor rounded.
    if abs(ats[0] - begin) > 0.05:
        raise DocuError(f"Lát cắt đầu của cảnh {scene['scene_id']} phải bắt đầu cùng cảnh")
    ats[0] = begin
    ends = ats[1:] + [finish]
    pieces: list[dict[str, Any]] = []
    for item, at, end in zip(items, ats, ends):
        length = round(end - at, 3)
        if length < MIN_CUT - 1e-6:
            raise DocuError(f"Mỗi lát cắt cần dài ít nhất {MIN_CUT} giây")
        source_id = item.get("source_id")
        origin = item.get("from")
        planned = originals.get((str(origin[0]), int(origin[1]))) if (isinstance(origin, list) and len(origin) == 2
                                                                      and isinstance(origin[1], int)) else None
        if (planned and planned.get("kind") in GENERATED_KINDS and source_id == planned.get("source_id")
                and isinstance(item.get("start"), (int, float)) and abs(float(planned.get("start", 0.0)) - float(item["start"])) < 2e-3):
            # A generated picture kept where the plan drew it (the satellite map may have no footage, so no source): it
            # takes this cut's place and length (ADR-0062; before, {"planned": i} on the map failed).
            first = float(planned.get("start", 0.0))
            piece = {"source_id": source_id or "", "start": round(first, 3), "end": round(first + length, 3), "at": round(at, 3),
                     "duration": length, "tier": planned.get("tier", 0)}
            piece.update({key: planned[key] for key in PLANNED_KEYS if key in planned})
            pieces.append(piece)
            continue
        if source_id not in durations:
            raise DocuError(f"Không có nguồn {source_id}")
        start = item.get("start")
        if not isinstance(start, (int, float)) or start < 0:
            raise DocuError("Điểm bắt đầu trong video nguồn không hợp lệ")
        same = bool(planned and planned.get("source_id") == source_id and abs(float(planned.get("start", -1)) - float(start)) < 2e-3)
        # Its own speed (#1201), else the planned one while it shows the planned footage (a tutorial step's).
        speed = checked_speed(item["speed"]) if item.get("speed") is not None else (planned.get("speed") if same else None)
        # A tutorial step keeps the range it was given and holds its last frame: a planned one while it is not given
        # another speed, or one kept in a hand-cut scene.
        if item.get("step") and isinstance(item.get("end"), (int, float)) and speed is not None:
            kept: float | None = float(item["end"]) - float(start)
        elif same and planned.get("step") and item.get("speed") is None:
            kept = float(planned["end"]) - float(planned["start"])
        else:
            kept = None
        step = kept is not None
        # A sped-up cut reads more of its source.
        reads = round(min(kept, length * float(speed)), 3) if kept is not None and speed is not None else \
            round(length * float(speed or 1.0), 3)
        if reads > durations[source_id] + 1e-3:
            raise DocuError(f"Video {source_id} ngắn hơn lát cắt ({reads:.1f} s nguồn)")
        # A cut that grew past the end of its footage starts earlier instead.
        start = round(max(0.0, min(float(start), durations[source_id] - reads)), 3)
        piece: dict[str, Any] = {"source_id": source_id, "start": start, "end": round(start + reads, 3), "at": round(at, 3),
                                 "duration": length, "tier": -1}
        if planned and planned.get("source_id") == source_id and abs(float(planned.get("start", -1)) - start) < 2e-3:
            # Still the planned footage: it keeps how it was planned (a map, a data slide, a repeat's other crop).
            piece["tier"] = planned.get("tier", 0)
            piece.update({key: planned[key] for key in PLANNED_KEYS if key in planned and key not in ("speed", "step")})
            if planned.get("crop") and item.get("crop") is None:
                piece["crop"] = planned["crop"]
        if speed is not None:
            piece["speed"] = speed
        if step:
            piece["step"] = True
        cover = _checked_cover(item.get("cover"))
        if cover is not None:
            piece["cover"] = cover
        crop = clean.checked_crop(item.get("crop"))
        if crop is not None:
            # Its own text-free window of the source (ADR-0062): no cover is drawn on it.
            piece["crop"] = crop
            piece.pop("cover", None)
        if item.get("motion") is not None:
            # Its own motion (ADR-0071): a still's Ken Burns move, or a video's focus zoom.
            try:
                piece["motion"] = motion.checked(item["motion"])
            except motion.MotionError as error:
                raise DocuError(str(error)) from error
        pieces.append(piece)
    return pieces


def edit_slices(run_dir: Path, request: Any) -> dict[str, Any]:
    """Save the cuts edited in Chỉnh sửa (#630): trimmed, swapped, removed, replaced, each with its own cover.

    ``request`` is ``{"scenes": [{"scene_id", "slices": [{"from": [scene_id, index] | null, "source_id", "start",
    "at", "cover": {"band", "logos"} | null}]}]}``; only the scenes it names change. The next render uses them and
    a new plan keeps them while the scene's narration timing is the same.
    """
    scenes_in = request.get("scenes") if isinstance(request, dict) else None
    if not isinstance(scenes_in, list) or not scenes_in:
        raise DocuError("Không có lát cắt nào để lưu")
    plan_path = run_dir / PLAN
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise DocuError("Dự án chưa có kế hoạch hình ảnh") from error
    # A cut on a source added after planning (#1229) gets that source's plan entry first; an unknown one is refused.
    added = ensure_sources(run_dir, plan, [item.get("source_id") for raw in scenes_in if isinstance(raw, dict)
                                           and isinstance(raw.get("slices"), list) for item in raw["slices"] if isinstance(item, dict)],
                           strict=False)
    durations = {source["id"]: float(source["duration"]) for source in plan["sources"]}
    scenes = {scene["scene_id"]: scene for scene in plan["scenes"]}
    originals = {(scene["scene_id"], index): dict(piece) for scene in plan["scenes"] for index, piece in enumerate(scene["slices"])}
    edited: dict[str, list[dict[str, Any]]] = {}
    for raw in scenes_in:
        scene_id = raw.get("scene_id") if isinstance(raw, dict) else None
        if scene_id not in scenes or scene_id in edited:
            raise DocuError(f"Không có cảnh {scene_id} trong kế hoạch hình ảnh")
        edited[scene_id] = _edited_scene(scenes[scene_id], raw.get("slices"), originals, durations)
    graphics = plan.get("graphics") if isinstance(plan.get("graphics"), dict) else {}
    for pieces in edited.values():
        for piece in pieces:
            if piece.get("kind") and str(piece.get("ref")) not in graphics:
                for key in PLANNED_KEYS:
                    piece.pop(key, None)
    for scene_id, pieces in edited.items():
        scenes[scene_id]["slices"] = pieces
    refresh_flow(run_dir, plan)
    write_json(plan_path, plan)
    saved = load_overrides(run_dir)
    if saved["script_sha256"] != plan.get("script_sha256"):
        saved = {"schema_version": 1, "script_sha256": plan.get("script_sha256"), "slices": {}, "scenes": {}, "motions": {}}
    cuts = saved.get("scenes") if isinstance(saved.get("scenes"), dict) else {}
    for scene_id, pieces in edited.items():
        # The whole scene as cut by hand wins over single replaced slices (and their motions) in it.
        saved["slices"].pop(scene_id, None)
        saved["motions"].pop(scene_id, None)
        cuts[scene_id] = {"start": scenes[scene_id]["start"], "end": scenes[scene_id]["end"], "slices": pieces}
    saved["scenes"] = cuts
    write_json(work_dir(run_dir) / OVERRIDES, saved)
    return {"scenes": len(edited), "slices": sum(len(scene["slices"]) for scene in plan["scenes"]),
            **({"sources_added": added} if added else {})}


def reset_cuts(run_dir: Path, scene_ids: list[str] | None = None) -> int:
    """Forget hand edits (replaced slices and hand-cut scenes) of ``scene_ids`` (every scene: None), so the next plan cuts
    them again. Returns how many scenes had one."""
    saved = load_overrides(run_dir)
    touched = set(saved["slices"]) | set(saved["scenes"]) | set(saved["motions"])
    chosen = touched if scene_ids is None else touched & set(scene_ids)
    for scene_id in chosen:
        saved["slices"].pop(scene_id, None)
        saved["scenes"].pop(scene_id, None)
        saved["motions"].pop(scene_id, None)
    if chosen:
        write_json(work_dir(run_dir) / OVERRIDES, saved)
    return len(chosen)


def load_pacing(run_dir: Path) -> dict[str, Any]:
    """Per-chapter longest slice and the Ken Burns strength, as set over MCP; defaults when absent."""
    try:
        value = json.loads((work_dir(run_dir) / PACING).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        value = {}
    paces = value.get("max_slice") if isinstance(value, dict) and isinstance(value.get("max_slice"), dict) else {}
    paces = {chapter: float(seconds) for chapter, seconds in paces.items()
             if isinstance(seconds, (int, float)) and MIN_PACE <= seconds <= MAX_PACE}
    burns = value.get("ken_burns") if isinstance(value, dict) else None
    return {"max_slice": paces, "ken_burns": float(burns) if isinstance(burns, (int, float)) and 0 <= burns <= 0.1 else None}


def _scenes(script: dict[str, Any], timeline: dict[str, Any], paces: dict[str, float] | None = None,
            subjects: subject.Subjects | None = None, source_ids: tuple[str, ...] = (), language: str = "en"
            ) -> list[matcher.Scene]:
    by_id = {scene["scene_id"]: scene for chapter in script["chapters"] for scene in chapter["scenes"]}
    paces = paces or {}
    result = []
    for index, timed in enumerate(timeline["scenes"]):
        scene = by_id.get(timed["scene_id"], {})
        cited = tuple(matcher.Ref(ref["source_id"], float(ref["start"]), float(ref["end"])) for ref in scene.get("matched_source_refs", []))
        pace = paces.get(timed.get("chapter_type"), matcher.MAX_SLICE)
        tags = [tag for tag in scene.get("visual_search_tags") or [] if isinstance(tag, str)]
        terms = keywords.scene_terms(tags, str(scene.get("narration_text") or ""))
        classes: tuple[tuple[str, int, int], ...] = ()
        people_ok = heads_ok = False
        if subjects is not None:
            scene_id = timed["scene_id"]
            classes = tuple((source_id, subjects.subject(scene_id, source_id), subjects.similarity.get((scene_id, source_id), 0))
                            for source_id in source_ids)
            people_ok = subjects.people.get(scene_id, False)
            heads_ok = subjects.heads.get(scene_id, False)
        result.append(matcher.Scene(timed["scene_id"], float(timed["start"]), float(timed["slot_end"]), cited, pace, terms,
                                    _hold(timeline["scenes"], index), subjects=classes, people_ok=people_ok,
                                    heads_ok=heads_ok, spec=spec_spans(timed.get("sentences"), language)))
    if result:
        # The film starts with the first picture, not with the first word.
        result[0] = replace(result[0], start=0.0)
    return result


def with_labels(scenes: list[matcher.Scene], script: dict[str, Any], timeline: dict[str, Any],
                cold: dict[str, Any] | None) -> list[matcher.Scene]:
    """``scenes`` with their lower thirds' windows (#1285, ``labels.windows``), after the cold open's cut: the matcher
    fills them from the cited sources first."""
    try:
        opening = float(cold["length"]) if isinstance(cold, dict) else 0.0
    except (KeyError, TypeError, ValueError):
        opening = 0.0
    found = labels.windows(script, timeline, opening)
    return [replace(scene, label=found[scene.scene_id]) if scene.scene_id in found else scene for scene in scenes]


def variety(plan: dict[str, Any], sources: dict[str, matcher.Source], spec: list[tuple[float, float]]) -> dict[str, Any]:
    """Each footage slice's tagged shot size (``size``) and the film's picture variety (#1254): how much of the
    picture is tagged, aerial and water-only aerial, the longest aerial run, and the spec sentences."""
    total = tagged = aerial = water = 0.0
    run_seconds = run_shots = longest_seconds = longest_shots = 0.0
    pieces = sorted((piece for scene in plan["scenes"] for piece in scene["slices"]), key=lambda piece: piece["at"])
    previous: dict[str, Any] | None = None
    for piece in pieces:
        length = float(piece["duration"])
        total += length
        source = sources.get(piece["source_id"]) if not piece.get("kind") else None
        size = source.size(piece["start"], piece["end"]) if source is not None else ""
        if size:
            piece["size"] = size
            tagged += length
        if size in matcher.AERIAL:
            aerial += length
            water += length if size == "aerial_water" else 0.0
            continued = (previous is not None and previous["source_id"] == piece["source_id"]
                         and abs(float(previous["end"]) - float(piece["start"])) <= matcher.JOIN)
            run_seconds += length
            run_shots += 0 if continued and run_shots else 1
            longest_seconds, longest_shots = max(longest_seconds, run_seconds), max(longest_shots, run_shots)
        else:
            run_seconds = run_shots = 0.0
        previous = piece
    share = (lambda part: round(part / total, 3) if total else 0.0)
    return {"tagged_share": share(tagged), "aerial_share": share(aerial), "water_share": share(water),
            "longest_aerial_run": {"seconds": round(longest_seconds, 1), "shots": int(longest_shots)},
            "spec_sentences": len(spec)}


def _hold(timed: list[dict[str, Any]], index: int) -> str:
    """A held 5–6 s shot opens the hook and the engineering act and closes the verdict (Tier-3 pacing)."""
    kind = timed[index].get("chapter_type")
    before = timed[index - 1].get("chapter_type") if index else None
    after = timed[index + 1].get("chapter_type") if index + 1 < len(timed) else None
    if kind in ("HOOK", "ENGINEERING_SOLUTION") and before != kind:
        return "first"
    if kind == "CRITICAL_EVALUATION" and after != kind:
        return "last"
    return ""


# The cold open (#1257): a take this long at most, from the hook's footage, moving at least matcher.PAN frame widths a
# second, and a first scene long enough for it and two slices after it. A shorter first scene keeps one slice after the
# take, shortened down to COLD_OPEN_LENGTH[0] (the Fehmarnbelt film, 2026-12-12: a 5.3 s first scene had no cold open).
COLD_OPEN_NONE = ("Không có cảnh mở đầu (cold_open auto): cảnh quay của phần mở đầu không có đoạn sạch, không quay từ "
                  "trên cao, đủ 3 s và có chuyển động máy; gắn cỡ cảnh (set_shot_sizes) hoặc chọn cảnh bằng "
                  "{source_id, start, length}")
COLD_OPEN_SOURCE = "Không có cảnh mở đầu: {source} không phải nguồn video trong kế hoạch, hoặc đoạn {start}–{end} s vượt quá nguồn"
COLD_OPEN_SHORT = "Không có cảnh mở đầu: cảnh đầu phim chỉ dài {slot:.1f} s, cần ít nhất {need:.1f} s"
COLD_OPEN_SHORTENED = ("Cảnh mở đầu rút còn {length:.1f} s (chọn {chosen:.1f} s) và chỉ một lát cắt sau nó: cảnh đầu phim chỉ dài "
                       "{slot:.1f} s")


def _motion(source: matcher.Source, start: float, end: float) -> float:
    """The median camera motion over [start, end] (frame widths a second, the look scan's), 0 without samples."""
    found = sorted(math.hypot(dx, dy) for t, dx, dy in source.motion if start <= t <= end)
    return found[len(found) // 2] if found else 0.0


def cold_open(choice: Any, script: dict[str, Any], scenes: list[matcher.Scene], sources: dict[str, matcher.Source],
              kinds: dict[str, str]) -> tuple[dict[str, Any] | None, list[str]]:
    """The take the film opens on (#1257, plan option ``cold_open``) and the warnings when there is none: ``auto`` picks
    among the hook's cited footage the clean non-aerial take of 3-5 s (widened to its shot) with the most camera motion,
    tagged sizes first; a {source_id, start, length} is taken as given."""
    if choice in (None, "off") or not scenes:
        return None, []
    if isinstance(choice, dict):
        source = sources.get(choice["source_id"])
        start, length = float(choice["start"]), float(choice["length"])
        if source is None or kinds.get(source.id, "video") != "video" or start + length > source.duration + 1e-6:
            return None, [COLD_OPEN_SOURCE.format(source=choice["source_id"], start=f"{start:g}", end=f"{start + length:g}")]
        take = {"source_id": source.id, "start": round(start, 3), "length": round(length, 3), "how": "given"}
    else:
        hook = {scene["scene_id"] for chapter in script.get("chapters", []) if chapter.get("chapter_type") == "HOOK"
                for scene in chapter.get("scenes", [])}
        best: tuple[tuple[bool, float], dict[str, Any]] | None = None
        for scene in scenes:
            if scene.scene_id not in hook:
                continue
            for ref in scene.refs:
                source = sources.get(ref.source_id)
                if source is None or kinds.get(source.id, "video") != "video":
                    continue
                for low, high in source.windows:
                    if high <= ref.start or low >= ref.end or high - low < planopts.COLD_OPEN_LENGTH[0] - 1e-9:
                        continue
                    length = min(planopts.COLD_OPEN_LENGTH[1], high - low)
                    middle = (max(low, ref.start) + min(high, ref.end)) / 2
                    start = min(max(low, middle - length / 2), high - length)
                    end = start + length
                    size = source.size(start, end)
                    if (size in matcher.AERIAL or source.is_soft(start, end) or source.shows_banned(start, end)
                            or source.shows_people(start, end) or source.shows_faces(start, end)
                            or source.shows_text(start, end)):
                        continue
                    moving = _motion(source, start, end)
                    if moving < matcher.PAN:
                        continue
                    key = (bool(size), moving)
                    if best is None or key > best[0]:
                        best = (key, {"source_id": source.id, "start": round(start, 3), "length": round(length, 3),
                                      "how": "auto"})
        if best is None:
            return None, [COLD_OPEN_NONE]
        take = best[1]
    source = sources[take["source_id"]]
    minimum = matcher.shortest(scenes[0].max_slice)
    slot = scenes[0].end - scenes[0].start
    notes: list[str] = []
    if slot < take["length"] + 2 * minimum - 1e-9:
        # One slice after the take, the take no longer than leaves room for it (a sub-stretch of a checked take).
        length = round(min(take["length"], slot - minimum), 3)
        if length < planopts.COLD_OPEN_LENGTH[0] - 1e-9:
            return None, [COLD_OPEN_SHORT.format(slot=slot, need=planopts.COLD_OPEN_LENGTH[0] + minimum)]
        if length < take["length"] - 1e-9:
            notes.append(COLD_OPEN_SHORTENED.format(length=length, chosen=take["length"], slot=slot))
            take["length"] = length
    end = take["start"] + take["length"]
    take.update({"size": source.size(take["start"], end) or None, "motion": round(_motion(source, take["start"], end), 3)})
    return take, notes


def add_graphics(scenes: list[matcher.Scene], script: dict[str, Any], timeline: dict[str, Any], place: dict[str, Any] | None,
                 *, language: str = "en", options: dict[str, Any] | None = None,
                 cold: dict[str, Any] | None = None) -> tuple[list[matcher.Scene], dict[str, dict[str, Any]]]:
    """Reserve the script's route maps (``routemap.select``), the satellite fly-in and the data slides (the script's
    charts first, ``infographic.select``) in the scenes' slots (Tier-3); {ref: what to draw}. A German film's maps and
    slides carry ``"language": "de"`` (#1184), so they are drawn in German. ``options`` are the project's plan options
    (#1202): how many routes and slides, card slides, the route look. ``cold`` (#1257, ``cold_open``) opens the first
    scene: everything placed in it moves after the take, and finds room in what is left of the slot."""
    options = options or planopts.DEFAULTS
    by_id = {scene["scene_id"]: (chapter.get("chapter_type"), scene) for chapter in script["chapters"] for scene in chapter["scenes"]}
    lead = float(cold["length"]) if cold and scenes else 0.0
    rows = []
    for index, planned in enumerate(scenes):
        chapter, scene = by_id.get(planned.scene_id, (None, {}))
        rows.append({"chapter_type": chapter, "on_screen_graphic": scene.get("on_screen_graphic"),
                     "narration_text": scene.get("narration_text"),
                     "slot": planned.end - planned.start - (lead if index == 0 else 0.0), "spec": len(planned.spec)})
    shift = (lambda index, offset: offset + (lead if index == 0 else 0.0))  # noqa: E731
    graphics: dict[str, dict[str, Any]] = {}
    inserts: dict[int, list[matcher.Insert]] = {}
    # The script's routes first (ADR-0070): each a "map" slice drawing a route_NN graphic.
    routes: list[int] = []
    for number, (index, route) in enumerate(routemap.select(rows, options["max_routes"]).items(), 1):
        spot = routemap.placement(rows[index]["slot"], matcher.shortest(scenes[index].max_slice))
        if spot is None:
            continue
        ref = f"route_{number:02d}"
        graphics[ref] = {**route, "scene_id": scenes[index].scene_id, **({"language": language} if language != "en" else {}),
                         **({"look": "chart"} if options["route_look"] == "chart" else {})}
        inserts.setdefault(index, []).append(matcher.Insert("map", shift(index, spot[0]), spot[1], ref))
        routes.append(index)
    # The fly-in never lands in a route's scene.
    map_index = mapgen.scene_for([dict(row, slot=0.0) if index in routes else row for index, row in enumerate(rows)],
                                 language) if place else None
    if map_index is not None:
        spot = mapgen.placement(rows[map_index]["slot"], matcher.shortest(scenes[map_index].max_slice))
        if spot is not None:
            graphics["map_01"] = {"kind": "map", **place, "scene_id": scenes[map_index].scene_id,
                                  **({"language": language} if language != "en" else {})}
            inserts.setdefault(map_index, []).append(matcher.Insert("map", shift(map_index, spot[0]), spot[1], "map_01"))
        else:
            map_index = None
    avoid = tuple(routes) + (() if map_index is None else (map_index,))
    for number, (index, slide) in enumerate(infographic.select(rows, avoid, language, most=options["max_slides"],
                                                               cards=options["card_slides"]).items(), 1):
        spot = infographic.placement(rows[index]["slot"], matcher.shortest(scenes[index].max_slice), slide["kind"])
        if spot is None:
            continue
        ref = f"info_{number:02d}"
        backdrop = scenes[index].refs[0] if scenes[index].refs else None
        graphics[ref] = {**slide, "scene_id": scenes[index].scene_id,
                         "backdrop": {"source_id": backdrop.source_id, "at": round((backdrop.start + backdrop.end) / 2, 3)} if backdrop else None}
        inserts.setdefault(index, []).append(matcher.Insert("infographic", shift(index, spot[0]), spot[1], ref,
                                                            backdrop.source_id if backdrop else ""))
    if lead:
        inserts.setdefault(0, []).insert(0, matcher.Insert(matcher.FOOTAGE, 0.0, lead, "", cold["source_id"], cold["start"]))
    result = [replace(scene, inserts=tuple(inserts[index])) if index in inserts else scene for index, scene in enumerate(scenes)]
    return result, graphics


def source_lines(context: dict[str, Any]) -> tuple[tuple[float, float, frozenset[str]], ...]:
    """Each source line's time and concepts, for the matcher's keyword ranking."""
    lines = []
    for segment in context.get("segments", []):
        if isinstance(segment, dict) and isinstance(segment.get("original_text"), str):
            try:
                start, end = float(segment["start"]), float(segment["end"])
            except (KeyError, TypeError, ValueError):
                continue
            found = keywords.concepts(segment["original_text"])
            if found:
                lines.append((start, end, found))
    return tuple(sorted(lines, key=lambda line: (line[0], line[1])))


def _people(run_dir: Path, source: Any, duration: float, hand: dict[str, dict[str, Any]], facer: Facer | None,
            cancelled: Callable[[], bool], status: Any, done: int, found: dict[str, dict[str, Any]],
            scans: dict[str, dict[str, Any]] | None = None) -> tuple[tuple[float, float], ...]:
    """The stretches of a source showing a presenter or an interviewee: marked by hand, else found by the face scan.
    The face scan itself goes to ``scans`` (for the faces in view, ADR-0076), the cached one too when hand marks win."""
    entry = hand.get(source.id, {})
    if isinstance(entry.get("people"), list):
        spans = tuple((float(a), float(b)) for a, b in entry["people"])
        found[source.id] = {"from": "hand", "spans": len(spans), "seconds": round(sum(b - a for a, b in spans), 1)}
        cached = faces.load(context_path(run_dir, source.id).with_name(FACE_SCAN))
        if scans is not None and cached is not None:
            scans[source.id] = cached
        return spans
    if facer is None:
        return ()
    status.write(done=done, message=f"Đang tìm người dẫn, phỏng vấn trong {source.id}…")
    scan = face_source(run_dir, source.id, source.video, duration, facer, cancelled)
    if scan is None:
        found[source.id] = {"from": "faces", "failed": True}
        return ()
    if scans is not None:
        scans[source.id] = scan
    spans = tuple(faces.person_spans(scan))
    found[source.id] = {"from": "faces", "spans": len(spans), "seconds": round(sum(b - a for a, b in spans), 1)}
    return spans


def _look(run_dir: Path, source: Any, duration: float, looker: Looker | None, cancelled: Callable[[], bool], status: Any,
          done: int, size: list[int] | None, windows: list[tuple[float, float, list[float] | None]],
          looks: dict[str, dict[str, Any]]) -> tuple[tuple[tuple[float, float], ...], tuple[tuple[float, float, float], ...]]:
    """Soft windows and motion of one source from its look scan (ADR-0064); none without a looker."""
    if looker is not None:
        status.write(done=done, message=f"Đang đo độ nét của {source.id}…")
    scan = look_source(run_dir, source.id, source.video, duration, looker, cancelled)
    return _looked(source.id, scan, size, windows, looks)


def _looked(source_id: str, scan: dict[str, Any] | None, size: list[int] | None,
            windows: list[tuple[float, float, list[float] | None]], looks: dict[str, dict[str, Any]]
            ) -> tuple[tuple[tuple[float, float], ...], tuple[tuple[float, float, float], ...]]:
    """What a look scan (or none) says of a source's windows: its soft ones, its motion and its plan ``look``."""
    # The source's own size: the clean scan's, else what the look scan decoded (the caption scan's is a small copy).
    size = size or (scan or {}).get("analysed")
    if scan is None and not size:
        return (), ()
    spans, found = soft_spans(scan, windows, size)
    looks[source_id] = {"baseline": (scan or {}).get("baseline"), "analysed": (scan or {}).get("analysed"),
                        "windows": len(windows), "soft_windows": len(found),
                        "soft_seconds": round(sum(item["end"] - item["start"] for item in found), 1), "soft": found[:200]}
    motion = tuple((float(s[0]), float(s[5]), float(s[6])) for s in (scan or {}).get("samples") or [] if len(s) >= 7)
    return tuple(spans), motion


REPAIR_KEPT = "no unused clean footage of this length is left"
# Why a slice asked for cannot be replaced by a repair (#1219).
REPAIR_SKIPPED = {"unknown": "Không có lát cắt này trong kế hoạch (inspect_timeline_state)",
                  "generated": "Hình tạo ra (bản đồ, lộ trình, slide số liệu), không phải cảnh quay",
                  "hand": "Lát chọn tay: đổi bằng replace_timeline_clip, hoặc trả về kế hoạch tự động (reset_scene_cuts)",
                  "source": "Nguồn ảnh tĩnh hoặc quay màn hình, không có cảnh khác để thay"}


def _repair(run_dir: Path, spec: Spec, script: dict[str, Any], timeline: dict[str, Any], sources: list[matcher.Source],
            windows_of: dict[str, list[list[float]]], redo: Any,
            entries: dict[str, dict[str, Any]] | None = None, excluded: set[str] | None = None) -> dict[str, Any]:
    """Replace the plan's slices ``redo`` names ([{scene_id, index}], #1215) with fresh clean footage of the same
    length, keeping every other slice as it is (``matcher.repair``). Only planned footage of a video source is replaced:
    a generated picture, a hand-picked slice, a still or a screen recording is left alone (``skipped``, with why). A
    slice nothing fresh fits is kept and reported: footage another slice shows is never used again.

    A replacement may show a source added after the plan (#1229): its entry (``entries``, as this run's scan made it,
    else ``source_entry``) is appended to the plan's ``sources`` and listed in ``sources_added``."""
    try:
        plan = json.loads((run_dir / PLAN).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise DocuError("Dự án chưa có kế hoạch hình ảnh: gọi plan_visuals trước") from error
    if not isinstance(plan, dict) or plan.get("script_sha256") != script.get("script_sha256"):
        raise DocuError("Kế hoạch hình ảnh đã cũ so với kịch bản: gọi plan_visuals trước")
    kinds = {source.id: source.kind for source in spec.sources}
    subjects = subjects_of(run_dir, spec, script)
    scenes = with_labels(_scenes(script, timeline, load_pacing(run_dir)["max_slice"], subjects,
                                 tuple(source.id for source in sources), spec.language), script, timeline, plan.get("cold_open"))
    placed: list[tuple[str, int, matcher.Slice]] = []
    by_key: dict[tuple[str, int], dict[str, Any]] = {}
    for scene in plan.get("scenes", []):
        for index, piece in enumerate(scene.get("slices", [])):
            try:
                start, end, at = float(piece["start"]), float(piece["end"]), float(piece.get("at") or 0.0)
            except (KeyError, TypeError, ValueError):
                continue
            placed.append((scene["scene_id"], index, matcher.Slice(str(piece.get("source_id") or ""), start, end, at,
                                                                   int(piece.get("tier") or 0),
                                                                   kind=str(piece.get("kind") or matcher.FOOTAGE))))
            by_key[(scene["scene_id"], index)] = piece
    wanted: list[tuple[str, int]] = []
    skipped: list[dict[str, Any]] = []
    for item in redo if isinstance(redo, list) else []:
        key = (item.get("scene_id"), item.get("index")) if isinstance(item, dict) else None
        piece = by_key.get(key) if key is not None and type(key[1]) is int else None
        why = ("unknown" if piece is None else "generated" if piece.get("kind") else "hand" if piece.get("tier") == -1
               else "source" if kinds.get(piece.get("source_id")) != "video" else None)
        if why is not None:
            where = {"scene_id": str(key[0])[:40], "index": key[1]} if key is not None else {"item": str(item)[:80]}
            if {**where, "reason": REPAIR_SKIPPED[why]} not in skipped:
                skipped.append({**where, "reason": REPAIR_SKIPPED[why]})
            continue
        if key not in wanted:
            wanted.append(key)
    found = matcher.repair(scenes, pool(sources, excluded if excluded is not None else nc_ids(spec)), placed, wanted)
    replaced, kept = [], []
    for key in wanted:
        piece = by_key[key]
        where = {"scene_id": key[0], "index": key[1], "at": piece.get("at")}
        old = {"source_id": piece["source_id"], "start": piece["start"], "end": piece["end"]}
        new = found.get(key)
        if new is None:
            kept.append({**where, **old, "reason": REPAIR_KEPT})
            continue
        for name in ("reused", "variation", "crossed", "flags", "crop", "motion", "step", "speed", "cover"):
            piece.pop(name, None)
        piece.update({"source_id": new.source_id, "start": new.start, "end": new.end, "tier": new.tier})
        if new.flags:
            piece["flags"] = list(new.flags)
        if new.reused:
            piece["reused"] = True
        crop = clean.window_crop(windows_of.get(new.source_id, []), new.start, new.end)
        if crop is not None:
            piece["crop"] = crop
        replaced.append({**where, "from": old, "to": {"source_id": new.source_id, "start": new.start, "end": new.end},
                         **({"flags": list(new.flags)} if new.flags else {})})
    have = {item.get("id") for item in plan.get("sources", []) if isinstance(item, dict)}
    added = list(dict.fromkeys(item["to"]["source_id"] for item in replaced if item["to"]["source_id"] not in have))
    if entries is not None and all(source_id in entries for source_id in added):
        plan.setdefault("sources", []).extend(entries[source_id] for source_id in added)
    else:
        ensure_sources(run_dir, plan, added, spec)
    plan["flow"] = continuity.analyse(plan, {source.id: source.cuts for source in sources})["summary"]
    write_json(run_dir / PLAN, plan)
    return {"replaced": replaced, "kept": kept, "skipped": skipped, **({"sources_added": added} if added else {})}


def run(run_dir: Path, spec: Spec, *, ffmpeg: Path, scanner: ScannerFactory | None, ocr_identity: dict[str, Any] | None,
        ffmpeg_runner: Callable = run_ffmpeg, looker: Looker | None = None, facer: Facer | None = None,
        repair: list[dict[str, Any]] | None = None, framer: Framer | None = None, by_hand: bool = False) -> dict[str, Any]:
    """Make the visual plan; with ``repair`` ([{scene_id, index}]) replace only those slices of the saved plan
    (``_repair``) and report them in the status's ``repair``. ``framer`` makes each video source's frame scan
    (``ingest``, ADR-0076): its banned stretches and marks are kept out of the plan. ``by_hand``: no footage is chosen,
    each scene has only its map and slides, for the hand cuts that follow (``mcp_tools.plan_from_cuts``)."""
    work = work_dir(run_dir) / "visual"
    work.mkdir(parents=True, exist_ok=True)
    cancel = work / "cancel"
    cancel.unlink(missing_ok=True)
    status = _Status(work / "status.json", len(spec.sources) * (3 if looker else 2) + 1, message="Đang chuẩn bị kế hoạch hình ảnh…")
    try:
        script = load_draft(script_path(run_dir))
        timeline_path = run_dir / TIMELINE
        try:
            timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise DocuError("Hãy tạo lời đọc trước khi lập kế hoạch hình ảnh") from error
        if timeline.get("script_sha256") != script.get("script_sha256"):
            raise DocuError("Lời đọc đã cũ so với kịch bản; hãy tạo lại lời đọc trước")
        contexts = load_contexts(run_dir, spec)
        sources: list[matcher.Source] = []
        framings: dict[str, dict[str, Any]] = {}
        warnings: list[str] = []
        done = 0
        clean_mode = spec.cinematic_framing_preset == "clean"
        if clean_mode and (scanner is None or ocr_identity is None):
            raise DocuError("Khung sạch cần model dò chữ (OCR) của DubFlow; hãy cài lại DubFlow hoặc chọn khung khác")
        blocks = load_blocks(run_dir) if clean_mode else {}
        windows_of: dict[str, list[list[float]]] = {}
        hand = load_subjects(run_dir)
        looks: dict[str, dict[str, Any]] = {}
        people_found: dict[str, dict[str, Any]] = {}
        face_scans: dict[str, dict[str, Any]] = {}
        ingested: dict[str, dict[str, Any] | None] = {}
        excluded = nc_ids(spec)
        if clean_mode:
            # Several sources' scans at once (ADR-0078); the loop below then reads them. A still has no frame scan.
            present = [source for source in spec.sources if source.kind != "screen" and source.video.is_file()]
            for stills_only in (False, True):
                group = [prescan.Item(source.id, source.video, float(contexts[source.id]["duration"]), text=True,
                                      people=not isinstance(hand.get(source.id, {}).get("people"), list))
                         for source in present if (source.kind == "still") is stills_only]
                warm_scans(run_dir, group, ffmpeg=ffmpeg, framer=None if stills_only else framer, facer=facer, looker=looker,
                           scanner=scanner, identity=ocr_identity, cancelled=cancel.exists, ffmpeg_runner=ffmpeg_runner,
                           progress=lambda count, of: status.write(done=0, message=f"Đang quét các nguồn cùng lúc: {count}/{of}…"))
        for source in spec.sources:
            if cancel.exists():
                raise Cancelled()
            if not source.video.is_file():
                raise DocuError(f"Không tìm thấy video của {source.id}: {source.video.name}")
            duration = float(contexts[source.id]["duration"])
            if source.kind == "screen":
                # A screen recording (#1201): its text is the content. No shot, caption, logo or clean-window scan: it
                # is shown whole, never cropped or covered.
                framings[source.id] = dict(SCREEN_FRAMING)
                sources.append(matcher.Source(source.id, duration, (), lines=source_lines(contexts[source.id]),
                                              clean=((0.0, duration),) if clean_mode else None))
                done += 2 if clean_mode else 1
                continue
            status.write(done=done, message=f"Đang tách cảnh {source.id}…")
            cuts = shots.detect(source.video, duration, context_path(run_dir, source.id).with_name("shots.json"),
                                ffmpeg=ffmpeg, run=ffmpeg_runner, cancelled=cancel.exists)
            done += 1
            banned: list[list[Any]] = []
            marks: list[list[float]] = []
            if source.kind == "video":
                if framer is not None:
                    status.write(done=done, message=f"Đang quét khung hình {source.id} (chớp, chuyển cảnh, logo)…")
                banned, marks = source_ingest(run_dir, source.id, source.video, duration, cuts, framer, cancel.exists)
            if clean_mode:
                status.write(done=done, message=f"Đang dò chữ trên toàn khung của {source.id}…")
                found, size = clean_source(run_dir, source.id, source.video, duration, list(cuts), ffmpeg=ffmpeg, scanner=scanner,
                                           identity=ocr_identity, blocked=blocks.get(source.id, []), cancelled=cancel.exists,
                                           marks=marks, banned=banned)
                done += 1
                windows_of[source.id] = found
                portrait = safezone.is_portrait(size)
                if portrait:
                    warnings.append(portrait_warning(source.id))
                cap = zoom_cap(run_dir)
                if not found:
                    warnings.append(no_clean_warning(source.id, cap, clean.zmax_for(*(size or (None, None)))))
                framings[source.id] = _clean_framing(found, size, cap)
                soft, motion = _look(run_dir, source, duration, looker, cancel.exists, status, done, size,
                                     [(float(a), float(b), [float(x), float(y), float(w)]) for a, b, _zoom, x, y, w in found], looks)
                done += 1 if looker else 0
                people = _people(run_dir, source, duration, hand, facer, cancel.exists, status, done, people_found, face_scans)
                seen = tuple(ingest.faces_in_view(face_scans.get(source.id), found))
                ingested[source.id] = ingest_entry(banned, marks, seen, source.id in excluded,
                                                   physical_spans(run_dir, source.id))
                sources.append(matcher.Source(source.id, duration, tuple(cuts), portrait, (), source_lines(contexts[source.id]),
                                              False, bool(found), clean=tuple((float(a), float(b)) for a, b, *_ in found),
                                              soft=soft, motion=motion, people=people, faces=seen,
                                              banned=tuple(ingest.union(banned))))
                continue
            band, size, logos, texts = None, None, [], []
            # The ingest marks are a crop's business (the clean framing); the other framings cover OCR'd logos only.
            # A still is drawn from its original picture with its own motion (ADR-0071): no caption band or logo to frame.
            if scanner is not None and ocr_identity is not None and source.kind != "still":
                status.write(done=done, message=f"Đang dò phụ đề gốc của {source.id}…")
                speech = [(float(s["start"]), float(s["end"])) for s in contexts[source.id]["segments"]]
                stat = source.video.stat()
                band, size = safezone.scan_band(source.video, duration=duration, speech=speech,
                                          cache=context_path(run_dir, source.id).with_name("captions.json"), scanner=scanner,
                                          identity={**ocr_identity, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns})
                status.write(done=done, message=f"Đang dò logo kênh trong {source.id}…")
                logos, texts = safezone.scan_frame_text(source.video, duration=duration, cache=context_path(run_dir, source.id).with_name("logos.json"),
                                            scanner=scanner, identity={**ocr_identity, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns},
                                                        band=band)
            done += 1
            edit = load_cover_edits(run_dir).get(source.id)
            if edit is not None:
                # A band or logos set by hand in Chỉnh sửa win over this scan (#520).
                band, logos = _checked_band(edit.get("band")), _checked_logos(edit.get("logos", []))
            # Logos cropped away where a small move or zoom can do it (Tier-3), blurred only where it cannot.
            framing = safezone.frame_logos(band, logos, spec.cinematic_framing_preset)
            if not framing.clear:
                warnings.append(logo_first_warning(source.id) if safezone.framing(band, spec.cinematic_framing_preset).clear
                                else caption_warning(source.id, spec.cinematic_framing_preset))
            portrait = safezone.is_portrait(size)
            if portrait:
                warnings.append(portrait_warning(source.id))
            marks = safezone.watermark_state(framing, logos, texts, duration)
            if not marks["usable"]:
                warnings.append(unusable_warning(source.id))
            elif marks["heavy_watermark"]:
                warnings.append(heavy_warning(source.id))
            framings[source.id] = {"band": band.__dict__ if band else None, **framing.to_dict(),
                                   "frame_size": list(size) if size else None, "portrait": portrait, "logos": logos,
                                   "text_spans": texts, **marks}
            plain = matcher.Source(source.id, duration, tuple(cuts))
            # The film shows this source zoomed by its framing: that is the crop its sharpness is judged through.
            across = [0.0, 0.0, 1.0 / max(1.0, float(framing.zoom))]
            soft, motion = _look(run_dir, source, duration, looker, cancel.exists, status, done, None,
                                 [(a, b, across) for a, b in plain.windows], looks)
            done += 1 if looker else 0
            people = _people(run_dir, source, duration, hand, facer, cancel.exists, status, done, people_found, face_scans)
            seen = tuple(ingest.faces_in_view(face_scans.get(source.id)))
            ingested[source.id] = ingest_entry(banned, [], seen, source.id in excluded)
            sources.append(matcher.Source(source.id, duration, tuple(cuts), portrait, tuple((a, b) for a, b in texts),
                                          source_lines(contexts[source.id]), marks["heavy_watermark"], marks["usable"],
                                          soft=soft, motion=motion, people=people, faces=seen,
                                          banned=tuple(ingest.union(banned))))
        sources = with_sizes(run_dir, sources)
        if any(item.get("failed") for item in people_found.values()):
            warnings.append(FACES_FAILED.format(sources=", ".join(sorted(key for key, item in people_found.items()
                                                                          if item.get("failed")))))
        kinds = {source.id: source.kind for source in spec.sources}
        stills_of = {}
        for source in spec.sources:
            found = stills.info(run_dir, source.id) if source.kind == "still" else None
            if found is not None:
                stills_of[source.id] = (int(found["size"][0]), int(found["size"][1]))
        if repair is not None:
            status.write(done=done, message="Đang thay các lát cắt đã chọn bằng cảnh sạch chưa dùng…")
            # A source added after planning that a replacement shows gets its plan entry as this scan made it (#1229).
            entries = {source.id: _entry(source, framings[source.id], kinds[source.id], stills_of.get(source.id),
                                         looks.get(source.id), ingested.get(source.id)) for source in sources}
            report = _repair(run_dir, spec, script, timeline, sources, windows_of, repair, entries, excluded)
            status.write(state="COMPLETED", done=status.value["total"], repair=report,
                         message=f"Đã thay {len(report['replaced'])} lát cắt; giữ {len(report['kept'])} lát vì hết cảnh sạch "
                                 "chưa dùng")
            return status.value
        options = planopts.load(run_dir)
        place = mapgen.target(script) if options["fly_in"] else None
        if place is not None:
            # Fetched now so the render works offline; without a network the map is drawn as a vector chart.
            status.write(done=done, message="Đang tải ảnh vệ tinh của địa điểm…")
            mapgen.fetch_tiles(place["lat"], place["lon"], mapgen.tile_folder(work_dir(run_dir)), cancelled=cancel.exists)
        status.write(done=done, message="Đang ghép lát cắt cho từng cảnh…")
        subjects = subjects_of(run_dir, spec, script)
        cut_from = pool(sources, excluded)
        base = _scenes(script, timeline, load_pacing(run_dir)["max_slice"], subjects, tuple(source.id for source in sources),
                       spec.language)
        cold, cold_warnings = cold_open(options["cold_open"], script, base, {source.id: source for source in cut_from}, kinds)
        warnings += cold_warnings
        scenes, graphics = add_graphics(base, script, timeline, place, language=spec.language, options=options, cold=cold)
        scenes = with_labels(scenes, script, timeline, cold)
        routes = [item for item in graphics.values() if item.get("kind") == "route" and item.get("look") != "chart"]
        if routes:
            # The route maps' tiles too, so the render works offline (ADR-0070).
            status.write(done=done, message="Đang tải ảnh vệ tinh cho bản đồ lộ trình…")
            for route in routes:
                routemap.fetch_tiles(route, mapgen.tile_folder(work_dir(run_dir)), cancelled=cancel.exists)
        left_out = sorted({source.id for source in sources} - {source.id for source in cut_from})
        if left_out:
            warnings.append(NC_LEFT_OUT.format(sources=", ".join(left_out)))
        try:
            planned = matcher.drawn_only(scenes) if by_hand else matcher.plan(scenes, cut_from)
        except ValueError as error:
            if clean_mode:
                seconds = sum(b - a for found in windows_of.values() for a, b, *_ in found)
                raise DocuError(f"Không đủ cảnh sạch cho lời đọc: các nguồn chỉ có {seconds:.0f} s cảnh không chữ (khung ≤ 1,3x). "
                                "Tải thêm nguồn sạch (search_sources với 空镜, 航拍 4K) rồi add_sources") from error
            raise DocuError("Video nguồn quá ngắn để dựng đủ hình cho lời đọc") from error
        plan = {
            "schema_version": 1, "script_sha256": script.get("script_sha256"), "timeline_sha256": _sha256(timeline_path),
            "duration": timeline["duration"], "cinematic_framing_preset": spec.cinematic_framing_preset,
            "rules": {"min_slice": matcher.MIN_SLICE, "max_slice": matcher.MAX_SLICE, "shot_margin": matcher.SHOT_MARGIN,
                      "one_shot_per_slice": True, "one_use_per_shot": True, "revisit_gap": matcher.REVISIT_GAP,
                      "hold_max": matcher.HOLD_MAX, "max_showings": matcher.MAX_SHOWINGS,
                      "far_repeat": matcher.FAR_REPEAT, "split_window": matcher.SPLIT_WINDOW,
                      "face_shown": ingest.FACE_SHOWN, "max_aerial_run": matcher.MAX_AERIAL_RUN,
                      "aerial_seconds": matcher.AERIAL_SECONDS, "max_water_run": matcher.MAX_WATER_RUN,
                      "spec_relief": matcher.SPEC_RELIEF},
            "sources": [_entry(source, framings[source.id], kinds[source.id], stills_of.get(source.id), looks.get(source.id),
                               ingested.get(source.id))
                        for source in sources],
            "subjects": {**subjects.to_dict(), "hand": sorted(key for key, item in hand.items() if "names" in item),
                         "people": people_found},
            "scenes": [{"scene_id": scene.scene_id, "start": scene.start, "end": scene.end, "warnings": notes,
                        # What the scene asks for (ADR-0076): faces in the picture, a presenter (risks, replace).
                        **({"people_ok": True} if scene.people_ok else {}), **({"heads_ok": True} if scene.heads_ok else {}),
                        "slices": [slice_json(piece) for piece in slices]}
                       for scene, slices, notes in planned],
            "graphics": graphics,
            **({"cold_open": cold} if cold else {}),
            # Why a cold open the options ask for is not there (the Fehmarnbelt film: it was skipped without a word).
            **({"cold_open_skipped": cold_warnings[0]} if cold is None and cold_warnings else {}),
            "warnings": warnings,
        }
        if clean_mode:
            seconds = sum(b - a for found in windows_of.values() for a, b, *_ in found)
            if seconds < CLEAN_SHORT * float(timeline["duration"]):
                plan["warnings"].append(clean_short_warning(seconds, float(timeline["duration"])))
            # Every footage slice lies inside one clean window: it shows that window's crop.
            for scene in plan["scenes"]:
                for piece in scene["slices"]:
                    if not piece.get("kind"):
                        crop = clean.window_crop(windows_of.get(piece["source_id"], []), piece["start"], piece["end"])
                        if crop is not None:
                            piece["crop"] = crop
        join_stills(plan, stills_of)
        plan["warnings"] += step_order(plan, script, {source.id for source in spec.sources if source.kind == "screen"},
                                       tuple(options["screen_speed"]))
        warning = pool_warning(planned)
        if warning:
            plan["warnings"].append(warning)
        if not by_hand:  # the cuts that follow replace every hand edit
            plan["warnings"] += apply_overrides(run_dir, plan)
            plan["warnings"] += apply_motions(run_dir, plan)
        still_motions(run_dir, plan, stills_of)
        # After the hand edits: the sizes of the slices the film will show.
        plan["variety"] = variety(plan, {source.id: source for source in sources},
                                  [span for scene in scenes for span in scene.spec])
        plan["flow"] = continuity.analyse(plan, {source.id: source.cuts for source in sources})["summary"]
        if planopts.changed(options):
            # The options this plan was made with (#1202): a project without any gets the same plan as before.
            plan["options"] = planopts.changed(options)
        write_json(run_dir / PLAN, plan)
        count = sum(len(scene["slices"]) for scene in plan["scenes"])
        status.write(state="COMPLETED", done=status.value["total"], message=f"Đã lập kế hoạch: {count} lát cắt")
        return status.value
    except Cancelled:
        status.write(state="CANCELLED", message="Đã hủy lập kế hoạch hình ảnh")
        return status.value
    except (DocuError, ProductError) as error:
        status.write(state="FAILED", message=getattr(error, "message", str(error)))
        return status.value
    except Exception as error:  # the OCR model download, a corrupt video…: say so instead of dying
        traceback.print_exc()
        status.write(state="FAILED", message=f"Không lập được kế hoạch hình ảnh ({type(error).__name__}: {str(error)[:200]}); hãy thử lại")
        return status.value
