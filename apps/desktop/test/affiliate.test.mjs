import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  badLinks, firstPicks, HUB_SITES, MAX_REFERENCES, mergeSource, missingNote, parseRead, parseSource, reviewFields, room, savedNote,
  SEARCH_SUFFIXES, searchText, siteKind, SOURCE_LIMIT, sourceSavedNote, VIDEO_HOSTS,
} from "../src/features/affiliate/model.ts";
import { SUFFIXES } from "../src/features/discovery/model.ts";
import { MEDIA_HOSTS } from "../src/features/product/project.ts";

// Nguồn sản phẩm (#1111, #1112): the six tabs, in the host's order, with the labels the owner approved.
const host = readFileSync(new URL("../src-tauri/src/affiliate.rs", import.meta.url), "utf8");
const hostSites = [...host.matchAll(/\("([a-z_0-9]+)", "https:\/\/[^"]+"\)/g)].map((found) => found[1]);
assert.deepEqual(HUB_SITES.map((site) => site.id), hostSites);
assert.deepEqual(HUB_SITES.map((site) => site.label), ["Shopee", "Shopee Affiliate", "TikTok Shop", "TikTok Creator Center", "1688", "Taobao"]);
assert.deepEqual(HUB_SITES.map((site) => siteKind(site.id)), ["product", "product", "product", "product", "source", "source"]);
assert.ok(!/initialization_script|script: Some/.test(host.split("const EMBED")[1].split(";")[0]), "the page gets no script of DubFlow's");
assert.match(host.split("const EMBED")[1].split(";")[0], /drops: true/, "files can be dragged from Explorer onto the page (1688 / Taobao search by image)");
for (const name of ["READ_SCRIPT", "SOURCE_SCRIPT"]) {
  const script = host.split(`pub const ${name}`)[1].split("\"##;")[0];
  for (const forbidden of [".click(", "scrollBy", "scrollTo", "fetch(", "XMLHttpRequest", "sendBeacon", ".submit(", "dispatchEvent", "setInputFiles"]) {
    assert.ok(!script.includes(forbidden), `${name} never uses ${forbidden}`);
  }
  if (name === "READ_SCRIPT") assert.ok(script.includes("input:not([type='password'])"), "password fields are never read");
}
// the image CDN allowlist is the same on both sides
const rust = readFileSync(new URL("../src-tauri/src/product_project.rs", import.meta.url), "utf8");
const rustMedia = /MEDIA_HOSTS: \[&str; \d+\] = \[([^\]]+)\]/.exec(rust)[1].match(/"([^"]+)"/g).map((item) => item.slice(1, -1));
assert.deepEqual([...MEDIA_HOSTS], rustMedia);

// A reading is checked again: platform, links on the allowlists, photos on the CDN allowlist, text lengths.
const reading = {
  platform: "shopee", productUrl: "https://shopee.vn/Noi-i.1.2", name: "N".repeat(300), price: "₫189.000", description: "Mô tả",
  shopName: "Shop", commission: "12%", affiliateLinks: ["https://s.shopee.vn/Ab1", "https://evil.com/x", "javascript:alert(1)"],
  images: ["https://down-vn.img.susercontent.com/file/a", "https://evil.com/b.jpg", "http://cf.shopee.vn/file/c", 5],
  missing: ["Tên shop", 3],
};
const found = parseRead(reading);
assert.equal(found.name.length, 120);
assert.deepEqual(found.affiliateLinks, ["https://s.shopee.vn/Ab1"]);
assert.deepEqual(found.images, ["https://down-vn.img.susercontent.com/file/a"]);
assert.deepEqual(found.missing, ["Tên shop"]);
assert.equal(parseRead({ ...reading, productUrl: "https://evil.com/" }).productUrl, "", "a product link off the allowlist is dropped");
assert.equal(parseRead({ ...reading, platform: "lazada" }), null);
assert.equal(parseRead(null), null);

// The review starts from what was read, else from what the Bán hàng page already has.
const page = { name: "Tên cũ", price: "", shopName: "Shop cũ", commission: "10%", productUrl: "", affiliateLink: "https://shope.ee/Old" };
const values = reviewFields({ ...found, name: "", shopName: "", commission: "12%", affiliateLinks: [] }, page);
assert.deepEqual(values, {
  platform: "shopee", name: "Tên cũ", price: "₫189.000", description: "Mô tả", shopName: "Shop cũ", commission: "12%",
  productUrl: "https://shopee.vn/Noi-i.1.2", affiliateLink: "https://shope.ee/Old",
});
assert.deepEqual(badLinks(values), []);
assert.equal(badLinks({ productUrl: "https://evil.com/x", affiliateLink: "http://s.shopee.vn/x" }).length, 2);
assert.match(missingNote({ ...found, missing: ["Hoa hồng", "Link affiliate"] }), /Trang chưa hiện: Hoa hồng, Link affiliate\..*Dán link Affiliate từ Clipboard/);
assert.match(missingNote({ ...found, missing: [] }), /Đã đọc đủ/);

// The description joins "Mô tả sản phẩm" once, within its limit.
assert.equal(mergeSource("", "Mới"), "Mới");
assert.equal(mergeSource("Cũ", "Mới"), "Cũ\n\nMới");
assert.equal(mergeSource("Cũ\n\nMới", "Mới"), "Cũ\n\nMới", "the same description is not added twice");
assert.equal(mergeSource("x".repeat(SOURCE_LIMIT), "Mới").length, SOURCE_LIMIT);

