import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  badLinks, CANDIDATE_BADGES, CANDIDATE_SORTS, CANDIDATE_STATUSES, candidateFacts, candidateQuery, candidatesCount, clearedFields, firstPicks,
  HUB_PAGE_KEYS, HUB_SITES, hubValues, MAX_REFERENCES, mergeSource, missingNote, parseCandidate, parseCandidatePage, parseRead, parseScan,
  parseSource, readFacts, reviewFields, room, savedNote, scanNote, SEARCH_SUFFIXES, searchText, siteKind, SOURCE_LIMIT, sourceSavedNote,
  VIDEO_HOSTS, SHOPEE_VIDEO_HOSTS, SHORT_LINK_HOSTS, NOT_A_HUB_PAGE, pageSite, shopeeIds, otherShopeePage, firstVideoPicks, FIRST_REVIEWS,
  REVIEWS_HEADING, reviewLine, mergeReviews, savedReviews, extrasNote,
  AGENT_NEW_KEYS, AGENT_SCAN_CLOSED, agentPageSite, agentScanReport, parseAgentHubRequests, sitePlatform,
} from "../src/features/affiliate/model.ts";
import { MAX_REVIEW_CHARS } from "../src/features/product/ai.ts";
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
    // #1137: cards are grouped by one shop's listing (shop + item id, else the link), never by their title.
    const keyOf = script.split("const keyOf")[1].split("const shown")[0].replace(/\/\/[^\n]*/g, "");
    assert.ok(!/title|innerText|textContent/.test(keyOf), "a product's key never comes from its text");
    assert.ok(script.includes("groups.has(key)") && !/groups\.(has|set)\(title/.test(script));
  }
  if (name === "READ_SCRIPT") assert.ok(/mạng xã hội\|social media/.test(script) && script.includes("estCommission"), "the commission detail page is read");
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
assert.deepEqual(CANDIDATE_SORTS.map((sort) => sort.id),
  /const SORTS: \[&str; \d+\] = \[([^\]]+)\]/.exec(store)[1].match(/"([^"]+)"/g).map((item) => item.slice(1, -1)));
assert.equal(CANDIDATE_SORTS[0].id, "est_commission_desc", "the largest commission per order first, as MCP lists it");
assert.deepEqual(CANDIDATE_BADGES.map((badge) => badge.id),
  /const BADGES: \[&str; \d+\] = \[([^\]]+)\]/.exec(store)[1].match(/"([^"]+)"/g).map((item) => item.slice(1, -1)));
assert.ok(!/cookie|api_key|token/i.test(store.split("struct Candidate")[1].split("}")[0]), "a stored product keeps no cookie, key or token");
// the image CDN allowlist is the same on both sides
const rust = readFileSync(new URL("../src-tauri/src/product_project.rs", import.meta.url), "utf8");
const rustMedia = /MEDIA_HOSTS: \[&str; \d+\] = \[([^\]]+)\]/.exec(rust)[1].match(/"([^"]+)"/g).map((item) => item.slice(1, -1));
assert.deepEqual([...MEDIA_HOSTS], rustMedia);

// A reading is checked again: platform, links on the allowlists, photos on the CDN allowlist, text lengths.
const reading = {
  platform: "shopee", productUrl: "https://shopee.vn/Noi-i.1.2", name: "N".repeat(300), price: "₫189.000", description: "Mô tả",
  shopName: "Shop", commission: "12%", rating: "4.9", sold: "Đã bán 10k+", estCommission: "₫41.905".repeat(20),
  affiliateLinks: ["https://s.shopee.vn/Ab1", "https://evil.com/x", "javascript:alert(1)"],
  images: ["https://down-vn.img.susercontent.com/file/a", "https://evil.com/b.jpg", "http://cf.shopee.vn/file/c", 5],
  missing: ["Tên shop", 3],
};
const found = parseRead(reading);
assert.equal(found.name.length, 120);
assert.deepEqual(found.affiliateLinks, ["https://s.shopee.vn/Ab1"]);
assert.deepEqual(found.images, ["https://down-vn.img.susercontent.com/file/a"]);
assert.deepEqual(found.missing, ["Tên shop"]);
assert.equal(found.estCommission.length, 60);
assert.equal(readFacts({ ...found, estCommission: "₫41.905" }), "Trang hiện: Hoa hồng 12% · ước tính ₫41.905/đơn · ★ 4.9 · Đã bán 10k+.");
assert.equal(readFacts({ ...found, commission: "", rating: "", sold: "", estCommission: "" }), "");
assert.deepEqual([parseRead({ ...reading, rating: 5 }).rating, parseRead({ ...reading, sold: null }).sold], ["", ""]);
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

