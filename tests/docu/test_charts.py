"""CHART and ROUTE graphics in a documentary script, and charts drawn as data slides (#1192, ADR-0070)."""
from __future__ import annotations

import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import chartslides, charts, context, graphics, infographic, intake, overlays, script, visual
from engine.dubflow.docu.project import load_spec, spec_path
from engine.dubflow.mcp.server import TOOLS

from test_docu import make_run
from test_german_picture import texts

ROOT = Path(__file__).resolve().parents[2]


def line(*values: float, unit: str = "") -> dict:
    return {"style": "line", **({"unit": unit} if unit else {}),
            "points": [{"label": str(2015 + index), "value": value} for index, value in enumerate(values)]}


class ChartDataTests(unittest.TestCase):
    def test_a_line_is_kept_and_repaired(self):
        data, notes = charts.chart({"style": "line", "unit": "  million   passengers ", "points": [
            {"label": "2015", "value": 3.1}, {"label": "", "value": 2}, {"label": "2016", "value": "4"},
            {"label": "2017", "value": True}, {"label": 2018, "value": 5}]})
        self.assertEqual(data, {"style": "line", "unit": "million passengers",
                                "points": [{"label": "2015", "value": 3.1}, {"label": "2018", "value": 5.0}]})
        self.assertEqual(notes, ["Đã bỏ 3 điểm của biểu đồ thiếu nhãn hoặc giá trị số"])
        many, notes = charts.chart(line(*range(15)))
        self.assertEqual(len(many["points"]), charts.MAX_POINTS["line"])
        self.assertIn("có tối đa 12 điểm", notes[0])

    def test_bars_take_no_negative_values(self):
        data, notes = charts.chart({"style": "bar", "points": [{"label": "A", "value": 3}, {"label": "B", "value": -1},
                                                               {"label": "C", "value": 0}]})
        self.assertEqual([point["label"] for point in data["points"]], ["A", "C"])
        self.assertEqual(notes, ["Biểu đồ cột không vẽ giá trị âm; đã bỏ 1 điểm (hãy dùng biểu đồ đường)"])
        many, notes = charts.chart({"style": "bar", "points": [{"label": str(n), "value": n} for n in range(10)]})
        self.assertEqual(len(many["points"]), 8)

    def test_unusable_charts(self):
        for value in (None, {}, {"style": "pie", "points": []}, {"style": "line", "points": [{"label": "a", "value": 1}]},
                      {"style": "table", "columns": ["A"], "rows": [["1"], ["2"]]},
                      {"style": "table", "columns": ["A", ""], "rows": [["1", "2"], ["3", "4"]]},
                      {"style": "table", "columns": ["A", "B"], "rows": [["1", "2"]]}):
            with self.subTest(value):
                data, notes = charts.chart(value)
                self.assertIsNone(data)
                self.assertTrue(notes)

    def test_a_table_is_kept_and_repaired(self):
        data, notes = charts.chart({"style": "table", "columns": ["Bridge", "Length", "Opened", "Cost", "Note"],
                                    "rows": [["HZMB", "55 km", 2018, "$18.8 billion", "x"], ["Øresund", "7.8 km"],
                                             ["Danyang", "164.8 km", 2011, 8.5, "y"], ["", "", "", "", ""]]})
        self.assertEqual(data["columns"], ["Bridge", "Length", "Opened", "Cost"])
        self.assertEqual(data["rows"], [["HZMB", "55 km", "2018", "$18.8 billion"], ["Danyang", "164.8 km", "2011", "8.5"]])
        self.assertEqual(notes, ["Bảng có tối đa 4 cột; đã bỏ các cột sau", "Đã bỏ 2 hàng của bảng không đúng 4 ô"])

    def test_routes(self):
        data, notes = charts.route({"mode": "rail", "stops": [
            {"name": "Peking", "lat": 39.9042, "lng": 116.4074}, {"name": "Peking Süd", "lat": 39.9042, "lng": 116.4074},
            {"name": "", "lat": 36.6, "lng": 117.0}, {"name": "Jinan", "lat": 36.6512, "lon": 117.1201},
            {"name": "Nanjing", "lat": 32.0603, "lng": 118.7969}, {"name": "Shanghai", "lat": 31.2304, "lng": 121.4737}]})
        self.assertEqual(data["mode"], "rail")
        self.assertEqual([stop["name"] for stop in data["stops"]], ["Peking", "Jinan", "Nanjing", "Shanghai"])
        self.assertEqual(notes, ["Đã bỏ 1 điểm dừng thiếu tên hoặc tọa độ hợp lệ"])
        self.assertAlmostEqual(charts.straight_km(data["stops"]), 1170, delta=10)
        self.assertEqual(charts.route({"stops": data["stops"], "mode": "teleport"})[0]["mode"], "road")
        self.assertEqual(charts.route_zoom(data["stops"]), 6)
        # Across the 180° meridian or from pole to pole: not on one map.
        for stops in ([{"name": "Tokyo", "lat": 35.68, "lng": 139.69}, {"name": "San Francisco", "lat": 37.77, "lng": -122.42}],
                      [{"name": "Longyearbyen", "lat": 78.22, "lng": 15.65}, {"name": "McMurdo", "lat": -77.85, "lng": 166.67}]):
            data, notes = charts.route({"stops": stops})
            self.assertIsNone(data)
            self.assertIn("quá rộng", notes[-1])
        self.assertIsNone(charts.route({"stops": [{"name": "A", "lat": 95, "lng": 0}, {"name": "B", "lat": 1, "lng": 1}]})[0])
        # Europe to southern Africa still fits a world view.
        self.assertEqual(charts.route_zoom([{"lat": 59.9, "lng": 10.7}, {"lat": -33.9, "lng": 18.4}]), 2)

    def test_figures_as_the_film_writes_them(self):
        self.assertEqual(charts.figure(12.5, "million passengers"), "12.5 million passengers")
        self.assertEqual(charts.figure(12.5, "Mio. Fahrgäste", german=True), "12,5 Mio. Fahrgäste")
        self.assertEqual(charts.figure(2.8, "$ billion"), "$2.8 billion")
        self.assertEqual(charts.figure(-2.8, "$"), "−$2.8")
        self.assertEqual(charts.figure(58, "%"), "58%")
        self.assertEqual(charts.figure(58, "%", german=True), "58 %")
        self.assertEqual(charts.figure(1200, "km"), "1,200 km")
        self.assertEqual(charts.figure(1200.5, "km", german=True), "1.200,5 km")
        self.assertEqual(charts.compact(2.8, "$ billion", places=2), "$2.80")
        self.assertEqual(charts.compact(12.5, "Mio. Fahrgäste", german=True), "12,5")
        self.assertEqual(charts.caption("Mio. Fahrgäste"), "MIO. FAHRGÄSTE")
        self.assertEqual(charts.caption("%"), "")
        graphic = {"chart": {"style": "bar", "unit": "Mrd. €", "points": [{"label": "A", "value": 2.8}, {"label": "B", "value": 12000}]}}
        self.assertEqual(charts.figures(graphic, "de"), ["2,8 Mrd. €", "12.000 Mrd. €"])
        table = {"chart": {"style": "table", "columns": ["A", "B"], "rows": [["x", "55 km"], ["y", ""]]}}
        self.assertEqual(charts.figures(table), ["x", "55 km", "y"])


class ScriptCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.run = make_run(Path(self.temp.name))
        self.spec = load_spec(spec_path(self.run))
        context.build_all(self.run, self.spec, lambda path: 20_000 if path.name == "a.mp4" else 9_000)

    def tearDown(self):
        self.temp.cleanup()

    def check(self, *graphics_: dict) -> list[dict]:
        draft = {"chapters": [{"chapter_type": "HOOK", "scenes": [
            {"narration_text": "The dam rises above the river valley.", "matched_source_refs": [{"source_id": "src_01", "start": 0, "end": 4}],
             "on_screen_graphic": graphic} for graphic in graphics_]}]}
        return script.check(draft, self.spec, script.load_contexts(self.run, self.spec))["chapters"][0]["scenes"]

    def test_chart_values_are_checked_like_narration(self):
        # The source says 289米 (289 m) and 3000名; 999 m is in no source; a small count (3) is never flagged.
        good, people, bad = self.check(
            {"type": "CHART", "title": "Height", "chart": {"style": "bar", "unit": "meters",
                                                           "points": [{"label": "Crest", "value": 289}, {"label": "Wall", "value": 289}]}},
            {"type": "CHART", "title": "Crew", "chart": {"style": "bar", "points": [{"label": "Workers", "value": 3000},
                                                                                    {"label": "Shifts", "value": 3}]}},
            {"type": "CHART", "title": "Height", "chart": {"style": "bar", "unit": "meters", "points": [
                {"label": "Dam", "value": 289}, {"label": "Tower", "value": 999}]}})
        self.assertEqual(good["on_screen_graphic"]["chart"]["points"][0], {"label": "Crest", "value": 289.0})
        self.assertFalse(good["needs_review"], good["review_notes"])
        self.assertFalse(people["needs_review"], people["review_notes"])
        self.assertEqual(bad["review_numbers"], ["999 meters"])
        acknowledged = self.check({"type": "CHART", "title": "Height", "chart": {
            "style": "table", "columns": ["Thing", "Height"], "rows": [["Dam", "289 meters"], ["Tower", "999 meters"]]}})[0]
        self.assertEqual(acknowledged["review_numbers"], ["999 meters"])

    def test_route_data_is_kept_and_not_checked_as_numbers(self):
        scene = self.check({"type": "ROUTE", "title": "From the quarry", "route": {"mode": "road", "stops": [
            {"name": "Quarry", "lat": 27.1532, "lng": 102.8814}, {"name": "Dam", "lat": 27.2241, "lng": 102.9038}]}})[0]
        self.assertEqual(scene["on_screen_graphic"]["type"], "ROUTE")
        self.assertEqual(len(scene["on_screen_graphic"]["route"]["stops"]), 2)
        self.assertFalse(scene["needs_review"], scene["review_notes"])

    def test_bad_data_leaves_a_number_card(self):
        card, gone = self.check({"type": "CHART", "title": "Height", "value": "289 meters", "chart": {"style": "pie"}},
                                {"type": "ROUTE", "route": {"stops": [{"name": "A", "lat": 1, "lng": 1}]}})
        self.assertEqual(card["on_screen_graphic"], {"type": "METRIC_CALLOUT", "title": "Height", "value": "289 meters", "subtext": ""})
        self.assertIn("Biểu đồ cần chart.style là line, bar hoặc table; đã chuyển thành thẻ số liệu", card["review_notes"])
        self.assertIsNone(gone["on_screen_graphic"])
        self.assertIn("Lộ trình cần ít nhất 2 điểm dừng có tên và tọa độ; đã bỏ đồ họa này", gone["review_notes"])

    def test_a_chart_without_a_title_is_kept(self):
        scene = self.check({"type": "CHART", "chart": line(289, 289)})[0]
        self.assertEqual(scene["on_screen_graphic"]["type"], "CHART")


