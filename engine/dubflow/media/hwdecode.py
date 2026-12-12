"""Video decoding on the GPU for DubFlow's frame reads, with frames identical to the CPU's (#1289).

The documentary scans read every source many times (shots, the frame scan, the look, layout and face scans, the text
scan of the clean framing, the plan check) and check_film reads the film. Decoding 4K VP9 in software was most of that
work: about 40 CPU seconds for 15 s of 4K60 footage, whatever the scan then did with the frames.

Here the GPU decodes through D3D11VA (Windows' own video API, any vendor's GPU), and each frame comes back to system
memory in the pixel format the CPU decoder gives (``hwdownload,format=nv12,format=yuv420p``). Every CPU filter after
it is unchanged, so its output is the CPU decode's, bit for bit. Scaling on the GPU (``vpp_qsv``, ``scale_d3d11``) is
not used: its pixels differ (a mean of 3.6 grey levels on a 4K frame scaled to 384 x 216), and every scan would change
with them. A frame-dropping filter (``fps``) runs on the GPU frames before the download, so a 1-frame-a-second scan
brings back one frame a second.

Measured on an i7-12700H (Iris Xe) with the shipped FFmpeg, CPU seconds for 15 s of 4K60 VP9 (``media/README.md``):

* the frame scan (every frame, 384 x 216 grey): 45.4 -> 22.5;
* the text scan (2 fps, 960 px RGB): 39.8 -> 2.8;
* the look scan (1 fps, grey): 40.8 -> 2.5; the layout scan (1 fps): 40.4 -> 1.1; the face scan (1 fps): 43.4 -> 2.3.

A video is decoded on the GPU only after its first ``CHECK_FRAMES`` frames hash the same both ways (``for_video``):
another driver, an odd stream, a 4:2:2 or full-range source, or a machine without D3D11VA keeps the CPU decoder. A read
that fails on the GPU part-way starts again on the CPU and skips the frames it already gave (``resilient``,
``run_or_cpu``); the video then stays on the CPU for the rest of the process. ``DUBFLOW_ACCELERATOR=cpu`` (or a job's
``accelerator: cpu``) keeps every read on the CPU.

One difference the first frames cannot show: where a stream's parameters change part-way (a joined file whose second
half is tagged BT.601, a new H.264 sequence header), the GPU decoder starts a new frame pool, and FFmpeg rebuilds the
filters for it ("Reconfiguring filter graph because ... hwaccel changed") even under ``-reinit_filter 0``, where the CPU
decoder's frames keep the old filters. A rebuilt ``scdet``, ``fps`` or ``select`` restarts its count, so the frames and
cuts after that point could differ. A GPU read therefore logs at FFmpeg's info level into a file read alongside its
frames (``read``, ``CHANGE``): FFmpeg writes that line before the first frame through the rebuilt filters, so the read
stops before giving such a frame, and the CPU read takes over from there. A whole run (shots, a render slice) is run
again on the CPU when its log has the line (``changed``).
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
from typing import IO, Any, Callable, Iterator, TypeVar

from .encoders import ENV

ACCEL = ("-hwaccel", "d3d11va", "-hwaccel_output_format", "d3d11")
# The CPU decoder's pixel format -> the format its GPU frames download in (then converted back, losslessly).
FORMATS = {"yuv420p": "nv12", "yuv420p10le": "p010le"}
CHECK_FRAMES = 6
_TIMEOUT = 120
# What FFmpeg logs (info level) when the GPU decoder's frame pool changed and it rebuilt the filters.
CHANGE = b"hwaccel changed"
_PIX = re.compile(r"Stream #\d+:\d+[^\n]*?: Video: [^\n]*?, ([a-z0-9]+)(?:\(|,|\s)")
_CACHE: dict[tuple[str, str, int, int], "Decode | None"] = {}
_LOCK = threading.Lock()
T = TypeVar("T")


class Failed(RuntimeError):
    """A read decoding on the GPU ended with an FFmpeg error."""


@dataclass(frozen=True)
class Decode:
    """How one video decodes on the GPU: its CPU pixel format and the format its frames download in.

    The frames always go back to the CPU decoder's own format before any other filter: a grey read straight from NV12
    (skipping the chroma) gave other pixels wherever the scale was 1:1 (a 1080p source read at 1920 wide)."""
    key: tuple[str, str, int, int]
    pix_fmt: str
    hw_format: str

    @property
    def inputs(self) -> list[str]:
        return list(ACCEL)

    def download(self) -> str:
        """The filter bringing a GPU frame back as the CPU decoder's frame."""
        return f"hwdownload,format={self.hw_format},format={self.pix_fmt}"


