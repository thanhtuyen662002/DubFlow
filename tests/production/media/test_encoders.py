"""A GPU encoder is chosen only when a real test encode succeeds; the CPU encoders always remain (#1075)."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from engine.dubflow import resources  # noqa: E402
from engine.dubflow.media import encoders  # noqa: E402


def _exits(code: int):
    """A stand-in for FFmpeg's test encode that exits with ``code``."""
    return mock.patch.object(encoders.subprocess, "run", return_value=subprocess.CompletedProcess([], code, b"", b""))


def _works(*names: str):
    """A stand-in for FFmpeg's test encodes: only the encoders in ``names`` succeed."""
    def run(argv, **_kwargs):
        chosen = argv[argv.index("-c:v") + 1]
        working = chosen in names or ("-hw_encoding" in argv and "h264_mf_hw" in names)
        return subprocess.CompletedProcess(argv, 0 if working else 1, b"", b"")
    return mock.patch.object(encoders.subprocess, "run", side_effect=run)


class ChoiceTests(unittest.TestCase):
    def setUp(self) -> None:
        encoders._CACHE.clear()
        self.ffmpeg = Path(tempfile.mkdtemp()) / "ffmpeg.exe"

    def test_every_working_gpu_encoder_goes_first_in_vendor_order(self):
        with _exits(0) as run:
            chain = ("h264_nvenc", "h264_qsv", "h264_amf", "h264_mf_hw", "libopenh264", "h264_mf")
            self.assertEqual(encoders.h264_encoders(self.ffmpeg), chain)
            self.assertEqual(encoders.h264_encoders(self.ffmpeg), chain)
        self.assertEqual(run.call_count, 4)  # One test encode per GPU encoder, cached per executable.
        nvenc = run.call_args_list[0].args[0]
        self.assertEqual(nvenc[nvenc.index("-hwaccel") + 1], "cuda")
        self.assertEqual(nvenc[nvenc.index("-c:v") + 1], "h264_nvenc")
        hardware_mf = run.call_args_list[3].args[0]
        self.assertEqual(hardware_mf[hardware_mf.index("-c:v") + 1], "h264_mf")
        self.assertEqual(hardware_mf[hardware_mf.index("-hw_encoding") + 1], "1")

    def test_an_intel_laptop_gets_quick_sync_then_media_foundation_hardware(self):
        # The owner's machine (Iris Xe, no NVIDIA, no AMD), as the shipped FFmpeg answers there.
        with _works("h264_qsv", "h264_mf_hw"):
            self.assertEqual(encoders.h264_encoders(self.ffmpeg), ("h264_qsv", "h264_mf_hw", "libopenh264", "h264_mf"))

    def test_the_test_encode_uses_the_films_and_a_renders_own_options(self):
        argv = encoders.probe_argv(self.ffmpeg, "h264_qsv")
        outputs = [index for index, item in enumerate(argv) if item == "-c:v"]
        self.assertEqual(len(outputs), 2)
        self.assertEqual(argv[outputs[0]:outputs[1]], [*encoders.film_args("h264_qsv"), "-f", "null", "-"])
        self.assertEqual(argv[outputs[1]:], [*encoders.rate_args("h264_qsv", 2_000_000), "-f", "null", "-"])

    def test_a_failed_test_encode_or_missing_ffmpeg_keeps_the_cpu_encoders(self):
        with _exits(1):
            self.assertEqual(encoders.h264_encoders(self.ffmpeg), ("libopenh264", "h264_mf"))
        encoders._CACHE.clear()
        self.assertEqual(encoders.h264_encoders(self.ffmpeg), ("libopenh264", "h264_mf"))  # Real call: no such file.
        self.assertFalse(encoders.nvenc_available(self.ffmpeg))

    def test_cpu_choice_skips_the_probe_and_prefers_openh264(self):
        with _exits(0) as run:
            self.assertEqual(encoders.h264_encoders(self.ffmpeg, "cpu"), ("libopenh264", "h264_mf"))
            with mock.patch.dict(os.environ, {"DUBFLOW_ACCELERATOR": "cpu"}):
                self.assertEqual(encoders.h264_encoders(self.ffmpeg), encoders.CPU_ENCODERS)
        run.assert_not_called()

    def test_labels_name_the_gpu(self):
        self.assertEqual([encoders.label(name) for name in encoders.HARDWARE_ENCODERS],
                         ["GPU NVIDIA", "GPU Intel", "GPU AMD", "GPU"])
        self.assertEqual({encoders.label(name) for name in encoders.CPU_ENCODERS}, {"CPU"})


