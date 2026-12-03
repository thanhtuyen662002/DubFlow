"""Build DubFlow's documentary audio library (Issue #1026): 20 music tracks and 42 sound effects, measured.

    python scripts/build_docu_audio_library.py --fetch-freesound [--root DIR] [--only music,ambient,transitions,ui] [--dry-run]
    python scripts/build_docu_audio_library.py --ingest-local D:\\my-sounds [--root DIR]
    python scripts/build_docu_audio_library.py --analyze-only [--root DIR]

``--fetch-freesound`` searches Freesound (API key in ``FREESOUND_API_KEY``) for Creative Commons 0 sounds only, in each
group's duration range, best rated and most downloaded first, never a sound tagged voice, speech, singing or vocal, and
downloads its HQ preview (no OAuth2). The preview download (#1034) goes only to ``freesound.org`` or ``cdn.freesound.org``
over HTTPS on port 443, checks every redirect the same way (at most ``MAX_REDIRECTS``), connects only to an address the
host name resolved to that is public (no loopback, private, link-local, multicast, reserved or mapped private address)
and checks that the connected peer is that address, so a DNS answer that changes in between cannot point it elsewhere.
It refuses to go through a proxy, which would hide the peer, and never sends the API key or a cookie; the search itself
never follows a redirect. ``--ingest-local`` takes your own files: a file named after a sound effect
(``rain.wav``, ``act_sub_drop.mp3``…) goes to that effect, a file in a folder named after a music folder or mood
(``01_hook_tension``, ``dark_suspense``…) goes to that folder. Every file becomes 48 kHz stereo 16-bit WAV; an ambient
bed becomes a seamless 30-60 s loop (silence trimmed, 1.5 s end-to-start crossfade). ``--analyze-only`` measures what is
already there (also files you dropped in by hand).

Each file is measured into ``music/manifest.json`` or ``sfx/manifest.json``: ``duration_sec``, ``r_vocal`` (share of
energy in 800-4000 Hz, numpy FFT), ``measurement_mode`` (integrated LUFS for music and ambience, the loudest 400 ms for
transitions, sample peak for UI clicks, which are too short for EBU R128), ``measured_level``, ``true_peak_dbtp`` and
where it came from (Freesound id, author, URL, licence).

``--root`` defaults to ``DUBFLOW_AUDIO_LIBRARY`` or this checkout's ``assets`` folder. For the installed app, use the
DubFlow data folder's ``assets`` (for example ``D:\\Tools\\DubFlow\\assets``): updates leave it in place. FFmpeg comes from
``--ffmpeg``, ``DUBFLOW_FFMPEG`` or the PATH. Only LGPL filters are used.
"""
from __future__ import annotations

import argparse
import http.client
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Iterable
import urllib.error
import urllib.parse
import urllib.request
import wave

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.dubflow.docu import audiolib  # noqa: E402

API = "https://freesound.org/apiv2/search/text/"
KEY_ENV = "FREESOUND_API_KEY"
CC0 = 'license:"Creative Commons 0"'
FIELDS = "id,name,username,license,duration,num_downloads,avg_rating,tags,previews,url"
BANNED_TAGS = ("voice", "speech", "singing", "vocal", "vocals", "singer", "spoken", "talking")
PREVIEW_HOSTS = ("freesound.org", "cdn.freesound.org")
PREVIEW_PORT = 443
MAX_REDIRECTS = 5
REDIRECTS = (301, 302, 303, 307, 308)
PREVIEW_TIMEOUT = 60.0
# All a preview request carries: no Authorization, no Cookie.
PREVIEW_HEADERS = {"User-Agent": "DubFlow audio library builder", "Accept": "audio/*", "Accept-Encoding": "identity"}
MAX_DOWNLOAD = 60 * 1024 * 1024
LOOP_MIN, LOOP_MAX, LOOP_FADE = 30.0, 60.0, 1.5
# Freesound allows 60 requests a minute; a search every 1.1 s stays under it.
SEARCH_PAUSE = 1.1
# The pick is the best rated and most downloaded among the searches' most relevant results, not the whole list.
RELEVANT = 10
AUDIO_SUFFIXES = (".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac", ".opus", ".aif", ".aiff")
GROUPS = ("music", "ambient", "transitions", "ui")


