"""Each OpenVINO device tried in a child process before a DubFlow process loads it (#1307).

OpenVINO runs in-process through ``ctypes`` (``openvino_c.py``). A native crash in it, its GPU plugin or the OpenCL
driver under it, while it lists the devices, compiles a model or runs it, is an access violation that ends the
whole process: on a tester's PC the MCP server died with ``0xc0000005`` at the first text scan of ``plan_visuals``,
and every later tool call failed until the client was restarted. So a model's devices are first tried here, in a
child process of the same runtime (this file run as a script): it loads the verified pack, lists the devices, and
compiles the model for each candidate device and runs it once. A device the child does not come back from (it
crashed or hung) is not used; the models then run where the child did come back from, else on ONNX Runtime's CPU
build, as before ADR-0077.

The answers are kept in the pack folder (``probe.json``) per OpenVINO build and display drivers, so one PC tries a
model once, and again after a new GPU driver. The child prints one line per step and flushes it, so the step it
died in is known.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import threading
from typing import Any, Callable, Sequence

PROBE_FILE = "probe.json"
SCHEMA_VERSION = 1
# A cold GPU compile takes seconds; a child still busy after this is taken as hung.
TIMEOUT = 300.0
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DISPLAY_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
_LOCK = threading.Lock()

# The child's answer: its printed lines and its exit code (None: it did not finish in time).
Runner = Callable[[Sequence[str]], tuple[list[str], int | None]]


def drivers() -> str:
    """The display adapters and their driver versions, from the registry ("" off Windows): a new driver is tried again."""
    try:
        import winreg
    except ImportError:
        return ""
    found = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _DISPLAY_CLASS) as adapters:
            for index in range(256):
                try:
                    name = winreg.EnumKey(adapters, index)
                except OSError:
                    break
                if not name.isdigit():
                    continue
                try:
                    with winreg.OpenKey(adapters, name) as adapter:
                        found.append(f"{winreg.QueryValueEx(adapter, 'DriverDesc')[0]}={winreg.QueryValueEx(adapter, 'DriverVersion')[0]}")
                except OSError:
                    continue
    except OSError:
        return ""
    return ";".join(sorted(str(item)[:200] for item in found))


def candidates(wanted: str, listed: Sequence[str], gpu: bool) -> list[str]:
    """The devices tried for a model placed by ``wanted``: those ``runtime.openvino_devices`` picks, and the CPU, which
    a model falls back to when its GPU is not used."""
    from .runtime import openvino_devices

    chosen = openvino_devices(wanted, listed, gpu=gpu)
    return chosen + (["CPU"] if "CPU" in listed and "CPU" not in chosen else [])


def code_text(code: int | None) -> str:
    if code is None:
        return f"no answer in {TIMEOUT:g} s"
    return f"exit code 0x{code & 0xFFFFFFFF:08X}" if code < 0 or code > 255 else f"exit code {code}"


def _linked(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _load(path: Path, key: dict[str, str]) -> dict[str, Any]:
    fresh = {"schema_version": SCHEMA_VERSION, "key": key, "listed": None, "unavailable": None, "models": {}}
    if _linked(path):
        return fresh
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fresh
    if (not isinstance(saved, dict) or saved.get("schema_version") != SCHEMA_VERSION or saved.get("key") != key
            or not isinstance(saved.get("models"), dict)):
        return fresh
    listed = saved.get("listed")
    if listed is not None and (not isinstance(listed, list) or not all(isinstance(item, str) for item in listed)):
        return fresh
    return {**fresh, "listed": listed, "unavailable": saved.get("unavailable") if isinstance(saved.get("unavailable"), str) else None,
            "models": {str(name): {str(device): str(answer) for device, answer in results.items()}
                       for name, results in saved["models"].items() if isinstance(results, dict)}}


def _save(path: Path, record: dict[str, Any]) -> None:
    """Kept for the next process; a folder that cannot take it only means trying again then."""
    from engine.dubflow.models.runtime import ModelBootstrapError, _reject_link_components

    try:
        _reject_link_components(path.parent, "accelerator folder")
        if _linked(path):
            return
        partial = path.with_name(f".{path.name}.{os.getpid()}.partial")
        partial.write_text(json.dumps(record, ensure_ascii=False, sort_keys=True, indent=1), encoding="utf-8")
        os.replace(partial, path)
    except (OSError, ModelBootstrapError):
        return


def run_child(argv: Sequence[str]) -> tuple[list[str], int | None]:
    """This file in a child process of this runtime (isolated: ``-I``, no site or user paths)."""
    command = [sys.executable, "-B", "-I", "-X", "utf8", str(Path(__file__).resolve()), *argv]
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT,
                              creationflags=_NO_WINDOW)
        output, code = done.stdout, done.returncode
    except subprocess.TimeoutExpired as error:
        output, code = error.stdout or b"", None
    return output.decode("utf-8", "replace").splitlines(), code


def tested(app_root: Path, model_root: Path, model_path: Path, wanted: str, gpu: bool,
           sample: Sequence[int] | None = None, *, runner: Runner = run_child) -> list[str]:
    """The devices among ``candidates`` that loaded, compiled ``model_path`` and ran it once (on a ``sample`` of zeros
    of that shape, when given) in a child process, in the order OpenVINO lists them. Raises ``AcceleratorUnavailable``
    when OpenVINO cannot be used here at all (with the reason, as ``accelerator.openvino.library``)."""
    from engine.dubflow.accelerator import openvino as pack
    from engine.dubflow.accelerator.nvidia import AcceleratorUnavailable

    path = pack.prepare(Path(app_root), Path(model_root)) / PROBE_FILE
    key = {"openvino": pack.RUNTIME_VERSION, "drivers": drivers()}
    try:
        size = Path(model_path).stat().st_size
    except OSError:
        size = -1
    model = f"{Path(model_path).name}|{size}"
    with _LOCK:
        record = _load(path, key)
        results = record["models"].setdefault(model, {})
        refused = None  # OpenVINO's own refusal in the child (not a crash): this process only, tried again next time
        for _attempt in range(8):
            if record["unavailable"] or refused:
                break
            listed = record["listed"]
            if listed is not None and all(device in results for device in candidates(wanted, listed, gpu)):
                break
            lines, code = runner([str(app_root), str(model_root), str(model_path), wanted, "1" if gpu else "0",
                                  ",".join(sorted(results)), json.dumps(list(sample)) if sample else ""])
            trying, finished = None, False
            for line in lines:
                word, _, rest = line.partition(" ")
                if word == "listed":
                    try:
                        found = json.loads(rest)
                    except ValueError:
                        continue
                    if isinstance(found, list) and all(isinstance(item, str) for item in found):
                        record["listed"] = found
                elif word == "unavailable":
                    refused = rest.strip()[:300] or "OpenVINO is unavailable"
                elif word == "try":
                    trying = rest.strip()
                elif word == "ok" and rest.strip():
                    results[rest.strip()], trying = "ok", None
                elif word == "failed":
                    device, _, reason = rest.partition(" ")
                    results[device], trying = f"failed: {reason.strip()[:300]}", None
                elif word == "done":
                    finished = True
            if refused:
                break
            if not finished:
                listed = record["listed"]
                if trying:
                    results[trying] = f"crashed ({code_text(code)})"
                elif listed is None:
                    record["unavailable"] = f"OpenVINO stopped its test process while loading ({code_text(code)})"
                elif not all(device in results for device in candidates(wanted, listed, gpu)):
                    record["unavailable"] = f"OpenVINO's test process stopped ({code_text(code)})"
            elif record["listed"] is None:
                record["unavailable"] = "OpenVINO's test process listed no devices"
            _save(path, record)
        if record["unavailable"] or refused:
            raise AcceleratorUnavailable(record["unavailable"] or refused)
        listed = record["listed"] or []
        return [device for device in listed if device in candidates(wanted, listed, gpu) and results.get(device) == "ok"]


def child(argv: Sequence[str]) -> int:
    """In the child: load the pack, list the devices, and for each candidate not yet known compile the model and run it."""
    app_root, model_root, model_path, wanted, gpu, skip, sample = argv
    from engine.dubflow.accelerator.nvidia import AcceleratorUnavailable
    from . import runtime

    def say(*parts: str) -> None:
        print(" ".join(parts), flush=True)

    try:
        core = runtime.openvino_core(Path(app_root), Path(model_root))
    except AcceleratorUnavailable as error:
        say("unavailable", " ".join(str(error.reason).split())[:300])
        return 0
    listed = core.devices()
    say("listed", json.dumps(listed))
    known = set(filter(None, skip.split(",")))
    shape = json.loads(sample) if sample else None
    for device in candidates(wanted, listed, gpu == "1"):
        if device in known:
            continue
        say("try", device)
        try:
            requests = runtime.openvino_requests(core, Path(model_path), device, 1)
            if shape and len(requests[0].get_inputs()) == 1:
                import numpy as np

                requests[0].run(None, {requests[0].get_inputs()[0].name: np.zeros(shape, np.float32)})
        except Exception as error:  # a refusal OpenVINO reports (not a crash): the device is not used
            say("failed", device, " ".join(str(error).split())[:300])
            continue
        say("ok", device)
    say("done")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from engine.dubflow.ocr.ovprobe import child as _child

    sys.exit(_child(sys.argv[1:]))
