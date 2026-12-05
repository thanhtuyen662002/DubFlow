"""The SKU match gate (ADR-0065, #1109): does a photo or clip show exactly the project's product?

Each footage item of a SKU project is compared with the project's reference photos by the user's own vision AI:

- a clip of 15 s or less gives 3 keyframes (20/50/80 % of its length), a longer clip 5 (10/30/50/70/90 %), and a
  photo is itself; frames are JPEG at most 512 px on the long side;
- the first 4 reference photos go along, at most 768 px;
- one question per item, answered MATCH, WARNING or MISMATCH with a Vietnamese reason and a 0–100 confidence, kept
  ×10 (0–1000);
- an answer under 500/1000 confidence is WARNING, never MATCH; an answer off the schema (or with a confidence off
  0–100) is ERROR, which the gate stops, and is not cached;
- answers are cached in the project (``.match\\<key>.json``) by the item's content, the reference set, the prompt
  version, the provider and the model, so checking again asks nothing new until one of them changes.

Results go into ``product.json`` under the project lock (:func:`project.record_matches`); a MISMATCH the user has not
confirmed is unticked from the video. The key reaches this process only in its environment and is never written.
``python -m engine.dubflow.product.match`` is started by the desktop host (``product_match.rs``).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Mapping, Sequence

from engine.dubflow.docu.project import DocuError

from . import project as projects
from .job import _atomic_text, _plain_file, ProductError, probe_duration_ms

PROMPT_VERSION = "match-v1"
MATCH_DIR = ".match"
STATUS_FILE = "status.json"
REQUEST_FILE = "request.json"
CANCEL_FILE = "cancel"
SHORT_CLIP_MS = 15_000
SHORT_FRACTIONS = (0.2, 0.5, 0.8)
LONG_FRACTIONS = (0.1, 0.3, 0.5, 0.7, 0.9)
FRAME_SIDE = 512
REFERENCE_SIDE = 768
MAX_REFERENCES_SENT = 4
MIN_CONFIDENCE = 500
# Clips found outside the user's own folders: the gate requires a check of these when the project has reference photos.
EXTERNAL_ORIGINS = ("discover", "1688", "taobao", "queue", "shopee")
STATES = ("MATCH", "WARNING", "MISMATCH")
DIFFERENCE_KINDS = ("color", "version", "angle", "other_product", "missing", "other")
# The same answer for every item: asking on would only fail again.
STOP_CODES = ("KEY", "BALANCE", "QUOTA", "MODEL", "REFUSED")

SYSTEM = (
    "Bạn kiểm tra footage cho video bán hàng. Các ảnh MẪU là đúng sản phẩm (SKU) người bán đang bán. Các KHUNG là ảnh hoặc "
    "khung hình lấy từ một clip/ảnh tìm được trên mạng. Hãy so sánh sản phẩm chính trong các KHUNG với ảnh MẪU: kiểu dáng, "
    "màu sắc, chi tiết chính (nút bấm, tay cầm, logo, họa tiết, chữ in trên thân), phụ kiện đi kèm.\n"
    "- MATCH: rõ ràng là đúng sản phẩm này (cùng kiểu dáng, cùng màu/phiên bản).\n"
    "- WARNING: có thể đúng nhưng chưa chắc (góc quay khó, mờ, sản phẩm nhỏ hoặc bị che, khác nhẹ phiên bản/màu), "
    "hoặc không thấy rõ sản phẩm.\n"
    "- MISMATCH: là sản phẩm khác, hoặc khác rõ kiểu dáng, màu hay phiên bản.\n"
    "reason_vi: 1–2 câu tiếng Việt có dấu đầy đủ, nêu điểm giống hoặc khác cụ thể. confidence: số nguyên từ 0 đến 100 "
    "(100 = chắc chắn). differences: các điểm khác, mỗi mục {kind, detail}; kind là color (màu), version (phiên bản), "
    "angle (góc quay che mất chi tiết), other_product (sản phẩm khác), missing (không thấy sản phẩm) hoặc other. "
    "Không đoán: không thấy rõ thì chọn WARNING."
)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": list(STATES)},
        "reason_vi": {"type": "string"},
        "confidence": {"type": "integer"},
        "differences": {"type": "array", "items": {"type": "object", "properties": {
            "kind": {"type": "string", "enum": list(DIFFERENCE_KINDS)}, "detail": {"type": "string"}}, "required": ["kind", "detail"]}},
    },
    "required": ["status", "reason_vi", "confidence", "differences"],
}

Ask = Callable[[str, Mapping[str, Any], list[dict[str, Any]]], tuple[Any, str]]
Run = Callable[[list[str]], int]


def sample_fractions(duration_ms: int) -> tuple[float, ...]:
    """Where in a clip its keyframes are taken: 3 for 15 s or less, else 5."""
    return SHORT_FRACTIONS if duration_ms <= SHORT_CLIP_MS else LONG_FRACTIONS


def sample_times(duration_ms: int) -> list[int]:
    return [round(duration_ms * fraction) for fraction in sample_fractions(duration_ms)]


def _clean(value: Any, limit: int) -> str:
    return projects.clean_text(value, limit) if isinstance(value, str) else ""


def _confidence(value: Any) -> int | None:
    """The model's confidence, asked for 0–100 (a 0–1 fraction is read as such), on the project's 0–1000 scale: 85 is
    850. None: no number, or a number off 0–100 (300 may mean 300/1000 or a broken answer; neither is read as sure)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return None
    number = float(value)
    if 0 < number < 1 or (number == 1 and isinstance(value, float)):
        number *= 100
    if not 0 <= number <= 100:
        return None
    return int(round(number * 10))


