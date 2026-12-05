"""What a Bán hàng caption shows and what the voice reads (Issue #1153, ADR-0067).

A script may hold ``[display|spoken]``: the captions (``captions.ass``, ``captions-<n>.srt``) show ``display``, the voice
reads ``spoken``. It works inside or around ``**…**`` marks: ``**[169K|một trăm sáu mươi chín nghìn]**`` and
``[**169K**|một trăm sáu mươi chín nghìn]`` both colour 169K.

For VieNeu (``read_numbers``), numbers and units written in digits are read as Vietnamese words while the captions
keep the digits: ``169.000đ``, ``169k`` and ``169K`` → "một trăm sáu mươi chín nghìn", ``1,5 triệu`` → "một triệu
rưỡi", ``15%`` → "mười lăm phần trăm", ``3s`` → "ba giây", ``65W`` → "sáu mươi lăm oát", ``2000mAh`` → "hai nghìn mi li
am pe", ``4K`` → "bốn ca". The spoken part of a ``[display|spoken]`` is read as written.

A script with neither keeps the sentences of before (``script.sentences`` of the script without its marks), so its
narration, captions and reuse stay character for character those of before.

Each piece (a ``[display|spoken]`` or a number) stands in the script as one private-use character while the script is
cut into sentences and captions, so a piece is never cut in two and a ``.`` in ``169.000đ`` ends no sentence. A sentence
is bounded by what is read (``script.MAX_SPOKEN_CHARS``), a caption by what is shown (``script.MAX_CAPTION_CHARS``)
and timed by what is read.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Sequence

from . import script

MARK = "**"
# The pieces' stand-ins: Unicode's private use area, which no voice or caption needs.
BASE = 0xE000
LAST = 0xF8FF
MAX_DISPLAY = 120
MAX_SPOKEN = 240

# [display|spoken] on one line, without brackets or bars inside.
_PAIR = re.compile(r"\[([^\[\]|\n]+)\|([^\[\]|\n]+)\]")


# ---- **từ khóa** marks -------------------------------------------------------------------------------------------------

def mark_spans(text: str) -> list[int]:
    """Where each ``**`` that opens or closes a mark starts; a last one left open is not a mark."""
    found, at = [], text.find(MARK)
    while at >= 0:
        found.append(at)
        at = text.find(MARK, at + len(MARK))
    return found[: len(found) - len(found) % 2]


def has_marks(text: str) -> bool:
    return bool(mark_spans(text))


def unmarked(text: str) -> str:
    """The text without the ``**`` of its marks."""
    spans = set(mark_spans(text))
    out, at = [], 0
    while at < len(text):
        if at in spans:
            at += len(MARK)
            continue
        out.append(text[at])
        at += 1
    return "".join(out)


# ---- [display|spoken] ---------------------------------------------------------------------------------------------------

def _pair(match: re.Match[str]) -> tuple[str, str] | None:
    """The pair's display (marks kept) and spoken text (marks dropped), or None when it is not one: either part empty,
    too long, or a spoken part with nothing to read."""
    display, spoken = " ".join(match.group(1).split()), " ".join(unmarked(match.group(2)).split())
    if not unmarked(display).strip() or len(display) > MAX_DISPLAY or len(spoken) > MAX_SPOKEN:
        return None
    if not any(ch.isalnum() for ch in spoken):
        return None
    return display, spoken


def has_pairs(text: str) -> bool:
    return any(_pair(match) is not None for match in _PAIR.finditer(text))


def shown(text: str) -> str:
    """The script as the captions show it: each ``[display|spoken]`` as its display (its ``**`` marks kept)."""
    return _PAIR.sub(lambda match: (found[0] if (found := _pair(match)) else match.group()), text)


def said(text: str) -> str:
    """The script with each ``[display|spoken]`` as its spoken part (no number reading)."""
    return _PAIR.sub(lambda match: (found[1] if (found := _pair(match)) else match.group()), text)


# ---- Vietnamese numbers ------------------------------------------------------------------------------------------------

DIGIT_WORDS = ("không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín")
_GROUP_NAMES = ("", "nghìn", "triệu", "tỷ", "nghìn tỷ")
MAX_DIGITS = 15


def _triple(value: int, inner: bool) -> list[str]:
    """0–999 in words; ``inner``: a group after the first, which says "không trăm" and "lẻ"."""
    hundreds, tens, ones = value // 100, value // 10 % 10, value % 10
    words: list[str] = []
    if hundreds or inner:
        words += [DIGIT_WORDS[hundreds], "trăm"]
    if tens == 0:
        if ones:
            if hundreds or inner:
                words.append("lẻ")
            words.append(DIGIT_WORDS[ones])
    elif tens == 1:
        words.append("mười")
        if ones:
            words.append("lăm" if ones == 5 else DIGIT_WORDS[ones])
    else:
        words += [DIGIT_WORDS[tens], "mươi"]
        if ones:
            words.append({1: "mốt", 4: "tư", 5: "lăm"}.get(ones, DIGIT_WORDS[ones]))
    return words


def digits_one_by_one(digits: str) -> str:
    return " ".join(DIGIT_WORDS[int(ch)] for ch in digits)


def integer(digits: str) -> str:
    """A whole number in words: "169" "một trăm sáu mươi chín", "2000" "hai nghìn", "1005" "một nghìn không trăm lẻ
    năm". A number with a leading zero ("09…") or more than 15 digits is read digit by digit."""
    if len(digits) > 1 and digits.startswith("0") or len(digits) > MAX_DIGITS:
        return digits_one_by_one(digits)
    value = int(digits)
    if value == 0:
        return "không"
    groups: list[int] = []
    while value:
        groups.insert(0, value % 1000)
        value //= 1000
    words: list[str] = []
    for position, group in enumerate(groups):
        if group:
            words += _triple(group, inner=position > 0)
            name = _GROUP_NAMES[len(groups) - 1 - position]
            if name:
                words.append(name)
    return " ".join(words)


