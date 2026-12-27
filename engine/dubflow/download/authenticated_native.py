"""Isolated -I -S helper: only bounded stdin owns provider credentials."""
from __future__ import annotations

import http.cookiejar
from http.cookies import SimpleCookie
import hashlib
import json
from pathlib import Path
import re
import stat
import sys
import time
import types
from itertools import islice
from urllib.parse import parse_qsl, urlsplit


def scoped_cookies(provider, headers):
    domains = {"bilibili": "bilibili.com", "douyin": "douyin.com"}
    if provider not in domains or not isinstance(headers, dict) or set(headers) != {"Cookie"}:
        raise ValueError("invalid session")
    text = headers["Cookie"]
    if not isinstance(text, str) or not 0 < len(text) <= 2048 or any(ord(ch) < 32 or ord(ch) > 126 for ch in text):
        raise ValueError("invalid session size")
    parsed = SimpleCookie()
    parsed.load(text)
    if not 1 <= len(parsed) <= 64:
        raise ValueError("invalid cookie header")
    cookies = []
    for name, value in parsed.items():
        if any(value.values()):  # Domain/path/expiry always come from our provider boundary.
            raise ValueError("untrusted cookie scope")
        cookies.append(http.cookiejar.Cookie(0, name, value.value, None, False,
            "." + domains[provider], True, True, "/", True, True,
            int(time.time()) + 86400, False, None, None, {"HttpOnly": None}))
    return cookies


# ---------------------------------------------------------------- public-only egress (#490, #884)
# The SDK opens its own connections (urllib sockets, and libcurl through curl_cffi for impersonated requests), so the
# parent's resolve-time check cannot stop DNS rebinding or a redirect to a private address. Every connection this
# process makes is therefore checked against the address it actually connects to:
# - Python sockets: ``socket.connect``/``connect_ex`` refuse a non-public peer before the SYN is sent;
# - libcurl: ``CURLOPT_OPENSOCKETFUNCTION`` sees the address of every connection (redirects included) before the
#   socket exists, and refuses a non-public one: no SYN is sent. If that hook cannot be installed, every curl request
#   fails closed.
# Behind a user-configured proxy the proxy, not this process, resolves and connects to the target, so no address
# checked here binds the peer it reaches (a public proxy passes the peer check and can still reach a private target).
# Until an app-owned validating proxy exists, every operation that would use the network is refused before the SDK
# is imported (exit 9): no request, lookup or socket. The proxy is never bypassed (no proxy="" and no direct retry).
# The parent uses the same proxy_configured() test to refuse generic links before any local lookup, and its media
# transport refuses every proxied request (materializer.py), so no source path reaches a configured proxy.
# Only health_check, which makes no request, still runs behind a proxy, and the older layers stay as a second line:
# - the only non-public peers allowed are the exact (address, port) endpoints of the configured proxies;
# - every request URL and every redirect target of the SDK's urllib handler is checked by name (it must resolve here,
#   to public addresses only; a name that does not resolve fails closed), which also stops a direct or no_proxy
#   request to the proxy's own private endpoint;
# - libcurl follows redirects inside C, out of reach of that check, so impersonated requests fail closed behind a
#   proxy.
EGRESS_REFUSED = []  # set when the guard refused a connection: the process then exits with code 8 ("proxied": 9)


def _embedded_ipv4(address):
    """The IPv4 address an IPv6 form carries (mapped, 6to4, Teredo, RFC 6052 NAT64 64:ff9b::/96), else itself."""
    import ipaddress
    if isinstance(address, ipaddress.IPv6Address):
        if address in ipaddress.IPv6Network("64:ff9b::/96"):
            return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
        return address.ipv4_mapped or address.sixtofour or (address.teredo[1] if address.teredo else None) or address
    return address


def public_address(value):
    """True only for a globally routable unicast address. No exception for proxy "fake-IP" ranges (198.18.0.0/15):
    a fake-IP DNS hides the real target, which the proxy may then reach directly, private or not."""
    import ipaddress
    try:
        address = _embedded_ipv4(ipaddress.ip_address(str(value).split("%", 1)[0]))
    except ValueError:
        return False
    return bool(address.is_global and not address.is_multicast and not address.is_reserved
                and not address.is_unspecified and not address.is_loopback and not address.is_link_local)


def _normal(value):
    import ipaddress
    try:
        return str(_embedded_ipv4(ipaddress.ip_address(str(value).split("%", 1)[0])))
    except ValueError:
        return None


PROXY_KEYS = ("http", "https", "all", "ftp")


