"""Where DubFlow's own vision models run, and how many frames they take at once (ADR-0077).

The documentary tools run three small ONNX models over many frames: the PP-OCRv4 text detector and recogniser and the
YuNet face detector. A check of a 16-minute film detects text on its 28 000 frames, a plan check reads every frame of
the short slices at source resolution.

One ONNX Runtime session with one big thread pool is the slowest way to do that on a hybrid desktop CPU: the work of
one small frame does not split well over 20 threads, the pool's threads spin between runs (burning the CPU a second job
on the machine needs), and the frame decoding, the pre- and post-processing wait for each run. So:

* a model is held as a :class:`Pool` of sessions, each with a share of the thread budget and thread pools that do not
  spin, safe to call from several threads at once;
* the callers feed frames through :func:`ordered_map`, ``workers`` frames in flight, results in frame order, while
  FFmpeg decodes the next frames in its own process.

Where the models run (``DUBFLOW_VISION_DEVICE``, see :func:`placement`): the CPU through ONNX Runtime, the default and
the fallback of every other device, or OpenVINO on an Intel GPU or CPU from its pinned pack (``openvino.py``).
"""
from __future__ import annotations

from collections import deque
import concurrent.futures as cf
from dataclasses import dataclass
import os
import queue
import threading
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, TypeVar

ENV_DEVICE = "DUBFLOW_VISION_DEVICE"
DEVICES = ("auto", "cpu", "openvino-gpu", "openvino-cpu")
# A session of a frame model gets this many threads; more sessions run side by side when the budget allows.
SESSION_THREADS = 4
MAX_WORKERS = 6

T = TypeVar("T")
R = TypeVar("R")


def session_options(threads: int) -> Any:
    """ONNX Runtime options for one session of a frame model: ``threads`` intra-op threads that sleep between runs."""
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = max(1, int(threads))
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.add_session_config_entry("session.inter_op.allow_spinning", "0")
    return options


def split(budget: int) -> tuple[int, int]:
    """(sessions, threads each) for a thread budget: ``SESSION_THREADS`` threads a session, at most ``MAX_WORKERS``
    sessions; a small budget is one session with all of it."""
    budget = max(1, int(budget))
    workers = max(1, min(MAX_WORKERS, budget // SESSION_THREADS))
    return workers, max(1, budget // workers)


class Pool:
    """Up to ``size`` sessions made by ``make`` on demand, used like one ONNX Runtime session from any number of
    threads: each ``run`` takes a free session (or makes one while fewer than ``size`` exist, else waits for one)."""

    def __init__(self, make: Callable[[], Any], size: int, *, first: Any = None) -> None:
        self._make = make
        self.size = max(1, int(size))
        self._free: queue.LifoQueue = queue.LifoQueue()
        self._lock = threading.Lock()
        self.first = first if first is not None else make()
        self._made = 1
        self._free.put(self.first)

    def _take(self) -> Any:
        try:
            return self._free.get_nowait()
        except queue.Empty:
            pass
        with self._lock:
            grow = self._made < self.size
            if grow:
                self._made += 1
        if grow:
            try:
                return self._make()
            except BaseException:
                with self._lock:
                    self._made -= 1
                raise
        return self._free.get()

    def run(self, output_names: Any, feeds: dict[str, Any], *args: Any) -> Any:
        session = self._take()
        try:
            return session.run(output_names, feeds, *args)
        finally:
            self._free.put(session)

    def get_inputs(self) -> Any:
        return self.first.get_inputs()

    def get_outputs(self) -> Any:
        return self.first.get_outputs()

    def get_modelmeta(self) -> Any:
        return self.first.get_modelmeta()

    def get_providers(self) -> Any:
        return self.first.get_providers()


@dataclass(frozen=True)
class Placement:
    """Where a model runs: ``device`` (cpu, openvino-gpu, openvino-cpu), how many frames go at once (``workers``), the
    threads of each CPU session, and why a faster device was not used (``reason``)."""

    device: str
    workers: int
    threads: int
    reason: str | None = None

    @property
    def label(self) -> str:
        return {"cpu": "CPU (ONNX Runtime)", "openvino-gpu": "Intel GPU (OpenVINO)",
                "openvino-cpu": "CPU (OpenVINO)"}.get(self.device, self.device)


def wanted_device() -> str:
    value = os.environ.get(ENV_DEVICE, "").strip().lower() or "auto"
    return value if value in DEVICES else "auto"


def cpu_session(model_path: Path, threads: int) -> Any:
    import onnxruntime

    return onnxruntime.InferenceSession(str(model_path), session_options(threads), providers=["CPUExecutionProvider"])


def cpu_pool(model_path: Path, budget: int) -> tuple[Pool, Placement]:
    workers, threads = split(budget)
    return Pool(lambda: cpu_session(model_path, threads), workers), Placement("cpu", workers, threads)


def ordered_map(fn: Callable[[T], R], items: Iterable[T], workers: int, *, ahead: int | None = None) -> Iterator[R]:
    """``fn`` of each item on ``workers`` threads, yielded in the items' order, at most ``ahead`` (2 x workers) items
    taken ahead of the one yielded. One worker maps in the calling thread. An exception in ``fn`` comes out where its
    item's result would; leaving early stops taking items and closes ``items``."""
    try:
        if workers <= 1:
            for item in items:
                yield fn(item)
            return
        limit = max(workers, ahead or 2 * workers)
        with cf.ThreadPoolExecutor(workers, thread_name_prefix="dubflow-vision") as executor:
            pending: deque[cf.Future] = deque()
            try:
                for item in items:
                    pending.append(executor.submit(fn, item))
                    if len(pending) >= limit:
                        yield pending.popleft().result()
                while pending:
                    yield pending.popleft().result()
            finally:
                for future in pending:
                    future.cancel()
    finally:
        close = getattr(items, "close", None)
        if close is not None:
            close()