class LibraryError(Exception):
    pass


# -- Freesound -------------------------------------------------------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The search request carries the API key, so it never follows a redirect: the key never leaves the search API."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


# No cookie jar, no redirects: a redirected search fails as an HTTP error.
SEARCH_OPENER = urllib.request.build_opener(_NoRedirect)


def search_open(request: urllib.request.Request, timeout: float = 60) -> Any:
    return SEARCH_OPENER.open(request, timeout=timeout)


def search(query: str, duration: tuple[float, float], key: str, *, opener: Callable[..., Any] = search_open,
           page_size: int = 30) -> list[dict[str, Any]]:
    """One Freesound text search, CC0 only, within ``duration`` seconds, most relevant first. The key goes in a header,
    never the URL, and the search follows no redirect."""
    params = {"query": query, "filter": f"{CC0} duration:[{duration[0]:g} TO {duration[1]:g}]", "fields": FIELDS,
              "sort": "score", "page_size": str(page_size)}
    request = urllib.request.Request(API + "?" + urllib.parse.urlencode(params),
                                     headers={"Authorization": f"Token {key}", "Accept": "application/json",
                                              "User-Agent": "DubFlow audio library builder"})
    try:
        with opener(request, timeout=60) as response:
            value = json.loads(response.read(8 * 1024 * 1024).decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise LibraryError(f"Freesound refused the search ({error.code}); check {KEY_ENV}") from error
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise LibraryError(f"Freesound search failed: {type(error).__name__}") from error
    results = value.get("results") if isinstance(value, dict) else None
    return [item for item in results or [] if isinstance(item, dict)]


def is_cc0(item: dict[str, Any]) -> bool:
    licence = str(item.get("license") or "").casefold()
    return "publicdomain/zero" in licence or licence in ("creative commons 0", "cc0")


def preview_url(item: dict[str, Any]) -> str | None:
    previews = item.get("previews") if isinstance(item.get("previews"), dict) else {}
    for name in ("preview-hq-mp3", "preview-hq-ogg"):
        url = previews.get(name)
        try:
            preview_target(url)
        except LibraryError:
            continue
        return url
    return None


def rank(results: Iterable[dict[str, Any]], used: set[int] = frozenset(), avoid: Iterable[str] = ()) -> list[dict[str, Any]]:
    """The most relevant CC0 results with a preview and no voice (nor an ``avoid`` word), not used yet; among them, rated 4
    or better first, then by downloads."""
    banned = (*BANNED_TAGS, *avoid)
    kept = []
    for item in results:
        words = " ".join([str(item.get("name") or ""), *(str(tag) for tag in item.get("tags") or [])]).casefold()
        if (not is_cc0(item) or preview_url(item) is None or item.get("id") in used
                or any(re.search(rf"\b{word}\b", words) for word in banned)):
            continue
        kept.append(item)
    rating = lambda item: float(item.get("avg_rating") or 0.0)  # noqa: E731
    return sorted(kept[:RELEVANT], key=lambda item: (rating(item) >= 4.0, int(item.get("num_downloads") or 0), rating(item)), reverse=True)


# -- the preview download (#1034) ------------------------------------------------------------------------------------------------

def preview_target(url: Any) -> tuple[str, str]:
    """(host, request target) of a Freesound preview URL: HTTPS, exactly one of ``PREVIEW_HOSTS`` (no IP address, no
    other spelling), port 443, no user info. Anything else raises ``LibraryError``."""
    if not isinstance(url, str) or not url or len(url) > 2048 or re.search(r"[\x00-\x20\x7f\\]", url):
        raise LibraryError("refusing a malformed preview URL")
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError as error:
        raise LibraryError("refusing a malformed preview URL") from error
    if parts.scheme != "https":
        raise LibraryError("refusing a preview that is not HTTPS")
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise LibraryError("refusing a preview URL with user info")
    if port not in (None, PREVIEW_PORT):
        raise LibraryError("refusing a preview on a port other than 443")
    host = parts.hostname or ""
    if _ip_literal(host) or host not in PREVIEW_HOSTS or parts.netloc.casefold() not in (host, f"{host}:{PREVIEW_PORT}"):
        raise LibraryError("refusing a download that is not a Freesound preview")
    if not parts.path.startswith("/"):
        raise LibraryError("refusing a malformed preview URL")
    return host, parts.path + (f"?{parts.query}" if parts.query else "")


def _ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def public_address(text: Any) -> bool:
    """Whether ``text`` is a public unicast address: not loopback, private, shared, link-local, multicast, unspecified or
    reserved, and not an IPv6 address that carries such an IPv4 address (mapped, NAT64, 6to4, Teredo)."""
    try:
        address = ipaddress.ip_address(str(text))
    except ValueError:
        return False
    inside: list[Any] = [address]
    if address.version == 6:
        if address.ipv4_mapped is not None:
            inside.append(address.ipv4_mapped)
        if address.sixtofour is not None:
            inside.append(address.sixtofour)
        if address.teredo is not None:
            inside.extend(address.teredo)
        if address in _NAT64:
            inside.append(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
    return all(item.is_global and not (item.is_private or item.is_loopback or item.is_link_local or item.is_multicast
                                        or item.is_unspecified or item.is_reserved) for item in inside)


def _same_address(one: Any, other: Any) -> bool:
    try:
        return ipaddress.ip_address(str(one).split("%", 1)[0]) == ipaddress.ip_address(str(other).split("%", 1)[0])
    except ValueError:
        return False


def resolve(host: str, port: int = PREVIEW_PORT) -> list[str]:
    """Every IPv4 and IPv6 address ``host`` resolves to, in the resolver's order."""
    found: list[str] = []
    for family, _kind, _proto, _name, address in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP):
        if family in (socket.AF_INET, socket.AF_INET6) and address[0] not in found:
            found.append(address[0])
    return found


class PinnedHTTPS(http.client.HTTPSConnection):
    """HTTPS to ``host`` (its name for SNI, the certificate check and the Host header) over a TCP connection to exactly
    ``address``: nothing resolves the name again, and the connected peer must be that address."""

    def __init__(self, address: str, host: str, timeout: float = PREVIEW_TIMEOUT, context: Any = None) -> None:
        self.tls = context or ssl.create_default_context()
        super().__init__(host, PREVIEW_PORT, timeout=timeout, context=self.tls)
        self.address = address
        self.peer: str | None = None

    def connect(self) -> None:
        raw = socket.create_connection((self.address, PREVIEW_PORT), self.timeout)
        try:
            peer = raw.getpeername()[0]
            if not _same_address(peer, self.address) or not public_address(peer):
                raise LibraryError("refusing a preview connection to an unexpected peer")
            self.sock = self.tls.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise
        self.peer = peer


def connect(address: str, host: str, timeout: float) -> Any:
    """An open HTTPS connection to ``host`` at exactly ``address``; its ``peer`` is the address it reached."""
    connection = PinnedHTTPS(address, host, timeout)
    connection.connect()
    return connection


def _direct(host: str, proxies: Callable[[], dict[str, str]], bypass: Callable[[str], Any]) -> None:
    """Fail closed behind a proxy: through one, the connected peer is the proxy and the preview host's address cannot be
    checked."""
    configured = {str(name).casefold(): value for name, value in (proxies() or {}).items()}
    if (configured.get("https") or configured.get("all")) and not bypass(host):
        raise LibraryError("an HTTPS proxy is set (HTTPS_PROXY or the system settings); a Freesound preview needs a direct "
                           "connection so its address can be checked: add freesound.org to NO_PROXY or unset the proxy")


def _addresses(host: str, resolver: Callable[[str, int], Iterable[str]]) -> list[str]:
    """The host's addresses, resolved once; every one of them must be public."""
    try:
        answers = [str(item) for item in resolver(host, PREVIEW_PORT)]
    except (OSError, UnicodeError) as error:
        raise LibraryError(f"could not resolve {host}") from error
    if not answers:
        raise LibraryError(f"could not resolve {host}")
    if not all(public_address(answer) for answer in answers):
        raise LibraryError(f"refusing {host}: it resolves to an address that is not public")
    return answers


def _open(addresses: list[str], host: str, connector: Callable[[str, str, float], Any], timeout: float) -> Any:
    failure: Exception | None = None
    for address in addresses:
        try:
            connection = connector(address, host, timeout)
        except OSError as error:   # refused, unreachable, TLS: try the next checked address
            failure = error
            continue
        peer = getattr(connection, "peer", None)
        if peer is None or not _same_address(peer, address) or not public_address(peer):
            connection.close()
            raise LibraryError("refusing a preview connection to an unexpected peer")
        return connection
    raise LibraryError(f"could not connect to {host}: {type(failure).__name__ if failure else 'no address'}")


def download(url: str, *, resolver: Callable[[str, int], Iterable[str]] = resolve, connector: Callable[[str, str, float], Any] = connect,
             proxies: Callable[[], dict[str, str]] = urllib.request.getproxies, bypass: Callable[[str], Any] = urllib.request.proxy_bypass,
             timeout: float = PREVIEW_TIMEOUT) -> bytes:
    """A Freesound preview's bytes (1 KiB to ``MAX_DOWNLOAD``). Every hop is checked before anything connects to it:
    the URL (``preview_target``), no proxy, every address its host resolves to (resolved once and public), then a
    connection to exactly one of those addresses; redirects at most ``MAX_REDIRECTS``, never back to a URL already
    asked. The request carries ``PREVIEW_HEADERS`` only."""
    seen: set[str] = set()
    current = url
    for _hop in range(MAX_REDIRECTS + 1):
        host, target = preview_target(current)
        if current in seen:
            raise LibraryError("refusing a preview redirect loop")
        seen.add(current)
        _direct(host, proxies, bypass)
        connection = _open(_addresses(host, resolver), host, connector, timeout)
        try:
            connection.request("GET", target, headers=dict(PREVIEW_HEADERS))
            response = connection.getresponse()
            status = int(response.status)
            if status in REDIRECTS:
                location = response.getheader("Location")
                if not location:
                    raise LibraryError("refusing a preview redirect without a target")
                current = urllib.parse.urljoin(current, location.strip())
                continue
            if status != 200:
                raise LibraryError(f"Freesound answered {status} for the preview")
            length = response.getheader("Content-Length")
            if length is not None and (not length.strip().isdigit() or int(length) > MAX_DOWNLOAD):
                raise LibraryError("the preview is empty or too large")
            data = response.read(MAX_DOWNLOAD + 1)
        except (OSError, http.client.HTTPException) as error:
            raise LibraryError(f"the preview download failed: {type(error).__name__}") from error
        finally:
            connection.close()
        if len(data) > MAX_DOWNLOAD or len(data) < 1024:
            raise LibraryError("the preview is empty or too large")
        return data
    raise LibraryError(f"refusing more than {MAX_REDIRECTS} preview redirects")


def source_of(item: dict[str, Any]) -> dict[str, Any]:
    return {"provider": "freesound", "id": item.get("id"), "name": str(item.get("name") or "")[:200],
            "author": str(item.get("username") or "")[:120], "url": str(item.get("url") or "")[:300],
            "license": "Creative Commons 0", "license_url": "https://creativecommons.org/publicdomain/zero/1.0/"}


# -- audio -------------------------------------------------------------------------------------------------------------------

def ffmpeg_path(chosen: str | None) -> str:
    found = chosen or os.environ.get("DUBFLOW_FFMPEG") or shutil.which("ffmpeg")
    if not found:
        raise LibraryError("FFmpeg not found: pass --ffmpeg or set DUBFLOW_FFMPEG (DubFlow's runtime\\media\\ffmpeg.exe works)")
    return str(found)


def convert(ffmpeg: str, source: Path, target: Path, kind: str, longest: float | None = None) -> None:
    """48 kHz stereo 16-bit WAV; music and ambience lose their leading and trailing silence, hits and clicks their lead-in.
    ``longest`` cuts a longer hit or click to that length with a short fade-out."""
    trim = "silenceremove=start_periods=1:start_threshold=-55dB:start_silence=0.05"
    if kind in ("music", "ambient"):
        trim += f",areverse,{trim},areverse"
    if longest:
        fade = min(0.25, longest / 5)
        trim += f",atrim=0:{longest:g},afade=t=out:st={longest - fade:g}:d={fade:g}"
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.stem + ".partial.wav")
    argv = [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", str(source), "-af", trim,
            "-ar", str(audiolib.RATE), "-ac", "2", "-c:a", "pcm_s16le", str(partial)]
    result = subprocess.run(argv, capture_output=True, timeout=900, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0 or not partial.is_file():
        partial.unlink(missing_ok=True)
        raise LibraryError(f"FFmpeg could not convert {source.name}: {result.stderr.decode('utf-8', 'replace')[-200:]}")
    partial.replace(target)


def read_wav(path: Path) -> tuple[Any, int]:
    import numpy

    with wave.open(str(path), "rb") as handle:
        rate, channels, width = handle.getframerate(), handle.getnchannels(), handle.getsampwidth()
        raw = handle.readframes(handle.getnframes())
    if width != 2:
        raise LibraryError(f"{path.name}: expected 16-bit PCM")
    data = numpy.frombuffer(raw, dtype="<i2").astype(numpy.float32) / 32768.0
    return data.reshape(-1, channels), rate


def write_wav(path: Path, data: Any, rate: int) -> None:
    import numpy

    pcm = (numpy.clip(data, -1.0, 32767 / 32768) * 32768.0).astype("<i2")
    partial = path.with_name(path.stem + ".partial.wav")
    with wave.open(str(partial), "wb") as handle:
        handle.setnchannels(pcm.shape[1])
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm.tobytes())
    partial.replace(path)