def proxy_configured(proxies=None):
    """#884 interim: the one test for "a user-configured proxy would carry source traffic".

    The helper exits 9 on it, and the parent refuses generic links on it before any local lookup, so both sides
    refuse the same configurations. The proxies are read where the SDK reads them (environment, then the Windows
    registry or macOS settings). NO_PROXY never clears it: a bypass list does not make the proxy's peer checkable.
    """
    if proxies is None:
        import urllib.request
        proxies = urllib.request.getproxies()
    return any(proxies.get(key) for key in PROXY_KEYS)


def proxy_endpoints(proxies):
    """{(address, port)} of the configured proxies, the only non-public peers this process may reach."""
    import socket
    allowed = set()
    for key, value in (proxies or {}).items():
        if key not in PROXY_KEYS or not isinstance(value, str) or not value:
            continue  # "no" and stray *_proxy variables are not proxies
        try:
            parts = urlsplit(value if "://" in value else "http://" + value)
            if not parts.hostname:
                continue
            explicit = parts.port
        except ValueError:
            continue
        port = explicit or {"https": 443, "socks5": 1080, "socks5h": 1080, "socks4": 1080, "socks4a": 1080}.get(parts.scheme, 80)
        try:
            for info in socket.getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM):
                allowed.add((_normal(info[4][0]), port))
        except OSError:
            continue
    return allowed


class EgressRefused(PermissionError):
    native_exit_code = 8


def _refuse(where):
    EGRESS_REFUSED.append(where)
    return EgressRefused(13, "connection to a non-public network address refused")


class ProxiedEgressRefused(EgressRefused):
    """#884 interim: a user-configured proxy would resolve and reach the target itself; its peer cannot be bound."""
    native_exit_code = 9


def _refuse_proxied():
    # The message never names the proxy: its URL can carry user:password.
    EGRESS_REFUSED.append("proxied")
    return ProxiedEgressRefused(13, "a configured proxy would reach the target itself; its peer cannot be validated")


_TARGET_CHECK = []  # behind a proxy: the check every SDK request URL and redirect target must pass


def install_egress_guard(allowed=(), *, proxied=None, public=None, resolve=None):
    """Patch this process so no connection reaches a non-public peer. ``allowed`` are the proxy endpoints; when there
    are any, request targets are checked by name and libcurl fails closed. ``public``/``resolve`` are test seams."""
    import socket
    is_public = public or public_address
    lookup = resolve or (lambda host, port: [info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)])
    allowed = {(_normal(a), int(p)) for a, p in allowed}
    proxied = bool(allowed) if proxied is None else bool(proxied)

    def permitted(host, port):
        return is_public(host) or (_normal(host), int(port)) in allowed

    def check_target(url):
        """Behind a proxy: the target name must resolve here, to public addresses only (never a proxy endpoint)."""
        try:
            parts = urlsplit(str(url))
            host = (parts.hostname or "").strip("[]")
            port = parts.port or (443 if parts.scheme == "https" else 80)
            answers = [host] if _normal(host) is not None else list(lookup(host, port))
        except (OSError, UnicodeError, ValueError):
            answers = []
        if not host or not answers or not all(is_public(answer) for answer in answers):
            raise _refuse("target")

    if proxied:
        _TARGET_CHECK[:] = [check_target]

    original_connect, original_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def resolved(sock, address):
        if sock.family not in (socket.AF_INET, socket.AF_INET6) or not isinstance(address, tuple) or len(address) < 2:
            return address
        host, port = address[0], address[1]
        if _normal(host) is None:  # a name: resolve once here and connect to the checked address
            infos = socket.getaddrinfo(host, port, sock.family, socket.SOCK_STREAM)
            if not infos or not all(permitted(info[4][0], port) for info in infos):
                raise _refuse("socket")
            return (infos[0][4][0], port, *address[2:])
        if not permitted(host, port):
            raise _refuse("socket")
        return address

    def connect(sock, address):
        return original_connect(sock, resolved(sock, address))

    def connect_ex(sock, address):
        return original_connect_ex(sock, resolved(sock, address))

    socket.socket.connect, socket.socket.connect_ex = connect, connect_ex
    _guard_curl(permitted, proxied=proxied)


