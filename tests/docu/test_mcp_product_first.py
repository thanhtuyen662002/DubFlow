"""MCP Product-First (#1115): export_product_post_package and create_product_video's new options."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from engine.dubflow.docu import mcp_tools
from engine.dubflow.docu.project import DocuError
from engine.dubflow.mcp import studio
from engine.dubflow.mcp.activity import label
from engine.dubflow.mcp.server import TOOLS, Server, serve
from engine.dubflow.product import post, project as sku, subtitles

VOICES = {"voices": [{"voice_id": "vi-a", "name": "A", "gender": "Nam", "accent": "Bắc", "style": "tự nhiên", "description": "x", "approved": True}]}
LINK = "https://s.shopee.vn/AbC123"
FAKE_KEY = "sk-ant-FAKE-KEY-0123456789"


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.app = self.root / "versions" / "9.9.9" / "app"
        (self.app / "models" / "manifests").mkdir(parents=True)
        (self.app / "models" / "manifests" / "production-vieneu-v1.json").write_text(json.dumps(VOICES), encoding="utf-8")
        self.data = self.root / "data"
        self.install = mcp_tools.Install(self.app, self.root / "ffmpeg.exe", self.root / "ffprobe.exe", self.data / "models")
        self.media = self.root / "media"
        self.media.mkdir()
        for name in ("a.png", "b.mp4", "c.mov"):
            (self.media / name).write_bytes(b"x")
        self.results = self.root / "Ket qua"
        (self.results / "DubFlow Output").mkdir(parents=True)
        self.output = mcp_tools.output_root(str(self.results / "DubFlow Output"))
        self.spawned = []

    def tearDown(self):
        self.temp.cleanup()

    def make(self, **overrides):
        args = {"name": "Nồi chiên", "price": "299.000đ", "scripts": ["Nồi chiên rất tốt. Mua ngay!"],
                "visuals": [str(self.media / "a.png"), str(self.media / "b.mp4"), str(self.media / "c.mov")], "voice_id": "vi-a",
                "output_root": str(self.results)}
        args.update(overrides)
        return studio.create_product_video(args, self.install, record_run=lambda kind, run: None, base_default=self.root,
                                           spawn=lambda argv, work, cwd: self.spawned.append(argv), allowed=[self.output],
                                           data_root=self.data, now=lambda: 1_764_900_000, token=lambda: "abcd1234")

    def spec(self, made):
        return json.loads((Path(made["run"]) / ".dubflow-work" / "spec.json").read_text(encoding="utf-8"))

    def project(self, **fields):
        folder, _ = sku.create_in(self.results, {"name": "Nồi chiên", "price": "299.000đ", "affiliate_link": LINK, **fields}, "mcp")
        return folder


class CreateOptionsTests(Base):
    def test_without_the_new_options_the_spec_is_the_old_one(self):
        spec = self.spec(self.make())
        self.assertEqual(list(spec), ["schema_version", "name", "price", "voice_id", "variants", "visuals", "music", "music_volume",
                                      "background", "template", "speed", "features", "focus", "reuse_audio_from"])
        self.assertEqual(spec["focus"], {"x": 0.5, "y": 0.5})
        same = self.spec(self.make(mastering_level="off", clean_footage_mode="off", auto_ducking=False, clip_sfx_volume=0))
        self.assertEqual(list(same), list(spec))

    def test_each_option_is_the_spec_key_the_page_sends(self):
        music = self.media / "nhac.mp3"
        music.write_bytes(b"x")
        spec = self.spec(self.make(clean_footage_mode="cover", auto_ducking=True, clip_sfx_volume=0.25, cta_text="  Link mua   ở bình luận ",
                                   background_crop={"x": 0.2, "y": 0.8}, music=str(music)))
        self.assertEqual(spec["clean_footage"], {"mode": "cover", "cover_style": None, "photos": []})
        self.assertEqual(spec["audio"], {"ducking": True, "clip_volumes": [0.0, 0.25, 0.25]})  # the photo is silent
        self.assertEqual(spec["cta"], {"text": "Link mua ở bình luận", "position": "bottom"})
        self.assertEqual(spec["focus"], {"x": 0.2, "y": 0.8})
        self.assertNotIn("mastering", spec)
        # ducking needs music; chi-chu has no footage to clean or hear
        self.assertNotIn("audio", self.spec(self.make(auto_ducking=True)))
        text_only = self.spec(self.make(template="chi-chu", visuals=[], clean_footage_mode="crop", clip_sfx_volume=0.3))
        self.assertNotIn("clean_footage", text_only)
        self.assertNotIn("audio", text_only)

    def test_bad_options_start_nothing(self):
        for overrides in ({"mastering_level": "max"}, {"clean_footage_mode": "blur"}, {"auto_ducking": "yes"}, {"clip_sfx_volume": 0.31},
                          {"clip_sfx_volume": True}, {"cta_text": "x" * 81}, {"cta_text": "a\u0007b"}, {"background_crop": {"x": 2, "y": 0}},
                          {"background_crop": {"x": 0.5}}):
            with self.subTest(overrides), self.assertRaises(DocuError):
                self.make(**overrides)
        self.assertEqual(self.spawned, [])

    def test_mastering_goes_through_the_app_inbox_and_never_carries_a_key(self):
        with mock.patch.dict(os.environ, {"DUBFLOW_AI_KEY": FAKE_KEY}):
            made = self.make(mastering_level="balanced", cta_text="Link mua ở bình luận", clip_sfx_volume=0.1)
        self.assertEqual(self.spawned, [], "the app starts it")
        self.assertEqual((made["request"], made["state"]), ("mcp-20251205-020000-abcd1234", "WAITING_FOR_APP"))
        written = (self.data / "control" / "inbox" / f"{made['request']}.json").read_text(encoding="utf-8")
        self.assertNotIn(FAKE_KEY, written)
        request = json.loads(written)
        self.assertEqual((request["kind"], request["request"]["mastering"]), ("product_render", "balanced"))
        self.assertEqual(request["request"]["audio"], {"ducking": False, "clipVolumes": [0.0, 0.1, 0.1]})
        self.assertEqual(request["request"]["cta"], {"text": "Link mua ở bình luận", "position": "bottom"})
        for never in ("cpuOnly", "visionAi", "matchConfirmed", "reuseAudioFrom", "look"):
            self.assertNotIn(never, request["request"])
        # the inbox.rs keys
        rust = (Path(__file__).resolve().parents[2] / "apps" / "desktop" / "src-tauri" / "src" / "inbox.rs").read_text(encoding="utf-8")
        import re
        keys = re.search(r"const RENDER_KEYS: \[&str; \d+\] = \[(.*?)\];", rust, re.S).group(1)
        for key in request["request"]:
            self.assertIn(f'"{key}"', keys)
        # chi-chu never asks for mastering
        self.assertIn("run", self.make(mastering_level="dynamic", template="chi-chu", visuals=[]))
        # "strong" (the brief's name) is Mạnh, as product.json reads it
        strong = self.make(mastering_level="strong")
        written = json.loads((self.data / "control" / "inbox" / f"{strong['request']}.json").read_text(encoding="utf-8"))
        self.assertEqual(written["request"]["mastering"], "dynamic")

    def test_the_cloud_voice_goes_through_the_app_inbox_without_mastering(self):
        """Issue #1147: the profile's cloud voice for Bán hàng (its switch, or a service the agent names) is read by the
        app, which holds the keys; without it the render is the MCP server's own, as before."""
        self.assertIn("run", self.make())
        with self.assertRaises(DocuError):  # no cloud voice chosen
            self.make(voice_service="vibi")
        from engine.dubflow.mcp import profiles
        profiles.create_profile(self.data, {"name": "Kênh", "activate": True, "set": {"cloud_voice": {
            "settings": {"provider": "minimax", "voice_id": "Vietnamese_Female", "model_id": "speech-2.8-hd"},
            "use": {"dubbing": False, "documentary": False, "product": True}, "key_choice": "auto"}}})
        before = len(self.spawned)
        made = self.make(voice_key=2)
        self.assertEqual((made["state"], len(self.spawned)), ("WAITING_FOR_APP", before), "the app starts it")
        request = json.loads((self.data / "control" / "inbox" / f"{made['request']}.json").read_text(encoding="utf-8"))
        self.assertEqual((request["kind"], request["voice_service"], request["voice_key"]), ("product_render", "profile", 2))
        self.assertNotIn("mastering", request["request"])
        self.assertIn("cloud voice", made["next"])
        self.assertIn("run", self.make(voice_service="built_in"))
        with self.assertRaises(DocuError):  # MiniMax is Vibi.pro's only
            self.make(voice_service="elevenlabs")

    def test_the_request_is_followed_to_its_run(self):
        made = self.make(mastering_level="light")
        inbox = self.data / "control" / "inbox"
        state = lambda: studio.product_render_request(self.data, made["request"])  # noqa: E731
        self.assertEqual(state()["request_state"], "WAITING_FOR_APP")
        (inbox / "accepted").mkdir()
        os.replace(inbox / f"{made['request']}.json", inbox / "accepted" / f"{made['request']}.json")
        self.assertEqual(state()["request_state"], "IN_APP")
        run = self.make()["run"]
        (inbox / "results").mkdir()
        (inbox / "results" / f"{made['request']}.json").write_text(json.dumps({"state": "STARTED", "message": "x", "run": run}), encoding="utf-8")
        found = state()
        self.assertEqual((found["request_state"], found["run"], found["state"]), ("STARTED", str(Path(run).resolve()), "RUNNING"))
        with self.assertRaises(DocuError):
            studio.product_render_request(self.data, "../x")


