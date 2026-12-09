"""Reading text in crop windows and checking a rendered film (ADR-0062), with fake models: no ONNX Runtime needed."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

from engine.dubflow.docu import clean_tools, filmqa, sheets, textcheck, visual
from engine.dubflow.docu.project import DocuError, context_path, write_json
from engine.dubflow.ocr import recognize

from test_docu import make_run
from test_mcp_cuts import _planned


@dataclass
class Box:
    x: float
    y: float
    w: float
    h: float


class FakeDetector:
    """Finds text wherever the frame's red channel is 255."""

    def detect(self, rgb, band_top, band_height):
        ys, xs = np.nonzero(rgb[:, :, 0] == 255)
        if not len(xs):
            return []
        height, width = rgb.shape[:2]
        return [Box(xs.min() / width, band_top + band_height * ys.min() / height, (xs.max() + 1 - xs.min()) / width,
                    band_height * (ys.max() + 1 - ys.min()) / height)]


class FakeRecognizer:
    def __init__(self, text="资料", score=0.98):
        self.text, self.score = text, score

    def read(self, rgb, boxes):
        return [(self.text, self.score) for _ in boxes]


class RecognizerTests(unittest.TestCase):
    def test_ctc_decode_merges_repeats_and_drops_blanks(self):
        characters = ["blank", "资", "料", "A", " "]
        steps = [1, 1, 0, 2, 2, 0, 0, 3]
        probs = np.full((1, len(steps), len(characters)), 0.01, np.float32)
        for t, index in enumerate(steps):
            probs[0, t, index] = 0.9
        (text, score), = recognize.decode(probs, characters)
        self.assertEqual(text, "资料A")
        self.assertAlmostEqual(score, 0.9, places=5)

    def test_meaningful_text(self):
        self.assertTrue(recognize.meaningful("资料"))
        self.assertTrue(recognize.meaningful("制片：130-2310-0003"))
        self.assertTrue(recognize.meaningful("CCTV"))
        self.assertTrue(recognize.meaningful("003"))
        # Patterns the recogniser reads as text: a window grid, brickwork, a grille.
        for noise in ("口", "二", "品", "HH", "PPP", "Dn", "I", "--"):
            self.assertFalse(recognize.meaningful(noise), noise)

    def test_recognizer_batches_crops_and_reads_the_model_charset(self):
        class Session:
            def __init__(self):
                self.shapes = []

            def get_inputs(self):
                return [SimpleNamespace(name="x")]

            def get_modelmeta(self):
                return SimpleNamespace(custom_metadata_map={"character": "资\n料"})

            def run(self, _outputs, feeds):
                batch = feeds["x"]
                self.shapes.append(batch.shape)
                probs = np.zeros((batch.shape[0], 4, 4), np.float32)
                probs[:, :, 0] = 0.1
                probs[:, 0, 1] = probs[:, 2, 2] = 0.95
                return [probs]

        session = Session()
        reader = recognize.Recognizer(Path("unused.onnx"), session=session)
        self.assertEqual(reader.characters, ["blank", "资", "料", " "])
        rgb = np.zeros((360, 640, 3), np.uint8)
        found = reader.read(rgb, [[0.1, 0.1, 0.3, 0.05], [0.5, 0.8, 0.2, 0.06]])
        self.assertEqual([text for text, _ in found], ["资料", "资料"])
        self.assertEqual(session.shapes[0][1:3], (3, recognize.HEIGHT))


