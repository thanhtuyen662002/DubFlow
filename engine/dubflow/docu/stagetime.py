"""Wall and CPU seconds of a documentary stage, its FFmpeg and other child processes included (#1289).

The documentary stages (scan_sources, plan_visuals, verify_clean_plan, the render, check_film) spend most of their CPU
in child processes: FFmpeg decoding and filtering. A stage's own ``time.process_time()`` misses all of that, and on
Windows a parent is never told its children's CPU time. So on Windows the process puts itself, once, in a job object
of its own (no limits; children may still break away when they ask to, as ``mcp/studio.py`` does for a render that
outlives the MCP client): the job counts the CPU time of the process and of every child it starts, running or done.
Elsewhere the process's own CPU time and that of its waited-for children (``os.times``) are added.

A stage's numbers go into its result (``timing``) and, one JSON line each, into ``.dubflow-work/timings.jsonl``:
{stage, started, wall_s, cpu_s, cores (cpu_s / wall_s), children (whether child processes are counted), ok}, and
``parts`` when the stage times its parts (``part``, #1295: check_film's flashes, text, read, bars, blur, sheets):
{name: {wall_s, cpu_s}}, the CPU of the whole process while that part ran.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator

STAGES = ("add_sources", "scan_sources", "plan_visuals", "verify_clean_plan", "render_rough_cut", "check_film")
LOG = "timings.jsonl"
_JOB_BREAKAWAY_OK = 0x00000800
_JOB_BASIC_ACCOUNTING = 1
_JOB_EXTENDED_LIMITS = 9
_LOCK = threading.Lock()
_JOB: list[Any] = []  # [handle] once made; [None] when this process cannot have one
_ACTIVE: list["Stage"] = []  # the stages being timed, innermost last


def _job() -> Any:
    """This process's own accounting job (Windows), made on first use; None when it cannot be made."""
    with _LOCK:
        if _JOB:
            return _JOB[0]
        handle = None
        try:
            handle = _make_job()
        except (OSError, AttributeError, ValueError):
            handle = None
        _JOB.append(handle)
        return handle


def _make_job() -> Any:
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class Io(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                         "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class Extended(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", Io), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    api.CreateJobObjectW.restype = wintypes.HANDLE
    api.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    api.SetInformationJobObject.restype = wintypes.BOOL
    api.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    api.AssignProcessToJobObject.restype = wintypes.BOOL
    api.GetCurrentProcess.restype = wintypes.HANDLE
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = api.CreateJobObjectW(None, None)  # anonymous, not inherited
    if not handle:
        return None
    limits = Extended()
    # No limit at all; a child may still leave the job when it asks to (CREATE_BREAKAWAY_FROM_JOB), as before.
    limits.BasicLimitInformation.LimitFlags = _JOB_BREAKAWAY_OK
    if not api.SetInformationJobObject(handle, _JOB_EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)) or \
            not api.AssignProcessToJobObject(handle, api.GetCurrentProcess()):
        api.CloseHandle(handle)
        return None
    return handle


def _job_seconds(handle: Any) -> float | None:
    import ctypes
    from ctypes import wintypes

    class Accounting(ctypes.Structure):
        _fields_ = [("TotalUserTime", ctypes.c_int64), ("TotalKernelTime", ctypes.c_int64),
                    ("ThisPeriodTotalUserTime", ctypes.c_int64), ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                    ("TotalPageFaultCount", wintypes.DWORD), ("TotalProcesses", wintypes.DWORD),
                    ("ActiveProcesses", wintypes.DWORD), ("TotalTerminatedProcesses", wintypes.DWORD)]

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                              ctypes.POINTER(wintypes.DWORD)]
    api.QueryInformationJobObject.restype = wintypes.BOOL
    info = Accounting()
    if not api.QueryInformationJobObject(handle, _JOB_BASIC_ACCOUNTING, ctypes.byref(info), ctypes.sizeof(info), None):
        return None
    return (info.TotalUserTime + info.TotalKernelTime) / 1e7  # 100 ns units


def cpu_seconds() -> tuple[float, bool]:
    """(CPU seconds so far, whether child processes are in it): this process and its children, as far as known."""
    if sys.platform == "win32":
        handle = _job()
        seconds = _job_seconds(handle) if handle else None
        if seconds is not None:
            return seconds, True
        return time.process_time(), False
    times = os.times()
    return times.user + times.system + times.children_user + times.children_system, True


class Stage:
    """``with Stage(name, run_dir) as stage:`` times the block; ``stage.timing`` then holds its numbers, which are
    also added to ``run_dir``'s ``timings.jsonl`` (never failing the stage)."""

    def __init__(self, name: str, run_dir: Path | None = None) -> None:
        self.name = name
        self.run_dir = run_dir
        self.timing: dict[str, Any] = {}
        self.parts: dict[str, list[float]] = {}

    def __enter__(self) -> "Stage":
        self._started = datetime.now(timezone.utc)
        self._wall = time.perf_counter()
        self._cpu, self._children = cpu_seconds()
        with _LOCK:
            _ACTIVE.append(self)
        return self

    def __exit__(self, kind: Any, error: Any, trace: Any) -> None:
        with _LOCK:
            if self in _ACTIVE:
                _ACTIVE.remove(self)
        wall = time.perf_counter() - self._wall
        cpu, children = cpu_seconds()
        used = max(0.0, cpu - self._cpu)
        self.timing = {"stage": self.name, "started": self._started.isoformat(timespec="seconds"),
                       "wall_s": round(wall, 1), "cpu_s": round(used, 1), "cores": round(used / wall, 2) if wall > 0 else 0.0,
                       "children": bool(children and self._children), "ok": kind is None}
        if self.parts:
            self.timing["parts"] = {name: {"wall_s": round(spent[0], 1), "cpu_s": round(spent[1], 1)}
                                    for name, spent in self.parts.items()}
        if self.run_dir is not None:
            try:
                from .project import work_dir

                folder = work_dir(self.run_dir)
                if folder.is_dir():
                    with (folder / LOG).open("a", encoding="utf-8") as log:
                        log.write(json.dumps(self.timing, ensure_ascii=True) + "\n")
            except OSError:
                pass


@contextmanager
def part(name: str) -> Iterator[None]:
    """Time a part of the stage being timed (the innermost ``Stage``), if any, into its ``parts`` (added up when a part
    runs again)."""
    with _LOCK:
        stage = _ACTIVE[-1] if _ACTIVE else None
    if stage is None:
        yield
        return
    wall, cpu = time.perf_counter(), cpu_seconds()[0]
    try:
        yield
    finally:
        spent = stage.parts.setdefault(name, [0.0, 0.0])
        spent[0] += time.perf_counter() - wall
        spent[1] += max(0.0, cpu_seconds()[0] - cpu)


def attach(content: list[dict[str, Any]], timing: dict[str, Any]) -> list[dict[str, Any]]:
    """An MCP result (``[{"type": "text", "text": JSON}]``) with ``timing`` added to its JSON object."""
    if not content or not timing:
        return content
    try:
        value = json.loads(content[0]["text"])
    except (KeyError, TypeError, ValueError):
        return content
    if not isinstance(value, dict):
        return content
    value["timing"] = {key: timing[key] for key in ("wall_s", "cpu_s", "cores", "children", "parts") if key in timing}
    return [{**content[0], "text": json.dumps(value, ensure_ascii=False, indent=1)}, *content[1:]]


__all__ = ["LOG", "STAGES", "Stage", "attach", "cpu_seconds", "part"]
