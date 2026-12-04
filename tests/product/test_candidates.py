"""Kho ứng viên (#1133, #1137): candidates.py reads, lists and marks the store exactly as affiliate_candidates.rs does."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from engine.dubflow.docu.project import DocuError
from engine.dubflow.product import candidates

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_bytes().decode("utf-8")


def _item(url: str, **fields) -> dict:
    found = candidates.normalize({"product_url": url, "title": "Sản phẩm", **fields})
    assert found is not None
    return found


class SharedFixtureTests(unittest.TestCase):
    def test_lines_normalize_and_list_like_the_app(self):
        items, skipped = candidates.parse_lines(_fixture("candidates_in.jsonl"))
        expected = [json.loads(line) for line in _fixture("candidates_out.jsonl").splitlines() if line.strip()]
        self.assertEqual(items, expected)
        self.assertEqual([list(item) for item in items], [list(candidates.FIELDS)] * len(items), "the fields in the app's order")
        queries = json.loads(_fixture("candidates_queries.json"))
        self.assertEqual(skipped, queries["skipped"])
        self.assertGreaterEqual(len(queries["cases"]), 10)
        for case in queries["cases"]:
            page = candidates.list_page(items, candidates.query(case["query"]))
            self.assertEqual([item["candidate_key"] for item in page["items"]], case["keys"], case["query"])
            for field in ("total_count", "filtered_count", "has_more"):
                self.assertEqual(page[field], case[field], (field, case["query"]))

    def test_no_cookie_key_or_token_survives(self):
        text = json.dumps(candidates.parse_lines(_fixture("candidates_in.jsonl"))[0], ensure_ascii=False)
        for secret in ("SPC_EC", "cookie", "token", "secret", "sp_atk", "enter_from"):
            self.assertNotIn(secret, text)


class LinkTests(unittest.TestCase):
    def test_product_links_and_keys(self):
        link = candidates.candidate_link
        self.assertEqual(link("https://shopee.vn/Noi-chien-i.123.4567?sp_atk=abc#reviews"), "https://shopee.vn/Noi-chien-i.123.4567")
        self.assertEqual(link("https://affiliate.shopee.vn/offer/product_offer/4567"), "https://affiliate.shopee.vn/offer/product_offer/4567")
        self.assertEqual(link("https://affiliate.tiktok.com/connection/product-detail?x=1&product_id=1729587769570660099&token=t"),
                         "https://affiliate.tiktok.com/connection/product-detail?product_id=1729587769570660099")
        for refused in ("https://shopee.vn/search?keyword=noi", "https://www.tiktok.com/shop", "https://evil.com/Noi-i.1.2",
                        "http://shopee.vn/Noi-i.1.2", "https://shopee.vn.evil.com/Noi-i.1.2", "https://s.shopee.vn\\@evil.com/Noi-i.1.2",
                        "javascript:alert(1)", "", None, 5, "https://www.tiktok.com/shop/pdp/", "https://shopee.vn/Noi-i.１２.３",
                        "https://shopee.vn/Noi-i.1." + "9" * 25):
            self.assertIsNone(link(refused), refused)
        # A TikTok product page without a readable id is kept by its link, never by its title.
        self.assertEqual(link("https://www.tiktok.com/shop/pdp/noi-chien?x=1"), "https://www.tiktok.com/shop/pdp/noi-chien")
        self.assertEqual(candidates.candidate_key("https://www.tiktok.com/shop/pdp/noi-chien"), "tiktok_shop:url:www.tiktok.com/shop/pdp/noi-chien")
        ids = candidates.link_ids
        self.assertEqual(ids("https://shopee.vn/Noi-i.123.4567"), ("123", "4567"))
        self.assertEqual(ids("https://affiliate.shopee.vn/offer/product_offer/4567"), ("", "4567"))
        self.assertEqual(ids("https://affiliate.shopee.vn/offer/product_offer/123/4567"), ("123", "4567"))
        self.assertEqual(ids("https://www.tiktok.com/shop/pdp/may-xay/1729587769570660011"), ("", "1729587769570660011"))
        key = lambda value: candidates.candidate_key(link(value))  # noqa: E731
        self.assertEqual({key("https://shopee.vn/Noi-i.123.4567"), key("https://shopee.vn/product/123/4567"),
                          key("https://affiliate.shopee.vn/offer/product_offer/4567")}, {"shopee:4567"})
        self.assertEqual(key("https://shop.tiktok.com/view/product/1729587769570660011?region=VN"), "tiktok_shop:1729587769570660011")
        self.assertEqual(candidates.source_link("https://shopee.vn/search?keyword=noi&page=2&session=x#top"), "https://shopee.vn/search?keyword=noi")

    def test_folder_text_is_read_on_the_text_alone(self):
        for path, kept in (("D:\\a\\b", True), ("D:/a/b", True), ("\\\\nas\\share\\x", True), ("/home/u/x", True), ("relative\\x", False),
                           ("D:\\a\\.\\b", False), ("D:\\a\\..\\b", False), ("D:\\a:b", False), ("D:\\a\u202eb", False), ("D:\\a|b", False),
                           ("", False)):
            self.assertEqual(bool(candidates.folder_text(path)), kept, path)

    def test_line_text_matches_the_app(self):
        # As affiliate.rs::text: control characters (line breaks too) go before words are joined.
        self.assertEqual(candidates.line_text("  N\u1ed3i\u202e  chi\u00ean\n\t5L\u0007 ", 100), "N\u1ed3i chi\u00ean5L")
        self.assertEqual(candidates.line_text("a\u00a0\u00a0b", 100), "a b")
        self.assertEqual(candidates.line_text("x" * 10, 4), "xxxx")
        self.assertEqual(candidates.line_text(5, 10), "")


class ProductTests(unittest.TestCase):
    def test_ten_shops_selling_one_model_stay_ten_products(self):
        lines = [{"product_url": f"https://shopee.vn/Noi-chien-khong-dau-5L-i.{500 + shop}.{9000 + shop}", "title": "Nồi chiên không dầu 5L",
                  "price_vnd": 990000} for shop in range(10)]
        lines.append({"product_url": "https://shopee.vn/product/503/9003", "title": "Nồi chiên không dầu 5L"})  # one of them again
        items, skipped = candidates.parse_lines("".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines))
        self.assertEqual((len(items), skipped), (10, 1))
        self.assertEqual(len({item["candidate_key"] for item in items}), 10)
        self.assertEqual((items[3]["shop_id"], items[3]["item_id"]), ("503", "9003"))

    def test_estimates_round_as_the_app_does(self):
        # Rust's f64::round: half away from zero (Python's round() would give 0 and 2).
        self.assertEqual(candidates.estimate(None, 5, 10.0), 1)
        self.assertEqual(candidates.estimate(None, 25, 10.0), 3)
        self.assertEqual(candidates.estimate(None, 199999, 7.5), 15000)
        self.assertEqual(candidates.estimate(30000, 199000, 12.5), 30000, "the card's amount first")
        self.assertIsNone(candidates.estimate(None, None, 12.5))
        self.assertIsNone(candidates.estimate(None, 100, None))

    def test_a_line_of_1_2_18_is_read_with_an_estimate(self):
        found = candidates.normalize({"key": "shopee:7006", "product_url": "https://shopee.vn/Quat-i.704.7006", "price_vnd": 200000,
                                      "commission_rate_pct": 12.5})
        self.assertEqual((found["candidate_key"], found["shop_id"], found["est_commission_vnd"], found["shop_badge"], found["is_xtra"]),
                         ("shopee:7006", "704", 25000, "normal", False))
        self.assertNotIn("key", found)
        kept = candidates.normalize({"product_url": "https://affiliate.shopee.vn/offer/product_offer/7006", "shop_id": "704", "is_xtra": True,
                                     "shop_badge": "preferred_plus", "sold_count": 10000})
        self.assertEqual((kept["shop_id"], kept["is_xtra"], kept["shop_badge"], kept["sold_count"]), ("704", True, "preferred_plus", 10000),
                         "the shop id an earlier link showed stays")


class MarkTests(unittest.TestCase):
    def test_marks_set_the_judgement_and_name_unknown_keys(self):
        items = [_item("https://shopee.vn/A-i.1.111"), _item("https://shopee.vn/B-i.1.222")]

        def mark(key, status, note=None, folder=None):
            return {"candidate_key": key, "status": status, "note_vi": note, "project_dir": folder}

        changed, missing = candidates.mark_items(items, [mark("shopee:222", "rejected", " Hàng\u202e nhái ", "D:\\Videos\\DubFlow Output\\Ban hang - B [x]"),
                                                         mark("shopee:999", "rejected"), mark("shopee:222", "rejected")], 7, "mcp")
        self.assertEqual((changed, missing), ([1], ["shopee:999"]))
        self.assertEqual((items[1]["status"], items[1]["note_vi"], items[1]["status_by"], items[1]["status_updated_at"]),
                         ("rejected", "Hàng nhái", "mcp", 7))
        candidates.mark_items(items, [mark("shopee:222", "shortlisted", None, "D:\\Videos\\..\\outside")], 8, "app")
        self.assertEqual((items[1]["note_vi"], items[1]["project_dir"]), ("Hàng nhái", ""))
        # Several judgements, each its own status, in order (the cluster rule).
        changed, _ = candidates.mark_items(items, [mark("shopee:111", "project_created", "Shop vô địch"),
                                                   mark("shopee:222", "rejected", "Dự phòng cho shopee:111")], 9, "mcp")
        self.assertEqual(changed, [0, 1])
        self.assertEqual([(item["status"], item["note_vi"]) for item in items],
                         [("project_created", "Shop vô địch"), ("rejected", "Dự phòng cho shopee:111")])


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.folder = self.root / "control" / candidates.FOLDER

    def tearDown(self):
        self.temp.cleanup()

    def write(self, items):
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / candidates.FILE).write_bytes("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items).encode("utf-8"))

    def test_an_empty_store_lists_nothing_and_cannot_be_marked(self):
        page = candidates.list_candidates(self.root, {})
        self.assertEqual((page["total_count"], page["items"], page["has_more"]), (0, [], False))
        self.assertIn("Quét danh sách trên trang", page["next"])
        self.assertFalse((self.root / "control").exists(), "listing never makes a folder")
        with self.assertRaises(DocuError):
            candidates.mark(self.root, {"candidate_key": "shopee:1", "status": "shortlisted"})

    def test_listing_pages_through_any_number_of_products(self):
        self.write([_item(f"https://shopee.vn/X-i.9.{1000 + n}", scanned_at=n) for n in range(450)])
        seen, offset = [], 0
        while True:
            page = candidates.list_candidates(self.root, {"offset": offset, "limit": 200})
            seen += [item["candidate_key"] for item in page["items"]]
            if not page["has_more"]:
                break
            offset += page["limit"]
        self.assertEqual(len(seen), 450)
        self.assertEqual(len(set(seen)), 450)
        self.assertEqual(seen[0], "shopee:1449", "no estimate known: the newest scan first")

    def test_mark_writes_the_judgement_atomically_under_the_lock(self):
        self.write([_item("https://shopee.vn/A-i.1.111", price_vnd=10), _item("https://shopee.vn/B-i.1.222")])
        (self.folder / f"{candidates.FILE}.partial").write_bytes(b"left by a stopped writer")
        lock = self.folder / candidates.LOCK_FILE
        lock.write_bytes(b"")
        old = time.time() - 60
        os.utime(lock, (old, old))  # stale: taken over
        answer = candidates.mark(self.root, {"updates": [{"candidate_key": "shopee:111", "status": "shortlisted", "note_vi": "Hoa hồng cao"},
                                                         {"candidate_key": "shopee:404", "status": "rejected"}]}, now=lambda: 99)
        self.assertEqual((answer["updated"], answer["missing"]), (1, ["shopee:404"]))
        self.assertEqual((answer["items"][0]["status"], answer["items"][0]["note_vi"], answer["items"][0]["status_by"]),
                         ("shortlisted", "Hoa hồng cao", "mcp"))
        self.assertFalse(lock.exists())
        self.assertFalse((self.folder / f"{candidates.FILE}.partial").exists())
        items, skipped = candidates.read_items(self.folder)
        self.assertEqual((len(items), skipped, items[0]["price_vnd"], items[0]["status_updated_at"]), (2, 0, 10, 99), "nothing else changes")
        raw = (self.folder / candidates.FILE).read_bytes().decode("utf-8")
        self.assertTrue(raw.endswith("\n") and "\r" not in raw)
        self.assertEqual(candidates.parse_lines(raw)[0], items)
        with self.assertRaises(DocuError):
            candidates.mark(self.root, {"candidate_key": "shopee:404", "status": "shortlisted"})
        one = {"candidate_key": "shopee:111", "status": "new"}
        for bad in ({}, {"status": "new"}, {"candidate_key": "shopee:111", "status": "deleted"}, {"candidate_key": "", "status": "new"},
                    {"candidate_key": 5, "status": "new"}, {"candidate_key": "shopee:111", "status": "new", "note_vi": "x" * 501},
                    {"updates": []}, {"updates": [one] * 201}, {"updates": "shopee:111"}, {"updates": [one], "candidate_key": "shopee:111"},
                    {"updates": [one, {"candidate_key": "shopee:111"}]}, {"updates": [{**one, "price_vnd": 1}]}, {"updates": [5]},
                    {"keys": ["shopee:111"], "status": "new"}):
            with self.assertRaises(DocuError, msg=bad):
                candidates.mark(self.root, bad)
        self.assertEqual(candidates.read_items(self.folder)[0][0]["status"], "shortlisted", "a refused call writes nothing")

    def test_a_project_folder_is_checked_by_the_caller(self):
        self.write([_item("https://shopee.vn/A-i.1.111")])
        folder = self.root / "DubFlow Output" / "Ban hang - A [x]"
        answer = candidates.mark(self.root, {"candidate_key": "shopee:111", "status": "project_created", "project_dir": str(folder)},
                                 project_folder=lambda value: Path(value))
        self.assertEqual(answer["items"][0]["project_dir"], str(folder))
        with self.assertRaises(DocuError):
            candidates.mark(self.root, {"updates": [{"candidate_key": "shopee:111", "status": "project_created", "project_dir": "D:\\x"}]},
                            project_folder=lambda value: (_ for _ in ()).throw(DocuError("không hợp lệ")))
        cleared = candidates.mark(self.root, {"candidate_key": "shopee:111", "status": "new", "project_dir": ""})
        self.assertEqual(cleared["items"][0]["project_dir"], "")

    def test_queries_are_checked(self):
        for bad in ({"platform": "lazada"}, {"status": "deleted"}, {"sort_by": "all"}, {"limit": 201}, {"limit": 0}, {"offset": -1},
                    {"min_commission_pct": 101}, {"min_commission_pct": True}, {"min_price_vnd": 1.5}, {"keyword": 5},
                    {"min_price_vnd": 10, "max_price_vnd": 5}, {"shop_badge": "vip"}, {"is_xtra": "yes"}, {"is_xtra": 1},
                    {"min_est_commission_vnd": -1}, {"min_est_commission_vnd": 1.5}, {"sort_by": "scanned"}):
            with self.assertRaises(DocuError, msg=bad):
                candidates.query(bad)
        defaults = candidates.query({})
        self.assertEqual((defaults["limit"], defaults["status"], defaults["sort_by"], defaults["shop_badge"], defaults["is_xtra"]),
                         (50, "new", "est_commission_desc", "all", None))
        self.assertEqual(candidates.query({"status": "all"})["status"], "all")

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks")
    def test_a_linked_store_is_refused(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / candidates.FILE).write_text(json.dumps(_item("https://shopee.vn/A-i.1.111")) + "\n", encoding="utf-8")
        (self.root / "control").mkdir()
        try:
            os.symlink(outside, self.folder, target_is_directory=True)
        except OSError:
            self.skipTest("cannot make a symlink here")
        with self.assertRaises(DocuError):
            candidates.list_candidates(self.root, {})
        with self.assertRaises(DocuError):
            candidates.mark(self.root, {"candidate_key": "shopee:111", "status": "rejected"})
        self.assertIn('"status": "new"', (outside / candidates.FILE).read_text(encoding="utf-8"), "the target is untouched")


if __name__ == "__main__":
    unittest.main()
