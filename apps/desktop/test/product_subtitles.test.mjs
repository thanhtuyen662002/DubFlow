import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { LAYOUT } from "../src/features/product/layout.ts";
import {
  backdropBox, chunks, chunkWidth, classicPlace, classicWordsAt, DEFAULT_SUBTITLES, fontSize, groups, hasMarks, isDefaultSubtitles, keywords, kineticFrame,
  limitUnits, Marks, normalizeSubtitleOptions, previewWords, SUBTITLE_POSITIONS, SUBTITLE_SCALES, SUBTITLE_STYLES, subtitleNotes, subtitleRequest,
  kineticY, shownScript, spokenScript, SUBTITLES, syllables, timeWords, units, unmarked,
} from "../src/features/product/subtitles.ts";

// Hiệu ứng phụ đề (#1141): the same options, chunks and times as the engine (subtitles.py) and the host (product_project.rs).
const fixture = (name) => JSON.parse(readFileSync(new URL(`../../../tests/product/fixtures/${name}`, import.meta.url), "utf8"));

// ---- options: the shared fixture, the request, the warnings ----
const options = fixture("subtitle_options.json").cases;
assert.ok(options.length >= 10);
for (const item of options) assert.deepEqual(normalizeSubtitleOptions(item.in), item.out, JSON.stringify(item.in));
assert.deepEqual(SUBTITLE_STYLES.map((item) => item.id), SUBTITLES.styles);
assert.deepEqual(SUBTITLE_POSITIONS.map((item) => item.id), SUBTITLES.positions);
assert.ok(SUBTITLE_SCALES.every((item) => item.value >= SUBTITLES.minScale && item.value <= SUBTITLES.maxScale));
const rust = readFileSync(new URL("../src-tauri/src/product_project.rs", import.meta.url), "utf8");
assert.match(rust, /SUBTITLE_STYLES: \[&str; 5\] = \["classic", "karaoke_pop", "word_box", "pop_chunk", "slide_fade"\];/);
assert.match(rust, /SUBTITLE_POSITIONS: \[&str; 4\] = \["auto", "lower", "center", "upper"\];/);
assert.match(rust, /SUBTITLE_SCALE: \(f64, f64\) = \(0\.85, 1\.3\);/);

assert.equal(isDefaultSubtitles(DEFAULT_SUBTITLES), true);
assert.equal(subtitleRequest(DEFAULT_SUBTITLES), undefined, "the classic default sends nothing");
assert.equal(subtitleRequest({ ...DEFAULT_SUBTITLES, text_color: "#ffffff" }), undefined);
assert.deepEqual(subtitleRequest({ ...DEFAULT_SUBTITLES, style: "karaoke_pop", highlight_color: "#00e5ff", font_scale: 1.234 }), {
  style: "karaoke_pop", textColor: "#FFFFFF", highlightColor: "#00E5FF", position: "auto", fontScale: 1.23, emphasizeKeywords: true,
});
assert.deepEqual(subtitleRequest({ ...DEFAULT_SUBTITLES, position: "upper" }).style, "classic");
// "Nền tối mờ sau chữ" (#1168): sent only when on for an animated style; the classic captions ignore it
assert.equal(DEFAULT_SUBTITLES.backdrop, false);
assert.equal(subtitleRequest({ ...DEFAULT_SUBTITLES, backdrop: true }), undefined);
assert.equal(isDefaultSubtitles({ ...DEFAULT_SUBTITLES, backdrop: true }), true);
assert.equal(subtitleRequest({ ...DEFAULT_SUBTITLES, style: "word_box", backdrop: true }).backdrop, true);
assert.equal("backdrop" in subtitleRequest({ ...DEFAULT_SUBTITLES, style: "word_box" }), false);
assert.equal(normalizeSubtitleOptions({ backdrop: "yes" }).backdrop, false);

