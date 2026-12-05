import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { LAYOUT, safeStack } from "../src/features/product/layout.ts";
import { parseProductSpec } from "../src/features/product/model.ts";
import { previewLayers } from "../src/features/product/preview.ts";
import {
  audioRequest, banTinPlaces, clipPercent, clipSoundOptions, contrast, CTA_DEFAULT_TEXT, CTA_MAX_CHARS, CTA_POSITIONS, ctaPlace, ctaRequest,
  ctaShown, ctaText, DEFAULT_ACCENT, DEFAULT_PANEL, hexColour, ink, lookNotes, lookOf, lookRequest, MAX_CLIP_SOUND_PERCENT, MIN_CONTRAST, rerenderOptions,
  soundHint,
} from "../src/features/product/sound_look.ts";

// Âm thanh, màu Bản tin, nhãn CTA (#1113): the same numbers and rules as the engine (layout.py, render.py, job.py).
assert.deepEqual([DEFAULT_PANEL, DEFAULT_ACCENT, MIN_CONTRAST, CTA_MAX_CHARS, MAX_CLIP_SOUND_PERCENT], ["#0E7A3B", "#FFD400", 3, 80, 30]);
assert.deepEqual([LAYOUT.cta.endMs, LAYOUT.cta.fadeMs], [3000, 300]);
const rust = readFileSync(new URL("../src-tauri/src/product.rs", import.meta.url), "utf8");
assert.match(rust, /MAX_CLIP_SOUND: f64 = 0\.3;/);
assert.match(rust, /DEFAULT_LOOK: \(&str, &str\) = \("#0E7A3B", "#FFD400"\);/);
assert.match(rust, /CTA_POSITIONS: \[&str; 2\] = \["bottom", "end"\];/);
assert.match(rust, /CTA_MAX_CHARS: usize = 80;/);
assert.deepEqual(CTA_POSITIONS.map((item) => item.id), ["bottom", "end"]);

// WCAG contrast, as tests/product/test_sound_look.py checks it.
assert.equal(contrast("#FFFFFF", "#000000").toFixed(2), "21.00");
assert.equal(contrast(DEFAULT_ACCENT, DEFAULT_PANEL).toFixed(2), "3.79");
assert.equal(contrast("#FFFFFF", DEFAULT_PANEL).toFixed(2), "5.43");
assert.equal(ink("#FFD400"), "#000000");
assert.equal(ink("#14213D"), "#FFFFFF");
assert.equal(hexColour("#14213d"), "#14213D");
for (const bad of ["14213D", "#14213", "#GG0000", 5, null]) assert.equal(hexColour(bad), null);
assert.equal(lookOf("#0e7a3b", "#ffd400"), null, "Bản tin's own colours change nothing");
assert.deepEqual(lookOf("#14213d", "#ff6600"), { panel: "#14213D", accent: "#FF6600" });

// A low contrast outlines the name or the captions, and says so (layout.look_notes, word for word).
assert.deepEqual(lookNotes(lookOf("#F2F2F2", "#FFD400")), [
  "Màu chữ nổi và màu nền tương phản thấp (1.3:1): tên sản phẩm được thêm viền.",
  "Phụ đề trắng trên màu nền tương phản thấp (1.1:1): phụ đề được thêm viền.",
]);
assert.deepEqual(lookNotes(lookOf("#0E7A3B", "#103020")), ["Màu chữ nổi và màu nền tương phản thấp (2.6:1): tên sản phẩm được thêm viền."]);
assert.deepEqual(lookNotes(null), []);
const layout = LAYOUT.templates["ban-tin"];
assert.deepEqual(banTinPlaces(null, false), { title: layout.title, caption: layout.caption });
assert.deepEqual(banTinPlaces(null, true), { title: layout.outlined.title, caption: layout.outlined.caption });
const readable = banTinPlaces(lookOf("#14213D", "#FFD400"), false);
assert.deepEqual([readable.title.colour, readable.title.outline, readable.title.outlineColour, readable.caption], ["#FFD400", 0, undefined, layout.caption]);
const dark = banTinPlaces(lookOf("#0E7A3B", "#103020"), false);
assert.deepEqual([dark.title.colour, dark.title.outline, dark.title.outlineColour], ["#103020", 3, "#FFFFFF"], "a dark name gets a white outline");
const pale = banTinPlaces(lookOf("#F2F2F2", "#FFD400"), false);
assert.deepEqual([pale.title.outline, pale.title.outlineColour, pale.caption], [3, "#000000", layout.outlined.caption]);

// The CTA label: the accent (else gold) with readable ink; at the bottom all along, in the middle over the last 3 s.
assert.deepEqual(ctaPlace("bottom", "ban-tin", lookOf("#0E7A3B", "#14213D")),
  { ...LAYOUT.cta.bottom["ban-tin"], colour: "#FFFFFF", box: { colour: "#14213D", opacity: 1, pad: 12 } });
