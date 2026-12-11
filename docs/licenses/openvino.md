# OpenVINO 2026.5.1 (optional pack for the documentary tools)

OpenVINO and oneTBB are Intel open-source software under the Apache License 2.0. Intel publishes them as the `openvino` 2026.5.1 wheel on PyPI. The wheel's `openvino-2026.5.1.dist-info/licenses/LICENSE` is the Apache 2.0 text. Its `licensing/runtime-third-party-programs.txt`, `onetbb_third-party-programs.txt` and `onednn_third-party-programs.txt` list the third-party components built into the runtime, the oneTBB libraries and the CPU plugin.

**What DubFlow stores:** DubFlow does not keep these libraries in Git, and it does not ship them in its installer.

**When they are downloaded:** on 64-bit Windows, the first time a documentary tool runs a frame model (text detection, text recognition, face detection), unless `DUBFLOW_VISION_DEVICE=cpu`. They come directly from PyPI to the user's machine (ADR-0077).

**How they are stored:**
- `models/manifests/accelerator-openvino-v1.json` pins the wheel and each library DubFlow extracts from it by size and SHA-256. These are `tbb12.dll`, `tbbmalloc.dll`, `tbbbind_2_5.dll`, `openvino.dll`, `openvino_c.dll`, `openvino_onnx_frontend.dll`, `openvino_intel_cpu_plugin.dll` and `openvino_intel_gpu_plugin.dll`.
- They are extracted unmodified into `<model root>/accelerators/openvino-v1/bin`.
- The licence files sit next to them as `LICENSE-openvino.txt`, `runtime-third-party-programs.txt`, `onetbb_third-party-programs.txt` and `onednn_third-party-programs.txt`.
- The wheel is deleted after extraction. No Python file from the wheel is used.

**How they are used:** only to run DubFlow's own ONNX frame models on the user's CPU or Intel GPU.

Apache 2.0 allows redistribution with the licence and notices. Before DubFlow itself ships these files, for example in an offline installer, the third-party programs files must be reviewed.
