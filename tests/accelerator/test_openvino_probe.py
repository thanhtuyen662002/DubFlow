"""OpenVINO's devices are tried in a child process before a DubFlow process loads them (#1307).

2026-12-14: on a tester's PC, plan_visuals' first text scan ended the MCP server with ``exit status 0xc0000005`` (an
access violation in native code: OpenVINO runs in-process through ctypes, the text detector on the GPU by default) and
every later tool call failed. A crash in the child now only keeps that device, or OpenVINO, out of use.
"""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from engine.dubflow.accelerator.nvidia import AcceleratorUnavailable
from engine.dubflow.ocr import ovprobe, runtime

CRASH = 0xC0000005


class Child:
    """The child's answers, one per run; records the arguments of each run."""

    def __init__(self, *answers):
        self.answers, self.runs = list(answers), []

    def __call__(self, argv):
        self.runs.append(list(argv))
        return self.answers.pop(0)


class ProbeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.pack = Path(temp.name) / "accelerators" / "openvino-v1"
        self.pack.mkdir(parents=True)
        self.model = Path(temp.name) / "det.onnx"
        self.model.write_bytes(b"onnx")
        for patcher in (mock.patch("engine.dubflow.accelerator.openvino.prepare", return_value=self.pack),
                        mock.patch.object(ovprobe, "drivers", return_value="Intel(R) Iris(R) Xe Graphics=31.0.101.5186")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def probe(self, child, wanted="openvino-gpu", gpu=True, sample=runtime.DETECTOR_SAMPLE):
        return ovprobe.tested(Path("app"), Path("models"), self.model, wanted, gpu, sample, runner=child)

    def test_a_gpu_that_crashes_the_child_is_not_used_and_the_cpu_is(self):
        child = Child((['listed ["CPU", "GPU"]', "try GPU"], CRASH), (['listed ["CPU", "GPU"]', "try CPU", "ok CPU", "done"], 0))
        self.assertEqual(self.probe(child), ["CPU"])
        self.assertEqual(child.runs[0][3:], ["openvino-gpu", "1", "", "[1, 3, 544, 960]"])
        self.assertEqual(child.runs[1][5], "GPU", "the second child skips the device that crashed the first")
        record = json.loads((self.pack / ovprobe.PROBE_FILE).read_text(encoding="utf-8"))
        self.assertEqual(record["models"]["det.onnx|4"], {"GPU": "crashed (exit code 0xC0000005)", "CPU": "ok"})
        self.assertEqual(self.probe(Child()), ["CPU"], "kept: the next process starts no child")

    def test_devices_that_pass_are_given_in_listing_order(self):
        child = Child((['listed ["CPU", "GPU.0", "GPU.1"]', "try GPU.1", "ok GPU.1", "try CPU", "ok CPU", "done"], 0))
        self.assertEqual(self.probe(child, wanted="openvino"), ["CPU", "GPU.1"])
        # Another model of the same process is tried on its own; the listing is kept.
        recogniser = self.model.with_name("rec.onnx")
        recogniser.write_bytes(b"rec")
        child = Child((['listed ["CPU", "GPU.0", "GPU.1"]', "try CPU", "ok CPU", "done"], 0))
        self.assertEqual(ovprobe.tested(Path("app"), Path("models"), recogniser, "openvino", False, runner=child), ["CPU"])
        self.assertEqual(child.runs[0][3:], ["openvino", "0", "", ""])

    def test_a_crash_while_loading_keeps_openvino_out_until_the_driver_changes(self):
        child = Child(([], CRASH))
        with self.assertRaisesRegex(AcceleratorUnavailable, "while loading .*0xC0000005"):
            self.probe(child)
        with self.assertRaisesRegex(AcceleratorUnavailable, "0xC0000005"):
            self.probe(Child())
        with mock.patch.object(ovprobe, "drivers", return_value="Intel(R) Iris(R) Xe Graphics=32.0.101.6000"):
            self.assertEqual(self.probe(Child((['listed ["CPU", "GPU"]', "try GPU", "ok GPU", "try CPU", "ok CPU", "done"], 0))),
                             ["CPU", "GPU"])

    def test_a_hung_child_is_a_crashed_device(self):
        child = Child((['listed ["CPU", "GPU"]', "try GPU"], None), (["try CPU", "ok CPU", "done"], 0))
        self.assertEqual(self.probe(child), ["CPU"])
        record = json.loads((self.pack / ovprobe.PROBE_FILE).read_text(encoding="utf-8"))
        self.assertIn("no answer in 300 s", record["models"]["det.onnx|4"]["GPU"])

    def test_a_refusal_reported_by_openvino_is_not_kept(self):
        child = Child((["unavailable OpenVINO 2026.4.0 is not the pinned 2026.5.1"], 0))
        with self.assertRaisesRegex(AcceleratorUnavailable, "pinned"):
            self.probe(child)
        child = Child((['listed ["CPU"]', "try CPU", "ok CPU", "done"], 0))
        self.assertEqual(self.probe(child), ["CPU"], "tried again by the next process")

    def test_a_device_openvino_refuses_is_failed_not_crashed(self):
        child = Child((['listed ["CPU", "GPU"]', "try GPU", 'failed GPU compiling for GPU failed', "try CPU", "ok CPU", "done"], 0))
        self.assertEqual(self.probe(child), ["CPU"])
        record = json.loads((self.pack / ovprobe.PROBE_FILE).read_text(encoding="utf-8"))
        self.assertEqual(record["models"]["det.onnx|4"]["GPU"], "failed: compiling for GPU failed")

    def test_a_crash_after_every_device_passed_still_uses_them(self):
        child = Child((['listed ["CPU", "GPU"]', "try GPU", "ok GPU", "try CPU", "ok CPU"], CRASH))
        self.assertEqual(self.probe(child), ["CPU", "GPU"])

    def test_no_record_is_read_or_written_through_a_link(self):
        target = self.pack / "elsewhere.json"
        target.write_text("{}", encoding="utf-8")
        try:
            (self.pack / ovprobe.PROBE_FILE).symlink_to(target)
        except OSError:
            self.skipTest("symlinks need developer mode here")
        child = Child((['listed ["CPU"]', "try CPU", "ok CPU", "done"], 0))
        self.assertEqual(self.probe(child), ["CPU"])
        self.assertEqual(target.read_text(encoding="utf-8"), "{}")

    def test_the_child_runs_isolated_and_answers_in_lines(self):
        # The real child process: this runtime, -I, this file as a script. With no pack manifest at its app root it
        # reports OpenVINO's refusal as a line, on every OS.
        with TemporaryDirectory() as temp:
            lines, code = ovprobe.run_child([temp, temp, str(Path(temp) / "det.onnx"), "openvino-gpu", "1", "", ""])
        self.assertEqual(code, 0, lines)
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith("unavailable "), lines)

    def test_exit_codes_read_as_windows_shows_them(self):
        self.assertEqual(ovprobe.code_text(CRASH), "exit code 0xC0000005")
        self.assertEqual(ovprobe.code_text(-1073741819), "exit code 0xC0000005")
        self.assertEqual(ovprobe.code_text(1), "exit code 1")
        self.assertEqual(ovprobe.code_text(None), "no answer in 300 s")