// #1137: saving never writes an empty value over a field the page already has (a shopee.vn page shows no commission,
// so the rate read on Shopee Affiliate, the affiliate link and the shop stay); only a field the user empties by hand in
// the review is emptied. The SKU is not a field of the review: it is never touched.
assert.deepEqual([...HUB_PAGE_KEYS], ["name", "price", "shopName", "commission", "productUrl", "affiliateLink"]);
const before = { name: "Máy xay", price: "₫299.000", shopName: "Shop A", commission: "14,5%",
  productUrl: "https://affiliate.shopee.vn/offer/product_offer/4567", affiliateLink: "https://s.shopee.vn/Ab1" };
const shopeePage = { platform: "shopee", name: "Máy xay mới", price: "₫279.000", shopName: "", commission: "", description: "",
  productUrl: "https://shopee.vn/May-xay-i.1.4567", affiliateLink: "" };
assert.deepEqual(hubValues(before, shopeePage), { ...before, name: "Máy xay mới", price: "₫279.000", productUrl: "https://shopee.vn/May-xay-i.1.4567" });
assert.deepEqual(hubValues(before, { commission: "  ", affiliateLink: "" }), before, "blank values change nothing");
assert.deepEqual(hubValues(before, { commission: "" }, ["commission"]), { ...before, commission: "" }, "a field emptied by hand is emptied");
assert.deepEqual(hubValues(before, { commission: " 12% " }, ["commission"]), { ...before, commission: "12%" });
const shown = reviewFields({ ...found, commission: "", shopName: "", affiliateLinks: [] }, before);
assert.equal(shown.commission, "14,5%", "the review shows the rate the page already has");
assert.deepEqual(clearedFields(shown, shown), []);
assert.deepEqual(clearedFields(shown, { ...shown, commission: " ", shopName: "" }), ["shopName", "commission"]);
assert.deepEqual(clearedFields({ name: "", commission: "" }, { name: "", commission: "" }), [], "a field shown empty was not cleared");
const productView = readFileSync(new URL("../src/features/product/view.ts", import.meta.url), "utf8").replace(/\r\n/g, "\n");
const putHub = productView.split("function putHub")[1].split("\n  }\n")[0];
assert.ok(putHub.includes("hubValues(now, fields, cleared)") && !/value = ""/.test(putHub), "Bán hàng saves through hubValues only");
assert.ok(!putHub.includes("#product-sku"), "the SKU is never written by the dialog");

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
  candidate_key: "shopee:456", platform: "shopee", shop_id: "123", item_id: "456", title: "<img src=x onerror=alert(1)> Bình giữ nhiệt",
  price_text: "₫189.000", price_vnd: 189000, commission_rate_text: "12%", commission_rate_pct: 12, commission_amount_text: "₫22.680",
  est_commission_vnd: 22680, is_xtra: false, shop_badge: "normal", sold_text: "Đã bán 1,2k", sold_count: 1200, rating_text: "4.9",
  shop_name: "Gia Dụng Xanh", product_url: "https://shopee.vn/Binh-i.123.456", image_url: "https://down-vn.img.susercontent.com/file/a",
  scanned_at: 1764800000000, status: "shortlisted", note_vi: "Ghi chú", project_dir: "D:\\Projects\\binh",
};
const candidate = parseCandidate(row);
assert.equal(candidate.title, row.title, "titles stay text (the dialog sets textContent, never HTML)");
assert.equal(candidate.status, "shortlisted");
assert.equal(candidate.ratePct, 12);
assert.deepEqual([candidate.candidateKey, candidate.shopId, candidate.itemId, candidate.estVnd, candidate.soldCount, candidate.isXtra, candidate.badge],
  ["shopee:456", "123", "456", 22680, 1200, false, "normal"]);
