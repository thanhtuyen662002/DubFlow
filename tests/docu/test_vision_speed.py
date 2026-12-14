"""Faster frame models and frame reading for the documentary checks (ADR-0077): the same answers, with fakes for the
models so no ONNX Runtime is needed."""
from __future__ import annotations

from pathlib import Path
import threading
import time
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

from engine.dubflow.docu import clean, filmqa
from engine.dubflow.ocr import caption_scan, runtime, textdet

try:
    from test_film_partial import FFMPEG, _counter_film
except ModuleNotFoundError:  # run from the repository root
    from tests.docu.test_film_partial import FFMPEG, _counter_film


class FakeSession:
    """A detector session whose text probability is the input's mean over the channels, so a white block on black
    gives a box; it records the threads it ran on and how many runs overlapped."""

    def __init__(self, record: dict | None = None, delay: float = 0.0):
        self.record = record if record is not None else {}
        self.delay = delay

    def get_inputs(self):
        return [SimpleNamespace(name="x")]

    def run(self, _names, feeds):
        record = self.record
        with record.setdefault("lock", threading.Lock()):
            record["now"] = record.get("now", 0) + 1
            record["most"] = max(record.get("most", 0), record["now"])
        try:
            time.sleep(self.delay)
            tensor = feeds["x"]
            prob = (tensor[0].mean(axis=0) > 1.0).astype(np.float32)
            return [prob[None, None]]
        finally:
            with record["lock"]:
                record["now"] -= 1


def old_scanner(session) -> caption_scan.CaptionScanner:
    """``CaptionScanner`` on ``session``, as ``clean.detect`` used it before ADR-0077."""
    scanner = caption_scan.CaptionScanner.__new__(caption_scan.CaptionScanner)
    scanner.session, scanner.input_name, scanner.ffmpeg = session, "x", None
    return scanner


def old_frame_look(gray):
    """``filmqa.frame_look`` before ADR-0077 (int16 differences, float means)."""
    found = []
    for lines in (gray[2::4], gray[:, 2::4].T):
        values = lines.astype(np.int16)
        one = np.abs(values[:, 1:] - values[:, :-1])
        two = np.abs(values[:, 2:] - values[:, :-2])
        profile = one.mean(axis=0)
        grid = profile[7::8]
        rest = (profile.sum() - grid.sum()) / max(1, len(profile) - len(grid))
        off_grid = np.ones(one.shape[1], bool)
        off_grid[7::8] = False
        detail = float(two.mean())
        found.append((float(one[:, off_grid].mean()) / max(detail, 1e-3), detail, float(grid.mean()) / max(float(rest), 1e-3)))
    return ((found[0][0] + found[1][0]) / 2, (found[0][1] + found[1][1]) / 2, max(found[0][2], found[1][2]))