def guard_sdk_targets():
    """Behind a proxy: check every request the SDK sends and every redirect its urllib handler follows. Without a
    proxy nothing is patched (the peer check covers it). An SDK without these hooks fails closed behind a proxy."""
    if not _TARGET_CHECK:
        return
    check = _TARGET_CHECK[0]
    try:
        import yt_dlp.networking._urllib as networking_urllib
        import yt_dlp.networking.common as networking_common
        networking_common.RequestDirector.send, networking_urllib.RedirectHandler.redirect_request  # noqa: B018
    except (ImportError, AttributeError):
        raise _refuse("target-unguarded") from None
    director = networking_common.RequestDirector
    original_send = director.send

    def send(self, request):
        check(request.url)
        return original_send(self, request)

    director.send = send
    redirect = networking_urllib.RedirectHandler
    original_redirect = redirect.redirect_request

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check(newurl)
        return original_redirect(self, req, fp, code, msg, headers, newurl)

    redirect.redirect_request = redirect_request


_CURL_HOOK = []  # keeps the C callback alive for the life of the process


def _guard_curl(permitted, *, proxied=False):
    import socket
    import struct
    import sys
    try:
        from curl_cffi import Curl, CurlOpt
        from curl_cffi._wrapper import ffi, lib
    except ImportError:
        return  # no impersonation runtime: the SDK only has socket-based handlers
    # curl_socket_t is SOCKET (pointer-sized, ~0 = bad) on Windows and int (-1 = bad) elsewhere
    socket_type, bad = ("uintptr_t", (1 << (8 * ffi.sizeof("void *"))) - 1) if sys.platform == "win32" else ("int", -1)
    try:
        if proxied:
            raise RuntimeError("behind a proxy libcurl redirects are not target-checked")

        @ffi.callback(socket_type + "(void *, int, void *)", error=bad)
        def opensocket(_clientp, _purpose, address):
            # struct curl_sockaddr { int family; int socktype; int protocol; unsigned int addrlen; struct sockaddr addr; }
            try:
                family, socktype, protocol, length = struct.unpack("=iiiI", ffi.buffer(ffi.cast("char *", address), 16))
                raw = bytes(ffi.buffer(ffi.cast("char *", address) + 16, min(int(length), 128)))
                port = int.from_bytes(raw[2:4], "big")
                if family == socket.AF_INET:
                    host = socket.inet_ntop(socket.AF_INET, raw[4:8])
                elif family == socket.AF_INET6:
                    host = socket.inet_ntop(socket.AF_INET6, raw[8:24])
                else:
                    host = None
                if host is not None and permitted(host, port):
                    return socket.socket(family, socktype, protocol).detach()
            except Exception:
                pass
            _refuse("curl")
            return bad  # CURL_SOCKET_BAD: libcurl never connects
        _CURL_HOOK.append(opensocket)
        option = CurlOpt.OPENSOCKETFUNCTION
    except Exception:
        _CURL_HOOK.clear()
        option = None

    original_init, original_reset, original_perform = Curl.__init__, Curl.reset, Curl.perform

    def hook(curl):
        handle = getattr(curl, "_curl", None)
        if not _CURL_HOOK or option is None or handle is None or lib._curl_easy_setopt(handle, option, _CURL_HOOK[0]) != 0:
            curl._dubflow_unguarded = True
        else:
            curl._dubflow_unguarded = False

    def init(curl, *args, **kwargs):
        original_init(curl, *args, **kwargs)
        hook(curl)

    def reset(curl):
        original_reset(curl)
        hook(curl)

    def perform(curl, *args, **kwargs):
        if getattr(curl, "_dubflow_unguarded", True):
            raise _refuse("curl-proxied" if proxied else "curl-unguarded")
        return original_perform(curl, *args, **kwargs)

    Curl.__init__, Curl.reset, Curl.perform = init, reset, perform


# Deno by the absolute path the parent verified (ADR-0040); otherwise no JS runtime.
JS_RUNTIMES = {}


def downloader_options():
    class QuietLogger:
        def debug(self, message): pass
        def warning(self, message): pass
        def error(self, message): pass

    # Programmatic options never load CLI config. No generic custom headers,
    # disk cookie file, system JS runtime or mutable helper downloads; EJS
    # comes from the pinned yt-dlp-ejs package, never a remote component.
    return {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True,
            "cachedir": False, "js_runtimes": dict(JS_RUNTIMES), "remote_components": [], "logger": QuietLogger(),
            "socket_timeout": 30, "retries": 0, "extractor_retries": 0}