def loop_crossfade(data: Any, rate: int, fade: float = LOOP_FADE, shortest: float = LOOP_MIN, longest: float = LOOP_MAX) -> Any:
    """A seamless loop 30-60 s long: a long bed is cut down, a short one repeated (crossfaded), then the last ``fade``
    seconds are folded over the first with an equal-power crossfade, so the end flows into the start."""
    import numpy

    frames = int(round(fade * rate))
    data = numpy.asarray(data, dtype=numpy.float32)
    if data.shape[0] <= 2 * frames:
        raise LibraryError("too short to loop")
    ramp = numpy.linspace(0.0, math.pi / 2, frames, dtype=numpy.float32)[:, None]
    fade_in, fade_out = numpy.sin(ramp), numpy.cos(ramp)
    while data.shape[0] < int((shortest + fade) * rate):
        joined = data[-frames:] * fade_out + data[:frames] * fade_in
        data = numpy.concatenate([data[:-frames], joined, data[frames:]])
    data = data[: int((longest + fade) * rate)]
    looped = data[:-frames].copy()
    looped[:frames] = data[:frames] * fade_in + data[-frames:] * fade_out
    return looped


def analyze(ffmpeg: str, path: Path, kind: str, *, measure: Callable[[str, Path], dict[str, float] | None] = audiolib.measure,
            decode: Callable[..., list[float] | None] = audiolib.decode_mono) -> dict[str, Any]:
    """Duration, R_vocal and the level in this kind's measurement mode."""
    mode = audiolib.MODES[kind]
    measured = measure(ffmpeg, path)
    if not measured:
        raise LibraryError(f"FFmpeg could not measure {path.name}")
    samples = decode(ffmpeg, path, 16_000, None) or []
    duration = _wav_seconds(path) or round(len(samples) / 16_000, 3)
    level = {"integrated_lufs": measured["integrated_lufs"], "max_momentary_lufs": measured["max_momentary_lufs"],
             "sample_peak_dbfs": measured["sample_peak_dbfs"]}[mode]
    return {"duration_sec": round(float(duration), 3), "r_vocal": audiolib.vocal_ratio_chunked(samples, 16_000) if samples else 0.0,
            "measurement_mode": mode, "measured_level": round(float(level), 2), "true_peak_dbtp": round(float(measured["true_peak_dbtp"]), 2)}


