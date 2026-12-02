"""The film check and contact sheets on a real (generated) video: needs FFmpeg (ADR-0062)."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import filmqa, sheets

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")


@unittest.skipUnless(FFMPEG, "needs FFmpeg")
class FilmMediaTests(unittest.TestCase):
    def test_flashes_bars_and_sheets(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            film = folder / "film.mp4"
            # 2 s of one picture, 2 frames of another (a flash), 2 s of a third with a 24 px black top bar.
            graph = ("[0:v][1:v][2:v]concat=n=3:v=1:a=0,format=yuv420p[v]")
            subprocess.run([FFMPEG, "-v", "error", "-y",
                            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=2",
                            "-f", "lavfi", "-i", "color=c=red:size=640x360:rate=30:duration=0.0667",
                            "-f", "lavfi", "-i", "mandelbrot=size=640x360:rate=30,trim=duration=2,setpts=PTS-STARTPTS,"
                                                 "drawbox=x=0:y=0:w=640:h=8:color=black:t=fill",
                            "-filter_complex", graph, "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(film)],
                           check=True, capture_output=True)
            result = filmqa.check(film, ffmpeg=Path(FFMPEG), duration=4.07, readers=None, out=folder / "qa", checks=("flashes", "bars"))
            self.assertTrue(any(1.9 <= a <= 2.1 and b - a < 0.2 for a, b in result["flashes"]), result["flashes"])
            self.assertTrue(any(item["start"] >= 2.0 and "top" in item["edges"] for item in result["bars"]), result["bars"])
            self.assertFalse(result["summary"]["clean"])
            self.assertTrue((folder / "qa" / "check.json").is_file())
            self.assertTrue(result["sheets"]["flashes"] and Path(result["sheets"]["flashes"][0]).is_file())
            made = sheets.build(Path(FFMPEG), film, [sheets.Item(1.0, "1.0s overlay: 资料", [[0.1, 0.1, 0.4, 0.3]], [0.0, 0.0, 0.8, 0.8])],
                                folder / "sheet", "test")
            self.assertEqual(len(made), 1)
            self.assertGreater(Path(made[0]).stat().st_size, 1000)


if __name__ == "__main__":
    unittest.main()
