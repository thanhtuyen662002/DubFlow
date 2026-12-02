"""Reading detected text: PaddleOCR's PP-OCRv4 Chinese/English recogniser (ONNX, CTC), with numpy only (ADR-0062).

The detector (``caption_scan``) says where text is; trusses, cables and railings trip it too. Recognition reads the
characters, so a clean-picture check can tell a real caption, credit or watermark (Chinese characters, or at least
two letters or digits read with confidence) from a pattern that only looks like text. The model carries its own
character list in its metadata (``character``); the decoder adds the CTC blank first and a space last, as PaddleOCR.

Pre-processing follows PaddleOCR: the box is cut from the frame (BGR order, as PaddleOCR reads images), resized to
48 px high keeping its ratio, scaled to [-1, 1] and padded on the right to the batch's widest ratio. Boxes much
taller than wide (vertical text) are turned a quarter first.
"""
from __future__ import annotations

import math
from pathlib import Path
import re
from typing import Any, Sequence

PROFILE = "models/manifests/production-ocr-rec-v1.json"
HEIGHT = 48
MIN_WIDTH = 320
BATCH = 8
PAD = 0.15  # of the box height, around each detected box before reading it
CJK = re.compile(r"[㐀-鿿豈-﫿]")


def meaningful(text: str) -> bool:
    """Real text rather than a pattern read as text: two or more Chinese characters, or three or more letters or digits
    that are not one character repeated. Windows, grilles and brickwork read as a lone 口, 二 or 品, or as HH, PP; a real
    caption, credit or label (资料, 制片：130-…) has more."""
    text = text.strip()
    if len(CJK.findall(text)) >= 2:
        return True
    plain = re.sub(r"[^A-Za-z0-9]", "", text)
    return len(plain) >= 3 and len(set(plain.casefold())) >= 2


def resize(image: Any, width: int, height: int) -> Any:
    """Bilinear resize of an HxWxC uint8 image (no OpenCV in the bundled runtime)."""
    import numpy as np

    source = np.asarray(image, dtype=np.float32)
    rows, cols = source.shape[:2]
    if rows == height and cols == width:
        return source
    ys = (np.arange(height, dtype=np.float32) + 0.5) * rows / height - 0.5
    xs = (np.arange(width, dtype=np.float32) + 0.5) * cols / width - 0.5
    ys, xs = np.clip(ys, 0, rows - 1), np.clip(xs, 0, cols - 1)
    y0, x0 = np.floor(ys).astype(int), np.floor(xs).astype(int)
    y1, x1 = np.minimum(y0 + 1, rows - 1), np.minimum(x0 + 1, cols - 1)
    wy, wx = (ys - y0)[:, None, None], (xs - x0)[None, :, None]
    top = source[y0][:, x0] * (1 - wx) + source[y0][:, x1] * wx
    bottom = source[y1][:, x0] * (1 - wx) + source[y1][:, x1] * wx
    return top * (1 - wy) + bottom * wy


def normalize(crop: Any, width: int) -> Any:
    """One box image as the recogniser's input row: 48 px high, its ratio kept, padded to ``width``."""
    import numpy as np

    rows, cols = crop.shape[:2]
    target = min(width, max(1, int(math.ceil(HEIGHT * cols / max(1, rows)))))
    scaled = resize(crop, target, HEIGHT).transpose(2, 0, 1) / 255.0
    scaled = (scaled - 0.5) / 0.5
    padded = np.zeros((3, HEIGHT, width), dtype=np.float32)
    padded[:, :, :target] = scaled
    return padded


def decode(probs: Any, characters: Sequence[str]) -> list[tuple[str, float]]:
    """CTC best path: the most likely class per step, repeats merged, blanks (index 0) dropped; the score is the mean
    probability of the kept characters."""
    import numpy as np

    best = probs.argmax(axis=2)
    confidence = probs.max(axis=2)
    found = []
    for row, sure in zip(best, confidence):
        keep = np.ones(len(row), dtype=bool)
        keep[1:] = row[1:] != row[:-1]
        keep &= row != 0
        text = "".join(characters[int(index)] for index in row[keep] if 0 < int(index) < len(characters))
        found.append((text, float(sure[keep].mean()) if keep.any() else 0.0))
    return found


class Recognizer:
    """PP-OCRv4 recognition over ONNX Runtime (CPU)."""

    def __init__(self, model_path: Path, *, threads: int = 4, session: Any = None) -> None:
        if session is None:
            import onnxruntime

            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = threads
            options.inter_op_num_threads = 1
            session = onnxruntime.InferenceSession(str(model_path), options, providers=["CPUExecutionProvider"])
        self.session = session
        self.input_name = session.get_inputs()[0].name
        listed = session.get_modelmeta().custom_metadata_map.get("character", "").splitlines()
        self.characters = ["blank", *listed, " "]

    def read(self, rgb: Any, boxes: Sequence[Sequence[float]]) -> list[tuple[str, float]]:
        """(text, score) of each box [x, y, w, h] (fractions of ``rgb``'s frame)."""
        import numpy as np

        height, width = rgb.shape[:2]
        crops = []
        for x, y, w, h in boxes:
            pad = h * height * PAD
            left, top = max(0, int(x * width - pad)), max(0, int(y * height - pad))
            right, bottom = min(width, int(math.ceil((x + w) * width + pad))), min(height, int(math.ceil((y + h) * height + pad)))
            crop = rgb[top:bottom, left:right, ::-1]  # BGR, as PaddleOCR reads images
            if crop.shape[0] >= 1.5 * crop.shape[1]:
                crop = np.rot90(crop)
            crops.append(np.ascontiguousarray(crop))
        results: list[tuple[str, float]] = [("", 0.0)] * len(crops)
        order = sorted(range(len(crops)), key=lambda i: crops[i].shape[1] / max(1, crops[i].shape[0]))
        for start in range(0, len(order), BATCH):
            chunk = [i for i in order[start:start + BATCH] if crops[i].size]
            if not chunk:
                continue
            ratio = max(MIN_WIDTH / HEIGHT, *(crops[i].shape[1] / max(1, crops[i].shape[0]) for i in chunk))
            width_px = int(HEIGHT * ratio)
            batch = np.stack([normalize(crops[i], width_px) for i in chunk])
            probs = self.session.run(None, {self.input_name: batch})[0]
            for i, value in zip(chunk, decode(probs, self.characters)):
                results[i] = value
        return results
