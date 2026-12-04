"""MCP Kho ứng viên (#1133, #1137): list_affiliate_candidates reads the store the app's scans fill; mark_affiliate_candidate
writes judgements only."""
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
                  commission_rate_text="12%", commission_rate_pct=12, shop_name="Bếp Việt", shop_badge="mall", sold_count=1200, scanned_at=3),
            _item("https://affiliate.shopee.vn/offer/product_offer/222", title="Bình giữ nhiệt", price_vnd=159000, commission_rate_pct=15.5,
                  is_xtra=True, shop_badge="preferred_plus", sold_count=10000, scanned_at=2),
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
        self.assertEqual(set(listing), {"platform", "status", "min_commission_pct", "min_est_commission_vnd", "min_price_vnd", "max_price_vnd",
                                        "shop_badge", "is_xtra", "keyword", "sort_by", "offset", "limit"})
        self.assertEqual((listing["limit"]["maximum"], listing["sort_by"]["enum"]), (200, list(candidates.SORTS)))
        self.assertEqual(listing["status"]["enum"], ["all", *candidates.STATUSES])
        self.assertEqual(listing["shop_badge"]["enum"], ["all", *candidates.BADGES])
        self.assertIn("Default new", listing["status"]["description"])
        self.assertIn("Default est_commission_desc", listing["sort_by"]["description"])
        marking = tools["mark_affiliate_candidate"]["inputSchema"]
        self.assertEqual((set(marking["properties"]), marking["required"]),
                         ({"candidate_key", "status", "note_vi", "project_dir", "updates"}, []))
        self.assertEqual(marking["properties"]["status"]["enum"], list(candidates.STATUSES))
        update = marking["properties"]["updates"]["items"]
        self.assertEqual((set(update["properties"]), update["required"], update["additionalProperties"]),
                         ({"candidate_key", "status", "note_vi", "project_dir"}, ["candidate_key", "status"], False))
        self.assertEqual(marking["properties"]["updates"]["maxItems"], 200)
        self.assertIn("list_affiliate_candidates", INSTRUCTIONS)
        self.assertEqual(label("list_affiliate_candidates", {"keyword": "nồi"}), "Xem kho ứng viên sản phẩm (từ khóa “nồi”)")
        self.assertEqual(label("mark_affiliate_candidate", {"candidate_key": "a", "status": "shortlisted"}), "Đánh dấu 1 ứng viên là “Đã chọn”")
        self.assertEqual(label("mark_affiliate_candidate", {"updates": [{"status": "rejected"}, {"status": "rejected"}]}),
                         "Đánh dấu 2 ứng viên là “Loại”")
        self.assertEqual(label("mark_affiliate_candidate", {"updates": [{"status": "project_created"}, {"status": "rejected"}, {"status": "rejected"}]}),
                         "Đánh dấu 3 ứng viên: 1 “Đã tạo dự án”, 2 “Loại”")

    def test_an_empty_store(self):
        (error, page), = self.rpc(("list_affiliate_candidates", {}))
        self.assertFalse(error, page)
        self.assertEqual((page["total_count"], page["filtered_count"], page["items"]), (0, 0, []))
        self.assertIn("Quét danh sách trên trang", page["next"])
        (error, text), = self.rpc(("mark_affiliate_candidate", {"candidate_key": "shopee:1", "status": "shortlisted"}))
        self.assertTrue(error)
        self.assertIn("trống", text)

    def test_filter_sort_page_and_mark(self):
        self.fill()
        keys = lambda page: [item["candidate_key"] for item in page["items"]]  # noqa: E731
        (e0, default), (e1, by_rate), (e2, cheap), (e3, page), (e4, bad), (e5, mall), (e6, xtra), (e7, sold), (e8, rich) = self.rpc(
            ("list_affiliate_candidates", {}),
            ("list_affiliate_candidates", {"sort_by": "commission_desc", "min_commission_pct": 10}),
            ("list_affiliate_candidates", {"max_price_vnd": 200000, "platform": "tiktok_shop"}),
            ("list_affiliate_candidates", {"limit": 1, "offset": 1}),
            ("list_affiliate_candidates", {"sort_by": "random"}),
            ("list_affiliate_candidates", {"shop_badge": "mall"}),
            ("list_affiliate_candidates", {"is_xtra": True}),
            ("list_affiliate_candidates", {"sort_by": "sold_desc"}),
            ("list_affiliate_candidates", {"min_est_commission_vnd": 100000}))
        self.assertFalse(e0 or e1 or e2 or e3 or e5 or e6 or e7 or e8)
        self.assertEqual(keys(default), ["shopee:111", "shopee:222", "tiktok_shop:1729587769570660011"], "the largest estimate first")
        self.assertEqual([item["est_commission_vnd"] for item in default["items"]], [154800, 24645, None])
        self.assertEqual(keys(by_rate), ["shopee:222", "shopee:111"])
        self.assertEqual(keys(cheap), ["tiktok_shop:1729587769570660011"])
        self.assertEqual((page["total_count"], page["has_more"], keys(page)), (3, True, ["shopee:222"]))
        self.assertTrue(e4)
        self.assertEqual((keys(mall), keys(xtra), keys(sold), keys(rich)),
                         (["shopee:111"], ["shopee:222"], ["shopee:222", "shopee:111", "tiktok_shop:1729587769570660011"], ["shopee:111"]))
        project, _ = sku.create_in(self.results, {"name": "Nồi chiên"})
        (m1, marked), (m2, outside), (m3, listed), (m4, cluster), (m5, rest) = self.rpc(
            ("mark_affiliate_candidate", {"candidate_key": "shopee:111", "status": "project_created", "note_vi": "Đã làm video",
                                          "project_dir": str(project)}),
            ("mark_affiliate_candidate", {"candidate_key": "shopee:222", "status": "shortlisted", "project_dir": str(self.root / "elsewhere")}),
            ("list_affiliate_candidates", {"status": "project_created"}),
            ("mark_affiliate_candidate", {"updates": [{"candidate_key": "shopee:222", "status": "rejected", "note_vi": "Dự phòng cho shopee:111"},
                                                      {"candidate_key": "tiktok_shop:1729587769570660011", "status": "rejected",
                                                       "note_vi": "Trùng mẫu — chỉ số kém hơn"},
                                                      {"candidate_key": "shopee:999", "status": "rejected"}]}),
            ("list_affiliate_candidates", {}))
        self.assertFalse(m1, marked)
        self.assertEqual((marked["updated"], marked["missing"]), (1, []))
        self.assertEqual((marked["items"][0]["note_vi"], marked["items"][0]["project_dir"], marked["items"][0]["status_by"]),
                         ("Đã làm video", str(project.resolve()), "mcp"))
        self.assertTrue(m2, "a folder that is not a SKU project of the known output folders is refused")
        self.assertFalse(m3)
        self.assertEqual(keys(listed), ["shopee:111"])
        self.assertFalse(m4, cluster)
        self.assertEqual((cluster["updated"], cluster["missing"], [item["status"] for item in cluster["items"]]),
                         (2, ["shopee:999"], ["rejected", "rejected"]))
        self.assertFalse(m5)
        self.assertEqual((rest["total_count"], rest["filtered_count"]), (3, 0), "nothing new is left; nothing was removed")
        items, _ = candidates.read_items(self.store)
        self.assertEqual(len(items), 3, "marking never removes a product")
        self.assertEqual(items[1]["note_vi"], "Dự phòng cho shopee:111")
        self.assertEqual(items[1]["project_dir"], "", "a refused mark writes nothing")
        self.assertEqual(items[0]["price_vnd"], 1290000)


if __name__ == "__main__":
    unittest.main()
