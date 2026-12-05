"""Visual segments and the FFmpeg command that renders one product video."""
from __future__ import annotations

from array import array
from dataclasses import dataclass, replace
import math
import os
from pathlib import Path
import sys
from typing import Sequence
import wave

from .layout import FPS, FULL_FRAME_RATIO, GRADIENT, HEIGHT, MEDIA_HEIGHT, PANEL_COLOR, WIDTH

IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp"})
VIDEO_SUFFIXES = frozenset({".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"})
MUSIC_SUFFIXES = frozenset({".mp3", ".m4a", ".aac", ".wav", ".ogg", ".flac"})
MAX_SEGMENT_MS = 5000
ENCODER = "h264_mf"
# Sharp text and product detail for short vertical clips; h264_mf defaults far lower.
VIDEO_BITRATE = "6M"
# Photos are scaled past the frame so a slow pan has room to move.
_PAN_SCALE = 1.12
# "Tự giảm nhạc khi có giọng" (#1113): the voice-keyed guard the documentary's mix uses (``docu/automix.py::SIDECHAIN``,
# a test keeps the two equal), then the music fades out over the last FADE_OUT_MS.
DUCKING = "sidechaincompress=threshold=0.15:ratio=3.5:attack=80:release=550:makeup=1:knee=6"
FADE_OUT_MS = 1000
# A clip's own sound under the voice: at most 30 %.
MAX_CLIP_SOUND = 0.3
# #1168, whenever a clip is heard: each heard slice fades in and out over CLIP_FADE_MS (a third of a short slice), and the
# clips' sound together is lowered under the voice (keyed on it like the music, but gentler) and held under a ceiling,
# so a loud motor stays a real background sound and never whines over the narration.
CLIP_FADE_MS = 80
CLIP_DUCKING = "sidechaincompress=threshold=0.08:ratio=3:attack=20:release=300:makeup=1:knee=4"
CLIP_LIMITER = "alimiter=limit=0.25:attack=5:release=60:level=0"
# #1168: no slice of the picture is shorter than MIN_SLICE_MS, and a clip is never looped into a flash shorter than that.
MIN_SLICE_MS = 800
# A clip too short for its slice is slowed to fill it, with this much to spare (so its end is never read past).
STRETCH_SPARE_MS = 100
SAMPLE_RATE = 48000
FRAME_SAMPLES = SAMPLE_RATE // FPS  # audio samples in one frame (48 kHz)


@dataclass(frozen=True)
class Visual:
    path: Path
    # A clip's length; None for a photo.
    duration_ms: int | None = None
    # "Tiếng gốc của clip" (#1113): the clip's own sound under the voice, 0–MAX_CLIP_SOUND; 0 (photos, clips without
    # sound, the option off) keeps the clip silent as before.
    sound: float = 0.0


@dataclass(frozen=True)
class Background:
    """The user's image behind the template: the whole 9:16 frame, or only the panel.

    ``focus`` (0–1 across, 0–1 down) is the part kept when the image is cropped to fit.
    """

    path: Path
    full_frame: bool
    focus: tuple[float, float] = (0.5, 0.5)


def background(path: Path, width: int, height: int, focus: tuple[float, float] = (0.5, 0.5)) -> Background:
    """1080×1920-like images cover the frame, 1080×720-like ones the panel below the media."""
    if width <= 0 or height <= 0:
        raise ValueError("background has no size")
    return Background(path, height >= width * FULL_FRAME_RATIO, focus)


@dataclass(frozen=True)
class Segment:
    visual: Visual
    offset_ms: int
    duration_ms: int
    # Where a clip's cover crop is centred (0–1 across, 0–1 down), e.g. the product the planner found;
    # None keeps the usual centre crop (and the command exactly as before).
    focus: tuple[float, float] | None = None
    # "Làm sạch hình" (#1110, ``clean.py``): an FFmpeg fragment covering the source's text before the fit, and a clean
    # window (w, h, x, y source pixels) of the media area's shape shown instead of the centre crop. None for both
    # (the option off) keeps the command exactly as before.
    cover: str | None = None
    crop: tuple[int, int, int, int] | None = None
    # #1168 (``tidy``): a clip a little too short for its slice is played this many times slower instead of looping into
    # a flash of its start (``setpts``, and ``atempo`` for its sound). None keeps the command as before.
    stretch: float | None = None