class RuntimeTests(unittest.TestCase):
    def test_split_shares_the_budget_between_sessions(self):
        self.assertEqual(runtime.split(1), (1, 1))
        self.assertEqual(runtime.split(4), (1, 4))
        self.assertEqual(runtime.split(8)[0] * runtime.split(8)[1] <= 8, True)
        for budget in range(1, 33):
            workers, threads = runtime.split(budget)
            self.assertGreaterEqual(workers, 1)
            self.assertGreaterEqual(threads, 1)
            self.assertLessEqual(workers, runtime.MAX_WORKERS)
            self.assertLessEqual(workers * threads, max(1, budget))

    def test_a_pool_makes_sessions_on_demand_and_shares_them_between_threads(self):
        made = []
        record: dict = {}

        def make():
            made.append(FakeSession(record, delay=0.02))
            return made[-1]

        pool = runtime.Pool(make, 3)
        self.assertEqual(len(made), 1)
        frame = np.zeros((1, 3, 32, 32), np.float32)
        threads = [threading.Thread(target=lambda: [pool.run(None, {"x": frame}) for _ in range(5)]) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertLessEqual(len(made), 3)
        self.assertLessEqual(record["most"], 3)  # one run per session at a time
        self.assertEqual(pool.get_inputs()[0].name, "x")

    def test_a_pool_forgets_a_session_it_could_not_make(self):
        calls = []

        def make():
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("no memory")
            return FakeSession()

        pool = runtime.Pool(make, 2)
        first = pool._take()
        with self.assertRaises(RuntimeError):
            pool._take()
        second = pool._take()  # the failed one does not count against the size
        self.assertIsNot(first, second)

    def test_a_failing_gpu_leaves_the_pool_and_its_work_goes_to_the_cpu(self):
        class Broken(FakeSession):
            device = "GPU"

            def run(self, _names, _feeds):
                raise RuntimeError("device lost")

        cpu = FakeSession()
        cpu.device = "CPU"
        pool = runtime.Pool.ready([cpu, Broken(), Broken()])  # the last one in is taken first
        frame = np.zeros((1, 3, 32, 32), np.float32)
        with mock.patch("sys.stderr"):
            for _ in range(4):
                self.assertEqual(pool.run(None, {"x": frame})[0].shape, (1, 1, 32, 32))
        self.assertIn("device lost", pool.failed["GPU"])
        alone = runtime.Pool.ready([Broken()])
        with self.assertRaises(RuntimeError):
            alone.run(None, {"x": frame})
        cpu_only = runtime.Pool.ready([type("Bad", (FakeSession,), {"device": "CPU", "run": Broken.run})()])
        with self.assertRaises(RuntimeError):  # a CPU failure is the scan's failure
            cpu_only.run(None, {"x": frame})
        self.assertEqual(cpu_only.failed, {})

    def test_ordered_map_keeps_the_order_and_closes_its_source(self):
        closed = []

        def items():
            try:
                yield from range(40)
            finally:
                closed.append(True)

        def slow(n):
            time.sleep(0.001 * (n % 5))
            return n * n

        self.assertEqual(list(runtime.ordered_map(slow, items(), 4)), [n * n for n in range(40)])
        self.assertEqual(closed, [True])
        self.assertEqual(list(runtime.ordered_map(slow, range(7), 1)), [n * n for n in range(7)])
        early = runtime.ordered_map(slow, items(), 3)
        self.assertEqual([next(early) for _ in range(3)], [0, 1, 4])
        early.close()
        self.assertEqual(closed, [True, True])

    def test_ordered_map_raises_where_the_failing_item_is(self):
        def fail_on_five(n):
            if n == 5:
                raise ValueError(n)
            return n

        got = []
        with self.assertRaises(ValueError):
            for value in runtime.ordered_map(fail_on_five, range(20), 3):
                got.append(value)
        self.assertEqual(got, [0, 1, 2, 3, 4])

    def test_sessions_do_not_spin(self):
        entries = {}
        fake = SimpleNamespace(SessionOptions=lambda: SimpleNamespace(
            add_session_config_entry=lambda key, value: entries.__setitem__(key, value)))
        with mock.patch.dict("sys.modules", {"onnxruntime": fake}):
            options = runtime.session_options(3)
        self.assertEqual(options.intra_op_num_threads, 3)
        self.assertEqual(entries, {"session.intra_op.allow_spinning": "0", "session.inter_op.allow_spinning": "0"})


class FakeCompiled:
    def __init__(self, device, requests):
        self.device, self.requests = device, requests

    def property(self, key):
        return str(self.requests) if key == "OPTIMAL_NUMBER_OF_INFER_REQUESTS" else ""

    def request(self):
        session = FakeSession()
        session.device = self.device
        return session


class FakeCore:
    def __init__(self, devices=("CPU", "GPU"), broken=(), requests=None):
        self.listed, self.broken, self.compiled = list(devices), set(broken), []
        self.counts = requests or {"CPU": 3, "GPU": 2}

    def devices(self):
        return self.listed

    def compile(self, path, device, properties):
        from engine.dubflow.ocr.openvino_c import OpenVinoError

        if device in self.broken:
            raise OpenVinoError(f"compiling for {device} failed")
        self.compiled.append((device, dict(properties)))
        return FakeCompiled(device, self.counts.get(device.split(".")[0], 1))


class PlacementTests(unittest.TestCase):
    def setUp(self):
        # The child process's test (ovprobe) passes every device the fake core lists; ovprobe has its own tests.
        tested = lambda *_args, **_kwargs: runtime.openvino_core(None, None).devices()  # noqa: E731
        for patcher in (mock.patch.dict(runtime._COMPILED, clear=True), mock.patch.object(runtime, "_TOLD", set()),
                        mock.patch.object(runtime, "cpu_pool", side_effect=lambda path, budget: (
                            "ort-pool", runtime.Placement("cpu", *runtime.split(budget)))),
                        mock.patch.object(runtime, "tested_devices", side_effect=tested)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.roots = {"app_root": Path("app"), "model_root": Path("models")}

    def place(self, wanted, core=None, error=None, **kwargs):
        def make_core(*_args):
            if error is not None:
                raise error
            return core

        with mock.patch.dict("os.environ", {runtime.ENV_DEVICE: wanted}), \
                mock.patch.object(runtime, "openvino_core", side_effect=make_core), \
                mock.patch("sys.stderr"):
            return runtime.pool(Path("det.onnx"), 8, **{**self.roots, **kwargs})

    def test_devices_follow_the_setting(self):
        self.assertEqual(runtime.openvino_devices("openvino", ["CPU", "GPU"]), ["GPU", "CPU"])
        self.assertEqual(runtime.openvino_devices("openvino", ["CPU", "GPU.0", "GPU.1"]), ["GPU.1", "CPU"])
        self.assertEqual(runtime.openvino_devices("openvino", ["CPU", "GPU"], gpu=False), ["CPU"])
        self.assertEqual(runtime.openvino_devices("openvino-gpu", ["CPU", "GPU"]), ["GPU"])
        self.assertEqual(runtime.openvino_devices("openvino-gpu", ["CPU"]), ["CPU"])
        self.assertEqual(runtime.openvino_devices("openvino-cpu", ["CPU", "GPU"]), ["CPU"])
        self.assertEqual(runtime.openvino_devices("openvino", ["NPU"]), [])

    def test_models_compile_in_float32_with_the_thread_budget_on_the_cpu(self):
        self.assertEqual(runtime.openvino_properties("CPU", 6), {"PERFORMANCE_HINT": "THROUGHPUT",
                                                                 "INFERENCE_PRECISION_HINT": "f32",
                                                                 "INFERENCE_NUM_THREADS": "6"})
        self.assertEqual(runtime.openvino_properties("GPU", 6)["INFERENCE_PRECISION_HINT"], "f32")
        self.assertNotIn("INFERENCE_NUM_THREADS", runtime.openvino_properties("GPU", 6))

    def test_cpu_means_onnx_runtime_and_no_pack(self):
        sessions, placement = self.place("cpu", error=AssertionError("the pack is not touched"))
        self.assertEqual((sessions, placement.device, placement.reason), ("ort-pool", "cpu", None))

    def test_without_install_roots_the_cpu_build_is_used(self):
        sessions, placement = self.place("openvino", error=AssertionError("no pack without roots"), app_root=None)
        self.assertEqual(placement.device, "cpu")

    def test_gpu_and_cpu_run_together(self):
        core = FakeCore()
        sessions, placement = self.place("openvino", core)
        self.assertEqual((placement.device, placement.workers), ("openvino-gpu+cpu", 5))
        self.assertEqual(sorted(device for device, _ in core.compiled), ["CPU", "GPU"])
        self.assertEqual(sorted(sessions._take().device for _ in range(5)), ["CPU"] * 3 + ["GPU"] * 2)
        again, _ = self.place("openvino", core)  # compiled once per process
        self.assertEqual(len(core.compiled), 2)

    def test_a_failing_device_is_left_out_and_any_failure_falls_back(self):
        _sessions, placement = self.place("openvino", FakeCore(broken={"GPU"}))
        self.assertEqual(placement.device, "openvino-cpu")
        runtime._COMPILED.clear()  # a new process
        _sessions, placement = self.place("openvino", FakeCore(broken={"GPU", "CPU"}))
        self.assertEqual(placement.device, "cpu")
        self.assertIn("compiling", placement.reason)
        from engine.dubflow.accelerator.nvidia import AcceleratorUnavailable

        _sessions, placement = self.place("openvino", error=AcceleratorUnavailable("offline"))
        self.assertEqual((placement.device, placement.reason), ("cpu", "offline"))
        _sessions, placement = self.place("auto", error=AcceleratorUnavailable("Windows-only", silent=True))
        self.assertEqual((placement.device, placement.reason), ("cpu", None))

    def test_auto_is_openvino_on_the_cpu(self):
        core = FakeCore()
        _sessions, placement = self.place("auto", core)
        self.assertEqual((placement.device, [device for device, _ in core.compiled]), ("openvino-cpu", ["CPU"]))

    def test_auto_puts_the_text_detector_on_the_gpu_else_the_cpu(self):
        # #1289: the same boxes for 55-63% fewer CPU seconds on an Iris Xe.
        core = FakeCore()
        _sessions, placement = self.place("auto", core, auto=runtime.DETECTOR_AUTO)
        self.assertEqual((placement.device, [device for device, _ in core.compiled]), ("openvino-gpu", ["GPU"]))
        runtime._COMPILED.clear()
        _sessions, placement = self.place("auto", FakeCore(devices=("CPU",)), auto=runtime.DETECTOR_AUTO)
        self.assertEqual(placement.device, "openvino-cpu")
        runtime._COMPILED.clear()
        _sessions, placement = self.place("auto", FakeCore(broken={"GPU"}), auto=runtime.DETECTOR_AUTO)
        self.assertEqual(placement.device, "openvino-cpu")
        runtime._COMPILED.clear()
        core = FakeCore()
        _sessions, placement = self.place("openvino-cpu", core, auto=runtime.DETECTOR_AUTO)
        self.assertEqual(placement.device, "openvino-cpu", "the setting still wins")
        with mock.patch.object(runtime, "pool", return_value=(object(), runtime.Placement("cpu", 1, 4))) as made, \
                mock.patch("engine.dubflow.ocr.textdet.TextDetector"):
            runtime.text_detector(Path("det.onnx"), threads=4, **self.roots)
        self.assertEqual(made.call_args.kwargs["auto"], runtime.DETECTOR_AUTO)

    def test_check_films_every_frame_detector_runs_on_the_gpu_and_the_cpu(self):
        # #1295: twice the frames a second of the GPU alone, the same boxes; the CPU alone without a GPU.
        core = FakeCore()
        _sessions, placement = self.place("auto", core, auto=runtime.FRAME_DETECTOR_AUTO)
        self.assertEqual((placement.device, [device for device, _ in core.compiled]), ("openvino-gpu+cpu", ["GPU", "CPU"]))
        runtime._COMPILED.clear()
        _sessions, placement = self.place("auto", FakeCore(devices=("CPU",)), auto=runtime.FRAME_DETECTOR_AUTO)
        self.assertEqual(placement.device, "openvino-cpu")
        runtime._COMPILED.clear()
        _sessions, placement = self.place("openvino-gpu", FakeCore(), auto=runtime.FRAME_DETECTOR_AUTO)
        self.assertEqual(placement.device, "openvino-gpu", "the setting still wins")
        with mock.patch.object(runtime, "pool", return_value=(object(), runtime.Placement("cpu", 1, 4))) as made, \
                mock.patch("engine.dubflow.ocr.textdet.TextDetector"):
            runtime.text_detector(Path("det.onnx"), threads=4, auto=runtime.FRAME_DETECTOR_AUTO, **self.roots)
        self.assertEqual(made.call_args.kwargs["auto"], runtime.FRAME_DETECTOR_AUTO)

    def test_the_recogniser_stays_off_the_gpu_and_keeps_its_characters(self):
        core = FakeCore()
        meta = SimpleNamespace(get_modelmeta=lambda: SimpleNamespace(custom_metadata_map={"character": "a\nb"}))
        with mock.patch.object(runtime, "cpu_session", return_value=meta), \
                mock.patch.dict("os.environ", {runtime.ENV_DEVICE: "openvino"}), \
                mock.patch.object(runtime, "openvino_core", return_value=core), mock.patch("sys.stderr"):
            reader = runtime.recognizer(Path("rec.onnx"), threads=4, **self.roots)
        self.assertEqual([device for device, _ in core.compiled], ["CPU"])
        self.assertEqual(reader.characters, ["blank", "a", "b", " "])


class TextDetectorTests(unittest.TestCase):
    def frames(self):
        rng = np.random.default_rng(3)
        out = []
        for height, width in ((360, 640), (858, 1524), (101, 75), (32, 64)):
            frame = rng.integers(0, 60, (height, width, 3), dtype=np.uint8)
            frame[height // 4: height // 4 + max(3, height // 10), width // 8: width // 2] = 250
            frame[-max(2, height // 12):, width // 3:] = 240
            out.append(frame)
        return out

    def test_the_input_tensor_is_the_padded_normalised_frame(self):
        detector = textdet.TextDetector(FakeSession())
        mean, std = np.array(caption_scan.MEAN, np.float32), np.array(caption_scan.STD, np.float32)
        for frame in self.frames():
            height, width = frame.shape[:2]
            pad_h, pad_w = (height + 31) // 32 * 32, (width + 31) // 32 * 32
            padded = np.zeros((pad_h, pad_w, 3), np.uint8)
            padded[:height, :width] = frame
            expected = ((padded.astype(np.float32) / 255 - mean) / std).transpose(2, 0, 1)[None]
            np.testing.assert_array_equal(detector.tensor(frame, pad_h, pad_w), expected)

    def test_boxes_are_the_boxes_clean_detect_gave(self):
        new = textdet.TextDetector(FakeSession())
        old = old_scanner(FakeSession())
        for frame in self.frames():
            found = clean.detect(new, frame)
            self.assertEqual(found, _old_detect(old, frame))
            self.assertTrue(found or frame.shape[0] < 40, frame.shape)


def _old_detect(scanner, rgb):
    """``clean.detect`` before ADR-0077 (pad, ``CaptionScanner.detect``, fractions of the unpadded frame)."""
    height, width = rgb.shape[:2]
    pad_h, pad_w = (height + 31) // 32 * 32, (width + 31) // 32 * 32
    padded = np.zeros((pad_h, pad_w, 3), np.uint8)
    padded[:height, :width] = rgb
    found = []
    for box in scanner.detect(padded, 0.0, pad_h / height):
        x, w = box.x * pad_w / width, box.w * pad_w / width
        if x >= 1 or box.y >= 1:
            continue
        found.append([round(x, 4), round(box.y, 4), round(min(w, 1 - x), 4), round(min(box.h, 1 - box.y), 4)])
    return found


class FrameLookTests(unittest.TestCase):
    def test_frame_look_is_unchanged_bit_for_bit(self):
        rng = np.random.default_rng(11)
        frames = [rng.integers(0, 256, (1080, 1920), dtype=np.uint8) for _ in range(3)]
        frames += [np.zeros((1080, 1920), np.uint8), np.full((1080, 1920), 255, np.uint8)]
        smooth = np.add.outer(np.arange(1080) // 3, np.arange(1920) // 5).astype(np.uint8)
        blocky = np.repeat(np.repeat(rng.integers(0, 256, (135, 240), dtype=np.uint8), 8, axis=0), 8, axis=1)
        frames += [smooth, blocky, np.ascontiguousarray(rng.integers(0, 256, (540, 960), dtype=np.uint8))]
        for gray in frames:
            self.assertEqual(filmqa.frame_look(gray), old_frame_look(gray))

    def test_blur_measures_frames_in_order_on_several_threads(self):
        frames = [np.full((1080, 1920), n * 20, np.uint8) for n in range(9)]
        seen = []

        def look(gray):
            seen.append(threading.get_ident())
            return (float(gray[0, 0]), 1.0, 1.0)

        judged = []
        with mock.patch.object(filmqa, "frame_look", side_effect=look), \
                mock.patch.object(filmqa, "judge_blur", side_effect=lambda samples, *_a: judged.append(samples) or {}):
            result = filmqa.blur(Path("ffmpeg"), Path("film.mp4"), [], frame_source=lambda *_a, **_k: iter(frames),
                                 workers=3)
        self.assertEqual(result["frames"], 9)
        self.assertEqual([row[0] for row in judged[0]], [round(n / filmqa.FPS, 3) for n in range(9)])
        self.assertEqual([row[1] for row in judged[0]], [n * 20.0 for n in range(9)])


class BlockTests(unittest.TestCase):
    def test_frame_index_is_the_frame_frame_at_reads(self):
        self.assertEqual(filmqa.frame_index(0.0), 0)
        self.assertEqual(filmqa.frame_index(1 / 30), 1)
        self.assertEqual(filmqa.frame_index(0.5), 15)
        self.assertEqual(filmqa.frame_index(0.51), 16)
        # 10.067 s is past frame 302 (10.0667 s): the seek keeps frame 303, as frame_at does.
        self.assertEqual(filmqa.frame_index(round(10 + 2 / 30, 3)), 303)
        self.assertEqual(filmqa.frame_index(10.0666), 303)  # FFmpeg is given 10.067
        self.assertEqual(filmqa.frame_index(10 + 2 / 30), 303)
        self.assertEqual(filmqa.frame_index(-1.0), 0)

    def test_blocks_join_frames_close_together(self):
        gap = int(filmqa.BLOCK_GAP * filmqa.FPS)
        self.assertEqual(filmqa._blocks([5, 1, 5, 1 + gap, 2 + 3 * gap]), [[1, 5, 1 + gap], [2 + 3 * gap]])
        self.assertEqual(filmqa._blocks(range(5), most=2), [[0, 1], [2, 3], [4]])
        self.assertEqual(filmqa._blocks([]), [])


class FilmDecodeTests(unittest.TestCase):
    def test_check_film_decodes_on_the_cpu(self):
        # #1295: on the Iris Xe the GPU decoder took 3.4 times the CPU's wall time for the cut scan.
        self.assertFalse(filmqa.GPU_DECODE)
        with mock.patch("engine.dubflow.media.hwdecode.for_video") as probe:
            self.assertIsNone(filmqa._decoder(Path("ffmpeg"), Path("film.mp4")))
            probe.assert_not_called()
            with mock.patch.object(filmqa, "GPU_DECODE", True):
                self.assertIs(filmqa._decoder(Path("ffmpeg"), Path("film.mp4")), probe.return_value)


@unittest.skipUnless(FFMPEG, "needs FFmpeg")
class FramesAtTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.film = _counter_film(Path(self.temp.name))

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def number(frame) -> int:
        values = np.asarray(frame, dtype=np.float32)
        return int(round(float(np.argmax(values.sum(axis=2)[60:].mean(axis=0))) / 10))

    def test_frames_at_gives_the_frames_frame_at_reads(self):
        times = [0.0, 0.1, 0.5, 0.51, 1.0, 1.4, 2.033, 2.9, 2.98, 5.0]
        with mock.patch.object(filmqa, "BLOCK_GAP", 0.6):  # several blocks in a 3 s film
            got = dict(filmqa.frames_at(Path(FFMPEG), self.film, [filmqa.frame_index(t) for t in times]))
        for t in times:
            here = filmqa.frame_at(Path(FFMPEG), self.film, t)
            n = filmqa.frame_index(t)
            if here is None:
                self.assertNotIn(n, got, t)
                continue
            self.assertEqual(self.number(got[n]), n, t)
            np.testing.assert_array_equal(got[n], here)

    def test_a_long_run_of_frames_is_read_whole(self):
        folder = Path(self.temp.name) / "long"
        folder.mkdir()
        film = _counter_film(folder, 5.0)
        got = list(filmqa.frames_at(Path(FFMPEG), film, range(150)))  # more frames than one select expression takes
        self.assertEqual([n for n, _ in got], list(range(150)))
        self.assertEqual([self.number(rgb) for n, rgb in got if n < 90], list(range(90)))
        self.assertTrue(all(len(block) <= filmqa.BLOCK_FRAMES for block in filmqa._blocks(range(150))))

    def test_a_failed_ffmpeg_raises_instead_of_reading_as_no_frames(self):
        missing = Path(self.temp.name) / "missing.mp4"
        with self.assertRaisesRegex(RuntimeError, "FFmpeg failed"):
            list(filmqa.frames_at(Path(FFMPEG), missing, [3, 4]))
        self.assertEqual(list(clean.frames(Path(FFMPEG), missing, "null")), [])  # other callers: unchanged
        with self.assertRaisesRegex(RuntimeError, "FFmpeg failed"):
            list(clean.frames(Path(FFMPEG), self.film, "no_such_filter", check=True))

    def test_read_text_reads_neighbours_only_around_hits(self):
        read = []

        class Readers:
            workers = 2

            def read(self, rgb, min_score=0.0):
                n = FramesAtTests.number(rgb)
                read.append(n)
                return [("TEXT", 0.9, (0, 0, 10, 10))] if n in (15, 45) else []

        at_once = []
        real_map = filmqa.ordered_map

        def counted(work, items, workers):
            at_once.append(workers)
            return real_map(work, items, workers)

        with mock.patch.object(filmqa, "ordered_map", side_effect=counted):
            found = filmqa.read_text(Path(FFMPEG), self.film, [0.5, 1.0, 1.5, 2.5], Readers(), 3.0)
        self.assertEqual([item["time"] for item in found], [0.5, 1.5])
        self.assertEqual(sorted(read), sorted([15, 30, 45, 75, 3, 27, 33, 57]))
        self.assertEqual(found[0]["reads"][0]["box"], [0.0, 0.0, round(10 / 960, 4), round(10 / 90, 4)])
        # #1295: frames are recognised on the CPU while others wait on the detector.
        self.assertEqual(set(at_once), {filmqa.READ_WORKERS})


if __name__ == "__main__":
    unittest.main()
