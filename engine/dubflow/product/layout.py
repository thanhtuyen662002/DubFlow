"""Product-video templates.

"ban-tin" (Bản tin): media on top, a green panel with name, captions and price.
"toan-man-hinh" (Toàn màn hình): media over the whole frame; name, captions and
price on translucent boxes over it.
"chi-chu" (Chỉ chữ): no media; the name, one animated card per highlight, the
price and the captions over the user's background or a plain gradient.

Options (#1113), each absent by default so the subtitles stay exactly as before:
a ``Look`` (Bản tin's panel and accent colours; a low-contrast choice gets the
outlined name or captions) and a ``Cta`` label (in a bottom corner for the whole
video, or centred over its last seconds).

#1168, again each absent by default: ``price_display`` (the red price box all
along, only over the video's end, or never) and Toàn màn hình's 9:16 safe area
(``Safe``): the captions, the price and the bottom CTA label stacked above the
part TikTok, Reels and Shorts cover with their own bar, clear of their buttons.

The desktop's live preview draws the same layout: ``preview_layout()`` is the
source of ``apps/desktop/src/features/product/layout.json`` (print it with
``python -m engine.dubflow.product.layout``), and a test keeps the two equal.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import json
from typing import Any, Sequence

from .script import Caption

WIDTH, HEIGHT = 1080, 1920
MEDIA_HEIGHT = 1200
FPS = 30
FONT = "Arial"
PANEL_COLOR = "0x0E7A3B"
STRIP_HEIGHT = 10
TEXT_ONLY = "chi-chu"
TEMPLATES = ("ban-tin", "toan-man-hinh", TEXT_ONLY)
# Taller than this (height / width) fills the whole frame; anything wider fills the panel.
FULL_FRAME_RATIO = 1.2
# Chỉ chữ without a background: top and bottom of a vertical gradient.
GRADIENT = (0x14213D, 0x0E7A3B)
# Chỉ chữ over the user's background: black at this ASS alpha (0 opaque, 255 clear) keeps the text readable.
SCRIM_ALPHA = 0xA0
# Chỉ chữ: the highlight card (left, top, width, height), its corner radius and fill alpha.
CARD = (90, 560, 900, 560)
CARD_RADIUS = 36
CARD_ALPHA = 0x50
# Chỉ chữ: the gold bar inside the card's left edge (left, top, width, height), relative to the card.
CARD_BAR = (36, 64, 12, 432)
# Chỉ chữ: the card's "1/3" counter, relative to the card.
CARD_COUNTER = (72, 52)
# Chỉ chữ: each highlight card shows at least this long; extra highlights are left out.
MIN_CARD_MS = 1800
# Chỉ chữ: cards slide in from this far right over SLIDE_MS and fade in and out.
SLIDE_PX = 60
SLIDE_MS = 300
FADE_IN_MS, FADE_OUT_MS = 250, 200

_GOLD, _WHITE, _BLACK, _RED = 0xFFD400, 0xFFFFFF, 0x000000, 0xD81C1C


def _hex(rgb: int) -> str:
    return f"#{rgb:06X}"


def _ass_colour(rgb: int, alpha: int = 0) -> str:
    """ASS colours are &HAABBGGRR."""
    red, green, blue = (rgb >> 16) & 0xFF, (rgb >> 8) & 0xFF, rgb & 0xFF
    return f"&H{alpha:02X}{blue:02X}{green:02X}{red:02X}"


@dataclass(frozen=True)
class Style:
    """One ASS style; ``box`` draws an opaque box (border style 3) in the outline colour."""

    name: str
    size: int
    colour: int
    outline_colour: int = _BLACK
    outline_alpha: int = 0
    back_alpha: int = 0
    bold: bool = True
    box: bool = False
    outline: int = 0
    shadow: int = 0
    alignment: int = 5
    margin: int = 60

    def line(self) -> str:
        return (f"Style: {self.name},{FONT},{self.size},{_ass_colour(self.colour)},&H000000FF,"
                f"{_ass_colour(self.outline_colour, self.outline_alpha)},{_ass_colour(_BLACK, self.back_alpha)},"
                f"{-1 if self.bold else 0},0,0,0,100,100,0,0,{3 if self.box else 1},{self.outline},{self.shadow},"
                f"{self.alignment},{self.margin},{self.margin},0,1")

    def preview(self) -> dict[str, Any]:
        """What the desktop needs to draw this text like libass does."""
        return {
            "size": self.size, "colour": _hex(self.colour), "bold": self.bold, "align": self.alignment,
            "wrap": WIDTH - 2 * self.margin,
            "box": {"colour": _hex(self.outline_colour), "opacity": round(1 - self.outline_alpha / 255, 3), "pad": self.outline} if self.box else None,
            "outline": 0 if self.box else self.outline,
            **({"outlineColour": _hex(self.outline_colour)} if self.outline and not self.box else {}),
            "shadow": {"offset": self.shadow, "opacity": round(1 - self.back_alpha / 255, 3)} if self.shadow else None,
        }


@dataclass(frozen=True)
class Place:
    style: Style
    x: int
    y: int

    def tag(self) -> str:
        return f"\\an{self.style.alignment}\\pos({self.x},{self.y})"

    def preview(self) -> dict[str, Any]:
        return {"x": self.x, "y": self.y, **self.style.preview()}


_TITLE = Style("Title", 60, _GOLD, shadow=2, alignment=8)
_CAPTION = Style("Caption", 66, _WHITE, back_alpha=0x64, shadow=3, alignment=5)
_PRICE = Style("Price", 62, _WHITE, outline_colour=_RED, box=True, outline=16, alignment=2)
_STRIP = Style("Strip", 10, _GOLD, bold=False, alignment=7, margin=0)

# Bản tin: the name under the gold strip, captions in the middle of the panel, the price at the bottom.
BAN_TIN = {
    "title": Place(_TITLE, WIDTH // 2, MEDIA_HEIGHT + 44),
    "caption": Place(_CAPTION, WIDTH // 2, (MEDIA_HEIGHT + HEIGHT) // 2),
    "price": Place(_PRICE, WIDTH // 2, HEIGHT - 70),
}
# On the user's own background, a dark outline keeps the name and captions readable.
BAN_TIN_OUTLINED = {
    "title": replace(BAN_TIN["title"], style=replace(_TITLE, outline=3)),
    "caption": replace(BAN_TIN["caption"], style=replace(_CAPTION, outline=4, shadow=2)),
}
# Full screen: text on boxes of translucent black, the price on red.
TOAN_MAN_HINH = {
    "title": Place(Style("Title", 56, _GOLD, outline_alpha=0x60, box=True, outline=14, alignment=8), WIDTH // 2, 90),
    "caption": Place(Style("Caption", 64, _WHITE, outline_alpha=0x60, box=True, outline=14, alignment=2), WIDTH // 2, HEIGHT - 260),
    "price": BAN_TIN["price"],
}
# Chỉ chữ: the name on top, the highlight card in the upper middle, the price under it, captions low.
CHI_CHU = {
    "title": Place(Style("Title", 64, _GOLD, outline=3, shadow=2, alignment=8), WIDTH // 2, 230),
    "card": Place(Style("Card", 76, _WHITE, alignment=5, margin=150), WIDTH // 2, CARD[1] + CARD[3] // 2),
    "counter": Place(Style("Counter", 36, _GOLD, alignment=7), CARD[0] + CARD_COUNTER[0], CARD[1] + CARD_COUNTER[1]),
    "price": Place(Style("Price", 72, _WHITE, outline_colour=_RED, box=True, outline=18, alignment=5), WIDTH // 2, 1300),
    "caption": Place(Style("Caption", 60, _WHITE, back_alpha=0x64, outline=4, shadow=2, alignment=5), WIDTH // 2, 1580),
}
_SHAPE = Style("Shape", 10, _BLACK, bold=False, alignment=7, margin=0)

# ---- Bản tin's colours (#1113) ----------------------------------------------------------------------------------

#: The panel and the accent (the name and the gold strip) Bản tin has by default, as "#RRGGBB".
DEFAULT_LOOK = (_hex(int(PANEL_COLOR, 16)), _hex(_GOLD))
#: WCAG's minimum for large text: the name (60 px bold) and the captions (66 px bold) are large text. Below it the
#: name or the captions get the outline they have over the user's own background (``BAN_TIN_OUTLINED``).
MIN_CONTRAST = 3.0


@dataclass(frozen=True)
class Look:
    """Bản tin's panel colour and accent colour (0xRRGGBB)."""

    panel: int
    accent: int

    @classmethod
    def parse(cls, panel: str, accent: str) -> "Look | None":
        """The colours as ``#RRGGBB``; None when they are Bản tin's own (nothing changes), ValueError when malformed."""
        values = []
        for value in (panel, accent):
            if type(value) is not str or len(value) != 7 or value[0] != "#" or any(c not in "0123456789abcdefABCDEF" for c in value[1:]):
                raise ValueError("colour")
            values.append(value.upper())
        return None if tuple(values) == DEFAULT_LOOK else cls(int(values[0][1:], 16), int(values[1][1:], 16))


