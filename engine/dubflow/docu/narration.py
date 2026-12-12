"""The master narration: one voice, sentence by sentence, timed to the sample (ADR-0049, phase 2a).

Every sentence is synthesised once and cached by its text, voice and speed, so
a cancelled or edited run only speaks what changed. The pieces are joined with
short pauses into one PCM track whose sample positions are the timeline;
loudness normalisation afterwards is linear and keeps every time.

The pauses keep the story moving (Tier-2, #548): 0.22 s between sentences
(0.35 s after a question or an exclamation, so it lands), 0.40 s between
scenes and 1.0 s between acts, where the rough cut puts its transition hit.
Each piece ends on a 20 ms fade so a cut-off Kokoro tail never clicks.
"""
from __future__ import annotations

from array import array
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
import time
import traceback
from typing import Any, Callable, Iterable, Protocol, Sequence
import wave

from engine.dubflow.product.job import Cancelled, ProductError, run_ffmpeg
from . import german
from .project import LANGUAGE_NAMES, DocuError, captions_name, work_dir, write_json
from .script import CHAPTERS, ENGLISH, NarrationLanguage, fits_language, script_sha256

SENTENCE_PAUSE = 0.22
# After a sentence ending in "?" or "!": a beat longer, so it lands.
EMPHATIC_PAUSE = 0.35
SCENE_PAUSE = 0.40
# Longer, so the music can rise and the act transition hit can play (roughcut).
CHAPTER_PAUSE = 1.0
# Fade at the end of every piece: removes the click of a TTS tail that stops above zero.
TAIL_FADE = 0.020
# Between the pieces of a sentence too long for one request.
CLAUSE_PAUSE = 0.12
# A clip's head and tail quieter than this are silence (#1256): each voice pads its clips its own way (Vibi, ElevenLabs,
# Kokoro), so the silence is trimmed to EDGE_KEEP before the pauses above are written, and every voice times the same.
EDGE_SILENCE_DB = -45.0
EDGE_KEEP = 0.03
# Narration speed the script is written for, in words per minute (the intake's script length).
WORDS_PER_MINUTE = {"en": 150, "de": 122}
MAX_PIECE = 280
TARGET_LUFS = -16.0
TRUE_PEAK = -1.5
OUTPUT_RATE = 48_000
CAPTION_CHARS = 84
CAPTION_LINE = 42
# A period after these does not end a sentence.
_ABBREVIATIONS = frozenset({"mr", "mrs", "ms", "dr", "st", "mt", "vs", "approx", "no", "e.g", "i.e", "u.s", "u.k", "jr", "sr", "inc", "co", "corp", "ft", "lb"})
_BOUNDARY = re.compile(r"[.!?…][\"'”’)\]]*(\s+)(?=[\"'“‘(\[]?[A-Z0-9$])")
# German (#1183): a sentence may open with Ä, Ö or Ü (or „ and €), and ends neither after an abbreviation (z. B., ca.,
# Mio.) nor after an ordinal before its noun ("am 3. Mai", "im 21. Jahrhundert").
_BOUNDARY_DE = re.compile(r"[.!?…][\"'”’“)\]]*(\s+)(?=[\"'“„‘‚(\[]?[A-ZÄÖÜ0-9$€])")
_ORDINAL_DE = re.compile(r"(?:^|\s)\d{1,2}\.$")


class Speaker(Protocol):
    sample_rate: int

    def speak(self, text: str) -> Sequence[float]: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class Piece:
    """One synthesis request and the pause after it: ``text`` as written (the timeline and the captions), ``spoken``
    as the voice reads it (German numbers spelled out, #1183; the same text in English)."""

    chapter: str
    scene_id: str
    sentence: int
    text: str
    pause: float
    spoken: str = ""

    @property
    def said(self) -> str:
        return self.spoken or self.text


