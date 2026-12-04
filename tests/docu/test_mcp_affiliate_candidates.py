"""MCP Kho ứng viên (#1133): list_affiliate_candidates reads the store the app's scans fill; mark_affiliate_candidate
writes a judgement only."""
from __future__ import annotations

import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import mcp_tools
from engine.dubflow.mcp.activity import label
from engine.dubflow.mcp.server import INSTRUCTIONS, TOOLS, Server, serve
from engine.dubflow.mcp.studio import CANDIDATE_TOOLS
from engine.dubflow.product import candidates, project as sku


def _item(url: str, **fields) -> dict:
    found = candidates.normalize({"product_url": url, **fields})
    assert found is not None
    return found


class AffiliateCandidateToolTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.results = self.root / "Ket qua"
        (self.results / "DubFlow Output").mkdir(parents=True)
        # the models folder's parent is the data root, which holds control\affiliate-candidates
        self.server = Server(mcp_tools.Install(self.root, Path("ffmpeg"), Path("ffprobe"), self.root / "models"),
                             roots=lambda: [self.results / "DubFlow Output"], activity=False)
        self.store = self.root / "control" / candidates.FOLDER

    def tearDown(self):
        self.temp.cleanup()

    def rpc(self, *calls):
        lines = [{"jsonrpc": "2.0", "id": index + 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
                 for index, (name, args) in enumerate(calls)]
        out = io.StringIO()
        serve(self.server, io.StringIO("\n".join(json.dumps(line) for line in lines) + "\n"), out)
        results = [json.loads(line)["result"] for line in out.getvalue().splitlines()]
        return [(result["isError"], json.loads(result["content"][0]["text"]) if not result["isError"] else result["content"][0]["text"])
                for result in results]

    def fill(self):
        self.store.mkdir(parents=True)
        items = [
            _item("https://shopee.vn/Noi-chien-i.1.111", title="Nồi chiên không dầu 5L", price_text="₫1.290.000", price_vnd=1290000,
                  commission_rate_text="12%", commission_rate_pct=12, shop_name="Bếp Việt", scanned_at=3),
            _item("https://affiliate.shopee.vn/offer/product_offer/222", title="Bình giữ nhiệt", price_vnd=159000, commission_rate_pct=15.5,
                  scanned_at=2),
            _item("https://www.tiktok.com/shop/pdp/may-xay/1729587769570660011", title="Máy xay sinh tố", price_vnd=129000, scanned_at=1),
        ]
        (self.store / candidates.FILE).write_bytes("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items).encode("utf-8"))

    def test_the_two_tools_are_listed(self):
        tools = {tool["name"]: tool for tool in TOOLS}
        self.assertEqual(CANDIDATE_TOOLS, {"list_affiliate_candidates", "mark_affiliate_candidate"})
        self.assertTrue(CANDIDATE_TOOLS <= set(tools))
        self.assertTrue(tools["list_affiliate_candidates"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["mark_affiliate_candidate"]["annotations"]["readOnlyHint"])
        listing = tools["list_affiliate_candidates"]["inputSchema"]["properties"]
        self.assertEqual(set(listing), {"platform", "status", "min_commission_pct", "min_price_vnd", "max_price_vnd", "keyword", "sort_by",
                                        "offset", "limit"})
        self.assertEqual((listing["limit"]["maximum"], listing["sort_by"]["enum"]), (200, ["commission_desc", "price_desc", "scanned_desc"]))
        self.assertEqual(listing["status"]["enum"], ["all", *candidates.STATUSES])
        marking = tools["mark_affiliate_candidate"]["inputSchema"]
        self.assertEqual((set(marking["properties"]), marking["required"]), ({"keys", "status", "note_vi", "project_dir"}, ["keys", "status"]))
        self.assertEqual(marking["properties"]["status"]["enum"], list(candidates.STATUSES))
        self.assertIn("list_affiliate_candidates", INSTRUCTIONS)
        self.assertEqual(label("list_affiliate_candidates", {"keyword": "nồi"}), "Xem kho ứng viên sản phẩm (từ khóa “nồi”)")
        self.assertEqual(label("mark_affiliate_candidate", {"keys": ["a", "b"], "status": "shortlisted"}), "Đánh dấu 2 ứng viên là “Đã chọn”")

    def test_an_empty_store(self):
        (error, page), = self.rpc(("list_affiliate_candidates", {}))
        self.assertFalse(error, page)
        self.assertEqual((page["total_count"], page["filtered_count"], page["items"]), (0, 0, []))
        self.assertIn("Quét danh sách trên trang", page["next"])
        (error, text), = self.rpc(("mark_affiliate_candidate", {"keys": ["shopee:1"], "status": "shortlisted"}))
        self.assertTrue(error)
        self.assertIn("trống", text)

    def test_filter_sort_page_and_mark(self):
        self.fill()
        (e1, by_rate), (e2, cheap), (e3, page), (e4, bad) = self.rpc(
            ("list_affiliate_candidates", {"sort_by": "commission_desc", "min_commission_pct": 10}),
            ("list_affiliate_candidates", {"max_price_vnd": 200000, "platform": "tiktok_shop"}),
            ("list_affiliate_candidates", {"limit": 1, "offset": 1}),
            ("list_affiliate_candidates", {"sort_by": "random"}))
        self.assertFalse(e1 or e2 or e3)
        self.assertEqual([item["key"] for item in by_rate["items"]], ["shopee:222", "shopee:111"])
        self.assertEqual([item["key"] for item in cheap["items"]], ["tiktok_shop:1729587769570660011"])
        self.assertEqual((page["total_count"], page["has_more"], [item["key"] for item in page["items"]]), (3, True, ["shopee:222"]))
        self.assertTrue(e4)
        project, _ = sku.create_in(self.results, {"name": "Nồi chiên"})
        (m1, marked), (m2, outside), (m3, listed) = self.rpc(
            ("mark_affiliate_candidate", {"keys": ["shopee:111", "shopee:999"], "status": "project_created", "note_vi": "Đã làm video",
                                          "project_dir": str(project)}),
            ("mark_affiliate_candidate", {"keys": ["shopee:222"], "status": "shortlisted", "project_dir": str(self.root / "elsewhere")}),
            ("list_affiliate_candidates", {"status": "project_created"}))
        self.assertFalse(m1, marked)
        self.assertEqual((marked["updated"], marked["missing"]), (1, ["shopee:999"]))
        self.assertEqual((marked["items"][0]["note_vi"], marked["items"][0]["project_dir"], marked["items"][0]["status_by"]),
                         ("Đã làm video", str(project.resolve()), "mcp"))
        self.assertTrue(m2, "a folder that is not a SKU project of the known output folders is refused")
        self.assertFalse(m3)
        self.assertEqual([item["key"] for item in listed["items"]], ["shopee:111"])
        items, _ = candidates.read_items(self.store)
        self.assertEqual(len(items), 3, "marking never removes a product")
        self.assertEqual(items[1]["status"], "new", "a refused mark writes nothing")
        self.assertEqual(items[0]["price_vnd"], 1290000)


if __name__ == "__main__":
    unittest.main()