def luminance(rgb: int) -> float:
    """WCAG relative luminance of 0xRRGGBB."""
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * channel((rgb >> 16) & 0xFF) + 0.7152 * channel((rgb >> 8) & 0xFF) + 0.0722 * channel(rgb & 0xFF)


def contrast(a: int, b: int) -> float:
    """WCAG contrast ratio of two colours, 1–21."""
    light, dark = sorted((luminance(a), luminance(b)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def ink(fill: int) -> int:
    """Black or white, whichever reads better on ``fill``."""
    return _BLACK if contrast(fill, _BLACK) >= contrast(fill, _WHITE) else _WHITE


def ban_tin_places(look: "Look | None", outlined: bool) -> dict[str, Place]:
    """Bản tin's name, caption and price, in ``look``'s colours. Over a low-contrast panel the name (accent) or the
    captions (white) take their outlined form, the outline in black or white, whichever reads better on the text."""
    places = {**BAN_TIN, **BAN_TIN_OUTLINED} if outlined else dict(BAN_TIN)
    if look is None:
        return places
    title_low = contrast(look.accent, look.panel) < MIN_CONTRAST
    title = BAN_TIN_OUTLINED["title"] if outlined or title_low else BAN_TIN["title"]
    style = replace(title.style, colour=look.accent)
    if style.outline:
        style = replace(style, outline_colour=ink(look.accent))
    places["title"] = replace(title, style=style)
    if contrast(_WHITE, look.panel) < MIN_CONTRAST:
        places["caption"] = BAN_TIN_OUTLINED["caption"]
    return places


def look_notes(look: "Look | None") -> list[str]:
    """The low-contrast warnings the page shows for ``look`` (empty when it reads well)."""
    if look is None:
        return []
    notes = []
    if (ratio := contrast(look.accent, look.panel)) < MIN_CONTRAST:
        notes.append(f"Màu chữ nổi và màu nền tương phản thấp ({ratio:.1f}:1): tên sản phẩm được thêm viền.")
    if (ratio := contrast(_WHITE, look.panel)) < MIN_CONTRAST:
        notes.append(f"Phụ đề trắng trên màu nền tương phản thấp ({ratio:.1f}:1): phụ đề được thêm viền.")
    return notes


# ---- Nhãn CTA (#1113) -----------------------------------------------------------------------------------------

CTA_POSITIONS = ("bottom", "end")
CTA_MAX_CHARS = 80
#: The "end" label shows over the video's last CTA_END_MS (all of it when shorter).
CTA_END_MS = 3000
CTA_FADE_MS = 300


@dataclass(frozen=True)
class Cta:
    """A call-to-action label: ``bottom`` (a bottom corner, the whole video) or ``end`` (centred, the last seconds)."""

    text: str
    position: str


# The label is a box in the accent colour (gold, or Bản tin's chosen accent) with black or white text on it.
_CTA = Style("Cta", 44, _BLACK, outline_colour=_GOLD, box=True, outline=12, alignment=3)
_CTA_END = Style("CtaEnd", 64, _BLACK, outline_colour=_GOLD, box=True, outline=18, alignment=5)
CTA_PLACES = {
    # over the bottom-right corner of the photos; above the captions; under the captions
    "bottom": {"ban-tin": Place(_CTA, WIDTH - 40, MEDIA_HEIGHT - 40), "toan-man-hinh": Place(_CTA, WIDTH - 40, 1400),
               TEXT_ONLY: Place(replace(_CTA, alignment=2), WIDTH // 2, HEIGHT - 80)},
    # centred on the photos; between the price and the captions
    "end": {"ban-tin": Place(_CTA_END, WIDTH // 2, MEDIA_HEIGHT // 2), "toan-man-hinh": Place(_CTA_END, WIDTH // 2, HEIGHT // 2),
            TEXT_ONLY: Place(_CTA_END, WIDTH // 2, 1440)},
}


def cta_place(cta: Cta, template: str, look: "Look | None" = None, safe: "Safe | None" = None) -> Place:
    """Where ``cta`` sits in ``template`` (``safe``: Toàn màn hình's safe area, #1168), filled with the accent and inked
    in black or white."""
    place = CTA_PLACES[cta.position][template if template in TEMPLATES else "ban-tin"]
    if safe is not None:
        place = safe.cta if cta.position == "bottom" else safe.cta_end
    fill = look.accent if look is not None and template == "ban-tin" else _GOLD
    return replace(place, style=replace(place.style, colour=ink(fill), outline_colour=fill))


def _cta_event(cta: Cta, template: str, look: "Look | None", duration_ms: int, safe: "Safe | None" = None) -> str:
    place = cta_place(cta, template, look, safe)
    if cta.position == "end":
        start = max(0, duration_ms - CTA_END_MS)
        pop = f"\\fad({CTA_FADE_MS},0)\\fscx80\\fscy80\\t(0,{CTA_FADE_MS},\\fscx100\\fscy100)"
    else:
        start = 0
        pop = f"\\fad({CTA_FADE_MS},0)"
    return (f"Dialogue: 4,{_time(start, ass=True)},{_time(duration_ms, ass=True)},{place.style.name},,0,0,0,,"
            f"{{{place.tag()}{pop}}}{_text(cta.text)}")


# ---- Giá cuối video và vùng an toàn 9:16 (#1168) -------------------------------------------------------------------

PRICE_DISPLAYS = ("always", "ending", "hidden")
#: "ending": the price shows over the video's last PRICE_END_MS, or its last quarter when it is shorter than 24 s.
PRICE_END_MS = 6000
PRICE_END_SHARE = 4
PRICE_FADE_MS = 150


def price_start(display: str, duration_ms: int) -> int | None:
    """When the price box appears (ms): 0 for ``always``, the last 6 s (or last quarter) for ``ending``, None for
    ``hidden``."""
    if display == "hidden":
        return None
    if display == "ending":
        window = PRICE_END_MS if duration_ms >= PRICE_END_MS * PRICE_END_SHARE else duration_ms // PRICE_END_SHARE
        return max(0, duration_ms - window)
    return 0


#: The bottom of the lowest text is at least SAFE_BOTTOM above the frame's bottom (the platforms' name, description and
#: cart bar), at least SAFE_RIGHT is kept clear on the right (their like, comment and share buttons) and SAFE_GAP apart.
SAFE_BOTTOM = 400
SAFE_RIGHT = 120
SAFE_LEFT = 80
SAFE_GAP = 16
#: Centre of the safe text column, and the margins that keep a wrapped line (with its box) inside it.
SAFE_X = (SAFE_LEFT + WIDTH - SAFE_RIGHT) // 2
SAFE_MARGIN = 115
#: Dynamic captions: the chunk's centre sits this many font sizes above the bottom of their band (room for the
#: backdrop, the outline and a pop).
KINETIC_RISE = 0.75
#: The parts of a 9:16 frame TikTok, Reels and Shorts draw over (left, top, width, height), for the preview's guide.
COVERED = (
    {"x": 0, "y": HEIGHT - SAFE_BOTTOM, "width": WIDTH, "height": SAFE_BOTTOM, "label": "Tên kênh, mô tả, giỏ hàng"},
    {"x": WIDTH - SAFE_RIGHT, "y": 560, "width": SAFE_RIGHT, "height": HEIGHT - SAFE_BOTTOM - 560, "label": "Tim, bình luận, chia sẻ"},
    {"x": 0, "y": 0, "width": WIDTH, "height": 130, "label": "Thanh trên"},
)


@dataclass(frozen=True)
class Safe:
    """Toàn màn hình's bottom group inside the 9:16 safe area: classic captions (``lower``) on top, the price under
    them, the bottom CTA label lowest; ``kinetic_bottom`` is the bottom of the dynamic captions' band."""

    caption: Place
    price: Place
    cta: Place
    cta_end: Place
    kinetic_bottom: int
    x: int = SAFE_X


def _safe_place(place: Place, y: int) -> Place:
    return Place(replace(place.style, margin=SAFE_MARGIN), SAFE_X, y)


def safe_places(price: bool, cta_bottom: bool) -> Safe:
    """The stack from the safe bottom up, leaving out what the video does not show (no price, no bottom label), so
    nothing ever overlaps and the captions sit as low as they can."""
    edge = HEIGHT - SAFE_BOTTOM
    cta = _safe_place(replace(CTA_PLACES["bottom"]["toan-man-hinh"], style=replace(_CTA, alignment=2)), edge - _CTA.outline)
    if cta_bottom:
        edge -= _CTA.size + 2 * _CTA.outline + SAFE_GAP
    price_style = TOAN_MAN_HINH["price"].style
    price_at = _safe_place(TOAN_MAN_HINH["price"], edge - price_style.outline)
    if price:
        edge -= price_style.size + 2 * price_style.outline + SAFE_GAP
    caption = TOAN_MAN_HINH["caption"]
    return Safe(_safe_place(caption, edge - caption.style.outline), price_at, cta,
                _safe_place(CTA_PLACES["end"]["toan-man-hinh"], HEIGHT // 2), edge)


def media_height(template: str) -> int:
    """How much of the frame, from the top, the photos and clips fill."""
    return {"toan-man-hinh": HEIGHT, TEXT_ONLY: 0}.get(template, MEDIA_HEIGHT)


def _time(milliseconds: int, *, ass: bool) -> str:
    milliseconds = max(0, int(milliseconds))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    if ass:
        return f"{hours}:{minutes:02d}:{seconds:02d}.{millis // 10:02d}"
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def _text(value: str) -> str:
    """User text as plain ASS text: no override blocks or escapes."""
    return " ".join(value.replace("\\", "/").replace("{", "(").replace("}", ")").split())


def _rounded(width: int, height: int, radius: int) -> str:
    """An ASS drawing of a rounded rectangle from (0, 0)."""
    r, w, h = radius, width, height
    return (f"m {r} 0 l {w - r} 0 b {w} 0 {w} 0 {w} {r} l {w} {h - r} b {w} {h} {w} {h} {w - r} {h} "
            f"l {r} {h} b 0 {h} 0 {h} 0 {h - r} l 0 {r} b 0 0 0 0 {r} 0")


def card_times(count: int, duration_ms: int) -> list[tuple[int, int]]:
    """Equal slots for ``count`` highlight cards, each at least MIN_CARD_MS; fewer when the video is short."""
    shown = min(count, max(1, duration_ms // MIN_CARD_MS)) if count and duration_ms > 0 else 0
    return [(duration_ms * index // shown, duration_ms * (index + 1) // shown) for index in range(shown)]


def _text_only_events(name: str, price: str, features: Sequence[str], duration_ms: int, *, scrim: bool,
                      price_span: str | None = None) -> list[str]:
    whole = f"0:00:00.00,{_time(duration_ms, ass=True)}"
    events = []
    if scrim:
        events.append(f"Dialogue: 0,{whole},Shape,,0,0,0,,{{\\an7\\pos(0,0)\\1a&H{SCRIM_ALPHA:02X}&\\p1}}m 0 0 l {WIDTH} 0 {WIDTH} {HEIGHT} 0 {HEIGHT}{{\\p0}}")
    cards = [_text(item) for item in features if _text(item)]
    title = _text(name)
    if not cards and title:
        # Without highlights the name is the card.
        cards, title = [title], ""
    place = CHI_CHU["title"]
    if title:
        events.append(f"Dialogue: 2,{whole},Title,,0,0,0,,{{\\an8\\move({place.x},{place.y - 40},{place.x},{place.y},0,400)\\fad(400,0)}}{title}")
    left, top, width, height = CARD
    fade = f"\\fad({FADE_IN_MS},{FADE_OUT_MS})"
    slots = card_times(len(cards), duration_ms)
    for index, (start, end) in enumerate(slots):
        span = f"{_time(start, ass=True)},{_time(end, ass=True)}"

        def move(x: int, y: int) -> str:
            return f"\\move({x + SLIDE_PX},{y},{x},{y},0,{SLIDE_MS})"
        events.append(f"Dialogue: 1,{span},Shape,,0,0,0,,{{\\an7{move(left, top)}{fade}\\1a&H{CARD_ALPHA:02X}&\\p1}}{_rounded(width, height, CARD_RADIUS)}{{\\p0}}")
        bar_x, bar_y, bar_w, bar_h = CARD_BAR
        events.append(f"Dialogue: 2,{span},Shape,,0,0,0,,{{\\an7{move(left + bar_x, top + bar_y)}{fade}\\1c&H{_ass_colour(_GOLD)[4:]}&\\p1}}"
                      f"{_rounded(bar_w, bar_h, bar_w // 2)}{{\\p0}}")
        if len(slots) > 1:
            counter = CHI_CHU["counter"]
            events.append(f"Dialogue: 3,{span},Counter,,0,0,0,,{{\\an7{move(counter.x, counter.y)}{fade}}}{index + 1}/{len(slots)}")
        text = CHI_CHU["card"]
        events.append(f"Dialogue: 3,{span},Card,,0,0,0,,{{\\an5{move(text.x, text.y)}{fade}}}{cards[index]}")
    if price.strip():
        place = CHI_CHU["price"]
        events.append(f"Dialogue: 2,{price_span or whole},Price,,0,0,0,,{{{place.tag()}\\fad(300,0)\\fscx70\\fscy70\\t(0,350,\\fscx100\\fscy100)}}{_text(price)}")
    return events


def ass_document(name: str, price: str, captions: Sequence[Caption], duration_ms: int, *, outlined: bool = False,
                 template: str = "ban-tin", features: Sequence[str] = (), look: Look | None = None, cta: Cta | None = None,
                 kinetic: Any = None, price_display: str = "always", safe: Safe | None = None) -> str:
    """The template's ASS subtitles; ``outlined`` means the user's background is behind the text. ``look`` (Bản tin
    only), ``cta`` (#1113) and ``kinetic`` (#1141, a ``subtitles.Track`` that takes the captions' place) are None by
    default, which leaves the document exactly as before; so are ``price_display`` "always" and no ``safe`` (#1168,
    Toàn màn hình's 9:16 safe area, ``safe_places``)."""
    whole = f"0:00:00.00,{_time(duration_ms, ass=True)}"
    shown_from = price_start(price_display, duration_ms)
    price_span = whole if shown_from == 0 else f"{_time(shown_from or 0, ass=True)},{_time(duration_ms, ass=True)}"
    price_fade = f"\\fad({PRICE_FADE_MS},0)" if price_display == "ending" else ""
    if shown_from is None:
        price = ""
    if template == TEXT_ONLY:
        places = CHI_CHU
        styles = tuple(item.style.line() for item in CHI_CHU.values()) + (_SHAPE.line(),)
        events = _text_only_events(name, price, features, duration_ms, scrim=outlined, price_span=price_span)
    else:
        if template == "toan-man-hinh":
            places = TOAN_MAN_HINH if safe is None else {**TOAN_MAN_HINH, "caption": safe.caption, "price": safe.price}
            events = []
            extra: tuple[Style, ...] = ()
        else:
            places = ban_tin_places(look, outlined)
            events = [f"Dialogue: 0,{whole},Strip,,0,0,0,,{{\\an7\\pos(0,{MEDIA_HEIGHT})\\p1}}m 0 0 l {WIDTH} 0 {WIDTH} {STRIP_HEIGHT} 0 {STRIP_HEIGHT}{{\\p0}}"]
            extra = (_STRIP if look is None else replace(_STRIP, colour=look.accent),)
        styles = tuple(places[key].style.line() for key in ("title", "caption", "price")) + tuple(style.line() for style in extra)
        if name.strip():
            events.append(f"Dialogue: 0,{whole},Title,,0,0,0,,{{{places['title'].tag()}}}{_text(name)}")
        if price.strip():
            events.append(f"Dialogue: 0,{price_span},Price,,0,0,0,,{{{places['price'].tag()}{price_fade}}}{_text(price)}")
    if kinetic is None:
        caption_at = places["caption"].tag()
        events.extend(
            f"Dialogue: 1,{_time(caption.start_ms, ass=True)},{_time(caption.end_ms, ass=True)},Caption,,0,0,0,,{{{caption_at}}}{_text(caption.text)}"
            for caption in captions)
    else:
        if kinetic.caption_style is not None:
            styles = tuple(kinetic.caption_style if line.startswith("Style: Caption,") else line for line in styles)
        styles = styles + tuple(kinetic.styles)
        events.extend(kinetic.events)
    if cta is not None and _text(cta.text):
        safe_cta = safe if template == "toan-man-hinh" else None
        styles = styles + (cta_place(cta, template, look if template == "ban-tin" else None, safe_cta).style.line(),)
        events.append(_cta_event(cta, template, look if template == "ban-tin" else None, duration_ms, safe_cta))
    return "\n".join((
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {WIDTH}", f"PlayResY: {HEIGHT}", "WrapStyle: 0", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        *styles, "",
        "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        *events,
    )) + "\n"


def srt_document(captions: Sequence[Caption]) -> str:
    return "\n\n".join(
        f"{index}\n{_time(caption.start_ms, ass=False)} --> {_time(caption.end_ms, ass=False)}\n{caption.text}"
        for index, caption in enumerate(captions, start=1)) + "\n"


def _safe_preview(safe: Safe) -> dict[str, Any]:
    return {"caption": safe.caption.preview(), "price": safe.price.preview(), "cta": safe.cta.preview(), "ctaEnd": safe.cta_end.preview(),
            "kineticBottom": safe.kinetic_bottom}


def preview_layout() -> dict[str, Any]:
    """Every position, size and colour the desktop's live preview draws, in frame pixels."""
    from . import subtitles  # subtitles builds on this module
    def places(group: dict[str, Place]) -> dict[str, Any]:
        return {key: place.preview() for key, place in group.items()}
    return {
        "width": WIDTH, "height": HEIGHT, "font": FONT, "fullFrameRatio": FULL_FRAME_RATIO,
        "templates": {
            "ban-tin": {
                "media": MEDIA_HEIGHT, "panel": _hex(int(PANEL_COLOR, 16)), "accent": _hex(_GOLD), "minContrast": MIN_CONTRAST,
                "strip": {"y": MEDIA_HEIGHT, "height": STRIP_HEIGHT, "colour": _hex(_GOLD)},
                "background": {"panel": [WIDTH, HEIGHT - MEDIA_HEIGHT], "frame": [WIDTH, HEIGHT]},
                **places(BAN_TIN), "outlined": places(BAN_TIN_OUTLINED),
            },
            "toan-man-hinh": {"media": HEIGHT, **places(TOAN_MAN_HINH)},
            TEXT_ONLY: {
                "media": 0, "gradient": [_hex(colour) for colour in GRADIENT], "scrim": round(1 - SCRIM_ALPHA / 255, 3),
                "background": {"frame": [WIDTH, HEIGHT]},
                "cardBox": {"x": CARD[0], "y": CARD[1], "width": CARD[2], "height": CARD[3], "radius": CARD_RADIUS,
                            "opacity": round(1 - CARD_ALPHA / 255, 3),
                            "bar": {"x": CARD_BAR[0], "y": CARD_BAR[1], "width": CARD_BAR[2], "height": CARD_BAR[3], "colour": _hex(_GOLD)}},
                "minCardMs": MIN_CARD_MS, "slide": {"px": SLIDE_PX, "ms": SLIDE_MS},
                **places(CHI_CHU),
            },
        },
        "cta": {"endMs": CTA_END_MS, "fadeMs": CTA_FADE_MS, "maxChars": CTA_MAX_CHARS,
                **{position: places(group) for position, group in CTA_PLACES.items()}},
        # #1168: when the price shows, and Toàn màn hình's safe area for each mix of a price and a bottom CTA label
        "price": {"displays": list(PRICE_DISPLAYS), "endMs": PRICE_END_MS, "endShare": PRICE_END_SHARE, "fadeMs": PRICE_FADE_MS},
        "safe": {
            "bottom": SAFE_BOTTOM, "right": SAFE_RIGHT, "left": SAFE_LEFT, "gap": SAFE_GAP, "x": SAFE_X, "rise": KINETIC_RISE,
            "covered": [dict(item) for item in COVERED],
            "stacks": {f"{int(price)}{int(cta)}": _safe_preview(safe_places(price, cta)) for price in (True, False) for cta in (True, False)},
        },
        "subtitles": subtitles.preview_data(),
    }


if __name__ == "__main__":
    print(json.dumps(preview_layout(), ensure_ascii=False, indent=2))
