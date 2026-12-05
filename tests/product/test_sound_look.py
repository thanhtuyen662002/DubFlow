"""Âm thanh, màu Bản tin và nhãn CTA (#1113): every option off keeps the FFmpeg command and the subtitles of before."""

from __future__ import annotations

import json
import tempfile
import unittest
import wave
from pathlib import Path

from engine.dubflow.product import job, layout, render
from engine.dubflow.product.script import Caption

FIXTURE = Path(__file__).parent / "fixtures" / "before_1113.json"
CAPTIONS = [Caption(400, 2600, "Nồi chiên không dầu 5 lít"), Caption(2700, 5200, "Giá chỉ 189 nghìn")]


def _segments(case: dict) -> list[render.Segment]:
    return [render.Segment(render.Visual(Path(item["path"]), item["clip_ms"]), item["offset_ms"], item["duration_ms"],
                           tuple(item["focus"]) if item["focus"] else None, item["cover"], tuple(item["crop"]) if item["crop"] else None)
            for item in case["segments"]]


def _backdrop(case: dict) -> render.Background | None:
    value = case["backdrop"]
    return None if value is None else render.Background(Path(value["path"]), value["full_frame"], tuple(value["focus"]))


class BeforeTests(unittest.TestCase):
    """The command and subtitles the code before #1113 made (recorded in ``before_1113.json``).

    Since #1164 that one command is two: the sound, mixed on its own, then the picture over it. The picture's inputs,
    filters and encoding are the old command's byte for byte, the old sound inputs swapped for the mixed sound; the
    mix is the old command's sound filters, numbered for its own inputs, with the music read for the video's length.
    """

    def test_every_option_off_keeps_the_command_and_the_subtitles(self) -> None:
        cases = json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]
        self.assertEqual(len(cases), 6)
        for case in cases:
            with self.subTest(case["name"]):
                before = case["argv"]
                music = None if case["music"] is None else Path(case["music"])
                segments, total = _segments(case), case["total_ms"]
                common = (Path("ffmpeg.exe"), segments, Path(case["narration"]), music, 0.15, total, Path("s.wav"))
                sound = render.sound_argv(*common)
                self.assertEqual(render.sound_argv(*common, ducking=False), sound)
                kwargs = {"backdrop": _backdrop(case), "media_height": case["media_height"]}
                picture = render.picture_argv(Path("ffmpeg.exe"), segments, Path("s.wav"), total, Path(case["output"]), **kwargs)
                self.assertEqual(render.picture_argv(Path("ffmpeg.exe"), segments, Path("s.wav"), total, Path(case["output"]), **kwargs,
                                                     panel_color=render.PANEL_COLOR), picture)

                cut = before.index("-filter_complex")
                old_picture, old_sound = before[cut + 1].split("[video];")
                inputs = before[:cut]
                inputs[inputs.index(case["narration"])] = "s.wav"
                if music is not None:
                    at = inputs.index(case["music"])
                    del inputs[at - 3:at + 1]
                tail = before[cut + 2:]
                tail[tail.index("[audio]")] = f"{len(segments)}:a"
                self.assertEqual(picture, [*inputs, "-filter_complex", old_picture + "[video]", *tail])

                voice = len(segments)
                mix = old_sound.replace(f"[{voice}:a]", "[0:a]").replace(f"[{voice + 1}:a]", "[1:a]")
                seconds = f"{total / 1000:.3f}"
                read = ["-i", case["narration"], *(["-stream_loop", "-1", "-t", seconds, "-i", case["music"]] if music else [])]
                self.assertEqual(sound, ["ffmpeg.exe", "-nostdin", "-hide_banner", "-v", "error", "-y", *read, "-filter_complex", mix,
                                         "-map", "[audio]", "-t", seconds, "-c:a", "pcm_f32le", "-f", "wav", "s.wav"])
                ass = dict(outlined=case["outlined"], template=case["template"], features=tuple(case["features"]))
                self.assertEqual(layout.ass_document("Nồi chiên 5L", "₫189.000", CAPTIONS, case["total_ms"], **ass), case["ass"])
                self.assertEqual(layout.ass_document("Nồi chiên 5L", "₫189.000", CAPTIONS, case["total_ms"], **ass, look=None, cta=None),
                                 case["ass"])

    def test_bản_tin_s_own_colours_are_no_look(self) -> None:
        self.assertIsNone(layout.Look.parse("#0e7a3b", "#ffd400"))
        self.assertEqual(layout.Look.parse("#112233", "#FFD400"), layout.Look(0x112233, 0xFFD400))
        for bad in ("#12345", "112233a", "#GG0000", 5):
            with self.assertRaises(ValueError):
                layout.Look.parse(bad, "#FFD400")  # type: ignore[arg-type]

    def test_ducking_is_the_documentarys_guard(self) -> None:
        source = (Path(__file__).parents[2] / "engine" / "dubflow" / "docu" / "automix.py").read_text(encoding="utf-8")
        self.assertIn(f'SIDECHAIN = "{render.DUCKING}"', source)


