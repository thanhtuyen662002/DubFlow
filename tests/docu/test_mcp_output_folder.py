"""The MCP puts new results in the user's chosen results folder (the active profile's output_folder), as the app does.

2026-12-03: the profile "Mega Project" chose D:\\Resource\\Youtube\\Mega Project to keep films off a nearly full C:, yet
every documentary made over the MCP landed in %USERPROFILE%\\Videos\\DubFlow Output, and a project moved to the chosen
folder could only be opened after list_projects with root.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engine.dubflow.docu import intake, mcp_tools, transcribe
from engine.dubflow.docu.project import DocuError
from engine.dubflow.mcp import outputs, profiles, studio
from engine.dubflow.mcp.server import Server

PROFILE = "p-0000000a"


def fake_audio(argv, **kwargs):
    Path(argv[-1]).write_bytes(b"RIFF")
    return SimpleNamespace(returncode=0)


class OutputFolderTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        base = Path(self.temp.name).resolve()
        self.data = base / "data"
        self.home = base / "home"
        self.chosen = base / "Mega Project"
        for folder in (self.data / "models", self.home, self.chosen):
            folder.mkdir(parents=True)
        self.install = mcp_tools.Install(base / "app", Path("ffmpeg"), Path("ffprobe"), self.data / "models")
        self.sources = []
        for name in ("a", "b"):
            video = base / "src" / f"{name}.mp4"
            video.parent.mkdir(exist_ok=True)
            video.write_bytes(b"video " + name.encode())
            (base / "src" / f"{name}.srt").write_text("1\n00:00:01,000 --> 00:00:03,000\n总投资40亿元\n", encoding="utf-8")
            self.sources.append({"video": str(video), "subtitles": str(video.with_suffix(".srt")), "creator": "someone"})
        env = patch.dict(os.environ, {"USERPROFILE": str(self.home)})
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        self.temp.cleanup()

    def set_output_folder(self, value: str | None) -> None:
        folder = profiles.profiles_dir(self.data)
        folder.mkdir(parents=True, exist_ok=True)
        settings = {"dubflow.accent.v1": "teal"}
        if value is not None:
            settings["dubflow.outputRoot.v1"] = value
        profile = {"schema_version": 1, "id": PROFILE, "name": "Mega Project", "note": "", "created_at": 1, "updated_at": 1,
                   "revision": 1, "updated_by": "app", "settings": settings}
        (folder / f"{PROFILE}.json").write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
        (folder / "index.json").write_text(json.dumps({"schema_version": 1, "active": PROFILE, "order": [PROFILE]}), encoding="utf-8")

    def server(self) -> Server:
        return Server(self.install, activity=False)

    def call(self, server: Server, name: str, **args) -> tuple[bool, object]:
        real = intake.create_project

        def create_project(**kwargs):
            # Durations without FFprobe; the .srt files mean nothing is recognised.
            with patch.object(transcribe.subprocess, "run", fake_audio):
                return real(**kwargs, probe=lambda video: 60_000)

        with patch.object(intake, "create_project", create_project):
            reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
        result = reply["result"]
        text = result["content"][0].get("text", "")
        try:
            return result["isError"], json.loads(text)
        except ValueError:
            return result["isError"], text

    def create(self, server: Server, **extra) -> tuple[bool, object]:
        return self.call(server, "create_project", title="Dunhuang: the Sand Wall", topic="desert", target_minutes=6,
                         sources=self.sources, **extra)

    # --- the active profile's output_folder ------------------------------------------------------------------------------

    def test_profile_output_folder_is_read_from_the_active_profile(self):
        self.assertIsNone(profiles.output_folder(self.data), "no profile store: unset")
        self.set_output_folder(None)
        self.assertIsNone(profiles.output_folder(self.data))
        self.set_output_folder("   ")
        self.assertIsNone(profiles.output_folder(self.data), "blank: unset")
        self.set_output_folder(f"  {self.chosen}  ")
        self.assertEqual(profiles.output_folder(self.data), self.chosen)

    def test_default_roots_put_the_chosen_folder_first(self):
        self.assertEqual(mcp_tools.default_roots(), [self.home / "Videos" / "DubFlow Output"])
        self.assertEqual(mcp_tools.default_roots(self.chosen), [self.chosen / "DubFlow Output", self.home / "Videos" / "DubFlow Output"])

    # --- create_project ----------------------------------------------------------------------------------------------------

    def test_a_project_lands_in_the_chosen_folder_and_opens_without_root(self):
        self.set_output_folder(str(self.chosen))
        failed, created = self.create(self.server())
        self.assertFalse(failed, created)
        run = Path(created["project"])
        self.assertEqual(run.parent.parent, self.chosen / "DubFlow Output")
        self.assertEqual(run.parent.name, "Phim tai lieu - Dunhuang the Sand Wall")
        self.assertRegex(run.name, r"^run-[0-9a-f]{12}$")
        self.assertFalse((self.home / "Videos").exists(), "nothing on the system drive's Videos")
        records = [json.loads(path.read_text(encoding="utf-8")) for path in (self.data / "control" / "runs").glob("*.json")]
        self.assertEqual(records, [{"schema_version": 1, "kind": "docu", "dir": str(run.resolve())}])

        # A new session (as after a restart) lists and opens it with no root argument.
        fresh = self.server()
        failed, listed = self.call(fresh, "list_projects")
        self.assertFalse(failed, listed)
        self.assertEqual([item["project"] for item in listed], [str(run)])
        failed, brief = self.call(fresh, "get_script_brief", project=str(run))
        self.assertFalse(failed, brief)
        self.assertIn("source_lines", brief)

    def test_a_project_moved_into_the_chosen_folder_opens_without_root(self):
        # Made in Videos before the fix, then moved by hand to the chosen folder (the coordinating session's move).
        self.set_output_folder(None)
        failed, created = self.create(self.server())
        self.assertFalse(failed, created)
        made = Path(created["project"])
        moved = self.chosen / "DubFlow Output" / made.parent.name / made.name
        moved.parent.mkdir(parents=True)
        made.rename(moved)
        self.set_output_folder(str(self.chosen))
        fresh = self.server()
        failed, state = self.call(fresh, "inspect_timeline_state", project=str(moved))
        self.assertFalse(failed, state)
        self.assertEqual(state["project"], str(moved))

    def test_unset_output_folder_keeps_the_videos_default(self):
        self.set_output_folder(None)
        server = self.server()
        failed, created = self.create(server)
        self.assertFalse(failed, created)
        run = Path(created["project"])
        self.assertEqual(run.parent.parent, self.home / "Videos" / "DubFlow Output")
        self.assertEqual(server.allowed_roots(), [(self.home / "Videos" / "DubFlow Output").resolve()])
        self.assertFalse((self.chosen / "DubFlow Output").exists())

    def test_no_profile_store_keeps_the_videos_default(self):
        failed, created = self.create(self.server())
        self.assertFalse(failed, created)
        self.assertEqual(Path(created["project"]).parent.parent, self.home / "Videos" / "DubFlow Output")

    def test_an_unusable_output_folder_is_refused_not_swapped_for_videos(self):
        missing = self.chosen.parent / "Unplugged drive" / "Mega Project"
        a_file = self.chosen.parent / "a-file.txt"
        a_file.write_text("x", encoding="utf-8")
        store = self.data / "source-media" / "bilibili"
        store.mkdir(parents=True)
        for value, why in ((str(missing), "không tìm thấy"), ("Mega Project", "đường dẫn thư mục đầy đủ"),
                           (str(a_file), "không phải là thư mục"), (str(store), "source-media")):
            with self.subTest(value=value):
                self.set_output_folder(value)
                failed, text = self.create(self.server())
                self.assertTrue(failed)
                self.assertIn(why, text)
                self.assertIn("output_folder", text)
                self.assertIn("output_root", text, "says how to get past it")
                self.assertFalse((self.home / "Videos").exists(), "never a silent fallback to Videos")
        self.assertEqual(list(store.iterdir()), [], "nothing made in the source-media store")

    def test_output_root_argument_wins_over_the_profile(self):
        self.set_output_folder(str(self.chosen))
        other = self.chosen.parent / "Other channel"
        other.mkdir()
        server = self.server()
        failed, created = self.create(server, output_root=str(other))
        self.assertFalse(failed, created)
        run = Path(created["project"])
        self.assertEqual(run.parent.parent, other / "DubFlow Output")
        # This session can keep working on it, though its DubFlow Output is not a default root.
        failed, brief = self.call(server, "get_script_brief", project=str(run))
        self.assertFalse(failed, brief)
        failed, text = self.create(server, output_root=str(self.data / "source-media"))
        self.assertTrue(failed)
        self.assertIn("source-media", text)

    def test_results_base_refuses_the_store_through_any_spelling(self):
        store = self.data / "source-media"
        (store / "nested").mkdir(parents=True)
        for value in (store, store / "nested", store / "nested" / ".." / "nested"):
            with self.subTest(value=str(value)), self.assertRaises(DocuError):
                intake.results_base(str(value), store=store, what="output_root")
        self.assertEqual(intake.results_base(str(self.chosen), store=store, what="output_root"), self.chosen.resolve())

    # --- other results: Ghép video and Bán hàng, and their lists --------------------------------------------------------

    def test_compilation_and_product_default_to_the_chosen_folder(self):
        seen = {}

        def capture(kind):
            def run(args, install, **kwargs):
                seen[kind] = args.get("output_root")
                return {"run": "x"}
            return run

        with patch.object(outputs, "create_compilation", capture("compilation")), \
                patch.object(studio, "create_product_video", capture("product")):
            for value, expected, given in ((None, None, None), (str(self.chosen), str(self.chosen.resolve()), None),
                                           (str(self.chosen), str(self.home), str(self.home))):
                self.set_output_folder(value)
                extra = {"output_root": given} if given else {}
                server = self.server()
                server.call("create_compilation", {"title": "t", **extra})
                server.call("create_product_video", {"name": "n", **extra})
                self.assertEqual(seen, {"compilation": expected, "product": expected}, (value, given))

    def test_compilations_in_the_chosen_folder_are_listed_without_root(self):
        self.set_output_folder(str(self.chosen))
        run = self.chosen / "DubFlow Output" / f"{outputs.COMPILATION_PREFIX}Top 5" / "run-0123456789ab"
        (run / ".dubflow-work").mkdir(parents=True)
        (run / ".dubflow-work" / "spec.json").write_text("{}", encoding="utf-8")
        failed, listed = self.call(self.server(), "list_compilations")
        self.assertFalse(failed, listed)
        self.assertEqual([item["run"] for item in listed], [str(run)])



class InstallRootTests(unittest.TestCase):
    """#1307: on a fresh install, before the desktop app had made ``<root>\\models``, the MCP took the release folder
    for its data root. It wrote control requests and profiles into the signed bundle, the app never saw them, and every
    download_video refused the bundle (UNMANIFESTED_ARTIFACT: control/inbox/..., control/profiles/...)."""

    def test_an_installed_release_keeps_its_data_in_the_install_folder_before_models_exist(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp) / "DubFlow"
            app = root / "versions" / "1.2.43" / "app"
            app.mkdir(parents=True)
            install = mcp_tools.Install.at(app)
            self.assertEqual(install.model_root, root / "models")
            self.assertEqual(install.model_root.parent, root)
            self.assertEqual(install.ffmpeg.parent, root / "versions" / "1.2.43" / "runtime" / "media")
            self.assertFalse((root / "models").exists())  # found from the layout, nothing made

    def test_a_development_checkout_keeps_its_old_places(self) -> None:
        with TemporaryDirectory() as temp:
            app = Path(temp) / "projects" / "work" / "checkout"
            app.mkdir(parents=True)
            self.assertIsNone(mcp_tools.install_root(app))
            self.assertEqual(mcp_tools.Install.at(app).model_root, app.parent / "models")
            (Path(temp) / "models").mkdir()
            self.assertEqual(mcp_tools.Install.at(app).model_root, Path(temp) / "models")


if __name__ == "__main__":
    unittest.main()
