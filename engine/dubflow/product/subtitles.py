"""Kinetic subtitles for Bán hàng videos (#1141): five caption styles drawn by libass from ASS override tags.

* ``classic`` (Cổ điển, the default): the captions of before, two lines of at most 48 characters
  (``script.caption_chunks``). With every option at its default and no ``**từ khóa**`` in the script, the job does not
  call this module, so ``captions.ass`` and the FFmpeg command stay byte for byte those of ``before_1113.json``.
* ``karaoke_pop`` (Nảy sáng từng chữ): 3–5 words on one line; the word being spoken turns the highlight colour and pops.
* ``word_box`` (Khung nổi từng chữ): 3–5 words; a box in the highlight colour moves from word to word under the spoken
  word, which is inked black or white on it.
* ``pop_chunk`` (Bật nảy từng cụm): each 3–5 word chunk bounces in; keywords in the highlight colour.
* ``slide_fade`` (Trượt mượt): each 4–6 word chunk slides up and fades in; keywords in the highlight colour.

#1168, each off unless asked, so the tracks of before stay byte for byte:

* ``backdrop`` (Nền tối mờ sau chữ): a rounded box of translucent black (BACKDROP_ALPHA) behind each dynamic chunk, so
  white words and the gold highlight read even on a white product or a checked bed.
* ``strong`` (Toàn màn hình's 9:16 safe area): a thicker outline and a darker, longer shadow for the dynamic styles.
* ``tight`` (with either of those): the dynamic chunks fade out in at most TIGHT_FADE_MS, and a sentence's last chunk
  ends at the next cut of the picture instead of lingering into the next shot.

Word timing: VieNeu gives one length per sentence (``narration-<n>.json``), so each sentence's speech is first trimmed
of its silent ends, measured on ``narration-<n>.wav``, then shared between its words by their spoken syllables (a
number is read as several) plus a pause after ``,`` ``;`` ``:`` ``—`` ``…``.

Every word of a chunk is placed by its own ``\\pos`` from Arial Bold's advance widths (``ADVANCE``: libass draws an ASS
font size S with an em of ``EM`` × S), so a word that pops or gets the box never moves its neighbours. The desktop's
preview reads the same numbers from ``layout.json`` (``preview_data``) and chunks the same way
(``features/product/subtitles.ts``, held to ``tests/product/fixtures/subtitle_chunks.json``).
"""
from __future__ import annotations

from array import array
from dataclasses import dataclass, replace
import math
from pathlib import Path
import sys
import unicodedata
import wave
from typing import Any, Sequence

from . import layout, script, speech
from .layout import HEIGHT, WIDTH
from .speech import MARK, has_marks, unmarked  # noqa: F401  (the marks' home since #1153; job.py reads them here)

STYLES = ("classic", "karaoke_pop", "word_box", "pop_chunk", "slide_fade")
POSITIONS = ("auto", "lower", "center", "upper")
DEFAULT_TEXT = "#FFFFFF"
DEFAULT_HIGHLIGHT = "#FFD400"
MIN_SCALE, MAX_SCALE = 0.85, 1.3

#: Captions keep this far from the left and right edges (TikTok, Reels and Shorts put their buttons on the right).
SIDE = 100
SAFE_WIDTH = WIDTH - 2 * SIDE
#: libass draws an ASS font size S with Arial's em at EM × S (measured: 100 → an M of 74.5 px, 833/1000 em).
EM = 0.895
#: Arial Bold advance widths in 1/1000 em (Helvetica Bold's metrics, which Arial keeps); Vietnamese letters take their
#: base letter's width, the horned ơ ư Ơ Ư their own (measured with libass).
ADVANCE: dict[str, int] = {
    " ": 278, "!": 333, '"': 474, "#": 556, "$": 556, "%": 889, "&": 722, "'": 238, "(": 333, ")": 333, "*": 389, "+": 584,
    ",": 278, "-": 333, ".": 278, "/": 278, ":": 333, ";": 333, "<": 584, "=": 584, ">": 584, "?": 611, "@": 975,
    "[": 333, "\\": 278, "]": 333, "^": 584, "_": 556, "`": 333, "{": 389, "|": 280, "}": 389, "~": 584,
    **{digit: 556 for digit in "0123456789"},
    **dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", (722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778, 667,
                                              778, 722, 667, 611, 722, 667, 944, 667, 667, 611))),
    **dict(zip("abcdefghijklmnopqrstuvwxyz", (556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611,
                                              611, 389, 556, 333, 611, 556, 778, 556, 556, 500))),
    "đ": 611, "Đ": 722, "ơ": 716, "ư": 726, "Ơ": 850, "Ư": 830, "₫": 556, "…": 1000, "–": 556, "—": 1000, "“": 500, "”": 500,
    "‘": 278, "’": 278, "×": 584, "°": 400, "·": 278,
}
_HORN = {"o": "ơ", "u": "ư", "O": "Ơ", "U": "Ư"}
FALLBACK_ADVANCE = 611


@dataclass(frozen=True)
class Look:
    """How one dynamic style draws: base font size (× font_scale), words per chunk, outline and shadow, the room kept
    for the animation (``grow``: the chunk's growth in a bounce, ``pop``: a word's in karaoke), the extra gap between
    words (em) and the box's padding (em, word_box)."""

    size: int
    min_words: int
    max_words: int
    outline: int
    shadow: int
    grow: float = 1.0
    pop: float = 1.0
    gap: float = 0.0
    pad: float = 0.0


