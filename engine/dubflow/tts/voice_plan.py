"""Which cloud voice key reads a whole run (Issue #1146, ADR-0066).

A user can save several Vibi.pro and ElevenLabs keys (#1042). Before this,
the keys were used in their saved order and a key that ran dry handed the
next line to the next key: a video could change accounts halfway, or stop
when every key ran dry, after part of the narration was already paid for.

``plan`` looks before reading:

* the credits the run needs: the characters of the lines not already in the
  audio cache, times the model's credits per character as the service lists it
  (``vibi.credit_rate``; 1 when the listing does not say), plus ``MARGIN``;
* each key's credits left (``me()``), in saved order;
* the first key that covers the whole run reads it. With ``choice`` "auto" and
  an ElevenLabs voice, the other service's keys come next, the same voice read
  through Vibi.pro or straight from ElevenLabs. Nothing covers it: the key
  with the most credits starts, the others follow;
* every key known to be empty or refused: ``NO_CREDITS`` before any line is
  paid for.

``PlannedClient`` then reads every line with the chosen key and only moves on
when that key refuses a line (``vibi.ROTATE``), saying so in ``notes``. No key
is ever logged or returned; a key is named by its service and number.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import math
from typing import Any, Callable, Iterable, Mapping, Sequence

from .vibi import ROTATE, SERVICES, AudioCache, VibiError, VoiceSettings, _single, credit_rate, split_keys

# Spare credits on top of the estimate: the services round, retry and count characters slightly differently.
MARGIN = 0.15
CHOICES = ("auto", "same_service", "in_order")
DEFAULT_CHOICE = "auto"
MAX_KEYS = 10  # Keys per service Cài đặt › Giọng đọc keeps (ai_keys.rs MAX_VOICE_KEYS).
SERVICE_NAMES = {"vibi": "Vibi.pro", "elevenlabs": "ElevenLabs"}
# A voice another service cannot find or may not use: that service's keys hand the line on as well.
CROSS_SERVICE = frozenset({"NOT_FOUND", "VOICE_DENIED"})


def number(value: float | int | None) -> str:
    """``12.345`` (Vietnamese thousands), ``?`` when unknown."""
    if value is None:
        return "?"
    return f"{int(round(value)):,}".replace(",", ".")


def texts_to_read(texts: Iterable[str]) -> list[str]:
    """The distinct non-empty lines, in order: a line is read (and paid for) once."""
    seen: dict[str, None] = {}
    for text in texts:
        line = str(text or "").strip()
        if line:
            seen.setdefault(line, None)
    return list(seen)


def characters(settings: VoiceSettings, texts: Iterable[str], cache: AudioCache | None = None) -> int:
    """The characters still to be read: lines already in ``cache`` cost nothing."""
    return sum(len(text) for text in texts_to_read(texts) if cache is None or not cache.path(settings, text).is_file())


def needed_credits(chars: int, rate: float) -> int:
    return math.ceil(chars * rate * (1 + MARGIN)) if chars > 0 else 0


def job_options(value: Any) -> dict[str, Any]:
    """The ``plan`` object of cloud_voice.json / vibi_voice.json: the profile's key choice, and one job's service and key
    number (1-based). Raises ValueError for anything else."""
    if value is None:
        return {}
    if not isinstance(value, Mapping) or set(value) - {"choice", "service", "key"}:
        raise ValueError("plan must hold only choice, service and key")
    choice, service, key = value.get("choice"), value.get("service"), value.get("key")
    if choice is not None and choice not in CHOICES:
        raise ValueError("plan.choice must be auto, same_service or in_order")
    if service is not None and service not in SERVICES:
        raise ValueError("plan.service must be vibi or elevenlabs")
    if key is not None and (type(key) is not int or not 1 <= key <= MAX_KEYS):
        raise ValueError(f"plan.key must be a key number from 1 to {MAX_KEYS}")
    return {name: item for name, item in (("choice", choice), ("service", service), ("key", key)) if item is not None}


def for_service(settings: VoiceSettings, service: str) -> VoiceSettings:
    """The same voice read through ``service``; only an ElevenLabs voice can be read through both."""
    if service == settings.service:
        return settings
    if service not in SERVICES or (service == "elevenlabs" and settings.provider != "elevenlabs"):
        raise VibiError("SETTINGS_INVALID", "Giọng MiniMax chỉ đọc được qua Vibi.pro")
    return replace(settings, service=service)


@dataclass
class Lane:
    """One saved key of one service (never the key itself in anything shown)."""

    service: str
    index: int
    count: int
    client: Any = field(repr=False)
    balance: float | None = None
    ok: bool = True
    code: str = ""
    message: str = ""

    def label(self) -> str:
        name = SERVICE_NAMES[self.service]
        return f"{name} số {self.index + 1}/{self.count}" if self.count > 1 else f"{name} (khóa duy nhất)"

    def summary(self) -> dict[str, Any]:
        value: dict[str, Any] = {"service": self.service, "key": self.index + 1, "keys": self.count, "ok": self.ok,
                                 "credit_balance": self.balance}
        if not self.ok:
            value.update(code=self.code, message=self.message[:200])
        return value


class PlannedClient:
    """The keys of a run, best first: a line goes to the current key, in the settings of that key's service; a key that
    cannot read it (``ROTATE``, or a voice another service does not have) hands it to the next, which stays current."""

    def __init__(self, lanes: Sequence[Lane], on_switch: Callable[[str], None] | None = None) -> None:
        if not lanes:
            raise VibiError("KEY_MISSING", "Chưa có khóa nào")
        self.lanes = list(lanes)
        self.current = 0
        self.notes: list[str] = []
        self.on_switch = on_switch

    @property
    def lane(self) -> Lane:
        return self.lanes[self.current]

    def _next(self, error: VibiError) -> None:
        lane = self.lane
        self.current = (self.current + 1) % len(self.lanes)
        note = f"Khóa {lane.label()} không đọc tiếp được ({error.message[:160]}); chuyển sang khóa {self.lane.label()}."
        self.notes.append(note)
        if self.on_switch is not None:
            self.on_switch(note)

    def speak(self, settings: VoiceSettings, text: str, *, cancelled: Callable[[], bool] | None = None) -> bytes:
        last: VibiError | None = None
        for _ in range(len(self.lanes)):
            lane = self.lane
            try:
                return lane.client.speak(for_service(settings, lane.service), text, cancelled=cancelled)
            except VibiError as error:
                if error.code not in ROTATE and not (lane.service != settings.service and error.code in CROSS_SERVICE):
                    raise
                last = error
                if len(self.lanes) > 1:
                    self._next(error)
        assert last is not None
        if len(self.lanes) == 1:
            raise last
        raise VibiError(last.code, f"Cả {len(self.lanes)} khóa đều không dùng được: {last.message}", retryable=last.retryable)

    def me(self) -> dict[str, Any]:
        balances = [lane.balance for lane in self.lanes if lane.ok and isinstance(lane.balance, (int, float))]
        return {"email": "", "name": "", "credit_balance": sum(balances) if balances else None, "keys": len(self.lanes)}


@dataclass
class VoicePlan:
    """What ``plan`` decided: the client to read with, where it starts and why."""

    settings: VoiceSettings
    client: PlannedClient
    characters: int
    needed: int | None  # None: "in_order" asks nothing first
    rate: float | None
    covered: bool | None  # None: not known
    lanes: list[Lane]
    notes: list[str]

    def summary(self) -> dict[str, Any]:
        lane = self.client.lanes[0]
        return {"service": lane.service, "key": lane.index + 1, "keys": lane.count, "characters": self.characters,
                "needed_credits": self.needed, "credits_per_character": self.rate, "credit_balance": lane.balance,
                "covered": self.covered, "notes": list(self.notes)}


def _rate(lane: Lane, settings: VoiceSettings) -> float:
    """The model's credits per character as ``lane``'s service lists it; 1 when it does not say (or cannot be asked)."""
    try:
        models = lane.client.models(settings.provider)
    except VibiError:
        return 1.0
    for model in models or []:
        if isinstance(model, Mapping) and model.get("model_id") == settings.model_id:
            rate = model.get("credit_rate")
            if rate is None:
                rate = credit_rate(model)
            return float(rate) if isinstance(rate, (int, float)) and not isinstance(rate, bool) else 1.0
    return 1.0


def _balance(lane: Lane) -> None:
    try:
        account = lane.client.me()
    except VibiError as error:
        if error.retryable:  # A busy server says nothing about the key: read with it if it comes to that.
            lane.balance = None
            return
        lane.ok, lane.code, lane.message = False, error.code, error.message
        return
    balance = account.get("credit_balance") if isinstance(account, Mapping) else None
    lane.balance = float(balance) if isinstance(balance, (int, float)) and not isinstance(balance, bool) else None


def plan(settings: VoiceSettings, keys: Mapping[str, str], texts: Iterable[str], *, cache: AudioCache | None = None,
         choice: str = DEFAULT_CHOICE, service: str | None = None, key: int | None = None,
         factory: Callable[[str, str], Any] | None = None, on_switch: Callable[[str], None] | None = None) -> VoicePlan:
    """The keys to read ``texts`` in ``settings``' voice with, best first.

    ``keys`` maps each service to its saved keys (one per line). ``service`` and ``key`` (1-based) are one job's choice:
    that service only, starting at that key. ``choice`` is the profile's: "auto" may read an ElevenLabs voice through
    the other service, "same_service" may not, "in_order" uses the saved order and asks nothing first.
    """
    make = factory or _single
    choice = choice if choice in CHOICES else DEFAULT_CHOICE
    if service is not None:
        settings = for_service(settings, service)
        services = [service]
    else:
        services = [settings.service]
        other = "vibi" if settings.service == "elevenlabs" else "elevenlabs"
        if choice == "auto" and settings.provider == "elevenlabs":
            services.append(other)
    lanes_by: dict[str, list[Lane]] = {}
    for name in services:
        saved = split_keys(keys.get(name))
        lanes_by[name] = [Lane(name, index, len(saved), make(name, single)) for index, single in enumerate(saved)]
    if not any(lanes_by.values()):
        raise VibiError("KEY_MISSING", f"Chưa lưu khóa {SERVICE_NAMES[services[0]]} nào; hãy thêm trong Cài đặt › Giọng đọc")
    if not lanes_by[services[0]] and service is not None:
        raise VibiError("KEY_MISSING", f"Chưa lưu khóa {SERVICE_NAMES[service]} nào; hãy thêm trong Cài đặt › Giọng đọc")
    first = lanes_by[services[0]]
    if key is not None and not (isinstance(key, int) and not isinstance(key, bool) and 1 <= key <= len(first)):
        raise VibiError("SETTINGS_INVALID", f"Không có khóa {SERVICE_NAMES[services[0]]} số {key}; đã lưu {len(first)} khóa")
    all_lanes = [lane for name in services for lane in lanes_by[name]]
    chars = characters(settings, texts, cache)
    notes: list[str] = []

    def done(order: list[Lane], needed: int | None, rate: float | None, covered: bool | None) -> VoicePlan:
        return VoicePlan(settings, PlannedClient(order, on_switch), chars, needed, rate, covered, all_lanes, notes)

    def chosen_first(start: Lane) -> list[Lane]:
        return [start, *[lane for lane in all_lanes if lane is not start]]

    if choice == "in_order" or chars == 0:
        start = first[key - 1] if key is not None else (first[0] if first else all_lanes[0])
        if chars == 0:
            notes.append("Mọi câu đã có trong bộ nhớ đệm giọng đọc: không tốn credit.")
        else:
            notes.append(f"Đọc theo thứ tự khóa đã lưu, bắt đầu với khóa {start.label()} ({number(chars)} ký tự).")
        order = chosen_first(start) if choice != "in_order" else [*first[first.index(start):], *first[:first.index(start)]]
        return done(order, 0 if chars == 0 else None, None, None)

    rates = {name: _rate(lanes_by[name][0], for_service(settings, name)) for name in services if lanes_by[name]}
    needs = {name: needed_credits(chars, rate) for name, rate in rates.items()}
    for lane in all_lanes:
        _balance(lane)
    primary = services[0] if lanes_by[services[0]] else services[1]
    notes.append(f"Cần đọc {number(chars)} ký tự: khoảng {number(needs[primary])} credit {SERVICE_NAMES[primary]} "
                 f"({rates[primary]:g} credit/ký tự, dư {round(MARGIN * 100)} %).")

    def covers(lane: Lane) -> bool:
        return lane.ok and lane.balance is not None and lane.balance >= needs[lane.service]

    usable = [lane for lane in all_lanes if lane.ok and (lane.balance is None or lane.balance > 0)]
    covered: bool | None
    if key is not None:
        start = first[key - 1]
        covered = covers(start) if start.balance is not None else None
        if not start.ok:
            notes.append(f"Khóa {start.label()} được chọn cho việc này nhưng không dùng được ({start.message[:160]}).")
        elif covered is False:
            notes.append(f"Khóa {start.label()} được chọn cho việc này chỉ còn {number(start.balance)} credit, "
                         f"chưa đủ khoảng {number(needs[start.service])}: khi hết sẽ chuyển sang khóa khác.")
        else:
            notes.append(f"Đọc bằng khóa {start.label()} được chọn cho việc này (còn {number(start.balance)} credit).")
    else:
        if not usable:
            reasons = "; ".join(f"{lane.label()}: " + (lane.message[:120] if not lane.ok else "hết credit") for lane in all_lanes)
            raise VibiError("NO_CREDITS", f"Không khóa giọng cloud nào còn dùng được ({reasons}). Chưa đọc câu nào nên chưa tốn credit.")
        start = next((lane for lane in all_lanes if covers(lane)), None)
        covered = True
        if start is None:
            unknown = next((lane for lane in usable if lane.balance is None), None)
            if unknown is not None:
                start, covered = unknown, None
                notes.append(f"Không khóa nào chắc chắn đủ; khóa {start.label()} không cho xem số credit còn lại nên dùng thử khóa này.")
            else:
                start, covered = max(usable, key=lambda lane: lane.balance or 0.0), False
                total = sum(lane.balance or 0.0 for lane in usable)
                enough = total >= needs[primary]
                notes.append(f"Không khóa nào đủ cho cả việc này: bắt đầu với khóa {start.label()} (còn nhiều nhất, "
                             f"{number(start.balance)} credit) rồi chuyển khóa khi hết; "
                             + (f"các khóa cộng lại còn {number(total)} credit, đủ." if enough else
                                f"các khóa cộng lại chỉ còn {number(total)} credit, có thể thiếu phần cuối."))
        else:
            skipped = [lane for lane in all_lanes[:all_lanes.index(start)]]
            if skipped:
                notes.append("Bỏ qua " + "; ".join(
                    f"khóa {lane.label()} ({'không dùng được' if not lane.ok else 'còn ' + number(lane.balance) + ' credit, không đủ'})"
                    for lane in skipped) + ".")
            via = "" if start.service == settings.service else f" (cùng giọng, đọc qua {SERVICE_NAMES[start.service]})"
            notes.append(f"Đọc bằng khóa {start.label()}{via}: còn {number(start.balance)} credit, đủ cho cả việc này.")
    rest = [lane for lane in all_lanes if lane is not start and lane.ok and (lane.balance is None or lane.balance > 0)]
    rest.sort(key=lambda lane: (lane.balance is None, -(lane.balance or 0.0)))
    return done([start, *rest], needs.get(start.service, needs[primary]), rates.get(start.service, 1.0), covered)


def keys_report(settings: VoiceSettings | None, keys: Mapping[str, str], *, chars: int = 0,
                factory: Callable[[str, str], Any] | None = None) -> dict[str, Any]:
    """Every saved key's credits (no key in it) and, for ``chars`` characters in ``settings``' voice, the credits needed
    and which keys cover them: what an agent asks before it starts a cloud voice job (``get_voice_credits``)."""
    make = factory or _single
    services: dict[str, Any] = {}
    for name in SERVICES:
        saved = split_keys(keys.get(name))
        lanes = [Lane(name, index, len(saved), make(name, single)) for index, single in enumerate(saved)]
        for lane in lanes:
            _balance(lane)
        entry: dict[str, Any] = {"name": SERVICE_NAMES[name], "keys": [lane.summary() for lane in lanes]}
        usable = settings is not None and lanes and (name == settings.service or settings.provider == "elevenlabs")
        if usable and chars > 0:
            rate = _rate(lanes[0], for_service(settings, name))
            needed = needed_credits(chars, rate)
            entry.update(credits_per_character=rate, needed_credits=needed,
                         covering_keys=[lane.index + 1 for lane in lanes if lane.ok and lane.balance is not None and lane.balance >= needed])
        elif settings is not None and lanes and not usable:
            entry["note"] = "Giọng MiniMax chỉ đọc được qua Vibi.pro"
        services[name] = entry
    return {"characters": chars, "margin": MARGIN, "services": services}
