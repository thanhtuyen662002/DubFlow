"""Product videos: script splitting, captions, the template, segments and the job."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
import unittest
import wave

from engine.dubflow.product import job, layout, render, script

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")
DESKTOP_LAYOUT = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "src" / "features" / "product" / "layout.json"


class ScriptTests(unittest.TestCase):
    def test_sentences_split_at_punctuation_and_bound_their_length(self):
        text = "Chào cả nhà!  Hôm nay mình giới thiệu nồi chiên.\n\n…\n" + "Dùng rất tiện, " * 20 + "giá tốt."
        spoken = script.sentences(text)
        self.assertEqual(spoken[:2], ["Chào cả nhà!", "Hôm nay mình giới thiệu nồi chiên."])
        self.assertTrue(all(0 < len(item) <= script.MAX_SPOKEN_CHARS for item in spoken))
        self.assertEqual(" ".join(spoken[2:]).split(), ("Dùng rất tiện, " * 20 + "giá tốt.").split())

    def test_a_long_word_run_is_wrapped_between_words(self):
        words = "một " * 80
        spoken = script.sentences(words)
        self.assertTrue(all(len(item) <= script.MAX_SPOKEN_CHARS for item in spoken))
        self.assertEqual(" ".join(spoken).split(), words.split())

    def test_captions_follow_speech_and_share_long_sentences_by_length(self):
        long = "Nồi chiên không dầu dung tích lớn, nấu được cho cả gia đình bốn người ăn"
        captions, total = script.captions([("Xin chào.", 1000), (long, 3000)])
        self.assertEqual(captions[0], script.Caption(script.LEAD_MS, script.LEAD_MS + 1000, "Xin chào."))
        second = script.LEAD_MS + 1000 + script.GAP_MS
        rest = captions[1:]
        self.assertGreater(len(rest), 1)
        self.assertTrue(all(len(item.text) <= script.MAX_CAPTION_CHARS for item in rest))
        self.assertEqual((rest[0].start_ms, rest[-1].end_ms), (second, second + 3000))
        self.assertTrue(all(a.end_ms == b.start_ms for a, b in zip(rest, rest[1:])))
        self.assertEqual(total, second + 3000 + script.TAIL_MS)


class LayoutTests(unittest.TestCase):
    def test_template_places_name_price_and_captions_without_user_overrides(self):
        captions = [script.Caption(300, 1500, "Giá chỉ {\\b1}hôm nay")]
        document = layout.ass_document("Nồi chiên {X}", "299.000đ", captions, 2500)
        self.assertIn("PlayResX: 1080\nPlayResY: 1920", document)
        self.assertIn("Title,,0,0,0,,{\\an8\\pos(540,1244)}Nồi chiên (X)", document)
        self.assertIn("Price,,0,0,0,,{\\an2\\pos(540,1850)}299.000đ", document)
        self.assertIn("Dialogue: 1,0:00:00.30,0:00:01.50,Caption,,0,0,0,,{\\an5\\pos(540,1560)}Giá chỉ (/b1)hôm nay", document)

    def test_a_custom_background_outlines_the_name_and_captions(self):
        plain = layout.ass_document("Nồi", "", [], 1000)
        outlined = layout.ass_document("Nồi", "", [], 1000, outlined=True)
        self.assertIn("Style: Caption,Arial,66,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,0,3,5,", plain)
        self.assertIn("Style: Caption,Arial,66,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,4,2,5,", outlined)
        self.assertIn("Style: Title,Arial,60,&H0000D4FF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,3,2,8,", outlined)

    def test_full_screen_puts_boxed_text_over_the_media(self):
        captions = [script.Caption(300, 1500, "Giá tốt")]
        document = layout.ass_document("Nồi chiên", "299.000đ", captions, 2500, template="toan-man-hinh")
        self.assertNotIn(",Strip,", document)
        self.assertIn("Title,,0,0,0,,{\\an8\\pos(540,90)}Nồi chiên", document)
        self.assertIn("Caption,,0,0,0,,{\\an2\\pos(540,1660)}Giá tốt", document)
        self.assertIn("Style: Caption,Arial,64,&H00FFFFFF,&H000000FF,&H60000000,&H00000000,-1,0,0,0,100,100,0,0,3,14,", document)
        self.assertEqual((layout.media_height("toan-man-hinh"), layout.media_height("ban-tin")), (1920, 1200))

    def test_empty_name_and_price_are_left_out(self):
        document = layout.ass_document(" ", "", [], 1000)
        self.assertNotIn(",Title,", document)
        self.assertNotIn(",Price,", document)

    def test_text_only_shows_the_name_a_card_per_highlight_and_the_price(self):
        captions = [script.Caption(300, 1500, "Giá tốt")]
        document = layout.ass_document("Nồi chiên {5L}", "299.000đ", captions, 9000, template="chi-chu",
                                       features=["Chiên không dầu", " ", "Hẹn giờ 60 phút", "Dễ rửa"])
        self.assertIn("Style: Card,Arial,76,&H00FFFFFF,", document)
        self.assertIn("Title,,0,0,0,,{\\an8\\move(540,190,540,230,0,400)\\fad(400,0)}Nồi chiên (5L)", document)
        cards = [line for line in document.splitlines() if ",Card,," in line]
        self.assertEqual(len(cards), 3)
        self.assertIn("Dialogue: 3,0:00:00.00,0:00:03.00,Card,,0,0,0,,{\\an5\\move(600,840,540,840,0,300)\\fad(250,200)}Chiên không dầu", cards[0])
        self.assertTrue(cards[2].startswith("Dialogue: 3,0:00:06.00,0:00:09.00,Card,"))
        self.assertIn("}3/3", document)
        self.assertIn("Price,,0,0,0,,{\\an5\\pos(540,1300)\\fad(300,0)", document)
        self.assertIn("Caption,,0,0,0,,{\\an5\\pos(540,1580)}Giá tốt", document)
        self.assertNotIn("\\1a&HA0&", document, "no scrim without a background")
        self.assertIn("\\1a&HA0&", layout.ass_document("a", "", [], 1000, template="chi-chu", outlined=True))

    def test_text_only_without_highlights_makes_the_name_the_card(self):
        document = layout.ass_document("Nồi chiên", "", [], 4000, template="chi-chu")
        self.assertNotIn(",Title,,", document)
        self.assertIn("}Nồi chiên", [line for line in document.splitlines() if ",Card,," in line][0])
        self.assertNotIn(",Counter,,", document, "one card needs no counter")
        self.assertNotIn(",Card,,", layout.ass_document("", "", [], 4000, template="chi-chu"))

    def test_cards_share_the_video_and_short_videos_show_fewer(self):
        self.assertEqual(layout.card_times(3, 9000), [(0, 3000), (3000, 6000), (6000, 9000)])
        self.assertEqual(len(layout.card_times(8, 5000)), 5000 // layout.MIN_CARD_MS)
        self.assertEqual(layout.card_times(2, 1000), [(0, 1000)])
        self.assertEqual(layout.card_times(0, 9000), [])
        self.assertEqual(layout.media_height("chi-chu"), 0)

    def test_the_desktop_preview_draws_the_engine_layout(self):
        # Regenerate with: python -m engine.dubflow.product.layout > apps/desktop/src/features/product/layout.json
        self.assertEqual(json.loads(DESKTOP_LAYOUT.read_text(encoding="utf-8")), json.loads(json.dumps(layout.preview_layout())))
        preview = layout.preview_layout()["templates"]
        self.assertEqual((preview["ban-tin"]["title"]["y"], preview["ban-tin"]["caption"]["y"], preview["ban-tin"]["price"]["y"]), (1244, 1560, 1850))
        self.assertEqual(preview["ban-tin"]["price"]["box"], {"colour": "#D81C1C", "opacity": 1.0, "pad": 16})
        self.assertEqual(preview["toan-man-hinh"]["caption"]["box"]["opacity"], round(1 - 0x60 / 255, 3))

    def test_srt_numbers_and_times_each_caption(self):
        text = layout.srt_document([script.Caption(0, 1234, "a"), script.Caption(1234, 61000, "b")])
        self.assertEqual(text, "1\n00:00:00,000 --> 00:00:01,234\na\n\n2\n00:00:01,234 --> 00:01:01,000\nb\n")


class RenderTests(unittest.TestCase):
    def test_plan_cycles_visuals_in_order_and_continues_clips(self):
        photo, clip = render.Visual(Path("C:/a.jpg")), render.Visual(Path("C:/b.mp4"), 7000)
        segments = render.plan([photo, clip], 21000)
        self.assertEqual(len(segments), math.ceil(21000 / render.MAX_SEGMENT_MS))
        self.assertEqual([item.visual for item in segments], [photo, clip, photo, clip, photo])
        self.assertEqual(sum(item.duration_ms for item in segments), 21000)
        self.assertTrue(all(item.duration_ms <= render.MAX_SEGMENT_MS for item in segments))
        clips = [item for item in segments if item.visual is clip]
        self.assertEqual([item.offset_ms for item in clips], [0, 0])  # 4200 + 4200 passes the clip's end
        self.assertEqual(render.plan([render.Visual(Path("C:/c.mp4"), 10000)], 9000)[1].offset_ms, 4500)

    def test_every_visual_is_shown_even_when_the_video_is_short(self):
        visuals = [render.Visual(Path(f"C:/{index}.png")) for index in range(4)]
        self.assertEqual(len(render.plan(visuals, 3000)), 4)

    def test_command_maps_video_and_mixed_audio(self):
        segments = render.plan([render.Visual(Path("C:/a.jpg")), render.Visual(Path("C:/b.mp4"), 9000)], 8000)
        sound = render.sound_argv(Path("ffmpeg.exe"), segments, Path("n.wav"), Path("m.mp3"), 0.2, 8000, Path("s.wav"))
        mix = sound[sound.index("-filter_complex") + 1]
        self.assertIn("volume=0.20", mix)
        self.assertIn("amix=inputs=2:duration=first", mix)
        self.assertEqual(sound[sound.index("-t", sound.index("-filter_complex")) + 1], "8.000")
        self.assertEqual(sound[-5:], ["-c:a", "pcm_f32le", "-f", "wav", "s.wav"])
        argv = render.picture_argv(Path("ffmpeg.exe"), segments, Path("s.wav"), 8000, Path("out.mp4"))
        graph = argv[argv.index("-filter_complex") + 1]
        self.assertIn("concat=n=2:v=1:a=0[media]", graph)
        self.assertIn("subtitles=captions.ass[video]", graph)
        self.assertEqual(argv[argv.index("-map") + 1:argv.index("-map") + 4], ["[video]", "-map", "2:a"])
        self.assertEqual(argv[argv.index("-t", argv.index("-filter_complex")) + 1], "8.000")
        self.assertEqual(argv[-1], "out.mp4")

    def test_tall_backgrounds_fill_the_frame_and_others_the_panel(self):
        for size, full in (((1080, 1920), True), ((1080, 720), False), ((1000, 1000), False), ((1200, 1600), True), ((720, 1280), True)):
            with self.subTest(size=size):
                self.assertEqual(render.background(Path("C:/bg.png"), *size).full_frame, full)
        with self.assertRaises(ValueError):
            render.background(Path("C:/bg.png"), 0, 10)

    def test_background_sits_under_the_media_after_the_audio_inputs(self):
        segments = render.plan([render.Visual(Path("C:/a.jpg"))], 4000)
        for backdrop, scale, place in ((render.Background(Path("C:/bg.png"), False), "scale=1080:720:", "overlay=0:1200[base]"),
                                       (render.Background(Path("C:/bg.png"), True), "scale=1080:1920:", "overlay=0:0[base]")):
            with self.subTest(full=backdrop.full_frame):
                argv = render.picture_argv(Path("ffmpeg.exe"), segments, Path("s.wav"), 4000, Path("out.mp4"), backdrop=backdrop)
                graph = argv[argv.index("-filter_complex") + 1]
                inputs = [argv[index + 1] for index, value in enumerate(argv) if value == "-i"]
                self.assertEqual(inputs, [str(Path("C:/a.jpg")), "s.wav", str(Path("C:/bg.png"))])
                self.assertIn(f"[2:v]{scale}", graph)
                self.assertIn(place, graph)
                self.assertIn("[base][media]overlay=0:0", graph)
        plain = render.picture_argv(Path("ffmpeg.exe"), segments, Path("s.wav"), 4000, Path("out.mp4"))
        self.assertIn("[panel]null[base]", plain[plain.index("-filter_complex") + 1])

    def test_the_focus_picks_the_part_of_the_background_kept(self):
        segments = render.plan([render.Visual(Path("C:/a.jpg"))], 4000)
        backdrop = render.background(Path("C:/bg.png"), 1080, 720, (0.25, 1.0))
        graph = render.picture_argv(Path("ffmpeg.exe"), segments, Path("s.wav"), 4000, Path("out.mp4"), backdrop=backdrop)
        graph = graph[graph.index("-filter_complex") + 1]
        self.assertIn("crop=1080:720:x='(iw-1080)*0.2500':y='(ih-720)*1.0000'", graph)

    def test_text_only_has_no_media_inputs_and_draws_a_gradient(self):
        argv = render.picture_argv(Path("ffmpeg.exe"), [], Path("s.wav"), 4000, Path("out.mp4"), media_height=0)
        graph = argv[argv.index("-filter_complex") + 1]
        self.assertEqual([argv[index + 1] for index, value in enumerate(argv) if value == "-i"], ["s.wav"])
        self.assertIn("geq=r='20+(-6)*Y/(H-1)'", graph)
        self.assertIn("[base]subtitles=captions.ass[video]", graph)
        self.assertIn("0:a", argv)
        self.assertNotIn("[media]", graph)
        sound = render.sound_argv(Path("ffmpeg.exe"), [], Path("n.wav"), Path("m.mp3"), 0.2, 4000, Path("s.wav"))
        self.assertEqual([sound[index + 1] for index, value in enumerate(sound) if value == "-i"], ["n.wav", "m.mp3"])
        self.assertIn("[0:a]aformat", sound[sound.index("-filter_complex") + 1])
        framed = render.picture_argv(Path("ffmpeg.exe"), [], Path("s.wav"), 4000, Path("out.mp4"), media_height=0,
                                     backdrop=render.Background(Path("C:/bg.png"), True, (0.5, 0.0)))
        graph = framed[framed.index("-filter_complex") + 1]
        self.assertIn("[1:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920:x='(iw-1080)*0.5000':y='(ih-1920)*0.0000'", graph)
        self.assertIn("[panel][backdrop]overlay=0:0[base]", graph)

    def test_full_screen_media_fills_the_frame(self):
        segments = render.plan([render.Visual(Path("C:/a.jpg")), render.Visual(Path("C:/b.mp4"), 9000)], 8000)
        graph = render.picture_argv(Path("ffmpeg.exe"), segments, Path("s.wav"), 8000, Path("out.mp4"), media_height=1920)
        graph = graph[graph.index("-filter_complex") + 1]
        self.assertIn("crop=1080:1920:x=", graph)
        self.assertIn("scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920", graph)

    def test_narration_holds_silence_and_speech(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "n.wav"
            render.write_narration(path, [[0.5] * 480, [-2.0] * 960], 48000, lead_ms=10, gap_ms=20, tail_ms=30)
            with wave.open(str(path)) as reader:
                self.assertEqual((reader.getnchannels(), reader.getsampwidth(), reader.getframerate()), (1, 2, 48000))
                self.assertEqual(reader.getnframes(), 480 + 480 + 960 + 960 + 1440)
            self.assertFalse(list(Path(directory).glob("*.partial")))


class FakeSpeaker:
    sample_rate = 48000

    def __init__(self, refuse: str = "") -> None:
        self.spoken: list[str] = []
        self.closed = False
        self.refuse = refuse

    def speak(self, text):
        if self.refuse and self.refuse in text:
            raise RuntimeError("TTS_TEXT_UNSUPPORTED")
        self.spoken.append(text)
        return [0.1] * (480 * len(text))

    def close(self):
        self.closed = True


class JobTests(unittest.TestCase):
    def write_spec(self, root: Path, **changes) -> Path:
        image = root / "a.jpg"
        image.write_bytes(b"jpg")
        value = {"schema_version": 1, "name": "Nồi chiên", "price": "299.000đ", "voice_id": "vi-test",
                 "variants": ["Xin chào. Nồi chiên rất tốt.", "Xin chào. Mua ngay hôm nay."], "visuals": [str(image)]}
        value.update(changes)
        path = root / "spec.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def test_spec_rejects_relative_or_unknown_files_and_empty_scripts(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(job.load_spec(self.write_spec(root)).name, "Nồi chiên")
            for changes in ({"visuals": ["a.jpg"]}, {"visuals": [str(root / "spec.json")]}, {"variants": ["...", "a"]},
                            {"variants": []}, {"music_volume": 2}, {"voice_id": ""}):
                with self.subTest(changes=changes), self.assertRaises(job.ProductError):
                    job.load_spec(self.write_spec(root, **changes))

    def test_each_variant_renders_and_shared_sentences_are_spoken_once(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            spec = job.load_spec(self.write_spec(root))
            speaker, commands = FakeSpeaker(), []

            def ffmpeg(argv, cwd, cancelled):
                commands.append((argv, cwd))
                Path(argv[-1]).write_bytes(b"mp4")
            output = root / "out"
            result = job.run(spec, output, speaker=lambda status: speaker, probe=lambda path: 1000, ffmpeg=Path("ffmpeg"), ffmpeg_runner=ffmpeg)
            self.assertEqual(result["state"], "COMPLETED")
            self.assertEqual(speaker.spoken.count("Xin chào."), 1)
            self.assertTrue(speaker.closed)
            self.assertEqual([video["ok"] for video in result["videos"]], [True, True])
            for number in (1, 2):
                self.assertTrue((output / f"video-{number}.mp4").is_file())
                self.assertTrue((output / f"script-{number}.txt").is_file())
                self.assertIn("Xin chào.", (output / f"captions-{number}.srt").read_text(encoding="utf-8"))
            self.assertEqual(commands[0][1], output / ".dubflow-work")
            # #1164: each video is its sound, mixed on its own, then the picture encoding that sound as it is
            self.assertEqual(len(commands), 4)
            for number, ((sound, _), (picture, _)) in enumerate(zip(commands[::2], commands[1::2]), start=1):
                wav = output / ".dubflow-work" / f"sound-{number}.wav"
                self.assertEqual(sound[-1], str(wav))
                self.assertNotIn("[video]", sound[sound.index("-filter_complex") + 1])
                self.assertEqual(picture[picture.index(str(wav)) - 1], "-i")
                self.assertEqual(picture[-1], str(output / ".dubflow-work" / f"video-{number}.partial.mp4"))
                self.assertFalse(wav.exists(), "the mixed sound is not kept")
            status = json.loads((output / ".dubflow-work" / "status.json").read_text(encoding="utf-8"))
            self.assertEqual((status["state"], status["done"], status["total"]), ("COMPLETED", 2, 2))

    def test_a_background_is_measured_once_and_used_for_every_video(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            background = root / "nen.png"
            background.write_bytes(b"png")
            spec = job.load_spec(self.write_spec(root, background=str(background)))
            measured, commands = [], []

            def ffmpeg(argv, cwd, cancelled):
                commands.append(argv)
                Path(argv[-1]).write_bytes(b"mp4")
            result = job.run(spec, root / "out", speaker=lambda status: FakeSpeaker(), probe=lambda path: 1000,
                             measure=lambda path: measured.append(path) or (1080, 720), ffmpeg=Path("ffmpeg"), ffmpeg_runner=ffmpeg)
            self.assertEqual(result["state"], "COMPLETED")
            self.assertEqual(measured, [background])
            pictures = [argv for argv in commands if argv[-1].endswith(".mp4")]
            self.assertEqual(len(pictures), 2)
            self.assertTrue(all(str(background) in argv for argv in pictures))
            self.assertIn(",1,4,2,5,", (root / "out" / ".dubflow-work" / "captions.ass").read_text(encoding="utf-8"))
            with self.assertRaises(job.ProductError):
                job.load_spec(self.write_spec(root, background=str(root / "spec.json")))

    def test_template_and_speed_are_checked_and_full_screen_skips_the_background(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            spec = job.load_spec(self.write_spec(root))
            self.assertEqual((spec.template, spec.speed), ("ban-tin", 1.0))
            for changes in ({"template": "khac"}, {"speed": 0.9}, {"speed": 1.4}, {"speed": True}):
                with self.subTest(changes=changes), self.assertRaises(job.ProductError):
                    job.load_spec(self.write_spec(root, **changes))
            background = root / "nen.png"
            background.write_bytes(b"png")
            spec = job.load_spec(self.write_spec(root, template="toan-man-hinh", speed=1.2, background=str(background)))
            self.assertEqual(spec.speed, 1.2)
            commands = []

            def ffmpeg(argv, cwd, cancelled):
                commands.append(argv)
                Path(argv[-1]).write_bytes(b"mp4")

            def measure(path):
                raise AssertionError("a full-screen video does not show the background")
            result = job.run(spec, root / "out", speaker=lambda status: FakeSpeaker(), probe=lambda path: 1000, measure=measure,
                             ffmpeg=Path("ffmpeg"), ffmpeg_runner=ffmpeg)
            self.assertEqual(result["state"], "COMPLETED")
            self.assertFalse(any(str(background) in argv for argv in commands))
            self.assertIn("crop=1080:1920", commands[1][commands[1].index("-filter_complex") + 1])

    def test_text_only_needs_no_media_and_fills_the_frame_with_the_background(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            background = root / "nen.jpg"
            background.write_bytes(b"jpg")
            path = self.write_spec(root, template="chi-chu", visuals=[], background=str(background), focus={"x": 0.2, "y": 0.8},
                                   features=["  Chiên   không dầu ", "", "Dễ rửa"])
            spec = job.load_spec(path)
            self.assertEqual((spec.visuals, spec.features, spec.focus), ((), ("Chiên không dầu", "Dễ rửa"), (0.2, 0.8)))
            commands = []

            def ffmpeg(argv, cwd, cancelled):
                commands.append(argv)
                Path(argv[-1]).write_bytes(b"mp4")

            def measure(path):
                raise AssertionError("Chỉ chữ always fills the frame")

            def probe(path):
                raise AssertionError("Chỉ chữ reads no clips")
            result = job.run(spec, root / "out", speaker=lambda status: FakeSpeaker(), probe=probe, measure=measure,
                             ffmpeg=Path("ffmpeg"), ffmpeg_runner=ffmpeg)
            self.assertEqual(result["state"], "COMPLETED", result)
            graph = commands[1][commands[1].index("-filter_complex") + 1]
            self.assertIn("crop=1080:1920:x='(iw-1080)*0.2000':y='(ih-1920)*0.8000'", graph)
            ass = (root / "out" / ".dubflow-work" / "captions.ass").read_text(encoding="utf-8")
            self.assertIn("}Chiên không dầu", ass, "a 1.5 s video has room for one card")
            for changes in ({"template": "ban-tin", "visuals": []}, {"features": ["a"] * 9}, {"features": "a"},
                            {"focus": {"x": 2, "y": 0}}, {"focus": {"x": True, "y": 0}}, {"focus": [0.5, 0.5]}):
                with self.subTest(changes=changes), self.assertRaises(job.ProductError):
                    job.load_spec(self.write_spec(root, **changes))
            self.assertEqual(job.load_spec(self.write_spec(root, template="chi-chu")).visuals, (), "Chỉ chữ ignores media")

    def test_an_unreadable_sentence_fails_only_its_variant(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            spec = job.load_spec(self.write_spec(root))

            def ffmpeg(argv, cwd, cancelled):
                Path(argv[-1]).write_bytes(b"mp4")
            result = job.run(spec, root / "out", speaker=lambda status: FakeSpeaker(refuse="Mua"), probe=lambda path: 1000,
                             ffmpeg=Path("ffmpeg"), ffmpeg_runner=ffmpeg)
            self.assertEqual(result["state"], "COMPLETED")
            self.assertEqual(result["message"], "Đã tạo 1/2 video")
            self.assertFalse(result["videos"][1]["ok"])
            self.assertIn("Mua ngay hôm nay.", result["videos"][1]["message"])

    def test_after_runs_before_the_final_status_and_only_when_videos_were_made(self):
        # #1114: the post package is written before the run shows as finished
        with TemporaryDirectory() as directory:
            root = Path(directory)
            spec = job.load_spec(self.write_spec(root))
            seen = []

            def ffmpeg(argv, cwd, cancelled):
                Path(argv[-1]).write_bytes(b"mp4")
            output = root / "out"

            def after():
                seen.append(json.loads((output / ".dubflow-work" / "status.json").read_text(encoding="utf-8"))["state"])
            result = job.run(spec, output, speaker=lambda status: FakeSpeaker(), probe=lambda path: 1000, ffmpeg=Path("ffmpeg"),
                             ffmpeg_runner=ffmpeg, after=after)
            self.assertEqual((result["state"], seen), ("COMPLETED", ["RUNNING"]))
            seen.clear()

            def broken(status):
                raise job.ProductError("x")
            job.run(spec, root / "other", speaker=broken, probe=lambda path: 1000, ffmpeg=Path("ffmpeg"), after=after)
            self.assertEqual(seen, [])

    def test_a_voice_that_cannot_start_fails_the_batch(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            spec = job.load_spec(self.write_spec(root))

            def broken(status):
                raise job.ProductError("Không khởi động được giọng đọc: TTS_RUNTIME_MISSING")
            result = job.run(spec, root / "out", speaker=broken, probe=lambda path: 1000, ffmpeg=Path("ffmpeg"))
            self.assertEqual((result["state"], result["message"]), ("FAILED", "Không khởi động được giọng đọc: TTS_RUNTIME_MISSING"))


class CancelTests(unittest.TestCase):
    def test_cancel_keeps_finished_videos_and_stops_the_rest(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            spec = job.load_spec(JobTests.write_spec(self, root))
            output = root / "out"
            speaker, renders = FakeSpeaker(), []

            def ffmpeg(argv, cwd, cancelled):
                renders.append(argv[-1])
                Path(argv[-1]).write_bytes(b"mp4")
                (cwd / job.CANCEL_FILE).write_bytes(b"")  # The user presses "Hủy" during the first render.
            result = job.run(spec, output, speaker=lambda status: speaker, probe=lambda path: 1000, ffmpeg=Path("ffmpeg"), ffmpeg_runner=ffmpeg)
            self.assertEqual((result["state"], result["message"]), ("CANCELLED", "Đã hủy."))
            self.assertEqual(len(renders), 1)
            self.assertFalse((output / "video-1.mp4").exists(), "a render finished after the request is discarded")
            self.assertFalse(list((output / ".dubflow-work").glob("*.partial.mp4")))
            self.assertTrue(speaker.closed)

    def test_cancel_between_videos_keeps_the_first(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            spec = job.load_spec(JobTests.write_spec(self, root))
            output = root / "out"

            def ffmpeg(argv, cwd, cancelled):
                Path(argv[-1]).write_bytes(b"mp4")

            class CancelAfterFirst(FakeSpeaker):
                def speak(self, text):
                    if text == "Mua ngay hôm nay.":
                        (output / ".dubflow-work" / job.CANCEL_FILE).write_bytes(b"")
                    return super().speak(text)
            result = job.run(spec, output, speaker=lambda status: CancelAfterFirst(), probe=lambda path: 1000, ffmpeg=Path("ffmpeg"), ffmpeg_runner=ffmpeg)
            self.assertEqual((result["state"], result["message"]), ("CANCELLED", "Đã hủy. Giữ lại 1 video đã xong."))
            self.assertTrue((output / "video-1.mp4").is_file())
            self.assertFalse((output / "video-2.mp4").exists())
            status = json.loads((output / ".dubflow-work" / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["state"], "CANCELLED")

    def test_a_running_render_is_ended_when_cancelled(self):
        with TemporaryDirectory() as directory:
            started = time.monotonic()
            with self.assertRaises(job.Cancelled):
                job.run_ffmpeg([sys.executable, "-c", "import time; time.sleep(60)"], Path(directory),
                               lambda: time.monotonic() - started > 0.5, poll_seconds=0.1)
            self.assertLess(time.monotonic() - started, 20)

    def test_a_failed_render_reports_ffmpeg_errors(self):
        with TemporaryDirectory() as directory:
            with self.assertRaisesRegex(job.ProductError, "bad input"):
                job.run_ffmpeg([sys.executable, "-c", "import sys; sys.stderr.write('bad input'); sys.exit(1)"], Path(directory))


class ReuseTests(unittest.TestCase):
    """Mẫu (#426): a video made again reuses the narration of the same script, voice and speed."""

    def first_run(self, root: Path) -> Path:
        spec_path = JobTests.write_spec(self, root)
        output = root / "DubFlow Output" / "Ban hang - x" / "run-1"
        result = job.run(job.load_spec(spec_path), output, speaker=lambda status: FakeSpeaker(), probe=lambda path: 1000,
                         ffmpeg=Path("ffmpeg"), ffmpeg_runner=self.ffmpeg)
        self.assertEqual(result["state"], "COMPLETED", result)
        # The desktop keeps the request beside the run.
        shutil.copyfile(spec_path, output / ".dubflow-work" / "spec.json")
        return output

    @staticmethod
    def ffmpeg(argv, cwd, cancelled):
        Path(argv[-1]).write_bytes(b"mp4")

    def again(self, root: Path, previous: Path, voice_identity: str | None = None, **changes):
        changes.setdefault("variants", ["Xin chào. Mua ngay hôm nay."])
        spec = job.load_spec(JobTests.write_spec(self, root, reuse_audio_from=str(previous), **changes))
        output = root / "DubFlow Output" / "Ban hang - x" / f"run-{len(list(previous.parent.iterdir())) + 1}"
        spoken = []

        def speaker(status):
            voice = FakeSpeaker()
            spoken.append(voice)
            return voice
        result = job.run(spec, output, speaker=speaker, probe=lambda path: 1000, ffmpeg=Path("ffmpeg"), ffmpeg_runner=self.ffmpeg,
                         voice_identity=voice_identity)
        self.assertEqual(result["state"], "COMPLETED", result)
        return output, result, spoken

    def test_the_same_script_and_voice_reuse_the_narration_without_the_voice_model(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            previous = self.first_run(root)
            self.assertTrue((previous / ".dubflow-work" / "narration-2.json").is_file())
            output, result, spoken = self.again(root, previous, name="Tên mới", template="chi-chu", visuals=[])
            self.assertEqual(spoken, [], "the voice model is not even started")
            self.assertTrue(result["videos"][0]["reused_voice"])
            self.assertEqual((output / ".dubflow-work" / "narration-1.wav").read_bytes(), (previous / ".dubflow-work" / "narration-2.wav").read_bytes())
            self.assertEqual((output / "captions-1.srt").read_text(encoding="utf-8"), (previous / "captions-2.srt").read_text(encoding="utf-8"))
            self.assertEqual(result["videos"][0]["duration_ms"], json.loads((previous / ".dubflow-work" / "status.json").read_text(encoding="utf-8"))["videos"][1]["duration_ms"])
            # The new run records its narration as well, so the next change reuses it again.
            _, again, spoken = self.again(root, output)
            self.assertEqual((spoken, again["videos"][0]["reused_voice"]), ([], True))

    def test_a_changed_script_voice_or_speed_is_spoken_again(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            previous = self.first_run(root)
            for changes in ({"variants": ["Xin chào. Mua ngay hôm nay nhé."]}, {"voice_id": "vi-other"}, {"speed": 1.1}):
                with self.subTest(changes=changes):
                    _, result, spoken = self.again(root, previous, **changes)
                    self.assertEqual(len(spoken), 1)
                    self.assertFalse(result["videos"][0]["reused_voice"])

    def test_a_cloud_voices_narration_is_reused_only_in_that_voice(self):
        """Issue #1147: a run read with the profile's cloud voice keeps VieNeu's voice_id in its request, so only its
        records say which voice spoke; VieNeu never takes that narration for its own, nor the cloud voice VieNeu's."""
        cloud = "vibi:" + "a" * 64
        with TemporaryDirectory() as directory:
            root = Path(directory)
            spec_path = JobTests.write_spec(self, root)
            previous = root / "DubFlow Output" / "Ban hang - x" / "run-1"
            result = job.run(job.load_spec(spec_path), previous, speaker=lambda status: FakeSpeaker(), probe=lambda path: 1000,
                             ffmpeg=Path("ffmpeg"), ffmpeg_runner=self.ffmpeg, voice_identity=cloud)
            self.assertEqual(result["state"], "COMPLETED", result)
            shutil.copyfile(spec_path, previous / ".dubflow-work" / "spec.json")
            self.assertEqual(json.loads((previous / ".dubflow-work" / "narration-2.json").read_text(encoding="utf-8"))["voice_id"], cloud)
            _, result, spoken = self.again(root, previous)
            self.assertEqual((len(spoken), result["videos"][0]["reused_voice"]), (1, False))
            _, result, spoken = self.again(root, previous, voice_identity=cloud)
            self.assertEqual((spoken, result["videos"][0]["reused_voice"]), ([], True))
            (root / "other").mkdir()
            vieneu = self.first_run(root / "other")
            _, result, spoken = self.again(root / "other", vieneu, voice_identity=cloud)
            self.assertEqual((len(spoken), result["videos"][0]["reused_voice"]), (1, False))

    def test_a_run_without_the_record_is_matched_by_its_request_and_captions(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            previous = self.first_run(root)
            for record in (previous / ".dubflow-work").glob("narration-*.json"):
                record.unlink()
            output, result, spoken = self.again(root, previous)
            self.assertEqual(spoken, [])
            self.assertEqual((output / "captions-1.srt").read_text(encoding="utf-8"), (previous / "captions-2.srt").read_text(encoding="utf-8"))
            # Edited captions no longer say how long each sentence took.
            srt = previous / "captions-2.srt"
            srt.write_text(srt.read_text(encoding="utf-8").replace("Xin chào.", "Chào."), encoding="utf-8")
            _, result, spoken = self.again(root, previous)
            self.assertEqual(len(spoken), 1)

    def test_a_damaged_narration_or_a_missing_run_is_spoken_again(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            previous = self.first_run(root)
            wav = previous / ".dubflow-work" / "narration-2.wav"
            wav.write_bytes(wav.read_bytes()[:-9600])
            _, result, spoken = self.again(root, previous)
            self.assertEqual(len(spoken), 1)
            spec = job.load_spec(JobTests.write_spec(self, root, reuse_audio_from=str(root / "gone")))
            self.assertIsNone(spec.reuse_from)
            for value in (5, "a\x00b"):
                with self.subTest(value=value), self.assertRaises(job.ProductError):
                    job.load_spec(JobTests.write_spec(self, root, reuse_audio_from=value))


@unittest.skipUnless(FFMPEG, "FFmpeg is not available")
class FfmpegRenderTests(unittest.TestCase):
    def test_a_photo_and_a_clip_render_to_a_vertical_video_of_the_narration_length(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc=s=640x480:d=1", "-frames:v", "1", str(root / "a.png")], check=True)
            subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:d=3:r=25", str(root / "b.mp4")], check=True)
            spec_path = root / "spec.json"
            spec_path.write_text(json.dumps({"schema_version": 1, "name": "Nồi chiên", "price": "299.000đ", "voice_id": "vi-test",
                                             "variants": ["Xin chào cả nhà. Hôm nay mình giới thiệu nồi chiên."],
                                             "visuals": [str(root / "a.png"), str(root / "b.mp4")]}), encoding="utf-8")
            output = root / "DubFlow Output" / "run"
            result = job.run(job.load_spec(spec_path), output, speaker=lambda status: FakeSpeaker(), probe=lambda path: 3000,
                             ffmpeg=Path(FFMPEG), encoder="mpeg4")
            self.assertEqual(result["state"], "COMPLETED", result)
            probe = subprocess.run([FFMPEG, "-i", str(output / "video-1.mp4")], capture_output=True, text=True)
            self.assertIn("1080x1920", probe.stderr)
            self.assertIn("Audio:", probe.stderr)

    def pixel(self, video: Path, x: int, y: int) -> tuple[int, int, int]:
        raw = subprocess.run([FFMPEG, "-v", "error", "-ss", "0.5", "-i", str(video), "-frames:v", "1", "-vf", f"crop=2:2:{x}:{y}",
                              "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
        return tuple(raw[:3])

    def test_full_screen_media_reaches_the_bottom(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=c=white:s=640x480:d=1", "-frames:v", "1", str(root / "a.png")], check=True)
            spec_path = root / "spec.json"
            spec_path.write_text(json.dumps({"schema_version": 1, "name": "", "price": "", "voice_id": "vi-test", "variants": ["Xin chào."],
                                             "visuals": [str(root / "a.png")], "template": "toan-man-hinh"}), encoding="utf-8")
            output = root / "DubFlow Output" / "full"
            result = job.run(job.load_spec(spec_path), output, speaker=lambda status: FakeSpeaker(), probe=lambda path: 1000,
                             ffmpeg=Path(FFMPEG), encoder="mpeg4")
            self.assertEqual(result["state"], "COMPLETED", result)
            colour = self.pixel(output / "video-1.mp4", 20, 1890)
            self.assertTrue(min(colour) > 180, f"no green panel: {colour}")

    def test_text_only_renders_cards_over_a_gradient(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            spec_path = root / "spec.json"
            spec_path.write_text(json.dumps({"schema_version": 1, "name": "Nồi chiên", "price": "299.000đ", "voice_id": "vi-test",
                                             "variants": ["Xin chào. Nồi chiên rất tốt."], "visuals": [], "template": "chi-chu",
                                             "features": ["Chiên không dầu", "Dễ rửa"]}), encoding="utf-8")
            output = root / "DubFlow Output" / "text"
            result = job.run(job.load_spec(spec_path), output, speaker=lambda status: FakeSpeaker(), probe=lambda path: 1000,
                             ffmpeg=Path(FFMPEG), encoder="mpeg4")
            self.assertEqual(result["state"], "COMPLETED", result)
            probe = subprocess.run([FFMPEG, "-i", str(output / "video-1.mp4")], capture_output=True, text=True)
            self.assertIn("1080x1920", probe.stderr)
            top, bottom = self.pixel(output / "video-1.mp4", 1060, 4), self.pixel(output / "video-1.mp4", 1060, 1910)
            self.assertTrue(top[2] > top[1] and bottom[1] > bottom[2] + 40, f"no gradient: {top} {bottom}")

    def test_both_background_sizes_land_where_they_belong(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=c=white:s=640x480:d=1", "-frames:v", "1", str(root / "a.png")], check=True)
            # Panel size: plain red. Frame size: green with a blue band in its last 200 rows,
            # which only shows at the bottom if the image covers the whole frame.
            subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=1080x720:d=1", "-frames:v", "1", str(root / "panel.png")], check=True)
            subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=c=green:s=1080x1920:d=1", "-frames:v", "1",
                            "-vf", "drawbox=x=0:y=1720:w=1080:h=200:color=blue:t=fill", str(root / "frame.png")], check=True)
            for name, size, expect in (("panel.png", (1080, 720), lambda r, g, b: r > 180 and g < 80 and b < 80),
                                       ("frame.png", (1080, 1920), lambda r, g, b: b > 180 and r < 80 and g < 80)):
                with self.subTest(background=name):
                    spec_path = root / "spec.json"
                    spec_path.write_text(json.dumps({"schema_version": 1, "name": "", "price": "", "voice_id": "vi-test", "variants": ["Xin chào."],
                                                     "visuals": [str(root / "a.png")], "background": str(root / name)}), encoding="utf-8")
                    output = root / "DubFlow Output" / name
                    result = job.run(job.load_spec(spec_path), output, speaker=lambda status: FakeSpeaker(), probe=lambda path: 1000,
                                     measure=lambda path, size=size: size, ffmpeg=Path(FFMPEG), encoder="mpeg4")
                    self.assertEqual(result["state"], "COMPLETED", result)
                    colour = self.pixel(output / "video-1.mp4", 20, 1890)
                    self.assertTrue(expect(*colour), colour)
                    top = self.pixel(output / "video-1.mp4", 20, 300)
                    self.assertTrue(min(top) > 180, f"the media stays on top: {top}")


if __name__ == "__main__":
    unittest.main()
