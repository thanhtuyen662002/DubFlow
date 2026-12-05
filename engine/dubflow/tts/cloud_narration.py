"""A cloud voice for the tools that narrate in Vietnamese (Issue #1147, ADR-0066).

Bán hàng (product videos), Tổng hợp (compilations) and Gói đăng bài (packages) read with VieNeu on this computer. When
the app turns the profile's cloud voice on for one of them, the host writes the voice and its key plan to a JSON file
(``vibi.rs::narration_settings``, the same file documentary narration reads) and passes ``--vibi <file>``; the saved
keys come in DUBFLOW_VIBI_KEY and DUBFLOW_ELEVENLABS_KEY, which ``load`` removes from the environment before anything
else starts.

``CloudVoice.choose`` plans the keys for every sentence the job will read (``voice_plan.plan``) before the first one is
paid for. A voice no key can read (no credits left, every key refused, settings the services refuse) leaves the job on
VieNeu with the reason, as dubbing does: nothing was paid for and the video is still made.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any, Callable, Iterable, Mapping, Sequence

from . import vibi, voice_plan

# The settings file the host writes is small; anything larger is not one.
MAX_FILE_BYTES = 64 * 1024


def read(path: Path) -> tuple[vibi.VoiceSettings, dict[str, Any]]:
    """The voice settings and the job's key plan options from the host's file; ValueError or VibiError when it is not
    one."""
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("settings file too large")
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError("settings must be an object")
    settings = vibi.VoiceSettings.from_mapping(document)
    options = voice_plan.job_options(document.get("plan"))
    if "service" in options:  # One job's service: the narration's identity is that service's voice.
        settings = voice_plan.for_service(settings, options["service"])
    return settings, options


def unavailable(reason: str) -> str:
    return f"Không dùng được giọng đám mây ({reason}): đọc bằng giọng có sẵn trong máy."


class CloudVoice:
    """The profile's cloud voice for one job, with the keys the host handed this process."""

    def __init__(self, settings: vibi.VoiceSettings, options: Mapping[str, Any], keys: Mapping[str, str]) -> None:
        self.settings = settings
        self.options = dict(options)
        self.keys = dict(keys)

    @property
    def producer(self) -> str:
        """What names this voice in caches and checkpoints, apart from VieNeu's (as documentary narration does)."""
        return "vibi:" + self.settings.identity()

    def choose(self, texts: Iterable[str], *, model_root: Path, ffmpeg: Path | str, error: Callable[[str], Exception],
               cancelled: Callable[[], bool] | None = None, factory: Callable[[str, str], Any] | None = None,
               on_switch: Callable[[str], None] | None = None) -> tuple["Speaker | None", str]:
        """The planned speaker for ``texts`` and what to tell the user, or (None, the reason) to read with VieNeu.
        ``on_switch`` hears of a key that hands over mid-job (one that ran dry or was refused)."""
        cache_root = model_root / "vibi-cache"
        try:
            planned = voice_plan.plan(self.settings, self.keys, list(texts), cache=vibi.AudioCache(cache_root),
                                      **self.options, factory=factory, on_switch=on_switch)
        except vibi.VibiError as failure:
            return None, unavailable(f"{failure.code}: {failure.message}")
        print(json.dumps({"voice_plan": planned.summary()}, ensure_ascii=True), file=sys.stderr)
        speaker = vibi.VibiSpeaker(planned.settings, "", ffmpeg, cache_root=cache_root, client=planned.client,
                                   cancelled=cancelled)
        note = f"Giọng {planned.settings.label()}: " + " ".join(planned.notes) if planned.notes else f"Giọng {planned.settings.label()}"
        return Speaker(speaker, error), note


class Speaker:
    """A planned cloud speaker with the narration ``Speaker`` shape; Vibi.pro's and ElevenLabs' errors become the tool's
    own plain messages."""

    def __init__(self, inner: vibi.VibiSpeaker, error: Callable[[str], Exception]) -> None:
        self.inner = inner
        self.error = error
        self.sample_rate = inner.sample_rate

    def speak(self, text: str) -> Sequence[float]:
        try:
            return self.inner.speak(text)
        except vibi.VibiError as failure:
            raise self.error(failure.message) from failure

    def close(self) -> None:
        self.inner.close()


def load(path: Path | None, environ: Any = None) -> tuple[CloudVoice | None, str]:
    """The job's cloud voice from ``--vibi`` (None: VieNeu as before) and, when it cannot be used, why. The keys leave the
    environment either way, before FFmpeg or any other child process starts."""
    if path is None:
        return None, ""
    keys = vibi.take_keys(environ)
    try:
        settings, options = read(path)
    except (OSError, ValueError) as failure:
        return None, unavailable(f"không đọc được cài đặt giọng: {type(failure).__name__}")
    except vibi.VibiError as failure:
        return None, unavailable(failure.message)
    return CloudVoice(settings, options, keys), ""


def sentences(texts: Iterable[str], split: Callable[[str], Iterable[str]]) -> list[str]:
    """Every sentence ``split`` makes of ``texts``, the way the tool reads them."""
    return [sentence for text in texts if text for sentence in split(text)]
