"""German documentaries (#1183, ADR-0069): a project's film language, the German brief and checks, numbers spoken as
German words and German captions. English projects read exactly as before."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import context, german, intake, narration, script, units
from engine.dubflow.docu.project import DocuError, captions_name, load_spec, set_language, spec_path, write_json
from engine.dubflow.mcp import activity
from engine.dubflow.mcp.server import TOOLS, Server
from engine.dubflow.docu import mcp_tools

from test_docu import make_run

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")
RATE = 24_000


class FakeVoice:
    """Speaks every character as 10 ms of a quiet tone."""

    sample_rate = RATE

    def __init__(self):
        self.spoken: list[str] = []

    def speak(self, text):
        self.spoken.append(text)
        return [0.2 * math.sin(i / 7) for i in range(len(text) * RATE // 100)]

    def close(self):
        pass


def german_draft() -> dict:
    return {"project_title": "Der Damm", "target_Coordinates_3D": None, "chapters": [
        {"chapter_type": "HOOK", "scenes": [{
            "narration_text": "Die Staumauer ist 289 Meter hoch, fast zweimal der Kölner Dom. Sie kostete rund 4,1 Milliarden Euro.",
            "matched_source_refs": [{"source_id": "src_01", "start": 0, "end": 4.2}]}]},
        {"chapter_type": "PROBLEM", "scenes": [{
            "narration_text": "Die Arbeiter gossen 800 Millionen Kubikfuß Beton, und 1.200 Lastwagen fuhren täglich.",
            "matched_source_refs": [{"source_id": "src_01", "start": 0, "end": 4.2}]}]},
        {"chapter_type": "ENGINEERING_SOLUTION", "scenes": [{
            "narration_text": "The canyon walls were unstable and nobody knew why at all.",
            "matched_source_refs": [{"source_id": "src_02", "start": 8, "end": 9}]}]},
        {"chapter_type": "CRITICAL_EVALUATION", "scenes": [{
            "narration_text": "Am 3. Oktober 2021 lief die erste Turbine. Ob sich das für 3000 Arbeiter gelohnt hat?",
            "matched_source_refs": [{"source_id": "src_02", "start": 8, "end": 9}]}]},
    ]}


class ProjectLanguageTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.run = make_run(Path(self.temp.name))

    def tearDown(self):
        self.temp.cleanup()

    def test_a_spec_without_language_is_english_and_switches_both_ways(self):
        self.assertEqual(load_spec(spec_path(self.run)).language, "en")
        self.assertEqual(set_language(self.run, "de"), {"language": "de", "before": "en", "captions": "captions_de.srt"})
        self.assertEqual(load_spec(spec_path(self.run)).language, "de")
        self.assertEqual(json.loads(spec_path(self.run).read_text(encoding="utf-8"))["language"], "de")
        # Back to English drops the key, so an earlier version still reads the spec.
        self.assertEqual(set_language(self.run, "en")["before"], "de")
        self.assertNotIn("language", json.loads(spec_path(self.run).read_text(encoding="utf-8")))
        for bad in ("fr", "", None, 1, "DE"):
            with self.subTest(bad), self.assertRaises(DocuError):
                set_language(self.run, bad)
        self.assertEqual(captions_name("de"), "captions_de.srt")
        self.assertEqual(captions_name("xx"), "captions_en.srt")

    def test_an_unknown_language_in_the_spec_is_refused(self):
        raw = json.loads(spec_path(self.run).read_text(encoding="utf-8"))
        raw["language"] = "fr"
        write_json(spec_path(self.run), raw)
        with self.assertRaises(DocuError):
            load_spec(spec_path(self.run))


class BriefAndCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.run = make_run(Path(self.temp.name))
        context.build_all(self.run, load_spec(spec_path(self.run)), lambda path: 20_000 if path.name == "a.mp4" else 9_000)

    def tearDown(self):
        self.temp.cleanup()

    def test_the_english_brief_is_unchanged(self):
        brief = intake.script_brief(self.run)
        self.assertNotIn("language", brief["project"])
        self.assertEqual(brief["rules"], intake.RULES)
        self.assertEqual([chapter["word_budget"] for chapter in brief["chapters"]], [116, 330, 825, 380])
        self.assertIn("800万立方米 = 282.5 million cubic feet", brief["quantity_facts"])

    def test_the_german_brief(self):
        set_language(self.run, "de")
        brief = intake.script_brief(self.run)
        self.assertEqual(brief["project"]["language"], "de")
        self.assertEqual(brief["rules"], intake.RULES_DE)
        self.assertIn("DACH", brief["rules"])
        self.assertEqual(brief["story_rules"], list(intake.STORY_RULES_DE))
        # 11 minutes at 122 words a minute.
        self.assertEqual([chapter["word_budget"] for chapter in brief["chapters"]], [94, 268, 671, 309])
        self.assertEqual(brief["chapters"][0]["purpose"], intake.PURPOSE_DE["HOOK"])
        facts = brief["quantity_facts"]
        self.assertIn("800万立方米 = 8 Millionen Kubikmeter", facts)
        self.assertIn("340亿元 = 4,146 Milliarden Euro (1 € ≈ 8,2 Yuan, Stand 2026-12)", facts)
        self.assertIn("289米 = 289 Meter", facts)
        self.assertIn("Kölner Doms", facts)
        self.assertNotIn("feet", facts)

    def test_the_cli_brief_is_the_mcp_brief(self):
        # #1185: the page's AI writes from the same brief MCP's get_script_brief gives Claude.
        from contextlib import redirect_stdout
        import io

        from engine.dubflow.docu import __main__ as cli
        for language in ("en", "de"):
            set_language(self.run, language)
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(cli.main(["brief", "--run-dir", str(self.run)]), 0)
            printed = json.loads(out.getvalue().splitlines()[-1])
            self.assertEqual(printed["state"], "COMPLETED")
            self.assertEqual(printed["brief"], json.loads(json.dumps(intake.script_brief(self.run), ensure_ascii=False)))
            self.assertEqual(printed["brief"]["project"].get("language", "en"), language)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(["brief", "--run-dir", str(Path(self.temp.name) / "missing")]), 1)
        self.assertEqual(json.loads(out.getvalue().splitlines()[-1])["state"], "FAILED")

    def test_german_checks(self):
        set_language(self.run, "de")
        saved = intake.save_script(self.run, german_draft())
        notes = {item["scene_id"]: item["notes"] for item in saved["needs_review"]}
        # 289 Meter, 4,1 Milliarden Euro, the ordinal "3." and the year 2021 are vouched for by the source or not numbers.
        self.assertNotIn("sc_001", notes)
        self.assertNotIn("sc_004", notes)
        self.assertIn("Số liệu “800 Millionen Kubikfuß” không thấy trong nguồn hay bảng quy đổi; hãy kiểm tra", notes["sc_002"])
        self.assertIn("Số liệu “1.200” không thấy trong nguồn hay bảng quy đổi; hãy kiểm tra", notes["sc_002"])
        self.assertIn("Còn đơn vị Mỹ (Kubikfuß); khán giả Đức dùng mét, km, kg, tấn và °C", notes["sc_002"])
        # English is plain Latin letters too: its function words give it away.
        self.assertEqual(notes["sc_003"], ["Lời đọc không phải tiếng Đức; hãy viết lại cảnh này bằng tiếng Đức"])

    def test_german_cliches_and_signposts(self):
        self.assertEqual(script.cliches("Ein Meisterwerk der Ingenieurskunst. Tauchen wir ein!", "de"),
                         ["meisterwerk der ingenieurskunst", "tauchen wir ein"])
        self.assertEqual(script.cliches("Ein Meisterwerk der Ingenieurskunst.", "en"), [])
        stripped = script.strip_signposts("Das Fazit: der Damm hält. Unterm Strich – über ihn wird gestritten.", "de")
        self.assertEqual(script._capitalise(stripped), "Der Damm hält. Über ihn wird gestritten.")
        self.assertTrue(script.looks_english("The canyon walls were unstable and nobody knew why at all."))
        self.assertFalse(script.looks_english("Das One World Trade Center fände darunter Platz, und die Brücke ist das Ziel."))
        self.assertFalse(script.looks_english("Saudi-Arabien baut The Line: eine Stadt von 170 Kilometern Länge in der Wüste."))


class GermanUnitTests(unittest.TestCase):
    def test_extract_reads_german_numbers(self):
        found = units.extract_de("Die Mauer ist 289 Meter hoch und kostete 2,8 Mrd. € – rund 3,6-mal der Kölner Dom, "
                                 "etwa 40 Fußballfelder, bei -10 °C.")
        self.assertEqual([(item.text, item.dimension) for item in found], [
            ("289 Meter", "length"), ("2,8 Mrd. €", "money"), ("3,6-mal", "ratio"), ("40 Fußballfelder", "count"),
            ("10 °C", "temperature")])
        self.assertEqual(found[3].benchmark, "fussballfeld")
        self.assertEqual(found[4].value, -10.0)
        self.assertTrue(found[1].from_cny)  # euros are compared in dollars, like a converted yuan figure
        self.assertAlmostEqual(found[1].value, 2.8e9 / units.EUR_PER_USD, delta=1e3)
        # Ordinals and decades are not quantities.
        self.assertEqual(units.extract_de("Am 3. Oktober, in den 1990er-Jahren."), [])

    def test_comparisons_and_us_units(self):
        height = units.extract_de("Die Mauer ist 565 Meter hoch.")[0]
        self.assertEqual(units.comparisons_de(height), ["etwa 3,6-mal die Höhe des Kölner Doms",
                                                        "etwa 5,4-mal die Länge eines Fußballfelds"])
        fact = units.describe(height, "de")
        self.assertEqual(fact["metric"], "565 Meter")
        self.assertEqual(units.us_units("Die Brücke ist 2.000 Fuß lang und wiegt 5 Millionen Pfund."), ["Fuß", "Pfund"])
        self.assertEqual(units.us_units("Der Fußballplatz und das Pfundsangebot."), [])

    def test_unverified_in_german(self):
        sources = units.extract("坝高565米，总投资23亿元")
        text = "Die Mauer ist 565 Meter hoch, 3,6-mal der Kölner Dom, und kostete 280 Millionen Euro. 1.200 Arbeiter bauten sie."
        self.assertEqual(units.unverified(text, sources, language="de"), ["1.200"])
        self.assertEqual(units.unverified(text, sources, ["1.200"], language="de"), [])

    def test_yuan_in_euros(self):
        fact = units.describe(units.extract("总投资23亿元")[0], "de")
        self.assertEqual(fact["metric"], "280,5 Millionen Euro (1 € ≈ 8,2 Yuan, Stand 2026-12)")


class SpokenTests(unittest.TestCase):
    def test_numbers_as_words(self):
        cases = {
            "2,8 Mrd. €": "zwei Komma acht Milliarden Euro",
            "39,3 Mrd. m³": "neununddreißig Komma drei Milliarden Kubikmeter",
            "-10 °C": "minus zehn Grad Celsius",
            "1 Brücke": "eine Brücke",
            "Am 3. Oktober 2021": "Am dritten Oktober zweitausendeinundzwanzig",
            "1.200 Arbeiter": "eintausendzweihundert Arbeiter",
            "24-stöckige Türme": "vierundzwanzigstöckige Türme",
            "in den 1990er-Jahren": "in den neunzehnhundertneunziger Jahren",
            "3–5 Jahre": "drei bis fünf Jahre",
            "58 %": "achtundfünfzig Prozent",
        }
        for text, said in cases.items():
            with self.subTest(text):
                self.assertEqual(german.spoken(text), said)
        self.assertEqual(german.cardinal(1_000_000), "eine Million")
        self.assertEqual(german.ordinal(21), "einundzwanzigsten")
        self.assertEqual(german.figure(3200), "3.200")
        self.assertEqual(german.big(2.8e9), "2,8 Milliarden")


class NarrationTests(unittest.TestCase):
    def test_german_sentences_keep_abbreviations_and_ordinals(self):
        self.assertEqual(narration.sentences("Am 3. Oktober 2021 kam z. B. Dr. Müller. Das kostete 2,8 Mrd. Euro! Warum?", "de"),
                         ["Am 3. Oktober 2021 kam z. B. Dr. Müller.", "Das kostete 2,8 Mrd. Euro!", "Warum?"])

    def test_plan_speaks_german_numbers_and_leaves_english_alone(self):
        value = {"chapters": [{"chapter_type": "HOOK", "scenes": [{
            "scene_id": "sc_001", "narration_text": "Am 3. Oktober 2021 lief die erste Turbine. Sie kostete 2,8 Mrd. €."}]}]}
        pieces = narration.plan(value, script.film_language("de"), "de")
        self.assertEqual([(piece.text, piece.said) for piece in pieces], [
            ("Am 3. Oktober 2021 lief die erste Turbine.", "Am dritten Oktober zweitausendeinundzwanzig lief die erste Turbine."),
            ("Sie kostete 2,8 Mrd. €.", "Sie kostete zwei Komma acht Milliarden Euro.")])
        english = narration.plan({"chapters": [{"chapter_type": "HOOK", "scenes": [{
            "scene_id": "sc_001", "narration_text": "It cost $4.8 billion. Dr. Lee agreed."}]}]})
        self.assertEqual([(piece.spoken, piece.said) for piece in english],
                         [("", "It cost $4.8 billion."), ("", "Dr. Lee agreed.")])
        with self.assertRaises(DocuError):
            narration.plan({"chapters": [{"chapter_type": "HOOK", "scenes": [{
                "scene_id": "sc_001", "narration_text": "坝高289米"}]}]}, script.film_language("de"), "de")

    def test_german_captions_do_not_end_a_line_on_a_weak_word(self):
        text = ("Die Staumauer ist 289 Meter hoch und damit fast zweimal so hoch wie der Kölner Dom in der Stadt am Rhein, "
                "sagt der Ingenieur.")
        srt = narration.captions([{"sentences": [{"text": text, "start": 0.0, "end": 8.0}]}], "de")
        lines = [line for block in srt.strip().split("\n\n") for line in block.splitlines()[2:]]
        self.assertEqual(" ".join(lines), text)
        self.assertTrue(all(len(line) <= narration.CAPTION_LINE + 8 for line in lines), lines)
        for line in lines[:-1]:
            self.assertFalse(german.weak(line.rsplit(" ", 1)[-1]), line)

    @unittest.skipUnless(FFMPEG, "ffmpeg not available")
    def test_a_german_film_writes_german_captions_and_speaks_words(self):
        with TemporaryDirectory() as temp:
            run_dir = Path(temp) / "run"
            run_dir.mkdir()
            voice = FakeVoice()
            value = {"chapters": [{"chapter_type": "HOOK", "scenes": [{
                "scene_id": "sc_001", "narration_text": "Die Mauer ist 289 Meter hoch. Sie kostete 2,8 Mrd. €."}]}]}
            result = narration.run(run_dir, value, speaker=lambda _report: voice, voice_id="de_voice", speed=1.0,
                                   ffmpeg=Path(FFMPEG), language=script.film_language("de"), film="de")
            self.assertEqual(result["state"], "COMPLETED", result)
            self.assertEqual(voice.spoken, ["Die Mauer ist zweihundertneunundachtzig Meter hoch.",
                                            "Sie kostete zwei Komma acht Milliarden Euro."])
            captions = (run_dir / "captions_de.srt").read_text(encoding="utf-8")
            self.assertIn("289 Meter", captions)  # the captions show the figures, the voice says the words
            self.assertFalse((run_dir / "captions_en.srt").exists())

    def test_kokoro_refuses_a_german_film(self):
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            set_language(run, "de")
            with self.assertRaises(DocuError) as caught:
                intake.narrate(run, app_root=Path(temp), model_root=Path(temp), ffmpeg=Path("ffmpeg"), voice="am_michael")
            self.assertIn("giọng đọc đám mây", caught.exception.message)


class McpTests(unittest.TestCase):
    def test_create_project_takes_a_language_and_set_film_language_switches_it(self):
        create = next(tool for tool in TOOLS if tool["name"] == "create_project")
        self.assertEqual(create["inputSchema"]["properties"]["language"]["enum"], ["en", "de"])
        switch = next(tool for tool in TOOLS if tool["name"] == "set_film_language")
        self.assertEqual(switch["inputSchema"]["required"], ["project", "language"])
        self.assertEqual(activity.label("set_film_language", {"language": "de"}), "Đổi ngôn ngữ phim sang tiếng Đức")
        with TemporaryDirectory() as temp:
            run = make_run(Path(temp))
            server = Server(mcp_tools.Install(Path(temp), Path("ffmpeg"), Path("ffprobe"), Path(temp)),
                            roots=lambda: [run.parent.parent], activity=False)
            reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "set_film_language", "arguments": {"project": str(run), "language": "de"}}})["result"]
            self.assertFalse(reply["isError"], reply)
            self.assertEqual(json.loads(reply["content"][0]["text"])["captions"], "captions_de.srt")
            self.assertEqual(load_spec(spec_path(run)).language, "de")
            reply = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                "name": "set_film_language", "arguments": {"project": str(run), "language": "fr"}}})
            self.assertTrue(reply.get("error") or reply["result"]["isError"])
            self.assertEqual(load_spec(spec_path(run)).language, "de")


if __name__ == "__main__":
    unittest.main()