// Photos: at most 10 reference photos per project; the first three are ticked when there is room.
assert.equal(MAX_REFERENCES, 10);
assert.equal(room(8), 2);
assert.equal(room(12), 0);
assert.deepEqual([...firstPicks(["a", "b", "c", "d"], 0)], ["a", "b", "c"]);
assert.deepEqual([...firstPicks(["a", "b", "c", "d"], 9)], ["a"]);
assert.deepEqual([...firstPicks(["a"], 10)], []);
assert.equal(savedNote("Bình", 2, [{ error: "Máy chủ ảnh từ chối (HTTP 403)" }], 3),
  "Đã lưu “Bình” vào dự án. Đã thêm 2 ảnh mẫu. 1 ảnh không tải được: Máy chủ ảnh từ chối (HTTP 403)");
assert.equal(savedNote("", 0, [], 0), "Đã lưu “sản phẩm” vào dự án.");

// 1688 / Taobao (#1112): titles with Chinese only, links on the allowlists, at most 10 keywords and 5 videos.
const footageHost = readFileSync(new URL("../src-tauri/src/product_footage.rs", import.meta.url), "utf8");
const rustVideo = /VIDEO_HOSTS: \[&str; \d+\] = \[([^\]]+)\]/.exec(footageHost)[1].match(/"([^"]+)"/g).map((item) => item.slice(1, -1));
assert.deepEqual([...VIDEO_HOSTS], rustVideo);
const sourceRead = parseSource({
  platform: "1688", pageUrl: "https://detail.1688.com/offer/1.html",
  keywords: ["空气炸锅家用5L", "Air fryer", 7, "无油 炸锅".repeat(40), ...Array(12).fill("锅")],
  videos: ["https://cloud.video.taobao.com/play/u/1/p/1/e/6/t/1/1.mp4", "https://img.alicdn.com/v.mp4", "https://evil.com/v.mp4",
    "http://cloud.video.taobao.com/x.mp4", "https://v16.tiktokcdn.com/x.mp4", ...Array(6).fill("https://img.alicdn.com/w.mp4")],
});
assert.equal(sourceRead.keywords[0], "空气炸锅家用5L");
assert.ok(!sourceRead.keywords.includes("Air fryer"), "a title with no Chinese is not a keyword");
assert.equal(sourceRead.keywords[1].length, 100);
assert.equal(sourceRead.keywords.length, 10);
assert.deepEqual(sourceRead.videos.slice(0, 2), ["https://cloud.video.taobao.com/play/u/1/p/1/e/6/t/1/1.mp4", "https://img.alicdn.com/v.mp4"]);
assert.equal(sourceRead.videos.length, 5);
assert.equal(parseSource({ platform: "taobao", pageUrl: "https://evil.com/", keywords: [], videos: [] }).pageUrl, "");
assert.equal(parseSource({ platform: "shopee" }), null);
// The Khám phá search: the title's first 30 characters and one of the owner's suffixes, which Khám phá knows.
assert.deepEqual([...SEARCH_SUFFIXES], ["空镜", "无字幕", "4K 超清"]);
for (const suffix of SEARCH_SUFFIXES) assert.ok(SUFFIXES.some((item) => item.zh === suffix), suffix);
assert.equal(searchText("  空气炸锅   家用 ", "空镜"), "空气炸锅 家用 空镜");
assert.equal(searchText("锅".repeat(40), "4K 超清"), `${"锅".repeat(30)} 4K 超清`);
assert.equal(sourceSavedNote(2, 1, [{ error: "Máy chủ video từ chối (HTTP 403)" }], 2),
  "Đã lưu 2 từ khóa tiếng Trung vào dự án. Đã thêm 1 video vào footage của dự án (cần kiểm định khớp mẫu trước khi dựng). 1 video không tải được: Máy chủ video từ chối (HTTP 403)");
assert.equal(sourceSavedNote(0, 0, [], 0), "Chưa chọn từ khóa hay video nào.");

// The dialog's labels are the ones the owner approved.
const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
for (const label of [">Lưu sản phẩm vào dự án<", ">Dán link Affiliate từ Clipboard<", ">Nguồn sản phẩm…<", ">Lưu vào dự án<",
  ">Lấy từ khóa &amp; video từ trang<", ">Mở thư mục ảnh mẫu<", ">Tìm nguồn gốc bằng ảnh<", ">Tìm trên Khám phá<", ">Gắn vào SKU đang mở<"]) {
  assert.ok(html.includes(label), label);
}
const toolbar = html.split('id="affiliate-sites"')[1].split("</div>\n        </div>")[0];
assert.ok(toolbar.indexOf("affiliate-paste") < toolbar.indexOf("affiliate-save"), "the clipboard button sits next to “Lưu sản phẩm vào dự án”");
const results = html.split('id="result-bar"')[1].split("</div>")[0];
assert.ok(results.indexOf('id="discover-attach"') >= 0 && results.indexOf('id="discover-attach"') < results.indexOf('id="discover-add"'),
  "“Gắn vào SKU đang mở” sits next to “Thêm vào Hàng đợi”");

console.log("affiliate hub tests passed");
