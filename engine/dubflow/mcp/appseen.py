"""When the app last looked at its inbox (Issue #1273): what a WAITING_FOR_APP answer tells the agent.

Each time the app takes its inbox (every few seconds), it writes ``<data root>/control/app.json``: its process id,
version and the time (``seen_at``, Unix seconds). A request still waiting in the inbox then reads one of:

* no file: the app was never opened with this data root, so the agent asks the user to open DubFlow;
* a look within ``STALE`` seconds: the app is open and takes the request within seconds;
* an older look while its process still runs: the app is open but has stopped taking requests (the 1.2.32 app on
  2026-12-12 took none for three hours), so the agent asks for a restart;
* an older look and no such process: the app was closed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Callable

FILE = "app.json"
# The app looks every 4 s; this long without a look means it is closed or stuck.
STALE = 60.0
OPEN_MESSAGE = "Chờ DubFlow nhận yêu cầu: hãy mở ứng dụng DubFlow"


def path(data_root: Path) -> Path:
    return data_root / "control" / FILE


def running(pid: int) -> bool:
    """Whether a process with this id runs (an id Windows has given to a new process reads as running)."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def seen(data_root: Path, now: Callable[[], float] = time.time) -> dict[str, Any] | None:
    """The app's last look: {"seconds_ago", "pid", "version"}, or None when it never wrote one (or it cannot be read)."""
    try:
        value = json.loads(path(data_root).read_text(encoding="utf-8"))
        at = float(value["seen_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    pid = value.get("pid")
    return {"seconds_ago": max(0, round(now() - at)), "pid": pid if isinstance(pid, int) and not isinstance(pid, bool) else None,
            "version": value.get("version") if isinstance(value.get("version"), str) else None}


def waiting(data_root: Path, now: Callable[[], float] = time.time,
            alive: Callable[[int], bool] = running) -> dict[str, Any]:
    """The ``message`` of an answer whose request still waits in the inbox, with when the app last looked
    (``app_last_looked_s``) and, when it stopped looking, whether it still runs (``app_stalled``) or was closed."""
    last = seen(data_root, now)
    if last is None:
        return {"message": OPEN_MESSAGE}
    ago = last["seconds_ago"]
    fields: dict[str, Any] = {"app_last_looked_s": ago, **({"app_version": last["version"]} if last["version"] else {})}
    if ago <= STALE:
        return {**fields, "message": f"DubFlow đang mở (xem hộp thư {ago} s trước): yêu cầu sẽ được nhận trong vài giây"}
    if last["pid"] is not None and alive(last["pid"]):
        return {**fields, "app_stalled": True,
                "message": f"DubFlow đang mở nhưng đã {ago} s không nhận yêu cầu (có thể bị treo): hãy khởi động lại ứng dụng "
                           "DubFlow; yêu cầu vẫn nằm trong hộp thư và sẽ được nhận khi ứng dụng mở lại"}
    return {**fields, "app_closed": True, "message": f"DubFlow đã đóng (xem hộp thư lần cuối {ago} s trước): hãy mở ứng dụng DubFlow"}


def submitted(data_root: Path, now: Callable[[], float] = time.time,
              alive: Callable[[int], bool] = running) -> dict[str, Any]:
    """For the answer to a new request: nothing while the app looks at its inbox, else what ``waiting`` says, as
    ``app`` (so the agent learns at once that nobody will take it)."""
    state = waiting(data_root, now, alive)
    if state.get("app_stalled") or state.get("app_closed") or "app_last_looked_s" not in state:
        return {"app": state}
    return {}
