"""Hiệu ứng phụ đề (#1141): five caption styles from ASS override tags, word times from the narration, ``**từ khóa**``.

Regenerate the shared fixtures with ``python -B -m tests.product.test_subtitles --write`` (then check the diff).
"""

from __future__ import annotations

import json
import math
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

from engine.dubflow.product import job, layout, reuse, script, subtitles as st
from engine.dubflow.product.script import Caption

FIXTURES = Path(__file__).parent / "fixtures"
OPTIONS_FIXTURE = FIXTURES / "subtitle_options.json"
CHUNKS_FIXTURE = FIXTURES / "subtitle_chunks.json"
BEFORE = FIXTURES / "before_1113.json"
CAPTIONS = [Caption(400, 2600, "Nồi chiên không dầu 5 lít"), Caption(2700, 5200, "Giá chỉ 189 nghìn")]
DYNAMIC = ("karaoke_pop", "word_box", "pop_chunk", "slide_fade")
#: Every Vietnamese mark that sits above or below a letter, on the letters a pop or a bounce grows most.
DIACRITICS = "Đệ nhất sự lựa chọn, dẫn đầu ổn định. Ưu đãi Ở ĐÂY: giảm 150 nghìn!"


# ---- the shared fixtures ----------------------------------------------------------------------------------------------

def options_cases() -> list[dict]:
    inputs = [
        None, {}, [], "karaoke_pop",
        {"style": "karaoke_pop", "text_color": "#ffffff", "highlight_color": "#00e5ff", "position": "center", "font_scale": 1.2,
         "emphasize_keywords": False},
        {"style": "neon", "text_color": "#FFF", "highlight_color": "yellow", "position": "bottom", "font_scale": "1.2",
         "emphasize_keywords": "yes"},
        {"style": "word_box", "font_scale": 2, "text_color": 16777215, "highlight_color": "#12345G"},
        {"style": "pop_chunk", "font_scale": 0.5, "position": "upper"},
        {"style": "slide_fade", "font_scale": 1.234, "position": "lower", "extra": 1},
        {"style": "classic", "font_scale": 1.125, "highlight_color": "#ff0000"},
        {"style": "classic", "font_scale": 1.005},
        {"style": "karaoke_pop", "font_scale": True, "emphasize_keywords": None},
        {"style": "KARAOKE_POP", "position": "Center", "text_color": " #FFFFFF"},
        {"font_scale": 0.85, "position": "auto"}, {"font_scale": 1.3}, {"font_scale": 1.0049},
        # #1168: the backdrop, a boolean; anything else is off
        {"style": "karaoke_pop", "backdrop": True}, {"style": "classic", "backdrop": True}, {"backdrop": "yes"}, {"backdrop": 1},
    ]
    return [{"in": value, "out": st.normalize(value)} for value in inputs]


CHUNK_SCRIPTS = [
    ("karaoke_pop", 1.0, "Nồi chiên không dầu **Đệ Nhất** giảm giá chỉ còn 189 nghìn đồng! Tiết kiệm 100 phần trăm dầu ăn, chín đều sau 3 giây, công suất 1500 W."),
    ("word_box", 1.0, "Lòng nồi 5 lít chống dính, dễ rửa, bền bỉ, ổn định, nhiệt độ tự động. Mua ngay hôm nay để nhận quà tặng hấp dẫn nhé."),
    ("pop_chunk", 1.0, "Tiết kiệm 100 phần trăm dầu ăn, chín đều sau 3 giây. Giá chỉ ₫189.000 – rẻ hơn 30% so với **hôm qua**."),
    ("slide_fade", 1.0, "Pin 5000 mAh dùng 2 ngày, sạc nhanh 33 W trong 45 phút; màn hình 6,7 inch sắc nét… Đặt hàng ngay!"),
    ("karaoke_pop", 1.3, "Sự lựa chọn **số một** cho gia đình bạn, bảo hành 12 tháng, đổi trả trong 7 ngày."),
    ("word_box", 0.85, "Chỉ hôm nay. Wow! Bluetooth USB-C chống nước IP68, tai nghe nhỏ gọn, đeo cả ngày không đau tai."),
    ("pop_chunk", 1.3, "Mua 1 tặng 1, số lượng có hạn."),
    ("slide_fade", 1.3, "Ổn định, bền bỉ, đẹp như ý, Đừng bỏ lỡ ưu đãi hôm nay."),
]
SYLLABLE_WORDS = ["Nồi", "chiên", "189", "189.000", "₫189.000", "1500", "1.500.000", "105", "2026", "0", "1,5", "12.5", "50%", "5L",
                  "1500W", "10k", "USB", "USB-C", "Bluetooth", "nghiêng", "a", "–", "IP68", "3-5", "1.50.000", "0,05", "ớ", "(19)"]


