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
   - `auto` (the default) = `openvino-cpu`: OpenVINO on the CPU (the text detector: `openvino-gpu`, see the
     amendment below).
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
  Decided by the amendment below (#1289).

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

## Amendment (#1289): GPU decoding, the text detector on the GPU, stage timings

**Context.** Two documentary jobs at once keep the i7-12700H at 100% CPU; `plan_visuals` took 74–108 min on the
Fehmarnbelt film. Decoding is the floor of most reads (see Measurements), and the CPU is the scarce resource, so CPU
seconds are what is compared here, measured at idle priority on the busy machine.

**Decisions.**
1. **GPU decoding with the CPU decoder's frames** (`media/hwdecode.py`). A read decodes with d3d11va only when, for
   that video, the first 6 frames brought back through `hwdownload,format=<nv12|p010le>,format=<pix_fmt>` hash
   (framemd5) as the CPU decoder's; scaling and the rest of the graph stay on the CPU, so every scan, check and
   render slice is bit-identical. The check costs 1–3.6 s per video and is kept per file, size and time. Used by the
   frame scan, look, layout, faces, the clean scan, text windows, shots, every check_film read and render slices
   (not with NVENC). `DUBFLOW_ACCELERATOR=cpu` forces the CPU.
2. **A decoder change mid-stream goes back to the CPU.** FFmpeg reinitialises the hardware decoder when the colour
   tags change, and the frames after it differ even with `-reinit_filter 0`. A read raises FFmpeg's log level to
   `info`, watches it for `hwaccel changed`, and reads on from the frame it had reached on the CPU; shots, scene
   cuts and render slices run again on the CPU. Any other GPU failure forgets the video and reads it on the CPU.
3. **Not used:** scaling on the GPU (`vpp_qsv`, `scale_d3d11`) and grey straight from nv12 change pixels (the latter
   at 1:1 on a 1080p source); MPEG-2 fails the check (its IDCT); an analysis proxy, since decoding at the source's
   size is already cheap on the GPU.
4. **The text detector runs on the GPU by default** (`DETECTOR_AUTO = "openvino-gpu"`, GPU alone, the CPU without a
   usable GPU). The recogniser stays on the CPU, and faces stay on `openvino-cpu` (not measured). This differs from
   decision 7's `openvino` (GPU and CPU in one pool), which still did most of the work on the CPU.
5. **Stage timings** (`docu/stagetime.py`). `scan_sources`, `plan_visuals`, `verify_clean_plan`,
   `render_rough_cut` and `check_film` return `timing` {wall_s, cpu_s, cores, children} and append it to
   `.dubflow-work/timings.jsonl`. FFmpeg and other children are counted through a Windows job object created with
   breakaway allowed, so the app's own `CREATE_BREAKAWAY_FROM_JOB` spawns still work.
6. **`ingest.events` as whole arrays.** A profile of a warm re-plan spent 126 of 138 s in its frame loops (the flash
   and dip windows, two sliding medians). Whole-array versions give the same events in the same order: a frozen copy
   of the loops checks them in the tests, and all 22 sources of the film gave the same events (108.7 s → 4.4 s).

**Measurements** (CPU seconds; every GPU result identical to the CPU's):

| Read | Source | CPU | GPU |
|---|---|---|---|
| frame scan, every frame | 15 s, 4K60 VP9 | 45.4 | 22.5 |
| clean scan decode, 2 fps | same | 39.8 | 2.8 |
| look / layout / faces decode | same | 40.4–43.4 | 1.1–2.5 |
| shots | 20 s, 4K25 | 32.5 | 14.0 |
| four text windows | 4K60 VP9 | 62.0 | 7.6 |
| film bars, 10 fps / every frame | 30 s of film | 27.5 / 34.9 | 4.8 / 21.7 |

| Text detector (with GPU decoding) | openvino-cpu | openvino-gpu |
|---|---|---|
| clean scan, 1080p source (307 frames) | 171 CPU-s, 38–40 s | 69–77 CPU-s, 29–34 s |
| clean scan, 4K source (667 frames) | 387 CPU-s, 113 s | 144 CPU-s, 98 s |
| verify_clean_plan, first 12 scenes | 3,244 CPU-s, 748 s | 1,273 CPU-s, 837 s |

The boxes and the slices found with text were the same on both devices.

**Consequences.**
- Full-rate 1080p decoding with copy-back is slower in wall time than the CPU when cores are free (about 5.8 s
  against 4.2 s for 30 s of film), and verify_clean_plan's detector 12% slower: both trade wall time on an idle
  machine for less than half the CPU when the machine is shared.
- No test needs a GPU: a fake FFmpeg covers the decoder-change fallback and the slice retry; on Windows with an
  H.264 encoder, real D3D11VA reads are compared with CPU reads.
- Not proven: other GPUs and drivers. The per-video check rejects a decoder whose frames differ, and a failure falls
  back to the CPU.

## Amendment (#1295): check_film's wait

**Context.** A full check_film took 25–28 min on the 9:49 German Fehmarnbelt film (1.2.39). Here the wait is what
counts: the check runs once per film, after the render, while nothing else waits on the CPU. Its parts on a copy of
that film (BelowNormal, the code of this change before the decisions below), in wall seconds: text on every frame
883, the 1080p reads 372, the contact sheets 211, the cut scan 157, blur 90, bars 58 (1,781 in all).

**Decisions.**
1. **Stages time their parts** (`stagetime.part`): check_film's `timing.parts` and its timings.jsonl line give wall
   and CPU seconds for flashes, text, read, bars, blur and sheets.
2. **The every-frame detector runs on the GPU and the CPU at once** (`FRAME_DETECTOR_AUTO = "openvino"`,
   `Readers.frame_detector`). On 1,200 frames of the film at 640 px: GPU alone 32.8 frames/s, GPU and CPU 64.2,
   CPU alone 42.9, with bit-identical boxes. The 1080p reads keep decision 4's detector. Half precision on the GPU
   gave other boxes on almost every frame and was no faster.
3. **check_film decodes on the CPU** (`filmqa.GPU_DECODE = False`). The cut scan of 120 s of the film took 26.5 s
   with GPU decoding and 7.9 s on the CPU, with the same cuts; 60 s at 640 px took 10.5 s against 5.9 s. The GPU
   decoder also competes with the detector for the GPU.
4. **Contact sheets grab 4 frames at a time** (`sheets.GRABS`): each frame is its own FFmpeg seek, which waits on
   decoding from the keyframe before.
5. **The 1080p reads run 8 frames at once** (`filmqa.READ_WORKERS`, or the detector's sessions if more), so frames
   are recognised on the CPU while others wait on the GPU detector. 90 reads of the film: 63 s with GPU decoding and 2
   at once, 51 s on the CPU with 2, 32 s with 8, the same readings. The GPU and CPU detector for these reads saved
   another 10 s for 2.5 times the CPU seconds, so they keep decision 4's.
6. **Not used:** skipping frames whose neighbours show the same boxes and nearly the same picture. On 4,800 frames of
   the film it saved 4–29% of the detector's work and dropped real boxes on up to 11 frames, so the guarantee of a
   detector on every frame would not hold.

**Result.** The same full check of the same copy, on the same busy machine: 1,781 → 876 s wall (text on every frame
883 → 248, the 1080p reads 372 → 357, sheets 211 → 101, the cut scan 157 → 45, blur 90 → 81, bars 58 → 38), with the
same findings (316 text intervals, 23 overlay, 215 unsure, 541 physical, 90 repeats). The CPU seconds rise (the
detector's share on the CPU): a full check is meant to be run once, after the render, while partial and baseline
checks re-read only the slices that changed.

## Amendment (#1307): devices are tried in a child process first

On a tester's PC, the first text scan of `plan_visuals` ended the MCP server with `exit status 0xc0000005`, and every
later tool call failed. OpenVINO runs inside the calling process through ctypes, and the text detector runs on the GPU
by default (#1289). An access violation in OpenVINO, its GPU plugin or the OpenCL driver under it therefore ends the
whole process, not just one frame. The scan read the 1080p still clip, not the 8K picture, so the picture's size was
not the cause.

1. **A child process first.** Before a process loads OpenVINO for a model (`ocr/ovprobe.py`), a child process of the
   same runtime does the work once. It runs with `-I`, as the file itself.
   - It loads the verified pack and lists the devices.
   - It compiles the model for each candidate device and runs it once. The text detector runs on zeros of a padded
     960-wide frame.
   - The candidates are the devices `openvino_devices` picks, plus the CPU.
   - It prints one line per step, so the parent knows which step it stopped in.
2. **Only devices it came back from are loaded.**
   - If the child crashes or hangs (300 s) on a device, that device is not used, and another child tries the rest.
   - If the child crashes before it lists the devices, OpenVINO is not loaded at all, and the models run on ONNX
     Runtime's CPU build with the reason.
   - The parent never lists devices itself, because listing loads every plugin.
3. **Kept per PC.** The answers are kept in `probe.json` in the pack folder, keyed by the OpenVINO build and the display
   drivers (read from the registry).
   - A PC tries each model once, and again after a GPU driver update.
   - A refusal that OpenVINO itself reports, such as a library that does not verify, is not kept.
   - The file is never read or written through a link.
4. **Cost.** On the Iris Xe, the first detector test took 14.5 s with a cold GPU compile. That compile fills the
   compile cache, so the parent's own compile afterwards took 3.8 s. Every later process only reads `probe.json`.