def provider_request(request):
    provider = request.get("provider_id")
    if provider not in {"bilibili", "douyin", "generic"}:
        raise ValueError("invalid provider")
    if provider == "generic":
        # Public generic extraction gets no cookie/session capability, even
        # when the helper is invoked without its normal parent transport.
        if not isinstance(request.get("headers", {}), dict) or request.get("headers"):
            raise ValueError("generic credentials are not supported")
        return provider, public_url(request.get("url")), []
    cookies = scoped_cookies(provider, request.get("headers")) if request.get("headers") else []
    url = request.get("url")
    if not isinstance(url, str) or not 0 < len(url) <= 1024 or any(ord(ch) < 33 for ch in url):
        raise ValueError("invalid provider URL")
    parts = urlsplit(url)
    domain = {"bilibili": "bilibili.com", "douyin": "douyin.com"}[provider]
    if parts.scheme != "https" or parts.username is not None or parts.password is not None or parts.port not in {None, 443} or not (parts.hostname == domain or (parts.hostname or "").endswith("." + domain)):
        raise ValueError("foreign provider URL")

    return provider, url, cookies


def public_url(value):
    if not isinstance(value, str) or not 0 < len(value) <= 4096 or any(ord(ch) < 33 or ord(ch) == 127 for ch in value):
        raise ValueError("invalid public URL")
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None or parts.password is not None:
        raise ValueError("invalid public URL")
    parts.port  # Validate malformed/out-of-range ports before SDK network I/O.
    return value


def inspect(request, youtube_dl):
    provider, url, cookies = provider_request(request)
    with youtube_dl(downloader_options()) as downloader:
        for cookie in cookies:
            downloader.cookiejar.set_cookie(cookie)
        try:
            raw = downloader.extract_info(url, download=False)
        except Exception as error:
            # Bilibili renders video pages client-side behind risk control, so
            # the SDK page extractor can fail while the public JSON API works.
            if provider != "bilibili":
                raise
            raw = bilibili_api_metadata(downloader, url, error)
        if not isinstance(raw, dict) or raw.get("_type") in {"playlist", "multi_video"}:
            raise ValueError("unexpected provider metadata")
        return public_metadata(raw, generic=provider == "generic")


class ProviderError(Exception):
    def __init__(self, message, native_exit_code):
        super().__init__(message)
        self.native_exit_code = native_exit_code


BILIBILI_API = "https://api.bilibili.com"
_BVID = re.compile(r"/video/(BV[0-9A-Za-z]{10})")


def bilibili_api_json(downloader, path, query, *, expect=dict):
    from urllib.parse import urlencode
    from yt_dlp.networking import Request
    request = Request(f"{BILIBILI_API}{path}?{urlencode(query)}",
                      headers={"Referer": "https://www.bilibili.com/", "Origin": "https://www.bilibili.com"})
    from yt_dlp.networking.exceptions import HTTPError
    try:
        with downloader.urlopen(request) as response:
            data = response.read(4 * 1024 * 1024 + 1)
    except HTTPError as error:
        if error.status in {412, 429}:
            raise ProviderError("Bilibili API rate limited", 3) from None
        if error.status == 404:
            raise ProviderError("Bilibili video not found", 4) from None
        raise
    if len(data) > 4 * 1024 * 1024:
        raise ValueError("Bilibili API response exceeded budget")
    try:
        document = json.loads(data)
    except ValueError:
        # Risk control answers bursts with an HTML page instead of JSON.
        raise ProviderError("Bilibili API rate limited", 3) from None
    code = document.get("code") if isinstance(document, dict) else None
    if code == 0 and isinstance(document.get("data"), expect):
        return document["data"]
    if code in {-404, 62002, 62004, 62012}:
        raise ProviderError("Bilibili video not found or unavailable", 4)
    if code in {-101, -403, 87007, 87008}:
        raise ProviderError("Bilibili video requires login", 2)
    if code in {-412, -509, -799}:
        raise ProviderError("Bilibili API rate limited", 3)
    raise ValueError("unexpected Bilibili API response")


def bilibili_page_state(downloader, bvid):
    """videoData of the server-rendered international page, or None.

    `/video/<bvid>/` is now a client-rendered shell, but `/zh-Hans/video/<bvid>/`
    still embeds the initial state the web player starts from."""
    from yt_dlp.networking import Request
    # Chinese page and language: the default English locale machine-translates titles.
    request = Request(f"https://www.bilibili.com/zh-Hans/video/{bvid}/",
                      headers={"Referer": "https://www.bilibili.com/", "Accept-Language": "zh-CN,zh;q=0.9"})
    try:
        with downloader.urlopen(request) as response:
            data = response.read(8 * 1024 * 1024 + 1)
    except Exception:
        return None
    if len(data) > 8 * 1024 * 1024:
        return None
    text = data.decode("utf-8", "replace")
    marker = text.find("window.__INITIAL_STATE__=")
    if marker < 0:
        return None
    try:
        state, _ = json.JSONDecoder().raw_decode(text, marker + len("window.__INITIAL_STATE__="))
    except ValueError:
        return None
    video = state.get("videoData") if isinstance(state, dict) else None
    return video if isinstance(video, dict) and video.get("bvid") == bvid else None


