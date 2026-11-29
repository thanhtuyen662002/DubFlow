"""The documentary audio library (#1026): the 62-asset catalogue, Freesound CC0 selection, seamless loops, manifests and R_vocal."""
from __future__ import annotations

import importlib.util
import io
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest import mock
import urllib.parse

from engine.dubflow.docu import audiolib, automix

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build_docu_audio_library.py"
_spec = importlib.util.spec_from_file_location("build_docu_audio_library", SCRIPT)
library = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(library)
FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")


def tone(frequency: float, seconds: float = 1.0, rate: int = 16_000) -> list[float]:
    return [0.5 * math.sin(2 * math.pi * frequency * i / rate) for i in range(int(seconds * rate))]


class VocalRatioTests(unittest.TestCase):
    def test_low_tones_carry_no_penalty_and_speech_band_tones_the_full_one(self):
        low = audiolib.vocal_ratio(tone(200), 16_000)
        self.assertLess(low, 0.01)
        self.assertEqual(automix.mask_penalty(low), 0.0)
        speech = audiolib.vocal_ratio(tone(2000), 16_000)
        self.assertGreater(speech, 0.99)
        self.assertEqual(automix.mask_penalty(speech), 6.0, "clipped at 6 dB")
        both = [a + b for a, b in zip(tone(200), tone(2000))]
        half = audiolib.vocal_ratio(both, 16_000)
        self.assertAlmostEqual(half, 0.5, delta=0.02)
        self.assertTrue(0.0 < automix.mask_penalty(half) < 6.0)
        self.assertAlmostEqual(audiolib.vocal_ratio_chunked(tone(2000, 10.0), 16_000), speech, delta=0.01)
        self.assertEqual(audiolib.vocal_ratio([]), 0.0)

    def test_ebur128_summary_is_read(self):
        text = ("[Parsed_ebur128_0 @ 1] t: 0.4 TARGET:-23 LUFS    M: -14.2 S: -120.7     I: -14.2 LUFS\n"
                "[Parsed_ebur128_0 @ 1] t: 0.5 TARGET:-23 LUFS    M: -11.5 S: -120.7     I: -13.0 LUFS\n"
                "[Parsed_ebur128_0 @ 1] Summary:\n\n  Integrated loudness:\n    I:         -13.1 LUFS\n    Threshold: -23.1 LUFS\n\n"
                "  Loudness range:\n    LRA:         0.0 LU\n\n  True peak:\n    Peak:       -1.4 dBFS\n\n  Sample peak:\n    Peak:       -2.0 dBFS\n")
        self.assertEqual(audiolib.parse_ebur128(text), {"integrated_lufs": -13.1, "max_momentary_lufs": -11.5, "true_peak_dbtp": -1.4,
                                                        "sample_peak_dbfs": -2.0})
        self.assertIsNone(audiolib.parse_ebur128("nothing"))


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def result(ident: int, *, rating: float = 4.5, downloads: int = 100, tags: tuple[str, ...] = ("drone",), cc0: bool = True,
           preview: bool = True) -> dict:
    return {"id": ident, "name": f"sound {ident}", "username": f"user{ident}", "duration": 120.0, "num_downloads": downloads,
            "avg_rating": rating, "tags": list(tags), "url": f"https://freesound.org/s/{ident}/",
            "license": "http://creativecommons.org/publicdomain/zero/1.0/" if cc0 else "http://creativecommons.org/licenses/by/4.0/",
            "previews": {"preview-hq-mp3": f"https://cdn.freesound.org/previews/{ident}.mp3"} if preview else {}}


class FakeFreesound:
    def __init__(self, results: list[dict]):
        self.results = results
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        url = urllib.parse.urlsplit(request.full_url)
        if url.path.startswith("/apiv2/search/text/"):
            return FakeResponse(json.dumps({"results": self.results}).encode())
        return FakeResponse(b"ID3" + b"\x00" * 4096)