def _wav_seconds(path: Path) -> float | None:
    try:
        with wave.open(str(path), "rb") as handle:
            return handle.getnframes() / float(handle.getframerate())
    except (OSError, wave.Error, EOFError):
        return None


# -- the library ---------------------------------------------------------------------------------------------------------------

def default_root() -> Path:
    chosen = os.environ.get(audiolib.LIBRARY_ENV)
    return Path(chosen) if chosen else ROOT / "assets"


def slots(only: Iterable[str] = GROUPS) -> list[dict[str, Any]]:
    """Every file the library should hold: kind, its path under the root, its Freesound queries and duration range."""
    wanted = set(only)
    found = []
    if "music" in wanted:
        for folder, info in audiolib.MUSIC.items():
            fallbacks = list(info.get("fallbacks", []))
            for number in range(info["count"]):
                turn = number % len(fallbacks) if fallbacks else 0
                found.append({"kind": "music", "name": folder, "relative": f"music/{folder}/{folder}_{number + 1:02d}.wav",
                              "queries": info["queries"] + fallbacks[turn:] + fallbacks[:turn], "duration": info["duration"]})
    for group, names in audiolib.GROUPS.items():
        if group in wanted:
            for name, queries in names.items():
                found.append({"kind": group, "name": name, "relative": f"sfx/{group}/{name}.wav", "queries": list(queries),
                              "duration": audiolib.GROUP_DURATIONS[group]})
    return found


