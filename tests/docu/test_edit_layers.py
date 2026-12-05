"""The layered Chỉnh sửa draft from two named renders (ADR-0063, Issue #1074)."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from engine.dubflow.docu import automix, edit_layers, soundscape
from engine.dubflow.docu.project import DocuError, write_json

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")
SUMMARY = ("[Parsed_ebur128_0 @ 0] Summary:\n\n  Integrated loudness:\n    I:         {lufs:.1f} LUFS\n    Threshold: -26.0 LUFS\n\n"
           "  Loudness range:\n    LRA:         5.0 LU\n\n  True peak:\n    Peak:       {peak:.1f} dBFS\n")
FULL = {"graphics": True, "captions": False, "music": "generated", "music_path": None, "sfx": True, "mix": "auto"}
PLAN = {"sources": [{"id": "src_01", "duration": 60.0, "framing": {}}], "graphics": {}, "scenes": []}
REPORT = {
    "mode": "auto",
    "music": {"spans": [
        {"mood": "cinematic_tension_drone", "start": 0.0, "end": 15.0, "track": "hook.wav", "target_lufs": -33.0, "measured_lufs": -21.0},
        {"mood": "curious_pulse", "start": 15.0, "end": 30.0, "track": None, "target_lufs": -33.0}],
        "acts": [{"act": "HOOK", "mood": "cinematic_tension_drone", "start": 0.0, "delta_act_db": 1.0},
                 {"act": "ENGINEERING_SOLUTION", "mood": "curious_pulse", "start": 15.0, "delta_act_db": -1.0},
                 {"act": "ENGINEERING_DARK", "mood": "dark_engineering", "start": 22.0, "delta_act_db": 0.0}]},
    "ambient": {"tags": [{"tag": "wind_high_altitude", "target_lufs": -40.0, "source": "library"},
                         {"tag": "rain", "target_lufs": -41.0, "source": "synth"}]},
    "transitions": [{"name": "act_sub_drop", "at": 14.2, "gain_db": -3.0, "source": "library"},
                    {"name": "act_hit", "at": 14.2, "gain_db": -2.0, "source": "synth:act_hit"}],
    "ui": [{"name": "stat_card_pop", "at": 0.6, "gain_db": 9.0, "source": "library", "reason": "card"},
           {"name": "hud_slide_tick", "at": 15.4, "gain_db": -4.0, "source": "synth:hud_slide_tick"}],
    "master": {"measured_lufs": -17.0, "correction_db": 1.25, "final_lufs": -15.75},
}


def make_project(base: Path) -> Path:
    """A 30 s film in two acts, three scenes, a number card, a lower third, its full and picture+voice renders."""
    run = base / "DubFlow Output" / "Phim tai lieu - Thử" / "run-000000000001"
    (run / ".dubflow-work" / "render").mkdir(parents=True)
    write_json(run / "documentary_script.json", {"project_title": "Glass Sphere", "chapters": [
        {"chapter_type": "HOOK", "scenes": [
            {"scene_id": "sc_001", "narration_text": "Engineers poured 280 million cubic feet of concrete into a canyon that never sleeps.",
             "ambient_sfx_tag": "wind_high_altitude",
             "on_screen_graphic": {"type": "METRIC_CALLOUT", "title": "Total concrete", "value": "280 Million", "subtext": "cubic feet"}},
            {"scene_id": "sc_002", "narration_text": "The wind never stops.", "ambient_sfx_tag": "wind_high_altitude"}]},
        {"chapter_type": "ENGINEERING_SOLUTION", "scenes": [
            {"scene_id": "sc_003", "narration_text": "Sixteen turbines.", "ambient_sfx_tag": "rain",
             "on_screen_graphic": {"type": "LOWER_THIRD", "title": "Baihetan", "value": "Sichuan, China"}}]}]})
    write_json(run / "master_audio_timeline.json", {"duration": 30.0, "chapters": [
        {"chapter_type": "HOOK", "start": 0.0, "end": 14.0}, {"chapter_type": "ENGINEERING_SOLUTION", "start": 15.0, "end": 29.5}], "scenes": [
        {"scene_id": "sc_001", "start": 0.0, "end": 7.0, "slot_end": 7.5}, {"scene_id": "sc_002", "start": 7.5, "end": 14.0, "slot_end": 15.0},
        {"scene_id": "sc_003", "start": 15.0, "end": 29.5, "slot_end": 30.0}]})
    (run / "captions_en.srt").write_text("1\n00:00:00,500 --> 00:00:03,000\nEngineers poured\n280 million cubic feet\n\n"
                                         "2\n00:00:15,000 --> 00:00:16,500\n<i>Sixteen</i> turbines.\n", encoding="utf-8")
    renders = run / "renders"
    renders.mkdir()
    (renders / "final-full.mp4").write_bytes(b"full film")
    write_json(renders / "final-full.json", {"name": "final-full", "saved_at": "2026-12-03T00:00:00+00:00", "duration": 30.0,
                                             "options": FULL, "plan": PLAN, "audio_mix": REPORT})
    (renders / "picture-voice.mp4").write_bytes(b"clean film")
    write_json(renders / "picture-voice.json", {"name": "picture-voice", "saved_at": "2026-12-03T00:00:00+00:00", "duration": 30.0,
                                                "options": {**FULL, **edit_layers.CLEAN}, "plan": PLAN, "audio_mix": None})
    (run / "documentary.mp4").write_bytes(b"full film")
    write_json(run / ".dubflow-work" / "render" / "status.json", {"schema_version": 1, "state": "COMPLETED", "overlays": FULL})
    library = run / ".dubflow-work" / "assets"
    for name in ("music/01_hook_tension/hook.wav", "sfx/ambient/wind_high_altitude.wav", "sfx/transitions/act_sub_drop.wav",
                 "sfx/ui/stat_card_pop.wav"):
        (library / name).parent.mkdir(parents=True, exist_ok=True)
        (library / name).write_bytes(b"RIFF")
    return run


class Fake:
    """FFmpeg, ffprobe and the loudness meter, with the mixdown's loudness in turn from ``levels``."""

    def __init__(self, levels: list[float]) -> None:
        self.levels = list(levels)
        self.calls: list[list[str]] = []

    def runner(self, argv: list[str]) -> tuple[int, str]:
        self.calls.append(argv)
        if argv[-3:] == ["-f", "null", "-"]:
            return 0, SUMMARY.format(lufs=self.levels.pop(0), peak=-1.6)
        Path(argv[-1]).write_bytes(b"fLaC")
        return 0, ""

    @staticmethod
    def probe(path: Path) -> float:
        return 30.0 if path.suffix == ".mp4" else 12.0

    @staticmethod
    def measure(_path: Path) -> dict[str, float]:
        return {"integrated_lufs": -20.0}