def _argv(segments, *, music=Path("m.mp3"), ducking=False, total=6000):
    return render.sound_argv(Path("ffmpeg"), segments, Path("n.wav"), music, 0.15, total, Path("s.wav"), ducking=ducking)


def _graph(argv: list[str]) -> str:
    return argv[argv.index("-filter_complex") + 1]


class SoundTests(unittest.TestCase):
    def test_ducking_lowers_the_music_under_the_voice_and_fades_it_out(self) -> None:
        segments = [render.Segment(render.Visual(Path("a.jpg")), 0, 6000)]
        argv = _argv(segments, ducking=True)
        graph = _graph(argv)
        # the key outlasts the voice, and the music is read for the video's length: nothing closes it early (#1164)
        self.assertIn("[0:a]aformat=sample_rates=48000:channel_layouts=stereo,asplit=2[voice][voiced];[voiced]apad[key]", graph)
        self.assertIn("[1:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=0.15[music]", graph)
        self.assertEqual(argv[argv.index("m.mp3") - 5:argv.index("m.mp3")], ["-stream_loop", "-1", "-t", "6.000", "-i"])
        self.assertIn(f"[music][key]{render.DUCKING},afade=t=out:st=5.000:d=1.000[bed]", graph)
        self.assertIn("[voice][bed]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[audio]", graph)
        self.assertEqual(_argv(segments, music=None, ducking=True), _argv(segments, music=None), "no music, nothing to lower")

    def test_a_clip_is_heard_at_its_level_for_exactly_its_frames(self) -> None:
        loud, quiet = render.Visual(Path("a.mp4"), 9000, 0.2), render.Visual(Path("b.mp4"), 9000, 0.0)
        segments = [render.Segment(loud, 0, 2000), render.Segment(render.Visual(Path("p.jpg")), 0, 1500), render.Segment(quiet, 0, 2500)]
        argv = _argv(segments, music=None)
        graph = _graph(argv)
        self.assertEqual([argv[index + 1] for index, value in enumerate(argv) if value == "-i"], ["n.wav", "a.mp4"],
                         "only a heard clip is read")
        # #1168: 80 ms fades at both ends of a heard slice (3840 samples at 48 kHz)
        self.assertIn("[1:a:0]aformat=sample_rates=48000:channel_layouts=stereo,volume=0.200,asetpts=N/SR/TB,"
                      "apad=whole_len=96000,atrim=end_sample=96000,afade=t=in:ns=3840,afade=t=out:ss=92160:ns=3840,"
                      "asetpts=PTS-STARTPTS[snd0]", graph)
        self.assertIn("anullsrc=r=48000:cl=stereo,atrim=end_sample=72000,asetpts=PTS-STARTPTS[snd1]", graph, "a photo is silent")
        self.assertIn("anullsrc=r=48000:cl=stereo,atrim=end_sample=120000,asetpts=PTS-STARTPTS[snd2]", graph, "a clip left at 0 too")
        self.assertIn("[snd0][snd1][snd2]concat=n=3:v=0:a=1[heard];[heard][sfxkey]" + render.CLIP_DUCKING + ","
                      + render.CLIP_LIMITER + "[clips]", graph, "lowered under the voice and held under a ceiling")
        self.assertIn("[0:a]aformat=sample_rates=48000:channel_layouts=stereo,asplit=2[voice][sfxvoiced];[sfxvoiced]apad[sfxkey]", graph)
        self.assertIn("[voice][clips]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[audio]", graph)
        capped = _graph(_argv([render.Segment(render.Visual(Path("a.mp4"), 9000, 0.9), 0, 2000)], music=None))
        self.assertIn("volume=0.300", capped, "never above 30 %")

    def test_music_ducking_and_clip_sound_mix_together(self) -> None:
        segments = [render.Segment(render.Visual(Path("a.mp4"), 9000, 0.1), 0, 6000)]
        graph = _graph(_argv(segments, ducking=True))
        self.assertIn("[voice][bed][clips]amix=inputs=3", graph)
        self.assertEqual(sum(1 for item in _argv(segments, ducking=True) if item == "-i"), 3, "the clip's own input carries its sound")

    def test_the_panel_colour_is_bản_tin_s_panel(self) -> None:
        segments = render.plan([render.Visual(Path("a.jpg"))], 6000)
        self.assertIn("color=c=0x112233:s=1080x1920",
                      _graph(render.picture_argv(Path("ffmpeg"), segments, Path("s.wav"), 6000, Path("o.mp4"), panel_color="0x112233")))