def cpu_only(accelerator: str | None = None) -> bool:
    return (accelerator or "auto") == "cpu" or os.environ.get(ENV, "").strip().lower() == "cpu"


def inputs(decode: Decode | None) -> list[str]:
    """FFmpeg input options for a read (before ``-i``): none on the CPU."""
    return decode.inputs if decode is not None else []


def chain(decode: Decode | None, rest: str, *, drop: str = "") -> str:
    """A read's filter: ``drop`` (frame-dropping filters: fps) on the decoded frames, then on the GPU the download,
    then ``rest`` on the CPU. On the CPU: ``drop`` then ``rest``."""
    parts = [drop, decode.download() if decode is not None else "", rest]
    return ",".join(part for part in parts if part) or "null"


def _run(argv: list[str]) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL, timeout=_TIMEOUT,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _frames(done: subprocess.CompletedProcess | None) -> list[str] | None:
    """The per-frame lines of a framemd5 run (stream, times, size, hash), or None when FFmpeg failed."""
    if done is None or done.returncode != 0:
        return None
    lines = [line.strip() for line in done.stdout.decode("ascii", "replace").splitlines()
             if line.strip() and not line.startswith("#")]
    return lines or None


def probe(ffmpeg: str | Path, video: str | Path, key: tuple[str, str, int, int] | None = None) -> Decode | None:
    """Whether ``video`` decodes on the GPU into exactly the CPU decoder's frames (its first ``CHECK_FRAMES``, hashed
    by two FFmpeg runs)."""
    base = [os.fspath(ffmpeg), "-hide_banner", "-nostdin", "-nostats", "-v", "info"]
    path = os.fspath(video)
    tail = ["-map", "0:v:0", "-frames:v", str(CHECK_FRAMES), "-an", "-sn", "-dn", "-f", "framemd5", "-"]
    done = _run([*base, "-i", path, *tail])
    cpu = _frames(done)
    found = _PIX.search(done.stderr.decode("utf-8", "replace")) if done is not None and cpu is not None else None
    pix_fmt = found.group(1) if found else ""
    if pix_fmt not in FORMATS:
        return None
    hw_format = FORMATS[pix_fmt]
    gpu = _frames(_run([*base, *ACCEL, "-i", path, "-vf", f"hwdownload,format={hw_format},format={pix_fmt}", *tail]))
    if gpu != cpu:
        return None
    return Decode(key or ("", path, 0, 0), pix_fmt, hw_format)


def for_video(ffmpeg: str | Path, video: str | Path, accelerator: str | None = None) -> Decode | None:
    """How ``video`` decodes on the GPU, None for the CPU; checked once per FFmpeg, video and file version."""
    if cpu_only(accelerator) or sys.platform != "win32":
        return None
    try:
        stat = Path(video).stat()
    except OSError:
        return None
    key = (os.fspath(ffmpeg), os.fspath(video), stat.st_size, stat.st_mtime_ns)
    with _LOCK:
        if key in _CACHE:
            return _CACHE[key]
    found = probe(ffmpeg, video, key)
    with _LOCK:
        return _CACHE.setdefault(key, found)


def forget(decode: Decode | None) -> None:
    """Keep this video on the CPU for the rest of the process (a GPU read of it failed)."""
    if decode is not None:
        with _LOCK:
            _CACHE[decode.key] = None


def drop_gpu(argv: list[str]) -> bool:
    """After an FFmpeg ``argv`` failed: when it decoded on the GPU, keep its inputs on the CPU from now on and say so
    (the caller runs it again)."""
    paths = {argv[at + 1] for at in range(len(argv) - 1) if argv[at] == "-i"}
    if not any(argv[at:at + len(ACCEL)] == list(ACCEL) for at in range(len(argv))):
        return False
    with _LOCK:
        keys = [key for key, found in _CACHE.items() if found is not None and key[1] in paths]
        for key in keys:
            _CACHE[key] = None
    return bool(keys)


def resilient(make: Callable[[Decode | None], Iterator[T]], decode: Decode | None) -> Iterator[T]:
    """The items of ``make(decode)``; when it raises :class:`Failed` part-way, the rest from ``make(None)`` (the CPU
    read), skipping the items already given: both reads give the same frames."""
    if decode is None:
        yield from make(None)
        return
    given = 0
    try:
        for item in make(decode):
            given += 1
            yield item
        return
    except Failed:
        forget(decode)
    for index, item in enumerate(make(None)):
        if index >= given:
            yield item