def _fraction(digits: str) -> str:
    """The part after the decimal mark: "5" "năm", "35" "ba mươi lăm", "05" "không năm"."""
    return integer(digits) if len(digits) <= 3 and not digits.startswith("0") else digits_one_by_one(digits)


@dataclass(frozen=True)
class Number:
    """A number as written: its whole part, decimal part and decimal mark ("phẩy" for ``,``, "chấm" for ``.``)."""
    whole: str
    fraction: str = ""
    mark: str = ""

    def words(self) -> str:
        return integer(self.whole) + (f" {self.mark} {_fraction(self.fraction)}" if self.fraction else "")

    def times(self, unit: int) -> int | None:
        """The number × ``unit`` when that is whole ("1,5" × 1 000 000 = 1 500 000), else None."""
        if len(self.whole) > MAX_DIGITS or len(self.fraction) > 9:
            return None
        scaled = int(self.whole) * unit
        if self.fraction:
            top, bottom = int(self.fraction) * unit, 10 ** len(self.fraction)
            if top % bottom:
                return None
            scaled += top // bottom
        return scaled


def parse_number(text: str) -> Number:
    """``169.000``, ``1.500.000`` (a dot before each group of three marks thousands), ``1,5`` (a comma is the decimal
    mark), ``1.234,5``, ``5.3`` (a dot before other than three digits is read "chấm")."""
    if "." in text and "," in text:
        whole, _, fraction = text.partition(",")
        return Number(whole.replace(".", ""), fraction.replace(",", ""), "phẩy")
    for mark, name in ((".", "chấm"), (",", "phẩy")):
        if mark in text:
            parts = text.split(mark)
            if all(len(part) == 3 for part in parts[1:]) and (mark == "." or len(parts) > 2):
                return Number("".join(parts))
            return Number(parts[0], "".join(parts[1:]), name)
    return Number(text)


_SCALES = (("tỷ", 10 ** 9), ("triệu", 10 ** 6), ("nghìn", 10 ** 3))


def money(value: int) -> str:
    """An amount of đồng as said when selling: "169 nghìn", "1 triệu rưỡi", "1 triệu 2", "199 nghìn 9"; under a
    thousand with "đồng"."""
    if value < 1000:
        return f"{integer(str(value))} đồng"
    for name, unit in _SCALES:
        if value >= unit:
            head, rest = divmod(value, unit)
            if len(str(head)) > 3:  # a thousand million and more: in full
                break
            if rest == 0:
                return f"{integer(str(head))} {name}"
            if rest * 2 == unit:
                return f"{integer(str(head))} {name} rưỡi"
            tenth = unit // 10
            if rest % tenth == 0:
                return f"{integer(str(head))} {name} {({1: 'mốt', 4: 'tư'}).get(rest // tenth, DIGIT_WORDS[rest // tenth])}"
            break
    return integer(str(value))