class SubtitleTests(Base):
    """Hiệu ứng phụ đề (#1141): create_product_video's subtitle_* arguments as product.rs writes the spec."""

    def test_a_style_is_the_spec_key_the_page_sends(self):
        spec = self.spec(self.make(scripts=["Nồi chiên **giảm 50%** hôm nay. Mua ngay!"], subtitle_style="karaoke_pop",
                                   subtitle_highlight_color="#00e5ff", subtitle_font_scale=1.234))
        self.assertEqual(spec["subtitles"], {"style": "karaoke_pop", "text_color": "#FFFFFF", "highlight_color": "#00E5FF",
                                             "position": "auto", "font_scale": 1.23, "emphasize_keywords": True})
        self.assertEqual(spec["variants"], ["Nồi chiên **giảm 50%** hôm nay. Mua ngay!"], "the engine strips the marks itself")
        self.assertEqual(list(spec)[-1], "subtitles")
        # every default, said out loud, is the captions of before
        same = self.spec(self.make(subtitle_style="classic", subtitle_text_color="#ffffff", subtitle_highlight_color="#FFD400",
                                   subtitle_position="auto", subtitle_font_scale=1, emphasize_keywords=True))
        self.assertNotIn("subtitles", same)
        # a classic caption in another colour still sends its options
        self.assertEqual(self.spec(self.make(subtitle_text_color="#FFEE00"))["subtitles"]["style"], "classic")

    def test_bad_subtitle_options_start_nothing(self):
        for overrides in ({"subtitle_style": "neon"}, {"subtitle_style": None}, {"subtitle_text_color": "white"},
                          {"subtitle_highlight_color": "#12345G"}, {"subtitle_position": "bottom"}, {"subtitle_font_scale": 1.31},
                          {"subtitle_font_scale": 0.8}, {"subtitle_font_scale": True}, {"subtitle_font_scale": "1.1"},
                          {"emphasize_keywords": "yes"}):
            with self.subTest(overrides), self.assertRaises(DocuError):
                self.make(**overrides)
        self.assertEqual(self.spawned, [])

    def test_the_project_choice_is_the_default(self):
        folder = self.project(subtitle_options={"style": "word_box", "position": "center", "font_scale": 1.15})
        spec = self.spec(self.make(product_project=str(folder)))
        self.assertEqual((spec["subtitles"]["style"], spec["subtitles"]["position"], spec["subtitles"]["font_scale"]),
                         ("word_box", "center", 1.15))
        # an argument wins over the project's choice, key by key
        spec = self.spec(self.make(product_project=str(folder), subtitle_style="classic"))
        self.assertEqual((spec["subtitles"]["style"], spec["subtitles"]["position"]), ("classic", "center"))
        plain = self.spec(self.make(product_project=str(self.project(name="Khác"))))
        self.assertNotIn("subtitles", plain)

    def test_mastering_hands_the_options_to_the_app(self):
        made = self.make(mastering_level="light", subtitle_style="pop_chunk", subtitle_position="upper", emphasize_keywords=False)
        request = json.loads((self.data / "control" / "inbox" / f"{made['request']}.json").read_text(encoding="utf-8"))["request"]
        self.assertEqual(request["subtitles"], {"style": "pop_chunk", "textColor": "#FFFFFF", "highlightColor": "#FFD400",
                                                "position": "upper", "fontScale": 1.0, "emphasizeKeywords": False, "backdrop": False})
        rust = (Path(__file__).resolve().parents[2] / "apps" / "desktop" / "src-tauri" / "src" / "inbox.rs").read_text(encoding="utf-8")
        self.assertIn('"subtitles"', rust.split("const RENDER_KEYS", 1)[1].split("];", 1)[0])
        # product.rs SubtitleOptions: camelCase, nothing else
        product = (Path(__file__).resolve().parents[2] / "apps" / "desktop" / "src-tauri" / "src" / "product.rs").read_text(encoding="utf-8")
        block = product.split("pub struct SubtitleOptions", 1)[1].split("}", 1)[0]
        fields = {line.strip().split(":")[0].removeprefix("pub ").strip() for line in block.splitlines()
                  if ":" in line and not line.strip().startswith("//")}
        camel = {"".join(part.title() if index else part for index, part in enumerate(name.split("_"))) for name in fields}
        self.assertEqual(camel, set(request["subtitles"]))

    def test_the_schema_lists_the_engine_choices(self):
        properties = {tool["name"]: tool for tool in TOOLS}["create_product_video"]["inputSchema"]["properties"]
        self.assertEqual(properties["subtitle_style"]["enum"], list(subtitles.STYLES))
        self.assertEqual(properties["subtitle_position"]["enum"], list(subtitles.POSITIONS))
        self.assertEqual((properties["subtitle_font_scale"]["minimum"], properties["subtitle_font_scale"]["maximum"]), (0.85, 1.3))
        self.assertEqual(set(studio.SUBTITLE_ARGS.values()), set(subtitles.Options().to_dict()))
        options = studio.project_schema()["properties"]["subtitle_options"]
        self.assertEqual(set(options["properties"]), set(subtitles.Options().to_dict()))
        self.assertFalse(options["additionalProperties"])


