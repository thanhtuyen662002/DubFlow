import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  badLinks, CANDIDATE_SORTS, CANDIDATE_STATUSES, candidateFacts, candidateQuery, candidatesCount, firstPicks, HUB_SITES, MAX_REFERENCES,
  mergeSource, missingNote, parseCandidate, parseCandidatePage, parseRead, parseScan, parseSource, reviewFields, room, savedNote, scanNote,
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
// #1133: LIST_SCRIPT ("Quét danh sách trên trang") reads only, like the two scripts before it.
for (const name of ["READ_SCRIPT", "SOURCE_SCRIPT", "LIST_SCRIPT"]) {
  const script = host.split(`pub const ${name}`)[1].split("\"##;")[0];
  assert.ok(script.length > 200, `${name} is found`);
  for (const forbidden of [".click(", "scrollBy", "scrollTo", "fetch(", "XMLHttpRequest", "sendBeacon", ".submit(", "dispatchEvent", "setInputFiles"]) {
    assert.ok(!script.includes(forbidden), `${name} never uses ${forbidden}`);
  }
  if (name === "READ_SCRIPT") assert.ok(script.includes("input:not([type='password'])"), "password fields are never read");
  if (name === "LIST_SCRIPT") {
    for (const forbidden of ["scrollIntoView", "WebSocket", "localStorage", "document.cookie", ".focus(", "window.open", "innerHTML ="]) {
      assert.ok(!script.includes(forbidden), `LIST_SCRIPT never uses ${forbidden}`);
    }
  }
}
// LIST_SCRIPT runs only from the button's command, after the page's address is checked against the allowlist.
const listScan = host.split("async fn affiliate_list_scan")[1].split("\n}\n")[0];
assert.ok(listScan.includes("LIST_SCRIPT") && listScan.includes("readable(&"), "the scan checks the page before each run");
const runs = host.split("#[cfg(test)]")[0].split("\n").filter((line) => line.includes("LIST_SCRIPT") && !/^\s*\/\/[\/!]/.test(line));
assert.equal(runs.length, 2, "LIST_SCRIPT is defined once and run only by affiliate_list_scan");
assert.ok(runs[0].startsWith("pub const LIST_SCRIPT") && listScan.includes(runs[1].trim()));
const main = readFileSync(new URL("../src-tauri/src/main.rs", import.meta.url), "utf8");
for (const command of ["affiliate::affiliate_list_scan", "affiliate::affiliate_view_go", "affiliate_candidates::affiliate_candidates_list",
  "affiliate_candidates::affiliate_candidates_mark", "affiliate_candidates::affiliate_candidates_clear"]) {
  assert.ok(main.includes(command), command);
}
const store = readFileSync(new URL("../src-tauri/src/affiliate_candidates.rs", import.meta.url), "utf8");
assert.deepEqual(CANDIDATE_STATUSES.map((status) => status.id),
  /const STATUSES: \[&str; \d+\] = \[([^\]]+)\]/.exec(store)[1].match(/"([^"]+)"/g).map((item) => item.slice(1, -1)));
assert.deepEqual(CANDIDATE_SORTS.map((sort) => sort.id).sort(),
  /const SORTS: \[&str; \d+\] = \[([^\]]+)\]/.exec(store)[1].match(/"([^"]+)"/g).map((item) => item.slice(1, -1)).sort());
assert.ok(!/cookie|api_key|token/i.test(store.split("struct Candidate")[1].split("}")[0]), "a stored product keeps no cookie, key or token");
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

// Kho ứng viên (#1133): every listed product is checked again on this side.
const row = {
  key: "shopee:456", platform: "shopee", title: "<img src=x onerror=alert(1)> Bình giữ nhiệt", price_text: "₫189.000", price_vnd: 189000,
  commission_rate_text: "12%", commission_rate_pct: 12, commission_amount_text: "₫22.680", sold_text: "Đã bán 1,2k", rating_text: "4.9",
  shop_name: "Gia Dụng Xanh", product_url: "https://shopee.vn/Binh-i.123.456", image_url: "https://down-vn.img.susercontent.com/file/a",
  scanned_at: 1764800000000, status: "shortlisted", note_vi: "Ghi chú", project_dir: "D:\\Projects\\binh",
};
const candidate = parseCandidate(row);
assert.equal(candidate.title, row.title, "titles stay text (the dialog sets textContent, never HTML)");
assert.equal(candidate.status, "shortlisted");
assert.equal(candidate.ratePct, 12);
assert.equal(parseCandidate({ ...row, product_url: "https://evil.com/x" }), null, "a product link off the allowlist is dropped");
assert.equal(parseCandidate({ ...row, product_url: "javascript:alert(1)" }), null);
assert.equal(parseCandidate({ ...row, platform: "lazada" }), null);
assert.equal(parseCandidate({ ...row, image_url: "https://evil.com/a.jpg" }).imageUrl, "", "photos only from the CDN allowlist");
assert.equal(parseCandidate({ ...row, status: "deleted" }).status, "new");
assert.equal(parseCandidate({ ...row, commission_rate_pct: 400, price_vnd: -1 }).ratePct, null);
assert.equal(parseCandidate({ ...row, commission_rate_pct: 400, price_vnd: -1 }).priceVnd, null);
assert.equal(candidateFacts(candidate), "₫189.000 · Hoa hồng 12% (₫22.680) · Đã bán 1,2k · ★ 4.9 · Gia Dụng Xanh · Shopee");
assert.equal(candidateFacts({ ...candidate, priceText: "", rateText: "", amountText: "", soldText: "", ratingText: "", shopName: "", platform: "tiktok_shop" }),
  "Chưa rõ giá · TikTok Shop");
