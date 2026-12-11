# ADR-0077: Faster frame models and frame reading for the documentary checks

Status: Accepted. Issue #1236. Builds on ADR-0062 (clean picture and film check), ADR-0072 (dense reads, partial
checks), ADR-0038/ADR-0039 (verified accelerator packs) and ADR-0033 (signed updates).

## Context

The documentary tools run three small ONNX models over tens of thousands of frames:
- the PP-OCRv4 text detector and recogniser (`check_film`, `find_clean_windows`, `verify_clean_plan`);
- YuNet faces (visual planning).

`check_film` on a 16-minute film took about 85 min, and 5–7 h when another job shared the CPU. A profile on the
i7-12700H (6P+8E cores, Iris Xe) under the job queue (`DUBFLOW_THREADS=all`) found:

- **One session with 20 spinning threads.** Each model was one ONNX Runtime session with 20 intra-op threads that spin
  between runs. A 640-px frame does not split well over 20 threads. The spinning ate the cores of every other job on
  the machine: with a second job running, the same detector took 7 s a frame instead of 42 ms.
- **Frames ran one at a time.** Decoding, pre- and post-processing waited for each model run.
- **One FFmpeg seek per read frame.** `read_text` started FFmpeg for every read time and again for each neighbour.
- **The blur measure.** `frame_look` cost about 45 ms of numpy per 1080p frame, 26 min for the film.
- **A no-text pre-filter would not help.** Only 1–5 % of consecutive film frames are nearly unchanged (3 × 40 s
  measured), so skipping still frames saves almost nothing.

## Decision

1. **Session pools that do not spin** (`ocr/runtime.py`).
   - A model is a `Pool` of ONNX Runtime sessions. Each session gets a share of the thread budget (4 threads, at most
     6 sessions), with `allow_spinning=0`.
   - `ordered_map` keeps `workers` frames in flight and yields the results in frame order. FFmpeg decodes ahead in
     its own process.
   - The callers changed are `every_frame_text`, `blur`, `read_text`, `clean.scan`, `faces.scan` and
     `textcheck.read_window`. Their outputs are unchanged.
2. **The text detector without per-frame waste** (`ocr/textdet.py`).
   - The input tensor is filled through a 256-entry table per channel, straight into the padded size.
   - The brightness signature, which only the dubbing caption scan uses, is not computed.
   - The boxes are the ones `clean.detect` gave, bit for bit.
   - `CaptionScanner` itself is untouched: the dubbing caption-scan cache is keyed by its file.
3. **Reading frames in blocks** (`filmqa.frames_at`).
   - The frames `frame_at` read are read from one FFmpeg per block of times less than 4 s apart, at most 600 frames
     per block.
   - Each block uses an exact seek half a frame before its first frame, and selects frames by number.
   - `read_text` reads the given times first, then only the neighbours of the times that read something.
   - It keeps every-8th-pixel thumbnails for the classing, which only ever used those.
   - The frames are pixel-identical to `frame_at`'s.
4. **An exact, cheaper blur measure.** `frame_look` takes the steps in uint8 (larger minus smaller) and sums them as
   integers. Every mean is the one a float mean of the int16 differences gave, bit for bit, at about a third of the
   work. The blur phase measures 3 frames at once.
5. **OpenVINO from a verified pack.**
   - **The pack.** `models/manifests/accelerator-openvino-v1.json` pins Intel's `openvino` 2026.5.1 wheel on PyPI by
     URL, size and SHA-256 (87.6 MB). It also pins the 8 native libraries DubFlow uses from it (oneTBB, OpenVINO, its
     C API, the ONNX reader, the CPU and GPU plugins) and the 4 licence files.
   - **Extraction.** The ADR-0038 rules apply unchanged: only pinned members are extracted, into
     `<model root>/accelerators/openvino-v1`, through create-only temporary files renamed after their hash matches.
     The wheel is then deleted (about 106 MB stays on disk).
   - **No Python package from the model root.** `ocr/openvino_c.py` calls `openvino_c.dll` through ctypes, so the
     pack does not depend on the Python version.
   - **At the load boundary.** Every library is opened with read-only sharing (a link is opened as itself), hashed
     against the signed release's pin, and kept open for the life of the process, because the plugins load later,
     when a model is compiled for their device. oneTBB, OpenVINO and its C API are preloaded by absolute path, and the
     build must report version 2026.5.1. A mismatch restores the pack once from a freshly verified wheel; otherwise
     the CPU build is used.
   - **When it is fetched.** Only on 64-bit Windows, on first use. Compiled models are cached in the pack folder
     (`cache`).
