"""python -m engine.dubflow.docu {context,check,narrate,plan,reframe,cover,slices,options,transcribe,render,keep-render,edit-draft,capcut,
brief,source,archive-search,archive-download,plan-options,cta-voice}; the last stdout line is ASCII JSON."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

from engine.dubflow.product.job import probe_duration_ms
from . import capcut_draft, context, filmvoice, narration, overlays, roughcut, script, transcribe, visual
from .project import DocuError, load_spec, script_path, spec_path, write_json

# Kokoro speaks English only (#1183).
GERMAN_NEEDS_CLOUD = ("Phim tiếng Đức cần giọng đọc đám mây đọc được tiếng Đức (ElevenLabs hoặc Vibi.pro, language_code de); "
                      "giọng Kokoro trên máy chỉ đọc tiếng Anh")


def _narrate(args: argparse.Namespace) -> dict[str, object]:
    from engine.dubflow.tts import kokoro

    run_dir = args.run_dir
    spec = load_spec(spec_path(run_dir))
    script_value = script.load_draft(script_path(run_dir))
    if args.vibi is not None:
        return _narrate_vibi(args, run_dir, script_value, spec.language)
    if spec.language != "en":
        raise DocuError(GERMAN_NEEDS_CLOUD)
    wrong = filmvoice.problem(None, spec.language, script_value)  # #1281: a German script and the English voices
    if wrong:
        raise DocuError(wrong)
    profile = args.app_root / kokoro.PROFILE_PATH
    producer = hashlib.sha256(profile.read_bytes()).hexdigest() if profile.is_file() else ""

    def speaker(report):
        def progress(_artifact: str, done: int, total: int) -> None:
            report(f"Đang tải giọng đọc tiếng Anh lần đầu: {done // 1_000_000}/{total // 1_000_000} MB")
        try:
            return kokoro.KokoroSpeaker(args.app_root, args.model_root, args.voice, speed=args.speed, progress=progress)
        except kokoro.KokoroError as error:
            raise DocuError(error.message) from error
    return narration.run(run_dir, script_value, speaker=speaker, voice_id=args.voice, speed=args.speed,
                         ffmpeg=args.ffmpeg, producer=producer)


def _narrate_vibi(args: argparse.Namespace, run_dir: Path, script_value: dict, film: str = "en") -> dict[str, object]:
    """The narration in a Vibi.pro voice (#632), or an ElevenLabs voice with the user's ElevenLabs key: settings in a JSON
    file (with the key ``plan``, Issue #1146), the keys in DUBFLOW_VIBI_KEY and DUBFLOW_ELEVENLABS_KEY. The saved key that
    covers the whole script reads it. The script must be in the voice's language (#1175), or in the film's own when it
    is German (#1183), whose numbers the voice gets in words."""
    from engine.dubflow.tts import vibi, voice_plan

    keys = vibi.take_keys()
    try:
        document = json.loads(args.vibi.read_text(encoding="utf-8"))
        settings = vibi.VoiceSettings.from_mapping(document)
        options = voice_plan.job_options(document.get("plan") if isinstance(document, dict) else None)
        if "service" in options:  # One job's service: the narration's identity is that service's voice.
            settings = voice_plan.for_service(settings, options["service"])
    except (OSError, ValueError) as error:
        raise DocuError(f"Không đọc được cài đặt giọng Vibi.pro ({type(error).__name__}: {str(error)[:120]})") from error
    except vibi.VibiError as error:
        raise DocuError(error.message) from error
    # #1281: the voice must speak the film's language and the script's (an English voice never reads a German film).
    wrong = filmvoice.problem({"provider": settings.provider, "voice_id": settings.voice_id, "voice_name": settings.voice_name,
                               "model_id": settings.model_id, "language_code": settings.language_code}, film, script_value)
    if wrong:
        raise DocuError(wrong)
    language = script.film_language(film) if film != "en" else script.narration_language(settings.language_code, settings.model_id)
    cancel = run_dir / ".dubflow-work" / "narration" / "cancel"
    cache_root = args.model_root / "vibi-cache"

    def speaker(report):
        try:
            texts = [piece.said for piece in narration.plan(script_value, language, film)]
            planned = voice_plan.plan(settings, keys, texts, cache=vibi.AudioCache(cache_root), **options, on_switch=report)
            report(" ".join(planned.notes))
            print(json.dumps({"voice_plan": planned.summary()}, ensure_ascii=True), file=sys.stderr)
            return vibi.VibiSpeaker(planned.settings, "", args.ffmpeg, cache_root=cache_root, client=planned.client,
                                    cancelled=cancel.exists)
        except vibi.VibiError as error:
            raise DocuError(error.message) from error

    class _Speaker:
        """Vibi.pro's and ElevenLabs' errors as the page's plain messages."""

        def __init__(self, inner):
            self.inner = inner
            self.sample_rate = inner.sample_rate

        def speak(self, text):
            try:
                return self.inner.speak(text)
            except vibi.VibiError as error:
                raise DocuError(error.message) from error

        def close(self):
            self.inner.close()
    return narration.run(run_dir, script_value, speaker=lambda report: _Speaker(speaker(report)), voice_id=settings.label(),
                         speed=settings.speed, ffmpeg=args.ffmpeg, producer="vibi:" + settings.identity(), language=language,
                         film=film)


def _plan(args: argparse.Namespace) -> dict[str, object]:
    spec = load_spec(spec_path(args.run_dir))
    profile = args.app_root / visual.OCR_PROFILE
    if args.no_ocr or not profile.is_file():
        scanner, identity = None, None
    else:
        from engine.dubflow.ocr import caption_scan
        from engine.dubflow.models.runtime import ensure_model_profile

        manifest = json.loads(profile.read_text(encoding="utf-8"))
        identity = {"recipe": caption_scan.SCAN_RECIPE, "profile": hashlib.sha256(profile.read_bytes()).hexdigest()}

        def scanner():
            ensure_model_profile(profile, args.model_root)
            from engine.dubflow.ocr import runtime
            return runtime.text_detector(args.model_root / manifest["model_path"], args.ffmpeg, app_root=args.app_root,
                                         model_root=args.model_root)
    from . import faces, look
    face_profile = args.app_root / faces.PROFILE
    facer = None
    if face_profile.is_file():
        def detector() -> faces.Detector:
            from engine.dubflow.models.runtime import ensure_model_profile
            from engine.dubflow.ocr import runtime

            ensure_model_profile(face_profile, args.model_root)
            manifest = json.loads(face_profile.read_text(encoding="utf-8"))
            return runtime.face_detector(args.model_root / manifest["model_path"], app_root=args.app_root,
                                         model_root=args.model_root)
        facer = faces.facer(args.ffmpeg, detector)
    return visual.run(args.run_dir, spec, ffmpeg=args.ffmpeg, scanner=scanner, ocr_identity=identity,
                      looker=look.looker(args.ffmpeg), facer=facer)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m engine.dubflow.docu")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("context", help="write each source's source_context.json")
    build.add_argument("--spec", type=Path, required=True)
    build.add_argument("--ffprobe", type=Path, required=True)
    verify = commands.add_parser("check", help="validate a draft and publish documentary_script.json")
    verify.add_argument("--run-dir", type=Path, required=True)
    verify.add_argument("--script", type=Path, required=True)
    speak = commands.add_parser("narrate", help="speak documentary_script.json into narration.wav and its timeline")
    for name in ("run-dir", "app-root", "model-root", "ffmpeg"):
        speak.add_argument(f"--{name}", type=Path, required=True)
    speak.add_argument("--voice", required=True)
    speak.add_argument("--speed", type=float, default=1.0)
    speak.add_argument("--vibi", type=Path, help="a Vibi.pro or ElevenLabs voice's settings (JSON) instead of the on-device voice")
    visuals = commands.add_parser("plan", help="cut the sources into the visual plan the rough cut follows")
    for name in ("run-dir", "app-root", "model-root", "ffmpeg"):
        visuals.add_argument(f"--{name}", type=Path, required=True)
    visuals.add_argument("--no-ocr", action="store_true", help="skip the caption scan")
    cut = commands.add_parser("render", help="render the visual plan and the narration into documentary.mp4")
    for name in ("run-dir", "ffmpeg", "ffprobe"):
        cut.add_argument(f"--{name}", type=Path, required=True)
    reframe = commands.add_parser("reframe", help="change the framing look; the plan's slices and scans stay")
    reframe.add_argument("--run-dir", type=Path, required=True)
    reframe.add_argument("--preset", required=True)
    cover = commands.add_parser("cover", help="set one source's caption band and logo boxes by hand")
    cover.add_argument("--run-dir", type=Path, required=True)
    cover.add_argument("--source", required=True)
    cover.add_argument("--band", required=True, help='JSON: {"top": 0.8, "bottom": 0.95} or null')
    cover.add_argument("--logos", required=True, help="JSON: [[x, y, w, h], ...]")
    cuts = commands.add_parser("slices", help="save the cuts edited in Chỉnh sửa: trimmed, swapped, removed, replaced, own cover")
    cuts.add_argument("--run-dir", type=Path, required=True)
    cuts.add_argument("--request", type=Path, required=True, help='JSON file: {"scenes": [{"scene_id", "slices": [...]}]}')
    options = commands.add_parser("options", help="what the rough cut draws and plays: number cards, captions, music bed")
    options.add_argument("--run-dir", type=Path, required=True)
    options.add_argument("--graphics", choices=("true", "false"))
    options.add_argument("--captions", choices=("true", "false"))
    options.add_argument("--music", choices=("generated", "file", "none"))
    options.add_argument("--music-path")
    options.add_argument("--sfx", choices=("true", "false"))
    options.add_argument("--mix", choices=overlays.MIX_CHOICES)
    options.add_argument("--caption-size", choices=overlays.CAPTION_SIZES)
    listen = commands.add_parser("transcribe", help="recognise a plain video's speech into transcript.json")
    listen.add_argument("--video", type=Path, required=True)
    listen.add_argument("--out-dir", type=Path, required=True)
    for name in ("app-root", "model-root", "ffmpeg"):
        listen.add_argument(f"--{name}", type=Path, required=True)
    listen.add_argument("--language", default="zh", choices=("zh", "en"))
    keep = commands.add_parser("keep-render", help="keep documentary.mp4 as renders/<name>.mp4 with its plan, options and mix report")
    keep.add_argument("--run-dir", type=Path, required=True)
    keep.add_argument("--name", required=True)
    layered = commands.add_parser("edit-draft", help="install the layered Chỉnh sửa draft from a full render and the clean film")
    for name in ("run-dir", "ffmpeg", "ffprobe"):
        layered.add_argument(f"--{name}", type=Path, required=True)
    layered.add_argument("--full", required=True, help="the full render's name (renders/<name>.mp4)")
    layered.add_argument("--clean", help="the picture+voice render's name; default: documentary.mp4 as last rendered")
    capcut = commands.add_parser("capcut", help="write the rough cut as a CapCut draft and list it in CapCut")
    capcut.add_argument("--run-dir", type=Path, required=True)
    capcut.add_argument("--root", type=Path, help="CapCut's draft folder (default: CapCut's own)")
    # #1185: the page's AI writes a German film from the brief MCP's get_script_brief gives (rules, budgets, facts).
    brief = commands.add_parser("brief", help="the script brief of a project (as MCP get_script_brief)")
    brief.add_argument("--run-dir", type=Path, required=True)
    # #1203: the page's still pictures, screen recordings and licensed archive files, prepared as MCP's add_sources does.
    one = commands.add_parser("source", help="one source's spec entry: a still's clip, a screen recording, an archive file's credit")
    for name in ("run-dir", "app-root", "model-root", "ffmpeg", "ffprobe", "item"):
        one.add_argument(f"--{name}", type=Path, required=True)
    one.add_argument("--id", required=True)
    one.add_argument("--language", default="zh", choices=("zh", "en"))
    found = commands.add_parser("archive-search", help="search Wikimedia Commons and the Internet Archive (official APIs)")
    found.add_argument("--query", required=True)
    found.add_argument("--source", default="all", choices=("all", "commons", "archive"))
    found.add_argument("--media", default="image", choices=("image", "video"))
    found.add_argument("--limit", type=int, default=20)
    fetch = commands.add_parser("archive-download", help="download one licensed archive file with its info.json")
    fetch.add_argument("--source", required=True, choices=("commons", "archive"))
    fetch.add_argument("--id", required=True)
    fetch.add_argument("--folder", type=Path, help="default Videos\\DubFlow Sources, as MCP's download_archive_item")
    fetch.add_argument("--file")
    # Issue #1223: the CTA lines in the narration's own voice; a cloud voice's keys come in the environment, from the app.
    lines = commands.add_parser("cta-voice", help="read the project's CTA lines in its narration's voice (cached by text)")
    for name in ("run-dir", "app-root", "model-root", "ffmpeg"):
        lines.add_argument(f"--{name}", type=Path, required=True)
    lines.add_argument("--vibi", type=Path, help="the narration's cloud voice settings (JSON), as the app copied them")
    knobs = commands.add_parser("plan-options", help="the project's plan options (#1202); --set changes some")
    knobs.add_argument("--run-dir", type=Path, required=True)
    knobs.add_argument("--set", type=Path, help="JSON file: {option: value or null}")
    args = parser.parse_args(argv)
    try:
        if args.command == "context":
            run_dir = args.spec.parent.parent
            spec = load_spec(args.spec)
            sources = context.build_all(run_dir, spec, lambda path: probe_duration_ms(args.ffprobe, path))
            result: dict[str, object] = {"state": "COMPLETED", "message": "", "sources": sources}
        elif args.command == "reframe":
            result = {"state": "COMPLETED", "message": "", **visual.reframe(args.run_dir, args.preset)}
        elif args.command == "cover":
            try:
                band, logos = json.loads(args.band), json.loads(args.logos)
            except ValueError as error:
                raise DocuError("Dữ liệu vùng che không hợp lệ") from error
            result = {"state": "COMPLETED", "message": "", **visual.set_cover(args.run_dir, args.source, band, logos)}
        elif args.command == "slices":
            try:
                request = json.loads(args.request.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                raise DocuError("Dữ liệu lát cắt không hợp lệ") from error
            result = {"state": "COMPLETED", "message": "", **visual.edit_slices(args.run_dir, request)}
        elif args.command == "options":
            flag = {"true": True, "false": False, None: None}
            chosen = overlays.save_options(args.run_dir, graphics=flag[args.graphics], captions=flag[args.captions],
                                           music_path=args.music_path, music=args.music, sfx=flag[args.sfx], mix=args.mix,
                                           caption_size=args.caption_size)
            result = {"state": "COMPLETED", "message": "", "options": overlays.describe(chosen)}
        elif args.command == "transcribe":
            path = transcribe.transcribe(args.video, args.out_dir, app_root=args.app_root, model_root=args.model_root,
                                         ffmpeg=args.ffmpeg, language=args.language)
            result = {"state": "COMPLETED", "message": "", "transcript": str(path)}
        elif args.command == "keep-render":
            from . import clean_tools
            from .project import work_dir
            status = json.loads((work_dir(args.run_dir) / "render" / "status.json").read_text(encoding="utf-8"))
            if status.get("state") != "COMPLETED":
                raise DocuError("Chưa có bản dựng hoàn chỉnh để giữ lại")
            saved = clean_tools.save_render(args.run_dir, args.name, status)
            if isinstance(status.get("overlays"), dict):
                # What this render burned in, not the options saved since (they may have changed after it).
                info_path = args.run_dir / clean_tools.RENDERS / f"{saved['name']}.json"
                info = json.loads(info_path.read_text(encoding="utf-8"))
                info["options"] = {**(info.get("options") or {}), **status["overlays"]}
                write_json(info_path, info)
            result = {"state": "COMPLETED", "message": "", **saved}
        elif args.command == "edit-draft":
            from . import edit_layers
            result = {"state": "COMPLETED", "message": "", **edit_layers.build(args.run_dir, full=args.full, clean=args.clean,
                                                                                ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)}
        elif args.command == "source":
            from . import intake
            try:
                item = json.loads(args.item.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                raise DocuError("Dữ liệu nguồn không hợp lệ") from error
            notes: list[str] = []
            entry = intake.prepare_source(args.run_dir, args.id, item, app_root=args.app_root, model_root=args.model_root,
                                          ffmpeg=args.ffmpeg, ffprobe=args.ffprobe, language=args.language, notes=notes)
            result = {"state": "COMPLETED", "message": "", "source": entry, "notes": notes}
        elif args.command == "archive-search":
            from . import archives
            result = {"state": "COMPLETED", "message": "", **archives.search(args.query, source=args.source, media=args.media,
                                                                             limit=args.limit)}
        elif args.command == "archive-download":
            from . import archives, intake
            result = {"state": "COMPLETED", "message": "", **archives.download(args.source, args.id, file=args.file,
                                                                               folder=args.folder or intake.default_base() / "DubFlow Sources")}
        elif args.command == "plan-options":
            from . import planopts
            if args.set is not None:
                try:
                    changes = json.loads(args.set.read_text(encoding="utf-8"))
                except (OSError, ValueError) as error:
                    raise DocuError("Dữ liệu tùy chọn không hợp lệ") from error
                planopts.save(args.run_dir, changes)
            result = {"state": "COMPLETED", "message": "", "options": planopts.describe(args.run_dir)}
        elif args.command == "brief":
            from . import intake
            result = {"state": "COMPLETED", "message": "", "brief": intake.script_brief(args.run_dir)}
        elif args.command == "capcut":
            exported = capcut_draft.export(args.run_dir, load_spec(spec_path(args.run_dir)), root=args.root or capcut_draft.default_root())
            result = {"state": "COMPLETED", "message": "", **exported}
        elif args.command == "render":
            from engine.dubflow.media import encoders as h264
            from . import stagetime
            with stagetime.Stage("render_rough_cut", args.run_dir) as stage:  # #1289
                result = roughcut.run(args.run_dir, load_spec(spec_path(args.run_dir)), ffmpeg=args.ffmpeg,
                                      probe=lambda video: roughcut.probe_display(args.ffprobe, video),
                                      encoders=h264.h264_encoders(args.ffmpeg))
            result = {**result, "timing": stage.timing}
            print(json.dumps(result, ensure_ascii=True))
            return 0 if result.get("state") == "COMPLETED" else 1
        elif args.command == "cta-voice":
            from . import cta
            from .project import work_dir
            cancel = work_dir(args.run_dir) / cta.FOLDER / "cancel"
            result = cta.make_voice(args.run_dir, ffmpeg=args.ffmpeg, model_root=args.model_root, app_root=args.app_root,
                                    settings_path=args.vibi, cancelled=cancel.exists)
            print(json.dumps(result, ensure_ascii=True))
            return 0 if result.get("state") == "COMPLETED" else 1
        elif args.command in ("narrate", "plan"):
            if args.command == "narrate":
                result = _narrate(args)
            else:
                from . import stagetime
                with stagetime.Stage("plan_visuals", args.run_dir) as stage:  # #1289
                    result = _plan(args)
                result = {**result, "timing": stage.timing}
            print(json.dumps(result, ensure_ascii=True))
            return 0 if result.get("state") == "COMPLETED" else 1
        else:
            spec = load_spec(spec_path(args.run_dir))
            result = script.check(script.load_draft(args.script), spec, script.load_contexts(args.run_dir, spec))
            write_json(script_path(args.run_dir), result)
    except DocuError as error:
        print(json.dumps({"state": "FAILED", "message": error.message}, ensure_ascii=True))
        return 1
    print(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
