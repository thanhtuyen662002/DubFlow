"""A German film's words on the picture and in its package (#1184, ADR-0069): the map HUD, the data slides, the hero
cards, the burned captions, the edit draft's Phụ đề track and the YouTube upload folder. English films are unchanged."""
from __future__ import annotations

import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import clean_tools, edit_layers, graphics, infographic, mapgen, overlays, roughcut, visual
from engine.dubflow.docu.project import load_spec, project_language, set_language, spec_path
from engine.dubflow.mcp.server import TOOLS

from test_docu import make_run
from test_film_check import BY, BY_SA, PD, add_stills
from test_mcp_cuts import _planned


def texts(rows: list[str]) -> list[str]:
    """The words of ASS dialogue rows (after their override tags)."""
    return [re.sub(r"\{[^}]*\}", "", row.split(",", 9)[-1]).strip() for row in rows]


class MapTests(unittest.TestCase):
    def test_readout_and_altitude(self):
        self.assertEqual(mapgen.readout(30.3907, 114.8946, "de"), "30,3907° N, 114,8946° O")
        self.assertEqual(mapgen.readout(-33.8, -70.5, "de"), "33,8000° S, 70,5000° W")
        self.assertEqual(mapgen.readout(30.3907, 114.8946), "30.3907° N, 114.8946° E")
        self.assertEqual(mapgen.altitude(12_345.0, "de"), "HÖHE  12,3 KM")
        self.assertEqual(mapgen.altitude(850.0, "de"), "HÖHE   850 M")
        self.assertEqual(mapgen.altitude(12_345.0), "ALT  12.3 KM")

    def test_a_long_place_name_is_set_smaller_never_cut(self):
        # The Fehmarnbelt film (2026-12-12): 64 characters were cut to "…Lolland, Denm".
        name = "Fehmarnbelt tunnel element factory, Rødbyhavn, Lolland, Denmark"
        place = mapgen.target({"target_Coordinates_3D": {"lat": 54.643, "lng": 11.383, "location_name": name}})
        self.assertEqual(place["label"], name)
        hud = mapgen.hud_ass(54.643, 11.383, name, 4.0, 0, satellite=True)
        line = next(row for row in hud.splitlines() if "LOLLAND" in row)
        self.assertIn("DENMARK", line)
        size = int(line.split("\\fs", 1)[1].split("\\", 1)[0])
        self.assertTrue("\\N" in line or size < mapgen.LABEL_SIZE, line)  # two lines, or smaller: inside the frame
        self.assertGreaterEqual(size, int(mapgen.LABEL_SIZE * mapgen.LABEL_SMALLEST))
        short = mapgen.hud_ass(30.39, 114.89, "Baihetan", 4.0, 0, satellite=True)
        self.assertIn("\\fs62\\b1", short, "a name that fits keeps its size")

    def test_the_hud_speaks_the_films_language(self):
        german = mapgen.hud_ass(30.39, 114.89, "Baihetan", 4.0, 0, satellite=True, language="de")
        for words in ("SATELLITENBILD  //  ESRI WORLD IMAGERY", "ZIEL ERFASST", "HÖHE", "114,8900° O", mapgen.CREDIT):
            self.assertIn(words, german)
        for words in ("SATELLITE RECON", "TARGET LOCK", "ALT "):
            self.assertNotIn(words, german)
        chart = mapgen.hud_ass(30.39, 114.89, "", 4.0, 0, satellite=False, language="de")
        self.assertIn("VEKTORKARTE  //  OFFLINE", chart)
        self.assertIn("Koordinaten laut Quellen", chart)
        english = mapgen.hud_ass(30.39, 114.89, "Baihetan", 4.0, 0, satellite=False)
        for words in ("VECTOR CHART  //  OFFLINE", "TARGET LOCK", "Coordinates from the sources", "114.8900° E"):
            self.assertIn(words, english)

    def test_the_map_scene_from_german_words(self):
        scenes = [{"chapter_type": "PROBLEM", "narration_text": "Die Anlage liegt in der Provinz Yunnan.", "slot": 9.0}]
        self.assertEqual(mapgen.scene_for(scenes, "de"), 0)
        self.assertIsNone(mapgen.scene_for(scenes))