assert.deepEqual(subtitleNotes(DEFAULT_SUBTITLES, "ban-tin", "#0E7A3B"), []);
assert.equal(subtitleNotes({ ...DEFAULT_SUBTITLES, text_color: "#0E7A3B" }, "ban-tin", "#0E7A3B").length, 1);
assert.match(subtitleNotes({ ...DEFAULT_SUBTITLES, text_color: "#0E7A3B" }, "ban-tin", "#0E7A3B")[0], /1\.0:1/);
assert.equal(subtitleNotes({ ...DEFAULT_SUBTITLES, style: "word_box", highlight_color: "#106030" }, "ban-tin", "#0E7A3B").length, 1);
assert.deepEqual(subtitleNotes({ ...DEFAULT_SUBTITLES, text_color: "#0E7A3B" }, "toan-man-hinh", "#0E7A3B"), [], "only Bản tin has a panel");

// ---- **từ khóa** ----
assert.equal(unmarked("Giá **chỉ 189 nghìn**, **rẻ** nhất!"), "Giá chỉ 189 nghìn, rẻ nhất!");
assert.equal(unmarked("a ** b"), "a ** b");
assert.equal(unmarked("**a** **b"), "a **b");
assert.equal(hasMarks("a ** b"), false);
const marks = new Marks("Nồi **Đệ Nhất**, giá **189k**.");
assert.deepEqual("Nồi Đệ Nhất, giá 189k.".split(" ").map((word) => marks.take(word)), [false, true, true, false, true]);

// ---- the shared chunk fixture: words, marks, chunks, keywords, times; syllables and widths ----
const shared = fixture("subtitle_chunks.json");
assert.ok(shared.cases.length >= 8);
for (const item of shared.cases) {
  assert.equal(unmarked(item.text), item.unmarked);
  const take = new Marks(item.text);
  for (const sentence of item.sentences) {
    const label = `${item.style} ${item.scale} ${sentence.words.join(" ")}`;
    assert.deepEqual(sentence.words.map((word) => take.take(word)), sentence.marked, label);
    assert.deepEqual(chunks(sentence.words, item.style, item.scale, sentence.marked), sentence.chunks, label);
    assert.deepEqual(sentence.chunks.map((chunk) => keywords(sentence.words, chunk)), sentence.keywords, label);
    assert.deepEqual(timeWords(sentence.words, 300, 300 + 260 * sentence.words.length), sentence.times, label);
  }
}
for (const item of shared.syllables) assert.equal(syllables(item.word), item.syllables, item.word);
for (const item of shared.units) assert.equal(units(item.text), item.units, item.text);

// a number keeps its unit; no word alone; every chunk fits one line of the safe width
const words = "Giảm ngay 150 nghìn chỉ trong 3 giây với 100 phần trăm".split(" ");
for (const style of ["karaoke_pop", "word_box", "pop_chunk", "slide_fade"]) {
  for (const scale of [0.85, 1, 1.3]) {
    const parts = chunks(words, style, scale);
    assert.deepEqual(parts.flat(), words.map((_, index) => index));
    for (const unit of [[2, 3], [6, 7], [9, 10, 11]]) assert.ok(parts.some((part) => unit.every((index) => part.includes(index))), `${style} ${unit}`);
    assert.ok(parts.every((part) => part.length > 1 && part.length <= SUBTITLES.looks[style].maxWords));
    const limit = limitUnits(style, fontSize(style, scale));
    assert.ok(parts.every((part) => chunkWidth(part.map((index) => words[index]), style) <= limit));
  }
}
assert.deepEqual(groups(["Nồi", "Đệ", "Nhất", "giá"], [false, true, true, false]), [[0], [1, 2], [3]]);