class PoolTests(unittest.TestCase):
    def test_openvino_is_not_loaded_in_process_when_its_test_crashed(self):
        crashed = AcceleratorUnavailable("OpenVINO stopped its test process while loading (exit code 0xC0000005)")
        with mock.patch.dict(runtime._COMPILED, clear=True), mock.patch.object(runtime, "_TOLD", set()), \
                mock.patch.object(runtime, "tested_devices", side_effect=crashed), \
                mock.patch.object(runtime, "openvino_core", side_effect=AssertionError("never loaded here")), \
                mock.patch.object(runtime, "cpu_pool", return_value=("ort-pool", runtime.Placement("cpu", 2, 2))), \
                mock.patch.dict("os.environ", {runtime.ENV_DEVICE: "auto"}), mock.patch("sys.stderr"):
            sessions, placement = runtime.pool(Path("det.onnx"), 4, app_root=Path("app"), model_root=Path("models"),
                                               auto=runtime.DETECTOR_AUTO, sample=runtime.DETECTOR_SAMPLE)
        self.assertEqual((sessions, placement.device), ("ort-pool", "cpu"))
        self.assertIn("0xC0000005", placement.reason)

    def test_only_tested_devices_are_compiled_here(self):
        class Core:
            def __init__(self):
                self.compiled = []

            def devices(self):
                raise AssertionError("devices are listed in the child, not here")

            def compile(self, path, device, properties):
                self.compiled.append(device)

                class Compiled:
                    def property(self, key):
                        return "1"

                    def request(self):
                        return mock.Mock(device=device)
                return Compiled()

        core = Core()
        with mock.patch.dict(runtime._COMPILED, clear=True), mock.patch.object(runtime, "_TOLD", set()), \
                mock.patch.object(runtime, "tested_devices", return_value=["CPU"]) as tested, \
                mock.patch.object(runtime, "openvino_core", return_value=core), \
                mock.patch.dict("os.environ", {runtime.ENV_DEVICE: "auto"}), mock.patch("sys.stderr"):
            _sessions, placement = runtime.pool(Path("det.onnx"), 4, app_root=Path("app"), model_root=Path("models"),
                                                auto=runtime.DETECTOR_AUTO, sample=runtime.DETECTOR_SAMPLE)
        self.assertEqual((placement.device, core.compiled), ("openvino-cpu", ["CPU"]))
        self.assertEqual(tested.call_args.args[3:], ("openvino-gpu", True, runtime.DETECTOR_SAMPLE))


if __name__ == "__main__":
    unittest.main()
