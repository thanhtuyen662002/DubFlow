"""ADR-0064: what each source shows, for the scenes that do not cite it (``subject``)."""
from __future__ import annotations

import unittest

from engine.dubflow.docu import subject
from engine.dubflow.docu.subject import NEUTRAL, OFF, ON, SceneText

TOPIC = ("Engineering mystery documentary on Dalian Jinzhou Bay International Airport in Liaoning. "
         "Compare it with Kansai, which sinks every year.")


def _scenes() -> list[SceneText]:
    main = [SceneText(f"sc_{n:03d}", text, (), ("src_01", "src_02")) for n, text in enumerate([
        "Dalian is building the largest offshore airport on Earth.",
        "Trucks pour rock into the bay day and night.",
        "The seawall rises out of the cold water off Dalian.",
        "Engineers drive steel piles into the seabed.",
        "In winter the bay freezes and the crews keep working.",
        "The runway will open to the first flights in a few years."], 1)]
    kansai = [SceneText("sc_101", "Kansai airport in Osaka sank faster than anyone predicted.", (), ("src_07",)),
              SceneText("sc_102", "Kansai still sinks a few centimetres every year.", (), ("src_07", "src_01"))]
    # Cites the Kansai video for waves on a seawall without naming Kansai: that citation is wrong for this scene.
    borrowed = [SceneText("sc_103", "Storm waves gnaw at the seawalls of the new island.", ("seawall waves",), ("src_07",))]
    people = [SceneText("sc_104", "The chief engineer explains the plan.", ("interview with engineer",), ("src_02",))]
    return main + kansai + borrowed + people


TITLES = {"src_01": "在海上建一座机场有多难？直击大连新机场施工现场", "src_02": "耗资263亿 无人机航拍大连海上机场最新进展",
          "src_07": "关西机场是如何建造的，为什么会不断下沉", "src_09": "航拍世界第一高桥 北盘江大桥"}


class SubjectTests(unittest.TestCase):
    def test_names_are_mid_sentence_capitals_and_acronyms(self):
        vocabulary = subject.name_vocabulary(["The JUNO detector sits under Jiangmen.", "Dalian is cold. The Bay is wide.",
                                             "Engineers left Kansai. engineers stayed."])
        self.assertIn("juno", vocabulary)
        self.assertIn("jiangmen", vocabulary)
        self.assertIn("kansai", vocabulary)
        self.assertNotIn("bay", vocabulary, "generic place words are not names")
        self.assertNotIn("engineers", vocabulary, "also written in lower case")

    def test_another_subjects_footage_fills_only_scenes_that_name_it(self):
        found = subject.analyse(_scenes(), TITLES, topic=TOPIC)
        self.assertEqual(found.names["src_07"], frozenset({"kansai"}))
        self.assertEqual(found.names["src_01"], frozenset(), "the most cited source shows the main subject")
        self.assertIn("dalian", found.main_names)
        self.assertEqual(found.subject("sc_101", "src_07"), ON)
        self.assertEqual(found.subject("sc_103", "src_07"), OFF, "cites Kansai footage without naming Kansai")
        self.assertEqual(found.subject("sc_002", "src_07"), OFF)
        self.assertEqual(found.subject("sc_002", "src_01"), NEUTRAL)
        self.assertEqual(found.to_dict()["sources"], {"src_07": ["kansai"]})

    def test_the_main_subject_named_in_the_topic_is_never_another_source_s(self):
        scenes = _scenes() + [SceneText("sc_105", "Old Zhoushuizi airport in Dalian sits among houses.", (), ("src_06",)),
                              SceneText("sc_106", "Zhoushuizi has one runway hemmed in by Dalian's streets.", (), ("src_06",))]
        found = subject.analyse(scenes, {**TITLES, "src_06": "大连周水子机场"}, topic=TOPIC)
        self.assertNotIn("dalian", found.names["src_06"])

    def test_by_hand_wins_and_uncited_sources_stay_neutral(self):
        found = subject.analyse(_scenes(), TITLES, topic=TOPIC, hand={"src_09": ["Beipanjiang"], "src_07": []})
        self.assertEqual(found.subject("sc_002", "src_09"), OFF, "another bridge, named by hand")
        self.assertEqual(found.subject("sc_103", "src_07"), NEUTRAL, "made main footage by hand")
        plain = subject.analyse(_scenes(), TITLES, topic=TOPIC)
        self.assertEqual(plain.subject("sc_002", "src_09"), NEUTRAL, "nothing known about an uncited source")

    def test_similarity_and_people(self):
        found = subject.analyse(_scenes(), TITLES, topic=TOPIC)
        # The seawall scene's words are closer to the main sources' scenes than to anything about sinking.
        self.assertGreater(found.similarity.get(("sc_003", "src_01"), 0), 0)
        self.assertTrue(found.people["sc_104"])
        self.assertFalse(found.people["sc_001"])

    def test_from_script_reads_the_saved_script(self):
        script = {"chapters": [{"scenes": [
            {"scene_id": "sc_001", "narration_text": "Kansai sank.", "matched_source_refs": [{"source_id": "src_07", "start": 0, "end": 3}],
             "visual_search_tags": ["portrait of an engineer"]}]}]}
        found = subject.from_script(script, TITLES)
        self.assertTrue(found.people["sc_001"])
        self.assertEqual(found.main, ("src_07",))


if __name__ == "__main__":
    unittest.main()
