"""The rough cut's footage slices encoded side by side (ADR-0078)."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest

from engine.dubflow.docu import roughcut
from engine.dubflow.product.job import Cancelled, ProductError


class LaneTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.work = Path(self.temp.name)
        self.left: list[int] = []

    def tearDown(self):
        self.temp.cleanup()

    def encode(self, runner, count=6, at_once=3, cancelled=lambda: False):
        self.made, waiting = [("map.mp4", None, None, {}, "gpu", None)], []
        for index in range(1, count + 1):
            name, ass = f"slice-{index:04d}.mp4", f"slice-{index:04d}.ass" if index % 2 else None
            if ass:
                (self.work / ass).write_text(name, encoding="utf-8")
            make = lambda chosen, name=name, ass=ass: ["x", chosen, ass or "-", str(self.work / f"{name}.partial.mp4")]  # noqa: E731
            waiting.append(roughcut._Waiting(len(self.made), name, make, ass))
            self.made.append((name, make, self.work / f"slice-{index:04d}.json", {"n": index}, "gpu", runner))
        return roughcut._encode_waiting(waiting, self.made, at_once, encoders=("gpu", "cpu"), encoder="gpu", work=self.work,
                                        cancelled=cancelled, told=self.left.append)

    def receipts(self):
        return [json.loads((self.work / f"slice-{n:04d}.json").read_text(encoding="utf-8")) for n in range(1, 7)]

    def test_slices_run_side_by_side_each_in_its_own_folder_with_its_subtitles(self):
        running, most, folders, lock = [0], [0], [], threading.Lock()

        def runner(argv, cwd, _cancelled):
            with lock:
                running[0] += 1
                most[0] = max(most[0], running[0])
                folders.append(cwd)
            time.sleep(0.03)
            drawn = (cwd / argv[2]).read_text(encoding="utf-8") if argv[2] != "-" else ""
            Path(argv[-1]).write_text(argv[1] + drawn, encoding="utf-8")
            with lock:
                running[0] -= 1
        self.assertEqual(self.encode(runner), "gpu")
        self.assertTrue(1 < most[0] <= 3)
        self.assertEqual(len(set(folders)), 6)
        self.assertEqual((self.work / "slice-0003.mp4").read_text(encoding="utf-8"), "gpuslice-0003.mp4")
        self.assertEqual(self.receipts(), [{"key": {"n": n}, "encoder": "gpu"} for n in range(1, 7)])
        self.assertEqual(self.left, [5, 4, 3, 2, 1, 0])
        self.assertFalse((self.work / "lanes").exists())

    def test_a_slice_that_fails_among_the_others_is_tried_alone_with_the_same_encoder(self):
        tries = []

        def runner(argv, cwd, _cancelled):
            tries.append((Path(argv[-1]).name[:10], argv[1], cwd == self.work))
            if argv[-1].endswith("slice-0004.mp4.partial.mp4") and cwd != self.work:
                raise ProductError("no GPU session left")
            Path(argv[-1]).write_bytes(b"v")
        self.assertEqual(self.encode(runner), "gpu")
        self.assertEqual(tries[-1], ("slice-0004", "gpu", True))
        self.assertEqual({item["encoder"] for item in self.receipts()}, {"gpu"})

    def test_an_encoder_that_fails_alone_too_gives_way_to_the_next(self):
        def runner(argv, _cwd, _cancelled):
            if argv[1] == "gpu" and argv[-1].endswith("slice-0006.mp4.partial.mp4"):
                raise ProductError("broken")
            Path(argv[-1]).write_bytes(b"v")
        self.assertEqual(self.encode(runner), "cpu")
        # The render then redoes the slices whose encoder is not the one it goes on with.
        self.assertEqual([item[4] for item in self.made], ["gpu"] * 6 + ["cpu"])

    def test_cancelling_ends_the_running_slices(self):
        def runner(_argv, _cwd, cancelled):
            for _ in range(200):
                if cancelled():
                    raise Cancelled()
                time.sleep(0.01)
            raise AssertionError("not cancelled")
        started = time.monotonic()
        with self.assertRaises(Cancelled):
            self.encode(runner, cancelled=lambda: time.monotonic() - started > 0.1)
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertEqual(self.left, [])

    def test_one_at_a_time_runs_in_the_render_folder(self):
        folders = []

        def runner(argv, cwd, _cancelled):
            folders.append(cwd)
            Path(argv[-1]).write_bytes(b"v")
        self.encode(runner, at_once=1)
        self.assertEqual(folders, [self.work] * 6)


if __name__ == "__main__":
    unittest.main()
