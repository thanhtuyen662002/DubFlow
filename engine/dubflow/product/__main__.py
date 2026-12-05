"""``python -m engine.dubflow.product``: render the product videos a spec describes.

Progress goes to ``<output>/.dubflow-work/status.json``; the last stdout line
is the final status as JSON.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from .job import CANCEL_FILE, ProductError, Status, load_spec, probe_duration_ms, probe_has_sound, probe_size, run
from .speaker import cached_vieneu
from engine.dubflow.support import engine_lock
from engine.dubflow.tts import cloud_narration


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    finally:
        engine_lock.release_all()  # the run is settled by now; the process ends right after


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m engine.dubflow.product")
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--app-root", type=Path, required=True)
    parser.add_argument("--model-root", type=Path, required=True)
    parser.add_argument("--ffmpeg", type=Path, required=True)
    parser.add_argument("--ffprobe", type=Path, required=True)
    parser.add_argument("--cpu-only", action="store_true")
    # the desktop's background library: a background proven to be its own copy there may sit below a junctioned data folder
    parser.add_argument("--library-dir", type=Path)
    # Issue #1147: the profile's cloud voice and its key plan (cloud_narration); the keys come in the environment
    parser.add_argument("--vibi", type=Path)
    args = parser.parse_args(argv)
    # The user's AI key for this job only (as for translation); out of the environment before FFmpeg starts.
    ai_key = os.environ.pop("DUBFLOW_AI_KEY", "") or ""
    cloud, voice_note = cloud_narration.load(args.vibi)  # the voice keys leave the environment here too
    output = args.output_dir.absolute()
    try:
        # F3: held until this process ends, however it ends; the host reads a free lock as "the engine is gone"
        engine_lock.hold(output / ".dubflow-work")
    except engine_lock.EngineBusy:
        print(json.dumps({"schema_version": 1, "state": "BUSY", "message": "Lần tạo này đang chạy ở tiến trình khác."},
                         ensure_ascii=True))
        return 3
    try:
        spec = load_spec(args.spec, args.library_dir)
    except ProductError as error:
        work = output / ".dubflow-work"
        work.mkdir(parents=True, exist_ok=True)
        status = Status(work / "status.json", 0)
        status.write(state="FAILED", message=error.message)
        print(json.dumps(status.value))
        return 1

    told: list[Status] = []

    def tell(note: str) -> None:
        if told:
            told[0].write(message=note, voice_note=note)
    speech = None
    if cloud is not None:
        # Every sentence the run may read, planned before the first is paid for (Issue #1147).
        from . import speech
        # A cloud voice reads numbers itself; each [display|spoken] as its spoken part (Issue #1153).
        texts = cloud_narration.sentences((text for number, text in enumerate(spec.variants, 1) if not spec.only or number in spec.only),
                                          lambda text: [line.spoken for line in speech.lines(text, read_numbers=False)])
        speech, voice_note = cloud.choose(texts, model_root=args.model_root, ffmpeg=args.ffmpeg, error=ProductError,
                                          cancelled=lambda: (output / ".dubflow-work" / CANCEL_FILE).exists(), on_switch=tell)

    def speaker(status: Status):
        told[:] = [status]
        if voice_note:
            status.write(message=voice_note, voice_note=voice_note)
        if speech is not None:
            return speech
        return cached_vieneu(args.app_root, args.model_root, args.ffmpeg, spec.voice_id, cpu_only=args.cpu_only, status=status,
                             speed=spec.speed)

    inspect = None
    if spec.mastering is not None:
        from engine.dubflow.mastering import analysis

        def inspect(path: Path) -> analysis.StreamInfo:
            return analysis.probe(args.ffprobe, path)
    vision = None
    if spec.mastering is not None:
        vision = vision_factory(spec.editorial, ai_key)
    scanner, identity = text_detector(args.app_root, args.model_root, args.ffmpeg) if spec.clean is not None else (None, None)
    packages: list[dict] = []

    def after() -> None:
        # #1114: a project's run that made videos gets its post package (an earlier one, maybe the AI's, is kept)
        from .post import after_render
        package = after_render(output)
        if package is not None:
            packages.append(package)
    result = run(spec, output, speaker=speaker, probe=lambda path: probe_duration_ms(args.ffprobe, path),
                 measure=lambda path: probe_size(args.ffprobe, path), has_sound=lambda path: probe_has_sound(args.ffprobe, path),
                 ffmpeg=args.ffmpeg, inspect=inspect, vision=vision,
                 scanner=scanner, ocr_identity=identity, after=after,
                 voice_identity=cloud.producer if speech is not None else None)
    if packages:
        result = {**result, "post_package": packages[0]}
    _record_render(output, len(spec.variants), str(result.get("state") or "UNKNOWN"))
    print(json.dumps(result))
    return 0 if result["state"] == "COMPLETED" else 1


def _record_render(output: Path, variants: int, state: str) -> None:
    """A project's run: its final state in product.json's render history, whoever started it (the app writes the same
    again when the process ends; a run an MCP client started has only this). Never fails the run."""
    folder = output.parent
    if not (folder / "product.json").is_file():
        return
    try:
        from .project import record_render
        record_render(folder, output.name, variants, state)
    except Exception:  # noqa: BLE001 - the videos are made; the history is bookkeeping
        pass


def text_detector(app_root: Path, model_root: Path, ffmpeg: Path):
    """"Làm sạch hình" (#1110): DubFlow's text detector, made on first use, and its identity for the scan cache, as the
    documentary's clean framing uses them; (None, None) when the install has no detector profile."""
    import hashlib
    from engine.dubflow.docu.visual import OCR_PROFILE

    profile = app_root / OCR_PROFILE
    if not profile.is_file():
        return None, None
    from engine.dubflow.ocr import caption_scan

    manifest = json.loads(profile.read_text(encoding="utf-8"))
    identity = {"recipe": caption_scan.SCAN_RECIPE, "profile": hashlib.sha256(profile.read_bytes()).hexdigest()}

    def scanner():
        from engine.dubflow import resources
        from engine.dubflow.models.runtime import ensure_model_profile

        ensure_model_profile(profile, model_root)
        return caption_scan.CaptionScanner(model_root / manifest["model_path"], ffmpeg, threads=resources.cpu_threads(4))
    return scanner, identity


def vision_factory(editorial, key: str):
    """A maker of vision describers on the user's AI route, or None (no AI chosen, no key, or a text-only model)."""
    if editorial is None:
        return None
    from engine.dubflow.mastering import vision
    return vision.factory(editorial.ai, key, editorial.vision_budget)


if __name__ == "__main__":
    sys.exit(main())