def _stored_confidence(value: Any) -> int | None:
    """A confidence already on the 0–1000 scale (a cached verdict): taken as it is, never scaled again."""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1000:
        return None
    return value


OFF_SCHEMA = "AI trả lời không đúng mẫu nên chưa kiểm định được; hãy kiểm định lại hoặc tự xác nhận khớp mẫu."


def verdict(answer: Any, *, stored: bool = False) -> dict[str, Any]:
    """A model's answer made safe: ``{status, reason_vi, confidence, differences}``. Never MATCH unless the answer is
    whole and sure: under :data:`MIN_CONFIDENCE` it is WARNING; off the schema (no status, reason or number, or a
    number off 0–100) it is ERROR, which the gate stops like an unchecked item. ``stored``: a cached verdict, whose
    confidence is already 0–1000."""
    if not isinstance(answer, Mapping):
        answer = {}
    status = answer.get("status")
    reason = _clean(answer.get("reason_vi"), 300)
    confidence = (_stored_confidence if stored else _confidence)(answer.get("confidence"))
    differences = []
    for item in answer.get("differences") if isinstance(answer.get("differences"), list) else []:
        if isinstance(item, Mapping) and item.get("kind") in DIFFERENCE_KINDS and _clean(item.get("detail"), 200):
            differences.append({"kind": item["kind"], "detail": _clean(item.get("detail"), 200)})
    differences = differences[:8]
    if status not in STATES or not reason or confidence is None:
        return {"status": "ERROR", "reason_vi": OFF_SCHEMA, "confidence": 0, "differences": differences}
    if confidence < MIN_CONFIDENCE and status != "WARNING":
        reason = _clean(f"AI chưa chắc chắn ({confidence}/1000): {reason}", 300)
        status = "WARNING"
    return {"status": status, "reason_vi": reason, "confidence": confidence, "differences": differences}


def fingerprint(path: Path) -> str:
    """The item's content: sha256 of its bytes (a file replaced at the same path is checked again)."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def cache_key(content: str, references: str, provider: str, model: str) -> str:
    return hashlib.sha256("|".join([content, references, PROMPT_VERSION, provider, model]).encode("utf-8")).hexdigest()


def _scale(side: int) -> str:
    return f"scale={side}:{side}:force_original_aspect_ratio=decrease:force_divisible_by=2,format=yuvj420p"


def frame_argv(ffmpeg: Path, source: Path, at_ms: int | None, side: int, out: Path) -> list[str]:
    """One JPEG of ``source`` (at ``at_ms`` for a clip), at most ``side`` px on its long side."""
    seek = ["-ss", f"{at_ms / 1000:.3f}"] if at_ms is not None else []
    return [str(ffmpeg), "-hide_banner", "-nostats", "-nostdin", "-v", "error", "-y", *seek, "-i", str(source),
            "-frames:v", "1", "-vf", _scale(side), "-q:v", "4", str(out)]


def _run(argv: list[str]) -> int:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=flags, timeout=120).returncode
    except (OSError, subprocess.TimeoutExpired):
        return 1


def _jpeg(run: Run, argv: list[str], out: Path) -> bytes | None:
    try:
        out.unlink(missing_ok=True)
    except OSError:
        pass
    if run(argv) != 0:
        return None
    try:
        data = out.read_bytes()
    except OSError:
        return None
    return data if data[:3] == b"\xff\xd8\xff" else None


def source_of(path: str) -> Path:
    """A footage file by the desktop's source rule: a plain file (no link on the way), a known photo or clip format."""
    return _plain_file(path, frozenset({f".{ext}" for ext in projects.IMAGE_EXTENSIONS + projects.CLIP_EXTENSIONS}), "ảnh/clip")


