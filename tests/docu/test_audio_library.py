"""The documentary audio library (#1026): the 62-asset catalogue, Freesound CC0 selection, seamless loops, manifests and R_vocal;
the preview download checks every redirect hop and pins the connected peer (#1034). No test touches the network."""
from __future__ import annotations

import importlib.util
import io
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest import mock
import urllib.error
import urllib.parse
import urllib.request

from engine.dubflow.docu import audiolib, automix

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build_docu_audio_library.py"
_spec = importlib.util.spec_from_file_location("build_docu_audio_library", SCRIPT)
library = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(library)
FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")


def tone(frequency: float, seconds: float = 1.0, rate: int = 16_000) -> list[float]:
    return [0.5 * math.sin(2 * math.pi * frequency * i / rate) for i in range(int(seconds * rate))]


class VocalRatioTests(unittest.TestCase):
    def test_low_tones_carry_no_penalty_and_speech_band_tones_the_full_one(self):
        low = audiolib.vocal_ratio(tone(200), 16_000)
        self.assertLess(low, 0.01)
        self.assertEqual(automix.mask_penalty(low), 0.0)
        speech = audiolib.vocal_ratio(tone(2000), 16_000)
        self.assertGreater(speech, 0.99)
        self.assertEqual(automix.mask_penalty(speech), 6.0, "clipped at 6 dB")
        both = [a + b for a, b in zip(tone(200), tone(2000))]
        half = audiolib.vocal_ratio(both, 16_000)
        self.assertAlmostEqual(half, 0.5, delta=0.02)
        self.assertTrue(0.0 < automix.mask_penalty(half) < 6.0)
        self.assertAlmostEqual(audiolib.vocal_ratio_chunked(tone(2000, 10.0), 16_000), speech, delta=0.01)
        self.assertEqual(audiolib.vocal_ratio([]), 0.0)

    def test_ebur128_summary_is_read(self):
        text = ("[Parsed_ebur128_0 @ 1] t: 0.4 TARGET:-23 LUFS    M: -14.2 S: -120.7     I: -14.2 LUFS\n"
                "[Parsed_ebur128_0 @ 1] t: 0.5 TARGET:-23 LUFS    M: -11.5 S: -120.7     I: -13.0 LUFS\n"
                "[Parsed_ebur128_0 @ 1] Summary:\n\n  Integrated loudness:\n    I:         -13.1 LUFS\n    Threshold: -23.1 LUFS\n\n"
                "  Loudness range:\n    LRA:         0.0 LU\n\n  True peak:\n    Peak:       -1.4 dBFS\n\n  Sample peak:\n    Peak:       -2.0 dBFS\n")
        self.assertEqual(audiolib.parse_ebur128(text), {"integrated_lufs": -13.1, "max_momentary_lufs": -11.5, "true_peak_dbtp": -1.4,
                                                        "sample_peak_dbfs": -2.0})
        self.assertIsNone(audiolib.parse_ebur128("nothing"))


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def result(ident: int, *, rating: float = 4.5, downloads: int = 100, tags: tuple[str, ...] = ("drone",), cc0: bool = True,
           preview: bool = True) -> dict:
    return {"id": ident, "name": f"sound {ident}", "username": f"user{ident}", "duration": 120.0, "num_downloads": downloads,
            "avg_rating": rating, "tags": list(tags), "url": f"https://freesound.org/s/{ident}/",
            "license": "http://creativecommons.org/publicdomain/zero/1.0/" if cc0 else "http://creativecommons.org/licenses/by/4.0/",
            "previews": {"preview-hq-mp3": f"https://cdn.freesound.org/previews/{ident}.mp3"} if preview else {}}


class FakeFreesound:
    """The search API (``__call__``, the opener) and the preview download (``preview``, the downloader)."""

    def __init__(self, results: list[dict]):
        self.results = results
        self.requests = []
        self.previews = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        url = urllib.parse.urlsplit(request.full_url)
        if url.path.startswith("/apiv2/search/text/"):
            return FakeResponse(json.dumps({"results": self.results}).encode())
        raise AssertionError(f"the search opener fetched {request.full_url}")

    def preview(self, url):
        library.preview_target(url)
        self.previews.append(url)
        return b"ID3" + b"\x00" * 4096