def rows(*kinds_and_slots: tuple) -> list[dict]:
    out = []
    for act, graphic, slot in kinds_and_slots:
        out.append({"chapter_type": act, "on_screen_graphic": graphic, "narration_text": "", "slot": slot})
    return out


CARD = {"type": "METRIC_CALLOUT", "title": "Share", "value": "58%", "subtext": "of the market"}
CHART = {"type": "CHART", "title": "Passengers", "value": "", "subtext": "", "chart": line(3.1, 3.8, 4.6, unit="million")}


class SlideSelectionTests(unittest.TestCase):
    def test_more_slides_in_longer_films(self):
        self.assertEqual([infographic.max_slides(seconds) for seconds in (0, 300, 374.9, 375, 600, 675, 750, 5000)],
                         [4, 4, 4, 5, 8, 9, 10, 10])
        self.assertEqual([infographic.per_act(most) for most in (4, 5, 8, 10)], [2, 3, 4, 5])

    def test_short_films_keep_four_slides(self):
        scenes = rows(*[(act, CARD, 20.0) for act in ("PROBLEM",) * 6 + ("CRITICAL_EVALUATION",) * 6])
        self.assertEqual(len(infographic.select(scenes)), 4)

    def test_films_dense_with_figures_get_more(self):
        # #1258: one slide per 2 spec sentences (two or more numbers) when that is more than the length gives, at most 20.
        self.assertEqual([infographic.max_slides(300, spec) for spec in (0, 8, 9, 10, 22, 40, 60)], [4, 4, 4, 5, 11, 20, 20])
        self.assertEqual(infographic.max_slides(750, 12), 10)
        self.assertEqual(infographic.max_slides(0, -3), 4)

    def test_card_slides_go_first_to_scenes_dense_with_figures(self):
        acts = ("PROBLEM",) * 6 + ("CRITICAL_EVALUATION",) * 6
        scenes = rows(*[(act, CARD, 20.0) for act in acts])
        self.assertEqual(sorted(infographic.select(scenes)), [0, 2, 6, 8])
        scenes[4]["spec"] = scenes[10]["spec"] = 2
        chosen = infographic.select(scenes)
        self.assertEqual(len(chosen), 4)
        self.assertTrue({4, 10} <= set(chosen))
        # Many spec sentences raise the film's number of slides (12 sentences: 6 slides, 3 a chapter).
        scenes[4]["spec"] = scenes[10]["spec"] = 6
        self.assertEqual(len(infographic.select(scenes)), 6)

    def test_long_films_get_more(self):
        acts = ("HOOK",) * 4 + ("PROBLEM",) * 8 + ("ENGINEERING_SOLUTION",) * 8 + ("CRITICAL_EVALUATION",) * 8
        scenes = rows(*[(act, CARD, 22.0) for act in acts])  # 616 s: 8 slides, 4 an act, never side by side
        chosen = infographic.select(scenes)
        self.assertEqual(len(chosen), 8)
        self.assertTrue(all(b - a > 1 for a, b in zip(sorted(chosen), sorted(chosen)[1:])))

    def test_the_scripts_charts_come_first(self):
        scenes = rows(("PROBLEM", CARD, 10.0), ("PROBLEM", CHART, 9.0), ("PROBLEM", CHART, 9.0), ("PROBLEM", CHART, 4.0),
                      ("CRITICAL_EVALUATION", CHART, 9.0), ("CRITICAL_EVALUATION", CARD, 10.0), ("CRITICAL_EVALUATION", CARD, 10.0))
        chosen = infographic.select(scenes, avoid=(4,))
        # Two side-by-side charts are both drawn; a 4 s slot is too short; the map's scene keeps the map; a card next
        # to a chart or to the map is not drawn.
        self.assertEqual({index: slide["kind"] for index, slide in chosen.items()}, {1: "line", 2: "line", 6: "share"})
        self.assertEqual(chosen[1]["points"][0], {"label": "2015", "value": 3.1})
        self.assertEqual(chosen[1]["unit"], "million")

    def test_chart_placement(self):
        self.assertEqual(infographic.placement(9.0, 1.8, "line"), (0.0, 6.5))
        self.assertEqual(infographic.placement(6.0, 1.8, "table"), (0.0, 6.0))
        self.assertEqual(infographic.placement(5.2, 1.8, "bar"), (0.0, 5.2))
        self.assertIsNone(infographic.placement(4.5, 1.8, "bar"))
        self.assertEqual(infographic.placement(9.0, 1.8), (0.0, 4.0))

    def test_the_plan_reserves_chart_slides(self):
        script_value = {"chapters": [{"chapter_type": "PROBLEM", "scenes": [
            {"scene_id": "sc_001", "narration_text": "Riders came back.", "matched_source_refs": [{"source_id": "src_01", "start": 0, "end": 9}],
             "on_screen_graphic": CHART},
            {"scene_id": "sc_002", "narration_text": "Then more.", "matched_source_refs": []}]}]}
        timeline = {"scenes": [{"scene_id": f"sc_{n:03d}", "chapter_type": "PROBLEM", "start": start, "slot_end": start + 10.0}
                               for n, start in ((1, 0.0), (2, 10.0))]}
        scenes, drawn = visual.add_graphics(visual._scenes(script_value, timeline), script_value, timeline, None)
        self.assertEqual(drawn["info_01"]["kind"], "line")
        self.assertEqual(drawn["info_01"]["backdrop"], {"source_id": "src_01", "at": 4.5})
        self.assertEqual([(insert.kind, insert.offset, insert.duration) for insert in scenes[0].inserts], [("infographic", 0.0, 6.5)])