def run_or_cpu(run: Callable[[Decode | None], T], decode: Decode | None) -> T:
    """``run(decode)``, or ``run(None)`` (the CPU) when it raises :class:`Failed`."""
    if decode is None:
        return run(None)
    try:
        return run(decode)
    except Failed:
        forget(decode)
        return run(None)


class Log:
    """Where a read's FFmpeg writes its messages: nowhere for a CPU read (unless ``keep``), a file for a GPU read,
    read alongside its frames so a rebuilt filter graph (``CHANGE``) is seen before a frame through it is used."""

    def __init__(self, decode: Decode | None, *, keep: bool = False) -> None:
        self.decode = decode
        self.found = False
        self._tail = b""
        self.target: Any = subprocess.DEVNULL
        self._reader: IO[bytes] | None = None
        self._path: str | None = None
        if decode is None and not keep:
            return
        handle, self._path = tempfile.mkstemp(prefix="dubflow-ffmpeg-", suffix=".log")
        self.target = os.fdopen(handle, "wb")
        self._reader = open(self._path, "rb")  # its own position: FFmpeg's writes are not moved by these reads

    def started(self) -> None:
        """After the FFmpeg is running: this process's copy of its error handle is not needed."""
        if self.target is not subprocess.DEVNULL:
            self.target.close()

    def changed(self) -> bool:
        """Whether FFmpeg has rebuilt its filters for a new GPU frame pool so far (always False on the CPU)."""
        if self.decode is None or self._reader is None or self.found:
            return self.found
        fresh = self._reader.read()
        if fresh:
            self.found = CHANGE in self._tail + fresh
            self._tail = (self._tail + fresh)[-len(CHANGE):]
        return self.found

    def text(self, size: int = 600) -> str:
        if self._reader is None or self._path is None:
            return ""
        try:
            with open(self._path, "rb") as log:
                return log.read()[-size:].decode("utf-8", "replace").strip()
        except OSError:
            return ""

    def close(self) -> None:
        if self.target is not subprocess.DEVNULL and not self.target.closed:
            self.target.close()
        if self._reader is not None:
            self._reader.close()
        if self._path is not None:
            try:
                os.unlink(self._path)
            except OSError:
                pass


def read(command: list[str], decode: Decode | None, take: Callable[[IO[bytes]], T | None], *, bufsize: int = -1,
         check: bool = False, name: str = "") -> Iterator[T]:
    """Run FFmpeg ``command`` and yield ``take(stdout)`` until it gives None. On the GPU (``decode``) FFmpeg logs at
    info level (its ``-v`` raised) and the read raises :class:`Failed` before yielding a frame made after a rebuild of
    its filters (``CHANGE``), or when FFmpeg fails: the CPU read then takes over (``resilient``). ``check``: a CPU read
    whose FFmpeg fails raises ``RuntimeError`` naming ``name`` when its frames end, instead of ending them as if the
    video had."""
    command = list(command)
    if decode is not None and "-v" in command[:-1]:
        command[command.index("-v") + 1] = "info"
    log = Log(decode, keep=check)
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=log.target, stdin=subprocess.DEVNULL,
                                   bufsize=bufsize,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0)
        log.started()
        try:
            while True:
                item = take(process.stdout)
                if item is None:
                    break
                if log.changed():
                    raise Failed("FFmpeg rebuilt its filters for a new GPU frame pool")
                yield item
            if decode is not None or check:
                code = process.wait()
                if decode is not None and (code != 0 or log.changed()):
                    raise Failed(f"FFmpeg exited with {code} decoding on the GPU" if code else "the GPU decoder changed")
                if check and code != 0:
                    raise RuntimeError(f"FFmpeg failed ({code}) reading {name}: {log.text()}")
        finally:
            process.stdout.close()
            process.kill()
            process.wait()
    finally:
        log.close()


def changed(argv: list[str], log: Path) -> bool:
    """Whether a finished FFmpeg ``argv`` decoded on the GPU and its ``log`` (info level) shows a rebuilt filter
    graph (``CHANGE``): then its output may differ from the CPU decoder's, and it is run again on the CPU."""
    if not any(argv[at:at + len(ACCEL)] == list(ACCEL) for at in range(len(argv))):
        return False
    try:
        return CHANGE in log.read_bytes()
    except OSError:
        return False


__all__ = ["ACCEL", "CHANGE", "CHECK_FRAMES", "Decode", "FORMATS", "Failed", "Log", "chain", "changed", "cpu_only",
           "drop_gpu", "for_video", "forget", "inputs", "probe", "read", "resilient", "run_or_cpu"]