def manifest_path(root: Path, kind: str) -> Path:
    return root / ("music" if kind == "music" else "sfx") / audiolib.MANIFEST


def save_entry(root: Path, kind: str, relative: str, entry: dict[str, Any]) -> None:
    """Add or replace one file's entry; the rest of the manifest stays."""
    path = manifest_path(root, kind)
    inside = relative.split("/", 1)[1]
    files = dict(audiolib.load_manifest(path))
    files[inside] = {"file": inside, **entry}
    path.parent.mkdir(parents=True, exist_ok=True)
    value = {"schema_version": 1, "generated_by": "scripts/build_docu_audio_library.py",
             "files": [files[key] for key in sorted(files)]}
    partial = path.with_name(path.name + ".partial")
    partial.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    partial.replace(path)


def finish(ffmpeg: str, source: Path, root: Path, slot: dict[str, Any], origin: dict[str, Any], *,
           convert_file: Callable[..., None] = convert, analyzer: Callable[..., dict[str, Any]] = analyze) -> dict[str, Any]:
    """Convert ``source`` into its slot (a seamless loop for ambience), measure it and record it."""
    target = root / slot["relative"]
    if slot.get("trim"):
        convert_file(ffmpeg, source, target, slot["kind"], slot["trim"])
    else:
        convert_file(ffmpeg, source, target, slot["kind"])
    if slot["kind"] == "ambient":
        data, rate = read_wav(target)
        write_wav(target, loop_crossfade(data, rate), rate)
    entry = {"kind": slot["kind"], "name": audiolib.canonical(slot["name"]), **analyzer(ffmpeg, target, slot["kind"]), "source": origin}
    save_entry(root, slot["kind"], slot["relative"], entry)
    return entry