LOOKS = {
    "karaoke_pop": Look(84, 3, 5, outline=6, shadow=3, pop=1.12, gap=0.10),
    "word_box": Look(80, 3, 5, outline=5, shadow=2, gap=0.14, pad=0.20),
    "pop_chunk": Look(86, 3, 5, outline=6, shadow=4, grow=1.08),
    "slide_fade": Look(72, 4, 6, outline=3, shadow=2),
}
#: The middle of the caption line, per template (and Toàn màn hình's position): Bản tin keeps it in the panel between
#: the name and the price; Toàn màn hình's lower third sits over the price box and under the bottom CTA label's row;
#: Chỉ chữ's under the price and over the bottom CTA label.
KINETIC_Y = {"ban-tin": {"auto": 1530}, "toan-man-hinh": {"auto": 1600, "lower": 1600, "center": 1180, "upper": 430},
             "chi-chu": {"auto": 1590}}
#: Classic captions on Toàn màn hình: lower is the place of before; center and upper are centred on these lines.
CLASSIC_Y = {"center": 1180, "upper": 430}
HOLD_MS = 400          # a chunk stays this long after its last word unless the next one starts sooner
POP_MS = (60, 130)     # karaoke: grow over the first 60 ms of a word, back by 130 ms
COLOUR_MS = 40
BOUNCE = (85, 108, 100, 90, 160)  # pop_chunk: from 85 % to 108 % by 90 ms, 100 % by 160 ms
SLIDE = (22, 200, 90, 40)         # slide_fade: up 22 px over 200 ms, fade in 90 ms, out 40 ms
BOX_MOVE_MS = 90
BOX_HEIGHT = 1.15                 # word_box: the box's height in font sizes
SHADOW_ALPHA = 0x50
#: "Nền tối mờ sau chữ" (#1168): black at this ASS alpha (0x70: 56 % opaque) behind a chunk, BACKDROP_HEIGHT font sizes
#: tall with BACKDROP_PAD font sizes each side and corners of BACKDROP_RADIUS of its height.
BACKDROP_ALPHA = 0x70
BACKDROP_HEIGHT = 1.5
BACKDROP_PAD = 0.4
BACKDROP_RADIUS = 0.3
#: Toàn màn hình's safe area (#1168): the dynamic styles' outline and shadow this much thicker, the shadow this dark.
STRONG_OUTLINE, STRONG_SHADOW, STRONG_SHADOW_ALPHA = 2, 2, 0x30
#: ``tight``: a dynamic chunk fades out in at most this long.
TIGHT_FADE_MS = 30
#: A pause after a word ending with these, in syllables.
PAUSES = {",": 0.55, ";": 0.7, ":": 0.6, "—": 0.6, "–": 0.6, "…": 0.9, ".": 0.8, "!": 0.8, "?": 0.8}
#: Words that stay with the number before them ("150 nghìn", "3 giây", "100 phần trăm").
UNITS = frozenset((
    "nghìn", "ngàn", "k", "triệu", "tr", "tỷ", "tỉ", "đ", "đồng", "vnđ", "vnd", "₫", "%", "phần", "giây", "phút", "giờ", "tiếng",
    "ngày", "tuần", "tháng", "năm", "lít", "l", "ml", "kg", "g", "gam", "gram", "cm", "mm", "m", "mét", "km", "w", "watt", "oát",
    "kw", "mah", "v", "vôn", "inch", "in", "độ", "lần", "x", "gb", "tb", "mb", "hz", "fps", "h", "cái", "chiếc", "bộ", "món", "màu",
    "chế", "cấp", "lớp", "mức", "người",
))
#: A keyword takes at most this share of a chunk's words (a number with its unit counts once).
MAX_KEYWORD_SHARE = 0.4
_CLAUSE_END = ",;:—–…"
_STRIP = ".,;:!?…—–\"'“”‘’()[]"


# ---- options ----------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Options:
    """``subtitle_options`` of product.json / ``subtitles`` of a render spec, colours as 0xRRGGBB."""

    style: str = "classic"
    text_color: int = 0xFFFFFF
    highlight_color: int = 0xFFD400
    position: str = "auto"
    font_scale: float = 1.0
    emphasize_keywords: bool = True
    # "Nền tối mờ sau chữ" (#1168): only the dynamic styles draw it
    backdrop: bool = False

    @property
    def dynamic(self) -> bool:
        return self.style != "classic"

    def to_dict(self) -> dict[str, Any]:
        return {"style": self.style, "text_color": _hex(self.text_color), "highlight_color": _hex(self.highlight_color),
                "position": self.position, "font_scale": self.font_scale, "emphasize_keywords": self.emphasize_keywords,
                "backdrop": self.backdrop}


def _hex(rgb: int) -> str:
    return f"#{rgb:06X}"


def _colour(value: Any) -> str | None:
    if isinstance(value, str) and len(value) == 7 and value[0] == "#" and all(ch in "0123456789abcdefABCDEF" for ch in value[1:]):
        return value.upper()
    return None


def _round2(number: float) -> float:
    scaled = number * 100.0
    return math.copysign(math.floor(abs(scaled) + 0.5), scaled) / 100.0  # Rust f64::round: half away from zero


