"""#1285: a lower third names what its scene's cited footage shows. The plan fills a label's window from the cited
sources first, the render moves a label off another source's footage or holds it, check_film's labels check and
inspect_timeline_state say where each label went, and a stretch marked off_topic is never shown."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import clean_tools, edit_layers, labels, matcher, overlays, visual
from engine.dubflow.docu.project import script_path, work_dir, write_json
from engine.dubflow.mcp import server


def _cuts(duration: float, every: float) -> tuple[float, ...]:
    return tuple(float(t) for t in range(int(every), int(duration), int(every)))


def _flat(planned) -> list[matcher.Slice]:
    return [piece for _, pieces, _ in planned for piece in pieces if piece.kind == matcher.FOOTAGE]


def _script(refs=(("src_01", 0.0, 4.0),), graphic=None) -> dict:
    graphic = graphic if graphic is not None else {"type": "LOWER_THIRD", "title": "Niederfinow ship lift"}
    return {"chapters": [{"chapter_type": "HOOK", "scenes": [{
        "scene_id": "sc_001", "narration_text": "The Niederfinow ship lift raises barges thirty-six metres.",
        "on_screen_graphic": graphic,
        "matched_source_refs": [{"source_id": s, "start": a, "end": b} for s, a, b in refs]}]}]}


TIMELINE = {"duration": 10.0, "scenes": [{"scene_id": "sc_001", "start": 0.0, "end": 9.0, "slot_end": 10.0}]}


def _plan(*pieces) -> dict:
    """A plan of one scene from (source, at, length[, kind]) slices."""
    slices = []
    for item in pieces:
        source, at, length = item[:3]
        slices.append({"source_id": source, "start": 0.0, "end": length, "at": at, "duration": length,
                       **({"kind": item[3]} if len(item) > 3 else {})})
    return {"scenes": [{"scene_id": "sc_001", "start": 0.0, "end": 10.0, "slices": slices}]}


class PlacementTests(unittest.TestCase):
    def test_a_label_over_cited_footage_keeps_its_usual_window(self):
        placed = labels.place(_script(), TIMELINE, _plan(("src_01", 0.0, 10.0)))["sc_001"]
        self.assertEqual((placed.status, placed.start, placed.end), ("default", 0.4, 5.4))
        self.assertEqual(labels.findings({"sc_001": placed}), [])

    def test_a_label_moves_off_another_sources_footage_onto_the_cited_run(self):
        plan = _plan(("src_02", 0.0, 3.0), ("src_01", 3.0, 7.0))
        placed = labels.place(_script(), TIMELINE, plan)["sc_001"]
        self.assertEqual(placed.status, "moved")
        self.assertAlmostEqual(placed.start, 3.4)
        self.assertAlmostEqual(placed.end, 8.4)
        self.assertTrue(all(ok for *_rest, ok in placed.under))
        self.assertEqual(labels.findings({"sc_001": placed}), [])

    def test_a_label_shortens_to_the_cited_run_when_it_is_long_enough(self):
        plan = _plan(("src_01", 0.0, 3.0), ("src_02", 3.0, 7.0))
        placed = labels.place(_script(), TIMELINE, plan)["sc_001"]
        self.assertEqual((placed.status, placed.start, placed.end), ("moved", 0.4, 3.0))

    def test_a_label_with_no_cited_run_long_enough_is_held_and_reported(self):
        plan = _plan(("src_02", 0.0, 4.0), ("src_01", 4.0, 2.0), ("src_03", 6.0, 4.0))
        placed = labels.place(_script(), TIMELINE, plan)["sc_001"]
        self.assertEqual((placed.status, placed.start, placed.end), ("held", None, None))
        found = labels.findings({"sc_001": placed})
        self.assertEqual([item["kind"] for item in found], ["held"])
        self.assertEqual(found[0]["label"], "Niederfinow ship lift")
        # No citation at all: nothing is cited footage.
        self.assertEqual(labels.place(_script(refs=()), TIMELINE, _plan(("src_01", 0.0, 10.0)))["sc_001"].status, "held")

    def test_a_slice_under_the_label_by_less_than_its_fade_does_not_count(self):
        plan = _plan(("src_02", 0.0, 0.6), ("src_01", 0.6, 9.4))
        self.assertEqual(labels.place(_script(), TIMELINE, plan)["sc_001"].status, "default")

    def test_a_generated_picture_is_not_cited_footage(self):
        plan = _plan(("src_01", 0.0, 4.0, "infographic"), ("src_01", 4.0, 6.0))
        placed = labels.place(_script(), TIMELINE, plan)["sc_001"]
        self.assertEqual((placed.status, placed.start), ("moved", 4.4))

    def test_an_older_render_drew_every_label_in_its_usual_window(self):
        plan = _plan(("src_02", 0.0, 3.0), ("src_01", 3.0, 7.0))
        before = labels.drawn_as_before(_script(), TIMELINE, plan)
        found = labels.findings(before)
        self.assertEqual([(item["kind"], item["other_sources"]) for item in found], [("over_other", ["src_02"])])
        self.assertEqual((found[0]["start"], found[0]["end"]), (0.4, 5.4))

    def test_number_cards_have_no_placement(self):
        script = _script(graphic={"type": "METRIC_CALLOUT", "title": "Lift", "value": "36 m"})
        self.assertEqual(labels.place(script, TIMELINE, _plan(("src_02", 0.0, 10.0))), {})


class OverlayTests(unittest.TestCase):
    def _thirds(self, placed):
        return [(event.style, event.start, event.end) for event in
                overlays.graphic_events(_script(), TIMELINE, 0, labels=placed) if event.style.startswith("Third")]

    def test_the_render_draws_each_label_where_it_was_placed(self):
        self.assertEqual(self._thirds(None), [("ThirdTitle", 0.4, 5.4)])
        moved = labels.place(_script(), TIMELINE, _plan(("src_02", 0.0, 3.0), ("src_01", 3.0, 7.0)))
        [(style, start, end)] = self._thirds(moved)
        self.assertEqual(style, "ThirdTitle")
        self.assertAlmostEqual(start, 3.4)
        self.assertAlmostEqual(end, 8.4)
        held = labels.place(_script(), TIMELINE, _plan(("src_02", 0.0, 10.0)))
        self.assertEqual(self._thirds(held), [])

    def test_the_editors_layers_follow_the_full_renders_rule(self):
        plan = _plan(("src_02", 0.0, 10.0))
        thirds = [event.text for event in edit_layers.graphic_events(_script(), TIMELINE, plan, rule=labels.RULE)
                  if event.style.startswith("Third")]
        self.assertEqual(thirds, [])
        # A full render made before the rule drew it.
        before = [event.text for event in edit_layers.graphic_events(_script(), TIMELINE, plan, rule=None)
                  if event.style.startswith("Third")]
        self.assertEqual(before, ["Niederfinow ship lift"])


class PlanTests(unittest.TestCase):
    def _sources(self):
        # The cited source: its cited shot, a banned stretch around it, and soft footage after.
        cited = matcher.Source("src_01", 60.0, _cuts(60, 5) + (11.0,), banned=((5.0, 11.0),), soft=((11.0, 60.0),))
        other = matcher.Source("src_02", 60.0, _cuts(60, 5))
        return cited, other

    def _scene(self, label=()):
        return matcher.Scene("sc_001", 0.0, 12.0, (matcher.Ref("src_01", 0.0, 4.5),), label=label)

    def test_cited_footage_fills_the_labels_window_before_another_source(self):
        cited, other = self._sources()
        plain = _flat(matcher.plan([self._scene()], [cited, other]))
        self.assertEqual([p.source_id for p in plain][:2], ["src_01", "src_02"], plain)
        labelled = _flat(matcher.plan([self._scene((0.4, 5.4))], [cited, other]))
        self.assertEqual([p.source_id for p in labelled][:2], ["src_01", "src_01"], labelled)
        self.assertIn("soft", labelled[1].flags)
        # Past the label's window the plan is free again.
        self.assertTrue(all(p.at >= 5.4 - matcher.LABEL_SLACK for p in labelled[2:]))

    def test_with_nothing_cited_left_the_plan_still_fills_the_window(self):
        short = matcher.Source("src_01", 3.0, ())
        other = matcher.Source("src_02", 60.0, _cuts(60, 5))
        scene = matcher.Scene("sc_001", 0.0, 8.0, (matcher.Ref("src_01", 0.0, 3.0),), label=(0.4, 5.4))
        pieces = _flat(matcher.plan([scene], [short, other]))
        self.assertEqual([p.source_id for p in pieces][:2], ["src_01", "src_02"])

    def test_repair_under_a_label_takes_cited_footage_first(self):
        cited = matcher.Source("src_01", 60.0, _cuts(60, 5))
        other = matcher.Source("src_02", 60.0, _cuts(60, 5))
        scene = matcher.Scene("sc_001", 0.0, 10.0, (matcher.Ref("src_01", 0.0, 4.5),), label=(0.4, 5.4))
        placed = [("sc_001", 0, matcher.Slice("src_01", 0.0, 4.5, 0.0, matcher.CITED)),
                  ("sc_001", 1, matcher.Slice("src_02", 20.0, 25.5, 4.5, matcher.ANY_SOURCE))]
        new = matcher.repair([scene], [cited, other], placed, [("sc_001", 0)])[("sc_001", 0)]
        self.assertIsNotNone(new)
        self.assertEqual(new.source_id, "src_01")

    def test_an_off_topic_stretch_is_never_shown_even_by_the_rescue(self):
        mixed = matcher.Source("src_01", 30.0, _cuts(30, 5), off=((0.0, 20.0),))
        scene = matcher.Scene("sc_001", 0.0, 8.0, (matcher.Ref("src_01", 0.0, 10.0),))
        pieces = _flat(matcher.plan([scene], [mixed]))
        self.assertTrue(pieces and all(p.start >= 20.0 for p in pieces), pieces)
        alone = matcher.Source("src_01", 10.0, (), off=((0.0, 10.0),))
        with self.assertRaises(ValueError):
            matcher.plan([scene], [alone])


class ProjectTests(unittest.TestCase):
    def _run(self, folder: str, plan: dict) -> Path:
        run = Path(folder)
        write_json(script_path(run), _script())
        write_json(run / "master_audio_timeline.json", TIMELINE)
        (run / "documentary.mp4").write_bytes(b"")
        work_dir(run).mkdir(parents=True, exist_ok=True)
        return run

    def test_the_planner_learns_each_labels_window_after_the_cold_open(self):
        scenes = [matcher.Scene("sc_001", 0.0, 10.0, ())]
        self.assertEqual(visual.with_labels(scenes, _script(), TIMELINE, None)[0].label, (0.4, 5.4))
        self.assertEqual(visual.with_labels(scenes, _script(), TIMELINE, {"length": 2.0})[0].label, (2.4, 7.4))
        no_label = _script(graphic={"type": "METRIC_CALLOUT", "title": "x", "value": "1"})
        self.assertEqual(visual.with_labels(scenes, no_label, TIMELINE, None)[0].label, ())

    def test_check_film_reports_what_the_render_drew(self):
        plan = _plan(("src_02", 0.0, 3.0), ("src_01", 3.0, 7.0))
        with TemporaryDirectory() as folder:
            run = self._run(folder, plan)
            film = run / "documentary.mp4"
            # A render made before the rule: the label stood over src_02.
            before = clean_tools.film_labels(run, film, plan, [])
            self.assertIsNone(before["rule"])
            self.assertEqual([item["kind"] for item in before["findings"]], ["over_other"])
            self.assertEqual(before["findings"][0]["other_sources"], ["src_02"])
            # A render by this rule moved it onto src_01.
            write_json(work_dir(run) / "render" / "status.json", {"state": "COMPLETED", "label_rule": labels.RULE})
            after = clean_tools.film_labels(run, film, plan, [])
            self.assertEqual(after["rule"], labels.RULE)
            self.assertEqual(after["findings"], [])
            self.assertEqual([item["status"] for item in after["placements"]], ["moved"])
            # Held: reported.
            held = clean_tools.film_labels(run, film, _plan(("src_02", 0.0, 10.0)), [])
            self.assertEqual([item["kind"] for item in held["findings"]], ["held"])

    def test_check_film_lists_slices_showing_an_off_topic_stretch(self):
        plan = _plan(("src_01", 0.0, 10.0))
        with TemporaryDirectory() as folder:
            run = self._run(folder, plan)
            write_json(work_dir(run) / visual.SHOT_SIZES, {"schema_version": 1, "sources": {},
                                                           "marks": {"src_01": [[2.0, 4.0, "off_topic"]]}})
            found = clean_tools.film_labels(run, run / "documentary.mp4", plan, [])
            self.assertEqual([(item["scene_id"], item["source_id"]) for item in found["off_topic"]], [("sc_001", "src_01")])
            self.assertEqual(visual.load_shot_marks(run)["src_01"], [[2.0, 4.0, "off_topic"]])

    def test_a_kept_render_carries_its_label_rule(self):
        with TemporaryDirectory() as folder:
            run = self._run(folder, _plan(("src_01", 0.0, 10.0)))
            saved = clean_tools.save_render(run, "final", {"duration": 10.0, "label_rule": labels.RULE})
            receipt = json.loads(Path(saved["video"]).with_suffix(".json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["label_rule"], labels.RULE)
            self.assertEqual(clean_tools.label_rule_of(run, Path(saved["video"])), labels.RULE)


class ServerTests(unittest.TestCase):
    def test_the_tools_offer_the_labels_check_and_the_off_topic_mark(self):
        tools = {tool["name"]: tool for tool in server.TOOLS}
        checks = tools["check_film"]["inputSchema"]["properties"]["checks"]["items"]["enum"]
        self.assertIn("labels", checks)
        marks = tools["set_shot_sizes"]["inputSchema"]["properties"]["marks"]["items"]["properties"]["mark"]["enum"]
        self.assertIn("off_topic", marks)
        self.assertEqual(server.SHOT_MARKS, matcher.MARKS)
        self.assertIn("lower_third", tools["inspect_timeline_state"]["description"])


if __name__ == "__main__":
    unittest.main()
