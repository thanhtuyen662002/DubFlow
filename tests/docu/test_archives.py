"""Licensed archive pictures and films: Wikimedia Commons and the Internet Archive (#1200, ADR-0071).

The archives' answers are trimmed copies of real ones (2026-12-08); no test reaches the network.
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from urllib.parse import parse_qs, urlsplit

from engine.dubflow.docu import archives, clean_tools, intake, roughcut
from engine.dubflow.docu.archives import ArchiveError
from engine.dubflow.docu.project import DocuError, load_spec, spec_path
from engine.dubflow.mcp.server import TOOLS, _SOURCE

from test_roughcut import _project

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 64
MPEG = b"\x00\x00\x01\xba" + b"\x00" * 64


def _meta(**values: str) -> dict:
    return {key: {"value": value, "source": "commons-desc-page"} for key, value in values.items()}


def _page(index: int, title: str, width: int, mime: str = "image/jpeg", **meta: str) -> dict:
    name = title[5:].replace(" ", "_")
    return {"pageid": 1000 + index, "ns": 6, "title": title, "index": index, "imageinfo": [{
        "size": 380_000, "width": width, "height": round(width * 0.66), "url": f"https://upload.wikimedia.org/wikipedia/commons/a/ab/{name}",
        "descriptionurl": f"https://commons.wikimedia.org/wiki/{title.replace(' ', '_')}", "mime": mime,
        "thumburl": f"https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/{name}/480px-{name}",
        "extmetadata": _meta(**meta)}]}


BUNDESARCHIV = "File:Bundesarchiv Bild 183-1989-1023-022, Leipzig, Montagsdemonstration.jpg"
COMMONS = {"batchcomplete": True, "query": {"pages": [
    _page(2, "File:1989-11-Leipzig-Montagsdemonstration.jpg", 4877, License="cc-by-sa-4.0", LicenseShortName="CC BY-SA 4.0",
          LicenseUrl="https://creativecommons.org/licenses/by-sa/4.0", Artist='<a href="//commons.wikimedia.org/wiki/User:X">Friedrich Gahlbeck</a>',
          ObjectName="Montagsdemonstration Leipzig", ImageDescription="<p>Monday demonstration, Leipzig, November&nbsp;1989</p>",
          DateTimeOriginal="1989-11", Restrictions="personality"),
    _page(1, BUNDESARCHIV, 779, License="cc-by-sa-3.0-de", LicenseShortName="CC BY-SA 3.0 de",
          LicenseUrl="https://creativecommons.org/licenses/by-sa/3.0/de/deed.en", Artist="Friedrich Gahlbeck",
          Credit="Bundesarchiv, Bild 183-1989-1023-022", ImageDescription="Leipzig, Montagsdemonstration, 23. Oktober 1989",
          Restrictions=""),
    _page(3, "File:Bundesarchiv Bild 183-1989-1218-037 Colorized.png", 260, "image/png", License="cc-by-sa-4.0",
          LicenseShortName="CC BY-SA 4.0"),
    _page(4, "File:Leipzig NC.jpg", 3000, License="cc-by-nc-sa-4.0", LicenseShortName="CC BY-NC-SA 4.0"),
    _page(5, "File:Leipzig GFDL.jpg", 3000, License="gfdl", LicenseShortName="GFDL"),
]}}
ARCHIVE_SEARCH = {"responseHeader": {"status": 0}, "response": {"numFound": 5, "start": 0, "docs": [
    {"identifier": "gov.archives.arc.68514", "title": "Berlin Wall, 1961", "creator": ["U.S. Information Agency"], "year": 1961,
     "licenseurl": "http://creativecommons.org/licenses/publicdomain/", "description": "<p>Newsreel: <b>the wall</b> goes up.</p>"},
    {"identifier": "gov.archives.arc.44317.2", "title": "Germany 1961", "licenseurl": "http://creativecommons.org/publicdomain/zero/1.0/"},
    {"identifier": "ALCFJimHubbardFilmsJimHubbardsBerlinClip6746", "title": "Berlin clip",
     "licenseurl": "https://creativecommons.org/licenses/by-nc-nd/4.0/"},
    {"identifier": "horaceLongTheBerlinWallinSeoul", "licenseurl": "http://creativecommons.org/licenses/by-nc-sa/2.5/"},
    {"identifier": "../escape", "licenseurl": "http://creativecommons.org/publicdomain/zero/1.0/"},
]}}
ARCHIVE_META = {"metadata": {"identifier": "gov.archives.arc.68514", "title": "Berlin Wall, 1961", "creator": "U.S. Information Agency",
                             "date": "1961", "licenseurl": "http://creativecommons.org/licenses/publicdomain/",
                             "description": "Newsreel: the wall goes up."},
                "files": [
                    {"name": "__ia_thumb.jpg", "source": "original", "format": "Item Tile", "size": "5305"},
                    {"name": "gov.archives.arc.68514.gif", "source": "derivative", "format": "Animated GIF", "size": "289829"},
                    {"name": "gov.archives.arc.68514.ogv", "source": "derivative", "format": "Ogg Video", "size": "131982996",
                     "width": "400", "height": "300", "length": "1571.9"},
                    {"name": "gov.archives.arc.68514.mpeg", "source": "original", "format": "MPEG2", "size": "1278445388",
                     "width": "640", "height": "480", "length": "1571.86"},
                    {"name": "gov.archives.arc.68514.mpeg_meta.txt", "source": "original", "format": "Metadata", "size": "5728"},
                    {"name": "gov.archives.arc.68514.thumbs/gov.archives.arc.68514_000060.jpg", "source": "derivative",
                     "format": "Thumbnail", "size": "4697"}]}


class FakeHttp(archives.Http):
    """The archives' answers by host and path; ``files`` maps a download URL to its bytes."""

    def __init__(self, commons=COMMONS, search=ARCHIVE_SEARCH, meta=ARCHIVE_META, files=None, fail=()):
        super().__init__()
        self.commons, self.search, self.meta, self.files, self.fail = commons, search, meta, files or {}, fail
        self.asked: list[str] = []

    def json(self, url, hosts):
        self.asked.append(url)
        assert archives.allowed(url, hosts), url
        parts = urlsplit(url)
        if parts.hostname in self.fail:
            raise ArchiveError("Không kết nối được kho lưu trữ (URLError)")
        if parts.path == "/w/api.php":
            query = parse_qs(parts.query)
            if "titles" in query:
                pages = [page for page in self.commons["query"]["pages"] if page["title"] == query["titles"][0]]
                return {"query": {"pages": pages or [{"title": query["titles"][0], "missing": True}]}}
            return self.commons
        if parts.path == "/advancedsearch.php":
            return self.search
        if parts.path.startswith("/metadata/"):
            return self.meta
        raise AssertionError(url)

    def save(self, url, hosts, target, limit, cancelled=lambda: False):
        assert archives.allowed(url, hosts), url
        data = self.files[url]
        with open(target, "xb") as handle:
            handle.write(data)
        return len(data)


