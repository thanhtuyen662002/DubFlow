import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  badLinks, firstPicks, HUB_SITES, MAX_REFERENCES, mergeSource, missingNote, parseRead, reviewFields, room, savedNote, SOURCE_LIMIT,
} from "../src/features/affiliate/model.ts";
import { MEDIA_HOSTS } from "../src/features/product/project.ts";

// Nguồn sản phẩm (#1111): the four tabs, in the host's order, with the labels the owner approved.
const host = readFileSync(new URL("../src-tauri/src/affiliate.rs", import.meta.url), "utf8");
const hostSites = [...host.matchAll(/\("([a-z_]+)", "https:\/\/[^"]+"\)/g)].map((found) => found[1]);
assert.deepEqual(HUB_SITES.map((site) => site.id), hostSites);
assert.deepEqual(HUB_SITES.map((site) => site.label), ["Shopee", "Shopee Affiliate", "TikTok Shop", "TikTok Creator Center"]);
assert.ok(!/initialization_script|script: Some/.test(host.split("const EMBED")[1].split(";")[0]), "the page gets no script of DubFlow's");
for (const forbidden of [".click(", "scrollBy", "scrollTo", "fetch(", "XMLHttpRequest", "sendBeacon", "type='password']):not"]) {
  const script = host.split("pub const READ_SCRIPT")[1].split("\"##;")[0];
  if (forbidden.endsWith(":not")) assert.ok(script.includes("input:not([type='password'])"), "password fields are never read");
  else assert.ok(!script.includes(forbidden), `the reading script never uses ${forbidden}`);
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

// The dialog's labels are the ones the owner approved.
const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
for (const label of [">Lưu sản phẩm vào dự án<", ">Dán link Affiliate từ Clipboard<", ">Nguồn sản phẩm…<", ">Lưu vào dự án<"]) {
  assert.ok(html.includes(label), label);
}
const toolbar = html.split('id="affiliate-sites"')[1].split("</div>\n        </div>")[0];
assert.ok(toolbar.indexOf("affiliate-paste") < toolbar.indexOf("affiliate-save"), "the clipboard button sits next to “Lưu sản phẩm vào dự án”");

console.log("affiliate hub tests passed");
