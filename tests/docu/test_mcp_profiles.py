"""MCP settings profiles (#1044, ADR-0061): the same store as the app's profiles.rs, with full access to every setting."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import unittest

from engine.dubflow.docu.project import DocuError
from engine.dubflow.mcp import dubbing, profiles

REPO = Path(__file__).resolve().parents[2]


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.data = Path(self.temp.name)
        self.folder = profiles.profiles_dir(self.data)
        self.folder.mkdir(parents=True)
        # What the app's first start writes (profiles.rs boot_in): the settings already on the computer.
        self.main = {"schema_version": 1, "id": "p-0000000a", "name": "Hồ sơ chính", "note": "", "created_at": 1, "updated_at": 1,
                     "revision": 3, "updated_by": "app",
                     "settings": {"dubflow.accent.v1": "teal", "dubflow.autoStart.v1": "1", "dubflow.custom.thing": "x"}}
        self.write(self.main)
        (self.folder / "index.json").write_text(json.dumps({"schema_version": 1, "active": "p-0000000a", "order": ["p-0000000a"]}),
                                                encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def write(self, profile):
        (self.folder / f"{profile['id']}.json").write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")

    def stored(self, profile_id):
        return json.loads((self.folder / f"{profile_id}.json").read_text(encoding="utf-8"))

    def call(self, tool, **args):
        return profiles.call(tool, args, data_root=self.data)

    def test_list_and_get_decode_every_setting(self):
        listed = self.call("list_profiles")
        self.assertEqual(listed["active"], "p-0000000a")
        self.assertEqual([item["name"] for item in listed["profiles"]], ["Hồ sơ chính"])
        got = self.call("get_profile")
        self.assertEqual(got["settings"]["accent"], "teal")
        self.assertIs(got["settings"]["auto_start"], True)
        self.assertIs(got["settings"]["remember_defaults"], True, "absent: on")
        self.assertIsNone(got["settings"]["output_folder"])
        self.assertIn("subtitle_style", got["using_default"])
        self.assertEqual(got["other_keys"], {"dubflow.custom.thing": "x"})
        self.assertEqual(self.call("get_profile", profile="hồ SƠ chính")["id"], "p-0000000a", "by name, any case")
        with self.assertRaises(DocuError):
            self.call("get_profile", profile="Kênh khác")

    def test_update_checks_values_and_bumps_the_revision(self):
        style = {"font": "Segoe UI", "size": 1.2, "primary": "#FFFF00", "outline": "#000000", "box": None, "box_opacity": 0.6,
                 "outline_width": 3, "bold": True, "align": "bottom"}
        changed = self.call("update_profile_settings",
                            set={"subtitle_style": style, "output_folder": "D:\\Kenh A\\Ket qua", "auto_start": False,
                                 "remember_defaults": False, "ai_translation": "on",
                                 "dubbing_defaults": {"dubbing": True, "burnIn": False, "voiceId": "vi-a", "mastering": "balanced"}},
                            reset=["accent"], raw={"dubflow.defaults.v1": None})
        self.assertEqual(changed["revision"], 4)
        settings = self.stored("p-0000000a")["settings"]
        self.assertEqual(json.loads(settings["dubflow.subtitleStyle.v1"]), style)
        self.assertEqual(settings["dubflow.outputRoot.v1"], "D:\\Kenh A\\Ket qua")
        self.assertNotIn("dubflow.autoStart.v1", settings, "auto start off: the key is absent, as the app stores it")
        self.assertEqual(settings["dubflow.rememberDefaults.v1"], "0")
        self.assertNotIn("dubflow.accent.v1", settings)
        self.assertEqual(settings["dubflow.aiContext.v1"], "on")
        self.assertEqual(self.stored("p-0000000a")["updated_by"], "mcp")
        for bad, words in (({"subtitle_style": {**style, "font": "Comic Sans"}}, "subtitle_style.font"),
                           ({"subtitle_style": {**style, "size": 5}}, "lớn nhất"),
                           ({"cover_style": {"mode": "stretch", "strip_px": 40}}, "cover_style.strip_px"),
                           ({"dubbing_defaults": {"dubbing": True}}, "thiếu burnIn"),
                           ({"output_folder": "Ket qua"}, "đường dẫn"),
                           ({"cloud_voice": {"settings": {"provider": "openai", "voice_id": "x"}, "use": {"dubbing": True, "documentary": False}}},
                            "cloud_voice"),
                           ({"ai_options": {"nobody": {"model": "x"}}}, "ai_options"),
                           ({"nope": 1}, "describe_settings")):
            with self.subTest(bad=bad), self.assertRaises(DocuError) as caught:
                self.call("update_profile_settings", set=bad)
            self.assertIn(words, str(caught.exception))
        with self.assertRaises(DocuError):
            self.call("update_profile_settings", raw={"dubflow.queue.v2": "[]"})
        with self.assertRaises(DocuError):
            self.call("update_profile_settings")
        self.assertEqual(self.stored("p-0000000a")["revision"], 4, "a refused change writes nothing")

    def test_a_change_the_app_made_meanwhile_is_kept(self):
        real_changes = profiles._changes
        runs = []

        def racing(*args):
            change = real_changes(*args)

            def run(settings):
                runs.append(dict(settings))
                if len(runs) == 1:  # the app saves between the tool's read and its write
                    self.write({**self.main, "revision": 4, "settings": {**self.main["settings"], "dubflow.accent.v1": "red"}})
                return change(settings)
            return run
        profiles._changes = racing
        try:
            self.call("update_profile_settings", set={"auto_start": False})
        finally:
            profiles._changes = real_changes
        self.assertEqual(len(runs), 2, "read again after the app's save")
        stored = self.stored("p-0000000a")
        self.assertEqual(stored["revision"], 5)
        self.assertEqual(stored["settings"]["dubflow.accent.v1"], "red", "the app's change survives")
        self.assertNotIn("dubflow.autoStart.v1", stored["settings"])

    def test_create_copy_rename_activate_delete(self):
        made = self.call("create_profile", name="  Kênh  Du lịch ", note="16:9, giọng nữ", copy_from="p-0000000a",
                         set={"accent": "orange"})
        self.assertRegex(made["id"], profiles.PROFILE_ID)
        self.assertEqual(made["name"], "Kênh Du lịch")
        self.assertFalse(made["active"])
        self.assertEqual(self.stored(made["id"])["settings"]["dubflow.autoStart.v1"], "1", "copied")
        self.assertEqual(self.stored(made["id"])["settings"]["dubflow.accent.v1"], "orange")
        blank = self.call("create_profile", name="Trống", activate=True)
        self.assertEqual(self.stored(blank["id"])["settings"], {})
        self.assertEqual(self.call("list_profiles")["active"], blank["id"])
        with self.assertRaises(DocuError):
            self.call("create_profile", name="kênh du LỊCH")
        renamed = self.call("rename_profile", profile=made["id"], name="Kênh Ẩm thực")
        self.assertEqual((renamed["name"], self.stored(made["id"])["note"]), ("Kênh Ẩm thực", "16:9, giọng nữ"))
        with self.assertRaises(DocuError):
            self.call("delete_profile", profile="Trống")
        self.call("set_active_profile", profile="Kênh Ẩm thực")
        self.assertEqual(json.loads((self.folder / "index.json").read_text(encoding="utf-8"))["active"], made["id"])
        gone = self.call("delete_profile", profile="Trống")
        self.assertEqual(gone["deleted"], blank["id"])
        self.assertEqual(len(list((self.folder / "deleted").iterdir())), 1)
        self.assertEqual([item["name"] for item in self.call("list_profiles")["profiles"]], ["Hồ sơ chính", "Kênh Ẩm thực"])

    def test_queue_dubbing_job_carries_the_profile(self):
        video = self.data / "clip.mp4"
        video.write_bytes(b"\x00")
        made = dubbing.queue_dubbing_job({"video": str(video), "profile": "Hồ sơ chính"}, data_root=self.data, voices=lambda: [],
                                         now=lambda: 1_795_000_000.0, token=lambda: "a1b2c3d4")
        request = json.loads((self.data / "control" / "inbox" / f"{made['id']}.json").read_text(encoding="utf-8"))
        self.assertEqual(request["profile"], "p-0000000a")
        self.assertEqual(made["profile"], "Hồ sơ chính")
        with self.assertRaises(DocuError):
            dubbing.queue_dubbing_job({"video": str(video), "profile": "Không có"}, data_root=self.data, voices=lambda: [])

    def test_the_note_is_the_projects_memory_of_any_length(self):
        """A note is how the channel's videos are made: many pages, read whole, appended to by the agent (not 300 characters)."""
        playbook = "Bước 1:\tcắt mở đầu 3 giây, giọng nữ miền Bắc, phụ đề vàng viền đen.\r\n" * 4000
        made = self.call("create_profile", name="Kênh Du lịch", note=playbook)
        stored = self.stored(made["id"])["note"]
        self.assertGreater(len(stored), 200_000)
        self.assertNotIn("\r", stored, "line ends become \\n")
        self.assertIn("\t", stored, "tabs are kept")
        whole = self.call("get_profile", profile="Kênh Du lịch")
        self.assertEqual(whole["note"], stored, "get_profile gives the whole note")
        listed = next(item for item in self.call("list_profiles")["profiles"] if item["id"] == made["id"])
        self.assertEqual(listed["note_chars"], len(stored))
        self.assertLessEqual(len(listed["note"]), profiles.NOTE_PREVIEW + 1, "the list shows only its start")
        self.assertTrue(listed["note"].endswith("…"))
        # The agent adds a lesson, then the app's settings save meanwhile is kept and the revision is untouched.
        before = self.stored(made["id"])
        self.write({**before, "settings": {"dubflow.accent.v1": "red"}, "revision": before["revision"] + 1})
        added = self.call("update_profile_note", profile=made["id"], append="Lưu ý: không dùng nhạc có lời.")
        after = self.stored(made["id"])
        self.assertTrue(after["note"].endswith("\n\nLưu ý: không dùng nhạc có lời."))
        self.assertEqual((after["settings"], after["revision"], after["updated_by"]), ({"dubflow.accent.v1": "red"}, before["revision"] + 1, "mcp"))
        self.assertIn("ghi chú", added["message"])
        self.assertEqual(self.call("update_profile_note", profile=made["id"], note="Chỉ một dòng.")["note"], "Chỉ một dòng.")
        self.assertEqual(self.call("update_profile_note", append="Ghi chú đầu tiên.")["note"], "Ghi chú đầu tiên.", "the active profile")
        for wrong in ({}, {"note": "a", "append": "b"}, {"append": "   "}, {"note": "x" * (profiles.MAX_NOTE + 1)}, {"note": "a\x00b"}):
            with self.assertRaises(DocuError, msg=str(wrong)[:40]):
                self.call("update_profile_note", **wrong)
        # The largest settings beside the largest note still fit one readable file.
        big = {key: '"x"' * (profiles.MAX_VALUE // 3) for key in sorted(profiles.PROFILE_KEYS)[:7]}
        large = self.call("create_profile", name="Kênh lớn", note="ê" * (profiles.MAX_NOTE // 2), raw=big)
        self.assertEqual(len(profiles.read_profile(self.folder, large["id"])["note"].encode("utf-8")), profiles.MAX_NOTE)

    def test_the_catalogue_matches_the_app(self):
        """Every catalogued key is a profile key of the app (features/profiles/keys.ts), and the enums match its lists."""
        keys_ts = (REPO / "apps" / "desktop" / "src" / "features" / "profiles" / "keys.ts").read_text(encoding="utf-8")
        app_keys = set(re.findall(r'"(dubflow\.[A-Za-z0-9._-]+)"', keys_ts))
        self.assertEqual(profiles.PROFILE_KEYS, app_keys)
        provider_ts = (REPO / "apps" / "desktop" / "src" / "features" / "ai" / "provider.ts").read_text(encoding="utf-8")
        listed = re.search(r"PROVIDER_IDS = \[([^\]]+)\]", provider_ts).group(1)
        self.assertEqual(profiles.BY_NAME["ai_provider"].schema["enum"], re.findall(r'"([a-z]+)"', listed))
        fonts_ts = (REPO / "apps" / "desktop" / "src" / "features" / "edit" / "fonts.ts").read_text(encoding="utf-8")
        fonts = re.search(r"SUBTITLE_FONTS = \[([^\]]+)\]", fonts_ts).group(1)
        self.assertEqual(profiles.BY_NAME["subtitle_style"].schema["properties"]["font"]["enum"], re.findall(r'"([^"]+)"', fonts))
        for setting in profiles.SETTINGS:
            if setting.default is not None and setting.kind == "json":
                profiles.check(setting.default, setting.schema, setting.name)


if __name__ == "__main__":
    unittest.main()