assert.equal(parseCandidate({ ...row, candidate_key: "" }), null);
assert.equal(parseCandidate({ ...row, key: "shopee:456", candidate_key: undefined }), null, "a row of the old shape is not listed");
assert.deepEqual([parseCandidate({ ...row, shop_badge: "vip", is_xtra: "yes", shop_id: "12a" }).badge, parseCandidate({ ...row, is_xtra: "yes" }).isXtra,
  parseCandidate({ ...row, shop_id: "12a" }).shopId], ["normal", false, ""]);
assert.equal(parseCandidate({ ...row, product_url: "https://evil.com/x" }), null, "a product link off the allowlist is dropped");
assert.equal(parseCandidate({ ...row, product_url: "javascript:alert(1)" }), null);
assert.equal(parseCandidate({ ...row, platform: "lazada" }), null);
assert.equal(parseCandidate({ ...row, image_url: "https://evil.com/a.jpg" }).imageUrl, "", "photos only from the CDN allowlist");
assert.equal(parseCandidate({ ...row, status: "deleted" }).status, "new");
assert.equal(parseCandidate({ ...row, commission_rate_pct: 400, price_vnd: -1 }).ratePct, null);
assert.equal(parseCandidate({ ...row, commission_rate_pct: 400, price_vnd: -1 }).priceVnd, null);
assert.equal(candidateFacts(candidate), "₫189.000 · Hoa hồng 12% (₫22.680/đơn) · Đã bán 1,2k · ★ 4.9 · Gia Dụng Xanh · Shopee");
assert.equal(candidateFacts({ ...candidate, amountText: "", isXtra: true, badge: "mall" }),
  "₫189.000 · Hoa hồng 12% (~₫22.680/đơn) · XTRA · Shopee Mall · Đã bán 1,2k · ★ 4.9 · Gia Dụng Xanh · Shopee");
assert.equal(candidateFacts({ ...candidate, priceText: "", rateText: "", amountText: "", estVnd: null, soldText: "", ratingText: "", shopName: "", platform: "tiktok_shop" }),
  "Chưa rõ giá · TikTok Shop");
const listed = parseCandidatePage({ total_count: 300, filtered_count: 120, offset: 50, limit: 50, has_more: true, skipped: 2,
  items: [row, { ...row, product_url: "https://evil.com/" }, null] });
assert.deepEqual([listed.totalCount, listed.filteredCount, listed.offset, listed.hasMore, listed.skipped, listed.items.length], [300, 120, 50, true, 2, 1]);
assert.deepEqual(parseCandidatePage(null), { totalCount: 0, filteredCount: 0, offset: 0, hasMore: false, skipped: 0, items: [] });
assert.deepEqual(candidateQuery({ platform: "tiktok_shop", status: "shortlisted", minRate: "7,5", badge: "preferred_plus", xtra: true,
  keyword: "  quạt   mini ", sort: "sold_desc" }, 100), {
  platform: "tiktok_shop", status: "shortlisted", min_commission_pct: 7.5, shop_badge: "preferred_plus", is_xtra: true, keyword: "quạt mini",
  sort_by: "sold_desc", offset: 100, limit: 50,
});
assert.deepEqual(candidateQuery({ platform: "lazada", status: "x", minRate: "abc", badge: "vip", xtra: false, keyword: "", sort: "random" }, -3), {
  platform: "all", status: "all", min_commission_pct: 0, shop_badge: "all", keyword: "", sort_by: "est_commission_desc", offset: 0, limit: 50,
});
assert.equal(candidateQuery({ platform: "all", status: "all", minRate: "500", badge: "all", xtra: false, keyword: "", sort: "" }, 0).min_commission_pct, 100);
// No limit on the store: totals are whatever the host counts.
const scan = parseScan({ pageTotal: 2400, added: 1800, updated: 600, total: 12500, dropped: 0, remaining: 0 });
assert.equal(scanNote(scan), "Đã quét thêm +1800 sản phẩm mới (cập nhật 600) · Tổng 12500 sản phẩm trong kho");
assert.equal(scanNote({ ...scan, dropped: 3, remaining: 40 }),
  "Đã quét thêm +1800 sản phẩm mới (cập nhật 600) · Tổng 12500 sản phẩm trong kho · bỏ qua 3 thẻ không phải trang sản phẩm Shopee / TikTok Shop · còn 40 thẻ chưa đọc: bấm quét lại để đọc tiếp");
