"""Optional OpenVINO runtime for the documentary tools' frame models (ADR-0077).

The documentary checks run three small ONNX models (text detector, text recogniser, face detector) over tens of
thousands of frames. OpenVINO runs them 3 to 9 times faster than ONNX Runtime's CPU build on an Intel CPU, and on an
Intel GPU it leaves the CPU nearly free. It is a pack like the NVIDIA ones (ADR-0038, ADR-0039):

* ``models/manifests/accelerator-openvino-v1.json`` pins Intel's ``openvino`` 2026.5.1 wheel on PyPI by URL, size and
  SHA-256, and the 8 native libraries DubFlow uses from it (OpenVINO, its C API, the ONNX reader, the CPU and GPU
  plugins and oneTBB) and its licence files. Only those are extracted, unmodified and checked against their pins, into
  ``<model root>/accelerators/openvino-v1``; the wheel is deleted.
* No Python package is imported from the model root: ``ocr/openvino_c.py`` calls ``openvino_c.dll`` through ctypes.
* At the load boundary every library is opened with read-only sharing (a link as itself), hashed against the signed
  release's pin, and kept open for the life of the process (the plugins load later, when a model is compiled for
  their device); the ``preload`` libraries are then loaded by absolute path in manifest order. A mismatch restores
  the pack once from a freshly verified wheel, else the CPU is used.
* It is fetched only on 64-bit Windows, on first use. Any failure (no network, a mismatch, a library that does not
  load, no usable device) leaves the models on ONNX Runtime's CPU build, exactly as before, with the reason.
"""
from __future__ import annotations

import contextlib
import ctypes
import json
import os
import platform
from pathlib import Path
import re
import sys
import threading
from typing import Any, Callable

from engine.dubflow.models.runtime import ModelBootstrapError, load_profile

from . import nvidia
from .nvidia import AcceleratorUnavailable, Pack, PackMismatch

PROFILE_PATH = "models/manifests/accelerator-openvino-v1.json"
RUNTIME_VERSION = "2026.5.1"
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}\.dll")
_LOCK = threading.Lock()
# The verified libraries' handles (read-shared), DLL directory cookie and modules: kept for the process's life.
_HELD: list[Any] = []
_STATE: dict[str, Any] = {}


def supported() -> str | None:
    """Why this machine cannot use the pack, or None."""
    if sys.platform != "win32":
        return "OpenVINO acceleration is Windows-only"
    if platform.machine().upper() not in ("AMD64", "X86_64"):
        return "OpenVINO acceleration needs 64-bit x86 Windows"
    return None


def load_pack(app_root: Path, profile: str = PROFILE_PATH) -> tuple[Pack, tuple[str, ...]]:
    """The pinned pack and the libraries to preload, in order."""
    path = Path(app_root) / profile
    _profile_id, artifacts = load_profile(path)
    document = json.loads(path.read_text(encoding="utf-8"))
    by_id = {artifact.artifact_id: artifact for artifact in artifacts}
    pack_dir = document.get("pack_dir")
    if (not isinstance(pack_dir, str) or not re.fullmatch(r"accelerators/[a-z0-9-]{1,64}", pack_dir)
            or any(not artifact.relative_path.startswith(pack_dir + "/wheels/") for artifact in artifacts)):
        raise ModelBootstrapError("ACCELERATOR_PACK_INVALID", "pack files must stay inside their accelerator folder")
    if document.get("requires") != {"platform": "windows-x64", "openvino": RUNTIME_VERSION}:
        raise ModelBootstrapError("ACCELERATOR_PACK_INVALID", "the pack is not the OpenVINO this DubFlow calls")
    libraries = tuple(nvidia._file(item, _NAME, by_id) for item in document.get("libraries") or ())
    notices = tuple(nvidia._file(item, nvidia._NOTICE, by_id) for item in document.get("notices") or ())
    names = [item.name.casefold() for item in (*libraries, *notices)]
    preload = document.get("preload")
    if (not libraries or len(names) != len(set(names)) or not isinstance(preload, list)
            or any(not isinstance(name, str) or name.casefold() not in names for name in preload)
            or "openvino_c.dll" not in [name.casefold() for name in preload]):
        raise ModelBootstrapError("ACCELERATOR_PACK_INVALID", "pack libraries must be listed once each")
    return Pack(path, pack_dir, 0, (0, 0), 0, artifacts, libraries, notices), tuple(preload)


