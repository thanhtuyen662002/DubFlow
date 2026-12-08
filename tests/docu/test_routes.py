"""Route maps drawn from a script's ROUTE graphics (#1193, ADR-0070)."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import charts, intake, mapgen, matcher, roughcut, routemap, visual
from engine.dubflow.mcp.server import TOOLS

import test_docu  # noqa: F401 (keeps the map offline: mapgen._http raises)
from test_german_picture import texts

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")


def stop(name: str, lat: float, lng: float) -> dict:
    return {"name": name, "lat": lat, "lng": lng}


BERLIN_MUNICH = [stop("Berlin", 52.52, 13.405), stop("Munich", 48.137, 11.575)]
POLAR = [stop("Longyearbyen", 78.22, 15.65), stop("Alert", 82.5, -62.33)]


def route(stops: list[dict] = BERLIN_MUNICH, mode: str = "rail", **extra) -> dict:
    return {"kind": "route", "mode": mode, "stops": stops, "title": "", "value": "", **extra}


def words(ass: str) -> list[str]:
    return texts([line for line in ass.splitlines() if line.startswith("Dialogue:")])


def offline(url: str, timeout: float) -> bytes:
    raise OSError("no network")


class GeometryTests(unittest.TestCase):
    def test_the_stops_sit_below_the_header(self):
        zoom, _, _ = routemap.view(BERLIN_MUNICH)
        self.assertEqual(zoom, charts.route_zoom(BERLIN_MUNICH))
        (ax, ay), (bx, by) = routemap.positions(BERLIN_MUNICH)
        self.assertAlmostEqual((ax + bx) / 2, routemap.CENTRE_X, places=6)
        self.assertAlmostEqual((ay + by) / 2, routemap.CENTRE_Y, places=6)
        self.assertLess(ay, by, "Berlin is north of Munich")
        with self.assertRaises(ValueError):
            routemap.view([stop("Longyearbyen", 78.22, 15.65), stop("McMurdo", -77.85, 166.67)])

    def test_the_tiles_cover_the_frame(self):
        zoom, first_x, first_y, found = routemap.tiles(BERLIN_MUNICH)
        _, left, top = routemap.view(BERLIN_MUNICH)
        columns, rows = {column for column, _, _, _ in found}, {row for _, row, _, _ in found}
        self.assertEqual(len(found), len(columns) * len(rows))
        self.assertLessEqual(first_x * charts.TILE, left)
        self.assertLessEqual(first_y * charts.TILE, top)
        self.assertGreaterEqual((first_x + len(columns)) * charts.TILE, left + 1920)
        self.assertGreaterEqual((first_y + len(rows)) * charts.TILE, top + 1080)
        self.assertEqual((zoom, len(found)), (6, 40))

    def test_tiles_wrap_around_the_world_and_stop_at_the_poles(self):
        # Auckland to Suva: the frame runs past 180°, so its right-hand tiles are the world's first columns.
        zoom, _, _, found = routemap.tiles([stop("Auckland", -36.85, 174.76), stop("Suva", -18.14, 178.44)])
        xs = {x for _, _, x, _ in found if x is not None}
        self.assertIn(0, xs)
        self.assertIn(2 ** zoom - 1, xs)
        self.assertTrue(all(0 <= x < 2 ** zoom for x in xs))
        # Svalbard to Alert: the top of the frame is above the map's north edge, which has no tiles.
        zoom, _, first_y, found = routemap.tiles(POLAR)
        self.assertEqual(first_y, -1)
        self.assertEqual([(x, y) for _, row, x, y in found if row == 0], [(None, None)] * 8)
        self.assertTrue(all(x is not None for _, row, x, _ in found if row > 0))

    def test_a_flight_bows_up_and_other_legs_are_straight(self):
        for points in (((100.0, 500.0), (900.0, 500.0)), ((900.0, 500.0), (100.0, 500.0))):
            path, marks = routemap._path(points, "flight")
            self.assertEqual(marks, [0, 24])
            self.assertEqual((path[0], path[-1]), points)
            # Half way along, a quadratic arc is half its control point's distance from the chord.
            self.assertAlmostEqual(path[12][1], 500.0 - routemap.ARC * 800 / 2, places=6, msg=points)
        points = [(100.0, 500.0), (400.0, 300.0), (900.0, 700.0)]
        self.assertEqual(routemap._path(points, "rail"), (points, [0, 1, 2]))
        path, marks = routemap._path(points, "flight")
        self.assertEqual((len(path), marks), (49, [0, 24, 48]))

    def test_names_go_away_from_the_legs_and_stay_in_the_frame(self):
        # The first stop's leg goes right, so its name is at its left (\an6); the last stop's name is at its right (\an4).
        self.assertEqual([align for align, _, _ in routemap._labels([(500, 600), (900, 600)], ["Colombo", "Singapore"])], [6, 4])
        self.assertEqual([align for align, _, _ in routemap._labels([(900, 600), (500, 600)], ["Colombo", "Singapore"])], [4, 6])
        # Too near an edge for that side: the other side.
        self.assertEqual([align for align, _, _ in routemap._labels([(1000, 600), (1850, 600)], ["A", "A long name here"])][1], 6)
        self.assertEqual([align for align, _, _ in routemap._labels([(80, 600), (900, 600)], ["A long name here", "B"])][0], 4)
        # A name that would cover one already placed moves above or below.
        aligned = routemap._labels([(500, 600), (900, 600), (520, 610)], ["Colombo", "Singapore", "Galle"])
        self.assertNotEqual(aligned[2][0], 6)

    def test_straight_line_length(self):
        self.assertEqual(routemap.distance_text(BERLIN_MUNICH, "de"), "LUFTLINIE ≈ 504 KM")
        self.assertEqual(routemap.distance_text(BERLIN_MUNICH, "en"), "STRAIGHT-LINE ≈ 313 MI")
        short = [stop("Dam", 27.215, 102.904), stop("Lookout", 27.2165, 102.9055)]
        self.assertEqual(routemap.distance_text(short, "de"), "LUFTLINIE ≈ 0,2 KM")
        self.assertEqual(routemap.distance_text(short, "en"), "STRAIGHT-LINE ≈ 0.1 MI")


class TileTests(unittest.TestCase):
    def test_tiles_are_fetched_once(self):
        with TemporaryDirectory() as temp:
            calls = []

            def fetch(url, timeout):
                calls.append(url)
                return b"\xff\xd8 fake jpeg"
            state = routemap.fetch_tiles(route(), Path(temp), fetch)
            self.assertEqual(state, {"tiles": {"6": 40}, "satellite": True})
            self.assertEqual(len(calls), 40)
            self.assertTrue(all(url.startswith(mapgen.TILE_URL.split("{")[0]) and "/6/" in url for url in calls))
            self.assertTrue((Path(temp) / "6").is_dir(), "the fly-in's tile folder layout")
            self.assertEqual(routemap.fetch_tiles(route(), Path(temp), fetch), state)
            self.assertEqual(len(calls), 40, "kept, not fetched again")
            self.assertFalse(list(Path(temp).rglob("*.partial")))

    def test_offline_gives_up_fast(self):
        with TemporaryDirectory() as temp:
            tries = []

            def unreachable(url, timeout):
                tries.append(url)
                raise OSError("no network")
            self.assertEqual(routemap.fetch_tiles(route(), Path(temp), unreachable), {"tiles": {"6": 0}, "satellite": False})
            self.assertEqual(len(tries), mapgen.GIVE_UP)
            self.assertEqual(routemap.fetch_tiles(route(), Path(temp), lambda *_: b"", cancelled=lambda: True)["tiles"], {"6": 0})

    def test_three_quarters_of_the_tiles_make_a_satellite_map(self):
        with TemporaryDirectory() as temp:
            served = []

            def some(url, timeout):
                served.append(url)
                return b"\xff\xd8" if len(served) % 4 else b"<html>refused</html>"
            state = routemap.fetch_tiles(route(), Path(temp), some)
            self.assertEqual(state, {"tiles": {"6": 30}, "satellite": True})
        with TemporaryDirectory() as temp:
            served = []

            def fewer(url, timeout):
                served.append(url)
                return b"\xff\xd8" if len(served) < 30 else b""
            self.assertEqual(routemap.fetch_tiles(route(), Path(temp), fewer), {"tiles": {"6": 29}, "satellite": False})

    def test_the_mosaic_needs_a_tile(self):
        with TemporaryDirectory() as temp:
            self.assertIsNone(routemap.mosaic_argv(Path("ffmpeg"), Path(temp), route(), Path(temp) / "out.rgb"))


class DrawingTests(unittest.TestCase):
    def test_english_satellite_route(self):
        ass = routemap.route_ass(route(title="The Sprinter line", value="4 h"), 7.0, satellite=True)
        shown = words(ass)
        for text in ("ROUTE  //  RAIL", "THE SPRINTER LINE", "4 h", "Berlin", "Munich", "STRAIGHT-LINE ≈ 313 MI", mapgen.CREDIT):
            self.assertIn(text, shown)
        self.assertNotIn("\\1a&HC8&", ass, "no graticule over imagery")
        self.assertNotIn("VECTOR CHART  //  OFFLINE", "".join(shown))

    def test_german_offline_route(self):
        ass = routemap.route_ass(route(mode="ship", language="de"), 7.0, satellite=False)
        shown = words(ass)
        for text in ("ROUTE  //  SEEWEG", "BERLIN → MUNICH", "LUFTLINIE ≈ 504 KM",
                     f"VEKTORKARTE  //  OFFLINE  ·  {mapgen.HUD_WORDS['de']['coordinates']}"):
            self.assertIn(text, shown)
        self.assertIn("\\1a&HC8&", ass, "the graticule stands in for the imagery")

    def test_every_mode_has_its_words(self):
        for language in ("en", "de"):
            self.assertEqual(set(routemap.WORDS[language]["modes"]), set(charts.ROUTE_MODES))
        shown = words(routemap.route_ass(route(mode="hovercraft"), 7.0, satellite=True))
        self.assertIn("ROUTE  //  ROAD", shown)

    def test_the_line_reaches_each_stop_before_its_name(self):
        ass = routemap.route_ass(route([stop("Hamburg", 53.55, 9.99), stop("Hannover", 52.37, 9.73), stop("Munich", 48.137, 11.575)]),
                                 7.0, satellite=True)
        starts = {}
        for line in ass.splitlines():
            if line.startswith("Dialogue:"):
                for name in ("Hamburg", "Hannover", "Munich"):
                    if line.endswith("}" + name):
                        starts[name] = line.split(",")[1]
        self.assertEqual(len(starts), 3)
        self.assertLess(starts["Hamburg"], starts["Hannover"])
        self.assertLess(starts["Hannover"], starts["Munich"])

    def test_an_offline_build_draws_the_chart(self):
        with TemporaryDirectory() as temp:
            work = Path(temp)
            source, name, info = routemap.build(Path("ffmpeg"), work, route(), 25, lambda *_: self.fail("no FFmpeg offline"),
                                                lambda: False, fetch=offline)
            self.assertEqual(info, {"satellite": False, "tiles": {"6": 0}})
            self.assertIn("VECTOR CHART  //  OFFLINE  ·  Coordinates from the sources",
                          words((work / name).read_text(encoding="utf-8")))
            frames = list(source())
            self.assertEqual(len(frames), 25)
            self.assertEqual(frames[0].shape, (mapgen.DRAW_H, mapgen.DRAW_W, 3))

    @unittest.skipUnless(FFMPEG, "needs FFmpeg")
    def test_the_satellite_picture_is_cut_from_the_tiles(self):
        with TemporaryDirectory() as temp:
            work = Path(temp)
            tile = work / "tile.jpg"
            subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x3366aa:s=256x256", "-frames:v", "1", str(tile)],
                           check=True, capture_output=True)
            zoom, _, _, found = routemap.tiles(BERLIN_MUNICH)
            folder = mapgen.tile_folder(work) / str(zoom)
            folder.mkdir(parents=True)
            for _, _, x, y in found:
                shutil.copyfile(tile, folder / f"{x}_{y}.jpg")
            source, name, info = routemap.build(Path(FFMPEG), work, route(), 2,
                                                lambda argv, cwd, cancelled: subprocess.run(argv, check=True, capture_output=True),
                                                lambda: False, fetch=lambda *_: self.fail("the tiles are there"))
            self.assertEqual(info, {"satellite": True, "tiles": {"6": 40}})
            self.assertIn(mapgen.CREDIT, words((work / name).read_text(encoding="utf-8")))
            frame = next(iter(source()))
            self.assertEqual(frame.shape, (mapgen.DRAW_H, mapgen.DRAW_W, 3))
            middle = frame[mapgen.DRAW_H // 2, mapgen.DRAW_W // 2].astype(int)
            self.assertGreater(middle[2], middle[0], "the blue tiles, graded")
            self.assertFalse((work / "map" / "route-mosaic.rgb").exists())


class PlanTests(unittest.TestCase):
    def rows(self, *graphics_: dict | None, slot: float = 8.0) -> list[dict]:
        return [{"chapter_type": "HOOK", "on_screen_graphic": graphic, "narration_text": "", "slot": slot} for graphic in graphics_]

    def test_select(self):
        graphic = {"type": "ROUTE", "title": "Line", "value": "4 h", "route": {"mode": "rail", "stops": BERLIN_MUNICH}}
        chosen = routemap.select(self.rows(graphic, None, graphic, graphic, graphic))
        self.assertEqual(list(chosen), [0, 2, 3])
        self.assertEqual(chosen[0], {"kind": "route", "mode": "rail", "stops": BERLIN_MUNICH, "title": "Line", "value": "4 h"})
        self.assertEqual(routemap.select(self.rows(graphic, slot=5.0)), {})
        no_mode = {"type": "ROUTE", "route": {"stops": BERLIN_MUNICH}}
        self.assertEqual(routemap.select(self.rows(no_mode))[0]["mode"], "road")
        for bad in ({"type": "ROUTE"}, {"type": "ROUTE", "route": {"stops": BERLIN_MUNICH[:1]}},
                    {"type": "ROUTE", "route": {"stops": [stop("Longyearbyen", 78.22, 15.65), stop("McMurdo", -77.85, 166.67)]}},
                    {"type": "METRIC_CALLOUT", "route": {"stops": BERLIN_MUNICH}}):
            with self.subTest(bad):
                self.assertEqual(routemap.select(self.rows(bad)), {})

    def test_placement(self):
        self.assertEqual(routemap.placement(7.0, 1.8), (0.0, 7.0))
        self.assertEqual(routemap.placement(12.0, 1.8), (0.0, 7.0))
        self.assertEqual(routemap.placement(8.5, 1.8), (0.0, 6.5))
        self.assertEqual(routemap.placement(5.5, 1.8), (0.0, 5.5))
        self.assertIsNone(routemap.placement(5.0, 1.8))
        for slot in (5.5, 6.0, 7.3, 8.0, 9.9, 12.0, 20.0):
            before, length = routemap.placement(slot, 1.8)
            after = slot - before - length
            self.assertTrue(routemap.MIN_SECONDS <= length <= routemap.MAX_SECONDS, slot)
            self.assertTrue(abs(after) < 1e-6 or after >= 1.8, slot)

    def plan(self, language: str = "en"):
        graphic = {"type": "ROUTE", "title": "The Sprinter line", "value": "4 h", "subtext": "",
                   "route": {"mode": "rail", "stops": BERLIN_MUNICH}}
        script_value = {"target_Coordinates_3D": {"lat": 48.137, "lng": 11.575, "location_name": "Munich"},
                        "chapters": [{"chapter_type": "HOOK", "scenes": [
                            {"scene_id": "sc_001", "narration_text": "The line leaves Berlin.", "matched_source_refs": [],
                             "on_screen_graphic": graphic},
                            {"scene_id": "sc_002", "narration_text": "A station.", "matched_source_refs": []}]},
                                     {"chapter_type": "PROBLEM", "scenes": [
                            {"scene_id": "sc_003", "narration_text": "Late trains.", "matched_source_refs": [{"source_id": "src_01", "start": 0, "end": 9}],
                             "on_screen_graphic": {"type": "METRIC_CALLOUT", "title": "On time", "value": "58%", "subtext": "of long-distance trains"}},
                            {"scene_id": "sc_004", "narration_text": "Then more.", "matched_source_refs": []}]}]}
        timeline = {"scenes": [{"scene_id": f"sc_{n:03d}", "chapter_type": kind, "start": start, "slot_end": start + 12.0}
                               for n, (kind, start) in enumerate((("HOOK", 0.0), ("HOOK", 12.0), ("PROBLEM", 24.0), ("PROBLEM", 36.0)), 1)]}
        return visual.add_graphics(visual._scenes(script_value, timeline), script_value, timeline, mapgen.target(script_value),
                                   language=language)

    def test_the_plan_reserves_the_route_and_moves_the_fly_in(self):
        scenes, drawn = self.plan()
        self.assertEqual(drawn["route_01"], {"kind": "route", "mode": "rail", "stops": BERLIN_MUNICH, "title": "The Sprinter line",
                                             "value": "4 h", "scene_id": "sc_001"})
        self.assertEqual([(insert.kind, insert.offset, insert.duration, insert.ref) for insert in scenes[0].inserts],
                         [("map", 0.0, 7.0, "route_01")])
        self.assertEqual(drawn["map_01"]["scene_id"], "sc_002", "the fly-in never shares the route's scene")
        self.assertFalse(any(item["scene_id"] == "sc_001" for ref, item in drawn.items() if ref.startswith("info_")))
        source = matcher.Source("src_01", 300.0, tuple(float(t) for t in range(7, 300, 7)))
        planned = matcher.plan(scenes, [source])
        first = planned[0][1]
        self.assertEqual((first[0].kind, first[0].ref, first[0].duration), ("map", "route_01", 7.0))
        for scene, pieces, _ in planned:
            self.assertAlmostEqual(sum(piece.duration for piece in pieces), scene.end - scene.start, places=2)
        plan = {"graphics": drawn, "scenes": [{"scene_id": scene.scene_id, "slices": [{"kind": piece.kind, "ref": piece.ref} for piece in pieces]}
                                              for scene, pieces, _ in planned]}
        self.assertIn("sc_001", roughcut.slide_scenes(plan), "the drawn route hides its card")
        self.assertNotIn("sc_002", roughcut.slide_scenes(plan))
        self.assertEqual(self.plan("de")[1]["route_01"]["language"], "de")

    def test_the_render_draws_a_route_slice(self):
        with TemporaryDirectory() as temp:
            work = Path(temp)
            graphic = {**route(title="The Sprinter line"), "scene_id": "sc_001"}
            source, ass_files, detail = roughcut._generated("map", graphic, index=3, count=10, bar=0, overlay_ass=None, work=work,
                                                            ffmpeg=Path("ffmpeg"), videos={}, runner=lambda *_: self.fail("offline"),
                                                            cancelled=lambda: False)
            self.assertEqual(ass_files, ["slice-0003-hud.ass"])
            self.assertEqual(detail, {"map": {"satellite": False, "tiles": {"6": 0}}})
            self.assertIn("THE SPRINTER LINE", words((work / "slice-0003-hud.ass").read_text(encoding="utf-8")))
            self.assertFalse((work / "route-hud.ass").exists())
            self.assertEqual(len(list(source())), 10)


class WriterTests(unittest.TestCase):
    def test_plan_visuals_says_what_the_code_does(self):
        plan = next(tool for tool in TOOLS if tool["name"] == "plan_visuals")["description"]
        self.assertIn(f"at most {routemap.MAX_ROUTES} route maps", plan)
        self.assertIn(f"{routemap.MIN_SECONDS:g}-{routemap.MAX_SECONDS:g} s each", plan)
        rules = intake.CHART_RULES
        self.assertIn(f"as a {routemap.MIN_SECONDS:g}-{routemap.MAX_SECONDS:g} s map opening the scene", rules)
        self.assertIn(f"at least {routemap.MIN_SECONDS:g} s of narration; at most {routemap.MAX_ROUTES} routes a film", rules)


if __name__ == "__main__":
    unittest.main()
