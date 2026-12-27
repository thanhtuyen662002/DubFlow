"""VisualMatcher: B-roll slices for every narrated scene (ADR-0049, phase 2b; Tier-3; ADR-0064).

Each scene's slot (its narration plus the pause after it) is filled with
slices cut from the footage its script cites. Rules, in order:

* one shot, one slice (Tier-3): every slice lies inside one continuous shot
  of ``shots.json``, kept 0.12 s away from each ``scdet`` cut so a dissolve
  frame of the source never shows, so a slice never jumps to another camera
  angle part-way;
* slices are 1.8–6.5 s long, following the clean shots and the act's rhythm
  instead of an even ~3.8 s: a 2.2 s shot gives a ~2 s slice, a long aerial
  shot opening the hook or the engineering act, or closing the verdict, is
  held for 5–6 s, and in between the lengths alternate long, short and medium;
  a slice that would leave less than a second of its shot runs on to the
  shot's end, its natural cut;
* smooth flow (ADR-0064): a camera shot of a source is shown once. The film
  never leaves a shot and comes back to it (A/B/A), and two slices in a row
  from one shot always continue each other (no jump cut inside a shot), for
  at most ``HOLD_MAX`` s together. Two slices in a row from one source go
  forward in it, and a pan is not followed by a pan the other way when
  anything else fits;
* footage the scene cites first, then a few seconds around it, then uncited
  footage (the rest of the cited sources or any other source), the closest to
  what the scene is about first; the scene says when it had to look further;
* subject (ADR-0064, ``subject``): footage of another named subject (a Kansai
  video in a film about Dalian) fills only the scenes that name it; a scene
  that cites it without naming it loses that citation. Uncited filler ranks by
  how close the scene's words are to the scenes that cite its source, and by
  what its source lines talk about (``keywords``). Presenter and interview
  stretches are used only by a scene that asks for a person;
* sharpness (ADR-0064, ``look``): soft, upscaled or blocky stretches rank
  after sharp footage of the same tier, and uncited filler never uses them
  while sharp filler is left;
* no source range is used twice in the project, and fresh footage keeps
  ``REUSE_MARGIN`` s of source time away from every other slice of the same
  source (#1215: a slice starting a moment after another one ends shows the
  same picture), except the frame-to-frame continuation of the slice just
  shown. When fresh footage runs out, in order: soft filler, slices down to
  ``RELAXED`` s, a shot shown again at least ``REVISIT_GAP`` s of film later,
  repeated footage (marked ``reused`` so the rough cut frames it differently;
  the footage shown the fewest times first, never the same stretch again and
  again), a shot back sooner than that, footage with big burned-in text, and
  last a rescue: off-subject or presenter footage, a stretch the ingest scan
  banned, a slice across a shot cut. Each slice says what it needed (``flags``)
  and each scene why;
* hard rules (ADR-0076): until that rescue, a shot is on screen at most
  ``MAX_SHOWINGS`` times, footage already shown comes back only ``FAR_REPEAT`` s
  of film after its shot was last on screen, a shot shown again sooner than
  ``REVISIT_GAP`` still keeps ``SPLIT_WINDOW`` s away (never an A/B/A split),
  and a slice never shows a ``banned`` stretch (a flash, a fade, a transition,
  a stepped time-lapse), a presenter (``people``) unless the scene asks for an
  interview, a face that fills the framed picture (``faces``) unless the scene
  asks for people, or another subject's footage the scene does not name;
* a source with a watermark too big to hide (``heavy``) ranks after every clean
  source; a source marked unusable (a heavy watermark and text most of the
  time) is used only when there is nothing else at all;
* a portrait (phone) source keeps only a strip in 16:9: its footage ranks as
  uncited and after any landscape footage of the same rank;
* a scene can reserve part of its slot for a generated picture (the satellite
  map, an infographic: ``Insert``); footage fills the rest;
* shot sizes (#1254, ``Source.sizes``, tagged by hand or by an agent): a slice
  that would make a run of aerials longer than ``MAX_AERIAL_RUN`` shots or
  ``AERIAL_SECONDS``, or a run of water-only aerials longer than
  ``MAX_WATER_RUN``, or that would leave a spec sentence (``Scene.spec``,
  ``spec``) more than ``SPEC_RELIEF`` s without a medium or close shot, or that
  shows the picture of another take of its source shown less than
  ``REVISIT_GAP`` s before (a look-alike, #1255), waits (#1295): the rounds up to
  repeated footage (``GATED``: strict, soft filler, short slices, revisits,
  repeats) first look for footage that keeps these rules, and only when none
  does do the rounds run again with such a slice ranked after other footage of
  its rank. A thin act takes a revisit or a repeat before it strings aerials
  together. A generated picture ends a run and gives relief. Footage without a
  size breaks a run and gives none; these rules never make a plan fail;
* labels (#1285, ``Scene.label``): under a lower third's window, footage of the scene's cited sources (anywhere in
  them) comes first through every round that keeps the hard rules (soft, short, revisit, repeat, sooner revisit),
  before footage of any other source: a label never names one thing over a picture of another while the cited
  sources have anything left (``labels`` moves or holds the label when they have not);
* a stretch marked ``off_topic`` (#1285, ``Source.off``: a compilation's clip of something else) is never shown, not
  even by the rescue.

``repair`` replaces chosen slices of a finished plan (the ones a crop read
found text in) one by one, at the same place and length, with fresh footage
under the same rules: never footage another slice shows, never a repeat. A
slice with nothing fresh left is returned as None, to be kept and reported.

Everything is deterministic: the same inputs give the same plan.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
import math
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Iterable, NamedTuple, Sequence

from . import keywords

MIN_SLICE, MAX_SLICE = 1.8, 6.5
# Kept away from every scdet cut so a dissolve or a flash frame of the source never shows.
SHOT_MARGIN = 0.12
WIDEN = 6.0
# The lines that count for a candidate slice: those spoken over it, give or take this much (speech and picture drift).
LINE_REACH = 1.0
EPSILON = 0.05
# The shortest slice when the sources cut faster than MIN_SLICE everywhere: still long enough to read.
RELAXED = 1.5
# A held establishing shot: the first slice of the hook and of the engineering act, the last of the verdict.
LONG_TARGET = 5.6
LONG_MIN = 5.0
# Lengths in between, long and short alternating so the cut breathes instead of ticking.
RHYTHM = (4.4, 2.6, 3.4, 5.0, 2.2, 3.8, 2.9, 4.6, 3.1, 2.4)
# A shot may be shown again only this many film seconds after it was last on screen, and only when nothing fresh is left.
REVISIT_GAP = 60.0
# One shot continued over several slices stays on screen at most this long.
HOLD_MAX = 9.0
# A slice that would leave less than this of its shot runs on to the shot's end.
TAIL = 1.0
# The next slice continues the last one when it starts within this of where the last one ended.
JOIN = 0.05
# Tiers, best first.
CITED, AROUND, SAME_SOURCES, ANY_SOURCE, REUSED = range(5)
# Subject classes of uncited footage for a scene (``subject``): on its subject, nothing known, another subject.
ON, NEUTRAL, OFF = 0, 1, 2
TIER_NOTES = {
    AROUND: "Một số lát cắt lấy ngay quanh đoạn nguồn kịch bản gợi ý",
    SAME_SOURCES: "Một số lát cắt lấy từ phần khác của nguồn được gợi ý",
    ANY_SOURCE: "Một số lát cắt lấy từ nguồn khác vì đoạn gợi ý không đủ",
    REUSED: "Đã dùng lại cảnh đã có vì hết cảnh chưa dùng",
}
# What a slice needed when fresh, sharp, on-subject footage ran out (``Slice.flags``), and the scene's note for it.
FLAG_NOTES = {
    "soft": "Một số lát cắt mờ, phóng to hoặc nén nặng vì hết cảnh nét",
    "short": "Một số lát cắt ngắn hơn mức tối thiểu vì nguồn cắt cảnh quá nhanh",
    "revisit": "Một cú máy được chiếu lại (cách lần trước ≥ 60 s) vì hết cú máy mới — nên thêm nguồn",
    "off_subject": "Có lát cắt lấy từ nguồn của chủ thể khác vì hết cảnh đúng chủ thể — nên thêm nguồn",
    "person": "Có lát cắt có người dẫn/phỏng vấn hoặc mặt người lớn trong khung vì hết cảnh khác",
    "banned": "Có lát cắt chứa chớp sáng, chuyển cảnh mờ hoặc tua nhanh giật vì hết cảnh khác",
    "rescue": "Có lát cắt phạm luật cứng (chiếu quá 2 lần hoặc quay lại quá sớm) vì hết cảnh khác — nên thêm nguồn",
}
FLAGS = tuple(FLAG_NOTES)
DROPPED_NOTE = "Bỏ đoạn gợi ý của nguồn {sources} vì nguồn quay chủ thể khác mà cảnh không nhắc tới"
CROSSED_NOTE = "Một lát cắt phải vắt qua điểm chuyển cảnh của nguồn vì không còn cú máy nào đủ dài"
FOOTAGE = "footage"
# The flag of the cold open's slice (#1257).
COLD_OPEN = "cold_open"
# A pan this fast (frame widths per second) has a direction worth keeping.
PAN = 0.03
# Source seconds fresh footage keeps away from every other slice of the same source (#1215).
REUSE_MARGIN = 1.0
# A camera shot is on screen at most this many times (ADR-0076): once, or once more far away.
MAX_SHOWINGS = 2
# Footage already shown comes back only this many film seconds after its shot was last on screen (ADR-0076).
FAR_REPEAT = 150.0
# A shot back sooner than REVISIT_GAP still keeps this far from where the film left it: never an A/B/A split
# (``continuity.SPLIT_GAP`` and a margin).
SPLIT_WINDOW = 36.0
# Shot sizes (#1254), tagged per source stretch (``set_shot_sizes``): aerial wide, aerial over water only, wide on the
# ground (interiors, caverns, archive), medium, close-up or detail.
SIZES = ("aerial", "aerial_water", "ground_wide", "medium", "close")
AERIAL = frozenset(("aerial", "aerial_water"))
# What a shot size does not say (#1259, ``set_shot_sizes`` marks): a burned-in inset, picture in picture or map strip
# at the frame edge, and a grey cloud or fog fly-through, which check_film reports; and physical_text (#1272): text in
# the picture itself (a logo painted on a rocket, a sign), which the clean framing may show inside the picture; and
# off_topic (#1285): a clip of something else inside a mixed source (a compilation), never shown (``Source.off``).
MARKS = ("inset", "fog", "physical_text", "off_topic")
# A picture the eye can hold on to over a list of numbers (a generated picture counts too).
RELIEF = frozenset(("medium", "close"))
# The most aerial shots in a row, and the longest a run of them may last (feedback on films 01–06: runs of 23–29).
MAX_AERIAL_RUN = 3
AERIAL_SECONDS = 12.0
# The most water-only aerials in a row.
MAX_WATER_RUN = 2
# The longest a spec sentence goes without a medium or close shot or a generated picture.
SPEC_RELIEF = 6.0
# A slice starting this far (source seconds) after the end of the slice before it, in the same source, continues that
# take (#1255): look-alike pictures of one take shown in a row are not a repeat.
TAKE_GAP = (-0.6, 1.2)
# A slice under a lower third's window by more than this (its fade) is under the label (#1285, ``labels``).
LABEL_SLACK = 0.25
# The rounds a label's window searches with the scene's cited sources only (#1285): every round before ``again``.
LABEL_ROUNDS = 6
# The rounds that first keep the variety rules (#1295): strict, soft, short, revisit, reuse.
GATED = 5


@dataclass(frozen=True)
class Source:
    id: str
    duration: float
    cuts: tuple[float, ...]
    # A phone video: 16:9 keeps only a strip of it, so it is the last resort.
    portrait: bool = False
    # Stretches showing big burned-in text (a title card, a giant number): left out unless nothing else fits.
    text: tuple[tuple[float, float], ...] = ()
    # (start, end, concepts) of each source line, in time order (``keywords.concepts`` of its text).
    lines: tuple[tuple[float, float, frozenset[str]], ...] = ()
    # A watermark framing cannot crop away and too big to blur unseen: after every clean source.
    heavy: bool = False
    # A heavy watermark and big text most of the time: only when nothing else exists.
    usable: bool = True
    # The clean framing (ADR-0062): the only stretches a slice may use, each shown through its own text-free crop.
    # None: every shot's clean part (``windows``).
    clean: tuple[tuple[float, float], ...] | None = None
    # Stretches measured soft, upscaled or blocky (ADR-0064, ``look``): after sharp footage.
    soft: tuple[tuple[float, float], ...] = ()
    # Stretches showing a presenter or an interviewee: only for a scene that asks for an interview (``heads_ok``).
    people: tuple[tuple[float, float], ...] = ()
    # (time, dx, dy): how the picture moves, frame widths per second (``look``).
    motion: tuple[tuple[float, float, float], ...] = ()
    # Stretches where a face fills ``ingest.FACE_SHOWN`` of the picture as framed (ADR-0076): only for a scene that asks
    # for people (``people_ok``).
    faces: tuple[tuple[float, float], ...] = ()
    # Stretches no slice shows (ADR-0076, ``ingest``): a flash, a fade or dip, a transition, a stepped time-lapse.
    banned: tuple[tuple[float, float], ...] = ()
    # (start, end, size) of the stretches tagged with a shot size (#1254, ``SIZES``), in time order.
    sizes: tuple[tuple[float, float, str], ...] = ()
    # The source's colour layout (#1255, ``look.Layout``): two slices showing the same picture count as one shot.
    layout: object | None = field(default=None, compare=False, repr=False)
    # Stretches marked off_topic (#1285, ``set_shot_sizes``): never shown, not even by the rescue.
    off: tuple[tuple[float, float], ...] = ()

    def alike(self, start: float, end: float, other_start: float, other_end: float) -> bool:
        """Whether the middles of two stretches of this source show the same picture (False without a layout)."""
        return self.layout is not None and self.layout.alike((start + end) / 2, (other_start + other_end) / 2)

    @cached_property
    def _line_starts(self) -> tuple[list[float], float]:
        return [line[0] for line in self.lines], max((b - a for a, b, _ in self.lines), default=0.0)

    @cached_property
    def windows(self) -> tuple[tuple[float, float], ...]:
        """The clean part of every shot: its bounds moved ``SHOT_MARGIN`` in from each scdet cut (in the clean
        framing, the text-free windows)."""
        if self.clean is not None:
            return tuple(self.clean)
        bounds = [0.0, *(cut for cut in self.cuts if 0.0 < cut < self.duration), self.duration]
        found = []
        for a, b in zip(bounds, bounds[1:]):
            low = a + (SHOT_MARGIN if a > 0 else 0.0)
            high = b - (SHOT_MARGIN if b < self.duration else 0.0)
            if high - low > EPSILON:
                found.append((round(low, 3), round(high, 3)))
        return tuple(found)

    @cached_property
    def _sorted_cuts(self) -> tuple[float, ...]:
        return tuple(sorted(self.cuts))

    def concepts_between(self, start: float, end: float) -> frozenset[str]:
        """The concepts of the lines spoken over [start, end], give or take ``LINE_REACH``."""
        starts, longest = self._line_starts
        found: set[str] = set()
        for line_start, line_end, concepts in self.lines[bisect_left(starts, start - LINE_REACH - longest):]:
            if line_start > end + LINE_REACH:
                break
            if line_end >= start - LINE_REACH:
                found |= concepts
        return frozenset(found)

    def shows_text(self, start: float, end: float) -> bool:
        return any(start < b and end > a for a, b in self.text)

    def is_soft(self, start: float, end: float) -> bool:
        return any(start < b - EPSILON and end > a + EPSILON for a, b in self.soft)

    def shows_people(self, start: float, end: float) -> bool:
        return any(start < b - EPSILON and end > a + EPSILON for a, b in self.people)

    def shows_faces(self, start: float, end: float) -> bool:
        return any(start < b - EPSILON and end > a + EPSILON for a, b in self.faces)

    def shows_banned(self, start: float, end: float) -> bool:
        return any(start < b - EPSILON and end > a + EPSILON for a, b in self.banned)

    def size(self, start: float, end: float) -> str:
        """The shot size tagged over most of [start, end] ("" when no size covers half of it)."""
        if end <= start:
            return ""
        cover: dict[str, float] = {}
        for a, b, size in self.sizes:
            if a < end and b > start:
                cover[size] = cover.get(size, 0.0) + min(b, end) - max(a, start)
        best = max(cover.items(), key=lambda item: item[1], default=("", 0.0))
        return best[0] if best[1] > (end - start) / 2 else ""

    def shot(self, t: float) -> int:
        """The index of the camera shot holding ``t`` (0 before the first cut)."""
        return bisect_right(self._sorted_cuts, t)

    def shots(self, start: float, end: float) -> tuple[int, ...]:
        """Every shot [start, end] shows (one, unless the slice crosses a cut)."""
        return tuple(range(self.shot(start + EPSILON), self.shot(max(start + EPSILON, end - EPSILON)) + 1))

    def pan(self, start: float, end: float) -> float:
        """The median sideways motion over [start, end], 0 when it is too slow to have a direction."""
        found = sorted(dx for t, dx, _dy in self.motion if start <= t <= end)
        if not found:
            return 0.0
        middle = found[len(found) // 2]
        return middle if abs(middle) >= PAN else 0.0


@dataclass(frozen=True)
class Ref:
    source_id: str
    start: float
    end: float


@dataclass(frozen=True)
class Insert:
    """A generated picture (``kind``: map, infographic) ``duration`` long, ``offset`` seconds into the scene's slot; or
    a given take (``FOOTAGE``: the cold open, #1257) of ``source_id`` from ``start``."""
    kind: str
    offset: float
    duration: float
    ref: str = ""
    # The footage source whose picture the graphic may use as its background (a take: the source it shows).
    source_id: str = ""
    start: float = 0.0


@dataclass(frozen=True)
class Scene:
    scene_id: str
    start: float
    end: float
    refs: tuple[Ref, ...]
    # Longest slice for this scene (its chapter's pacing, adjusted over MCP).
    max_slice: float = MAX_SLICE
    # (concept, weight) of what the scene is about: its visual tags and narration (``keywords.scene_terms``).
    terms: tuple[tuple[str, int], ...] = ()
    # "first" or "last": that slice is a held 5–6 s shot (the act's opening or closing picture).
    hold: str = ""
    inserts: tuple[Insert, ...] = field(default=())
    # (source, class, similarity 0–10) of footage for this scene (``subject``): an OFF source's citations are dropped
    # and its footage fills the scene only when nothing else is left. Sources not listed are NEUTRAL, 0.
    subjects: tuple[tuple[str, int, int], ...] = ()
    # The scene asks for people (workers, engineers, a crowd): footage whose faces fill the picture may fill it.
    people_ok: bool = False
    # The scene asks for an interview or a portrait: presenter stretches may fill it (ADR-0076).
    heads_ok: bool = False
    # (start, end) film times of its spec sentences (#1254, ``spec``): medium and close footage first over them.
    spec: tuple[tuple[float, float], ...] = ()
    # (start, end) film times of its lower third's window (#1285): cited footage first under it.
    label: tuple[float, float] | tuple[()] = ()

    def subject(self, source_id: str) -> tuple[int, int]:
        for key, kind, similarity in self.subjects:
            if key == source_id:
                return kind, similarity
        return NEUTRAL, 0


@dataclass(frozen=True)
class Slice:
    source_id: str
    start: float
    end: float
    at: float
    tier: int
    # Footage shown earlier in the film (the reuse tier, or over half of it already used): rendered with another crop.
    reused: bool = False
    kind: str = FOOTAGE
    ref: str = ""
    # Ran across a shot cut: only when no shot anywhere was long enough.
    crossed: bool = False
    # What it needed when fresh, sharp, on-subject footage ran out (``FLAG_NOTES``).
    flags: tuple[str, ...] = ()

    @property
    def duration(self) -> float:
        return self.end - self.start


def shortest(max_slice: float) -> float:
    """1.8 s, or two thirds of a very fast pace's longest slice."""
    return min(MIN_SLICE, max_slice * 2 / 3)


def fit_length(remaining: float, target: float, room: float, minimum: float, maximum: float) -> float | None:
    """The slice length for ``room`` seconds of clean shot when ``remaining`` seconds of the slot are left.

    Whatever is left after the slice must make a slice of its own (``minimum``), so the slice may grow to the
    end of the slot or shrink to leave exactly ``minimum``. None when the shot is too short.
    """
    cap = min(room, maximum)
    if remaining <= cap + 1e-9 and (remaining <= target + 1.2 or remaining - target < minimum):
        return remaining
    length = min(target, cap, remaining)
    left = remaining - length
    if 0 < left < minimum - 1e-9:
        if remaining <= cap + 1e-9:
            length = remaining
        else:
            length = remaining - minimum
    if length < minimum - 1e-9 and length < remaining - 1e-9:
        return None
    if length > cap + 1e-9:
        return None
    if not _tiles(remaining - length, minimum, maximum):
        # A fast pace with short shots: leave a rest the next slices can fill, as close to the length as allows.
        fixed = None
        for count in range(1, int(remaining / minimum) + 1):
            low, high = max(minimum, remaining - count * maximum), min(cap, remaining - count * minimum)
            if low <= high + 1e-9:
                pick = min(max(length, low), high)
                if fixed is None or abs(pick - length) < abs(fixed - length):
                    fixed = pick
        return fixed
    return length


def _tiles(left: float, minimum: float, maximum: float) -> bool:
    """Whether ``left`` seconds cut into slices of ``minimum`` to ``maximum`` seconds (always when the pace allows
    a slice twice the shortest; a fast pace leaves gaps, 2.5–3.3 s at a 2.5 s pace)."""
    if left <= 1e-9:
        return True
    return math.ceil(left / maximum - 1e-9) * minimum <= left + 1e-9


class _Used:
    def __init__(self) -> None:
        self.ranges: dict[str, list[tuple[float, float]]] = {}

    def overlaps(self, source_id: str, start: float, end: float) -> bool:
        return any(start < b - EPSILON and end > a + EPSILON for a, b in self.ranges.get(source_id, ()))

    def shown(self, source_id: str, start: float, end: float) -> float:
        """The share of [start, end] that earlier slices already showed (overlaps between them counted once)."""
        spans = sorted((max(start, a), min(end, b)) for a, b in self.ranges.get(source_id, ()) if a < end and b > start)
        covered, reach = 0.0, start
        for a, b in spans:
            if b > reach:
                covered += b - max(a, reach)
                reach = b
        return covered / (end - start) if end > start else 0.0

    def add(self, source_id: str, start: float, end: float) -> None:
        ranges = self.ranges.setdefault(source_id, [])
        ranges.insert(bisect_right(ranges, (start, end)), (start, end))

    def times(self, source_id: str, start: float, end: float) -> float:
        """How many times earlier slices showed [start, end], on average over its length."""
        overlap = sum(max(0.0, min(end, b) - max(start, a)) for a, b in self.ranges.get(source_id, ()))
        return overlap / (end - start) if end > start else 0.0

    def free(self, source_id: str, low: float, high: float, margin: float = 0.0,
             joined: tuple[float, float] | None = None) -> list[tuple[float, float]]:
        """The parts of [low, high] no slice uses yet, ``margin`` s away from every used range; ``joined`` (the slice
        just shown) keeps no margin after its end, so the next slice may continue it frame to frame."""
        found, cursor = [], low
        for a, b in self.ranges.get(source_id, ()):
            continued = joined is not None and (a, b) == joined
            a, b = a - margin, b if continued else b + margin
            if b <= cursor + EPSILON:
                continue
            if a >= high - EPSILON:
                break
            if a - cursor > EPSILON:
                found.append((cursor, min(a, high)))
            cursor = max(cursor, b)
        if high - cursor > EPSILON:
            found.append((cursor, high))
        return found


class _Flow:
    """Which camera shots the film has shown, when, and the run of slices the last one belongs to."""

    def __init__(self) -> None:
        # (source, shot) -> film time it was last on screen until.
        self.last: dict[tuple[str, int], float] = {}
        # (source, shot) -> how many times it came on screen (a run of continuing slices is one time).
        self.shows: dict[tuple[str, int], int] = {}
        self.previous: Slice | None = None
        self.previous_shot: tuple[str, int] | None = None
        self.previous_pan = 0.0
        # Film time the run of continuing slices of the previous shot began.
        self.run_start = 0.0
        # Shot sizes (#1254): the previous slice's size, how many aerial (water-only aerial) shots in a row end there and
        # when that run began, and when the film last showed relief (a medium or close shot, a generated picture).
        self.previous_size = ""
        self.aerials, self.waters, self.aerial_start = 0, 0, 0.0
        self.relief_end = 0.0
        # Look-alike pictures (#1255): the sources (their layouts), each shown slice's (start, end, shot) per source,
        # and the shots of the take the last slices continue.
        self.sources: dict[str, Source] = {}
        self.pictures: dict[str, list[tuple[float, float, int]]] = {}
        self.take: set[int] = set()

    def break_run(self, until: float | None = None) -> None:
        """A generated picture sits between (until film time ``until``): the next slice continues nothing, and the
        picture ends any aerial run and gives relief."""
        self.previous, self.previous_shot, self.previous_pan = None, None, 0.0
        self.previous_size, self.aerials, self.waters = "", 0, 0
        self.take = set()
        if until is not None:
            self.relief_end = max(self.relief_end, until)

    def add(self, source: Source, piece: Slice) -> None:
        shots = source.shots(piece.start, piece.end)
        continues = self._continues(source.id, shots, piece.start)
        for index, shot in enumerate(shots):
            if index or not continues:
                self.shows[(source.id, shot)] = self.shows.get((source.id, shot), 0) + 1
            self.last[(source.id, shot)] = piece.at + piece.duration
        # A slice showing the picture of an earlier shot is a showing of that shot too (#1255).
        for shot in () if continues else self.kin(source.id, shots, piece.start, piece.end):
            self.shows[(source.id, shot)] = self.shows.get((source.id, shot), 0) + 1
            self.last[(source.id, shot)] = piece.at + piece.duration
        self.take = (self.take | set(shots)) if self._continues_take(source.id, piece.start) else set(shots)
        if source.layout is not None:
            self.pictures.setdefault(source.id, []).append((piece.start, piece.end,
                                                            source.shot((piece.start + piece.end) / 2)))
        if not continues:
            self.run_start = piece.at
        size = source.size(piece.start, piece.end)
        self.aerials, self.waters, self.aerial_start = self.runs(size, continues, piece.at)
        if size in RELIEF:
            self.relief_end = piece.at + piece.duration
        self.previous_size = size
        self.previous, self.previous_shot = piece, (source.id, shots[-1])
        self.previous_pan = source.pan(piece.start, piece.end)

    def runs(self, size: str, continues: bool, at: float) -> tuple[int, int, float]:
        """(aerial shots in a row, water-only aerials in a row, when the aerial run began) once a slice of ``size``
        starting at ``at`` is shown; a slice continuing the shot just shown adds no shot."""
        if size not in AERIAL:
            return 0, 0, at
        added = 0 if continues else 1
        aerials = self.aerials + added if self.previous_size in AERIAL else 1
        start = self.aerial_start if self.previous_size in AERIAL else at
        if size == "aerial_water":
            waters = self.waters + added if self.previous_size == "aerial_water" else 1
        else:
            waters = 0
        return aerials, waters, start

    def variety(self, size: str, continues: bool, at: float, length: float, spec: Sequence[tuple[float, float]]) -> int:
        """How many shot-size rules (#1254) a slice of ``size`` at ``at`` would break: an aerial run past
        ``MAX_AERIAL_RUN`` shots or ``AERIAL_SECONDS``, a water run past ``MAX_WATER_RUN``, a spec sentence left more
        than ``SPEC_RELIEF`` s without relief. ``look_alike`` is the variety check's other plan rule."""
        broken = 0
        aerials, waters, start = self.runs(size, continues, at)
        if size in AERIAL and (aerials > MAX_AERIAL_RUN or at + length - start > AERIAL_SECONDS + 1e-9):
            broken += 1
        if waters > MAX_WATER_RUN:
            broken += 1
        if size not in RELIEF:
            for low, high in spec:
                bare = min(at + length, high) - max(self.relief_end, low)
                if low < at + length and high > at and bare > SPEC_RELIEF + 1e-9:
                    broken += 1
                    break
        return broken

    def same_shot(self, source_id: str, shots: tuple[int, ...]) -> bool:
        return self.previous_shot is not None and self.previous_shot == (source_id, shots[0])

    def _continues_take(self, source_id: str, start: float) -> bool:
        """Whether a slice of ``source_id`` from ``start`` carries on the take the previous slice showed."""
        return (self.previous is not None and self.previous.source_id == source_id
                and TAKE_GAP[0] - 1e-9 <= start - self.previous.end <= TAKE_GAP[1] + 1e-9)

    def kin(self, source_id: str, shots: tuple[int, ...], start: float, end: float) -> tuple[int, ...]:
        """The other shots of the source already shown with the same picture as [start, end] (#1255): a slice that
        shows one is a second showing of it. The take the slice carries on is not a repeat of itself."""
        source = self.sources.get(source_id)
        if source is None or source.layout is None:
            return ()
        skip = set(shots) | (self.take if self._continues_take(source_id, start) else set())
        found: list[int] = []
        for low, high, shot in self.pictures.get(source_id, ()):
            if shot not in skip and shot not in found and source.alike(start, end, low, high):
                found.append(shot)
        return tuple(found)

    def _continues(self, source_id: str, shots: tuple[int, ...], start: float) -> bool:
        return (self.same_shot(source_id, shots) and self.previous is not None
                and abs(start - self.previous.end) <= JOIN)

    def look_alike(self, source_id: str, shots: tuple[int, ...], start: float, end: float, at: float) -> bool:
        """Whether a slice would show the picture of another shot of its source that left the screen less than
        ``REVISIT_GAP`` s before (``kin``; the variety check's look-alike rule, #1259)."""
        if self._continues(source_id, shots, start):
            return False
        return any(at - self.last.get((source_id, shot), -math.inf) < REVISIT_GAP - 1e-9
                   for shot in self.kin(source_id, shots, start, end))

    def check(self, source_id: str, shots: tuple[int, ...], start: float, end: float, at: float, *,
              revisit_ok: bool, strict: bool, hard: bool = True, repeat: bool = False) -> tuple[bool, bool]:
        """(allowed, a revisit) for a slice of ``shots``.

        Two slices in a row from one shot must continue each other, always. With ``strict``, a shot shown before
        comes back only with ``revisit_ok`` and ``REVISIT_GAP`` s after it was last on screen, and a run of one shot
        stays under ``HOLD_MAX``. With ``hard`` (every round but the rescue, ADR-0076), a shot comes on screen at most
        ``MAX_SHOWINGS`` times, never within ``SPLIT_WINDOW`` s of where the film left it, and footage already shown
        (``repeat``) only ``FAR_REPEAT`` s after.
        """
        continues = self._continues(source_id, shots, start)
        if self.same_shot(source_id, shots) and not continues:
            return False, False
        if continues and strict and at + (end - start) - self.run_start > HOLD_MAX + 1e-9:
            return False, False
        revisit = False
        # The slice's own shots, then the earlier shots showing its picture (#1255, ``kin``; never the same seconds).
        own = shots[1:] if continues else shots
        kin = () if continues else self.kin(source_id, shots, start, end)
        for shot, far in [(shot, FAR_REPEAT if repeat else SPLIT_WINDOW) for shot in own] + [(shot, SPLIT_WINDOW) for shot in kin]:
            seen = self.last.get((source_id, shot))
            if seen is None:
                continue
            revisit = True
            if strict and (not revisit_ok or at - seen < REVISIT_GAP - 1e-9):
                return False, True
            if hard and (self.shows.get((source_id, shot), 0) >= MAX_SHOWINGS or at - seen < far - 1e-9):
                return False, True
        return True, revisit


class _Pass(NamedTuple):
    """What one round of the search may use; each round allows a little more than the one before."""
    soft: bool = False
    short: bool = False
    revisit: bool = False
    reuse: bool = False
    # A shot may come back sooner than ``REVISIT_GAP`` (still never as a jump inside the shot just shown).
    loose: bool = False
    # A shot past its showings or back sooner than the hard rules allow (ADR-0076), flagged ``rescue``: a clean shot
    # shown a third time still beats burned-in text, another subject or a face.
    again: bool = False
    text: bool = False
    # The rescue (ADR-0076): every source, another subject, a presenter or a big face, a banned stretch, a shot past
    # its showings, slices across shot cuts. Every slice it makes says which rule it broke.
    free: bool = False
    # A slice may break a variety rule (#1295: an aerial or water run, a bare spec sentence, a look-alike), ranked after
    # those that do not. The ``GATED`` rounds run first without it.
    varied: bool = True

    @property
    def strict(self) -> bool:
        return not (self.loose or self.free)


_MORE = ("soft", "short", "revisit", "reuse", "loose", "again", "text", "free")
# Each round allows one more thing than the one before: strict, then soft filler, short slices, revisits, repeated
# footage far away, revisits sooner than REVISIT_GAP (never an A/B/A), a shot past the showing rules, big text, and
# last the rescue.
OPEN = tuple(_Pass(**{name: True for name in _MORE[:count]}) for count in range(len(_MORE) + 1))
# The same rounds first keep the variety rules, up to repeated footage (#1295).
PASSES = tuple(rules._replace(varied=False) for rules in OPEN[:GATED]) + OPEN
LABEL_PASSES = PASSES[:GATED] + OPEN[:LABEL_ROUNDS]


def _near(scene: Scene, source_id: str, start: float) -> float:
    """Seconds from ``start`` to the closest footage this scene cites in that source (its own start when it cites none).

    Footage next to what the narration talks about usually shows the same thing, so uncited filler is taken
    as close to the cited ranges as the other rules allow instead of from the top of the source.
    """
    gaps = [max(0.0, ref.start - start, start - ref.end) for ref in scene.refs if ref.source_id == source_id]
    return round(min(gaps), 3) if gaps else start


def _overlapping(windows: Sequence[tuple[float, float]], low: float, high: float) -> list[tuple[float, float]]:
    return [(a, b) for a, b in windows if b > low + EPSILON and a < high - EPSILON]


def _without(pieces: Iterable[tuple[float, float]], spans: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """The parts of ``pieces`` outside every span (sorted spans)."""
    found = []
    for low, high in pieces:
        cursor = low
        for a, b in spans:
            if b <= cursor:
                continue
            if a >= high:
                break
            if a - cursor > EPSILON:
                found.append((cursor, a))
            cursor = max(cursor, b)
        if high - cursor > EPSILON:
            found.append((cursor, high))
    return found


def _candidates(scene: Scene, sources: dict[str, Source], *, crossed: bool) -> list[tuple[int, int, str, float, float, float, float]]:
    """(tier, ref order, source, window low, window high, earliest start, latest start) of every shot a slice could use.

    A cited slice starts inside the cited range; around it, within ``WIDEN`` of it; uncited filler anywhere in the shot.
    With ``crossed`` the whole source is one window (the old behaviour, a last resort).
    """
    def windows(source: Source) -> Sequence[tuple[float, float]]:
        # Clean windows are never crossed: past their edge the crop would show text.
        return ((0.0, source.duration),) if crossed and source.clean is None else source.windows

    found: list[tuple[int, int, str, float, float, float, float]] = []
    cited = [ref for ref in scene.refs if ref.source_id in sources]
    for order, ref in enumerate(cited):
        source = sources[ref.source_id]
        for a, b in _overlapping(windows(source), ref.start, ref.end):
            found.append((CITED, order, ref.source_id, a, b, ref.start, ref.end))
        low, high = ref.start - WIDEN, ref.end + WIDEN
        for a, b in _overlapping(windows(source), low, high):
            found.append((AROUND, order, ref.source_id, a, b, low, high))
    cited_ids = list(dict.fromkeys(ref.source_id for ref in cited))
    rest = len(cited)
    for source_id in cited_ids:
        found += [(SAME_SOURCES, rest, source_id, a, b, a, b) for a, b in windows(sources[source_id])]
    for source_id in sorted(sources):
        if source_id not in cited_ids:
            found += [(ANY_SOURCE, rest + 1, source_id, a, b, a, b) for a, b in windows(sources[source_id])]
    return found


def _targets(scene: Scene, counter: int, remaining: float, minimum: float, first: bool) -> float:
    """How long the next slice would like to be."""
    cap = min(scene.max_slice, MAX_SLICE)
    if scene.hold == "first" and first:
        return min(cap, LONG_TARGET)
    if scene.hold == "last":
        if remaining <= cap + 1e-9 and remaining >= min(cap, LONG_MIN):
            return remaining
        if remaining > cap and remaining - minimum >= min(cap, LONG_MIN):
            # Leave the held shot for the end of the scene.
            normal = min(cap, RHYTHM[counter % len(RHYTHM)])
            return max(minimum, min(normal, remaining - LONG_TARGET))
    pace = RHYTHM[counter % len(RHYTHM)]
    # A slower chapter (a longer pacing) stretches the rhythm, a faster one compresses it.
    if cap < MAX_SLICE:
        pace = pace * cap / MAX_SLICE + minimum * (1 - cap / MAX_SLICE)
    return max(minimum, min(cap, pace))


def _segments(scene: Scene) -> list[tuple[float, float, Insert | None]]:
    """The scene's slot as footage stretches and generated inserts, in time order."""
    found: list[tuple[float, float, Insert | None]] = []
    cursor = scene.start
    for insert in sorted(scene.inserts, key=lambda item: item.offset):
        start = max(cursor, scene.start + insert.offset)
        end = min(scene.end, start + insert.duration)
        if end - start < 1.0:
            continue
        if start - cursor > EPSILON:
            found.append((cursor, start, None))
        found.append((start, end, insert))
        cursor = end
    if scene.end - cursor > EPSILON:
        found.append((cursor, scene.end, None))
    return found


def _kept_refs(scene: Scene) -> tuple[Scene, list[str]]:
    """The scene without its citations of another subject's footage (``subject``), and those sources."""
    dropped = sorted({ref.source_id for ref in scene.refs if scene.subject(ref.source_id)[0] == OFF})
    if not dropped:
        return scene, []
    kept = tuple(ref for ref in scene.refs if ref.source_id not in dropped)
    return replace(scene, refs=kept), dropped


def drawn_only(scenes: Sequence[Scene]) -> list[tuple[Scene, list[Slice], list[str]]]:
    """``plan`` without footage: each scene's maps and data slides at their times, for scenes cut by hand."""
    return [(scene, [Slice(insert.source_id, 0.0, round(end - start, 3), round(start, 3), 0, kind=insert.kind, ref=insert.ref)
                     for start, end, insert in _segments(scene) if insert is not None and insert.kind != FOOTAGE], [])
            for scene in scenes]


def plan(scenes: Sequence[Scene], sources: Iterable[Source]) -> list[tuple[Scene, list[Slice], list[str]]]:
    every = {source.id: source for source in sources}
    if not every:
        raise ValueError("no sources")
    usable = {key: source for key, source in every.items() if source.usable} or every
    used = _Used()
    flow = _Flow()
    flow.sources = every
    counter = 0
    result: list[tuple[Scene, list[Slice], list[str]]] = []
    for original in scenes:
        scene, dropped = _kept_refs(original)
        cache: dict[tuple, list] = {}
        slices: list[Slice] = []
        minimum = shortest(scene.max_slice)
        for seg_start, seg_end, insert in _segments(scene):
            if insert is not None and insert.kind == FOOTAGE and insert.source_id in every:
                # The cold open (#1257): the given take, a showing like any other slice.
                length = round(seg_end - seg_start, 3)
                piece = Slice(insert.source_id, round(insert.start, 3), round(insert.start + length, 3),
                              round(seg_start, 3), 0, flags=(COLD_OPEN,))
                slices.append(piece)
                used.add(piece.source_id, piece.start, piece.end)
                flow.add(every[piece.source_id], piece)
                continue
            if insert is not None and insert.kind != FOOTAGE:
                piece = Slice(insert.source_id, 0.0, round(seg_end - seg_start, 3), round(seg_start, 3), 0, kind=insert.kind, ref=insert.ref)
                slices.append(piece)
                flow.break_run(seg_end)
                continue
            at, remaining = seg_start, seg_end - seg_start
            while remaining > EPSILON:
                choice = None
                # The scene's first planned shot (held in the hook); the cold open before it does not count.
                first = not any(piece.kind == FOOTAGE and COLD_OPEN not in piece.flags for piece in slices)
                target = _targets(scene, counter, remaining, minimum, first)
                if scene.label and at < scene.label[1] - LABEL_SLACK and scene.refs:
                    # Under a lower third (#1285): the cited sources' footage through every round that keeps the hard
                    # rules, before any other source's.
                    for rules in LABEL_PASSES:
                        key = (False, usable is every)
                        if key not in cache:
                            cache[key] = _candidates(scene, usable, crossed=False)
                        if ("label",) not in cache:
                            cache[("label",)] = [item for item in cache[key] if item[0] < ANY_SOURCE]
                        least = min(RELAXED if rules.short else minimum, minimum)
                        choice = _choose(cache[("label",)], usable, used, flow, min(max(target, least), scene.max_slice),
                                         remaining, least, at=at, scene=scene, rules=rules)
                        if choice is not None:
                            break
                for rules in () if choice is not None else PASSES:
                    pool = every if rules.free else usable
                    least = RELAXED if rules.short and not rules.free else minimum
                    least = min(least, minimum)
                    key = (rules.free, pool is every)
                    if key not in cache:
                        cache[key] = _candidates(scene, pool, crossed=rules.free)
                    choice = _choose(cache[key], pool, used, flow, min(max(target, least), scene.max_slice), remaining,
                                     least, at=at, scene=scene, rules=rules)
                    if choice is not None:
                        break
                if choice is None:
                    raise ValueError(f"no footage long enough for {scene.scene_id}")
                tier, source_id, start, end, flags = choice
                source = every[source_id]
                shown = used.shown(source_id, start, end)
                reused = shown > 0.5 or (tier == REUSED and shown > EPSILON)
                crossed = len(source.shots(start, end)) > 1
                if end - start < minimum - 1e-6 and end - start < remaining - 1e-6:
                    flags = (*flags, "short")
                piece = Slice(source_id, round(start, 3), round(end, 3), round(at, 3), tier, reused=reused, crossed=crossed,
                              flags=tuple(flag for flag in FLAGS if flag in flags))
                slices.append(piece)
                used.add(source_id, piece.start, piece.end)
                flow.add(source, piece)
                counter += 1
                at += end - start
                remaining = seg_end - at
        tiers = sorted({piece.tier for piece in slices if piece.kind == FOOTAGE})
        notes = [TIER_NOTES[tier] for tier in tiers if tier in TIER_NOTES]
        flagged = {flag for piece in slices for flag in piece.flags}
        notes += [FLAG_NOTES[flag] for flag in FLAGS if flag in flagged]
        if dropped:
            notes.append(DROPPED_NOTE.format(sources=", ".join(dropped)))
        if any(piece.crossed for piece in slices):
            notes.append(CROSSED_NOTE)
        result.append((original, slices, notes))
    return result


class _Around(_Flow):
    """The flow around a slice being replaced (``repair``): the shots of the slices after it count too, so the new
    footage makes no A/B/A split, revisit or jump cut with what follows either."""

    def __init__(self) -> None:
        super().__init__()
        # (source, shot) -> film time a later slice first shows it.
        self.ahead: dict[tuple[str, int], float] = {}
        # (source, shot) -> how many times the slices after it bring it on screen.
        self.ahead_shows: dict[tuple[str, int], int] = {}
        # (source, shot) the very next slice opens with (no generated picture between).
        self.following: tuple[str, int] | None = None
        # Each later footage slice's (start, end, film time, shot) per source, and the very next slice (#1255).
        self.ahead_pictures: dict[str, list[tuple[float, float, float, int]]] = {}
        self.next_piece: Slice | None = None

    def look_ahead(self, later: Sequence[Slice], sources: dict[str, Source]) -> None:
        """What the slices after the one replaced show: each shot's first time on screen and how many times."""
        self.ahead, self.ahead_shows, self.ahead_pictures = {}, {}, {}
        previous: tuple[str, int, float] | None = None
        for item in later:
            if item.kind != FOOTAGE or item.source_id not in sources:
                previous = None
                continue
            if sources[item.source_id].layout is not None:
                self.ahead_pictures.setdefault(item.source_id, []).append(
                    (item.start, item.end, item.at, sources[item.source_id].shot((item.start + item.end) / 2)))
            shots = sources[item.source_id].shots(item.start, item.end)
            for index, shot in enumerate(shots):
                key = (item.source_id, shot)
                self.ahead.setdefault(key, item.at)
                continues = (not index and previous is not None and previous[:2] == key
                             and abs(item.start - previous[2]) <= JOIN)
                if not continues:
                    self.ahead_shows[key] = self.ahead_shows.get(key, 0) + 1
            previous = (item.source_id, shots[-1], item.end)
        nxt = later[0] if later else None
        self.following = ((nxt.source_id, sources[nxt.source_id].shot(nxt.start))
                          if nxt is not None and nxt.kind == FOOTAGE and nxt.source_id in sources else None)
        self.next_piece = nxt if nxt is not None and nxt.kind == FOOTAGE and nxt.source_id in sources else None

    def check(self, source_id: str, shots: tuple[int, ...], start: float, end: float, at: float, *,
              revisit_ok: bool, strict: bool, hard: bool = True, repeat: bool = False) -> tuple[bool, bool]:
        allowed, revisit = super().check(source_id, shots, start, end, at, revisit_ok=revisit_ok, strict=strict,
                                         hard=hard, repeat=repeat)
        if not allowed:
            return allowed, revisit
        for shot in shots:
            if (source_id, shot) == self.following:
                return False, True
            seen = self.ahead.get((source_id, shot))
            if seen is None:
                continue
            revisit = True
            gap = seen - (at + end - start)
            if strict and (not revisit_ok or gap < REVISIT_GAP - 1e-9):
                return False, True
            shows = self.shows.get((source_id, shot), 0) + self.ahead_shows.get((source_id, shot), 0)
            if hard and (shows >= MAX_SHOWINGS or gap < (FAR_REPEAT if repeat else SPLIT_WINDOW) - 1e-9):
                return False, True
        # A later slice showing the same picture (#1255), unless it carries on this slice's take.
        source = self.sources.get(source_id)
        for low, high, seen, shot in self.ahead_pictures.get(source_id, ()) if source is not None else ():
            following = self.next_piece
            if shot in shots or (following is not None and following.source_id == source_id and following.start == low
                                 and TAKE_GAP[0] - 1e-9 <= low - end <= TAKE_GAP[1] + 1e-9):
                continue
            if not source.alike(start, end, low, high):
                continue
            revisit = True
            gap = seen - (at + end - start)
            if strict and (not revisit_ok or gap < REVISIT_GAP - 1e-9):
                return False, True
            shows = self.shows.get((source_id, shot), 0) + self.ahead_shows.get((source_id, shot), 0)
            if hard and (shows >= MAX_SHOWINGS or gap < SPLIT_WINDOW - 1e-9):
                return False, True
        return True, revisit


# What a replacement may use, in order: strict, soft, a shot shown again REVISIT_GAP away, sooner (never an A/B/A), and
# last footage shown before, once, FAR_REPEAT away (ADR-0076). Never another subject, a presenter, a big face, a banned
# stretch or a slice across a cut: a slice nothing clean fits is kept and reported instead.
_REPAIRS = (_Pass(), _Pass(soft=True), _Pass(soft=True, revisit=True), _Pass(soft=True, revisit=True, loose=True),
            _Pass(soft=True, revisit=True, reuse=True, loose=True))
# Each first keeping the variety rules (#1295).
REPAIR_PASSES = tuple(rules._replace(varied=False) for rules in _REPAIRS) + _REPAIRS


def repair(scenes: Sequence[Scene], sources: Iterable[Source], placed: Sequence[tuple[str, int, Slice]],
           redo: Iterable[tuple[str, int]]) -> dict[tuple[str, int], Slice | None]:
    """New footage for the slices ``redo`` names ((scene id, index) in ``placed``, every slice of a plan), each at its
    place and exactly its length, under the plan's rules: never source time another slice shows (``REUSE_MARGIN``
    around it) while fresh footage is left, then once footage another slice shows ``FAR_REPEAT`` s away (ADR-0076);
    never the footage of a slice being replaced, never across a cut, never a hard rule broken. None for a slice
    nothing fits: it is kept as it is."""
    every = {source.id: source for source in sources}
    usable = {key: source for key, source in every.items() if source.usable} or every
    wanted = set(redo)
    by_scene = {scene.scene_id: _kept_refs(scene)[0] for scene in scenes}
    order = sorted(placed, key=lambda item: (item[2].at, item[0], item[1]))
    used = _Used()
    # The footage of every slice being replaced (its text, a face, a flash was found there): never shown again.
    avoid: dict[str, list[tuple[float, float]]] = {}
    for scene_id, index, piece in order:
        # Every slice's footage, the ones to replace too: the new footage keeps away from what was read there.
        if piece.kind == FOOTAGE and piece.source_id in every:
            used.add(piece.source_id, piece.start, piece.end)
            if (scene_id, index) in wanted:
                avoid.setdefault(piece.source_id, []).append((piece.start - REUSE_MARGIN, piece.end + REUSE_MARGIN))
    avoid = {key: sorted(value) for key, value in avoid.items()}
    flow = _Around()
    flow.sources = every
    result: dict[tuple[str, int], Slice | None] = {}
    for position, (scene_id, index, piece) in enumerate(order):
        # A slice of a source outside the pool (a non-commercial one, ADR-0076) is replaced like any other.
        known = piece.source_id in every
        if piece.kind != FOOTAGE:
            flow.break_run(piece.at + piece.duration)
            continue
        scene = by_scene.get(scene_id)
        if (scene_id, index) not in wanted or scene is None:
            if known:
                flow.add(every[piece.source_id], piece)
            else:
                flow.break_run()
            continue
        flow.look_ahead([item for _, _, item in order[position + 1:]], every)
        candidates = _candidates(scene, usable, crossed=False)
        choice = None
        if (scene.label and piece.at < scene.label[1] - LABEL_SLACK
                and piece.at + piece.duration > scene.label[0] + LABEL_SLACK):
            # Under a lower third (#1285): the cited sources' footage first.
            for rules in REPAIR_PASSES:
                choice = _choose([item for item in candidates if item[0] < ANY_SOURCE], usable, used, flow,
                                 piece.duration, piece.duration, piece.duration, at=piece.at, scene=scene, rules=rules,
                                 exact=piece.duration, avoid=avoid)
                if choice is not None:
                    break
        for rules in () if choice is not None else REPAIR_PASSES:
            choice = _choose(candidates, usable, used, flow, piece.duration, piece.duration, piece.duration, at=piece.at,
                             scene=scene, rules=rules, exact=piece.duration, avoid=avoid)
            if choice is not None:
                break
        if choice is None:
            result[(scene_id, index)] = None
            if known:
                flow.add(every[piece.source_id], piece)
            else:
                flow.break_run()
            continue
        tier, source_id, start, _end, flags = choice
        shown = used.shown(source_id, start, start + piece.duration)
        new = Slice(source_id, round(start, 3), round(start + piece.duration, 3), piece.at, tier,
                    reused=shown > 0.5 or (tier == REUSED and shown > EPSILON),
                    flags=tuple(flag for flag in FLAGS if flag in flags))
        used.add(source_id, new.start, new.end)
        flow.add(every[source_id], new)
        result[(scene_id, index)] = new
    return result


def _blocked(source: Source, scene: Scene, rules: _Pass, uncited: bool,
             avoid: Sequence[tuple[float, float]] = ()) -> list[tuple[float, float]]:
    """The stretches of ``source`` this round may not use."""
    spans: list[tuple[float, float]] = list(avoid) + list(source.off)
    if not rules.text:
        spans += source.text
    # Cited footage keeps its soft stretches (ranked after the sharp ones); filler leaves them for later rounds.
    if not rules.soft and uncited:
        spans += source.soft
    if not rules.free:
        # The hard rules (ADR-0076): only the rescue shows these.
        spans += source.banned
        if not scene.heads_ok:
            spans += source.people
        if not scene.people_ok:
            spans += source.faces
    return sorted(spans)


def _choose(candidates, sources: dict[str, Source], used: _Used, flow: _Flow, target: float, remaining: float,
            minimum: float, *, at: float, scene: Scene, rules: _Pass, exact: float | None = None,
            avoid: dict[str, Sequence[tuple[float, float]]] | None = None
            ) -> tuple[int, str, float, float, tuple[str, ...]] | None:
    """The best slice for the next ``remaining`` seconds of the scene under ``rules``; ``exact``: a slice exactly that
    long (``repair``); ``avoid``: source stretches never used (the slices ``repair`` replaces)."""
    best: tuple | None = None
    cap = min(scene.max_slice, MAX_SLICE)
    previous = flow.previous
    blocked: dict[tuple[str, bool], list[tuple[float, float]]] = {}

    def sized(room: float) -> float | None:
        if exact is not None:
            return exact if room >= exact - 1e-9 else None
        return fit_length(remaining, target, room, minimum, cap)

    for tier, order, source_id, low, high, earliest, latest in candidates:
        source = sources[source_id]
        uncited = tier >= SAME_SOURCES
        kind, similarity = scene.subject(source_id) if uncited else (NEUTRAL, 0)
        if kind == OFF and not rules.free:
            continue
        if (source_id, uncited) not in blocked:
            blocked[(source_id, uncited)] = _blocked(source, scene, rules, uncited, (avoid or {}).get(source_id, ()))
        joined = (previous.start, previous.end) if previous is not None and previous.source_id == source_id else None
        if rules.reuse:
            # Repeated footage may start at the window's start or where any earlier use of it ends: with ``again``
            # in the ranking, the stretch shown the fewest times wins.
            pieces = [(low, high)] + [(b, high) for _a, b in used.ranges.get(source_id, ()) if low + EPSILON < b < high - EPSILON]
        else:
            pieces = used.free(source_id, low, high, REUSE_MARGIN, joined)
        for free_low, free_high in _without(pieces, blocked[(source_id, uncited)]):
            room = free_high - free_low
            if room < min(minimum, remaining) - 1e-9:
                continue
            # Start as close to the wanted range as the shot allows, then as early as the length needs.
            wanted = max(free_low, earliest)
            if wanted >= min(free_high, latest + EPSILON):
                continue
            length = sized(free_high - wanted)
            start = wanted
            if length is None:
                # The shot has more room before the wanted start: slide back inside it.
                length = sized(room)
                if length is None:
                    continue
                start = max(free_low, free_high - length)
                if start >= latest + EPSILON:
                    continue
            end = start + length
            shots = source.shots(start, end)
            hard = not (rules.again or rules.free)
            if flow.same_shot(source_id, shots) and abs(start - previous.end) > JOIN:
                # The shot just shown: only as its continuation, never a jump inside it.
                if not (free_low - JOIN <= previous.end < free_high - EPSILON) or previous.end >= latest + EPSILON:
                    continue
                start = max(free_low, previous.end)
                length = sized(free_high - start)
                if length is None:
                    continue
                end = start + length
                shots = source.shots(start, end)
            repeat = rules.reuse and used.shown(source_id, start, end) > EPSILON
            allowed, revisit = flow.check(source_id, shots, start, end, at, revisit_ok=rules.revisit, strict=rules.strict,
                                          hard=hard, repeat=repeat)
            if not allowed:
                continue
            # A slice that would leave a sliver of its shot runs on to the shot's natural cut.
            left = free_high - end
            rest = remaining - (end - start + left)
            if (exact is None and 0 < left < TAIL and end - start + left <= cap + 1e-9 and rest >= minimum - 1e-9
                    and _tiles(rest, minimum, cap)):
                longer, _ = flow.check(source_id, shots, start, free_high, at, revisit_ok=rules.revisit, strict=rules.strict,
                                       hard=hard, repeat=repeat)
                if longer:
                    end, length = free_high, free_high - start
            soft = source.is_soft(start, end)
            person = ((source.shows_people(start, end) and not scene.heads_ok)
                      or (source.shows_faces(start, end) and not scene.people_ok))
            banned = source.shows_banned(start, end)
            # The rescue: whether the slice breaks a showing rule the other rounds keep (ADR-0076).
            rescue = not hard and not flow.check(source_id, shots, start, end, at, revisit_ok=True, strict=False,
                                                 repeat=used.shown(source_id, start, end) > EPSILON)[0]
            same = previous is not None and previous.source_id == source_id
            # Shot sizes (#1254): a slice that would stretch an aerial or water run or leave a spec sentence bare ranks
            # after the footage of its rank that does not.
            variety = flow.variety(source.size(start, end), flow._continues(source_id, shots, start), at, end - start,
                                   scene.spec)
            if not rules.varied and (variety or flow.look_alike(source_id, shots, start, end, at)):
                continue
            # Uncited footage is uncited wherever it comes from: between the rest of a cited
            # source and another source, what the scene is about decides, then the A/B interleaving (#450).
            rank = REUSED if rules.reuse else min(tier, SAME_SOURCES)
            if source.portrait and not rules.reuse:
                rank = max(rank, SAME_SOURCES)
            near = _near(scene, source_id, start) if uncited or rules.reuse else 0.0
            # Filler closest to the scene's subject first; cited footage is already on topic.
            relevance = 0
            if uncited or rules.reuse:
                if scene.terms and source.lines:
                    relevance += keywords.score(scene.terms, source.concepts_between(start, end))
                relevance += similarity + (3 if kind == ON else 0)
            # A held shot wants a long clean shot; otherwise a length near the rhythm's.
            fit = int(abs(length - target) / 0.75)
            # The held shot of an act (target 5–6 s) wants a long clean shot more than it wants the cited range.
            held = int(length < LONG_MIN - EPSILON) if target >= LONG_MIN - EPSILON else 0
            pan = source.pan(start, end)
            opposite = int(pan * flow.previous_pan < 0)
            backwards = int(same and start < previous.start)
            # Repeated footage: what was shown the fewest times first, so a repeat never lands on one stretch again and again.
            again = round(used.times(source_id, start, end) * 4) if rules.reuse else 0
            key = (int(kind == OFF), int(banned), int(person), int(rescue), int(revisit), int(source.heavy), held, variety, rank,
                   again, int(soft), int(source.portrait), -relevance, int(same), opposite, backwards, fit, order, near,
                   source_id, start)
            if best is None or key < best[0]:
                flags = tuple(name for name, on in (("soft", soft), ("revisit", revisit), ("off_subject", kind == OFF),
                                                    ("person", person), ("banned", banned), ("rescue", rescue)) if on)
                best = (key, (REUSED if rules.reuse else tier, source_id, start, end, flags))
    return best[1] if best else None
