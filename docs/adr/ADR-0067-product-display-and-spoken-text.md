# ADR-0067: What a Bán hàng caption shows and what the voice reads

Status: Accepted. Issue #1153. Extends ADR-0065 (Product-First projects) and Issue #1141 (kinetic subtitles,
`**…**` marks).

## Context

A Bán hàng script was read by the voice and shown in the captions as the same text. The owner had to choose between:

- writing numbers in words ("một trăm sáu mươi chín nghìn đồng"), which VieNeu reads well but which makes long,
  hard-to-read captions;
- writing them in digits ("169K", "15%", "65W"), which reads well on screen but which VieNeu misreads or skips.

Brand names had the same problem: "Baseus" reads badly in Vietnamese, "Bây sớt" looks wrong on screen.

The owner asked for:

1. `[display|spoken]` in a script: the captions (`captions.ass`, `captions-<n>.srt`) show `display`, the voice reads
   `spoken`. It works inside or around `**…**`.
2. For VieNeu only, common Vietnamese numbers and units written in digits read as words. The captions are never
   changed.
3. The script rules (the app's AI prompt, the profile notes) to allow digits.
4. Old projects that use neither to keep their behaviour.

## Decision

1. `engine/dubflow/product/speech.py` holds what a caption shows and what the voice reads. The `**` mark helpers move
   there from `subtitles.py`, which re-exports them.
2. `[display|spoken]` is a pair when all of the following hold:
   - it is on one line and has no `[`, `]` or `|` inside;
   - its display is not empty without marks and is at most 120 characters;
   - its spoken part is at most 240 characters and has a letter or digit.
   Anything else stays as written: `[ngay]`, `[a|]`, `[a|b|c]`, `[x|...]`.
   - Marks may be put around the pair (`**[169K|…]**`) or inside its display (`[**169K**|…]`). The display keeps them.
   - The spoken part drops them.
3. Numbers for VieNeu (`read_numbers`):
   - Which voice: a job reads them for VieNeu (`voice_identity is None`). A cloud voice (ADR-0066) is given the pairs'
     spoken parts and reads digits itself, as before.
   - Whole numbers: "lẻ", "không trăm", "mốt", "tư" and "lăm" as spoken ("105" "một trăm lẻ năm", "21" "hai mươi
     mốt"). A number with a leading zero, or with more than 15 digits, is read digit by digit.
   - Decimal marks: a dot before groups of three digits marks thousands ("169.000"). A comma is read "phẩy" ("1,5").
     A dot before other than three digits is read "chấm" ("USB 3.0").
   - Money: `đ`, `₫`, `VNĐ`, `k`/`K`, `tr` ("1tr5"), and "nghìn", "triệu", "tỷ" after a number are read the way prices
     are said when selling. Examples: "169.000đ" → "một trăm sáu mươi chín nghìn"; "1,5 triệu" → "một triệu rưỡi";
     "1.200.000đ" → "một triệu hai"; "199.900đ" → "một trăm chín mươi chín nghìn chín". Under a thousand, "đồng" is
     added ("500đ" → "năm trăm đồng").
   - `K` as picture size: an uppercase `K` after a 2, 4 or 8 is read "ca" ("4K" → "bốn ca"). If the word just before
     is a price word ("giá", "chỉ", "còn", "ship", …), it is read as a price instead ("giá 8K" → "giá tám nghìn").
   - Units written right after the number are read from a fixed table (`speech.UNITS`). Examples: `%` phần trăm,
     `s` giây, `h` giờ, `W` oát, `mAh` mi li am pe, `Ah` am pe giờ, `V` vôn, `Hz` héc, `GB` ghi ga bai, `cm` xen ti mét,
     `kg` ki lô gam, `ml` mi li lít, `L` lít, `°` độ, `x` lần, `G` gờ.
   - Left as written: any other letters after a number, model names and codes ("S23", "70mai", "3M", "1080p"), times
     and ratios ("10:30", "16:9", "24/7"), and "v1.5".
4. Sentences:
   - Each piece stands as one private-use character (U+E000 + its index) while the script is cut into sentences and
     captions. A piece is a pair, or a number VieNeu reads in words.
   - A piece is never cut in two, and the dot in "169.000đ" ends no sentence.
   - A sentence is bounded by what is read (`script.MAX_SPOKEN_CHARS`).
   - In a script with pieces, a private-use character the script itself holds is replaced by a space before cutting.
5. Captions:
   - Each caption is bounded by what is shown (`script.MAX_CAPTION_CHARS`) and timed by how long its spoken text is.
   - `captions.ass`, `captions-<n>.srt` and `script-<n>.txt` show the display.
   - The kinetic styles show the display words. A piece's spoken syllables are shared among the words it shows, so
     "169K" lasts as long as "một trăm sáu mươi chín nghìn".
6. Reuse (the Mẫu change, ADR-0065):
   - It compares the sentences that would be read now with those in the earlier run's sidecar.
   - Another spoken part means another narration, which is read again.
   - The sidecar's `text` stays the script without its marks.
7. Old scripts:
   - A script with no pair and no number to read in words is cut by `script.sentences` of the script without its
     marks, as before. Its narration, captions, timings, `.srt`, `script-<n>.txt` and reuse are character for character
     those of before.
   - A script that wrote numbers in digits is now read in words by VieNeu. Its captions are unchanged. This is the
     change the owner asked for.
8. The app:
   - The preview shows the display, timed by the spoken parts' syllables.
   - The length estimate counts the spoken parts.
   - The hint under the subtitle options explains `[chữ hiện|cách đọc]` and the digits.
   - The AI script prompt (`ai.ts`) now asks for digits ("169K", "299.000đ", "1,5 triệu", "15%", "3 giây", "65W",
     "2000mAh") and for `[chữ hiện|cách đọc]` on hard brand names.
   - The MCP `create_product_video` description says the same.
   - The cloud-voice credit plan (ADR-0066) counts the characters of the spoken parts.

## Consequences

- An owner can write captions with digits and brand names as they should look, and still get a natural VieNeu read.
- The number reader is a fixed table. A unit or a form it does not know is left as written, for the owner to put
  in a pair.
- Older DubFlow versions show a pair as written, brackets included.
