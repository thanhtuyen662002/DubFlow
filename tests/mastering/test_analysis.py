"""Scene analysis (ADR-0052 §6): shots, motion and silences in one FFmpeg pass, cached."""
from __future__ import annotations

from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import shots as docu_shots
from engine.dubflow.mastering import analysis as a
from engine.dubflow.product.job import run_ffmpeg

import os

# The bundled LGPL build can be tested with DUBFLOW_TEST_FFMPEG / DUBFLOW_TEST_FFPROBE.
FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")
FFPROBE = os.environ.get("DUBFLOW_TEST_FFPROBE") or shutil.which("ffprobe")


def runner(calls: list):
    """Records each call and runs it with the workflow's runner, which leaves FFmpeg's log in the folder."""
    def run(argv: list[str], cwd: Path, cancelled) -> None:
        calls.append(argv)
        run_ffmpeg(argv, cwd, cancelled)
    return run


def tagging_h264(ffmpeg: str) -> str | None:
    """An H.264 encoder that writes the colour tags into the stream (so they can change mid-stream), if FFmpeg has one."""
    names = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    return next((name for name in ("libx264", "libopenh264") if f" {name} " in names), None)


def thumbs(levels: list[int]) -> bytes:
    """One flat 32×18 grey thumbnail per 0.2 s sample."""
    size = docu_shots.SLOW_W * docu_shots.SLOW_H
    return b"".join(bytes([level]) * size for level in levels)