// ---- the preview ----
const script = "Nồi chiên **Đệ Nhất** giảm còn 189 nghìn! Tiết kiệm 100 phần trăm dầu ăn, chín đều sau 3 giây.";
const timed = previewWords(script, 9000);
assert.equal(timed.length, 2);
assert.equal(timed[0][0].start, SUBTITLES.lead);
assert.ok(timed.flat().every((word, index, all) => index === 0 || all[index - 1].end <= word.start));
assert.deepEqual(timed[0].filter((word) => word.marked).map((word) => word.text), ["Đệ", "Nhất"]);
const karaoke = { ...DEFAULT_SUBTITLES, style: "karaoke_pop" };
const first = timed[0][0];
const frame = kineticFrame(script, karaoke, "ban-tin", first.start + 10, 9000);
assert.equal(frame.y, SUBTITLES.y["ban-tin"].auto);
assert.equal(frame.words[0].on, true);
assert.equal(frame.words[0].colour, "#FFD400");
assert.ok(frame.words.every((word, index, all) => index === 0 || all[index - 1].x < word.x), "left to right");
assert.equal(kineticFrame(script, karaoke, "ban-tin", 10, 9000), null, "nothing before the first word");
const later = kineticFrame(script, karaoke, "ban-tin", timed[0][1].start + 10, 9000);
assert.deepEqual(later.words.map((word) => word.x), frame.words.map((word) => word.x), "the words never move");
const box = kineticFrame(script, { ...DEFAULT_SUBTITLES, style: "word_box" }, "toan-man-hinh", timed[0][1].start + 10, 9000);
assert.ok(box.box && box.box.from, "the box moves in from the word before");
assert.equal(box.words[1].colour, box.box.ink);
assert.equal(box.y, SUBTITLES.y["toan-man-hinh"].lower);
const upper = kineticFrame(script, { ...DEFAULT_SUBTITLES, style: "pop_chunk", position: "upper" }, "toan-man-hinh", first.start + 10, 9000);
assert.equal(upper.y, SUBTITLES.y["toan-man-hinh"].upper);
assert.ok(upper.words.every((word) => !word.on));
assert.equal(kineticFrame(script, DEFAULT_SUBTITLES, "ban-tin", first.start + 10, 9000), null, "classic has no kinetic frame");

const caption = LAYOUT.templates["toan-man-hinh"].caption;
const moved = classicPlace(caption, { ...DEFAULT_SUBTITLES, position: "center", font_scale: 1.2, text_color: "#00E5FF" }, "toan-man-hinh", null, null);
assert.deepEqual([moved.y, moved.align, moved.size, moved.colour], [SUBTITLES.classicY.center, 5, Math.floor(caption.size * 1.2 + 0.5), "#00E5FF"]);
const banTin = LAYOUT.templates["ban-tin"];
const dark = classicPlace(banTin.caption, { ...DEFAULT_SUBTITLES, text_color: "#106030" }, "ban-tin", banTin.outlined.caption, banTin.panel);
assert.ok(dark.outline > 0, "a text colour close to the panel takes the outline");
assert.deepEqual(classicPlace(banTin.caption, DEFAULT_SUBTITLES, "ban-tin", banTin.outlined.caption, banTin.panel), { ...banTin.caption, size: banTin.caption.size });
assert.deepEqual(classicWordsAt(script, 0, 9000).filter((word) => word.marked).map((word) => word.text), ["Đệ", "Nhất"]);