assert.deepEqual(ctaPlace("end", "chi-chu", lookOf("#0E7A3B", "#14213D")), LAYOUT.cta.end["chi-chu"], "only Bản tin has an accent");
assert.equal(ctaShown("bottom", 0, 9000), true);
assert.deepEqual([5999, 6000, 8999].map((time) => ctaShown("end", time, 9000)), [false, true, true]);
assert.equal(ctaShown("end", 0, 2000), true, "a short video shows it all along");
assert.equal(ctaText(`  Link   mua \n ở bình luận `), "Link mua ở bình luận");
assert.equal([...ctaText("ữ".repeat(90))].length, 80);
assert.equal(CTA_DEFAULT_TEXT, "Link mua ở bình luận", "no emoji: the render's font and the preview's may draw one differently");

// What the request carries: nothing while every option is off (the render is then the one before).
const media = [{ path: "C:\\a.mp4", video: true }, { path: "C:\\b.jpg", video: true }, { path: "C:\\c.mov", video: true, sfx: 0 },
  { path: "C:\\d.mp4", video: false, sfx: 0.3 }, { path: "C:\\e.mp4", video: true, sfx: 0.25 }];
assert.equal(audioRequest(false, 0, media.slice(0, 4), "ban-tin"), undefined);
assert.deepEqual(audioRequest(false, 0, media, "ban-tin"), { ducking: false, clipVolumes: [0, 0, 0, 0.25] }, "a clip of its own level");
assert.deepEqual(audioRequest(false, 20, media, "ban-tin"), { ducking: false, clipVolumes: [0.2, 0, 0, 0.25] }, "one level per visual sent");
assert.deepEqual(audioRequest(true, 0, [{ path: "C:\\a.mp4", video: true, sfx: 0 }], "ban-tin"), { ducking: true, clipVolumes: [] });
assert.deepEqual(audioRequest(true, 20, media, "chi-chu"), { ducking: true, clipVolumes: [] }, "Chỉ chữ shows no clips");
assert.equal(clipPercent({ path: "C:\\b.jpg", video: true, sfx: 0.3 }, 30), 0, "a photo has no sound");
assert.equal(clipPercent({ path: "C:\\a.mp4", video: true, sfx: 0.9 }, 0), 30);
assert.equal(lookRequest("ban-tin", null), undefined);
assert.equal(lookRequest("toan-man-hinh", lookOf("#14213D", "#FF6600")), undefined);
assert.deepEqual(lookRequest("ban-tin", lookOf("#14213D", "#FF6600")), { panelColor: "#14213D", accentColor: "#FF6600" });
assert.equal(ctaRequest({ enabled: false, text: "Mua", position: "end" }), undefined);
assert.equal(ctaRequest({ enabled: true, text: "   ", position: "end" }), undefined);
assert.deepEqual(ctaRequest({ enabled: true, text: " Mua  ngay ", position: "end" }), { text: "Mua ngay", position: "end" });
assert.deepEqual(clipSoundOptions(null).map((item) => item.label), ["Tiếng: chung", "Tiếng: tắt", "Tiếng: 10%", "Tiếng: 20%", "Tiếng: 30%"]);
assert.deepEqual(clipSoundOptions(0.15).map((item) => item.value), ["", "0", "10", "15", "20", "30"], "a level the project has is kept");
assert.match(soundHint(true, true, 20, media, "ban-tin"), /^Nhạc nền tự nhỏ lại khi có giọng đọc.*2\/3 clip giữ tiếng gốc/);
assert.equal(soundHint(false, false, 0, [], "ban-tin"), "Chưa có clip nào trong video.");

