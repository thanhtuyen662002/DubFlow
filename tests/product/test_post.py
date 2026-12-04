"""Gói đăng bài (#1114): ``engine/dubflow/product/post.py``."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from engine.dubflow.product import post, project

RUN = "run-0123456789ab"
LINK = "https://s.shopee.vn/AbC123?utm=x"
PRODUCT = {
    "name": "Nồi chiên không dầu Lock&Lock 5.2L", "price": "1.290.000đ", "affiliate_link": LINK,
    "features": ["Lòng nồi 5,2 lít cho cả nhà", "Ít dầu mỡ, giòn đều", "Hẹn giờ 60 phút"],
    "target_audience": "Gia đình bận rộn",
}


def finished(folder: Path, run: str = RUN, state: str = "COMPLETED", ok: bool = True) -> Path:
    work = folder / run / ".dubflow-work"
    work.mkdir(parents=True)
    (work / "status.json").write_text(json.dumps({"schema_version": 1, "state": state, "videos": [{"index": 1, "ok": ok}]}),
                                      encoding="utf-8")
    return folder / run


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def make(self, **changes) -> Path:
        folder, _ = project.create_in(self.base, {**PRODUCT, **changes}, by="app")
        return folder


class SharedTests(unittest.TestCase):
    def test_platform_limits_are_seo_platforms_ts(self) -> None:
        source = (Path(__file__).resolve().parents[2] / "apps" / "desktop" / "src" / "features" / "seo" / "platforms.ts").read_text(encoding="utf-8")
        import re
        for platform in post.PLATFORMS:
            block = re.search(platform + r": \{\s*name: [^\n]*?titleMax: (\d+), descriptionMax: (\d+), hashtagMin: (\d+), hashtagMax: (\d+)", source)
            self.assertIsNotNone(block, platform)
            self.assertEqual(post.RULES[platform], tuple(int(value) for value in block.groups()), platform)
        view = (Path(__file__).resolve().parents[2] / "apps" / "desktop" / "src" / "features" / "product" / "post.ts").read_text(encoding="utf-8")
        for platform in post.PLATFORMS:
            self.assertIn(f'{platform}: "{post.LABELS[platform]}"', view)
            self.assertIn(f'{platform}: "{post.FILES[platform]}"', view)


class OfflineTests(unittest.TestCase):
    def test_every_platform_has_two_titles_a_description_and_its_hashtags(self) -> None:
        posts, warnings = post.offline(project.normalize(PRODUCT))
        self.assertEqual(warnings, [])
        for platform in post.PLATFORMS:
            item = posts[platform]
            title_max, description_max, low, high = post.RULES[platform]
            self.assertEqual(len(item["titles"]), 2)
            self.assertNotEqual(item["titles"][0], item["titles"][1])
            self.assertTrue(all(len(title) <= min(title_max, post.TITLE_LENGTH[platform]) for title in item["titles"]))
            self.assertTrue(item["description"] and len(item["description"]) <= description_max)
            self.assertTrue(low <= len(item["hashtags"]) <= high, (platform, item["hashtags"]))
            self.assertTrue(all(post._HASHTAG.fullmatch(tag) for tag in item["hashtags"]))
            self.assertIn("Nồi chiên không dầu Lock&Lock 5.2L", item["titles"][0])
        self.assertIn("#noichienkhongdau", posts["tiktok"]["hashtags"])
        self.assertIn("#shorts", posts["youtube"]["hashtags"])
        self.assertIn("1.290.000đ", posts["facebook"]["description"])
        self.assertIn("Phù hợp cho: Gia đình bận rộn", posts["youtube"]["description"])

    def test_the_link_is_only_in_the_pinned_comment(self) -> None:
        normalized = project.normalize(PRODUCT)
        posts, _ = post.offline(normalized)
        for platform in post.PLATFORMS:
            text = json.dumps(posts[platform], ensure_ascii=False)
            self.assertNotIn("shopee", text)
            self.assertFalse(post.has_link(text))
        self.assertEqual(post.pinned_comment(normalized), f"Nồi chiên không dầu Lock&Lock 5.2L\nGiá: 1.290.000đ\nLink mua: {LINK}")
        self.assertEqual(post.CTA["facebook"], "Link mua ở bình luận ghim.")
        self.assertIn(post.CTA["facebook"], posts["facebook"]["description"])

    def test_youtube_shorts_never_asks_for_the_link_below(self) -> None:
        posts, _ = post.offline(project.normalize(PRODUCT))
        self.assertIsNone(post.link_below(json.dumps(posts["youtube"], ensure_ascii=False)))
        self.assertIn(post.CTA["youtube"], posts["youtube"]["description"])
        for text in ("Bấm link xanh dưới bình luận nhé", "link ở bình luận ghim", "Nhấn vào liên kết", "xem link trong bio",
                     "mua ở phần bình luận", "link bên dưới"):
            self.assertIsNotNone(post.link_below(text), text)
        for text in ("Kết nối liên kết Bluetooth ổn định", "Theo dõi kênh để xem thêm"):
            self.assertIsNone(post.link_below(text), text)

    def test_features_with_banned_words_are_left_out_and_a_banned_name_is_refused(self) -> None:
        posts, warnings = post.offline(project.normalize({**PRODUCT, "features": [
            "Giọng AI đọc hay", "Hỗ trợ điều trị đau lưng", "Xem shopee.vn/abc", "Giòn đều"]}))
        self.assertEqual(len(warnings), 3)
        self.assertIn("giọng ai", warnings[0])
        self.assertIn("công bố y tế", warnings[1])
        self.assertIn("có link", warnings[2])
        self.assertIn("Giòn đều", posts["facebook"]["description"])
        self.assertNotIn("điều trị", json.dumps(posts, ensure_ascii=False))
        for name, code in (("Máy massage chữa bệnh xương khớp", "BANNED_WORD"), ("Nồi DubFlow", "BANNED_WORD"), ("Nồi www.x.com", "LINK_IN_TEXT"),
                           ("", "NO_NAME")):
            with self.assertRaises(post.PostError) as caught:
                post.offline(project.normalize({**PRODUCT, "name": name}))
            self.assertEqual(caught.exception.code, code, name)

    def test_banned_words_are_whole_words(self) -> None:
        self.assertEqual(post.banned("Dùng ChatGPT viết"), ("chatgpt", "tên công cụ làm video"))
        self.assertEqual(post.banned("lồng tiếng AI"), ("lồng tiếng ai", "nhắc tới giọng đọc AI"))
        self.assertIsNone(post.banned("thiết kế không giống ai"))
        self.assertIsNone(post.banned("Pin settsu"))  # "tts" inside a word is not the tool
        self.assertIsNone(post.banned("Camera AI chống trộm"))

    def test_links_are_found_and_sizes_are_not(self) -> None:
        for text in ("https://x.vn", "www.abc", "xem shopee.vn", "shope.ee/abc", "bit.ly/x"):
            self.assertTrue(post.has_link(text), text)
        for text in ("Dung tích 5.2L", "Giá 1.290.000đ", "Phiên bản 2.0", "Lock&Lock"):
            self.assertFalse(post.has_link(text), text)

    def test_without_an_affiliate_link_the_pinned_comment_has_none_and_says_so(self) -> None:
        normalized = project.normalize({**PRODUCT, "affiliate_link": "", "price": ""})
        _, warnings = post.offline(normalized)
        self.assertEqual(post.pinned_comment(normalized), "Nồi chiên không dầu Lock&Lock 5.2L")
        self.assertIn("chưa có link affiliate", warnings[-1])


class DraftTests(unittest.TestCase):
    def draft(self, **changes):
        value = {platform: {"titles": ["Tiêu đề một #tag", "Tiêu đề hai", "Tiêu đề ba"], "description": "Mô tả hay.\n#a #b",
                            "hashtags": ["nồi chiên", "#bep", "x"]} for platform in post.PLATFORMS}
        value.update(changes)
        return value

    def test_a_draft_is_held_to_the_limits(self) -> None:
        posts = post.from_draft(self.draft(youtube={"titles": ["A" * 300, "B"], "description": "x" * 9000, "hashtags": []}))
        self.assertEqual(posts["tiktok"]["titles"], ["Tiêu đề một", "Tiêu đề hai"])
        self.assertEqual(posts["tiktok"]["description"], "Mô tả hay.")
        self.assertEqual(posts["tiktok"]["hashtags"][:2], ["#noichien", "#bep"])
        self.assertLessEqual(len(posts["youtube"]["titles"][0]), 100)
        self.assertEqual(len(posts["youtube"]["description"]), 5000)
        self.assertEqual(posts["youtube"]["hashtags"], ["#shorts", "#review", "#reviewsanpham"])
        post.check(posts)

    def test_a_draft_without_two_titles_or_a_description_is_refused(self) -> None:
        for broken in ({"titles": ["Một"], "description": "x"}, {"titles": ["Một", "Hai"], "description": "  "}, "x"):
            with self.assertRaises(post.PostError):
                post.from_draft(self.draft(facebook=broken))
        with self.assertRaises(post.PostError):
            post.from_draft([1])

    def test_check_refuses_links_banned_words_and_a_shorts_link_cta(self) -> None:
        cases = (
            ("facebook", {"titles": ["A", "B"], "description": f"Mua tại {LINK}"}, "LINK_IN_TEXT"),
            ("tiktok", {"titles": ["Giọng AI cực hay", "B"], "description": "x"}, "BANNED_WORD"),
            ("youtube", {"titles": ["A", "B"], "description": "Bấm link xanh dưới bình luận"}, "SHORTS_CTA"),
            ("facebook", {"titles": ["A", "B"], "description": "Hết tiểu đường sau 7 ngày"}, "BANNED_WORD"),
        )
        for platform, item, code in cases:
            with self.assertRaises(post.PostError) as caught:
                post.check(post.from_draft(self.draft(**{platform: {**item, "hashtags": []}})))
            self.assertEqual(caught.exception.code, code, (platform, item))
        # Facebook and TikTok may point to the pinned comment; YouTube may not
        post.check(post.from_draft(self.draft(facebook={"titles": ["A", "B"], "description": "Link mua ở bình luận ghim."})))


class ExportTests(Base):
    def test_export_writes_the_package_and_records_it(self) -> None:
        folder = self.make()
        finished(folder)
        package = post.export(folder, RUN)
        target = folder / "post_package" / RUN
        self.assertEqual(sorted(path.name for path in target.iterdir()),
                         ["facebook_reels.txt", "pinned_comment.txt", "post_package.json", "tiktok.txt", "youtube_shorts.txt"])
        self.assertEqual((target / "pinned_comment.txt").read_bytes().decode("utf-8"),
                         f"Nồi chiên không dầu Lock&Lock 5.2L\r\nGiá: 1.290.000đ\r\nLink mua: {LINK}\r\n")
        text = (target / "facebook_reels.txt").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("Facebook Reels\n\nTiêu đề A:\n"))
        self.assertNotIn("shopee", text)
        self.assertEqual(json.loads((target / "post_package.json").read_text(encoding="utf-8")), package)
        self.assertEqual(package["source"], "offline")
        self.assertEqual(package["affiliate_link"], LINK)
        self.assertEqual(package["platforms"]["youtube"]["file"], "youtube_shorts.txt")
        renders = project.read_project(folder)["renders"]
        self.assertEqual([(item["run"], item["state"], item["post_package"]) for item in renders], [(RUN, "COMPLETED", f"post_package/{RUN}")])
        self.assertEqual(post.read_package(folder, RUN), package)
        # the page reads the same package (test/product_post.test.mjs)
        fixture = json.loads((Path(__file__).parent / "fixtures" / "post_package.json").read_text(encoding="utf-8"))
        self.assertEqual({**package, "created_at": 0}, fixture)

    def test_a_known_render_keeps_its_state_and_a_draft_is_the_ai_package(self) -> None:
        folder = self.make()
        finished(folder)
        current = project.read_project(folder)
        current["renders"] = [{"run": RUN, "created_at": 5, "variants": 2, "state": "RUNNING", "post_package": ""}]
        project._write(folder, current)
        draft = DraftTests().draft()
        package = post.export(folder, RUN, draft=draft)
        self.assertEqual(package["source"], "ai")
        self.assertEqual(package["pinned_comment"].splitlines()[-1], f"Link mua: {LINK}")  # never the AI's
        self.assertEqual(project.read_project(folder)["renders"][0],
                         {"run": RUN, "created_at": 5, "variants": 2, "state": "RUNNING", "post_package": f"post_package/{RUN}"})

    def test_keep_leaves_a_package_as_it_is(self) -> None:
        folder = self.make()
        finished(folder)
        first = post.export(folder, RUN, draft=DraftTests().draft())
        again = post.export(folder, RUN, keep=True)
        self.assertEqual(again, first)
        self.assertEqual(post.export(folder, RUN)["source"], "offline")

    def test_unfinished_unknown_or_linked_runs_are_refused(self) -> None:
        folder = self.make()
        for run, code in (("run-1", "BAD_RUN"), ("../x", "BAD_RUN"), (RUN, "NOT_FOUND")):
            with self.assertRaises(post.PostError) as caught:
                post.export(folder, run)
            self.assertEqual(caught.exception.code, code)
        finished(folder, state="RUNNING")
        with self.assertRaises(post.PostError) as caught:
            post.export(folder, RUN)
        self.assertEqual(caught.exception.code, "RUN_NOT_FINISHED")
        other = self.make(name="Bình")
        finished(other, ok=False, state="FAILED")
        with self.assertRaises(post.PostError):
            post.export(other, RUN)
        cancelled = self.make(name="Ấm")
        finished(cancelled, state="CANCELLED")
        self.assertEqual(post.export(cancelled, RUN)["run"], RUN)

    def test_a_linked_package_folder_is_refused(self) -> None:
        folder = self.make()
        finished(folder)
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        try:
            os.symlink(elsewhere, folder / "post_package", target_is_directory=True)
        except OSError:
            self.skipTest("symlinks need Developer Mode or admin on Windows")
        with self.assertRaises(post.PostError) as caught:
            post.export(folder, RUN)
        self.assertEqual(caught.exception.code, "BAD_FOLDER")
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_a_link_left_as_a_partial_file_is_never_written_through(self) -> None:
        folder = self.make()
        finished(folder)
        target = folder / "post_package" / RUN
        target.mkdir(parents=True)
        outside = self.base / "outside.txt"
        outside.write_text("keep", encoding="utf-8")
        try:
            os.symlink(outside, target / "tiktok.txt.partial")
        except OSError:
            self.skipTest("symlinks need Developer Mode or admin on Windows")
        post.export(folder, RUN)
        self.assertEqual(outside.read_text(encoding="utf-8"), "keep")
        self.assertTrue((target / "tiktok.txt").is_file())

    def test_after_render_is_quiet_outside_a_project_and_reports_a_refusal(self) -> None:
        loose = self.base / "loose" / RUN
        loose.mkdir(parents=True)
        self.assertIsNone(post.after_render(loose))
        folder = self.make()
        finished(folder)
        self.assertEqual(post.after_render(folder / RUN), {"ok": True, "path": f"post_package/{RUN}", "warnings": []})
        bad = self.make(name="Nồi DubFlow")
        finished(bad)
        result = post.after_render(bad / RUN)
        self.assertEqual((result["ok"], result["code"]), (False, "BANNED_WORD"))
        self.assertFalse((bad / "post_package").exists())

    def test_cli_reads_a_draft_from_stdin(self) -> None:
        folder = self.make()
        finished(folder)
        stdin = io.TextIOWrapper(io.BytesIO(json.dumps(DraftTests().draft()).encode("utf-8")))
        out = io.StringIO()
        with mock.patch.object(sys, "stdin", stdin), mock.patch.object(sys, "stdout", out):
            code = post.main(["--project", str(folder), "--run", RUN, "--draft-stdin"])
        result = json.loads(out.getvalue().splitlines()[-1])
        self.assertEqual((code, result["ok"], result["package"]["source"]), (0, True, "ai"))
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            code = post.main(["--project", str(folder), "--run", "run-x"])
        self.assertEqual((code, json.loads(out.getvalue())["code"]), (1, "BAD_RUN"))


if __name__ == "__main__":
    unittest.main()
