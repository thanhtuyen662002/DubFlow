"""A request waiting for the app says when the app last looked at its inbox (Issue #1273): open and looking, open but
stuck (restart it), or closed."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.mcp import appseen, dubbing, voices

NOW = 1_795_000_000.0


class AppSeenTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.data = Path(self.temp.name) / "data"
        (self.data / "control" / "inbox").mkdir(parents=True)

    def tearDown(self):
        self.temp.cleanup()

    def look(self, ago: float, pid: int = 4242) -> None:
        (self.data / "control" / "app.json").write_text(
            json.dumps({"schema_version": 1, "pid": pid, "version": "1.2.36", "seen_at": NOW - ago}), encoding="utf-8")

    def waiting(self, alive: bool = True) -> dict:
        return appseen.waiting(self.data, lambda: NOW, lambda pid: alive)

    def test_never_opened_asks_to_open_the_app(self):
        self.assertEqual(self.waiting(), {"message": appseen.OPEN_MESSAGE})
        self.assertEqual(appseen.submitted(self.data, lambda: NOW), {"app": {"message": appseen.OPEN_MESSAGE}})

    def test_a_recent_look_says_the_request_is_taken_in_seconds(self):
        self.look(6)
        state = self.waiting()
        self.assertEqual(state["app_last_looked_s"], 6)
        self.assertEqual(state["app_version"], "1.2.36")
        self.assertIn("đang mở", state["message"])
        self.assertNotIn("app_stalled", state)
        self.assertEqual(appseen.submitted(self.data, lambda: NOW, lambda pid: True), {}, "nothing to say while it looks")

    def test_an_old_look_with_the_app_running_is_a_stall(self):
        self.look(3 * 3600)
        state = self.waiting(alive=True)
        self.assertTrue(state["app_stalled"])
        self.assertEqual(state["app_last_looked_s"], 10800)
        self.assertIn("khởi động lại", state["message"])
        self.assertTrue(appseen.submitted(self.data, lambda: NOW, lambda pid: True)["app"]["app_stalled"])

    def test_an_old_look_without_the_app_means_it_was_closed(self):
        self.look(appseen.STALE + 1)
        state = self.waiting(alive=False)
        self.assertTrue(state["app_closed"])
        self.assertIn("đã đóng", state["message"])

    def test_a_broken_file_reads_as_never_opened(self):
        (self.data / "control" / "app.json").write_text("{half", encoding="utf-8")
        self.assertEqual(self.waiting(), {"message": appseen.OPEN_MESSAGE})

    def test_this_process_runs_and_a_made_up_one_does_not(self):
        self.assertTrue(appseen.running(os.getpid()))
        self.assertFalse(appseen.running(0))
        self.assertFalse(appseen.running(2 ** 31 - 5))

    def test_the_tools_carry_it(self):
        video = Path(self.temp.name) / "clip.mp4"
        video.write_bytes(b"\x00")
        self.look(900, pid=os.getpid())
        made = dubbing.queue_dubbing_job({"video": str(video)}, data_root=self.data, voices=lambda: [{"voice_id": "vi-a"}],
                                         now=lambda: NOW, token=lambda: "a1b2c3d4")
        self.assertTrue(made["app"]["app_stalled"], "a new request learns at once that nobody takes it")
        job = dubbing.dubbing_job(made["id"], data_root=self.data)
        self.assertEqual(job["state"], "WAITING_FOR_APP")
        self.assertTrue(job["app_stalled"])
        self.assertGreaterEqual(job["app_last_looked_s"], 900)
        (self.data / "control" / "inbox" / "mcp-20261118-110640-ffffffff.json").write_text("{}", encoding="utf-8")
        run = voices.run_state(self.data, "mcp-20261118-110640-ffffffff")
        self.assertEqual(run["request_state"], "WAITING_FOR_APP")
        self.assertTrue(run["app_stalled"])


if __name__ == "__main__":
    unittest.main()
