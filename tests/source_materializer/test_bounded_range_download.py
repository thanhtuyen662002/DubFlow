"""#1166: media hosts that serve only bounded byte ranges.

Bilibili's overseas Akamai mirror answers 403 to a whole-object GET, to an
open range (``bytes=N-``) and to any range spanning 64 MiB or more, while a
bounded range is a normal 206.  Its nodes disagree on the ETag of the same
bytes (an S3 multipart ``"…-2"`` from one, a plain MD5 from another), and a
node answers an ``If-Range`` naming the other ETag with the whole object.  The
fake transport below mimics exactly that, in memory, so every request the
materializer makes is observable.
"""

from __future__ import annotations

import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest

from engine.dubflow.download.materializer import (
    MAX_RANGE_REQUEST_BYTES, DownloadError, DownloadErrorCode, HttpResponse, MediaMaterializer,
)
from engine.dubflow.download.source_adapter import MediaCandidate


KIB = 1024
MIB = 1024 * KIB
URL = "https://upos-hz-mirrorakam.akamaized.net/upgcxcode/media.m4s"
_RANGE = re.compile(r"bytes=(\d+)-(\d*)")


class Pattern:
    """A large deterministic object that is never held in memory whole."""

    def __init__(self, size: int, seed: bytes = b"v1") -> None:
        self.size = size
        block = b"".join(hashlib.sha256(seed + index.to_bytes(4, "big")).digest() for index in range(32771))
        self.block = block[:MIB + 7]  # Odd period: offsets never realign.

    def read(self, start: int, end: int) -> bytes:
        out = bytearray()
        offset = start
        while offset < end:
            at = offset % len(self.block)
            piece = self.block[at:at + end - offset]
            out += piece
            offset += len(piece)
        return bytes(out)

    def sha256(self) -> str:
        digest = hashlib.sha256()
        for offset in range(0, self.size, 4 * MIB):
            digest.update(self.read(offset, min(self.size, offset + 4 * MIB)))
        return digest.hexdigest()


class BoundedOnlyCdn:
    """403 unless the request is a bounded range spanning less than ``cap``."""

    def __init__(self, payload: Pattern, *, etag: str | None = '"061d94e7-2"', other_etag: str | None = '"3e6d4e9c"',
                 cap: int = 64 * MIB, raise_refusals: bool = False) -> None:
        self.payload, self.etag, self.other_etag, self.cap = payload, etag, other_etag, cap
        self.raise_refusals = raise_refusals  # UrllibHttpTransport raises on 401/403.
        self.lock = threading.Lock()
        self.requests: list[dict[str, str]] = []
        self.refuse_all = False
        self.wrong_start = False
        self.ignore_ranges = False  # Answer a range other than the probe with the whole object.
        self.change_after: int | None = None  # Ranged requests before the object changes.
        self.gate_after: int | None = None  # Ranged requests before open() waits for ``gate``.
        self.gate = threading.Event()

    def ranges(self) -> list[tuple[int, int]]:
        found = []
        for headers in self.requests:
            match = _RANGE.fullmatch(headers.get("Range", ""))
            if match and match.group(2):
                found.append((int(match.group(1)), int(match.group(2))))
        return found

    def _refuse(self) -> HttpResponse:
        if self.raise_refusals:
            raise DownloadError(DownloadErrorCode.AUTH_REQUIRED, "media endpoint requires authentication", action="authenticate")
        return HttpResponse(403, {"content-length": "0"}, BytesIO(b""), URL)

    def open(self, url: str, *, headers=None) -> HttpResponse:
        headers = dict(headers or {})
        with self.lock:
            self.requests.append(headers)
            ranged = sum(1 for request in self.requests if "Range" in request)
            if self.change_after is not None and ranged > self.change_after:
                self.payload = Pattern(self.payload.size + 1000, seed=b"v2")
                self.change_after = None
            payload, etag, other = self.payload, self.etag, self.other_etag
            gate = self.gate_after is not None and ranged > self.gate_after
        if gate:
            self.gate.wait(10)
        match = _RANGE.fullmatch(headers.get("Range", ""))
        if self.refuse_all or match is None or not match.group(2):
            return self._refuse()  # Whole object or open range.
        first, last = int(match.group(1)), int(match.group(2))
        if last < first or last - first + 1 >= self.cap:
            return self._refuse()
        if first >= payload.size:
            return HttpResponse(416, {"content-range": f"bytes */{payload.size}"}, BytesIO(b""), URL)
        if first >= payload.size // 2 and other is not None:
            etag = other  # Another node serves the second half of the object.
        if_range = headers.get("If-Range")
        if (self.ignore_ranges and last > 0) or (if_range is not None and if_range != etag):
            # RFC 9110: a failed If-Range is answered with the whole new object.
            changed = {"content-length": str(payload.size), "content-type": "video/mp4"}
            if etag is not None:
                changed["etag"] = etag
            return HttpResponse(200, changed, BytesIO(b""), URL)
        last = min(last, payload.size - 1)
        served_first = first + 1 if self.wrong_start else first
        body = payload.read(served_first, last + 1)
        response = {"content-type": "video/mp4", "accept-ranges": "bytes", "content-length": str(len(body)),
                    "content-range": f"bytes {served_first}-{last}/{payload.size}"}
        if etag is not None:
            response["etag"] = etag
        return HttpResponse(206, response, BytesIO(body), URL)


