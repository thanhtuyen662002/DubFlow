"""A data slide's number fades in once while it counts up and out once at the end (#1311), and a slide piece drawn by
an older version is drawn again."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from engine.dubflow.docu import graphics, infographic, roughcut
from engine.dubflow.docu.project import write_json

from test_roughcut import _project

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")
SECONDS, FADE = 4.0, 0.15

SLIDES = {
    "compare": ({"value": "about $70", "title": "Loss", "subtext": "cost $238, price $168"},
                {"value": "rund 70 €", "title": "Verlust pro Schwein", "subtext": "Kosten 238 €, Preis 168 €"}),
    "share": ({"value": "58%", "title": "Share", "subtext": "of the market"}, {"value": "58 %", "title": "Marktanteil", "subtext": "des Marktes"}),
    "scale": ({"value": "197.7 acres", "title": "Area", "subtext": "about 150 American football fields"},
              {"value": "80 Hektar", "title": "Fläche", "subtext": "etwa 112 Fußballfelder"}),
    "figure": ({"value": "$560 million", "title": "Cost", "subtext": "two towers"},
               {"value": "2,8 Mrd. €", "title": "Kosten", "subtext": "für zwei Türme"}),
    "measure": ({"value": "1,208 m", "title": "Main span", "subtext": "between the towers"},
                {"value": "1.208 m", "title": "Hauptfeld", "subtext": "zwischen den Pylonen"}),
}


def slides():
    for kind, cards in SLIDES.items():
        for language, card in zip(("en", "de"), cards):
            yield kind, language, infographic.slide_ass(infographic.classify({"type": "METRIC_CALLOUT", **card}, language=language), SECONDS, 0)


def seconds_of(clock: str) -> float:
    hours, minutes, seconds = clock.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def numbers(ass: str) -> dict[str, list[tuple[float, float, str]]]:
    """The events of each big number of a slide, by where it stands: (start, end, tags)."""
    found: dict[str, list[tuple[float, float, str]]] = {}
    for row in ass.splitlines():
        if row.startswith("Dialogue:") and row.split(",")[3] == "Big":
            _, start, end, *_, text = row.split(",", 9)
            tags = text[:text.index("}") + 1]
            found.setdefault(re.search(r"\\pos\(([^)]*)\)", tags).group(1), []).append((seconds_of(start), seconds_of(end), tags))
    return found


def opacity(tags: str, now: float, length: float) -> float:
    """How much of an event ``length`` s long libass shows ``now`` s after its start, 0 to 1 (``\\fad``, ``\\fade``)."""
    simple, full = re.search(r"\\fad\((\d+),(\d+)\)", tags), re.search(r"\\fade\(([-\d,]+)\)", tags)
    if full:
        a1, a2, a3, t1, t2, t3, t4 = (int(value) for value in full.group(1).split(","))
    elif simple:
        a1, a2, a3, t1, t2, t3, t4 = 255, 0, 255, 0, int(simple.group(1)), length * 1000 - int(simple.group(2)), length * 1000
    else:
        return 1.0
    ms = now * 1000
    if ms < t1:
        alpha = a1
    elif ms < t2:
        alpha = a1 + (a2 - a1) * (ms - t1) / (t2 - t1)
    elif ms < t3:
        alpha = a2
    elif ms < t4:
        alpha = a2 + (a3 - a2) * (ms - t3) / (t4 - t3)
    else:
        alpha = a3
    return 1 - alpha / 255


class FadeTests(unittest.TestCase):
    def test_a_number_fades_in_once_and_out_once(self):
        for kind, language, ass in slides():
            found = numbers(ass)
            self.assertEqual(len(found), 2 if kind == "compare" else 1, (kind, language))
            for where, rows in found.items():
                with self.subTest(kind=kind, language=language, at=where):
                    self.assertGreater(len(rows), 10, "it counts up")
                    self.assertTrue(all(a[1] == b[0] for a, b in zip(rows, rows[1:])), "one event after the other")
                    first, last = rows[0][0], rows[-1][1]
                    self.assertEqual(last, SECONDS)
                    # Every 10 ms, so also at the first and the last moment of each event.
                    shown = []
                    for step in range(round(first * 100), round(last * 100)):
                        at = step / 100
                        start, end, tags = next(row for row in rows if row[0] - 1e-6 <= at < row[1] - 1e-6)
                        shown.append((at, opacity(tags, at - start, end - start)))
                    self.assertLess(shown[0][1], 0.01)
                    before = [value for at, value in shown if at <= last - FADE + 1e-6]
                    self.assertTrue(all(b >= a - 1e-6 for a, b in zip(before, before[1:])), "never darker while it counts or is held")
                    self.assertTrue(all(value > 0.99 for at, value in shown if first + FADE + 0.01 <= at <= last - FADE - 0.01))
                    leaving = [value for at, value in shown if at >= last - FADE]
                    self.assertTrue(all(b <= a + 1e-6 for a, b in zip(leaving, leaving[1:])))
                    self.assertLess(leaving[-1], 0.1)

    def test_only_the_fade_differs(self):
        # Same timing, places, sizes and values as without a fade, which is what the chart slides draw.
        for final, german in (("$560 million", False), ("2,8 Mrd. €", True), ("12.000 Tonnen", True), ("no figure", False)):
            plain = graphics.count_up(0.35, SECONDS, final, 120, 430, "Big", "\\fs200", seconds=1.3, german=german)
            faded = graphics.count_up(0.35, SECONDS, final, 120, 430, "Big", "\\fs200", seconds=1.3, german=german, fade=(150, 150))
            self.assertFalse(any("\\fad" in row for row in plain))
            self.assertEqual([re.sub(r"\\fade\([^)]*\)", "", row) for row in faded], plain)
            self.assertIn("\\fade(255,0,255,0,150,", faded[0])
        chart = infographic.slide_ass(infographic.classify({"type": "CHART", "title": "Cost", "chart": {"style": "bar", "unit": "$ million", "points": [
            {"label": str(year), "value": value} for year, value in ((2020, 10), (2022, 25), (2024, 40))]}}), 6.0, 0)
        self.assertNotIn("\\fade(", chart)

    def test_a_number_that_does_not_count_keeps_its_fade(self):
        # Nothing to count: one event, whose fade is what \fad(150,150) draws.
        row, = graphics.count_up(0.5, 4.0, "no figure", 0, 0, "Big", fade=(150, 150))
        self.assertIn("\\fade(255,0,255,0,150,3350,3500)", row)


class ReceiptTests(unittest.TestCase):
    def test_a_slide_piece_of_an_older_version_is_drawn_again_once(self):
        with TemporaryDirectory() as temp:
            run, spec, plan = _project(Path(temp))
            plan["graphics"] = {"info_01": {"kind": "figure", "title": "Cost", "value": "$560 million", "subtext": "two towers", "scene_id": "sc_001"}}
            plan["scenes"][0]["slices"][1] = {"source_id": "src_02", "start": 0.0, "end": 3.0, "at": 3.0, "duration": 3.0,
                                              "kind": "infographic", "ref": "info_01"}
            write_json(run / "visual_plan.json", plan)
            drawn: list[str] = []

            def runner(argv, cwd, cancelled):
                name = Path(argv[-1]).name
                if name.startswith("slice-"):
                    drawn.append(name[:10])
                Path(cwd, name).write_bytes(b"mp4")

            def render() -> list[str]:
                drawn.clear()
                # The frames need numpy, which this test has no use for.
                with mock.patch.object(infographic, "frames", return_value=lambda: iter(())):
                    result = roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: (1920, 1080), ffmpeg_runner=runner,
                                          pipe=lambda source: runner)
                self.assertEqual(result["state"], "COMPLETED", result)
                return sorted(drawn)  # footage is encoded after the slides are drawn (ADR-0078)

            receipt = run / ".dubflow-work" / "render" / "slice-0002.json"
            self.assertEqual(render(), ["slice-0001", "slice-0002"])
            self.assertEqual(render(), [], "nothing changed")
            # Up to 1.2.43 a receipt said nothing of what the slide draws.
            older = json.loads(receipt.read_text(encoding="utf-8"))
            del older["key"]["ass"]
            write_json(receipt, older)
            self.assertEqual(render(), ["slice-0002"])
            self.assertEqual(render(), [])
            # A later version that draws the slide otherwise: again, and only the slide.
            changed = infographic.slide_ass
            with mock.patch.object(infographic, "slide_ass", lambda *args: changed(*args).replace("\\fs200", "\\fs190")):
                self.assertEqual(render(), ["slice-0002"])
                self.assertEqual(render(), [])


@unittest.skipUnless(FFMPEG, "needs FFmpeg")
class PictureTests(unittest.TestCase):
    def test_the_drawn_number_never_gets_darker_while_it_counts(self):
        ass = infographic.slide_ass(infographic.classify({"type": "METRIC_CALLOUT", **SLIDES["share"][0]}), SECONDS, 0)
        (where, rows), = numbers(ass).items()
        x, y = (int(value) for value in where.split(","))
        width, height = 600, 260
        with TemporaryDirectory() as temp:
            # The number alone, on black.
            only = "".join(row + "\n" for row in ass.splitlines() if not row.startswith("Dialogue:") or ",Big," in row)
            Path(temp, "number.ass").write_text(only, encoding="utf-8")
            raw = subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-f", "lavfi", "-i", f"color=black:s=1920x1080:r=30:d={SECONDS}", "-vf",
                                  f"subtitles=number.ass,crop={width}:{height}:{x}:{y},format=gray", "-f", "rawvideo", "-"],
                                 cwd=temp, capture_output=True, check=True).stdout
        size = width * height
        # The brightest pixel is the middle of a stroke: the number's opacity, whatever figure is shown.
        peaks = [max(raw[at:at + size]) for at in range(0, len(raw), size)]
        self.assertEqual(len(peaks), round(SECONDS * 30))
        first, last = round(rows[0][0] * 30), round((SECONDS - FADE) * 30)
        held = peaks[first:last]
        self.assertGreater(max(held), 200, "the number is there")
        self.assertTrue(all(b >= a - 2 for a, b in zip(held, held[1:])), peaks)
        self.assertLess(peaks[-1], max(held) - 60, "and fades out at the end")


if __name__ == "__main__":
    unittest.main()