6. **Float32 on every device.**
   - All models compile with `INFERENCE_PRECISION_HINT=f32` and the throughput hint.
   - On real frames (180 Pinglu frames at 640 and 1524 px, 187 readings, 150 ITER frames with 139 faces):
     - the boxes on OpenVINO CPU and GPU are bit-identical to ONNX Runtime's;
     - the readings have the same text, with scores within 2e-5;
     - the faces are within 4e-5.
   - A GPU's default half precision changed the boxes on every frame and 14 of the 187 readings, so it is not used.
   - The caches (`clean_scan.json`, `face_scan.json`, `clean_checks.json`) keep their identities: GPU, OpenVINO CPU
     and ONNX Runtime results are interchangeable, as ASR chunks are under ADR-0038.
7. **Where the models run** (`DUBFLOW_VISION_DEVICE`):
   - `auto` (the default) = `openvino-cpu`: OpenVINO on the CPU.
   - `openvino`: OpenVINO on an Intel GPU and the CPU at once, with requests of both devices in one pool.
     `openvino-gpu`: OpenVINO on the GPU only. In both, the recogniser stays on the CPU, because its input width
     changes with every batch, which is slow on a GPU.
   - Why the GPU is not the default: on the Iris Xe, `openvino` was within a few percent of `openvino-cpu` in every
     phase, in both wall time and CPU time. It also paid a GPU compile in every process (25 s the first time, a few
     seconds from the cache).
   - `cpu`: ONNX Runtime's CPU build, as pooled in decision 1.
   - Any failure falls back to `cpu`, with one `[vision]` line on stderr giving the reason: off 64-bit Windows, no
     network, a hash mismatch, a library that does not load, or a device that does not compile.
   - A GPU that fails a run part-way (a driver reset, a lost device) leaves the pool for good. The run is repeated on
     the other sessions, which do the rest of the scan. A failure with no other device left is the scan's failure,
     as before.

## Not decided here
- **CUDA** (the ADR-0039 pack) would need its own vision process: ONNX Runtime GPU must be the first `onnxruntime`
  a process imports, and the MCP server has already imported the CPU build. That is a follow-up.
- **DirectML** clashes with the shipped `onnxruntime` module in the same way.
- **Hardware decoding.** Measured, d3d11va/QSV cut decode CPU a lot (4K VP9 at 2 fps: 49 → 4 CPU-s per minute), but
  full-rate 1080p decode got slower in wall time with copy-back. It is left for a measured follow-up.

## Consequences
- **Measured on the i7-12700H** (same conditions, base and new engines interleaved in one queued job): see
  `docs/perf/docu-scan-speed-1236.md`.
- **No test needs OpenVINO, a GPU or the network.** A fixture wheel and a fake C library cover the pins, extraction,
  tamper repair before load, the version check and the fallbacks. Fakes cover the pools, the ordering, the device
  choice and the recogniser's metadata. Real FFmpeg covers block reads against `frame_at`, and a copy of the old
  code covers `frame_look` bit for bit.
- **On first use, users download 87.6 MB once.** About 106 MB stays on disk, plus each process hashes 106 MB in
  about 0.2 s.
- **Not proven:** other Intel GPU generations and drivers. A device that fails to compile is skipped, and its
  reason is printed.
