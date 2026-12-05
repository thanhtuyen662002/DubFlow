r"""Reference photos from a product page (ADR-0065, #1111): downloads from the image CDN allowlist only.

"Lưu sản phẩm vào dự án" in Nguồn sản phẩm (the Affiliate Hub) lists the photos the product page shows. The ones the
user keeps are downloaded here, one at a time, into a staging folder the host made inside the project. The host then
checks each file again (format by its first bytes, size in pixels, at most 20 MB) before it joins ``reference\``
(``product_match.rs``), so this module is the first of two checks, not the only one.

- Only ``https`` links on :data:`project.MEDIA_HOSTS` (Shopee, TikTok and Alibaba image CDNs). A redirect must stay on
  that list, at most :data:`MAX_REDIRECTS` times.
- No cookies, no referrer, no login, no proxy credentials of the page: a plain GET asking for still images.
- At most :data:`MAX_BYTES` per photo (``Content-Length`` first, then the bytes read), :data:`TIMEOUT_S` per photo,
  at most :data:`MAX_PHOTOS` photos per call.
- Only JPEG, PNG, WebP or BMP by the first bytes; anything else (an HTML error page, AVIF, GIF, SVG) is refused.

Intro videos (#1112). "Lấy từ khóa & video từ trang" on a 1688 / Taobao page lists the videos the page shows; the
ones the user keeps come here with ``--kind video``. A Shopee product page's own video and buyers' review videos
(#1160) come the same way. Only https links on :data:`VIDEO_HOSTS` (``*.alicdn.com``, ``cloud.video.taobao.com``, and
Shopee's ``*.vod.susercontent.com``, ``cvf.shopee.vn``, ``*.vod.shopee.com``); the host also checks each link against
its page's own servers. Redirects are kept on that list, at most :data:`MAX_VIDEO_BYTES` and :data:`VIDEO_TIMEOUT_S`
each, at most :data:`MAX_VIDEOS` per call, and only MP4/MOV (``ftyp``) or WebM (EBML) by the first bytes.

Run as ``python -m engine.dubflow.product.images [--kind image|video] --out <staging folder> <url>...``: the files become
``<staging>/01.img``, ``02.img``… (``01.vid``… for videos) and one JSON line on stdout says, per link, the file or the
error (in Vietnamese).
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .project import MEDIA_HOSTS, allowed_url

MAX_PHOTOS = 10
MAX_BYTES = 20 * 1024 * 1024
TIMEOUT_S = 20.0
MAX_REDIRECTS = 3
CHUNK = 256 * 1024
#: The image formats the reference set accepts (``product_match.rs::image_info``); no AVIF: it is never asked for.
ACCEPT = "image/webp,image/jpeg,image/png,image/bmp;q=0.9,*/*;q=0.1"
#: 1688 / Taobao intro videos (``product_footage.rs::VIDEO_HOSTS``) and Shopee's product and review videos
#: (``product_footage.rs::SHOPEE_VIDEO_HOSTS``).
VIDEO_HOSTS = ("*.alicdn.com", "cloud.video.taobao.com", "*.vod.susercontent.com", "cvf.shopee.vn", "*.vod.shopee.com")
MAX_VIDEOS = 5
MAX_VIDEO_BYTES = 300 * 1024 * 1024
VIDEO_TIMEOUT_S = 120.0
VIDEO_ACCEPT = "video/mp4,video/webm;q=0.9,*/*;q=0.1"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


class ImageFetchError(Exception):
    """A photo or video that was not downloaded; the message is shown to the user as is."""


def media_url(value: Any) -> str | None:
    """``value`` when it is an https link on the image CDN allowlist, else None (also for ``""``)."""
    found = allowed_url(value, MEDIA_HOSTS)
    return found or None


def video_url(value: Any) -> str | None:
    """``value`` when it is an https link on the intro video allowlist, else None (also for ``""``)."""
    found = allowed_url(value, VIDEO_HOSTS)
    return found or None


def video_kind(head: bytes) -> str | None:
    """The container by the first bytes: ``mp4`` or ``mov`` (an ISO ``ftyp`` box) or ``webm`` (EBML); else None."""
    if head[4:8] == b"ftyp":
        return "mov" if head[8:12] == b"qt  " else "mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm"
    return None


def image_kind(head: bytes) -> str | None:
    """The format by the first bytes: ``jpg``, ``png``, ``webp`` or ``bmp``; None for anything else."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith(b"BM") and len(head) >= 26:
        return "bmp"
    return None