class PureTests(unittest.TestCase):
    def test_silences_are_ordered_whole_milliseconds_inside_the_source(self):
        log = ("frame:1 pts:1\nlavfi.silence_start=1.5004\nframe:2\nlavfi.silence_end=2.5\nlavfi.silence_duration=1\n"
               "lavfi.silence_start=-0.01\nlavfi.silence_end=0.4\nlavfi.silence_start=9.2\n")
        self.assertEqual(a.silences(log, 10_000), [(1500, 2500), (0, 400), (9200, 10_000)])
        self.assertEqual(a.silences("", 10_000), [])

    def test_cuts_shots_and_motion_from_ffmpeg_outputs(self):
        # 2 s steady, then 2 s changing every sample; scdet reports a hard cut at 2.0 s.
        steady, moving = [40] * 10, [40 + (i % 2) * 120 for i in range(10)]
        result = a.analyse_text("frame:60 pts:2\nlavfi.scd.score=40\nlavfi.scd.time=2.0\n", thumbs(steady + moving), None,
                                4000, "id")
        self.assertEqual(result.cuts_ms, (2000,))
        self.assertEqual([(s.start_ms, s.end_ms) for s in result.shots], [(0, 2000), (2000, 4000)])
        self.assertEqual(result.shots[0].motion, 0)
        self.assertGreater(result.shots[1].motion, 300)
        self.assertFalse(result.has_audio)
        self.assertEqual(result.shot_at(2500), result.shots[1])

    def test_no_cut_gives_one_shot_and_round_trips_through_json(self):
        result = a.analyse_text("", thumbs([10] * 20), "lavfi.silence_start=1\nlavfi.silence_end=2\n", 4000, "id")
        self.assertEqual(len(result.shots), 1)
        self.assertEqual(result.silences_ms, ((1000, 2000),))
        self.assertEqual(a.Analysis.from_dict(json.loads(json.dumps(result.to_dict()))), result)

    def test_a_cache_of_another_recipe_or_with_floats_is_not_trusted(self):
        good = a.analyse_text("", thumbs([10] * 20), None, 4000, "id").to_dict()
        for broken in ({**good, "recipe": "old"}, {**good, "duration_ms": 4000.0}, {**good, "cuts_ms": [2000, 1000]},
                       {**good, "schema_version": 2}):
            with self.subTest(broken=broken), self.assertRaises((ValueError, KeyError, TypeError)):
                a.Analysis.from_dict(broken)

    def test_the_pass_reads_audio_only_when_there_is_audio(self):
        names = dict(cut_log="c.txt", thumbs="t.gray")
        self.assertNotIn("0:a:0", a.argv(Path("ffmpeg"), Path("v.mp4"), has_audio=False, **names))
        with_audio = a.argv(Path("ffmpeg"), Path("v.mp4"), has_audio=True, **names)
        self.assertIn("0:a:0", with_audio)
        self.assertEqual(with_audio.count("-i"), 1)  # one decode for all three

    def test_only_the_video_filters_are_kept_over_a_mid_stream_change(self):
        command = a.argv(Path("ffmpeg"), Path("v.mp4"), has_audio=True, cut_log="c.txt", thumbs="t.gray")
        at = command.index("-i")
        self.assertEqual(command[at - 2:at], ["-reinit_filter:v", "0"])  # audio: rebuilt, or the pass fails
        self.assertNotIn("-reinit_filter", command)
        self.assertIn("file=c.txt", command[command.index("-filter_complex") + 1])
        audio = command[command.index("-af") + 1]
        self.assertTrue(audio.endswith("ametadata=mode=print"), audio)  # to the log: a rebuilt ametadata empties its file


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe not available")
class MediaTests(unittest.TestCase):
    def make(self, folder: Path, name: str, *, audio: bool, portrait: bool = False) -> Path:
        """2 s of a still colour, a hard cut, 2 s of moving test pattern; audio: tone, 1 s silence at 1.5 s, tone."""
        size = "180x320" if portrait else "320x180"
        video = folder / name
        graph = (f"color=c=0x3060A0:s={size}:r=25:d=2[a];testsrc2=s={size}:r=25:d=2[b];[a][b]concat=n=2:v=1:a=0[v]")
        command = [FFMPEG, "-v", "error", "-y"]
        if audio:
            for source in ("sine=f=440:r=48000:d=1.5", "anullsrc=r=48000:cl=mono:d=1", "sine=f=440:r=48000:d=1.5"):
                command += ["-f", "lavfi", "-i", source]
            graph += ";[0:a][1:a][2:a]concat=n=3:v=0:a=1[au]"
            command += ["-filter_complex", graph, "-map", "[v]", "-map", "[au]", "-c:a", "aac"]
        else:
            command += ["-filter_complex", graph, "-map", "[v]"]
        command += ["-c:v", "mpeg4", "-q:v", "3", "-pix_fmt", "yuv420p", "-t", "4", str(video)]  # native: also in LGPL builds
        subprocess.run(command, check=True, timeout=120)
        return video

    def test_one_pass_finds_the_cut_the_motion_and_the_silence_then_caches(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            video = self.make(root, "clip.mp4", audio=True)
            info = a.probe(Path(FFPROBE), video)
            self.assertTrue(info.has_audio)
            self.assertEqual((info.width, info.height), (320, 180))
            calls: list = []
            cache = root / "work" / "analysis" / "clip.json"
            result = a.analyse(video, info, cache, ffmpeg=Path(FFMPEG), run=runner(calls))
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(result.cuts_ms), 1)
            self.assertLess(abs(result.cuts_ms[0] - 2000), 100)
            still, moving = result.shots
            self.assertLess(still.motion, 20)
            self.assertGreater(moving.motion, still.motion + 20)
            self.assertTrue(any(abs(start - 1500) < 150 and abs(end - 2500) < 150 for start, end in result.silences_ms),
                            result.silences_ms)
            self.assertEqual(sorted(p.name for p in cache.parent.iterdir()), ["clip.json"])  # temporary files removed
            again = a.analyse(video, info, cache, ffmpeg=Path(FFMPEG), run=runner(calls))
            self.assertEqual(len(calls), 1)  # from the cache
            self.assertEqual(again, result)

    def test_a_silent_portrait_clip_has_no_silences_to_report(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            video = self.make(root, "tall.mp4", audio=False, portrait=True)
            info = a.probe(Path(FFPROBE), video)
            self.assertFalse(info.has_audio)
            self.assertEqual((info.width, info.height), (180, 320))
            result = a.analyse(video, info, root / "a" / "tall.json", ffmpeg=Path(FFMPEG), run=runner([]))
            self.assertFalse(result.has_audio)
            self.assertEqual(result.silences_ms, ())
            self.assertEqual(result.shots[0].start_ms, 0)
            self.assertEqual(result.shots[-1].end_ms, info.duration_ms)

    def test_cuts_and_silences_survive_a_mid_stream_change_of_colour_tags_and_audio_format(self):
        # #1088: three 1 s shots tagged BT.709 over 48 kHz stereo, then three tagged BT.601 over 44.1 kHz mono, joined
        # without re-encoding. FFmpeg rebuilt the filters at 3 s, which emptied both files: cuts [4, 5], one silence.
        encoder = tagging_h264(FFMPEG)
        if not encoder:
            self.skipTest("needs an H.264 encoder that writes colour tags (libx264 or libopenh264)")
        with TemporaryDirectory() as folder:
            root = Path(folder)
            halves = (("a.ts", "bt709", 48000, "stereo", ("testsrc2", "mandelbrot", "color=c=red")),
                      ("b.ts", "smpte170m", 44100, "mono", ("color=c=blue", "testsrc", "color=c=green")))
            for name, space, rate, layout, pictures in halves:
                inputs = [arg for picture in pictures for arg in ("-f", "lavfi", "-i", f"{picture}:s=320x180:r=30" if "=" in picture
                                                                  else f"{picture}=s=320x180:r=30")]
                graph = ";".join(f"[{i}:v]trim=duration=1,setpts=PTS-STARTPTS[v{i}]" for i in range(3))
                graph += (f";[v0][v1][v2]concat=n=3:v=1:a=0,format=yuv420p,setparams=colorspace={space}:color_primaries={space}"
                          f":color_trc={space}[v];sine=f=440:r={rate}:d=1.2,aformat=channel_layouts={layout}[t1];"
                          f"anullsrc=r={rate}:cl={layout}:d=1[q];sine=f=440:r={rate}:d=0.8,aformat=channel_layouts={layout}[t2];"
                          f"[t1][q][t2]concat=n=3:v=0:a=1[au]")
                subprocess.run([FFMPEG, "-v", "error", "-y", *inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[au]",
                                "-c:v", encoder, "-colorspace", space, "-color_primaries", space, "-color_trc", space,
                                "-c:a", "aac", "-f", "mpegts", str(root / name)], check=True, timeout=120)
            (root / "halves.txt").write_text("file 'a.ts'\nfile 'b.ts'\n", encoding="utf-8")
            subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", "halves.txt", "-c", "copy",
                            "-f", "mpegts", "film.ts"], cwd=root, check=True, timeout=120)
            video = root / "film.ts"
            # The bundled ffprobe reads this joined .ts with avg_frame_rate=0/0 (OpenH264 halves); it is still a source (#1092).
            info = a.probe(Path(FFPROBE), video)
            self.assertTrue(info.has_audio)
            self.assertLess(abs(info.duration_ms - 6000), 100)
            self.assertIn(info.fps, (Fraction(0), Fraction(30)))
            result = a.analyse(video, info, root / "a" / "film.json", ffmpeg=Path(FFMPEG), run=runner([]))
            for cut in (1000, 2000, 3000, 4000, 5000):
                self.assertTrue(any(abs(found - cut) < 100 for found in result.cuts_ms), f"no cut at {cut} ms in {result.cuts_ms}")
            for silence in ((1200, 2200), (4200, 5200)):
                self.assertTrue(any(abs(start - silence[0]) < 150 and abs(end - silence[1]) < 150 for start, end in result.silences_ms),
                                f"no silence at {silence} in {result.silences_ms}")
            self.assertEqual(sorted(p.name for p in (root / "a").iterdir()), ["film.json"])  # the log is removed too

    def test_a_clip_with_no_cut_at_all_is_one_shot(self):
        # scdet with sc_pass=1 passed no frame on and FFmpeg 9 failed the pass ("Could not open encoder before EOF"),
        # so every single-take clip fell back (found in Phase 2). Every frame now passes; only cuts are printed.
        with TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / "one.mp4"
            subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=3", "-c:v", "mpeg4",
                            "-q:v", "3", str(video)], check=True, timeout=120)
            info = a.probe(Path(FFPROBE), video)
            result = a.analyse(video, info, root / "a" / "one.json", ffmpeg=Path(FFMPEG), run=runner([]))
            self.assertEqual(result.cuts_ms, ())
            self.assertEqual(len(result.shots), 1)