def pick(slot: dict[str, Any], key: str, used: set[int], *, opener: Callable[..., Any], pause: float,
         sleep: Callable[[float], None] = time.sleep) -> tuple[dict[str, Any] | None, bool]:
    """The best result for a slot: each query in its duration range, then each again in the wider range. Returns the
    result and whether it came from the wider range (a hit or click then gets cut to its group's length)."""
    avoid = audiolib.AVOID.get(slot["name"], ())
    for wide, duration in ((False, slot["duration"]), (True, audiolib.WIDE_DURATIONS[slot["kind"]])):
        for query in slot["queries"]:
            sleep(pause)
            ranked = rank(search(query, duration, key, opener=opener), used, avoid)
            if ranked:
                return ranked[0], wide
    return None, False


def fetch(root: Path, key: str, ffmpeg: str, *, only: Iterable[str] = GROUPS, dry_run: bool = False, force: bool = False,
          limit: int | None = None, opener: Callable[..., Any] = search_open, downloader: Callable[[str], bytes] = download,
          log: Callable[[str], None] = print,
          convert_file: Callable[..., None] = convert, analyzer: Callable[..., dict[str, Any]] = analyze,
          pause: float = SEARCH_PAUSE, sleep: Callable[[float], None] = time.sleep) -> dict[str, int]:
    """Fill every empty slot from Freesound (CC0). Returns counts: done, skipped (already there), missing (nothing fit).
    ``opener`` runs the searches (with the API key), ``downloader`` the previews (without it)."""
    if not key:
        raise LibraryError(f"set {KEY_ENV} to your Freesound API key (https://freesound.org/apiv2/apply)")
    counts = {"done": 0, "skipped": 0, "missing": 0}
    used: set[int] = {entry["source"]["id"] for kind in ("music", "ambient") for entry in audiolib.load_manifest(manifest_path(root, kind)).values()
                      if isinstance(entry.get("source"), dict) and isinstance(entry["source"].get("id"), int)}
    for slot in slots(only):
        if limit is not None and counts["done"] >= limit:
            break
        if (root / slot["relative"]).is_file() and not force:
            counts["skipped"] += 1
            continue
        choice, wide = pick(slot, key, used, opener=opener, pause=pause, sleep=sleep)
        if choice is None:
            log(f"  no CC0 sound fits {slot['relative']} ({', '.join(slot['queries'])})")
            counts["missing"] += 1
            continue
        used.add(choice.get("id"))
        trim = audiolib.TRIM_SECONDS.get(slot["kind"]) if wide else None
        if trim and float(choice.get("duration") or 0) <= trim:
            trim = None
        log(f"  {slot['relative']} <- Freesound #{choice.get('id')} \"{choice.get('name')}\" by {choice.get('username')}"
            + (f" (cut to {trim:g} s)" if trim else ""))
        if dry_run:
            counts["done"] += 1
            continue
        with tempfile.TemporaryDirectory() as temp:
            url = preview_url(choice) or ""
            preview = Path(temp) / ("preview" + Path(urllib.parse.urlsplit(url).path).suffix)
            preview.write_bytes(downloader(url))
            finish(ffmpeg, preview, root, {**slot, "trim": trim}, source_of(choice), convert_file=convert_file, analyzer=analyzer)
        counts["done"] += 1
    return counts