class FreesoundTests(unittest.TestCase):
    def test_search_asks_for_cc0_in_range_with_the_key_in_a_header(self):
        fake = FakeFreesound([result(1)])
        found = library.search("cinematic tension drone", (90, 300), "secret-key", opener=fake)
        self.assertEqual([item["id"] for item in found], [1])
        request = fake.requests[0]
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(request.full_url).query))
        self.assertEqual(query["filter"], 'license:"Creative Commons 0" duration:[90 TO 300]')
        self.assertEqual(query["query"], "cinematic tension drone")
        self.assertIn("previews", query["fields"])
        self.assertNotIn("secret-key", request.full_url)
        self.assertEqual(request.get_header("Authorization"), "Token secret-key")

    def test_ranking_keeps_cc0_without_voices_best_rated_then_most_downloaded(self):
        ranked = library.rank([result(1, rating=3.9, downloads=9000), result(2, rating=4.2, downloads=50), result(3, rating=4.8, downloads=900),
                               result(4, tags=("female", "vocal")), result(5, cc0=False, downloads=99999), result(6, preview=False),
                               result(7, tags=("speech",)), result(8, rating=4.9, downloads=10)], used={8})
        self.assertEqual([item["id"] for item in ranked], [3, 2, 1])

    def test_downloads_only_from_freesound(self):
        with self.assertRaises(library.LibraryError):
            library.download("https://evil.example/x.mp3", opener=FakeFreesound([]))
        self.assertGreater(len(library.download("https://cdn.freesound.org/previews/1.mp3", opener=FakeFreesound([]))), 1000)

    def test_fetch_fills_each_slot_once_and_records_its_source(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / "assets"
            converted = []

            def convert(ffmpeg, source, target, kind):
                converted.append((target.relative_to(root).as_posix(), kind))
                import numpy
                seconds = 40.0 if kind == "ambient" else 2.0
                data = numpy.full((int(seconds * 48_000), 2), 0.1, dtype=numpy.float32)
                target.parent.mkdir(parents=True, exist_ok=True)
                library.write_wav(target, data, 48_000)

            def analyzer(ffmpeg, path, kind):
                return {"duration_sec": 1.0, "r_vocal": 0.1, "measurement_mode": audiolib.MODES[kind], "measured_level": -20.0, "true_peak_dbtp": -3.0}
            fake = FakeFreesound([result(index, downloads=1000 - index) for index in range(1, 80)])
            counts = library.fetch(root, "key", "ffmpeg", only=["ambient"], opener=fake, log=lambda _line: None, convert_file=convert, analyzer=analyzer, pause=0)
            self.assertEqual(counts, {"done": 18, "skipped": 0, "missing": 0})
            manifest = audiolib.load_manifest(root / "sfx" / "manifest.json")
            self.assertEqual(len(manifest), 18)
            rain = manifest["ambient/rain.wav"]
            self.assertEqual((rain["source"]["provider"], rain["source"]["license"], rain["measurement_mode"]),
                             ("freesound", "Creative Commons 0", "integrated_lufs"))
            self.assertEqual(len({entry["source"]["id"] for entry in manifest.values()}), 18, "no sound is used twice")
            data, rate = library.read_wav(root / "sfx" / "ambient" / "rain.wav")
            self.assertAlmostEqual(data.shape[0] / rate, 38.5, places=2, msg="looped: 40 s less the 1.5 s crossfade")
            again = library.fetch(root, "key", "ffmpeg", only=["ambient"], opener=fake, log=lambda _line: None, convert_file=convert, analyzer=analyzer, pause=0)
            self.assertEqual(again["skipped"], 18, "a slot already filled is kept")
            dry = library.fetch(Path(temp) / "other", "key", "", only=["ui"], dry_run=True, opener=fake, log=lambda _line: None, pause=0)
            self.assertEqual(dry["done"], 12)
            self.assertFalse((Path(temp) / "other").exists(), "a dry run writes nothing")
            empty = library.fetch(Path(temp) / "none", "key", "", only=["transitions"], dry_run=True, opener=FakeFreesound([result(1, cc0=False)]),
                                  log=lambda _line: None, pause=0)
            self.assertEqual(empty["missing"], 12)
            with self.assertRaises(library.LibraryError):
                library.fetch(root, "", "ffmpeg")

    def test_short_queries_then_a_wider_range_cut_to_length_and_avoided_words(self):
        """#1030: Freesound matches every word, so a sound tries short queries; a hit found only in the wider range is cut."""
        asked = []

        class Answers(FakeFreesound):
            def __call__(self, request, timeout=None):
                query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(request.full_url).query))
                if "/apiv2/" in request.full_url:
                    asked.append((query["query"], query["filter"].split("duration:")[1], query["sort"]))
                    if query["query"] == "braam" and "TO 8]" in query["filter"]:
                        return FakeResponse(json.dumps({"results": [{**result(5), "duration": 6.2, "name": "Big braam"}]}).encode())
                    return FakeResponse(json.dumps({"results": []}).encode())
                return FakeResponse(b"ID3" + b"\x00" * 4096)
        slot = next(item for item in library.slots(["transitions"]) if item["name"] == "cinematic_braam_dark")
        chosen, wide = library.pick(slot, "key", set(), opener=Answers([]), pause=0, sleep=lambda _s: None)
        self.assertEqual((chosen["id"], wide), (5, True))
        self.assertEqual(asked[0], ("braam", "[0.4 TO 3.5]", "score"), "the most specific short query first, by relevance")
        self.assertEqual(len(asked), len(slot["queries"]) + 1, "every query in range, then the wider range")
        with TemporaryDirectory() as temp:
            cut = []
            convert = lambda ffmpeg, source, target, kind, longest=None: (cut.append(longest), target.parent.mkdir(parents=True, exist_ok=True),  # noqa: E731
                                                                          target.write_bytes(b"x"))
            analyzer = lambda ffmpeg, path, kind: {"duration_sec": 3.5, "r_vocal": 0.1, "measurement_mode": audiolib.MODES[kind],  # noqa: E731
                                                   "measured_level": -12.0, "true_peak_dbtp": -2.0}
            library.fetch(Path(temp), "key", "ffmpeg", only=["transitions"], limit=1, opener=Answers([]), log=lambda _line: None,
                          convert_file=convert, analyzer=analyzer, pause=0)
            self.assertEqual(cut, [3.5], "the 6.2 s braam is cut to 3.5 s")
        crowd = library.rank([result(1, tags=("crowd", "screaming")), result(2, tags=("crowd", "murmur"))], avoid=audiolib.AVOID["crowd_murmur"])
        self.assertEqual([item["id"] for item in crowd], [2])
        relevant = library.rank([result(index, downloads=index) for index in range(1, 30)])
        self.assertEqual(relevant[0]["id"], library.RELEVANT, "the pick stays among the most relevant results")
        pauses = []
        library.pick(slot, "key", set(), opener=Answers([]), pause=1.1, sleep=pauses.append)
        self.assertTrue(pauses and set(pauses) == {1.1}, "searches are paced under Freesound's 60 a minute")

    def test_the_catalogue_is_62_slots(self):
        slots = library.slots()
        self.assertEqual(len(slots), 62)
        self.assertEqual(sum(1 for slot in slots if slot["kind"] == "music"), 20)
        self.assertEqual({slot["relative"] for slot in slots if slot["name"] == "06_outro_open_loop"},
                         {"music/06_outro_open_loop/06_outro_open_loop_01.wav", "music/06_outro_open_loop/06_outro_open_loop_02.wav"})
        self.assertEqual(next(slot for slot in slots if slot["name"] == "act_sub_drop")["duration"], (0.4, 3.5))
        # #1032: each track of a folder starts its fallbacks at a different query; music avoids beats and sound effects.
        pulse = [slot["queries"] for slot in slots if slot["name"] == "03_engineering_pulse"]
        spec = audiolib.MUSIC["03_engineering_pulse"]["queries"]
        self.assertTrue(all(queries[:len(spec)] == spec for queries in pulse), "the spec's queries first")
        self.assertEqual(len({queries[len(spec)] for queries in pulse}), 4)
        self.assertEqual([item["id"] for item in library.rank([result(1, tags=("dark", "beat")), result(2, tags=("dark", "ambient"))],
                                                              avoid=audiolib.AVOID["02_problem_crisis"])], [2])