class FreesoundTests(unittest.TestCase):
    def test_search_asks_for_cc0_in_range_with_the_key_in_a_header(self):
        fake = FakeFreesound([result(1)])
        found = library.search("cinematic tension drone", (90, 300), "secret-key", opener=fake)
        self.assertEqual([item["id"] for item in found], [1])
        request = fake.requests[0]
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(request.full_url).query))
        self.assertEqual(query["filter"], 'license:"Creative Commons 0" duration:[90 TO 300]')
        self.assertEqual(query["query"], "cinematic tension drone")
        self.assertIn("previews", query["fields"])
        self.assertNotIn("secret-key", request.full_url)
        self.assertEqual(request.get_header("Authorization"), "Token secret-key")

    def test_ranking_keeps_cc0_without_voices_best_rated_then_most_downloaded(self):
        ranked = library.rank([result(1, rating=3.9, downloads=9000), result(2, rating=4.2, downloads=50), result(3, rating=4.8, downloads=900),
                               result(4, tags=("female", "vocal")), result(5, cc0=False, downloads=99999), result(6, preview=False),
                               result(7, tags=("speech",)), result(8, rating=4.9, downloads=10)], used={8})
        self.assertEqual([item["id"] for item in ranked], [3, 2, 1])

    def test_the_search_follows_no_redirect_and_keeps_no_cookie(self):
        """#1034: the request with the API key never goes anywhere but the search API."""
        handlers = library.SEARCH_OPENER.handlers
        self.assertTrue(any(isinstance(handler, library._NoRedirect) for handler in handlers))
        self.assertFalse(any(isinstance(handler, urllib.request.HTTPCookieProcessor) for handler in handlers))
        request = urllib.request.Request(library.API, headers={"Authorization": "Token secret-key"})
        self.assertIsNone(library._NoRedirect().redirect_request(request, None, 302, "Found", {}, "https://cdn.freesound.org/x"))

        def redirected(request, timeout=None):
            raise urllib.error.HTTPError(request.full_url, 302, "Found", {"Location": "https://evil.example/"}, None)
        with self.assertRaises(library.LibraryError):
            library.search("rain", (1, 2), "secret-key", opener=redirected)

    def test_fetch_fills_each_slot_once_and_records_its_source(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / "assets"
            converted = []

            def convert(ffmpeg, source, target, kind):
                converted.append((target.relative_to(root).as_posix(), kind))
                import numpy
                seconds = 40.0 if kind == "ambient" else 2.0
                data = numpy.full((int(seconds * 48_000), 2), 0.1, dtype=numpy.float32)
                target.parent.mkdir(parents=True, exist_ok=True)
                library.write_wav(target, data, 48_000)

            def analyzer(ffmpeg, path, kind):
                return {"duration_sec": 1.0, "r_vocal": 0.1, "measurement_mode": audiolib.MODES[kind], "measured_level": -20.0, "true_peak_dbtp": -3.0}
            fake = FakeFreesound([result(index, downloads=1000 - index) for index in range(1, 80)])
            counts = library.fetch(root, "key", "ffmpeg", only=["ambient"], opener=fake, downloader=fake.preview, log=lambda _line: None,
                                   convert_file=convert, analyzer=analyzer, pause=0)
            self.assertEqual(counts, {"done": 18, "skipped": 0, "missing": 0})
            self.assertEqual(len(fake.previews), 18, "previews go through the downloader, never the search opener")
            self.assertTrue(all("/apiv2/search/text/" in request.full_url for request in fake.requests))
            manifest = audiolib.load_manifest(root / "sfx" / "manifest.json")
            self.assertEqual(len(manifest), 18)
            rain = manifest["ambient/rain.wav"]
            self.assertEqual((rain["source"]["provider"], rain["source"]["license"], rain["measurement_mode"]),
                             ("freesound", "Creative Commons 0", "integrated_lufs"))
            self.assertEqual(len({entry["source"]["id"] for entry in manifest.values()}), 18, "no sound is used twice")
            data, rate = library.read_wav(root / "sfx" / "ambient" / "rain.wav")
            self.assertAlmostEqual(data.shape[0] / rate, 38.5, places=2, msg="looped: 40 s less the 1.5 s crossfade")
            again = library.fetch(root, "key", "ffmpeg", only=["ambient"], opener=fake, downloader=fake.preview, log=lambda _line: None,
                                  convert_file=convert, analyzer=analyzer, pause=0)
            self.assertEqual(again["skipped"], 18, "a slot already filled is kept")
            dry = library.fetch(Path(temp) / "other", "key", "", only=["ui"], dry_run=True, opener=fake, log=lambda _line: None, pause=0)
            self.assertEqual(dry["done"], 12)
            self.assertFalse((Path(temp) / "other").exists(), "a dry run writes nothing")
            empty = library.fetch(Path(temp) / "none", "key", "", only=["transitions"], dry_run=True, opener=FakeFreesound([result(1, cc0=False)]),
                                  log=lambda _line: None, pause=0)
            self.assertEqual(empty["missing"], 12)
            with self.assertRaises(library.LibraryError):
                library.fetch(root, "", "ffmpeg")

    def test_short_queries_then_a_wider_range_cut_to_length_and_avoided_words(self):
        """#1030: Freesound matches every word, so a sound tries short queries; a hit found only in the wider range is cut."""
        asked = []

        class Answers(FakeFreesound):
            def __call__(self, request, timeout=None):
                query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(request.full_url).query))
                if "/apiv2/" in request.full_url:
                    asked.append((query["query"], query["filter"].split("duration:")[1], query["sort"]))
                    if query["query"] == "braam" and "TO 8]" in query["filter"]:
                        return FakeResponse(json.dumps({"results": [{**result(5), "duration": 6.2, "name": "Big braam"}]}).encode())
                    return FakeResponse(json.dumps({"results": []}).encode())
                raise AssertionError("previews go through the downloader")
        slot = next(item for item in library.slots(["transitions"]) if item["name"] == "cinematic_braam_dark")
        chosen, wide = library.pick(slot, "key", set(), opener=Answers([]), pause=0, sleep=lambda _s: None)
        self.assertEqual((chosen["id"], wide), (5, True))
        self.assertEqual(asked[0], ("braam", "[0.4 TO 3.5]", "score"), "the most specific short query first, by relevance")
        self.assertEqual(len(asked), len(slot["queries"]) + 1, "every query in range, then the wider range")
        with TemporaryDirectory() as temp:
            cut = []
            convert = lambda ffmpeg, source, target, kind, longest=None: (cut.append(longest), target.parent.mkdir(parents=True, exist_ok=True),  # noqa: E731
                                                                          target.write_bytes(b"x"))
            analyzer = lambda ffmpeg, path, kind: {"duration_sec": 3.5, "r_vocal": 0.1, "measurement_mode": audiolib.MODES[kind],  # noqa: E731
                                                   "measured_level": -12.0, "true_peak_dbtp": -2.0}
            library.fetch(Path(temp), "key", "ffmpeg", only=["transitions"], limit=1, opener=Answers([]), downloader=Answers([]).preview,
                          log=lambda _line: None, convert_file=convert, analyzer=analyzer, pause=0)
            self.assertEqual(cut, [3.5], "the 6.2 s braam is cut to 3.5 s")
        crowd = library.rank([result(1, tags=("crowd", "screaming")), result(2, tags=("crowd", "murmur"))], avoid=audiolib.AVOID["crowd_murmur"])
        self.assertEqual([item["id"] for item in crowd], [2])
        relevant = library.rank([result(index, downloads=index) for index in range(1, 30)])
        self.assertEqual(relevant[0]["id"], library.RELEVANT, "the pick stays among the most relevant results")
        pauses = []
        library.pick(slot, "key", set(), opener=Answers([]), pause=1.1, sleep=pauses.append)
        self.assertTrue(pauses and set(pauses) == {1.1}, "searches are paced under Freesound's 60 a minute")

    def test_the_catalogue_is_62_slots(self):
        slots = library.slots()
        self.assertEqual(len(slots), 62)
        self.assertEqual(sum(1 for slot in slots if slot["kind"] == "music"), 20)
        self.assertEqual({slot["relative"] for slot in slots if slot["name"] == "06_outro_open_loop"},
                         {"music/06_outro_open_loop/06_outro_open_loop_01.wav", "music/06_outro_open_loop/06_outro_open_loop_02.wav"})
        self.assertEqual(next(slot for slot in slots if slot["name"] == "act_sub_drop")["duration"], (0.4, 3.5))
        # #1032: each track of a folder starts its fallbacks at a different query; music avoids beats and sound effects.
        pulse = [slot["queries"] for slot in slots if slot["name"] == "03_engineering_pulse"]
        spec = audiolib.MUSIC["03_engineering_pulse"]["queries"]
        self.assertTrue(all(queries[:len(spec)] == spec for queries in pulse), "the spec's queries first")
        self.assertEqual(len({queries[len(spec)] for queries in pulse}), 4)
        self.assertEqual([item["id"] for item in library.rank([result(1, tags=("dark", "beat")), result(2, tags=("dark", "ambient"))],
                                                              avoid=audiolib.AVOID["02_problem_crisis"])], [2])