def _scale(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    if not math.isfinite(number):
        return None
    return _round2(min(max(number, MIN_SCALE), MAX_SCALE))


def normalize(value: Any) -> dict[str, Any]:
    """product.json's ``subtitle_options`` as stored (``product_project.rs::subtitle_options``, ``subtitles.ts``):
    every key present; an unknown style or position, a colour that is not ``#RRGGBB`` or a scale that is not a number
    falls back to the default; a scale is clamped to 0.85–1.3 and rounded to 2 decimals."""
    value = value if isinstance(value, dict) else {}
    style, position, keywords = value.get("style"), value.get("position"), value.get("emphasize_keywords")
    backdrop = value.get("backdrop")
    scale = _scale(value.get("font_scale"))
    return {
        "style": style if isinstance(style, str) and style in STYLES else "classic",
        "text_color": _colour(value.get("text_color")) or DEFAULT_TEXT,
        "highlight_color": _colour(value.get("highlight_color")) or DEFAULT_HIGHLIGHT,
        "position": position if isinstance(position, str) and position in POSITIONS else "auto",
        "font_scale": 1.0 if scale is None else scale,
        "emphasize_keywords": keywords if isinstance(keywords, bool) else True,
        # absent in a project from before #1168: off, as it rendered then
        "backdrop": backdrop if isinstance(backdrop, bool) else False,
    }


def from_spec(value: Any) -> Options | None:
    """A render spec's ``subtitles``; None when absent. Strict: anything malformed raises ValueError."""
    if value is None:
        return None
    if type(value) is not dict or set(value) - {"style", "text_color", "highlight_color", "position", "font_scale", "emphasize_keywords",
                                                 "backdrop"}:
        raise ValueError("subtitles")
    style = value.get("style", "classic")
    position = value.get("position", "auto")
    text, highlight = (_colour(value.get(key, default)) for key, default in (("text_color", DEFAULT_TEXT), ("highlight_color", DEFAULT_HIGHLIGHT)))
    raw_scale = value.get("font_scale", 1.0)
    scale = _scale(raw_scale)
    keywords = value.get("emphasize_keywords", True)
    backdrop = value.get("backdrop", False)
    if style not in STYLES or position not in POSITIONS or text is None or highlight is None or scale is None \
            or not MIN_SCALE <= raw_scale <= MAX_SCALE or type(keywords) is not bool or type(backdrop) is not bool:
        raise ValueError("subtitles")
    return Options(style, int(text[1:], 16), int(highlight[1:], 16), position, scale, keywords, backdrop)


# ---- **từ khóa** marks -------------------------------------------------------------------------------------------------

_mark_spans = speech.mark_spans


class Marks:
    """The script's characters (spaces left out) and whether each was inside ``**…**``: the spoken words, in order, take
    their mark from it."""

    def __init__(self, text: str) -> None:
        text = unicodedata.normalize("NFC", text)
        spans = set(_mark_spans(text))
        self.chars: list[tuple[str, bool]] = []
        inside, at = False, 0
        while at < len(text):
            if at in spans:
                inside = not inside
                at += len(MARK)
                continue
            if not text[at].isspace():
                self.chars.append((text[at], inside))
            at += 1
        self.at = 0

    def take(self, word: str) -> bool:
        """Whether ``word`` (the next spoken word) was marked; moves past it."""
        hit = False
        for ch in "".join(unicodedata.normalize("NFC", word).split()):
            look = self.at
            while look < len(self.chars) and self.chars[look][0] != ch and look - self.at < 12:
                look += 1
            if look < len(self.chars) and self.chars[look][0] == ch:
                hit = hit or self.chars[look][1]
                self.at = look + 1
        return hit


# ---- widths -----------------------------------------------------------------------------------------------------------

def char_units(ch: str) -> int:
    """One character's advance in 1/1000 em (Arial Bold)."""
    if ch in ADVANCE:
        return ADVANCE[ch]
    parts = unicodedata.normalize("NFD", ch)
    if not parts or unicodedata.category(parts[0]).startswith("M"):
        return 0
    base = parts[0]
    if "̛" in parts and base in _HORN:
        return ADVANCE[_HORN[base]]
    return ADVANCE.get(base, FALLBACK_ADVANCE)


def units(text: str) -> int:
    return sum(char_units(ch) for ch in unicodedata.normalize("NFC", text))


def px(units_: float, size: float) -> float:
    """Units of 1/1000 em at ASS font size ``size``, in frame pixels."""
    return units_ * EM * size / 1000


# ---- words and their times --------------------------------------------------------------------------------------------

DIGITS = "0123456789"


def _core(word: str) -> str:
    return word.strip(_STRIP)


def _digits(text: str) -> bool:
    return bool(text) and all(ch in DIGITS for ch in text)


def number_syllables(digits: str) -> int:
    """How many syllables a whole number is read in: "189" "một trăm tám mươi chín" 5, "1500" "một nghìn năm trăm" 4,
    "105" "một trăm lẻ năm" 4, "0" "không" 1."""
    digits = digits.lstrip("0")
    if not digits:
        return 1
    if len(digits) > 12:
        return len(digits)  # read digit by digit
    triples = []
    while digits:
        triples.insert(0, digits[-3:])
        digits = digits[:-3]
    count = 0
    for position, triple in enumerate(triples):
        leading = position == 0
        value = int(triple)
        if value == 0:
            continue
        hundreds, tens, ones = (int(ch) for ch in triple.rjust(3, "0"))
        if hundreds or not leading:
            count += 2                      # "X trăm" / "không trăm"
        if tens >= 2:
            count += 2                      # "X mươi"
        elif tens == 1:
            count += 1                      # "mười"
        elif ones and (hundreds or not leading):
            count += 1                      # "lẻ"
        if ones:
            count += 1
        if position < len(triples) - 1:
            count += 1                      # "nghìn" / "triệu" / "tỷ"
    return count


def _number_word_syllables(core: str) -> float:
    """A word with digits: "189.000" (a dot or comma before each group of three is a thousands mark), "1,5" ("một phẩy
    năm"), "50%" ("năm mươi phần trăm"), "5L", "1500W" (a letter or two read as a unit)."""
    count, at, letters = 0.0, 0, 0
    while at < len(core):
        ch = core[at]
        if ch in DIGITS:
            end = at
            while end < len(core) and (core[end] in DIGITS or (core[end] in ".," and _digits(core[end + 1:end + 4])
                                                               and not _digits(core[end + 4:end + 5]))):
                end += 1
            run = core[at:end]
            grouped = run.replace(".", "").replace(",", "")
            if any(mark in run for mark in ".,") and all(len(part) == 3 for part in run.replace(",", ".").split(".")[1:]):
                count += number_syllables(grouped)
            else:
                whole, _, fraction = run.replace(",", ".").partition(".")
                fraction = fraction.replace(".", "")
                count += number_syllables(whole) + (1 + number_syllables(fraction) if fraction else 0)
            at = end
            continue
        if ch == "%":
            count += 2
        elif ch.isalpha():
            letters += 1
        elif ch in ".,":
            count += 1                      # "phẩy"
        at += 1
    return max(1.0, count + min(letters, 4))


def syllables(word: str) -> float:
    """About how many syllables VieNeu speaks ``word`` in."""
    core = unicodedata.normalize("NFC", _core(word))
    if not core:
        return 0.5
    if _is_number(core):
        return _number_word_syllables(core)
    letters = [ch for ch in core if ch.isalpha()]
    plain = "".join(letters)
    if plain.isascii() and plain.isupper() and 1 < len(plain) <= 5:
        return float(len(plain))  # "USB" is spelled out
    if plain.isascii() and len(plain) > 7:
        return _round2(len(plain) / 3)  # a foreign word: about three letters a syllable
    return 1.0 + min(0.3, 0.06 * max(0, len(plain) - 3))


def pause(word: str) -> float:
    """The pause after ``word`` from its last punctuation, in syllables."""
    tail = word.rstrip("\"'“”‘’)]")
    return PAUSES.get(tail[-1], 0.0) if tail else 0.0


@dataclass(frozen=True)
class Word:
    text: str
    start_ms: int
    end_ms: int
    marked: bool = False


def _half_up(value: float) -> int:
    return int(math.floor(value + 0.5))


def _stand_in(ch: str) -> bool:
    return speech.BASE <= ord(ch) <= speech.LAST


def sentence_words(sentence: str) -> list[str]:
    """The sentence's words; a token without a letter or digit ("–") joins the word before it. A piece's stand-in
    (``speech.Line.masked``) counts as a word."""
    words: list[str] = []
    for token in sentence.split():
        if any(ch.isalnum() or _stand_in(ch) for ch in token) or not words:
            words.append(token)
        else:
            words[-1] = f"{words[-1]} {token}"
    return words


def time_words(words: Sequence[str], start_ms: int, end_ms: int, weights: Sequence[float] | None = None) -> list[tuple[int, int]]:
    """Each word's (start, end) inside the speech from ``start_ms`` to ``end_ms``: by syllables (``weights`` when
    given), with the pauses after clause punctuation between them."""
    if not words:
        return []
    weights = list(weights) if weights is not None else [syllables(word) for word in words]
    gaps = [pause(word) for word in words[:-1]] + [0.0]
    total = sum(weights) + sum(gaps)
    span = max(1, end_ms - start_ms)
    out, cursor = [], 0.0
    for weight, gap in zip(weights, gaps):
        begin = start_ms + span * cursor / total
        cursor += weight
        out.append((_half_up(begin), _half_up(start_ms + span * cursor / total)))
        cursor += gap
    return out


def sentence_spans(spoken: Sequence[tuple[str, int]]) -> list[tuple[int, int]]:
    """Where each sentence is in the narration WAV (``render.write_narration``: lead, sentences with gaps, tail)."""
    spans, cursor = [], script.LEAD_MS
    for _, duration in spoken:
        spans.append((cursor, cursor + duration))
        cursor += duration + script.GAP_MS
    return spans


def voiced_spans(wav_path: Path, spoken: Sequence[tuple[str, int]]) -> list[tuple[int, int]]:
    """Each sentence's span with the silence VieNeu left at its ends cut off, measured on the narration (10 ms RMS
    frames over a tenth of the sentence's loudest); a sentence that cannot be measured keeps its whole span."""
    spans = sentence_spans(spoken)
    try:
        with wave.open(str(wav_path), "rb") as source:
            if source.getsampwidth() != 2:
                return spans
            channels, rate = source.getnchannels(), source.getframerate()
            samples = array("h")
            samples.frombytes(source.readframes(source.getnframes()))
    except (OSError, EOFError, wave.Error):
        return spans
    if sys.byteorder != "little":
        samples.byteswap()
    if channels > 1:
        samples = array("h", samples[::channels])
    frame = max(1, rate // 100)
    out = []
    for start, end in spans:
        first, last = start * rate // 1000, min(len(samples), end * rate // 1000)
        levels = []
        for at in range(first, last, frame):
            chunk = samples[at:min(at + frame, last)]
            levels.append(math.sqrt(sum(value * value for value in chunk) / len(chunk)) if len(chunk) else 0.0)
        loud = max(levels, default=0.0)
        threshold = max(loud * 0.1, 60.0)
        voiced = [index for index, level in enumerate(levels) if level >= threshold]
        if not voiced:
            out.append((start, end))
            continue
        begin = max(start, start + voiced[0] * 10 - 20)
        finish = min(end, start + (voiced[-1] + 1) * 10 + 40)
        out.append((begin, finish) if finish - begin >= 100 else (start, end))
    return out


def line_words(line: speech.Line) -> tuple[list[str], list[float]]:
    """The words a sentence shows and how many syllables each takes to read (Issue #1153): a piece ("169K", "[Baseus|Bây
    sớt]") takes its spoken part's syllables, shared between the words it shows."""
    words: list[str] = []
    weights: list[float] = []
    for word in sentence_words(line.masked):
        if not any(_stand_in(ch) for ch in word):
            words.append(word)
            weights.append(syllables(word))
            continue
        shown = sentence_words(line.expand(word, spoken=False))
        read = sum(syllables(part) for part in line.expand(word, spoken=True).split())
        words += shown
        weights += [_round2(read / len(shown))] * len(shown)
    return words, weights


def spoken_words(text: str, spoken: Sequence[tuple[str, int]], voiced: Sequence[tuple[int, int]] | None = None,
                 lines: Sequence[speech.Line] | None = None) -> list[list[Word]]:
    """The words of each spoken sentence with their times and ``**`` marks (``text`` is the script as shown, with its
    marks: ``speech.shown``). With ``lines`` (one per sentence), the words are those the sentence shows, timed by what
    it reads."""
    marks = Marks(text)
    spans = list(voiced) if voiced is not None else sentence_spans(spoken)
    out = []
    for index, ((sentence, _), (start, end)) in enumerate(zip(spoken, spans)):
        if lines is not None:
            words, weights = line_words(lines[index])
        else:
            words, weights = sentence_words(sentence), None
        out.append([Word(word, begin, finish, marks.take(word))
                    for word, (begin, finish) in zip(words, time_words(words, start, end, weights))])
    return out


# ---- chunks -----------------------------------------------------------------------------------------------------------

def _is_number(word: str) -> bool:
    return any(ch in DIGITS for ch in word)


def _unit(word: str) -> bool:
    return _core(word).lower() in UNITS


def _ends_clause(word: str) -> bool:
    return word.rstrip("\"'“”‘’)]")[-1:] in _CLAUSE_END


#: A run of ``**marked**`` words stays in one chunk up to this many words.
MAX_MARKED_RUN = 3


def groups(words: Sequence[str], marked: Sequence[bool] | None = None) -> list[list[int]]:
    """Word indexes that stay together: a number with the unit word after it ("150 nghìn", "3 giây"), "phần trăm"
    after a number ("100 phần trăm") and, given ``marked``, a run of marked words (up to MAX_MARKED_RUN, not past a
    clause's end or into a number)."""
    out: list[list[int]] = []
    index = 0
    while index < len(words):
        group = [index]
        after = index + 1
        if _is_number(words[index]) and not _ends_clause(words[index]) and after < len(words) and _unit(words[after]):
            group.append(after)
            if (_core(words[after]).lower() == "phần" and not _ends_clause(words[after]) and after + 1 < len(words)
                    and _core(words[after + 1]).lower() == "trăm"):
                group.append(after + 1)
        elif marked is not None and marked[index]:
            while (len(group) < MAX_MARKED_RUN and group[-1] + 1 < len(words) and marked[group[-1] + 1]
                   and not _ends_clause(words[group[-1]]) and not _is_number(words[group[-1] + 1])):
                group.append(group[-1] + 1)
        out.append(group)
        index = group[-1] + 1
    return out


def font_size(style: str, scale: float) -> int:
    return _half_up(LOOKS[style].size * scale)


def limit_units(style: str, size: int) -> float:
    """The widest chunk (in 1/1000 em, gaps included) that fits the safe width with its animation."""
    look = LOOKS[style]
    room = SAFE_WIDTH / look.grow - 2 * look.outline - 2 * look.pad * EM * size
    return room * 1000 / (EM * size)


def gap_units(style: str) -> int:
    return ADVANCE[" "] + _half_up(LOOKS[style].gap * 1000)


def chunk_width(words: Sequence[str], style: str) -> int:
    """A chunk's width in 1/1000 em: its words, the gaps between them and a karaoke pop's growth of the widest."""
    look = LOOKS[style]
    widths = [units(word) for word in words]
    grow = _half_up(max(widths, default=0) * (look.pop - 1))
    return sum(widths) + gap_units(style) * max(0, len(words) - 1) + grow


#: Chunk costs (integers, so the desktop's port finds the same chunks): each chunk, each word off the style's middle
#: count (squared), each word under its fewest, a lone word, a clause end inside a chunk.
CHUNK_COST, MISSING_COST, LONE_COST, INSIDE_CLAUSE_COST = 4, 3, 30, 10


def chunk_cost(words: Sequence[str], indexes: Sequence[int], style: str, single: bool) -> int:
    look = LOOKS[style]
    count = len(indexes)
    middle = (look.min_words + look.max_words) // 2
    cost = CHUNK_COST + (count - middle) ** 2 + MISSING_COST * max(0, look.min_words - count)
    if count == 1 and not single:
        cost += LONE_COST
    cost += INSIDE_CLAUSE_COST * sum(1 for index in indexes[:-1] if _ends_clause(words[index]))
    return cost


def chunks(words: Sequence[str], style: str, scale: float = 1.0, marked: Sequence[bool] | None = None) -> list[list[int]]:
    """A sentence's words in chunks (index lists): each at most ``max_words`` and one line of the safe width, a number
    never apart from its unit; among those, the fewest chunks, as even as the style's middle count, breaking at a
    clause's end, keeping a marked run whole and never leaving a word alone (``chunk_cost``, the cheapest split; on a tie, the one with the
    shorter last chunk, so the longer chunks come first)."""
    look = LOOKS[style]
    limit = limit_units(style, font_size(style, scale))
    parts = groups(words, marked)
    single = len(words) == 1
    best: list[tuple[int, int] | None] = [None] * (len(parts) + 1)  # (cost, where the last chunk starts)
    best[0] = (0, 0)
    for end in range(1, len(parts) + 1):
        for begin in range(end):
            if best[begin] is None:
                continue
            indexes = [index for group in parts[begin:end] for index in group]
            if end - begin > 1 and (len(indexes) > look.max_words or chunk_width([words[i] for i in indexes], style) > limit):
                continue
            cost = best[begin][0] + chunk_cost(words, indexes, style, single)
            if best[end] is None or cost <= best[end][0]:
                best[end] = (cost, begin)
    out: list[list[int]] = []
    end = len(parts)
    while end > 0:
        begin = best[end][1]
        out.insert(0, [index for group in parts[begin:end] for index in group])
        end = begin
    return out


def keywords(words: Sequence[str], chunk: Sequence[int]) -> set[int]:
    """The chunk's numbers, prices, percentages and amounts to colour, in order, while they take at most 40 % of the
    chunk's words: a number with its unit, or the number alone when its unit would go over."""
    allowed = math.floor(MAX_KEYWORD_SHARE * len(chunk))
    chosen: set[int] = set()
    in_chunk = set(chunk)
    for group in groups(words):
        if not set(group) <= in_chunk or not _is_number(words[group[0]]):
            continue
        if len(chosen) + len(group) <= allowed:
            chosen.update(group)
        elif len(chosen) + 1 <= allowed:
            chosen.add(group[0])
        else:
            break
    return chosen


# ---- the ASS track ----------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Track:
    """What ``layout.ass_document`` puts in place of its caption events: a replacement for the ``Caption`` style (None
    keeps it), extra styles and the events."""

    caption_style: str | None
    styles: tuple[str, ...]
    events: tuple[str, ...]


def _ass_bgr(rgb: int) -> str:
    return layout._ass_colour(rgb)[4:]


def _floor10(ms: int) -> int:
    return max(0, ms) // 10 * 10


def kinetic_y(template: str, position: str, safe: Any = None, size: int = 0) -> int:
    """The middle of the caption line; with Toàn màn hình's safe area (``layout.Safe``, #1168) the lower third is
    KINETIC_RISE font sizes above the bottom of its band."""
    if safe is not None and template == "toan-man-hinh" and position in ("auto", "lower"):
        return safe.kinetic_bottom - _half_up(layout.KINETIC_RISE * size)
    ys = KINETIC_Y.get(template, KINETIC_Y["ban-tin"])
    return ys.get(position, ys["auto"])


def _inline(words: Sequence[str], coloured: set[int], indexes: Sequence[int], text: int, highlight: int) -> str:
    """The chunk's words as one line, the coloured ones in the highlight colour."""
    parts, on = [], False
    for index in indexes:
        word = layout._text(words[index])
        if not word:
            continue
        want = index in coloured
        prefix = ""
        if want != on:
            prefix = f"{{\\1c&H{_ass_bgr(highlight if want else text)}&}}"
            on = want
        parts.append(prefix + word)
    return " ".join(parts)


def _classic_track(options: Options, captions: Sequence[script.Caption], text: str, template: str, look: Any, outlined: bool,
                   safe: Any = None) -> Track:
    if template == "toan-man-hinh":
        place = layout.TOAN_MAN_HINH["caption"] if safe is None else safe.caption
        if options.position in CLASSIC_Y:
            place = replace(place, y=CLASSIC_Y[options.position], style=replace(place.style, alignment=5))
    elif template == layout.TEXT_ONLY:
        place = layout.CHI_CHU["caption"]
    else:
        place = layout.ban_tin_places(look, outlined)["caption"]
        panel = look.panel if look is not None else int(layout.PANEL_COLOR, 16)
        if not place.style.outline and layout.contrast(options.text_color, panel) < layout.MIN_CONTRAST:
            # a text colour close to the panel's takes the outlined caption, the outline black or white against it
            outlined_place = layout.BAN_TIN_OUTLINED["caption"]
            place = replace(outlined_place, style=replace(outlined_place.style, outline_colour=layout.ink(options.text_color)))
    style = replace(place.style, colour=options.text_color, size=_half_up(place.style.size * options.font_scale))
    place = replace(place, style=style)
    marks = Marks(text)
    events = []
    for caption in captions:
        words = caption.text.split()
        marked = {index for index, word in enumerate(words) if marks.take(word)}
        line = _inline(words, marked, range(len(words)), options.text_color, options.highlight_color)
        events.append(f"Dialogue: 1,{layout._time(caption.start_ms, ass=True)},{layout._time(caption.end_ms, ass=True)},"
                      f"Caption,,0,0,0,,{{{place.tag()}}}{line}")
    return Track(style.line(), (), tuple(events))


def _style(name: str, size: int, colour: int, outline: int, shadow: int, *, box: bool = False, shadow_alpha: int = SHADOW_ALPHA) -> str:
    """The outline is black, or white around a dark text colour."""
    return layout.Style(name, size, colour, outline_colour=layout.ink(colour) if not box else layout._BLACK, back_alpha=shadow_alpha,
                        outline=outline, shadow=shadow, alignment=7 if box else 5, margin=0 if box else SIDE, bold=not box).line()


def _chunk_times(sentences: Sequence[Sequence[Word]], parts: Sequence[Sequence[list[int]]], total_ms: int,
                 cuts: Sequence[int] = ()) -> list[list[tuple[int, int]]]:
    """Each chunk's (start, end): from its first word to its last word plus HOLD_MS, or to the next chunk when that
    starts sooner. ``cuts`` (#1168, the picture's cuts in ms): a sentence's last chunk ends at the first cut after its
    last word, never held into the next shot."""
    starts = [(s, c, sentences[s][chunk[0]].start_ms) for s, chunked in enumerate(parts) for c, chunk in enumerate(chunked)]
    out: list[list[tuple[int, int]]] = [[] for _ in parts]
    for position, (s, c, start) in enumerate(starts):
        last = sentences[s][parts[s][c][-1]].end_ms
        following = starts[position + 1][2] if position + 1 < len(starts) else total_ms
        end = following if following - last < HOLD_MS else last + HOLD_MS
        if cuts and c == len(parts[s]) - 1:
            end = min([end, *(cut for cut in cuts if last <= cut < end)])
        out[s].append((start, max(start + 10, min(end, total_ms))))
    return out


def layout_chunk(words: Sequence[str], style: str, size: int) -> list[float]:
    """The centre x of each word of a chunk centred on the frame, from the advance widths."""
    widths = [px(units(word), size) for word in words]
    gap = px(gap_units(style), size)
    total = sum(widths) + gap * max(0, len(words) - 1)
    out, x = [], WIDTH / 2 - total / 2
    for width in widths:
        out.append(x + width / 2)
        x += width + gap
    return out


def backdrop_box(words: Sequence[str], style: str, size: int, x: float, y: int) -> tuple[int, int, int, int, int]:
    """"Nền tối mờ sau chữ" (#1168) behind one chunk centred on (x, y): (left, top, width, height, corner radius)."""
    width = _half_up(px(chunk_width(words, style), size) * LOOKS[style].grow + 2 * BACKDROP_PAD * size)
    height = _half_up(BACKDROP_HEIGHT * size)
    return _half_up(x - width / 2), y - height // 2, width, height, _half_up(height * BACKDROP_RADIUS)


def _dynamic_track(options: Options, sentences: Sequence[Sequence[Word]], template: str, total_ms: int, *, safe: Any = None,
                   cuts: Sequence[int] = ()) -> Track:
    style = options.style
    look = LOOKS[style]
    size = font_size(style, options.font_scale)
    y = kinetic_y(template, options.position, safe, size)
    # #1168: Toàn màn hình's safe area centres the captions in its column and draws them stronger; with it or the backdrop
    # the chunks end tight
    centre = WIDTH // 2 if safe is None or template != "toan-man-hinh" else safe.x
    shift = centre - WIDTH // 2
    strong = safe is not None and template == "toan-man-hinh"
    tight = strong or options.backdrop
    outline, shadow = (look.outline + STRONG_OUTLINE, look.shadow + STRONG_SHADOW) if strong else (look.outline, look.shadow)
    text_c, high_c = options.text_color, options.highlight_color
    styles = [_style("Kinetic", size, text_c, outline, shadow, shadow_alpha=STRONG_SHADOW_ALPHA if strong else SHADOW_ALPHA)]
    if style == "word_box":
        styles.append(_style("KineticBox", 10, high_c, 0, 0, box=True))
    if options.backdrop:
        styles.append(_style("Backdrop", 10, 0x000000, 0, 0, box=True))
    texts = [[word.text for word in sentence] for sentence in sentences]
    parts = [chunks(words, style, options.font_scale, [word.marked for word in sentence]) for words, sentence in zip(texts, sentences)]
    times = _chunk_times(sentences, parts, total_ms, cuts if tight else ())
    events: list[str] = []
    t = layout._time
    for s, sentence in enumerate(sentences):
        words = texts[s]
        for c, chunk in enumerate(parts[s]):
            start, end = times[s][c]
            base = _floor10(start)
            span = f"{t(start, ass=True)},{t(end, ass=True)}"
            auto = keywords(words, chunk) if options.emphasize_keywords else set()
            coloured = auto | {index for index in chunk if sentence[index].marked}
            if options.backdrop:
                left, top, width, height, radius = backdrop_box([words[i] for i in chunk], style, size, centre, y)
                fade = f"\\fad({SLIDE[2]},{min(SLIDE[3], TIGHT_FADE_MS)})" if style == "slide_fade" else ""
                events.append(f"Dialogue: 0,{span},Backdrop,,0,0,0,,{{\\an7\\pos({left},{top}){fade}\\1c&H000000&\\1a&H{BACKDROP_ALPHA:02X}&"
                              f"\\bord0\\shad0\\p1}}{layout._rounded(width, height, radius)}{{\\p0}}")
            if style in ("pop_chunk", "slide_fade"):
                line = _inline(words, coloured, chunk, text_c, high_c)
                if style == "pop_chunk":
                    low, high, rest, up, settle = BOUNCE
                    tags = (f"\\an5\\pos({centre},{y})\\fscx{low}\\fscy{low}\\t(0,{up},\\fscx{high}\\fscy{high})"
                            f"\\t({up},{settle},\\fscx{rest}\\fscy{rest})")
                else:
                    rise, move, fade_in, fade_out = SLIDE
                    fade_out = min(fade_out, TIGHT_FADE_MS) if tight else fade_out
                    tags = f"\\an5\\move({centre},{y + rise},{centre},{y},0,{move})\\fad({fade_in},{fade_out})"
                events.append(f"Dialogue: 2,{span},Kinetic,,0,0,0,,{{{tags}}}{line}")
                continue
            xs = [x + shift for x in layout_chunk([words[i] for i in chunk], style, size)]
            # each word is on while it is spoken: from its start to the next word's (the chunk's end for the last)
            ons = [sentence[i].start_ms for i in chunk]
            offs = ons[1:] + [end]
            ink = layout.ink(high_c)
            previous_box: tuple[float, float] | None = None
            for k, index in enumerate(chunk):
                word = layout._text(words[index])
                if not word:
                    continue
                x = xs[k]
                on, off = max(0, ons[k] - base), max(0, offs[k] - base)
                own = high_c if index in coloured else text_c
                if style == "karaoke_pop":
                    grow, back = POP_MS
                    pop = _half_up(look.pop * 100)
                    tags = (f"\\an5\\pos({x:.0f},{y})\\1c&H{_ass_bgr(own)}&\\t({on},{on + COLOUR_MS},\\1c&H{_ass_bgr(high_c)}&)"
                            f"\\t({on},{on + grow},\\fscx{pop}\\fscy{pop})\\t({on + grow},{on + back},\\fscx100\\fscy100)")
                    if own != high_c:
                        tags += f"\\t({off},{off + COLOUR_MS},\\1c&H{_ass_bgr(own)}&)"
                    events.append(f"Dialogue: 2,{span},Kinetic,,0,0,0,,{{{tags}}}{word}")
                    continue
                # word_box: the box under the spoken word, moving in from the word before
                width = px(units(words[index]), size) + 2 * look.pad * EM * size
                height = _half_up(size * BOX_HEIGHT)
                left, top = x - width / 2, y - height / 2
                box_span = f"{t(ons[k], ass=True)},{t(offs[k], ass=True)}"
                w_px = max(1, _half_up(width))
                drawing = layout._rounded(w_px, height, _half_up(height * 0.28))
                if previous_box is None:
                    place = f"\\pos({left:.0f},{top:.0f})\\fad({COLOUR_MS},0)"
                else:
                    from_left, from_width = previous_box
                    ratio = _half_up(from_width / w_px * 100)
                    place = (f"\\move({from_left:.0f},{top:.0f},{left:.0f},{top:.0f},0,{BOX_MOVE_MS})"
                             f"\\fscx{ratio}\\t(0,{BOX_MOVE_MS},\\fscx100)")
                events.append(f"Dialogue: 1,{box_span},KineticBox,,0,0,0,,{{\\an7{place}\\1c&H{_ass_bgr(high_c)}&\\p1}}{drawing}{{\\p0}}")
                previous_box = (left, float(w_px))
                tags = (f"\\an5\\pos({x:.0f},{y})\\1c&H{_ass_bgr(own)}&"
                        f"\\t({on},{on + BOX_MOVE_MS},\\1c&H{_ass_bgr(ink)}&\\bord0\\shad0)"
                        f"\\t({off},{off + COLOUR_MS},\\1c&H{_ass_bgr(own)}&\\bord{outline}\\shad{shadow})")
                events.append(f"Dialogue: 2,{span},Kinetic,,0,0,0,,{{{tags}}}{word}")
    return Track(None, tuple(styles), tuple(events))


def track(options: Options, text: str, spoken: Sequence[tuple[str, int]], captions: Sequence[script.Caption], total_ms: int, *,
          template: str = "ban-tin", look: Any = None, outlined: bool = False,
          voiced: Sequence[tuple[int, int]] | None = None, lines: Sequence[speech.Line] | None = None,
          safe: Any = None, cuts: Sequence[int] = ()) -> Track:
    """The caption events of one video: ``text`` is the script as shown (with its marks: ``speech.shown``), ``spoken``
    its sentences as read (without them) with their lengths, ``captions`` the classic captions of those, ``voiced`` the
    sentences' spans without their silent ends (``voiced_spans``), ``lines`` the sentences when some piece shows other
    than it reads (``speech.lines``). ``safe`` is Toàn màn hình's safe area (``layout.Safe``) and ``cuts`` the
    picture's cuts in ms (#1168); without them, and without ``options.backdrop``, the track is the one before."""
    if not options.dynamic:
        return _classic_track(options, captions, text, template, look, outlined, safe if template == "toan-man-hinh" else None)
    return _dynamic_track(options, spoken_words(text, spoken, voiced, lines), template, total_ms, safe=safe, cuts=cuts)


def preview_data() -> dict[str, Any]:
    """What the desktop's preview needs to chunk, time and draw the styles like the render (``layout.json``)."""
    return {
        "styles": list(STYLES), "positions": list(POSITIONS), "defaultText": DEFAULT_TEXT, "defaultHighlight": DEFAULT_HIGHLIGHT,
        "minScale": MIN_SCALE, "maxScale": MAX_SCALE, "side": SIDE, "em": EM, "advance": ADVANCE, "fallbackAdvance": FALLBACK_ADVANCE,
        "horn": _HORN,
        "looks": {name: {"size": item.size, "minWords": item.min_words, "maxWords": item.max_words, "outline": item.outline,
                         "shadow": item.shadow, "grow": item.grow, "pop": item.pop, "gap": item.gap, "pad": item.pad}
                  for name, item in LOOKS.items()},
        "y": KINETIC_Y, "classicY": CLASSIC_Y, "holdMs": HOLD_MS, "popMs": list(POP_MS), "colourMs": COLOUR_MS,
        "bounce": list(BOUNCE), "slide": list(SLIDE), "boxMoveMs": BOX_MOVE_MS, "boxHeight": BOX_HEIGHT, "shadowAlpha": SHADOW_ALPHA,
        "backdrop": {"alpha": BACKDROP_ALPHA, "height": BACKDROP_HEIGHT, "pad": BACKDROP_PAD, "radius": BACKDROP_RADIUS},
        "strong": {"outline": STRONG_OUTLINE, "shadow": STRONG_SHADOW, "shadowAlpha": STRONG_SHADOW_ALPHA}, "tightFadeMs": TIGHT_FADE_MS,
        "pauses": PAUSES, "units": sorted(UNITS), "maxKeywordShare": MAX_KEYWORD_SHARE, "maxMarkedRun": MAX_MARKED_RUN,
        "chunkCost": {"chunk": CHUNK_COST, "missing": MISSING_COST, "lone": LONE_COST, "insideClause": INSIDE_CLAUSE_COST},
        "clauseEnd": _CLAUSE_END, "strip": _STRIP, "lead": script.LEAD_MS, "gap": script.GAP_MS, "tail": script.TAIL_MS,
    }
