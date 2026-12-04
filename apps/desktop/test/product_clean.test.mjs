import assert from "node:assert/strict";
import { CLEAN_MODES, cleanHint, cleanRequest, CROP_ZOOM, isCleanMode } from "../src/features/product/clean.ts";
import { DEFAULT_COVER_STYLE } from "../src/features/edit/cover.ts";

// "Làm sạch hình" (#1110): the three options, what the render request carries, the line under the select.
assert.deepEqual(CLEAN_MODES.map((mode) => mode.label), ["Tắt", "Tự động che chữ & logo", "Cắt khung sạch"]);
assert.ok(isCleanMode("crop") && !isCleanMode("blur") && !isCleanMode(undefined));
assert.equal(CROP_ZOOM, 1.3, "clean.py ZMAX");

const media = [
  { path: "C:\\a\\clip.mp4", video: true },
  { path: "C:\\a\\left-out.jpg", video: false, clean: true },
  { path: "C:\\a\\photo.JPG", video: true, clean: true },
  { path: "C:\\a\\plain.png", video: true },
  { path: "C:\\a\\clip2.mov", video: true, clean: true },
];
assert.equal(cleanRequest("off", "ban-tin", media, DEFAULT_COVER_STYLE), null, "off sends nothing");
assert.equal(cleanRequest("cover", "chi-chu", media, DEFAULT_COVER_STYLE), null, "Chỉ chữ shows no footage");
// the photo's place among the visuals sent (ticked items only); a clip's own flag means nothing
assert.deepEqual(cleanRequest("crop", "toan-man-hinh", media, DEFAULT_COVER_STYLE), { mode: "crop", coverStyle: DEFAULT_COVER_STYLE, photos: [1] });

assert.match(cleanHint("off", "ban-tin", DEFAULT_COVER_STYLE), /không dò chữ/);
assert.match(cleanHint("cover", "ban-tin", DEFAULT_COVER_STYLE), /kéo dãn mép/);
assert.match(cleanHint("crop", "toan-man-hinh", { ...DEFAULT_COVER_STYLE, mode: "color" }), /khung 9:16 .*1,3 lần.*khối màu/);
assert.match(cleanHint("crop", "ban-tin", DEFAULT_COVER_STYLE), /1080×1200/);

console.log("product clean tests passed");