assert.equal(parseScan("x"), null);
assert.deepEqual(parseScan({ added: -1, total: "9" }), { pageTotal: 0, added: 0, updated: 0, total: 0, dropped: 0, remaining: 0, url: "", platform: "", newKeys: [] });

// #1303: an agent's Nguồn sản phẩm requests (MCP open_affiliate_source / scan_affiliate_page / get_affiliate_source_state).
const agentRequests = parseAgentHubRequests([
  { kind: "affiliate_open", id: "mcp-20261213-100000-00000001", url: "https://shopee.vn/search?keyword=n%E1%BB%93i" },
  { kind: "affiliate_scan", id: "mcp-20261213-100000-00000002", url: "https://evil.com/" },
  { kind: "affiliate_state", id: "mcp-20261213-100000-00000003" },
  { kind: "affiliate_open", id: "mcp-20261213-100000-00000004", url: "https://www.1688.com/" },
  { kind: "affiliate_open", id: "mcp-20261213-100000-00000005", url: "https://s.shopee.vn/AbC" },
  { kind: "affiliate_open", id: "mcp-20261213-100000-00000006" },
  { kind: "affiliate_scan", id: "../x" },
  { kind: "voice_credits", id: "mcp-20261213-100000-00000007" },
  null,
]);
assert.deepEqual(agentRequests, [
  { id: "mcp-20261213-100000-00000001", kind: "open", url: "https://shopee.vn/search?keyword=n%E1%BB%93i" },
  { id: "mcp-20261213-100000-00000002", kind: "scan", url: "" },
  { id: "mcp-20261213-100000-00000003", kind: "state", url: "" },
]);
assert.deepEqual(parseAgentHubRequests("x"), []);
assert.equal(agentPageSite("https://affiliate.tiktok.com/connection/product"), "tiktok_creator");
assert.equal(agentPageSite("https://item.taobao.com/item.htm?id=1"), null, "an agent never opens 1688 / Taobao");
assert.deepEqual(["shopee", "shopee_affiliate", "tiktok_shop", "tiktok_creator", "1688"].map(sitePlatform), ["shopee", "shopee", "tiktok_shop", "tiktok_shop", ""]);
const agentScan = parseScan({ url: "https://shopee.vn/search?keyword=noi", platform: "shopee", newKeys: ["shopee:1", 5, "", "shopee:2"],
  pageTotal: 60, added: 2, updated: 57, total: 300, dropped: 1, remaining: 0 });