class ChartSlideTests(unittest.TestCase):
    def test_axis(self):
        self.assertEqual(chartslides.axis([3.1, 7.4]), [0.0, 2.0, 4.0, 6.0, 8.0])
        self.assertEqual(chartslides.axis([1200, 1350]), [1150.0, 1200.0, 1250.0, 1300.0, 1350.0, 1400.0])
        self.assertEqual(chartslides.axis([5, 5]), [4.5, 4.75, 5.0, 5.25, 5.5])
        self.assertEqual(chartslides.axis([0, 0]), [0.0, 0.25, 0.5, 0.75, 1.0])
        self.assertEqual(chartslides.axis([-3, -8]), [-8.0, -6.0, -4.0, -2.0, 0.0])
        for values in ([0.001, 0.0042], [-5, 12], [1e9, 3.2e9], [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]):
            ticks = chartslides.axis(values)
            self.assertLessEqual(len(ticks), 7, values)
            self.assertLessEqual(ticks[0], min(values))
            self.assertGreaterEqual(ticks[-1], max(values))

    def test_a_line_slide(self):
        slide = infographic.classify(CHART | {"value": "+38%", "subtext": "Source: annual reports"})
        text = infographic.slide_ass(slide, 7.0, 0)
        shown = texts(text.splitlines())
        for words in ("DATA  //  TREND", "PASSENGERS", "+38%", "Source: annual reports", "MILLION", "2015", "2017", "3.1", "4.6"):
            self.assertIn(words, shown)
        # The line draws itself: pieces appear one after another, after the axis.
        starts = [row.split(",")[1] for row in text.splitlines() if row.startswith("Dialogue: 3,") and "\\blur0.6" in row]
        self.assertGreater(len(starts), 20)
        self.assertEqual(starts, sorted(starts))

    def test_bars_stand_or_lie(self):
        years = infographic.classify({"type": "CHART", "title": "Cost", "chart": {"style": "bar", "unit": "$ million", "points": [
            {"label": "2019", "value": 17}, {"label": "2020", "value": 98}]}})
        standing = infographic.slide_ass(years, 6.0, 0)
        self.assertIn("\\fscy0", standing)
        self.assertIn("$98", texts(standing.splitlines()))
        self.assertIn("$ MILLION", texts(standing.splitlines()))
        names = infographic.classify({"type": "CHART", "title": "Längste Brücken", "value": "164,8 km", "chart": {
            "style": "bar", "unit": "km", "points": [{"label": "Danyang–Kunshan", "value": 164.8}, {"label": "Tianjin", "value": 113.7}]}},
            language="de")
        lying = infographic.slide_ass(names, 6.0, 0)
        self.assertIn("\\fscx0", lying)
        shown = texts(lying.splitlines())
        for words in ("DATEN  //  ÜBERSICHT", "164,8", "113,7", "Danyang–Kunshan", "164,8 km"):
            self.assertIn(words, shown)

    def test_a_table_slide(self):
        slide = infographic.classify({"type": "CHART", "title": "Eckdaten", "chart": {"style": "table", "columns": ["Brücke", "Länge"],
                                      "rows": [["HZMB", "55 km"], ["Øresund", "7,8 km"]]}}, language="de")
        text = infographic.slide_ass(slide, 6.0, 0)
        shown = texts(text.splitlines())
        for words in ("DATEN  //  ECKDATEN", "BRÜCKE", "LÄNGE", "HZMB", "7,8 km"):
            self.assertIn(words, shown)
        # The column of figures is aligned right.
        self.assertRegex(text, r"\\an6\\move\(\d+,\d+,\d+,\d+,0,300\)\\fs\d+\\fad\(200,150\)\}55 km")

    def test_a_long_title_beside_a_value_is_smaller(self):
        slide = infographic.classify(CHART | {"title": "Fahrgäste pro Jahr auf der Schnellfahrstrecke", "value": "+38 %"}, language="de")
        self.assertIn("\\fs44", infographic.slide_ass(slide, 7.0, 0))

    def test_pen(self):
        made, reached = graphics.pen([(0, 0), (160, 0), (160, 80)], 1.0, 3.0, 5.0, 6, step=16)
        self.assertEqual(len(made), 15)
        self.assertEqual(reached, [1.0, 1.0 + 2.0 * 160 / 240, 3.0])
        dashed, _ = graphics.pen([(0, 0), (160, 0)], 0.0, 1.0, 2.0, 6, dashed=True)
        self.assertEqual(len(dashed), 5)
        self.assertEqual(graphics.stroke((0, 0), (10, 0), 4), "m -2.0 2.0 l 12.0 2.0 12.0 -2.0 -2.0 -2.0")


