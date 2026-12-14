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
  FFmpeg decodes the next frames in its own process;
* where the install allows it, the sessions are OpenVINO infer requests (``openvino_c.py``) from the verified pack
  (``accelerator/openvino.py``): on the CPU by default, on an Intel GPU too when asked, in float32, so the boxes,
  readings and faces are ONNX Runtime's to float rounding. ``DUBFLOW_VISION_DEVICE`` chooses (:func:`pool`); ONNX
  Runtime's CPU build is the fallback of every failure;
* a device is loaded only after a child process loaded, compiled and ran the model on it (``ovprobe.py``, #1307): a
  native crash in OpenVINO or a GPU driver ends that child, never the MCP server or the job.
"""
from __future__ import annotations

from collections import deque
import concurrent.futures as cf
from dataclasses import dataclass
import os
import queue
import threading
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Sequence, TypeVar

ENV_DEVICE = "DUBFLOW_VISION_DEVICE"
DEVICES = ("auto", "cpu", "openvino", "openvino-gpu", "openvino-cpu")
# What ``auto`` (the default) means. On an Iris Xe the GPU beside the CPU sped no phase up by more than a few
# percent and cost a GPU compile per process (ADR-0077), so the GPU is asked for, not assumed.
AUTO = "openvino-cpu"
# ... except for the text detector (#1289): on the GPU alone it gives the same boxes for 55-63% fewer CPU seconds
# (the clean scan and verify_clean_plan on a copy of the Fehmarnbelt project), the CPU's scarcest resource when two
# documentary jobs share it; without a usable GPU it runs on the CPU as before.
DETECTOR_AUTO = "openvino-gpu"
# ... and for check_film's detector on every frame of a film (#1295), where the wait is what counts: the GPU and the CPU
# together read twice the frames a second of the GPU alone (DE 12: 64 against 33 at 640 px), with the same boxes.
FRAME_DETECTOR_AUTO = "openvino"
# What the child process runs the text detector on once before a device is used (#1307): a 960-wide scan frame, padded.
DETECTOR_SAMPLE = (1, 3, 544, 960)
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


def _gpu(device: Any) -> bool:
    return isinstance(device, str) and device.upper().startswith("GPU")


class Pool:
    """Up to ``size`` sessions made by ``make`` on demand, used like one ONNX Runtime session from any number of
    threads: each ``run`` takes a free session (or makes one while fewer than ``size`` exist, else waits for one).

    A session of a GPU (its ``device``) that fails a run takes that GPU out of the pool for good: the run is repeated
    on the pool's other sessions, which serve the rest of the work. A failure with no other device left is raised."""

    def __init__(self, make: Callable[[], Any], size: int, *, first: Any = None) -> None:
        self._make = make
        self.size = max(1, int(size))
        self._free: queue.LifoQueue = queue.LifoQueue()
        self._lock = threading.Lock()
        self.first = first if first is not None else make()
        self._made = 1
        self._free.put(self.first)
        self._live: dict[Any, int] = {getattr(self.first, "device", None): 1}
        self.failed: dict[str, str] = {}

    @classmethod
    def ready(cls, sessions: Iterable[Any]) -> "Pool":
        """A pool of sessions made already (OpenVINO infer requests, of one device or several)."""
        items = list(sessions)
        if not items:
            raise ValueError("a pool needs a session")
        made = cls(lambda: items[0], len(items), first=items[0])
        for item in items[1:]:
            made._free.put(item)
            device = getattr(item, "device", None)
            made._live[device] = made._live.get(device, 0) + 1
        made._made = len(items)
        return made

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
        while True:
            session = self._take()
            device = getattr(session, "device", None)
            if device in self.failed:
                continue  # a session of a failed GPU: dropped
            try:
                result = session.run(output_names, feeds, *args)
            except Exception as error:
                with self._lock:
                    others = any(count for other, count in self._live.items() if other != device and other not in self.failed)
                    retire = _gpu(device) and others
                    if retire:
                        self.failed.setdefault(device, f"{type(error).__name__}: {error}"[:300])
                if not retire:
                    self._free.put(session)
                    raise
                _say(f"{device} failed ({self.failed[device]}); the other devices carry on")
                continue
            self._free.put(session)
            return result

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
        return {"cpu": "CPU (ONNX Runtime)", "openvino-gpu": "Intel GPU (OpenVINO)", "openvino-cpu": "CPU (OpenVINO)",
                "openvino-gpu+cpu": "Intel GPU and CPU (OpenVINO)"}.get(self.device, self.device)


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


def budget(default: int) -> int:
    """The thread budget of one vision model: the user's (``DUBFLOW_THREADS``), else ``default``."""
    from engine.dubflow import resources

    return resources.cpu_threads(default)


# OpenVINO compiles a model once per process and device (seconds on a GPU); every pool of it shares that.
_COMPILED: dict[tuple[str, str, int], Any] = {}
_COMPILE_LOCK = threading.Lock()
_TOLD: set[str] = set()


def _say(text: str) -> None:
    """One line on stderr, once per process: where the models run, or why not where wanted."""
    if text not in _TOLD:
        _TOLD.add(text)
        import sys

        print(f"[vision] {text}", file=sys.stderr, flush=True)


def openvino_devices(wanted: str, devices: Iterable[str], *, gpu: bool = True) -> list[str]:
    """The OpenVINO devices a model runs on together for ``wanted``: the last-listed GPU (a discrete one comes after
    the integrated one) and the CPU; ``openvino-gpu`` the GPU alone (else the CPU), ``openvino-cpu`` the CPU alone.
    ``gpu=False`` for a model whose input size changes with every call (the recogniser), slow on a GPU."""
    devices = list(devices)
    gpus = sorted(name for name in devices if name.upper().startswith("GPU"))[-1:] if gpu else []
    cpu = ["CPU"] if "CPU" in devices else []
    if wanted == "openvino-cpu" or not gpus:
        return cpu
    return gpus if wanted == "openvino-gpu" else gpus + cpu


def openvino_properties(device: str, threads: int) -> dict[str, str]:
    """Compile options: whole-frame throughput, and float32 everywhere (the numbers ONNX Runtime gives, to float
    rounding: a GPU's default half precision changes text boxes and readings)."""
    properties = {"PERFORMANCE_HINT": "THROUGHPUT", "INFERENCE_PRECISION_HINT": "f32"}
    if device == "CPU":
        properties["INFERENCE_NUM_THREADS"] = str(max(1, int(threads)))
    return properties


def openvino_requests(core: Any, model_path: Path, device: str, threads: int) -> list[Any]:
    """Infer requests of the model compiled for ``device`` (once per process), as many as the device runs at once."""
    key = (str(Path(model_path).resolve()), device, int(threads) if device == "CPU" else 0)
    with _COMPILE_LOCK:
        compiled = _COMPILED.get(key)
        if compiled is None:
            compiled = core.compile(Path(model_path), device, openvino_properties(device, threads))
            _COMPILED[key] = compiled
    count = max(1, min(MAX_WORKERS, int(compiled.property("OPTIMAL_NUMBER_OF_INFER_REQUESTS") or 1)))
    return [compiled.request() for _ in range(count)]


def openvino_core(app_root: Path, model_root: Path) -> Any:
    """The OpenVINO core on the verified pack (``accelerator.openvino``), one per process."""
    from engine.dubflow.accelerator import openvino as pack
    from .openvino_c import Core

    with _COMPILE_LOCK:
        if "core" not in _COMPILED:
            library = pack.library(app_root, model_root)
            _COMPILED["core"] = Core(library, cache_dir=pack.cache_dir())
        return _COMPILED["core"]


def tested_devices(app_root: Path, model_root: Path, model_path: Path, wanted: str, gpu: bool,
                   sample: Sequence[int] | None = None) -> list[str]:
    """The OpenVINO devices this model may load on in this process: those a child process loaded, compiled it for and
    ran it on without crashing (``ovprobe``, #1307)."""
    from . import ovprobe

    return ovprobe.tested(app_root, model_root, model_path, wanted, gpu, sample)


def pool(model_path: Path, threads: int, *, app_root: Path | None = None, model_root: Path | None = None,
         gpu: bool = True, auto: str = AUTO, sample: Sequence[int] | None = None) -> tuple[Any, Placement]:
    """A session pool of the model at ``model_path`` for a budget of ``threads`` CPU threads, placed by
    ``DUBFLOW_VISION_DEVICE`` (``auto``: see ``AUTO``): ``openvino-cpu`` runs it with OpenVINO on the CPU, ``openvino``
    on an Intel GPU and the CPU at once, ``openvino-gpu`` on the GPU, ``cpu`` on ONNX Runtime's CPU build, which is
    also what any failure falls back to (with the reason). OpenVINO needs the install's ``app_root`` (its pinned
    manifest) and ``model_root`` (where its pack is kept); ``gpu=False`` keeps the model off the GPU; ``auto``: what
    ``auto`` means for this model. Only devices a child process came back from are loaded here (``tested_devices``;
    ``sample``: the input shape it runs the model on once)."""
    from engine.dubflow.accelerator.nvidia import AcceleratorUnavailable
    from .openvino_c import OpenVinoError

    wanted = wanted_device()
    wanted = auto if wanted == "auto" else wanted
    reason = None
    name = Path(model_path).name
    if wanted != "cpu" and app_root is not None and model_root is not None:
        try:
            # The devices are listed and tried in a child process first: a native crash there ends that process only.
            passed = tested_devices(Path(app_root), Path(model_root), Path(model_path), wanted, gpu, sample)
            core = openvino_core(Path(app_root), Path(model_root))
            requests: list[Any] = []
            used = []
            for device in openvino_devices(wanted, passed, gpu=gpu):
                try:
                    requests += openvino_requests(core, Path(model_path), device, threads)
                    used.append("gpu" if device.upper().startswith("GPU") else "cpu")
                except OpenVinoError as error:
                    reason = str(error)
                    _say(f"{name} on OpenVINO {device} failed: {reason}")
            if not requests and wanted == "openvino-gpu" and gpu and "CPU" in passed:
                requests, used = openvino_requests(core, Path(model_path), "CPU", threads), ["cpu"]
            if requests:
                placement = Placement("openvino-" + "+".join(used), len(requests), threads)
                _say(f"{name}: {placement.label}, {placement.workers} frames at once")
                return Pool.ready(requests), placement
            reason = reason or "OpenVINO found no usable device"
        except AcceleratorUnavailable as error:
            reason = None if error.silent else error.reason
        except (OpenVinoError, OSError) as error:
            reason = str(error)
        if reason:
            _say(f"{name} on ONNX Runtime's CPU build: {reason}")
    sessions, placement = cpu_pool(Path(model_path), threads)
    return sessions, Placement(placement.device, placement.workers, placement.threads, reason)


def text_detector(model_path: Path, ffmpeg: Path | None = None, *, threads: int | None = None,
                  app_root: Path | None = None, model_root: Path | None = None, auto: str = DETECTOR_AUTO) -> Any:
    """The PP-OCRv4 detector (``textdet.TextDetector``) on a session pool; ``auto``: where ``auto`` places it
    (``DETECTOR_AUTO``, or ``FRAME_DETECTOR_AUTO`` for check_film's every frame)."""
    from .textdet import TextDetector

    sessions, placement = pool(model_path, budget(4) if threads is None else threads, app_root=app_root,
                               model_root=model_root, auto=auto, sample=DETECTOR_SAMPLE)
    return TextDetector(sessions, workers=placement.workers, ffmpeg=ffmpeg, placement=placement)


class _Described:
    """A pool with the ONNX model's metadata, which OpenVINO's C API does not give (the recogniser's characters)."""

    def __init__(self, sessions: Any, meta: Any) -> None:
        self._sessions, self._meta = sessions, meta

    def __getattr__(self, name: str) -> Any:
        return getattr(self._sessions, name)

    def get_modelmeta(self) -> Any:
        return self._meta


def recognizer(model_path: Path, *, threads: int | None = None, app_root: Path | None = None,
               model_root: Path | None = None) -> Any:
    """The PP-OCRv4 recogniser on a session pool."""
    from .recognize import Recognizer

    sessions, placement = pool(model_path, budget(4) if threads is None else threads, app_root=app_root,
                               model_root=model_root, gpu=False)
    if placement.device != "cpu":
        sessions = _Described(sessions, cpu_session(Path(model_path), 1).get_modelmeta())
    return Recognizer(Path(model_path), session=sessions)


def face_detector(model_path: Path, *, threads: int | None = None, app_root: Path | None = None,
                  model_root: Path | None = None) -> Any:
    """YuNet (``docu.faces.Detector``) on a session pool."""
    from engine.dubflow.docu.faces import Detector

    sessions, placement = pool(model_path, budget(2) if threads is None else threads, app_root=app_root,
                               model_root=model_root)
    return Detector(Path(model_path), session=sessions, workers=placement.workers)