CDN = ["151.101.2.132", "2a04:4e42::644"]
SITE = ["104.26.10.200"]
PREVIEW = "https://cdn.freesound.org/previews/1/1_1-hq.mp3"
BODY = b"ID3" + b"\x00" * 4096


class FakeHTTPResponse:
    def __init__(self, status: int, headers: dict, body: bytes):
        self.status, self.headers, self.body = status, {name.casefold(): value for name, value in headers.items()}, body
        self.reads = []

    def getheader(self, name, default=None):
        return self.headers.get(name.casefold(), default)

    def read(self, amount=None):
        self.reads.append(amount)
        return self.body if amount is None else self.body[:amount]


class FakeConnection:
    def __init__(self, net: "FakeNet", address: str, host: str):
        self.net, self.address, self.host = net, address, host
        self.peer = net.peers.get(address, address)
        self.target = None
        self.closed = False

    def request(self, method, target, headers=None):
        self.target = target
        self.net.sent.append({"address": self.address, "host": self.host, "method": method, "target": target, "headers": dict(headers or {})})

    def getresponse(self):
        response = FakeHTTPResponse(*self.net.pages.get((self.host, self.target), (404, {}, b"")))
        self.net.responses.append(response)
        return response

    def close(self):
        self.closed = True


class FakeNet:
    """An offline resolver and connector: every name looked up and every address connected to is recorded."""

    def __init__(self, pages=None, answers=None, peers=None, refused=()):
        self.pages = {("cdn.freesound.org", "/previews/1/1_1-hq.mp3"): (200, {"Content-Length": str(len(BODY))}, BODY), **(pages or {})}
        self.answers = {"cdn.freesound.org": CDN, "freesound.org": SITE, **(answers or {})}
        self.peers = dict(peers or {})
        self.refused = set(refused)
        self.resolved, self.connected, self.sent, self.responses, self.connections = [], [], [], [], []

    def resolve(self, host, port):
        self.resolved.append((host, port))
        answer = self.answers.get(host, [])
        return list(answer(len([item for item in self.resolved if item[0] == host])) if callable(answer) else answer)

    def connect(self, address, host, timeout):
        self.connected.append((address, host))
        if address in self.refused:
            raise ConnectionRefusedError(address)
        connection = FakeConnection(self, address, host)
        self.connections.append(connection)
        return connection

    def download(self, url, **extra):
        options = {"resolver": self.resolve, "connector": self.connect, "proxies": dict, "bypass": lambda host: False, **extra}
        return library.download(url, **options)


