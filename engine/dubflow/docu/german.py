"""German for documentaries in the film language ``de`` (#1183, ADR-0069).

* ``spoken``: the narration as the voice should read it. ElevenLabs Multilingual read "7,5" as "seven five" and
  "145 Meter" with English numbers, so numbers, units and symbols are spelled out the way a German narrator says
  them: 2025 -> zweitausendfünfundzwanzig, 7,5 -> sieben Komma fünf, 12.000 -> zwölftausend, 2,8 Mrd. € -> zwei
  Komma acht Milliarden Euro, 3. Mai -> dritten Mai. The script, the timeline and the captions keep the digits.
* ``parse`` / ``figure`` / ``big``: German number format (12.000; 7,5; 2,8 Milliarden).
* ``WEAK``: the words a caption line or cue must not end on (articles, prepositions, conjunctions, auxiliaries).
* ``ABBREVIATIONS``: a period after these does not end a sentence.
"""
from __future__ import annotations

import re

ONES = ("null", "eins", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun", "zehn", "elf", "zwölf",
        "dreizehn", "vierzehn", "fünfzehn", "sechzehn", "siebzehn", "achtzehn", "neunzehn")
TENS = ("", "", "zwanzig", "dreißig", "vierzig", "fünfzig", "sechzig", "siebzig", "achtzig", "neunzig")
MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November",
          "Dezember")
# Nouns an ordinal number stands before ("im 21. Jahrhundert", "der 2. Weltkrieg"), besides the months.
ORDINAL_NOUNS = MONTHS + ("Jahrhundert", "Jahrhunderts", "Jahrtausend", "Jahrtausends", "Weltkrieg", "Weltkriegs",
                          "Stock", "Stockwerk", "Platz", "Bauabschnitt", "Abschnitt", "Etappe", "Generation", "Mal")
# A period after these (lower-cased, without their own periods) does not end a sentence. "z. B." and "d. h." are
# written with a space, so their first letters are here too.
ABBREVIATIONS = frozenset({"z", "b", "d", "h", "u", "a", "v", "s", "zb", "dh", "ua", "va", "ca", "nr", "mio", "mrd",
                           "bio", "tsd", "bzw", "usw", "etc", "dr", "prof", "st", "abs", "evtl", "inkl", "zzgl", "vgl",
                           "jh", "jhd", "mind", "max", "min", "rd", "sog", "ggf", "bspw", "vs", "co", "str", "mt"})
WEAK = frozenset("""der die das den dem des ein eine einen einem einer eines kein keine keinen keinem keiner
und oder aber denn sondern doch als wie wenn weil dass ob damit bis während nachdem bevor obwohl sobald
in im an am auf aus bei mit nach von vom zu zum zur für über unter vor hinter neben zwischen durch gegen ohne um
seit je pro ins ans aufs beim
ist sind war waren wird werden wurde wurden hat haben hatte hatten kann können muss müssen soll sollen
sein seine seiner seinen seinem ihr ihre ihren ihrem ihrer dieser diese dieses diesen diesem jeder jede jedes
es er sie wir man nur fast rund etwa knapp mehr weniger noch schon so sehr auch nicht nie""".split())

_SCALES = ((10 ** 12, "Billion", "Billionen"), (10 ** 9, "Milliarde", "Milliarden"), (10 ** 6, "Million", "Millionen"))
# Spoken units after a number; longest first, so km² wins over km and m.
_UNITS = (("km/h", "Kilometer pro Stunde"), ("km²", "Quadratkilometer"), ("m²", "Quadratmeter"), ("m³", "Kubikmeter"),
          ("kWh", "Kilowattstunden"), ("MWh", "Megawattstunden"), ("GWh", "Gigawattstunden"), ("TWh", "Terawattstunden"),
          ("°C", "Grad Celsius"), ("km", "Kilometer"), ("cm", "Zentimeter"), ("mm", "Millimeter"), ("kg", "Kilogramm"),
          ("MW", "Megawatt"), ("GW", "Gigawatt"), ("kW", "Kilowatt"), ("ha", "Hektar"), ("Mio.", "Millionen"),
          ("Mrd.", "Milliarden"), ("Bio.", "Billionen"), ("Tsd.", "Tausend"), ("%", "Prozent"), ("€", "Euro"),
          ("°", "Grad"), ("m", "Meter"), ("t", "Tonnen"))