class CropReadTests(unittest.TestCase):
    def test_readers_keep_real_text_only(self):
        rgb = np.zeros((90, 160, 3), np.uint8)
        rgb[70:80, 40:120, 0] = 255
        readers = textcheck.Readers(FakeDetector, FakeRecognizer)
        (text, score, box), = readers.read(rgb)
        self.assertEqual((text, score), ("资料", 0.98))
        self.assertEqual(box[1], 70)
        self.assertEqual(textcheck.Readers(FakeDetector, lambda: FakeRecognizer("|", 0.99)).read(rgb), [], "a pattern is not text")
        self.assertEqual(textcheck.Readers(FakeDetector, lambda: FakeRecognizer("资料", 0.2)).read(rgb), [], "an unsure read is not text")

    def test_spans_and_stretches(self):
        rows = [[t / 4, [["资料", 0.9, [0, 0, 1, 1]]] if 2.0 <= t / 4 <= 2.5 else []] for t in range(24)]
        self.assertEqual(textcheck.text_spans(rows), [[1.5, 3.0]])
        self.assertEqual(textcheck.clean_stretches(rows), [[0.0, 2.0], [2.75, 6.0]])
        self.assertEqual(textcheck.window_filter(3840, 2160, [0.0, 0.0, 0.8], 4.0), "crop=3072:1728:0:0,scale=1920:-2,fps=4")

    def test_fix_blocks_what_was_read_and_replaces_those_slices(self):
        dirty = {"dirty": [{"scene_id": "sc_001", "index": 0, "source_id": "src_01", "hand_picked": False, "text_spans": [[10.0, 12.0]]},
                           {"scene_id": "sc_002", "index": 0, "source_id": "src_02", "hand_picked": True, "text_spans": [[1.0, 2.0]]}],
                 "checked": 2, "frames_read": 8}
        results = iter([dirty, {"dirty": [dirty["dirty"][1]], "checked": 2, "frames_read": 4}])
        plans = []
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            with mock.patch.object(textcheck, "verify_plan", lambda *args, **kwargs: next(results)):
                result = textcheck.verify_and_fix(run, ffmpeg=Path("ffmpeg"), readers=None, probe=None,
                                                  repair=lambda r, slices: plans.append(slices) or {"state": "COMPLETED"}, rounds=3)
            self.assertEqual(result["rounds"], [2, 1])
            self.assertEqual(plans, [[{"scene_id": "sc_001", "index": 0}]], "only the automatic slice that read text")
            self.assertEqual(visual.load_blocks(run), {"src_01": [[10.0, 12.0]]}, "hand-picked slices are only reported")