def sentences(text: str, language: str = "en") -> list[str]:
    """English sentences; "U.S." and "Dr." do not end one. German ones (``language`` "de") may open with Ä/Ö/Ü and do
    not end after "z. B.", "ca.", "Mio." or an ordinal before its noun ("am 3. Mai")."""
    text = re.sub(r"\s+", " ", text).strip()
    found, start = [], 0
    if language == "de":
        nouns = tuple(german.ORDINAL_NOUNS)
        for match in _BOUNDARY_DE.finditer(text):
            end = match.start(1)
            before, after = text[start:end], text[match.end():]
            word = re.search(r"([A-Za-zÄÖÜäöüß.]+)[.!?…][\"'”’“)\]]*$", before)
            if word and word.group(1).casefold().replace(".", "") in german.ABBREVIATIONS:
                continue
            if _ORDINAL_DE.search(before) and after.startswith(nouns):
                continue
            found.append(before.strip())
            start = match.end()
        found.append(text[start:].strip())
        return [sentence for sentence in found if sentence]
    for match in _BOUNDARY.finditer(text):
        end = match.start(1)
        word = re.search(r"([A-Za-z.]+)[.!?…][\"'”’)\]]*$", text[start:end])
        if word and word.group(1).casefold().rstrip(".") in _ABBREVIATIONS:
            continue
        found.append(text[start:end].strip())
        start = match.end()
    found.append(text[start:].strip())
    return [sentence for sentence in found if sentence]


def _pieces_of(sentence: str) -> list[str]:
    """Split a very long sentence at clause marks, then at spaces."""
    if len(sentence) <= MAX_PIECE:
        return [sentence]
    parts, current = [], ""
    for clause in re.split(r"(?<=[,;:—])\s+", sentence):
        if current and len(current) + 1 + len(clause) > MAX_PIECE:
            parts.append(current)
            current = clause
        else:
            current = f"{current} {clause}".strip()
    parts.append(current)
    result = []
    for part in parts:
        while len(part) > MAX_PIECE:
            cut = part.rfind(" ", 0, MAX_PIECE)
            cut = cut if cut > 0 else MAX_PIECE
            result.append(part[:cut].strip())
            part = part[cut:].strip()
        if part:
            result.append(part)
    return result


def sentence_pause(sentence: str) -> float:
    """The pause after a sentence inside a scene: longer after a question or an exclamation."""
    return EMPHATIC_PAUSE if re.search(r"[?!][\"'”’)\]]*$", sentence.strip()) else SENTENCE_PAUSE


def fade_tail(frames: bytes, rate: int, seconds: float = TAIL_FADE) -> bytes:
    """16-bit mono PCM with its last ``seconds`` faded linearly to silence."""
    samples = array("h")
    samples.frombytes(frames)
    count = min(len(samples), round(rate * seconds))
    if count <= 1:
        return frames
    first = len(samples) - count
    for offset in range(count):
        samples[first + offset] = round(samples[first + offset] * (count - 1 - offset) / (count - 1))
    return samples.tobytes()


def trim_edges(frames: bytes, rate: int, *, threshold_db: float = EDGE_SILENCE_DB, keep: float = EDGE_KEEP) -> bytes:
    """16-bit mono PCM with its leading and trailing silence (every sample below ``threshold_db`` dBFS) cut to ``keep``
    seconds; a clip that is all silence is kept as it is."""
    samples = array("h")
    samples.frombytes(frames)
    level = 32768 * 10 ** (threshold_db / 20)
    first = next((i for i, value in enumerate(samples) if abs(value) >= level), None)
    if first is None:
        return frames
    last = next(i for i in range(len(samples) - 1, -1, -1) if abs(samples[i]) >= level)
    margin = round(rate * keep)
    return samples[max(0, first - margin):min(len(samples), last + 1 + margin)].tobytes()


def _words(text: str) -> int:
    return len(text.split())


def pace(scenes: Sequence[dict[str, Any]], duration: float, film: str = "en") -> dict[str, Any]:
    """How fast the narration is read (#1256): its words, the seconds of speech (sentences, pauses left out) and words
    per minute over the speech and over the whole narration, against the speed the script is written for."""
    words = sum(_words(sentence["text"]) for scene in scenes for sentence in scene.get("sentences", []))
    speech = sum(max(0.0, sentence["end"] - sentence["start"]) for scene in scenes for sentence in scene.get("sentences", []))
    return {"words": words, "speech_seconds": round(speech, 3),
            "words_per_minute": round(words * 60 / speech, 1) if speech > 0 else None,
            "overall_words_per_minute": round(words * 60 / duration, 1) if duration > 0 else None,
            "target_words_per_minute": WORDS_PER_MINUTE.get(film, WORDS_PER_MINUTE["en"])}


