"""The PP-OCRv4 text detector for the documentary tools (ADR-0062, ADR-0077): ``CaptionScanner.detect`` on a pool of
sessions (``runtime.Pool``), safe to call from several threads at once.

``boxes`` gives what ``clean.detect`` gives (text boxes [x, y, w, h] in fractions of the frame, the frame padded with
black to the detector's multiple of 32) with less work per frame: the input tensor is filled through a 256-entry
table per channel straight into the padded size (the same float32 values as normalising a padded copy), and the
boxes carry no brightness signature, which only the caption scan of the dubbing product uses.

``CaptionScanner`` itself is left as it is: the dubbing product's caption scan cache is keyed by its file.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .caption_scan import MEAN, STD, CaptionScanner, TextBox, line_boxes


def _table() -> Any:
    """(256, 3) float32: (value / 255 - mean) / std per channel, computed as ``CaptionScanner.detect`` computes it."""
    import numpy as np

    mean, std = np.array(MEAN, np.float32), np.array(STD, np.float32)
    return (np.arange(256, dtype=np.float32)[:, None] / 255 - mean) / std


class TextDetector(CaptionScanner):
    """The detector on ``session`` (a ``runtime.Pool`` or one session); ``workers`` frames can run at once."""

    def __init__(self, session: Any, *, workers: int = 1, ffmpeg: Path | None = None, placement: Any = None) -> None:
        self.session = session
        self.input_name = session.get_inputs()[0].name
        self.ffmpeg = ffmpeg
        self.workers = max(1, int(workers))
        self.placement = placement
        self._lut = _table()

    def tensor(self, rgb: Any, height: int, width: int) -> Any:
        """The 1x3xHxW input of ``rgb`` padded with black to ``height`` x ``width``."""
        import numpy as np

        rows, cols = rgb.shape[:2]
        out = np.empty((1, 3, height, width), np.float32)
        for channel in range(3):
            plane = out[0, channel]
            plane[:rows, :cols] = self._lut[rgb[:, :, channel], channel]
            if rows < height:
                plane[rows:] = self._lut[0, channel]
            if cols < width:
                plane[:rows, cols:] = self._lut[0, channel]
        return out

    def boxes(self, rgb: Any) -> list[list[float]]:
        """Text boxes [x, y, w, h] (frame fractions, rounded as ``clean.detect`` rounds them) in one RGB frame."""
        height, width = rgb.shape[:2]
        pad_h, pad_w = (height + 31) // 32 * 32, (width + 31) // 32 * 32
        prob = self.session.run(None, {self.input_name: self.tensor(rgb, pad_h, pad_w)})[0][0, 0]
        prob_h, prob_w = prob.shape
        band = pad_h / height
        found = []
        for left, top, right, bottom in line_boxes(prob):
            box = TextBox(left / prob_w, band * top / prob_h, (right - left) / prob_w, band * (bottom - top) / prob_h)
            x, w = box.x * pad_w / width, box.w * pad_w / width
            if x >= 1 or box.y >= 1:
                continue
            found.append([round(x, 4), round(box.y, 4), round(min(w, 1 - x), 4), round(min(box.h, 1 - box.y), 4)])
        return found
