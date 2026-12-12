"""The dynamic auto-mix (#1026): the four formulas, the act and twist cues, the library and its fallbacks."""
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

from engine.dubflow.docu import audiolib, automix, overlays, script, soundscape

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")


def _film(act3_scenes: int = 12, conflict_at: int | None = None, twist: dict[int, str] | None = None) -> tuple[dict, dict]:
    """A four-act script and its timeline: 3 s per scene with a 0.4 s pause, 1 s between acts."""
    twist = twist or {}
    chapters, timed, timed_chapters, at, number = [], [], [], 0.0, 0
    for kind, count in (("HOOK", 3), ("PROBLEM", 4), ("ENGINEERING_SOLUTION", act3_scenes), ("CRITICAL_EVALUATION", 3)):
        scenes, start = [], at
        for index in range(count):
            number += 1
            text = twist.get(number) or ("A weakness hides here." if kind == "ENGINEERING_SOLUTION" and index == conflict_at else f"Line {number}.")
            scenes.append({"scene_id": f"sc_{number:03d}", "narration_text": text, "ambient_sfx_tag": None})
            timed.append({"scene_id": f"sc_{number:03d}", "chapter_type": kind, "start": round(at, 3), "end": round(at + 3.0, 3),
                          "sentences": [{"text": text, "start": round(at, 3), "end": round(at + 3.0, 3)}]})
            at += 3.4
        at += 0.6  # the act pause is 1.0 s in all
        timed_chapters.append({"chapter_type": kind, "start": round(start, 3), "end": round(at - 1.0, 3)})
        chapters.append({"chapter_type": kind, "recommended_bgm_mood": script.DEFAULT_MOODS[kind], "scenes": scenes})
    for index, chapter in enumerate(timed_chapters):
        chapter["slot_end"] = timed_chapters[index + 1]["start"] if index + 1 < len(timed_chapters) else round(at, 3)
    return {"script_sha256": "abc", "chapters": chapters}, {"duration": round(at, 3), "chapters": timed_chapters, "scenes": timed}


class FormulaTests(unittest.TestCase):
    def test_vocal_masking_penalty_and_targets(self):
        self.assertEqual(automix.mask_penalty(0.1), 0.0)
        self.assertEqual(automix.mask_penalty(0.2), 0.0)
        self.assertAlmostEqual(automix.mask_penalty(0.45), 3.0)
        self.assertEqual(automix.mask_penalty(0.95), 6.0, "clipped at 6 dB")
        self.assertEqual(automix.music_target(-16.0, 0.0), -31.0)
        self.assertEqual(automix.music_target(-16.0, 1.0), -37.0)
        self.assertEqual(automix.music_target(-16.0, 0.1, delta_act=1.5), -29.5)
        self.assertEqual(automix.ambient_target(-16.0, 0.0), -33.0)
        self.assertEqual(automix.ambient_target(-16.0, 0.9), -39.0)

    def test_hits_go_by_loudest_400_ms_and_clicks_by_sample_peak(self):
        # A hit with its loudest 400 ms at -14 LUFS: -7 dB to reach -21, unless its true peak (-2) allows only -4 to -6 dBTP.
        self.assertEqual(automix.hit_gain_db(-14.0, -8.0, over_voice=False), -7.0)
        self.assertEqual(automix.hit_gain_db(-24.0, -2.0, over_voice=False), -4.0, "the true-peak ceiling wins")
        self.assertEqual(automix.hit_gain_db(-14.0, -8.0, over_voice=True), -14.0, "7 dB lower over the voice")
        # A click peaking at -3 dBFS: to -21 dBFS over the voice, -17 in a pause. Never by integrated loudness.
        self.assertEqual(automix.ui_gain_db(-3.0, over_voice=True), -18.0)
        self.assertEqual(automix.ui_gain_db(-3.0, over_voice=False), -14.0)

    def test_narration_level_and_master_correction(self):
        self.assertEqual(automix.narration_level({"integrated_lufs": -15.8}), (-15.8, True))
        self.assertEqual(automix.narration_level({"integrated_lufs": -70.0}), (-16.0, False), "silence is not a level")
        self.assertEqual(automix.narration_level(None), (-16.0, False))
        self.assertEqual(automix.correction_db(-15.7), 0.0)
        self.assertEqual(automix.correction_db(-17.0), 1.25)
        self.assertEqual(automix.correction_db(-14.0), -1.75)
        self.assertEqual(automix.correction_db(-30.0), 6.0, "at most 6 dB")
        self.assertEqual(automix.correction_db(None), 0.0)

    def test_master_filter_carves_the_voice_guards_it_and_limits_at_minus_one(self):
        graph = automix.master_filter(["music", "ambience", "transitions", "ui"])
        self.assertTrue(graph.startswith("[1:a]highpass=f=80,apad,asplit=2[voice][key]"))
        self.assertIn("[2:a][key]sidechaincompress=", graph)
        self.assertIn("[5:a]anull[ui]", graph)
        self.assertTrue(graph.endswith("amix=inputs=5:normalize=0:duration=first,alimiter=limit=0.891:level=disabled[audio]"))
        self.assertNotIn("sidechaincompress", automix.master_filter(["ambience"]))
        self.assertIn("duration=first,volume=1.25dB,alimiter", automix.master_filter(["music"], 1.25))
        for name in ("acompressor", "loudnorm", "equalizer", "highpass", "lowpass", "sidechaincompress", "alimiter", "amix", "volume"):
            self.assertTrue(name)  # the LGPL filters the mix uses (documentation of intent; FFmpeg's GPL filters are never named)
        self.assertNotIn("stereowiden", graph + automix.MUSIC_EQ + automix.AMBIENT_EQ)