# A narration further than this share from the project's target_minutes is said in narrate's result (the Fehmarnbelt
# film, 2026-12-12: 1,483 words read in 8:42 against 10 minutes, unsaid). Speeds a suggestion keeps inside.
TARGET_SLACK = 0.05
SPEED_RANGE = (0.5, 2.0)


def pace_warning(timeline: dict[str, Any], target_minutes: float) -> dict[str, Any] | None:
    """How far the narration misses ``target_minutes`` and what would bring it there: the words to add or cut at the
    pace it was read (word_delta), or the speed that reads these words in that time, its pauses kept as measured
    (speech scales with the speed, pauses do not). None when it is within TARGET_SLACK."""
    duration, target = float(timeline.get("duration") or 0.0), float(target_minutes or 0) * 60
    found = timeline.get("pace") if isinstance(timeline.get("pace"), dict) else {}
    if duration <= 0 or target <= 0 or abs(duration - target) <= TARGET_SLACK * target:
        return None
    words, overall = int(found.get("words") or 0), found.get("overall_words_per_minute")
    speech = float(found.get("speech_seconds") or 0.0)
    pauses = max(0.0, duration - speech)
    speed = float(timeline.get("speed") or 1.0)
    delta = round(target * float(overall) / 60) - words if overall else None
    wanted = round(min(SPEED_RANGE[1], max(SPEED_RANGE[0], speed * speech / (target - pauses))), 2) \
        if speech > 0 and target > pauses else None
    short = duration < target
    message = (f"Lời đọc dài {duration / 60:.1f} phút, mục tiêu {target_minutes:g} phút: "
               + (f"{'thêm' if short else 'bớt'} khoảng {abs(delta)} từ ở nhịp đã đọc" if delta is not None else "")
               + (f", hoặc đọc lại với speed ≈ {wanted:g} (giọng cloud: ElevenLabs 0.7–1.2, Vibi 0.5–2.0)"
                  if wanted is not None and abs(wanted - speed) >= 0.01 else ""))
    return {"narration_minutes": round(duration / 60, 2), "target_minutes": target_minutes, "words": words,
            "words_per_minute": found.get("words_per_minute"), "target_words_per_minute": found.get("target_words_per_minute"),
            "word_delta": delta, "speed": speed, "suggested_speed": wanted, "message": message}


def plan(script: dict[str, Any], language: NarrationLanguage = ENGLISH, film: str = "en") -> list[Piece]:
    """The synthesis requests, refused when a scene is not written in the voice's language (#1175). ``film`` is the
    project's language (#1183): a German film is split into German sentences and spoken with its numbers in words."""
    pieces: list[Piece] = []
    chapters = [chapter for chapter in script.get("chapters", []) if chapter.get("chapter_type") in CHAPTERS]
    for chapter_index, chapter in enumerate(chapters):
        scenes = [scene for scene in chapter.get("scenes", []) if str(scene.get("narration_text", "")).strip()]
        for scene_index, scene in enumerate(scenes):
            spoken = sentences(scene["narration_text"], film)
            for sentence_index, sentence in enumerate(spoken):
                parts = _pieces_of(sentence)
                for part_index, part in enumerate(parts):
                    if part_index < len(parts) - 1:
                        pause = CLAUSE_PAUSE
                    elif sentence_index < len(spoken) - 1:
                        pause = sentence_pause(sentence)
                    elif scene_index < len(scenes) - 1:
                        pause = SCENE_PAUSE
                    elif chapter_index < len(chapters) - 1:
                        pause = CHAPTER_PAUSE
                    else:
                        pause = 0.0
                    pieces.append(Piece(chapter["chapter_type"], scene["scene_id"], sentence_index, part, pause,
                                        german.spoken(part) if film == "de" else ""))
    if not pieces:
        raise DocuError("Kịch bản chưa có lời đọc")
    foreign = [scene["scene_id"] for chapter in chapters for scene in chapter.get("scenes", [])
               if str(scene.get("narration_text", "")).strip() and not fits_language(scene["narration_text"], language)]
    if foreign:
        raise DocuError(f"Các cảnh {', '.join(foreign[:6])}{'…' if len(foreign) > 6 else ''} chưa viết bằng {language.name}; "
                        "hãy sửa rồi tạo lời đọc")
    return pieces


