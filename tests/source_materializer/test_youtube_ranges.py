"""YouTube's media servers are read in bounded ranges from the first request, over one connection (#1335)."""
from __future__ import annotations

import io
from pathlib import Path
import tempfile
import unittest

from engine.dubflow.download.materializer import DownloadError, DownloadErrorCode, HttpResponse, MediaMaterializer
from engine.dubflow.download.site_rules import wants_ranges
from engine.dubflow.download.source_adapter import MediaCandidate

URL = "https://rr3---sn-8pxuuxa-nbo6l.googlevideo.com/videoplayback?itag=137&sig=x"
BODY = bytes(range(256)) * 200


class Dropping(io.BytesIO):
    """Sends some bytes, then times out, like a connection the server lets starve."""

    def read(self, size=-1):
        if self.tell():
            raise TimeoutError("The read operation timed out")
        return super().read(min(size, 1000))

    read1 = read


class Server:
    def __init__(self, *, ranges=True, drops=0):
        self.asked, self.ranges, self.drops = [], ranges, drops

    def open(self, url, *, headers=None):
        wanted = (headers or {}).get("Range")
        self.asked.append(wanted)
        if wanted is None:
            return HttpResponse(200, {"Content-Type": "video/mp4", "Content-Length": str(len(BODY))}, io.BytesIO(BODY), url)
        if not self.ranges:
            raise DownloadError(DownloadErrorCode.NETWORK, "refused", retryable=True)
        first, last = map(int, wanted.removeprefix("bytes=").split("-"))
        part = BODY[first:last + 1]
        body = io.BytesIO(part)
        if wanted != "bytes=0-0" and self.drops:
            self.drops -= 1
            body = Dropping(part)
        return HttpResponse(206, {"Content-Type": "video/mp4", "Content-Length": str(len(part)),
                                  "Content-Range": f"bytes {first}-{first + len(part) - 1}/{len(BODY)}"}, body, url)


def fetch(server, url=URL):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        saver = MediaMaterializer(server, min_segment_bytes=1000, segment_threshold_bytes=1000, range_request_bytes=20_000)
        result = saver.download(MediaCandidate("137", url, "progressive", "video/mp4"), root / "v.mp4", root=root)
        return result.path.read_bytes()


class YouTubeRangeTests(unittest.TestCase):
    def test_only_youtube_media_hosts(self):
        self.assertTrue(wants_ranges(URL))
        for url in ("http://a.googlevideo.com/x", "https://evilgooglevideo.com/x", "https://googlevideo.com.evil.test/x",
                    "https://www.youtube.com/watch?v=x", "https://[bad/"):
            self.assertFalse(wants_ranges(url), url)

    def test_the_file_is_read_one_stretch_after_another(self):
        server = Server()
        self.assertEqual(fetch(server), BODY)
        self.assertEqual(server.asked, ["bytes=0-0", "bytes=0-19999", "bytes=20000-39999", f"bytes=40000-{len(BODY) - 1}"])

    def test_a_dropped_connection_goes_on_where_it_stopped(self):
        server = Server(drops=1)
        self.assertEqual(fetch(server), BODY)
        self.assertEqual(server.asked[:3], ["bytes=0-0", "bytes=0-19999", "bytes=1000-20999"])

    def test_a_server_without_ranges_gets_the_ordinary_request(self):
        server = Server(ranges=False)
        self.assertEqual(fetch(server), BODY)
        self.assertEqual(server.asked, ["bytes=0-0", None])

    def test_other_hosts_are_asked_as_before(self):
        server = Server()
        self.assertEqual(fetch(server, "https://media.example/v.mp4"), BODY)
        self.assertIsNone(server.asked[0])


if __name__ == "__main__":
    unittest.main()
