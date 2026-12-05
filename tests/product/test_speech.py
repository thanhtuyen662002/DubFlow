"""What a Bán hàng caption shows and what the voice reads (Issue #1153): ``[display|spoken]``, its ``**…**`` marks, the
Vietnamese reading of numbers and units for VieNeu, and scripts without either staying as they were."""

from __future__ import annotations

import unittest

from engine.dubflow.product import script, speech, subtitles as st


class PairTests(unittest.TestCase):
    def test_captions_show_the_display_and_the_voice_reads_the_spoken_part(self) -> None:
        text = "Chỉ [169K|một trăm sáu mươi chín nghìn] thôi. Hãng [Baseus|Bây sớt] sạc trong [3 giây|ba giây]."
        self.assertEqual(speech.shown(text), "Chỉ 169K thôi. Hãng Baseus sạc trong 3 giây.")
        self.assertEqual(speech.said(text), "Chỉ một trăm sáu mươi chín nghìn thôi. Hãng Bây sớt sạc trong ba giây.")
        lines = speech.lines(text, read_numbers=False)
        self.assertEqual([line.spoken for line in lines], ["Chỉ một trăm sáu mươi chín nghìn thôi.", "Hãng Bây sớt sạc trong ba giây."])
        self.assertEqual([line.display for line in lines], ["Chỉ 169K thôi.", "Hãng Baseus sạc trong 3 giây."])

    def test_marks_around_or_inside_the_pair_colour_the_display(self) -> None:
        for text in ("Giá **[169K|một trăm sáu mươi chín nghìn]** thôi.", "Giá [**169K**|một trăm sáu mươi chín nghìn] thôi.",
                     "Giá [**169K**|**một trăm sáu mươi chín nghìn**] thôi."):
            with self.subTest(text=text):
                self.assertEqual(speech.shown(text), "Giá **169K** thôi.")
                self.assertEqual([line.spoken for line in speech.lines(text, read_numbers=True)], ["Giá một trăm sáu mươi chín nghìn thôi."])
                marks = st.Marks(speech.shown(text))
                self.assertEqual([marks.take(word) for word in ("Giá", "169K", "thôi.")], [False, True, False])

    def test_what_is_not_a_pair_stays_as_written(self) -> None:
        for text in ("Mua [ngay|] nhé.", "Mua [|ngay] nhé.", "Mua [a|b|c] nhé.", "Mua [ngay] nhé.", "Mua [x|...] nhé.", "Mua [a\n|b] nhé."):
            with self.subTest(text=text):
                self.assertEqual(speech.shown(text), text)
                self.assertFalse(speech.has_pairs(text))
        self.assertEqual(speech.shown("[" + "a" * 121 + "|b]"), "[" + "a" * 121 + "|b]")

    def test_a_pair_is_never_cut_and_its_dots_end_no_sentence(self) -> None:
        text = "Phiên bản [v2.0|vê hai chấm không] mới. Pin [5.000mAh|năm nghìn mi li am pe]! Hết."
        lines = speech.lines(text, read_numbers=False)
        self.assertEqual([line.display for line in lines], ["Phiên bản v2.0 mới.", "Pin 5.000mAh!", "Hết."])

    def test_a_long_sentence_is_bounded_by_what_is_read_and_its_captions_by_what_is_shown(self) -> None:
        long = " ".join(["[X|một hai ba bốn năm sáu bảy tám chín mười]"] * 6) + " xong."
        lines = speech.lines(long, read_numbers=False)
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(len(line.spoken) <= script.MAX_SPOKEN_CHARS for line in lines))
        self.assertEqual(" ".join(line.display for line in lines), "X X X X X X xong.")
        caption = speech.lines("[Baseus|Bây sớt] rất tốt, " + "[GaN|gan] " * 20 + "nhé.", read_numbers=False)
        for line in caption:
            for shown, weight in line.caption_chunks():
                self.assertLessEqual(len(shown), script.MAX_CAPTION_CHARS)
                self.assertGreater(weight, 0)


