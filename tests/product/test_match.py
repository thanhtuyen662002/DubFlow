"""The SKU match gate (ADR-0065, #1109): keyframes, the AI's verdict made safe, the cache, results in product.json."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from engine.dubflow.product import match, project

JPEG = b"\xff\xd8\xff\xe0" + b"frame" * 20


def fake_ffmpeg(argv: list[str]) -> int:
    """Writes a small JPEG where FFmpeg was asked to, as the real one would."""
    Path(argv[-1]).write_bytes(JPEG + argv[-1].encode("utf-8"))
    return 0


class AiError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


class VerdictTests(unittest.TestCase):
    def test_keyframes_follow_the_clip_length(self) -> None:
        self.assertEqual(match.sample_fractions(15_000), (0.2, 0.5, 0.8))
        self.assertEqual(match.sample_fractions(15_001), (0.1, 0.3, 0.5, 0.7, 0.9))
        self.assertEqual(match.sample_times(10_000), [2000, 5000, 8000])
        self.assertEqual(match.sample_times(60_000), [6000, 18000, 30000, 42000, 54000])

    def test_a_sure_answer_is_kept(self) -> None:
        found = match.verdict({"status": "MATCH", "reason_vi": "Cùng kiểu dáng và màu đen.", "confidence": 92,
                               "differences": [{"kind": "angle", "detail": "Quay từ trên"}, {"kind": "bogus", "detail": "x"}]})
        self.assertEqual((found["status"], found["confidence"]), ("MATCH", 920))
        self.assertEqual(found["differences"], [{"kind": "angle", "detail": "Quay từ trên"}])
        self.assertEqual(match.verdict({"status": "MISMATCH", "reason_vi": "Khác màu.", "confidence": 0.9, "differences": []})["confidence"], 900)

    def test_an_unsure_or_broken_answer_is_never_a_match(self) -> None:
        unsure = match.verdict({"status": "MATCH", "reason_vi": "Có vẻ giống.", "confidence": 45, "differences": []})
        self.assertEqual(unsure["status"], "WARNING")
        self.assertTrue(unsure["reason_vi"].startswith("AI chưa chắc chắn (450/1000)"))
        self.assertEqual(match.verdict({"status": "MISMATCH", "reason_vi": "Khác.", "confidence": 30, "differences": []})["status"], "WARNING")
        long = match.verdict({"status": "WARNING", "reason_vi": "dài " * 400, "confidence": 70, "differences": []})
        self.assertLessEqual(len(long["reason_vi"]), 300)

    def test_a_0_to_100_answer_is_kept_on_the_0_to_1000_scale(self) -> None:
        """The prompt asks for 0–100; product.json and the 500 threshold are 0–1000 (#1128)."""
        def answered(confidence, status="MATCH"):
            found = match.verdict({"status": status, "reason_vi": "Cùng kiểu dáng.", "confidence": confidence, "differences": []})
            return found["status"], found["confidence"]
        self.assertEqual(answered(85), ("MATCH", 850), "a real model's 85 is a sure match, not a warning")
        self.assertEqual(answered(85, "MISMATCH"), ("MISMATCH", 850))
        self.assertEqual(answered(50), ("MATCH", 500), "the threshold itself is sure enough")
        self.assertEqual(answered(49), ("WARNING", 490))
        self.assertEqual(answered(100), ("MATCH", 1000))
        self.assertEqual(answered(85.0), ("MATCH", 850))
        self.assertEqual(answered(85.4), ("MATCH", 854))
        self.assertEqual(answered(0.85), ("MATCH", 850), "a 0–1 fraction is read as such")
        self.assertEqual(answered(1.0), ("MATCH", 1000))
        self.assertEqual(answered(1), ("WARNING", 10), "the integer 1 is 1/100")
        self.assertEqual(answered(0), ("WARNING", 0))
        self.assertEqual(answered(70, "WARNING"), ("WARNING", 700))

    def test_an_answer_off_the_schema_or_the_scale_is_an_error(self) -> None:
        """An error, not a warning: the gate stops it until the user checks again or confirms (#1128)."""
        for broken in (None, "MATCH", "not json", {}, {"status": "OK", "reason_vi": "x", "confidence": 99},
                       {"status": "match", "reason_vi": "x", "confidence": 99}, {"status": "MATCH", "reason_vi": "", "confidence": 99},
                       {"status": "MATCH", "reason_vi": "   ", "confidence": 99}, {"status": "MATCH", "reason_vi": "x", "confidence": True},
                       {"status": "MATCH", "reason_vi": "x"}, {"status": "MATCH", "reason_vi": "x", "confidence": "85"},
                       {"status": "MATCH", "reason_vi": "x", "confidence": None}, {"status": "MATCH", "reason_vi": "x", "confidence": float("nan")},
                       # off 0–100: 300 may mean 300/1000; it must never be clamped to a sure 1000
                       {"status": "MATCH", "reason_vi": "x", "confidence": 101}, {"status": "MATCH", "reason_vi": "x", "confidence": 300},
                       {"status": "MATCH", "reason_vi": "x", "confidence": 850}, {"status": "MATCH", "reason_vi": "x", "confidence": -5},
                       {"status": "MATCH", "reason_vi": "x", "confidence": float("inf")}):
            with self.subTest(broken=broken):
                found = match.verdict(broken)
                self.assertEqual((found["status"], found["confidence"]), ("ERROR", 0))
                self.assertEqual(found["reason_vi"], match.OFF_SCHEMA)
        self.assertIn("kiểm định lại hoặc tự xác nhận", match.OFF_SCHEMA)

    def test_a_cached_verdict_keeps_its_0_to_1000_value(self) -> None:
        """A cached answer is already 0–1000: read back, 920 stays 920 (it read as 1000 before #1128)."""
        sure = match.verdict({"status": "MATCH", "reason_vi": "Đúng mẫu.", "confidence": 92, "differences": []})
        self.assertEqual(match.verdict(sure, stored=True), sure)
        unsure = match.verdict({"status": "MATCH", "reason_vi": "Có vẻ giống.", "confidence": 45, "differences": []})
        again = match.verdict(unsure, stored=True)
        self.assertEqual((again["status"], again["confidence"], again["reason_vi"]), ("WARNING", 450, unsure["reason_vi"]))
        for broken in (1001, -1, 92.0, True, None):
            with self.subTest(stored=broken):
                self.assertEqual(match.verdict(sure | {"confidence": broken}, stored=True)["status"], "ERROR")

    def test_the_cache_key_changes_with_every_input(self) -> None:
        base = match.cache_key("a" * 64, "b" * 64, "claude", "m1")
        for other in (match.cache_key("c" * 64, "b" * 64, "claude", "m1"), match.cache_key("a" * 64, "d" * 64, "claude", "m1"),
                      match.cache_key("a" * 64, "b" * 64, "gemini", "m1"), match.cache_key("a" * 64, "b" * 64, "claude", "m2")):
            self.assertNotEqual(base, other)
        self.assertRegex(base, r"^[0-9a-f]{64}$")

    def test_frames_are_small_jpegs_at_the_sample_times(self) -> None:
        argv = match.frame_argv(Path("ffmpeg"), Path("clip.mp4"), 7500, 512, Path("out.jpg"))
        self.assertEqual(argv[argv.index("-ss") + 1], "7.500")
        self.assertIn("scale=512:512:force_original_aspect_ratio=decrease", argv[argv.index("-vf") + 1])
        self.assertNotIn("-ss", match.frame_argv(Path("ffmpeg"), Path("photo.jpg"), None, 768, Path("out.jpg")))


class CheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.files = {}
        for name in ("short.mp4", "long.mp4", "photo.jpg"):
            path = root / name
            path.write_bytes(name.encode("utf-8") * 50)
            self.files[f"C:\\clips\\{name}"] = path
        self.folder, _ = project.create_in(root, {
            "name": "Nồi chiên 5L", "sku_id": "NC5L",
            "reference_images": [{"file": "reference/a1.jpg", "sha256": "0" * 64, "w": 10, "h": 10}],
            "footage_items": [{"path": "C:\\clips\\short.mp4", "origin": "discover"}, {"path": "C:\\clips\\long.mp4", "origin": "1688"},
                              {"path": "C:\\clips\\photo.jpg", "origin": "local"}, {"path": "C:\\clips\\missing.mp4", "origin": "queue"}]},
            by="app")
        (self.folder / "reference" / "a1.jpg").write_bytes(JPEG)
        self.asked: list[list[dict]] = []
        self.answers = {"short.mp4": {"status": "MATCH", "reason_vi": "Đúng mẫu.", "confidence": 95, "differences": []},
                        "long.mp4": {"status": "MISMATCH", "reason_vi": "Khác màu nắp.", "confidence": 90,
                                     "differences": [{"kind": "color", "detail": "Nắp đỏ"}]},
                        "photo.jpg": "not json"}

    def tearDown(self) -> None:
        self.temp.cleanup()

    def locate(self, path: str) -> Path:
        if path not in self.files:
            raise match.ProductError(f"Không tìm thấy ảnh/clip: {path.rsplit(chr(92), 1)[-1]}")
        return self.files[path]

    def ask(self, system, schema, parts):
        self.asked.append(parts)
        which = next(part["text"] for part in parts if part.get("text", "").startswith("KHUNG"))
        images = sum("image" in part for part in parts)
        name = "photo.jpg" if "từ một ảnh" in which else ("short.mp4" if images == 1 + 3 else "long.mp4")
        return self.answers[name], "model-used"

    def check(self, **kwargs):
        durations = {self.files["C:\\clips\\short.mp4"]: 12_000, self.files["C:\\clips\\long.mp4"]: 40_000}
        return match.check(self.folder, ask=kwargs.pop("ask", self.ask), provider="claude", model="m1", ffmpeg=Path("ffmpeg"),
                           probe=lambda path: durations[path], run=fake_ffmpeg, locate=self.locate, **kwargs)

    def items(self) -> dict[str, dict]:
        return {item["path"].rsplit("\\", 1)[-1]: item for item in project.read_project(self.folder)["footage_items"]}

    def test_each_item_is_checked_and_recorded_in_the_project(self) -> None:
        status = self.check(request_id="mcp-20261204-120000-abcd")
        self.assertEqual(status["state"], "COMPLETED")
        self.assertEqual(status["counts"], {"MATCH": 1, "MISMATCH": 1, "ERROR": 2})
        self.assertEqual(status["request_id"], "mcp-20261204-120000-abcd")
        # 3 frames for a 12 s clip, 5 for a 40 s one, 1 for a photo; each with the one reference photo first
        self.assertEqual(sorted(sum("image" in part for part in parts) for parts in self.asked), [2, 4, 6])
        items = self.items()
        self.assertEqual((items["short.mp4"]["match"]["status"], items["short.mp4"]["match"]["confidence"]), ("MATCH", 950))
        self.assertEqual((items["long.mp4"]["match"]["status"], items["long.mp4"]["use"]), ("MISMATCH", False), "a mismatch is unticked")
        photo = items["photo.jpg"]["match"]
        self.assertEqual((photo["status"], photo["reason_vi"], photo["cache_key"]), ("ERROR", match.OFF_SCHEMA, ""), "an answer off the schema")
        self.assertEqual(items["missing.mp4"]["match"]["status"], "ERROR")
        self.assertIn("missing.mp4", items["missing.mp4"]["match"]["reason_vi"])
        self.assertRegex(items["short.mp4"]["match"]["cache_key"], r"^[0-9a-f]{64}$")
        on_disk = json.loads((self.folder / ".match" / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk["state"], "COMPLETED")
        self.assertNotIn("key", json.dumps(project.read_project(self.folder)).replace("cache_key", "").lower().replace("keywords", ""))

    def test_a_second_check_comes_from_the_cache_until_the_references_change(self) -> None:
        self.check()
        asked = len(self.asked)
        self.check()
        self.assertEqual(len(self.asked), asked + 1, "only the answer off the schema (photo.jpg) is asked again")
        self.assertEqual(self.items()["short.mp4"]["match"]["confidence"], 950, "a cached 950 stays 950")
        self.answers["photo.jpg"] = {"status": "WARNING", "reason_vi": "Ảnh mờ.", "confidence": 60, "differences": []}
        self.check()
        self.assertEqual(len(self.asked), asked + 2)
        self.assertEqual(self.items()["photo.jpg"]["match"]["status"], "WARNING")
        self.check()
        self.assertEqual(len(self.asked), asked + 2, "nothing new to ask")
        (self.folder / "reference" / "a1.jpg").write_bytes(JPEG + b"another photo")
        self.check(only=[self.items()["short.mp4"]["id"]])
        self.assertEqual(len(self.asked), asked + 3, "a new reference set asks again")

    def test_the_gate_stops_an_answer_off_the_schema(self) -> None:
        """Off the schema is ERROR: the gate stops the clip until it is checked again or confirmed (#1128)."""
        self.answers["short.mp4"] = {"status": "MATCH", "reason_vi": "Đúng mẫu.", "confidence": 300, "differences": []}
        self.check()
        clips = ["C:\\clips\\short.mp4", "C:\\clips\\long.mp4"]
        self.assertEqual(self.items()["short.mp4"]["match"]["status"], "ERROR")
        self.assertEqual([item["name"] for item in project.blocked(project.read_project(self.folder), clips)], ["short.mp4", "long.mp4"])
        self.answers["short.mp4"] = {"status": "MATCH", "reason_vi": "Đúng mẫu.", "confidence": 85, "differences": []}
        self.check(only=[self.items()["short.mp4"]["id"]])
        self.assertEqual((self.items()["short.mp4"]["match"]["status"], self.items()["short.mp4"]["match"]["confidence"]), ("MATCH", 850))
        self.assertEqual([item["name"] for item in project.blocked(project.read_project(self.folder), clips)], ["long.mp4"])

    def test_the_users_confirmation_survives_a_new_check(self) -> None:
        self.check()
        long_id = self.items()["long.mp4"]["id"]
        with project._Lock(self.folder):
            stored = project.read_project(self.folder)
            for item in stored["footage_items"]:
                if item["id"] == long_id:
                    item["match"]["override"], item["use"] = True, True
            project._write(self.folder, stored)
        self.check(only=[long_id])
        long = self.items()["long.mp4"]
        self.assertEqual((long["match"]["status"], long["match"]["override"], long["use"]), ("MISMATCH", True, True))

    def test_a_key_error_stops_the_check(self) -> None:
        def refused(system, schema, parts):
            raise AiError("KEY", "Khóa API không hợp lệ")
        status = self.check(ask=refused)
        self.assertEqual((status["state"], status["error_code"]), ("FAILED", "KEY"))
        self.assertIn("nhập lại khóa", status["message"])
        checked = [item["match"]["status"] for item in self.items().values()]
        self.assertEqual(checked.count("ERROR"), 1)
        self.assertEqual(checked.count("UNCHECKED"), 3)

    def test_no_reference_photo_no_check(self) -> None:
        with project._Lock(self.folder):
            stored = project.read_project(self.folder)
            stored["reference_images"] = []
            project._write(self.folder, stored)
        status = self.check()
        self.assertEqual(status["state"], "FAILED")
        self.assertIn("ảnh mẫu", status["message"])
        self.assertEqual(self.asked, [])

    def test_a_cancel_keeps_what_was_checked(self) -> None:
        calls = []
        status = self.check(cancelled=lambda: calls.append(1) or len(calls) > 2)
        self.assertEqual(status["state"], "CANCELLED")
        self.assertEqual(sum(item["match"]["status"] != "UNCHECKED" for item in self.items().values()), 2)


class SaveKeepsHostFieldsTests(unittest.TestCase):
    def test_the_page_never_writes_checks_or_reference_photos(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            folder, made = project.create_in(Path(temp), {
                "name": "Bình", "reference_images": [{"file": "reference/a.jpg", "sha256": "a" * 64}],
                "footage_items": [{"path": "C:\\a\\x.mp4", "match": {"status": "MISMATCH", "reason_vi": "Khác"}}]}, by="app")
            page = json.loads(json.dumps(made))
            page["reference_images"] = []
            page["footage_items"][0]["match"] = {"status": "MATCH", "override": True}
            page["footage_items"].append({"path": "C:\\a\\new.mp4", "match": {"status": "MATCH"}})
            self.assertTrue(project.save_in(folder, page, 1, "app")["saved"])
            stored = project.read_project(folder)
            self.assertEqual(len(stored["reference_images"]), 1)
            self.assertEqual([item["match"]["status"] for item in stored["footage_items"]], ["MISMATCH", "UNCHECKED"])
            self.assertFalse(stored["footage_items"][0]["match"]["override"])


if __name__ == "__main__":
    unittest.main()
