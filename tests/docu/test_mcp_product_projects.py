"""MCP SKU project tools (ADR-0065): list, get, create and update product.json like the app's Bán hàng page."""
from __future__ import annotations

import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import mcp_tools
from engine.dubflow.mcp.activity import label
from engine.dubflow.mcp.server import TOOLS, Server, serve
from engine.dubflow.mcp.studio import PROJECT_TOOLS, project_schema
from engine.dubflow.product import project as sku


class ProductProjectToolTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.results = self.root / "Ket qua"
        self.results.mkdir()
        (self.results / "DubFlow Output").mkdir()
        # the models folder's parent is the data root, which holds the app's inbox
        self.server = Server(mcp_tools.Install(self.root, Path("ffmpeg"), Path("ffprobe"), self.root / "models"),
                             roots=lambda: [self.results / "DubFlow Output"], activity=False)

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

    def test_the_four_tools_are_listed_with_the_editable_fields(self):
        tools = {tool["name"]: tool for tool in TOOLS}
        self.assertTrue(PROJECT_TOOLS <= set(tools))
        self.assertTrue(tools["list_product_projects"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["get_product_project"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["update_product_project"]["annotations"]["readOnlyHint"])
        changes = tools["update_product_project"]["inputSchema"]["properties"]["changes"]
        self.assertEqual(set(changes["properties"]), set(sku.EDITABLE))
        self.assertFalse(changes["additionalProperties"])
        for hidden in ("renders", "revision", "reference_images", "cta_options", "api_key"):
            self.assertNotIn(hidden, project_schema()["properties"])
        # #1168: of look_options, a client sets only when the price shows and the 9:16 safe area (Bản tin's colours are the app's)
        self.assertEqual(set(project_schema()["properties"]["look_options"]["properties"]), {"price_display", "safe_area"})
        self.assertIn("backdrop", project_schema()["properties"]["subtitle_options"]["properties"])

    def test_create_get_update_and_list(self):
        (made_ok, made), = self.rpc(("create_product_project", {"output_root": str(self.results), "project": {
            "name": "Nồi chiên 5L", "sku_id": "NC-5L", "affiliate_link": "https://s.shopee.vn/AbC",
            "footage_items": [{"path": "C:\\a\\clip.mp4", "origin": "discover"}]}}))
        self.assertFalse(made_ok, made)
        folder = Path(made["project_dir"])
        self.assertEqual(folder.name, "Ban hang - Nồi chiên 5L [NC5L]")
        self.assertEqual((made["project"]["revision"], made["project"]["updated_by"]), (1, "mcp"))
        (got_error, got), (saved_error, saved), (stale_error, stale), (bad_error, bad), (listed_error, listed) = self.rpc(
            ("get_product_project", {"project_dir": str(folder)}),
            ("update_product_project", {"project_dir": str(folder), "base_revision": 1, "changes": {"price": "1.290.000đ"}}),
            ("update_product_project", {"project_dir": str(folder), "base_revision": 1, "changes": {"price": "1"}}),
            ("update_product_project", {"project_dir": str(folder), "base_revision": 2, "changes": {"affiliate_link": "https://evil.com"}}),
            ("list_product_projects", {}))
        self.assertFalse(got_error)
        self.assertEqual(got["project"]["footage_items"][0]["match"]["status"], "UNCHECKED")
        self.assertEqual((saved_error, saved), (False, {"saved": True, "revision": 2}))
        self.assertFalse(stale_error)
        self.assertEqual((stale["saved"], stale["project"]["price"]), (False, "1.290.000đ"))
        self.assertTrue(bad_error)
        self.assertIn("Link affiliate", bad)
        self.assertEqual([item["name"] for item in listed], ["Nồi chiên 5L"])
        self.assertNotIn("api", json.dumps(json.loads((folder / "product.json").read_text(encoding="utf-8"))).lower().replace("updated", ""))

    def test_subtitle_options_change_key_by_key(self):
        (_, made), = self.rpc(("create_product_project", {"output_root": str(self.results), "project": {"name": "Nồi chiên"}}))
        folder = Path(made["project_dir"])
        self.assertEqual(made["project"]["subtitle_options"]["style"], "classic")
        (first_error, _), (second_error, _), (_, got) = self.rpc(
            ("update_product_project", {"project_dir": str(folder), "base_revision": 1, "changes": {"subtitle_options": {"style": "pop_chunk"}}}),
            ("update_product_project", {"project_dir": str(folder), "base_revision": 2,
                                        "changes": {"subtitle_options": {"font_scale": 1.234, "highlight_color": "#00e5ff"}}}),
            ("get_product_project", {"project_dir": str(folder)}))
        self.assertFalse(first_error or second_error)
        self.assertEqual(got["project"]["subtitle_options"], {"style": "pop_chunk", "text_color": "#FFFFFF", "highlight_color": "#00E5FF",
                                                             "position": "auto", "font_scale": 1.23, "emphasize_keywords": True,
                                                             "backdrop": True}, "a new project has the backdrop (#1168)")

    def test_price_display_and_safe_area_change_key_by_key(self):
        # #1168: update_product_project's look_options (price_display, safe_area) and subtitle_options.backdrop
        (_, made), = self.rpc(("create_product_project", {"output_root": str(self.results), "project": {"name": "Máy hút bụi"}}))
        folder = Path(made["project_dir"])
        self.assertEqual((made["project"]["look_options"]["price_display"], made["project"]["look_options"]["safe_area"]), ("always", True))
        (first_error, _), (second_error, _), (_, got) = self.rpc(
            ("update_product_project", {"project_dir": str(folder), "base_revision": 1, "changes": {"look_options": {"price_display": "ending"}}}),
            ("update_product_project", {"project_dir": str(folder), "base_revision": 2,
                                        "changes": {"subtitle_options": {"backdrop": False}, "look_options": {"safe_area": False}}}),
            ("get_product_project", {"project_dir": str(folder)}))
        self.assertFalse(first_error or second_error)
        self.assertEqual(got["project"]["look_options"], {"panel_color": "#0E7A3B", "accent_color": "#FFD400", "price_display": "ending",
                                                          "safe_area": False})
        self.assertFalse(got["project"]["subtitle_options"]["backdrop"])

    def test_a_project_outside_the_known_output_folders_is_refused(self):
        elsewhere = self.root / "Khac" / "DubFlow Output"
        elsewhere.mkdir(parents=True)
        folder, _ = sku.create_in(elsewhere.parent, {"name": "X"})
        (error, text), = self.rpc(("get_product_project", {"project_dir": str(folder)}))
        self.assertTrue(error)
        self.assertIn("không nằm trong thư mục kết quả", text)
        # listed from its own root first, it can be opened
        (_, listed), (opened_error, _) = self.rpc(("list_product_projects", {"root": str(elsewhere)}),
                                                  ("get_product_project", {"project_dir": str(folder)}))
        self.assertEqual(len(listed), 1)
        self.assertFalse(opened_error)

    def test_a_client_cannot_set_host_fields(self):
        (error, text), = self.rpc(("create_product_project", {"output_root": str(self.results), "project": {"name": "X", "renders": []}}))
        self.assertTrue(error)
        self.assertIn("renders", text)

    def test_verify_goes_through_the_app_inbox(self):
        folder, made = sku.create_in(self.results, {"name": "Nồi chiên", "sku_id": "NC5L",
                                                    "footage_items": [{"path": "C:\\a\\clip.mp4", "origin": "discover"}]}, by="app")
        (error, text), = self.rpc(("verify_product_match", {"project_dir": str(folder)}))
        self.assertTrue(error)
        self.assertIn("ảnh mẫu", text)
        with sku._Lock(folder):
            stored = sku.read_project(folder)
            stored["reference_images"] = [{"file": "reference/a.jpg", "sha256": "a" * 64, "from_url": "", "w": 10, "h": 10}]
            sku._write(folder, stored)
        clip = made["footage_items"][0]["id"]
        (bad_error, _), (asked_error, asked) = self.rpc(
            ("verify_product_match", {"project_dir": str(folder), "footage_ids": ["f-00000000"]}),
            ("verify_product_match", {"project_dir": str(folder), "footage_ids": [clip]}))
        self.assertTrue(bad_error, "an id the project does not have")
        self.assertFalse(asked_error, asked)
        inbox = self.root / "control" / "inbox"
        request = json.loads((inbox / f"{asked['id']}.json").read_text(encoding="utf-8"))
        self.assertEqual((request["kind"], request["footage_ids"], request["project_dir"]), ("product_match", [clip], str(folder.resolve())))
        (_, waiting), = self.rpc(("get_product_project", {"project_dir": str(folder), "match_request": asked["id"]}))
        self.assertEqual(waiting["match_request"]["state"], "WAITING_FOR_APP")
        self.assertIsNone(waiting["match_check"])
        # the app takes it, answers STARTED and the check runs
        (inbox / "accepted").mkdir()
        (inbox / f"{asked['id']}.json").rename(inbox / "accepted" / f"{asked['id']}.json")
        (inbox / "results").mkdir()
        (inbox / "results" / f"{asked['id']}.json").write_text(json.dumps({"state": "STARTED", "message": "Đang kiểm định"}), encoding="utf-8")
        (folder / ".match").mkdir()
        (folder / ".match" / "status.json").write_text(json.dumps({"state": "RUNNING", "done": 1, "total": 2, "message": "1/2",
                                                                   "request_id": asked["id"], "started_at": 1}), encoding="utf-8")
        (_, started), = self.rpc(("get_product_project", {"project_dir": str(folder), "match_request": asked["id"]}))
        self.assertEqual(started["match_request"]["state"], "STARTED")
        self.assertEqual(started["match_check"], {"state": "RUNNING", "done": 1, "total": 2, "message": "1/2", "request_id": asked["id"]})
        self.assertEqual(label("verify_product_match", {"project_dir": str(folder)}), "Kiểm định khớp mẫu dự án sản phẩm Nồi chiên [NC5L]")

    def test_activity_labels_name_the_project(self):
        folder = "C:\\Videos\\DubFlow Output\\Ban hang - Nồi chiên [NC5L]"
        self.assertEqual(label("get_product_project", {"project_dir": folder}), "Mở dự án sản phẩm Nồi chiên [NC5L]")
        self.assertEqual(label("update_product_project", {"project_dir": folder, "changes": {"price": "1", "name": "x"}}),
                         "Sửa dự án sản phẩm Nồi chiên [NC5L]: name, price")
        self.assertEqual(label("create_product_project", {"project": {"name": "Bình"}}), "Tạo dự án sản phẩm “Bình”")
        self.assertEqual(label("list_product_projects", {}), "Xem các dự án sản phẩm (SKU)")


if __name__ == "__main__":
    unittest.main()
