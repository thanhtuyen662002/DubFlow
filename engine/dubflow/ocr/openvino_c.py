"""OpenVINO through its C API, from the verified pack (ADR-0077).

The pack (``accelerator/openvino.py``) holds OpenVINO's own native libraries only: ``openvino_c.dll`` is called through
``ctypes``, so no Python package is imported from the model root and nothing depends on the Python version. A compiled
model gives infer requests used like ONNX Runtime sessions (``run(None, feeds)`` returns the outputs as numpy arrays),
each safe to run while the others run on other threads (``ctypes`` lets go of the GIL during the call).

The element type numbers are those of the pinned OpenVINO (``F32``); ``Request.run`` checks each output's type.
"""
from __future__ import annotations

import ctypes
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping, Sequence

# ov_element_type_e of OpenVINO 2026.5 (DYNAMIC, BOOLEAN, BF16, F16, F32, ...).
F32 = 4
_c_size_p = ctypes.POINTER(ctypes.c_size_t)


class OpenVinoError(RuntimeError):
    pass


class _Shape(ctypes.Structure):
    _fields_ = [("rank", ctypes.c_int64), ("dims", ctypes.POINTER(ctypes.c_int64))]


class _Property(ctypes.Structure):
    _fields_ = [("key", ctypes.c_char_p), ("value", ctypes.c_void_p)]


class _Devices(ctypes.Structure):
    _fields_ = [("devices", ctypes.POINTER(ctypes.c_char_p)), ("size", ctypes.c_size_t)]


class _Version(ctypes.Structure):
    _fields_ = [("build", ctypes.c_char_p), ("description", ctypes.c_char_p)]


_P = ctypes.c_void_p
_PP = ctypes.POINTER(ctypes.c_void_p)
_SIGNATURES: dict[str, tuple[Any, tuple[Any, ...]]] = {
    "ov_get_openvino_version": (ctypes.c_int, (ctypes.POINTER(_Version),)),
    "ov_version_free": (None, (ctypes.POINTER(_Version),)),
    "ov_get_last_err_msg": (ctypes.c_char_p, ()),
    "ov_free": (None, (_P,)),
    "ov_core_create": (ctypes.c_int, (_PP,)),
    "ov_core_free": (None, (_P,)),
    "ov_core_get_available_devices": (ctypes.c_int, (_P, ctypes.POINTER(_Devices))),
    "ov_available_devices_free": (None, (ctypes.POINTER(_Devices),)),
    "ov_core_set_properties": (ctypes.c_int, (_P, ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(_Property))),
    "ov_core_read_model": (ctypes.c_int, (_P, ctypes.c_char_p, ctypes.c_char_p, _PP)),
    "ov_model_free": (None, (_P,)),
    "ov_model_input_by_index": (ctypes.c_int, (_P, ctypes.c_size_t, _PP)),
    "ov_model_output_by_index": (ctypes.c_int, (_P, ctypes.c_size_t, _PP)),
    "ov_model_inputs_size": (ctypes.c_int, (_P, _c_size_p)),
    "ov_model_outputs_size": (ctypes.c_int, (_P, _c_size_p)),
    "ov_port_get_any_name": (ctypes.c_int, (_P, ctypes.POINTER(ctypes.c_void_p))),
    "ov_output_port_free": (None, (_P,)),
    "ov_core_compile_model_props": (ctypes.c_int, (_P, _P, ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(_Property), _PP)),
    "ov_compiled_model_get_property": (ctypes.c_int, (_P, ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p))),
    "ov_compiled_model_create_infer_request": (ctypes.c_int, (_P, _PP)),
    "ov_compiled_model_free": (None, (_P,)),
    "ov_infer_request_set_input_tensor_by_index": (ctypes.c_int, (_P, ctypes.c_size_t, _P)),
    "ov_infer_request_infer": (ctypes.c_int, (_P,)),
    "ov_infer_request_get_output_tensor_by_index": (ctypes.c_int, (_P, ctypes.c_size_t, _PP)),
    "ov_infer_request_free": (None, (_P,)),
    "ov_shape_create": (ctypes.c_int, (ctypes.c_int64, ctypes.POINTER(ctypes.c_int64), ctypes.POINTER(_Shape))),
    "ov_shape_free": (ctypes.c_int, (ctypes.POINTER(_Shape),)),
    "ov_tensor_create_from_host_ptr": (ctypes.c_int, (ctypes.c_int, _Shape, _P, _PP)),
    "ov_tensor_get_shape": (ctypes.c_int, (_P, ctypes.POINTER(_Shape))),
    "ov_tensor_get_element_type": (ctypes.c_int, (_P, ctypes.POINTER(ctypes.c_int))),
    "ov_tensor_data": (ctypes.c_int, (_P, ctypes.POINTER(ctypes.c_void_p))),
    "ov_tensor_free": (None, (_P,)),
}


