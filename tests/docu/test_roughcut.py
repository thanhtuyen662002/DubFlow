from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest import mock
import wave

from engine.dubflow.docu import graphics, matcher, roughcut, script
from engine.dubflow.docu.project import DocuError, load_spec, spec_path, write_json
from engine.dubflow.product.job import ProductError

from test_docu import make_run

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")
FFPROBE = os.environ.get("DUBFLOW_TEST_FFPROBE") or shutil.which("ffprobe")
try:
    import numpy as np
    NUMPY = True
except ImportError:
    NUMPY = False


def tagging_h264(ffmpeg: str) -> str | None:
    """An H.264 encoder that writes colour tags into the stream (libx264 or libopenh264), if FFmpeg has one."""
    names = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    return next((name for name in ("libx264", "libopenh264") if f" {name} " in names), None)


def read_bt709(ffmpeg: str, video: Path, at: float, points: list[tuple[int, int]], size: tuple[int, int] = (1920, 1080)) -> list[tuple[int, ...]]:
    """RGB at ``points`` of the frame at ``at`` s, read as BT.709 like a player that reads HD video so."""
    raw = subprocess.run([ffmpeg, "-v", "error", "-ss", f"{at}", "-i", str(video), "-frames:v", "1", "-vf",
                          "scale=in_color_matrix=bt709:in_range=tv,format=rgb24", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    return [tuple(raw[(y * size[0] + x) * 3:(y * size[0] + x) * 3 + 3]) for x, y in points]


def frame_spaces(ffprobe: str, video: Path) -> set[str | None]:
    frames = json.loads(subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=color_space",
                                        "-of", "json", str(video)], capture_output=True, text=True, check=True).stdout)["frames"]
    return {frame.get("color_space") for frame in frames}


