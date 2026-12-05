"""``python -B -m engine.dubflow.package``; last stdout line is ASCII JSON."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

from engine.dubflow.product.job import probe_duration_ms
from engine.dubflow.product.speaker import VieNeuSpeaker
from engine.dubflow.tts import cloud_narration
from .job import CANCEL_FILE, PackageError, Status, load_spec, probe_video, run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m engine.dubflow.package")
    for name in ("spec", "output-dir", "app-root", "model-root", "ffmpeg", "ffprobe"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--cpu-only", action="store_true")
    # Issue #1147: the profile's cloud voice and its key plan (cloud_narration); the keys come in the environment
    parser.add_argument("--vibi", type=Path)
    args = parser.parse_args(argv)
    cloud, voice_note = cloud_narration.load(args.vibi)  # the voice keys leave the environment before FFmpeg starts
    try:
        spec = load_spec(args.spec)
        if spec.video.parent.resolve() != args.output_dir.resolve():
            raise PackageError("Thư mục đóng gói không khớp video")
        producer = hashlib.sha256()
        for name in ("production-cpu-v1.json", "production-vieneu-v1.json"):
            profile = args.app_root / "models" / "manifests" / name
            if profile.is_file():
                producer.update(profile.read_bytes())
    except PackageError as error:
        work = args.output_dir / ".dubflow-work" / "package"
        work.mkdir(parents=True, exist_ok=True)
        status = Status(work / "status.json")
        status.write(state="FAILED", message=error.message)
        print(json.dumps(status.value, ensure_ascii=True))
        return 1
    told: list[Status] = []

    def tell(note: str) -> None:
        if told:
            told[0].write(message=note, voice_note=note)
    speech = None
    if cloud is not None:
        # Issue #1147: the opening and closing lines, planned before the first is paid for; a cloud voice has its own
        # identity in the checkpoints, apart from VieNeu's.
        from engine.dubflow.product import script
        cancel = args.output_dir / ".dubflow-work" / "package" / CANCEL_FILE
        speech, voice_note = cloud.choose(cloud_narration.sentences((spec.intro, spec.outro), script.sentences),
                                          model_root=args.model_root, ffmpeg=args.ffmpeg, error=PackageError,
                                          cancelled=cancel.exists, on_switch=tell)
        if speech is not None:
            producer = hashlib.sha256(cloud.producer.encode("utf-8"))

    def speaker(status: Status):
        told[:] = [status]
        if voice_note:
            status.write(message=voice_note, voice_note=voice_note)
        if speech is not None:
            return speech
        return VieNeuSpeaker(args.app_root, args.model_root, args.ffmpeg, spec.voice_id, cpu_only=args.cpu_only, status=status,
                             speed=spec.speed)
    result = run(spec, speaker=speaker, probe=lambda path: probe_duration_ms(args.ffprobe, path),
                 measure=lambda path: probe_video(args.ffprobe, path), ffmpeg=args.ffmpeg,
                 producer_key=producer.hexdigest())
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["state"] == "COMPLETED" else 1


if __name__ == "__main__":
    sys.exit(main())
