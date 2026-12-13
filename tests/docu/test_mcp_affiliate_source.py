"""MCP Nguồn sản phẩm through the open app (#1303): open_affiliate_source, scan_affiliate_page, get_affiliate_source_state
leave inbox requests the app answers; nothing scrolls, pages or calls a site."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import mcp_tools
from engine.dubflow.docu.project import DocuError
from engine.dubflow.mcp import affiliate_source as source, appseen
from engine.dubflow.mcp.activity import label
from engine.dubflow.mcp.server import INSTRUCTIONS, TOOLS, Server, serve

NOW = 1_797_156_000.0


class Clock:
    """A clock that moves only when the tool sleeps; ``on_sleep`` plays the app."""

    def __init__(self, on_sleep=None):
        self.time = NOW
        self.on_sleep = on_sleep

    def now(self):
        return self.time

    def sleep(self, seconds):
        self.time += seconds
        if self.on_sleep:
            self.on_sleep()


class AffiliateSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.inbox = self.root / "control" / "inbox"

    def tearDown(self):
        self.temp.cleanup()

    def call(self, name, args, clock=None, wait=0.0):
        clock = clock or Clock()
        return source.call(name, args, data_root=self.root, wait=wait, now=clock.now, sleep=clock.sleep, token=lambda: "0000abcd")

    def look(self, ago=2.0, pid=None):
        """The app's last look at its inbox (appseen)."""
        path = appseen.path(self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema_version": 1, "pid": pid if pid is not None else os.getpid(), "version": "1.2.42",
                                    "seen_at": NOW - ago}), encoding="utf-8")

    def answer(self, job_id, report):
        """The app took the request and answered (inbox.rs take_from + write_report)."""
        (self.inbox / "accepted").mkdir(parents=True, exist_ok=True)
        if (self.inbox / f"{job_id}.json").exists():
            (self.inbox / f"{job_id}.json").replace(self.inbox / "accepted" / f"{job_id}.json")
        (self.inbox / "results").mkdir(parents=True, exist_ok=True)
        (self.inbox / "results" / f"{job_id}.json").write_text(json.dumps({"schema_version": 1, "id": job_id, **report}), encoding="utf-8")

    def test_the_three_tools_are_listed_with_strict_schemas(self):
        tools = {tool["name"]: tool for tool in TOOLS}
        self.assertEqual(source.TOOL_NAMES, {"open_affiliate_source", "scan_affiliate_page", "get_affiliate_source_state"})
        for name in source.TOOL_NAMES:
            self.assertIn(name, tools)
            self.assertFalse(tools[name]["inputSchema"]["additionalProperties"], name)
        self.assertEqual(set(tools["open_affiliate_source"]["inputSchema"]["properties"]), {"url", "site", "keyword", "request"})
        self.assertEqual(tools["open_affiliate_source"]["inputSchema"]["properties"]["site"]["enum"],
                         ["shopee", "shopee_affiliate", "tiktok_shop", "tiktok_creator"])
        self.assertEqual(set(tools["scan_affiliate_page"]["inputSchema"]["properties"]), {"request"}, "a scan takes no page, scroll or count")
        self.assertEqual(tools["get_affiliate_source_state"]["inputSchema"]["properties"], {})
        self.assertTrue(tools["get_affiliate_source_state"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["scan_affiliate_page"]["annotations"]["readOnlyHint"])
        for word in ("never scrolls", "scroll"):
            self.assertIn(word, tools["open_affiliate_source"]["description"])
        self.assertIn("never scrolls", tools["scan_affiliate_page"]["description"])
        # list_affiliate_candidates no longer says only the user's button fills the store
        listing = tools["list_affiliate_candidates"]["description"]
        self.assertIn("scan_affiliate_page", listing)
        self.assertIn("never opens, scans or fetches a page", listing)
        self.assertIn("open_affiliate_source", INSTRUCTIONS)

    def test_only_shopee_and_tiktok_pages_of_the_allowlist_open(self):
        for url in ("https://shopee.vn/search?keyword=n%E1%BB%93i", "https://affiliate.shopee.vn/offer/product_offer/22372027456",
                    "https://www.tiktok.com/shop", "https://affiliate.tiktok.com/", "https://shopee.vn/Noi-chien-i.1.111"):
            self.assertEqual(source.page_url({"url": url}), url)
        for url in ("https://s.shopee.vn/AbC123", "https://shope.ee/9xYz", "https://vt.tiktok.com/ZSabc/", "https://vm.tiktok.com/x",
                    "https://www.1688.com/", "https://s.taobao.com/search?q=x", "http://shopee.vn/", "https://shopee.vn:8443/",
                    "https://user@shopee.vn/", "https://shopee.vn.evil.com/", "https://evil.com/?u=https://shopee.vn/",
                    "https://shopee.vn\\@evil.com/", "javascript:alert(1)", "", " ", 5):
            with self.assertRaises(DocuError, msg=repr(url)):
                source.page_url({"url": url})

    def test_a_site_opens_its_start_page_and_shopee_its_search(self):
        self.assertEqual(source.page_url({"site": "tiktok_creator"}), "https://affiliate.tiktok.com/")
        self.assertEqual(source.page_url({"site": "shopee", "keyword": "  máy hút   bụi "}),
                         "https://shopee.vn/search?keyword=m%C3%A1y%20h%C3%BAt%20b%E1%BB%A5i")
        self.assertEqual(source.page_url({"site": "shopee", "keyword": "a&b=c#d"}), "https://shopee.vn/search?keyword=a%26b%3Dc%23d")
        for args, words in (({"site": "tiktok_shop", "keyword": "nồi"}, "chưa có trang tìm kiếm"), ({"site": "1688"}, "site phải"),
                            ({"keyword": "nồi"}, "Cần url hoặc site"), ({}, "Cần url hoặc site"),
                            ({"url": "https://shopee.vn/", "site": "shopee"}, "không dùng cả hai"),
                            ({"site": "shopee", "keyword": "x\ny"}, "keyword"), ({"site": "shopee", "keyword": "x" * 101}, "keyword")):
            with self.assertRaises(DocuError) as caught:
                source.page_url(args)
            self.assertIn(words, str(caught.exception), args)

    def test_an_open_request_has_the_inbox_shape_and_waits_for_the_app(self):
        found = self.call("open_affiliate_source", {"site": "shopee", "keyword": "nồi chiên"})
        job_id = "mcp-20261213-100000-0000abcd"
        self.assertEqual(found["request"], job_id)
        self.assertEqual(found["request_state"], "WAITING_FOR_APP")
        self.assertEqual(found["app"], {"message": appseen.OPEN_MESSAGE}, "never opened: open DubFlow")
        self.assertIn("gọi lại open_affiliate_source", found["message"])
        self.assertIn("scan_affiliate_page", found["next"])
        request = json.loads((self.inbox / f"{job_id}.json").read_text(encoding="utf-8"))
        self.assertEqual(request, {"schema_version": 1, "kind": "affiliate_open", "id": job_id, "created_at": "2026-12-13T10:00:00Z",
                                   "expires_at_s": int(NOW) + 600, "url": "https://shopee.vn/search?keyword=n%E1%BB%93i%20chi%C3%AAn"})
        # asked again: still waiting, and what the app's last look says
        self.look(ago=5)
        again = self.call("open_affiliate_source", {"request": job_id})
        self.assertEqual((again["request_state"], again["app_last_looked_s"]), ("WAITING_FOR_APP", 5))
        # the app took it and opened the page
        self.answer(job_id, {"state": "ANSWERED", "message": "Đã mở trang", "url": "https://shopee.vn/search?keyword=n%E1%BB%93i", "platform": "shopee"})
        done = self.call("open_affiliate_source", {"request": job_id})
        self.assertEqual((done["request_state"], done["page_url"], done["platform"]),
                         ("ANSWERED", "https://shopee.vn/search?keyword=n%E1%BB%93i", "shopee"))
        with self.assertRaises(DocuError):
            self.call("scan_affiliate_page", {"request": job_id})

    def test_an_off_allowlist_page_leaves_no_request(self):
        with self.assertRaises(DocuError):
            self.call("open_affiliate_source", {"url": "https://s.shopee.vn/AbC123"})
        self.assertFalse(self.inbox.exists())

    def test_a_stuck_or_closed_app_is_named_at_once(self):
        self.look(ago=300, pid=os.getpid())
        stuck = self.call("scan_affiliate_page", {})
        self.assertEqual(stuck["request_state"], "WAITING_FOR_APP")
        self.assertTrue(stuck["app"]["app_stalled"])
        self.look(ago=300, pid=2 ** 31 - 2)
        clock = Clock()
        closed = self.call("open_affiliate_source", {"site": "shopee"}, clock=clock, wait=None)
        self.assertTrue(closed["app"]["app_closed"])
        self.assertEqual(clock.time, NOW, "a closed app is named at once, without the 20 s wait")

    def test_a_scan_answer_gives_counts_url_and_new_keys(self):
        self.look(ago=1)
        job_id = "mcp-20261213-100000-0000abcd"
        clock = Clock(on_sleep=lambda: self.answer(job_id, {
            "state": "ANSWERED", "message": "Đã quét 60 thẻ", "url": "https://shopee.vn/search?keyword=noi", "platform": "shopee",
            "page_total": 60, "added": 2, "updated": 57, "dropped": 1, "remaining": 0, "total": 300,
            "new_keys": ["shopee:111", "shopee:222", 5, ""], "new_keys_more": 0}))
        found = self.call("scan_affiliate_page", {}, clock=clock, wait=5)
        self.assertEqual(found, {"request": job_id, "request_state": "ANSWERED", "message": "Đã quét 60 thẻ",
                                 "page_url": "https://shopee.vn/search?keyword=noi", "platform": "shopee", "read": 60, "added": 2,
                                 "updated": 57, "skipped_off_allowlist": 1, "remaining": 0, "store_total": 300,
                                 "new_candidate_keys": ["shopee:111", "shopee:222"], "new_candidate_keys_more": 0})
        request = json.loads((self.inbox / "accepted" / f"{job_id}.json").read_text(encoding="utf-8"))
        self.assertEqual(set(request), {"schema_version", "kind", "id", "created_at", "expires_at_s"})
        self.assertEqual(request["kind"], "affiliate_scan")

    def test_a_refused_scan_passes_the_apps_vietnamese_reason(self):
        self.look(ago=1)
        job_id = "mcp-20261213-100000-0000abcd"
        reason = "Cửa sổ Nguồn sản phẩm đang đóng: hãy mở trang rồi cuộn để trang hiện các thẻ sản phẩm"
        clock = Clock(on_sleep=lambda: self.answer(job_id, {"state": "FAILED", "message": reason}))
        found = self.call("scan_affiliate_page", {}, clock=clock, wait=5)
        self.assertEqual((found["request_state"], found["message"]), ("FAILED", reason))
        # inbox.rs refused it (moved to rejected with a reason)
        (self.inbox / "rejected").mkdir(parents=True)
        other = "mcp-20261213-100000-00000002"
        (self.inbox / "rejected" / f"{other}.json").write_text(json.dumps({"kind": "affiliate_scan"}), encoding="utf-8")
        (self.inbox / "rejected" / f"{other}.json.reason.txt").write_text("expired: ask again", encoding="utf-8")
        self.assertEqual(self.call("scan_affiliate_page", {"request": other})["request_state"], "REJECTED")

    def test_a_request_nobody_took_in_time_is_withdrawn(self):
        found = self.call("scan_affiliate_page", {})
        job_id = found["request"]
        late = Clock()
        late.time = NOW + 601
        expired = self.call("scan_affiliate_page", {"request": job_id}, clock=late)
        self.assertEqual(expired["request_state"], "EXPIRED")
        self.assertFalse((self.inbox / f"{job_id}.json").exists(), "never scanned late")
        with self.assertRaises(DocuError):
            self.call("scan_affiliate_page", {"request": "nope"})

    def test_the_state_reads_the_last_scan_and_asks_nothing_of_a_closed_app(self):
        store = self.root / "control" / "affiliate-candidates"
        store.mkdir(parents=True)
        (store / source.LAST_SCAN).write_text(json.dumps({
            "schema_version": 1, "at_ms": 1_797_155_000_000, "by": "agent", "url": "https://shopee.vn/search?keyword=noi",
            "platform": "shopee", "page_total": 60, "added": 2, "updated": 57, "dropped": 1, "remaining": 0, "total": 300}), encoding="utf-8")
        found = self.call("get_affiliate_source_state", {})
        self.assertEqual(found["request_state"], "WAITING_FOR_APP")
        self.assertEqual(found["app"]["message"], appseen.OPEN_MESSAGE)
        self.assertEqual(found["last_scan"], {"at": "2026-12-13T09:43:20Z", "at_ms": 1_797_155_000_000, "by": "agent",
                                              "page_url": "https://shopee.vn/search?keyword=noi", "platform": "shopee", "read": 60,
                                              "added": 2, "updated": 57, "skipped_off_allowlist": 1, "remaining": 0, "store_total": 300})
        self.assertFalse(self.inbox.exists(), "no question is left for a closed app")

    def test_the_state_from_an_open_app(self):
        self.look(ago=1)
        job_id = "mcp-20261213-100000-0000abcd"
        clock = Clock(on_sleep=lambda: self.answer(job_id, {"state": "ANSWERED", "window_open": True, "page_shown": True,
                                                            "url": "https://www.tiktok.com/shop", "platform": "tiktok_shop", "readable": True}))
        found = self.call("get_affiliate_source_state", {}, clock=clock, wait=5)
        self.assertEqual({key: found[key] for key in ("request_state", "window_open", "page_shown", "page_url", "platform", "readable", "last_scan")},
                         {"request_state": "ANSWERED", "window_open": True, "page_shown": True, "page_url": "https://www.tiktok.com/shop",
                          "platform": "tiktok_shop", "readable": True, "last_scan": None})
        # an open app that does not answer in time: the question is taken back
        later = Clock()
        later.time = NOW + 5  # another request id
        quiet = self.call("get_affiliate_source_state", {}, clock=later, wait=0)
        self.assertEqual(quiet["request_state"], "NOT_ANSWERED")
        self.assertEqual(list(self.inbox.glob("*.json")), [])

    def test_through_the_server_and_the_activity_list(self):
        server = Server(mcp_tools.Install(self.root, Path("ffmpeg"), Path("ffprobe"), self.root / "models"),
                        roots=lambda: [self.root], activity=False)
        line = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "open_affiliate_source", "arguments": {"url": "https://www.1688.com/"}}}
        out = io.StringIO()
        serve(server, io.StringIO(json.dumps(line) + "\n"), out)
        result = json.loads(out.getvalue())["result"]
        self.assertTrue(result["isError"])
        self.assertIn("1688", result["content"][0]["text"])
        self.assertEqual(label("open_affiliate_source", {"site": "shopee", "keyword": "nồi"}), "Mở trang trong Nguồn sản phẩm: tìm “nồi” trên shopee")
        self.assertEqual(label("scan_affiliate_page", {}), "Quét danh sách sản phẩm trên trang Nguồn sản phẩm đang mở")
        self.assertEqual(label("get_affiliate_source_state", {}), "Xem trang Nguồn sản phẩm đang mở")


if __name__ == "__main__":
    unittest.main()