def slot_for(path: Path) -> dict[str, Any] | None:
    """Where one of the user's files belongs: a sound effect by its name, music by its folder's name."""
    stem = re.sub(r"[\s\-]+", "_", path.stem.strip().casefold())
    name = audiolib.canonical(stem)
    group = audiolib.group_of(name)
    if group:
        return {"kind": group, "name": name, "relative": f"sfx/{group}/{name}.wav"}
    folder = path.parent.name.strip().casefold()
    folder = audiolib.MOOD_FOLDERS.get(folder, folder)
    if folder in audiolib.MUSIC:
        safe = re.sub(r"[^a-z0-9_]+", "_", stem).strip("_")[:60] or "track"
        return {"kind": "music", "name": folder, "relative": f"music/{folder}/{safe}.wav"}
    return None


def ingest(root: Path, source: Path, ffmpeg: str, *, log: Callable[[str], None] = print, convert_file: Callable[..., None] = convert,
           analyzer: Callable[..., dict[str, Any]] = analyze) -> dict[str, int]:
    if not source.is_dir():
        raise LibraryError(f"{source} is not a folder")
    counts = {"done": 0, "skipped": 0}
    for path in sorted(item for item in source.rglob("*") if item.is_file() and item.suffix.casefold() in AUDIO_SUFFIXES):
        slot = slot_for(path)
        if slot is None:
            log(f"  skipped {path.name}: not a known sound effect name, nor in a music folder (01_hook_tension… or a mood)")
            counts["skipped"] += 1
            continue
        finish(ffmpeg, path, root, slot, {"provider": "local", "original": path.name}, convert_file=convert_file, analyzer=analyzer)
        log(f"  {slot['relative']} <- {path.name}")
        counts["done"] += 1
    return counts