class SlideTests(unittest.TestCase):
    def test_german_cards_are_read_in_german_format(self):
        compare = infographic.classify({"type": "METRIC_CALLOUT", "title": "Verlust pro Schwein", "value": "rund 70 €",
                                        "subtext": "Kosten 238 €, Preis 168 €"}, language="de")
        self.assertEqual(compare["kind"], "compare")
        self.assertEqual(compare["language"], "de")
        self.assertEqual([(item["label"], item["amount"], item["text"]) for item in compare["items"]],
                         [("Kosten", 238.0, "238 €"), ("Preis", 168.0, "168 €")])
        self.assertEqual(infographic.classify({"value": "58 %", "subtext": "des Marktes"}, language="de")["percent"], 58.0)
        self.assertEqual(infographic.classify({"value": "12,5 Prozent", "subtext": "x"}, language="de")["percent"], 12.5)
        scale = infographic.classify({"value": "80 Hektar", "subtext": "etwa 112 Fußballfelder"}, language="de")
        self.assertEqual((scale["kind"], scale["count"], scale["icon"]), ("scale", 112.0, "field"))
        trucks = infographic.classify({"value": "1.323 Tonnen", "subtext": "rund 60 Lkw-Ladungen"}, language="de")
        self.assertEqual((trucks["kind"], trucks["count"], trucks["icon"]), ("scale", 60.0, "truck"))
        self.assertEqual(infographic.classify({"value": "2,8 Mrd. €", "subtext": "für zwei Türme"}, language="de")["kind"], "figure")
        self.assertEqual(infographic.classify({"value": "560 Millionen Euro", "subtext": "x"}, language="de")["kind"], "figure")
        for plain in ({"value": "etwa 1.500", "subtext": "10 bis 12 Mitarbeiter pro Etage"}, {"value": "11 Tonnen"},
                      {"value": "300.000 €", "subtext": "x"}):
            self.assertIsNone(infographic.classify(plain, language="de"))
        # English cards are read as before and carry no language.
        self.assertNotIn("language", infographic.classify({"value": "58%", "subtext": "of the market"}))

    def test_german_slides(self):
        cases = (
            ({"title": "Verlust pro Schwein", "value": "rund 70 €", "subtext": "Kosten 238 €, Preis 168 €"},
             "DATEN  //  VERGLEICH", "Verlust pro Schwein"),
            ({"title": "Marktanteil", "value": "58 %", "subtext": "des Marktes"}, "DATEN  //  ANTEIL", "58 %"),
            ({"title": "Fläche", "value": "80 Hektar", "subtext": "etwa 112 Fußballfelder"}, "DATEN  //  GRÖSSENORDNUNG",
             "≈ 112 Fußballfelder"),
            ({"title": "Kosten", "value": "2,8 Mrd. €", "subtext": "für zwei Türme"}, "DATEN  //  KENNZAHL", "2,8 Mrd. €"),
        )
        for graphic, header, shown in cases:
            with self.subTest(header):
                text = infographic.slide_ass(infographic.classify(graphic, language="de"), 4.0, 0)
                self.assertIn(header, text)
                self.assertIn(shown, text)
                self.assertNotIn("DATA  //", text)
        english = infographic.slide_ass(infographic.classify({"value": "58%", "title": "Share", "subtext": "of it"}), 4.0, 0)
        self.assertIn("DATA  //  SHARE", english)

    def test_numbers_count_up_in_german_format(self):
        shown = texts(graphics.count_up(0.0, 4.0, "12.000 Tonnen", 0, 0, "Big", german=True))
        self.assertEqual(shown[-1], "12.000 Tonnen")
        self.assertTrue(all(re.fullmatch(r"\d{1,3}(?:\.\d{3})* Tonnen", item) for item in shown), shown)
        self.assertTrue(any(item.startswith("6.") for item in shown), shown)
        money = texts(graphics.count_up(0.0, 4.0, "2,8 Mrd. €", 0, 0, "Big", german=True))
        self.assertTrue(all(re.fullmatch(r"\d,\d Mrd\. €", item) for item in money), money)
        english = texts(graphics.count_up(0.0, 4.0, "1,323 tons", 0, 0, "Big"))
        self.assertTrue(all(re.fullmatch(r"\d{1,3}(?:,\d{3})* tons", item) for item in english), english)

    def test_the_plan_marks_a_german_films_map_and_slides(self):
        script_value = {"target_Coordinates_3D": {"lat": 30.39, "lng": 114.89, "location_name": "Ezhou"},
                        "chapters": [{"chapter_type": "HOOK", "scenes": [
                            {"scene_id": "sc_001", "narration_text": "Ein Turm.", "matched_source_refs": []},
                            {"scene_id": "sc_002", "narration_text": "Groß.", "matched_source_refs": []}]},
                                     {"chapter_type": "PROBLEM", "scenes": [
                            {"scene_id": "sc_003", "narration_text": "Kleine Höfe.", "matched_source_refs": []},
                            {"scene_id": "sc_004", "narration_text": "Riesen.", "matched_source_refs": [{"source_id": "src_01", "start": 0, "end": 9}],
                             "on_screen_graphic": {"type": "METRIC_CALLOUT", "title": "Top 20", "value": "58 %", "subtext": "des Marktes"}}]}]}
        timeline = {"scenes": [{"scene_id": f"sc_{n:03d}", "chapter_type": kind, "start": start, "slot_end": start + 12.0}
                               for n, (kind, start) in enumerate((("HOOK", 0.0), ("HOOK", 12.0), ("PROBLEM", 24.0), ("PROBLEM", 36.0)), 1)]}
        _, drawn = visual.add_graphics(visual._scenes(script_value, timeline), script_value, timeline, mapgen.target(script_value),
                                       language="de")
        self.assertEqual(drawn["map_01"]["language"], "de")
        share = next(item for item in drawn.values() if item["kind"] == "share")
        self.assertEqual((share["language"], share["percent"]), ("de", 58.0))
        _, english = visual.add_graphics(visual._scenes(script_value, timeline), script_value, timeline, mapgen.target(script_value))
        self.assertNotIn("language", english["map_01"])


