"""A product render never stalls on its own graph, and a stalled FFmpeg is stopped in minutes, not at the hour (#1164).

FFmpeg 9 picks the graph input to read next by the most failed requests, and does not skip an input a filter closed
early: that input keeps its count. With the picture and the sound in one graph, the voice-keyed ducking (or the sound
reaching ``-t``) closed the music while it was waiting for data; the scheduler then kept asking that closed input and
never read the clip the picture still needed, at 0 % CPU (1.2.21: about 1 render in 3 stuck near its last frame).
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest import mock
import wave

from engine.dubflow.product import job, layout, render

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")
FFPROBE = os.environ.get("DUBFLOW_TEST_FFPROBE") or (str(Path(FFMPEG).with_name("ffprobe" + Path(FFMPEG).suffix)) if FFMPEG else None)

CLIP = render.Visual(Path("C:/clip.mp4"), 9000, 0.2)
QUIET = render.Visual(Path("C:/quiet.mp4"), 9000)
PHOTO = render.Visual(Path("C:/photo.jpg"))


def _graph(argv: list[str]) -> str:
    return argv[argv.index("-filter_complex") + 1]


def _inputs(argv: list[str]) -> list[str]:
    return [argv[index + 1] for index, value in enumerate(argv) if value == "-i"]


class GraphTests(unittest.TestCase):
    """No filter graph makes both the picture and the sound, and the sound's graph closes no input before its end."""

    CASES = {
        "photos and clips, music ducked, clip sound": ([PHOTO, CLIP, QUIET, CLIP], Path("m.mp3"), True),
        "clips, music": ([QUIET, CLIP], Path("m.mp3"), False),
        "photos, voice only": ([PHOTO, PHOTO], None, False),
        "Chỉ chữ, music ducked": ([], Path("m.mp3"), True),
    }

    def test_the_picture_graph_has_no_sound_and_maps_the_mixed_sound_as_it_is(self) -> None:
        for name, (visuals, _, _) in self.CASES.items():
            with self.subTest(name):
                segments = render.plan(visuals, 12340) if visuals else []
                for backdrop in (None, render.Background(Path("C:/bg.png"), False)):
                    argv = render.picture_argv(Path("ffmpeg"), segments, Path("s.wav"), 12340, Path("o.mp4"), backdrop=backdrop)
                    graph = _graph(argv)
                    self.assertNotRegex(graph, r"\[\d+:a", "no sound input in the picture's graph")
                    for word in ("amix", "aformat", "anullsrc", "sidechaincompress", "[audio]"):
                        self.assertNotIn(word, graph)
                    self.assertTrue(graph.endswith("[video]"))
                    sound = _inputs(argv).index("s.wav")
                    self.assertEqual(argv[argv.index("-map"):argv.index("-map") + 4], ["-map", "[video]", "-map", f"{sound}:a"])

    def test_the_sound_graph_has_no_picture_and_reads_nothing_that_could_close_early(self) -> None:
        for name, (visuals, music, ducking) in self.CASES.items():
            with self.subTest(name):
                segments = render.plan(visuals, 12340) if visuals else []
                argv = render.sound_argv(Path("ffmpeg"), segments, Path("n.wav"), music, 0.15, 12340, Path("s.wav"), ducking=ducking)
                graph = _graph(argv)
                self.assertNotRegex(graph, r"\[\d+:v\]")
                self.assertEqual(argv.count("-map"), 1)
                self.assertEqual(argv[-9:], ["-map", "[audio]", "-t", "12.340", "-c:a", "pcm_f32le", "-f", "wav", "s.wav"])
                heard = [str(segment.visual.path) for segment in segments if segment.visual.sound > 0]
                self.assertEqual(_inputs(argv), ["n.wav", *([str(music)] if music else []), *heard], "photos and silent clips are not read")
                if music is not None:
                    at = argv.index(str(music))
                    self.assertEqual(argv[at - 5:at], ["-stream_loop", "-1", "-t", "12.340", "-i"],
                                     "the looped music ends on its own, at the video's length")
                if ducking and music is not None:
                    keys = ("asplit=3[voice][voiced][sfxvoiced];[voiced]apad[key];[sfxvoiced]apad[sfxkey]" if heard
                            else "asplit=2[voice][voiced];[voiced]apad[key]")
                    self.assertIn(keys, graph, "the keys never end before the music or the clips")
                    self.assertIn("[music][key]sidechaincompress", graph)