class PreviewDownloadTests(unittest.TestCase):
    """#1034: every hop of a preview download is checked before anything connects to it."""

    def refused(self, net: FakeNet, url: str, **extra) -> library.LibraryError:
        with self.assertRaises(library.LibraryError) as caught:
            net.download(url, **extra)
        return caught.exception

    def test_a_direct_preview_connects_to_a_checked_address_without_credentials(self):
        net = FakeNet()
        self.assertEqual(net.download(PREVIEW), BODY)
        self.assertEqual(net.resolved, [("cdn.freesound.org", 443)])
        self.assertEqual(net.connected, [(CDN[0], "cdn.freesound.org")], "the address, not the name: nothing resolves it again")
        (sent,) = net.sent
        self.assertEqual((sent["method"], sent["target"]), ("GET", "/previews/1/1_1-hq.mp3"))
        self.assertEqual(sent["headers"], library.PREVIEW_HEADERS)
        self.assertFalse({"authorization", "cookie", "proxy-authorization"} & {name.casefold() for name in sent["headers"]})
        self.assertTrue(all(connection.closed for connection in net.connections))

    def test_a_permitted_redirect_is_checked_resolved_and_pinned_again(self):
        net = FakeNet(pages={("freesound.org", "/data/previews/1.mp3"): (302, {"Location": PREVIEW}, b""),
                             ("cdn.freesound.org", "/start.mp3"): (307, {"Location": "/previews/1/1_1-hq.mp3"}, b"")})
        self.assertEqual(net.download("https://freesound.org/data/previews/1.mp3"), BODY)
        self.assertEqual(net.connected, [(SITE[0], "freesound.org"), (CDN[0], "cdn.freesound.org")])
        self.assertEqual([item[0] for item in net.resolved], ["freesound.org", "cdn.freesound.org"])
        self.assertTrue(all(sent["headers"] == library.PREVIEW_HEADERS for sent in net.sent), "no credential on any hop")
        relative = FakeNet(pages={("cdn.freesound.org", "/start.mp3"): (307, {"Location": "/previews/1/1_1-hq.mp3"}, b"")})
        self.assertEqual(relative.download("https://cdn.freesound.org/start.mp3"), BODY)
        self.assertEqual([sent["target"] for sent in relative.sent], ["/start.mp3", "/previews/1/1_1-hq.mp3"])

    def test_unsafe_redirects_are_refused_before_they_are_contacted(self):
        start = ("cdn.freesound.org", "/start.mp3")
        for location in ("http://cdn.freesound.org/previews/1/1_1-hq.mp3",          # downgrade
                         "https://evil.example/x.mp3",                               # another host
                         "//evil.example/x.mp3",                                      # scheme-relative to another host
                         "https://cdn.freesound.org.evil.example/x.mp3",
                         "https://freesound.org.:443/x.mp3",
                         "https://user:pass@cdn.freesound.org/x.mp3",
                         "https://cdn.freesound.org:8443/x.mp3",
                         "https://127.0.0.1/x.mp3",
                         "https://[::1]/x.mp3",
                         "file:///etc/passwd",
                         "https://cdn.freesound.org/x y.mp3"):
            with self.subTest(location=location):
                net = FakeNet(pages={start: (302, {"Location": location}, b""), ("evil.example", "/x.mp3"): (200, {}, BODY)},
                              answers={"evil.example": ["93.184.216.34"], "cdn.freesound.org.evil.example": ["93.184.216.34"]})
                self.refused(net, "https://cdn.freesound.org/start.mp3")
                self.assertEqual(net.connected, [(CDN[0], "cdn.freesound.org")], "only the first, checked hop was contacted")
                self.assertEqual([item[0] for item in net.resolved], ["cdn.freesound.org"])
        net = FakeNet(pages={start: (302, {}, b"")})
        self.assertIn("without a target", str(self.refused(net, "https://cdn.freesound.org/start.mp3")))
        for status in (300, 304, 404, 500):
            with self.subTest(status=status):
                self.refused(FakeNet(pages={start: (status, {"Location": PREVIEW}, b"")}), "https://cdn.freesound.org/start.mp3")

    def test_bad_first_urls_never_resolve_or_connect(self):
        for url in ("https://evil.example/x.mp3", "http://cdn.freesound.org/x.mp3", "ftp://cdn.freesound.org/x.mp3",
                    "https://notfreesound.org/x.mp3", "https://cdn.freesound.org.evil.example/x.mp3", "https://cdn.freesound.org./x.mp3",
                    "https://cdn%2Efreesound.org/x.mp3", "https://xn--cdn-freesound-org/x.mp3", "https://cdn.freesound.org:abc/x.mp3",
                    "https://cdn.freesound.org:/x.mp3", "https://cdn.freesound.org:0443/x.mp3", "https://cdn.freesound.org:80/x.mp3",
                    "https://cdn.freesound.org:443@evil.example/x.mp3", "https://user@cdn.freesound.org/x.mp3",
                    "https://cdn.freesound.org\\@evil.example/x.mp3", "https://[::1/x.mp3", "https:///x.mp3", "cdn.freesound.org/x.mp3",
                    "https://151.101.2.132/x.mp3", "https://[2a04:4e42::644]/x.mp3", "https://cdn.freesound.org/\nx.mp3",
                    "https://cdn.freesound.org", "", None):
            with self.subTest(url=url):
                net = FakeNet()
                self.refused(net, url)
                self.assertEqual((net.resolved, net.connected), ([], []))
        self.assertIsNone(library.preview_url({"previews": {"preview-hq-mp3": "https://evil.example/x.mp3",
                                                            "preview-hq-ogg": "http://cdn.freesound.org/x.ogg"}}))
        self.assertEqual(library.preview_url({"previews": {"preview-hq-mp3": "https://evil.example/x.mp3", "preview-hq-ogg": PREVIEW}}), PREVIEW)

    def test_redirect_loops_and_long_chains_are_bounded(self):
        loop = FakeNet(pages={("cdn.freesound.org", "/a.mp3"): (302, {"Location": "/b.mp3"}, b""),
                              ("cdn.freesound.org", "/b.mp3"): (302, {"Location": "https://cdn.freesound.org/a.mp3"}, b"")})
        self.assertIn("loop", str(self.refused(loop, "https://cdn.freesound.org/a.mp3")))
        self.assertEqual(len(loop.connected), 2)
        chain = FakeNet(pages={("cdn.freesound.org", f"/{index}.mp3"): (301, {"Location": f"/{index + 1}.mp3"}, b"") for index in range(20)})
        self.assertIn("redirects", str(self.refused(chain, "https://cdn.freesound.org/0.mp3")))
        self.assertEqual(len(chain.connected), library.MAX_REDIRECTS + 1)

    def test_private_and_special_addresses_are_never_contacted(self):
        for address in ("127.0.0.1", "10.1.2.3", "172.16.0.9", "192.168.1.20", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.251",
                        "240.0.0.1", "255.255.255.255", "198.18.0.1", "::1", "::", "fe80::1", "fc00::1", "fd12:3456::1", "ff02::1",
                        "2001:db8::1", "::ffff:10.0.0.1", "::ffff:127.0.0.1", "::ffff:169.254.169.254", "64:ff9b::a00:1",
                        "2002:a00:1::1", "not-an-address"):
            with self.subTest(address=address):
                net = FakeNet(answers={"cdn.freesound.org": [address]})
                self.assertIn("not public", str(self.refused(net, PREVIEW)))
                self.assertEqual(net.connected, [])
                mixed = FakeNet(answers={"cdn.freesound.org": [CDN[0], address]})
                self.refused(mixed, PREVIEW)
                self.assertEqual(mixed.connected, [], "one bad answer refuses the host, even beside a public one")
        empty = FakeNet(answers={"cdn.freesound.org": []})
        self.refused(empty, PREVIEW)
        self.assertEqual(empty.connected, [])

        def broken(host, port):
            raise OSError("no such host")
        self.refused(FakeNet(), PREVIEW, resolver=broken)

    def test_a_dns_answer_that_changes_cannot_redirect_the_connection(self):
        # Rebinding: the first lookup is public, any later one points inside. The name is looked up once per hop and the
        # connection goes to that checked address.
        net = FakeNet(answers={"cdn.freesound.org": lambda count: [CDN[0]] if count == 1 else ["127.0.0.1"]})
        self.assertEqual(net.download(PREVIEW), BODY)
        self.assertEqual(net.resolved, [("cdn.freesound.org", 443)])
        self.assertEqual(net.connected, [(CDN[0], "cdn.freesound.org")])
        # A redirect to the same host is a new hop: it is looked up again, and the inside answer is refused.
        again = FakeNet(pages={("cdn.freesound.org", "/start.mp3"): (302, {"Location": PREVIEW}, b"")},
                        answers={"cdn.freesound.org": lambda count: [CDN[0]] if count == 1 else ["127.0.0.1"]})
        self.refused(again, "https://cdn.freesound.org/start.mp3")
        self.assertEqual(again.connected, [(CDN[0], "cdn.freesound.org")])

    def test_the_connected_peer_must_be_the_checked_address(self):
        for peer in ("10.0.0.7", CDN[1], "::ffff:10.0.0.7", None):
            with self.subTest(peer=peer):
                net = FakeNet(peers={CDN[0]: peer})
                self.assertIn("unexpected peer", str(self.refused(net, PREVIEW)))
                self.assertEqual(net.sent, [], "nothing is sent to a peer that is not the checked address")
                self.assertTrue(net.connections[0].closed)
        fallback = FakeNet(refused={CDN[0]})
        self.assertEqual(fallback.download(PREVIEW), BODY)
        self.assertEqual(fallback.connected, [(CDN[0], "cdn.freesound.org"), (CDN[1], "cdn.freesound.org")],
                         "a refused connection tries the next checked address, never a new lookup")
        self.assertEqual(len(fallback.resolved), 1)
        nowhere = FakeNet(refused=set(CDN))
        self.assertIn("could not connect", str(self.refused(nowhere, PREVIEW)))

    def test_the_pinned_connection_dials_the_address_and_checks_the_peer(self):
        class Raw:
            def __init__(self, peer):
                self.peer, self.closed = peer, False

            def getpeername(self):
                return (self.peer, 443)

            def close(self):
                self.closed = True

        class Context:
            def __init__(self):
                self.wrapped = []

            def wrap_socket(self, raw, server_hostname=None):
                self.wrapped.append((raw, server_hostname))
                return raw
        for peer, ok in ((CDN[0], True), ("10.0.0.7", False), ("151.101.66.132", False)):
            with self.subTest(peer=peer):
                dialed, raw, context = [], Raw(peer), Context()

                def dial(address, timeout=None, *rest):
                    dialed.append(address)
                    return raw
                connection = library.PinnedHTTPS(CDN[0], "cdn.freesound.org", 5.0, context=context)
                with mock.patch.object(library.socket, "create_connection", dial):
                    if ok:
                        connection.connect()
                        self.assertEqual(connection.peer, CDN[0])
                        self.assertEqual(context.wrapped, [(raw, "cdn.freesound.org")], "TLS checks the name's certificate")
                    else:
                        with self.assertRaises(library.LibraryError):
                            connection.connect()
                        self.assertTrue(raw.closed)
                        self.assertEqual(context.wrapped, [], "no TLS handshake with an unexpected peer")
                self.assertEqual(dialed, [(CDN[0], 443)], "the checked address, never the name")

    def test_a_proxy_that_would_hide_the_peer_fails_closed(self):
        for proxies in ({"https": "http://proxy.local:8080"}, {"all": "socks5://proxy.local:1080"}, {"HTTPS": "http://proxy.local:3128"}):
            with self.subTest(proxies=proxies):
                net = FakeNet()
                self.assertIn("proxy", str(self.refused(net, PREVIEW, proxies=lambda proxies=proxies: proxies)))
                self.assertEqual((net.resolved, net.connected), ([], []))
        bypassed = FakeNet()
        self.assertEqual(bypassed.download(PREVIEW, proxies=lambda: {"https": "http://proxy.local:8080"}, bypass=lambda host: True), BODY)
        self.assertEqual(FakeNet().download(PREVIEW, proxies=lambda: {"http": "http://proxy.local:8080"}), BODY, "an HTTP-only proxy is not used")

    def test_size_bounds_hold(self):
        big = FakeNet(pages={("cdn.freesound.org", "/previews/1/1_1-hq.mp3"): (200, {"Content-Length": str(library.MAX_DOWNLOAD + 1)}, BODY)})
        self.refused(big, PREVIEW)
        self.assertEqual(big.responses[0].reads, [], "an announced oversize body is not read")
        self.refused(FakeNet(pages={("cdn.freesound.org", "/previews/1/1_1-hq.mp3"): (200, {"Content-Length": "-5"}, BODY)}), PREVIEW)
        self.refused(FakeNet(pages={("cdn.freesound.org", "/previews/1/1_1-hq.mp3"): (200, {}, b"ID3" * 10)}), PREVIEW)
        with mock.patch.object(library, "MAX_DOWNLOAD", 2048):
            unannounced = FakeNet(pages={("cdn.freesound.org", "/previews/1/1_1-hq.mp3"): (200, {}, b"\x00" * 5000)})
            self.refused(unannounced, PREVIEW)
            self.assertEqual(unannounced.responses[0].reads, [2049], "reads stop one byte past the limit")


