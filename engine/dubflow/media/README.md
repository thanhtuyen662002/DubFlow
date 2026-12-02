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