// The preview draws the colours and the label as the render does.
const state = { template: "ban-tin", name: "Nồi", price: "₫1", features: [], caption: "Câu", media: null, background: null, timeMs: 1000, totalMs: 9000 };
const before = previewLayers(state);
assert.deepEqual(previewLayers({ ...state, look: null, cta: null }), before, "nothing chosen, nothing changes");
const coloured = previewLayers({ ...state, look: lookOf("#14213D", "#FF6600") });
assert.match(coloured.base, /background: #14213D/);
assert.match(coloured.base, /background: #FF6600/, "the strip takes the accent");
assert.match(coloured.base, /color: #FF6600/, "the name takes the accent");
const pop = { ...state, cta: { text: "Mua <ngay>", position: "end" } };
assert.ok(!previewLayers(pop).caption.includes("pv-cta"), "the end label waits for the last 3 s");
assert.match(previewLayers({ ...pop, timeMs: 6500 }).caption, /pv-cta-end.*Mua &lt;ngay&gt;/);
assert.match(previewLayers({ ...state, template: "chi-chu", cta: { text: "Mua", position: "bottom" } }).caption, /background: rgba\(255, 212, 0, 1\)/);
assert.match(previewLayers({ ...state, look: lookOf("#F2F2F2", "#FFD400") }).base, /0px 3\.0px 0 #000000/, "a low contrast outlines the name");

// Mẫu (#1113): the options an earlier render was made with come back, for the photos and clips the video now has.
{
  const raw = { spec: { schema_version: 1, name: "Nồi", price: "1", voice_id: "v", variants: ["Một."], visuals: ["D:/a.mp4", "D:/b.jpg", "D:/c.mp4"],
    music: "D:/m.mp3", music_volume: 0.15, template: "ban-tin", mastering: { schema_version: 1, level: "balanced" },
    editorial: { ai: { provider: "gemini" } }, audio: { ducking: true, clip_volumes: [0.2, 0, 0.9] },
    look: { panel_color: "#14213d", accent_color: "#FF6600" }, cta: { text: "Mua ngay", position: "end" },
    clean_footage: { mode: "cover", cover_style: { mode: "stretch", direction: "auto", strip_px: 4, color: "#000000", block: 16, feather: 0 }, photos: [1, 7] } },
  variant: 1, run: "D:/o/run-1" };
  const spec = parseProductSpec(raw).spec;
  assert.deepEqual([spec.mastering, spec.visionProvider, spec.ducking, spec.sounds, spec.look, spec.cta],
    ["balanced", "gemini", true, { "D:/a.mp4": 0.2, "D:/c.mp4": 0.3 }, { panel: "#14213D", accent: "#FF6600" }, { text: "Mua ngay", position: "end" }]);
  assert.deepEqual(spec.clean.photos, ["D:/b.jpg"], "an index past the photos is dropped");
  assert.deepEqual(rerenderOptions(spec), {
    audio: { ducking: true, clipVolumes: [0.2, 0, 0.3] }, look: { panelColor: "#14213D", accentColor: "#FF6600" }, cta: { text: "Mua ngay", position: "end" },
    cleanFootage: { mode: "cover", coverStyle: raw.spec.clean_footage.cover_style, photos: [1] },
  });
  // moved, one removed and one added: each keeps its own sound and cover
  const moved = rerenderOptions({ ...spec, visuals: ["D:/new.mp4", "D:/c.mp4", "D:/b.jpg"] });
  assert.deepEqual([moved.audio.clipVolumes, moved.cleanFootage.photos], [[0, 0.3, 0], [2]]);
  assert.deepEqual(rerenderOptions({ ...spec, music: null, sounds: {} }).audio, undefined, "no music to lower and no clip heard");
  assert.deepEqual(rerenderOptions({ ...spec, template: "toan-man-hinh" }).look, undefined);
  const before = parseProductSpec({ ...raw, spec: { ...raw.spec, mastering: undefined, editorial: undefined, audio: undefined, look: undefined,
    cta: undefined, clean_footage: undefined } }).spec;
  assert.deepEqual([before.mastering, before.visionProvider, before.ducking, before.sounds, before.look, before.cta, before.clean],
    ["off", null, false, {}, null, null, null]);
  assert.deepEqual(rerenderOptions(before), {}, "a render made before #1113 is made again exactly as it was");
  // #1168: "Hiển thị giá" and the safe area come back from the spec, each sent only away from its old default
  assert.deepEqual([before.priceDisplay, before.safeArea], ["always", false]);
  const polished = parseProductSpec({ ...raw, spec: { ...raw.spec, template: "toan-man-hinh", price_display: "ending", safe_area: true } }).spec;
  assert.deepEqual([polished.priceDisplay, polished.safeArea], ["ending", true]);
  const options = rerenderOptions(polished);
  assert.deepEqual([options.priceDisplay, options.safeArea], ["ending", true]);
  assert.equal(rerenderOptions({ ...polished, template: "ban-tin" }).safeArea, undefined, "only Toàn màn hình has the safe area");
  assert.equal(parseProductSpec({ ...raw, spec: { ...raw.spec, price_display: "soon", safe_area: 1 } }).spec.priceDisplay, "always");
  // the CTA moves into the safe area's stack (bottom) and column (end)
  assert.deepEqual(ctaPlace("bottom", "toan-man-hinh", null, safeStack(true, true)).y, safeStack(true, true).cta.y);
  assert.deepEqual(ctaPlace("end", "toan-man-hinh", null, safeStack(true, false)).x, LAYOUT.safe.x);
  assert.deepEqual(ctaPlace("bottom", "toan-man-hinh", null, null), ctaPlace("bottom", "toan-man-hinh", null));
}

// The labels on the page.
const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
for (const label of ["Tự giảm nhạc khi có giọng đọc", "Tiếng gốc của clip", "Màu mẫu Bản tin", "Màu nền", "Màu chữ nổi", ">Màu mặc định<",
  "Nhãn CTA trên video", `placeholder="${CTA_DEFAULT_TEXT}"`, `maxlength="${CTA_MAX_CHARS}"`, `max="${MAX_CLIP_SOUND_PERCENT}"`,
  ...CTA_POSITIONS.map((item) => `<option value="${item.id}"${item.id === "bottom" ? " selected" : ""}>${item.label}</option>`)]) {
  assert.ok(html.includes(label), label);
}

console.log("product sound and look tests passed");
