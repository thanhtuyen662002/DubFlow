"""An 80-source pool, sources added after planning, licences that forbid commercial use (#1229, ADR-0074).

The season-2 Mega Project films (2026-12-10): the Shenzhen-Zhongshan Link film hit the 40-source cap with 20 vetted
sources waiting; sources added after planning could not be cut in without a new plan (which would change a picture
already checked frame by frame); and eight SkyPixel sources turned out to be CC BY-NC on a monetized channel.
"""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from engine.dubflow.docu import archives, clean, clean_tools, context, filmqa, intake, mcp_tools, roughcut, safezone, script, visual
from engine.dubflow.docu.project import MAX_POOL, DocuError, context_path, load_spec, spec_path, write_json

from test_docu import make_run
from test_mcp_cuts import _planned

SRT = "1\n00:00:01,000 --> 00:00:02,000\n大坝\n\n"
# A clean window of the added source: 8-20 s and 30-44 s, cropped.
WINDOWS = [[8.0, 20.0, 1.1, 0.05, 0.0, 0.9091], [30.0, 44.0, 1.0, 0.0, 0.0, 1.0]]


def _add(run: Path, base: Path, name: str, **extra) -> dict:
    """add_sources with one video (and its .srt), as the MCP tool calls it."""
    video = base / "pool" / f"{name}.mp4"
    video.parent.mkdir(exist_ok=True)
    video.write_bytes(b"video " + name.encode())
    srt = base / "pool" / f"{name}.srt"
    srt.write_text(SRT, encoding="utf-8")
    return intake.add_sources(run, [{"video": str(video), "subtitles": str(srt), "title": f"Nguồn {name}", **extra}],
                              app_root=base, model_root=base, ffmpeg=Path("ffmpeg"), ffprobe=Path("ffprobe"),
                              probe=lambda path: 60_000)


def _scanned(run: Path, source_id: str, windows=WINDOWS, cuts=(6.0, 21.0, 29.0, 45.0), size=(1920, 1080)) -> None:
    """What find_clean_windows leaves for a source: its shots and its clean windows."""
    write_json(context_path(run, source_id).with_name("shots.json"), {"identity": {"test": True}, "cuts": list(cuts)})
    write_json(context_path(run, source_id).with_name(visual.CLEAN_WINDOWS),
               {"schema_version": 1, "key": "test", "zmax": clean.zmax_for(*size), "source": list(size),
                "tiers": clean.tiers(windows), "windows": windows})


def _plan(run: Path) -> dict:
    return json.loads((run / visual.PLAN).read_text(encoding="utf-8"))


class PoolTests(unittest.TestCase):
    def test_add_sources_takes_the_pool_to_80_and_refuses_the_81st(self):
        self.assertEqual(MAX_POOL, 80)
        with TemporaryDirectory() as temp:
            base = Path(temp)
            run = make_run(base)
            srt = base / "c.srt"
            srt.write_text(SRT, encoding="utf-8")
            folder = base / "pool"
            folder.mkdir()

            def videos(first: int, count: int) -> list[dict]:
                made = []
                for number in range(first, first + count):
                    video = folder / f"v{number:03d}.mp4"
                    video.write_bytes(b"v")
                    made.append({"video": str(video), "subtitles": str(srt)})
                return made

            def add(items):
                return intake.add_sources(run, items, app_root=base, model_root=base, ffmpeg=Path("ffmpeg"),
                                          ffprobe=Path("ffprobe"), probe=lambda path: 60_000)

            result = add(videos(0, 78))
            self.assertEqual(result["sources"], 80)
            self.assertEqual(result["added"][-1]["id"], "src_80", "ids stay two digits up to the cap")
            self.assertEqual(len(load_spec(spec_path(run)).sources), 80)
            with self.assertRaises(DocuError) as refused:
                add(videos(78, 1))
            self.assertIn("tối đa 80", refused.exception.message)
            self.assertEqual(len(load_spec(spec_path(run)).sources), 80, "the 81st is not written")
            # A spec of 81 sources is not a project.
            raw = json.loads(spec_path(run).read_text(encoding="utf-8"))
            raw["sources"].append({**raw["sources"][-1], "id": "src_81"})
            write_json(spec_path(run), raw)
            with self.assertRaises(DocuError):
                load_spec(spec_path(run))

    def test_the_tools_say_80(self):
        from engine.dubflow.mcp.server import INSTRUCTIONS, TOOLS

        described = {tool["name"]: tool["description"] for tool in TOOLS}
        self.assertIn("up to 80 sources", described["add_sources"])
        self.assertIn("up to 80", INSTRUCTIONS)
        self.assertNotIn("up to 40", INSTRUCTIONS + described["add_sources"])