def bilibili_view(downloader, bvid):
    """Video metadata. Risk control answers the view API with an HTML 412
    page while the page list, the play URLs and the server-rendered page
    still answer, so fall back to those before reporting a rate limit."""
    try:
        return bilibili_api_json(downloader, "/x/web-interface/view", {"bvid": bvid})
    except ProviderError as error:
        if error.native_exit_code != 3:
            raise
        limited = error
    view = bilibili_page_state(downloader, bvid)
    if view is not None:
        return view
    pages = bilibili_api_json(downloader, "/x/player/pagelist", {"bvid": bvid}, expect=list)
    first = pages[0] if pages and isinstance(pages[0], dict) else None
    if first is None:
        raise limited
    return {"bvid": bvid, "cid": first.get("cid"), "duration": first.get("duration"), "pages": pages}


def bilibili_api_metadata(downloader, url, original_error):
    parts = urlsplit(url)
    match = _BVID.search(parts.path)
    if match is None:
        raise original_error
    bvid = match.group(1)
    page = 1
    for key, value in parse_qsl(parts.query):
        if key == "p" and value.isdigit() and 1 <= int(value) <= 10000:
            page = int(value)
    view = bilibili_view(downloader, bvid)
    pages = view.get("pages") if isinstance(view.get("pages"), list) else []
    selected = next((item for item in pages if isinstance(item, dict) and item.get("page") == page), None)
    if selected is None:
        if page != 1 or not isinstance(view.get("cid"), int):
            raise ProviderError("Bilibili part not found", 4)
        selected = {"cid": view["cid"], "duration": view.get("duration")}
    cid = selected.get("cid")
    if not isinstance(cid, int):
        raise ValueError("Bilibili part has no cid")
    formats = []
    # DASH (fnval=16) gives split video/audio; html5 progressive MP4 is the
    # complete audio/video fallback that works without a session. With 4K
    # (fnval 128, fourk=1) and qn=120 the list holds every SDR quality the
    # session may play: 480p anonymous, 1080p logged in, 1080P+ and 4K for a
    # 大会员 account. HDR/Dolby Vision (64/512) and AV1 (2048) stay out.
    dash = bilibili_api_json(downloader, "/x/player/playurl", {"bvid": bvid, "cid": cid, "qn": 120, "fnval": 144, "fourk": 1})
    for value in ((dash.get("dash") or {}).get("video") or [])[:64]:
        if isinstance(value, dict) and isinstance(value.get("baseUrl"), str):
            formats.append({"format_id": f"dash-v{value.get('id')}-{value.get('codecid')}", "url": value["baseUrl"],
                            "width": value.get("width"), "height": value.get("height"), "vcodec": value.get("codecs") or "avc1",
                            "acodec": "none", "ext": "mp4", "protocol": "https", "tbr": (value.get("bandwidth") or 0) / 1000})
    for value in ((dash.get("dash") or {}).get("audio") or [])[:32]:
        if isinstance(value, dict) and isinstance(value.get("baseUrl"), str):
            formats.append({"format_id": f"dash-a{value.get('id')}", "url": value["baseUrl"], "vcodec": "none",
                            "acodec": value.get("codecs") or "mp4a", "ext": "m4a", "protocol": "https",
                            "abr": (value.get("bandwidth") or 0) / 1000})
    progressive = bilibili_api_json(downloader, "/x/player/playurl", {"bvid": bvid, "cid": cid, "qn": 16, "fnval": 1, "platform": "html5"})
    for value in (progressive.get("durl") or [])[:4]:
        if isinstance(value, dict) and isinstance(value.get("url"), str):
            formats.append({"format_id": "html5-mp4", "url": value["url"], "vcodec": "avc1", "acodec": "mp4a",
                            "ext": "mp4", "protocol": "https", "height": 360})
    if not formats:
        raise ProviderError("Bilibili returned no playable format", 4)
    # Only the page list answered: its part name is the best title there is.
    title = view.get("title") or selected.get("part") or bvid
    if view.get("title") and len(pages) > 1 and isinstance(selected.get("part"), str) and selected["part"]:
        title = f"{title} - {selected['part']}"
    return {"id": bvid if page == 1 else f"{bvid}_p{page}", "title": title, "description": view.get("desc"),
            "duration": selected.get("duration") or view.get("duration"), "formats": formats, "subtitles": {}}


