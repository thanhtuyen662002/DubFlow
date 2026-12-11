"""A documentary's on-screen words are fitted to their room, never cut (#1269): number cards, the hero card, data-slide
labels, cells and notes wrap and are set smaller; words over the script's limits are shortened at a word and noted."""
from __future__ import annotations

import re
import unittest

from engine.dubflow.docu import charts, chartslides, infographic, overlays, script, textfit

from test_german_picture import texts

LONG_SUB = "Mobile Launcher 1 about 11.3 plus the Artemis I rocket about 3.5 million lb, unfueled, on the crawler (NASA)"


def words_of(text: str) -> list[str]:
    return text.replace("\\N", " ").replace("\n", " ").split()


def card_events(graphic: dict, chapter: str = "PROBLEM") -> list[overlays.Event]:
    plan = {"chapters": [{"chapter_type": chapter, "scenes": [{"scene_id": "sc_001", "on_screen_graphic": graphic}]}]}
    return overlays.graphic_events(plan, {"scenes": [{"scene_id": "sc_001", "start": 0.0, "end": 9.0}]}, 0)


class FitTests(unittest.TestCase):
    def test_a_short_text_stays_on_one_line_at_its_size(self):
        found = textfit.fit("Load on the crawler", 32, 820)
        self.assertEqual((found.lines, found.size, found.fits), (("Load on the crawler",), 32, True))

    def test_a_long_text_wraps_before_it_gets_smaller_and_keeps_every_word(self):
        found = textfit.fit(LONG_SUB, 32, 820)
        self.assertEqual(len(found.lines), 2)
        self.assertTrue(found.fits)
        self.assertEqual(" ".join(found.lines).split(), LONG_SUB.split())
        self.assertTrue(all(textfit.width(line, found.size) <= 820 for line in found.lines))

    def test_a_text_too_long_for_two_lines_is_set_smaller_then_takes_a_third(self):
        text = " ".join([LONG_SUB] * 3)
        found = textfit.fit(text, 32, 820, smallest=0.8)
        self.assertEqual(found.size, 25)
        self.assertEqual(len(found.lines), 3)
        self.assertFalse(found.fits)
        self.assertEqual(" ".join(found.lines).split(), text.split())

    def test_one_line_values_are_set_smaller(self):
        found = textfit.fit("about 14.8 million lb", 84, 820, lines=1, smallest=0.6, bold=True)
        self.assertEqual(len(found.lines), 1)
        self.assertLess(found.size, 84)
        self.assertLessEqual(textfit.width(found.lines[0], found.size, bold=True), 820)

    def test_words_are_shortened_at_a_word_with_an_ellipsis(self):
        self.assertEqual(textfit.cut_words("Dec 2017", 40), ("Dec 2017", False))
        self.assertEqual(textfit.cut_words("Core stage arrives at the Vehicle Assembly Building: Dec 2017", 40),
                         ("Core stage arrives at the Vehicle…", True))
        self.assertEqual(textfit.cut_words("x" * 50, 40), ("x" * 39 + "…", True))


class CardTests(unittest.TestCase):
    def test_a_long_card_subline_wraps_inside_the_frame(self):
        events = card_events({"type": "METRIC_CALLOUT", "title": "Load on the crawler", "value": "14.8 million lb",
                              "subtext": LONG_SUB})
        sub = next(event for event in events if event.style == "CardSub")
        self.assertIn("\n", sub.text)
        self.assertEqual(words_of(sub.text), LONG_SUB.split())
        size = sub.size or overlays.FITS["CardSub"][0]
        self.assertTrue(all(textfit.width(line, size) <= overlays.CARD_ROOM for line in sub.text.split("\n")))
        row = overlays.dialogue(sub, fade_in=True, fade_out=True)
        self.assertIn("\\N", row)
        self.assertEqual(words_of(texts([row])[0]), LONG_SUB.split())
        # The accent bar covers the taller block.
        accent = next(event for event in events if event.style == "Accent")
        self.assertGreater(int(re.findall(r"l \d+ 0 \d+ (\d+)", accent.text)[0]), 54 + 104 + 50)

    def test_a_long_hero_subline_wraps_short_of_the_right_edge_and_moves_up(self):
        graphic = {"type": "METRIC_CALLOUT", "title": "Height", "value": "322 ft", "subtext": LONG_SUB + " " + LONG_SUB}
        events = card_events(graphic, "HOOK")
        sub = next(event for event in events if event.style == "HeroSub")
        size = sub.size or overlays.FITS["HeroSub"][0]
        self.assertTrue(all(170 + textfit.width(line, size) <= 170 + overlays.HERO_ROOM < 1920
                            for line in sub.text.split("\n")))
        self.assertEqual(words_of(sub.text), graphic["subtext"].split())
        short = card_events(dict(graphic, subtext="taller than the Statue of Liberty"), "HOOK")
        top = min(event.pos[1] for event in events if event.style.startswith("Hero"))
        self.assertLess(top, min(event.pos[1] for event in short if event.style.startswith("Hero")))

    def test_a_short_card_is_drawn_as_before(self):
        events = card_events({"type": "METRIC_CALLOUT", "title": "Cost", "value": "$4.1 billion", "subtext": "per launch"})
        self.assertEqual([(event.style, event.text, event.size) for event in events if event.style != "Accent"],
                         [("CardTitle", "COST", None), ("CardValue", "$4.1 billion", None), ("CardSub", "per launch", None)])
        self.assertEqual([event.pos[1] for event in events if event.style != "Accent"], [70, 124, 228])


