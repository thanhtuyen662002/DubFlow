"""Làm sạch hình for product videos (#1110): covers and clean crops per segment, the option off unchanged."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from engine.dubflow.media.adapter import BlurRegion, CoverStyle, blur_filtergraph, cover_filtergraph
from engine.dubflow.product import clean, job, render

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")
CAPTION = [0.0625, 0.8333, 0.875, 0.1111]  # x, y, w, h: a caption band near the bottom of the clip


class FakeSpeaker:
    sample_rate = 48000

    def speak(self, text):
        return [0.1] * (480 * len(text))

    def close(self):
        pass


def scan_with(boxes_at: dict[float, list[list[float]]], length_s: float = 20.0) -> dict:
    """A clean scan of a 640×360 clip: text ``boxes_at`` given times, nothing elsewhere, no bars."""
    times = [round(index / 2, 3) for index in range(int(length_s * 2))]
    return {"source": [640, 360], "frame": [960, 540], "samples": [[t, boxes_at.get(t, [])] for t in times],
            "pictures": [[t, [0.0, 0.0, 1.0, 1.0]] for t in times]}


class GeometryTests(unittest.TestCase):
    def test_options_are_checked(self):
        self.assertIsNone(clean.options_from(None, 2))
        self.assertIsNone(clean.options_from({"mode": "off", "photos": [0]}, 2))
        found = clean.options_from({"mode": "cover", "cover_style": {"mode": "color", "color": "#112233"}, "photos": [1]}, 2)
        self.assertEqual((found.mode, found.style.mode, found.style.color, found.photos), ("cover", "color", "#112233", frozenset({1})))
        self.assertEqual(clean.options_from({"mode": "crop"}, 1).style, clean.DEFAULT_STYLE, "edge stretch unless the profile says otherwise")
        for bad in ({"mode": "blur"}, {"mode": "cover", "photos": [2]}, {"mode": "cover", "photos": [True]}, {"mode": "cover", "extra": 1},
                    {"mode": "cover", "cover_style": {"mode": "fire"}}, "cover", {"mode": "cover", "photos": "0"}):
            with self.subTest(bad=bad), self.assertRaises(clean.CleanError):
                clean.options_from(bad, 2)

    def test_a_segment_past_the_clip_end_reads_its_start_again(self):
        self.assertEqual(clean.spans(1.0, 3.0, 4.0), [(1.0, 3.0)])
        self.assertEqual(clean.spans(3.0, 5.2, 4.0), [(3.0, 4.0), (0.0, 1.2)])
        self.assertEqual(clean.spans(0.0, 9.0, None), [(0.0, 9.0)])

    def test_only_text_seen_in_the_segment_is_covered(self):
        scan = scan_with({0.5: [[0.1, 0.1, 0.2, 0.05]], 3.5: [CAPTION]})
        self.assertEqual(clean.boxes_in(scan, [(0.0, 1.0)]), [[0.1, 0.1, 0.2, 0.05]])
        self.assertEqual(clean.boxes_in(scan, [(2.5, 3.5)]), [CAPTION])
        self.assertEqual(len(clean.boxes_in(scan, None)), 2, "a photo: every sample")
        found = clean.regions([[0.1, 0.8, 0.3, 0.05], [0.38, 0.81, 0.3, 0.05], [0.1, 0.1, 0.1, 0.05]])
        self.assertEqual(len(found), 2, "touching boxes are one cover")
        self.assertTrue(all(isinstance(region, BlurRegion) and region.x + region.w <= 1 and region.w >= 0.01 for region in found))

    def test_a_clean_crop_avoids_the_text_in_the_media_areas_shape(self):
        scan = scan_with({1.0: [CAPTION]})
        w, h, x, y = clean.clean_crop(scan, [(0.5, 1.5)], 1080 / 1920)
        self.assertAlmostEqual(w / h, 1080 / 1920, delta=0.02)
        self.assertLessEqual(y + h, 0.8333 * 360, "above the caption")
        self.assertGreaterEqual(h, 360 / clean.ZMAX - 2)
        w, h, x, y = clean.clean_crop(scan, [(2.0, 3.0)], 0.9)
        self.assertEqual((h, y), (360, 0), "no text there: the usual full-height window")
        self.assertAlmostEqual(w / h, 0.9, delta=0.02)
        wall = scan_with({1.0: [[0.0, 0.0, 1.0, 0.45], [0.0, 0.55, 1.0, 0.45]]})
        self.assertIsNone(clean.clean_crop(wall, [(0.5, 1.5)], 0.9), "text everywhere: no clean window")

    def test_cover_labels_are_prefixed_and_unprefixed_graphs_are_unchanged(self):
        regions = [BlurRegion(0.1, 0.8, 0.8, 0.1), BlurRegion(0.1, 0.1, 0.2, 0.1, 1000, 2000)]
        for style in (None, CoverStyle("stretch"), CoverStyle("mosaic", feather=2), CoverStyle("stretch", "both")):
            with self.subTest(style=style):
                plain = cover_filtergraph(regions, style)
                self.assertEqual(cover_filtergraph(regions, style, prefix=""), plain)
                prefixed = cover_filtergraph(regions, style, prefix="s3")
                self.assertEqual(prefixed.replace("[s3", "["), plain)
                self.assertTrue(all(label.startswith("s3") for label in re.findall(r"\[([^\]]+)\]", prefixed)))
        many = [BlurRegion(0.1, 0.8, 0.8, 0.1, 100 * i, 100 * i + 50) for i in range(13)]
        self.assertNotIn("[blur_", blur_filtergraph(many, prefix="s0"))


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        root = Path(self.temp.name)
        self.clip, self.photo = root / "clip.mp4", root / "photo.jpg"
        self.clip.write_bytes(b"clip")
        self.photo.write_bytes(b"photo")
        self.cache = root / "cache"
        self.cache.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def cleaner(self, mode: str, photos=()) -> clean.Cleaner:
        made = clean.Cleaner(clean.Options(mode, CoverStyle("color"), frozenset(photos)), [self.clip, self.photo], ffmpeg=Path("ffmpeg"),
                             scanner=lambda: None, identity={"recipe": "test"}, cache=self.cache)
        made.scans = {str(self.clip).lower(): scan_with({1.0: [CAPTION], 3.0: [CAPTION]}, 4.0),
                      str(self.photo).lower(): scan_with({0.0: [[0.1, 0.1, 0.3, 0.1]]}, 0.5)}
        return made

    def segments(self):
        clip, photo = render.Visual(self.clip, 4000), render.Visual(self.photo)
        return [render.Segment(clip, 0, 2000, focus=(0.3, 0.5)), render.Segment(photo, 0, 2000), render.Segment(clip, 2000, 2000)]

    def test_cover_hides_each_segments_text_and_leaves_photos_alone(self):
        out, report = self.cleaner("cover").apply(self.segments(), 1080 / 1200)
        self.assertEqual((report["covered"], report["cropped"]), (2, 0))
        self.assertIn("drawbox", out[0].cover)
        self.assertIsNone(out[1].cover, "a photo the user did not choose")
        self.assertEqual(out[0].focus, (0.3, 0.5), "a cover keeps the planner's focus")
        out, _ = self.cleaner("cover", photos=[1]).apply(self.segments(), 1080 / 1200)
        self.assertIn("drawbox", out[1].cover)

    def test_crop_shows_a_clean_window_and_covers_photos_only_when_chosen(self):
        out, report = self.cleaner("crop", photos=[1]).apply(self.segments(), 1080 / 1920)
        self.assertEqual((report["cropped"], report["covered"]), (2, 1))
        self.assertIsNotNone(out[0].crop)
        self.assertIsNone(out[0].focus, "the clean window replaces the focus crop")
        self.assertIsNone(out[0].cover)
        self.assertIn("drawbox", out[1].cover)

    def test_crop_falls_back_to_a_cover_when_no_window_is_clean(self):
        made = self.cleaner("crop")
        made.scans[str(self.clip).lower()] = scan_with({1.0: [[0.0, 0.0, 1.0, 0.45], [0.0, 0.55, 1.0, 0.45]]})
        out, report = made.apply(self.segments()[:1], 1080 / 1920)
        self.assertEqual((report["fallback"], report["covered"]), (1, 1))
        self.assertIn("che chữ thay vào đó", report["warnings"][0])

    def test_without_the_detector_nothing_changes(self):
        made = clean.Cleaner(clean.Options("cover"), [self.clip], ffmpeg=Path("ffmpeg"), scanner=None, identity=None, cache=self.cache)
        segments = self.segments()
        out, report = made.apply(segments, 0.9)
        self.assertEqual(out, segments)
        self.assertIn("chưa có bộ dò chữ", report["warnings"][0])


class OffTests(unittest.TestCase):
    def test_the_option_off_sends_the_same_command(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a.jpg").write_bytes(b"\xff\xd8\xff")
            (root / "b.mp4").write_bytes(b"clip")
            commands = {}
            for name, extra in (("absent", {}), ("off", {"clean_footage": {"mode": "off", "photos": [0]}})):
                spec_path = root / f"{name}.json"
                spec_path.write_text(json.dumps({"schema_version": 1, "name": "Nồi", "price": "", "voice_id": "vi-test", "variants": ["Xin chào."],
                                                 "visuals": [str(root / "a.jpg"), str(root / "b.mp4")], **extra}), encoding="utf-8")
                spec = job.load_spec(spec_path)
                self.assertIsNone(spec.clean)
                seen = []

                def runner(argv, cwd, cancelled):
                    seen.append(argv)
                    Path(argv[-1]).write_bytes(b"mp4")

                def refuse():
                    raise AssertionError("no scan with the option off")
                result = job.run(spec, root / "DubFlow Output" / name, speaker=lambda status: FakeSpeaker(), probe=lambda path: 3000,
                                 ffmpeg=Path("ffmpeg"), ffmpeg_runner=runner, scanner=refuse, ocr_identity={"recipe": "x"})
                self.assertEqual(result["state"], "COMPLETED", result)
                self.assertNotIn("clean", result["videos"][0])
                commands[name] = [part.replace(name, "RUN") for part in seen[0]]
            self.assertEqual(commands["absent"], commands["off"])
            self.assertFalse((root / "DubFlow Output" / "off" / ".dubflow-work" / "clean").exists())

    def test_a_bad_option_refuses_the_spec(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a.jpg").write_bytes(b"\xff\xd8\xff")
            spec_path = root / "spec.json"
            spec_path.write_text(json.dumps({"schema_version": 1, "name": "Nồi", "voice_id": "vi-test", "variants": ["Xin chào."],
                                             "visuals": [str(root / "a.jpg")], "clean_footage": {"mode": "cover", "photos": [3]}}), encoding="utf-8")
            with self.assertRaises(job.ProductError):
                job.load_spec(spec_path)


class WhiteBandDetector:
    """Finds rows that are nearly white across the frame: the test clip's "caption"."""

    def __init__(self):
        self.calls = 0

    def detect(self, rgb, _threshold, _ratio):
        self.calls += 1
        white = (rgb.min(axis=2) > 230).mean(axis=1) > 0.5
        rows = [index for index, flag in enumerate(white) if flag]
        if not rows:
            return []
        height, width = rgb.shape[:2]
        return [SimpleNamespace(x=0.05, y=rows[0] / height, w=0.9, h=(rows[-1] + 1 - rows[0]) / height)]


