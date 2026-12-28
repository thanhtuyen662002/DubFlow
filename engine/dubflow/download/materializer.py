"""Safe, resumable media materialization behind the source adapter boundary.

The downloader deliberately has no provider logic.  Adapters resolve a source
into a bounded :class:`MediaCandidate`; this module turns a progressive HTTP
(or local) candidate into an atomically published file while retaining a
private ``.part`` file after interruption.  The default transport uses only
Python's standard library so the installed runtime owns the network boundary.

Media CDNs commonly cap a single connection's throughput, so a large object
with a strong validator is fetched as bounded byte-range segments written at
their offsets into a pre-sized ``.part``.  Servers without ranges, small
objects and objects without a strong ETag keep the single-connection path.

Some CDNs refuse a whole-object GET and an open range but serve a bounded one
(Bilibili's overseas Akamai mirror answers 403 to ``bytes=0-`` and to any span
of 64 MiB or more, #1166).  A refused opening request is retried once as a
bounded ``bytes=0-0`` probe; when that is a checked 206 the object is fetched
by bounded ranges only.  No range request spans more than 16 MiB.  That mirror
also reports different ETags for the same bytes depending on the node that
serves a range, so bounded ranges are checked against the probed size (each
``Content-Range`` start, end and total) instead of an ETag or ``If-Range``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import tempfile
import threading
import time
from typing import Any, BinaryIO, Callable, Mapping, Protocol
from urllib.parse import urljoin, urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import HTTPHandler, HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from .source_adapter import MediaCandidate, SourceError, SourceErrorCode
from .site_rules import wants_ranges


MAX_DOWNLOAD_BYTES = 32 * 1024 * 1024 * 1024  # 32 GiB safety ceiling per item.
MAX_REDIRECTS = 5
MAX_CHUNK_BYTES = 1024 * 1024
_CHECKPOINT_BYTES = 16 * 1024 * 1024
_CHECKPOINT_SECONDS = 5.0
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_CONTENT_RANGE = re.compile(r"^bytes (\d+)-(\d+)/(\d+|\*)$", re.IGNORECASE)
DEFAULT_SEGMENTS = 8
MAX_SEGMENTS = 16
MIN_SEGMENT_BYTES = 2 * 1024 * 1024
SEGMENT_THRESHOLD_BYTES = 8 * 1024 * 1024
# Largest span one range request asks for. Bilibili's Akamai mirror refuses a
# span of 64 MiB or more (#1166); 16 MiB keeps a wide margin and few requests.
MAX_RANGE_REQUEST_BYTES = 16 * 1024 * 1024
_SEGMENT_STALLS = 3  # Consecutive failed attempts that delivered no byte.
_SEGMENT_FAILURES = 8  # Failed attempts per segment within one round.
_SEGMENT_BACKOFF_SECONDS = 0.25
_SEGMENT_JOIN_SECONDS = 10.0
_RECEIPT_MAX_BYTES = 16 * 1024


class DownloadErrorCode(str, Enum):
    INVALID_SOURCE = "INVALID_SOURCE"
    INVALID_DESTINATION = "INVALID_DESTINATION"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    RATE_LIMITED = "RATE_LIMITED"
    NETWORK = "NETWORK"
    SOURCE_CHANGED = "SOURCE_CHANGED"
    UNSUPPORTED = "UNSUPPORTED"
    SIZE_LIMIT = "SIZE_LIMIT"
    CHECKSUM_MISMATCH = "CHECKSUM_MISMATCH"
    RESUME_INVALID = "RESUME_INVALID"
    CANCELLED = "CANCELLED"
    # #884 interim: a user-configured proxy would carry the request; the peer it reaches cannot be bound.
    PROXY_UNSUPPORTED = "PROXY_UNSUPPORTED"


class DownloadError(ValueError):
    """Bounded, serializable media materialization failure."""

    def __init__(
        self,
        code: DownloadErrorCode,
        condition: str,
        *,
        retryable: bool = False,
        action: str | None = None,
    ) -> None:
        self.code = DownloadErrorCode(code)
        self.condition = str(condition)[:4096]
        self.retryable = bool(retryable)
        self.action = None if action is None else str(action)[:4096]
        super().__init__(f"{self.code.value}: {self.condition}")

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "code": self.code.value,
            "condition": self.condition,
            "retryable": self.retryable,
            "action": self.action,
        }


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: Mapping[str, str]
    body: BinaryIO
    url: str

    def close(self) -> None:
        close = getattr(self.body, "close", None)
        if callable(close):
            close()


class HttpTransport(Protocol):
    def open(self, url: str, *, headers: Mapping[str, str] | None = None) -> HttpResponse:
        ...


Resolver = Callable[[str, int], "list[str]"]


def _system_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


_NAT64_WELL_KNOWN = ipaddress.IPv6Network("64:ff9b::/96")
_FAKE_IP = ipaddress.IPv4Network("198.18.0.0/15")


def is_public_address(value: str) -> bool:
    """True only for a globally routable unicast address.

    IPv4-mapped, 6to4, Teredo and NAT64 (64:ff9b::/96) IPv6 forms are judged
    by the IPv4 address they carry, so ``::ffff:127.0.0.1`` cannot pass as an
    IPv6 address.
    """
    try:
        address = ipaddress.ip_address(str(value).split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address):
        if address in _NAT64_WELL_KNOWN:  # RFC 6052: 64:ff9b::a00:1 is 10.0.0.1 behind a NAT64 gateway
            address = ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
        else:
            embedded = address.ipv4_mapped or address.sixtofour or (address.teredo[1] if address.teredo else None)
            if embedded is not None:
                address = embedded
    return bool(address.is_global and not address.is_multicast and not address.is_reserved
                and not address.is_unspecified and not address.is_loopback and not address.is_link_local)


# No exception for proxy "fake-IP" ranges (198.18.0.0/15, #884): a fake-IP DNS hides the real target, which the proxy
# may then reach directly, private or not. Users of fake-IP TUN mode must exclude DubFlow or use a real-IP DNS mode.


class EgressPolicy:
    """Public-Internet-only network boundary for user-entered media URLs (#490).

    A host is accepted only when every A/AAAA answer is public. A direct
    connection is then made to one of those validated addresses (never a
    second lookup), so DNS rebinding between check and connect cannot reach a
    private peer; Host, TLS SNI and certificate checks still use the name.
    ``allow_loopback`` exists for loopback test servers only.
    """

    def __init__(self, *, resolver: Resolver | None = None, allow_loopback: bool = False) -> None:
        self._resolver = resolver or _system_resolver
        self.allow_loopback = bool(allow_loopback)

    def _allowed(self, address: str) -> bool:
        if is_public_address(address):
            return True
        if not self.allow_loopback:
            return False
        try:
            return ipaddress.ip_address(str(address).split("%", 1)[0]).is_loopback
        except ValueError:
            return False

    def resolve(self, host: str, port: int) -> tuple[str, ...]:
        if not isinstance(host, str) or not host:
            raise _egress_denied("source URL host is missing")
        host = host.strip("[]")
        try:
            answers = tuple(dict.fromkeys(str(value).split("%", 1)[0] for value in self._resolver(host, port)))
        except (OSError, UnicodeError, ValueError) as error:
            raise DownloadError(DownloadErrorCode.NETWORK, "source host could not be resolved", retryable=True, action="retry") from error
        if not answers:
            raise DownloadError(DownloadErrorCode.NETWORK, "source host could not be resolved", retryable=True, action="retry")
        if not all(self._allowed(answer) for answer in answers):
            if any(_in_fake_ip(answer) for answer in answers):
                # Clash/Surge TUN "fake-IP" DNS: the real target is hidden, so it cannot be checked (#884). System-proxy
                # mode is not offered as a way out: proxied source access is refused too until a validating proxy exists.
                raise _egress_denied("source host resolved to a proxy fake-IP address (198.18.0.0/15); the real target "
                                     "cannot be checked. Switch the proxy to real-IP DNS (redir-host), or exclude "
                                     "DubFlow from TUN mode")
            raise _egress_denied("source URL points to a private or non-public network address")
        return answers

    def check_url(self, url: str) -> str:
        url = validate_http_url(url)
        _scheme, host, port = _origin(url)
        self.resolve(host or "", port)
        return url

    def connect(self, address: tuple[str, int], timeout: object = socket._GLOBAL_DEFAULT_TIMEOUT,  # type: ignore[attr-defined]
                source_address: tuple[str, int] | None = None) -> socket.socket:
        host, port = address
        validated = self.resolve(host, int(port))
        last: OSError | None = None
        for candidate in validated:
            try:
                sock = socket.create_connection((candidate, int(port)), timeout, source_address)  # type: ignore[arg-type]
            except OSError as error:
                last = error
                continue
            try:
                peer = str(sock.getpeername()[0]).split("%", 1)[0]
                if ipaddress.ip_address(peer) not in {ipaddress.ip_address(value) for value in validated}:
                    raise _egress_denied("connected peer is not a validated public address")
            except BaseException:
                sock.close()
                raise
            return sock
        raise last or OSError("no validated address accepted the connection")


PUBLIC_EGRESS = EgressPolicy()


def _in_fake_ip(value: str) -> bool:
    try:
        return ipaddress.ip_address(str(value).split("%", 1)[0]) in _FAKE_IP
    except (ValueError, TypeError):
        return False


def _egress_denied(condition: str) -> DownloadError:
    return DownloadError(DownloadErrorCode.INVALID_SOURCE, condition)


class _BoundHTTPConnection(HTTPConnection):
    def __init__(self, *args, egress: EgressPolicy, **kwargs):  # type: ignore[no-untyped-def]
        super().__init__(*args, **kwargs)
        self._create_connection = egress.connect  # type: ignore[assignment]


class _BoundHTTPSConnection(HTTPSConnection):
    def __init__(self, *args, egress: EgressPolicy, **kwargs):  # type: ignore[no-untyped-def]
        super().__init__(*args, **kwargs)
        self._create_connection = egress.connect  # type: ignore[assignment]


def _proxied(request: Request) -> bool:
    return bool(getattr(request, "_tunnel_host", None)) or request.has_proxy()


def _proxy_refused() -> DownloadError:
    # #884 interim: behind a user-configured proxy the proxy, not this process, resolves and connects to the target,
    # so no address checked here binds the peer it reaches. Refuse before any lookup or socket; never bypass the
    # proxy. The condition never names the proxy (its URL can carry user:password).
    return DownloadError(DownloadErrorCode.PROXY_UNSUPPORTED, "a configured network proxy would carry this media "
                         "request; proxied source access is refused until the proxy is turned off (#884)",
                         retryable=False, action="disable_proxy")


class _EgressHTTPHandler(HTTPHandler):
    def __init__(self, egress: EgressPolicy) -> None:
        super().__init__()
        self._egress = egress

    def http_open(self, request):  # type: ignore[no-untyped-def]
        if _proxied(request):
            raise _proxy_refused()
        return self.do_open(lambda *a, **k: _BoundHTTPConnection(*a, egress=self._egress, **k), request)


class _EgressHTTPSHandler(HTTPSHandler):
    def __init__(self, egress: EgressPolicy) -> None:
        super().__init__()
        self._egress = egress

    def https_open(self, request):  # type: ignore[no-untyped-def]
        if _proxied(request):
            raise _proxy_refused()
        return self.do_open(lambda *a, **k: _BoundHTTPSConnection(*a, egress=self._egress, **k), request, context=self._context)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


class UrllibHttpTransport:
    """Small app-owned HTTP boundary with bounded, credential-free redirects."""

    def __init__(self, *, timeout_s: float = 60.0, max_redirects: int = MAX_REDIRECTS, egress: EgressPolicy | None = None) -> None:
        if not 0 < timeout_s <= 600:
            raise ValueError("timeout_s must be in (0, 600]")
        if not 0 <= max_redirects <= MAX_REDIRECTS:
            raise ValueError(f"max_redirects must be between 0 and {MAX_REDIRECTS}")
        self.timeout_s = timeout_s
        self.max_redirects = max_redirects
        self.egress = egress or PUBLIC_EGRESS
        self._opener = build_opener(_NoRedirect, _EgressHTTPHandler(self.egress), _EgressHTTPSHandler(self.egress))

    def open(self, url: str, *, headers: Mapping[str, str] | None = None) -> HttpResponse:
        current = validate_http_url(url)
        request_headers = {key: value for key, value in (headers or {}).items() if isinstance(key, str) and isinstance(value, str)}
        for hop in range(self.max_redirects + 1):
            request = Request(current, headers=request_headers, method="GET")
            try:
                response = self._opener.open(request, timeout=self.timeout_s)
            except HTTPError as error:
                if error.code in {301, 302, 303, 307, 308}:
                    location = error.headers.get("Location")
                    error.close()
                    if not location:
                        raise DownloadError(DownloadErrorCode.SOURCE_CHANGED, "redirect response omitted Location") from error
                    if hop >= self.max_redirects:
                        raise DownloadError(DownloadErrorCode.SOURCE_CHANGED, "redirect limit exceeded") from error
                    redirected = validate_http_url(urljoin(current, location))
                    if _origin(redirected) != _origin(current):
                        request_headers = {key: value for key, value in request_headers.items() if key.lower() not in {"authorization", "cookie", "proxy-authorization"}}
                    current = redirected
                    continue
                if error.code == 416:
                    # urllib raises for a range refusal. Return the live
                    # response so the materializer can close it and make its
                    # single, condition-changing retry without Range.
                    return HttpResponse(416, _headers(error.headers), error, current)
                error.close()
                if error.code in {401, 403}:
                    raise DownloadError(DownloadErrorCode.AUTH_REQUIRED, "media endpoint requires authentication", action="authenticate") from error
                if error.code == 429:
                    raise DownloadError(DownloadErrorCode.RATE_LIMITED, "media endpoint rate limited", retryable=True, action="retry_later") from error
                if 400 <= error.code < 500:
                    raise DownloadError(DownloadErrorCode.SOURCE_CHANGED, f"media endpoint rejected request ({error.code})") from error
                raise DownloadError(DownloadErrorCode.NETWORK, "media endpoint returned a server error", retryable=True, action="retry") from error
            except DownloadError:
                raise
            except (URLError, OSError, TimeoutError) as error:
                if isinstance(getattr(error, "reason", None), DownloadError):
                    raise error.reason from error  # type: ignore[misc]
                raise DownloadError(DownloadErrorCode.NETWORK, "media request failed", retryable=True, action="retry") from error
            status = int(getattr(response, "status", response.getcode()))
            if status in {301, 302, 303, 307, 308}:
                location = response.headers.get("Location")
                response.close()
                if not location:
                    raise DownloadError(DownloadErrorCode.SOURCE_CHANGED, "redirect response omitted Location")
                if hop >= self.max_redirects:
                    raise DownloadError(DownloadErrorCode.SOURCE_CHANGED, "redirect limit exceeded")
                redirected = validate_http_url(urljoin(current, location))
                if _origin(redirected) != _origin(current):
                    request_headers = {key: value for key, value in request_headers.items() if key.lower() not in {"authorization", "cookie", "proxy-authorization"}}
                current = redirected
                continue
            return HttpResponse(status, _headers(response.headers), response, current)
        raise DownloadError(DownloadErrorCode.SOURCE_CHANGED, "redirect limit exceeded")


def _origin(url: str) -> tuple[str, str | None, int]:
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    return scheme, parts.hostname, parts.port or (443 if scheme == "https" else 80)


def _headers(headers: object) -> dict[str, str]:
    if not hasattr(headers, "items"):
        return {}
    return {str(key).lower(): str(value) for key, value in headers.items()}  # type: ignore[union-attr]


def _header(headers: Mapping[str, str], name: str) -> str | None:
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return value
    return None


def validate_http_url(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 4096 or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise DownloadError(DownloadErrorCode.INVALID_SOURCE, "source URL is empty, overlong or contains control characters")
    value = value.strip()
    try:
        parts = urlsplit(value)
        scheme = parts.scheme.lower()
        host = parts.hostname
        port = parts.port
    except ValueError as error:
        raise DownloadError(DownloadErrorCode.INVALID_SOURCE, "source URL is malformed") from error
    if scheme not in {"http", "https"} or not host or parts.username is not None or parts.password is not None:
        raise DownloadError(DownloadErrorCode.INVALID_SOURCE, "source URL must be http(s) without credentials")
    if port is not None and not 1 <= port <= 65535:
        raise DownloadError(DownloadErrorCode.INVALID_SOURCE, "source URL port is invalid")
    if parts.fragment:
        # Fragments are never sent to HTTP servers and can conceal a different
        # source reference in logs; callers must canonicalize them first.
        value = value.split("#", 1)[0]
    return value


def _validate_destination(destination: Path, root: Path | None) -> tuple[Path, Path]:
    if not isinstance(destination, Path) or not destination.is_absolute():
        raise DownloadError(DownloadErrorCode.INVALID_DESTINATION, "destination must be an absolute path")
    if destination.name in {"", ".", ".."} or any(part in {"", ".", ".."} for part in destination.parts):
        raise DownloadError(DownloadErrorCode.INVALID_DESTINATION, "destination contains an unsafe path component")
    _reject_links(destination)
    if root is not None:
        if not root.is_absolute():
            raise DownloadError(DownloadErrorCode.INVALID_DESTINATION, "download root must be absolute")
        _reject_links(root)
        root_resolved = root.resolve()
        destination_resolved = destination.resolve(strict=False)
        try:
            destination_resolved.relative_to(root_resolved)
        except ValueError as error:
            raise DownloadError(DownloadErrorCode.INVALID_DESTINATION, "destination escapes the download root") from error
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise DownloadError(DownloadErrorCode.INVALID_DESTINATION, "unable to create destination directory") from error
    part = destination.with_name(destination.name + ".part")
    _reject_links(part)
    return destination, part


def _reject_links(path: Path) -> None:
    for entry in (path, *path.parents):
        if entry.is_symlink() or (getattr(entry, "is_junction", lambda: False)()):
            raise DownloadError(DownloadErrorCode.INVALID_DESTINATION, "download path contains a link or junction")
    if path.exists() and not (path.is_file() or path.is_dir()):
        raise DownloadError(DownloadErrorCode.INVALID_DESTINATION, "download path is not a regular file or directory")


def _file_digest(path: Path, chunk_bytes: int = MAX_CHUNK_BYTES) -> str:
    _reject_links(path)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(chunk_bytes), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_receipt(path: Path, payload: Mapping[str, object]) -> None:
    _reject_links(path)
    temporary = None
    try:
        descriptor, name = tempfile.mkstemp(prefix=".download-receipt-", dir=path.parent)
        temporary = Path(name)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, sort_keys=True, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        _reject_links(path)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _strong_etag(value: str | None) -> str | None:
    if isinstance(value, str) and 2 <= len(value) <= 1024 and value.startswith('"') and value.endswith('"') and not any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return value
    return None


@dataclass(frozen=True)
class DownloadResult:
    path: Path
    size_bytes: int
    sha256: str
    resumed: bool

    def to_dict(self) -> dict[str, object]:
        return {"path": str(self.path), "size_bytes": self.size_bytes, "sha256": self.sha256, "resumed": self.resumed}


class MediaMaterializer:
    """Materialize progressive/local candidates with atomic publication."""

    def __init__(self, transport: HttpTransport | None = None, *, max_bytes: int = MAX_DOWNLOAD_BYTES, chunk_bytes: int = 1024 * 1024,
                 segments: int = DEFAULT_SEGMENTS, min_segment_bytes: int = MIN_SEGMENT_BYTES,
                 segment_threshold_bytes: int = SEGMENT_THRESHOLD_BYTES,
                 range_request_bytes: int = MAX_RANGE_REQUEST_BYTES) -> None:
        if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_DOWNLOAD_BYTES:
            raise ValueError(f"max_bytes must be between 1 and {MAX_DOWNLOAD_BYTES}")
        if type(chunk_bytes) is not int or not 1 <= chunk_bytes <= MAX_CHUNK_BYTES:
            raise ValueError(f"chunk_bytes must be between 1 and {MAX_CHUNK_BYTES}")
        if type(segments) is not int or not 1 <= segments <= MAX_SEGMENTS:
            raise ValueError(f"segments must be between 1 and {MAX_SEGMENTS}")
        if type(min_segment_bytes) is not int or not 1 <= min_segment_bytes <= MAX_DOWNLOAD_BYTES:
            raise ValueError("min_segment_bytes must be a positive bounded integer")
        if type(segment_threshold_bytes) is not int or not 1 <= segment_threshold_bytes <= MAX_DOWNLOAD_BYTES:
            raise ValueError("segment_threshold_bytes must be a positive bounded integer")
        if type(range_request_bytes) is not int or not 1 <= range_request_bytes <= MAX_RANGE_REQUEST_BYTES:
            raise ValueError(f"range_request_bytes must be between 1 and {MAX_RANGE_REQUEST_BYTES}")
        self.transport = transport or UrllibHttpTransport()
        self.max_bytes = max_bytes
        self.chunk_bytes = chunk_bytes
        self.segments = segments
        self.min_segment_bytes = min_segment_bytes
        self.segment_threshold_bytes = segment_threshold_bytes
        self.range_request_bytes = range_request_bytes

    def probe_access(self, video: MediaCandidate, audio: MediaCandidate | None = None) -> int:
        """Check restored access without modifying retained download state.

        A successful inspection alone cannot establish media endpoint health.
        Read exactly one byte from each selected complete HTTP object and close
        it. This authorizes a bounded attempt, never media publication.
        """
        candidates = (video,) if audio is None else (video, audio)
        if (not isinstance(video, MediaCandidate) or not video.mime_type.startswith("video/")
                or (audio is None and not video.has_audio)
                or (audio is not None and (not isinstance(audio, MediaCandidate)
                    or not audio.mime_type.startswith("audio/") or not audio.has_audio))):
            raise SourceError(SourceErrorCode.UNSUPPORTED, "selected recovery streams are unavailable")
        for candidate in candidates:
            try:
                url = validate_http_url(candidate.locator)
            except DownloadError:
                raise SourceError(SourceErrorCode.INVALID_INPUT, "selected recovery locator was refused") from None
            if (candidate.kind not in {"progressive", "dash"}
                    or urlsplit(url).path.lower().endswith((".mpd", ".m3u8"))
                    or candidate.mime_type not in {"video/mp4", "audio/mp4", "video/webm", "audio/webm"}):
                raise SourceError(SourceErrorCode.UNSUPPORTED, "selected recovery stream is not a complete HTTP object")
            response = None
            try:
                response = self.transport.open(url, headers={"Range": "bytes=0-0", "Accept-Encoding": "identity"})
                validate_http_url(response.url)
                if response.status in {401, 403}:
                    raise SourceError(SourceErrorCode.AUTH_REQUIRED, "selected recovery stream remains unavailable", action="authenticate")
                if response.status == 429:
                    raise SourceError(SourceErrorCode.RATE_LIMITED, "selected recovery stream remains rate limited", retryable=True)
                if response.status >= 500:
                    raise SourceError(SourceErrorCode.NETWORK, "selected recovery stream remains unavailable", retryable=True)
                if response.status not in {200, 206}:
                    raise SourceError(SourceErrorCode.SOURCE_CHANGED, "selected recovery stream response was refused")
                encoding = _header(response.headers, "content-encoding")
                content_type = _header(response.headers, "content-type")
                # CDNs label a DASH audio track by its container (Bilibili
                # serves audio .m4s as video/mp4); same container is the same object.
                container = candidate.mime_type.split("/", 1)[1]
                if (encoding and encoding.lower() != "identity") or (content_type and content_type.split(";", 1)[0].strip().lower()
                        not in {candidate.mime_type, f"video/{container}", f"audio/{container}",
                                "application/octet-stream", "binary/octet-stream"}):
                    raise SourceError(SourceErrorCode.SOURCE_CHANGED, "selected recovery response is not a media object")
                if response.status == 206:
                    raw_range = _header(response.headers, "content-range") or ""
                    if len(raw_range) > 128:
                        raise SourceError(SourceErrorCode.SOURCE_CHANGED, "selected recovery range exceeds its bound")
                    match = _CONTENT_RANGE.fullmatch(raw_range)
                    if (match is None or int(match[1]) != 0 or int(match[2]) < 0
                            or match[3] == "*" or not 0 < int(match[3]) <= self.max_bytes
                            or int(match[2]) >= int(match[3])):
                        raise SourceError(SourceErrorCode.SOURCE_CHANGED, "selected recovery range was refused")
                observed = response.body.read(1)
                if not isinstance(observed, bytes) or len(observed) != 1:
                    raise SourceError(SourceErrorCode.NETWORK, "selected recovery stream returned no data", retryable=True)
            except DownloadError as error:
                mapping = {DownloadErrorCode.AUTH_REQUIRED: SourceErrorCode.AUTH_REQUIRED,
                           DownloadErrorCode.RATE_LIMITED: SourceErrorCode.RATE_LIMITED,
                           DownloadErrorCode.NETWORK: SourceErrorCode.NETWORK,
                           DownloadErrorCode.PROXY_UNSUPPORTED: SourceErrorCode.PROXY_UNSUPPORTED}
                raise SourceError(mapping.get(error.code, SourceErrorCode.SOURCE_CHANGED),
                    "selected recovery stream access failed", retryable=error.retryable, action=error.action) from None
            except (OSError, HTTPException, TimeoutError):
                raise SourceError(SourceErrorCode.NETWORK, "selected recovery stream read failed", retryable=True) from None
            finally:
                if response is not None:
                    response.close()
        return len(candidates)

    def download(
        self,
        candidate: MediaCandidate,
        destination: str | Path,
        *,
        root: str | Path | None = None,
        expected_sha256: str | None = None,
        expected_size: int | None = None,
        resume: bool = True,
        cancel: Callable[[], bool] | None = None,
        progress: Callable[[int, int | None], None] | None = None,
    ) -> DownloadResult:
        if not isinstance(candidate, MediaCandidate):
            raise DownloadError(DownloadErrorCode.INVALID_SOURCE, "candidate is invalid")
        if candidate.kind not in {"progressive", "local"}:
            raise DownloadError(DownloadErrorCode.UNSUPPORTED, "HLS/DASH candidates require a provider muxer")
        if expected_sha256 is not None and (not isinstance(expected_sha256, str) or not _SHA256.fullmatch(expected_sha256.lower())):
            raise DownloadError(DownloadErrorCode.INVALID_SOURCE, "expected SHA-256 must be 64 lowercase hexadecimal characters")
        if expected_size is not None and (type(expected_size) is not int or not 0 <= expected_size <= self.max_bytes):
            raise DownloadError(DownloadErrorCode.SIZE_LIMIT, "expected size is outside the bounded range")
        destination_path, part_path = _validate_destination(Path(destination), None if root is None else Path(root))
        if progress is not None and not callable(progress):
            raise DownloadError(DownloadErrorCode.INVALID_DESTINATION, "download progress observer is invalid")
        if candidate.kind == "local":
            result = self._copy_local(candidate.locator, destination_path, part_path, expected_sha256, expected_size, resume, cancel, progress)
        else:
            result = self._download_http(candidate.locator, destination_path, part_path, expected_sha256, expected_size, resume, cancel, progress)
        return result

    def _copy_local(self, locator: str, destination: Path, part: Path, expected_sha256: str | None, expected_size: int | None, resume: bool, cancel: Callable[[], bool] | None, progress: Callable[[int, int | None], None] | None) -> DownloadResult:
        source = Path(locator)
        if not source.is_absolute() or not source.is_file() or source.is_symlink():
            raise DownloadError(DownloadErrorCode.INVALID_SOURCE, "local media source is unavailable or unsafe")
        source_size = source.stat().st_size
        if source_size > self.max_bytes or (expected_size is not None and source_size != expected_size):
            raise DownloadError(DownloadErrorCode.SIZE_LIMIT, "local media exceeds the size contract")
        resumed = False
        start = part.stat().st_size if resume and part.exists() else 0
        if start > source_size:
            start = 0
        if start and not resume:
            start = 0
        mode = "ab" if start else "wb"
        digest = hashlib.sha256()
        if start:
            # A same-sized source can change between attempts. Never splice a
            # private prefix from another version into the current source.
            with part.open("rb") as existing, source.open("rb") as original:
                remaining = start
                while remaining:
                    chunk = existing.read(min(self.chunk_bytes, remaining))
                    if not chunk or chunk != original.read(len(chunk)):
                        start = 0
                        break
                    remaining -= len(chunk)
            if start:
                with part.open("rb") as existing:
                    _hash_stream(existing, digest, start, self.chunk_bytes)
                resumed = True
            mode = "ab" if start else "wb"
        source_stamp = source.stat()
        try:
            with source.open("rb") as src, part.open(mode) as out:
                src.seek(start)
                copied = start
                if progress is not None:
                    progress(copied, source_size)
                while True:
                    if cancel and cancel():
                        raise DownloadError(DownloadErrorCode.CANCELLED, "download cancelled at a safe boundary")
                    chunk = src.read(self.chunk_bytes)
                    if not chunk:
                        break
                    copied += len(chunk)
                    if copied > self.max_bytes:
                        raise DownloadError(DownloadErrorCode.SIZE_LIMIT, "download exceeds the configured size limit")
                    digest.update(chunk)
                    out.write(chunk)
                    if progress is not None:
                        progress(copied, source_size)
                out.flush()
                os.fsync(out.fileno())
            after = source.stat()
            if (source_stamp.st_size, source_stamp.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise DownloadError(DownloadErrorCode.SOURCE_CHANGED, "local source changed during copy")
        except DownloadError:
            raise
        except OSError as error:
            raise DownloadError(DownloadErrorCode.NETWORK, "local media read failed", retryable=True, action="retry") from error
        if cancel and cancel():
            raise DownloadError(DownloadErrorCode.CANCELLED, "local copy cancelled before publication")
        return self._publish(part, destination, copied, digest.hexdigest(), expected_sha256, expected_size, resumed)

    def _download_http(self, locator: str, destination: Path, part: Path, expected_sha256: str | None, expected_size: int | None, resume: bool, cancel: Callable[[], bool] | None, progress: Callable[[int, int | None], None] | None) -> DownloadResult:
        url = validate_http_url(locator)
        receipt = part.with_name(part.name + ".resume.json")
        _reject_links(receipt)
        locator_hash = hashlib.sha256(url.encode("utf-8")).hexdigest()
        plan, segmented_receipt = self._load_segment_plan(part, receipt, locator_hash, expected_size) if resume else (None, False)
        allow_segments = self.segments > 1
        # A refused opening request may become a bounded probe (#1166). It is
        # bounded like segmentation: never after a server ignored a range.
        allow_bounded = True
        restarts = 0
        if plan is None and wants_ranges(url):
            try:
                plan = self._probe_bounded(url, expected_size, False, DownloadError(DownloadErrorCode.UNSUPPORTED, "no bounded ranges"))
            except DownloadError as error:
                if error.code is not DownloadErrorCode.UNSUPPORTED:
                    raise
                # The host did not answer the probe with a range: the ordinary request below decides.
        while True:
            if plan is None:
                # An unusable segmented receipt describes a pre-sized file
                # with holes; it is never a contiguous prefix to resume.
                try:
                    outcome = self._download_single(url, destination, part, expected_sha256, expected_size,
                        resume and not segmented_receipt, cancel, progress, allow_segments)
                except DownloadError as refusal:
                    if refusal.code is not DownloadErrorCode.AUTH_REQUIRED or not allow_bounded:
                        raise
                    # The changed condition: a bounded range instead of the
                    # whole object or an open range.
                    outcome = self._probe_bounded(url, expected_size, allow_segments, refusal)
                if isinstance(outcome, DownloadResult):
                    return outcome
                plan = outcome
            try:
                return self._download_segmented(url, destination, part, receipt, locator_hash, plan,
                    expected_sha256, expected_size, cancel, progress)
            except _SegmentRestart as restart:
                # The private partial belongs to another object version or
                # cannot be served by range. Restart once with the fresh
                # validator, then fall back to the single connection.
                self._discard_partial(part, receipt)
                plan, segmented_receipt = None, False
                restarts += 1
                allow_segments = allow_segments and restart.segments_allowed and restarts < 2
                allow_bounded = allow_bounded and restart.segments_allowed and restarts < 2

    def _download_single(self, url: str, destination: Path, part: Path, expected_sha256: str | None, expected_size: int | None, resume: bool, cancel: Callable[[], bool] | None, progress: Callable[[int, int | None], None] | None, allow_segments: bool) -> "DownloadResult | _SegmentPlan":
        start = part.stat().st_size if resume and part.exists() else 0
        receipt = part.with_name(part.name + ".resume.json")
        locator_hash = hashlib.sha256(url.encode("utf-8")).hexdigest()
        validator = None
        prefix_sha256 = None
        physical_size = start
        if start:
            try:
                if receipt.is_file() and receipt.stat().st_size <= 4096:
                    record = json.loads(receipt.read_text(encoding="utf-8"))
                    if (isinstance(record, dict) and record.get("schema_version") == 1
                        and record.get("locator_sha256") == locator_hash
                        and type(record.get("size_bytes")) is int
                        and 0 < record["size_bytes"] <= min(start, self.max_bytes)):
                        # A killed worker may leave bytes after the last fsynced
                        # checkpoint. Authenticate only the committed prefix.
                        prefix = hashlib.sha256()
                        with part.open("rb") as existing:
                            _hash_stream(existing, prefix, record["size_bytes"], self.chunk_bytes)
                        if prefix.hexdigest() == record.get("sha256"):
                            validator = _strong_etag(record.get("etag"))
                            if validator is not None:
                                start = record["size_bytes"]
                                prefix_sha256 = record["sha256"]
            except (OSError, ValueError, UnicodeError):
                validator = None
            # Legacy unbound partials are only safe if the caller pins the
            # final bytes. A length or signed URL alone is not such a pin.
            if validator is None and expected_sha256 is None:
                start = 0
        headers = {"Accept-Encoding": "identity"}
        if start:
            headers["Range"] = f"bytes={start}-"
            if validator is not None:
                headers["If-Range"] = validator
        checkpoint_etag = None
        wrote_body = False
        try:
            response = self.transport.open(url, headers=headers)
        except DownloadError:
            raise
        except Exception as error:
            raise DownloadError(DownloadErrorCode.NETWORK, "media transport failed", retryable=True, action="retry") from error
        try:
            status = int(response.status)
            if status == 416 and start:
                # The server no longer serves the partial range. Restarting is
                # safe because the partial file is private and never published.
                response.close()
                start = 0
                response = self.transport.open(url, headers={"Accept-Encoding": "identity"})
                status = int(response.status)
            if start and status == 200:
                start = 0
            elif status not in {200, 206}:
                if status in {401, 403}:
                    raise DownloadError(DownloadErrorCode.AUTH_REQUIRED, "media endpoint requires authentication", action="authenticate")
                if status == 429:
                    raise DownloadError(DownloadErrorCode.RATE_LIMITED, "media endpoint rate limited", retryable=True, action="retry_later")
                raise DownloadError(DownloadErrorCode.SOURCE_CHANGED, f"media endpoint returned status {status}")
            if status == 206:
                content_range = _header(response.headers, "content-range")
                match = _CONTENT_RANGE.fullmatch(content_range or "")
                if not match or int(match.group(1)) != start:
                    raise DownloadError(DownloadErrorCode.RESUME_INVALID, "server returned an invalid content range")
                if int(match.group(2)) < start:
                    raise DownloadError(DownloadErrorCode.RESUME_INVALID, "server returned an inverted content range")
                total_text = match.group(3)
                total = None if total_text == "*" else int(total_text)
                if total is not None and int(match.group(2)) >= total:
                    raise DownloadError(DownloadErrorCode.RESUME_INVALID, "content range exceeds its total")
                if start and validator is not None and _strong_etag(_header(response.headers, "etag")) != validator:
                    raise DownloadError(DownloadErrorCode.RESUME_INVALID, "range validator changed or is missing")
            else:
                total = None
            encoding = _header(response.headers, "content-encoding")
            if encoding is not None and encoding.lower() != "identity":
                raise DownloadError(DownloadErrorCode.RESUME_INVALID, "encoded responses cannot preserve byte ranges")
            # A range accepted only because the caller pins the final hash
            # cannot authenticate the old prefix using the new response ETag.
            checkpoint_etag = _strong_etag(_header(response.headers, "etag")) if not start or validator is not None else None
            length_text = _header(response.headers, "content-length")
            length = None
            if length_text is not None:
                try:
                    length = int(length_text)
                except ValueError as error:
                    raise DownloadError(DownloadErrorCode.SOURCE_CHANGED, "media endpoint returned an invalid content length") from error
                if length < 0:
                    raise DownloadError(DownloadErrorCode.SOURCE_CHANGED, "media endpoint returned a negative content length")
                if status == 206 and length != int(match.group(2)) - start + 1:
                    raise DownloadError(DownloadErrorCode.RESUME_INVALID, "content length contradicts the byte range")
            if total is None and length is not None:
                total = start + length if status == 206 else length
            if total is not None and total > self.max_bytes:
                raise DownloadError(DownloadErrorCode.SIZE_LIMIT, "download exceeds the configured size limit")
            if expected_size is not None and total is not None and total != expected_size:
                raise DownloadError(DownloadErrorCode.SIZE_LIMIT, "download size does not match the expected size")
            if allow_segments and not start and status == 200:
                plan = self._plan_segments(response.headers, total)
                if plan is not None:
                    # The checked full response only establishes size and
                    # validator; every byte is fetched by an exact range.
                    return plan
            digest = hashlib.sha256()
            resumed = bool(start)
            if start:
                if not part.exists() or part.stat().st_size != physical_size:
                    raise DownloadError(DownloadErrorCode.RESUME_INVALID, "partial file size changed before resume")
                with part.open("rb") as existing:
                    _hash_stream(existing, digest, start, self.chunk_bytes)
                if prefix_sha256 is not None and digest.hexdigest() != prefix_sha256:
                    raise DownloadError(DownloadErrorCode.RESUME_INVALID, "committed prefix changed before resume")
            mode = "r+b" if start else "wb"
            copied = start
            if progress is not None:
                progress(copied, total)
            with part.open(mode) as out:
                if start:
                    # Keep private tail bytes intact through every HTTP/pin
                    # refusal. Discard them only after a checked response.
                    out.truncate(start)
                    out.seek(start)
                wrote_body = True
                checkpoint_bytes = start
                checkpoint_time = time.monotonic()
                first_checkpoint = True
                while True:
                    if cancel and cancel():
                        raise DownloadError(DownloadErrorCode.CANCELLED, "download cancelled at a safe boundary")
                    chunk = response.body.read(self.chunk_bytes)
                    if not chunk:
                        break
                    if not isinstance(chunk, (bytes, bytearray)):
                        raise DownloadError(DownloadErrorCode.NETWORK, "media transport returned a non-byte chunk", retryable=True)
                    copied += len(chunk)
                    if copied > self.max_bytes:
                        raise DownloadError(DownloadErrorCode.SIZE_LIMIT, "download exceeds the configured size limit")
                    digest.update(chunk)
                    out.write(chunk)
                    now = time.monotonic()
                    if (first_checkpoint or copied - checkpoint_bytes >= _CHECKPOINT_BYTES
                            or now - checkpoint_time >= _CHECKPOINT_SECONDS):
                        # Native pause/crash may terminate us during the next
                        # blocking network read, before finally can run.
                        out.flush()
                        os.fsync(out.fileno())
                        _write_receipt(receipt, {"schema_version": 1, "locator_sha256": locator_hash,
                            "size_bytes": copied, "sha256": digest.hexdigest(), "etag": checkpoint_etag})
                        checkpoint_bytes, checkpoint_time = copied, now
                        first_checkpoint = False
                    if progress is not None:
                        progress(copied, total)
                out.flush()
                os.fsync(out.fileno())
            if total is not None and copied != total:
                raise DownloadError(DownloadErrorCode.NETWORK, "media response ended before its declared size", retryable=True, action="retry")
            if cancel and cancel():
                raise DownloadError(DownloadErrorCode.CANCELLED, "download cancelled before publication")
            result = self._publish(part, destination, copied, digest.hexdigest(), expected_sha256, expected_size, resumed)
            try:
                receipt.unlink(missing_ok=True)
            except OSError:
                pass
            return result
        except DownloadError:
            raise
        except (OSError, ValueError, HTTPException) as error:
            raise DownloadError(DownloadErrorCode.NETWORK, "media response could not be written", retryable=True, action="retry") from error
        finally:
            if wrote_body and part.is_file():
                try:
                    with part.open("r+b") as retained:
                        os.fsync(retained.fileno())
                    _write_receipt(receipt, {"schema_version": 1, "locator_sha256": locator_hash,
                        "size_bytes": part.stat().st_size, "sha256": _file_digest(part, self.chunk_bytes), "etag": checkpoint_etag})
                except OSError:
                    # Missing receipts cause a safe full restart. Preserve the
                    # original download/storage error and the usable final file.
                    pass
            try:
                response.close()
            except Exception:
                pass

    def _probe_bounded(self, url: str, expected_size: int | None, allow_segments: bool,
                       refusal: DownloadError) -> "_SegmentPlan":
        """Plan bounded ranges for a server that refused the opening request.

        Some CDNs answer 403 to a whole-object GET and to an open range but
        serve a bounded range (#1166). One ``bytes=0-0`` probe learns the size
        and validator; every byte is then fetched by a checked bounded range.
        Any probe that is not such a 206 keeps the original refusal.
        """
        response: HttpResponse | None = None
        try:
            response = self.transport.open(url, headers={"Accept-Encoding": "identity", "Range": "bytes=0-0"})
            if int(response.status) != 206:
                raise refusal
            encoding = _header(response.headers, "content-encoding")
            raw = _header(response.headers, "content-range") or ""
            match = _CONTENT_RANGE.fullmatch(raw) if len(raw) <= 128 else None
            if (encoding is not None and encoding.lower() != "identity") or match is None or match.group(3) == "*":
                raise refusal
            first, last, total = int(match.group(1)), int(match.group(2)), int(match.group(3))
            if first != 0 or not first <= last < total:
                raise refusal
            length = _header(response.headers, "content-length")
            if length is not None and length.strip() != str(last - first + 1):
                raise refusal
            if total > self.max_bytes:
                raise DownloadError(DownloadErrorCode.SIZE_LIMIT, "download exceeds the configured size limit")
            if expected_size is not None and total != expected_size:
                raise DownloadError(DownloadErrorCode.SIZE_LIMIT, "download size does not match the expected size")
            etag = _strong_etag(_header(response.headers, "etag"))
        except DownloadError as error:
            if error is refusal or error.code is DownloadErrorCode.SIZE_LIMIT:
                raise
            raise refusal from error
        except Exception as error:
            raise refusal from error
        finally:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
        # The probed ETag is recorded but never enforced: this CDN reports
        # different ETags for the same bytes from different nodes. Every
        # range is checked against the probed size instead.
        count = max(1, min(self.segments, total // self.min_segment_bytes)) if allow_segments else 1
        edges = [total * index // count for index in range(count + 1)]
        return _SegmentPlan(total, etag, [_Segment(edges[index], edges[index + 1]) for index in range(count)], bounded=True)

    def _plan_segments(self, headers: Mapping[str, str], total: int | None) -> "_SegmentPlan | None":
        """Layout for a checked full response, or None for the single path."""
        if total is None or total < max(self.segment_threshold_bytes, 2 * self.min_segment_bytes):
            return None
        etag = _strong_etag(_header(headers, "etag"))
        if etag is None:
            return None  # Without a strong validator ranges could splice versions.
        accept = (_header(headers, "accept-ranges") or "bytes").strip().lower()
        if accept != "bytes":
            # Absent is allowed: Bilibili's origin gateway omits it although
            # the CDN serves ranges. Every segment response is verified.
            return None
        count = min(self.segments, total // self.min_segment_bytes)
        if count < 2:
            return None
        bounds = [total * index // count for index in range(count + 1)]
        return _SegmentPlan(total, etag, [_Segment(bounds[index], bounds[index + 1]) for index in range(count)])

    def _load_segment_plan(self, part: Path, receipt: Path, locator_hash: str, expected_size: int | None) -> "tuple[_SegmentPlan | None, bool]":
        """Return (plan, receipt_was_segmented); only verified bytes count as done."""
        try:
            if not receipt.is_file() or receipt.stat().st_size > _RECEIPT_MAX_BYTES:
                return None, False
            record = json.loads(receipt.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return None, False
        if not isinstance(record, dict) or record.get("schema_version") != 2:
            return None, False  # Schema 1 receipts remain the single path's.
        etag = _strong_etag(record.get("etag"))
        bounded = record.get("bounded") is True  # Validated by size, not ETag (#1166).
        total = record.get("total_bytes")
        rows = record.get("segments")
        try:
            if (record.get("locator_sha256") != locator_hash or (etag is None and not bounded) or type(total) is not int
                    or not 0 < total <= self.max_bytes or (expected_size is not None and total != expected_size)
                    or not isinstance(rows, list) or not 1 <= len(rows) <= MAX_SEGMENTS
                    or not part.is_file() or part.stat().st_size != total):
                return None, True
            segments: list[_Segment] = []
            cursor = 0
            with part.open("rb") as existing:
                for row in rows:
                    if (not isinstance(row, list) or len(row) != 4 or any(type(value) is not int for value in row[:3])
                            or not isinstance(row[3], str)):
                        return None, True
                    start, end, done, committed = row
                    if start != cursor or end <= start or not 0 <= done <= end - start:
                        return None, True
                    segment = _Segment(start, end)
                    if done:
                        existing.seek(start)
                        _hash_stream(existing, segment.digest, done, MAX_CHUNK_BYTES)
                        if segment.digest.hexdigest() == committed:
                            segment.done = done
                        else:
                            # Refetch only the range whose committed bytes
                            # no longer match their checkpoint.
                            segment.digest = hashlib.sha256()
                    segments.append(segment)
                    cursor = end
            if cursor != total:
                return None, True
        except (OSError, DownloadError):
            return None, True
        return _SegmentPlan(total, etag, segments, resumed=any(segment.done for segment in segments), bounded=bounded), True

    @staticmethod
    def _discard_partial(part: Path, receipt: Path) -> None:
        for path in (receipt, part):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def _checkpoint_segments(self, part: Path, receipt: Path, locator_hash: str, plan: "_SegmentPlan") -> int:
        with plan.lock:
            rows = [[segment.start, segment.end, segment.done, segment.digest.hexdigest()] for segment in plan.segments]
        # Bytes counted in the snapshot were written before it was taken.
        with part.open("r+b") as handle:
            os.fsync(handle.fileno())
        record: dict[str, object] = {"schema_version": 2, "locator_sha256": locator_hash, "etag": plan.etag,
            "total_bytes": plan.total, "segments": rows}
        if plan.bounded:
            record["bounded"] = True
        _write_receipt(receipt, record)
        return sum(row[2] for row in rows)

    def _download_segmented(self, url: str, destination: Path, part: Path, receipt: Path, locator_hash: str, plan: "_SegmentPlan",
                            expected_sha256: str | None, expected_size: int | None,
                            cancel: Callable[[], bool] | None, progress: Callable[[int, int | None], None] | None) -> DownloadResult:
        if cancel and cancel():
            raise DownloadError(DownloadErrorCode.CANCELLED, "download cancelled at a safe boundary")
        try:
            if not plan.downloaded():
                with part.open("wb") as out:
                    out.truncate(plan.total)  # Pre-size so ranges land at their offsets.
            self._checkpoint_segments(part, receipt, locator_hash, plan)
        except OSError as error:
            raise DownloadError(DownloadErrorCode.NETWORK, "media response could not be written", retryable=True, action="retry") from error
        if progress is not None:
            plan.reported = plan.downloaded()
            progress(plan.reported, plan.total)
        width = min(self.segments, len(plan.segments))
        failure: DownloadError | None = None
        while True:
            pending = [segment for segment in plan.segments if segment.done < segment.length]
            if not pending:
                break
            if failure is not None:
                # Bounded fallback: each failed round halves the connections.
                if width == 1 or failure.code not in {DownloadErrorCode.NETWORK, DownloadErrorCode.RATE_LIMITED}:
                    raise failure
                width = max(1, width // 2)
            failure = self._segment_round(url, part, receipt, locator_hash, plan, pending, min(width, len(pending)), cancel, progress)
            if failure is None and any(segment.done < segment.length for segment in plan.segments):
                failure = DownloadError(DownloadErrorCode.NETWORK, "media ranges stopped before completion", retryable=True, action="retry")
        try:
            with part.open("r+b") as handle:
                os.fsync(handle.fileno())
            if part.stat().st_size != plan.total:
                raise DownloadError(DownloadErrorCode.RESUME_INVALID, "partial file size changed during ranged download")
            digest = _file_digest(part, MAX_CHUNK_BYTES)
        except OSError as error:
            raise DownloadError(DownloadErrorCode.NETWORK, "media response could not be written", retryable=True, action="retry") from error
        if progress is not None and plan.reported != plan.total:
            progress(plan.total, plan.total)
        if cancel and cancel():
            raise DownloadError(DownloadErrorCode.CANCELLED, "download cancelled before publication")
        try:
            result = self._publish(part, destination, plan.total, digest, expected_sha256, expected_size, plan.resumed)
        except DownloadError as error:
            if error.code in {DownloadErrorCode.CHECKSUM_MISMATCH, DownloadErrorCode.SIZE_LIMIT}:
                # Complete ranges of the wrong object are not resumable.
                try:
                    receipt.unlink(missing_ok=True)
                except OSError:
                    pass
            raise
        try:
            receipt.unlink(missing_ok=True)
        except OSError:
            pass
        return result

    def _segment_round(self, url: str, part: Path, receipt: Path, locator_hash: str, plan: "_SegmentPlan",
                       pending: "list[_Segment]", width: int, cancel: Callable[[], bool] | None,
                       progress: Callable[[int, int | None], None] | None) -> DownloadError | None:
        """Fetch pending segments with ``width`` threads.

        Returns the first retry-exhausted transfer error (the caller narrows
        concurrency), raises fatal/restart conditions after every worker has
        stopped and the checkpoint reflects the bytes they wrote.
        """
        queue_ = list(pending)
        stop = threading.Event()
        wake = threading.Event()
        exhausted: list[DownloadError] = []
        fatal: list[BaseException] = []
        active: dict[int, HttpResponse] = {}

        def worker() -> None:
            try:
                while not stop.is_set():
                    with plan.lock:
                        if not queue_:
                            return
                        segment = queue_.pop(0)
                    error = self._fetch_segment(url, part, plan, segment, stop, active)
                    if error is not None:
                        with plan.lock:
                            exhausted.append(error)
                        return  # Keep healthy connections; the round narrows.
            except BaseException as error:  # Delivered to the coordinator.
                with plan.lock:
                    fatal.append(error)
                stop.set()
            finally:
                wake.set()

        threads = [threading.Thread(target=worker, name=f"dubflow-segment-{index}", daemon=True) for index in range(width)]
        for thread in threads:
            thread.start()
        interrupt: BaseException | None = None
        checkpoint_bytes = plan.downloaded()
        checkpoint_time = time.monotonic()
        try:
            while any(thread.is_alive() for thread in threads):
                wake.wait(0.1)
                wake.clear()
                if cancel and cancel():
                    raise DownloadError(DownloadErrorCode.CANCELLED, "download cancelled at a safe boundary")
                if fatal:
                    break
                downloaded = plan.downloaded()
                if progress is not None and downloaded != plan.reported:
                    plan.reported = downloaded
                    progress(downloaded, plan.total)
                now = time.monotonic()
                if downloaded - checkpoint_bytes >= _CHECKPOINT_BYTES or now - checkpoint_time >= _CHECKPOINT_SECONDS:
                    checkpoint_bytes = self._checkpoint_segments(part, receipt, locator_hash, plan)
                    checkpoint_time = now
        except BaseException as error:
            interrupt = error
        with plan.lock:
            stop.set()
            responses = list(active.values())
        for response in responses:
            _abort_response(response)
        deadline = time.monotonic() + _SEGMENT_JOIN_SECONDS
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        try:
            self._checkpoint_segments(part, receipt, locator_hash, plan)
        except OSError as error:
            if interrupt is None and not fatal:
                interrupt = DownloadError(DownloadErrorCode.NETWORK, "media response could not be written", retryable=True, action="retry")
                interrupt.__cause__ = error
        if interrupt is not None:
            raise interrupt
        if fatal:
            raise fatal[0]
        if progress is not None and plan.downloaded() != plan.reported:
            plan.reported = plan.downloaded()
            progress(plan.reported, plan.total)
        return exhausted[0] if exhausted else None

    def _fetch_segment(self, url: str, part: Path, plan: "_SegmentPlan", segment: "_Segment",
                       stop: threading.Event, active: dict[int, HttpResponse]) -> DownloadError | None:
        """Fetch one segment, retrying from its own current offset.

        Returns None when complete or stopped, a retryable error once its
        bounded attempts are exhausted; raises fatal and restart conditions.
        """
        stalls = failures = 0
        with part.open("r+b", buffering=0) as out:
            while segment.done < segment.length and not stop.is_set():
                begin = segment.start + segment.done
                # Never ask for more than one bounded span; the rest of the
                # segment is requested next from its new offset (#1166).
                stop_at = min(segment.end, begin + self.range_request_bytes)
                before = segment.done
                failure: DownloadError | None = None
                response: HttpResponse | None = None
                try:
                    request = {"Accept-Encoding": "identity", "Range": f"bytes={begin}-{stop_at - 1}"}
                    if not plan.bounded:
                        request["If-Range"] = plan.etag
                    response = self.transport.open(url, headers=request)
                    with plan.lock:
                        active[id(response)] = response
                    if stop.is_set():
                        return None
                    served_end = _check_segment_response(response, plan, begin, stop_at)
                    read = getattr(response.body, "read1", None) or response.body.read
                    out.seek(begin)
                    while segment.start + segment.done < served_end:
                        if stop.is_set():
                            return None
                        chunk = read(min(self.chunk_bytes, served_end - segment.start - segment.done))
                        if not chunk:
                            raise DownloadError(DownloadErrorCode.NETWORK, "media range ended before its declared size", retryable=True, action="retry")
                        if not isinstance(chunk, (bytes, bytearray)) or len(chunk) > served_end - segment.start - segment.done:
                            raise DownloadError(DownloadErrorCode.NETWORK, "media transport returned an invalid range chunk", retryable=True)
                        with plan.lock:
                            # The coordinator sets stop under this lock, so an
                            # abandoned reader can never write after a stop.
                            if stop.is_set():
                                return None
                            view = memoryview(chunk)
                            while view:
                                written = out.write(view)
                                if not written:
                                    raise OSError("partial file write made no progress")
                                view = view[written:]
                            segment.done += len(chunk)
                            segment.digest.update(chunk)
                except _SegmentRestart:
                    raise
                except DownloadError as error:
                    if error.code == DownloadErrorCode.RATE_LIMITED:
                        return error  # Narrowing concurrency is the changed condition.
                    if error.code != DownloadErrorCode.NETWORK:
                        raise
                    failure = error
                except (OSError, ValueError, HTTPException) as error:
                    if stop.is_set():
                        return None
                    failure = DownloadError(DownloadErrorCode.NETWORK, "media range transfer failed", retryable=True, action="retry")
                    failure.__cause__ = error
                except Exception:
                    if stop.is_set():
                        return None  # A read raced the coordinator's close.
                    raise
                finally:
                    if response is not None:
                        with plan.lock:
                            active.pop(id(response), None)
                        try:
                            response.close()
                        except Exception:
                            pass
                if failure is None or stop.is_set():
                    continue
                failures += 1
                stalls = 0 if segment.done > before else stalls + 1
                if stalls >= _SEGMENT_STALLS or failures >= _SEGMENT_FAILURES:
                    return failure
                # The retry resumes from this segment's own new offset.
                stop.wait(min(2.0, _SEGMENT_BACKOFF_SECONDS * (2 ** stalls)))
        return None

    def _publish(self, part: Path, destination: Path, size: int, digest: str, expected_sha256: str | None, expected_size: int | None, resumed: bool) -> DownloadResult:
        if expected_size is not None and size != expected_size:
            raise DownloadError(DownloadErrorCode.SIZE_LIMIT, "download size does not match the expected size")
        if expected_sha256 is not None and digest != expected_sha256.lower():
            raise DownloadError(DownloadErrorCode.CHECKSUM_MISMATCH, "download content hash does not match the expected hash")
        _reject_links(destination)
        try:
            os.replace(part, destination)
        except OSError as error:
            raise DownloadError(DownloadErrorCode.INVALID_DESTINATION, "atomic media publication failed") from error
        return DownloadResult(destination, size, digest, resumed)


class _SegmentRestart(Exception):
    """Internal: discard the ranged partial and restart the object."""

    segments_allowed = True


class _ValidatorChanged(_SegmentRestart):
    """The object's strong validator no longer matches the partial."""


class _RangesUnsupported(_SegmentRestart):
    """The server answered a byte range with something else."""

    segments_allowed = False


@dataclass
class _Segment:
    start: int
    end: int  # Exclusive.
    done: int = 0
    digest: Any = field(default_factory=hashlib.sha256)  # Over the committed bytes.

    @property
    def length(self) -> int:
        return self.end - self.start


@dataclass
class _SegmentPlan:
    total: int
    etag: str | None  # None only in a bounded plan.
    segments: list[_Segment]
    resumed: bool = False
    # Bounded-only server (#1166): no If-Range, and each range is validated by
    # the probed size because its ETag differs between serving nodes.
    bounded: bool = False
    reported: int = -1
    lock: Any = field(default_factory=threading.Lock, repr=False, compare=False)

    def downloaded(self) -> int:
        with self.lock:
            return sum(segment.done for segment in self.segments)


def _abort_response(response: HttpResponse) -> None:
    """Interrupt a read blocked in another thread, best effort.

    Closing an ``http.client`` response waits for the reader's buffer lock,
    i.e. for the blocked ``recv`` to return (up to the socket timeout).
    ``shutdown`` wakes a POSIX reader; Windows only wakes a reader waiting in
    its timeout ``select`` when the handle itself is closed. The reader then
    fails with an OSError and the owning worker closes the response.
    """
    raw = getattr(getattr(response.body, "fp", None), "raw", None)
    sock = getattr(raw, "_sock", None)
    if not isinstance(sock, socket.socket):
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        socket.close(sock.detach())
    except (OSError, ValueError):
        pass


def _check_segment_response(response: HttpResponse, plan: _SegmentPlan, begin: int, end: int) -> int:
    """Validate one range response; return the exclusive end it serves."""
    status = int(response.status)
    etag = _strong_etag(_header(response.headers, "etag"))
    if status == 200:
        # If-Range answers a changed object with the full new body; the same
        # validator with a full body means the server ignores ranges. A
        # bounded plan sends no If-Range, so a full body always means that.
        if plan.bounded or etag == plan.etag:
            raise _RangesUnsupported("server ignored the byte range")
        raise _ValidatorChanged("range validator changed")
    if status == 416:
        raise _ValidatorChanged("server no longer serves the recorded range")
    if status in {401, 403}:
        raise DownloadError(DownloadErrorCode.AUTH_REQUIRED, "media endpoint requires authentication", action="authenticate")
    if status == 429:
        raise DownloadError(DownloadErrorCode.RATE_LIMITED, "media endpoint rate limited", retryable=True, action="retry_later")
    if status >= 500:
        raise DownloadError(DownloadErrorCode.NETWORK, "media endpoint returned a server error", retryable=True, action="retry")
    if status != 206:
        raise DownloadError(DownloadErrorCode.SOURCE_CHANGED, f"media endpoint returned status {status}")
    if not plan.bounded and etag != plan.etag:
        raise _ValidatorChanged("range validator changed or is missing")
    encoding = _header(response.headers, "content-encoding")
    if encoding is not None and encoding.lower() != "identity":
        raise _RangesUnsupported("encoded responses cannot preserve byte ranges")
    raw = _header(response.headers, "content-range") or ""
    match = _CONTENT_RANGE.fullmatch(raw) if len(raw) <= 128 else None
    if match is None or match.group(3) == "*":
        raise _RangesUnsupported("server returned an invalid content range")
    if int(match.group(3)) != plan.total:
        raise _ValidatorChanged("object size changed")
    first, last = int(match.group(1)), int(match.group(2))
    # A server may serve a shorter range; the remainder is requested next.
    if first != begin or not first <= last < end:
        raise _RangesUnsupported("server returned another byte range")
    length = _header(response.headers, "content-length")
    if length is not None and length.strip() != str(last - first + 1):
        raise _RangesUnsupported("content length contradicts the byte range")
    return last + 1


def _hash_stream(stream: BinaryIO, digest: "hashlib._Hash", size: int, chunk_bytes: int) -> None:
    remaining = size
    while remaining:
        chunk = stream.read(min(chunk_bytes, remaining))
        if not chunk:
            raise DownloadError(DownloadErrorCode.RESUME_INVALID, "partial file ended before its recorded size")
        digest.update(chunk)
        remaining -= len(chunk)


__all__ = [
    "DownloadError",
    "DownloadErrorCode",
    "DownloadResult",
    "HttpResponse",
    "HttpTransport",
    "MediaMaterializer",
    "UrllibHttpTransport",
    "EgressPolicy",
    "PUBLIC_EGRESS",
    "is_public_address",
    "validate_http_url",
]
