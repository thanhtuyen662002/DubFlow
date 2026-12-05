"""#1168: the selling video's polish.

* ``price_display`` ("Hiển thị giá"): the price box all along, over the video's end, or never.
* Toàn màn hình's 9:16 safe area: captions, price and the bottom CTA stacked clear of TikTok/Reels/Shorts' own buttons.
* "Nền tối mờ sau chữ" and the stronger dynamic captions on Toàn màn hình, with tight tails at the picture's cuts.
* Clip sound: short fades on every heard slice, ducked under the voice and limited; nothing added when no clip is heard.
* No slice of the picture shorter than 0.8 s, and no clip looped into a flash of its start.

Each option is off by default, and off it leaves the ASS and FFmpeg commands of before byte for byte.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from engine.dubflow.product import job, layout, render, script, subtitles as st
from engine.dubflow.product.script import Caption

FFMPEG = os.environ.get("DUBFLOW_TEST_FFMPEG") or shutil.which("ffmpeg")
CAPTIONS = [Caption(0, 2200, "Nồi chiên không dầu 5 lít"), Caption(2200, 4700, "Giá chỉ 189 nghìn")]
SPOKEN = [("Nồi chiên không dầu 5 lít", 2200), ("Giá chỉ 189 nghìn", 2500)]
TEXT = "Nồi chiên không dầu 5 lít. Giá chỉ 189 nghìn."
DIALOGUE = re.compile(r"^Dialogue: (\d+),(\d+):(\d\d):(\d\d)\.(\d\d),(\d+):(\d\d):(\d\d)\.(\d\d),([^,]*),[^,]*,\d+,\d+,\d+,[^,]*,(.*)$")


def events(document: str) -> list[tuple[int, int, str, str]]:
    """(start ms, end ms, style, text) of each Dialogue line."""
    out = []
    for line in document.splitlines():
        found = DIALOGUE.match(line)
        if found:
            g = found.groups()
            start = ((int(g[1]) * 60 + int(g[2])) * 60 + int(g[3])) * 1000 + int(g[4]) * 10
            end = ((int(g[5]) * 60 + int(g[6])) * 60 + int(g[7])) * 1000 + int(g[8]) * 10
            out.append((start, end, g[9], g[10]))
    return out


# ---- "Hiển thị giá" ---------------------------------------------------------------------------------------------------

class PriceDisplayTests(unittest.TestCase):
    def test_when_the_price_comes_on(self) -> None:
        self.assertEqual(layout.price_start("always", 30000), 0)
        self.assertEqual(layout.price_start("ending", 30000), 24000, "the last 6 s")
        self.assertEqual(layout.price_start("ending", 24000), 18000)
        self.assertEqual(layout.price_start("ending", 20000), 15000, "the last quarter of a video under 24 s")
        self.assertIsNone(layout.price_start("hidden", 30000))
        self.assertEqual(layout.PRICE_DISPLAYS, ("always", "ending", "hidden"))

    def test_always_is_the_document_of_before_in_every_template(self) -> None:
        for template in ("ban-tin", "toan-man-hinh", "chi-chu"):
            with self.subTest(template=template):
                before = layout.ass_document("Nồi", "₫189.000", CAPTIONS, 30000, template=template, features=("Ít dầu",))
                self.assertEqual(layout.ass_document("Nồi", "₫189.000", CAPTIONS, 30000, template=template, features=("Ít dầu",),
                                                     price_display="always", safe=None), before)

    def test_ending_shows_the_price_over_the_end_with_a_fade_and_hidden_never(self) -> None:
        for template in ("ban-tin", "toan-man-hinh", "chi-chu"):
            with self.subTest(template=template):
                ending = layout.ass_document("Nồi", "₫189.000", CAPTIONS, 30000, template=template, features=("Ít dầu",),
                                             price_display="ending")
                prices = [event for event in events(ending) if "189.000" in event[3]]
                self.assertEqual(len(prices), 1, ending)
                start, end, _, text = prices[0]
                self.assertEqual((start, end), (24000, 30000))
                # (Chỉ chữ's price keeps its own pop-in, which fades in already)
                self.assertIn(f"\\fad({layout.PRICE_FADE_MS},0)" if template != "chi-chu" else "\\fad(", text)
                hidden = layout.ass_document("Nồi", "₫189.000", CAPTIONS, 30000, template=template, features=("Ít dầu",),
                                             price_display="hidden")
                self.assertNotIn("189.000", hidden)
                self.assertEqual(len(events(hidden)), len(events(ending)) - 1, "only the price goes")


# ---- the 9:16 safe area -----------------------------------------------------------------------------------------------

def _box(place: layout.Place) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of a bottom-centred (an2) one-line place with its box."""
    pad = place.style.outline
    half = (layout.WIDTH - 2 * place.margin) // 2 if hasattr(place, "margin") else 425
    return place.x - half - pad, place.y - place.style.size - pad, place.x + half + pad, place.y + pad