def douyin_creator_page(request, youtube_dl):
    if set(request) != {"schema_version", "operation", "provider_id", "url", "position", "page_size", "headers", "douyin_modules"}:
        raise ValueError("invalid Douyin creator request schema")
    # Fixed provider modules, verified bytes executed from memory. No import
    # path supplied by stdin can grant code execution or system dependencies.
    pins = request.get("douyin_modules")
    if not isinstance(pins, dict) or set(pins) != {"creator", "signature"}:
        raise NotImplementedError("missing owned Douyin provider pins")
    modules = {}
    for key, filename in {"creator": "creator_native.py", "signature": "request_signature.py"}.items():
        pin = pins[key]
        if not isinstance(pin, str) or not re.fullmatch(r"[0-9a-f]{64}", pin):
            raise NotImplementedError("invalid owned Douyin provider pins")
        path = Path(__file__).absolute().parent / "douyin" / filename
        for candidate in (path, *path.parents):
            info = candidate.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
                raise NotImplementedError("linked owned Douyin provider module")
        before = path.stat()
        with path.open("rb") as stream:
            data = stream.read(1024 * 1024 + 1)
        after = path.stat()
        if (not data or len(data) > 1024 * 1024 or hashlib.sha256(data).hexdigest() != pin
                or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)):
            raise NotImplementedError("owned Douyin provider module changed")
        module = types.ModuleType("dubflow_pinned_douyin_" + key)
        exec(compile(data, str(path), "exec"), module.__dict__)
        modules[key] = module
    provider, url, cookies = provider_request(request)
    if provider != "douyin":
        raise ValueError("Douyin creator operation requires its provider")
    with youtube_dl(downloader_options()) as downloader:
        for cookie in cookies:
            downloader.cookiejar.set_cookie(cookie)
        return modules["creator"].fetch_page(downloader, url, position=request.get("position"),
            page_size=request.get("page_size"), signer=modules["signature"].ABogus)


def enumerate_page(request, youtube_dl):
    provider, url, cookies = provider_request(request)
    offset, page_size = request.get("offset"), request.get("page_size")
    if type(offset) is not int or not 0 <= offset < 10000 or type(page_size) is not int or not 1 <= page_size <= 100:
        raise ValueError("invalid enumeration bounds")
    # This pinned SDK has no Douyin creator extractor. Do not allow GenericIE
    # to scrape a login page and present it as an empty completed channel.
    if provider == "douyin":
        raise NotImplementedError("unsupported creator extractor")
    if provider == "bilibili":
        parts = urlsplit(url)
        if parts.hostname != "space.bilibili.com" or parts.query or parts.fragment:
            raise ValueError("invalid creator URL")
        path = parts.path.strip("/").split("/")
        if len(path) != 2 or not path[0].isascii() or not path[0].isdigit() or path[1] != "video":
            raise ValueError("invalid creator URL")
    size = min(page_size, 10000 - offset)
    options = downloader_options()
    options.update(noplaylist=False, extract_flat="in_playlist", lazy_playlist=True,
                   playlist_items=f"{offset + 1}:{offset + size + 1}")
    with youtube_dl(options) as downloader:
        for cookie in cookies:
            downloader.cookiejar.set_cookie(cookie)
        raw = downloader.extract_info(url, download=False)
        if not isinstance(raw, dict) or raw.get("_type") != "playlist":
            raise ValueError("unexpected creator metadata")
        values = raw.get("entries")
        if not hasattr(values, "__iter__") or isinstance(values, (dict, str, bytes)):
            raise ValueError("invalid creator entries")
        # SDK is explicitly lazy. Consume only the selected page + lookahead,
        # even if a changed provider yields an unbounded iterable.
        entries = list(islice(iter(values), size + 1))
        public = []
        for entry in entries[:size]:
            if entry is None:
                public.append(None)
                continue
            if not isinstance(entry, dict):
                public.append({"invalid": True})
                continue
            if provider == "generic" and entry.get("_type") in {"playlist", "multi_video"}:
                public.append({"invalid": True})
                continue
            item = {}
            fields = [("id", 512), ("title", 1024), ("availability", 64)]
            if provider == "generic":
                fields += [("ie_key", 128), ("extractor_key", 128), ("url", 4096), ("webpage_url", 4096)]
            for key, bound in fields:
                value = entry.get(key)
                if value is not None:
                    if (not isinstance(value, str) or not value or len(value) > bound
                            or any(ord(ch) < 32 or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF for ch in value)):
                        item = {"invalid": True}
                        break
                    item[key] = value
            public.append(item)
        return {"schema_version": 1, "offset": offset, "entries": public,
                "has_more": len(entries) > size}