def _pcm(samples: Iterable[float]) -> bytes:
    values = array("h", (max(-32768, min(32767, round(sample * 32767))) for sample in samples))
    if values.itemsize != 2:  # pragma: no cover - every supported platform has 16-bit shorts
        raise DocuError("PCM 16-bit không khả dụng")
    return values.tobytes()


class _Status:
    def __init__(self, path: Path, total: int, **changes: Any) -> None:
        self.path = path
        self.value: dict[str, Any] = {"schema_version": 1, "state": "RUNNING", "done": 0, "total": total,
                                      "message": "Đang chuẩn bị giọng đọc tiếng Anh…"}
        self.write(**changes)

    def write(self, **changes: Any) -> None:
        self.value.update(changes)
        write_json(self.path, self.value)


def _srt_time(seconds: float) -> str:
    ms = round(seconds * 1000)
    return f"{ms // 3_600_000:02d}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def _wrap(text: str, language: str = "en") -> str:
    if len(text) <= CAPTION_LINE:
        return text
    cut = text.rfind(" ", 0, len(text) // 2 + 8)
    cut = cut if cut > 0 else text.find(" ")
    if language == "de" and cut > 0:
        # The first line does not end on an article, preposition or auxiliary: break before it instead (#1183).
        moved = cut
        while moved > 0 and german.weak(text[:moved].rsplit(" ", 1)[-1]) and len(text) - moved <= CAPTION_LINE + 8:
            previous = text.rfind(" ", 0, moved)
            if previous <= 0:
                break
            moved = previous
        cut = moved
    return text if cut < 0 else f"{text[:cut]}\n{text[cut + 1:]}"


def _chunks_de(words: list[str], size: int) -> list[str]:
    """German caption chunks: a chunk never ends on a weak word (it moves to the next chunk), unless it is the last."""
    chunks: list[list[str]] = [[]]
    for word in words:
        current = chunks[-1]
        if current and len(" ".join(current)) + 1 + len(word) > size + 8:
            carried = []
            while len(current) > 1 and german.weak(current[-1]):
                carried.insert(0, current.pop())
            chunks.append(carried + [word])
        else:
            current.append(word)
    return [" ".join(chunk) for chunk in chunks if chunk]


def captions(scenes: Sequence[dict[str, Any]], language: str = "en") -> str:
    """Sentence captions of at most two 42-character lines, timed by their share of the sentence. In German no line or
    cue ends on an article, preposition, conjunction or auxiliary."""
    cues: list[tuple[float, float, str]] = []
    for scene in scenes:
        for sentence in scene["sentences"]:
            words = sentence["text"].split()
            # Balanced chunks, so no caption is a lone trailing word.
            size = math.ceil(len(sentence["text"]) / math.ceil(len(sentence["text"]) / CAPTION_CHARS))
            if language == "de":
                chunks = _chunks_de(words, size)
                total = sum(len(chunk) for chunk in chunks) or 1
                start, span = sentence["start"], sentence["end"] - sentence["start"]
                for chunk in chunks:
                    end = start + span * len(chunk) / total
                    cues.append((start, end, _wrap(chunk, language)))
                    start = end
                continue
            chunks, current = [], ""
            for word in words:
                if current and len(current) + 1 + len(word) > size + 8:
                    chunks.append(current)
                    current = word
                else:
                    current = f"{current} {word}".strip()
            chunks.append(current)
            total = sum(len(chunk) for chunk in chunks) or 1
            start, span = sentence["start"], sentence["end"] - sentence["start"]
            for chunk in chunks:
                end = start + span * len(chunk) / total
                cues.append((start, end, _wrap(chunk)))
                start = end
    return "".join(f"{index}\n{_srt_time(start)} --> {_srt_time(end)}\n{text}\n\n" for index, (start, end, text) in enumerate(cues, 1))


def _loudness(ffmpeg: Path, source: Path, work: Path, cancelled: Callable[[], bool]) -> dict[str, Any]:
    """First pass of EBU R128 normalisation: the measured values for the linear second pass."""
    run_ffmpeg([str(ffmpeg), "-hide_banner", "-nostats", "-i", str(source), "-af",
                f"loudnorm=I={TARGET_LUFS}:TP={TRUE_PEAK}:LRA=11:print_format=json", "-f", "null", "-"], work, cancelled)
    text = (work / "ffmpeg-error.log").read_text(encoding="utf-8", errors="replace")
    match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", text)
    if not match:
        raise DocuError("Không đo được độ lớn lời đọc")
    return json.loads(match.group(0))


def run(run_dir: Path, script: dict[str, Any], *, speaker: Callable[[Callable[[str], None]], Speaker], voice_id: str, speed: float,
        ffmpeg: Path, producer: str = "", now: Callable[[], float] = time.monotonic,
        language: NarrationLanguage = ENGLISH, film: str = "en") -> dict[str, Any]:
    """Speak the script into ``narration.wav``, ``master_audio_timeline.json`` and the captions (``captions_en.srt``,
    ``captions_de.srt`` for a German film); ``language`` is the voice's (``script.narration_language``), English for
    Kokoro, and ``film`` the project's (#1183)."""
    work = work_dir(run_dir) / "narration"
    cache = work / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    cancel = work / "cancel"
    cancel.unlink(missing_ok=True)
    try:
        pieces = plan(script, language, film)
    except DocuError as error:
        return _Status(work / "status.json", 0, state="FAILED", message=error.message).value
    status = _Status(work / "status.json", len(pieces), message=f"Đang chuẩn bị giọng đọc {LANGUAGE_NAMES.get(film, 'tiếng Anh')}…")
    cancelled = cancel.exists
    voice: Speaker | None = None
    try:
        audio: list[Path] = []
        last = 0.0
        for index, piece in enumerate(pieces):
            if cancelled():
                raise Cancelled()
            # Keyed by what the voice says: the same as the text in English, so earlier caches stay valid.
            key = hashlib.sha256(json.dumps([producer, voice_id, speed, piece.said], ensure_ascii=False).encode("utf-8")).hexdigest()
            path = cache / f"{key}.wav"
            if not path.is_file():
                if voice is None:
                    voice = speaker(lambda message: status.write(message=message))
                samples = voice.speak(piece.said)
                if not samples:
                    raise DocuError(f"Không đọc được câu: {piece.text[:60]}")
                partial = path.with_suffix(".partial")
                with wave.open(str(partial), "wb") as handle:
                    handle.setnchannels(1)
                    handle.setsampwidth(2)
                    handle.setframerate(voice.sample_rate)
                    handle.writeframes(_pcm(samples))
                partial.replace(path)
            audio.append(path)
            if now() - last >= 0.5 or index == len(pieces) - 1:
                last = now()
                status.write(done=index + 1, message=f"Đang đọc câu {index + 1}/{len(pieces)}")
        raw = work / "narration-raw.wav"
        scenes, chapters, position = _join(pieces, audio, raw)
        with wave.open(str(raw), "rb") as handle:
            rate = handle.getframerate()
        status.write(message="Đang chuẩn hóa âm lượng lời đọc…")
        measured = _loudness(ffmpeg, raw, work, cancelled)
        output = run_dir / "narration.wav"
        partial = work / "narration.partial.wav"
        normalise = (f"loudnorm=I={TARGET_LUFS}:TP={TRUE_PEAK}:LRA=11:measured_I={measured['input_i']}:"
                     f"measured_TP={measured['input_tp']}:measured_LRA={measured['input_lra']}:"
                     f"measured_thresh={measured['input_thresh']}:offset={measured['target_offset']}:linear=true")
        run_ffmpeg([str(ffmpeg), "-hide_banner", "-nostats", "-y", "-i", str(raw), "-af", normalise,
                    "-ar", str(OUTPUT_RATE), "-ac", "1", "-c:a", "pcm_s16le", str(partial)], work, cancelled)
        partial.replace(output)
        duration = position / rate
        timeline = {"schema_version": 1, "script_sha256": script_sha256(script), "voice_id": voice_id, "speed": speed,
                    "producer": producer, "sample_rate": OUTPUT_RATE, "duration": round(duration, 3),
                    "loudness": {"target_lufs": TARGET_LUFS, "true_peak_db": TRUE_PEAK, "measured_lufs": _number(measured["input_i"])},
                    "pauses": {"sentence": SENTENCE_PAUSE, "emphatic": EMPHATIC_PAUSE, "scene": SCENE_PAUSE, "chapter": CHAPTER_PAUSE,
                               "tail_fade_ms": round(TAIL_FADE * 1000), "edge_silence_db": EDGE_SILENCE_DB,
                               "edge_keep_ms": round(EDGE_KEEP * 1000)},
                    "pace": pace(scenes, duration, film), "chapters": chapters, "scenes": scenes}
        write_json(run_dir / "master_audio_timeline.json", timeline)
        (run_dir / captions_name(film)).write_text(captions(scenes, film), encoding="utf-8", newline="\n")
        raw.unlink(missing_ok=True)
        status.write(state="COMPLETED", done=len(pieces), message="Đã tạo lời đọc", duration=timeline["duration"],
                     pace=timeline["pace"])
        return status.value
    except Cancelled:
        status.write(state="CANCELLED", message="Đã hủy tạo lời đọc")
        return status.value
    except (DocuError, ProductError) as error:
        status.write(state="FAILED", message=getattr(error, "message", str(error)))
        return status.value
    except Exception as error:  # a network drop during the first download, a full disk…: say so instead of dying
        traceback.print_exc()
        status.write(state="FAILED", message=f"Không tạo được lời đọc ({type(error).__name__}: {str(error)[:200]}); hãy thử lại")
        return status.value
    finally:
        if voice is not None:
            voice.close()


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number, 2) if math.isfinite(number) else None