class LoopTests(unittest.TestCase):
    def test_a_long_bed_is_cut_to_60_s_and_its_end_folds_into_its_start(self):
        import numpy
        rate = 1000
        data = numpy.linspace(-0.5, 0.5, 90 * rate, dtype=numpy.float32)[:, None].repeat(2, axis=1)
        looped = library.loop_crossfade(data, rate)
        self.assertEqual(looped.shape[0], 60 * rate)
        frames = int(1.5 * rate)
        ramp = numpy.linspace(0.0, math.pi / 2, frames)[:, None]
        cut = data[: int(61.5 * rate)]
        expected = cut[:frames] * numpy.sin(ramp) + cut[-frames:] * numpy.cos(ramp)
        self.assertTrue(numpy.allclose(looped[:frames], expected, atol=1e-5), "equal-power crossfade of the tail over the head")
        self.assertAlmostEqual(float(looped[0, 0]), float(cut[-frames, 0]), places=4, msg="the loop starts where the cut-off tail was")
        self.assertAlmostEqual(float(looped[-1, 0]), float(cut[-frames - 1, 0]), places=4, msg="and ends just before it: no jump")

    def test_a_short_bed_is_repeated_to_30_s_and_a_tiny_one_refused(self):
        import numpy
        rate = 1000
        looped = library.loop_crossfade(numpy.random.default_rng(1).uniform(-0.3, 0.3, (12 * rate, 2)).astype(numpy.float32), rate)
        self.assertGreaterEqual(looped.shape[0], 30 * rate)
        self.assertLessEqual(looped.shape[0], 60 * rate)
        with self.assertRaises(library.LibraryError):
            library.loop_crossfade(numpy.zeros((2 * rate, 2), dtype=numpy.float32), rate)