class LookTests(unittest.TestCase):
    def test_contrast_is_wcag(self) -> None:
        self.assertAlmostEqual(layout.contrast(0xFFFFFF, 0x000000), 21.0)
        self.assertAlmostEqual(layout.contrast(0xFFD400, 0x0E7A3B), 3.79, places=2)
        self.assertEqual(layout.ink(0xFFD400), 0x000000)
        self.assertEqual(layout.ink(0x14213D), 0xFFFFFF)

    def test_a_low_contrast_choice_outlines_the_name_or_the_captions(self) -> None:
        readable = layout.ban_tin_places(layout.Look(0x14213D, 0xFFD400), outlined=False)
        self.assertEqual((readable["title"].style.colour, readable["title"].style.outline), (0xFFD400, 0))
        self.assertEqual(readable["caption"], layout.BAN_TIN["caption"])
        pale = layout.ban_tin_places(layout.Look(0xF2F2F2, 0xFFD400), outlined=False)
        self.assertEqual((pale["title"].style.outline, pale["title"].style.outline_colour), (3, 0x000000), "gold on a pale panel")
        self.assertEqual(pale["caption"], layout.BAN_TIN_OUTLINED["caption"], "white captions on a pale panel")
        dark = layout.ban_tin_places(layout.Look(0x0E7A3B, 0x103020), outlined=False)
        self.assertEqual(dark["title"].style.outline_colour, 0xFFFFFF, "a dark name gets a white outline")
        self.assertEqual(len(layout.look_notes(layout.Look(0xF2F2F2, 0xFFD400))), 2)
        self.assertEqual(layout.look_notes(None), [])

    def test_the_look_colours_the_name_and_the_strip(self) -> None:
        ass = layout.ass_document("Nồi", "₫1", CAPTIONS, 6000, look=layout.Look(0x14213D, 0xFF6600))
        self.assertIn("Style: Title,Arial,60,&H000066FF,", ass)
        self.assertIn("Style: Strip,Arial,10,&H000066FF,", ass)
        self.assertEqual(layout.ass_document("Nồi", "₫1", CAPTIONS, 6000, template="toan-man-hinh", look=layout.Look(0x14213D, 0xFF6600)),
                         layout.ass_document("Nồi", "₫1", CAPTIONS, 6000, template="toan-man-hinh"), "only Bản tin has a panel")


class CtaTests(unittest.TestCase):
    def test_a_bottom_label_shows_all_along_and_an_end_label_over_the_last_seconds(self) -> None:
        bottom = layout.ass_document("Nồi", "₫1", CAPTIONS, 12340, cta=layout.Cta("Link mua ở {bình luận}", "bottom"))
        self.assertIn("Style: Cta,Arial,44,&H00000000,&H000000FF,&H0000D4FF,", bottom, "black on gold")
        self.assertIn("Dialogue: 4,0:00:00.00,0:00:12.34,Cta,,0,0,0,,{\\an3\\pos(1040,1160)\\fad(300,0)}Link mua ở (bình luận)", bottom)
        end = layout.ass_document("Nồi", "₫1", CAPTIONS, 12340, template="toan-man-hinh", cta=layout.Cta("Mua ngay", "end"))
        self.assertIn("Dialogue: 4,0:00:09.34,0:00:12.34,CtaEnd,,0,0,0,,{\\an5\\pos(540,960)\\fad(300,0)\\fscx80\\fscy80"
                      "\\t(0,300,\\fscx100\\fscy100)}Mua ngay", end)
        short = layout.ass_document("Nồi", "₫1", CAPTIONS, 2000, template="chi-chu", cta=layout.Cta("Mua", "end"))
        self.assertIn("Dialogue: 4,0:00:00.00,0:00:02.00,CtaEnd,", short, "a short video shows it all along")

    def test_the_label_takes_bản_tin_s_accent_and_readable_ink(self) -> None:
        place = layout.cta_place(layout.Cta("Mua", "bottom"), "ban-tin", layout.Look(0x0E7A3B, 0x14213D))
        self.assertEqual((place.style.outline_colour, place.style.colour), (0x14213D, 0xFFFFFF))
        self.assertEqual(layout.cta_place(layout.Cta("Mua", "bottom"), "chi-chu", layout.Look(0x0E7A3B, 0x14213D)).style.outline_colour, 0xFFD400)