class CardFallbackTests(unittest.TestCase):
    def test_an_undrawn_chart_shows_its_card(self):
        graphic = {"type": "CHART", "title": "Passengers", "value": "7.4 million", "subtext": "", "chart": line(3.1, 7.4)}
        script_value = {"chapters": [{"chapter_type": "PROBLEM", "scenes": [{"scene_id": "sc_001", "on_screen_graphic": graphic}]}]}
        timeline = {"scenes": [{"scene_id": "sc_001", "start": 0.0, "end": 8.0}]}
        shown = [event.text for event in overlays.graphic_events(script_value, timeline, 0)]
        self.assertTrue(any("7.4 million" in text for text in shown), shown)
        self.assertEqual(overlays.graphic_events(script_value, timeline, 0, frozenset({"sc_001"})), [])


class BriefTests(unittest.TestCase):
    def test_the_brief_offers_charts_and_routes(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            spec = load_spec(spec_path(run))
            context.build_all(run, spec, lambda path: 20_000 if path.name == "a.mp4" else 9_000)
            brief = intake.script_brief(run)
        self.assertEqual(brief["graphic_types"], ["METRIC_CALLOUT", "LOWER_THIRD", "CHART", "ROUTE", "STEP"])
        self.assertIn("CHART", brief["rules"])
        self.assertIn("ROUTE", brief["rules"])
        self.assertIn("\"$ billion\"", brief["rules"])
        self.assertNotIn("{chart}", brief["rules"])
        self.assertIn("route {mode: road|rail|ship|flight|walk", brief["format"]["on_screen_graphic"])
        self.assertIn("Mio. Fahrgäste", intake.RULES_DE)
        self.assertIn("{name, lat, lng}", intake.RULES_DE)

    def test_the_rules_say_what_the_code_does(self):
        rules = intake.CHART_RULES
        self.assertIn(f"({charts.MIN_POINTS}-{charts.MAX_POINTS['line']} points)", rules)
        self.assertIn(f"compare {charts.MIN_POINTS}-{charts.MAX_POINTS['bar']} items", rules)
        self.assertIn(f"table for {charts.MIN_ROWS}-{charts.MAX_ROWS} rows of up to {charts.MAX_COLUMNS} columns", rules)
        self.assertIn(f"data slides of {infographic.CHART_MIN:g}-{infographic.CHART_MAX:g} s", rules)
        self.assertIn(f"{charts.MIN_STOPS}-{charts.MAX_STOPS} stops", rules)
        self.assertIn("at most 3 routes a film", rules)
        plan = next(tool for tool in TOOLS if tool["name"] == "plan_visuals")["description"]
        self.assertIn(f"{infographic.MAX_SLIDES} slides up to {infographic.SHORT_FILM / 60:g} minutes", plan)
        self.assertIn(f"every full {infographic.EXTRA_EVERY:g} s", plan)
        self.assertIn(f"at most {infographic.MOST_SLIDES}", plan)
        self.assertIn(f"({infographic.CHART_MIN:g}-{infographic.CHART_MAX:g} s each)", plan)
        self.assertIn(f"({infographic.MIN_SECONDS:g}-{infographic.MAX_SECONDS:g} s)", plan)
        self.assertEqual(script.GRAPHIC_TYPES[-3:], ("CHART", "ROUTE", "STEP"))

    def test_the_page_writes_charts_and_routes_by_the_same_rules(self):
        # #1194: the desktop page's AI (features/docu/ai.ts) carries the English film's rules word for word.
        english = intake.CHART_RULES.format(unit_example='"million passengers", "km", "%", "$ billion"')
        self.assertIn(english, intake.RULES)
        page = (ROOT / "apps/desktop/src/features/docu/ai.ts").read_text(encoding="utf-8")
        self.assertIn(f"export const CHART_RULES = {json.dumps(english)};", page)
        model = (ROOT / "apps/desktop/src/features/docu/model.ts").read_text(encoding="utf-8")
        self.assertIn(f'CHART_STYLES = [{", ".join(json.dumps(style) for style in charts.CHART_STYLES)}] as const', model)
        self.assertIn(f'ROUTE_MODES = [{", ".join(json.dumps(mode) for mode in charts.ROUTE_MODES)}] as const', model)
        self.assertIn(f"points: {{ line: {charts.MAX_POINTS['line']}, bar: {charts.MAX_POINTS['bar']} }}, minPoints: {charts.MIN_POINTS}, "
                      f"columns: [{charts.MIN_COLUMNS}, {charts.MAX_COLUMNS}], rows: [{charts.MIN_ROWS}, {charts.MAX_ROWS}], "
                      f"stops: [{charts.MIN_STOPS}, {charts.MAX_STOPS}], label: {charts.LABEL_CHARS}, unit: {charts.UNIT_CHARS}, "
                      f"cell: {charts.CELL_CHARS}, stop: {charts.STOP_CHARS} }}", model)


if __name__ == "__main__":
    unittest.main()