def build(run: Path, fake: Fake, **extra) -> dict:
    return edit_layers.build(run, full=extra.pop("full", "final-full"), clean=extra.pop("clean", "picture-voice"), ffmpeg=Path("ffmpeg"),
                             ffprobe=Path("ffprobe"), runner=fake.runner, probe=fake.probe, measure=fake.measure, **extra)


def db(volume: float) -> float:
    return 20 * math.log10(volume)


class PureTests(unittest.TestCase):
    def test_srt_lines_keep_each_cue_s_line_breaks(self) -> None:
        text = "﻿1\r\n00:00:01,000 --> 00:00:02,500\r\nTwo short\r\nlines\r\n\r\n2\n00:00:03.000 --> 00:00:03,000\nempty\n\n3\n00:01:00,250 --> 00:01:01,000\n<b>Bold</b>\n"
        self.assertEqual(edit_layers.srt_lines(text), [(1000, 2500, "Two short\nlines"), (60250, 61000, "Bold")])

    def test_text_items_read_cards_value_first_and_thirds_title_first(self) -> None:
        from engine.dubflow.docu import overlays
        events = [overlays.Event(0.6, 6.0, "Accent", "m 0 0", (100, 100)), overlays.Event(0.6, 6.0, "CardTitle", "TOTAL", (1810, 70)),
                  overlays.Event(0.6, 6.0, "CardValue", "280 Million", (1810, 124)), overlays.Event(0.6, 6.0, "CardSub", "cubic feet", (1810, 228)),
                  overlays.Event(15.4, 19.4, "ThirdTitle", "Baihetan", (110, 908)), overlays.Event(15.4, 19.4, "ThirdValue", "Sichuan", (110, 960))]
        card, third = edit_layers.text_items(events)
        self.assertEqual((card["text"], card["at"], card["duration"], card["animation"]), ("280 Million\nTOTAL\ncubic feet", 0.6, 5.4, "pop"))
        self.assertEqual((third["text"], third["align"], third["y"]), ("Baihetan\nSichuan", "left", round(908 / 1080, 3)))
        self.assertLessEqual(third["x"] + third["w"] / 2, 1.0)

    def test_texts_keep_the_card_of_a_slide_cut_out_of_the_plan(self) -> None:
        # #1173: the editor's texts follow the render: a data slide still drawn by a slice hides its scene's card, one a cut
        # edit took out (its graphic left behind in the plan) does not.
        script = {"chapters": [{"chapter_type": "PROBLEM", "scenes": [
            {"scene_id": "sc_001", "on_screen_graphic": {"type": "METRIC_CALLOUT", "title": "Tariff", "value": "25%", "subtext": ""}},
            {"scene_id": "sc_002", "on_screen_graphic": {"type": "METRIC_CALLOUT", "title": "Crescent Dunes", "value": "110 MW", "subtext": ""}}]}]}
        timeline = {"scenes": [{"scene_id": "sc_001", "start": 0.0, "end": 9.5, "slot_end": 10.0},
                               {"scene_id": "sc_002", "start": 10.0, "end": 19.5, "slot_end": 20.0}]}
        footage = {"source_id": "src_01", "start": 0.0, "end": 5.0, "duration": 5.0}
        plan = {"sources": [{"id": "src_01", "duration": 60.0, "framing": {}}],
                "graphics": {"info_01": {"kind": "share", "value": "25%", "scene_id": "sc_001"},
                             "info_02": {"kind": "scale", "value": "110 MW", "scene_id": "sc_002"}},
                "scenes": [{"scene_id": "sc_001", "slices": [{**footage, "at": 0.0}, {**footage, "at": 5.0}]},
                           {"scene_id": "sc_002", "slices": [{**footage, "at": 10.0},
                                                             {**footage, "at": 15.0, "kind": "infographic", "ref": "info_02"}]}]}
        texts = edit_layers.text_items(edit_layers.graphic_events(script, timeline, plan))
        self.assertEqual([(item["kind"], item["text"].split("\n")[0]) for item in texts], [("card", "25%")])

    def test_markers_stay_within_the_editor_s_limits(self) -> None:
        script = {"chapters": [{"scenes": [{"scene_id": f"sc_{n:03d}", "narration_text": "word " * 40} for n in range(140)]}]}
        timeline = {"chapters": [{"chapter_type": "HOOK", "start": 0.0}, {"chapter_type": "PROBLEM", "start": 50.0}],
                    "scenes": [{"scene_id": f"sc_{n:03d}", "start": float(n)} for n in range(140)]}
        report = {"music": {"acts": [{"act": "ENGINEERING_DARK", "start": 70.0}]}}
        markers = edit_layers.marker_items(script, timeline, report)
        self.assertEqual(len(markers), edit_layers.MAX_MARKERS)
        self.assertTrue(all(len(item["label"]) <= edit_layers.MAX_MARKER_CHARS for item in markers))
        self.assertEqual([item["label"] for item in markers if item["label"].startswith("Hồi")],
                         ["Hồi 1: Mở đầu", "Hồi 2: Vấn đề", "Hồi 3C: Mặt tối kỹ thuật"])
        self.assertEqual(markers, sorted(markers, key=lambda item: item["at"]))

    def test_mixdown_follows_the_editor_s_export_chain(self) -> None:
        clip = {"source": {"kind": "file", "path": "x.flac"}, "start": 1.0, "end": 5.0, "at": 2.0, "volume": 0.5, "fade_in": 0.5, "fade_out": 1.0}
        draft = {"duration": 10.0, "main_volume": 1.0, "audio": [clip, {**clip, "at": 0.0}, {**clip, "source": {"kind": "file", "path": "y.flac"}, "at": 9.0}]}
        argv = edit_layers.mixdown_argv(Path("ffmpeg"), Path("film.mp4"), draft)
        graph = argv[argv.index("-filter_complex") + 1]
        self.assertEqual(argv.count("-i"), 3)  # the film and two files: x.flac once, split in two
        self.assertIn("[1:a]asplit=2[u0][u1]", graph)
        self.assertIn("atrim=start=1.000:end=5.000", graph)
        self.assertIn("adelay=2000:all=1", graph)
        # The last clip starts 1 s before the end: only that second plays, its fades fit inside.
        self.assertIn("atrim=start=1.000:end=2.000,asetpts=PTS-STARTPTS," + edit_layers.EXPORT_FORMAT + ",afade=t=in:st=0:d=0.500,"
                      "afade=t=out:st=0.500:d=0.500", graph)
        self.assertIn(f"amix=inputs=4:duration=first:normalize=0,{edit_layers.EXPORT_LIMITER},ebur128=peak=true[out]", graph)

    def test_scale_moves_every_level_and_says_when_one_is_capped(self) -> None:
        draft = {"main_volume": 1.0, "audio": [{"volume": 0.5}, {"volume": 1.9}]}
        self.assertTrue(edit_layers.scale(draft, 1.0))
        self.assertEqual((draft["main_volume"], draft["audio"][0]["volume"], draft["audio"][1]["volume"]), (1.122, 0.561, 2.0))


class BuildTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base, True)
        self.run_dir = make_project(self.base)
        self.edit = self.run_dir / ".dubflow-work" / "edit"

    def draft(self) -> dict:
        return json.loads((self.edit / "project.json").read_text(encoding="utf-8"))

    def test_every_layer_lands_in_the_draft(self) -> None:
        write_json(self.edit / "project.json", {"schema_version": 4, "changes": 7, "audio": [], "texts": [], "cover": {"at": 3.0}})
        result = build(self.run_dir, Fake([-15.8]))
        draft = self.draft()
        self.assertEqual(result["by_kind"], {"music": 2, "ambience": 2, "transitions": 2, "ui": 2})
        self.assertTrue(result["installed"])
        self.assertTrue(result["film_replaced"])
        self.assertEqual((self.run_dir / "documentary.mp4").read_bytes(), b"clean film")
        self.assertEqual(json.loads((self.run_dir / ".dubflow-work" / "render" / "status.json").read_text(encoding="utf-8"))["overlays"]["music"], "none")
        self.assertEqual(draft["media"][0]["path"], str(self.run_dir / "documentary.mp4"))
        self.assertEqual((draft["changes"], draft["cover"], draft["schema_version"]), (8, {"at": 3.0}, 4))
        self.assertTrue(draft["agent"]["id"].startswith("layers-"))
        audio = {clip["title"]: clip for clip in draft["audio"]}
        self.assertEqual(len({clip["id"] for clip in draft["audio"]}), 8)
        self.assertTrue(all(clip["duck_db"] == 0 for clip in draft["audio"]))
        self.assertTrue(all(Path(clip["source"]["path"]).is_file() for clip in draft["audio"]))
        # The library track at target + act delta - measured; the second act's synthesised pad at its act delta.
        hook = audio["Nhạc – Mở đầu: hook"]
        self.assertAlmostEqual(db(hook["volume"]), -33.0 + 1.0 + 21.0, places=2)
        self.assertEqual((hook["at"], hook["end"], hook["fade_in"], hook["fade_out"]), (0.0, 15.0 + automix.CROSSFADE / 2, 1.0, automix.CROSSFADE))
        pad = audio["Nhạc – Giải pháp kỹ thuật: nhạc tổng hợp (curious_pulse)"]
        self.assertAlmostEqual(db(pad["volume"]), -1.0, places=2)
        self.assertEqual(pad["at"], 15.0 - automix.CROSSFADE / 2)
        # Ambience: the wind over sc_001-sc_002 (one stretch), the synthesised rain under sc_003.
        wind = audio["SFX nền – Gió trên cao (sc_001–sc_002)"]
        self.assertAlmostEqual(db(wind["volume"]), -40.0 + 20.0, places=2)
        self.assertEqual((wind["at"], wind["start"], wind["end"], wind["fade_in"]), (0.0, 0.0, 14.0, soundscape.FADE))
        rain = audio["SFX nền – Mưa (sc_003)"]
        self.assertAlmostEqual(db(rain["volume"]), -41.0 - soundscape.SFX_LUFS, places=2)
        # Cues: the card pop louder than the editor's 2x goes into a working copy, at +6 dB in the draft.
        pop = audio["SFX giao diện – stat_card_pop (card)"]
        self.assertEqual((pop["at"], pop["volume"]), (0.6, 1.9953))
        self.assertTrue(Path(pop["source"]["path"]).name.startswith("cue_stat_card_pop_"))
        self.assertIn("SFX chuyển – act_hit (tổng hợp)", audio)
        self.assertIn("SFX giao diện – hud_slide_tick (tổng hợp)", audio)
        self.assertEqual(audio["SFX chuyển – act_sub_drop"]["source"]["path"],
                         str(self.run_dir / ".dubflow-work" / "assets" / "sfx" / "transitions" / "act_sub_drop.wav"))
        # Texts, captions (never burned) and markers.
        self.assertEqual([text["text"] for text in draft["texts"]], ["280 Million\nTOTAL CONCRETE\ncubic feet", "Baihetan\nSichuan, China"])
        self.assertEqual(draft["subtitles"]["burn"], False)
        self.assertEqual(draft["subtitles"]["tracks"][0]["burn"], False)
        self.assertEqual([line["text"] for line in draft["subtitles"]["lines"]], ["Engineers poured\n280 million cubic feet", "Sixteen turbines."])
        self.assertEqual([marker["label"] for marker in draft["markers"]][:3], ["Hồi 1: Mở đầu", "sc_001 · Engineers poured 280 million cubic feet of concr…",
                                                                                  "sc_002 · The wind never stops."])
        self.assertIn("Hồi 3C: Mặt tối kỹ thuật", [marker["label"] for marker in draft["markers"]])
        ids = [item["id"] for group in ("audio", "texts", "markers") for item in draft[group]] + [draft["segments"][0]["id"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(draft["next_id"], len(ids) + 1)
        # The old draft and the new one are both in Phiên bản; the report sits next to the draft.
        names = sorted(json.loads(path.read_text(encoding="utf-8"))["name"] for path in (self.edit / "versions").glob("v-*.json"))
        self.assertEqual(len(names), 2)
        self.assertTrue(names[0].startswith("Bản nhiều lớp từ final-full"))
        self.assertTrue(names[1].startswith("Trước khi dựng lớp"))
        report = json.loads((self.edit / edit_layers.REPORT).read_text(encoding="utf-8"))
        self.assertEqual((report["loudness"]["trim_db"], report["loudness"]["in_range"], report["loudness"]["true_peak_ok"]), (0.0, True, True))

    def test_a_mix_outside_the_range_is_trimmed_evenly(self) -> None:
        fake = Fake([-18.0, -15.7])
        result = build(self.run_dir, fake)
        draft = self.draft()
        self.assertEqual(result["loudness"]["trim_db"], 2.25)
        self.assertEqual(result["loudness"]["integrated_lufs"], -15.7)
        self.assertAlmostEqual(db(draft["main_volume"]), 2.25, places=2)
        hook = next(clip for clip in draft["audio"] if clip["title"].startswith("Nhạc – Mở đầu"))
        self.assertAlmostEqual(db(hook["volume"]), -11.0 + 2.25, places=2)
        mixdowns = [argv for argv in fake.calls if argv[-3:] == ["-f", "null", "-"]]
        self.assertEqual(len(mixdowns), 2)
        self.assertIn(str(self.run_dir / "renders" / "picture-voice.mp4"), mixdowns[0])

    def test_a_lift_the_limiter_held_back_gets_a_second_step(self) -> None:
        result = build(self.run_dir, Fake([-20.5, -16.2, -15.8]))
        self.assertEqual((result["loudness"]["trim_db"], result["loudness"]["integrated_lufs"]), (5.2, -15.8))
        self.assertAlmostEqual(db(self.draft()["main_volume"]), 5.2, places=2)

    def test_rebuilding_keeps_one_version_per_layered_draft(self) -> None:
        build(self.run_dir, Fake([-15.8]))
        build(self.run_dir, Fake([-15.8]))
        names = [json.loads(path.read_text(encoding="utf-8"))["name"] for path in (self.edit / "versions").glob("v-*.json")]
        self.assertEqual(len(names), 2)
        self.assertTrue(all(name.startswith("Bản nhiều lớp") for name in names))
        # Work copies already made are not made again.
        fake = Fake([-15.8])
        build(self.run_dir, fake)
        self.assertEqual([argv for argv in fake.calls if argv[-3:] != ["-f", "null", "-"]], [])

    def test_an_edit_made_while_building_is_kept_as_the_previous_version(self) -> None:
        write_json(self.edit / "project.json", {"schema_version": 4, "changes": 1, "audio": []})
        fake = Fake([-15.8])
        measured = fake.runner

        def runner(argv: list[str]) -> tuple[int, str]:
            # The user saves a change in Chỉnh sửa while the mix is being measured.
            write_json(self.edit / "project.json", {"schema_version": 4, "changes": 5, "audio": [], "cover": {"at": 9.0}})
            return measured(argv)

        fake.runner = runner
        build(self.run_dir, fake)
        draft = self.draft()
        self.assertEqual((draft["changes"], draft["cover"]), (6, {"at": 9.0}))
        kept = [json.loads(path.read_text(encoding="utf-8")) for path in (self.edit / "versions").glob("v-*.json")]
        self.assertIn(5, [item["project"].get("changes") for item in kept])

    def test_not_installed_leaves_the_editor_s_draft_alone(self) -> None:
        result = build(self.run_dir, Fake([-15.8]), install=False)
        self.assertFalse(result["installed"])
        self.assertFalse((self.edit / "project.json").exists())
        self.assertTrue((self.edit / "layers_draft.json").is_file())
        self.assertEqual((self.run_dir / "documentary.mp4").read_bytes(), b"full film")

    def test_wrong_renders_are_refused(self) -> None:
        info = json.loads((self.run_dir / "renders" / "final-full.json").read_text(encoding="utf-8"))
        write_json(self.run_dir / "renders" / "final-full.json", {**info, "audio_mix": {**REPORT, "mode": "mega"}})
        with self.assertRaisesRegex(DocuError, "mix auto"):
            build(self.run_dir, Fake([]))
        write_json(self.run_dir / "renders" / "final-full.json", info)
        with self.assertRaisesRegex(DocuError, "bản sạch"):
            build(self.run_dir, Fake([]), full="picture-voice")
        with self.assertRaisesRegex(DocuError, "vẫn in sẵn"):
            build(self.run_dir, Fake([]), clean="final-full")
        with self.assertRaisesRegex(DocuError, "Không có bản render"):
            build(self.run_dir, Fake([]), clean="nope")
        self.assertFalse((self.edit / "project.json").exists())

    def test_render_lengths_must_match(self) -> None:
        info = json.loads((self.run_dir / "renders" / "final-full.json").read_text(encoding="utf-8"))
        write_json(self.run_dir / "renders" / "final-full.json", {**info, "duration": 31.0})
        with self.assertRaisesRegex(DocuError, "dài khác nhau"):
            build(self.run_dir, Fake([]))

    def test_the_current_film_serves_as_the_clean_one(self) -> None:
        (self.run_dir / "documentary.mp4").write_bytes(b"clean film")
        write_json(self.run_dir / ".dubflow-work" / "render" / "status.json",
                   {"schema_version": 1, "state": "COMPLETED", "overlays": {**FULL, **edit_layers.CLEAN}})
        result = build(self.run_dir, Fake([-15.8]), clean=None)
        self.assertEqual((result["clean_render"], result["film_replaced"]), ("documentary.mp4", False))
        write_json(self.run_dir / ".dubflow-work" / "render" / "status.json", {"schema_version": 1, "state": "COMPLETED", "overlays": FULL})
        with self.assertRaisesRegex(DocuError, "vẫn in sẵn"):
            build(self.run_dir, Fake([-15.8]), clean=None)


@unittest.skipUnless(FFMPEG, "FFmpeg is not installed")
class MediaTests(unittest.TestCase):
    """Every working copy's FFmpeg graph runs, and the editor-chain mixdown measures."""

    def test_working_copies_and_mixdown(self) -> None:
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)
        run = make_project(base)
        tone = ["-f", "lavfi", "-i", "sine=f=220:d=30:r=48000"]
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=320x180:r=30:d=30", *tone,
                        "-shortest", "-c:v", "libx264", "-c:a", "aac", str(run / "renders" / "picture-voice.mp4")], check=True)
        for name, seconds in (("music/01_hook_tension/hook.wav", 8), ("sfx/ambient/wind_high_altitude.wav", 5),
                              ("sfx/transitions/act_sub_drop.wav", 2), ("sfx/ui/stat_card_pop.wav", 1)):
            subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"anoisesrc=d={seconds}:a=0.1:r=48000",
                            str(run / ".dubflow-work" / "assets" / name)], check=True)

        def probe(path: Path) -> float:
            done = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path)], capture_output=True, text=True)
            hours, minutes, seconds = done.stderr.split("Duration: ")[1].split(",")[0].split(":")
            return int(hours) * 3600 + int(minutes) * 60 + float(seconds)

        result = edit_layers.build(run, full="final-full", clean="picture-voice", ffmpeg=Path(FFMPEG), ffprobe=Path(FFMPEG), probe=probe,
                                   measure=lambda path: {"integrated_lufs": -20.0})
        self.assertEqual(result["by_kind"], {"music": 2, "ambience": 2, "transitions": 2, "ui": 2})
        self.assertTrue(result["loudness"]["in_range"], result["loudness"])
        draft = json.loads((run / ".dubflow-work" / "edit" / "project.json").read_text(encoding="utf-8"))
        self.assertTrue(all(Path(clip["source"]["path"]).stat().st_size > 1000 for clip in draft["audio"]))


if __name__ == "__main__":
    unittest.main()