class FilmCheckTests(unittest.TestCase):
    def test_flash_frames_from_scene_cuts(self):
        text = ("frame:10 pts:10 pts_time:0.333\nlavfi.scd.score=40.1 lavfi.scd.time=5.000\n"
                "frame:11 pts:11 pts_time:5.2\nlavfi.scd.score=30.0 lavfi.scd.time=5.200\n"
                "lavfi.scd.score=12.0 lavfi.scd.time=9.000\n")
        cuts = filmqa.parse_scdet(text)
        self.assertEqual(cuts, [5.0, 5.2, 9.0])
        self.assertEqual(filmqa.flashes(cuts), [[5.0, 5.2]])
        self.assertEqual(filmqa.flashes(cuts, skip=[[4.9, 5.1]]), [], "a map's own cuts are skipped")
        self.assertEqual(filmqa.merge([1.0, 1.1, 3.0], 0.2, 0.1), [[1.0, 1.2], [3.0, 3.1]])

    def test_timelapse_steps_are_not_flash_frames(self):
        # The ep02 test render (2026-12-02): a tunnel hyperlapse jumps every 0.2 s, so scdet finds 4 short shots back to
        # back; a lone short shot elsewhere is still a flash, and so is a pair.
        cuts = [29.433, 29.5, 29.633, 29.833, 30.033, 41.0, 188.433, 188.8, 200.0, 200.2, 200.4, 210.0]
        self.assertEqual(filmqa.flashes(cuts), [[188.433, 188.8], [200.0, 200.2], [200.2, 200.4]])
        self.assertEqual(filmqa.steps(cuts), [[29.433, 30.033, 4]])
        self.assertEqual(filmqa.steps(cuts, skip=[[29.0, 29.6]]), [], "a run cut short by a skipped span is a pair")
        self.assertEqual(filmqa.flashes(cuts, skip=[[29.0, 29.6]])[:2], [[29.633, 29.833], [29.833, 30.033]])

    def test_black_bars(self):
        frame = np.full((540, 960), 100, np.uint8)
        frame[:12] = 0
        self.assertEqual(filmqa.bar_edges(frame), {"top": 24})
        frame[:, -4:] = 0
        self.assertEqual(filmqa.bar_edges(frame), {"top": 24, "right": 8})
        self.assertEqual(filmqa.bar_edges(np.full((540, 960), 100, np.uint8)), {})

    def test_reads_are_classed_by_their_neighbours(self):
        here = np.random.default_rng(1).integers(0, 255, (360, 640, 3), dtype=np.uint8)
        moved = np.roll(here, 40, axis=1)
        burned = ["来源：央视", 0.9, [100, 300, 300, 330]]
        # Same words, same place, the picture moving around them: burned on.
        self.assertEqual(filmqa.classify(burned, here, [(moved, [["来源:央视", 0.9, [101, 300, 301, 330]]])]), "overlay")
        # The words move with the picture: a sign in the scene.
        self.assertEqual(filmqa.classify(burned, here, [(moved, [["来源：央视", 0.9, [140, 300, 340, 330]]])]), "physical")
        self.assertEqual(filmqa.classify(burned, here, []), "unsure")
        own = ["150 FOOTBALL FIELDS", 0.9, [10, 10, 300, 40]]
        self.assertEqual(filmqa.classify(own, here, [], [filmqa._plain("150 football fields")]), "intended")

    def test_contact_sheet_captions_are_plain(self):
        text = sheets._ass([(6, 364, "1.0s {overlay}: 来源\\N")], 1920, 780)
        self.assertIn("(overlay)", text)
        self.assertIn("PlayResX: 1920", text)


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.run = make_run(Path(self.temp.name))
        _planned(self.run)
        (self.run / "documentary.mp4").write_bytes(b"film")

    def tearDown(self):
        self.temp.cleanup()

    def test_named_renders_are_kept(self):
        saved = clean_tools.save_render(self.run, "final full", {"duration": 16.0})
        self.assertTrue(Path(saved["video"]).is_file())
        (self.run / "documentary.mp4").unlink()
        (self.run / "documentary.mp4").write_bytes(b"next render")
        self.assertEqual(Path(saved["video"]).read_bytes(), b"film", "the next render leaves it alone")
        self.assertEqual([item["name"] for item in clean_tools.list_renders(self.run)], ["final full"])
        for bad in ("../x", "", ".hidden", "a/b"):
            with self.assertRaises(DocuError):
                clean_tools.checked_name(bad)

    def test_upload_package_is_built_without_a_creator(self):
        # Owner, 2026-12-03 (#1070): a missing creator is a warning, never a refusal, and the description never names a
        # placeholder creator.
        args = {"titles": ["How a Dam Defies Physics"], "tags": ["dam", "engineering"]}
        result = clean_tools.upload_package(self.run, args)
        description = (Path(result["folder"]) / "02_description.txt").read_text(encoding="utf-8")
        self.assertEqual(result["credit_missing"], ["src_02"])
        self.assertTrue(any("src_02" in problem for problem in result["problems"]))
        self.assertIn("• Kênh A (Bilibili)", description)
        footage = description.split("FOOTAGE\n", 1)[1].split("\n\n", 1)[0].splitlines()
        self.assertEqual(len(footage), 2)
        self.assertTrue(footage[1].startswith("• ") and "Kênh" not in footage[1], footage[1])
        for word in ("unknown", "not recorded", "n/a"):
            self.assertNotIn(word, description.casefold())
        self.assertTrue((Path(result["folder"]) / "00_video.mp4").is_file())
        from engine.dubflow.docu import intake
        intake.set_source_credit(self.run, "src_02", "Kênh B", url="https://www.youtube.com/watch?v=abc")
        result = clean_tools.upload_package(self.run, args)
        description = (Path(result["folder"]) / "02_description.txt").read_text(encoding="utf-8")
        self.assertIn("• Kênh B (Youtube): https://www.youtube.com/watch?v=abc", description)
        self.assertNotIn("credit_missing", result)
        self.assertEqual(result["sources_used"], ["src_01", "src_02"])
        with self.assertRaises(DocuError):
            clean_tools.upload_package(self.run, {**args, "titles": ["Narrated by an AI voice"]})

    def test_a_source_the_film_shows_but_the_project_lost_is_still_credited(self):
        # Lead review of #1071: a render can outlive a change of the project's sources; the film still shows that
        # footage, so the package names it (by the title the project kept) and says so, never dropping it silently.
        plan = json.loads((self.run / "visual_plan.json").read_text(encoding="utf-8"))
        plan["scenes"][2]["slices"].append({"source_id": "src_07", "start": 0.0, "end": 1.0, "at": 14.0, "tier": 0})
        plan["scenes"][2]["slices"].append({"source_id": "src_08", "start": 0.0, "end": 1.0, "at": 15.0, "tier": 0})
        write_json(self.run / "visual_plan.json", plan)
        write_json(context_path(self.run, "src_07"), {"schema_version": 1, "source_id": "src_07", "title": "Cầu cảng Đại Liên", "segments": []})
        result = clean_tools.upload_package(self.run, {"titles": ["How a Dam Defies Physics"]})
        description = (Path(result["folder"]) / "02_description.txt").read_text(encoding="utf-8")
        self.assertEqual(result["sources_used"], ["src_01", "src_02", "src_07", "src_08"])
        self.assertEqual(result["sources_not_in_project"], ["src_07", "src_08"])
        self.assertEqual(result["credit_missing"], ["src_02"])
        self.assertTrue(any("src_07, src_08" in problem and "add_sources" in problem for problem in result["problems"]))
        footage = description.split("FOOTAGE\n", 1)[1].split("\n\n", 1)[0].splitlines()
        self.assertEqual(footage[-1], "• Cầu cảng Đại Liên")
        self.assertEqual(len(footage), 3, "src_08 left nothing to name it by: it is in credits.json and the warning")
        for word in ("unknown", "not recorded", "n/a", "src_0"):
            self.assertNotIn(word, description.casefold())
        credits = json.loads((Path(result["folder"]) / "credits.json").read_text(encoding="utf-8"))["sources"]
        self.assertEqual([(item["source_id"], item.get("in_project", True), item["title"]) for item in credits][2:],
                         [("src_07", False, "Cầu cảng Đại Liên"), ("src_08", False, None)])

    def _package_reading(self, source_id: object) -> tuple[list[Path], DocuError | None]:
        """Build the package from a plan whose last footage slice shows ``source_id``; every file _json read, and the
        refusal if any."""
        plan = json.loads((self.run / "visual_plan.json").read_text(encoding="utf-8"))
        plan["scenes"][2]["slices"].append({"source_id": source_id, "start": 0.0, "end": 1.0, "at": 14.0, "tier": 0})
        write_json(self.run / "visual_plan.json", plan)
        read: list[Path] = []
        real_json = clean_tools._json

        def spy(path):
            read.append(Path(path))
            return real_json(path)

        with mock.patch.object(clean_tools, "_json", side_effect=spy):
            try:
                clean_tools.upload_package(self.run, {"titles": ["How a Dam Defies Physics"]})
            except DocuError as error:
                return read, error
        return read, None

    def test_a_plan_source_id_that_is_not_a_project_id_is_refused_before_any_path(self):
        # Lead security review of #1071: the plan is read from JSON, so a slice's source_id may be anything. One that is
        # not a project id (src_NN) never becomes a path: the package is refused before any read or write.
        outside = Path(self.temp.name) / "outside"
        write_json(outside / "source_context.json", {"title": "OUTSIDE SECRET"})
        package = self.run.parent / "youtube_upload"
        original = (self.run / "visual_plan.json").read_text(encoding="utf-8")
        for bad in ("../../outside", "..\\..\\outside", "src_07/../../../../outside", str(outside), outside.as_posix(),
                    "src_7", "src_007", "src_07\n", "SRC_07", 7, True, ["src_01"], {"id": "src_01"}):
            with self.subTest(source_id=bad):
                (self.run / "visual_plan.json").write_text(original, encoding="utf-8")
                read, refused = self._package_reading(bad)
                self.assertIsNotNone(refused, "a malformed source id is refused")
                self.assertIn("src_01", refused.message)
                self.assertEqual([path for path in read if outside.name in path.parts], [], "nothing outside is read")
                self.assertFalse(package.exists(), "no package is written from a malformed plan")

    def test_a_linked_source_folder_that_leads_outside_the_project_is_never_read(self):
        # A valid id whose folder is a symlink or junction to another place: the kept context is not read from there.
        outside = Path(self.temp.name) / "outside"
        write_json(outside / "source_context.json", {"title": "OUTSIDE SECRET"})
        link = context_path(self.run, "src_09").parent
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(outside, link, target_is_directory=True)
        except OSError:  # Windows without the symlink right: a junction needs none
            import _winapi
            _winapi.CreateJunction(str(outside), str(link))
        try:
            self.assertEqual(context_path(self.run, "src_09").resolve(), (outside / "source_context.json").resolve())
            read, refused = self._package_reading("src_09")
            self.assertIsNotNone(refused, "a link out of the project is refused")
            self.assertIn("src_09", refused.message)
            self.assertEqual([path for path in read if outside.name in path.resolve().parts], [], "nothing outside is read")
            self.assertFalse((self.run.parent / "youtube_upload").exists())
        finally:
            os.rmdir(link) if os.name == "nt" else os.unlink(link)
        self.assertTrue((outside / "source_context.json").is_file(), "removing the link left the outside alone")

    def test_footage_line_without_a_creator(self):
        source = SimpleNamespace(title="在海上建一座机场有多难？", origin_url="https://www.bilibili.com/video/BV1rZAmzfEh2", credit=None)
        self.assertEqual(clean_tools.footage_line(source), "• 在海上建一座机场有多难？ (Bilibili): https://www.bilibili.com/video/BV1rZAmzfEh2")
        source = SimpleNamespace(title="Tunnel", origin_url=None, credit={"creator": "", "platform": "", "url": "https://youtu.be/x"})
        self.assertEqual(clean_tools.footage_line(source), "• Tunnel (YouTube): https://youtu.be/x")
        self.assertEqual(clean_tools.footage_line(SimpleNamespace(title="Local clip", origin_url=None, credit=None)), "• Local clip")

    def test_frame_box_maps_a_crop_onto_the_frame(self):
        self.assertEqual(clean_tools.frame_box([1440, 1080], [0.0, 0.0, 1.0]), [0.0, 0.125, 1.0, 0.875])