class LicenceTests(unittest.TestCase):
    def test_commons_licences(self):
        self.assertEqual(archives.commons_licence(_meta(License="cc-by-sa-3.0-de", LicenseShortName="CC BY-SA 3.0 de")),
                         {"kind": "by-sa", "name": "CC BY-SA 3.0 DE", "url": "https://creativecommons.org/licenses/by-sa/3.0/de/",
                          "attribution": True})
        self.assertEqual(archives.commons_licence(_meta(License="cc-by-4.0"))["name"], "CC BY 4.0")
        self.assertEqual(archives.commons_licence(_meta(License="cc-by-2.0"))["url"], "https://creativecommons.org/licenses/by/2.0/")
        self.assertEqual(archives.commons_licence(_meta(License="", LicenseShortName="CC BY-SA 2.5"))["name"], "CC BY-SA 2.5")
        self.assertEqual(archives.commons_licence(_meta(License="cc0"))["kind"], "cc0")
        self.assertEqual(archives.commons_licence(_meta(License="pd-old-70", LicenseShortName="Public domain"))["kind"], "pd")
        self.assertFalse(archives.commons_licence(_meta(License="pd"))["attribution"])
        for code, short in (("cc-by-nc-sa-4.0", "CC BY-NC-SA 4.0"), ("cc-by-nd-4.0", "CC BY-ND 4.0"), ("gfdl", "GFDL"),
                            ("", ""), ("fal", "Free Art License")):
            self.assertIsNone(archives.commons_licence(_meta(License=code, LicenseShortName=short)), code)

    def test_internet_archive_licences(self):
        self.assertEqual(archives.archive_licence("http://creativecommons.org/publicdomain/zero/1.0/")["kind"], "cc0")
        self.assertEqual(archives.archive_licence("http://creativecommons.org/licenses/publicdomain/")["kind"], "pd")
        self.assertEqual(archives.archive_licence("https://creativecommons.org/publicdomain/mark/1.0/")["kind"], "pd")
        self.assertEqual(archives.archive_licence("https://creativecommons.org/licenses/by-sa/2.0/de/")["name"], "CC BY-SA 2.0 DE")
        self.assertEqual(archives.archive_licence("http://creativecommons.org/licenses/by/4.0")["name"], "CC BY 4.0")
        for url in ("https://creativecommons.org/licenses/by-nc-nd/4.0/", "http://creativecommons.org/licenses/by-nc/3.0/", "",
                    None, "https://example.org/publicdomain/zero/", "https://creativecommons.org/licenses/by-sa/4.0/evil"):
            self.assertIsNone(archives.archive_licence(url), url)

    def test_licences_given_by_hand(self):
        self.assertEqual(archives.checked_licence("CC BY-SA 3.0 DE"), {"name": "CC BY-SA 3.0 DE", "url": "", "kind": "by-sa"})
        self.assertEqual(archives.checked_licence({"name": "Public domain", "url": "https://example.org/pd"})["kind"], "pd")
        self.assertEqual(archives.checked_licence("CC BY-NC 4.0"), {"name": "CC BY-NC 4.0", "url": ""})
        self.assertIsNone(archives.checked_licence(None))
        self.assertIsNone(archives.checked_licence(""))
        for bad in ("x", "C" * 41, {"name": "CC BY 4.0", "url": "javascript:alert(1)"}, 42, ["CC BY"]):
            with self.assertRaises(DocuError):
                archives.checked_licence(bad)
        self.assertEqual(archives.licence_line({"name": "Public domain", "kind": "pd", "url": "https://x.org/pd"}, language="de"),
                         "Gemeinfrei")
        self.assertEqual(archives.licence_line({"name": "CC BY 4.0", "url": "https://creativecommons.org/licenses/by/4.0/"}, link=True),
                         "CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)")