class LoopTests(unittest.TestCase):
    def test_a_long_bed_is_cut_to_60_s_and_its_end_folds_into_its_start(self):
        import numpy
        rate = 1000
        data = numpy.linspace(-0.5, 0.5, 90 * rate, dtype=numpy.float32)[:, None].repeat(2, axis=1)
        looped = library.loop_crossfade(data, rate)
        self.assertEqual(looped.shape[0], 60 * rate)
        frames = int(1.5 * rate)
        ramp = numpy.linspace(0.0, math.pi / 2, frames)[:, None]
        cut = data[: int(61.5 * rate)]
        expected = cut[:frames] * numpy.sin(ramp) + cut[-frames:] * numpy.cos(ramp)
        self.assertTrue(numpy.allclose(looped[:frames], expected, atol=1e-5), "equal-power crossfade of the tail over the head")
        self.assertAlmostEqual(float(looped[0, 0]), float(cut[-frames, 0]), places=4, msg="the loop starts where the cut-off tail was")
        self.assertAlmostEqual(float(looped[-1, 0]), float(cut[-frames - 1, 0]), places=4, msg="and ends just before it: no jump")

    def test_a_short_bed_is_repeated_to_30_s_and_a_tiny_one_refused(self):
        import numpy
        rate = 1000
        looped = library.loop_crossfade(numpy.random.default_rng(1).uniform(-0.3, 0.3, (12 * rate, 2)).astype(numpy.float32), rate)
        self.assertGreaterEqual(looped.shape[0], 30 * rate)
        self.assertLessEqual(looped.shape[0], 60 * rate)
        with self.assertRaises(library.LibraryError):
            library.loop_crossfade(numpy.zeros((2 * rate, 2), dtype=numpy.float32), rate)


