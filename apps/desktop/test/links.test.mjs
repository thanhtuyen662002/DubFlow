import assert from "node:assert/strict";
import { MAX_LINKS, extractLinks, pastedText, submitLabel } from "../src/features/links/extract.ts";
import { clock, fetchBadge, fetchMessage, isBilibiliLink, isDouyinLink, needsBilibiliLogin, needsDouyinLogin, shortPath } from "../src/features/links/status.ts";

// One per line, Windows line ends, duplicates dropped, URL commas preserved.
const lines = extractLinks("https://www.bilibili.com/video/BV1gKJ86JEuP\r\nhttps://archive.org/a,b.mp4\nhttps://www.bilibili.com/video/BV1gKJ86JEuP\n  http://x.example/scene//1  ");
assert.deepEqual(lines.links, ["https://www.bilibili.com/video/BV1gKJ86JEuP", "https://archive.org/a,b.mp4", "http://x.example/scene//1"]);

// Douyin share message: the link sits between Chinese text and full-width punctuation.
const share = extractLinks("7.15 复制打开抖音，看看【某某的作品】仙侠名场面 # 仙侠 https://v.douyin.com/iRNBho6u/ zGv:/ 07/11 Q@k.cA");
assert.deepEqual(share.links, ["https://v.douyin.com/iRNBho6u/"]);
assert.deepEqual(extractLinks("xem: https://example.com/a.mp4. Cảm ơn!").links, ["https://example.com/a.mp4"]);

// Paths that differ only by slashes stay distinct; nothing is normalised.
assert.equal(extractLinks("https://a.example/scene/1 https://a.example/scene/1/").links.length, 2);

// The byte limit counts UTF-8; oversized links are reported, valid ones kept.
const long = "https://a.example/" + "ả".repeat(1100);
const mixed = extractLinks(`${long}\nhttps://ok.example/v.mp4`);
assert.deepEqual(mixed.links, ["https://ok.example/v.mp4"]);
assert.equal(mixed.tooLong.length, 1);

// At most MAX_LINKS per paste; the rest are counted.
const many = extractLinks(Array.from({ length: 55 }, (_, i) => `https://a.example/${i}`).join("\n"));
assert.equal(many.links.length, MAX_LINKS);
assert.deepEqual(many.dropped, [50, 51, 52, 53, 54].map((i) => `https://a.example/${i}`), "the rest stay for a second press");
// The button counts the links; a link pasted after another starts on its own line.
assert.equal(submitLabel(""), "Tải về");
assert.equal(submitLabel("https://a.example/1"), "Tải về");
assert.equal(submitLabel("https://a.example/1\nhttps://a.example/2\n\nhttps://a.example/1"), "Tải 2 link");
assert.equal(pastedText("", "https://a.example/1\r\nhttps://a.example/2"), "https://a.example/1\nhttps://a.example/2");
assert.equal(pastedText("https://a.example/1", "https://a.example/2"), "\nhttps://a.example/2");
assert.equal(pastedText("https://a.example/1\n", "https://a.example/2"), "https://a.example/2");
assert.equal(pastedText("https://a.example/", "video/2"), "video/2");
assert.deepEqual(extractLinks("không có link ftp://x").links, []);

// Links pasted back to back, or with " , " between them, are still separate.
const bili = ["https://www.bilibili.com/video/BV1B5xkzPEhx/", "https://www.bilibili.com/video/BV1FwY4zkEef/", "https://www.bilibili.com/video/BV1Lha9zCEJ4/"];
assert.deepEqual(extractLinks(bili.join("")).links, bili);
assert.deepEqual(extractLinks(bili.join(" , ")).links, bili);
assert.deepEqual(extractLinks(bili.join(",")).links, bili);

// Link rows: waiting, analysing with elapsed time, downloading, failed.
const base = { scan_id: "link-1", url: bili[0], provider: "bilibili", detail: null, queue_position: null, started_at_ms: null,
  downloaded_bytes: 0, total_bytes: null, media_path: null, error: null };
assert.equal(fetchMessage({ ...base, state: "queued", queue_position: 1 }, 0), "Đang chờ link trước tải xong");
assert.equal(fetchMessage({ ...base, state: "queued", queue_position: 3 }, 0), "Đang chờ: còn 2 link phía trước");
assert.equal(fetchMessage({ ...base, state: "preparing", detail: "Đang đọc thông tin video…", started_at_ms: 1_000 }, 84_000),
  "Đang đọc thông tin video… · 1:23");
assert.equal(fetchMessage({ ...base, state: "downloading", started_at_ms: 5_000, downloaded_bytes: 52_428_800, total_bytes: 209_715_200 }, 3_730_000),
  "Đang tải 50/200 MB · 1:02:05");
assert.equal(fetchMessage({ ...base, state: "failed", error: "Không tìm thấy video (có thể đã bị xóa)." }, 0), "Không tìm thấy video (có thể đã bị xóa).");
assert.equal(fetchMessage({ ...base, state: "downloading", detail: "Mất kết nối, đang tải tiếp (lần 1)…", started_at_ms: 1_000, downloaded_bytes: 80_740_352 }, 61_000),
  "Mất kết nối, đang tải tiếp (lần 1)… Đang tải 77 MB · 1:00");