class NetworkTests(unittest.TestCase):
    def test_only_the_archives_own_https_hosts(self):
        for url in ("https://commons.wikimedia.org/w/api.php?x=1", "https://upload.wikimedia.org/wikipedia/commons/a/ab/x.jpg"):
            self.assertTrue(archives.allowed(url, archives.COMMONS_HOSTS), url)
        for url in ("https://archive.org/download/x/y.mp4", "https://ia800300.us.archive.org/0/items/x/y.mp4",
                    "https://dn721307.ca.archive.org/0/items/x/y.mpeg"):
            self.assertTrue(archives.allowed(url, archives.ARCHIVE_HOSTS), url)
        for url, hosts in (("http://commons.wikimedia.org/w/api.php", archives.COMMONS_HOSTS),
                           ("https://evil.wikimedia.org/x.jpg", archives.COMMONS_HOSTS),
                           ("https://commons.wikimedia.org.evil.com/x", archives.COMMONS_HOSTS),
                           ("https://user:pw@upload.wikimedia.org/x.jpg", archives.COMMONS_HOSTS),
                           ("https://upload.wikimedia.org:8443/x.jpg", archives.COMMONS_HOSTS),
                           ("https://evilarchive.org/x", archives.ARCHIVE_HOSTS),
                           ("https://archive.org.evil.com/x", archives.ARCHIVE_HOSTS),
                           ("https://archive.org/x", archives.COMMONS_HOSTS),
                           ("file:///C:/Windows/win.ini", archives.ARCHIVE_HOSTS)):
            self.assertFalse(archives.allowed(url, hosts), url)

    def test_a_redirect_off_the_archive_is_refused(self):
        handler = archives._Redirects(archives.ARCHIVE_HOSTS)
        with self.assertRaises(ArchiveError):
            handler.redirect_request(None, None, 302, "Found", {}, "https://evil.example/x.mp4")
        with self.assertRaises(ArchiveError):
            handler.redirect_request(None, None, 302, "Found", {}, "http://ia800300.us.archive.org/x.mp4")

    def test_busy_archives_are_tried_once_more_after_their_wait(self):
        from email.message import Message
        from unittest import mock
        from urllib.error import HTTPError

        def busy(code, wait=None):
            headers = Message()
            if wait:
                headers["Retry-After"] = wait
            return HTTPError("https://upload.wikimedia.org/x.jpg", code, "busy", headers, None)

        class Opener:
            def __init__(self, answers):
                self.answers = list(answers)

            def open(self, request, timeout):
                answer = self.answers.pop(0)
                if isinstance(answer, Exception):
                    raise answer
                return answer

        waits = []
        http = archives.Http(sleep=waits.append)
        with mock.patch.object(archives, "build_opener", lambda *handlers: Opener([busy(429, "120"), "ok"])):
            self.assertEqual(http._open("https://upload.wikimedia.org/x.jpg", archives.COMMONS_HOSTS), "ok")
        self.assertEqual(waits, [30])
        with mock.patch.object(archives, "build_opener", lambda *handlers: Opener([busy(503), busy(429)])):
            with self.assertRaisesRegex(ArchiveError, "HTTP 429"):
                http._open("https://upload.wikimedia.org/x.jpg", archives.COMMONS_HOSTS)
        self.assertEqual(waits, [30, 5])
        with mock.patch.object(archives, "build_opener", lambda *handlers: Opener([busy(404)])):
            with self.assertRaisesRegex(ArchiveError, "HTTP 404"):
                http._open("https://upload.wikimedia.org/x.jpg", archives.COMMONS_HOSTS)
        self.assertEqual(len(waits), 2)

    def test_retry_after_as_wikimedia_sends_it(self):
        # #1307: Wikimedia has sent "11.000"; a date or nothing waits the default, a long wait at most 30 s.
        self.assertEqual(archives.retry_wait("11.000"), 11.0)
        self.assertEqual(archives.retry_wait("7"), 7.0)
        self.assertEqual(archives.retry_wait("600"), archives.RETRY_WAIT_MAX)
        for value in (None, "", "Wed, 21 Oct 2026 07:28:00 GMT", "-3", "nan"):
            self.assertEqual(archives.retry_wait(value), archives.RETRY_WAIT, value)

    def test_the_user_agent_gives_a_contact_link(self):
        # #1307: the Wikimedia User-Agent policy's "<client>/<version> (<contact>)"; without a contact link a client is
        # "unidentified" and held to 10 requests a minute per IP address.
        self.assertRegex(archives.USER_AGENT, r"^DubFlow/\d+\.\d+ \(https://github\.com/[^ ;)]+; [^)]+\)$")

    def test_a_busy_archive_leaves_no_empty_folder(self):
        class Busy(FakeHttp):
            def save(self, url, hosts, target, limit, cancelled=lambda: False):
                raise ArchiveError("Kho lưu trữ đang bận (HTTP 429); thử lại sau ít phút")

        with TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ArchiveError, "HTTP 429"):
                archives.download("commons", BUNDESARCHIV, folder=Path(temp), http=Busy())
            self.assertEqual(list(Path(temp).iterdir()), [])
            url = COMMONS["query"]["pages"][1]["imageinfo"][0]["url"]
            kept = Path(archives.download("commons", BUNDESARCHIV, folder=Path(temp), http=FakeHttp(files={url: JPEG}))["path"])
            with self.assertRaises(ArchiveError):
                archives.download("commons", BUNDESARCHIV, folder=Path(temp), http=Busy())
            self.assertEqual(kept.read_bytes(), JPEG)  # a folder holding an earlier download stays as it was

    def test_a_download_stops_at_its_cap(self):
        class Response(io.BytesIO):
            def __init__(self, data, length=None):
                super().__init__(data)
                self.headers = {"Content-Length": length} if length else {}

        with TemporaryDirectory() as temp:
            http = archives.Http()
            http._open = lambda url, hosts: Response(b"x" * 3000)
            with self.assertRaises(ArchiveError):
                http.save("https://archive.org/download/x/y.mp4", archives.ARCHIVE_HOSTS, Path(temp) / "a", 2000)
            http._open = lambda url, hosts: Response(b"", length="5000")
            with self.assertRaises(ArchiveError):
                http.save("https://archive.org/download/x/y.mp4", archives.ARCHIVE_HOSTS, Path(temp) / "b", 2000)
            http._open = lambda url, hosts: Response(b"y" * 1500)
            self.assertEqual(http.save("https://archive.org/download/x/y.mp4", archives.ARCHIVE_HOSTS, Path(temp) / "c", 2000), 1500)
        with self.assertRaises(ArchiveError):
            archives.Http().json("https://example.org/w/api.php", archives.COMMONS_HOSTS)