class IngestTests(unittest.TestCase):
    def test_files_go_by_effect_name_or_music_folder(self):
        self.assertEqual(library.slot_for(Path("x/Rain.wav"))["relative"], "sfx/ambient/rain.wav")
        self.assertEqual(library.slot_for(Path("x/Water Turbine.mp3"))["relative"], "sfx/ambient/water_turbine_roar.wav")
        self.assertEqual(library.slot_for(Path("x/act-sub-drop.flac"))["relative"], "sfx/transitions/act_sub_drop.wav")
        self.assertEqual(library.slot_for(Path("x/hud_type_click.ogg"))["kind"], "ui")
        self.assertEqual(library.slot_for(Path("x/dark_suspense/My Cello.mp3"))["relative"], "music/02_problem_crisis/my_cello.wav")
        self.assertEqual(library.slot_for(Path("x/04_dark_engineering/a.wav"))["name"], "04_dark_engineering")
        self.assertIsNone(library.slot_for(Path("x/holiday.wav")))

    def test_ingest_and_analyze_only_keep_the_source(self):
        with TemporaryDirectory() as temp:
            mine, root = Path(temp) / "mine", Path(temp) / "assets"
            (mine / "outro_open_loop").mkdir(parents=True)
            for path in (mine / "stat_card_pop.wav", mine / "outro_open_loop" / "pad.wav", mine / "notes.txt", mine / "unknown.wav"):
                path.write_bytes(b"x")

            def convert(ffmpeg, source, target, kind):
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)

            def analyzer(ffmpeg, path, kind):
                return {"duration_sec": 0.3, "r_vocal": 0.4, "measurement_mode": audiolib.MODES[kind], "measured_level": -3.0, "true_peak_dbtp": -2.5}
            counts = library.ingest(root, mine, "ffmpeg", log=lambda _line: None, convert_file=convert, analyzer=analyzer)
            self.assertEqual(counts, {"done": 2, "skipped": 1})
            ui = audiolib.load_manifest(root / "sfx" / "manifest.json")["ui/stat_card_pop.wav"]
            self.assertEqual((ui["measurement_mode"], ui["source"]), ("sample_peak_dbfs", {"provider": "local", "original": "stat_card_pop.wav"}))
            self.assertIn("06_outro_open_loop/pad.wav", audiolib.load_manifest(root / "music" / "manifest.json"))
            (root / "sfx" / "transitions").mkdir(parents=True)
            (root / "sfx" / "transitions" / "act_sub_drop.wav").write_bytes(b"x")
            self.assertEqual(library.analyze_all(root, "ffmpeg", log=lambda _line: None, analyzer=analyzer), 3)
            manifest = audiolib.load_manifest(root / "sfx" / "manifest.json")
            self.assertEqual(manifest["ui/stat_card_pop.wav"]["source"]["original"], "stat_card_pop.wav", "kept on re-measure")
            self.assertEqual(manifest["transitions/act_sub_drop.wav"]["measurement_mode"], "max_momentary_lufs")
            self.assertEqual(library.summary(root)["ui"], (1, 12))