def frames_of(item: Mapping[str, Any], source: Path, *, ffmpeg: Path, probe: Callable[[Path], int], run: Run, work: Path) -> list[bytes]:
    """The JPEG frames shown for one footage item (empty when none could be made)."""
    if item["kind"] == "photo":
        found = _jpeg(run, frame_argv(ffmpeg, source, None, FRAME_SIDE, work / "frame-0.jpg"), work / "frame-0.jpg")
        return [found] if found else []
    duration = probe(source)
    frames = []
    for index, at_ms in enumerate(sample_times(duration)):
        out = work / f"frame-{index}.jpg"
        found = _jpeg(run, frame_argv(ffmpeg, source, at_ms, FRAME_SIDE, out), out)
        if found:
            frames.append(found)
    return frames


def references_of(folder: Path, project: Mapping[str, Any], *, ffmpeg: Path, run: Run, work: Path) -> tuple[list[bytes], str]:
    """The first :data:`MAX_REFERENCES_SENT` reference photos as JPEG, and the digest of that set (by content)."""
    images, digests = [], []
    for index, reference in enumerate(project["reference_images"][:MAX_REFERENCES_SENT]):
        path = folder / Path(reference["file"])
        try:
            if path.resolve().parent != (folder / "reference").resolve():
                continue
            _plain_file(str(path), frozenset({f".{ext}" for ext in projects.IMAGE_EXTENSIONS}), "ảnh mẫu")
            digest = fingerprint(path)
        except (OSError, ProductError):
            continue
        out = work / f"reference-{index}.jpg"
        found = _jpeg(run, frame_argv(ffmpeg, path, None, REFERENCE_SIDE, out), out)
        if found:
            images.append(found)
            digests.append(digest)
    return images, hashlib.sha256("\n".join(digests).encode("ascii")).hexdigest()


def parts_for(references: Sequence[bytes], frames: Sequence[bytes], item: Mapping[str, Any], context: str) -> list[dict[str, Any]]:
    def image(data: bytes) -> dict[str, Any]:
        return {"image": {"mediaType": "image/jpeg", "data": base64.b64encode(data).decode("ascii")}}
    what = "ảnh" if item["kind"] == "photo" else f"clip ({len(frames)} khung hình theo thứ tự thời gian)"
    parts: list[dict[str, Any]] = [{"text": (f"Sản phẩm: {context}\n" if context else "") + f"{len(references)} ảnh MẪU:"}]
    for data in references:
        parts.append(image(data))
    parts.append({"text": f"KHUNG cần kiểm tra, từ một {what}:"})
    for data in frames:
        parts.append(image(data))
    return parts


class Progress:
    """``<project>\\.match\\status.json``, which the desktop polls."""

    def __init__(self, path: Path, total: int, request_id: str | None) -> None:
        self.path = path
        self.value: dict[str, Any] = {"schema_version": 1, "state": "RUNNING", "done": 0, "total": total,
                                      "message": "Đang chuẩn bị kiểm định…", "counts": {}, "request_id": request_id,
                                      "started_at": projects._now_ms()}
        self.write()

    def write(self, **changes: Any) -> None:
        self.value.update(changes)
        try:
            _atomic_text(self.path, json.dumps(self.value, ensure_ascii=False))
        except OSError:
            pass