class SearchTests(unittest.TestCase):
    def test_commons_pictures_with_reusable_licences_in_search_order(self):
        http = FakeHttp()
        found = archives.search("Montagsdemonstration Leipzig", source="commons", http=http)
        query = parse_qs(urlsplit(http.asked[0]).query)
        self.assertEqual(query["gsrsearch"], ["Montagsdemonstration Leipzig filetype:bitmap"])
        self.assertEqual(query["gsrnamespace"], ["6"])
        # The 260 px picture is too narrow; NC and GFDL never come back.
        self.assertEqual([item["id"] for item in found["results"]], [BUNDESARCHIV, "File:1989-11-Leipzig-Montagsdemonstration.jpg"])
        first, second = found["results"]
        self.assertEqual(first["licence"]["name"], "CC BY-SA 3.0 DE")
        self.assertEqual(first["title"], "Bundesarchiv Bild 183-1989-1023-022, Leipzig, Montagsdemonstration")
        self.assertEqual(first["credit_line"], "Bundesarchiv, Bild 183-1989-1023-022")
        self.assertNotIn("restrictions", first)
        self.assertEqual(second["creator"], "Friedrich Gahlbeck")
        self.assertEqual(second["title"], "Montagsdemonstration Leipzig")
        self.assertEqual(second["description"], "Monday demonstration, Leipzig, November 1989")
        self.assertEqual(second["restrictions"], ["personality"])
        self.assertTrue(second["page_url"].startswith("https://commons.wikimedia.org/wiki/File:"))
        narrow = archives.search("Montagsdemonstration Leipzig", source="commons", min_width=0, http=FakeHttp())
        self.assertEqual(len(narrow["results"]), 3)

    def test_internet_archive_items_and_their_files(self):
        found = archives.search("Berlin Wall", source="archive", media="video", with_files=True, http=FakeHttp())
        self.assertEqual([item["id"] for item in found["results"]], ["gov.archives.arc.68514", "gov.archives.arc.44317.2"])
        first = found["results"][0]
        self.assertEqual(first["licence"]["kind"], "pd")
        self.assertEqual(first["creator"], "U.S. Information Agency")
        self.assertEqual(first["description"], "Newsreel: the wall goes up.")
        self.assertEqual(first["page_url"], "https://archive.org/details/gov.archives.arc.68514")
        # The original MPEG2 (640x480) before the 400x300 Ogg copy; thumbnails, GIFs and text are no sources.
        self.assertEqual([entry["name"] for entry in first["files"]], ["gov.archives.arc.68514.mpeg", "gov.archives.arc.68514.ogv"])
        self.assertEqual(first["files"][0]["seconds"], 1571.9)

    def test_one_archive_down_still_answers_from_the_other(self):
        found = archives.search("Berlin Wall", http=FakeHttp(fail=("archive.org",)))
        self.assertTrue(found["results"])
        self.assertIn("archive", found["errors"])
        with self.assertRaises(ArchiveError):
            archives.search("Berlin Wall", http=FakeHttp(fail=("archive.org", "commons.wikimedia.org")))

    def test_bad_requests(self):
        for kwargs in ({"query": "x"}, {"query": "ok", "source": "flickr"}, {"query": "ok", "media": "audio"}, {"query": "ok", "limit": 0},
                       {"query": "ok", "limit": True}, {"query": "ok", "limit": 51}, {"query": "ok", "min_width": -1},
                       {"query": "a\x00b"}):
            with self.assertRaises(ArchiveError, msg=kwargs):
                archives.search(http=FakeHttp(), **kwargs)