class Library:
    """``openvino_c.dll`` of an already verified and loaded pack (``accelerator.openvino.activate``)."""

    def __init__(self, path: Path, load: Any = None) -> None:
        self.c = (load or ctypes.CDLL)(str(path))
        for name, (restype, argtypes) in _SIGNATURES.items():
            function = getattr(self.c, name)
            function.restype, function.argtypes = restype, argtypes

    def check(self, status: int, what: str) -> None:
        if status:
            detail = self.c.ov_get_last_err_msg()
            text = detail.decode("utf-8", "replace") if detail else ""
            raise OpenVinoError(f"OpenVINO {what} failed ({status}): {' '.join(text.split())[:300]}")

    def string(self, pointer: ctypes.c_void_p) -> str:
        try:
            return ctypes.string_at(pointer.value).decode("utf-8", "replace") if pointer.value else ""
        finally:
            if pointer.value:
                self.c.ov_free(pointer)

    def version(self) -> str:
        version = _Version()
        self.check(self.c.ov_get_openvino_version(ctypes.byref(version)), "version")
        try:
            return (version.build or b"").decode("utf-8", "replace")
        finally:
            self.c.ov_version_free(ctypes.byref(version))


def _properties(values: Mapping[str, str]) -> tuple[Any, list[bytes]]:
    keep = [item.encode("utf-8") for pair in values.items() for item in pair]
    array = (_Property * max(1, len(values)))()
    for index in range(len(values)):
        array[index].key = keep[2 * index]
        array[index].value = ctypes.cast(ctypes.c_char_p(keep[2 * index + 1]), ctypes.c_void_p)
    return array, keep


class Core:
    def __init__(self, library: Library, *, cache_dir: Path | None = None) -> None:
        self.lib = library
        handle = ctypes.c_void_p()
        library.check(library.c.ov_core_create(ctypes.byref(handle)), "core")
        self.handle = handle
        if cache_dir is not None:
            array, _keep = _properties({"CACHE_DIR": str(cache_dir)})
            library.check(library.c.ov_core_set_properties(handle, b"", 1, array), "cache folder")

    def devices(self) -> list[str]:
        found = _Devices()
        self.lib.check(self.lib.c.ov_core_get_available_devices(self.handle, ctypes.byref(found)), "device list")
        try:
            return [found.devices[i].decode("utf-8", "replace") for i in range(found.size)]
        finally:
            self.lib.c.ov_available_devices_free(ctypes.byref(found))

    def compile(self, model_path: Path, device: str, properties: Mapping[str, str]) -> "CompiledModel":
        lib = self.lib
        model = ctypes.c_void_p()
        lib.check(lib.c.ov_core_read_model(self.handle, str(model_path).encode("utf-8"), None, ctypes.byref(model)),
                  f"reading {Path(model_path).name}")
        try:
            inputs, outputs = _port_names(lib, model)
            array, _keep = _properties(properties)
            compiled = ctypes.c_void_p()
            lib.check(lib.c.ov_core_compile_model_props(self.handle, model, device.encode("ascii"), len(properties),
                                                        array, ctypes.byref(compiled)), f"compiling for {device}")
        finally:
            lib.c.ov_model_free(model)
        return CompiledModel(lib, compiled, inputs, outputs, self, device)


def _port_names(lib: Library, model: ctypes.c_void_p) -> tuple[list[str], list[str]]:
    names: list[list[str]] = []
    for size_of, port_of in (("ov_model_inputs_size", "ov_model_input_by_index"),
                             ("ov_model_outputs_size", "ov_model_output_by_index")):
        count = ctypes.c_size_t()
        lib.check(getattr(lib.c, size_of)(model, ctypes.byref(count)), "model ports")
        found = []
        for index in range(count.value):
            port = ctypes.c_void_p()
            lib.check(getattr(lib.c, port_of)(model, index, ctypes.byref(port)), "model port")
            try:
                name = ctypes.c_void_p()
                lib.check(lib.c.ov_port_get_any_name(port, ctypes.byref(name)), "port name")
                found.append(lib.string(name))
            finally:
                lib.c.ov_output_port_free(port)
        names.append(found)
    return names[0], names[1]