class PolishTests(Base):
    """#1168: price_display, safe_area and subtitle_backdrop as product.rs writes the spec and the inbox request."""

    def test_each_option_is_the_spec_key_the_page_sends(self):
        spec = self.spec(self.make(template="toan-man-hinh", price_display="ending", safe_area=True, subtitle_style="karaoke_pop",
                                   subtitle_backdrop=True))
        self.assertEqual((spec["price_display"], spec["safe_area"], spec["subtitles"]["backdrop"]), ("ending", True, True))
        # the defaults said out loud are the spec of before; the safe area is Toàn màn hình's only; the backdrop the animated styles'
        same = self.spec(self.make(price_display="always", safe_area=False, subtitle_backdrop=False))
        self.assertEqual(list(same), list(self.spec(self.make())))
        self.assertNotIn("safe_area", self.spec(self.make(safe_area=True)))
        self.assertNotIn("subtitles", self.spec(self.make(subtitle_backdrop=True)))
        self.assertNotIn("backdrop", self.spec(self.make(subtitle_style="pop_chunk"))["subtitles"], "a spec without it is the one of before")

    def test_bad_options_start_nothing(self):
        for overrides in ({"price_display": "end"}, {"price_display": None}, {"safe_area": "yes"}, {"subtitle_backdrop": 1}):
            with self.subTest(overrides), self.assertRaises(DocuError):
                self.make(**overrides)
        self.assertEqual(self.spawned, [])

    def test_the_project_choice_is_the_default(self):
        folder = self.project(template="toan-man-hinh", look_options={"price_display": "hidden"},
                              subtitle_options={"style": "slide_fade"})
        spec = self.spec(self.make(product_project=str(folder), template="toan-man-hinh"))
        self.assertEqual((spec["price_display"], spec["safe_area"], spec["subtitles"]["backdrop"]), ("hidden", True, True),
                         "a new project has the safe area and the backdrop")
        spec = self.spec(self.make(product_project=str(folder), template="toan-man-hinh", price_display="always", safe_area=False))
        self.assertNotIn("price_display", spec)
        self.assertNotIn("safe_area", spec)

    def test_mastering_hands_the_options_to_the_app(self):
        made = self.make(mastering_level="light", template="toan-man-hinh", price_display="ending", safe_area=True,
                         subtitle_style="word_box", subtitle_backdrop=True)
        request = json.loads((self.data / "control" / "inbox" / f"{made['request']}.json").read_text(encoding="utf-8"))["request"]
        self.assertEqual((request["priceDisplay"], request["safeArea"], request["subtitles"]["backdrop"]), ("ending", True, True))
        rust = (Path(__file__).resolve().parents[2] / "apps" / "desktop" / "src-tauri" / "src" / "inbox.rs").read_text(encoding="utf-8")
        keys = rust.split("const RENDER_KEYS", 1)[1].split("];", 1)[0]
        typescript = (Path(__file__).resolve().parents[2] / "apps" / "desktop" / "src" / "features" / "product" / "match.ts").read_text(encoding="utf-8")
        ts_keys = typescript.split("export const RENDER_KEYS", 1)[1].split("];", 1)[0]
        for key in ("priceDisplay", "safeArea"):
            self.assertIn(f'"{key}"', keys)
            self.assertIn(f'"{key}"', ts_keys)

    def test_the_schema_lists_the_engine_choices(self):
        from engine.dubflow.product import layout
        properties = {tool["name"]: tool for tool in TOOLS}["create_product_video"]["inputSchema"]["properties"]
        self.assertEqual(properties["price_display"]["enum"], list(layout.PRICE_DISPLAYS))
        self.assertEqual(properties["safe_area"]["type"], "boolean")
        self.assertEqual(properties["subtitle_backdrop"]["type"], "boolean")
        self.assertEqual(studio.project_schema()["properties"]["look_options"]["properties"]["price_display"]["enum"], list(sku.PRICE_DISPLAYS))