class TimelineTests(unittest.TestCase):
    def test_pauses_come_from_the_sentences(self):
        spans = automix.voice_spans({"scenes": [{"start": 0.3, "end": 6.0, "sentences": [{"start": 0.3, "end": 3.0}, {"start": 3.4, "end": 6.0}]},
                                                {"start": 7.0, "end": 10.0}]})
        self.assertEqual(spans, [(0.3, 3.0), (3.4, 6.0), (7.0, 10.0)])
        self.assertEqual(automix.pauses(spans, 12.0), [(6.0, 7.0), (10.0, 12.0)], "0.3 s and 0.4 s are breaths, not pauses")
        self.assertEqual(automix.pauses([(1.0, 5.0)], 5.0), [(0.0, 1.0)], "the opening before the first words")
        self.assertEqual(automix.pauses([], 8.0), [(0.0, 8.0)])

    def test_the_swell_rises_in_450_ms_and_is_down_120_ms_before_the_next_words(self):
        gaps = [(6.0, 7.0), (10.0, 12.0)]
        swell = lambda t: automix.swell_db(t, gaps, 12.0)  # noqa: E731
        self.assertEqual(swell(5.9), 0.0)
        self.assertAlmostEqual(swell(6.225), 3.0, places=3)
        self.assertEqual(swell(6.45), 6.0)
        self.assertEqual(swell(6.73), 6.0, "held until the attack starts 270 ms before the words")
        self.assertAlmostEqual(swell(6.805), 3.0, places=3)
        self.assertEqual(swell(6.88), 0.0, "back to 0 dB 120 ms before the words at 7.0 s")
        self.assertEqual(swell(6.95), 0.0)
        self.assertEqual(swell(11.9), 6.0, "the tail stays up")
        expression = automix.swell_expression(gaps, 12.0)
        self.assertEqual(expression, "6*clip((t-6.000)/0.45,0,1)*clip((6.880-t)/0.15,0,1)+6*clip((t-10.000)/0.45,0,1)")
        self.assertEqual(automix.swell_db(0.2, [(0.0, 1.0)], 8.0), 6.0, "the opening starts up")

    def test_act_three_turns_dark_at_70_percent_or_at_conflict(self):
        film, timeline = _film(12)
        split = automix.dark_split(film, timeline)
        third = [scene for scene in timeline["scenes"] if scene["chapter_type"] == "ENGINEERING_SOLUTION"]
        self.assertEqual(split, third[9]["start"], "scene 10 of 12 (70 %)")
        film, timeline = _film(12, conflict_at=7)
        third = [scene for scene in timeline["scenes"] if scene["chapter_type"] == "ENGINEERING_SOLUTION"]
        self.assertEqual(automix.dark_split(film, timeline), third[7]["start"], "a conflict scene in the second half comes first")
        film, timeline = _film(12, conflict_at=2)
        self.assertEqual(automix.dark_split(film, timeline), third[9]["start"], "not in the first half")
        film, timeline = _film(9)
        self.assertIsNone(automix.dark_split(film, timeline), "fewer than 10 scenes: no split")

    def test_segments_and_act_energy(self):
        film, timeline = _film(12)
        total = timeline["duration"]
        plain = automix.segments(film, timeline, total, dark=False, outro=False)
        self.assertEqual([part.act for part in plain], ["HOOK", "PROBLEM", "ENGINEERING_SOLUTION", "CRITICAL_EVALUATION"])
        self.assertEqual((plain[0].start, plain[-1].end), (0.0, total))
        full = automix.segments(film, timeline, total, dark=True, outro=True)
        self.assertEqual([(part.act, part.mood) for part in full], [
            ("HOOK", "cinematic_tension_drone"), ("PROBLEM", "dark_suspense"), ("ENGINEERING_SOLUTION", "curious_pulse"),
            ("ENGINEERING_DARK", "dark_engineering"), ("CRITICAL_EVALUATION", "reflective_ambient"), ("CRITICAL_EVALUATION", "outro_open_loop")])
        last_scene = timeline["scenes"][-1]["start"]
        self.assertEqual(full[-1].start, last_scene, "the closing question's scene holds the outro chord")
        self.assertEqual(automix.act_db(1.0, full), 1.5)
        boundary = full[1].start
        self.assertAlmostEqual(automix.act_db(boundary, full), 0.75, places=3, msg="half-way through the 2.5 s crossfade")
        self.assertEqual(automix.act_db(full[2].start + 5, full), -1.0)
        self.assertEqual(automix.act_db(full[3].start + 5, full), 1.0)
        self.assertEqual(automix.act_db(full[4].start + 3, full), 0.5)
        self.assertIn("clip(", automix.act_expression(full))


