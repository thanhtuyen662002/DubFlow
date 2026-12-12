"""Call-to-action inserts (Issue #1223, ADR-0073): options, where they go, the shifts after them, the voice cache, the
picture under them, their card and a render with them."""
from __future__ import annotations

from array import array
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
import wave

from engine.dubflow.docu import continuity, cta, roughcut, script
from engine.dubflow.docu.project import DocuError, load_spec, spec_path, write_json

from test_docu import make_run

RATE = 48_000


def _timeline(scenes: list[tuple[str, str, float, float]], duration: float) -> dict:
    """(scene_id, chapter_type, start, end) each with one sentence; chapters from where their first scene starts."""
    chapters: list[dict] = []
    for scene_id, chapter, start, end in scenes:
        if not chapters or chapters[-1]["chapter_type"] != chapter:
            if chapters:
                chapters[-1]["slot_end"] = round(start, 3)
            chapters.append({"chapter_type": chapter, "start": start, "end": end})
        chapters[-1]["end"] = end
    chapters[-1]["slot_end"] = duration
    return {"duration": duration, "producer": "kokoro:abc", "voice_id": "am_michael", "speed": 1.0, "chapters": chapters,
            "scenes": [{"scene_id": scene_id, "chapter_type": chapter, "start": start, "end": end,
                        "sentences": [{"text": f"Line of {scene_id}.", "start": start, "end": end}]}
                       for scene_id, chapter, start, end in scenes]}


def _plan(scenes: list[tuple[str, float, float]], duration: float) -> dict:
    """(scene_id, film start, film end) each with one slice of its own source, cut where the scene starts."""
    return {"duration": duration, "sources": [{"id": f"src_{index:02d}"} for index in range(1, len(scenes) + 1)],
            "scenes": [{"scene_id": scene_id, "start": start, "end": end,
                        "slices": [{"source_id": f"src_{index:02d}", "start": 10.0, "end": 10.0 + end - start, "at": start}]}
                       for index, (scene_id, start, end) in enumerate(scenes, 1)]}


def _long_film(chapter_at: float | None) -> tuple[dict, dict]:
    """A 600 s film of 20 scenes of 30 s (a sentence from +0.3 to +29.6 s); the hook is the first two; a chapter
    starts at ``chapter_at`` (a scene start) when given."""
    rows, cuts = [], []
    for index in range(20):
        start = index * 30.0
        chapter = "HOOK" if index < 2 else ("RESOLUTION" if chapter_at is not None and start >= chapter_at else "PROBLEM")
        rows.append((f"sc_{index + 1:03d}", chapter, start + 0.3, start + 29.6))
        cuts.append((f"sc_{index + 1:03d}", start, start + 30.0))
    return _timeline(rows, 600.0), _plan(cuts, 600.0)


class FakeVoice:
    """A narration ``Speaker``: one second of a quiet tone per line, counting what it is asked."""

    sample_rate = RATE

    def __init__(self, asked: list[str], seconds: float = 1.0) -> None:
        self.asked, self.seconds = asked, seconds

    def speak(self, text: str) -> list[float]:
        self.asked.append(text)
        return [0.0] * 4800 + [0.3 * math.sin(2 * math.pi * 440 * index / RATE) for index in range(round(self.seconds * RATE))] + [0.0] * 4800

    def close(self) -> None:
        pass


def _measure(path: Path) -> dict:
    return {"integrated_lufs": -16.0 if path.name == "narration.wav" else -20.0, "true_peak_dbtp": -12.0}


def _silence(path: Path, seconds: float) -> None:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1); handle.setsampwidth(2); handle.setframerate(RATE)
        handle.writeframes(b"\x00\x00" * round(seconds * RATE))


def _samples(path: Path) -> array:
    with wave.open(str(path), "rb") as handle:
        values = array("h")
        values.frombytes(handle.readframes(handle.getnframes()))
    return values