def activate(pack: Pack, preload: tuple[str, ...], bin_dir: Path, *, load: Callable[[str], Any] | None = None) -> Any:
    """Verify every library at the load boundary and keep it open, preload ``preload`` by absolute path, and return
    the C API (``openvino_c.Library``) of the verified build."""
    from engine.dubflow.ocr.openvino_c import Library

    with contextlib.ExitStack() as held:
        for item in pack.libraries:
            path = bin_dir / item.name
            try:
                if path.is_symlink():
                    raise OSError("library is a link")
                stream = held.enter_context(nvidia._open_locked(path))
                verified = nvidia._hash_matches(stream, item)
            except OSError as error:
                raise PackMismatch(f"{item.name} could not be verified: {error}") from error
            if not verified:
                raise PackMismatch(f"{item.name} no longer matches its pinned hash")
        if load is None:
            _HELD.append(os.add_dll_directory(str(bin_dir)))  # type: ignore[attr-defined]
            load = ctypes.CDLL
        modules = []
        for name in preload:
            try:
                modules.append(load(str(bin_dir / name)))
            except OSError as error:
                raise AcceleratorUnavailable(f"{name} could not be loaded: {error}") from error
        library = Library(bin_dir / "openvino_c.dll", load=load)
        version = library.version()
        if not version.startswith(RUNTIME_VERSION + "-"):
            raise AcceleratorUnavailable(f"OpenVINO {version} is not the pinned {RUNTIME_VERSION}")
        _HELD.extend(modules)
        _HELD.append(held.pop_all())
    return library


def prepare(app_root: Path, model_root: Path) -> Path:
    """The pack's folder, fetched (once per machine) and checked by size, without loading any of its libraries: what
    ``ocr.ovprobe`` needs before a child process tries them. Raises ``AcceleratorUnavailable`` (``silent`` off 64-bit
    Windows)."""
    reason = supported()
    if reason:
        raise AcceleratorUnavailable(reason, silent=True)
    try:
        pack, _preload = load_pack(app_root)
        return nvidia.ensure_pack(pack, model_root).parent
    except (ModelBootstrapError, OSError, ValueError, RuntimeError) as error:
        raise AcceleratorUnavailable(f"OpenVINO is unavailable: {error}") from error


def library(app_root: Path, model_root: Path, *, progress: Callable[[str, int, int], None] | None = None,
            load: Callable[[str], Any] | None = None) -> Any:
    """The verified OpenVINO C API, fetched once per machine and loaded once per process; raises
    ``AcceleratorUnavailable`` with the reason the CPU is used (``silent`` off 64-bit Windows)."""
    with _LOCK:
        if "library" in _STATE:
            return _STATE["library"]
        if "error" in _STATE:
            raise _STATE["error"]
        try:
            reason = supported() if load is None else None
            if reason:
                raise AcceleratorUnavailable(reason, silent=True)
            pack, preload = load_pack(app_root)
            bin_dir = nvidia.ensure_pack(pack, model_root, progress=progress)
            try:
                found = activate(pack, preload, bin_dir, load=load)
            except PackMismatch:
                bin_dir = nvidia.ensure_pack(pack, model_root, progress=progress, verify=True)
                found = activate(pack, preload, bin_dir, load=load)
        except AcceleratorUnavailable as error:
            _STATE["error"] = error
            raise
        except (ModelBootstrapError, OSError, ValueError, RuntimeError) as error:
            _STATE["error"] = AcceleratorUnavailable(f"OpenVINO is unavailable: {error}")
            raise _STATE["error"] from error
        _STATE["library"] = found
        _STATE["cache"] = Path(os.path.abspath(model_root)) / pack.pack_dir / "cache"
        return found


def cache_dir() -> Path | None:
    """Where compiled models are kept between runs (inside the pack folder), once ``library`` succeeded."""
    return _STATE.get("cache")