# Units written right after a number (case matters: "4G" is a network, "4g" four grams).
UNITS = {
    "%": "phần trăm", "s": "giây", "ms": "mi li giây", "h": "giờ",
    "W": "oát", "w": "oát", "kW": "ki lô oát", "KW": "ki lô oát", "kw": "ki lô oát",
    "mAh": "mi li am pe", "mah": "mi li am pe", "MAH": "mi li am pe", "Ah": "am pe giờ", "mA": "mi li am pe", "A": "am pe",
    "V": "vôn", "v": "vôn", "Hz": "héc", "hz": "héc", "kHz": "ki lô héc", "GHz": "ghi ga héc",
    "GB": "ghi ga bai", "Gb": "ghi ga bai", "TB": "tê ra bai", "MB": "mê ga bai",
    "mm": "mi li mét", "cm": "xen ti mét", "m": "mét", "km": "ki lô mét",
    "kg": "ki lô gam", "g": "gam", "mg": "mi li gam", "ml": "mi li lít", "l": "lít", "L": "lít",
    "°": "độ", "°C": "độ xê", "x": "lần", "X": "lần", "G": "gờ",
}
MONEY_UNITS = frozenset(("đ", "₫", "vnđ", "VNĐ", "Vnđ", "vnd", "VND"))
# "4K" is a picture size, "169K" a price; a price word just before ("giá 8K") makes it a price.
PICTURE_K = frozenset(("2", "4", "8"))
PRICE_WORDS = frozenset(("giá", "chỉ", "còn", "từ", "tầm", "khoảng", "giảm", "rẻ", "mua", "bán", "ship", "phí", "tặng",
                         "voucher", "sale", "deal", "trị", "hơn", "dưới", "thêm", "bớt", "đãi", "đồng"))

_NUMBER = re.compile(
    r"(?<![\w.,:/])(?P<number>\d+(?:[.,]\d+)*)"
    r"(?:(?P<tr>tr)(?P<tenth>\d)?(?!\w)"
    r"|\s?(?P<money>đ|₫|vnđ|VNĐ|Vnđ|vnd|VND)(?!\w)"
    r"|\s?(?P<percent>%)"
    r"|(?P<unit>[A-Za-z°]+)(?!\w)"
    r"|\s+(?P<scale>nghìn|ngàn|triệu|tỷ|tỉ)(?!\w)"
    r"|(?![\w.,]?\w)(?![:/]\d))")


def _previous_word(text: str, at: int) -> str:
    words = text[:at].split()
    return words[-1].strip(".,;:!?…\"'“”‘’()").lower() if words else ""


def read_number(match: re.Match[str], text: str) -> str | None:
    """What VieNeu should say for one number match of ``_NUMBER`` in ``text``, or None to leave it as written."""
    number = parse_number(match.group("number"))
    if match.group("tr") is not None:
        tenth = match.group("tenth")
        value = number.times(10 ** 6) if not tenth else (None if number.fraction else number.times(10 ** 6) + int(tenth) * 10 ** 5)
        return money(value) if value is not None else None
    if match.group("money") is not None:
        value = number.times(1)
        return money(value) if value is not None else f"{number.words()} đồng"
    if match.group("percent") is not None:
        return f"{number.words()} phần trăm"
    if match.group("scale") is not None:
        scale = {"ngàn": "nghìn", "tỉ": "tỷ"}.get(match.group("scale"), match.group("scale"))
        value = number.times(dict(_SCALES)[scale])
        return money(value) if value is not None else f"{number.words()} {scale}"
    unit = match.group("unit")
    if unit is not None:
        if unit in ("k", "K"):
            if (unit == "K" and number.whole in PICTURE_K and not number.fraction
                    and _previous_word(text, match.start()) not in PRICE_WORDS):
                return f"{integer(number.whole)} ca"
            value = number.times(1000)
            return money(value) if value is not None else f"{number.words()} nghìn"
        if unit not in UNITS:
            return None  # a model name or code ("A15", "1080p", "60fps"): as written
        return f"{number.words()} {UNITS[unit]}"
    return number.words()