class JobTests(unittest.TestCase):
    def test_a_stalled_render_fails_its_variant_and_the_next_still_renders(self) -> None:
        from tests.product.test_product import FakeSpeaker, JobTests as ProductJobTests
        with TemporaryDirectory() as directory:
            root = Path(directory)
            spec = job.load_spec(ProductJobTests.write_spec(self, root))
            pictures = []

            def ffmpeg(argv, cwd, cancelled):
                if argv[-1].endswith(".mp4"):
                    pictures.append(argv)
                    if len(pictures) == 1:
                        raise job.ProductError("FFmpeg bị treo (không chạy tiếp trong 180 giây) nên đã dừng. Hãy render lại video này.")
                Path(argv[-1]).write_bytes(b"x")
            result = job.run(spec, root / "out", speaker=lambda status: FakeSpeaker(), probe=lambda path: 1000, ffmpeg=Path("ffmpeg"),
                             ffmpeg_runner=ffmpeg)
            self.assertEqual([video["ok"] for video in result["videos"]], [False, True])
            self.assertIn("bị treo", result["videos"][0]["message"])


# A stand-in for FFmpeg: writes a ``-progress`` block every 0.1 s, the output moving for ``moving`` blocks, then the
# same block again and again (a stalled FFmpeg keeps reporting), or exits after ``moving`` blocks when ``end`` is set.
FAKE = """
import sys, time
path, moving, end = sys.argv[sys.argv.index("-progress") + 1], int(sys.argv[1]), sys.argv[2] == "end"
block = 0
while True:
    frame = min(block, moving)
    with open(path, "a") as report:
        report.write(f"frame={frame}\\nfps=1.0\\nout_time_us={frame * 33333}\\ntotal_size={frame * 1000}\\nspeed=1x\\nprogress=continue\\n")
    block += 1
    if end and block > moving:
        sys.exit(0)
    time.sleep(0.1)
"""