class NumberTests(unittest.TestCase):
    CASES = {
        # the owner's examples
        "169.000đ": "một trăm sáu mươi chín nghìn", "169k": "một trăm sáu mươi chín nghìn", "169K": "một trăm sáu mươi chín nghìn",
        "1,5 triệu": "một triệu rưỡi", "15%": "mười lăm phần trăm", "3s": "ba giây", "65W": "sáu mươi lăm oát",
        "2000mAh": "hai nghìn mi li am pe", "4K": "bốn ca",
        # prices as said when selling
        "1.200.000đ": "một triệu hai", "1tr5": "một triệu rưỡi", "2tr": "hai triệu", "199.900đ": "một trăm chín mươi chín nghìn chín",
        "1,5k": "một nghìn rưỡi", "500đ": "năm trăm đồng", "169.000 VNĐ": "một trăm sáu mươi chín nghìn", "giá 8K": "giá tám nghìn",
        "1 triệu 2": "một triệu hai", "100 nghìn": "một trăm nghìn", "2 tỷ": "hai tỷ", "1.250.000₫": "một triệu hai trăm năm mươi nghìn",
        # whole numbers, decimals, units
        "21 ngày": "hai mươi mốt ngày", "24h": "hai mươi tư giờ", "105": "một trăm lẻ năm", "1005": "một nghìn không trăm lẻ năm",
        "2025": "hai nghìn không trăm hai mươi lăm", "20000mAh": "hai mươi nghìn mi li am pe", "2,3 cân": "hai phẩy ba cân",
        "USB 3.0": "USB ba chấm không", "360°": "ba trăm sáu mươi độ", "2L": "hai lít", "2 trong 1": "hai trong một",
        "15 %": "mười lăm phần trăm", "1,05": "một phẩy không năm", "0912345678": "không chín một hai ba bốn năm sáu bảy tám",
        "60Ah": "sáu mươi am pe giờ", "5G": "năm gờ", "10x": "mười lần", "iPhone 15": "iPhone mười lăm",
        # left as written: model names, codes, times and ratios
        "S23": "S23", "70mai": "70mai", "3M": "3M", "1080p": "1080p", "10:30": "10:30", "16:9": "16:9", "24/7": "24/7",
        "v1.5": "v1.5",
    }

    def test_numbers_and_units_are_read_in_vietnamese(self) -> None:
        for written, read in self.CASES.items():
            with self.subTest(written=written):
                self.assertEqual(speech.read_aloud(written), read)

    def test_a_sentence_keeps_its_punctuation_and_its_digits_on_screen(self) -> None:
        text = "Giảm 50%, còn 169.000đ! Sạc 65W trong 3s."
        lines = speech.lines(text, read_numbers=True)
        self.assertEqual([line.spoken for line in lines],
                         ["Giảm năm mươi phần trăm, còn một trăm sáu mươi chín nghìn!", "Sạc sáu mươi lăm oát trong ba giây."])
        self.assertEqual([line.display for line in lines], ["Giảm 50%, còn 169.000đ!", "Sạc 65W trong 3s."])
        # each caption takes the time of what it reads
        self.assertEqual(lines[1].caption_chunks(), [("Sạc 65W trong 3s.", len("Sạc sáu mươi lăm oát trong ba giây."))])

    def test_a_pair_is_read_as_written_and_numbers_only_for_vieneu(self) -> None:
        text = "Chỉ [169K|một trăm sáu mươi chín nghìn] và 65W."
        self.assertEqual(speech.lines(text, read_numbers=True)[0].spoken, "Chỉ một trăm sáu mươi chín nghìn và sáu mươi lăm oát.")
        self.assertEqual(speech.lines(text, read_numbers=False)[0].spoken, "Chỉ một trăm sáu mươi chín nghìn và 65W.")
        self.assertEqual(speech.lines("Sạc 65W.", read_numbers=False)[0].spoken, "Sạc 65W.")

    def test_integer_words(self) -> None:
        cases = {"0": "không", "10": "mười", "11": "mười một", "15": "mười lăm", "20": "hai mươi", "41": "bốn mươi mốt", "55": "năm mươi lăm",
                 "100": "một trăm", "110": "một trăm mười", "1000000": "một triệu", "1000050": "một triệu không trăm năm mươi",
                 "1000000000": "một tỷ", "1000000000000": "một nghìn tỷ"}
        for digits, words in cases.items():
            with self.subTest(digits=digits):
                self.assertEqual(speech.integer(digits), words)