class IngestTests(unittest.TestCase):
    def test_files_go_by_effect_name_or_music_folder(self):
        self.assertEqual(library.slot_for(Path("x/Rain.wav"))["relative"], "sfx/ambient/rain.wav")
        self.assertEqual(library.slot_for(Path("x/Water Turbine.mp3"))["relative"], "sfx/ambient/water_turbine_roar.wav")
        self.assertEqual(library.slot_for(Path("x/act-sub-drop.flac"))["relative"], "sfx/transitions/act_sub_drop.wav")
        self.assertEqual(library.slot_for(Path("x/hud_type_click.ogg"))["kind"], "ui")
        self.assertEqual(library.slot_for(Path("x/dark_suspense/My Cello.mp3"))["relative"], "music/02_problem_crisis/my_cello.wav")
        self.assertEqual(library.slot_for(Path("x/04_dark_engineering/a.wav"))["name"], "04_dark_engineering")
        self.assertIsNone(library.slot_for(Path("x/holiday.wav")))

    def test_ingest_and_analyze_only_keep_the_source(self):
        with TemporaryDirectory() as temp:
            mine, root = Path(temp) / "mine", Path(temp) / "assets"
            (mine / "outro_open_loop").mkdir(parents=True)
            for path in (mine / "stat_card_pop.wav", mine / "outro_open_loop" / "pad.wav", mine / "notes.txt", mine / "unknown.wav"):
                path.write_bytes(b"x")

            def convert(ffmpeg, source, target, kind):
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)

            def analyzer(ffmpeg, path, kind):
                return {"duration_sec": 0.3, "r_vocal": 0.4, "measurement_mode": audiolib.MODES[kind], "measured_level": -3.0, "true_peak_dbtp": -2.5}
            counts = library.ingest(root, mine, "ffmpeg", log=lambda _line: None, convert_file=convert, analyzer=analyzer)
            self.assertEqual(counts, {"done": 2, "skipped": 1})
            ui = audiolib.load_manifest(root / "sfx" / "manifest.json")["ui/stat_card_pop.wav"]
            self.assertEqual((ui["measurement_mode"], ui["source"]), ("sample_peak_dbfs", {"provider": "local", "original": "stat_card_pop.wav"}))
            self.assertIn("06_outro_open_loop/pad.wav", audiolib.load_manifest(root / "music" / "manifest.json"))
            (root / "sfx" / "transitions").mkdir(parents=True)
            (root / "sfx" / "transitions" / "act_sub_drop.wav").write_bytes(b"x")
            self.assertEqual(library.analyze_all(root, "ffmpeg", log=lambda _line: None, analyzer=analyzer), 3)
            manifest = audiolib.load_manifest(root / "sfx" / "manifest.json")
            self.assertEqual(manifest["ui/stat_card_pop.wav"]["source"]["original"], "stat_card_pop.wav", "kept on re-measure")
            self.assertEqual(manifest["transitions/act_sub_drop.wav"]["measurement_mode"], "max_momentary_lufs")
            self.assertEqual(library.summary(root)["ui"], (1, 12))


@unittest.skipUnless(FFMPEG, "needs FFmpeg")
class RealFfmpegTests(unittest.TestCase):
    def test_ingest_converts_loops_and_measures_each_kind(self):
        with TemporaryDirectory() as temp:
            mine, root = Path(temp) / "mine", Path(temp) / "assets"
            mine.mkdir()
            for name, source, seconds in (("rain.wav", "anoisesrc=c=pink:a=0.3:seed=5", 20), ("act_sub_drop.wav", "sine=f=55", 1.0),
                                          ("stat_card_pop.wav", "sine=f=1900", 0.2)):
                subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", f"{source}:d={seconds}", "-ar", "44100", "-ac", "1",
                                str(mine / name)], check=True)
            counts = library.ingest(root, mine, FFMPEG, log=lambda _line: None)
            self.assertEqual(counts["done"], 3)
            manifest = audiolib.load_manifest(root / "sfx" / "manifest.json")
            rain, drop, pop = manifest["ambient/rain.wav"], manifest["transitions/act_sub_drop.wav"], manifest["ui/stat_card_pop.wav"]
            self.assertEqual([entry["measurement_mode"] for entry in (rain, drop, pop)], ["integrated_lufs", "max_momentary_lufs", "sample_peak_dbfs"])
            self.assertTrue(30.0 <= rain["duration_sec"] <= 60.0, rain["duration_sec"])
            self.assertLess(drop["r_vocal"], 0.05)
            self.assertGreater(pop["r_vocal"], 0.9)
            # FFmpeg's sine source peaks at 1/8 (-18 dBFS); spread from mono to both channels it loses 3 dB.
            self.assertAlmostEqual(pop["measured_level"], -21.0, delta=1.0, msg="the click's sample peak, not its loudness")
            data, rate = library.read_wav(root / "sfx" / "ambient" / "rain.wav")
            self.assertEqual((rate, data.shape[1]), (48_000, 2))


if __name__ == "__main__":
    unittest.main()