class CreditTests(unittest.TestCase):
    def test_creator_of_reads_bilibili_and_youtube(self):
        from engine.dubflow.mcp import sources

        class Client:
            def json(self, platform, url, params=None):
                if platform == "bilibili":
                    return {"code": 0, "data": {"owner": {"mid": 1, "name": "三维动画制作局"}}}
                return {"author_name": "Real Engineering"}

            def request(self, *args, **kwargs):
                raise AssertionError("the API answered")

        self.assertEqual(sources.creator_of("https://www.bilibili.com/video/BV1HQwtzuE94/", client=Client()),
                         {"creator": "三维动画制作局", "platform": "Bilibili"})
        self.assertEqual(sources.creator_of("https://youtu.be/abc", client=Client()), {"creator": "Real Engineering", "platform": "YouTube"})

        class Page(Client):
            def json(self, platform, url, params=None):
                raise OSError("blocked")

            def request(self, platform, url, accept=None):
                return '<script>{"owner":{"mid":42,"name":"明珠\\u6444\\u5f71"}}</script>'.encode("utf-8")

        self.assertEqual(sources.creator_of("https://www.bilibili.com/video/BV1HQwtzuE94", client=Page())["creator"], "明珠摄影")
        self.assertEqual(sources.creator_of("https://example.com/v.mp4", client=Client()), {})

        class Down(Client):
            def json(self, *args, **kwargs):
                raise OSError("offline")

        self.assertEqual(sources.creator_of("https://youtu.be/abc", client=Down()), {}, "a failed lookup never stops a download")

    def test_projects_take_the_download_record_and_grow(self):
        from engine.dubflow.docu import intake

        with TemporaryDirectory() as temp:
            base = Path(temp)
            run = make_run(base)
            folder = base / "Sources" / "BV1"
            folder.mkdir(parents=True)
            video = folder / "source-media.mp4"
            video.write_bytes(b"v")
            write_json(folder / "info.json", {"url": "https://cdn/x.mp4", "page_url": "https://www.bilibili.com/video/BV1HQwtzuE94",
                                              "creator": "三维动画制作局", "platform": "Bilibili"})
            srt = base / "c.srt"
            srt.write_text("1\n00:00:01,000 --> 00:00:02,000\n大坝\n\n", encoding="utf-8")
            result = intake.add_sources(run, [{"video": str(video), "subtitles": str(srt)}], app_root=base, model_root=base,
                                        ffmpeg=Path("ffmpeg"), ffprobe=Path("ffprobe"), probe=lambda path: 60_000)
            self.assertEqual([item["id"] for item in result["added"]], ["src_03"])
            self.assertNotIn("credit_missing", result)
            from engine.dubflow.docu.project import load_spec, spec_path
            added = load_spec(spec_path(run)).sources[-1]
            self.assertEqual((added.credit["creator"], added.origin_url), ("三维动画制作局", "https://www.bilibili.com/video/BV1HQwtzuE94"))
            again = intake.add_sources(run, [{"video": str(video), "subtitles": str(srt)}], app_root=base, model_root=base,
                                       ffmpeg=Path("ffmpeg"), ffprobe=Path("ffprobe"), probe=lambda path: 60_000)
            self.assertEqual(again["added"], [], "a video already in the pool is not added twice")
            with self.assertRaises(DocuError):
                intake.set_source_credit(run, "src_01", "Unknown")


if __name__ == "__main__":
    unittest.main()