class ArgumentTests(unittest.TestCase):
    def test_nvenc_rate_control_and_gpu_decode(self):
        args = encoders.rate_args("h264_nvenc", "8M")
        self.assertEqual(args[:4], ["-c:v", "h264_nvenc", "-b:v", "8M"])
        self.assertEqual(args[args.index("-maxrate") + 1], "12000000")
        self.assertEqual(args[args.index("-rc") + 1], "vbr")
        self.assertEqual(args[args.index("-profile:v") + 1], "high")
        self.assertEqual(encoders.decode_args("h264_nvenc"), ["-hwaccel", "cuda"])
        self.assertEqual(encoders.decode_args("h264_mf"), [])
        self.assertEqual(encoders.decode_args("h264_qsv"), [])

    def test_every_encoder_but_media_foundation_in_software_is_high_profile(self):
        expected = {
            "h264_qsv": ["-c:v", "h264_qsv", "-b:v", "3000000", "-maxrate", "4500000", "-bufsize", "6000000",
                         "-preset", "veryslow", "-profile:v", "high", "-pix_fmt", "nv12"],
            "h264_amf": ["-c:v", "h264_amf", "-usage", "transcoding", "-quality", "quality", "-rc", "vbr_peak", "-b:v", "3000000",
                         "-maxrate", "4500000", "-bufsize", "6000000", "-profile:v", "high", "-pix_fmt", "nv12"],
            "h264_mf_hw": ["-c:v", "h264_mf", "-hw_encoding", "1", "-b:v", "3000000", "-profile:v", "100", "-pix_fmt", "nv12"],
            "libopenh264": ["-c:v", "libopenh264", "-b:v", "3000000", "-maxrate", "4500000", "-bufsize", "6000000",
                            "-profile:v", "high", "-pix_fmt", "yuv420p"],
            # Media Foundation in software refuses any profile ("Invalid argument"): Constrained Baseline only.
            "h264_mf": ["-c:v", "h264_mf", "-b:v", "3000000", "-pix_fmt", "yuv420p"],
        }
        for encoder, args in expected.items():
            with self.subTest(encoder=encoder):
                self.assertEqual(encoders.rate_args(encoder, 3_000_000), args)
                self.assertEqual(args[-2:], encoders.rate_args(encoder, "3M")[-2:])  # The pixel format always comes last.

    def test_the_film_is_encoded_at_youtube_upload_quality(self):
        self.assertEqual(encoders.film_args("h264_qsv"),
                         ["-c:v", "h264_qsv", "-global_quality", "16", "-preset", "veryslow", "-profile:v", "high", "-pix_fmt", "nv12"])
        nvenc = encoders.film_args("h264_nvenc")
        self.assertEqual(nvenc[nvenc.index("-cq") + 1], "18")
        self.assertEqual(nvenc[nvenc.index("-b:v") + 1], "0")  # Constant quality, capped:
        self.assertEqual(nvenc[nvenc.index("-maxrate") + 1], "40000000")
        self.assertEqual(nvenc[nvenc.index("-profile:v") + 1], "high")
        for encoder in ("h264_amf", "h264_mf_hw", "libopenh264", "h264_mf"):
            with self.subTest(encoder=encoder):
                self.assertEqual(encoders.film_args(encoder), encoders.rate_args(encoder, 20_000_000))

    @unittest.skipUnless(os.environ.get("DUBFLOW_TEST_FFMPEG"), "set DUBFLOW_TEST_FFMPEG to a real ffmpeg.exe to run")
    def test_the_shipped_ffmpeg_encodes_the_film_and_a_render_with_openh264_high_profile(self):
        ffmpeg = os.environ["DUBFLOW_TEST_FFMPEG"]
        encoders._CACHE.clear()
        chain = encoders.h264_encoders(ffmpeg)  # Whatever GPU the machine has, the CPU encoders close the chain.
        self.assertEqual(chain[-2:], ("libopenh264", "h264_mf"))
        self.assertTrue(set(chain[:-2]) <= set(encoders.HARDWARE_ENCODERS))
        result = subprocess.run(encoders.probe_argv(ffmpeg, "libopenh264"), capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr[-400:])
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "film.mp4"
            made = subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                                   "testsrc2=s=640x360:r=30:d=0.5", *encoders.film_args("libopenh264"), str(out)],
                                  capture_output=True, timeout=60)
            self.assertEqual(made.returncode, 0, made.stderr[-400:])
            ffprobe = Path(ffmpeg).with_name("ffprobe.exe" if ffmpeg.lower().endswith(".exe") else "ffprobe")
            if ffprobe.is_file():
                profile = subprocess.run([str(ffprobe), "-v", "error", "-show_entries", "stream=profile", "-of", "csv=p=0", str(out)],
                                         capture_output=True, text=True, timeout=60).stdout.strip()
                self.assertEqual(profile, "High")