assert.deepEqual(agentScan.newKeys, ["shopee:1", "shopee:2"]);
assert.deepEqual(agentScanReport(agentScan), {
  state: "ANSWERED", message: scanNote(agentScan), url: "https://shopee.vn/search?keyword=noi", platform: "shopee", page_total: 60, added: 2,
  updated: 57, dropped: 1, remaining: 0, total: 300, new_keys: ["shopee:1", "shopee:2"], new_keys_more: 0,
});
const many = agentScanReport({ ...agentScan, newKeys: Array.from({ length: 450 }, (_, index) => `shopee:${100000000000 + index}`) });
assert.equal(many.new_keys.length, AGENT_NEW_KEYS);
assert.equal(many.new_keys_more, 250);
assert.ok(JSON.stringify(many).length < 16 * 1024, "the answer fits inbox.rs MAX_REPORT_BYTES");
assert.match(AGENT_SCAN_CLOSED, /cuộn/, "a closed dialog tells the user to open the page and scroll");
// the inbox kinds are the host's, and the agent's scan is the button's own (no scroll, click or fetch of its own)
const inboxHost = readFileSync(new URL("../src-tauri/src/inbox.rs", import.meta.url), "utf8");
for (const kind of ["affiliate_open", "affiliate_scan", "affiliate_state"]) assert.ok(inboxHost.includes(`Some("${kind}")`), kind);
const hubView = readFileSync(new URL("../src/features/affiliate/view.ts", import.meta.url), "utf8");
const agentPart = hubView.split("// ---- An agent's requests (#1303")[1].split("const platformFilter")[0];
assert.ok(agentPart.includes("runScan(true)") && !/scroll|click\(|fetch\(|affiliate_view_go|eval/.test(agentPart.replace(/\/\/[^\n]*/g, "")),
  "an agent's request scans with the button's scan and never scrolls, clicks or fetches");
assert.match(candidatesCount({ totalCount: 0, filteredCount: 0 }, 0), /Kho đang trống/);
assert.equal(candidatesCount({ totalCount: 300, filteredCount: 300 }, 50), "300 sản phẩm · đang hiện 50");
assert.equal(candidatesCount({ totalCount: 300, filteredCount: 120 }, 50), "120/300 sản phẩm khớp bộ lọc · đang hiện 50");

// The dialog's labels are the ones the owner approved.
const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
for (const label of [">Lưu sản phẩm vào dự án<", ">Dán link Affiliate từ Clipboard<", ">Nguồn sản phẩm…<", ">Lưu vào dự án<",
  ">Lấy từ khóa &amp; video từ trang<", ">Mở thư mục ảnh mẫu<", ">Tìm nguồn gốc bằng ảnh<", ">Tìm trên Khám phá<", ">Gắn vào SKU đang mở<",
  ">Quét danh sách trên trang<", ">Kho ứng viên<", ">Xóa toàn bộ kho ứng viên<", "Chỉ HOA HỒNG XTRA<", ">Loại shop<"]) {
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
// "Mở trang" loads the product's page in the dialog's frame and opens its SKU project when it has one; the review saves
// with the fields the user emptied by hand, after showing what MCP may have changed.
const visit = view.split('visit.textContent = "Mở trang";')[1].split("const copy")[0];
assert.ok(visit.indexOf("affiliate_view_go") >= 0 && visit.indexOf("affiliate_view_go") < visit.indexOf("target.openProject(item.projectDir)"));
assert.ok(view.includes("target.save(values, clearedFields(shownValues, values))") && view.includes("await target.refresh()"));
assert.ok(view.includes("keys: [item.candidateKey]"), "a judgement names the product by its candidate_key");
const results = html.split('id="result-bar"')[1].split("</div>")[0];
assert.ok(results.indexOf('id="discover-attach"') >= 0 && results.indexOf('id="discover-attach"') < results.indexOf('id="discover-add"'),
  "“Gắn vào SKU đang mở” sits next to “Thêm vào Hàng đợi”");

// #1160: a pasted link opens on its tab (never a short affiliate link), the product's other Shopee page, and the
// Shopee videos, buyers' reviews and buyers' photos of a reading.
const rustList = (source, name) => new RegExp(`\\b${name}: \\[&str; \\d+\\] = \\[([^\\]]+)\\]`).exec(source)[1].match(/"([^"]+)"/g).map((item) => item.slice(1, -1));
assert.deepEqual([...SHOPEE_VIDEO_HOSTS], rustList(footageHost, "SHOPEE_VIDEO_HOSTS"));
assert.deepEqual([...SHORT_LINK_HOSTS], rustList(host, "SHORT_LINK_HOSTS"));
assert.equal(NOT_A_HUB_PAGE, /const NOT_A_HUB_PAGE: &str = "([^"]+)";/.exec(host)[1].replace(/\\\r?\n\s*/g, ""), "the same refusal on both sides");
assert.equal(pageSite("https://affiliate.shopee.vn/offer/product_offer/22372027456"), "shopee_affiliate");
assert.equal(pageSite(" https://shopee.vn/May-hut-bui-i.111.22372027456 "), "shopee");
assert.equal(pageSite("https://shopee.vn/search?keyword=m%C3%A1y"), "shopee");
assert.equal(pageSite("https://affiliate.tiktok.com/product/1"), "tiktok_creator");
assert.equal(pageSite("https://www.tiktok.com/view/product/1729"), "tiktok_shop");
assert.equal(pageSite("https://detail.1688.com/offer/1.html"), "1688");
assert.equal(pageSite("https://detail.tmall.com/item.htm?id=1"), "taobao");
for (const refused of ["https://s.shopee.vn/20xYUH0zVy", "https://vt.tiktok.com/ZS1/", "https://shope.ee/x", "http://shopee.vn/", "https://evil.com/",
  "https://shopee.vn.evil.com/", "", "javascript:alert(1)"]) {
  assert.equal(pageSite(refused), null, refused);
}
assert.deepEqual(shopeeIds("https://shopee.vn/May-hut-bui-i.111.22372027456?sp_atk=x"), { shop: "111", item: "22372027456" });
assert.deepEqual(shopeeIds("https://shopee.vn/product/111/22372027456"), { shop: "111", item: "22372027456" });
assert.deepEqual(shopeeIds("https://affiliate.shopee.vn/offer/product_offer/22372027456"), { shop: "", item: "22372027456" });
assert.equal(shopeeIds("https://s.shopee.vn/20xYUH0zVy"), null);
assert.deepEqual(otherShopeePage("https://shopee.vn/May-hut-bui-i.111.22372027456", "").url, "https://affiliate.shopee.vn/offer/product_offer/22372027456");
assert.equal(otherShopeePage("https://shopee.vn/May-hut-bui-i.111.22372027456", "").label, "Mở trang Affiliate");
const toShopee = otherShopeePage("https://affiliate.shopee.vn/offer/product_offer/22372027456", "  Máy hút bụi   Deerma ");
assert.deepEqual([toShopee.label, toShopee.url], ["Mở trang Shopee", "https://shopee.vn/search?keyword=M%C3%A1y%20h%C3%BAt%20b%E1%BB%A5i%20Deerma"]);
assert.equal(pageSite(toShopee.url), "shopee", "the search opens on the Shopee tab");
assert.equal(otherShopeePage("https://affiliate.shopee.vn/offer/product_offer/22372027456", ""), null, "no name, nothing to search");
assert.equal(otherShopeePage("https://www.tiktok.com/view/product/1", "x"), null);

const shopeeReading = parseRead({
  ...reading,
  videos: [{ url: "https://cvf.shopee.vn/file/buyer.mp4", buyer: true }, { url: "https://down-tx-vn.vod.susercontent.com/api/v4/shop.mp4", buyer: false },
    { url: "https://cvf.shopee.vn/file/buyer.mp4", buyer: false }, { url: "https://cloud.video.taobao.com/x.mp4", buyer: false }, { url: 5 }, null],
  reviews: [{ stars: 5, variant: "Trắng", text: "  Hút   khỏe ", media: true }, { stars: 7, variant: "", text: "Giao nhanh", media: false },
    { stars: 5, variant: "", text: "Hút khỏe", media: false }, { stars: 4, variant: "", text: "", media: true }, "x"],
  buyerPhotos: ["https://down-vn.img.susercontent.com/file/buyer-1", "https://evil.com/p.jpg"],
});
assert.deepEqual(shopeeReading.videos, [{ url: "https://down-tx-vn.vod.susercontent.com/api/v4/shop.mp4", buyer: false },
  { url: "https://cvf.shopee.vn/file/buyer.mp4", buyer: true }], "the shop's own video first, each once, Shopee's servers only");
assert.deepEqual(shopeeReading.reviews, [{ stars: 5, variant: "Trắng", text: "Hút khỏe", media: true }, { stars: 0, variant: "", text: "Giao nhanh", media: false }]);
assert.deepEqual(shopeeReading.buyerPhotos, ["https://down-vn.img.susercontent.com/file/buyer-1"]);
assert.deepEqual([parseRead(reading).videos, parseRead(reading).reviews, parseRead(reading).buyerPhotos], [[], [], []], "an older reading has none");
assert.deepEqual([...firstVideoPicks(shopeeReading.videos, 30)], shopeeReading.videos.map((video) => video.url));
assert.deepEqual([...firstVideoPicks(shopeeReading.videos, 1)], ["https://down-tx-vn.vod.susercontent.com/api/v4/shop.mp4"]);
assert.equal(firstVideoPicks(shopeeReading.videos, 0).size, 0);
assert.equal(FIRST_REVIEWS, 8);

// Reviews join "Mô tả sản phẩm" under one heading, once each, never past its limit; Viết kịch bản reads them back.
assert.equal(reviewLine({ stars: 5, variant: "Trắng", text: "Hút khỏe", media: true }), "- ★5 · Phân loại: Trắng — Hút khỏe");
assert.equal(reviewLine({ stars: 0, variant: "", text: "Giao nhanh", media: false }), "- Giao nhanh");
const merged = mergeReviews("Mô tả của shop.", shopeeReading.reviews);
assert.equal(merged, `Mô tả của shop.\n\n${REVIEWS_HEADING}\n- ★5 · Phân loại: Trắng — Hút khỏe\n- Giao nhanh`);
assert.equal(mergeReviews(merged, shopeeReading.reviews), merged, "the same reviews are not added twice");
const more = mergeReviews(`${merged}\n\nThông số: 5L`, [{ stars: 4, variant: "", text: "Pin trâu", media: false }]);
assert.equal(more, `Mô tả của shop.\n\n${REVIEWS_HEADING}\n- ★5 · Phân loại: Trắng — Hút khỏe\n- Giao nhanh\n- ★4 — Pin trâu\n\nThông số: 5L`, "new lines go at the end of the section");
assert.equal(mergeReviews("", [{ stars: 0, variant: "", text: "Tốt", media: false }]), `${REVIEWS_HEADING}\n- Tốt`);
assert.equal(mergeReviews("x".repeat(SOURCE_LIMIT - 10), shopeeReading.reviews), "x".repeat(SOURCE_LIMIT - 10), "a review that does not fit is left out");
assert.ok(mergeReviews("x".repeat(SOURCE_LIMIT - 200), shopeeReading.reviews).length <= SOURCE_LIMIT);
assert.equal(savedReviews(more), "- ★5 · Phân loại: Trắng — Hút khỏe\n- Giao nhanh\n- ★4 — Pin trâu");
assert.equal(savedReviews("Không có đánh giá"), "");
assert.equal(savedReviews(`${REVIEWS_HEADING}\n${"- a\n".repeat(2000)}`).length <= 3000, true);
assert.equal(MAX_REVIEW_CHARS, 3000);
assert.equal(extrasNote(2, 1, [{ error: "Máy chủ video từ chối (HTTP 403)" }], 2),
  "Đã lưu 2 đánh giá của người mua vào “Mô tả sản phẩm” (Viết kịch bản dùng làm tư liệu). Đã thêm 1 video vào footage (cần kiểm định khớp mẫu trước khi dựng). 1 video không tải được: Máy chủ video từ chối (HTTP 403)");
assert.equal(extrasNote(0, 0, [], 0), "");

// The dialog: an address box over the tabs, the videos and reviews in the review; Bán hàng: "Mở trang" beside the link.
for (const id of ["affiliate-address", "affiliate-go", "affiliate-other", "affiliate-page-videos", "affiliate-reviews", "product-url-open", "product-url-other"]) {
  assert.ok(html.includes(`id="${id}"`), id);
}
assert.ok(html.indexOf('id="affiliate-address"') < html.indexOf('id="affiliate-sites"'));
assert.ok(html.indexOf('id="product-url"') < html.indexOf('id="product-url-open"') && html.indexOf('id="product-url-open"') < html.indexOf('id="product-affiliate"'));
assert.ok(view.includes('origin: "shopee"') && view.includes("target.footageAdded(reply, paths)"), "Shopee videos download as origin shopee");
assert.ok(host.includes("pub async fn affiliate_view_open(app: tauri::AppHandle, site: String, x: f64, y: f64, width: f64, height: f64, url: Option<String>)")
  && host.split("pub async fn affiliate_view_open")[1].split("\n}\n")[0].includes("hub_page(link)"), "a pasted link is checked by the host");
assert.ok(productView.includes("reviews: savedReviews(source.value)") && productView.includes("mergeReviews(source.value, fields.reviews)"));

console.log("affiliate hub tests passed");