def public_metadata(raw, *, generic=False):
    # Preserve only fields used by provider mapping; never return Cookie,
    # Authorization, request headers or a serializable credential jar.
    result = {key: raw[key] for key in ("id", "title", "description", "duration") if key in raw}
    if generic:
        result.update({key: raw[key] for key in ("extractor_key", "webpage_url", "url", "ext", "protocol", "vcodec", "acodec", "filesize") if key in raw})
    formats = []
    values = raw.get("formats", [])
    if not isinstance(values, list) or len(values) > 256:
        raise ValueError("invalid formats")
    for value in values:
        if not isinstance(value, dict):
            raise ValueError("invalid format")
    # HDR and Dolby Vision streams (Bilibili 125/126 for a 大会员 session, YouTube HDR) often have the most pixels or the
    # highest bit rate, so the highest-resolution choice would pick them; the pipeline has no tone mapping and they come
    # out washed out. They are left out whenever an SDR video stream of the same video is there.
    standard = [value for value in values if value.get("dynamic_range") in (None, "SDR")]
    if any(value.get("vcodec") not in (None, "none") for value in standard):
        values = standard
    for value in values:
        formats.append({key: value[key] for key in ("format_id", "url", "width", "height", "vcodec", "acodec", "ext", "protocol", "tbr", "abr") if key in value})
    result["formats"] = formats
    subtitles = raw.get("subtitles", {})
    if not isinstance(subtitles, dict) or len(subtitles) > 256:
        raise ValueError("invalid subtitles")
    result["subtitles"] = {}
    for language, values in subtitles.items():
        if not isinstance(language, str) or not isinstance(values, list) or len(values) > 16:
            raise ValueError("invalid subtitle candidates")
        result["subtitles"][language] = [{key: value[key] for key in ("url", "ext") if key in value} for value in values if isinstance(value, dict)]
    encoded = json.dumps(result, ensure_ascii=True)
    if len(encoded) > 4 * 1024 * 1024:
        raise ValueError("metadata exceeded budget")
    return result


def failure_exit_code(error):
    if EGRESS_REFUSED:
        return 9 if EGRESS_REFUSED[0] == "proxied" else 8
    # 9 is left out on purpose: only the proxy refusal above may produce it, never an SDK error that carries it.
    native_code = getattr(error, "native_exit_code", None)
    if type(native_code) is int and native_code in {2, 3, 4, 5, 6, 7, 8}:
        return native_code
    if isinstance(error, NotImplementedError):
        return 7
    # DownloadError keeps exc_info; ExtractorError uses cause in addition to
    # Python's exception chaining. Prefer an actual HTTP status to diagnostics.
    # Server errors are transient: retry as NETWORK, never NOT_FOUND.
    codes = {401: 2, 403: 2, 404: 4, 410: 4, 429: 3, 500: 6, 502: 6, 503: 6, 504: 6}
    pending, seen, messages = [error], set(), []
    for _ in range(16):
        if not pending:
            break
        current = pending.pop(0)
        if not isinstance(current, BaseException) or id(current) in seen:
            continue
        seen.add(id(current))
        status = getattr(current, "status", None)
        if isinstance(status, int) and status in codes:
            return codes[status]
        messages.append(str(current)[:4096].lower())
        exc_info = getattr(current, "exc_info", None)
        pending.extend(value for value in (getattr(current, "__cause__", None), getattr(current, "cause", None),
            exc_info[1] if isinstance(exc_info, tuple) and len(exc_info) == 3 else None,
            getattr(current, "__context__", None)) if isinstance(value, BaseException) and id(value) not in seen)
    # Raw errors can contain cookie/token URLs. Inspect only bounded text and
    # return a code; never include any of these messages in stdout.
    text = "\n".join(messages)
    match = re.search(r"\bhttp(?:\s*error)?\s*:?\s*(401|403|404|410|429|500|502|503|504)\b", text)
    if match:
        return codes[int(match[1])]
    if "not a bot" in text:
        # YouTube's robot check, answered to a connection that asked too much. Its text speaks of signing in and
        # cookies, but it is a limit to respect, not a video that needs an account.
        return 3
    if any(value in text for value in ("login", "private", "cookie", "auth", "challenge", "forbidden")):
        return 2
    if "429" in text or "too many" in text:
        return 3
    if any(value in text for value in ("not found", "unavailable", "does not exist", "has been removed", "deleted")):
        return 4
    if "unsupported url" in text:
        return 7
    if any(value in text for value in ("timed out", "timeout", "connection reset", "connection refused",
            "name resolution", "getaddrinfo failed", "name or service not known", "ssl", "certificate verify failed")):
        return 6
    # Extractor regressions ("unable to extract" / "please report this issue")
    # and other unclassified failures require repair, not a network retry.
    return 5


