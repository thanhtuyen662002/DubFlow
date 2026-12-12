"""GPU decoding with the CPU decoder's frames (#1289): the probe, the fallbacks, the reads wired to it, stage timings."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest import mock

from engine.dubflow.docu import roughcut, stagetime, textcheck
from engine.dubflow.media import hwdecode
from engine.dubflow.product.job import ProductError

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")
GPU = hwdecode.Decode(("ffmpeg", "v.mp4", 1, 2), "yuv420p", "nv12")


class Done:
    def __init__(self, code: int, out: str = "", err: str = "") -> None:
        self.returncode, self.stdout, self.stderr = code, out.encode(), err.encode()


def md5_lines(*hashes: str) -> str:
    return "#format: frame checksums\n" + "".join(f"0, {n}, {n}, 1, 100, {value}\n" for n, value in enumerate(hashes))


# A stand-in FFmpeg: four-byte frames on stdout; before the third, the line FFmpeg logs when the GPU decoder changed.
FAKE = ("import sys\n"
        "for n in range(5):\n"
        "    if n == 2 and 'gpu' in sys.argv:\n"
        "        sys.stderr.write('[vf#0:0] Reconfiguring filter graph because hwaccel changed\\n'); sys.stderr.flush()\n"
        "    sys.stdout.buffer.write(bytes([n] * 4)); sys.stdout.flush()\n")


class ChainTests(unittest.TestCase):
    def test_cpu_reads_are_unchanged(self) -> None:
        self.assertEqual(hwdecode.chain(None, "scale=960:-2", drop="fps=2"), "fps=2,scale=960:-2")
        self.assertEqual(hwdecode.chain(None, "scale=960:-2"), "scale=960:-2")
        self.assertEqual(hwdecode.chain(None, ""), "null")
        self.assertEqual(hwdecode.inputs(None), [])

    def test_gpu_frames_come_back_as_the_cpu_decoders_after_dropping(self) -> None:
        self.assertEqual(hwdecode.chain(GPU, "scale=960:-2", drop="fps=2"),
                         "fps=2,hwdownload,format=nv12,format=yuv420p,scale=960:-2")
        self.assertEqual(hwdecode.inputs(GPU), ["-hwaccel", "d3d11va", "-hwaccel_output_format", "d3d11"])

    def test_every_read_gets_the_cpu_decoders_format_back(self) -> None:
        # A grey read straight from NV12 gave other pixels at a 1:1 scale, so grey reads convert too.
        self.assertEqual(hwdecode.chain(GPU, "format=gray"), "hwdownload,format=nv12,format=yuv420p,format=gray")
        ten = hwdecode.Decode(GPU.key, "yuv420p10le", "p010le")
        self.assertEqual(ten.download(), "hwdownload,format=p010le,format=yuv420p10le")

    def test_window_parts_choose_frames_by_time_before_the_picture(self) -> None:
        drop, picture = textcheck.window_parts(3840, 2160, [0.0, 0.0, 0.8], 4.0)
        self.assertEqual((drop, picture), ("fps=4", "crop=3072:1728:0:0,scale=1920:-2"))
        self.assertEqual(textcheck.window_filter(3840, 2160, [0.0, 0.0, 0.8], 4.0), "crop=3072:1728:0:0,scale=1920:-2,fps=4")
        drop, picture = textcheck.window_parts(1920, 1080, None, None)
        self.assertTrue(drop.startswith("select=") and picture == "crop=1920:1080:0:0")


class ProbeTests(unittest.TestCase):
    def setUp(self) -> None:
        hwdecode._CACHE.clear()
        self.addCleanup(hwdecode._CACHE.clear)

    def test_the_same_frames_both_ways_decode_on_the_gpu(self) -> None:
        same = md5_lines("aa", "bb")
        runs = [Done(0, same, "Stream #0:0(und): Video: vp9 (Profile 0), yuv420p(tv, bt709), 3840x2160"), Done(0, same)]
        with mock.patch.object(hwdecode, "_run", side_effect=runs) as run:
            found = hwdecode.probe("ffmpeg", "v.mp4")
        self.assertEqual((found.pix_fmt, found.hw_format), ("yuv420p", "nv12"))
        gpu_argv = run.call_args_list[1].args[0]
        self.assertIn("d3d11va", gpu_argv)
        self.assertIn("hwdownload,format=nv12,format=yuv420p", gpu_argv)

    def test_other_frames_or_formats_stay_on_the_cpu(self) -> None:
        stream = "Stream #0:0: Video: h264 (High), yuv420p(progressive), 1920x1080"
        cases = [
            [Done(0, md5_lines("aa", "bb"), stream), Done(0, md5_lines("aa", "bc"))],
            [Done(0, md5_lines("aa"), "Stream #0:0: Video: h264 (High 4:2:2), yuv422p(tv), 1920x1080")],
            [Done(0, md5_lines("aa", "bb"), "Stream #0:0: Video: h264 (High), yuvj420p(pc), 1920x1080")],
            [Done(0, md5_lines("aa", "bb"), stream), Done(1, "", "Failed setup for format d3d11")],
            [Done(1, "", "No such file")],
        ]
        for runs in cases:
            with self.subTest(runs=len(runs)), mock.patch.object(hwdecode, "_run", side_effect=runs):
                self.assertIsNone(hwdecode.probe("ffmpeg", "v.mp4"))

    def test_cpu_accelerator_never_probes(self) -> None:
        with TemporaryDirectory() as folder, mock.patch.object(hwdecode, "probe") as probe:
            video = Path(folder) / "v.mp4"
            video.write_bytes(b"x")
            with mock.patch.dict(os.environ, {"DUBFLOW_ACCELERATOR": "cpu"}):
                self.assertIsNone(hwdecode.for_video("ffmpeg", video))
            self.assertIsNone(hwdecode.for_video("ffmpeg", video, accelerator="cpu"))
            probe.assert_not_called()

    def test_one_probe_per_video_version(self) -> None:
        with TemporaryDirectory() as folder, mock.patch.object(hwdecode, "probe", return_value=GPU) as probe, \
                mock.patch.object(hwdecode.sys, "platform", "win32"), mock.patch.dict(os.environ, {"DUBFLOW_ACCELERATOR": ""}):
            video = Path(folder) / "v.mp4"
            video.write_bytes(b"x")
            self.assertIs(hwdecode.for_video("ffmpeg", video), GPU)
            self.assertIs(hwdecode.for_video("ffmpeg", video), GPU)
            self.assertEqual(probe.call_count, 1)
            self.assertIsNone(hwdecode.for_video("ffmpeg", Path(folder) / "missing.mp4"))


class FallbackTests(unittest.TestCase):
    def setUp(self) -> None:
        hwdecode._CACHE.clear()
        self.addCleanup(hwdecode._CACHE.clear)

    def test_a_gpu_read_failing_part_way_goes_on_from_the_cpu(self) -> None:
        hwdecode._CACHE[GPU.key] = GPU

        def make(decode):
            if decode is not None:
                yield from (1, 2)
                raise hwdecode.Failed("lost device")
            yield from (1, 2, 3, 4)

        self.assertEqual(list(hwdecode.resilient(make, GPU)), [1, 2, 3, 4])
        self.assertIsNone(hwdecode._CACHE[GPU.key])  # the video stays on the CPU

    def test_a_read_stops_before_a_frame_through_rebuilt_filters(self) -> None:
        hwdecode._CACHE[GPU.key] = GPU

        def make(decode):
            command = [sys.executable, "-c", FAKE, "gpu" if decode is not None else "cpu"]
            return hwdecode.read(command, decode, lambda stream: (lambda data: data if len(data) == 4 else None)(stream.read(4)))

        got = list(hwdecode.resilient(make, GPU))
        self.assertEqual(got, [bytes([n] * 4) for n in range(5)])  # two from the GPU read, the rest from the CPU's
        self.assertIsNone(hwdecode._CACHE[GPU.key])
        with self.assertRaises(hwdecode.Failed):
            list(make(GPU))
        self.assertEqual(len(list(make(None))), 5)  # a CPU read never looks at the line

    def test_a_failing_cpu_read_names_the_video_when_checked(self) -> None:
        command = [sys.executable, "-c", "import sys; sys.stderr.write('Invalid data found'); sys.exit(1)"]
        with self.assertRaisesRegex(RuntimeError, r"FFmpeg failed \(1\) reading v.mp4: Invalid data found"):
            list(hwdecode.read(command, None, lambda stream: stream.read(4) or None, check=True, name="v.mp4"))
        self.assertEqual(list(hwdecode.read(command, None, lambda stream: stream.read(4) or None)), [])

    def test_a_whole_run_is_redone_when_its_log_shows_a_change(self) -> None:
        with TemporaryDirectory() as folder:
            log = Path(folder) / "ffmpeg-error.log"
            log.write_bytes(b"[vf#0:0] Reconfiguring filter graph because video parameters changed, hwaccel changed\n")
            self.assertTrue(hwdecode.changed(["ffmpeg", *hwdecode.ACCEL, "-i", "v.mp4", "o.mp4"], log))
            self.assertFalse(hwdecode.changed(["ffmpeg", "-i", "v.mp4", "o.mp4"], log))
            log.write_bytes(b"all fine\n")
            self.assertFalse(hwdecode.changed(["ffmpeg", *hwdecode.ACCEL, "-i", "v.mp4", "o.mp4"], log))

    def test_run_or_cpu(self) -> None:
        def run(decode):
            if decode is not None:
                raise hwdecode.Failed("no")
            return "cpu"
        self.assertEqual(hwdecode.run_or_cpu(run, GPU), "cpu")
        self.assertEqual(hwdecode.run_or_cpu(lambda decode: decode, None), None)

    def test_drop_gpu_only_for_a_gpu_argv(self) -> None:
        hwdecode._CACHE[GPU.key] = GPU
        self.assertFalse(hwdecode.drop_gpu(["ffmpeg", "-i", "v.mp4", "out.mp4"]))
        self.assertIs(hwdecode._CACHE[GPU.key], GPU)
        self.assertTrue(hwdecode.drop_gpu(["ffmpeg", *hwdecode.ACCEL, "-ss", "1", "-i", "v.mp4", "out.mp4"]))
        self.assertIsNone(hwdecode._CACHE[GPU.key])
        self.assertFalse(hwdecode.drop_gpu(["ffmpeg", *hwdecode.ACCEL, "-i", "v.mp4", "out.mp4"]))  # already on the CPU

    def test_a_slice_decodes_on_the_gpu_and_retries_its_encoder_on_the_cpu(self) -> None:
        graph = "[0:v]scale=1920:1080,format=yuv420p[video]"
        with mock.patch.object(hwdecode, "for_video", return_value=GPU):
            argv = roughcut.slice_argv(Path("ffmpeg"), Path("v.mp4"), 1.0, 25, graph, "h264_qsv", Path("o.mp4"))
            nvenc = roughcut.slice_argv(Path("ffmpeg"), Path("v.mp4"), 1.0, 25, graph, "h264_nvenc", Path("o.mp4"))
        self.assertEqual(argv[argv.index("-ss") - 4:argv.index("-ss")], list(hwdecode.ACCEL))
        self.assertIn("[0:v]hwdownload,format=nv12,format=yuv420p,scale=1920:1080,format=yuv420p[video]", argv)
        self.assertNotIn("d3d11va", nvenc)
        self.assertIn(graph, nvenc)
        with mock.patch.object(hwdecode, "for_video", return_value=None):
            plain = roughcut.slice_argv(Path("ffmpeg"), Path("v.mp4"), 1.0, 25, graph, "h264_qsv", Path("o.mp4"))
        self.assertIn(graph, plain)
        self.assertNotIn("d3d11va", plain)

        hwdecode._CACHE[("ffmpeg", "v.mp4", 1, 2)] = GPU
        calls: list[list[str]] = []

        def runner(command, work, cancelled):
            calls.append(command)
            if "d3d11va" in command:
                raise ProductError("GPU lost")
            (work / "p.mp4").write_bytes(b"ok")

        def argv_of(name):
            decode = hwdecode._CACHE.get(("ffmpeg", "v.mp4", 1, 2))
            return ["ffmpeg", *hwdecode.inputs(decode), "-i", "v.mp4", "-c:v", name, "p.mp4"]

        with TemporaryDirectory() as folder:
            work = Path(folder)
            used = roughcut._encode(runner, ["h264_qsv", "libopenh264"], "h264_qsv", work, lambda: False, argv_of,
                                    work / "p.mp4", work / "out.mp4")
        self.assertEqual(used, "h264_qsv")  # the same encoder, its source decoded on the CPU
        self.assertEqual(len(calls), 2)
        self.assertNotIn("d3d11va", calls[1])


def h264_encoder(ffmpeg: str) -> str | None:
    names = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    return next((name for name in ("libx264", "libopenh264") if f" {name} " in names), None)


@unittest.skipUnless(FFMPEG and sys.platform == "win32", "needs FFmpeg and Windows (D3D11VA)")
class RealDecodeTests(unittest.TestCase):
    """On a machine whose GPU decodes H.264 into the CPU decoder's frames (the probe says so): GPU reads give the CPU's
    bytes, a 1:1 grey read included. Skipped elsewhere."""

    def test_gpu_reads_match_cpu_reads(self) -> None:
        from engine.dubflow.docu import clean, ingest, look

        encoder = h264_encoder(FFMPEG)
        if encoder is None:
            self.skipTest("no H.264 encoder in this FFmpeg")
        hwdecode._CACHE.clear()
        self.addCleanup(hwdecode._CACHE.clear)
        with TemporaryDirectory() as folder:
            video = Path(folder) / "clip.mp4"
            subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=3",
                            "-c:v", encoder, "-pix_fmt", "yuv420p", str(video)], check=True)
            if hwdecode.for_video(FFMPEG, video) is None:
                self.skipTest("this GPU does not decode the clip into the CPU's frames")
            ffmpeg = Path(FFMPEG)
            gpu = [ingest.gray_frames(ffmpeg, video), look.frames(ffmpeg, video, 2, 640),
                   clean.frames(ffmpeg, video, "scale=320:-2", drop="fps=2", gpu=True)]
            gpu = [[frame.tobytes() for frame in read] for read in gpu]
            with mock.patch.dict(os.environ, {"DUBFLOW_ACCELERATOR": "cpu"}):
                cpu = [ingest.gray_frames(ffmpeg, video), look.frames(ffmpeg, video, 2, 640),
                       clean.frames(ffmpeg, video, "scale=320:-2", drop="fps=2", gpu=True)]
                cpu = [[frame.tobytes() for frame in read] for read in cpu]
        self.assertEqual([len(read) for read in gpu], [75, 6, 6])
        self.assertEqual(gpu, cpu)


class StageTimeTests(unittest.TestCase):
    def test_a_stage_counts_its_child_processes_and_logs_a_line(self) -> None:
        with TemporaryDirectory() as folder:
            run = Path(folder)
            (run / ".dubflow-work").mkdir()
            with stagetime.Stage("scan_sources", run) as stage:
                subprocess.run([sys.executable, "-c", "import time\nend = time.process_time() + 0.6\n"
                                "while time.process_time() < end: pass"], check=True)
            timing = stage.timing
            self.assertEqual(timing["stage"], "scan_sources")
            self.assertTrue(timing["ok"])
            if timing["children"]:
                self.assertGreaterEqual(timing["cpu_s"], 0.5)
            line = json.loads((run / ".dubflow-work" / stagetime.LOG).read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(line, timing)
            with self.assertRaises(ValueError), stagetime.Stage("check_film", run) as failed:
                raise ValueError("boom")
            self.assertFalse(failed.timing["ok"])

    def test_a_stage_without_a_project_folder_still_times(self) -> None:
        with stagetime.Stage("plan_visuals", Path("missing-folder")) as stage:
            pass
        self.assertGreaterEqual(stage.timing["wall_s"], 0.0)

    def test_a_stage_times_its_parts(self) -> None:
        # DE 12 (#1295): check_film took 25-28 min and its line said nothing about where.
        with stagetime.part("outside"):
            pass  # no stage being timed: nothing kept
        with stagetime.Stage("check_film", Path("missing-folder")) as stage:
            for _ in range(2):
                with stagetime.part("text"):
                    end = time.perf_counter() + 0.05
                    while time.perf_counter() < end:
                        pass
            with stagetime.part("read"):
                pass
        parts = stage.timing["parts"]
        self.assertEqual(sorted(parts), ["read", "text"])
        self.assertGreaterEqual(parts["text"]["wall_s"], 0.1)
        self.assertLessEqual(parts["text"]["wall_s"], stage.timing["wall_s"] + 0.05)
        with stagetime.Stage("plan_visuals", Path("missing-folder")) as plain:
            pass
        self.assertNotIn("parts", plain.timing)
        out = stagetime.attach([{"type": "text", "text": "{}"}], stage.timing)
        self.assertEqual(json.loads(out[0]["text"])["timing"]["parts"], parts)

    def test_attach_adds_timing_to_the_result(self) -> None:
        content = [{"type": "text", "text": json.dumps({"state": "COMPLETED"})}, {"type": "image", "data": "x"}]
        timing = {"stage": "s", "wall_s": 2.0, "cpu_s": 5.0, "cores": 2.5, "children": True, "ok": True, "started": "t"}
        out = stagetime.attach(content, timing)
        self.assertEqual(json.loads(out[0]["text"])["timing"], {"wall_s": 2.0, "cpu_s": 5.0, "cores": 2.5, "children": True})
        self.assertEqual(out[1], content[1])
        self.assertEqual(stagetime.attach([{"type": "text", "text": "[1]"}], timing)[0]["text"], "[1]")


if __name__ == "__main__":
    unittest.main()