class OptionTests(unittest.TestCase):
    def test_options_are_checked_merged_and_kept_with_the_project(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            self.assertEqual(cta.load_options(run), {"enabled": False, "mid": None, "end": None})
            with self.assertRaises(DocuError):
                cta.save_options(run, enabled=True)  # nothing to say
            scenes = ["sc_001", "sc_002", "sc_003"]
            chosen = cta.save_options(run, enabled=True, mid={"text": "  Like   and subscribe. "}, end={"text": "Comment below."},
                                      scenes=scenes)
            self.assertEqual(chosen["mid"], {"after_scene": "auto", "text": "Like and subscribe."})
            self.assertEqual(cta.wanted(chosen), [("mid", "Like and subscribe."), ("end", "Comment below.")])
            # A change merges over what is set; unknown keys, scenes and the last scene are refused.
            self.assertEqual(cta.save_options(run, mid={"after_scene": "sc_002"}, scenes=scenes)["mid"],
                             {"after_scene": "sc_002", "text": "Like and subscribe."})
            for bad in ({"after_scene": "sc_009"}, {"after_scene": "sc_003"}, {"after_scene": "middle"}, {"where": "auto"}):
                with self.assertRaises(DocuError):
                    cta.save_options(run, mid=bad, scenes=scenes)
            with self.assertRaises(DocuError):
                cta.save_options(run, end={"text": "x" * (cta.MAX_TEXT + 1)})
            self.assertEqual(cta.save_options(run, end={"label": "What next?"})["end"], {"text": "Comment below.", "label": "What next?"})
            # Kept with the project; null takes one away; enabled false keeps the lines but renders none.
            self.assertEqual(cta.load_options(run)["mid"]["after_scene"], "sc_002")
            self.assertIsNone(cta.save_options(run, end=None)["end"])
            self.assertEqual(cta.wanted(cta.save_options(run, enabled=False)), [])
            self.assertEqual(cta.load_options(run)["mid"]["text"], "Like and subscribe.")


class PlacementTests(unittest.TestCase):
    def test_auto_prefers_a_chapter_boundary_in_the_middle(self):
        timeline, plan = _long_film(chapter_at=300.0)
        self.assertEqual(cta.auto_boundary(plan, timeline)[:2], ("sc_010", 9000))
        self.assertIn("chương", cta.auto_boundary(plan, timeline)[2])
        # A chapter at 330 s (55 %) is still inside the window and wins over the scene boundary at 300 s.
        timeline, plan = _long_film(chapter_at=330.0)
        self.assertEqual(cta.auto_boundary(plan, timeline)[:2], ("sc_011", 9900))

    def test_auto_falls_back_to_the_scene_boundary_nearest_the_middle(self):
        timeline, plan = _long_film(chapter_at=None)
        scene_id, frame, rule = cta.auto_boundary(plan, timeline)
        self.assertEqual((scene_id, frame), ("sc_010", 9000))
        self.assertIn("chỗ nối hai cú máy", rule)
        # A chapter far from the middle is not taken while a scene boundary is inside 40-60 %.
        timeline, plan = _long_film(chapter_at=450.0)
        self.assertEqual(cta.auto_boundary(plan, timeline)[:2], ("sc_010", 9000))

    def test_auto_comes_right_after_a_technical_detail(self):
        timeline, plan = _long_film(chapter_at=None)
        # sc_008 (ending at 240 s, 40 %) explains a figure: it wins over the plain scene boundary at 300 s.
        scene_id, frame, rule = cta.auto_boundary(plan, timeline, {"sc_008"})
        self.assertEqual((scene_id, frame), ("sc_008", 7200))
        self.assertIn("chi tiết kỹ thuật", rule)
        # Of two, the one nearer the middle; one outside 40-60 % is not taken while the window has a boundary.
        self.assertEqual(cta.auto_boundary(plan, timeline, {"sc_008", "sc_009"})[:2], ("sc_009", 8100))
        self.assertEqual(cta.auto_boundary(plan, timeline, {"sc_004"})[:2], ("sc_010", 9000))
        # A chapter outside the window does not beat a technical detail inside it.
        timeline, plan = _long_film(chapter_at=450.0)
        self.assertEqual(cta.auto_boundary(plan, timeline, {"sc_008"})[:2], ("sc_008", 7200))

    def test_auto_never_splits_a_chapter_when_one_ends_in_the_window(self):
        # #1258: a chapter boundary in 40-60 % wins over a scene that has just explained a figure (sc_008, 40 %).
        timeline, plan = _long_film(chapter_at=330.0)
        scene_id, frame, rule = cta.auto_boundary(plan, timeline, {"sc_008", "sc_009"})
        self.assertEqual((scene_id, frame), ("sc_011", 9900))
        self.assertIn("ranh giới chương", rule)
        # Which scenes explain one: a number card (not a lower third or a step), or a data slide the film draws.
        script = {"chapters": [{"chapter_type": "PROBLEM", "scenes": [
            {"scene_id": "sc_003", "on_screen_graphic": {"type": "CALLOUT", "title": "Span", "value": "1,666 m"}},
            {"scene_id": "sc_004", "on_screen_graphic": {"type": "LOWER_THIRD", "title": "Lingdingyang Bridge"}},
            {"scene_id": "sc_005", "on_screen_graphic": {"type": "STEP", "title": "Sink the tunnel element"}},
            {"scene_id": "sc_006", "on_screen_graphic": None}]}]}
        plan["graphics"] = {"g1": {"scene_id": "sc_007", "kind": "chart"}, "g2": {"scene_id": "sc_009", "kind": "map"}}
        plan["scenes"][6]["slices"][0].update(kind="infographic", ref="g1")
        plan["scenes"][8]["slices"][0].update(kind="map", ref="g2")
        self.assertEqual(cta.technical_scenes(None, plan, script), frozenset({"sc_003", "sc_007"}))

    def test_auto_keeps_a_continuous_shot_whole(self):
        timeline, plan = _long_film(chapter_at=None)
        # sc_011 goes on with sc_010's shot: an insert at 300 s would cut away from it and come back.
        plan["scenes"][10]["slices"][0].update(source_id="src_10", start=40.0, end=70.0)
        self.assertTrue(cta.splits_shot(plan, 9000))
        self.assertFalse(cta.splits_shot(plan, 8100))
        scene_id, frame, rule = cta.auto_boundary(plan, timeline)
        self.assertEqual((scene_id, frame), ("sc_009", 8100))
        self.assertIn("hai cú máy", rule)
        # Asked for by name, it is placed there with a warning.
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            options = cta.save_options(run, enabled=True, mid={"after_scene": "sc_010", "text": "Like and subscribe."})
            placed = cta.layout(run, plan, timeline, options, "en", need_voice=False)[0]
            self.assertEqual(placed.frame, 9000)
            self.assertTrue(any("cú máy liền" in warning for warning in placed.warnings))

    def test_auto_never_lands_in_the_hook(self):
        # A 100 s film: its middle (50 s) is inside the first minute, so the first boundary after the hook is used.
        rows = [(f"sc_{index + 1:03d}", "HOOK" if index < 3 else "PROBLEM", index * 20.0 + 0.3, index * 20.0 + 19.6) for index in range(5)]
        timeline = _timeline(rows, 100.0)
        plan = _plan([(f"sc_{index + 1:03d}", index * 20.0, index * 20.0 + 20.0) for index in range(5)], 100.0)
        scene_id, frame, _rule = cta.auto_boundary(plan, timeline)
        self.assertGreaterEqual(frame / cta.FPS, cta.HOOK_SECONDS)
        self.assertEqual(scene_id, "sc_003")
        # Nothing after the hook and before the last 30 s: refused, never inside the hook.
        short = _timeline(rows[:4], 80.0)
        with self.assertRaises(DocuError):
            cta.auto_boundary(_plan([(f"sc_{index + 1:03d}", index * 20.0, index * 20.0 + 20.0) for index in range(4)], 80.0), short)

    def test_the_audio_goes_in_inside_the_pause(self):
        timeline = _timeline([("sc_001", "HOOK", 0.2, 2.6), ("sc_002", "PROBLEM", 3.1, 5.6)], 6.0)
        self.assertEqual(cta.splice_sample(timeline, 90), 90 * cta.SAMPLES_PER_FRAME)  # 3.0 s: well inside the pause
        # A scene whose first word starts 10 ms before its picture cut: the audio goes in 60 ms inside the pause.
        early = _timeline([("sc_001", "HOOK", 0.2, 2.6), ("sc_002", "PROBLEM", 2.99, 5.6)], 6.0)
        self.assertEqual(cta.splice_sample(early, 90), round((2.99 - cta.PAUSE_MARGIN) * RATE))
        # Inside a sentence: refused.
        with self.assertRaises(DocuError):
            cta.splice_sample(_timeline([("sc_001", "HOOK", 0.2, 5.6)], 6.0), 90)

    def test_layout_places_both_and_refuses_a_line_without_its_voice(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            timeline = _timeline([("sc_001", "HOOK", 0.2, 2.6), ("sc_002", "PROBLEM", 3.1, 5.6)], 6.0)
            plan = _plan([("sc_001", 0.0, 3.0), ("sc_002", 3.0, 6.0)], 6.0)
            options = cta.save_options(run, enabled=True, mid={"after_scene": "sc_001", "text": "Like and subscribe."},
                                       end={"text": "Tell us in the comments."})
            with self.assertRaises(DocuError) as caught:
                cta.layout(run, plan, timeline, options, "en")
            self.assertIn("set_cta", caught.exception.message)
            preview = cta.layout(run, plan, timeline, options, "en", need_voice=False)
            self.assertEqual([(item.kind, item.frame) for item in preview], [("mid", 90), ("end", 180)])
            self.assertTrue(any("mở đầu" in warning for warning in preview[0].warnings))  # sc_001 is in the hook
            cta.speak(run, timeline, options, "en", speaker=lambda: FakeVoice([]), ffmpeg=Path("ffmpeg"), measure=_measure)
            mid, end = cta.layout(run, plan, timeline, options, "en")
            self.assertEqual((mid.frames, end.frames), (round(cta.MIN_SECONDS["mid"] * 30), round(cta.MIN_SECONDS["end"] * 30)))
            self.assertAlmostEqual(mid.voice_seconds, 1.0 + 2 * cta.TRIM_KEEP, places=2)
            # A line too long for a CTA is refused; a long one is allowed with a warning.
            self.assertEqual(cta.insert_frames("mid", 4.0), math.ceil((cta.LEAD + 4.0 + cta.TAIL["mid"]) * 30))


class ShiftTests(unittest.TestCase):
    def _inserts(self) -> list[cta.Insert]:
        mid = cta.Insert("mid", "sc_001", 90, 114, "Like and subscribe.", "", 1.0, 0.3, "after_scene", "HOOK",
                         sample=round(2.98 * RATE))
        end = cta.Insert("end", "sc_002", 180, 138, "Tell us in the comments.", "", 1.0, 0.3, "end", "PROBLEM",
                         sample=180 * cta.SAMPLES_PER_FRAME)
        return [mid, end]

    def test_everything_after_an_insert_moves_by_its_length(self):
        inserts = self._inserts()
        picture = cta.shifts_of(inserts)
        self.assertEqual(picture, [(3.0, 3.8), (6.0, 4.6)])
        self.assertEqual(cta.shift(2.9, picture), 2.9)
        self.assertAlmostEqual(cta.shift(3.0, picture), 6.8)
        self.assertAlmostEqual(cta.shift(5.0, picture), 8.8)
        self.assertIsNone(cta.unshift(5.0, picture))  # inside the mid insert
        self.assertAlmostEqual(cta.unshift(8.8, picture), 5.0)
        self.assertEqual(cta.film_spans(inserts), [("mid", 3.0, 6.8), ("end", 9.8, 14.4)])
        # The voice goes in at its sample (2.98 s), its line after the lead.
        self.assertEqual([(start, end) for _item, start, end in cta.voice_spans(inserts)], [(3.28, 4.28), (10.1, 11.1)])

    def test_the_film_timeline_captions_and_plan_follow_the_inserts(self):
        inserts = self._inserts()
        timeline = _timeline([("sc_001", "HOOK", 0.2, 2.6), ("sc_002", "PROBLEM", 3.1, 5.6)], 6.0)
        film = cta.film_timeline(timeline, inserts)
        scenes = {scene["scene_id"]: scene for scene in film["scenes"]}
        self.assertEqual((scenes["sc_001"]["start"], scenes["sc_002"]["start"], scenes["sc_002"]["sentences"][0]["end"]), (0.2, 6.9, 9.4))
        self.assertEqual((scenes["cta_mid"]["cta"], scenes["cta_mid"]["start"], scenes["cta_mid"]["end"]), ("mid", 3.28, 4.28))
        self.assertEqual(scenes["cta_end"]["slot_end"], 14.4)
        # The chapter after the mid CTA starts after it; the hook's last beat (its act hit) moves past it.
        chapters = {chapter["chapter_type"]: chapter for chapter in film["chapters"]}
        self.assertEqual((chapters["HOOK"]["end"], chapters["PROBLEM"]["start"]), (6.78, 6.9))
        self.assertEqual(film["duration"], 14.4)
        self.assertEqual(timeline["scenes"][1]["start"], 3.1)  # the narration's own timeline is untouched
        srt = "1\n00:00:00,200 --> 00:00:02,600\nLine of sc_001.\n\n2\n00:00:03,100 --> 00:00:05,600\nLine of sc_002.\n"
        cues = re.findall(r"(\d\d:\d\d:\d\d,\d{3}) --> (\d\d:\d\d:\d\d,\d{3})\n([^\n]+)", cta.film_captions(srt, inserts))
        self.assertEqual(cues, [("00:00:00,200", "00:00:02,600", "Line of sc_001."), ("00:00:03,280", "00:00:04,280", "Like and subscribe."),
                                ("00:00:06,900", "00:00:09,400", "Line of sc_002."),
                                ("00:00:10,100", "00:00:11,100", "Tell us in the comments.")])
        plan = _plan([("sc_001", 0.0, 3.0), ("sc_002", 3.0, 6.0)], 6.0)
        inserts[0].picture = {"tier": "continue", "source_id": "src_01", "start": 13.0, "end": 16.8, "crop": None}
        film_plan = cta.film_plan(plan, inserts, click=True)
        order = [(scene["scene_id"], scene["slices"][0]["at"]) for scene in film_plan["scenes"]]
        self.assertEqual(order, [("sc_001", 0.0), ("cta_mid", 3.0), ("sc_002", 6.8), ("cta_end", 9.8)])
        piece = film_plan["scenes"][1]["slices"][0]
        self.assertEqual((piece["kind"], piece["source_id"], piece["click"]), ("cta", "src_01", cta.CLICK["mid"]))
        self.assertEqual(roughcut.ui_cues(film_plan, []), [("cta_click", 3.0 + cta.CLICK["mid"]), ("cta_click", 9.8 + cta.CLICK["end"])])
        self.assertNotIn("click", cta.film_plan(plan, inserts)["scenes"][1]["slices"][0])
        # check_film's continuity reads the footage either side as if the insert were not there.
        self.assertEqual(continuity.analyse(film_plan, {})["summary"], continuity.analyse(plan, {})["summary"])

    def test_the_audio_splice_keeps_every_sample_and_moves_it_by_the_insert(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            narration = folder / "narration.wav"
            values = array("h", (index % 3000 + 1 for index in range(6 * RATE)))
            with wave.open(str(narration), "wb") as handle:
                handle.setnchannels(1); handle.setsampwidth(2); handle.setframerate(RATE)
                handle.writeframes(values.tobytes())
            voice = folder / "voice.wav"
            with wave.open(str(voice), "wb") as handle:
                handle.setnchannels(1); handle.setsampwidth(2); handle.setframerate(RATE)
                handle.writeframes(array("h", [9000] * RATE).tobytes())
            inserts = self._inserts()
            inserts[0].voice = str(voice)
            out = folder / "narration-cta.wav"
            cta.splice(narration, inserts, out)
            spliced = _samples(out)
            self.assertEqual(len(spliced), 6 * RATE + (114 + 138) * cta.SAMPLES_PER_FRAME)
            at = inserts[0].sample
            fade = round(cta.SPLICE_FADE * RATE)
            self.assertEqual(spliced[: at - fade], values[: at - fade])
            lead = round(inserts[0].lead * RATE)
            self.assertEqual(set(spliced[at: at + lead]), {0})
            self.assertEqual(set(spliced[at + lead: at + lead + RATE]), {9000})
            moved = 114 * cta.SAMPLES_PER_FRAME
            self.assertEqual(spliced[at + moved + fade: 180 * 1600 + moved - fade], values[at + fade: 180 * 1600 - fade])
            self.assertEqual(set(spliced[180 * 1600 + moved:]), {0})  # the end CTA: silence (no voice given here)


class FrameShiftTests(unittest.TestCase):
    def test_a_slice_on_the_inserts_frame_plays_after_it_though_its_time_is_kept_to_the_millisecond(self):
        # EN 14 (#1299): the slice after the mid CTA is at 241.931 s, frame 7258, where the CTA goes in (241.9333 s).
        # It stayed before the CTA in the film plan, so check_film's variety check saw an aerial run across the CTA
        # (and the mix timed the slice's sound under it) while the render showed it after the CTA.
        plan = _plan([("sc_019", 230.0, 241.931), ("sc_020", 241.931, 250.0)], 250.0)
        plan["scenes"][0]["slices"].append({"source_id": "src_01", "start": 30.0, "end": 31.0, "at": 241.9})
        insert = cta.Insert("mid", "sc_019", 7258, 189, "Like.", "", 1.0, cta.LEAD, "after_scene", "PROBLEM")
        film = cta.film_plan(plan, [insert])
        order = [(piece["scene_id"], piece["at"]) for piece in continuity.footage(film)]
        self.assertEqual(order, [("sc_019", 230.0), ("sc_019", 241.9), ("cta_mid", 241.933333), ("sc_020", 248.231)],
                         "a slice a frame before the insert stays before it")
        self.assertEqual([scene["scene_id"] for scene in film["scenes"]], ["sc_019", "cta_mid", "sc_020"])
        self.assertEqual(cta.shift(241.931, cta.shifts_of([insert])), 241.931, "the voice's times keep their own rule")
        self.assertEqual(round(cta.shift(241.931, cta.shifts_of([insert]), frames=True), 3), 248.231)


class PictureTests(unittest.TestCase):
    def _footage(self, **changes) -> cta.Footage:
        values = {"windows": lambda source: [], "cuts": lambda source: [], "durations": {}, "clean": False}
        values.update(changes)
        return cta.Footage(**values)

    def _insert(self, kind: str = "mid", frame: int = 90) -> cta.Insert:
        return cta.Insert(kind, "sc_001", frame, 114, "Like.", "", 1.0, cta.LEAD, "after_scene", "PROBLEM")

    def test_the_previous_shot_goes_on_with_its_crop_and_a_gentle_push(self):
        plan = _plan([("sc_001", 0.0, 3.0), ("sc_002", 3.0, 6.0)], 6.0)
        plan["scenes"][0]["slices"][0]["crop"] = [0.1, 0.05, 0.8]
        windows = {"src_01": [[0.0, 30.0, 1.25, 0.1, 0.05, 0.8]]}
        footage = self._footage(windows=lambda source: windows.get(source, []), clean=True)
        picture = cta.pick_picture(plan, self._insert(), footage)
        self.assertEqual((picture["tier"], picture["source_id"], picture["start"], picture["end"]), ("continue", "src_01", 13.0, 16.8))
        self.assertEqual(picture["crop"], [0.1, 0.05, 0.8])
        self.assertLess(picture["zoom"][0], picture["zoom"][1])
        self.assertLessEqual(picture["zoom"][1] - picture["zoom"][0], cta.PUSH_MOST + 1e-9)

    def test_an_uncropped_hand_cut_goes_on_through_the_whole_frame_or_its_clean_window(self):
        # DE 12 (#1295): edit_scene_cuts leaves a hand cut without a crop, which the clean framing shows whole; the
        # insert never went on from it and took an aerial from the next scene instead.
        plan = _plan([("sc_001", 0.0, 3.0), ("sc_002", 3.0, 6.0)], 6.0)
        plan["scenes"][0]["slices"][0].pop("crop", None)
        plan["scenes"][1]["slices"][0].update(start=40.0, end=43.0)
        whole = {"src_01": [[0.0, 30.0, 1.0, 0.0, 0.0, 1.0]]}
        footage = self._footage(windows=lambda source: whole.get(source, []), clean=True)
        picture = cta.pick_picture(plan, self._insert(), footage)
        self.assertEqual((picture["tier"], picture["source_id"], picture["crop"]), ("continue", "src_01", [0.0, 0.0, 1.0]))
        self.assertNotIn("cửa sổ sạch", picture["note"])
        # The window clears only a crop: the insert goes on through it (a small punch in), and says so.
        cropped = {"src_01": [[0.0, 30.0, 1.25, 0.1, 0.05, 0.8]]}
        footage = self._footage(windows=lambda source: cropped.get(source, []), clean=True)
        picture = cta.pick_picture(plan, self._insert(), footage)
        self.assertEqual((picture["tier"], picture["crop"], picture["zoom"][0]), ("continue", [0.1, 0.05, 0.8], 1.0))
        self.assertIn("cửa sổ sạch", picture["note"])
        # Outside the clean framing an uncropped slice goes on uncropped, as before.
        picture = cta.pick_picture(plan, self._insert(), self._footage())
        self.assertEqual((picture["tier"], picture["crop"]), ("continue", None))

    def test_a_shot_cut_or_used_footage_moves_to_the_next_scene_then_to_unused_clean_footage(self):
        plan = _plan([("sc_001", 0.0, 3.0), ("sc_002", 3.0, 6.0)], 6.0)
        plan["scenes"][1]["slices"][0].update(start=20.0, end=23.0)
        # The previous shot ends 1 s after its slice: the next scene's first shot starts earlier instead.
        footage = self._footage(cuts=lambda source: [14.0] if source == "src_01" else [])
        picture = cta.pick_picture(plan, self._insert(), footage)
        self.assertEqual((picture["tier"], picture["source_id"], picture["start"], picture["end"]), ("lead_in", "src_02", 16.2, 20.0))
        # Both shot-ends blocked and the sources' other footage shown elsewhere: an unused clean window of the film.
        plan["scenes"].append({"scene_id": "sc_003", "start": 6.0, "end": 9.0,
                               "slices": [{"source_id": "src_02", "start": 15.0, "end": 18.0, "at": 6.0},
                                          {"source_id": "src_03", "start": 0.0, "end": 3.0, "at": 7.5}]})
        plan["duration"] = 9.0
        windows = {"src_03": [[0.0, 4.0, 1.0], [10.0, 40.0, 1.04, 0.0, 0.0, 1.0]]}
        footage = self._footage(cuts=lambda source: [14.0] if source == "src_01" else [], windows=lambda source: windows.get(source, []))
        picture = cta.pick_picture(plan, self._insert(), footage)
        self.assertEqual((picture["tier"], picture["source_id"], picture["start"]), ("film", "src_03", 10.0))
        # Nothing clean left: the farthest footage, framed tighter (never a freeze or black).
        footage = self._footage(cuts=lambda source: [14.0] if source == "src_01" else [])
        self.assertEqual(cta.pick_picture(plan, self._insert(), footage)["tier"], "repeat")
        # A film of stills only: refused.
        with self.assertRaises(DocuError):
            cta.pick_picture(plan, self._insert(), self._footage(unusable=frozenset({"src_01", "src_02", "src_03"})))

    def test_two_inserts_never_share_footage(self):
        plan = _plan([("sc_001", 0.0, 3.0), ("sc_002", 3.0, 6.0)], 6.0)
        windows = {"src_01": [[20.0, 40.0, 1.0, 0.0, 0.0, 1.0]]}
        cuts = {"src_01": [13.5], "src_02": [9.0, 13.5]}  # no shot runs on past its slice, none starts early enough
        footage = self._footage(cuts=lambda source: cuts[source], windows=lambda source: windows.get(source, []))
        mid = cta.pick_picture(plan, self._insert(), footage)
        self.assertEqual((mid["tier"], mid["source_id"], mid["start"], mid["end"]), ("film", "src_01", 20.0, 23.8))
        end = cta.pick_picture(plan, self._insert("end", 180), footage, taken=[mid])
        self.assertEqual((end["tier"], end["source_id"], end["start"]), ("film", "src_01", 23.8 + cta.REUSE_MARGIN))
        self.assertEqual(cta.pick_picture(plan, self._insert("end", 180), footage)["start"], 20.0)  # without taken: the same

    def test_the_end_insert_continues_the_last_shot(self):
        plan = _plan([("sc_001", 0.0, 3.0), ("sc_002", 3.0, 6.0)], 6.0)
        picture = cta.pick_picture(plan, self._insert("end", 180), self._footage())
        self.assertEqual((picture["tier"], picture["source_id"], picture["start"]), ("continue", "src_02", 13.0))

    def test_an_insert_never_stretches_an_aerial_run_while_another_picture_keeps_it(self):
        # Film 13 (#1295): three aerials over the last 10 s; the end CTA went on with the last one (a 13.8 s run).
        plan = _plan([("sc_001", 0.0, 3.0), ("sc_002", 3.0, 6.0), ("sc_003", 6.0, 10.0)], 10.0)
        # src_01 from 30 s is a medium shot; the rest is aerial.
        windows = {"src_01": [[20.0, 28.0, 1.0, 0.0, 0.0, 1.0], [30.0, 60.0, 1.04, 0.0, 0.0, 1.0]]}
        size = lambda source, start, end: "medium" if source == "src_01" and start >= 30.0 else "aerial"  # noqa: E731
        footage = self._footage(size=size, windows=lambda source: windows.get(source, []))
        picture = cta.pick_picture(plan, self._insert("end", 300), footage)
        self.assertEqual((picture["tier"], picture["source_id"], picture["start"]), ("film", "src_01", 30.0))
        # Untagged footage keeps the old order: the last shot goes on.
        picture = cta.pick_picture(plan, self._insert("end", 300), self._footage(windows=lambda source: windows.get(source, [])))
        self.assertEqual((picture["tier"], picture["source_id"]), ("continue", "src_03"))
        # Only aerials left: the run is broken rather than the picture lost.
        footage = self._footage(size=lambda source, start, end: "aerial", windows=lambda source: windows.get(source, []))
        self.assertEqual(cta.pick_picture(plan, self._insert("end", 300), footage)["tier"], "continue")
        # A mid insert counts both sides: going on with the shot before makes a 13.8 s run (5 + 3.8 + 5 s), kept only
        # while the film shows nothing else to cut to.
        plan = _plan([("sc_001", 0.0, 5.0), ("sc_002", 5.0, 10.0)], 10.0)
        plan["scenes"][0]["slices"][0]["source_id"] = "src_03"
        plan["sources"].append({"id": "src_03"})
        footage = self._footage(size=lambda source, start, end: "medium" if source == "src_01" else "aerial",
                                windows=lambda source: {"src_01": windows["src_01"][1:]}.get(source, []))
        self.assertEqual(cta.pick_picture(plan, self._insert("mid", 150), footage)["tier"], "continue")
        # With a medium shot elsewhere in the film (src_02), that one splits the runs.
        plan["scenes"][1]["slices"][0]["source_id"] = "src_01"
        plan["scenes"][1]["slices"][0].update(start=40.0, end=45.0)
        footage = self._footage(size=lambda source, start, end: "medium" if source == "src_02" else "aerial",
                                windows=lambda source: {"src_02": [[30.0, 60.0, 1.0, 0.0, 0.0, 1.0]]}.get(source, []))
        plan["scenes"].append({"scene_id": "sc_003", "start": 10.0, "end": 12.0,
                               "slices": [{"source_id": "src_02", "start": 0.0, "end": 2.0, "at": 10.0}]})
        picture = cta.pick_picture(plan, self._insert("mid", 150), footage)
        self.assertEqual((picture["tier"], picture["source_id"]), ("film", "src_02"))

    def test_breaks_run_counts_shots_seconds_and_water(self):
        empty = (0.0, 0, 0.0, 0)
        self.assertFalse(cta.breaks_run("medium", 20.0, (11.0, 3, 0.0, 0), (11.0, 3, 0.0, 0)))
        self.assertTrue(cta.breaks_run("aerial", 3.8, (9.0, 2, 0.0, 0), empty))  # 12.8 s
        self.assertFalse(cta.breaks_run("aerial", 3.0, (9.0, 2, 0.0, 0), empty))  # 12.0 s, 3 shots
        self.assertTrue(cta.breaks_run("aerial", 1.0, (6.0, 2, 0.0, 0), (2.0, 1, 0.0, 0)))  # 4 shots
        self.assertFalse(cta.breaks_run("aerial", 1.0, (6.0, 2, 0.0, 0), (2.0, 1, 0.0, 0), leads=True))
        self.assertTrue(cta.breaks_run("aerial_water", 2.0, (4.0, 2, 4.0, 2), empty))  # a third water shot
        self.assertFalse(cta.breaks_run("aerial_water", 2.0, (4.0, 2, 4.0, 2), empty, continues=True))


class GraphicTests(unittest.TestCase):
    def test_the_card_is_lower_left_inside_the_safe_area_and_localized(self):
        mid = cta.graphic_ass("mid", "en", 3.8)
        self.assertIn("SUBSCRIBE", mid)
        self.assertIn("SUBSCRIBED", mid)
        german = cta.graphic_ass("end", "de", 4.6)
        for words in ("ABONNIEREN", "ABONNIERT", "Schreib's in die Kommentare"):
            self.assertIn(words, german)
        self.assertIn("What should we film next?", cta.graphic_ass("end", "en", 4.6, label="What should we film next?"))
        for kind, language in (("mid", "en"), ("end", "en"), ("end", "de")):
            x, y, w, h = cta.card_box(kind, language)
            self.assertGreaterEqual(x, 0.045 * 1920)
            self.assertLessEqual(x + w, 960)  # never over the centre
            self.assertGreaterEqual(y, 540)
            self.assertLessEqual(y + h, 0.95 * 1080)
            # Everything drawn, from its first frame, is inside the safe area and the frame's lower left.
            text = cta.graphic_ass(kind, language, 4.6)
            points = re.findall(r"\\move\((-?[\d.]+),(-?[\d.]+),(-?[\d.]+),(-?[\d.]+)", text)
            self.assertGreaterEqual(len(points), 6)
            for row in points:
                for px, py in (row[:2], row[2:]):
                    self.assertTrue(x - 1 <= float(px) <= 960 and y - 1 <= float(py) <= 0.95 * 1080, (kind, row))
        # Captions burned in: the card rises above them; a letterbox bar lifts it too.
        self.assertLess(cta.card_box("mid", "en", captions=True)[1], cta.card_box("mid", "en")[1])
        self.assertLess(cta.card_box("mid", "en", bar=132)[1], cta.card_box("mid", "en")[1])
        # graphics false and no burned captions: the insert has no subtitle file at all.
        self.assertIsNone(cta.insert_ass("mid", "en", 3.8, graphic=False, caption_rows=[]))
        self.assertIsNotNone(cta.insert_ass("mid", "en", 3.8, graphic=True, caption_rows=[]))


class VoiceTests(unittest.TestCase):
    def test_a_line_is_spoken_once_at_the_narration_loudness_and_cached_by_its_text(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            _silence(run / "narration.wav", 1.0)
            timeline = _timeline([("sc_001", "HOOK", 0.2, 2.6), ("sc_002", "PROBLEM", 3.1, 5.6)], 6.0)
            options = cta.save_options(run, enabled=True, mid={"text": "Like and subscribe."}, end={"text": "Comment below."})
            asked: list[str] = []
            made = cta.speak(run, timeline, options, "en", speaker=lambda: FakeVoice(asked), ffmpeg=Path("ffmpeg"), measure=_measure)
            self.assertEqual(asked, ["Like and subscribe.", "Comment below."])
            self.assertEqual([(line["kind"], line["cached"], line["gain_db"]) for line in made], [("mid", False, 4.0), ("end", False, 4.0)])
            self.assertTrue(cta.voice_state(run, timeline, options, "en")["ready"])
            # Again: nothing is spoken; a changed line is the only one spoken.
            again = cta.speak(run, timeline, options, "en", speaker=lambda: FakeVoice(asked), ffmpeg=Path("ffmpeg"), measure=_measure)
            self.assertEqual([line["cached"] for line in again], [True, True])
            self.assertEqual(len(asked), 2)
            options = cta.save_options(run, end={"text": "Tell us in the comments."})
            self.assertEqual(cta.missing(run, timeline, options, "en"), [("end", "Tell us in the comments.")])
            cta.speak(run, timeline, options, "en", speaker=lambda: FakeVoice(asked), ffmpeg=Path("ffmpeg"), measure=_measure)
            self.assertEqual(asked[2:], ["Tell us in the comments."])
            # Another voice (or speed) is another line: the narration read again with Warren needs its own CTA voice.
            other = {**timeline, "producer": "vibi:warren"}
            self.assertEqual(len(cta.missing(run, other, options, "en")), 2)
            voice = cta.voice_file(run, timeline, "Like and subscribe.", "en")
            self.assertEqual(_samples(voice)[0], 0)  # trimmed to the tone, with its short pad kept
            self.assertLess(len(_samples(voice)), RATE * 1.2)

    def test_a_peaky_line_is_limited_up_to_the_loudness_not_left_quieter(self):
        self.assertEqual(cta.match_gain({"integrated_lufs": -20.0, "true_peak_dbtp": -12.0}, -16.0), (4.0, 0.0))
        # +7.5 dB would put the peak 2.5 dB over the ceiling: the limiter takes those 2.5 dB.
        self.assertEqual(cta.match_gain({"integrated_lufs": -23.9, "true_peak_dbtp": -6.5}, -16.4), (7.5, 2.5))
        # It takes at most LIMIT_MOST; the rest of the gain is given up.
        self.assertEqual(cta.match_gain({"integrated_lufs": -30.0, "true_peak_dbtp": -1.0}, -16.0), (5.5, cta.LIMIT_MOST))
        self.assertEqual(cta.match_gain(None, -16.0), (0.0, 0.0))
        argv = cta.limit_argv(Path("ffmpeg"), Path("line.wav"), 7.5)
        chain = argv[argv.index("-af") + 1]
        self.assertTrue(chain.startswith("volume=7.50dB,alimiter=limit=0.7943:"), chain)
        self.assertIn("level=disabled", chain)
        self.assertIn("latency=1", chain)

    def test_a_cloud_line_needs_the_app_unless_the_shared_cache_has_it(self):
        from engine.dubflow.tts import vibi
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            models = Path(temp) / "models"
            settings = {"provider": "elevenlabs", "voice_id": "warren", "model_id": "eleven_multilingual_v2"}
            work = run / ".dubflow-work" / "narration"
            work.mkdir(parents=True)
            (work / "vibi_voice.json").write_text(json.dumps(settings), encoding="utf-8")
            voice = vibi.VoiceSettings.from_mapping(settings)
            timeline = {**_timeline([("sc_001", "HOOK", 0.2, 2.6)], 3.0), "producer": "vibi:" + voice.identity()}
            options = cta.save_options(run, enabled=True, end={"text": "Comment below."})
            self.assertTrue(cta.needs_app(run, timeline, options, "en", models))
            cached = vibi.AudioCache(models / "vibi-cache").path(voice, "Comment below.")
            cached.parent.mkdir(parents=True)
            cached.write_bytes(b"mp3")
            self.assertFalse(cta.needs_app(run, timeline, options, "en", models))
            # On-device narrations never go through the app; nothing to read, nothing to ask.
            self.assertFalse(cta.needs_app(run, _timeline([("sc_001", "HOOK", 0.2, 2.6)], 3.0), options, "en", models))
            self.assertFalse(cta.needs_app(run, timeline, cta.save_options(run, enabled=False), "en", models))

    def test_a_cloud_reading_without_keys_fails_with_a_plain_message_and_never_a_key(self):
        from engine.dubflow.tts import vibi
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            settings = {"provider": "elevenlabs", "voice_id": "warren", "model_id": "eleven_multilingual_v2"}
            work = run / ".dubflow-work" / "narration"
            work.mkdir(parents=True)
            (work / "vibi_voice.json").write_text(json.dumps(settings), encoding="utf-8")
            voice = vibi.VoiceSettings.from_mapping(settings)
            write_json(run / "master_audio_timeline.json",
                       {**_timeline([("sc_001", "HOOK", 0.2, 2.6)], 3.0), "producer": "vibi:" + voice.identity()})
            cta.save_options(run, enabled=True, end={"text": "Comment below."})
            status = cta.make_voice(run, ffmpeg=Path("ffmpeg"), model_root=Path(temp) / "models")
            self.assertEqual(status["state"], "FAILED")
            self.assertIn("khóa", status["message"])
            # Settings that are not the narration's voice are refused.
            (work / "vibi_voice.json").write_text(json.dumps({**settings, "voice_id": "someone"}), encoding="utf-8")
            status = cta.make_voice(run, ffmpeg=Path("ffmpeg"), model_root=Path(temp) / "models")
            self.assertIn("không còn là giọng", status["message"])


def _project(base: Path) -> tuple[Path, object]:
    """A two-scene project: the hook (0-3 s) and the problem (3-6 s), one slice each, the narration's voice cached."""
    run = make_run(base)
    spec = load_spec(spec_path(run))
    draft = {"chapters": [{"chapter_type": "HOOK", "scenes": [{"narration_text": "The dam rises.", "matched_source_refs": []}]},
                          {"chapter_type": "PROBLEM", "scenes": [{"narration_text": "The river fights back.", "matched_source_refs": []}]}]}
    from engine.dubflow.docu import context
    context.build_all(run, spec, lambda path: 20_000)
    checked = script.check(draft, spec, script.load_contexts(run, spec))
    write_json(run / "documentary_script.json", checked)
    timeline = {**_timeline([("sc_001", "HOOK", 0.2, 2.6), ("sc_002", "PROBLEM", 3.1, 5.6)], 6.0), "script_sha256": checked["script_sha256"]}
    write_json(run / "master_audio_timeline.json", timeline)
    plan = {**_plan([("sc_001", 0.0, 3.0), ("sc_002", 3.0, 6.0)], 6.0), "script_sha256": checked["script_sha256"],
            "timeline_sha256": roughcut._sha256(run / "master_audio_timeline.json")}
    plan["sources"] = [{"id": "src_01", "framing": {"zoom": 1.0, "shift": 0.0, "letterbox": 0.0, "clear": True}},
                       {"id": "src_02", "framing": {"zoom": 1.0, "shift": 0.0, "letterbox": 0.0, "clear": True}}]
    write_json(run / "visual_plan.json", plan)
    _silence(run / "narration.wav", 6.0)
    (run / "captions_en.srt").write_text("1\n00:00:00,200 --> 00:00:02,600\nThe dam rises.\n\n"
                                         "2\n00:00:03,100 --> 00:00:05,600\nThe river fights back.\n", encoding="utf-8")
    options = cta.save_options(run, enabled=True, mid={"after_scene": "sc_001", "text": "Like and subscribe."},
                               end={"text": "Tell us in the comments."})
    cta.speak(run, timeline, options, "en", speaker=lambda: FakeVoice([]), ffmpeg=Path("ffmpeg"), measure=_measure)
    return run, spec


class RenderTests(unittest.TestCase):
    def test_inserts_go_between_the_untouched_slices_and_the_film_follows_them(self):
        from engine.dubflow.docu import overlays
        with TemporaryDirectory() as temp:
            run, spec = _project(Path(temp))
            overlays.save_options(run, music="none", sfx=False)
            calls = []

            def runner(argv, cwd, cancelled):
                calls.append(argv)
                Path(cwd, Path(argv[-1]).name).write_bytes(b"mp4")
            result = roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: (1920, 1080), ffmpeg_runner=runner)
            self.assertEqual(result["state"], "COMPLETED", result)
            work = run / ".dubflow-work" / "render"
            self.assertEqual((work / "concat.txt").read_text(encoding="utf-8"),
                             "file 'slice-0001.mp4'\nfile 'cta-mid.mp4'\nfile 'slice-0002.mp4'\nfile 'cta-end.mp4'\n")
            # A one-second line: each insert is as short as its button's press allows (#1227).
            self.assertAlmostEqual(result["duration"], 6.0 + cta.MIN_SECONDS["mid"] + cta.MIN_SECONDS["end"])
            self.assertEqual([(item["kind"], item["film_start"], item["picture"]["tier"]) for item in result["cta"]],
                             [("mid", 3.0, "continue"), ("end", 8.8, "continue")])
            # The voice track: the narration with each insert's span put in, exactly as long as the film.
            self.assertEqual(len(_samples(work / "narration-cta.wav")), round(12.2 * RATE))
            mux = calls[-1]
            self.assertIn(str(work / "narration-cta.wav"), [str(arg) for arg in mux])
            # The insert's encode continues the hook's shot from the frame after it, with the card drawn.
            encode = next(argv for argv in calls if argv[-1].endswith("cta-mid.mp4.partial.mp4"))
            self.assertEqual(float(encode[encode.index("-ss") + 1]), round(roughcut.seek_time(10.0, 0.0) + 3.0, 6))
            self.assertEqual(encode[encode.index("-frames:v") + 1], "84")
            self.assertIn("SUBSCRIBED", (work / "cta-mid.ass").read_text(encoding="utf-8"))
            # The description's chapters fall where the film has them.
            self.assertIn("0:05 The Problem", (run / "description.txt").read_text(encoding="utf-8"))  # 3.1 s + 2.8 s
            record = cta.record_of(run)
            self.assertEqual([item["frame"] for item in record["inserts"]], [90, 180])
            self.assertEqual(cta.card_words(run), ["SUBSCRIBE", "SUBSCRIBED", "SUBSCRIBE", "SUBSCRIBED", "Tell us in the comments"])
            # Again: the slices, the inserts and the spliced voice are all reused.
            calls.clear()
            roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: (1920, 1080), ffmpeg_runner=runner)
            self.assertEqual([argv[-1] for argv in calls if "-frames:v" in argv], [])
            # graphics false: the same inserts, the same voice, no card (and no subtitle file) under them.
            overlays.save_options(run, graphics=False)
            calls.clear()
            clean = roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: (1920, 1080), ffmpeg_runner=runner)
            self.assertEqual(clean["duration"], 12.2)
            encode = next(argv for argv in calls if argv[-1].endswith("cta-mid.mp4.partial.mp4"))
            self.assertNotIn("cta-mid.ass", " ".join(str(arg) for arg in encode))
            self.assertEqual(cta.card_words(run), [])
            self.assertEqual(cta.layout_key(cta.placed(run)), cta.layout_key(record["inserts"]))
            # Off: the film is as before, without inserts.
            cta.save_options(run, enabled=False)
            calls.clear()
            plain = roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: (1920, 1080), ffmpeg_runner=runner)
            self.assertEqual((plain["duration"], plain["cta"]), (6.0, []))
            self.assertEqual((work / "concat.txt").read_text(encoding="utf-8"), "file 'slice-0001.mp4'\nfile 'slice-0002.mp4'\n")
            self.assertEqual(calls[-1][calls[-1].index("-i", calls[-1].index("-i") + 1) + 1], str(run / "narration.wav"))

    def test_a_render_without_the_voice_says_how_to_get_it(self):
        with TemporaryDirectory() as temp:
            run, spec = _project(Path(temp))
            cta.save_options(run, end={"text": "A new line nobody has read yet."})
            result = roughcut.run(run, spec, ffmpeg=Path("ffmpeg"), probe=lambda video: (1920, 1080),
                                  ffmpeg_runner=lambda argv, cwd, cancelled: Path(cwd, Path(argv[-1]).name).write_bytes(b"x"))
            self.assertEqual(result["state"], "FAILED")
            self.assertIn("set_cta", result["message"])