class SpecTests(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.root = Path(self._dir.name).resolve()
        self.photo = self.root / "a.jpg"
        self.photo.write_bytes(b"\xff\xd8\xff")
        self.clip = self.root / "b.mp4"
        self.clip.write_bytes(b"\x00")

    def tearDown(self) -> None:
        self._dir.cleanup()

    def spec(self, **extra) -> job.Spec:
        path = self.root / "spec.json"
        path.write_text(json.dumps({"schema_version": 1, "name": "Nồi", "price": "₫1", "voice_id": "v", "variants": ["Câu một."],
                                    "visuals": [str(self.photo), str(self.clip)], "music": None, "music_volume": 0.15, **extra}),
                        encoding="utf-8")
        return job.load_spec(path)

    def test_absent_options_are_off(self) -> None:
        spec = self.spec()
        self.assertEqual((spec.ducking, spec.clip_sound, spec.look, spec.cta), (False, (), None, None))

    def test_options_are_read_and_checked(self) -> None:
        spec = self.spec(audio={"ducking": True, "clip_volumes": [0, 0.25]}, look={"panel_color": "#112233", "accent_color": "#FFD400"},
                         cta={"text": "  Link   mua  ", "position": "end"})
        self.assertEqual((spec.ducking, spec.clip_sound), (True, (0.0, 0.25)))
        self.assertEqual(spec.look, layout.Look(0x112233, 0xFFD400))
        self.assertEqual(spec.cta, layout.Cta("Link mua", "end"))
        self.assertEqual(self.spec(audio={"ducking": False, "clip_volumes": [0, 0]}).clip_sound, ())
        self.assertIsNone(self.spec(template="toan-man-hinh", look={"panel_color": "#112233", "accent_color": "#FFD400"}).look)
        for bad in ({"audio": {"clip_volumes": [0.5, 0]}}, {"audio": {"clip_volumes": [0.1]}}, {"audio": {"ducking": 1}},
                    {"audio": {"extra": 1}}, {"look": {"panel_color": "green", "accent_color": "#FFD400"}}, {"look": {"panel_color": "#112233"}},
                    {"cta": {"text": "", "position": "end"}}, {"cta": {"text": "x" * 81, "position": "end"}},
                    {"cta": {"text": "Mua", "position": "top"}}):
            with self.subTest(bad), self.assertRaises(job.ProductError):
                self.spec(**bad)

    def test_a_clip_without_sound_stays_silent(self) -> None:
        spec = self.spec(audio={"ducking": False, "clip_volumes": [0, 0.2]})
        seen: list[list[str]] = []

        class Voice:
            sample_rate = 16000

            def speak(self, text):
                return [0.0] * 1600

            def close(self):
                pass

        def ffmpeg(argv, cwd, cancelled):
            seen.append(argv)
            Path(argv[-1]).write_bytes(b"mp4")
        for has_sound, heard in ((lambda path: True, True), (lambda path: False, False)):
            seen.clear()
            output = self.root / f"out-{heard}"
            result = job.run(spec, output, speaker=lambda status: Voice(), probe=lambda path: 3000, has_sound=has_sound,
                             ffmpeg=Path("ffmpeg"), ffmpeg_runner=ffmpeg)
            self.assertEqual(result["state"], "COMPLETED")
            self.assertEqual("volume=0.200" in _graph(seen[0]), heard)
            with wave.open(str(output / ".dubflow-work" / "narration-1.wav")) as narration:
                self.assertGreater(narration.getnframes(), 0)


if __name__ == "__main__":
    unittest.main()