def candidate() -> MediaCandidate:
    return MediaCandidate("bilibili-video", URL, "progressive", "video/mp4")


def scaled(cdn: BoundedOnlyCdn, **overrides) -> MediaMaterializer:
    options = {"chunk_bytes": 16 * KIB, "segments": 4, "min_segment_bytes": 64 * KIB,
               "segment_threshold_bytes": 256 * KIB, "range_request_bytes": 48 * KIB}
    options.update(overrides)
    return MediaMaterializer(cdn, **options)


class BoundedRangeDownloadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.destination = Path(temp.name) / "media.mp4"
        self.part = self.destination.with_name("media.mp4.part")
        self.receipt = self.part.with_name(self.part.name + ".resume.json")

    def assertBounded(self, cdn: BoundedOnlyCdn, span: int) -> None:
        for request in cdn.requests[2:]:
            self.assertRegex(request.get("Range", ""), r"^bytes=\d+-\d+$")
        self.assertTrue(cdn.ranges())
        self.assertTrue(all(last - first + 1 <= span for first, last in cdn.ranges()), cdn.ranges())

    def test_bilibili_akamai_object_downloads_with_the_default_bounds(self):
        # A real-size object larger than the CDN's 64 MiB span limit.
        payload = Pattern(80 * MIB + 12345)
        cdn = BoundedOnlyCdn(payload)
        observed = []
        result = MediaMaterializer(cdn).download(candidate(), self.destination, expected_size=payload.size,
            expected_sha256=payload.sha256(), progress=lambda done, total: observed.append((done, total)))
        self.assertEqual(result.size_bytes, payload.size)
        self.assertEqual(result.sha256, payload.sha256())
        self.assertFalse(result.resumed)
        self.assertEqual(self.destination.stat().st_size, payload.size)
        self.assertNotIn("Range", cdn.requests[0])  # The ordinary opening request...
        self.assertEqual(cdn.requests[1]["Range"], "bytes=0-0")  # ...then one bounded probe.
        self.assertBounded(cdn, MAX_RANGE_REQUEST_BYTES)
        # The nodes' ETags disagree, so an If-Range would fetch whole objects.
        self.assertTrue(all("If-Range" not in request for request in cdn.requests))
        self.assertEqual(observed[-1], (payload.size, payload.size))
        self.assertEqual([value[0] for value in observed], sorted(value[0] for value in observed))
        self.assertFalse(self.part.exists())
        self.assertFalse(self.receipt.exists())

    def test_small_audio_stream_and_a_raising_transport(self):
        # UrllibHttpTransport raises AUTH_REQUIRED for 403 instead of returning it.
        payload = Pattern(1968456)
        cdn = BoundedOnlyCdn(payload, raise_refusals=True)
        result = MediaMaterializer(cdn).download(candidate(), self.destination)
        self.assertEqual(result.sha256, payload.sha256())
        self.assertEqual(cdn.ranges()[1:], [(0, payload.size - 1)])

    def test_every_byte_comes_from_a_checked_bounded_range(self):
        payload = Pattern(700 * KIB + 3)
        cdn = BoundedOnlyCdn(payload, cap=64 * KIB)
        result = scaled(cdn).download(candidate(), self.destination, expected_sha256=payload.sha256())
        self.assertEqual(self.destination.read_bytes(), payload.read(0, payload.size))
        self.assertEqual(result.size_bytes, payload.size)
        self.assertBounded(cdn, 48 * KIB)
        covered = sorted(cdn.ranges()[1:])
        self.assertEqual(covered[0][0], 0)
        self.assertTrue(all(left[1] + 1 == right[0] for left, right in zip(covered, covered[1:])))

    def test_refused_probe_keeps_the_authentication_error(self):
        cdn = BoundedOnlyCdn(Pattern(MIB))
        cdn.refuse_all = True
        with self.assertRaises(DownloadError) as caught:
            scaled(cdn).download(candidate(), self.destination)
        self.assertEqual(caught.exception.code, DownloadErrorCode.AUTH_REQUIRED)
        self.assertEqual([request.get("Range") for request in cdn.requests], [None, "bytes=0-0"])
        self.assertFalse(self.part.exists())

    def test_probe_with_another_range_keeps_the_authentication_error(self):
        cdn = BoundedOnlyCdn(Pattern(MIB))
        cdn.wrong_start = True
        with self.assertRaises(DownloadError) as caught:
            scaled(cdn).download(candidate(), self.destination)
        self.assertEqual(caught.exception.code, DownloadErrorCode.AUTH_REQUIRED)
        self.assertEqual(len(cdn.requests), 2)

    def test_probe_enforces_the_size_contract(self):
        for options, expected_size in (({"max_bytes": MIB - 1}, None), ({}, MIB + 1)):
            with self.subTest(options=options):
                cdn = BoundedOnlyCdn(Pattern(MIB))
                with self.assertRaises(DownloadError) as caught:
                    scaled(cdn, **options).download(candidate(), self.destination, expected_size=expected_size)
                self.assertEqual(caught.exception.code, DownloadErrorCode.SIZE_LIMIT)
                self.assertEqual(len(cdn.requests), 2)
                self.assertFalse(self.part.exists())

    def test_without_an_etag_the_object_still_downloads(self):
        payload = Pattern(300 * KIB)
        cdn = BoundedOnlyCdn(payload, etag=None, other_etag=None, cap=64 * KIB)
        result = scaled(cdn).download(candidate(), self.destination)
        self.assertEqual(result.sha256, payload.sha256())
        self.assertBounded(cdn, 48 * KIB)

    def test_a_range_answered_with_the_whole_object_stops_after_one_restart(self):
        cdn = BoundedOnlyCdn(Pattern(600 * KIB), cap=64 * KIB)
        cdn.ignore_ranges = True
        with self.assertRaises(DownloadError) as caught:
            scaled(cdn).download(candidate(), self.destination)
        self.assertEqual(caught.exception.code, DownloadErrorCode.AUTH_REQUIRED)
        # Opening, probe, the refused ranges, then one plain retry: no bounded loop.
        self.assertEqual([request.get("Range") for request in cdn.requests].count("bytes=0-0"), 1)
        self.assertNotIn("Range", cdn.requests[-1])
        self.assertFalse(self.part.exists())

    def test_cancel_then_resume_fetches_only_the_missing_ranges(self):
        payload = Pattern(1200 * KIB)
        cdn = BoundedOnlyCdn(payload, cap=64 * KIB)
        cdn.gate_after = 6

        def cancel() -> bool:
            with cdn.lock:
                reached = sum(1 for request in cdn.requests if "Range" in request) > cdn.gate_after
            if reached:
                cdn.gate.set()
            return reached

        with self.assertRaises(DownloadError) as caught:
            scaled(cdn).download(candidate(), self.destination, cancel=cancel)
        self.assertEqual(caught.exception.code, DownloadErrorCode.CANCELLED)
        self.assertTrue(self.part.exists())
        self.assertTrue(json.loads(self.receipt.read_text(encoding="utf-8"))["bounded"])
        self.assertFalse(self.destination.exists())

        resumed_cdn = BoundedOnlyCdn(payload, cap=64 * KIB)
        observed = []
        result = scaled(resumed_cdn).download(candidate(), self.destination,
            expected_sha256=payload.sha256(), progress=lambda done, total: observed.append((done, total)))
        self.assertTrue(result.resumed)
        self.assertEqual(self.destination.read_bytes(), payload.read(0, payload.size))
        self.assertGreater(observed[0][0], 0)  # Checkpointed bytes count as done.
        self.assertTrue(all("Range" in request for request in resumed_cdn.requests))  # No new opening request.
        fetched = sum(last - first + 1 for first, last in resumed_cdn.ranges())
        self.assertLess(fetched, payload.size)
        self.assertBounded(resumed_cdn, 48 * KIB)
        self.assertFalse(self.receipt.exists())

    def test_changed_object_restarts_once_with_a_fresh_probe(self):
        payload = Pattern(600 * KIB)
        cdn = BoundedOnlyCdn(payload, cap=64 * KIB)
        cdn.change_after = 3
        result = scaled(cdn, segments=1).download(candidate(), self.destination)
        changed = Pattern(600 * KIB + 1000, seed=b"v2")
        self.assertEqual(result.sha256, changed.sha256())
        probes = [index for index, request in enumerate(cdn.requests) if request.get("Range") == "bytes=0-0"]
        self.assertEqual(len(probes), 2)
        self.assertNotIn("Range", cdn.requests[probes[1] - 1])

    def test_constructor_rejects_unbounded_range_requests(self):
        for value in (0, MAX_RANGE_REQUEST_BYTES + 1, 1.5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                MediaMaterializer(range_request_bytes=value)


if __name__ == "__main__":
    unittest.main()