class DownloadTests(unittest.TestCase):
    def test_a_commons_picture_with_its_attribution(self):
        url = COMMONS["query"]["pages"][1]["imageinfo"][0]["url"]
        with TemporaryDirectory() as temp:
            got = archives.download("commons", BUNDESARCHIV, folder=Path(temp), http=FakeHttp(files={url: JPEG}))
            path = Path(got["path"])
            self.assertEqual(path.parent.parent, Path(temp))
            self.assertTrue(path.parent.name.startswith("commons-Bundesarchiv_Bild_183-1989-1023-022"))
            self.assertEqual(path.read_bytes(), JPEG)
            self.assertFalse(list(path.parent.glob("*.partial")))
            info = json.loads((path.parent / "info.json").read_text(encoding="utf-8"))
            self.assertEqual(info["licence"]["name"], "CC BY-SA 3.0 DE")
            self.assertEqual(info["creator"], "Friedrich Gahlbeck")
            self.assertEqual(info["platform"], "Wikimedia Commons")
            self.assertEqual(got["source"], {"image": str(path), "title": info["title"], "url": info["page_url"],
                                             "creator": "Friedrich Gahlbeck",
                                             "description": "Leipzig, Montagsdemonstration, 23. Oktober 1989"})
            self.assertNotIn("warning", got)
            # What it records becomes the source's credit, with its licence.
            filled = intake._with_download({"image": str(path)})
            self.assertEqual(filled["licence"]["kind"], "by-sa")
            credit = intake._credit(filled)
            self.assertEqual((credit["creator"], credit["platform"], credit["rights"]), ("Friedrich Gahlbeck", "Wikimedia Commons", "cc"))

    def test_the_licence_is_read_again_and_the_bytes_checked(self):
        pages = COMMONS["query"]["pages"]
        with TemporaryDirectory() as temp:
            with self.assertRaises(ArchiveError):
                archives.download("commons", "File:Leipzig NC.jpg", folder=Path(temp), http=FakeHttp())
            with self.assertRaises(ArchiveError):
                archives.download("commons", "File:Missing.jpg", folder=Path(temp), http=FakeHttp())
            with self.assertRaises(ArchiveError):
                archives.download("commons", "Leipzig.jpg", folder=Path(temp), http=FakeHttp())
            url = pages[1]["imageinfo"][0]["url"]
            with self.assertRaises(ArchiveError):
                archives.download("commons", BUNDESARCHIV, folder=Path(temp), http=FakeHttp(files={url: b"<html>not a picture</html>"}))
            self.assertFalse([path for path in Path(temp).rglob("*") if path.is_file()])
            self.assertEqual(list(Path(temp).iterdir()), [])  # #1307: and no empty folder left behind
            restricted = pages[0]["imageinfo"][0]["url"]
            got = archives.download("commons", pages[0]["title"], folder=Path(temp), http=FakeHttp(files={restricted: JPEG}))
            self.assertIn("personality", got["warning"])

    def test_an_internet_archive_film(self):
        best = "https://archive.org/download/gov.archives.arc.68514/gov.archives.arc.68514.mpeg"
        copy = "https://archive.org/download/gov.archives.arc.68514/gov.archives.arc.68514.ogv"
        with TemporaryDirectory() as temp:
            got = archives.download("archive", "gov.archives.arc.68514", folder=Path(temp), http=FakeHttp(files={best: MPEG}))
            self.assertEqual(Path(got["path"]).name, "gov.archives.arc.68514.mpeg")
            self.assertEqual(got["source"]["video"], got["path"])
            self.assertEqual(got["licence"]["kind"], "pd")
            self.assertEqual(got["info"]["file_url"], best)
            chosen = archives.download("archive", "gov.archives.arc.68514", folder=Path(temp), file="gov.archives.arc.68514.ogv",
                                       http=FakeHttp(files={copy: b"OggS" + b"\x00" * 30}))
            self.assertTrue(chosen["path"].endswith(".ogv"))
            for bad in ({"file": "gov.archives.arc.68514.mpeg_meta.txt"}, {"file": "../x.mp4"}):
                with self.assertRaises(ArchiveError):
                    archives.download("archive", "gov.archives.arc.68514", folder=Path(temp), http=FakeHttp(), **bad)
            with self.assertRaises(ArchiveError):
                archives.download("archive", "../etc", folder=Path(temp), http=FakeHttp())
            closed = {**ARCHIVE_META, "metadata": {**ARCHIVE_META["metadata"], "licenseurl": "https://creativecommons.org/licenses/by-nc/4.0/"}}
            with self.assertRaises(ArchiveError):
                archives.download("archive", "gov.archives.arc.68514", folder=Path(temp), http=FakeHttp(meta=closed))
            with self.assertRaises(ArchiveError):
                archives.download("flickr", "x", folder=Path(temp), http=FakeHttp())

    @unittest.skipUnless(os.name == "nt", "a junction is a Windows link")
    def test_no_writing_through_a_junction(self):
        import _winapi
        url = COMMONS["query"]["pages"][1]["imageinfo"][0]["url"]
        with TemporaryDirectory() as temp:
            outside, base = Path(temp) / "outside", Path(temp) / "base"
            outside.mkdir()
            base.mkdir()
            _winapi.CreateJunction(str(outside), str(base / "link"))
            with self.assertRaises(ArchiveError):
                archives.download("commons", BUNDESARCHIV, folder=base / "link", http=FakeHttp(files={url: JPEG}))
            name = "commons-" + archives._SAFE.sub("_", BUNDESARCHIV.removeprefix("File:"))[:80].strip("._")
            _winapi.CreateJunction(str(outside), str(base / name))
            with self.assertRaises(ArchiveError):
                archives.download("commons", BUNDESARCHIV, folder=base, http=FakeHttp(files={url: JPEG}))
            self.assertFalse(list(outside.iterdir()))


