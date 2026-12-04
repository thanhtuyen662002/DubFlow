"""Reference photos downloaded from a product page (#1111): CDN allowlist, no cookies, magic bytes, size caps."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from engine.dubflow.product import images

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (64).to_bytes(4, "big") * 2 + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 64
BMP = b"BM" + b"\x00" * 64
CDN = "https://down-vn.img.susercontent.com/file/vn-11134207-abc"


class _Response:
    def __init__(self, body: bytes, *, url: str = CDN, length: str | None = None) -> None:
        self._body = io.BytesIO(body)
        self._url = url
        self.headers = {"Content-Length": length} if length is not None else {}

    def read(self, size: int = -1) -> bytes:
        return self._body.read(size)

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def _serving(body: bytes, **kwargs: object):
    seen: list[urllib.request.Request] = []

    def open_url(request: urllib.request.Request, timeout: float) -> _Response:
        seen.append(request)
        return _Response(body, **kwargs)  # type: ignore[arg-type]

    return open_url, seen


class AllowlistTests(unittest.TestCase):
    def test_only_https_links_on_the_image_cdns(self) -> None:
        for allowed in (CDN, "https://cf.shopee.vn/file/x", "https://p16-oec-va.ibyteimg.com/tos/a.jpeg",
                        "https://img.alicdn.com/imgextra/i1/x.jpg", "https://cloud.video.taobao.com/play/u/1/p/1/e/6/t/1/1.mp4"):
            self.assertEqual(images.media_url(allowed), allowed)
        for refused in ("", "http://down-vn.img.susercontent.com/file/x", "https://susercontent.com.evil.com/x",
                        "https://evil.com/?u=susercontent.com", "https://down-vn.img.susercontent.com:444/x",
                        "https://user@down-vn.img.susercontent.com/x", "https://shopee.vn/x", "file:///C:/x.jpg",
                        "https://down-vn.img.susercontent.com\\@evil.com/x", "https://down-vn.img.susercontent.com/a b"):
            self.assertIsNone(images.media_url(refused), refused)

    def test_formats_by_their_first_bytes(self) -> None:
        self.assertEqual([images.image_kind(head) for head in (PNG, JPEG, WEBP, BMP)], ["png", "jpg", "webp", "bmp"])
        for refused in (b"", b"<!DOCTYPE html>", b"GIF89a....", b"\x00\x00\x00\x1cftypavif", b"<svg xmlns=", b"BM"):
            self.assertIsNone(images.image_kind(refused), refused)


class FetchTests(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.out = Path(self._dir.name)

    def tearDown(self) -> None:
        self._dir.cleanup()

    def test_a_photo_is_saved_without_cookies_or_referrer(self) -> None:
        open_url, seen = _serving(PNG, length=str(len(PNG)))
        self.assertEqual(images.fetch(CDN, self.out / "01.img", open_url=open_url), "png")
        self.assertEqual((self.out / "01.img").read_bytes(), PNG)
        headers = {key.lower(): value for key, value in seen[0].header_items()}
        self.assertNotIn("cookie", headers)
        self.assertNotIn("referer", headers)
        self.assertNotIn("avif", headers["accept"])
        self.assertEqual(sorted(path.name for path in self.out.iterdir()), ["01.img"], "no partial file is left")

    def test_refusals_leave_no_file(self) -> None:
        cases = [
            ("https://evil.com/a.jpg", PNG, {}, "máy chủ ảnh"),
            (CDN, b"<html>login</html>", {}, "Không phải ảnh"),
            (CDN, b"", {}, "rỗng"),
            (CDN, PNG, {"length": str(images.MAX_BYTES + 1)}, "quá lớn"),
            (CDN, PNG, {"url": "https://evil.com/a.png"}, "ngoài danh sách"),
        ]
        for url, body, kwargs, message in cases:
            open_url, _ = _serving(body, **kwargs)
            with self.subTest(message=message), self.assertRaises(images.ImageFetchError) as caught:
                images.fetch(url, self.out / "01.img", open_url=open_url)
            self.assertIn(message, str(caught.exception))
            self.assertEqual(list(self.out.iterdir()), [])

    def test_a_photo_larger_than_the_cap_is_stopped_while_reading(self) -> None:
        open_url, _ = _serving(PNG + b"\x00" * 64)
        with mock.patch.object(images, "MAX_BYTES", 100), self.assertRaises(images.ImageFetchError) as caught:
            images.fetch(CDN, self.out / "01.img", open_url=open_url)
        self.assertIn("quá lớn", str(caught.exception))
        self.assertEqual(list(self.out.iterdir()), [])

    def test_network_errors_are_named(self) -> None:
        def denied(request: urllib.request.Request, timeout: float) -> _Response:
            raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, None)  # type: ignore[arg-type]

        def offline(request: urllib.request.Request, timeout: float) -> _Response:
            raise urllib.error.URLError("getaddrinfo failed")

        with self.assertRaisesRegex(images.ImageFetchError, "HTTP 403"):
            images.fetch(CDN, self.out / "01.img", open_url=denied)
        with self.assertRaisesRegex(images.ImageFetchError, "getaddrinfo"):
            images.fetch(CDN, self.out / "01.img", open_url=offline)

    def test_redirects_off_the_allowlist_are_refused(self) -> None:
        handler = images._AllowedRedirects()
        request = urllib.request.Request(CDN)
        with self.assertRaises(images.ImageFetchError):
            handler.redirect_request(request, None, 302, "Found", {}, "https://evil.com/a.png")
        kept = handler.redirect_request(request, None, 302, "Found", {}, "https://cf.shopee.vn/file/abc")
        self.assertEqual(kept.full_url, "https://cf.shopee.vn/file/abc")
        self.assertEqual(handler.max_redirections, 3)

    def test_the_opener_has_no_cookie_jar_and_no_file_or_ftp_handler(self) -> None:
        names = {type(handler).__name__ for handler in images._opener().handlers}
        self.assertNotIn("HTTPCookieProcessor", names)
        self.assertFalse(names & {"FileHandler", "FTPHandler", "DataHandler", "HTTPHandler"})
        self.assertIn("_AllowedRedirects", names)

    def test_each_link_is_tried_and_a_failure_never_stops_the_others(self) -> None:
        bodies = iter([PNG, b"<html>", JPEG])

        def open_url(request: urllib.request.Request, timeout: float) -> _Response:
            return _Response(next(bodies))

        found = images.fetch_all([CDN, CDN + "2", CDN + "3"], self.out, open_url=open_url)
        self.assertEqual([item["file"] for item in found], ["01.img", "", "03.img"])
        self.assertIn("Không phải ảnh", found[1]["error"])

    def test_the_command_line_answers_one_json_line(self) -> None:
        with mock.patch.object(images, "fetch_all", return_value=[{"url": CDN, "file": "01.img", "error": ""}]):
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                self.assertEqual(images.main(["--out", str(self.out), CDN]), 0)
        self.assertEqual(json.loads(stdout.getvalue())["items"][0]["file"], "01.img")
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(images.main(["--out", str(self.out / "missing"), CDN]), 2)
            self.assertEqual(images.main(["--out", str(self.out)] + [CDN] * 11), 2)
        self.assertTrue(stdout.getvalue().isascii(), "the answer is ASCII JSON whatever the console's code page")


if __name__ == "__main__":
    unittest.main()