class SafeAreaTests(unittest.TestCase):
    def test_every_stack_is_clear_of_the_platforms_and_nothing_overlaps(self) -> None:
        for price in (True, False):
            for cta in (True, False):
                with self.subTest(price=price, cta=cta):
                    safe = layout.safe_places(price, cta)
                    stack = [safe.caption, *([safe.price] if price else []), *([safe.cta] if cta else [])]
                    preview = [place.preview() for place in stack]
                    for item in preview:
                        self.assertEqual(item["align"], 2)
                        self.assertLessEqual(item["y"] + (item["box"] or {"pad": 0})["pad"], layout.HEIGHT - 380, item)
                        self.assertGreaterEqual(item["y"] + (item["box"] or {"pad": 0})["pad"], layout.HEIGHT - 420 - 200, item)
                        right = item["x"] + item["wrap"] / 2 + (item["box"] or {"pad": 0})["pad"]
                        self.assertLessEqual(right, layout.WIDTH - 110, item)
                        self.assertGreaterEqual(item["x"] - item["wrap"] / 2 - (item["box"] or {"pad": 0})["pad"], 0, item)
                    # top to bottom: captions, price, CTA, each box clear of the next
                    for upper, lower in zip(preview, preview[1:]):
                        self.assertLessEqual(upper["y"] + upper["box"]["pad"], lower["y"] - lower["size"] - lower["box"]["pad"], (upper, lower))
                    # the lowest element sits right on the safe bottom
                    lowest = preview[-1]
                    self.assertEqual(lowest["y"] + lowest["box"]["pad"], layout.HEIGHT - layout.SAFE_BOTTOM)
                    # the dynamic captions' band ends above the classic caption's box
                    self.assertLessEqual(safe.kinetic_bottom, safe.caption.y + safe.caption.style.outline)
                    self.assertEqual((safe.cta_end.x, safe.cta_end.y), (layout.SAFE_X, layout.HEIGHT // 2))

    def test_the_document_uses_the_stack_only_when_asked(self) -> None:
        cta = layout.Cta("Link mua ở bình luận", "bottom")
        before = layout.ass_document("Nồi", "₫189.000", CAPTIONS, 9000, template="toan-man-hinh", cta=cta)
        safe = layout.safe_places(True, True)
        placed = layout.ass_document("Nồi", "₫189.000", CAPTIONS, 9000, template="toan-man-hinh", cta=cta, safe=safe)
        self.assertNotEqual(before, placed)
        for place in (safe.caption, safe.price, safe.cta):
            self.assertIn(f"\\pos({place.x},{place.y})", placed)
        self.assertNotIn(f"\\pos({safe.caption.x},{safe.caption.y})", before)
        # the CTA over the end moves into the safe column
        end = layout.ass_document("Nồi", "₫189.000", CAPTIONS, 9000, template="toan-man-hinh", cta=layout.Cta("Mua ngay", "end"),
                                  safe=layout.safe_places(True, False))
        self.assertIn(f"\\pos({layout.SAFE_X},{layout.HEIGHT // 2})", end)

    def test_the_preview_reads_the_same_stacks(self) -> None:
        data = layout.preview_layout()
        self.assertEqual(data["price"], {"displays": ["always", "ending", "hidden"], "endMs": 6000, "endShare": 4, "fadeMs": 150})
        for key, (price, cta) in {"11": (True, True), "10": (True, False), "01": (False, True), "00": (False, False)}.items():
            safe = layout.safe_places(price, cta)
            stack = data["safe"]["stacks"][key]
            self.assertEqual(stack["caption"], safe.caption.preview())
            self.assertEqual(stack["kineticBottom"], safe.kinetic_bottom)
        covered = data["safe"]["covered"]
        self.assertIn({"x": 0, "y": layout.HEIGHT - layout.SAFE_BOTTOM, "width": layout.WIDTH, "height": layout.SAFE_BOTTOM}, [
            {key: box[key] for key in ("x", "y", "width", "height")} for box in covered])


# ---- the captions: backdrop, stronger outline, tight tails --------------------------------------------------------------

class CaptionTests(unittest.TestCase):
    def test_off_the_track_is_the_one_of_before(self) -> None:
        for style in st.STYLES:
            with self.subTest(style=style):
                options = st.Options(style=style)
                before = st.track(options, TEXT, SPOKEN, CAPTIONS, 4700, template="toan-man-hinh")
                again = st.track(options, TEXT, SPOKEN, CAPTIONS, 4700, template="toan-man-hinh", safe=None, cuts=(1000, 2500))
                self.assertEqual(before, again, "cuts alone change nothing")

    def test_the_backdrop_sits_behind_each_chunk_at_56_percent_black(self) -> None:
        self.assertTrue(0.5 <= 1 - st.BACKDROP_ALPHA / 255 <= 0.6)
        for style in ("karaoke_pop", "word_box", "pop_chunk", "slide_fade"):
            with self.subTest(style=style):
                track = st.track(st.Options(style=style, backdrop=True), TEXT, SPOKEN, CAPTIONS, 4700, template="toan-man-hinh")
                self.assertTrue(any(line.startswith("Style: Backdrop,") for line in track.styles), track.styles)
                boxes = [event for event in track.events if ",Backdrop," in event]
                kinetic = {event.split(",")[1] for event in track.events if ",Kinetic," in event}
                self.assertTrue(boxes)
                self.assertTrue(all(event.startswith("Dialogue: 0,") for event in boxes), "under the words")
                self.assertTrue(all("\\1a&H70&" in event and "\\p1" in event for event in boxes))
                self.assertTrue({event.split(",")[1] for event in boxes} <= kinetic | {event.split(",")[1] for event in track.events})
                plain = st.track(st.Options(style=style), TEXT, SPOKEN, CAPTIONS, 4700, template="toan-man-hinh")
                self.assertFalse(any(",Backdrop," in event for event in plain.events))
        classic = st.track(st.Options(backdrop=True), TEXT, SPOKEN, CAPTIONS, 4700, template="toan-man-hinh")
        self.assertEqual(classic, st.track(st.Options(), TEXT, SPOKEN, CAPTIONS, 4700, template="toan-man-hinh"),
                         "the classic captions ignore it")

    def test_the_safe_area_draws_stronger_in_its_column(self) -> None:
        safe = layout.safe_places(True, True)
        for style in ("karaoke_pop", "pop_chunk"):
            with self.subTest(style=style):
                size = st.font_size(style, 1.0)
                track = st.track(st.Options(style=style), TEXT, SPOKEN, CAPTIONS, 4700, template="toan-man-hinh", safe=safe)
                kinetic = next(line for line in track.styles if line.startswith("Style: Kinetic,"))
                fields = kinetic.split(",")
                # Outline and Shadow are the 17th and 18th fields of an ASS v4+ style
                self.assertEqual((int(fields[16]), int(fields[17])),
                                 (st.LOOKS[style].outline + st.STRONG_OUTLINE, st.LOOKS[style].shadow + st.STRONG_SHADOW))
                y = safe.kinetic_bottom - st._half_up(layout.KINETIC_RISE * size)
                self.assertEqual(st.kinetic_y("toan-man-hinh", "auto", safe, size), y)
                self.assertTrue(any(f",{y})" in event for event in track.events), track.events[:2])
                if style == "pop_chunk":
                    self.assertTrue(any(f"\\pos({layout.SAFE_X},{y})" in event for event in track.events))
        self.assertEqual(st.kinetic_y("toan-man-hinh", "upper", safe, 80), st.kinetic_y("toan-man-hinh", "upper"))
        self.assertEqual(st.kinetic_y("ban-tin", "auto", safe, 80), st.kinetic_y("ban-tin", "auto"))

    def test_a_sentences_last_chunk_ends_at_the_next_cut(self) -> None:
        options = st.Options(style="pop_chunk", backdrop=True)
        loose = st.track(options, TEXT, SPOKEN, CAPTIONS, 4700, template="toan-man-hinh")
        last_word_end = max(end for start, end, name, text in events("\n".join(loose.events)) if name == "Kinetic" and start < 2200)
        # a cut just after the first sentence's last chunk would have held: the chunk now ends there
        cut = last_word_end - 50
        tight = st.track(options, TEXT, SPOKEN, CAPTIONS, 4700, template="toan-man-hinh", cuts=(cut,))
        ends = [end for start, end, name, text in events("\n".join(tight.events)) if name == "Kinetic" and start < 2200]
        self.assertLessEqual(max(ends), max(cut, max(start for start, _, name, _ in events("\n".join(tight.events))
                                                     if name == "Kinetic" and start < 2200) + 10))
        # slide_fade's fade out is at most TIGHT_FADE_MS when tight
        slide = st.track(st.Options(style="slide_fade", backdrop=True), TEXT, SPOKEN, CAPTIONS, 4700, template="toan-man-hinh")
        self.assertTrue(all(f",{st.TIGHT_FADE_MS})" in event for event in slide.events if "\\fad(" in event), slide.events)


# ---- the picture's slices -----------------------------------------------------------------------------------------------

def _segment(path: str, offset: int, duration: int, length: int | None = None, sound: float = 0.0) -> render.Segment:
    return render.Segment(render.Visual(Path(path), length, sound), offset, duration)


class SliceTests(unittest.TestCase):
    def test_no_slice_is_shorter_than_0_8_s(self) -> None:
        segments = [_segment("a.jpg", 0, 5000), _segment("b.jpg", 0, 5000), _segment("c.jpg", 0, 400)]
        tidy = render.tidy(segments)
        self.assertEqual([segment.duration_ms for segment in tidy], [5000, 5400])
        first = render.tidy([_segment("a.jpg", 0, 300), _segment("b.jpg", 0, 5000)])
        self.assertEqual([(str(segment.visual.path), segment.duration_ms) for segment in first], [("b.jpg", 5300)])
        self.assertTrue(all(segment.duration_ms >= render.MIN_SLICE_MS for segment in render.tidy(
            [_segment(f"{n}.jpg", 0, 700) for n in range(6)])))
        self.assertEqual(sum(segment.duration_ms for segment in render.tidy(segments)), 10400, "the length is kept")

    def test_a_clip_never_loops_into_a_flash(self) -> None:
        # continuing past its end: starts earlier instead of looping
        moved = render.tidy([_segment("a.mp4", 3000, 2000, length=4000)])[0]
        self.assertEqual((moved.offset_ms, moved.stretch), (4000 - render.STRETCH_SPARE_MS - 2000, None))
        # a little too short: slowed to fill the slice
        slowed = render.tidy([_segment("a.mp4", 0, 5000, length=4600)])[0]
        self.assertEqual(slowed.offset_ms, 0)
        self.assertAlmostEqual(slowed.stretch, (5000 + render.STRETCH_SPARE_MS) / 4600, places=4)
        # long loops are kept as they are; so is a slice inside its clip
        self.assertIsNone(render.tidy([_segment("a.mp4", 0, 5000, length=2000)])[0].stretch)
        kept = [_segment("a.mp4", 500, 2000, length=4000), _segment("b.jpg", 0, 3000)]
        self.assertEqual(render.tidy(kept), kept)

    def test_cuts_are_on_the_frame_grid(self) -> None:
        segments = [_segment("a.jpg", 0, 1000), _segment("b.jpg", 0, 1500), _segment("c.jpg", 0, 2000)]
        self.assertEqual(render.cuts(segments), [1000, 2500])
        self.assertEqual(render.cuts(segments[:1]), [])

    def test_a_slowed_clip_plays_slower_and_its_sound_with_it(self) -> None:
        plain = [_segment("a.mp4", 0, 5000, length=6000, sound=0.2)]
        slowed = [render.Segment(render.Visual(Path("a.mp4"), 4600, 0.2), 0, 5000, stretch=1.1087)]
        picture = render.picture_argv(Path("ffmpeg"), slowed, Path("s.wav"), 5000, Path("o.mp4"))
        self.assertIn("setpts=PTS*1.1087,", " ".join(picture))
        self.assertNotIn("setpts=PTS*", " ".join(render.picture_argv(Path("ffmpeg"), plain, Path("s.wav"), 5000, Path("o.mp4"))))
        sound = " ".join(render.sound_argv(Path("ffmpeg"), slowed, Path("n.wav"), None, 0.0, 5000, Path("s.wav")))
        self.assertIn("atempo=", sound)


# ---- the clips' own sound -----------------------------------------------------------------------------------------------

class ClipSoundTests(unittest.TestCase):
    def test_heard_slices_fade_and_sit_under_the_voice(self) -> None:
        segments = [_segment("a.mp4", 0, 3000, length=6000, sound=0.07), _segment("b.mp4", 0, 120, length=6000, sound=0.07),
                    _segment("c.jpg", 0, 2000)]
        graph = render.sound_argv(Path("ffmpeg"), segments, Path("n.wav"), Path("m.mp3"), 0.15, 5120, Path("s.wav"), ducking=True)
        text = " ".join(graph)
        fade = render.CLIP_FADE_MS * 48
        self.assertIn(f"afade=t=in:ns={fade}", text)
        # each slice fades in and out over 80 ms, or a third of a shorter one
        slices = re.findall(r"apad=whole_len=(\d+),atrim=end_sample=\d+,afade=t=in:ns=(\d+),afade=t=out:ss=(\d+):ns=(\d+)", text)
        self.assertEqual(len(slices), 2)
        for length, fade_in, out_at, fade_out in slices:
            expected = min(fade, int(length) // 3)
            self.assertEqual((int(fade_in), int(out_at), int(fade_out)), (expected, int(length) - expected, expected))
        self.assertIn(f"afade=t=in:ns={6400 // 3},", text, "a short slice fades over a third of it")
        self.assertIn(render.CLIP_DUCKING, text)
        self.assertIn(render.CLIP_LIMITER, text)
        self.assertIn("asplit=3[voice][voiced][sfxvoiced]", text)
        self.assertTrue(0.25 >= float(re.search(r"limit=([0-9.]+)", render.CLIP_LIMITER).group(1)))

    def test_no_heard_clip_adds_nothing(self) -> None:
        segments = [_segment("a.mp4", 0, 3000, length=6000), _segment("c.jpg", 0, 2000)]
        for ducking in (False, True):
            with self.subTest(ducking=ducking):
                text = " ".join(render.sound_argv(Path("ffmpeg"), segments, Path("n.wav"), Path("m.mp3"), 0.15, 5000, Path("s.wav"),
                                                  ducking=ducking))
                for added in ("afade=t=in", "sidechaincompress=threshold=0.08", "alimiter", "sfxkey", "[heard]"):
                    self.assertNotIn(added, text)


# ---- the request ------------------------------------------------------------------------------------------------------

class SpecTests(unittest.TestCase):
    def _spec(self, root: Path, **changes) -> Path:
        image = root / "a.jpg"
        image.write_bytes(b"jpg")
        value = {"schema_version": 1, "name": "Nồi chiên", "price": "1.290.000đ", "voice_id": "vi-test",
                 "variants": ["Nồi chiên không dầu. Giá chỉ một triệu hai."], "visuals": [str(image)], "template": "toan-man-hinh"}
        value.update(changes)
        path = root / "spec.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def test_defaults_and_bad_values(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            spec = job.load_spec(self._spec(root))
            self.assertEqual((spec.price_display, spec.safe_area), ("always", False))
            spec = job.load_spec(self._spec(root, price_display="ending", safe_area=True))
            self.assertEqual((spec.price_display, spec.safe_area), ("ending", True))
            self.assertFalse(job.load_spec(self._spec(root, template="ban-tin", safe_area=True)).safe_area, "Toàn màn hình only")
            for bad in ({"price_display": "soon"}, {"price_display": None}, {"safe_area": "yes"}, {"safe_area": 1},
                        {"subtitles": {"style": "karaoke_pop", "backdrop": "yes"}}):
                with self.subTest(bad=bad), self.assertRaises(job.ProductError):
                    job.load_spec(self._spec(root, **bad))

    def test_the_job_writes_the_polished_captions(self) -> None:
        class Speaker:
            sample_rate = 16000

            def speak(self, text):
                return [0.3] * (1600 * len(text))

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            documents: list[str] = []

            def ffmpeg(argv, cwd, cancelled):
                if (cwd / "captions.ass").exists():
                    documents.append((cwd / "captions.ass").read_text(encoding="utf-8"))
                Path(argv[-1]).write_bytes(b"x")

            spec = self._spec(root, price_display="ending", safe_area=True, cta={"text": "Link mua ở bình luận", "position": "bottom"},
                              subtitles={"style": "karaoke_pop", "backdrop": True})
            result = job.run(job.load_spec(spec), root / "out", speaker=lambda status: Speaker(), probe=lambda path: 1000,
                             ffmpeg=Path("ffmpeg"), ffmpeg_runner=ffmpeg)
            self.assertEqual(result["state"], "COMPLETED", result)
            document = documents[-1]
            safe = layout.safe_places(True, True)
            self.assertIn(f"\\pos({safe.price.x},{safe.price.y})", document)
            self.assertIn(f"\\pos({safe.cta.x},{safe.cta.y})", document)
            self.assertIn("Style: Backdrop,", document)
            price = [event for event in events(document) if "1.290.000" in event[3]]
            total = max(end for _, end, _, _ in events(document))
            self.assertEqual(price[0][0], layout.price_start("ending", total) // 10 * 10, (price, total))


# ---- real FFmpeg + libass on a white frame ------------------------------------------------------------------------------

def _frames(ffmpeg: str, root: Path, total_ms: int, at_ms: list[int]) -> list[bytes]:
    """The frames at ``at_ms`` of white 1080×1920 with captions.ass burnt in, as rgb24."""
    picks = "+".join(f"eq(n\\,{round(at * 30 / 1000)})" for at in at_ms)
    run = subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"color=c=white:s={layout.WIDTH}x{layout.HEIGHT}:r=30:d={total_ms / 1000:.2f}",
                          "-vf", f"subtitles=captions.ass,select='{picks}'", "-fps_mode", "passthrough",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], cwd=root, capture_output=True)
    if run.returncode:
        raise AssertionError(run.stderr.decode("utf-8", "replace")[-800:])
    size = layout.WIDTH * layout.HEIGHT * 3
    data = run.stdout
    return [data[i * size:(i + 1) * size] for i in range(len(data) // size)]


def _pixel(frame: bytes, x: int, y: int) -> tuple[int, int, int]:
    at = (y * layout.WIDTH + x) * 3
    return frame[at], frame[at + 1], frame[at + 2]


def _count(frame: bytes, rows: range, columns: range, test) -> int:
    return sum(1 for y in rows for x in columns if test(_pixel(frame, x, y)))


def _red(rgb) -> bool:
    return rgb[0] > 150 and rgb[1] < 90 and rgb[2] < 90


def _white(rgb) -> bool:
    return min(rgb) > 235


@unittest.skipUnless(FFMPEG, "FFmpeg is not available")
class WhiteFrameRenderTests(unittest.TestCase):
    """A white product shot: the price comes on only at the end, every text stays off the platforms' bars, and the
    backdrop darkens the caption band so white words read."""

    def test_price_at_the_end_safe_area_and_backdrop_on_white(self) -> None:
        assert FFMPEG is not None
        filters = subprocess.run([FFMPEG, "-hide_banner", "-filters"], capture_output=True, text=True, errors="replace").stdout
        if not re.search(r"\bsubtitles\b", filters):
            self.skipTest("FFmpeg without libass")
        words = "Nồi chiên không dầu dung tích lớn. Lòng nồi chống dính dễ rửa. Giá hôm nay rất tốt."
        spoken = [(sentence, 2600) for sentence in script.sentences(words)]
        captions, total = script.captions(spoken)
        safe = layout.safe_places(True, True)
        track = st.track(st.Options(style="karaoke_pop", backdrop=True), words, spoken, captions, total, template="toan-man-hinh",
                         safe=safe)
        document = layout.ass_document("Nồi chiên", "1.290.000đ", captions, total, template="toan-man-hinh", kinetic=track,
                                       cta=layout.Cta("Link mua ở bình luận", "bottom"), price_display="ending", safe=safe)
        start = layout.price_start("ending", total)
        kinetic = [event for event in events(document) if event[2] == "Kinetic"]
        early = kinetic[0][0] + 300
        late = max(start + 500, next(begin for begin, end, _, _ in kinetic if end > start + 500) + 300)
        late = min(late, total - 100)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "captions.ass").write_text(document, encoding="utf-8")
            frames = _frames(FFMPEG, root, total, [early, late])
        self.assertEqual(len(frames), 2)
        width, height = layout.WIDTH, layout.HEIGHT
        everything = range(0, width, 3)
        for label, frame in zip(("early", "late"), frames):
            with self.subTest(frame=label):
                # the platforms' bottom bar and right buttons stay white: nothing of ours under them
                self.assertEqual(_count(frame, range(height - 380, height, 4), everything, lambda rgb: not _white(rgb)), 0)
                self.assertEqual(_count(frame, range(560, height - 380, 4), range(width - 110, width, 2), lambda rgb: not _white(rgb)), 0)
                # the backdrop: a 56 % black box (grey over white) behind the words in the caption band
                y = st.kinetic_y("toan-man-hinh", "auto", safe, st.font_size("karaoke_pop", 1.0))
                grey = _count(frame, range(y - 30, y + 31, 6), everything, lambda rgb: 70 <= rgb[0] <= 150 and max(rgb) - min(rgb) < 20)
                self.assertGreater(grey, 200, "the backdrop darkens the band")
        red_early = _count(frames[0], range(0, height, 4), everything, _red)
        red_late = _count(frames[1], range(0, height, 4), everything, _red)
        self.assertEqual(red_early, 0, "no price in the first seconds")
        self.assertGreater(red_late, 500, "the price over the end")
        rows = [y for y in range(0, height, 2) if any(_red(_pixel(frames[1], x, y)) for x in everything)]
        self.assertLessEqual(max(rows), height - layout.SAFE_BOTTOM, "the price box sits above the safe bottom")


if __name__ == "__main__":
    unittest.main()