const listed = parseCandidatePage({ total_count: 300, filtered_count: 120, offset: 50, limit: 50, has_more: true, skipped: 2,
  items: [row, { ...row, product_url: "https://evil.com/" }, null] });
assert.deepEqual([listed.totalCount, listed.filteredCount, listed.offset, listed.hasMore, listed.skipped, listed.items.length], [300, 120, 50, true, 2, 1]);
assert.deepEqual(parseCandidatePage(null), { totalCount: 0, filteredCount: 0, offset: 0, hasMore: false, skipped: 0, items: [] });
assert.deepEqual(candidateQuery({ platform: "tiktok_shop", status: "shortlisted", minRate: "7,5", keyword: "  quạt   mini ", sort: "commission_desc" }, 100), {
  platform: "tiktok_shop", status: "shortlisted", min_commission_pct: 7.5, keyword: "quạt mini", sort_by: "commission_desc", offset: 100, limit: 50,
});
assert.deepEqual(candidateQuery({ platform: "lazada", status: "x", minRate: "abc", keyword: "", sort: "random" }, -3), {
  platform: "all", status: "all", min_commission_pct: 0, keyword: "", sort_by: "scanned_desc", offset: 0, limit: 50,
});
assert.equal(candidateQuery({ platform: "all", status: "all", minRate: "500", keyword: "", sort: "" }, 0).min_commission_pct, 100);
// No limit on the store: totals are whatever the host counts.
const scan = parseScan({ pageTotal: 2400, added: 1800, updated: 600, total: 12500, dropped: 0, remaining: 0 });
assert.equal(scanNote(scan), "Đã quét thêm +1800 sản phẩm mới (cập nhật 600) · Tổng 12500 sản phẩm trong kho");
assert.equal(scanNote({ ...scan, dropped: 3, remaining: 40 }),
  "Đã quét thêm +1800 sản phẩm mới (cập nhật 600) · Tổng 12500 sản phẩm trong kho · bỏ qua 3 thẻ không phải trang sản phẩm Shopee / TikTok Shop · còn 40 thẻ chưa đọc: bấm quét lại để đọc tiếp");
assert.equal(parseScan("x"), null);
assert.deepEqual(parseScan({ added: -1, total: "9" }), { pageTotal: 0, added: 0, updated: 0, total: 0, dropped: 0, remaining: 0 });
assert.match(candidatesCount({ totalCount: 0, filteredCount: 0 }, 0), /Kho đang trống/);
assert.equal(candidatesCount({ totalCount: 300, filteredCount: 300 }, 50), "300 sản phẩm · đang hiện 50");
assert.equal(candidatesCount({ totalCount: 300, filteredCount: 120 }, 50), "120/300 sản phẩm khớp bộ lọc · đang hiện 50");

// The dialog's labels are the ones the owner approved.
const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
for (const label of [">Lưu sản phẩm vào dự án<", ">Dán link Affiliate từ Clipboard<", ">Nguồn sản phẩm…<", ">Lưu vào dự án<",
  ">Lấy từ khóa &amp; video từ trang<", ">Mở thư mục ảnh mẫu<", ">Tìm nguồn gốc bằng ảnh<", ">Tìm trên Khám phá<", ">Gắn vào SKU đang mở<",
  ">Quét danh sách trên trang<", ">Kho ứng viên<", ">Xóa toàn bộ kho ứng viên<"]) {
  assert.ok(html.includes(label), label);
}
const toolbar = html.split('id="affiliate-sites"')[1].split("</div>\n        </div>")[0];
assert.ok(toolbar.indexOf("affiliate-paste") < toolbar.indexOf("affiliate-save"), "the clipboard button sits next to “Lưu sản phẩm vào dự án”");
assert.ok(toolbar.indexOf("affiliate-save") >= 0 && toolbar.indexOf("affiliate-save") < toolbar.indexOf('id="affiliate-scan"')
  && toolbar.indexOf('id="affiliate-scan"') < toolbar.indexOf('id="affiliate-candidates-open"'), "“Quét danh sách trên trang” sits next to “Lưu sản phẩm vào dự án”");
// Kho ứng viên is cleared only by the button in the app, behind a confirmation; its rows are built from text.
const view = readFileSync(new URL("../src/features/affiliate/view.ts", import.meta.url), "utf8");
assert.ok(!/innerHTML|insertAdjacentHTML|outerHTML/.test(view), "the dialog never writes HTML");
const clearing = view.split('clearButton.addEventListener("click"')[1].split('$("#affiliate-candidates-back")')[0];
assert.ok(clearing.indexOf("confirmDialog") >= 0 && clearing.indexOf("if (!sure) return;") > clearing.indexOf("confirmDialog")
  && clearing.indexOf("if (!sure) return;") < clearing.indexOf("affiliate_candidates_clear"), "the store is cleared only after “Xóa toàn bộ” is confirmed");
assert.equal(view.split("affiliate_candidates_clear").length - 1, 1, "nothing else clears Kho ứng viên");
const results = html.split('id="result-bar"')[1].split("</div>")[0];
assert.ok(results.indexOf('id="discover-attach"') >= 0 && results.indexOf('id="discover-attach"') < results.indexOf('id="discover-add"'),
  "“Gắn vào SKU đang mở” sits next to “Thêm vào Hàng đợi”");

console.log("affiliate hub tests passed");