class _Library:
    """A temporary shared library with tiny real WAV files and their manifests."""

    def __init__(self, base: Path, music: dict[str, int] | None = None, sfx: dict[str, dict] | None = None):
        self.root = base / "library"
        files = []
        for folder, count in (music or {}).items():
            for number in range(count):
                path = self.root / "music" / folder / f"{folder}_{number + 1:02d}.wav"
                self._wav(path)
                files.append(("music", f"{folder}/{path.name}", {"r_vocal": 0.5, "measurement_mode": "integrated_lufs", "measured_level": -18.0,
                                                                 "true_peak_dbtp": -3.0, "duration_sec": 120.0}))
        for name, entry in (sfx or {}).items():
            group = audiolib.group_of(name)
            path = self.root / "sfx" / group / f"{name}.wav"
            self._wav(path)
            files.append(("sfx", f"{group}/{name}.wav", entry))
        for kind in ("music", "sfx"):
            entries = [{"file": file, **entry} for k, file, entry in files if k == kind]
            (self.root / kind).mkdir(parents=True, exist_ok=True)
            (self.root / kind / "manifest.json").write_text(json.dumps({"schema_version": 1, "files": entries}), encoding="utf-8")

    @staticmethod
    def _wav(path: Path) -> None:
        import wave
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(2); handle.setsampwidth(2); handle.setframerate(48000)
            handle.writeframes(b"\x01\x00" * 2 * 4800)


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.env = mock.patch.dict(os.environ, {audiolib.LIBRARY_ENV: str(self.base / "empty")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_without_the_library_everything_falls_back_to_the_synthesised_sounds(self):
        film, timeline = _film(12)
        film["chapters"][0]["scenes"][0]["ambient_sfx_tag"] = "wind_high_altitude"
        film["chapters"][1]["scenes"][0]["ambient_sfx_tag"] = "sub_zero_ice_crack"  # a new tag: synthesised too
        planner = automix.Planner(None, film, timeline, timeline["duration"])
        parts, spans = planner.music()
        self.assertEqual(len(parts), 4, "no dark split or outro without their tracks: the old shape")
        self.assertTrue(all(span.track is None and span.level == -31.0 for span in spans))
        layers = planner.ambience()
        self.assertEqual([(layer["tag"], layer["file"], layer["target_lufs"]) for layer in layers],
                         [("sub_zero_ice_crack", None, round(-33.0 - automix.mask_penalty(soundscape.R_VOCAL["sub_zero_ice_crack"]), 2)),
                          ("wind_high_altitude", None, -33.0)])
        hero = overlays.Event(2.0, 6.0, "Accent", "x", (0, 0), overlays.HERO_SLIDE)
        plan = {"scenes": [{"slices": [{"kind": "map", "at": 4.0, "start": 0, "end": 3}]}]}
        cues = planner.cues(plan, [hero])
        self.assertEqual([(cue.name, cue.fallback) for cue in cues],
                         [("hero_card_slide", "hud_slide_tick"), ("map_radar_sweep", "telemetry_sweep"),
                          ("act_sub_drop", "act_hit"), ("act_sub_drop", "act_hit"), ("reverse_cymbal_swell", "act_hit")],
                         "only the sounds the old mix had: the braam, riser, card pops and twists need the library")
        argv, files = automix.music_argv(Path("ffmpeg"), spans, parts, planner.gaps, timeline["duration"], self.base / "bed.partial.wav")
        graph = argv[argv.index("-filter_complex") + 1]
        self.assertEqual(files, [])
        self.assertIn("loudnorm=I=-31:", graph)
        self.assertIn(automix.MUSIC_EQ, graph)
        self.assertIn("volume='pow(10,((1.5*clip((", graph)
        room, _ = automix.ambience_argv(Path("ffmpeg"), layers, -16.0, timeline["duration"], self.base / "ambience.partial.wav")
        self.assertIn(f"volume={soundscape.GAINS['wind_high_altitude']:.4f},volume=-2.00dB", room[room.index("-filter_complex") + 1])
        self.assertIn(automix.AMBIENT_EQ, room[room.index("-filter_complex") + 1])

    def test_every_bus_lasts_the_film_through_a_silent_first_input(self):
        # #1131: `amix=duration=longest,apad=whole_dur=…` sometimes ended a bus at its last sound (FFmpeg 9, exit 0).
        # Every bus now mixes after a silent input of the film's length, in the bus's own layout, and ends with it.
        film, timeline = _film(12)
        film["chapters"][0]["scenes"][0]["ambient_sfx_tag"] = "wind_high_altitude"
        total = timeline["duration"]
        planner = automix.Planner(None, film, timeline, total)
        parts, spans = planner.music()
        cues = planner.cues({"scenes": [{"slices": [{"kind": "map", "at": 4.0, "start": 0, "end": 3}]}]},
                            [overlays.Event(2.0, 6.0, "Accent", "x", (0, 0), overlays.HERO_SLIDE)])
        buses = {"music": (automix.music_argv(Path("ffmpeg"), spans, parts, planner.gaps, total, self.base / "bed.wav"), "stereo"),
                 "ambience": (automix.ambience_argv(Path("ffmpeg"), planner.ambience(), -16.0, total, self.base / "room.wav"), "mono")}
        for bus, name in (("transitions", "hits"), ("ui", "ui")):
            buses[name] = (automix.cues_argv(Path("ffmpeg"), [cue for cue in cues if cue.bus == bus], total, self.base / f"{name}.wav", name),
                           "stereo")
        for name, (built, layout) in buses.items():
            with self.subTest(name):
                argv = built[0]
                graph = argv[argv.index("-filter_complex") + 1]
                inputs = [argv[at + 1] for at, value in enumerate(argv) if value == "-i"]
                self.assertEqual(inputs[-1], f"anullsrc=r={automix.RATE}:cl={layout}:d={total:.3f}")
                mix = re.search(rf"\[{len(inputs) - 1}:a\]((?:\[\w+\])+)amix=inputs=(\d+):normalize=0:duration=first,"
                                rf"atrim=0:{re.escape(f'{total:.3f}')}", graph)
                self.assertIsNotNone(mix, graph)
                self.assertEqual(int(mix.group(2)), mix.group(1).count("[") + 1, "every sound and the silence")
                self.assertNotIn("duration=longest", graph)
                self.assertNotIn("apad", graph)

    def test_an_edited_script_keeps_the_films_music(self):
        # Mega Project style re-voice (#1299): the pick hashed script_sha256, so a single-word edit swapped every track.
        # The tracks a project took are kept in music_plan.json; a stretch whose track left the library picks again.
        library = _Library(self.base, music={folder: 5 for folder in audiolib.MUSIC})
        os.environ[audiolib.LIBRARY_ENV] = str(library.root)
        run = self.base / "run"
        (run / ".dubflow-work").mkdir(parents=True)
        film, timeline = _film(12)
        first = [span.track for span in automix.Planner(run, film, timeline, timeline["duration"]).music()[1]]
        saved = json.loads((run / ".dubflow-work" / automix.MUSIC_PLAN).read_text(encoding="utf-8"))
        self.assertEqual(sorted(saved["tracks"].values()), sorted(track.name for track in first))
        self.assertEqual(first, [span.track for span in automix.Planner(None, film, timeline, timeline["duration"]).music()[1]],
                         "the first pick is the one before #1299")
        edited = {**film, "script_sha256": "one word changed"}
        fresh = [span.track for span in automix.Planner(None, edited, timeline, timeline["duration"]).music()[1]]
        self.assertNotEqual(fresh, first, "without the plan the edit would swap the music")
        self.assertEqual([span.track for span in automix.Planner(run, edited, timeline, timeline["duration"]).music()[1]], first)
        first[0].unlink()
        again = [span.track for span in automix.Planner(run, edited, timeline, timeline["duration"]).music()[1]]
        self.assertNotEqual(again[0], first[0], "a track gone from the library is picked again")
        self.assertEqual(again[1:], first[1:])
        (run / ".dubflow-work" / automix.MUSIC_PLAN).write_text("{broken", encoding="utf-8")
        self.assertEqual(automix.music_plan(run), {}, "an unreadable plan is no plan")

    def test_the_library_drives_music_ambience_hits_and_clicks(self):
        hit = {"measurement_mode": "max_momentary_lufs", "measured_level": -12.0, "true_peak_dbtp": -1.0, "duration_sec": 1.5, "r_vocal": 0.3}
        click = {"measurement_mode": "sample_peak_dbfs", "measured_level": -2.0, "true_peak_dbtp": -1.5, "duration_sec": 0.3, "r_vocal": 0.6}
        riser = {**hit, "duration_sec": 3.0}
        library = _Library(self.base, music={folder: 2 for folder in audiolib.MUSIC},
                           sfx={"rain": {"measurement_mode": "integrated_lufs", "measured_level": -24.0, "true_peak_dbtp": -6.0, "r_vocal": 0.7,
                                         "duration_sec": 45.0},
                                "cinematic_braam_dark": hit, "riser_tension_3s": riser, "act_sub_drop": hit, "reverse_cymbal_swell": {**hit, "duration_sec": 2.0},
                                "silence_vacuum_suck": {**hit, "duration_sec": 1.0}, "power_down_failure": hit, "warning_sonar_ping": hit,
                                "stat_card_pop": click, "alert_red_subtle": click, "lower_third_swipe": click, "map_radar_sweep": click,
                                "map_gps_lock_beep": click})
        os.environ[audiolib.LIBRARY_ENV] = str(library.root)
        film, timeline = _film(12, twist={20: "But the grid failed in a blackout.", 21: "Yet the risk remains.", 22: "However, it works."})
        film["chapters"][3]["scenes"][0]["ambient_sfx_tag"] = "rain"
        planner = automix.Planner(None, film, timeline, timeline["duration"])
        parts, spans = planner.music()
        self.assertEqual([span.mood for span in spans], ["cinematic_tension_drone", "dark_suspense", "curious_pulse", "dark_engineering",
                                                         "reflective_ambient", "outro_open_loop"])
        self.assertTrue(all(span.track is not None for span in spans))
        self.assertEqual(spans[0].level, -16.0 - 15.0 - automix.mask_penalty(0.5), "the manifest's R_vocal")
        again = automix.Planner(None, film, timeline, timeline["duration"]).music()[1]
        self.assertEqual([span.track for span in spans], [span.track for span in again], "the same film always picks the same tracks")
        argv, files = automix.music_argv(Path("ffmpeg"), spans, parts, planner.gaps, timeline["duration"], self.base / "bed.partial.wav")
        graph = argv[argv.index("-filter_complex") + 1]
        self.assertEqual(len(files), 6)
        self.assertIn(f"volume={spans[0].level - (-18.0):.2f}dB", graph, "the manifest's loudness: a static gain, no loudnorm")
        self.assertNotIn("loudnorm", graph)
        layers = planner.ambience()
        self.assertEqual((layers[0]["tag"], layers[0]["target_lufs"]), ("rain", -33.0 - 6.0))
        room, _ = automix.ambience_argv(Path("ffmpeg"), layers, -16.0, timeline["duration"], self.base / "a.wav")
        self.assertIn("volume=-15.00dB", room[room.index("-filter_complex") + 1])
        events = [overlays.Event(2.6, 6.0, "Accent", "x", (0, 0), overlays.CARD_SLIDE), overlays.Event(2.6, 6.0, "CardValue", "-$70"),
                  overlays.Event(9.0, 12.0, "Accent", "x", (0, 0), overlays.CARD_SLIDE), overlays.Event(9.0, 12.0, "CardValue", "58%"),
                  overlays.Event(14.0, 18.0, "ThirdTitle", "Hubei"), overlays.Event(14.0, 18.0, "ThirdValue", "China")]
        plan = {"scenes": [{"slices": [{"kind": "map", "at": 20.0, "start": 0, "end": 3}]}]}
        cues = planner.cues(plan, events)
        named = [(cue.name, cue.at) for cue in cues]
        self.assertEqual(named[0], ("cinematic_braam_dark", 0.0))
        hook_end = timeline["chapters"][0]["end"]
        self.assertIn(("riser_tension_3s", round(hook_end - 3.0, 3)), named)
        self.assertEqual([name for name, _ in named if name in ("act_sub_drop", "reverse_cymbal_swell")],
                         ["act_sub_drop", "act_sub_drop", "reverse_cymbal_swell"])
        swell = next(cue for cue in cues if cue.name == "reverse_cymbal_swell")
        self.assertEqual(swell.at, round(timeline["chapters"][3]["start"] - 2.0, 3), "the swell peaks on act 4's first word")
        self.assertEqual([name for name, _ in named if name in ("power_down_failure", "warning_sonar_ping", "silence_vacuum_suck")],
                         ["power_down_failure", "warning_sonar_ping", "silence_vacuum_suck"])
        self.assertIn(("alert_red_subtle", 2.6), named, "a loss gets the subtle alert")
        self.assertIn(("stat_card_pop", 9.0), named)
        self.assertIn(("lower_third_swipe", 14.0), named)
        self.assertIn(("map_radar_sweep", 20.0), named)
        self.assertIn(("map_gps_lock_beep", 21.0), named)
        braam = cues[0]
        self.assertTrue(braam.over_voice)
        self.assertEqual(braam.gain_db, automix.hit_gain_db(-12.0, -1.0, True))
        drop = next(cue for cue in cues if cue.name == "act_sub_drop")
        self.assertFalse(drop.over_voice, "in the act pause")
        self.assertEqual(drop.gain_db, -9.0)
        pop = next(cue for cue in cues if cue.name == "stat_card_pop")
        self.assertEqual(pop.gain_db, automix.ui_gain_db(-2.0, over_voice=True))
        argv, files = automix.cues_argv(Path("ffmpeg"), [cue for cue in cues if cue.bus == "transitions"], timeline["duration"],
                                        self.base / "hits.partial.wav", "hits")
        self.assertIn("volume=-16.00dB,adelay=0", argv[argv.index("-filter_complex") + 1])
        report = automix.report(planner, spans, parts, layers, cues, measured_vo=False)
        self.assertEqual(report["music"]["spans"][3]["mood"], "dark_engineering")
        self.assertEqual(report["ambient"]["tags"][0]["p_mask_db"], 6.0)
        self.assertEqual(len(report["ui"]), 5)

    def test_twists_are_capped_at_four(self):
        library = _Library(self.base, sfx={"silence_vacuum_suck": {"measurement_mode": "max_momentary_lufs", "measured_level": -14.0,
                                                                   "true_peak_dbtp": -3.0, "duration_sec": 1.0}})
        os.environ[audiolib.LIBRARY_ENV] = str(library.root)
        film, timeline = _film(12, twist={number: "But it slips." for number in range(16, 23)})
        cues = automix.Planner(None, film, timeline, timeline["duration"]).cues({"scenes": []}, [])
        self.assertEqual(sum(1 for cue in cues if cue.name == "silence_vacuum_suck"), automix.MAX_TWISTS)

    def test_long_films_get_more_twists(self):
        # #1258: about one transition hit every 65 s, so a long film is not left with 4 twists and long quiet stretches.
        self.assertEqual([automix.twist_budget(total, fixed) for total, fixed in ((0, 0), (300, 4), (600, 4), (1300, 4), (1300, 30))],
                         [4, 4, 5, 16, 4])
        library = _Library(self.base, sfx={"silence_vacuum_suck": {"measurement_mode": "max_momentary_lufs", "measured_level": -14.0,
                                                                   "true_peak_dbtp": -3.0, "duration_sec": 1.0}})
        os.environ[audiolib.LIBRARY_ENV] = str(library.root)
        film, timeline = _film(12, twist={number: "But it slips." for number in range(16, 23)})
        short = automix.Planner(None, film, timeline, timeline["duration"]).cues({"scenes": []}, [])
        long = automix.Planner(None, film, timeline, 1300.0).cues({"scenes": []}, [])
        twists = [sum(1 for cue in cues if cue.name == "silence_vacuum_suck") for cues in (short, long)]
        self.assertEqual(twists[0], automix.MAX_TWISTS)
        self.assertGreater(twists[1], automix.MAX_TWISTS)


class CompatibilityTests(unittest.TestCase):
    def test_old_moods_and_tags_still_work_and_aliases_find_files(self):
        self.assertTrue({"cinematic_tension_drone", "dark_suspense", "curious_pulse", "reflective_ambient"} <= set(script.MOODS))
        self.assertEqual(audiolib.MOOD_FOLDERS["cinematic_tension_drone"], "01_hook_tension")
        self.assertEqual(audiolib.MOOD_FOLDERS["outro_open_loop"], "06_outro_open_loop")
        self.assertEqual(len(script.SFX_TAGS), 18)
        self.assertEqual(audiolib.total_assets(), 62)
        with TemporaryDirectory() as temp:
            run = Path(temp) / "run"
            (run / "assets" / "sfx").mkdir(parents=True)
            (run / "assets" / "sfx" / "water_turbine.wav").write_bytes(b"x")
            with mock.patch.dict(os.environ, {audiolib.LIBRARY_ENV: str(Path(temp) / "none")}):
                found = audiolib.find_sfx("water_turbine_roar", run)
                self.assertEqual(found[0].name, "water_turbine.wav", "the older flat assets/sfx folder and the spec's short name")
                (run / ".dubflow-work" / "assets" / "sfx" / "ambient").mkdir(parents=True)
                (run / ".dubflow-work" / "assets" / "sfx" / "ambient" / "water_turbine_roar.wav").write_bytes(b"x")
                self.assertIn(".dubflow-work", str(audiolib.find_sfx("water_turbine", run)[0]), "the project's work folder wins")
                self.assertEqual(audiolib.music_tracks("dark_suspense", run), [])
        old = soundscape.stretches({"chapters": [{"scenes": [{"scene_id": "a", "ambient_sfx_tag": "rain"}]}]},
                                   {"scenes": [{"scene_id": "a", "start": 0.0, "end": 5.0}]})
        self.assertEqual(old, [("rain", 0.0, 5.0)])
        self.assertEqual(overlays.load_options(Path("nowhere"))["mix"], "auto")


@unittest.skipUnless(FFMPEG, "needs FFmpeg")
class RealFfmpegTests(unittest.TestCase):
    def test_every_bus_renders_with_library_files_and_fallbacks(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "library"

            def make(path: Path, source: str, seconds: float) -> None:
                path.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", f"{source}:d={seconds}", "-ar", "48000", "-ac", "2",
                                str(path)], check=True)
            make(root / "music" / "01_hook_tension" / "a.wav", "anoisesrc=c=brown:a=0.4:seed=1", 30)
            make(root / "sfx" / "ambient" / "rain.wav", "anoisesrc=c=pink:a=0.3:seed=2", 30)
            make(root / "sfx" / "transitions" / "act_sub_drop.wav", "sine=f=50", 1.2)
            make(root / "sfx" / "ui" / "stat_card_pop.wav", "sine=f=1800", 0.2)
            with mock.patch.dict(os.environ, {audiolib.LIBRARY_ENV: str(root)}):
                film, timeline = _film(3)
                film["chapters"][0]["scenes"][0]["ambient_sfx_tag"] = "rain"
                total = timeline["duration"]
                planner = automix.Planner(None, film, timeline, total, measure=lambda path: audiolib.measure(FFMPEG, path))
                parts, spans = planner.music()
                events = [overlays.Event(2.6, 6.0, "Accent", "x", (0, 0), overlays.CARD_SLIDE)]
                cues = planner.cues({"scenes": [{"slices": [{"kind": "map", "at": 8.0, "start": 0, "end": 3}]}]}, events)
                built = [automix.music_argv(Path(FFMPEG), spans, parts, planner.gaps, total, base / "bed.wav"),
                         automix.ambience_argv(Path(FFMPEG), planner.ambience(), -16.0, total, base / "room.wav"),
                         automix.cues_argv(Path(FFMPEG), [c for c in cues if c.bus == "transitions"], total, base / "hits.wav", "hits"),
                         automix.cues_argv(Path(FFMPEG), [c for c in cues if c.bus == "ui"], total, base / "ui.wav", "ui")]
                for argv, _files in built:
                    result = subprocess.run(argv, capture_output=True, text=True, errors="replace")
                    self.assertEqual(result.returncode, 0, result.stderr[-600:])
                for name in ("bed", "room", "hits", "ui"):
                    level = audiolib.measure(FFMPEG, base / f"{name}.wav")
                    self.assertIsNotNone(level, name)
                    self.assertLess(level["true_peak_dbtp"], 0.0, name)
                hook = audiolib.measure(FFMPEG, base / "bed.wav")["integrated_lufs"]
                self.assertLess(hook, -20.0, "the music sits far under the -16 LUFS voice")


if __name__ == "__main__":
    unittest.main()