_UNIT = "|".join(re.escape(unit) for unit, _ in _UNITS)
_UNIT_WORDS = dict(_UNITS)
# After "1": the article and the singular ("1 t" -> "eine Tonne", "1 Mrd." -> "eine Milliarde"); else "ein <unit>".
_SINGULAR = {"t": ("eine", "Tonne"), "Mio.": ("eine", "Million"), "Mrd.": ("eine", "Milliarde"),
             "Bio.": ("eine", "Billion"), "Tsd.": ("ein", "Tausend"), "kWh": ("eine", "Kilowattstunde"),
             "MWh": ("eine", "Megawattstunde"), "GWh": ("eine", "Gigawattstunde"), "TWh": ("eine", "Terawattstunde"),
             "%": ("ein", "Prozent")}
_LETTER = "A-Za-zÄÖÜäöüß"
# 12.000 / 2.962.000,5 / 7,5 / 145; not part of a word or a product name (A380, S21).
NUMBER = re.compile(r"(?<![\w.,])(\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+,\d+|\d+)(?![\d])")
_SCALE_WORDS = {"Mio.": "Millionen", "Mrd.": "Milliarden", "Bio.": "Billionen", "Tsd.": "Tausend"}
_NUMBER_UNIT = re.compile(r"(?<![\w.,])(?P<num>\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+,\d+|\d+)(?![\d])"
                          r"(?:\s*(?P<scale>Mio\.|Mrd\.|Bio\.|Tsd\.)(?=\s|$|[,;:!?)]))?"
                          rf"(?:\s*(?P<unit>{_UNIT})(?![{_LETTER}²³/]))?")
# Nouns with these endings are mostly feminine: "1 Brücke" -> "eine Brücke".
_FEMININE = ("ung", "heit", "keit", "schaft", "ion", "tät", "ik", "e")


