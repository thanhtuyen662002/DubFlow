"""Spec sentences: narration lines dense with numbers (Issue #1254, feedback on films 01–06).

A sentence with two or more number expressions ("617 feet", "5.8 million", "two miles", "zweihundertvierzig Meter")
is a spec sentence. Over a spec sentence the picture should change to something the eye can hold on to (a medium or
close shot, a graphic or a card) at least every ``matcher.SPEC_RELIEF`` seconds: aerials under a list of numbers
lose the viewer (``matcher``, ``filmqa`` variety check).

Years (1800–2099 written in digits, or a spelled year after "Jahr", "im", "seit"…) and a lone "one"/"ein" are not
numbers here: "in 2011" or "one of the largest" carry no figure.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

# How many number expressions make a spec sentence.
SPEC_NUMBERS = 2

_WORDS_EN = frozenset((
    "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen "
    "nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred hundreds thousand thousands million "
    "millions billion billions trillion trillions dozen dozens half quarter twice triple double").split())
_WORDS_DE = frozenset((
    "million millionen milliarde milliarden billion billionen dutzend dutzende hälfte halb halbe halben halber doppelt "
    "doppelte doppelten dreifach vierfach zweimal dreimal viermal fünfmal zehnmal hundertmal tausendmal viertel "
    "dreiviertel").split())
# German numbers are written as one word ("zweihundertvierzig"): a word made only of these parts is a number.
_PARTS_DE = sorted(("null zwei zwo drei vier fünf sechs sieben sieb sech acht neun zehn elf zwölf zwanzig dreißig "
                    "dreissig vierzig fünfzig sechzig siebzig achtzig neunzig hundert tausend und ein eins eine").split(),
                   key=len, reverse=True)
_ARTICLE_DE = frozenset(("ein", "eins", "eine", "einen", "einem", "einer", "eines", "und"))
_DIGITS = re.compile(r"^[$€£¥~≈]?\d[\d,.]*(%|x|st|nd|rd|th|s|m|km|t|kg|mw|gw|kw)?$", re.I)
_YEAR = re.compile(r"^(1[89]\d\d|20\d\d)s?$")
_YEAR_WORDS_DE = frozenset(("jahr", "jahre", "jahren", "jahres", "im", "seit", "bis", "ab", "anno", "von", "frühjahr",
                            "sommer", "herbst", "winter"))
_JOIN = {"en": frozenset(("and", "-", "to", "point", "a")), "de": frozenset(("und", "-", "bis", "komma", "oder"))}
_TOKEN = re.compile(r"[$€£¥~≈]?\d[\d,.]*(?:%|x|st|nd|rd|th|s|m|km|t|kg|mw|gw|kw)?|[^\W\d_]+|-", re.I)


def _german_number(word: str) -> bool:
    """Whether ``word`` is a spelled German number ("dreihundertvierzig"), not an article."""
    if word in _WORDS_DE:
        return True
    if word in _ARTICLE_DE:
        return False
    rest, parts = word, 0
    while rest:
        for part in _PARTS_DE:
            if rest.startswith(part):
                rest, parts = rest[len(part):], parts + 1
                break
        else:
            return False
    return parts > 0


def _german_value(word: str) -> int | None:
    """The value of a spelled German number up to 9999 (enough to tell a year), else None."""
    units = {"ein": 1, "eins": 1, "eine": 1, "zwei": 2, "zwo": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sech": 6,
             "sieben": 7, "sieb": 7, "acht": 8, "neun": 9}
    teens = {"zehn": 10, "elf": 11, "zwölf": 12}
    tens = {"zwanzig": 20, "dreißig": 30, "dreissig": 30, "vierzig": 40, "fünfzig": 50, "sechzig": 60, "siebzig": 70,
            "achtzig": 80, "neunzig": 90}

    def below_hundred(text: str) -> int | None:
        if not text:
            return 0
        if text in teens:
            return teens[text]
        if text in tens:
            return tens[text]
        if text in units:
            return units[text]
        for unit, value in units.items():
            if text.startswith(unit) and text[len(unit):] == "zehn":
                return value + 10
            if text.startswith(unit + "und") and text[len(unit) + 3:] in tens:
                return value + tens[text[len(unit) + 3:]]
        return None

    total, rest = 0, word
    for name, scale in (("tausend", 1000), ("hundert", 100)):
        if name in rest:
            head, rest = rest.split(name, 1)
            value = below_hundred(head) if head else 1
            if value is None:
                return None
            total += (value or 1) * scale
    tail = below_hundred(rest)
    return None if tail is None else total + tail


def numbers(text: str, language: str = "en") -> list[str]:
    """The number expressions in one narration sentence: runs of digit groups or spelled numbers ("5.8 million",
    "two miles", "zweihundert Meter"), joined across "and"/"to"/"und"/"bis", without years and a lone "one"."""
    german = language == "de"
    joins = _JOIN["de" if german else "en"]
    tokens = _TOKEN.findall(text.replace("–", "-").replace("—", "-"))
    found: list[str] = []
    run: list[str] = []

    def close() -> None:
        while run and run[-1] in joins:
            run.pop()
        if run:
            found.append(" ".join(run))
        run.clear()

    previous = ""
    for token in tokens:
        word = token.strip(".,").lower()
        digits = bool(_DIGITS.match(word))
        is_year = digits and bool(_YEAR.match(word))
        spelled = (_german_number(word) if german else word in _WORDS_EN) and not digits
        if german and spelled and previous in _YEAR_WORDS_DE:
            value = _german_value(word)
            is_year = value is not None and 1800 <= value <= 2099
        if (digits or spelled) and not is_year:
            run.append(word)
        elif run and word in joins:
            run.append(word)
        else:
            close()
        previous = word
    close()
    return found


def is_spec(text: str, language: str = "en") -> bool:
    return len(numbers(text, language)) >= SPEC_NUMBERS


def spans(sentences: Iterable[Any], language: str = "en") -> tuple[tuple[float, float], ...]:
    """The (start, end) film times of the spec sentences among a timeline scene's ``sentences`` ({text, start, end})."""
    found = []
    for item in sentences or ():
        if not isinstance(item, dict) or not isinstance(item.get("text"), str):
            continue
        try:
            start, end = float(item["start"]), float(item["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if end > start and is_spec(item["text"], language):
            found.append((round(start, 3), round(end, 3)))
    return tuple(found)