class ProjectRenderTests(Base):
    def test_a_project_render_is_made_in_the_project_and_recorded(self):
        folder = self.project()
        made = self.make(product_project=str(folder))
        run = Path(made["run"])
        self.assertEqual((run.parent, Path(made["project_dir"])), (folder.resolve(), folder.resolve()))
        renders = sku.read_project(folder)["renders"]
        self.assertEqual([(item["run"], item["state"], item["variants"]) for item in renders], [(run.name, "RUNNING", 1)])
        self.assertEqual(sku.read_project(folder)["updated_by"], "mcp")
        with self.assertRaises(DocuError):
            self.make(product_project=str(self.results))  # not a project

    def test_the_gate_stops_unconfirmed_outside_footage_only(self):
        # product_match.rs::blocked on Windows paths (product.json keeps only those), so it runs on every lane
        project = sku.normalize({"name": "Nồi", "reference_images": [{"file": "reference/a.jpg", "w": 1, "h": 1}], "footage_items": [
            {"path": "C:\\Hang\\Douyin.mp4", "origin": "discover"},
            {"path": "C:\\Hang\\1688.mp4", "origin": "1688", "match": {"status": "MISMATCH", "override": True}},
            {"path": "C:\\Hang\\taobao.mp4", "origin": "taobao", "match": {"status": "WARNING"}},
            {"path": "C:\\Hang\\queue.mp4", "origin": "queue", "match": {"status": "MISMATCH"}},
            {"path": "C:\\Hang\\mine.mp4", "origin": "local"}]})
        # a client's match and override are host fields, so set them as the app would have
        for item, (status, override) in zip(project["footage_items"], [("UNCHECKED", False), ("MISMATCH", True), ("WARNING", False),
                                                                      ("MISMATCH", False), ("UNCHECKED", False)]):
            item["match"].update(status=status, override=override)
        visuals = ["c:\\hang\\douyin.mp4", "C:\\Hang\\1688.mp4", "C:\\Hang\\taobao.mp4", "C:\\Hang\\queue.mp4", "C:\\Hang\\mine.mp4"]
        self.assertEqual([item["name"] for item in sku.blocked(project, visuals)], ["Douyin.mp4", "queue.mp4"])
        self.assertEqual(sku.blocked(project, visuals[2:3]), [], "only the visuals sent count")
        self.assertEqual(sku.blocked({**project, "reference_images": []}, visuals), [], "no reference photos, no gate")

    @unittest.skipUnless(os.name == "nt", "product.json keeps Windows paths only; the gate above runs on every lane")
    def test_outside_footage_must_have_passed_the_match_check(self):
        clip = str(self.media / "b.mp4")
        folder = self.project(footage_items=[{"path": clip, "origin": "discover"}])
        current = sku.read_project(folder)
        current["reference_images"] = [{"file": "reference/a.jpg", "sha256": "", "from_url": "", "w": 1, "h": 1}]
        sku._write(folder, current)
        with self.assertRaises(DocuError) as caught:
            self.make(product_project=str(folder))
        self.assertIn("b.mp4", str(caught.exception))
        self.assertIn("verify_product_match", str(caught.exception))
        self.assertEqual(self.spawned, [])
        self.make(product_project=str(folder), visuals=[str(self.media / "a.png")])  # local photos pass
        current = sku.read_project(folder)
        current["footage_items"][0]["match"]["status"] = "WARNING"
        sku._write(folder, current)
        self.make(product_project=str(folder))