def below_1000(n: int) -> str:
    out = ""
    if n >= 100:
        out += ("ein" if n // 100 == 1 else ONES[n // 100]) + "hundert"
        n %= 100
    if n == 0:
        return out
    if n < 20:
        return out + ONES[n]
    tens, ones = divmod(n, 10)
    return out + ((("ein" if ones == 1 else ONES[ones]) + "und") if ones else "") + TENS[tens]


def cardinal(n: int, *, year: bool = False) -> str:
    """A whole number in words: 2025 -> zweitausendfünfundzwanzig, 1998 as a year -> neunzehnhundertachtundneunzig,
    2.800.000 -> zwei Millionen achthunderttausend."""
    if n < 0:
        return "minus " + cardinal(-n)
    if n == 0:
        return "null"
    if year and 1100 <= n <= 1999:
        return below_1000(n // 100) + "hundert" + (below_1000(n % 100) if n % 100 else "")
    parts = []
    for size, one, many in _SCALES:
        if n >= size:
            count, n = divmod(n, size)
            parts.append(f"eine {one}" if count == 1 else f"{cardinal(count)} {many}")
    if n >= 1000:
        thousands, n = divmod(n, 1000)
        parts.append(("ein" if thousands == 1 else below_1000(thousands)) + "tausend" + (below_1000(n) if n else ""))
    elif n:
        parts.append(below_1000(n))
    return " ".join(parts)


def ordinal(n: int) -> str:
    """The inflected ordinal after "am", "im", "der": 3 -> dritten, 21 -> einundzwanzigsten."""
    special = {1: "ers", 3: "drit", 7: "sieb", 8: "ach"}.get(n)
    if special:
        return special + "ten"
    return cardinal(n) + ("ten" if n < 20 else "sten")


def parse(text: str) -> float:
    """A German-format number: 12.000 -> 12000, 7,5 -> 7.5, 2.962.000,25 -> 2962000.25."""
    whole, _, fraction = text.partition(",")
    return float(whole.replace(".", "") + ("." + fraction if fraction else ""))


def figure(value: float, digits: int = 4) -> str:
    """A number the German way, to ``digits`` significant digits: 12000 -> 12.000, 7.5 -> 7,5."""
    rounded = float(f"{value:.{digits}g}")
    if rounded == int(rounded):
        return f"{int(rounded):,}".replace(",", ".")
    text = f"{rounded:,.3f}".rstrip("0").rstrip(".")
    return text.replace(",", "\u0000").replace(".", ",").replace("\u0000", ".")


def big(value: float) -> str:
    """With a scale word: 2.8e9 -> 2,8 Milliarden, 1e6 -> 1 Million, 12000 -> 12.000."""
    for size, one, many in _SCALES:
        if abs(value) >= size:
            scaled = value / size
            return f"{figure(scaled)} {one if figure(scaled) == '1' else many}"
    return figure(value)


def _spoken_number(raw: str, after: str) -> str:
    """One number as it is said before ``after`` (the text that follows it)."""
    whole, _, fraction = raw.partition(",")
    n = int(whole.replace(".", ""))
    if fraction:
        return f"{cardinal(n)} Komma {' '.join(ONES[int(digit)] for digit in fraction)}"
    # A four-digit year is said in hundreds unless a noun (a unit, a count) follows: "seit 1998 wurde" but
    # "1500 Meter". German nouns are capitalised.
    noun = re.match(rf"\s+[A-ZÄÖÜ€%]|\s*(?:{_UNIT})(?![{_LETTER}])", after)
    if "." not in whole and len(whole) == 4 and not noun:
        return cardinal(n, year=True)
    if n == 1:
        if re.match(r"\s*(?:Million|Milliarde|Billion|Mio\.|Mrd\.|Bio\.)", after):
            return "eine"
        return "ein" if re.match(r"\s+[A-ZÄÖÜ]", after) else "eins"
    return cardinal(n)


def spoken(text: str) -> str:
    """The narration for the voice: numbers, units and symbols as words (see the module docstring)."""
    months = "|".join(ORDINAL_NOUNS)
    # Ordinals before a month or another ordinal noun: "am 3. Mai" -> "am dritten Mai".
    text = re.sub(rf"(?<![\w.,])(\d{{1,2}})\.\s+({months})\b", lambda m: f"{ordinal(int(m.group(1)))} {m.group(2)}", text)
    # Decades: "in den 1990er-Jahren" -> "in den neunzehnhundertneunziger Jahren".
    text = re.sub(r"(?<![\w.,])(\d{4})er(?:-|\s+)?(Jahre\w*)", lambda m: f"{cardinal(int(m.group(1)), year=True)}er {m.group(2)}", text)
    # Ranges: "3–5 Meter" -> "drei bis fünf Meter".
    text = re.sub(r"(?<=\d)\s*[–—]\s*(?=\d)", " bis ", text)
    # A minus sign before a number: "-10 °C" -> "minus zehn Grad Celsius".
    text = re.sub(r"(?<![\w\d])[-−](?=\d)", "minus ", text)
    # A dollar sign goes after its amount: "$4,7 Mrd." -> "4,7 Mrd. Dollar".
    text = re.sub(rf"\$\s?({NUMBER.pattern}(?:\s*(?:Mio\.|Mrd\.|Bio\.|Millionen|Milliarden|Billionen|Million|Milliarde|Billion))?)",
                  lambda m: f"{m.group(1)} Dollar", text)

    source = text

    def number(match: re.Match[str]) -> str:
        after = source[match.end("num"):]
        words = _spoken_number(match.group("num"), after)
        scale, unit = match.group("scale"), match.group("unit")
        if scale:
            if match.group("num") == "1":
                words = " ".join(_SINGULAR[scale])
            else:
                words += " " + _SCALE_WORDS[scale]
            return words + (f" {_UNIT_WORDS[unit]}" if unit else "")
        if unit:
            # Only right after a number is "m" a metre and "t" a ton.
            if match.group("num") == "1":
                article, word = _SINGULAR.get(unit, ("ein", _UNIT_WORDS[unit]))
                return f"{article} {word}"
            return f"{words} {_UNIT_WORDS[unit]}"
        if match.group("num") == "1" and words == "ein":
            noun = re.match(r"\s+([A-ZÄÖÜ][a-zäöüß]+)", after)
            if noun and noun.group(1).endswith(_FEMININE):
                words = "eine"
        # "24-stöckiges" -> "vierundzwanzigstöckiges", "4-mal" -> "viermal"; "100-Megawatt-Turbine" keeps its hyphen.
        joined = re.match(r"-(?=[a-zäöüß])", after)
        return words + ("\u0001" if joined else "")

    text = _NUMBER_UNIT.sub(number, text).replace("\u0001-", "")
    # A scale word after a decimal ("2,8 Mrd.") was the unit; a currency or percent sign may still follow it.
    text = re.sub(r"\s*%", " Prozent", text).replace("€", "Euro")
    return re.sub(r"[ \t]+", " ", text).strip()


def weak(word: str) -> bool:
    """A word a caption line or cue must not end on."""
    return word.strip("„“”\"'‚‘’()[],;:–—").casefold() in WEAK