def number_spans(text: str) -> list[tuple[int, int, str]]:
    """Each number of ``text`` VieNeu should say in words: (start, end, words)."""
    out = []
    for match in _NUMBER.finditer(text):
        words = read_number(match, text)
        if words is not None:
            out.append((match.start(), match.end(), words))
    return out


def read_aloud(text: str) -> str:
    """``text`` with its numbers and units in Vietnamese words, as VieNeu is given them."""
    out, at = [], 0
    for start, end, words in number_spans(text):
        out += [text[at:start], words]
        at = end
    return "".join(out + [text[at:]])


# ---- the script as pieces ---------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Piece:
    display: str
    spoken: str


_STAND_INS = re.compile(f"[{chr(BASE)}-{chr(LAST)}]")


def _is_stand_in(ch: str) -> bool:
    return BASE <= ord(ch) <= LAST


@dataclass(frozen=True)
class Line:
    """One sentence the voice reads: ``masked`` holds each piece as the private-use character ``BASE + index``."""

    masked: str
    pieces: tuple[Piece, ...] = ()

    def expand(self, text: str, *, spoken: bool) -> str:
        if not self.pieces:
            return text
        return "".join((self.pieces[ord(ch) - BASE].spoken if spoken else self.pieces[ord(ch) - BASE].display)
                       if _is_stand_in(ch) else ch for ch in text)

    @property
    def spoken(self) -> str:
        """What the voice reads."""
        return self.expand(self.masked, spoken=True)

    @property
    def display(self) -> str:
        """What the captions show (without marks)."""
        return self.expand(self.masked, spoken=False)

    def caption_chunks(self) -> list[tuple[str, int]]:
        """The captions this sentence is shown as, each with its share of the speech: what it reads, in characters."""
        if not self.pieces:
            return [(chunk, len(chunk)) for chunk in script.caption_chunks(self.masked)]
        chunks = script.bounded(self.masked, script.MAX_CAPTION_CHARS, size=lambda part: len(self.expand(part, spoken=False)))
        return [(self.expand(chunk, spoken=False), len(self.expand(chunk, spoken=True))) for chunk in chunks]


def pieces(text: str, *, read_numbers: bool) -> tuple[str, tuple[Piece, ...]]:
    """The script without its marks, each ``[display|spoken]`` and (``read_numbers``) each number to say in words
    standing as one private-use character, and the pieces in order. A script without pieces comes back as it is."""
    plain = unmarked(text)
    found: list[Piece] = []
    out: list[str] = []

    def literal(part: str) -> None:
        part = _STAND_INS.sub(" ", part)  # a stand-in the script itself held would be taken for a piece
        if not read_numbers:
            out.append(part)
            return
        at = 0
        for start, end, words in number_spans(part):
            out.append(part[at:start])
            found.append(Piece(" ".join(part[start:end].split()), words))
            out.append(chr(BASE + len(found) - 1))
            at = end
        out.append(part[at:])

    at = 0
    for match in _PAIR.finditer(plain):
        pair = _pair(match)
        if pair is None:
            continue
        literal(plain[at:match.start()])
        found.append(Piece(unmarked(pair[0]), pair[1]))
        out.append(chr(BASE + len(found) - 1))
        at = match.end()
    literal(plain[at:])
    if not found:
        return plain, ()
    if BASE + len(found) - 1 > LAST:
        raise ValueError("too many pieces")
    return "".join(out), tuple(found)


def lines(text: str, *, read_numbers: bool) -> list[Line]:
    """The sentences the voice reads, each one request: ``text`` is the script as written (marks, pairs)."""
    masked, found = pieces(text, read_numbers=read_numbers)
    if not found:
        return [Line(sentence) for sentence in script.sentences(masked)]
    spoken_size = lambda part: sum(len(found[ord(ch) - BASE].spoken) if _is_stand_in(ch) else 1 for ch in part)
    return [Line(sentence, found) for sentence in script.sentences(masked, size=spoken_size, atom=_is_stand_in)]


def special(said_lines: Sequence[Line]) -> bool:
    """Whether any sentence shows other than it reads."""
    return any(line.pieces for line in said_lines)