def chunk_cases() -> dict:
    cases = []
    for style, scale, text in CHUNK_SCRIPTS:
        plain = st.unmarked(text)
        marks = st.Marks(text)
        sentences = []
        for sentence in script.sentences(plain):
            words = st.sentence_words(sentence)
            marked = [marks.take(word.replace(" ", "")) for word in words]
            parts = st.chunks(words, style, scale, marked)
            sentences.append({"words": words, "marked": marked, "chunks": parts,
                              "keywords": [sorted(st.keywords(words, chunk)) for chunk in parts],
                              "times": [list(pair) for pair in st.time_words(words, 300, 300 + 260 * len(words))]})
        cases.append({"style": style, "scale": scale, "text": text, "unmarked": plain, "sentences": sentences})
    return {
        "cases": cases,
        "syllables": [{"word": word, "syllables": st.syllables(word)} for word in SYLLABLE_WORDS],
        "units": [{"text": text, "units": st.units(text)} for text in ("Nồi chiên không dầu", "Ưu đãi Ở ĐÂY", "₫189.000", "ơ ư Ơ Ư đ Đ", "日本")],
    }


def write_fixtures() -> None:
    OPTIONS_FIXTURE.write_text(json.dumps({"cases": options_cases()}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    CHUNKS_FIXTURE.write_text(json.dumps(chunk_cases(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


class FixtureTests(unittest.TestCase):
    def test_the_shared_option_fixture_is_what_normalize_gives(self) -> None:
        self.assertEqual(json.loads(OPTIONS_FIXTURE.read_text(encoding="utf-8")), json.loads(json.dumps({"cases": options_cases()})))

    def test_the_shared_chunk_fixture_is_what_the_engine_gives(self) -> None:
        self.assertEqual(json.loads(CHUNKS_FIXTURE.read_text(encoding="utf-8")), json.loads(json.dumps(chunk_cases())))


# ---- options ----------------------------------------------------------------------------------------------------------

class OptionTests(unittest.TestCase):
    def test_normalize_falls_back_clamps_and_rounds(self) -> None:
        self.assertEqual(st.normalize(None), {"style": "classic", "text_color": "#FFFFFF", "highlight_color": "#FFD400", "backdrop": False,
                                              "position": "auto", "font_scale": 1.0, "emphasize_keywords": True})
        out = st.normalize({"style": "neon", "font_scale": 2, "text_color": "#abcdef", "highlight_color": "#FFF"})
        self.assertEqual((out["style"], out["font_scale"], out["text_color"], out["highlight_color"]), ("classic", 1.3, "#ABCDEF", "#FFD400"))
        self.assertEqual(st.normalize({"font_scale": 0.1})["font_scale"], 0.85)
        self.assertEqual(st.normalize({"font_scale": 1.234})["font_scale"], 1.23)
        self.assertEqual(st.normalize({"font_scale": 1.125})["font_scale"], 1.13)

    def test_a_render_spec_is_strict(self) -> None:
        self.assertIsNone(st.from_spec(None))
        self.assertEqual(st.from_spec({}), st.Options())
        self.assertEqual(st.from_spec({"style": "word_box", "highlight_color": "#00E5FF", "font_scale": 1.3}),
                         st.Options(style="word_box", highlight_color=0x00E5FF, font_scale=1.3))
        for bad in ([], {"style": "neon"}, {"position": "bottom"}, {"font_scale": 1.31}, {"font_scale": 0.84}, {"font_scale": True},
                    {"text_color": "#FFF"}, {"emphasize_keywords": 1}, {"extra": 1}, {"highlight_color": None}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                st.from_spec(bad)

    def test_a_spec_with_bad_subtitles_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "a.jpg"
            image.write_bytes(b"jpg")
            value = {"schema_version": 1, "name": "N", "price": "", "voice_id": "v", "variants": ["Xin chào."], "visuals": [str(image)]}
            path = root / "spec.json"
            path.write_text(json.dumps({**value, "subtitles": {"style": "karaoke_pop"}}), encoding="utf-8")
            self.assertEqual(job.load_spec(path).subtitles, st.Options(style="karaoke_pop"))
            path.write_text(json.dumps(value), encoding="utf-8")
            self.assertIsNone(job.load_spec(path).subtitles)
            path.write_text(json.dumps({**value, "subtitles": {"style": "neon"}}), encoding="utf-8")
            with self.assertRaises(job.ProductError) as caught:
                job.load_spec(path)
            self.assertEqual(caught.exception.message, "Tùy chọn phụ đề không hợp lệ")
            path.write_text(json.dumps({**value, "variants": ["****"]}), encoding="utf-8")
            with self.assertRaises(job.ProductError):
                job.load_spec(path)


# ---- marks, words, times and chunks -----------------------------------------------------------------------------------

class MarkTests(unittest.TestCase):
    def test_marks_are_stripped_for_the_voice_and_the_srt(self) -> None:
        self.assertEqual(st.unmarked("Giá **chỉ 189 nghìn**, **rẻ** nhất!"), "Giá chỉ 189 nghìn, rẻ nhất!")
        self.assertEqual(st.unmarked("a ** b"), "a ** b")  # a lone mark is text
        self.assertEqual(st.unmarked("**a** **b"), "a **b")
        self.assertTrue(st.has_marks("**a**"))
        self.assertFalse(st.has_marks("a ** b"))

    def test_each_spoken_word_takes_its_mark(self) -> None:
        text = "Nồi **Đệ Nhất**, giá **189k**."
        marks = st.Marks(text)
        self.assertEqual([marks.take(word) for word in st.unmarked(text).split()], [False, True, True, False, True])


class WordTests(unittest.TestCase):
    def test_numbers_are_weighed_as_they_are_read(self) -> None:
        cases = {"189": 5, "1500": 4, "105": 4, "2026": 7, "0": 1, "189.000": 6, "1.500.000": 5, "1,5": 3, "50%": 4, "5L": 2, "10k": 2}
        for word, count in cases.items():
            with self.subTest(word=word):
                self.assertEqual(st.syllables(word), count)
        self.assertEqual(st.syllables("USB"), 3)
        self.assertEqual(st.syllables("nồi"), 1.0)

    def test_words_share_the_sentence_by_syllables_and_pauses(self) -> None:
        words = ["Giá", "189", "nghìn,", "rẻ."]
        times = st.time_words(words, 1000, 2000)
        self.assertEqual(times[0][0], 1000)
        self.assertEqual(times[-1][1], 2000)
        lengths = [end - start for start, end in times]
        self.assertGreater(lengths[1], 4 * lengths[0])  # "một trăm tám mươi chín"
        self.assertGreater(times[3][0] - times[2][1], 50)  # the pause after the comma
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(times, times[1:])))

    def test_the_silent_ends_of_each_sentence_are_trimmed(self) -> None:
        rate = 16000
        spoken = [("Một hai.", 1000), ("Ba bốn.", 800)]
        samples = [0] * (script.LEAD_MS * rate // 1000)
        for index, (_, ms) in enumerate(spoken):
            count = ms * rate // 1000
            pad = 200 * rate // 1000
            samples += [int(9000 * math.sin(i / 3)) if pad <= i < count - pad // 2 else 0 for i in range(count)]
            if index == 0:
                samples += [0] * (script.GAP_MS * rate // 1000)
        samples += [0] * (script.TAIL_MS * rate // 1000)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "n.wav"
            with wave.open(str(path), "wb") as writer:
                writer.setnchannels(1)
                writer.setsampwidth(2)
                writer.setframerate(rate)
                writer.writeframes(struct.pack(f"<{len(samples)}h", *samples))
            voiced = st.voiced_spans(path, spoken)
            self.assertEqual(st.voiced_spans(Path(directory) / "missing.wav", spoken), st.sentence_spans(spoken))
        self.assertEqual(st.sentence_spans(spoken), [(300, 1300), (1550, 2350)])
        self.assertEqual(voiced, [(480, 1240), (1730, 2290)])

    def test_a_number_keeps_its_unit_and_no_word_is_left_alone(self) -> None:
        words = "Giảm ngay 150 nghìn chỉ trong 3 giây với 100 phần trăm".split()
        for style in DYNAMIC:
            for scale in (0.85, 1.0, 1.3):
                with self.subTest(style=style, scale=scale):
                    parts = st.chunks(words, style, scale)
                    self.assertEqual([i for part in parts for i in part], list(range(len(words))))
                    for unit in ((2, 3), (6, 7), (9, 10, 11)):
                        self.assertTrue(any(set(unit) <= set(part) for part in parts), (unit, parts))
                    self.assertTrue(all(len(part) > 1 for part in parts))
                    self.assertTrue(all(len(part) <= st.LOOKS[style].max_words for part in parts))
                    limit = st.limit_units(style, st.font_size(style, scale))
                    self.assertTrue(all(st.chunk_width([words[i] for i in part], style) <= limit for part in parts))

    def test_chunks_break_at_clauses_and_keep_marked_words(self) -> None:
        words = "Lòng nồi 5 lít, chống dính, dễ rửa sạch.".split()
        self.assertEqual([[words[i] for i in part] for part in st.chunks(words, "karaoke_pop")],
                         [["Lòng", "nồi", "5", "lít,"], ["chống", "dính,"], ["dễ", "rửa", "sạch."]])
        words = "Nồi chiên Đệ Nhất giảm còn".split()
        marked = [False, False, True, True, False, False]
        parts = st.chunks(words, "pop_chunk", 1.3, marked)
        self.assertTrue(any({2, 3} <= set(part) for part in parts), parts)

    def test_keywords_take_at_most_forty_percent(self) -> None:
        words = "Giá chỉ còn 189 nghìn đồng".split()
        self.assertEqual(st.keywords(words, list(range(6))), {3, 4})
        self.assertEqual(st.keywords(words, [2, 3, 4]), {3})
        self.assertEqual(st.keywords(words, [3, 4]), set())
        words = "100 phần trăm dầu ăn".split()
        self.assertEqual(st.keywords(words, list(range(5))), {0})


# ---- the ASS track ----------------------------------------------------------------------------------------------------

_TAG = re.compile(r"\\(an\d|pos\([^)]*\)|move\([^)]*\)|fad\([^)]*\)|fscx\d+|fscy\d+|t\(|1c&H[0-9A-F]{6}&|1a&H[0-9A-F]{2}&|bord\d+|shad\d+|p[01])")
_TIME = re.compile(r"^\d:\d\d:\d\d\.\d\d$")


def _ms(value: str) -> int:
    hours, minutes, seconds = value.split(":")
    return (int(hours) * 3600 + int(minutes) * 60) * 1000 + round(float(seconds) * 1000)


def check_tags(test: unittest.TestCase, document: str) -> list[tuple[int, int, str, str]]:
    """Every event is well formed: known override tags only, \\t times inside the event, positions in the frame."""
    events = []
    for line in document.splitlines():
        if not line.startswith("Dialogue: "):
            continue
        layer, start, end, style, _name, _l, _r, _v, _effect, text = line[len("Dialogue: "):].split(",", 9)
        test.assertTrue(_TIME.match(start) and _TIME.match(end), line)
        test.assertLess(_ms(start), _ms(end), line)
        test.assertEqual(text.count("{"), text.count("}"), line)
        for block in re.findall(r"\{([^}]*)\}", text):
            rest = block
            # \t(a,b,tags) nests tags: check its times and its inner tags
            for t1, t2, inner in re.findall(r"\\t\((\d+),(\d+),([^)]*(?:\([^)]*\))?[^)]*)\)", block):
                test.assertLessEqual(int(t1), int(t2), line)
                test.assertLessEqual(int(t2), _ms(end) - _ms(start) + 200, line)
                for tag in re.findall(r"\\[^\\]+", inner):
                    test.assertTrue(_TAG.match(tag), (tag, line))
            rest = re.sub(r"\\t\(\d+,\d+,[^)]*(?:\([^)]*\))?[^)]*\)", "", rest)
            for tag in re.findall(r"\\[^\\]+", rest):
                test.assertTrue(_TAG.match(tag), (tag, line))
            for x, y in re.findall(r"\\pos\((-?\d+),(-?\d+)\)", block):
                test.assertTrue(0 <= int(x) <= layout.WIDTH and 0 <= int(y) <= layout.HEIGHT, line)
        events.append((_ms(start), _ms(end), style, text))
    return events


def _spoken(text: str) -> list[tuple[str, int]]:
    return [(sentence, 180 * len(sentence.split()) + 200) for sentence in script.sentences(st.unmarked(text))]


class TrackTests(unittest.TestCase):
    def test_every_style_writes_valid_tags_in_every_template(self) -> None:
        text = "Nồi chiên **Đệ Nhất** giảm còn 189 nghìn! Tiết kiệm 100 phần trăm dầu ăn, chín đều sau 3 giây."
        spoken = _spoken(text)
        captions, total = script.captions(spoken)
        for style in st.STYLES:
            for template in layout.TEMPLATES:
                for position in st.POSITIONS:
                    with self.subTest(style=style, template=template, position=position):
                        options = st.Options(style=style, position=position, font_scale=1.3)
                        track = st.track(options, text, spoken, captions, total, template=template)
                        document = layout.ass_document("Nồi chiên", "₫189.000", captions, total, template=template,
                                                       features=("Một",), kinetic=track)
                        events = check_tags(self, document)
                        self.assertTrue(all(end <= total for _, end, _, _ in events))
                        self.assertNotIn("**", document)
                        if style != "classic":
                            self.assertIn("Style: Kinetic,Arial,", document)
                            spoken_words = [w for s, _ in spoken for w in s.split()]
                            drawn = [re.sub(r"\{[^}]*\}", "", t) for _, _, name, t in events if name == "Kinetic"]
                            self.assertEqual(" ".join(drawn).split(), spoken_words)

    def test_karaoke_words_never_move(self) -> None:
        text = "Giá chỉ 189 nghìn đồng hôm nay."
        spoken = _spoken(text)
        captions, total = script.captions(spoken)
        track = st.track(st.Options(style="karaoke_pop"), text, spoken, captions, total)
        for event in track.events:
            self.assertNotIn("\\move", event)
            self.assertRegex(event, r"\\an5\\pos\(\d+,1530\)")
            self.assertIn("\\t(", event)
        by_chunk: dict[str, list[int]] = {}
        for event in track.events:
            by_chunk.setdefault(event.split(",")[1], []).append(int(re.search(r"\\pos\((\d+),", event).group(1)))
        self.assertGreater(len(by_chunk), 1)
        for xs in by_chunk.values():
            self.assertEqual(xs, sorted(xs))
            self.assertTrue(all(st.SIDE - 20 <= x <= layout.WIDTH - st.SIDE + 20 for x in xs))
            self.assertLess(abs((xs[0] + xs[-1]) / 2 - layout.WIDTH / 2), 80)

    def test_classic_with_no_mark_is_the_old_document(self) -> None:
        cases = json.loads(BEFORE.read_text(encoding="utf-8"))["cases"]
        spoken = [("Nồi chiên không dầu 5 lít", 2200), ("Giá chỉ 189 nghìn", 2500)]
        for case in cases:
            with self.subTest(case["name"]):
                ass = dict(outlined=case["outlined"], template=case["template"], features=tuple(case["features"]))
                self.assertEqual(layout.ass_document("Nồi chiên 5L", "₫189.000", CAPTIONS, case["total_ms"], **ass, kinetic=None), case["ass"])
                track = st.track(st.Options(), "Nồi chiên không dầu 5 lít. Giá chỉ 189 nghìn.", spoken, CAPTIONS, case["total_ms"],
                                 template=case["template"], outlined=case["outlined"])
                self.assertEqual(layout.ass_document("Nồi chiên 5L", "₫189.000", CAPTIONS, case["total_ms"], **ass, kinetic=track), case["ass"])

    def test_classic_colours_marked_words_and_moves_on_toan_man_hinh(self) -> None:
        options = st.Options(position="upper", font_scale=1.2, text_color=0xFFFFFF, highlight_color=0x00E5FF)
        track = st.track(options, "Giá **chỉ 189 nghìn**", [("Giá chỉ 189 nghìn", 1000)], [Caption(300, 1300, "Giá chỉ 189 nghìn")], 2000,
                         template="toan-man-hinh")
        self.assertEqual(track.events, ("Dialogue: 1,0:00:00.30,0:00:01.30,Caption,,0,0,0,,{\\an5\\pos(540,430)}Giá {\\1c&HFFE500&}chỉ 189 nghìn",))
        self.assertIn("Style: Caption,Arial,77,", track.caption_style)


# ---- the job ----------------------------------------------------------------------------------------------------------

class FakeSpeaker:
    sample_rate = 16000

    def __init__(self) -> None:
        self.spoken: list[str] = []

    def speak(self, text):
        self.spoken.append(text)
        return [0.3] * (160 * len(text))

    def close(self):
        pass


class JobTests(unittest.TestCase):
    def _spec(self, root: Path, **changes) -> Path:
        image = root / "a.jpg"
        image.write_bytes(b"jpg")
        value = {"schema_version": 1, "name": "Nồi chiên", "price": "299.000đ", "voice_id": "vi-test",
                 "variants": ["Nồi **Đệ Nhất** giá **189 nghìn**. Mua ngay."], "visuals": [str(image)]}
        value.update(changes)
        path = root / "spec.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def _run(self, spec: Path, output: Path, speaker: FakeSpeaker) -> tuple[dict, list[str]]:
        documents: list[str] = []

        def ffmpeg(argv, cwd, cancelled):
            documents.append((cwd / "captions.ass").read_text(encoding="utf-8"))
            Path(argv[-1]).write_bytes(b"mp4")
        result = job.run(job.load_spec(spec), output, speaker=lambda status: speaker, probe=lambda path: 1000, ffmpeg=Path("ffmpeg"),
                         ffmpeg_runner=ffmpeg)
        return result, documents

    def test_marks_never_reach_the_voice_the_srt_or_the_script_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            speaker = FakeSpeaker()
            result, documents = self._run(self._spec(root, subtitles={"style": "pop_chunk"}), root / "out", speaker)
            self.assertEqual(result["state"], "COMPLETED")
            # VieNeu reads the number in words (#1153); the captions keep the digits
            self.assertEqual(speaker.spoken, ["Nồi Đệ Nhất giá một trăm tám mươi chín nghìn.", "Mua ngay."])
            out = root / "out"
            self.assertNotIn("**", (out / "captions-1.srt").read_text(encoding="utf-8"))
            self.assertIn("Nồi Đệ Nhất giá 189 nghìn.", (out / "captions-1.srt").read_text(encoding="utf-8"))
            self.assertEqual((out / "script-1.txt").read_text(encoding="utf-8"), "Nồi Đệ Nhất giá 189 nghìn. Mua ngay.\n")
            sidecar = json.loads(reuse.sidecar(out / ".dubflow-work", 1).read_text(encoding="utf-8"))
            self.assertEqual(sidecar["text"], "Nồi Đệ Nhất giá 189 nghìn. Mua ngay.")
            self.assertIn("Style: Kinetic,", documents[0])
            self.assertNotIn("**", documents[0])
            self.assertIn("\\fscx85\\fscy85\\t(0,90,\\fscx108\\fscy108)\\t(90,160,\\fscx100\\fscy100)", documents[0])

            # Mẫu: other marks and another style keep the voice
            again = self._spec(root, subtitles={"style": "karaoke_pop"}, variants=["Nồi Đệ Nhất giá **189** nghìn. **Mua ngay.**"],
                               reuse_audio_from=str(out))
            second = FakeSpeaker()
            result, documents = self._run(again, root / "again", second)
            self.assertEqual(second.spoken, [])
            self.assertTrue(result["videos"][0]["reused_voice"])

    def test_marks_alone_colour_the_classic_captions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, documents = self._run(self._spec(root), root / "out", FakeSpeaker())
            self.assertIn("Nồi {\\1c&H00D4FF&}Đệ Nhất {\\1c&HFFFFFF&}giá {\\1c&H00D4FF&}189 nghìn.", documents[0])
            self.assertNotIn("Kinetic", documents[0])

    def test_no_option_and_no_mark_writes_the_old_captions(self) -> None:
        # A script without [display|spoken] and without digits: the voice, captions and timing of before (#1153).
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            spec = self._spec(root, variants=["Nồi chiên giá một trăm tám mươi chín nghìn. Mua ngay."])
            speaker = FakeSpeaker()
            _, documents = self._run(spec, root / "out", speaker)
            loaded = job.load_spec(spec)
            text = loaded.variants[0]
            self.assertEqual(speaker.spoken, script.sentences(text))
            spoken = [(sentence, 160 * len(sentence) * 1000 // 16000) for sentence in script.sentences(text)]
            captions, total = script.captions(spoken)
            self.assertEqual(documents[0], layout.ass_document(loaded.name, loaded.price, captions, total))
            self.assertEqual((root / "out" / "captions-1.srt").read_text(encoding="utf-8"), layout.srt_document(captions))
            self.assertEqual((root / "out" / "script-1.txt").read_text(encoding="utf-8"), text + "\n")

    def test_digits_stay_on_screen_and_vieneu_reads_them_in_words(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            spec = self._spec(root, variants=["Nồi chiên giá 189 nghìn, giảm 15%. Mua ngay."])
            speaker = FakeSpeaker()
            _, documents = self._run(spec, root / "out", speaker)
            self.assertEqual(speaker.spoken, ["Nồi chiên giá một trăm tám mươi chín nghìn, giảm mười lăm phần trăm.", "Mua ngay."])
            srt = (root / "out" / "captions-1.srt").read_text(encoding="utf-8")
            self.assertIn("Nồi chiên giá 189 nghìn, giảm 15%.", srt)
            self.assertNotIn("mười lăm", srt + documents[0])
            # each caption lasts as long as its sentence is read
            first = len("Nồi chiên giá một trăm tám mươi chín nghìn, giảm mười lăm phần trăm.") * 160 * 1000 // 16000
            self.assertIn(f"Dialogue: 1,{layout._time(script.LEAD_MS, ass=True)},{layout._time(script.LEAD_MS + first, ass=True)},", documents[0])

    def test_display_and_spoken_pairs_in_every_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            variant = "Hãng **[Baseus|Bây sớt]** giá [**169K**|một trăm sáu mươi chín nghìn]. Mua ngay."
            spec = self._spec(root, subtitles={"style": "karaoke_pop"}, variants=[variant])
            speaker = FakeSpeaker()
            result, documents = self._run(spec, root / "out", speaker)
            self.assertEqual(result["state"], "COMPLETED")
            self.assertEqual(speaker.spoken, ["Hãng Bây sớt giá một trăm sáu mươi chín nghìn.", "Mua ngay."])
            out = root / "out"
            srt = (out / "captions-1.srt").read_text(encoding="utf-8")
            self.assertIn("Hãng Baseus giá 169K.", srt)
            events = " ".join(line.rpartition("}")[2] for line in documents[0].splitlines() if line.startswith("Dialogue:"))
            for hidden in ("[", "|", "Bây sớt", "sáu mươi", "**"):
                self.assertNotIn(hidden, srt + events)
            self.assertEqual((out / "script-1.txt").read_text(encoding="utf-8"), "Hãng Baseus giá 169K. Mua ngay.\n")
            # both marks colour their word: the karaoke draws each word in the highlight colour from the start
            for word in ("Baseus", "169K."):
                line = next(event for event in documents[0].splitlines() if event.endswith("}" + word))
                self.assertIn("\\1c&H00D4FF&\\t(", line)
            # the sidecar keeps what was read, so the Mẫu reuses it
            sidecar = json.loads(reuse.sidecar(out / ".dubflow-work", 1).read_text(encoding="utf-8"))
            self.assertEqual([item[0] for item in sidecar["sentences"]], speaker.spoken)
            again = self._spec(root, subtitles={"style": "word_box"}, variants=[variant], reuse_audio_from=str(out))
            second = FakeSpeaker()
            result, _ = self._run(again, root / "again", second)
            self.assertEqual(second.spoken, [])
            self.assertTrue(result["videos"][0]["reused_voice"])
            # another spoken part is another narration
            changed = self._spec(root, variants=[variant.replace("Bây sớt", "Bai sớt")], reuse_audio_from=str(out))
            third = FakeSpeaker()
            self._run(changed, root / "changed", third)
            self.assertEqual(third.spoken[0], "Hãng Bai sớt giá một trăm sáu mươi chín nghìn.")

    def test_a_cloud_voice_reads_the_spoken_part_and_its_own_digits(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            spec = self._spec(root, variants=["[Baseus|Bây sớt] sạc 65W. Mua ngay."])
            speaker = FakeSpeaker()
            job.run(job.load_spec(spec), root / "out", speaker=lambda status: speaker, probe=lambda path: 1000, ffmpeg=Path("ffmpeg"),
                    ffmpeg_runner=lambda argv, cwd, cancelled: Path(argv[-1]).write_bytes(b"mp4"), voice_identity="vibi:test")
            self.assertEqual(speaker.spoken, ["Bây sớt sạc 65W.", "Mua ngay."])
            self.assertIn("Baseus sạc 65W.", (root / "out" / "captions-1.srt").read_text(encoding="utf-8"))


# ---- real FFmpeg + libass ---------------------------------------------------------------------------------------------

def _ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if not found:
        return None
    filters = subprocess.run([found, "-hide_banner", "-filters"], capture_output=True, text=True, errors="replace").stdout
    return found if re.search(r"\bsubtitles\b", filters) else None


FFMPEG = _ffmpeg()
BACKGROUND = (0x22, 0x33, 0x44)


def _frame(ffmpeg: str, video: Path, at_ms: int, top: int, height: int) -> bytes:
    result = subprocess.run([ffmpeg, "-v", "error", "-ss", f"{at_ms / 1000:.3f}", "-i", str(video), "-frames:v", "1",
                             "-vf", f"crop={layout.WIDTH}:{height}:0:{top}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                            capture_output=True, check=True)
    return result.stdout


def _ink(data: bytes, height: int, colour: tuple[int, int, int] | None = None) -> tuple[int, tuple[int, int, int, int] | None]:
    """Pixels that are not the background (or near ``colour``) and their box (left, top, right, bottom)."""
    count, box = 0, None
    width = layout.WIDTH
    for y in range(height):
        row = data[y * width * 3:(y + 1) * width * 3]
        for x in range(0, width, 2):
            r, g, b = row[3 * x], row[3 * x + 1], row[3 * x + 2]
            if colour is None:
                hit = abs(r - BACKGROUND[0]) + abs(g - BACKGROUND[1]) + abs(b - BACKGROUND[2]) > 90
            else:
                hit = abs(r - colour[0]) + abs(g - colour[1]) + abs(b - colour[2]) < 90
            if hit:
                count += 1
                box = (x, y, x, y) if box is None else (min(box[0], x), min(box[1], y), max(box[2], x), max(box[3], y))
    return count, box


@unittest.skipIf(FFMPEG is None, "FFmpeg with libass is not installed")
class RenderTests(unittest.TestCase):
    """The four dynamic styles drawn by FFmpeg's libass over a plain frame, with every Vietnamese mark at the largest
    size: FFmpeg exits 0, the MP4 decodes, the text is there, inside the safe width and not clipped."""

    def test_the_four_dynamic_styles_render_with_full_vietnamese_marks(self) -> None:
        assert FFMPEG is not None
        spoken = [(sentence, 2400) for sentence in script.sentences(st.unmarked(DIACRITICS))]
        captions, total = script.captions(spoken)
        encoders = subprocess.run([FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True, errors="replace").stdout
        codec = ["-c:v", "libx264", "-preset", "ultrafast"] if "libx264" in encoders else ["-c:v", "mpeg4", "-q:v", "4"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for style in DYNAMIC:
                with self.subTest(style=style):
                    options = st.Options(style=style, position="lower", font_scale=1.3, highlight_color=0xFFD400)
                    track = st.track(options, DIACRITICS, spoken, captions, total, template="toan-man-hinh")
                    (root / "captions.ass").write_text(layout.ass_document("", "", captions, total, template="toan-man-hinh", kinetic=track),
                                                       encoding="utf-8")
                    video = root / f"{style}.mp4"
                    colour = "0x%02X%02X%02X" % BACKGROUND
                    run = subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                                          f"color=c={colour}:s={layout.WIDTH}x{layout.HEIGHT}:r=30:d={total / 1000:.2f}",
                                          "-vf", "subtitles=captions.ass", *codec, "-pix_fmt", "yuv420p", str(video)],
                                         cwd=root, capture_output=True, text=True, errors="replace")
                    self.assertEqual(run.returncode, 0, run.stderr[-800:])
                    self.assertEqual(video.read_bytes()[4:8], b"ftyp")
                    y = st.kinetic_y("toan-man-hinh", "lower")
                    size = st.font_size(style, 1.3)
                    top = y - size * 2
                    seen = 0
                    for start, end, name, text in check_tags(self, (root / "captions.ass").read_text(encoding="utf-8")):
                        if name != "Kinetic" or start in (seen,):
                            continue
                        seen = start
                        at = min(end - 10, start + 400)
                        data = _frame(FFMPEG, video, at, top, size * 4)
                        count, box = _ink(data, size * 4)
                        self.assertGreater(count, 400, (style, at))
                        assert box is not None
                        left, upper, right, lower = box
                        # inside the frame's safe width (the outline and a pop may reach a little past it)
                        self.assertGreaterEqual(left, st.SIDE - 40, (style, at, box))
                        self.assertLessEqual(right, layout.WIDTH - st.SIDE + 40, (style, at, box))
                        # nothing cut at the crop's edges: the marks above and below have room
                        self.assertGreater(upper, 4, (style, at, box))
                        self.assertLess(lower, size * 4 - 4, (style, at, box))
                        if style in ("karaoke_pop", "word_box"):
                            highlighted, _ = _ink(data, size * 4, (0xFF, 0xD4, 0x00))
                            self.assertGreater(highlighted, 50, (style, at))


if __name__ == "__main__":
    if "--write" in sys.argv:
        write_fixtures()
        print("wrote", OPTIONS_FIXTURE.name, CHUNKS_FIXTURE.name)
    else:
        unittest.main()