class McpTests(unittest.TestCase):
    def test_set_cta_saves_the_options_and_hands_a_cloud_line_to_the_app(self):
        from engine.dubflow.docu import mcp_tools
        from engine.dubflow.mcp.server import Server
        from engine.dubflow.tts import vibi
        with TemporaryDirectory() as temp:
            base = Path(temp)
            models = base / "data" / "models"
            models.mkdir(parents=True)
            run = make_run(base / "home")
            settings = {"provider": "elevenlabs", "voice_id": "warren", "model_id": "eleven_multilingual_v2"}
            (run / ".dubflow-work" / "narration").mkdir(parents=True)
            (run / ".dubflow-work" / "narration" / "vibi_voice.json").write_text(json.dumps(settings), encoding="utf-8")
            voice = vibi.VoiceSettings.from_mapping(settings)
            write_json(run / "master_audio_timeline.json", {**_timeline([("sc_001", "HOOK", 0.2, 2.6), ("sc_002", "PROBLEM", 3.1, 5.6)], 6.0),
                                                            "producer": "vibi:" + voice.identity()})
            write_json(run / "visual_plan.json", _plan([("sc_001", 0.0, 3.0), ("sc_002", 3.0, 6.0)], 6.0))
            server = Server(mcp_tools.Install(base, Path("ffmpeg"), Path("ffprobe"), models), roots=lambda: [run.parent.parent], activity=False)

            def call(**args):
                reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "set_cta", "arguments": args}})
                result = reply["result"]
                text = result["content"][0]["text"]
                return result["isError"], text if result["isError"] else json.loads(text)
            failed, shown = call(project=str(run))
            self.assertFalse(failed, shown)
            self.assertEqual(shown["cta"]["options"], {"enabled": False, "mid": None, "end": None})
            failed, text = call(project=str(run), enabled=True, mid={"after_scene": "sc_009", "text": "Like."})
            self.assertTrue(failed)
            self.assertIn("sc_009", text)
            failed, queued = call(project=str(run), enabled=True, mid={"after_scene": "sc_001", "text": "Like and subscribe."},
                                  end={"text": "Tell us in the comments."})
            self.assertFalse(failed, queued)
            self.assertEqual(queued["request_state"], "WAITING_FOR_APP")
            inbox = json.loads((base / "data" / "control" / "inbox" / f"{queued['request']}.json").read_text(encoding="utf-8"))
            self.assertEqual((inbox["kind"], inbox["request"], inbox["voice_service"]), ("docu_cta", {"dir": str(run.resolve())}, "profile"))
            self.assertNotIn("key", json.dumps(inbox).replace("voice_key", ""))
            self.assertEqual([item["kind"] for item in queued["cta"]["placement"]], ["mid", "end"])
            self.assertTrue(all(item["estimated"] for item in queued["cta"]["placement"]))
            self.assertFalse(queued["cta"]["voice"]["ready"])
            failed, followed = call(project=str(run), request=queued["request"])
            self.assertFalse(failed, followed)
            self.assertEqual(followed["request_state"], "WAITING_FOR_APP")
            # Turned off: kept, nothing read, nothing rendered.
            failed, off = call(project=str(run), enabled=False)
            self.assertFalse(failed, off)
            self.assertNotIn("request", off)
            self.assertEqual(off["cta"]["options"]["mid"]["text"], "Like and subscribe.")


if __name__ == "__main__":
    unittest.main()