def _impersonation_available():
    try:
        import curl_cffi  # noqa: F401 - TikTok and similar sites need browser impersonation.
        return True
    except ImportError:
        return False


def main():
    try:
        payload = sys.stdin.buffer.read(4097)
        if len(payload) > 4096:
            return 2
        request = json.loads(payload)
        if not isinstance(request, dict) or type(request.get("schema_version")) is not int or request["schema_version"] != 1 or len(sys.argv) not in (2, 4):
            return 2
        operation = request.get("operation", "inspect")
        if operation not in {"inspect", "health_check", "enumerate", "douyin_creator"}:
            return 2
        if operation == "health_check" and set(request) != {"schema_version", "operation"}:
            return 2
        sys.path.insert(0, sys.argv[1])  # Parent verified the whole SDK archive hash.
        if len(sys.argv) == 4:
            # Parent verified every extension file against the signed inventory.
            sys.path.insert(1, sys.argv[2])
            JS_RUNTIMES["deno"] = {"path": sys.argv[3]}
        # Before the SDK is imported: every connection it makes is checked against its actual peer (#884). The SDK
        # takes its proxies from the same place (no "proxy" option is ever passed).
        import urllib.request
        proxies = urllib.request.getproxies()
        proxied = proxy_configured(proxies)
        if proxied and operation != "health_check":
            # The proxy, not this process, resolves and connects to the target, so no answer checked here binds the
            # peer it reaches. Refuse before the SDK is imported: no request, lookup or socket. Never bypass the proxy.
            # health_check is the only exception because it makes no request; a new operation is refused by default.
            raise _refuse_proxied()
        install_egress_guard(proxy_endpoints(proxies), proxied=proxied)
        import yt_dlp
        guard_sdk_targets()
        from yt_dlp.globals import plugin_dirs
        plugin_dirs.value = []
        if operation == "health_check":
            from yt_dlp.version import __version__
            with yt_dlp.YoutubeDL(downloader_options()) as downloader:
                if list(downloader.cookiejar):
                    raise ValueError("unexpected health check cookies")
                result = {"schema_version": 1, "sdk_version": __version__,
                          "python_version": ".".join(map(str, sys.version_info[:3])),
                          "python_executable": sys.executable, "python_prefix": sys.prefix,
                          "python_base_prefix": sys.base_prefix, "import_roots": list(sys.path),
                          "isolated": bool(sys.flags.isolated), "no_site": bool(sys.flags.no_site),
                          "impersonation": _impersonation_available(), "js_runtime": "deno" if JS_RUNTIMES else None}
        elif operation == "enumerate":
            result = enumerate_page(request, yt_dlp.YoutubeDL)
        elif operation == "douyin_creator":
            result = douyin_creator_page(request, yt_dlp.YoutubeDL)
        else:
            result = inspect(request, yt_dlp.YoutubeDL)
        sys.stdout.write(json.dumps(result, ensure_ascii=True))
        return 0
    except Exception as error:
        code = failure_exit_code(error)
        _describe_failure(error)
        return code


def _describe_failure(error):
    """One bounded stderr line per chained error for the parent's local error log.

    URL queries are cut and messages that mention credentials are dropped; stdout stays metadata only.
    """
    try:
        seen, current = set(), error
        for _ in range(6):
            if not isinstance(current, BaseException) or id(current) in seen:
                break
            seen.add(id(current))
            message = re.sub(r"(https?://[^\s?#'\"]+)[?#][^\s'\"]*", r"\1?<query>", str(current))[:400]
            if re.search(r"cookie|authorization|token|sessdata|bili_jct", message, re.IGNORECASE):
                message = "<message mentions credentials>"
            sys.stderr.write(f"{type(current).__name__}: {' '.join(message.split())}\n")
            exc_info = getattr(current, "exc_info", None)
            current = (current.__cause__ or getattr(current, "cause", None)
                       or (exc_info[1] if isinstance(exc_info, tuple) and len(exc_info) == 3 else None) or current.__context__)
        sys.stderr.flush()
    except Exception:
        pass


if __name__ == "__main__":
    raise SystemExit(main())