def _join(pieces: Sequence[Piece], audio: Sequence[Path], output: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """Concatenate the cached pieces with their pauses; times come from sample counts."""
    scenes: list[dict[str, Any]] = []
    chapters: list[dict[str, Any]] = []
    position = 0
    rate = 0
    with wave.open(str(output), "wb") as out:
        for piece, path in zip(pieces, audio):
            with wave.open(str(path), "rb") as handle:
                if rate == 0:
                    rate = handle.getframerate()
                    out.setnchannels(1)
                    out.setsampwidth(2)
                    out.setframerate(rate)
                if handle.getframerate() != rate or handle.getnchannels() != 1 or handle.getsampwidth() != 2:
                    raise DocuError("Các câu đọc không cùng định dạng; hãy xóa bộ đệm lời đọc rồi thử lại")
                frames = fade_tail(trim_edges(handle.readframes(handle.getnframes()), rate), rate)
            start = position
            out.writeframes(frames)
            position += len(frames) // 2
            if not chapters or chapters[-1]["chapter_type"] != piece.chapter:
                chapters.append({"chapter_type": piece.chapter, "start": start / rate})
            if not scenes or scenes[-1]["scene_id"] != piece.scene_id:
                scenes.append({"scene_id": piece.scene_id, "chapter_type": piece.chapter, "start": start / rate, "sentences": []})
            sentence_list = scenes[-1]["sentences"]
            if sentence_list and sentence_list[-1]["index"] == piece.sentence:
                sentence_list[-1]["text"] += " " + piece.text
                sentence_list[-1]["end"] = position / rate
            else:
                sentence_list.append({"index": piece.sentence, "text": piece.text, "start": start / rate, "end": position / rate})
            scenes[-1]["end"] = position / rate
            chapters[-1]["end"] = position / rate
            pause = round(piece.pause * rate)
            out.writeframes(b"\x00\x00" * pause)
            position += pause
    for index, scene in enumerate(scenes):
        slot_end = scenes[index + 1]["start"] if index + 1 < len(scenes) else position / rate
        scene["slot_end"] = slot_end
        scene["exact_duration_ms"] = round((scene["end"] - scene["start"]) * 1000)
        for sentence in scene["sentences"]:
            sentence.pop("index")
    for index, chapter in enumerate(chapters):
        chapter["slot_end"] = chapters[index + 1]["start"] if index + 1 < len(chapters) else position / rate
    _round(scenes)
    _round(chapters)
    return scenes, chapters, position


def _round(items: list[dict[str, Any]]) -> None:
    for item in items:
        for key in ("start", "end", "slot_end"):
            item[key] = round(item[key], 3)
        for sentence in item.get("sentences", []):
            sentence["start"], sentence["end"] = round(sentence["start"], 3), round(sentence["end"], 3)
