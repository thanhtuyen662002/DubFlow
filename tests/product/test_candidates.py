"""Kho ứng viên (#1133): candidates.py reads, lists and marks the store exactly as affiliate_candidates.rs does."""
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
            self.assertEqual([item["key"] for item in page["items"]], case["keys"], case["query"])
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
                        "javascript:alert(1)", "", None, 5, "https://www.tiktok.com/shop/pdp/noi", "https://shopee.vn/Noi-i.１２.３"):
            self.assertIsNone(link(refused), refused)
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


class MarkTests(unittest.TestCase):
    def test_marks_set_the_judgement_and_name_unknown_keys(self):
        items = [_item("https://shopee.vn/A-i.1.111"), _item("https://shopee.vn/B-i.1.222")]
        changed, missing = candidates.mark_items(items, ["shopee:222", "shopee:999", "shopee:222"], "rejected", " Hàng\u202e nhái ",
                                                 "D:\\Videos\\DubFlow Output\\Ban hang - B [x]", 7, "mcp")
        self.assertEqual((changed, missing), ([1], ["shopee:999"]))
        self.assertEqual((items[1]["status"], items[1]["note_vi"], items[1]["status_by"], items[1]["status_updated_at"]),
                         ("rejected", "Hàng nhái", "mcp", 7))
        candidates.mark_items(items, ["shopee:222"], "shortlisted", None, "D:\\Videos\\..\\outside", 8, "app")
        self.assertEqual((items[1]["note_vi"], items[1]["project_dir"]), ("Hàng nhái", ""))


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
            candidates.mark(self.root, {"keys": ["shopee:1"], "status": "shortlisted"})

    def test_listing_pages_through_any_number_of_products(self):
        self.write([_item(f"https://shopee.vn/X-i.9.{1000 + n}", scanned_at=n) for n in range(450)])
        seen, offset = [], 0
        while True:
            page = candidates.list_candidates(self.root, {"offset": offset, "limit": 200})
            seen += [item["key"] for item in page["items"]]
            if not page["has_more"]:
                break
            offset += page["limit"]
        self.assertEqual(len(seen), 450)
        self.assertEqual(len(set(seen)), 450)
        self.assertEqual(seen[0], "shopee:1449", "the newest scan first")

    def test_mark_writes_the_judgement_atomically_under_the_lock(self):
        self.write([_item("https://shopee.vn/A-i.1.111", price_vnd=10), _item("https://shopee.vn/B-i.1.222")])
        (self.folder / f"{candidates.FILE}.partial").write_bytes(b"left by a stopped writer")
        lock = self.folder / candidates.LOCK_FILE
        lock.write_bytes(b"")
        old = time.time() - 60
        os.utime(lock, (old, old))  # stale: taken over
        answer = candidates.mark(self.root, {"keys": ["shopee:111", "shopee:404"], "status": "shortlisted", "note_vi": "Hoa hồng cao"},
                                 now=lambda: 99)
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
            candidates.mark(self.root, {"keys": ["shopee:404"], "status": "shortlisted"})
        for bad in ({"keys": [], "status": "new"}, {"keys": ["shopee:111"], "status": "deleted"}, {"keys": "shopee:111", "status": "new"},
                    {"keys": ["shopee:111"] * 201, "status": "new"}, {"keys": ["shopee:111"], "status": "new", "note_vi": "x" * 501}):
            with self.assertRaises(DocuError, msg=bad):
                candidates.mark(self.root, bad)

    def test_a_project_folder_is_checked_by_the_caller(self):
        self.write([_item("https://shopee.vn/A-i.1.111")])
        folder = self.root / "DubFlow Output" / "Ban hang - A [x]"
        answer = candidates.mark(self.root, {"keys": ["shopee:111"], "status": "project_created", "project_dir": str(folder)},
                                 project_folder=lambda value: Path(value))
        self.assertEqual(answer["items"][0]["project_dir"], str(folder))
        with self.assertRaises(DocuError):
            candidates.mark(self.root, {"keys": ["shopee:111"], "status": "project_created", "project_dir": "D:\\x"},
                            project_folder=lambda value: (_ for _ in ()).throw(DocuError("không hợp lệ")))
        cleared = candidates.mark(self.root, {"keys": ["shopee:111"], "status": "new", "project_dir": ""})
        self.assertEqual(cleared["items"][0]["project_dir"], "")

    def test_queries_are_checked(self):
        for bad in ({"platform": "lazada"}, {"status": "deleted"}, {"sort_by": "all"}, {"limit": 201}, {"limit": 0}, {"offset": -1},
                    {"min_commission_pct": 101}, {"min_commission_pct": True}, {"min_price_vnd": 1.5}, {"keyword": 5},
                    {"min_price_vnd": 10, "max_price_vnd": 5}):
            with self.assertRaises(DocuError, msg=bad):
                candidates.query(bad)
        self.assertEqual(candidates.query({})["limit"], 50)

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
            candidates.mark(self.root, {"keys": ["shopee:111"], "status": "rejected"})
        self.assertIn('"status": "new"', (outside / candidates.FILE).read_text(encoding="utf-8"), "the target is untouched")


if __name__ == "__main__":
    unittest.main()