if __name__ == "__main__":
    unittest.main()


class StreamLengthTests(unittest.TestCase):
    def test_a_variable_rate_average_is_kept_a_frame_rate(self):
        # real set v6 (Bilibili, VFR): avg_frame_rate 10294000/343133 failed every plan ("fps.numerator must be in [0, 1000000]")
        from fractions import Fraction
        from unittest import mock
        out = json.dumps({"format": {"duration": "343.133"}, "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080, "avg_frame_rate": "10294000/343133",
             "duration": "343.133"},
            {"codec_type": "audio"}]}).encode()
        with TemporaryDirectory() as tmp:
            video = Path(tmp) / "v6.mp4"
            video.write_bytes(b"\0\0\0\x18ftypmp42")
            tail = subprocess.CompletedProcess([], 0, b"342.9\n343.1\n", b"")  # the last packets, read for a cut (#894)
            with mock.patch.object(a.subprocess, "run", side_effect=[subprocess.CompletedProcess([], 0, out, b""), tail]):
                info = a.probe(Path("ffprobe"), video)
            self.assertEqual(info.fps, Fraction(30, 1))
            self.assertLessEqual(info.fps.numerator, 1_000_000)
            ntsc = out.replace(b"10294000/343133", b"30000/1001")
            with mock.patch.object(a.subprocess, "run", side_effect=[subprocess.CompletedProcess([], 0, ntsc, b""), tail]):
                self.assertEqual(a.probe(Path("ffprobe"), video).fps, Fraction(30000, 1001))  # NTSC stays exact

    def test_an_unmeasured_frame_rate_is_read_from_the_base_rate_or_left_unknown(self):
        # #1092: ffprobe reports 0/0 for an average it could not measure (a .ts joined from two halves); Fraction("0/0")
        # raised and the source was refused as having no duration.
        from unittest import mock
        tail = subprocess.CompletedProcess([], 0, b"5.9\n6.0\n", b"")  # the last packets, read for a cut (#894)
        with TemporaryDirectory() as tmp:
            video = Path(tmp) / "joined.ts"
            video.write_bytes(b"G" * 16)
            for average, base, rate in (("0/0", "25/1", Fraction(25)), ("0/0", "90000/1", Fraction(0)), ("N/A", None, Fraction(0)),
                                        ("0/1", "30000/1001", Fraction(30000, 1001)), ("24/1", "90000/1", Fraction(24))):
                stream = {"codec_type": "video", "codec_name": "h264", "width": 320, "height": 180, "avg_frame_rate": average}
                if base is not None:
                    stream["r_frame_rate"] = base
                out = json.dumps({"format": {"duration": "6.011"}, "streams": [stream, {"codec_type": "audio"}]}).encode()
                probed = [subprocess.CompletedProcess([], 0, out, b""), tail]
                with self.subTest(average=average, base=base), mock.patch.object(a.subprocess, "run", side_effect=probed):
                    info = a.probe(Path("ffprobe"), video)
                    self.assertEqual((info.duration_ms, info.fps, info.has_audio), (6011, rate, True))

    def test_the_picture_length_is_read_from_mp4_and_matroska_fields(self):
        # rc4 D1: the picture ended 87 ms before the container; a moment placed there rendered without picture
        self.assertEqual(a._stream_ms({"duration": "40.040000"}), 40040)
        self.assertEqual(a._stream_ms({"duration": "N/A", "tags": {"DURATION": "00:00:40.040000000"}}), 40040)
        self.assertEqual(a._stream_ms({"tags": {"DURATION": "01:02:03.500000000"}}), 3723500)
        self.assertIsNone(a._stream_ms({}))
        self.assertIsNone(a._stream_ms({"duration": "0"}))
