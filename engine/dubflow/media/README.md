# App-owned media adapter

`MediaProbe` and `FfmpegMediaAdapter` are the production worker boundary for
local media. They require absolute executable paths supplied by the app-owned
runtime manifest plus an explicit trusted runtime root; a command found
through `PATH`, a symlink, or a binary outside that root is rejected. Every
process is started with an argv tuple and `shell=False`, with stdin closed and
bounded diagnostic output.

`MediaProbe` consumes FFprobe JSON and preserves rational time-bases, signed
start PTS and integer durations. Its timeline API performs explicit integer
rescaling with named rounding modes; it never converts durable identity to
floating seconds. `FfmpegMediaAdapter` provides audio extraction, H.264/AAC
rendering with optional subtitle/audio inputs, and video/audio muxing. All
outputs are created as private sibling `.partial` files and atomically
published only after FFmpeg exits successfully and writes non-empty bytes.

## H.264 encoders (`encoders.py`, #1075)

The redistributed LGPL FFmpeg build does not contain GPL-only `libx264`. It
has every vendor's hardware encoder and two CPU encoders. `h264_encoders`
encodes a 256×256 test picture with each hardware encoder, once per FFmpeg
executable, with the same options a real encode uses (the film's and a
render's, in one FFmpeg). The ones that succeed go first, in this order:

1. `h264_nvenc` (NVIDIA, with CUDA decode);
2. `h264_qsv` (Intel Quick Sync);
3. `h264_amf` (AMD);
4. `h264_mf_hw`: not an FFmpeg name, `h264_mf -hw_encoding 1`, the GPU's own
   encoder behind Media Foundation;
5. `libopenh264` (CPU);
6. `h264_mf` in software (CPU).

Every caller keeps the rest of the chain as its fallback: a driver that breaks
mid-render finishes on the next encoder, and the output stays H.264 without a
GPU. `DUBFLOW_ACCELERATOR=cpu` skips the probes and uses OpenH264, then Media
Foundation. Media Foundation in software encodes Constrained Baseline only
(it refuses `-profile:v`); every other encoder encodes High profile. QSV and
Media Foundation's hardware encoder take NV12, so `rate_args` ends with each
encoder's own `-pix_fmt` and callers must not add another one after it.

- `rate_args(encoder, bitrate)`: average bitrate with a 1.5× peak (the dubbing
  render's bitrate follows its source, `video_bitrate`).
- `film_args(encoder)`: the documentary film, which is uploaded to YouTube:
  QSV ICQ 16 (`-global_quality 16 -preset veryslow`), NVENC constant quality
  18 capped at 40 Mb/s, every other encoder 20 Mb/s.

Measured on a 16 s 1080p30 shot of water shimmer and foliage (481 frames, SSIM
against the lossless picture with frames paired by index, the shipped FFmpeg
on an i7-12700H with Iris Xe):

| Encoder and options | Profile | Mb/s | SSIM | Speed |
| --- | --- | --- | --- | --- |
| `h264_mf -b:v 8M` (up to 1.2.12) | Constrained Baseline | 10.2 | 0.923 | 3.5× |
| `h264_mf -b:v 20M` | Constrained Baseline | 17.1 | 0.946 | 4.4× |
| `libopenh264 -b:v 20M -profile:v high` | High | 17.6 | 0.985 | 1.1× |
| `h264_mf -hw_encoding 1 -b:v 20M -profile:v 100` | High | 20.3 | 0.990 | 3.4× |
| `h264_qsv -b:v 20M -maxrate 30M -preset veryslow` | High | 19.7 | 0.990 | 3.8× |
| `h264_qsv -global_quality 16 -preset veryslow` (the film) | High | 20.3 | 0.992 | 3.4× |

Speed is real time × n, decoding the lossless FFV1 reference included. Pair
frames by index when the reference is FFV1 in Matroska: its millisecond
timestamps make FFmpeg's `ssim` pair some frames with their neighbour, which
pulls every score down (0.904 and 0.957 for the first and last rows).

Constant quality spends the bits where the picture needs them: on a 10 min
documentary of mostly calm construction footage the film averages about
8 Mb/s, while its most detailed slices get 23–32 Mb/s.

## GPU decoding with the CPU decoder's frames (`hwdecode.py`, #1289)

The documentary reads (shots, the frame, look, layout and face scans, the
text scan of the clean framing, the plan check's windows, `check_film`) and
the render's footage slices decode on the GPU through D3D11VA (Windows' own
video API, any vendor). Every frame comes back to system memory in the CPU
decoder's own pixel format (`hwdownload,format=nv12,format=yuv420p`) before
any other filter, so each read gives the CPU decode's bytes. Only a
frame-dropping filter (`fps`, `select` on times or frame numbers) runs before
the download.

- **Checked per video.** The first 6 frames must hash the same both ways
  (`framemd5`, two FFmpeg runs, about 1–2 s, once per FFmpeg, file and file
  version in a process). A source in another format (4:2:2, full range,
  `yuvj420p`), a driver that decodes differently, or a machine without
  D3D11VA keeps the CPU decoder. `DUBFLOW_ACCELERATOR=cpu` never probes.
- **Not used:** scaling on the GPU (`vpp_qsv`, `scale_d3d11`) changed the
  pixels (a mean of 3.6 grey levels on 4K scaled to 384×216), and so did
  reading grey straight from NV12 at a 1:1 scale.
- **A decoder change part-way.** Where a stream's parameters change (a joined
  file whose second half is tagged BT.601, a new H.264 sequence header), the
  GPU decoder starts a new frame pool and FFmpeg rebuilds the filters, even
  under `-reinit_filter 0`. A rebuilt `scdet`, `fps` or `select` restarts,
  so the cuts and frames after it could differ from the CPU's. A GPU read
  logs at info level into a file read alongside its frames. FFmpeg writes
  `Reconfiguring filter graph because … hwaccel changed` before the first
  frame through the new filters, so the read stops before using that frame
  and the CPU read continues from it (`read`, `resilient`). A whole run
  (shots, a render slice) is run again on the CPU when its log has that line.
- **Failures.** A GPU read that fails goes on from the CPU, skipping the
  frames it already gave; the video stays on the CPU for the process. A
  render slice retries the same encoder with the CPU decoding (`_encode`).
  NVENC keeps its own CUDA decode.

CPU seconds (FFmpeg `-benchmark`, user + system) on the shipped FFmpeg,
i7-12700H with Iris Xe, idle priority beside two docu jobs; every GPU output
byte-identical to the CPU's:

| Read | Source | CPU decode | D3D11VA |
| --- | --- | --- | --- |
| frame scan, every frame, 384×216 grey | 15 s 4K60 VP9 | 45.4 s | 22.5 s |
| text scan, 2 fps, 960 px | 15 s 4K60 VP9 | 39.8 s | 2.8 s |
| look scan, 1 fps, ≤1920 grey | 15 s 4K60 VP9 | 40.8 s | 2.5 s |
| layout scan, 1 fps, 16×9 | 15 s 4K60 VP9 | 40.4 s | 1.1 s |
| face scan, 1 fps, 640 px | 15 s 4K60 VP9 | 43.4 s | 2.3 s |
| shots (`scdet` + slow thumbnails) | 20 s 4K25 VP9 | 32.5 s | 14.0 s |
| plan-check windows, 4 seeks of 1.2–4 s | 4K60 VP9 | 62.0 s | 7.6 s |
| `check_film` bars, 10 fps grey | 30 s of a 1080p film | 27.5 s | 4.8 s |
| `check_film` blur, every frame, 1080p grey | 30 s of a 1080p film | 34.4 s | 19.5 s |

A full-rate 1080p read is the one case slower in wall time when cores are
free (4.2 s instead of 5.8 s for 30 s of film): copying every frame back
caps it near 155 frames a second. It still frees half its CPU for the other
job.

The production worker supplies the probed video stream to audio extraction.
`source-video-origin-pcm-v1` preserves input timestamps and aligns PCM zero
to the exact first video point rescaled with floor rounding. Late audio is
padded, early audio trimmed and timestamp gaps retained. Rendering with the
source probe normalizes the first video frame and audio to the same origin
before subtitle burn-in. Unknown source origins are refused. Legacy adapter
calls without this optional metadata retain their earlier behavior; they do
not establish source alignment. Checkpoint compatibility is in ADR0028.

Burn-in subtitles are copied to a private safe basename and FFmpeg runs from
the output directory. This avoids passing a drive-qualified or user-named path
through the subtitles filter grammar while retaining shell-free argv.

The module intentionally has no fixture backend or model selection. ASR,
translation and TTS workers inject their own app-owned model adapters and use
these operations for media I/O.

For a source without audio, `create_silent_audio` provides a bounded stereo
PCM bed when the worker already has valid dialogue captions. Its sample count
comes from integer source duration/time-base, and it validates the WAV before
atomic publication. It never supplies dialogue text. QC and mix provenance
identify this generated silence; see ADR0024 for compatibility and recovery.