class ExportTests(Base):
    def server(self):
        return Server(mcp_tools.Install(self.root, Path("ffmpeg"), Path("ffprobe"), self.data / "models"),
                      roots=lambda: [self.results / "DubFlow Output"], activity=False)

    def rpc(self, *calls):
        lines = [{"jsonrpc": "2.0", "id": index + 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
                 for index, (name, args) in enumerate(calls)]
        out = io.StringIO()
        serve(self.server(), io.StringIO("\n".join(json.dumps(line) for line in lines) + "\n"), out)
        results = [json.loads(line)["result"] for line in out.getvalue().splitlines()]
        return [(result["isError"], json.loads(result["content"][0]["text"]) if not result["isError"] else result["content"][0]["text"])
                for result in results]

    def finished(self, folder, run="run-0123456789ab"):
        work = folder / run / ".dubflow-work"
        work.mkdir(parents=True)
        (work / "status.json").write_text(json.dumps({"state": "COMPLETED", "videos": [{"index": 1, "ok": True}]}), encoding="utf-8")
        return folder / run

    def test_the_tool_is_listed_and_labelled(self):
        tools = {tool["name"]: tool for tool in TOOLS}
        tool = tools["export_product_post_package"]
        self.assertFalse(tool["annotations"]["readOnlyHint"])
        self.assertEqual(tool["inputSchema"]["required"], ["project_dir", "run"])
        self.assertIn("pinned_comment.txt", tool["description"])
        self.assertEqual(label("export_product_post_package", {"project_dir": "C:\\x\\Ban hang - Nồi [NC5L]"}),
                         "Xuất gói đăng bài của dự án sản phẩm Nồi [NC5L]")
        self.assertEqual(label("create_product_video", {"name": "Nồi", "scripts": ["a"], "product_project": "C:\\x\\Ban hang - Nồi [NC5L]",
                                                        "mastering_level": "light"}),
                         "Tạo video bán hàng “Nồi” (1 kịch bản) trong dự án Nồi [NC5L] (hậu kỳ, qua app)")
        properties = tools["create_product_video"]["inputSchema"]["properties"]
        for name in ("product_project", "mastering_level", "clean_footage_mode", "auto_ducking", "clip_sfx_volume", "cta_text", "background_crop"):
            self.assertIn(name, properties)
        self.assertEqual(tools["create_product_video"]["inputSchema"]["required"], ["name", "scripts", "voice_id"], "the old ones")
        self.assertEqual(properties["mastering_level"]["enum"], [*sku.LEVELS, "strong"])
        self.assertEqual(properties["clean_footage_mode"]["enum"], list(sku.CLEAN_MODES))
        self.assertEqual(properties["clip_sfx_volume"]["maximum"], 0.3)
        self.assertEqual(properties["cta_text"]["maxLength"], 80)

    def test_export_returns_remakes_and_takes_a_draft(self):
        folder = self.project()
        run = self.finished(folder)
        draft = {platform: {"titles": ["Một", "Hai"], "description": "Mô tả hay.", "hashtags": ["#noichien"]} for platform in post.PLATFORMS}
        bad = {**draft, "youtube": {"titles": ["Một", "Hai"], "description": "Bấm link xanh dưới bình luận", "hashtags": []}}
        (ok, made), (ok2, again), (ok3, mine), (ok4, kept), (ok5, refused), (ok6, by_path) = self.rpc(
            ("export_product_post_package", {"project_dir": str(folder), "run": run.name}),
            ("export_product_post_package", {"project_dir": str(folder), "run": run.name, "remake": True}),
            ("export_product_post_package", {"project_dir": str(folder), "run": run.name, "draft": draft}),
            ("export_product_post_package", {"project_dir": str(folder), "run": run.name}),
            ("export_product_post_package", {"project_dir": str(folder), "run": run.name, "draft": bad}),
            ("export_product_post_package", {"project_dir": str(folder), "run": str(run)}))
        self.assertFalse(ok or ok2 or ok3 or ok4 or ok6, (made, again, mine, kept, by_path))
        self.assertEqual(made["package"]["source"], "offline")
        self.assertTrue(made["folder"].endswith(f"post_package{os.sep}{run.name}"))
        self.assertEqual([Path(file).name for file in made["files"]],
                         ["tiktok.txt", "facebook_reels.txt", "youtube_shorts.txt", "pinned_comment.txt", "post_package.json"])
        self.assertTrue(all(Path(file).is_file() for file in made["files"]))
        self.assertIn(f"Link mua: {LINK}", made["package"]["pinned_comment"])
        self.assertEqual((mine["package"]["source"], kept["package"]["source"]), ("ai", "ai"), "kept until remade")
        self.assertTrue(ok5)
        self.assertIn("SHORTS_CTA", refused)
        self.assertEqual(by_path["run"], run.name)
        self.assertEqual(sku.read_project(folder)["renders"][0]["post_package"], f"post_package/{run.name}")

    def test_refusals(self):
        folder = self.project()
        other = self.project(name="Bình")
        self.finished(other)
        unfinished = folder / "run-aaaaaaaaaaaa" / ".dubflow-work"
        unfinished.mkdir(parents=True)
        results = self.rpc(
            ("export_product_post_package", {"project_dir": str(folder), "run": "run-aaaaaaaaaaaa"}),
            ("export_product_post_package", {"project_dir": str(folder), "run": "run-1"}),
            ("export_product_post_package", {"project_dir": str(folder), "run": str(other / "run-0123456789ab")}),
            ("export_product_post_package", {"project_dir": str(folder), "run": "run-0123456789ab", "remake": True,
                                             "draft": {"tiktok": {}, "facebook": {}, "youtube": {}}}),
            ("export_product_post_package", {"project_dir": str(self.results), "run": "run-0123456789ab"}))
        self.assertTrue(all(error for error, _ in results), results)
        self.assertIn("RUN_NOT_FINISHED", results[0][1])
        self.assertIn("BAD_RUN", results[1][1])
        self.assertIn("nằm trong dự án này", results[2][1])

    def test_no_key_ever_reaches_a_package_or_the_project(self):
        folder = self.project()
        self.finished(folder)
        with mock.patch.dict(os.environ, {"DUBFLOW_AI_KEY": FAKE_KEY}):
            (error, made), = self.rpc(("export_product_post_package", {"project_dir": str(folder), "run": "run-0123456789ab"}))
        self.assertFalse(error, made)
        for path in [*(folder / "post_package").rglob("*"), folder / "product.json"]:
            if path.is_file():
                self.assertNotIn(FAKE_KEY, path.read_text(encoding="utf-8"), path)
        self.assertNotIn(FAKE_KEY, json.dumps(made))


if __name__ == "__main__":
    unittest.main()