class CompiledModel:
    def __init__(self, lib: Library, handle: ctypes.c_void_p, inputs: list[str], outputs: list[str], core: Core,
                 device: str = "") -> None:
        self.lib, self.handle, self.inputs, self.outputs, self.device = lib, handle, inputs, outputs, device
        self._core = core  # the core outlives its compiled models

    def property(self, key: str) -> str:
        value = ctypes.c_void_p()
        self.lib.check(self.lib.c.ov_compiled_model_get_property(self.handle, key.encode("ascii"), ctypes.byref(value)),
                       f"property {key}")
        return self.lib.string(value)

    def request(self) -> "Request":
        handle = ctypes.c_void_p()
        self.lib.check(self.lib.c.ov_compiled_model_create_infer_request(self.handle, ctypes.byref(handle)),
                       "infer request")
        return Request(self, handle)

    def __del__(self) -> None:
        handle, self.handle = getattr(self, "handle", None), None
        if handle:
            self.lib.c.ov_compiled_model_free(handle)


class Request:
    """One infer request, used like an ONNX Runtime session by one thread at a time (``runtime.Pool`` hands it out)."""

    def __init__(self, model: CompiledModel, handle: ctypes.c_void_p) -> None:
        self.model, self.handle, self.lib = model, handle, model.lib
        self.device = model.device  # what runtime.Pool takes out after a failure

    def get_inputs(self) -> list[Any]:
        return [SimpleNamespace(name=name) for name in self.model.inputs]

    def get_outputs(self) -> list[Any]:
        return [SimpleNamespace(name=name) for name in self.model.outputs]

    def run(self, output_names: Sequence[str] | None, feeds: Mapping[str, Any]) -> list[Any]:
        import numpy as np

        lib, c = self.lib, self.lib.c
        if set(feeds) != set(self.model.inputs):
            raise OpenVinoError(f"inputs {sorted(feeds)} do not match the model's {self.model.inputs}")
        held = []
        for index, name in enumerate(self.model.inputs):
            array = np.ascontiguousarray(feeds[name], dtype=np.float32)
            held.append(array)
            dims = (ctypes.c_int64 * array.ndim)(*array.shape)
            shape = _Shape()
            lib.check(c.ov_shape_create(array.ndim, dims, ctypes.byref(shape)), "input shape")
            tensor = ctypes.c_void_p()
            try:
                lib.check(c.ov_tensor_create_from_host_ptr(F32, shape, array.ctypes.data_as(ctypes.c_void_p),
                                                           ctypes.byref(tensor)), "input tensor")
                lib.check(c.ov_infer_request_set_input_tensor_by_index(self.handle, index, tensor), "input")
            finally:
                c.ov_shape_free(ctypes.byref(shape))
                if tensor.value:
                    c.ov_tensor_free(tensor)
        lib.check(c.ov_infer_request_infer(self.handle), "inference")
        wanted = range(len(self.model.outputs)) if output_names is None else [self.model.outputs.index(n) for n in output_names]
        found = []
        for index in wanted:
            tensor = ctypes.c_void_p()
            lib.check(c.ov_infer_request_get_output_tensor_by_index(self.handle, index, ctypes.byref(tensor)), "output")
            try:
                kind, shape, data = ctypes.c_int(), _Shape(), ctypes.c_void_p()
                lib.check(c.ov_tensor_get_element_type(tensor, ctypes.byref(kind)), "output type")
                if kind.value != F32:
                    raise OpenVinoError(f"output {index} is element type {kind.value}, not f32")
                lib.check(c.ov_tensor_get_shape(tensor, ctypes.byref(shape)), "output shape")
                try:
                    dims = tuple(int(shape.dims[i]) for i in range(shape.rank))
                finally:
                    c.ov_shape_free(ctypes.byref(shape))
                lib.check(c.ov_tensor_data(tensor, ctypes.byref(data)), "output data")
                count = int(np.prod(dims, dtype=np.int64))
                values = np.ctypeslib.as_array(ctypes.cast(data, ctypes.POINTER(ctypes.c_float)), shape=(count,)) \
                    if count else np.empty(0, np.float32)
                found.append(values.reshape(dims).copy())
            finally:
                c.ov_tensor_free(tensor)
        del held
        return found

    def __del__(self) -> None:
        handle, self.handle = getattr(self, "handle", None), None
        if handle:
            self.lib.c.ov_infer_request_free(handle)
