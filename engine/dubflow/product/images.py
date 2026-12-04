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

Run as ``python -m engine.dubflow.product.images --out <staging folder> <url>...``: the photos become
``<staging>/01.img``, ``02.img``… and one JSON line on stdout says, per link, the file or the error (in Vietnamese).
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
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


class ImageFetchError(Exception):
    """A photo that was not downloaded; the message is shown to the user as is."""


def media_url(value: Any) -> str | None:
    """``value`` when it is an https link on the image CDN allowlist, else None (also for ``""``)."""
    found = allowed_url(value, MEDIA_HOSTS)
    return found or None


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
    """Follows a redirect only to another link on the allowlist, at most MAX_REDIRECTS times."""

    max_redirections = MAX_REDIRECTS
    max_repeats = MAX_REDIRECTS

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001 - urllib's signature
        if media_url(newurl) is None:
            raise ImageFetchError("Ảnh chuyển hướng sang máy chủ ngoài danh sách cho phép")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener() -> urllib.request.OpenerDirector:
    """https only, no cookie jar, redirects checked; system proxy settings still apply."""
    opener = urllib.request.OpenerDirector()
    for handler in (urllib.request.ProxyHandler(), urllib.request.HTTPSHandler(context=ssl.create_default_context()),
                    urllib.request.HTTPDefaultErrorHandler(), _AllowedRedirects(), urllib.request.HTTPErrorProcessor()):
        opener.add_handler(handler)
    return opener


Open = Callable[[urllib.request.Request, float], Any]


def _default_open(request: urllib.request.Request, timeout: float) -> Any:
    return _opener().open(request, timeout=timeout)


def fetch(url: str, target: Path, *, open_url: Open | None = None, timeout: float = TIMEOUT_S) -> str:
    """Download one photo to ``target``; returns its format. Raises ImageFetchError with the reason."""
    link = media_url(url)
    if link is None:
        raise ImageFetchError("Link ảnh không thuộc máy chủ ảnh Shopee/TikTok/Alibaba được phép (chỉ https)")
    request = urllib.request.Request(link, headers={"Accept": ACCEPT, "User-Agent": USER_AGENT}, method="GET")
    partial = target.with_name(target.name + ".partial")
    try:
        with (open_url or _default_open)(request, timeout) as response:
            final = response.geturl() if hasattr(response, "geturl") else link
            if media_url(final) is None:
                raise ImageFetchError("Ảnh chuyển hướng sang máy chủ ngoài danh sách cho phép")
            length = response.headers.get("Content-Length") if response.headers else None
            if length and length.strip().isdigit() and int(length) > MAX_BYTES:
                raise ImageFetchError("Ảnh quá lớn (tối đa 20 MB)")
            size = 0
            kind: str | None = None
            with open(partial, "wb") as out:
                while True:
                    chunk = response.read(CHUNK)
                    if not chunk:
                        break
                    if kind is None:
                        kind = image_kind(chunk[:32])
                        if kind is None:
                            raise ImageFetchError("Không phải ảnh JPEG, PNG, WebP hoặc BMP")
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ImageFetchError("Ảnh quá lớn (tối đa 20 MB)")
                    out.write(chunk)
            if kind is None:
                raise ImageFetchError("Máy chủ trả về ảnh rỗng")
        os.replace(partial, target)
        return kind
    except ImageFetchError:
        raise
    except urllib.error.HTTPError as error:
        raise ImageFetchError(f"Máy chủ ảnh từ chối (HTTP {error.code})") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        reason = getattr(error, "reason", error)
        raise ImageFetchError(f"Không tải được ảnh: {str(reason)[:120]}") from None
    finally:
        if partial.exists():
            try:
                partial.unlink()
            except OSError:
                pass


def fetch_all(urls: list[str], out: Path, *, open_url: Open | None = None) -> list[dict[str, str]]:
    """Each link to ``out/NN.img`` in order; a failed photo never stops the others."""
    results: list[dict[str, str]] = []
    for index, url in enumerate(urls[:MAX_PHOTOS], start=1):
        name = f"{index:02d}.img"
        try:
            fetch(url, out / name, open_url=open_url)
            results.append({"url": url, "file": name, "error": ""})
        except ImageFetchError as error:
            results.append({"url": url, "file": "", "error": str(error)})
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m engine.dubflow.product.images")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("urls", nargs="+")
    args = parser.parse_args(argv)
    out: Path = args.out
    if not out.is_dir() or out.is_symlink():
        print(json.dumps({"schema_version": 1, "error": "Thư mục tạm không hợp lệ"}))
        return 2
    if len(args.urls) > MAX_PHOTOS:
        print(json.dumps({"schema_version": 1, "error": "Chọn tối đa 10 ảnh"}))
        return 2
    print(json.dumps({"schema_version": 1, "items": fetch_all(args.urls, out)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
