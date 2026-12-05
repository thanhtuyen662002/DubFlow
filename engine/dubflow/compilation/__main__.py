"""python -m engine.dubflow.compilation; last stdout line is ASCII JSON."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

from engine.dubflow.product.job import Status, probe_duration_ms
from engine.dubflow.product.speaker import cached_vieneu
from engine.dubflow.support import engine_lock
from engine.dubflow.tts import cloud_narration
from .job import CompilationError, load_spec, probe_video, run


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    finally:
        engine_lock.release_all()  # the run is settled by now; the process ends right after


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m engine.dubflow.compilation")
    for name in ("spec", "output-dir", "app-root", "model-root", "ffmpeg", "ffprobe"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--cpu-only", action="store_true")
    # Issue #1147: the profile's cloud voice and its key plan (cloud_narration); the keys come in the environment
    parser.add_argument("--vibi", type=Path)
    args = parser.parse_args(argv)
    ai_key = os.environ.pop("DUBFLOW_AI_KEY", "") or ""  # the user's AI key for this job only, before FFmpeg starts
    cloud, voice_note = cloud_narration.load(args.vibi)  # the voice keys leave the environment here too
    try:
        # F3: held until this process ends, however it ends; the host reads a free lock as "the engine is gone"
        engine_lock.hold(args.output_dir / ".dubflow-work")
    except engine_lock.EngineBusy:
        # another engine is making this run: never a second one, and its status is left as it is
        print(json.dumps({"schema_version": 1, "state": "BUSY", "message": "Chương trình đang được dựng ở tiến trình khác."},
                         ensure_ascii=True))
        return 3
    try:
        spec = load_spec(args.spec)
        producer = hashlib.sha256()
        for name in ("production-cpu-v1.json", "production-vieneu-v1.json"):
            profile = args.app_root / "models" / "manifests" / name
            if profile.is_file():
                producer.update(profile.read_bytes())
    except CompilationError as error:
        work = args.output_dir / ".dubflow-work"
        work.mkdir(parents=True, exist_ok=True)
        status = Status(work / "status.json", 0)
        status.write(state="FAILED", message=error.message, path=None)
        print(json.dumps(status.value, ensure_ascii=True))
        return 1
    from .program import Program
    from engine.dubflow.product import script
    told: list[Status] = []
    chosen: list = []  # the planned cloud speaker, once the texts are known
    note = [voice_note]

    def tell(message: str) -> None:
        if told:
            told[0].write(message=message, voice_note=message)

    def plan(texts) -> None:
        """Issue #1147: every sentence the programme reads, planned before the first is paid for."""
        if cloud is not None and not chosen:
            speech, note[0] = cloud.choose(cloud_narration.sentences(texts, script.sentences), model_root=args.model_root,
                                           ffmpeg=args.ffmpeg, error=CompilationError, on_switch=tell,
                                           cancelled=lambda: (args.output_dir / ".dubflow-work" / "cancel").exists())
            chosen.append(speech)

    def speak(status: Status):
        told[:] = [status]
        if note[0]:
            status.write(message=note[0], voice_note=note[0])
        if chosen and chosen[0] is not None:
            return chosen[0]
        return cached_vieneu(args.app_root, args.model_root, args.ffmpeg, spec.voice_id, cpu_only=args.cpu_only, status=status,
                             speed=spec.speed)
    if cloud is not None and not isinstance(spec, Program):
        plan([spec.intro, *(item.lead for item in spec.items), spec.outro])
    # A cloud voice has its own identity in the parts' checkpoints, apart from VieNeu's. A programme's parts also key on
    # their narration's own audio, so its voice is named before the drafted lines are known.
    if cloud is not None and (isinstance(spec, Program) or chosen[0] is not None):
        producer = hashlib.sha256(cloud.producer.encode("utf-8"))
    if isinstance(spec, Program):
        from engine.dubflow.mastering import analysis, vision
        from .raw import run_program
        result = run_program(spec, args.output_dir, speaker=speak, probe=lambda path: probe_duration_ms(args.ffprobe, path),
                             inspect=lambda path: analysis.probe(args.ffprobe, path), ffmpeg=args.ffmpeg,
                             vision=vision.factory(spec.editorial.ai, ai_key, spec.editorial.vision_budget),
                             ask_text=vision.text_asker(spec.editorial.ai, ai_key), producer_key=producer.hexdigest(),
                             before_speech=plan if cloud is not None else None)
        print(json.dumps(result, ensure_ascii=True))
        return 0 if result["state"] == "COMPLETED" else 1
    result = run(spec, args.output_dir, speaker=speak,
        probe=lambda path: probe_duration_ms(args.ffprobe, path), measure=lambda path: probe_video(args.ffprobe, path),
        ffmpeg=args.ffmpeg, producer_key=producer.hexdigest())
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["state"] == "COMPLETED" else 1


if __name__ == "__main__":
    sys.exit(main())