class NonCommercialTests(unittest.TestCase):
    def test_noncommercial_licences(self):
        for name in ("Attribution-NonCommercial CC", "CC BY-NC 4.0", "cc by-nc-sa 3.0", "CC BY-NC-ND 4.0", "CC-BY-NC-SA",
                     "BY-NC", "by nc 2.0", "NC-SA 2.0", "CC NC 2.0", "Non-Commercial use only", "noncommercial",
                     "Creative Commons Attribution-NonCommercial-ShareAlike 4.0", "Non Commercial",
                     "Namensnennung - Nicht kommerziell 4.0", {"name": "CC BY-NC 4.0", "url": ""}):
            self.assertTrue(archives.noncommercial(name), name)
        for name in ("Attribution CC", "SkyPixel Use", "CC BY 4.0", "CC BY-SA 4.0", "CC BY-ND 4.0", "CC0", "Public domain",
                     "Standard License", "Commercial use allowed", "NC State Archives", "Lincoln Center", "Since 2020",
                     "", None, 3, {"name": "SkyPixel Use", "url": ""}, {"url": "https://x"}):
            self.assertFalse(archives.noncommercial(name), name)

    def test_add_sources_still_adds_an_nc_source_and_names_it(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            run = make_run(base)
            free = _add(run, base, "free", licence="SkyPixel Use", creator="Pilot A", url="https://www.skypixel.com/videos/a")
            self.assertNotIn("warnings", free)
            self.assertNotIn("nc_sources", free)
            result = _add(run, base, "nc", licence="Attribution-NonCommercial CC", creator="Pilot B",
                          url="https://www.skypixel.com/videos/b")
            self.assertEqual([item["id"] for item in result["added"]], ["src_04"])
            self.assertEqual(result["nc_sources"], [{"source_id": "src_04", "licence": "Attribution-NonCommercial CC"}])
            (warning,) = result["warnings"]
            self.assertIn("src_04", warning)
            self.assertIn("Attribution-NonCommercial CC", warning)
            self.assertEqual(len(load_spec(spec_path(run)).sources), 4)

    def test_new_videos_of_a_clean_project_get_their_windows(self):
        # Film 13 (#1295): add_sources left the new source without windows until find_clean_windows was run by hand.
        with TemporaryDirectory() as temp:
            base = Path(temp)
            run = make_run(base)
            added = _add(run, base, "late")["added"]
            calls = []

            def find(source_id):
                calls.append(source_id)
                return {"seconds": {"1.0": 14.0}, "windows": [{"start": 8.0}], "soft_seconds": 0.0,
                        "watermarks": [{"box": [0.46, 0.47, 0.09, 0.06], "shots": 4}]}

            self.assertEqual(clean_tools.new_source_windows(run, [item["id"] for item in added], find), [], "not the clean framing")
            raw = json.loads(spec_path(run).read_text(encoding="utf-8"))
            raw["cinematic_framing_preset"] = "clean"
            write_json(spec_path(run), raw)
            (row,) = clean_tools.new_source_windows(run, ["src_03", "src_99"], find)
            self.assertEqual(calls, ["src_03"])
            self.assertEqual((row["source_id"], row["windows"], row["watermarks"][0]["shots"]), ("src_03", 1, 4))

            def broken(source_id):
                raise DocuError("Không tìm thấy video của src_03")

            self.assertIn("Không tìm thấy", clean_tools.new_source_windows(run, ["src_03"], broken)[0]["error"])
            self.assertIn("error", clean_tools.new_source_windows(run, ["src_03"], None)[0])
        from engine.dubflow.mcp.server import TOOLS
        tool = next(item for item in TOOLS if item["name"] == "add_sources")
        self.assertIn("clean_windows", tool["inputSchema"]["properties"])

    def test_an_nc_licence_from_the_download_record_is_kept(self):
        # A site's own terms are not credited, but a NonCommercial licence is kept however it is worded, so it is flagged.
        with TemporaryDirectory() as temp:
            base = Path(temp)
            folder = base / "Sources" / "sky"
            folder.mkdir(parents=True)
            video = folder / "source-media.mp4"
            video.write_bytes(b"v")
            write_json(folder / "info.json", {"page_url": "https://www.skypixel.com/videos/x", "creator": "Pilot",
                                              "licence": {"name": "Attribution-NonCommercial CC"}})
            self.assertEqual(intake._with_download({"video": str(video)})["licence"]["name"], "Attribution-NonCommercial CC")
            write_json(folder / "info.json", {"page_url": "https://www.skypixel.com/videos/x", "creator": "Pilot",
                                              "licence": {"name": "SkyPixel Use"}})
            self.assertNotIn("licence", intake._with_download({"video": str(video)}))


class LateSourceTests(unittest.TestCase):
    """A source added after planning gets its plan entry when a slice is first pointed at it; nothing else changes."""

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.run = make_run(self.base)
        _planned(self.run)
        plan = _plan(self.run)
        plan["cinematic_framing_preset"] = "clean"
        write_json(self.run / visual.PLAN, plan)
        raw = json.loads(spec_path(self.run).read_text(encoding="utf-8"))
        raw["cinematic_framing_preset"] = "clean"
        write_json(spec_path(self.run), raw)
        added = _add(self.run, self.base, "late", licence="CC BY-NC 4.0", creator="Pilot", url="https://www.skypixel.com/videos/c")
        self.assertEqual([item["id"] for item in added["added"]], ["src_03"])
        self.before = _plan(self.run)

    def tearDown(self):
        self.temp.cleanup()

    def test_replace_timeline_clip_onto_it_adds_exactly_one_entry(self):
        _scanned(self.run, "src_03")
        # src_03 is CC BY-NC: a hand pick of it breaks a hard rule (ADR-0076) and is refused unless forced.
        refused = mcp_tools.replace_clip(self.run, "sc_003", 0, "src_03", 31.0)
        self.assertFalse(refused["applied"])
        self.assertIn("nc", refused["problems"][0]["reasons"])
        self.assertEqual(_plan(self.run), self.before, "a refused pick changes nothing")
        result = mcp_tools.replace_clip(self.run, "sc_003", 0, "src_03", 31.0, force=True)
        self.assertEqual(result["sources_added"], ["src_03"])
        plan = _plan(self.run)
        self.assertEqual(len(plan["sources"]), len(self.before["sources"]) + 1)
        self.assertEqual(plan["sources"][:2], self.before["sources"], "every existing entry stays as it was")
        entry = plan["sources"][2]
        self.assertEqual((entry["id"], entry["duration"], entry["shots"], entry["usable"], entry["heavy_watermark"]),
                         ("src_03", 60.0, 5, True, False))
        framing = entry["framing"]
        self.assertEqual((framing["frame_size"], framing["clear"], framing["clean"]["windows"]), ([1920, 1080], True, 2))
        self.assertEqual(framing["clean"]["seconds"], clean.tiers(WINDOWS))
        # Its slice shows the window's text-free crop, as a planned one would.
        self.assertEqual((result["slice"]["source_id"], result["slice"]["crop"]), ("src_03", [0.0, 0.0, 1.0]))
        self.assertNotIn("warning", result)
        # Pointing another slice at it adds nothing more.
        again = mcp_tools.replace_clip(self.run, "sc_001", 0, "src_03", 10.0, force=True)
        self.assertNotIn("sources_added", again)
        self.assertEqual(again["slice"]["crop"], [0.05, 0.0, 0.9091])
        self.assertEqual([item["id"] for item in _plan(self.run)["sources"]], ["src_01", "src_02", "src_03"])
        # inspect_timeline_state lists it with its licence; it is NonCommercial, so the slices showing it are named.
        state = mcp_tools.inspect(self.run)
        listed = {item["source_id"]: item for item in state["sources"]}
        self.assertEqual((listed["src_03"]["licence"], listed["src_03"]["noncommercial"]), ("CC BY-NC 4.0", True))
        self.assertNotIn("noncommercial", listed["src_01"])
        self.assertEqual(state["nc_sources"], [{"source_id": "src_03", "licence": "CC BY-NC 4.0",
                                                "slices": ["sc_001:0", "sc_003:0"]}])

    def test_inspect_lists_a_source_not_in_the_plan_yet(self):
        listed = {item["source_id"]: item for item in mcp_tools.inspect(self.run)["sources"]}
        self.assertEqual(listed["src_03"]["in_plan"], False)
        self.assertEqual(listed["src_03"]["licence"], "CC BY-NC 4.0")
        self.assertNotIn("in_plan", listed["src_01"])
        self.assertNotIn("nc_sources", mcp_tools.inspect(self.run), "no slice shows it yet")

    def test_the_clean_framing_needs_its_clean_windows_first(self):
        with self.assertRaises(DocuError) as refused:
            mcp_tools.replace_clip(self.run, "sc_003", 0, "src_03", 31.0, force=True)
        self.assertIn("find_clean_windows", refused.exception.message)
        self.assertEqual(_plan(self.run), self.before, "nothing is written")
        with self.assertRaises(DocuError) as unknown:
            mcp_tools.replace_clip(self.run, "sc_003", 0, "src_09", 1.0)
        self.assertIn("src_09", unknown.exception.message)

    def test_cut_edits_onto_it_add_its_entry(self):
        _scanned(self.run, "src_03")
        result = mcp_tools.edit_scene_cuts(self.run, [{"scene_id": "sc_003", "cuts": [
            {"source_id": "src_03", "start": 31.0, "length": 3.0}, {"planned": 0}]}])
        self.assertEqual(result["sources_added"], ["src_03"])
        plan = _plan(self.run)
        self.assertEqual(plan["sources"][:2], self.before["sources"])
        self.assertEqual([item["id"] for item in plan["sources"]], ["src_01", "src_02", "src_03"])
        self.assertEqual(plan["scenes"][2]["slices"][0]["crop"], [0.0, 0.0, 1.0])
        timeline = mcp_tools.edit_timeline_cuts(self.run, [{"at": 0.0, "source_id": "src_03", "start": 9.0},
                                                          {"at": 3.0, "source_id": "src_01", "start": 2.0}], until=6.0)
        self.assertNotIn("sources_added", timeline, "already in the plan")
        with self.assertRaises(DocuError):
            mcp_tools.edit_scene_cuts(self.run, [{"scene_id": "sc_003", "cuts": [{"source_id": "src_09", "start": 1.0}]}])

    def test_a_render_finds_its_framing(self):
        _scanned(self.run, "src_03")
        spec = load_spec(spec_path(self.run))
        # A slice on it the plan has no entry for (a plan edited before #1229): the render builds the entry and keeps it.
        plan = _plan(self.run)
        plan["scenes"][2]["slices"][0].update({"source_id": "src_03", "start": 31.0, "end": 37.0})
        write_json(self.run / visual.PLAN, plan)
        framings = roughcut.render_framings(self.run, spec, plan)
        self.assertEqual(framings["src_03"]["clean"]["windows"], 2)
        self.assertEqual(framings["src_01"], self.before["sources"][0]["framing"])
        saved = _plan(self.run)
        self.assertEqual([item["id"] for item in saved["sources"]], ["src_01", "src_02", "src_03"])
        self.assertEqual(saved["sources"][:2], self.before["sources"])
        # Once there, the render only reads it.
        with mock.patch.object(roughcut, "write_json") as written:
            self.assertEqual(roughcut.render_framings(self.run, spec, saved), framings)
        written.assert_not_called()

    def test_a_render_without_a_scan_frames_it_as_before(self):
        spec = load_spec(spec_path(self.run))
        plan = _plan(self.run)
        plan["scenes"][2]["slices"][0].update({"source_id": "src_03", "start": 31.0, "end": 37.0})
        write_json(self.run / visual.PLAN, plan)
        framings = roughcut.render_framings(self.run, spec, plan)
        self.assertNotIn("src_03", framings)
        self.assertEqual(len(_plan(self.run)["sources"]), 2)

    def test_check_film_and_the_upload_package_flag_its_slices(self):
        _scanned(self.run, "src_03")
        mcp_tools.replace_clip(self.run, "sc_003", 0, "src_03", 31.0, force=True)
        (self.run / roughcut.VIDEO).write_bytes(b"film")
        clean_result = {"summary": {"flashes": 0, "clean": True}, "skipped": [], "sheets": {}}
        with mock.patch.object(clean_tools, "probe_duration_ms", return_value=16000), \
                mock.patch.object(filmqa, "check", return_value=clean_result):
            found = clean_tools.check_film(self.run, checks=["continuity"], ffmpeg=Path("ffmpeg"), ffprobe=Path("ffprobe"),
                                           readers=None)
        self.assertEqual(found["summary"]["nc_sources"], [{"source_id": "src_03", "licence": "CC BY-NC 4.0",
                                                           "slices": ["sc_003:0"]}])
        self.assertIs(found["summary"]["clean"], False)
        self.assertIn("nc_sources", found["note"])
        package = clean_tools.upload_package(self.run, {"titles": ["How a Dam Defies Physics"]})
        self.assertEqual(package["nc_sources"], found["summary"]["nc_sources"])
        self.assertTrue(any("src_03" in problem and "CC BY-NC 4.0" in problem and "sc_003:0" in problem
                            for problem in package["problems"]), package["problems"])
        # Moved off it, the film is clean again and the package has nothing to say about licences.
        mcp_tools.replace_clip(self.run, "sc_003", 0, "src_02", 0.0, force=True)
        with mock.patch.object(clean_tools, "probe_duration_ms", return_value=16000), \
                mock.patch.object(filmqa, "check", return_value=clean_result):
            again = clean_tools.check_film(self.run, checks=["continuity"], ffmpeg=Path("ffmpeg"), ffprobe=Path("ffprobe"),
                                           readers=None)
        self.assertNotIn("nc_sources", again["summary"])
        self.assertIs(again["summary"]["clean"], True)
        self.assertNotIn("nc_sources", clean_tools.upload_package(self.run, {"titles": ["How a Dam Defies Physics"]}))

    def test_other_framings_take_its_cached_scans(self):
        plan = _plan(self.run)
        plan["cinematic_framing_preset"] = "letterbox_235"
        write_json(self.run / visual.PLAN, plan)
        band = {"top": 0.82, "bottom": 0.92, "share": 0.9}
        write_json(context_path(self.run, "src_03").with_name("captions.json"), {"identity": {}, "band": band, "frame_size": [1280, 720]})
        write_json(context_path(self.run, "src_03").with_name("shots.json"), {"identity": {}, "cuts": [10.0]})
        result = mcp_tools.replace_clip(self.run, "sc_003", 0, "src_03", 2.0, force=True)
        self.assertEqual(result["sources_added"], ["src_03"])
        entry = _plan(self.run)["sources"][2]
        expected = safezone.frame_logos(safezone.Band(**band), [], "letterbox_235").to_dict()
        self.assertEqual({key: entry["framing"][key] for key in expected}, expected)
        self.assertEqual((entry["framing"]["band"], entry["framing"]["frame_size"], entry["shots"]), (band, [1280, 720], 2))
        self.assertNotIn("crop", result["slice"])


class PlannedEntryTests(unittest.TestCase):
    """The entry made for an added source is the one plan_visuals makes; a repair may use the source."""

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.run = make_run(self.base)
        raw = json.loads(spec_path(self.run).read_text(encoding="utf-8"))
        raw["cinematic_framing_preset"] = "clean"
        write_json(spec_path(self.run), raw)
        spec = load_spec(spec_path(self.run))
        context.build_all(self.run, spec, lambda path: 60_000)
        draft = {"chapters": [{"chapter_type": "HOOK", "scenes": [
            {"scene_id": "sc_001", "narration_text": "The dam rises above the canyon.", "matched_source_refs": [{"source_id": "src_01", "start": 0, "end": 9}]},
            {"scene_id": "sc_002", "narration_text": "Turbines spin inside the mountain.", "matched_source_refs": [{"source_id": "src_02", "start": 8, "end": 9}]}]}]}
        checked = script.check(draft, spec, script.load_contexts(self.run, spec))
        write_json(self.run / "documentary_script.json", checked)
        write_json(self.run / "master_audio_timeline.json", {"script_sha256": checked["script_sha256"], "duration": 16.0, "scenes": [
            {"scene_id": "sc_001", "start": 0.2, "end": 7.5, "slot_end": 8.0}, {"scene_id": "sc_002", "start": 8.0, "end": 15.6, "slot_end": 16.0}]})
        self.identity = {"recipe": "test"}
        for source in spec.sources:
            self.scan(source)

    def tearDown(self):
        self.temp.cleanup()

    def scan(self, source) -> None:
        # A clean scan already made (cached): no text anywhere, a 1080p source.
        write_json(visual.context_path(self.run, source.id).with_name(visual.CLEAN_SCAN), {
            "identity": clean.identity_of(source.video, self.identity), "source": [1920, 1080], "frame": [960, 540],
            "samples": [[k / 2, []] for k in range(120)], "pictures": []})

    def plan_visuals(self, repair=None) -> dict:
        def runner(argv, cwd, cancelled):
            (cwd / "scdet.txt").write_text("".join(f"lavfi.scd.time={t}\n" for t in range(6, 60, 6)), encoding="utf-8")

        return visual.run(self.run, load_spec(spec_path(self.run)), ffmpeg=Path("ffmpeg"), scanner=lambda: None,
                          ocr_identity=self.identity, ffmpeg_runner=runner, repair=repair)

    def add_late(self) -> None:
        _add(self.run, self.base, "late", creator="Pilot", url="https://www.skypixel.com/videos/c")
        self.scan(load_spec(spec_path(self.run)).sources[-1])

    def test_the_entry_is_the_one_plan_visuals_makes(self):
        self.add_late()
        self.assertEqual(self.plan_visuals()["state"], "COMPLETED")
        plan = _plan(self.run)
        planned = plan["sources"][2]
        self.assertEqual(planned["id"], "src_03")
        del plan["sources"][2]
        self.assertEqual(visual.ensure_sources(self.run, plan, ["src_03", "src_01"]), ["src_03"])
        self.assertEqual(plan["sources"][2], planned)

    def test_a_repair_may_use_a_source_added_after_the_plan(self):
        self.assertEqual(self.plan_visuals()["state"], "COMPLETED")
        before = _plan(self.run)
        self.assertEqual([item["id"] for item in before["sources"]], ["src_01", "src_02"])
        self.add_late()
        # Every clean second of the planned sources is left out: only the added source has fresh clean footage.
        visual.save_blocks(self.run, {"src_01": [[0.0, 60.0]], "src_02": [[0.0, 60.0]]})
        target = before["scenes"][1]["slices"][0]
        done = self.plan_visuals([{"scene_id": "sc_002", "index": 0}])
        self.assertEqual(done["state"], "COMPLETED", done)
        (moved,) = done["repair"]["replaced"]
        self.assertEqual(moved["to"]["source_id"], "src_03")
        self.assertEqual(done["repair"]["sources_added"], ["src_03"])
        after = _plan(self.run)
        self.assertEqual(after["sources"][:2], before["sources"], "the planned sources' entries stay as they were")
        self.assertEqual([item["id"] for item in after["sources"]], ["src_01", "src_02", "src_03"])
        self.assertEqual(after["sources"][2], visual.source_entry(self.run, load_spec(spec_path(self.run)), "src_03", "clean"))
        new = after["scenes"][1]["slices"][0]
        self.assertEqual((new["source_id"], new["at"], round(new["end"] - new["start"], 3)),
                         ("src_03", target["at"], round(target["end"] - target["start"], 3)))
        self.assertIn("crop", new)
        self.assertEqual(after["scenes"][0], before["scenes"][0])
        # A render looks its framing up without building anything.
        self.assertIn("src_03", roughcut.render_framings(self.run, load_spec(spec_path(self.run)), after))


if __name__ == "__main__":
    unittest.main()