@unittest.skipUnless(FFMPEG, "FFmpeg is not available")
class FfmpegCleanTests(unittest.TestCase):
    def pixel(self, video: Path, x: int, y: int) -> tuple[int, int, int]:
        raw = subprocess.run([FFMPEG, "-v", "error", "-ss", "0.5", "-i", str(video), "-frames:v", "1", "-vf", f"crop=2:2:{x}:{y}",
                              "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
        return tuple(raw[:3])

    def render(self, root: Path, name: str, template: str, clean_footage: dict | None, detector: WhiteBandDetector) -> Path:
        spec_path = root / f"{name}.json"
        spec_path.write_text(json.dumps({"schema_version": 1, "name": "", "price": "", "voice_id": "vi-test", "variants": ["Xin chào."],
                                         "visuals": [str(root / "clip.mp4")], "template": template,
                                         **({"clean_footage": clean_footage} if clean_footage else {})}), encoding="utf-8")
        # runs of one SKU project share its scan cache (.clean)
        project = root / "DubFlow Output" / "Ban hang - Noi [NOI]"
        project.mkdir(parents=True, exist_ok=True)
        (project / "product.json").write_text("{}", encoding="utf-8")
        output = project / name
        result = job.run(job.load_spec(spec_path), output, speaker=lambda status: FakeSpeaker(), probe=lambda path: 3000,
                         ffmpeg=Path(FFMPEG), encoder="mpeg4", scanner=lambda: detector, ocr_identity={"recipe": "test"})
        self.assertEqual(result["state"], "COMPLETED", result)
        return output / "video-1.mp4"

    def test_cover_and_crop_hide_a_caption_band(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            # a red clip with a white "caption" band across rows 300–339 of 360
            subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=640x360:d=3:r=25", "-vf",
                            "drawbox=x=0:y=300:w=640:h=40:color=white:t=fill", "-pix_fmt", "yuv420p", str(root / "clip.mp4")], check=True)
            detector = WhiteBandDetector()
            # Bản tin: source row 320 lands on output row ~1066 of the 1200-row media area
            plain = self.pixel(self.render(root, "plain", "ban-tin", None, detector), 20, 1066)
            self.assertTrue(min(plain) > 200, f"the band shows without cleaning: {plain}")
            covered = self.pixel(self.render(root, "cover", "ban-tin", {"mode": "cover", "cover_style": {"mode": "color", "color": "#000000"}},
                                             detector), 20, 1066)
            self.assertTrue(max(covered) < 60, f"covered in black: {covered}")
            scanned = detector.calls
            self.assertGreater(scanned, 0)
            # Toàn màn hình: source row 320 lands on output row ~1706; the clean crop keeps above the band
            cropped = self.pixel(self.render(root, "crop", "toan-man-hinh", {"mode": "crop"}, detector), 20, 1706)
            self.assertTrue(cropped[0] > 150 and cropped[1] < 90, f"red picture, no band: {cropped}")
            self.assertEqual(detector.calls, scanned, "the clip's scan came from the cache (same content)")


if __name__ == "__main__":
    unittest.main()