class OldScriptTests(unittest.TestCase):
    """A script without [display|spoken] and without digits reads, shows and times exactly as before."""

    SCRIPTS = [
        "Nồi chiên không dầu **Đệ Nhất** giảm giá chỉ còn một trăm tám mươi chín nghìn đồng! Mua ngay.",
        "Chỉ hôm nay. Wow! Bluetooth USB-C chống nước, tai nghe nhỏ gọn, đeo cả ngày không đau tai.\nĐặt hàng ngay…",
        "Một câu rất dài " + "và rất dài nữa, " * 20 + "kết thúc ở đây.",
        "a ** b [ngay] [x|] v.v. hết",
    ]

    def test_sentences_and_captions_are_those_of_before(self) -> None:
        for text in self.SCRIPTS:
            with self.subTest(text=text[:40]):
                plain = st.unmarked(text)
                for read_numbers in (True, False):
                    lines = speech.lines(text, read_numbers=read_numbers)
                    self.assertEqual([line.spoken for line in lines], script.sentences(plain))
                    self.assertEqual([line.display for line in lines], script.sentences(plain))
                    self.assertFalse(speech.special(lines))
                    spoken = [(line.spoken, 100 * len(line.spoken)) for line in lines]
                    self.assertEqual(script.captions(spoken, [line.caption_chunks() for line in lines]), script.captions(spoken))
                self.assertEqual(speech.shown(text), text)

    def test_the_word_times_of_a_plain_sentence_are_those_of_before(self) -> None:
        text = "Nồi **Đệ Nhất** giảm còn một trăm tám mươi chín nghìn, mua ngay."
        lines = speech.lines(text, read_numbers=True)
        spoken = [(line.spoken, 3000) for line in lines]
        self.assertEqual(st.spoken_words(text, spoken, lines=lines), st.spoken_words(text, spoken))


class WordTimeTests(unittest.TestCase):
    def test_a_shown_number_takes_the_time_of_its_words(self) -> None:
        text = "Giá chỉ 169K, mua ngay."
        lines = speech.lines(text, read_numbers=True)
        words, weights = st.line_words(lines[0])
        self.assertEqual(words, ["Giá", "chỉ", "169K,", "mua", "ngay."])
        self.assertAlmostEqual(weights[2], sum(st.syllables(word) for word in "một trăm sáu mươi chín nghìn".split()), places=2)
        timed = st.spoken_words(text, [(lines[0].spoken, 4000)], lines=lines)[0]
        self.assertEqual([word.text for word in timed], words)
        lengths = [word.end_ms - word.start_ms for word in timed]
        self.assertGreater(lengths[2], 5 * lengths[0])

    def test_a_pair_shown_as_two_words_shares_its_syllables(self) -> None:
        lines = speech.lines("Sạc đầy [1,5 giờ|một tiếng rưỡi] thôi.", read_numbers=False)
        words, weights = st.line_words(lines[0])
        self.assertEqual(words, ["Sạc", "đầy", "1,5", "giờ", "thôi."])
        self.assertEqual(weights[2], weights[3])
        self.assertAlmostEqual(weights[2] + weights[3], sum(st.syllables(word) for word in "một tiếng rưỡi".split()), places=1)


if __name__ == "__main__":
    unittest.main()
