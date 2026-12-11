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
   - The frames `frame_at` read are read from one FFmpeg per block of times less than 4 s apart, at most 48 frames
     per block. FFmpeg refuses a `select` expression of about 100 terms or more (fewer with longer frame numbers).
   - An FFmpeg that fails raises an error. A lost block must not read as a block without text: an early cap of 600
     frames made every read come back empty, and it was caught by comparing results with base.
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
  full-rate 1080p decode got slower in wall time with copy-back. It is left for a measured follow-up. It is the next
  lever for the face scans and 4K sources, which are bound by decoding (see the floors under Measurements).

## Measurements
**Setup.**
- i7-12700H with Iris Xe, `DUBFLOW_THREADS=all`, alone in the job queue.
- Each phase ran in its own process. Base (main before this change) and the new engine were interleaved in one queued
  job, so they ran under the same conditions.
- "Same result" means equal JSON output (times, boxes, readings, faces, rows) to the precision the tools store.
- Inputs:
  - `check_film` phases on the 120 s from 300 s of Pinglu's 952 s final film;
  - `find_clean_windows` and faces on two 1080p ITER sources and one 4K VP9 source;
  - `verify_clean_plan` on 48 ITER plan slices.
- Floor: the new engine with a model that costs nothing. What remains is decoding, pre- and post-processing.
  For read and verify the floor is a lower bound: with no text found, nothing is recognised and no neighbour frame
  is read.

Wall time in seconds (CPU time in CPU-seconds in brackets):

| Phase | Base | `cpu` (pools) | `openvino-cpu` (default) | `openvino` (GPU+CPU) | Floor | Same result |
|---|---|---|---|---|---|---|
| check_film: flashes | 6.0 (65) | 6.1 (63) | – | – | – | yes |
| check_film: text | 145.8 (2787) | 60.0 (901) | **34.5 (549)** | 32.0 (505) | 8.5 | yes, all |
| check_film: read | 239.4 (4383) | 62.9 (964) | **24.3 (322)** | 24.9 (351) | ≥ 11.3 | yes, all |
| check_film: bars | 6.2 (62) | 6.2 (61) | – | – | – | yes |
| check_film: blur | 35.2 (96) | **11.1 (112)** | – | – | – | yes |
| check_film: sheets | 6.9 (23) | 6.3 (21) | – | – | – | yes |
| find_clean_windows, 1080p | 131.4 (2500) | 68.3 (1013) | **36.7 (538)** | 34.6 (561) | 15.2 | yes, all |
| find_clean_windows, 4K | 224.8 (4349) | 101.9 (1646) | **81.5 (1088)** | 83.5 (962) | 71.7 | yes, all |
| faces, 1080p | 21.0 (392) | 13.7 (148) | **13.9 (154)** | 14.3 (157) | 14.1 | yes, all |
| faces, 4K | 106.4 (2058) | 63.9 (573) | **63.9 (571)** | 64.6 (575) | 75.8 | yes, all |
| verify_clean_plan, 48 slices | 1580.3 (30642) | 472.6 (6999) | **161.0 (2143)** | 196.9 (2392) | ≥ 45.4 | yes, all |

What the table shows:
- **The `check_film` window.** 439.5 s → 88.5 s of wall time (5.0×) and 7416 → 1127 CPU-s (6.6×). Scaled to the
  whole film, that is about 58 min → 12 min. Reads scale with the text a film shows, so the scaling is rough.
- **`verify_clean_plan`** is 9.8× faster and uses 14.3× less CPU.
- **A second job on the machine** now slows a scan by its share of the CPU, not by orders of magnitude. With the old
  spinning threads, one detector under a second job took 7.0 s a frame; without spinning it took 42 ms.
- **The GPU.** On the Iris Xe, the GPU next to the CPU changes no phase by more than a few percent. In
  `verify_clean_plan` it is slower: 197 s against 161 s.
- **Decoding bounds faces and 4K sources.** Their time is the floor's, so no model device makes them faster; hardware
  decoding would.
- **A CUDA GPU (estimate, not measured).** The model share of a phase is its time above the floor. A CUDA GPU would
  bring the model-bound phases close to their floor: text about 10 s instead of 34.5 s, reads about 12–15 s instead
  of 24 s, `find_clean_windows` on 1080p about 16 s instead of 37 s, `verify_clean_plan` about 50–60 s instead of
  161 s. It would not change the faces or 4K rows. For the whole film, `check_film` would take about 7 min instead of
  12.

## Consequences
- **No test needs OpenVINO, a GPU or the network.** A fixture wheel and a fake C library cover the pins, extraction,
  tamper repair before load, the version check and the fallbacks. Fakes cover the pools, the ordering, the device
  choice and the recogniser's metadata. Real FFmpeg covers block reads against `frame_at`, and a copy of the old
  code covers `frame_look` bit for bit.
- **On first use, users download 87.6 MB once.** About 106 MB stays on disk, plus each process hashes 106 MB in
  about 0.2 s.
- **Not proven:** other Intel GPU generations and drivers. A device that fails to compile is skipped, and its
  reason is printed.