def plan(visuals: Sequence[Visual], total_ms: int) -> list[Segment]:
    """Equal segments of at most 5 s, the visuals in order and repeated as needed.

    Each reuse of a clip continues where its last segment stopped.
    """
    if not visuals or total_ms <= 0:
        raise ValueError("a product video needs visuals and a positive length")
    count = max(len(visuals), math.ceil(total_ms / MAX_SEGMENT_MS))
    offsets = {visual: 0 for visual in visuals}
    segments, used = [], 0
    for index in range(count):
        visual = visuals[index % len(visuals)]
        duration = total_ms * (index + 1) // count - used
        used += duration
        offset = offsets[visual]
        if visual.duration_ms is not None:
            if offset + duration > visual.duration_ms:
                offset = 0
            offsets[visual] = offset + duration
        segments.append(Segment(visual, offset, duration))
    return segments


def tidy(segments: Sequence[Segment]) -> list[Segment]:
    """The timeline without flashes (#1168): a slice shorter than MIN_SLICE_MS joins the slice before it (the first
    one, the slice after it); a clip whose slice runs past its end starts earlier when it is long enough, and otherwise,
    when its last loop would be shorter than MIN_SLICE_MS, is slowed to fill the slice (``Segment.stretch``). Slices that
    need none of this are kept as they are."""
    out = list(segments)
    while len(out) > 1:
        short = next((index for index, segment in enumerate(out) if segment.duration_ms < MIN_SLICE_MS), None)
        if short is None:
            break
        into = short - 1 if short > 0 else 1
        out[into] = replace(out[into], duration_ms=out[into].duration_ms + out[short].duration_ms)
        del out[short]
    for index, segment in enumerate(out):
        length = segment.visual.duration_ms
        if length is None or length <= 0 or segment.stretch is not None or segment.offset_ms + segment.duration_ms <= length:
            continue
        if length - STRETCH_SPARE_MS >= segment.duration_ms:
            out[index] = replace(segment, offset_ms=length - STRETCH_SPARE_MS - segment.duration_ms)
            continue
        plays = max(1, segment.duration_ms // length)
        if segment.duration_ms - plays * length < MIN_SLICE_MS:
            out[index] = replace(segment, offset_ms=0, stretch=round((segment.duration_ms + STRETCH_SPARE_MS) / (plays * length), 4))
    return out


def cuts(segments: Sequence[Segment]) -> list[int]:
    """Where the picture cuts from one slice to the next, in ms on the frame grid (``frame_counts``)."""
    out, at = [], 0
    for frames in frame_counts([segment.duration_ms for segment in segments])[:-1]:
        at += frames
        out.append(at * 1000 // FPS)
    return out


def _seconds(milliseconds: int) -> str:
    return f"{milliseconds / 1000:.3f}"


def _gradient(total: str) -> str:
    """A plain vertical gradient over the frame: a tiny frame of colours, scaled up smoothly."""
    channels = []
    for shift, name in ((16, "r"), (8, "g"), (0, "b")):
        top, bottom = ((colour >> shift) & 0xFF for colour in GRADIENT)
        channels.append(f"{name}='{top}+({bottom - top})*Y/(H-1)'")
    return (f"color=c=black:s=2x256:r={FPS}:d={total},format=rgb24,geq={':'.join(channels)},"
            f"scale={WIDTH}:{HEIGHT}:flags=bicubic,setsar=1,format=yuv420p[panel]")


def _cover(width: int, height: int, focus: tuple[float, float]) -> str:
    """Scale to cover ``width``×``height`` and crop around ``focus``."""
    across, down = (min(1.0, max(0.0, value)) for value in focus)
    return (f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height}:x='(iw-{width})*{across:.4f}':y='(ih-{height})*{down:.4f}'")


READ_PAST_MS = 200  # a clip or photo read past its segment, so the segment's last frame is never missing


def frame_counts(lengths_ms: Sequence[int]) -> list[int]:
    """Frames of each segment on one grid: segment k covers frames round(start_k × FPS) to round(end_k × FPS) (at
    least one), so the cumulative error to the planned cuts stays within half a frame (P2-9)."""
    out, at, last = [], 0, 0
    for length in lengths_ms:
        at += length
        edge = max(last + 1, (at * FPS + 500) // 1000)
        out.append(edge - last)
        last = edge
    return out


def sound_argv(ffmpeg: Path, segments: Sequence[Segment], narration: Path, music: Path | None, music_volume: float,
               total_ms: int, output: Path, *, ducking: bool = False) -> list[str]:
    """The FFmpeg command that mixes one video's sound on its own, into a float WAV ``total_ms`` long.

    The narration, with the music under it (``ducking`` lowers it under the voice and fades it out over the last
    second, #1113) and each heard clip's own sound (``Visual.sound`` above 0) cut to its segment's frames.

    Mixed apart from the picture (``picture_argv`` maps this file as it is): a graph feeding both the picture and the
    sound could stall for good near the end. FFmpeg 9 keeps waiting on a graph input that a filter closed while it
    still wanted data (the music once the voice-keyed ducking ended, the voice once the sound reached ``-t``), so the
    clip the picture still needed was never read (#1164). Here the graph has one output, and nothing is closed before
    it ends: the music is read for exactly ``total_ms`` and the ducking's key is padded past the voice.
    """
    argv = [str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", str(narration)]
    total = _seconds(total_ms)
    stereo = "aformat=sample_rates=48000:channel_layouts=stereo"
    heard = [segment.visual.duration_ms is not None and segment.visual.sound > 0 for segment in segments]
    duck = ducking and music is not None
    keys = (["[voiced]"] if duck else []) + (["[sfxvoiced]"] if any(heard) else [])
    filters = [f"[0:a]{stereo}" + (f",asplit={len(keys) + 1}[voice]{''.join(keys)};"
                                   + ";".join(f"{key}apad[{'key' if key == '[voiced]' else 'sfxkey'}]" for key in keys) if keys else "[voice]")]
    layers = ["[voice]"]
    if music is not None:
        argv += ["-stream_loop", "-1", "-t", total, "-i", str(music)]
        bed = f"[1:a]{stereo},volume={music_volume:.2f}"
        if duck:
            fade = f"{max(0, total_ms - FADE_OUT_MS) / 1000:.3f}"
            filters.append(f"{bed}[music];[music][key]{DUCKING},afade=t=out:st={fade}:d={FADE_OUT_MS / 1000:.3f}[bed]")
        else:
            filters.append(f"{bed}[bed]")
        layers.append("[bed]")
    if any(heard):
        # each segment's own sound (or silence), exactly as long as its frames, joined in order
        frames = frame_counts([segment.duration_ms for segment in segments])
        for index, segment in enumerate(segments):
            samples = frames[index] * FRAME_SAMPLES
            if heard[index]:
                clip = argv.count("-i")
                argv += ["-stream_loop", "-1", "-ss", _seconds(segment.offset_ms), "-t", _seconds(segment.duration_ms + READ_PAST_MS),
                         "-i", str(segment.visual.path)]
                level = min(MAX_CLIP_SOUND, segment.visual.sound)
                tempo = f"atempo={1 / segment.stretch:.4f}," if segment.stretch else ""
                fade = min(CLIP_FADE_MS * SAMPLE_RATE // 1000, samples // 3)
                filters.append(f"[{clip}:a:0]{stereo},volume={level:.3f},asetpts=N/SR/TB,{tempo}apad=whole_len={samples},"
                               f"atrim=end_sample={samples},afade=t=in:ns={fade},afade=t=out:ss={samples - fade}:ns={fade},"
                               f"asetpts=PTS-STARTPTS[snd{index}]")
            else:
                filters.append(f"anullsrc=r={SAMPLE_RATE}:cl=stereo,atrim=end_sample={samples},asetpts=PTS-STARTPTS[snd{index}]")
        filters.append("".join(f"[snd{index}]" for index in range(len(segments))) + f"concat=n={len(segments)}:v=0:a=1[heard];"
                       f"[heard][sfxkey]{CLIP_DUCKING},{CLIP_LIMITER}[clips]")
        layers.append("[clips]")
    if len(layers) == 1:
        filters[0] = f"[0:a]{stereo}[audio]"
    else:
        filters.append(f"{''.join(layers)}amix=inputs={len(layers)}:duration=first:dropout_transition=0:normalize=0[audio]")
    argv += ["-filter_complex", ";".join(filters), "-map", "[audio]", "-t", total, "-c:a", "pcm_f32le", "-f", "wav", str(output)]
    return argv


def picture_argv(ffmpeg: Path, segments: Sequence[Segment], sound: Path, total_ms: int, output: Path, *,
                 subtitles: str = "captions.ass", encoder: str = ENCODER, backdrop: Background | None = None,
                 media_height: int = MEDIA_HEIGHT, panel_color: str = PANEL_COLOR) -> list[str]:
    """The FFmpeg command that renders the video, run with the folder holding ``subtitles`` as its working directory.

    The photos and clips fill the top ``media_height`` rows: 1200 for "Bản tin", the whole frame for "Toàn màn hình".
    "Chỉ chữ" has no segments: its text sits on the background, or on a gradient without one. ``panel_color``
    ("0xRRGGBB") is Bản tin's panel (#1113). ``sound`` (``sound_argv``'s WAV) is encoded as it is: the filter graph
    makes the picture only (#1164).
    """
    argv = [str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error", "-y"]
    filters = []
    # every cut on one frame grid (P2-9): segment k ends on frame round(end_k × FPS), so the pictures never drift
    # from the narration by more than half a frame, however many segments (each rounded up on its own: +1 frame a
    # cut at worst, cumulative)
    frames = frame_counts([segment.duration_ms for segment in segments])
    for index, segment in enumerate(segments):
        seconds = _seconds(segment.duration_ms)
        read = _seconds(segment.duration_ms + READ_PAST_MS)
        if segment.visual.duration_ms is None:
            argv += ["-loop", "1", "-framerate", str(FPS), "-t", read, "-i", str(segment.visual.path)]
            travel = f"(iw-{WIDTH})*t/{seconds}" if index % 2 == 0 else f"(iw-{WIDTH})*(1-t/{seconds})"
            fit = (f"scale={round(WIDTH * _PAN_SCALE)}:{round(media_height * _PAN_SCALE)}:force_original_aspect_ratio=increase,"
                   f"crop={WIDTH}:{media_height}:x='{travel}':y='(ih-{media_height})/2'")
        else:
            argv += ["-stream_loop", "-1", "-ss", _seconds(segment.offset_ms), "-t", read, "-i", str(segment.visual.path)]
            fit = f"scale={WIDTH}:{media_height}:force_original_aspect_ratio=increase,crop={WIDTH}:{media_height}"
            if segment.crop is not None:
                w, h, x, y = segment.crop
                fit = f"crop={w}:{h}:{x}:{y},{fit}"
            elif segment.focus is not None:
                # Centre the crop on the focus point, clamped inside the picture: nothing is scaled, stretched or zoomed.
                across, down = (min(1.0, max(0.0, value)) for value in segment.focus)
                fit += (f":x='max(0,min(iw-{WIDTH},iw*{across:.4f}-{WIDTH}/2))'"
                        f":y='max(0,min(ih-{media_height},ih*{down:.4f}-{media_height}/2))'")
        # a cover takes the input unlabelled and ends unlabelled (its own pads prefixed per segment), so the fit follows it
        cover = f"{segment.cover}," if segment.cover else ""
        if segment.stretch:
            cover = f"setpts=PTS*{segment.stretch:.4f},{cover}"
        filters.append(f"[{index}:v]{cover}{fit},setsar=1,fps={FPS},format=yuv420p,tpad=stop_mode=clone:stop=2,"
                       f"trim=end_frame={frames[index]},setpts=PTS-STARTPTS[v{index}]")
    audio = len(segments)
    argv += ["-i", str(sound)]
    total = _seconds(total_ms)
    if segments:
        filters.append("".join(f"[v{index}]" for index in range(len(segments))) + f"concat=n={len(segments)}:v=1:a=0[media]")
        filters.append(f"color=c={panel_color}:s={WIDTH}x{HEIGHT}:r={FPS}:d={total}[panel]")
    else:
        filters.append(_gradient(total))
    if backdrop is None:
        filters.append("[panel]null[base]")
    else:
        height = HEIGHT if backdrop.full_frame else HEIGHT - MEDIA_HEIGHT
        filters.append(f"[{audio + 1}:v]{_cover(WIDTH, height, backdrop.focus)},setsar=1,fps={FPS},format=yuv420p[backdrop]")
        filters.append(f"[panel][backdrop]overlay=0:{0 if backdrop.full_frame else MEDIA_HEIGHT}[base]")
        argv += ["-loop", "1", "-framerate", str(FPS), "-t", total, "-i", str(backdrop.path)]
    if segments:
        filters.append(f"[base][media]overlay=0:0:eof_action=repeat,subtitles={subtitles}[video]")
    else:
        filters.append(f"[base]subtitles={subtitles}[video]")
    argv += ["-filter_complex", ";".join(filters), "-map", "[video]", "-map", f"{audio}:a", "-t", total,
             "-c:v", encoder, "-b:v", VIDEO_BITRATE, "-pix_fmt", "yuv420p", "-r", str(FPS),
             "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-f", "mp4", str(output)]
    return argv


def write_narration(path: Path, speech: Sequence[Sequence[float]], sample_rate: int,
                    *, lead_ms: int, gap_ms: int, tail_ms: int) -> None:
    """Mono 16-bit WAV: the sentences in order, with silence before, between and after."""
    def silence(milliseconds: int) -> bytes:
        return bytes(2 * (sample_rate * milliseconds // 1000))

    def pcm(samples: Sequence[float]) -> bytes:
        values = array("h", (max(-32768, min(32767, round(sample * 32767))) for sample in samples))
        if sys.byteorder != "little":
            values.byteswap()
        return values.tobytes()

    partial = path.with_name(path.name + ".partial")
    with wave.open(str(partial), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(silence(lead_ms))
        for index, samples in enumerate(speech):
            if index:
                output.writeframes(silence(gap_ms))
            output.writeframes(pcm(samples))
        output.writeframes(silence(tail_ms))
    os.replace(partial, path)
