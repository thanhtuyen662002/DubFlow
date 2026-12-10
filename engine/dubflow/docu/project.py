"""The documentary project request (``spec.json``, ADR-0049) and its folder layout."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import time
from typing import Any
import unicodedata

SCHEMA_VERSION = 1
SPEC_LIMIT = 256 * 1024
# "clean" (ADR-0062): every footage slice shows its own text-free crop of the source; nothing is ever covered.
FRAMING_PRESETS = ("none", "letterbox_235", "overscan_108", "clean")
# A new project starts from at most MAX_SOURCES videos; add_sources grows its pool to MAX_POOL (ADR-0062): a clean
# film cut from text-free windows needs more footage than one that covers captions. 80 since #1229: a 15-17 min clean
# film used up 40, many sources having only a few clean seconds and some dropped for their licence. Source ids stay
# two digits (src_01-src_80).
MIN_SOURCES, MAX_SOURCES, MAX_POOL = 2, 15, 80
MIN_MINUTES, MAX_MINUTES = 3, 20
# The film's language (#1183, ADR-0069): what the script, the checks, the narration and the captions are written in.
# A spec without "language" is English, so every earlier project reads as before.
LANGUAGES = ("en", "de")
LANGUAGE_NAMES = {"en": "tiếng Anh", "de": "tiếng Đức"}
TRANSCRIPT_SUFFIXES = frozenset({".json", ".srt"})
# What a source is (ADR-0071): a video (the default, never written), a still photo shown with Ken Burns motion from
# its original ``image`` (``video`` is then its still clip), or a screen recording played in step order.
SOURCE_KINDS = ("video", "still", "screen")
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff")
_SOURCE_ID = re.compile(r"src_\d{2}")


class DocuError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class Source:
    id: str
    title: str
    video: Path
    transcript: Path
    origin_url: str | None
    credit: dict[str, Any] | None
    kind: str = "video"
    image: Path | None = None


@dataclass(frozen=True)
class Spec:
    title: str
    topic: str
    target_minutes: int
    cinematic_framing_preset: str
    burn_end_credits: bool
    sources: tuple[Source, ...]
    language: str = "en"


def clean_text(value: Any, label: str, limit: int, *, required: bool = False, lines: bool = True) -> str:
    if type(value) is not str or len(value) > limit or (required and not value.strip()) or any(
            unicodedata.category(c) == "Cc" and not (lines and c in "\r\n\t") for c in value):
        raise DocuError(f"{label} không hợp lệ (tối đa {limit} ký tự)")
    return value.strip()


def _path(value: Any, label: str) -> Path:
    if type(value) is not str or not value or len(value) > 1024 or "\x00" in value:
        raise DocuError(f"{label} không hợp lệ")
    path = Path(value)
    if not path.is_absolute():
        raise DocuError(f"{label} phải là đường dẫn đầy đủ")
    return path


def load_spec(path: Path) -> Spec:
    try:
        if path.stat().st_size > SPEC_LIMIT:
            raise ValueError("too large")
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise DocuError("Không đọc được yêu cầu phim tài liệu") from error
    fields = {"schema_version", "title", "topic", "target_minutes", "cinematic_framing_preset", "burn_end_credits", "sources"}
    if type(value) is not dict or set(value) - {"language"} != fields or value["schema_version"] != SCHEMA_VERSION \
            or type(value["schema_version"]) is not int:
        raise DocuError("Yêu cầu phim tài liệu không đúng phiên bản hoặc trường dữ liệu")
    language = value.get("language", "en")
    if language not in LANGUAGES:
        raise DocuError("Ngôn ngữ phim phải là en (tiếng Anh) hoặc de (tiếng Đức)")
    minutes = value["target_minutes"]
    if type(minutes) is not int or not MIN_MINUTES <= minutes <= MAX_MINUTES:
        raise DocuError(f"Độ dài mục tiêu phải từ {MIN_MINUTES} đến {MAX_MINUTES} phút")
    if value["cinematic_framing_preset"] not in FRAMING_PRESETS or type(value["burn_end_credits"]) is not bool:
        raise DocuError("Khung hình hoặc tùy chọn credit không hợp lệ")
    sources = value["sources"]
    if type(sources) is not list or not MIN_SOURCES <= len(sources) <= MAX_POOL:
        raise DocuError(f"Cần từ {MIN_SOURCES} đến {MAX_POOL} nguồn")
    parsed: list[Source] = []
    for index, item in enumerate(sources, 1):
        keys = {"id", "title", "video", "transcript", "origin_url", "credit"}
        if type(item) is not dict or not keys <= set(item) or set(item) - keys - {"kind", "image"} \
                or item["id"] != f"src_{index:02d}" or not _SOURCE_ID.fullmatch(str(item["id"])):
            raise DocuError(f"Nguồn {index} không hợp lệ")
        kind = item.get("kind", "video")
        if kind not in SOURCE_KINDS:
            raise DocuError(f"Loại của nguồn {index} phải là video, still hoặc screen")
        image = _path(item["image"], f"Ảnh của nguồn {index}") if "image" in item else None
        if (kind == "still") != (image is not None) or (image is not None and image.suffix.casefold() not in IMAGE_SUFFIXES):
            raise DocuError(f"Nguồn ảnh {index} cần đường dẫn ảnh JPG, PNG, WEBP, BMP hoặc TIFF")
        transcript = _path(item["transcript"], f"Lời gốc của nguồn {index}")
        if transcript.suffix.casefold() not in TRANSCRIPT_SUFFIXES:
            raise DocuError(f"Lời gốc của nguồn {index} phải là transcript.json hoặc .srt")
        url = item["origin_url"]
        if url is not None and (type(url) is not str or len(url) > 500 or not re.match(r"https?://\S+$", url)):
            raise DocuError(f"Link của nguồn {index} không hợp lệ")
        credit = item["credit"]
        if credit is not None and type(credit) is not dict:
            raise DocuError(f"Ghi nguồn của nguồn {index} không hợp lệ")
        parsed.append(Source(item["id"], clean_text(item["title"], f"Tên nguồn {index}", 120, required=True, lines=False),
                             _path(item["video"], f"Video của nguồn {index}"), transcript, url, credit, kind, image))
    return Spec(clean_text(value["title"], "Tên phim", 120, required=True, lines=False),
                clean_text(value["topic"], "Chủ đề", 600), minutes, value["cinematic_framing_preset"],
                value["burn_end_credits"], tuple(parsed), language)


def work_dir(run_dir: Path) -> Path:
    return run_dir / ".dubflow-work"


def spec_path(run_dir: Path) -> Path:
    return work_dir(run_dir) / "spec.json"


def context_path(run_dir: Path, source_id: str) -> Path:
    return work_dir(run_dir) / "sources" / source_id / "source_context.json"


def script_path(run_dir: Path) -> Path:
    return run_dir / "documentary_script.json"


def captions_name(language: str) -> str:
    """The film's caption file: ``captions_en.srt``, ``captions_de.srt``."""
    return f"captions_{language if language in LANGUAGES else 'en'}.srt"


