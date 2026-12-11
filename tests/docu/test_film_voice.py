"""#1281: a documentary is narrated with its project's own profile voice, never just the app's active one, and never
with a voice that does not speak the film's language (DE 06–10 were narrated by the English profile's Warren)."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engine.dubflow.docu import filmvoice, mcp_tools
from engine.dubflow.docu.project import set_language, write_json
from engine.dubflow.mcp import profiles

WARREN = {"provider": "elevenlabs", "voice_id": "7QN34D2r3hCNwbOYIeK0", "voice_name": "Warren - Effortless and Cool",
          "model_id": "eleven_v4", "language_code": "en"}
GUNTHER = {"provider": "elevenlabs", "voice_id": "dCnu06FiOZma2KVNUoPZ", "voice_name": "Günther Ferstl",
           "model_id": "eleven_v4", "language_code": "de"}
MULTI = {"provider": "elevenlabs", "voice_id": "multi0000000000000001", "voice_name": "Multi", "model_id": "eleven_multilingual_v2"}
ENGLISH = ("The canyon walls were unstable, and the engineers knew that the river would not wait. This is the story of "
           "how they built it, and of the men who were there when the water came. It was the largest dam of its time, "
           "and these are the numbers that made it.")
GERMAN = ("Die Wände der Schlucht waren instabil, und die Ingenieure wussten, dass der Fluss nicht warten würde. Das ist "
          "die Geschichte, wie sie den Damm bauten, und von den Männern, die dabei waren, als das Wasser kam. Er war der "
          "größte Damm seiner Zeit, und dies sind die Zahlen, die ihn möglich machten.")


def script_of(text: str) -> dict:
    return {"chapters": [{"chapter_type": "HOOK", "scenes": [{"scene_id": "sc_001", "narration_text": text}]}]}


class RuleTests(unittest.TestCase):
    def test_the_language_a_voice_speaks(self):
        self.assertEqual([filmvoice.speaks(voice) for voice in (WARREN, GUNTHER, MULTI, None)], ["en", "de", "", "en"])
        self.assertEqual((filmvoice.text_language(script_of(ENGLISH)), filmvoice.text_language(script_of(GERMAN))), ("en", "de"))
        self.assertIsNone(filmvoice.text_language(script_of("Engineers poured concrete.")), "too few words to tell")

    def test_an_english_voice_never_narrates_a_german_film(self):
        why = filmvoice.problem(WARREN, "de", script_of(GERMAN), profile="Mega Project")
        self.assertIn("Phim tiếng Đức", why)
        self.assertIn("Warren", why)
        self.assertIn("Mega Project", why)
        self.assertIsNone(filmvoice.problem(GUNTHER, "de", script_of(GERMAN)))
        self.assertIsNone(filmvoice.problem(MULTI, "de", script_of(GERMAN)), "Multilingual reads the text's own language")
        self.assertIn("Phim tiếng Đức", filmvoice.problem(None, "de"))

    def test_the_script_must_be_in_the_voices_language(self):
        self.assertIn("Kịch bản viết bằng tiếng Anh", filmvoice.problem(MULTI, "de", script_of(ENGLISH)))
        self.assertIn("Kịch bản viết bằng tiếng Đức", filmvoice.problem(WARREN, "en", script_of(GERMAN)))
        self.assertIn("Kịch bản viết bằng tiếng Đức", filmvoice.problem(None, "en", script_of(GERMAN)))
        self.assertIn("Kịch bản viết bằng tiếng Anh", filmvoice.problem(GUNTHER, "en", script_of(ENGLISH)))
        self.assertIsNone(filmvoice.problem(GUNTHER, "en", script_of(GERMAN)), "#1175: a German voice on an English project")
        self.assertIsNone(filmvoice.problem(WARREN, "en", script_of(ENGLISH)))

    def test_choosing_a_profile_asks_for_the_films_own_language(self):
        self.assertIsNone(filmvoice.unfit(GUNTHER, "de"))
        self.assertIsNone(filmvoice.unfit(MULTI, "en"))
        self.assertIn("phim là tiếng Anh", filmvoice.unfit(GUNTHER, "en", profile="DE"))
        self.assertIn("phim là tiếng Đức", filmvoice.unfit(None, "de"))


class ServerTests(unittest.TestCase):
    """The MCP tools with two profiles: the English one active, the German one the film's."""

    def setUp(self):
        from engine.dubflow.mcp.server import Server
        from test_docu import make_run
        self.temp = TemporaryDirectory()
        root = Path(self.temp.name).resolve()
        self.data = root / "data"
        app = root / "versions" / "9.9.9" / "app"
        app.mkdir(parents=True)
        self.install = mcp_tools.Install(app, root / "ffmpeg.exe", root / "ffprobe.exe", self.data / "models")
        on = {"dubbing": False, "documentary": True}
        self.german = profiles.create_profile(self.data, {"name": "Mega Project DE", "set": {
            "cloud_voice": {"settings": GUNTHER, "use": on, "key_choice": "auto"}}})["id"]
        self.english = profiles.create_profile(self.data, {"name": "Mega Project", "activate": True, "set": {
            "cloud_voice": {"settings": WARREN, "use": on, "key_choice": "auto"}}})["id"]
        self.run = make_run(root / "docu")
        set_language(self.run, "de")
        write_json(self.run / "documentary_script.json", script_of(GERMAN))
        self.server = Server(self.install, roots=lambda: [self.run.parent.parent], activity=False)

    def tearDown(self):
        self.temp.cleanup()

    def call(self, name, **args):
        reply = self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
        text = reply["result"]["content"][0]["text"]
        return reply["result"]["isError"], (text if reply["result"]["isError"] else json.loads(text))

    def inbox(self, made):
        return json.loads((self.data / "control" / "inbox" / f"{made['request']}.json").read_text(encoding="utf-8"))

    def test_a_german_film_is_not_narrated_by_the_active_english_voice(self):
        failed, why = self.call("narrate", project=str(self.run), voice="am_michael")
        self.assertTrue(failed)
        self.assertIn("Phim tiếng Đức nhưng giọng Warren", why)
        self.assertFalse(list((self.data / "control" / "inbox").glob("mcp-*.json")) if (self.data / "control" / "inbox").is_dir() else [])

    def test_the_projects_own_profile_reads_it_whichever_is_active(self):
        failed, made = self.call("narrate", project=str(self.run), voice="am_michael", profile="Mega Project DE")
        self.assertFalse(failed, made)
        request = self.inbox(made)
        self.assertEqual((request["kind"], request["voice_service"], request["profile"]), ("docu_narrate", "profile", self.german))
        self.assertEqual(made["film_voice"]["profile"], self.german)
        self.assertIn("Günther", made["film_voice"]["voice"])
        # The English profile is still the active one: the next narration keeps the project's own.
        self.assertEqual(profiles.resolve(profiles.profiles_dir(self.data), None)["id"], self.english)
        failed, again = self.call("narrate", project=str(self.run), voice="am_michael")
        self.assertFalse(failed, again)
        self.assertEqual(self.inbox(again)["profile"], self.german)
        self.assertEqual(filmvoice.load(self.run)["narrated"]["voice"]["voice_id"], GUNTHER["voice_id"])

    def test_set_film_language_binds_a_profile_that_speaks_it(self):
        failed, said = self.call("set_film_language", project=str(self.run), language="de")
        self.assertFalse(failed, said)
        self.assertIn("voice_warning", said, "the active profile's voice speaks English")
        failed, said = self.call("set_film_language", project=str(self.run), language="de", profile=self.german)
        self.assertFalse(failed, said)
        self.assertNotIn("voice_warning", said)
        self.assertEqual((said["film_voice"]["profile"], said["film_voice"]["speaks"]), (self.german, "de"))
        failed, said = self.call("set_film_language", project=str(self.run), language="de")
        self.assertEqual(said["film_voice"]["profile"], self.german, "kept: its voice speaks the language")
        failed, said = self.call("set_film_language", project=str(self.run), language="en")
        self.assertEqual(said["film_voice"]["profile"], self.english, "an English film takes the active English voice")
        failed, why = self.call("set_film_language", project=str(self.run), language="de", profile="Nobody")
        self.assertTrue(failed)
        self.assertEqual(json.loads((self.run / ".dubflow-work" / "spec.json").read_text(encoding="utf-8")).get("language"), None,
                         "an unknown profile changes nothing")

    def test_the_reports_name_the_voice_that_read_the_narration(self):
        self.call("set_film_language", project=str(self.run), language="de", profile=self.german)
        write_json(self.run / "master_audio_timeline.json", {"schema_version": 1, "voice_id": "Warren - Effortless and Cool (ElevenLabs)",
                                                             "producer": "vibi:abc", "duration": 10.0, "chapters": [], "scenes": []})
        write_json(self.run / ".dubflow-work" / "narration" / "vibi_voice.json", {**WARREN, "plan": {"choice": "auto", "service": "vibi"}})
        failed, state = self.call("inspect_timeline_state", project=str(self.run))
        self.assertFalse(failed, state)
        self.assertEqual((state["narration_voice"]["voice_id"], state["narration_voice"]["language"]), (WARREN["voice_id"], "en"))
        self.assertEqual(state["project_voice"]["voice"]["voice_id"], GUNTHER["voice_id"])
        self.assertEqual([item["kind"] for item in state["voice_findings"]], ["language", "profile"])
        write_json(self.run / ".dubflow-work" / "narration" / "vibi_voice.json", {**GUNTHER, "plan": {"choice": "auto"}})
        report = filmvoice.report(self.run, "de")
        self.assertEqual((report["voice_findings"], report["narration_voice"]["voice_name"]), ([], "Günther Ferstl"))


if __name__ == "__main__":
    unittest.main()