class FilterTests(unittest.TestCase):
    def test_frame_counts_sum_to_the_film(self):
        counts = roughcut.frame_counts([0.0, 4.1, 8.2, 12.31], 16.43)
        self.assertEqual(sum(counts), round(16.43 * roughcut.FPS))
        self.assertEqual(counts[0], 123)

    def test_graph_frames_fills_looks_and_bars(self):
        plain = roughcut.video_filter(1920, 1080, {"zoom": 1.0, "shift": 0.0, "letterbox": 0.0, "clear": True}, frames=90, ken_burns=False)
        self.assertIn("crop=1920:1080:0:0", plain)
        self.assertIn(roughcut.LOOK, plain)
        self.assertNotIn("zoompan", plain)
        self.assertNotIn("drawbox", plain)
        framed = roughcut.video_filter(1920, 1080, {"zoom": 1.14, "shift": 0.06, "letterbox": 0.1217, "clear": True}, frames=90, ken_burns=True)
        self.assertIn("crop=1684:948:118:1", framed)
        self.assertIn("zoompan=z='1+0.04*on/89'", framed)
        self.assertIn("drawbox=x=0:y=0:w=iw:h=132", framed)
        tall = roughcut.video_filter(1080, 1920, {"zoom": 1.0, "shift": 0.0, "letterbox": 0.0}, frames=90, ken_burns=False)
        self.assertIn("gblur", tall, "a vertical source is fitted over a blurred fill")
        # #980: lanczos for every resize of the picture; a light luma unsharp only where the crop is upscaled.
        self.assertIn("scale=1920:1080:force_original_aspect_ratio=increase:flags=lanczos,crop=1920:1080,setsar=1", plain)
        self.assertNotIn("unsharp", plain, "a 1:1 picture is not sharpened")
        self.assertIn("scale=1920:1080:force_original_aspect_ratio=increase:flags=lanczos,crop=1920:1080,unsharp=5:5:0.5:5:5:0.0,setsar=1", framed)
        overscan = roughcut.video_filter(1920, 1080, {"zoom": 1.08, "shift": 0.0, "letterbox": 0.0, "clear": True}, frames=90, ken_burns=False)
        self.assertIn(roughcut.UPSCALE_SHARPEN, overscan, "overscan_108 on 1080p footage is an upscale")
        uhd = roughcut.video_filter(3840, 2160, {"zoom": 1.08, "shift": 0.0, "letterbox": 0.0, "clear": True}, frames=90, ken_burns=False)
        self.assertIn("flags=lanczos", uhd)
        self.assertNotIn("unsharp", uhd, "a crop of 4K footage is a downscale")
        # A vertical 1080x1920 is fitted smaller: no sharpening. A small 4:3 picture is fitted larger: sharpened, its fill not.
        self.assertIn("force_original_aspect_ratio=decrease:flags=lanczos,setsar=1[fit]", tall)
        small = roughcut.video_filter(640, 480, {"zoom": 1.0, "shift": 0.0, "letterbox": 0.0}, frames=90, ken_burns=False)
        self.assertIn("force_original_aspect_ratio=decrease:flags=lanczos,unsharp=5:5:0.5:5:5:0.0,setsar=1[fit]", small)
        self.assertNotIn("gblur=sigma=24,unsharp", small, "the blurred fill is not sharpened")
        covered = roughcut.video_filter(1920, 1080, {"zoom": 1.14, "shift": 0.06, "letterbox": 0.0, "clear": False,
                                                     "band": {"top": 0.8, "bottom": 0.95, "share": 1.0}}, frames=90, ken_burns=False)
        # Not stretched edge rows any more (#548): the band, from a 38 px feather above it, blurred, darkened and faded in.
        self.assertNotIn("scale=iw:", covered)
        self.assertIn("[band]crop=iw:200:0:826,gblur=sigma=20:steps=3,curves=all='0/0 1/0.75'", covered)
        self.assertIn("gradients=s=1920x200:c0=black:c1=white:x0=0:y0=0:x1=0:y1=38", covered)
        self.assertIn("[soft][mask]alphamerge[strip];[base][strip]overlay=0:826[covered]", covered)
        self.assertNotIn("split=2[base]", roughcut.video_filter(1920, 1080, {"clear": True, "band": {"top": 0.8, "bottom": 0.95}}, frames=9, ken_burns=False))
        # Another channel's logo is blurred where it sits, before the band cover and the framing.
        logo = roughcut.video_filter(1920, 1080, {"clear": False, "band": {"top": 0.8, "bottom": 0.95}, "logos": [[0.043, 0.682, 0.152, 0.118]]},
                                     frames=9, ken_burns=False)
        # The blur grows with the box and fades out over a margin round it instead of ending on a hard edge (#556).
        self.assertIn("[0:v]split=2[logo0base][logo0cut];[logo0cut]crop=474:332:0:632,gblur=sigma=26:steps=3,format=yuva420p[logo0soft];"
                      "color=c=black:s=474x332,drawbox=x=29:y=51:w=394:h=230:color=white:t=fill,gblur=sigma=17:steps=3,format=gray[logo0mask];"
                      "[logo0soft][logo0mask]alphamerge[logo0blur];[logo0base][logo0blur]overlay=0:632:shortest=1[logo0];"
                      "[logo0]split=2[base][band]", logo)
        # Along the frame's own edge the blur stays opaque to the border.
        corner = roughcut.video_filter(1920, 1080, {"clear": True, "logos": [[0.0, 0.0, 0.2854, 0.2367]]}, frames=9, ken_burns=False)
        self.assertIn("crop=752:460:0:0,gblur=sigma=51:steps=3", corner)
        self.assertIn("drawbox=x=0:y=0:w=650:h=358", corner)

    def test_description_and_credits(self):
        with TemporaryDirectory() as temp:
            spec = load_spec(spec_path(make_run(Path(temp))))
            timeline = {"chapters": [{"chapter_type": "HOOK", "start": 0.3}, {"chapter_type": "PROBLEM", "start": 61.0},
                                     {"chapter_type": "CRITICAL_EVALUATION", "start": 3725.0}]}
            text = roughcut.description({"project_title": "How a Dam Defies Physics"}, timeline, spec)
            self.assertEqual(text.splitlines()[:5], ["How a Dam Defies Physics", "", "0:00 The Hook", "1:01 The Problem", "1:02:05 The Verdict"])
            self.assertIn("- Kênh A (Bilibili) – https://www.bilibili.com/video/BV1", text)
            self.assertIn("- Nguồn B", text)
            self.assertIn("synthetic voice", text)
            card = roughcut.end_card(spec)
            self.assertIn("Footage", card)
            self.assertIn("Kênh A (Bilibili) – https://www.bilibili.com/video/BV1\\NNguồn B", card)


    def test_bt601_sources_are_converted_to_bt709_and_tagged(self):
        clean = roughcut.clean_filter(1920, 1080, [0.0, 0.0, 1.0], frames=9, ken_burns=True)
        converted = roughcut.clean_filter(1920, 1080, [0.0, 0.0, 1.0], frames=9, ken_burns=True, matrix="bt601")
        self.assertNotIn("color_matrix", clean)
        self.assertEqual(converted, clean.replace("[0:v]", f"[0:v]{roughcut.TO_BT709},", 1))
        framing = {"zoom": 1.14, "shift": 0.06, "letterbox": 0.0, "clear": False, "band": {"top": 0.8, "bottom": 0.95},
                   "logos": [[0.043, 0.682, 0.152, 0.118]]}
        framed = roughcut.video_filter(1920, 1080, framing, frames=9, ken_burns=False)
        # Converted before the logo blur, the band cover and the framing: everything after it sees BT.709.
        self.assertEqual(roughcut.video_filter(1920, 1080, framing, frames=9, ken_burns=False, matrix="bt601"),
                         f"[0:v]{roughcut.TO_BT709}[bt709];" + framed.replace("[0:v]", "[bt709]", 1))
        argv = roughcut.slice_argv(Path("ffmpeg"), Path("a.mp4"), 0.0, 9, converted, "libopenh264", Path("out.mp4"))
        self.assertEqual(argv[argv.index("-colorspace"):argv.index("-colorspace") + 6], list(roughcut.BT709_TAGS))
        # Footage already BT.709 or untagged keeps the argv it had.
        self.assertNotIn("-colorspace", roughcut.slice_argv(Path("ffmpeg"), Path("a.mp4"), 0.0, 9, clean, "libopenh264", Path("out.mp4")))

    def test_generated_slices_and_the_card_are_coded_bt709(self):
        # #1089: the drawn pictures went from RGB to YUV with FFmpeg's default BT.601 matrix, untagged.
        argv = graphics.encode_argv(Path("ffmpeg"), 9, "libopenh264", Path("out.mp4"), ass=["hud.ass"], bar=0, size=(960, 540))
        self.assertTrue(argv[argv.index("-vf") + 1].endswith(f",fps=30,{graphics.RGB_TO_BT709},setsar=1"), argv)
        self.assertIn("out_color_matrix=bt709:out_range=tv", graphics.RGB_TO_BT709)
        self.assertEqual(argv[argv.index("-colorspace"):argv.index("-colorspace") + 6], list(graphics.BT709_TAGS))
        card = roughcut.card_argv(Path("ffmpeg"), "credits.ass", 9, "libopenh264", Path("card.mp4"))
        self.assertEqual(card[card.index("-vf") + 1], f"subtitles=credits.ass,format=yuv420p,{graphics.SET_BT709},setsar=1")
        self.assertEqual(card[card.index("-colorspace"):card.index("-colorspace") + 6], list(graphics.BT709_TAGS))
        # The footage conversion of #1084 is the same text, so BT.601 slices keep their receipts.
        self.assertEqual(roughcut.TO_BT709, "scale=in_color_matrix=bt601:out_color_matrix=bt709,"
                                            "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709")

    def test_render_converts_only_the_bt601_source(self):
        with TemporaryDirectory() as temp:
            run, spec, _plan = _project(Path(temp))
            graphs = {}

            def runner(argv, cwd, cancelled):
                if "-filter_complex" in argv:
                    graphs[Path(argv[argv.index("-i") + 1]).name] = argv
                Path(cwd, argv[-1]).write_bytes(b"mp4")  # an absolute path wherever FFmpeg runs
            matrices = {"a.mp4": "bt601", "b.mp4": "bt709"}
            result = roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: roughcut.Display(1920, 1080, matrices[video.name]),
                                  ffmpeg_runner=runner)
            self.assertEqual(result["state"], "COMPLETED", result)
            self.assertIn(roughcut.TO_BT709, graphs["a.mp4"][graphs["a.mp4"].index("-filter_complex") + 1])
            self.assertIn("-colorspace", graphs["a.mp4"])
            self.assertNotIn("color_matrix", graphs["b.mp4"][graphs["b.mp4"].index("-filter_complex") + 1])
            self.assertNotIn("-colorspace", graphs["b.mp4"])


