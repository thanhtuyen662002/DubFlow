"""YouTube is asked slowly, and left alone after a refusal (ADR-0079)."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest

from engine.dubflow.download.authenticated import AuthenticatedYtDlpTransport
from engine.dubflow.download.pace import GAP_S, MAX_WAIT_S, PAUSES_S, Pace, Paused, is_youtube
from engine.dubflow.download.source_adapter import SourceError, SourceErrorCode

VIDEO = "https://www.youtube.com/watch?v=abc"


class PaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now, self.slept = 1_000_000.0, []
        self.path = Path(self.temp.name) / "control" / "youtube-pace.json"
        self.pace = Pace(self.path, clock=lambda: self.now, sleep=self.sleep)

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds

    def test_requests_are_spread_out_across_processes(self):
        self.pace.wait_turn()
        self.assertEqual(self.slept, [])
        Pace(self.path, clock=lambda: self.now, sleep=self.sleep).wait_turn()
        self.assertEqual(self.slept, [GAP_S])
        self.now += 300
        self.pace.wait_turn()
        self.assertEqual(self.slept, [GAP_S])

    def test_a_queue_that_is_too_long_is_told_to_come_back(self):
        waiting = Pace(self.path, clock=lambda: self.now, sleep=lambda _s: None)
        for _ in range(int(MAX_WAIT_S / GAP_S) + 1):
            waiting.wait_turn()
        with self.assertRaises(Paused):
            waiting.wait_turn()

    def test_a_refusal_closes_youtube_for_longer_each_time_until_it_answers(self):
        for pause in (*PAUSES_S, PAUSES_S[-1]):
            self.pace.wait_turn()
            self.pace.refused()
            self.pace.refused()  # a second request that was on its way does not lengthen it
            self.now += pause - 1
            with self.assertRaises(Paused):
                self.pace.wait_turn()
            self.now += 1
        self.pace.wait_turn()
        self.pace.answered()
        self.pace.refused()
        with self.assertRaises(Paused) as caught:
            self.pace.wait_turn()
        self.assertEqual(caught.exception.seconds, PAUSES_S[0])

    def test_a_refusal_during_the_wait_is_respected(self):
        self.pace.wait_turn()
        waiting = Pace(self.path, clock=lambda: self.now, sleep=lambda _s: self.pace.refused())
        with self.assertRaises(Paused):
            waiting.wait_turn()

    def test_a_broken_file_or_a_clock_set_back_does_not_close_youtube(self):
        self.path.parent.mkdir()
        for text in ("{", "[]", json.dumps({"next": 0, "refusals": 9, "paused_until": self.now + 10 ** 9})):
            self.path.write_text(text, encoding="utf-8")
            self.pace.wait_turn()
        self.assertEqual(self.slept, [])

    def test_turns_are_not_lost_between_threads(self):
        slept = []
        threads = [threading.Thread(target=Pace(self.path, clock=lambda: 1000.0, sleep=slept.append).wait_turn) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(slept), [GAP_S * n for n in range(1, 8)])

    def test_hosts(self):
        for url in (VIDEO, "https://youtu.be/abc", "https://m.youtube.com/shorts/x"):
            self.assertTrue(is_youtube(url), url)
        for url in ("https://notyoutube.com/x", "https://example.com/youtube.com", "https://[bad", ""):
            self.assertFalse(is_youtube(url), url)


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.answers, self.calls = [], 0
        self.transport = transport = AuthenticatedYtDlpTransport.__new__(AuthenticatedYtDlpTransport)
        transport._verify = lambda: None
        transport.python = transport.helper = transport.sdk_archive = Path("x")
        transport.extensions, transport.timeout_s, transport.runner = None, 5, self
        transport.pace = Pace(Path(self.temp.name) / "pace.json", sleep=lambda _s: None)

    def run_with_input(self, _argv, **_kwargs):
        self.calls += 1
        return self.answers.pop(0)

    def test_after_a_refusal_youtube_gets_no_request_and_others_still_do(self):
        self.answers = [(0, "{}", ""), (3, "", ""), (0, "{}", "")]
        self.transport.inspect_url(VIDEO, provider_id="generic")
        for calls in (2, 2):
            with self.assertRaises(SourceError) as caught:
                self.transport.inspect_url(VIDEO, provider_id="generic")
            self.assertEqual((caught.exception.code, caught.exception.retryable, self.calls), (SourceErrorCode.RATE_LIMITED, False, calls))
        self.transport.inspect_url("https://example.com/a", provider_id="generic")
        self.assertEqual(self.calls, 3)


if __name__ == "__main__":
    unittest.main()