class CardAndCaptionTests(unittest.TestCase):
    def test_a_dach_landmark_makes_a_hero_card(self):
        card = {"type": "METRIC_CALLOUT", "title": "Höhe", "value": "565 Meter", "subtext": "etwa 3,6-mal die Höhe des Kölner Doms"}
        self.assertTrue(overlays.is_hero(card, "PROBLEM", False))
        self.assertTrue(overlays.is_hero({**card, "subtext": "rund 3.200 Fußballfelder"}, "PROBLEM", False))
        self.assertFalse(overlays.is_hero({**card, "subtext": "die höchste Brücke"}, "PROBLEM", False))

    def test_burned_captions_are_the_films(self):
        with TemporaryDirectory() as temp:
            run = Path(temp)
            (run / "captions_de.srt").write_text("1\n00:00:01,000 --> 00:00:03,000\nDie Mauer ist 289 Meter hoch.\n", encoding="utf-8")
            options = {**overlays.DEFAULTS, "graphics": False, "captions": True}
            events = overlays.all_events(run, {}, {}, options, 0, frozenset(), "de")
            self.assertEqual([(event.style, event.text) for event in events], [("Caption", "Die Mauer ist 289 Meter hoch.")])
            self.assertEqual(overlays.all_events(run, {}, {}, options, 0), [], "an English film reads captions_en.srt")

    def test_credits_and_description_in_german(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            set_language(run, "de")
            spec = load_spec(spec_path(run))
            timeline = {"chapters": [{"chapter_type": "HOOK", "start": 0.3}, {"chapter_type": "PROBLEM", "start": 61.0}]}
            text = roughcut.description({"project_title": "Der Damm"}, timeline, spec)
            self.assertEqual(text.splitlines()[:4], ["Der Damm", "", "0:00 Der Auftakt", "1:01 Das Problem"])
            self.assertIn("Bildmaterial:", text)
            self.assertNotIn("Footage", text)
            self.assertNotIn("Kokoro", text)
            self.assertIn(",Bildmaterial\n", roughcut.end_card(spec))


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.run = make_run(Path(self.temp.name))
        _planned(self.run)
        (self.run / "documentary.mp4").write_bytes(b"film")

    def tearDown(self):
        self.temp.cleanup()

    def test_a_german_upload_package(self):
        set_language(self.run, "de")
        (self.run / "captions_de.srt").write_text("1\n00:00:01,000 --> 00:00:03,000\nDie Mauer.\n", encoding="utf-8")
        (self.run / "captions_en.srt").write_text("1\n00:00:01,000 --> 00:00:03,000\nThe wall.\n", encoding="utf-8")
        out = self.run.parent / "youtube_upload"
        out.mkdir()
        (out / "04_captions_en.srt").write_text("left from an English package", encoding="utf-8")
        result = clean_tools.upload_package(self.run, {"titles": ["Der Damm, der die Physik besiegt"],
                                                       "key_numbers": ["289 Meter hoch"]})
        folder = Path(result["folder"])
        description = (folder / "02_description.txt").read_text(encoding="utf-8")
        for heading in ("KAPITEL\n", "DIE WICHTIGSTEN ZAHLEN\n• 289 Meter hoch", "BILDMATERIAL\n", clean_tools.HEADINGS["de"]["closing"]):
            self.assertIn(heading, description)
        for english in ("CHAPTERS", "KEY NUMBERS", "FOOTAGE", clean_tools.CLOSING):
            self.assertNotIn(english, description)
        self.assertEqual((folder / "04_captions_de.srt").read_text(encoding="utf-8").splitlines()[2], "Die Mauer.")
        self.assertFalse((folder / "04_captions_en.srt").exists(), "one captions track: the film's")

    def test_a_german_package_with_credits_in_a_pinned_comment(self):
        # #1244: the compact description and the pinned comment of a German film are German too.
        set_language(self.run, "de")
        stills = add_stills(self.run, 24, (BY, PD, BY_SA))
        result = clean_tools.upload_package(self.run, {"titles": ["Der Damm, der die Physik besiegt"]})
        folder = Path(result["folder"])
        description = (folder / "02_description.txt").read_text(encoding="utf-8")
        comment = (folder / clean_tools.PINNED_COMMENT).read_text(encoding="utf-8")
        self.assertEqual(result["credits"], "compact")
        self.assertLessEqual(result["description_chars"], 5000)
        heading = clean_tools.HEADINGS["de"]["footage_compact"]
        self.assertEqual(heading, "BILDMATERIAL (vollständige Angaben mit Titeln, Lizenzen und Links im angepinnten Kommentar)")
        self.assertIn(f"{heading}\n• Kênh A (Bilibili)\n• Nguồn B\n• Christophe Roux / IRFM (Commons, CC BY 4.0)\n"
                      "• Maximilien Brice, CERN (Commons, Gemeinfrei)\n• Christophe Roux / IRFM (Commons, CC BY-SA 4.0)\n", description)
        self.assertEqual(comment, "BILDMATERIAL\n• Kênh A (Bilibili): https://www.bilibili.com/video/BV1\n• Nguồn B\n"
                         + "\n".join(stills) + "\n")
        self.assertIn("Gemeinfrei (https://commons.wikimedia.org/wiki/Help:Public_domain)", comment)
        for english in ("FOOTAGE", "pinned comment", "Public domain", clean_tools.CLOSING):
            self.assertNotIn(english, description + comment)
        self.assertTrue(description.rstrip().endswith(clean_tools.HEADINGS["de"]["closing"]))

    def test_an_english_package_is_unchanged(self):
        (self.run / "captions_en.srt").write_text("1\n00:00:01,000 --> 00:00:03,000\nThe wall.\n", encoding="utf-8")
        result = clean_tools.upload_package(self.run, {"titles": ["How a Dam Defies Physics"]})
        folder = Path(result["folder"])
        description = (folder / "02_description.txt").read_text(encoding="utf-8")
        self.assertIn("CHAPTERS\n", description)
        self.assertTrue(description.rstrip().endswith(clean_tools.CLOSING))
        self.assertTrue((folder / "04_captions_en.srt").is_file())


class EditDraftTests(unittest.TestCase):
    def test_the_phu_de_track_is_the_films_language(self):
        arguments = dict(film=Path("film.mp4"), title="Der Damm", duration=10.0, clips=[], texts=[], lines=[(0, 1000, "Hallo")],
                         markers=[], previous=None, mark={})
        german = edit_layers.assemble(**arguments, language="de")["subtitles"]
        self.assertEqual([(track["id"], track["name"], track["lang"]) for track in german["tracks"]],
                         [("t-de", "Phụ đề tiếng Đức", "de")])
        self.assertEqual(german["active"], "t-de")
        english = edit_layers.assemble(**arguments)["subtitles"]
        self.assertEqual([(track["id"], track["name"], track["lang"]) for track in english["tracks"]],
                         [("t-en", "Phụ đề tiếng Anh", "en")])
        self.assertEqual(english["active"], "t-en")

    def test_project_language(self):
        with TemporaryDirectory() as temp:
            self.assertEqual(project_language(Path(temp)), "en")
            run = make_run(Path(temp))
            self.assertEqual(project_language(run), "en")
            set_language(run, "de")
            self.assertEqual(project_language(run), "de")

    def test_mcp_texts_name_the_captions_by_language(self):
        described = {tool["name"]: tool["description"] for tool in TOOLS}
        for name in ("set_render_options", "export_upload_package"):
            self.assertIn("captions_de.srt", described[name], name)
        self.assertNotIn("English captions", described["make_edit_draft"])


if __name__ == "__main__":
    unittest.main()