class CreditTests(unittest.TestCase):
    LICENCE = {"name": "CC BY-SA 3.0 DE", "url": "https://creativecommons.org/licenses/by-sa/3.0/de/", "kind": "by-sa"}

    def test_credit_lines_name_title_author_licence_and_source(self):
        item = {"title": "Montagsdemonstration", "origin_url": "https://commons.wikimedia.org/wiki/File:A.jpg",
                "credit": {"creator": "Friedrich Gahlbeck", "platform": "Wikimedia Commons", "url": "https://commons.wikimedia.org/wiki/File:A.jpg",
                           "licence": self.LICENCE}}
        self.assertEqual(roughcut.credit_line(item), "\u201cMontagsdemonstration\u201d – Friedrich Gahlbeck (Wikimedia Commons) – "
                                                     "CC BY-SA 3.0 DE – https://commons.wikimedia.org/wiki/File:A.jpg")
        self.assertIn("CC BY-SA 3.0 DE (https://creativecommons.org/licenses/by-sa/3.0/de/)", roughcut.credit_line(item, licence_link=True))
        public = {**item, "credit": {**item["credit"], "licence": {"name": "Public domain", "kind": "pd", "url": ""}}}
        self.assertIn("Gemeinfrei", roughcut.credit_line(public, language="de"))
        plain = {"title": "Dam", "origin_url": "https://b23.tv/x", "credit": {"creator": "UP", "platform": "Bilibili", "url": "https://b23.tv/x"}}
        self.assertEqual(roughcut.credit_line(plain), "UP (Bilibili) – https://b23.tv/x")
        source = SimpleNamespace(title="Montagsdemonstration", origin_url=item["origin_url"], credit=item["credit"])
        self.assertEqual(clean_tools.footage_line(source), "• \u201cMontagsdemonstration\u201d – Friedrich Gahlbeck (Wikimedia Commons), "
                                                           "CC BY-SA 3.0 DE (https://creativecommons.org/licenses/by-sa/3.0/de/): "
                                                           "https://commons.wikimedia.org/wiki/File:A.jpg")
        self.assertEqual(clean_tools.footage_line(SimpleNamespace(title="Dam", origin_url="https://b23.tv/x", credit=plain["credit"])),
                         "• UP (Bilibili): https://b23.tv/x")

    def test_set_source_credit_records_and_removes_a_licence(self):
        with TemporaryDirectory() as temp:
            run, _spec, _plan = _project(Path(temp))
            got = intake.set_source_credit(run, "src_01", "NASA", "NASA", "https://images.nasa.gov/x", {"name": "Public domain"})
            self.assertEqual((got["credit"]["licence"]["kind"], got["credit"]["rights"]), ("pd", "public_domain"))
            spec = load_spec(spec_path(run))
            self.assertIn("Public domain", roughcut.description({"project_title": "T"}, {"chapters": []}, spec))
            got = intake.set_source_credit(run, "src_01", "NASA", licence="CC BY-NC 4.0")
            self.assertEqual(got["credit"]["rights"], "licensed")
            got = intake.set_source_credit(run, "src_01", "NASA", licence="")
            self.assertNotIn("licence", got["credit"])
            self.assertEqual(got["credit"]["rights"], "unknown")
            with self.assertRaises(DocuError):
                intake.set_source_credit(run, "src_01", "NASA", licence={"name": "CC BY", "url": "ftp://x"})

    def test_a_sites_own_terms_are_not_credited_as_a_licence(self):
        with TemporaryDirectory() as temp:
            video = Path(temp) / "a" / "source-media.mp4"
            video.parent.mkdir()
            video.write_bytes(b"\x00\x00\x00\x18ftypmp42")
            (video.parent / "info.json").write_text(json.dumps({"page_url": "https://www.skypixel.com/videos/x", "creator": "Pilot",
                                                                "platform": "SkyPixel", "licence": "SkyPixel Use"}), encoding="utf-8")
            self.assertNotIn("licence", intake._with_download({"video": str(video)}))
            (video.parent / "info.json").write_text(json.dumps({"creator": "Pilot", "licence": "CC BY 4.0", "title": "Ignored"}),
                                                    encoding="utf-8")
            filled = intake._with_download({"video": str(video)})
            self.assertEqual(filled["licence"]["kind"], "by")
            self.assertNotIn("title", filled)  # only an archive's record names the source

    def test_sources_take_a_licence_and_the_tools_are_listed(self):
        self.assertIn("licence", _SOURCE["properties"])
        names = {tool["name"]: tool for tool in TOOLS}
        self.assertTrue(names["search_archives"]["annotations"]["readOnlyHint"])
        self.assertEqual(names["download_archive_item"]["inputSchema"]["required"], ["source", "id"])
        self.assertIn("licence", names["set_source_credit"]["inputSchema"]["properties"])
        with TemporaryDirectory() as temp:
            video = Path(temp) / "a.mp4"
            video.write_bytes(b"\x00\x00\x00\x18ftypmp42")
            intake._check_sources([{"video": str(video), "licence": "CC BY 4.0"}])
            with self.assertRaisesRegex(DocuError, "Nguồn 1: .*giấy phép"):
                intake._check_sources([{"video": str(video), "licence": 5}])


if __name__ == "__main__":
    unittest.main()
