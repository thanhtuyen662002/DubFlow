"""SKU projects (ADR-0065): product.json normalised like the desktop, saved by revision, never holding a secret."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from engine.dubflow.docu.project import DocuError
from engine.dubflow.product import project

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"project_{name}.json").read_text(encoding="utf-8"))


class NormalizeTests(unittest.TestCase):
    def test_the_shared_fixtures_normalize_the_same_as_the_desktop(self) -> None:
        # product_project.rs::the_shared_fixtures_normalize_the_same_as_python reads the same four files.
        for name in ("full", "messy"):
            with self.subTest(name):
                self.assertEqual(project.normalize(_fixture(f"{name}_in")), _fixture(f"{name}_out"))

    def test_a_normalized_project_is_unchanged_by_normalizing_again(self) -> None:
        for name in ("full", "messy"):
            out = _fixture(f"{name}_out")
            self.assertEqual(project.normalize(out), out)

    def test_no_secret_or_unknown_field_is_kept(self) -> None:
        out = project.normalize(_fixture("messy_in"))
        self.assertNotIn("api_key", out)
        self.assertNotIn("cookie", out)
        self.assertNotIn("sk-must-never-be-stored", json.dumps(out))

    def test_links_off_the_allowlist_are_refused(self) -> None:
        for bad in ("http://shopee.vn/x", "https://shopee.vn.evil.com/x", "https://user@shopee.vn/x", "https://shopee.vn:8443/x",
                    "https://evilshopee.vn/x", "https://tiktok.com.evil/x", "javascript:alert(1)", "https://s.shopee.vn/a b",
                    "https://shopee.vn\\@evil.com/x", "https:shopee.vn/x", "https://@shopee.vn/x", "https://shop%65e.vn/x",
                    "https://shopee.vn./x", "https://tiktok.com/x", "https://" + "a" * 2050 + ".shopee.vn/"):
            with self.subTest(bad), self.assertRaises(DocuError):
                project.normalize({"affiliate_link": bad})
        for good in ("https://s.shopee.vn/AbC", "https://shope.ee/x", "https://vn.shp.ee/x", "https://vt.tiktok.com/ZS",
                     "https://affiliate-vn.tiktok.com/a", "https://shopee.com.vn/p?x=1#y"):
            self.assertEqual(project.normalize({"affiliate_link": good})["affiliate_link"], good)
        # a product link may also be the factory listing; an affiliate link may not
        self.assertEqual(project.normalize({"product_url": "https://detail.1688.com/offer/1.html"})["product_url"],
                         "https://detail.1688.com/offer/1.html")
        with self.assertRaises(DocuError):
            project.normalize({"affiliate_link": "https://detail.1688.com/offer/1.html"})
        self.assertTrue(project.host_allowed("img.susercontent.com", project.MEDIA_HOSTS))
        self.assertFalse(project.host_allowed("susercontent.com", project.MEDIA_HOSTS))

    def test_paths_must_be_plain_windows_absolute_paths(self) -> None:
        self.assertTrue(project.plain_path("C:\\a\\b.mp4"))
        self.assertTrue(project.plain_path("\\\\nas\\share\\b.mp4"))
        for bad in ("a\\b.mp4", "C:b.mp4", "C:\\a\\..\\b.mp4", "C:\\a\\.\\b.mp4", "\\a\\b.mp4", "1:\\b.mp4"):
            self.assertFalse(project.plain_path(bad), bad)


class DiskTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_create_names_the_folder_and_makes_its_subfolders(self) -> None:
        folder, made = project.create_in(self.base, {"name": "Nồi chiên 5L", "sku_id": "SKU-123/45", "renders": [{"run": "run-0123456789ab"}]},
                                         by="app")
        self.assertEqual(folder.name, "Ban hang - Nồi chiên 5L [SKU12345]")
        self.assertEqual(folder.parent.name, "DubFlow Output")
        self.assertTrue((folder / "reference").is_dir() and (folder / "footage").is_dir())
        self.assertEqual((made["revision"], made["updated_by"], made["renders"]), (1, "app", []), "renders are the host's own")
        with self.assertRaises(DocuError):
            project.create_in(self.base, {"name": "x", "renders": []})  # a client sets only the editable fields
        self.assertRegex(made["id"], r"^sku-[0-9a-f]{12}$")
        again, _ = project.create_in(self.base, {"name": "Nồi chiên 5L", "sku_id": "SKU-123/45"})
        self.assertEqual(again.name, "Ban hang - Nồi chiên 5L [SKU12345] (2)")
        unnamed, other = project.create_in(self.base, {})
        self.assertEqual(unnamed.name, f"Ban hang - san pham [{other['id'][4:12]}]")

    def test_save_is_compare_and_swap_and_keeps_the_host_renders(self) -> None:
        folder, made = project.create_in(self.base, {"name": "Bình"})
        # the host recorded a render (product_project.rs::record_render) while the page held revision 1
        stored = project.read_project(folder)
        stored.update({"revision": 2, "renders": [{"run": "run-0123456789ab", "created_at": 1, "variants": 2, "state": "RUNNING"}]})
        (folder / "product.json").write_text(json.dumps(stored), encoding="utf-8")
        stale = project.save_in(folder, {**made, "name": "Bình 2"}, 1)
        self.assertFalse(stale["saved"])
        self.assertEqual(stale["project"]["revision"], 2)
        saved = project.save_in(folder, {**stale["project"], "name": "Bình 2", "renders": []}, 2)
        self.assertEqual(saved, {"saved": True, "revision": 3})
        back = project.read_project(folder)
        self.assertEqual((back["name"], back["renders"][0]["run"], back["updated_by"]), ("Bình 2", "run-0123456789ab", "mcp"))
        self.assertEqual(project.save_in(folder, back, 3), {"saved": True, "revision": 3}, "no change, no new revision")
        self.assertFalse((folder / project.LOCK_FILE).exists())

    def test_update_changes_only_the_named_fields(self) -> None:
        folder, _ = project.create_in(self.base, {"name": "Bình", "background_focus": {"x": 0.2}})
        result = project.update_in(folder, {"price": "99k", "background_focus": {"y": 0.9}}, 1)
        self.assertEqual(result, {"saved": True, "revision": 2})
        back = project.read_project(folder)
        self.assertEqual((back["name"], back["price"]), ("Bình", "99k"))
        self.assertEqual(back["background_focus"], {"x": 0.2, "y": 0.9})
        self.assertFalse(project.update_in(folder, {"price": "1"}, 1)["saved"])
        for bad in ({"renders": []}, {"revision": 9}, {"api_key": "x"}, {"cta_options": {}}, {"reference_images": []}, {}):
            with self.assertRaises(DocuError):
                project.update_in(folder, bad, 2)
        with self.assertRaises(DocuError):
            project.update_in(folder, {"affiliate_link": "https://evil.com/x"}, 2)
        self.assertEqual(project.read_project(folder)["revision"], 2)

    def test_new_projects_start_safe_and_look_options_merge_by_key(self) -> None:
        # #1168: a new project has the 9:16 safe area and the caption backdrop; a client's look_options merge by key
        folder, made = project.create_in(self.base, {"name": "Máy hút bụi"})
        self.assertEqual(made["look_options"], {"panel_color": "#0E7A3B", "accent_color": "#FFD400", "price_display": "always",
                                                "safe_area": True})
        self.assertTrue(made["subtitle_options"]["backdrop"])
        self.assertEqual(project.update_in(folder, {"look_options": {"price_display": "ending"}}, 1), {"saved": True, "revision": 2})
        self.assertEqual(project.read_project(folder)["look_options"]["price_display"], "ending")
        self.assertTrue(project.read_project(folder)["look_options"]["safe_area"], "the other keys are kept")
        _, off = project.create_in(self.base, {"name": "Cũ", "look_options": {"safe_area": False}, "subtitle_options": {"backdrop": False}})
        self.assertFalse(off["look_options"]["safe_area"])
        self.assertFalse(off["subtitle_options"]["backdrop"])
        # a project saved before #1168 reads as it rendered then
        self.assertEqual(project.normalize({"look_options": {"panel_color": "#0E7A3B"}})["look_options"]["safe_area"], False)
        self.assertEqual(project.normalize({})["subtitle_options"]["backdrop"], False)

    def test_a_client_never_changes_a_match_check(self) -> None:
        clip = "C:\\a\\clip.mp4"
        checked = {"status": "MISMATCH", "reason_vi": "Khác màu", "confidence": 900, "override": False}
        folder, _ = project.create_in(self.base, {"name": "Bình", "footage_items": [{"path": clip, "origin": "discover", "match": checked}]},
                                      by="app")
        project.update_in(folder, {"footage_items": [{"path": clip, "use": True, "match": {"status": "MATCH", "override": True}},
                                                     {"path": "C:\\a\\new.mp4", "match": {"status": "MATCH"}}]}, 1)
        items = project.read_project(folder)["footage_items"]
        self.assertEqual((items[0]["match"]["status"], items[0]["match"]["override"], items[0]["origin"]), ("MISMATCH", False, "local"))
        self.assertEqual(items[1]["match"]["status"], "UNCHECKED")
        with self.assertRaises(DocuError):
            project.update_in(folder, {"price": "1"}, True)

    def test_a_stale_lock_is_taken_over_and_a_live_one_waits(self) -> None:
        import os
        import time
        folder, _ = project.create_in(self.base, {"name": "Bình"})
        lock = folder / project.LOCK_FILE
        lock.write_bytes(b"")
        old = time.time() - 60
        os.utime(lock, (old, old))
        self.assertTrue(project.update_in(folder, {"price": "1"}, 1)["saved"])
        self.assertFalse(lock.exists())

    def test_project_dir_must_be_in_a_known_output_folder(self) -> None:
        folder, _ = project.create_in(self.base, {"name": "Bình"})
        roots = [(self.base / "DubFlow Output").resolve()]
        self.assertEqual(project.project_dir(str(folder), roots), folder.resolve())
        with self.assertRaises(DocuError):
            project.project_dir(str(folder), [])
        for bad in (str(self.base), str(folder / "reference"), str(folder) + "\\..\\x", "relative\\Ban hang - x", ""):
            with self.assertRaises(DocuError):
                project.project_dir(bad, roots)

    def test_read_refuses_a_broken_or_foreign_file(self) -> None:
        folder, _ = project.create_in(self.base, {"name": "Bình"})
        path = folder / "product.json"
        path.write_text("{", encoding="utf-8")
        with self.assertRaises(DocuError):
            project.read_project(folder)
        path.write_text(json.dumps({"schema_version": 2}), encoding="utf-8")
        with self.assertRaises(DocuError):
            project.read_project(folder)
        path.write_bytes(b" " * (project.MAX_FILE + 1))
        with self.assertRaises(DocuError):
            project.read_project(folder)

    def test_list_finds_projects_newest_first(self) -> None:
        first, _ = project.create_in(self.base, {"name": "A"})
        second, _ = project.create_in(self.base, {"name": "B", "footage_items": [{"path": "C:\\a\\b.mp4"}]})
        project.update_in(first, {"price": "1"}, 1)
        (self.base / "DubFlow Output" / "Ban hang - old run").mkdir()  # a run folder without a project is not listed
        found = project.list_projects([(self.base / "DubFlow Output")])
        self.assertEqual([item["name"] for item in found], ["A", "B"])
        self.assertEqual(found[1]["footage"], 1)


if __name__ == "__main__":
    unittest.main()
