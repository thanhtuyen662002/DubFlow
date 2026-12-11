"""Fitting a documentary's on-screen words into their room (#1269): number cards, the hero card, lower-thirds and the
data slides' labels and notes are wrapped onto more lines and set smaller, never cut.

The overlays are drawn by libass in Segoe UI (the slides' small capitals in Consolas). Nothing here opens the font: a
word's width is estimated from Segoe UI's advance widths (in em, per character; bold about 7 % wider; Consolas 0.55 em
and the style's 1 px spacing) with a small margin, so the estimate errs wide and a text it says fits does fit. ``fit`` tries one line at the full size, then more lines (at most ``lines``, broken at words,
as even as it can), then smaller sizes down to ``smallest`` of the full size; a text that still does not fit takes one
more line at the smallest size and says it did not fit (``Fit.fits``), so the script check can warn about it. A single
word wider than the room is set small enough to fit when it can.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

# Segoe UI advance widths in em (regular). Letters not listed take their base letter's width ("ä" as "a").
_WIDTHS: dict[str, float] = {
    **dict(zip("abcdefghijklmnopqrstuvwxyz", (0.52, 0.60, 0.47, 0.60, 0.54, 0.33, 0.60, 0.59, 0.25, 0.25, 0.51, 0.25,
                                              0.90, 0.59, 0.60, 0.60, 0.60, 0.36, 0.43, 0.35, 0.59, 0.50, 0.76, 0.49,
                                              0.50, 0.46))),
    **dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", (0.66, 0.60, 0.65, 0.73, 0.53, 0.50, 0.72, 0.75, 0.27, 0.37, 0.60, 0.48,
                                              0.93, 0.78, 0.78, 0.58, 0.78, 0.62, 0.55, 0.55, 0.73, 0.64, 0.97, 0.61,
                                              0.57, 0.58))),
    **dict.fromkeys("0123456789", 0.56),
    " ": 0.27, ".": 0.22, ",": 0.22, ":": 0.22, ";": 0.22, "!": 0.25, "?": 0.43, "'": 0.20, "’": 0.20, '"': 0.36,
    "-": 0.39, "–": 0.50, "—": 1.00, "(": 0.30, ")": 0.30, "[": 0.30, "]": 0.30, "/": 0.40, "\\": 0.40, "%": 0.83,
    "$": 0.56, "€": 0.56, "£": 0.56, "¥": 0.56, "&": 0.77, "+": 0.68, "=": 0.68, "≈": 0.68, "~": 0.68, "×": 0.68,
    "<": 0.68, ">": 0.68, "°": 0.39, "#": 0.60, "*": 0.43, "_": 0.43, "|": 0.25, "…": 0.75, "·": 0.22, "→": 0.90,
}
_DEFAULT = 0.62
BOLD = 1.07
MARGIN = 1.04
MONO, MONO_SPACING = 0.55, 1.0
# Each step down when a text needs a smaller size.
STEP = 0.05


def char_width(character: str) -> float:
    """One character's advance in em."""
    if character in _WIDTHS:
        return _WIDTHS[character]
    import unicodedata
    base = unicodedata.normalize("NFKD", character)[:1]
    return _WIDTHS.get(base, _DEFAULT)


def width(text: str, size: float, *, bold: bool = False, mono: bool = False) -> float:
    """The estimated width in pixels of ``text`` on one line set at ``size`` px (``mono``: in Consolas)."""
    if mono:
        return len(text) * (MONO * size + MONO_SPACING) * MARGIN
    return sum(char_width(character) for character in text) * size * (BOLD if bold else 1.0) * MARGIN


@dataclass(frozen=True)
class Fit:
    """``lines`` set at ``size`` px; ``fits`` False when the text needed more lines than it was allowed."""

    lines: tuple[str, ...]
    size: int
    fits: bool

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def _split(words: list[str], count: int, size: float, bold: bool, mono: bool = False) -> tuple[list[str], float]:
    """``words`` on ``count`` lines (fewer when there are fewer words) with the widest line as narrow as it can be."""
    count = max(1, min(count, len(words)))
    if count == 1:
        line = " ".join(words)
        return [line], width(line, size, bold=bold, mono=mono)
    best: tuple[float, list[str]] | None = None
    for cut in range(1, len(words) - count + 2):
        head = " ".join(words[:cut])
        rest, widest = _split(words[cut:], count - 1, size, bold, mono)
        lines = [head] + rest
        widest = max(widest, width(head, size, bold=bold, mono=mono))
        if best is None or widest < best[0] - 1e-9:
            best = (widest, lines)
    assert best is not None
    return best[1], best[0]


def fit(text: str, size: int, room: float, *, lines: int = 2, smallest: float = 0.8, bold: bool = False,
        mono: bool = False) -> Fit:
    """``text`` in at most ``lines`` lines no wider than ``room`` px: the full ``size`` first, more lines, then smaller
    down to ``smallest`` of it; past that one more line at the smallest size, not fitting."""
    words = " ".join(str(text).split()).split(" ")
    if words == [""]:
        return Fit(("",), size, True)
    low = max(1, int(math.floor(size * smallest)))
    scale = 1.0
    while True:
        current = max(low, int(round(size * scale)))
        for count in range(1, lines + 1):
            split, widest = _split(words, count, current, bold, mono)
            if widest <= room:
                return Fit(tuple(split), current, True)
        if current <= low:
            break
        scale -= STEP
    split, widest = _split(words, lines + 1, low, bold, mono)
    return Fit(tuple(split), low, widest <= room)


def lines_needed(text: str, size: int, room: float, *, smallest: float = 0.8, bold: bool = False, mono: bool = False,
                 most: int = 4) -> int:
    """How many lines ``text`` needs at the smallest size it may take (for the script's warnings)."""
    words = " ".join(str(text).split()).split(" ")
    low = max(1, int(math.floor(size * smallest)))
    for count in range(1, most + 1):
        if _split(words, count, low, bold, mono)[1] <= room:
            return count
    return most + 1


def cut_words(text: str, limit: int) -> tuple[str, bool]:
    """``text`` no longer than ``limit`` characters, shortened at a word with an ellipsis when it was longer; and
    whether it was shortened. A text without a space in reach is cut where it must."""
    if len(text) <= limit:
        return text, False
    head = text[:max(1, limit - 1)]
    if " " in head.strip():
        head = head.rstrip().rsplit(" ", 1)[0]
    return head.rstrip(" ,;:–-") + "…", True


__all__ = ["Fit", "char_width", "cut_words", "fit", "lines_needed", "width"]