class WatchdogTests(unittest.TestCase):
    def run_fake(self, directory: str, moving: int, end: bool, **kwargs) -> float:
        started = time.monotonic()
        job.run_ffmpeg([sys.executable, "-B", "-c", FAKE, str(moving), "end" if end else "stall", "-progress", "progress.txt"],
                       Path(directory), poll_seconds=0.05, **kwargs)
        return time.monotonic() - started

    def test_an_ffmpeg_whose_output_stops_moving_is_stopped(self) -> None:
        with TemporaryDirectory() as directory:
            started = time.monotonic()
            with self.assertRaisesRegex(job.ProductError, "bị treo"):
                self.run_fake(directory, 10, False, stall_seconds=1.5)
            # 1 s of progress, then 1.5 s without: well before the deadline
            self.assertLess(time.monotonic() - started, 15)

    def test_an_ffmpeg_that_keeps_moving_is_left_to_finish(self) -> None:
        with TemporaryDirectory() as directory:
            self.assertGreater(self.run_fake(directory, 40, True, stall_seconds=1.5), 1.5, "longer than the stall window")

    def test_an_ffmpeg_that_never_reports_is_stopped_too(self) -> None:
        with TemporaryDirectory() as directory, self.assertRaisesRegex(job.ProductError, "bị treo"):
            job.run_ffmpeg([sys.executable, "-B", "-c", "import time; time.sleep(60)", "-progress", "progress.txt"], Path(directory),
                           poll_seconds=0.05, stall_seconds=1.0)

    def test_the_deadline_still_ends_a_run_without_a_report(self) -> None:
        with TemporaryDirectory() as directory, self.assertRaisesRegex(job.ProductError, "quá lâu"):
            job.run_ffmpeg([sys.executable, "-B", "-c", "import time; time.sleep(60)"], Path(directory), poll_seconds=0.05,
                           deadline_seconds=1.0)

    def test_ffmpeg_is_asked_for_a_progress_report_in_its_folder(self) -> None:
        with TemporaryDirectory() as directory:
            started = []

            class Done:
                returncode = 0

                def __init__(self, argv, **kwargs):
                    started.append(argv)

                def poll(self):
                    return 0
            with mock.patch.object(job.subprocess, "Popen", Done):
                job.run_ffmpeg([str(Path("C:/media/ffmpeg.exe")), "-i", "a.mp4", "b.mp4"], Path(directory))
                job.run_ffmpeg(["/usr/bin/ffmpeg", "-progress", "pipe:1", "-i", "a.mp4", "b.mp4"], Path(directory))
                job.run_ffmpeg([sys.executable, "-c", "pass"], Path(directory))
                job.run_ffmpeg([str(Path("C:/media/ffmpeg.exe")), "-i", "a.mp4", "b.mp4"], Path(directory), stall_seconds=None)
            report = str(Path(directory) / job.FFMPEG_PROGRESS)
            self.assertEqual(started[0], [str(Path("C:/media/ffmpeg.exe")), "-progress", report, "-stats_period", "1", "-i", "a.mp4", "b.mp4"])
            self.assertEqual(started[1], ["/usr/bin/ffmpeg", "-progress", "pipe:1", "-i", "a.mp4", "b.mp4"], "its own report is kept")
            self.assertEqual(started[2], [sys.executable, "-c", "pass"], "not FFmpeg: left as it is")
            self.assertEqual(started[3], [str(Path("C:/media/ffmpeg.exe")), "-i", "a.mp4", "b.mp4"], "no watch asked")

    def test_the_last_report_is_read_from_the_end_of_a_long_file(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "progress.txt"
            self.assertIsNone(job._progress_mark(path))
            path.write_text("".join(f"frame={n}\nout_time_us={n * 1000}\ntotal_size={n * 10}\nprogress=continue\n" for n in range(5000)),
                            encoding="ascii")
            self.assertEqual(job._progress_mark(path), ("4999", "4999000", "49990"))


@unittest.skipUnless(FFMPEG and FFPROBE and Path(FFPROBE).is_file(), "needs FFmpeg and FFprobe (DUBFLOW_TEST_FFMPEG)")
class RealFfmpegTests(unittest.TestCase):
    """The two commands render a playable video of the planned length through a real FFmpeg."""

    def test_sound_then_picture_make_the_video(self) -> None:
        with TemporaryDirectory() as directory:
            work = Path(directory)
            make = [FFMPEG, "-v", "error", "-y"]
            subprocess.run([*make, "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=4", "-f", "lavfi", "-i", "sine=f=300:d=4",
                            "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(work / "clip.mp4")], check=True)
            subprocess.run([*make, "-f", "lavfi", "-i", "testsrc=s=400x300:d=1", "-frames:v", "1", str(work / "photo.png")], check=True)
            subprocess.run([*make, "-f", "lavfi", "-i", "sine=f=200:d=2.5", "-c:a", "pcm_s16le", str(work / "music.wav")], check=True)
            with wave.open(str(work / "narration.wav"), "wb") as narration:
                narration.setnchannels(1)
                narration.setsampwidth(2)
                narration.setframerate(24000)
                narration.writeframes(bytes(2 * 24000 * 3))
            total = 3000
            (work / "captions.ass").write_text(layout.ass_document("Nồi chiên", "₫1", [], total), encoding="utf-8")
            segments = render.plan([render.Visual(work / "photo.png"), render.Visual(work / "clip.mp4", 4000, 0.2)], total)
            sound, video = work / "sound.wav", work / "video.mp4"
            job.run_ffmpeg(render.sound_argv(Path(FFMPEG), segments, work / "narration.wav", work / "music.wav", 0.2, total, sound,
                                             ducking=True), work)
            job.run_ffmpeg(render.picture_argv(Path(FFMPEG), segments, sound, total, video, encoder="mpeg4"), work)
            self.assertFalse((work / job.FFMPEG_PROGRESS).exists(), "the progress report is removed")
            probe = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "csv=p=0", str(video)],
                                   capture_output=True, text=True, check=True).stdout.split()
            streams = dict(line.split(",") for line in probe)
            self.assertEqual(set(streams), {"video", "audio"})
            self.assertAlmostEqual(float(streams["video"]), 3.0, delta=0.05)
            self.assertAlmostEqual(float(streams["audio"]), 3.0, delta=0.05)


if __name__ == "__main__":
    unittest.main()