class MatcherInterleaveTests(unittest.TestCase):
    def test_uncited_footage_alternates_sources(self):
        sources = [matcher.Source("src_01", 100.0, tuple(float(t) for t in range(4, 100, 4))),
                   matcher.Source("src_02", 100.0, tuple(float(t) for t in range(4, 100, 4)))]
        scene = matcher.Scene("sc_001", 0.0, 24.0, (matcher.Ref("src_01", 40, 44),))
        pieces = matcher.plan([scene], sources)[0][1]
        uncited = [piece for piece in pieces if piece.tier >= matcher.SAME_SOURCES]
        self.assertTrue(uncited)
        for previous, piece in zip(pieces, pieces[1:]):
            if piece.tier >= matcher.SAME_SOURCES:
                self.assertNotEqual(piece.source_id, previous.source_id)


def _project(base: Path, *, card: bool = False) -> tuple[Path, object, dict]:
    run = make_run(base)
    value = json.loads(spec_path(run).read_text(encoding="utf-8"))
    value["burn_end_credits"] = card
    write_json(spec_path(run), value)
    spec = load_spec(spec_path(run))
    draft = {"chapters": [{"chapter_type": "HOOK", "scenes": [{"scene_id": "sc_001", "narration_text": "The dam rises.", "matched_source_refs": []}]}]}
    from engine.dubflow.docu import context
    context.build_all(run, spec, lambda path: 20_000)
    checked = script.check(draft, spec, script.load_contexts(run, spec))
    write_json(run / "documentary_script.json", checked)
    write_json(run / "master_audio_timeline.json", {"script_sha256": checked["script_sha256"], "duration": 6.0,
                                                    "chapters": [{"chapter_type": "HOOK", "start": 0.0}], "scenes": []})
    timeline_hash = roughcut._sha256(run / "master_audio_timeline.json")
    plan = {"script_sha256": checked["script_sha256"], "timeline_sha256": timeline_hash, "duration": 6.0,
            "sources": [{"id": "src_01", "framing": {"zoom": 1.0, "shift": 0.0, "letterbox": 0.0, "clear": True}},
                        {"id": "src_02", "framing": {"zoom": 1.08, "shift": 0.0, "letterbox": 0.0, "clear": True}}],
            "scenes": [{"scene_id": "sc_001", "slices": [{"source_id": "src_01", "start": 1.0, "end": 4.0, "at": 0.0},
                                                         {"source_id": "src_02", "start": 2.0, "end": 5.0, "at": 3.0}]}]}
    write_json(run / "visual_plan.json", plan)
    with wave.open(str(run / "narration.wav"), "wb") as handle:
        handle.setnchannels(1); handle.setsampwidth(2); handle.setframerate(48000)
        handle.writeframes(b"\x00\x00" * 48000 * 6)
    return run, spec, plan