def analyze_all(root: Path, ffmpeg: str, *, log: Callable[[str], None] = print, analyzer: Callable[..., dict[str, Any]] = analyze) -> int:
    """Measure every file already in the library (keeping where each came from)."""
    count = 0
    places = [("music", root / "music" / folder) for folder in audiolib.MUSIC] + [(group, root / "sfx" / group) for group in audiolib.GROUPS]
    for kind, folder in places:
        if not folder.is_dir():
            continue
        previous = audiolib.load_manifest(manifest_path(root, kind))
        for path in sorted(item for item in folder.iterdir() if item.is_file() and item.suffix.casefold() in audiolib.SUFFIXES
                           and not item.stem.endswith(".partial")):
            relative = path.relative_to(root).as_posix()
            inside = relative.split("/", 1)[1]
            old = previous.get(inside, {})
            entry = {"kind": kind, "name": folder.name if kind == "music" else audiolib.canonical(path.stem),
                     **analyzer(ffmpeg, path, kind), "source": old.get("source") or {"provider": "local", "original": path.name}}
            save_entry(root, kind, relative, entry)
            log(f"  measured {relative}: {entry['measurement_mode']} {entry['measured_level']}, R_vocal {entry['r_vocal']}")
            count += 1
    return count


def summary(root: Path) -> dict[str, tuple[int, int]]:
    """Per group: files present and files wanted."""
    found: dict[str, list[int]] = {group: [0, 0] for group in GROUPS}
    for slot in slots():
        found[slot["kind"]][1] += 1
    for folder in audiolib.MUSIC:
        place = root / "music" / folder
        found["music"][0] += len([item for item in place.iterdir() if item.suffix.casefold() in audiolib.SUFFIXES]) if place.is_dir() else 0
    for group, names in audiolib.GROUPS.items():
        found[group][0] += sum(1 for name in names if (root / "sfx" / group / f"{name}.wav").is_file())
    return {group: (have, want) for group, (have, want) in found.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="build_docu_audio_library", description=__doc__.split("\n\n")[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fetch-freesound", action="store_true", help="download CC0 sounds from Freesound (FREESOUND_API_KEY)")
    mode.add_argument("--ingest-local", type=Path, metavar="DIR", help="take your own files from DIR")
    mode.add_argument("--analyze-only", action="store_true", help="measure the files already in the library")
    parser.add_argument("--root", type=Path, default=None, help="the library folder (default: DUBFLOW_AUDIO_LIBRARY or ./assets)")
    parser.add_argument("--ffmpeg", default=None, help="FFmpeg to use (default: DUBFLOW_FFMPEG or the PATH)")
    parser.add_argument("--only", default=",".join(GROUPS), help="groups to fetch: music,ambient,transitions,ui")
    parser.add_argument("--limit", type=int, default=None, help="fetch at most this many files")
    parser.add_argument("--force", action="store_true", help="fetch again even where a file is already there")
    parser.add_argument("--dry-run", action="store_true", help="show what would be fetched, download nothing")
    args = parser.parse_args(argv)
    root = (args.root or default_root()).resolve()
    only = [item.strip() for item in args.only.split(",") if item.strip() in GROUPS]
    try:
        ffmpeg = "" if args.fetch_freesound and args.dry_run else ffmpeg_path(args.ffmpeg)
        print(f"Library: {root}")
        if args.fetch_freesound:
            counts = fetch(root, os.environ.get(KEY_ENV, ""), ffmpeg, only=only, dry_run=args.dry_run, force=args.force, limit=args.limit)
            print(f"Fetched {counts['done']}, already there {counts['skipped']}, nothing suitable {counts['missing']}")
        elif args.ingest_local:
            counts = ingest(root, args.ingest_local.resolve(), ffmpeg)
            print(f"Ingested {counts['done']}, skipped {counts['skipped']}")
        else:
            print(f"Measured {analyze_all(root, ffmpeg)} files")
    except LibraryError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    for group, (have, want) in summary(root).items():
        print(f"  {group:<12} {have}/{want}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