def project_language(run_dir: Path) -> str:
    """The film's language from its spec (#1184); a folder without a spec is English, as every project before #1183."""
    path = spec_path(run_dir)
    return load_spec(path).language if path.is_file() else "en"


def set_language(run_dir: Path, language: Any) -> dict[str, Any]:
    """Switch a project's film language (#1183), e.g. for a German version made from an English project. English drops
    the key, so the spec stays readable by earlier versions. The script and narration are not touched: the next
    save_script checks and narrate speaks in the new language."""
    if language not in LANGUAGES:
        raise DocuError("language phải là en (tiếng Anh) hoặc de (tiếng Đức)")
    path = spec_path(run_dir)
    load_spec(path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    before = raw.get("language", "en")
    if language == "en":
        raw.pop("language", None)
    else:
        raw["language"] = language
    write_json(path, raw)
    load_spec(path)
    return {"language": language, "before": before, "captions": captions_name(language)}


def write_json(path: Path, value: Any) -> None:
    """Atomic UTF-8 JSON publication."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    with partial.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=1)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    replace(partial, path)


def replace(partial: Path, path: Path, *, attempts: int = 50, delay: float = 0.1) -> None:
    """``os.replace`` that waits out a reader: on Windows a file another process has open cannot be replaced.

    The desktop app reads status files every second or two and plays the rough cut while following an MCP
    client; a render then failed with WinError 5 at slice 85/97 (2026-11-04). Retried for up to ~5 s.
    """
    for attempt in range(attempts):
        try:
            os.replace(partial, path)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)
