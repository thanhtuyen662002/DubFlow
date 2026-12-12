"""Faces in the footage (ADR-0064): the presenter and interview stretches a scene should not get unasked.

OpenCV YuNet (``face_detection_yunet_2023mar.onnx``, MIT, model profile ``production-face-yunet-v1``, downloaded on
first use from a pinned revision and checked against its SHA-256) runs on onnxruntime and numpy only. Each source is
read once a second at 640 px and the result is cached next to its context (``face_scan.json``).

A stretch shows a person when one face fills at least ``PRESENTER_HEIGHT`` of the frame's height for at least
``PRESENTER_MIN`` seconds in a row: a presenter, an interview, a talking head. Workers seen across a site, a crowd or
a face passing the camera stay below it. Calibrated on the Glass Sphere sources (2026-12-03): the Xinhua interview in
src_08 shows faces 0.36–0.42 of the frame high, score 0.9 and up.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

PROFILE = "models/manifests/production-face-yunet-v1.json"
FACE_RECIPE = "yunet-2023mar-640-v1"
FACE_FPS = 1.0
SIZE = 640  # the model's fixed input: frames are scaled to fit and padded
STRIDES = (8, 16, 32)
SCORE = 0.8
NMS_IOU = 0.3
PRESENTER_HEIGHT = 0.15
PRESENTER_MIN = 2.0
PAD = 0.5  # a span reaches half a sample past its first and last sample


def decode(outputs: dict[str, Any], threshold: float = SCORE) -> list[tuple[float, float, float, float, float]]:
    """Faces [(x, y, w, h, score)] in the 640 px input from YuNet's 12 outputs (as OpenCV's FaceDetectorYN reads
    them: score = sqrt(cls * obj), box centre offset per cell, log size per stride)."""
    import numpy as np

    found: list[tuple[float, float, float, float, float]] = []
    for stride in STRIDES:
        cols = SIZE // stride
        cls = np.clip(np.asarray(outputs[f"cls_{stride}"]).reshape(-1), 0.0, 1.0)
        obj = np.clip(np.asarray(outputs[f"obj_{stride}"]).reshape(-1), 0.0, 1.0)
        score = np.sqrt(cls * obj)
        box = np.asarray(outputs[f"bbox_{stride}"]).reshape(-1, 4)
        for index in np.nonzero(score >= threshold)[0]:
            row, col = divmod(int(index), cols)
            width, height = float(np.exp(box[index, 2]) * stride), float(np.exp(box[index, 3]) * stride)
            cx, cy = float((col + box[index, 0]) * stride), float((row + box[index, 1]) * stride)
            found.append((cx - width / 2, cy - height / 2, width, height, float(score[index])))
    return nms(found)


def nms(boxes: Sequence[tuple[float, float, float, float, float]], iou: float = NMS_IOU
        ) -> list[tuple[float, float, float, float, float]]:
    """The best-scoring box of every group overlapping by more than ``iou``."""
    kept: list[tuple[float, float, float, float, float]] = []
    for box in sorted(boxes, key=lambda item: -item[4]):
        if all(_iou(box, other) <= iou for other in kept):
            kept.append(box)
    return kept


def _iou(a: Sequence[float], b: Sequence[float]) -> float:
    left, top = max(a[0], b[0]), max(a[1], b[1])
    right, bottom = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    inter = max(0.0, right - left) * max(0.0, bottom - top)
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0


class Detector:
    """YuNet on onnxruntime; ``detect`` takes an RGB frame at most 640 px on its long side."""

    def __init__(self, model_path: Path, *, threads: int = 2, session: Any = None, workers: int = 1) -> None:
        if session is None:
            from engine.dubflow.ocr.runtime import cpu_session

            session = cpu_session(model_path, threads)
        self.session = session
        self.names = [output.name for output in session.get_outputs()]
        self.workers = max(1, int(workers))  # frames at once: ``session`` is a ``runtime.Pool`` of that many (ADR-0077)

    def detect(self, rgb: Any) -> list[tuple[float, float, float, float, float]]:
        import numpy as np

        height, width = rgb.shape[:2]
        if height > SIZE or width > SIZE:
            raise ValueError("frame larger than the face model's input")
        blob = np.zeros((SIZE, SIZE, 3), np.float32)
        blob[:height, :width] = rgb[:, :, ::-1]  # BGR, 0-255, padded at the right and the bottom
        outputs = dict(zip(self.names, self.session.run(None, {"input": blob.transpose(2, 0, 1)[None]})))
        return decode(outputs)


def read_ppm_header(stream: Any) -> tuple[int, int] | None:
    """Width and height from a binary PPM (P6) header, or None at the end of the stream."""
    fields: list[bytes] = []
    token = b""
    while len(fields) < 4:
        char = stream.read(1)
        if not char:
            return None
        if char.isspace():
            if token:
                fields.append(token)
                token = b""
        else:
            token += char
    if fields[0] != b"P6" or fields[3] != b"255":
        raise ValueError("unexpected frame format from FFmpeg")
    return int(fields[1]), int(fields[2])


def frames(ffmpeg: Path, video: Path, fps: float) -> Iterator[Any]:
    """RGB frames of ``video``, ``fps`` a second, scaled to fit 640 x 640; decoded on the GPU when it gives the same
    frames (#1289)."""
    from engine.dubflow.media import hwdecode

    yield from hwdecode.resilient(lambda decode: _frames(ffmpeg, video, fps, decode), hwdecode.for_video(ffmpeg, video))


def _frames(ffmpeg: Path, video: Path, fps: float, decode: Any) -> Iterator[Any]:
    import numpy as np
    from engine.dubflow.media import hwdecode

    command = [str(ffmpeg), "-nostdin", "-v", "error", *hwdecode.inputs(decode), "-i", str(video), "-an", "-sn", "-dn",
               "-vf", hwdecode.chain(decode, f"scale={SIZE}:{SIZE}:force_original_aspect_ratio=decrease:flags=area",
                                     drop=f"fps={fps:g}"), "-c:v", "ppm", "-f", "image2pipe", "pipe:1"]

    def take(stream: Any) -> Any:
        header = read_ppm_header(stream)
        if header is None:
            return None
        width, height = header
        data = stream.read(width * height * 3)
        return np.frombuffer(data, np.uint8).reshape(height, width, 3) if len(data) == width * height * 3 else None

    yield from hwdecode.read(command, decode, take)


def identity_of(video: Path) -> dict[str, Any]:
    stat = video.stat()
    return {"recipe": FACE_RECIPE, "video": str(video), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "fps": FACE_FPS}


def load(cache: Path, identity: dict[str, Any] | None = None) -> dict[str, Any] | None:
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(saved, dict) or not isinstance(saved.get("samples"), list):
        return None
    if identity is not None and saved.get("identity") != identity:
        return None
    return saved


def scan(video: Path, *, ffmpeg: Path, cache: Path, identity: dict[str, Any], detector: Callable[[], Detector],
         frame_source: Callable[..., Iterator[Any]] = frames, cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """Every ``1/FACE_FPS`` s that shows a face: [t, faces, largest face's height / frame height, its score, its centre
    x / width]. Cached by the video's identity; the model is loaded only when the cache misses."""
    from engine.dubflow.product.job import Cancelled
    from .project import write_json

    saved = load(cache, identity)
    if saved is not None:
        return saved
    from engine.dubflow.ocr.runtime import ordered_map

    model = detector()
    samples: list[list[float]] = []
    size: list[int] | None = None
    count = 0

    def frames_left() -> Iterator[Any]:
        for rgb in frame_source(ffmpeg, video, FACE_FPS):
            if cancelled():
                raise Cancelled()
            yield rgb

    def detected(rgb: Any) -> tuple[Any, list[tuple[float, float, float, float, float]]]:
        return rgb.shape, model.detect(rgb)

    for index, (shape, found) in enumerate(ordered_map(detected, frames_left(), getattr(model, "workers", 1))):
        count = index + 1
        height, width = int(shape[0]), int(shape[1])
        size = size or [width, height]
        if not found:
            continue
        x, _y, w, h, score = max(found, key=lambda box: box[3])
        samples.append([round(index / FACE_FPS, 3), len(found), round(h / height, 3), round(score, 3),
                        round((x + w / 2) / width, 3)])
    value = {"schema_version": 1, "identity": identity, "analysed": size, "frames": count, "samples": samples}
    write_json(cache, value)
    return value


def person_spans(scan_value: dict[str, Any] | None, *, height: float = PRESENTER_HEIGHT, least: float = PRESENTER_MIN
                 ) -> list[tuple[float, float]]:
    """The stretches where one face fills ``height`` of the frame for ``least`` s or more in a row."""
    times = sorted(float(s[0]) for s in (scan_value or {}).get("samples") or [] if len(s) >= 3 and float(s[2]) >= height)
    step = 1.0 / FACE_FPS
    runs: list[list[float]] = []
    for t in times:
        if runs and t - runs[-1][1] <= step + 1e-6:
            runs[-1][1] = t
        else:
            runs.append([t, t])
    return [(round(max(0.0, first - PAD * step), 3), round(last + PAD * step, 3))
            for first, last in runs if last - first + step >= least - 1e-6]


def facer(ffmpeg: Path, detector: Callable[[], Detector]) -> Callable[[Path, float, Path, Callable[[], bool]], dict[str, Any]]:
    """The plan's face scanner (``visual.Facer``) over the bundled FFmpeg; ``detector`` loads the model on first use."""
    loaded: list[Detector] = []

    def once() -> Detector:
        if not loaded:
            loaded.append(detector())
        return loaded[0]

    def run(video: Path, duration: float, cache: Path, cancelled: Callable[[], bool]) -> dict[str, Any]:
        return scan(video, ffmpeg=ffmpeg, cache=cache, identity=identity_of(video), detector=once, cancelled=cancelled)
    return run
