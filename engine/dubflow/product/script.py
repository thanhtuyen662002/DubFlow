"""A narration script as spoken sentences, and captions timed to their speech."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Callable, Sequence

# One VieNeu request; well under the native process's 512-character limit.
MAX_SPOKEN_CHARS = 180
# One caption: two lines at most in the template's panel.
MAX_CAPTION_CHARS = 48
LEAD_MS = 300
GAP_MS = 250
TAIL_MS = 700

_SENTENCE = re.compile(r"[^.!?…\n]+[.!?…]*")
_CLAUSE = re.compile(r"[^,;:]+[,;:]?")


@dataclass(frozen=True)
class Caption:
    start_ms: int
    end_ms: int
    text: str


def _words(text: str, limit: int, size: Callable[[str], int] = len) -> list[str]:
    """Greedy word wrap into pieces of at most ``limit`` characters (as ``size`` counts them)."""
    pieces: list[str] = []
    current = ""
    for word in text.split():
        word = word[:limit]
        candidate = f"{current} {word}" if current else word
        if size(candidate) <= limit:
            current = candidate
        else:
            pieces.append(current)
            current = word
    if current:
        pieces.append(current)
    return pieces


def bounded(text: str, limit: int, size: Callable[[str], int] = len) -> list[str]:
    """Split at clause punctuation first, then between words. ``size`` counts a text's characters: a script whose
    pieces show other than they read (``speech.Line``) counts what is read or what is shown."""
    if size(text) <= limit:
        return [text]
    pieces: list[str] = []
    current = ""
    for clause in (match.group().strip() for match in _CLAUSE.finditer(text)):
        if not clause:
            continue
        candidate = f"{current} {clause}" if current else clause
        if size(candidate) <= limit:
            current = candidate
            continue
        if current:
            pieces.append(current)
        if size(clause) <= limit:
            current = clause
        else:
            *whole, current = _words(clause, limit, size)
            pieces.extend(whole)
    if current:
        pieces.append(current)
    return pieces


def sentences(script: str, size: Callable[[str], int] = len, atom: Callable[[str], bool] | None = None) -> list[str]:
    """The script's sentences, each short enough to speak in one request. ``atom`` tells a piece's stand-in
    (``speech``), which is something to read though not a letter."""
    spoken: list[str] = []
    for match in _SENTENCE.finditer(script):
        text = " ".join(match.group().split())
        if any(character.isalnum() or (atom is not None and atom(character)) for character in text):
            spoken.extend(bounded(text, MAX_SPOKEN_CHARS, size))
    return spoken


def caption_chunks(sentence: str) -> list[str]:
    """The captions one spoken sentence is shown as, in order."""
    return bounded(sentence, MAX_CAPTION_CHARS)


def captions(spoken: list[tuple[str, int]], shown: Sequence[Sequence[tuple[str, int]]] | None = None) -> tuple[list[Caption], int]:
    """Captions for sentences spoken one after another, and the total length.

    ``spoken`` holds each sentence with its speech duration. A sentence longer
    than one caption shares its time between captions by character count.
    ``shown`` (Issue #1153), one per sentence, gives the captions to show instead
    of the sentence's own, each with what it reads in characters
    (``speech.Line.caption_chunks``).
    """
    result: list[Caption] = []
    cursor = LEAD_MS
    for index, (text, duration_ms) in enumerate(spoken):
        chunks = list(shown[index]) if shown is not None else [(chunk, len(chunk)) for chunk in caption_chunks(text)]
        total = sum(weight for _, weight in chunks) or 1
        start, used = cursor, 0
        for chunk, weight in chunks:
            used += weight
            end = cursor + duration_ms * used // total
            result.append(Caption(start, end, chunk))
            start = end
        cursor += duration_ms + GAP_MS
    return result, cursor - GAP_MS + TAIL_MS