assert.equal(fetchBadge("queued"), "Đang chờ");
assert.equal(clock(59_999), "0:59");
assert.equal(shortPath("C:\\Users\\me\\Videos\\DubFlow Output\\BV1B5xkzPEhx - vi\\link-1"), "…\\DubFlow Output\\BV1B5xkzPEhx - vi\\link-1");
// Douyin links and the failures a fresh session or a login can fix.
assert.equal(isDouyinLink("https://v.douyin.com/iRNBho6u/"), true);
assert.equal(isDouyinLink("https://www.iesdouyin.com/share/video/1"), true);
assert.equal(isDouyinLink("https://evildouyin.com/x"), false);
assert.equal(isDouyinLink("không phải link"), false);
const douyinFailed = { ...base, provider: "douyin", state: "failed", error: "x", error_code: "AUTH_REQUIRED" };
assert.equal(needsDouyinLogin(douyinFailed), true);
assert.equal(needsDouyinLogin({ ...douyinFailed, error_code: "NETWORK" }), false);
assert.equal(needsDouyinLogin({ ...douyinFailed, provider: "bilibili" }), false);
// Bilibili links wait for the browser's login to become their session (#976); a refusal offers "Đăng nhập Bilibili".
assert.equal(isBilibiliLink("https://www.bilibili.com/video/BV121Pkz4EsX/"), true);
assert.equal(isBilibiliLink("https://b23.tv/abc"), true);
assert.equal(isBilibiliLink("https://m.bilibili.com/video/BV121Pkz4EsX"), true);
assert.equal(isBilibiliLink("https://evilbilibili.com/video/x"), false);
assert.equal(isBilibiliLink("không phải link"), false);
assert.equal(needsBilibiliLogin({ ...douyinFailed, provider: "bilibili" }), true);
assert.equal(needsBilibiliLogin({ ...douyinFailed, provider: "bilibili", error_code: "PRIVATE" }), true);
assert.equal(needsBilibiliLogin({ ...douyinFailed, provider: "bilibili", error_code: "RATE_LIMITED" }), false);
assert.equal(needsBilibiliLogin(douyinFailed), false);
assert.equal(fetchBadge("cancelled"), "Đã hủy");
// A bare Bilibili id is read as its video page; never alongside a real link.
assert.deepEqual(extractLinks("BV121Pkz4EsX").links, ["https://www.bilibili.com/video/BV121Pkz4EsX/"]);
assert.deepEqual(extractLinks(" BV121Pkz4EsX\nBV121Pkz4EsX, BV1gKJ86JEuP ").links,
  ["https://www.bilibili.com/video/BV121Pkz4EsX/", "https://www.bilibili.com/video/BV1gKJ86JEuP/"]);
assert.deepEqual(extractLinks("xBV121Pkz4EsX BV121Pkz4Es").links, []);
assert.deepEqual(extractLinks("BV121Pkz4EsX https://v.douyin.com/abc/").links, ["https://v.douyin.com/abc/"]);

// Cài đặt › Tài khoản Bilibili: only Bilibili's own answer is a login. A QR login left half way (the cookie is
// there, Bilibili does not accept it) is not shown as logged in and offers both Đăng nhập and Đăng xuất.
{
  const { accountView, BILIBILI_ANONYMOUS, BILIBILI_HALF, BILIBILI_LOGGED_IN, BILIBILI_UNVERIFIED, BILIBILI_VIP } =
    await import("../src/features/bilibili/view.ts");
  assert.deepEqual(accountView({ logged_in: true, state: "logged_in", vip: false }), { text: BILIBILI_LOGGED_IN, login: false, logout: true });
  assert.deepEqual(accountView({ logged_in: true, state: "logged_in", vip: true }), { text: BILIBILI_VIP, login: false, logout: true });
  assert.deepEqual(accountView({ logged_in: false, state: "not_logged_in", vip: false }), { text: BILIBILI_HALF, login: true, logout: true });
  assert.deepEqual(accountView({ logged_in: true, state: "unverified", vip: false }), { text: BILIBILI_UNVERIFIED, login: false, logout: true });
  assert.deepEqual(accountView({ logged_in: false, state: "anonymous", vip: false }), { text: BILIBILI_ANONYMOUS, login: true, logout: false });
  // An older host answers {logged_in} only.
  assert.deepEqual(accountView({ logged_in: true }), { text: BILIBILI_LOGGED_IN, login: false, logout: true });
  assert.deepEqual(accountView(null), { text: BILIBILI_ANONYMOUS, login: true, logout: false });
  const { readFileSync } = await import("node:fs");
  const view = readFileSync(new URL("../src/features/bilibili/view.ts", import.meta.url), "utf8");
  // Logging out says it is working, shows the host's note, and never leaves the button disabled.
  assert.match(view, /logout\.textContent = "Đang đăng xuất…";/);
  assert.match(view, /finally \{\s*logout\.disabled = false;\s*logout\.textContent = "Đăng xuất";/);
  assert.match(view, /if \(note\) accountState\.textContent = /);
}
console.log("desktop link extraction tests passed");