@unittest.skipUnless(FFMPEG, "needs FFmpeg")
class RealFfmpegTests(unittest.TestCase):
    def test_ingest_converts_loops_and_measures_each_kind(self):
        with TemporaryDirectory() as temp:
            mine, root = Path(temp) / "mine", Path(temp) / "assets"
            mine.mkdir()
            for name, source, seconds in (("rain.wav", "anoisesrc=c=pink:a=0.3:seed=5", 20), ("act_sub_drop.wav", "sine=f=55", 1.0),
                                          ("stat_card_pop.wav", "sine=f=1900", 0.2)):
                subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", f"{source}:d={seconds}", "-ar", "44100", "-ac", "1",
                                str(mine / name)], check=True)
            counts = library.ingest(root, mine, FFMPEG, log=lambda _line: None)
            self.assertEqual(counts["done"], 3)
            manifest = audiolib.load_manifest(root / "sfx" / "manifest.json")
            rain, drop, pop = manifest["ambient/rain.wav"], manifest["transitions/act_sub_drop.wav"], manifest["ui/stat_card_pop.wav"]
            self.assertEqual([entry["measurement_mode"] for entry in (rain, drop, pop)], ["integrated_lufs", "max_momentary_lufs", "sample_peak_dbfs"])
            self.assertTrue(30.0 <= rain["duration_sec"] <= 60.0, rain["duration_sec"])
            self.assertLess(drop["r_vocal"], 0.05)
            self.assertGreater(pop["r_vocal"], 0.9)
            # FFmpeg's sine source peaks at 1/8 (-18 dBFS); spread from mono to both channels it loses 3 dB.
            self.assertAlmostEqual(pop["measured_level"], -21.0, delta=1.0, msg="the click's sample peak, not its loudness")
            data, rate = library.read_wav(root / "sfx" / "ambient" / "rain.wav")
            self.assertEqual((rate, data.shape[1]), (48_000, 2))


if __name__ == "__main__":
    unittest.main()
