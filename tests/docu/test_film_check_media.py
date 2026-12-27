"""The film check and contact sheets on a real (generated) video: needs FFmpeg (ADR-0062)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import filmqa, sheets, shots
from engine.dubflow.product.job import run_ffmpeg

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")
FFPROBE = os.environ.get("DUBFLOW_TEST_FFPROBE") or shutil.which("ffprobe")


def tagging_h264(ffmpeg: str) -> str | None:
    """An H.264 encoder that writes the colour tags into the stream (so they can change mid-stream), if FFmpeg has one."""
    names = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    return next((name for name in ("libx264", "libopenh264") if f" {name} " in names), None)


def tag_change_clip(ffmpeg: str, folder: Path, encoder: str) -> Path:
    """6 s at 320x180: three 1 s shots tagged BT.709, then three tagged BT.601 (smpte170m), joined without re-encoding,
    so the colour tags change at 3 s. Its cuts are at 1, 2, 3, 4 and 5 s."""
    halves = (("a.mp4", "bt709", ("testsrc2=size=320x180:rate=30:duration=1",
                                  "mandelbrot=size=320x180:rate=30,trim=duration=1,setpts=PTS-STARTPTS",
                                  "color=c=red:size=320x180:rate=30:duration=1")),
              ("b.mp4", "smpte170m", ("color=c=blue:size=320x180:rate=30:duration=1",
                                      "testsrc=size=320x180:rate=30:duration=1",
                                      "color=c=green:size=320x180:rate=30:duration=1")))
    for name, space, shots_ in halves:
        inputs = [arg for source in shots_ for arg in ("-f", "lavfi", "-i", source)]
        tags = ["-colorspace", space, "-color_primaries", space, "-color_trc", space]
        subprocess.run([ffmpeg, "-v", "error", "-y", *inputs, "-filter_complex",
                        f"[0:v][1:v][2:v]concat=n=3:v=1:a=0,format=yuv420p,setparams=colorspace={space}:color_primaries={space}"
                        f":color_trc={space}[v]", "-map", "[v]", "-c:v", encoder, *tags, str(folder / name)],
                       check=True, capture_output=True)
    (folder / "halves.txt").write_text("file 'a.mp4'\nfile 'b.mp4'\n", encoding="utf-8")
    subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", "halves.txt", "-c", "copy", "film.mp4"],
                   cwd=folder, check=True, capture_output=True)
    return folder / "film.mp4"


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
            # One decode for the cuts, the bars and the blur finds what each finds on its own (ADR-0078).
            whole = filmqa.picture_pass(Path(FFMPEG), film, [[0.5, 0.8]])
            self.assertEqual(whole["cuts"], filmqa.scene_cuts(Path(FFMPEG), film))
            self.assertEqual(whole["bars"], filmqa.black_bars(Path(FFMPEG), film, [[0.5, 0.8]]))
            self.assertTrue(whole["bars"])
            spans = [(0.0, 2.0), (2.0, 4.07)]
            self.assertEqual({**filmqa.judge_blur(whole["looks"], spans, [[0.5, 0.8]]), "frames": len(whole["looks"])},
                             filmqa.blur(Path(FFMPEG), film, spans, [[0.5, 0.8]]))
            with self.assertRaises(RuntimeError):
                filmqa.picture_pass(Path(FFMPEG), folder / "missing.mp4")
            self.assertEqual(set(filmqa._sheet_frames(Path(FFMPEG), film, [0.5, 3.0, 99.0], (64, 36))), {0.5, 3.0})
            made = sheets.build(Path(FFMPEG), film, [sheets.Item(1.0, "1.0s overlay: 资料", [[0.1, 0.1, 0.4, 0.3]], [0.0, 0.0, 0.8, 0.8])],
                                folder / "sheet", "test")
            self.assertEqual(len(made), 1)
            self.assertGreater(Path(made[0]).stat().st_size, 1000)



@unittest.skipUnless(FFMPEG, "needs FFmpeg")
class TagChangeCutTests(unittest.TestCase):
    """A change of colour tags mid-stream (a BT.601 slice among BT.709 ones) made FFmpeg rebuild the filters, which
    emptied metadata's cut file: only the cuts after the last change were seen (Tập 3, 2026-12-03: 26 of 130)."""

    CUTS = (1.0, 2.0, 3.0, 4.0, 5.0)

    def setUp(self):
        self.encoder = tagging_h264(FFMPEG)
        if not self.encoder:
            self.skipTest("needs an H.264 encoder that writes colour tags (libx264 or libopenh264)")
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.film = tag_change_clip(FFMPEG, self.folder, self.encoder)
        if FFPROBE:
            frames = json.loads(subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=color_space",
                                                "-of", "json", str(self.film)], capture_output=True, text=True, check=True).stdout)["frames"]
            spaces = [frame.get("color_space") for frame in frames]
            self.assertEqual((spaces[0], spaces[-1]), ("bt709", "smpte170m"), "the clip must change colour tags mid-stream")

    def assert_every_cut(self, cuts):
        for expected in self.CUTS:
            self.assertTrue(any(abs(cut - expected) < 0.05 for cut in cuts), f"no cut at {expected} s in {cuts}")

    def test_film_check_sees_cuts_on_both_sides_of_the_change(self):
        self.assert_every_cut(filmqa.scene_cuts(Path(FFMPEG), self.film))

    def test_source_shots_see_cuts_on_both_sides_of_the_change(self):
        cache = self.folder / "work" / "shots.json"
        self.assert_every_cut(shots.detect(self.film, 6.0, cache, ffmpeg=Path(FFMPEG), run=run_ffmpeg, cancelled=lambda: False))


if __name__ == "__main__":
    unittest.main()