class _AllowedRedirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to another link on ``hosts``, at most MAX_REDIRECTS times."""

    max_redirections = MAX_REDIRECTS
    max_repeats = MAX_REDIRECTS

    def __init__(self, hosts: tuple[str, ...] = MEDIA_HOSTS, what: str = "Ảnh") -> None:
        super().__init__()
        self._hosts = hosts
        self._what = what

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001 - urllib's signature
        if not allowed_url(newurl, self._hosts):
            raise ImageFetchError(f"{self._what} chuyển hướng sang máy chủ ngoài danh sách cho phép")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener(hosts: tuple[str, ...] = MEDIA_HOSTS, what: str = "Ảnh") -> urllib.request.OpenerDirector:
    """https only, no cookie jar, redirects checked; system proxy settings still apply."""
    opener = urllib.request.OpenerDirector()
    for handler in (urllib.request.ProxyHandler(), urllib.request.HTTPSHandler(context=ssl.create_default_context()),
                    urllib.request.HTTPDefaultErrorHandler(), _AllowedRedirects(hosts, what), urllib.request.HTTPErrorProcessor()):
        opener.add_handler(handler)
    return opener


Open = Callable[[urllib.request.Request, float], Any]


def fetch(url: str, target: Path, *, open_url: Open | None = None, timeout: float | None = None, video: bool = False) -> str:
    """Download one photo (or, with ``video``, one intro video) to ``target``; returns its format.

    Raises ImageFetchError with the reason; nothing is left at ``target`` then.
    """
    hosts, what = (VIDEO_HOSTS, "Video") if video else (MEDIA_HOSTS, "Ảnh")
    limit = MAX_VIDEO_BYTES if video else MAX_BYTES
    too_big = f"{what} quá lớn (tối đa {limit // (1024 * 1024)} MB)"
    link = video_url(url) if video else media_url(url)
    if link is None:
        raise ImageFetchError("Link video không thuộc máy chủ video được phép (alicdn.com, cloud.video.taobao.com, Shopee; chỉ https)" if video
                              else "Link ảnh không thuộc máy chủ ảnh Shopee/TikTok/Alibaba được phép (chỉ https)")
    request = urllib.request.Request(link, headers={"Accept": VIDEO_ACCEPT if video else ACCEPT, "User-Agent": USER_AGENT}, method="GET")
    partial = target.with_name(target.name + ".partial")
    opener = open_url or (lambda request, timeout: _opener(hosts, what).open(request, timeout=timeout))
    try:
        with opener(request, timeout if timeout is not None else (VIDEO_TIMEOUT_S if video else TIMEOUT_S)) as response:
            final = response.geturl() if hasattr(response, "geturl") else link
            if not allowed_url(final, hosts):
                raise ImageFetchError(f"{what} chuyển hướng sang máy chủ ngoài danh sách cho phép")
            length = response.headers.get("Content-Length") if response.headers else None
            if length and length.strip().isdigit() and int(length) > limit:
                raise ImageFetchError(too_big)
            size = 0
            kind: str | None = None
            with open(partial, "wb") as out:
                while True:
                    chunk = response.read(CHUNK)
                    if not chunk:
                        break
                    if kind is None:
                        kind = video_kind(chunk[:32]) if video else image_kind(chunk[:32])
                        if kind is None:
                            raise ImageFetchError("Không phải video MP4, MOV hoặc WebM" if video else "Không phải ảnh JPEG, PNG, WebP hoặc BMP")
                    size += len(chunk)
                    if size > limit:
                        raise ImageFetchError(too_big)
                    out.write(chunk)
            if kind is None:
                raise ImageFetchError(f"Máy chủ trả về {what.lower()} rỗng")
        os.replace(partial, target)
        return kind
    except ImageFetchError:
        raise
    except urllib.error.HTTPError as error:
        raise ImageFetchError(f"Máy chủ {what.lower()} từ chối (HTTP {error.code})") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        reason = getattr(error, "reason", error)
        raise ImageFetchError(f"Không tải được {what.lower()}: {str(reason)[:120]}") from None
    finally:
        if partial.exists():
            try:
                partial.unlink()
            except OSError:
                pass


def fetch_all(urls: list[str], out: Path, *, open_url: Open | None = None, video: bool = False) -> list[dict[str, str]]:
    """Each link to ``out/NN.img`` (``NN.vid``) in order; a failed one never stops the others."""
    results: list[dict[str, str]] = []
    for index, url in enumerate(urls[:MAX_VIDEOS if video else MAX_PHOTOS], start=1):
        name = f"{index:02d}.{'vid' if video else 'img'}"
        try:
            fetch(url, out / name, open_url=open_url, video=video)
            results.append({"url": url, "file": name, "error": ""})
        except ImageFetchError as error:
            results.append({"url": url, "file": "", "error": str(error)})
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m engine.dubflow.product.images")
    parser.add_argument("--kind", choices=("image", "video"), default="image")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("urls", nargs="+")
    args = parser.parse_args(argv)
    out: Path = args.out
    video = args.kind == "video"
    if not out.is_dir() or out.is_symlink():
        print(json.dumps({"schema_version": 1, "error": "Thư mục tạm không hợp lệ"}))
        return 2
    if len(args.urls) > (MAX_VIDEOS if video else MAX_PHOTOS):
        print(json.dumps({"schema_version": 1, "error": "Chọn tối đa 5 video" if video else "Chọn tối đa 10 ảnh"}))
        return 2
    print(json.dumps({"schema_version": 1, "items": fetch_all(args.urls, out, video=video)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