// ---- [display|spoken] (#1153): the preview shows the display, timed by what is read ----
const paired = "Hãng **[Baseus|Bây sớt]** giá [**169K**|một trăm sáu mươi chín nghìn] thôi. Mua ngay.";
assert.equal(shownScript(paired), "Hãng **Baseus** giá **169K** thôi. Mua ngay.");
assert.equal(spokenScript(paired), "Hãng **Bây sớt** giá một trăm sáu mươi chín nghìn thôi. Mua ngay.");
assert.equal(unmarked(spokenScript(paired)), "Hãng Bây sớt giá một trăm sáu mươi chín nghìn thôi. Mua ngay.");
for (const kept of ["Mua [ngay|] nhé.", "Mua [|ngay] nhé.", "Mua [a|b|c] nhé.", "Mua [ngay] nhé.", "Mua [x|...] nhé."]) {
  assert.equal(shownScript(kept), kept, "not a pair: kept as written");
  assert.equal(spokenScript(kept), kept);
}
assert.equal(shownScript(script), script, "a script without pairs is shown as written");
const pairedWords = previewWords(paired, 9000);
assert.deepEqual(pairedWords.map((sentence) => sentence.map((word) => word.text)), [["Hãng", "Baseus", "giá", "169K", "thôi."], ["Mua", "ngay."]]);
assert.deepEqual(pairedWords[0].filter((word) => word.marked).map((word) => word.text), ["Baseus", "169K"]);
const [, baseus, gia, price] = pairedWords[0];
assert.ok(price.end - price.start > 4 * (gia.end - gia.start), "169K takes the time of its six spoken syllables");
assert.ok(baseus.end - baseus.start > (gia.end - gia.start) * 1.5, "Baseus takes the time of Bây sớt");
const twoWords = previewWords("Sạc đầy [1,5 giờ|một tiếng rưỡi] thôi.", 9000)[0];
assert.deepEqual(twoWords.map((word) => word.text), ["Sạc", "đầy", "1,5", "giờ", "thôi."]);
assert.ok(Math.abs((twoWords[2].end - twoWords[2].start) - (twoWords[3].end - twoWords[3].start)) <= 1, "a pair shown as two words shares its syllables");
const classicPaired = classicWordsAt(paired, pairedWords[0][1].start + 10, 9000);
assert.deepEqual(classicPaired.map((word) => word.text), ["Hãng", "Baseus", "giá", "169K", "thôi."]);
assert.deepEqual(classicPaired.filter((word) => word.marked).map((word) => word.text), ["Baseus", "169K"]);
const plainWords = previewWords(script, 9000);
assert.deepEqual(plainWords, timed, "a script without pairs keeps its old word times");

console.log("product_subtitles tests passed");

// ---- #1168: Toàn màn hình's safe area and the backdrop, at the engine's numbers (subtitles.kinetic_y, backdrop_box) ----
{
  const band = { kineticBottom: LAYOUT.safe.stacks["11"].kineticBottom, x: LAYOUT.safe.x };
  const script = "Giá chỉ 189k. Mua ngay hôm nay nhé cả nhà.";
  const engine = { karaoke_pop: [1263, [250, 1200, 541, 126, 38]], word_box: [1266, [269, 1206, 502, 120, 36]],
    pop_chunk: [1261, [243, 1197, 554, 129, 39]], slide_fade: [1272, [303, 1218, 434, 108, 32]] };
  for (const [style, [y, box]] of Object.entries(engine)) {
    const size = fontSize(style, 1);
    assert.equal(kineticY("toan-man-hinh", "auto", band, size), y, style);
    assert.deepEqual(Object.values(backdropBox(["Giá", "chỉ", "189k"], style, size, LAYOUT.safe.x, y)), box, style);
    const options = { ...DEFAULT_SUBTITLES, style, backdrop: true };
    const frame = kineticFrame(script, options, "toan-man-hinh", 400, 9000, band);
    assert.equal(frame.y, y);
    assert.equal(frame.centre, LAYOUT.safe.x);
    assert.equal(frame.outline, SUBTITLES.looks[style].outline + SUBTITLES.strong.outline, "a thicker outline in the safe area");
    assert.ok(frame.backdrop && frame.backdrop.opacity > 0.5 && frame.backdrop.opacity < 0.6, "50–60 % black");
    assert.ok(frame.backdrop.top + frame.backdrop.height <= band.kineticBottom + 1, "the backdrop stays in the caption band");
    // without the safe area and the backdrop: the frame of before
    const plainFrame = kineticFrame(script, { ...options, backdrop: false }, "toan-man-hinh", 400, 9000);
    assert.deepEqual([plainFrame.centre, plainFrame.backdrop, plainFrame.outline, plainFrame.y],
      [LAYOUT.width / 2, null, SUBTITLES.looks[style].outline, kineticY("toan-man-hinh", "auto")]);
  }
  assert.equal(kineticY("toan-man-hinh", "upper", band, 80), kineticY("toan-man-hinh", "upper"), "only the lower third moves");
  assert.equal(kineticY("ban-tin", "auto", band, 80), kineticY("ban-tin", "auto"));
}