def _cached(folder: Path, key: str) -> dict[str, Any] | None:
    try:
        value = json.loads((folder / f"{key[:32]}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or value.get("key") != key:
        return None
    found = verdict(value, stored=True)
    return found | {"cached": True} if found["status"] in STATES else None


def _store(folder: Path, key: str, found: Mapping[str, Any], made_by: Mapping[str, str]) -> None:
    try:
        _atomic_text(folder / f"{key[:32]}.json", json.dumps({"key": key, **found, "made_by": dict(made_by)}, ensure_ascii=False))
    except OSError:
        pass


def check(folder: Path, *, ask: Ask, provider: str, model: str, ffmpeg: Path, probe: Callable[[Path], int], run: Run = _run,
          only: Sequence[str] | None = None, request_id: str | None = None, cancelled: Callable[[], bool] = lambda: False,
          now: Callable[[], int] = projects._now_ms, locate: Callable[[str], Path] = source_of) -> dict[str, Any]:
    """Check the project's footage (``only`` these ids when given); returns the final status. ``locate`` checks a footage
    path and gives the file (the desktop's source rule)."""
    cache = folder / MATCH_DIR
    try:
        cache.mkdir(exist_ok=True)
    except OSError as error:
        raise DocuError(f"Không tạo được thư mục .match của dự án: {error}") from None
    if not projects._plain_dir(cache):
        raise DocuError("Thư mục .match của dự án là liên kết (junction/symlink)")
    project = projects.read_project(folder)
    wanted = [item for item in project["footage_items"] if only is None or item["id"] in only]
    progress = Progress(cache / STATUS_FILE, len(wanted), request_id)
    if not project["reference_images"]:
        progress.write(state="FAILED", message="Dự án chưa có ảnh mẫu SKU: hãy bấm “Thêm ảnh mẫu…” rồi kiểm định.")
        return progress.value
    if not wanted:
        progress.write(state="COMPLETED", message="Không có ảnh hoặc clip nào để kiểm định.")
        return progress.value
    counts = {state: 0 for state in (*STATES, "ERROR")}
    with tempfile.TemporaryDirectory(prefix="dubflow-match-") as temp:
        work = Path(temp)
        references, digest = references_of(folder, project, ffmpeg=ffmpeg, run=run, work=work)
        if not references:
            progress.write(state="FAILED", message="Không đọc được ảnh mẫu SKU nào; hãy thêm lại ảnh mẫu.")
            return progress.value
        context = " · ".join(part for part in (project["name"], project["sku_id"] and f"SKU {project['sku_id']}") if part)
        used_model = model
        for index, item in enumerate(wanted):
            if cancelled():
                progress.write(state="CANCELLED", message=f"Đã dừng. Giữ kết quả của {index}/{len(wanted)} mục đã kiểm định.")
                return progress.value
            progress.write(done=index, message=f"Đang kiểm định {index + 1}/{len(wanted)}: {Path(item['path']).name}")
            result: dict[str, Any]
            stop = ""
            try:
                source = locate(item["path"])
                key = cache_key(fingerprint(source), digest, provider, model)
                found = _cached(cache, key)
                if found is None:
                    frames = frames_of(item, source, ffmpeg=ffmpeg, probe=probe, run=run, work=work)
                    if not frames:
                        raise ProductError(f"Không lấy được khung hình từ {source.name}")
                    answer, used_model = ask(SYSTEM, SCHEMA, parts_for(references, frames, item, context))
                    found = verdict(answer)
                    if found["status"] == "ERROR":
                        key = ""  # an answer off the schema is not kept: checking again asks again
                    else:
                        _store(cache, key, found, {"prompt": PROMPT_VERSION, "provider": provider, "model": model,
                                                   "answered_by": used_model or model, "frames": str(len(frames))})
                result = {"status": found["status"], "reason_vi": found["reason_vi"], "confidence": found["confidence"], "cache_key": key}
            except ProductError as error:
                result = {"status": "ERROR", "reason_vi": _clean(error.message, 300), "confidence": 0, "cache_key": ""}
            except OSError:
                result = {"status": "ERROR", "reason_vi": _clean(f"Không đọc được file: {Path(item['path']).name}", 300), "confidence": 0,
                          "cache_key": ""}
            except Exception as error:  # noqa: BLE001 - one item's failure is that item's result
                code = getattr(error, "code", "")
                message = getattr(error, "message", "") or type(error).__name__
                result = {"status": "ERROR", "reason_vi": _clean(f"AI không kiểm định được: {message}", 300), "confidence": 0, "cache_key": ""}
                if code in STOP_CODES:
                    stop = code
            result["checked_at"] = now()
            counts[result["status"]] += 1
            try:
                projects.record_matches(folder, {item["path"]: result})
            except DocuError as error:
                progress.write(state="FAILED", message=f"Không lưu được kết quả vào dự án: {error}")
                return progress.value
            progress.write(done=index + 1, counts={state: count for state, count in counts.items() if count})
            if stop:
                hint = " Hãy nhập lại khóa API trong trang Bán hàng." if stop == "KEY" else ""
                progress.write(state="FAILED", error_code=stop, message=f"{result['reason_vi']}{hint}")
                return progress.value
    summary = ", ".join(f"{count} {LABELS[state]}" for state, count in counts.items() if count)
    progress.write(state="COMPLETED", done=len(wanted), message=f"Đã kiểm định {len(wanted)} mục: {summary}.", model=used_model)
    return progress.value


LABELS = {"MATCH": "khớp mẫu", "WARNING": "cần xem lại", "MISMATCH": "không khớp", "ERROR": "lỗi"}


def project_folder(value: str) -> Path:
    """The project folder the host checked, checked again by its shape (``…\\DubFlow Output\\Ban hang - …``, plain folders)."""
    path = Path(value)
    if not path.is_absolute() or not path.name.startswith(projects.PREFIX) or path.parent.name != projects.OUTPUT \
            or not projects._plain_dir(path) or not projects._plain_dir(path.parent):
        raise DocuError("Thư mục dự án sản phẩm không hợp lệ")
    return path


def read_request(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_bytes()[:64 * 1024])
    except (OSError, ValueError):
        raise DocuError("Không đọc được yêu cầu kiểm định") from None
    ai = value.get("ai") if isinstance(value, dict) else None
    if not isinstance(ai, dict) or not isinstance(ai.get("provider"), str):
        raise DocuError("Yêu cầu kiểm định không có AI")
    only = value.get("only")
    only = [item for item in only if isinstance(item, str)][:projects.MAX_FOOTAGE] if isinstance(only, list) else None
    request_id = value.get("request_id") if isinstance(value.get("request_id"), str) else None
    return {"ai": ai, "only": only, "request_id": request_id}


def main(argv: list[str] | None = None) -> int:
    from engine.dubflow.support import engine_lock
    try:
        return _main(argv)
    finally:
        engine_lock.release_all()


def _main(argv: list[str] | None) -> int:
    from engine.dubflow.ai import client
    from engine.dubflow.support import engine_lock
    parser = argparse.ArgumentParser(prog="python -m engine.dubflow.product.match")
    parser.add_argument("--project", required=True)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--ffmpeg", type=Path, required=True)
    parser.add_argument("--ffprobe", type=Path, required=True)
    args = parser.parse_args(argv)
    key = os.environ.pop("DUBFLOW_AI_KEY", "") or ""
    try:
        folder = project_folder(args.project)
        cache = folder / MATCH_DIR
        if (cache.exists() or cache.is_symlink()) and not projects._plain_dir(cache):
            raise DocuError("Thư mục .match của dự án là liên kết (junction/symlink)")
        engine_lock.hold(cache)
    except engine_lock.EngineBusy:
        print(json.dumps({"schema_version": 1, "state": "BUSY", "message": "Đang kiểm định ở tiến trình khác."}))
        return 3
    except DocuError as error:
        print(json.dumps({"schema_version": 1, "state": "FAILED", "message": str(error)}, ensure_ascii=False))
        return 1

    def fail(message: str) -> int:
        value = Progress(cache / STATUS_FILE, 0, None)
        value.write(state="FAILED", message=message)
        print(json.dumps(value.value, ensure_ascii=False))
        return 1
    try:
        request = read_request(args.request)
        ai = request["ai"]
        if not key:
            return fail("Chưa có khóa AI đã lưu cho nhà cung cấp đang chọn; hãy nhập khóa trong trang Bán hàng.")
        route = client.make_route(ai["provider"], key, model=ai.get("model") or None, base_url=ai.get("base_url") or None)
    except DocuError as error:
        return fail(str(error))
    except client.AiError as error:
        return fail(f"AI chưa dùng được: {error.message}")
    if not route.preset.vision:
        return fail("Model AI đang chọn không xem được ảnh; hãy chọn nhà cung cấp/model có thị giác (vision).")

    def ask(system: str, schema: Mapping[str, Any], parts: list[dict[str, Any]]) -> tuple[Any, str]:
        value, used = client.ask(route, system, schema, parts, max_tokens=2000, timeout=120.0)
        return value, used.model

    try:
        result = check(folder, ask=ask, provider=route.provider, model=route.model, ffmpeg=args.ffmpeg,
                       probe=lambda path: probe_duration_ms(args.ffprobe, path), only=request["only"],
                       request_id=request["request_id"], cancelled=lambda: (cache / CANCEL_FILE).exists())
    except DocuError as error:
        return fail(str(error))
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["state"] == "COMPLETED" else 1


if __name__ == "__main__":
    sys.exit(main())