class RunTests(unittest.TestCase):
    def test_render_with_receipts_fallback_and_freshness(self):
        with TemporaryDirectory() as temp:
            run, spec, plan = _project(Path(temp), card=True)
            calls = []

            def runner(argv, cwd, cancelled):
                calls.append(argv)
                if "libopenh264" in argv:
                    raise ProductError("Render video thất bại: no OpenH264")
                Path(cwd, argv[-1]).write_bytes(b"mp4")  # an absolute path wherever FFmpeg runs
            result = roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: (1920, 1080), ffmpeg_runner=runner)
            self.assertEqual(result["state"], "COMPLETED", result)
            self.assertTrue((run / "documentary.mp4").is_file())
            self.assertEqual((run / ".dubflow-work/render/concat.txt").read_text(encoding="utf-8"),
                             "file 'slice-0001.mp4'\nfile 'slice-0002.mp4'\nfile 'card.mp4'\n")
            self.assertEqual(result["duration"], 6.0 + roughcut.END_CARD)
            self.assertEqual(json.loads((run / "source_credit.json").read_text(encoding="utf-8"))["sources"][0]["source_id"], "src_01")
            self.assertIn("0:00 The Hook", (run / "description.txt").read_text(encoding="utf-8"))
            frames = [argv[argv.index("-frames:v") + 1] for argv in calls if "-frames:v" in argv and "h264_mf" in argv]
            self.assertEqual(frames[:2], ["90", "90"])
            # The film's quality on every slice and the card: 20 Mb/s on Media Foundation (#1075), not 8.
            encoded = [argv for argv in calls if "-frames:v" in argv and "h264_mf" in argv]
            self.assertEqual(len(encoded), 3)
            for argv in encoded:
                self.assertEqual(argv[argv.index("-b:v") + 1], "20000000")
            # One lossy step: the join and the mux copy the picture.
            self.assertEqual(calls[-1][calls[-1].index("-c:v") + 1], "copy")
            # Again: every slice is reused; only the card and the mux run.
            calls.clear()
            roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: (1920, 1080), ffmpeg_runner=runner)
            self.assertFalse(any(any(str(arg).startswith("slice-") for arg in argv) for argv in calls if "-ss" in argv))
            # A plan older than the narration is refused.
            write_json(run / "master_audio_timeline.json", {"script_sha256": "x", "duration": 7.0, "scenes": []})
            stale = roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: (1920, 1080), ffmpeg_runner=runner)
            self.assertEqual(stale["state"], "FAILED")
            self.assertIn("cũ", stale["message"])

    def test_the_film_probes_the_encoders_and_encodes_at_quick_sync_film_quality(self):
        # MCP's render_rough_cut passes no encoders: the render itself asks which ones work (#1075).
        from engine.dubflow.media import encoders as h264
        with TemporaryDirectory() as temp:
            run, spec, plan = _project(Path(temp))
            calls = []

            def fake(argv, cwd, cancelled):
                calls.append(argv)
                Path(cwd, argv[-1]).write_bytes(b"mp4")  # an absolute path wherever FFmpeg runs
            with mock.patch.object(roughcut, "run_ffmpeg", fake), \
                    mock.patch.object(h264, "h264_encoders", return_value=("h264_qsv", "libopenh264", "h264_mf")) as chosen:
                result = roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: (1920, 1080), ffmpeg_runner=fake)
            self.assertEqual(result["state"], "COMPLETED", result)
            chosen.assert_called_once_with(Path("ffmpeg"))
            slices = [argv for argv in calls if "-frames:v" in argv]
            self.assertEqual(len(slices), 2)
            for argv in slices:
                self.assertEqual(argv[argv.index("-c:v"):argv.index("-c:v") + 10], h264.film_args("h264_qsv"))
                self.assertEqual([argv[i + 1] for i, item in enumerate(argv) if item == "-pix_fmt"], ["nv12"])
            receipt = json.loads((run / ".dubflow-work/render/slice-0001.json").read_text(encoding="utf-8"))
            self.assertEqual((receipt["encoder"], receipt["key"]["recipe"]), ("h264_qsv", "docu-roughcut-v9"))

    def test_number_cards_captions_and_music_are_in_the_rough_cut(self):
        # 2026-11-04 test: the draft had only B-roll and the voice; the script's cards were editor-only.
        from engine.dubflow.docu import overlays
        with TemporaryDirectory() as temp:
            run, spec, plan = _project(Path(temp))
            draft = json.loads((run / "documentary_script.json").read_text(encoding="utf-8"))
            draft["chapters"][0]["scenes"][0]["on_screen_graphic"] = {"type": "METRIC_CALLOUT", "title": "Pigs a year", "value": "1.2 million", "subtext": "two towers"}
            write_json(run / "documentary_script.json", draft)
            timeline = json.loads((run / "master_audio_timeline.json").read_text(encoding="utf-8"))
            timeline["scenes"] = [{"scene_id": "sc_001", "start": 0.0, "end": 5.5, "slot_end": 6.0}]
            write_json(run / "master_audio_timeline.json", timeline)
            plan["timeline_sha256"] = roughcut._sha256(run / "master_audio_timeline.json")
            write_json(run / "visual_plan.json", plan)
            (run / "captions_en.srt").write_text("1\n00:00:00,000 --> 00:00:02,500\nThe dam rises.\n", encoding="utf-8")
            overlays.save_options(run, captions=True)
            calls = []

            def runner(argv, cwd, cancelled):
                calls.append(argv)
                Path(cwd, Path(argv[-1]).name).write_bytes(b"data")
            result = roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: (1920, 1080), ffmpeg_runner=runner)
            self.assertEqual(result["state"], "COMPLETED", result)
            self.assertEqual(result["overlays"], {"graphics": True, "captions": True, "music": "generated", "music_path": None, "sfx": True, "mix": "auto",
                                                 "caption_size": "normal"})
            work = run / ".dubflow-work" / "render"
            first, second = (work / "slice-0001.ass").read_text(encoding="utf-8"), (work / "slice-0002.ass").read_text(encoding="utf-8")
            # The hook's first number is a hero callout (#548): it slides in on slice 1 (0.6 s) and fades out on
            # slice 2 at the scene's end, without sliding in again at the cut; the caption is on slice 1 only.
            self.assertIn("Dialogue: 1,0:00:00.60,0:00:03.00,HeroValue,,0,0,0,,{\\move(80,516,170,516,0,350)\\fad(250,0)}1.2 million", first)
            self.assertIn("HeroValue,,0,0,0,,{\\pos(170,516)\\fad(0,250)}1.2 million", second)
            self.assertIn("Accent,,0,0,0,,{\\move(46,466,136,466,0,350)\\fad(250,0)}{\\p1}m 0 0 l 8 0 8 246", first)
            self.assertIn("Caption,,0,0,0,,{\\fad(250,250)}The dam rises.", first)
            self.assertNotIn("The dam rises.", second)
            bed = next(argv for argv in calls if any("aevalsrc" in str(arg) for arg in argv))
            self.assertTrue(str(bed[-1]).endswith("bed.partial.wav"))
            mux = calls[-1]
            self.assertIn("[audio]", mux)
            self.assertIn("sidechaincompress", mux[mux.index("-filter_complex") + 1])
            # Off: no bed, the voice alone; no cards, no .ass for these slices.
            overlays.save_options(run, graphics=False, captions=False, music="none")
            calls.clear()
            roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: (1920, 1080), ffmpeg_runner=runner)
            self.assertFalse(any(any("aevalsrc" in str(arg) for arg in argv) for argv in calls))
            self.assertIn("1:a:0", calls[-1])

    def test_render_options_are_checked(self):
        from engine.dubflow.docu import overlays
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            self.assertEqual(overlays.load_options(run), overlays.DEFAULTS)
            with self.assertRaises(DocuError):
                overlays.save_options(run, music="file")
            with self.assertRaises(DocuError):
                overlays.save_options(run, music_path=str(Path(temp) / "missing.mp3"))
            with self.assertRaises(DocuError):
                overlays.save_options(run, graphics="yes")
            song = Path(temp) / "song.mp3"
            song.write_bytes(b"id3")
            self.assertEqual(overlays.save_options(run, music_path=str(song))["music"], "file")
            argv = overlays.file_bed_argv(Path("ffmpeg"), song, 120.0, Path(temp) / "bed.wav")
            self.assertEqual(argv[argv.index("-stream_loop") + 1], "-1")
            self.assertIn("afade=t=out:st=116.000", argv[argv.index("-filter_complex") + 1])

    def test_mood_beds_follow_the_chapters(self):
        from engine.dubflow.docu import overlays
        script_value = {"chapters": [{"chapter_type": "HOOK", "recommended_bgm_mood": "cinematic_tension_drone"},
                                     {"chapter_type": "PROBLEM", "recommended_bgm_mood": "dark_suspense"}]}
        timeline = {"chapters": [{"chapter_type": "HOOK", "start": 0.4, "slot_end": 20.0}, {"chapter_type": "PROBLEM", "start": 20.0, "slot_end": 60.0}]}
        spans = overlays.chapter_moods(script_value, timeline, 66.0)
        self.assertEqual(spans, [("cinematic_tension_drone", 0.0, 20.0), ("dark_suspense", 20.0, 66.0)])
        argv = overlays.bed_argv(Path("ffmpeg"), spans, 66.0, Path("bed.wav"))
        graph = argv[argv.index("-filter_complex") + 1]
        self.assertIn("adelay=20000:all=1", graph)
        self.assertIn("loudnorm=I=-20", graph)
        self.assertNotEqual(overlays.mood_expression("curious_pulse"), overlays.mood_expression("dark_suspense"))
        self.assertEqual(overlays.chapter_moods({"chapters": []}, {"chapters": []}, 10.0), [("reflective_ambient", 0.0, 10.0)])

    def test_a_slice_label_is_drawn_on_that_slice_only(self):
        with TemporaryDirectory() as temp:
            run, spec, plan = _project(Path(temp))
            write_json(run / ".dubflow-work" / roughcut.LABELS, {"schema_version": 1, "labels": [
                {"id": "l001", "scene_id": "sc_001", "text": "Control room", "x": 0.5, "y": 0.8, "w": 0.3, "clip_index": 1},
                {"id": "l002", "scene_id": "sc_001", "text": "Ezhou", "x": 0.5, "y": 0.2, "w": 0.3}]})
            graphs = []

            def runner(argv, cwd, cancelled):
                if "-filter_complex" in argv:
                    graphs.append(argv[argv.index("-filter_complex") + 1])
                Path(cwd, argv[-1]).write_bytes(b"mp4")  # an absolute path wherever FFmpeg runs
            self.assertEqual(roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: (1920, 1080), ffmpeg_runner=runner)["state"], "COMPLETED")
            work = run / ".dubflow-work" / "render"
            first, second = (work / "slice-0001.ass").read_text(encoding="utf-8"), (work / "slice-0002.ass").read_text(encoding="utf-8")
            self.assertNotIn("Control room", first)
            self.assertIn("Control room", second)
            self.assertIn("Ezhou", first)
            self.assertIn("Ezhou", second)

    @unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe not available")
    def test_real_render_is_frame_exact(self):
        with TemporaryDirectory() as temp:
            run, spec, plan = _project(Path(temp))
            for name in ("a.mp4", "b.mp4"):
                subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=8",
                                "-pix_fmt", "yuv420p", str(Path(temp) / name)], check=True, capture_output=True)
            result = roughcut.run(run, spec, ffmpeg=Path(FFMPEG), probe=lambda video: roughcut.probe_display(Path(FFPROBE), video),
                                  encoders=("libopenh264", "h264_mf", "libx264", "mpeg4"))
            self.assertEqual(result["state"], "COMPLETED", result)
            probe = json.loads(subprocess.run([FFPROBE, "-v", "error", "-count_frames", "-show_entries", "stream=codec_type,width,height,nb_read_frames",
                                               "-of", "json", str(run / "documentary.mp4")], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout)
            video = next(stream for stream in probe["streams"] if stream["codec_type"] == "video")
            self.assertEqual((video["width"], video["height"]), (1920, 1080))
            self.assertEqual(int(video["nb_read_frames"]), 180)
            self.assertTrue(any(stream["codec_type"] == "audio" for stream in probe["streams"]))


    @unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe not available")
    def test_real_render_of_a_bt601_source_is_bt709(self):
        names = subprocess.run([FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
        encoder = next((name for name in ("libx264", "libopenh264") if f" {name} " in names), None)
        if encoder is None:
            self.skipTest("needs an H.264 encoder that writes colour tags (libx264 or libopenh264)")
        with TemporaryDirectory() as temp:
            run, spec, _plan = _project(Path(temp))
            # The same two colour fields in both sources: a.mp4 coded and tagged BT.601 like archival SD footage,
            # b.mp4 BT.709. The film shows a.mp4 for 0-3 s, then b.mp4.
            for name, matrix, space in (("a.mp4", "bt601", "smpte170m"), ("b.mp4", "bt709", "bt709")):
                graph = (f"color=c=0xC83C28:s=320x360:r=25:d=8,format=rgb24[left];color=c=0x28A0C8:s=320x360:r=25:d=8,format=rgb24[right];"
                         f"[left][right]hstack,scale=out_color_matrix={matrix}:out_range=tv,format=yuv420p,"
                         f"setparams=colorspace={space}:color_primaries={space}:color_trc={space}[v]")
                subprocess.run([FFMPEG, "-v", "error", "-y", "-filter_complex", graph, "-map", "[v]", "-c:v", encoder,
                                "-colorspace", space, "-color_primaries", space, "-color_trc", space, str(Path(temp) / name)],
                               check=True, capture_output=True)
            self.assertEqual(roughcut.probe_display(Path(FFPROBE), Path(temp) / "a.mp4"), (640, 360, "bt601"))
            self.assertEqual(roughcut.probe_display(Path(FFPROBE), Path(temp) / "b.mp4").matrix, "bt709")
            result = roughcut.run(run, spec, ffmpeg=Path(FFMPEG), probe=lambda video: roughcut.probe_display(Path(FFPROBE), video),
                                  encoders=(encoder,))
            self.assertEqual(result["state"], "COMPLETED", result)
            film = run / "documentary.mp4"
            frames = json.loads(subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=color_space",
                                                "-of", "json", str(film)], capture_output=True, text=True, check=True).stdout)["frames"]
            self.assertEqual(len(frames), 180)
            self.assertEqual({frame.get("color_space") for frame in frames}, {"bt709"})

            def fields(at: float) -> list[tuple[int, ...]]:
                """The left and right colour fields at ``at`` s, read as BT.709 like a player that reads one matrix."""
                raw = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{at}", "-i", str(film), "-frames:v", "1", "-vf",
                                      "scale=in_color_matrix=bt709:in_range=tv,format=rgb24", "-f", "rawvideo", "-"],
                                     capture_output=True, check=True).stdout
                return [tuple(raw[(540 * 1920 + x) * 3:(540 * 1920 + x) * 3 + 3]) for x in (480, 1440)]
            # Through the same look, the BT.601 source shows the colours the BT.709 one does (unconverted it was 14+ off).
            for archival, modern in zip(fields(1.5), fields(4.5)):
                for a, b in zip(archival, modern):
                    self.assertLessEqual(abs(a - b), 6, (fields(1.5), fields(4.5)))

    @unittest.skipUnless(FFMPEG and FFPROBE and NUMPY, "ffmpeg/ffprobe or numpy not available")
    def test_real_generated_slice_and_card_are_bt709(self):
        encoder = tagging_h264(FFMPEG)
        if encoder is None:
            self.skipTest("needs an H.264 encoder that writes colour tags (libx264 or libopenh264)")
        with TemporaryDirectory() as temp:
            work = Path(temp)
            # A drawn picture of two saturated fields at the map's drawing size, through the generated slices' encode.
            picture = np.zeros((540, 960, 3), dtype=np.uint8)
            picture[:, :480], picture[:, 480:] = (200, 60, 40), (40, 160, 200)
            argv = graphics.encode_argv(Path(FFMPEG), 30, encoder, work / "slice.mp4", size=(960, 540))
            graphics.pipe_runner(graphics.frames_of(lambda index: picture, 30))(argv, work, lambda: False)
            self.assertEqual(frame_spaces(FFPROBE, work / "slice.mp4"), {"bt709"})
            # Read as BT.709, the fields keep their RGB (coded BT.601 they came back as (212, 72, 36) and (28, 150, 202)).
            for shown, drawn in zip(read_bt709(FFMPEG, work / "slice.mp4", 0.5, [(480, 540), (1440, 540)]), ((200, 60, 40), (40, 160, 200))):
                for a, b in zip(shown, drawn):
                    self.assertLessEqual(abs(a - b), 3, (shown, drawn))
            (work / "credits.ass").write_text("\n".join([
                "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1920", "PlayResY: 1080", "", "[V4+ Styles]",
                "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, "
                "Alignment, MarginL, MarginR, MarginV",
                "Style: Title,Arial,64,&H00FFFFFF,&H00000000,&H00000000,1,0,1,0,0,8,120,120,300", "", "[Events]",
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
                "Dialogue: 0,0:00:00.00,0:00:01.00,Title,,0,0,0,,Credits", ""]), encoding="utf-8")
            subprocess.run(roughcut.card_argv(Path(FFMPEG), "credits.ass", 30, encoder, work / "card.mp4"), cwd=work, check=True,
                           capture_output=True)
            self.assertEqual(frame_spaces(FFPROBE, work / "card.mp4"), {"bt709"})
            self.assertEqual(read_bt709(FFMPEG, work / "card.mp4", 0.5, [(40, 1040)]), [(0, 0, 0)])


if __name__ == "__main__":
    unittest.main()
