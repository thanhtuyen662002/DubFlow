"""H.264 encoder choice: the hardware encoders that really work here first, then the CPU encoders (media/README.md).

A GPU is an accelerator, never a correctness dependency (AGENTS.md). The shipped LGPL FFmpeg build has no libx264,
but it has every vendor's hardware encoder: NVIDIA NVENC, Intel Quick Sync (QSV), AMD AMF, and the hardware encoder
Windows exposes through Media Foundation for any of them. Each runs only with its own GPU and driver, so the app
encodes one small test picture with each, once per FFmpeg executable, with the same options a real encode uses.
The ones that work go in front of the CPU encoders, in this order:

    NVENC -> QSV -> AMF -> Media Foundation (hardware) -> OpenH264 -> Media Foundation (software)

Every caller keeps the rest of the chain as its fallback, so a driver that breaks mid-render still finishes on the
next encoder. ``DUBFLOW_ACCELERATOR=cpu`` (or the job's ``accelerator: cpu``) skips the hardware: OpenH264, then
Media Foundation.

Media Foundation in software encodes only Constrained Baseline H.264; at 8 Mb/s it turned water and foliage into
macroblock smear (#1075). Every other encoder here encodes High profile.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import threading
from typing import Sequence

NVENC = "h264_nvenc"
QSV = "h264_qsv"
AMF = "h264_amf"
# Not an FFmpeg name: h264_mf with "-hw_encoding 1", the GPU's own encoder behind Media Foundation.
MEDIA_FOUNDATION_HW = "h264_mf_hw"
OPENH264 = "libopenh264"
MEDIA_FOUNDATION = "h264_mf"
HARDWARE_ENCODERS: tuple[str, ...] = (NVENC, QSV, AMF, MEDIA_FOUNDATION_HW)
CPU_ENCODERS: tuple[str, ...] = (OPENH264, MEDIA_FOUNDATION)
ENV = "DUBFLOW_ACCELERATOR"

# The documentary film is the file uploaded to YouTube: about 20 Mb/s on textured 1080p30 footage, High profile.
# QSV and NVENC encode at a constant quality (they spend the bits where the picture needs them), the others at this
# average bitrate. Measured on a 16 s 1080p30 shot of water and foliage (SSIM against the lossless picture):
# Media Foundation software at 8 Mb/s 0.923; QSV ICQ 16 0.992 at 20.3 Mb/s; Media Foundation hardware at 20 Mb/s
# 0.990; OpenH264 High at 20 Mb/s 0.985 (media/README.md).
FILM_BITRATE = 20_000_000
FILM_QSV_QUALITY = 16
FILM_NVENC_QUALITY = 18
_LABELS = {NVENC: "GPU NVIDIA", QSV: "GPU Intel", AMF: "GPU AMD", MEDIA_FOUNDATION_HW: "GPU"}
_PROBE_SECONDS = 30
_CACHE: dict[tuple[str, str], bool] = {}
_LOCK = threading.Lock()


def _cpu_only(accelerator: str | None) -> bool:
    return (accelerator or "auto") == "cpu" or os.environ.get(ENV, "").strip().lower() == "cpu"


def probe_argv(ffmpeg: str | Path, encoder: str) -> list[str]:
    """One FFmpeg that encodes a test picture with ``encoder`` twice: the film's options and a render's.

    256x256: NVENC refuses frames smaller than its minimum (~145x49). NVENC's "-hwaccel cuda" proves the CUDA device
    opens too: FFmpeg fails a render outright when it cannot, rather than decoding on the CPU.
    """
    return [os.fspath(ffmpeg), "-hide_banner", "-v", "error", "-nostdin", *decode_args(encoder),
            "-f", "lavfi", "-i", "color=c=black:s=256x256:r=25:d=0.2",
            *film_args(encoder), "-f", "null", "-", *rate_args(encoder, 2_000_000), "-f", "null", "-"]


def available(ffmpeg: str | Path, encoder: str) -> bool:
    """Whether this FFmpeg can encode with ``encoder`` on this machine right now (cached per executable)."""
    key = (os.fspath(ffmpeg), encoder)
    with _LOCK:
        if key in _CACHE:
            return _CACHE[key]
        try:
            result = subprocess.run(probe_argv(ffmpeg, encoder), stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=_PROBE_SECONDS, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            usable = result.returncode == 0
        except (OSError, subprocess.SubprocessError, ValueError):
            usable = False
        _CACHE[key] = usable
        return usable


def nvenc_available(ffmpeg: str | Path) -> bool:
    """Whether this FFmpeg can encode H.264 on an NVIDIA GPU right now (cached per executable)."""
    return available(ffmpeg, NVENC)


def h264_encoders(ffmpeg: str | Path, accelerator: str | None = "auto") -> tuple[str, ...]:
    """Encoders to try in order: the hardware encoders that work here, then OpenH264 and Media Foundation."""
    if _cpu_only(accelerator):
        return CPU_ENCODERS
    return tuple(name for name in HARDWARE_ENCODERS if available(ffmpeg, name)) + CPU_ENCODERS


def decode_args(encoder: str) -> list[str]:
    """Input options for a video input: decode on the GPU alongside NVENC.

    Frames come back to system memory, so every CPU filter (blur, subtitles,
    overlays) still works; a codec the GPU cannot decode falls back to the CPU
    decoder inside FFmpeg.
    """
    return ["-hwaccel", "cuda"] if encoder == NVENC else []


def rate_args(encoder: str, bitrate: int | str) -> list[str]:
    """``-c:v``, rate control, profile and pixel format for ``encoder`` at an average ``bitrate`` (bits/s or "8M").

    The pixel format comes last on purpose: QSV and Media Foundation's hardware encoder take NV12 (the same 4:2:0
    picture as yuv420p), and an output option given later would override it.
    """
    value = _bits(bitrate)
    peak = ["-maxrate", str(value * 3 // 2), "-bufsize", str(value * 2)]
    if encoder == NVENC:
        # p4 is NVENC's balanced preset: several times real time on an RTX 3060.
        return ["-c:v", NVENC, "-b:v", str(bitrate), "-preset", "p4", "-tune", "hq", "-rc", "vbr", *peak,
                "-spatial-aq", "1", "-bf", "3", "-profile:v", "high", "-pix_fmt", "yuv420p"]
    if encoder == QSV:
        # veryslow is still about 4x real time at 1080p30 on an Iris Xe laptop.
        return ["-c:v", QSV, "-b:v", str(bitrate), *peak, "-preset", "veryslow", "-profile:v", "high", "-pix_fmt", "nv12"]
    if encoder == AMF:
        return ["-c:v", AMF, "-usage", "transcoding", "-quality", "quality", "-rc", "vbr_peak", "-b:v", str(bitrate), *peak,
                "-profile:v", "high", "-pix_fmt", "nv12"]
    if encoder == MEDIA_FOUNDATION_HW:
        # Media Foundation takes the profile as its number (100 = High); the software encoder refuses any profile.
        return ["-c:v", MEDIA_FOUNDATION, "-hw_encoding", "1", "-b:v", str(bitrate), "-profile:v", "100", "-pix_fmt", "nv12"]
    if encoder == OPENH264:
        return ["-c:v", OPENH264, "-b:v", str(bitrate), *peak, "-profile:v", "high", "-pix_fmt", "yuv420p"]
    # Media Foundation in software (Constrained Baseline only) or another FFmpeg encoder.
    return ["-c:v", encoder, "-b:v", str(bitrate), "-pix_fmt", "yuv420p"]


def film_args(encoder: str) -> list[str]:
    """The documentary film's encode at YouTube-upload quality (``FILM_BITRATE``): constant quality on QSV (ICQ) and
    NVENC (CQ, capped at twice the film's bitrate), the film's bitrate on every other encoder."""
    if encoder == QSV:
        return ["-c:v", QSV, "-global_quality", str(FILM_QSV_QUALITY), "-preset", "veryslow", "-profile:v", "high",
                "-pix_fmt", "nv12"]
    if encoder == NVENC:
        return ["-c:v", NVENC, "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", str(FILM_NVENC_QUALITY), "-b:v", "0",
                "-maxrate", str(FILM_BITRATE * 2), "-bufsize", str(FILM_BITRATE * 2), "-spatial-aq", "1", "-bf", "3",
                "-profile:v", "high", "-pix_fmt", "yuv420p"]
    return rate_args(encoder, FILM_BITRATE)


def label(encoder: str) -> str:
    """Vietnamese name shown in progress messages."""
    return _LABELS.get(encoder, "CPU")


def _bits(bitrate: int | str) -> int:
    if isinstance(bitrate, int):
        return bitrate
    text = str(bitrate).strip().upper()
    scale = {"K": 1_000, "M": 1_000_000}.get(text[-1:], 1)
    return int(float(text[:-1] if scale > 1 else text) * scale)


def ordered(encoders: Sequence[str], current: str) -> list[str]:
    """``current`` first, then the rest of ``encoders`` in their order."""
    return [current] + [name for name in encoders if name != current]


__all__ = ["AMF", "CPU_ENCODERS", "FILM_BITRATE", "HARDWARE_ENCODERS", "MEDIA_FOUNDATION", "MEDIA_FOUNDATION_HW", "NVENC",
           "OPENH264", "QSV", "available", "decode_args", "film_args", "h264_encoders", "label", "nvenc_available", "ordered",
           "probe_argv", "rate_args"]