class ThreadBudgetTests(unittest.TestCase):
    def test_parts_rendered_at_once_share_the_machine_even_when_unset(self):
        with mock.patch.dict(os.environ, {}, clear=False), mock.patch("engine.dubflow.resources.machine_threads", return_value=12):
            os.environ.pop("DUBFLOW_THREADS", None)
            self.assertEqual(resources.part_thread_args(4), ["-threads", "3", "-filter_threads", "3"])
            os.environ["DUBFLOW_THREADS"] = "4"
            self.assertEqual(resources.part_thread_args(3), ["-threads", "1", "-filter_threads", "1"])

    def test_unset_keeps_each_stage_default_and_ffmpeg_auto(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DUBFLOW_THREADS", None)
            self.assertIsNone(resources.configured())
            self.assertEqual(resources.cpu_threads(4), min(4, resources.machine_threads()))
            self.assertEqual(resources.ffmpeg_thread_args(), [])

    def test_all_and_a_number_bound_every_stage(self):
        machine = resources.machine_threads()
        with mock.patch.dict(os.environ, {"DUBFLOW_THREADS": "all"}):
            self.assertEqual(resources.cpu_threads(4), machine)
        with mock.patch.dict(os.environ, {"DUBFLOW_THREADS": "1"}):
            self.assertEqual(resources.cpu_threads(8), 1)
            self.assertEqual(resources.ffmpeg_thread_args(), ["-threads", "1", "-filter_threads", "1"])
        with mock.patch.dict(os.environ, {"DUBFLOW_THREADS": str(machine + 50)}):
            self.assertEqual(resources.configured(), machine)
        with mock.patch.dict(os.environ, {"DUBFLOW_THREADS": "nonsense"}):
            self.assertIsNone(resources.configured())

    @unittest.skipUnless(os.environ.get("DUBFLOW_TEST_FFMPEG"), "set DUBFLOW_TEST_FFMPEG to a real ffmpeg.exe to run")
    def test_the_shipped_ffmpeg_accepts_the_thread_options(self):
        result = subprocess.run([os.environ["DUBFLOW_TEST_FFMPEG"], "-hide_banner", "-v", "error", "-nostdin",
                                 "-f", "lavfi", "-i", "testsrc=s=320x240:d=0.5", "-vf", "scale=160:-2",
                                 *encoders.rate_args("libopenh264", 1_000_000), "-threads", "2", "-filter_threads", "2",
                                 "-filter_complex_threads", "2", "-f", "null", "-"], capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr[-400:])


if __name__ == "__main__":
    unittest.main()