class SlideTests(unittest.TestCase):
    def test_a_long_bar_label_is_drawn_whole(self):
        data, notes = charts.chart({"style": "bar", "points": [
            {"label": "Core stage arrives at the VAB: Dec 2017", "value": 1}, {"label": "Launch: Nov 2022", "value": 5}]})
        self.assertEqual(notes, [])
        slide = infographic.classify({"type": "CHART", "title": "Timeline", "value": "", "subtext": "", "chart": data})
        shown = " ".join(words_of(" ".join(texts(chartslides.bar(slide, 7.0, 44, 1050)))))
        self.assertIn("Core stage arrives at the VAB: Dec 2017", shown)

    def test_slide_notes_are_not_cut_at_80(self):
        note = "537,000 of 733,000 gal, but 317,000 of 2.18 million lb of the propellant (NASA; shares calculated by us)"
        slide = infographic.classify({"type": "METRIC_CALLOUT", "title": "Hydrogen", "value": "73%", "subtext": note})
        self.assertEqual(slide["subtext"], note)
        self.assertIn(note, " ".join(words_of(" ".join(texts(infographic.slide_ass(slide, 4.0, 0).splitlines())))))

    def test_labels_over_the_limit_are_shortened_at_a_word_and_noted(self):
        data, notes = charts.chart({"style": "line", "points": [
            {"label": "The core stage leaves Michoud for Stennis by barge", "value": 1}, {"label": "2021", "value": 2}]})
        self.assertEqual(data["points"][0]["label"], "The core stage leaves Michoud for…")
        self.assertIn("1 nhãn của biểu đồ dài quá 40 ký tự", notes[0])

    def test_labels_too_long_for_their_room_are_noted(self):
        points = [{"label": f"Electromagnetohydrodynamics {index}", "value": index} for index in range(1, 13)]
        _, notes = charts.chart({"style": "line", "points": points})
        self.assertTrue(any(note.startswith("Nhãn biểu đồ quá dài cho chỗ của nó") for note in notes), notes)


class ScriptTests(unittest.TestCase):
    def test_graphic_words_over_the_limit_are_shortened_and_noted(self):
        notes: list[str] = []
        graphic = script._graphic({"type": "METRIC_CALLOUT", "title": "Load", "value": "14.8 million lb",
                                   "subtext": LONG_SUB + " and then some more words to pass the limit"}, notes)
        self.assertTrue(graphic["subtext"].endswith("…"))
        self.assertLessEqual(len(graphic["subtext"]), 120)
        self.assertIn(graphic["subtext"][:-1].split()[-1], LONG_SUB + " and then some more words")
        self.assertTrue(any(note.startswith("Dòng phụ của đồ họa dài quá 120 ký tự") for note in notes), notes)

    def test_a_card_value_too_long_for_its_line_is_noted(self):
        notes: list[str] = []
        script._graphic({"type": "METRIC_CALLOUT", "title": "Mass", "value": "about 2.18 million pounds of propellant in all"},
                        notes)
        self.assertTrue(any(note.startswith("Giá trị của thẻ số quá dài cho thẻ") for note in notes), notes)

    def test_a_card_that_fits_has_no_note(self):
        notes: list[str] = []
        script._graphic({"type": "METRIC_CALLOUT", "title": "Load", "value": "14.8 million lb", "subtext": LONG_SUB}, notes)
        self.assertEqual(notes, [])


if __name__ == "__main__":
    unittest.main()
