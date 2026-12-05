import assert from "node:assert/strict";
import { parseRuns } from "../src/features/product/model.ts";
import {
  AFFILIATE_LINK_HOSTS, allowedUrl, createProjectSync, hostAllowed, meaningful, mergeConflict, OPEN_PROJECT_KEY, pageToProject, parseProject,
  parseProjectList, PRODUCT_LINK_HOSTS, projectLabel, projectToPage, sameContent, sameDir, SAVE_DELAY_MS, stableJson,
} from "../src/features/product/project.ts";

// Links: the owner's allowlist, read on the text the way product_project.rs and project.py read it.
for (const bad of ["http://shopee.vn/x", "https://shopee.vn.evil.com/x", "https://user@shopee.vn/x", "https://shopee.vn:8443/x",
  "https://evilshopee.vn/x", "https://tiktok.com.evil/x", "javascript:alert(1)", "https://s.shopee.vn/a b", "https://shopee.vn\\@evil.com/x",
  "https:shopee.vn/x", "https://@shopee.vn/x", "https://shop%65e.vn/x", "https://shopee.vn./x", "https://tiktok.com/x",
  `https://${"a".repeat(2050)}.shopee.vn/`]) {
  assert.equal(allowedUrl(bad, AFFILIATE_LINK_HOSTS), null, bad);
}
for (const good of ["https://s.shopee.vn/AbC", "https://shope.ee/x", "https://vn.shp.ee/x", "https://vt.tiktok.com/ZS", "https://affiliate-vn.tiktok.com/a",
  "https://shopee.com.vn/p?x=1#y", "  https://SHOPEE.VN/x  "]) {
  assert.equal(allowedUrl(good, AFFILIATE_LINK_HOSTS), good.trim(), good);
}
assert.equal(allowedUrl("", AFFILIATE_LINK_HOSTS), "");
assert.equal(allowedUrl("https://detail.1688.com/offer/1.html", PRODUCT_LINK_HOSTS), "https://detail.1688.com/offer/1.html");
assert.equal(allowedUrl("https://detail.1688.com/offer/1.html", AFFILIATE_LINK_HOSTS), null, "an affiliate link is the user's Shopee/TikTok link");
assert.ok(hostAllowed("a.tiktok.com", ["*.tiktok.com"]) && !hostAllowed("tiktok.com", ["*.tiktok.com"]) && !hostAllowed("xtiktok.com", ["*.tiktok.com"]));

// Page ↔ project: the page's fields replace the project's, everything else is kept; a bad link keeps the saved one.
const page = {
  name: "Nồi chiên 5L", price: "1.290.000đ", features: "• Dung tích 5L\n- Dễ rửa\n", audience: "Gia đình", notes: "Bảo hành 12 tháng", source: "Mô tả",
  sku: "NC-5L", platform: "shopee", productUrl: "https://shopee.vn/p", affiliateLink: "https://evil.com/x", shopName: "Shop", commission: "12%",
  media: [{ path: "C:\\a\\clip.mp4", video: true, sfx: 0.2 }, { path: "C:\\a\\new.jpg", video: false, clean: true }], scripts: [{ text: "Một", use: true }],
  voiceId: "vi-a", speed: 1.1, template: "toan-man-hinh", background: null, focus: { x: 0.5, y: 0.5 }, music: "D:\\m.mp3", volumePercent: 20,
  mastering: "balanced", cleanMode: "crop",
  ducking: true, clipSound: 10, panelColor: "#14213D", accentColor: "#FF6600", cta: { enabled: true, text: "Link mua ở bình luận", position: "end" },
  priceDisplay: "ending", safeArea: true,
};
const stored = {
  revision: 3, id: "sku-0a1b2c3d4e5f", affiliate_link: "https://s.shopee.vn/old", reference_images: [{ file: "reference/a.jpg" }],
  footage_items: [{ id: "f-1a2b3c4d", path: "c:\\A\\CLIP.mp4", origin: "discover", page_url: "https://www.douyin.com/video/1",
    match: { status: "MISMATCH", override: false }, use: false }],
  renders: [{ run: "run-0123456789ab" }],
};
const { project, invalid } = pageToProject(stored, page, new Map([["c:\\a\\new.jpg", "queue"]]));
assert.equal(invalid.length, 1);
assert.match(invalid[0], /Link affiliate chưa lưu/);
assert.equal(project.affiliate_link, "https://s.shopee.vn/old", "the saved link is kept");
assert.deepEqual(project.reference_images, stored.reference_images, "a field the page does not show is kept");
assert.deepEqual(project.features, ["Dung tích 5L", "Dễ rửa"]);
assert.deepEqual(project.footage_items, [
  { id: "f-1a2b3c4d", path: "C:\\a\\clip.mp4", origin: "discover", page_url: "https://www.douyin.com/video/1", match: { status: "MISMATCH", override: false }, use: true,
    clean: false, sfx: 0.2 },
  { origin: "queue", path: "C:\\a\\new.jpg", use: false, clean: true, sfx: null },
]);
assert.equal(project.clean_footage_mode, "crop");
// #1113: the sound, Bản tin's colours and the CTA label, in product.json's names (ADR-0065)
assert.deepEqual(project.audio_options, { auto_ducking: true, clip_sfx_volume: 0.1 });
assert.deepEqual(project.look_options, { panel_color: "#14213D", accent_color: "#FF6600", price_display: "ending", safe_area: true });
assert.deepEqual(project.cta_options, { enabled: true, text: "Link mua ở bình luận", position: "end" });
assert.equal(project.music_volume, 0.2);
const back = projectToPage({ ...project, features: ["Dung tích 5L", "Dễ rửa"], speed: 1.13 });
assert.equal(back.features, "Dung tích 5L\nDễ rửa");
assert.equal(back.speed, 1.1, "the nearest speed the page offers");
assert.deepEqual(back.media, [{ path: "C:\\a\\clip.mp4", video: true, clean: false, sfx: 0.2 }, { path: "C:\\a\\new.jpg", video: false, clean: true, sfx: null }]);
assert.equal(back.cleanMode, "crop");
// #1168: "Hiển thị giá" and the safe area come back; a project from before has the price all along and no safe area
assert.deepEqual([back.priceDisplay, back.safeArea], ["ending", true]);
assert.deepEqual([projectToPage({}).priceDisplay, projectToPage({}).safeArea], ["always", false]);
assert.deepEqual([projectToPage({ look_options: { price_display: "soon", safe_area: "yes" } }).priceDisplay,
  projectToPage({ look_options: { price_display: "soon", safe_area: "yes" } }).safeArea], ["always", false]);
assert.equal(projectToPage({}).subtitles.backdrop, false, "an old project's captions have no backdrop");
assert.deepEqual([back.ducking, back.clipSound, back.panelColor, back.accentColor, back.cta],
  [true, 10, "#14213D", "#FF6600", { enabled: true, text: "Link mua ở bình luận", position: "end" }]);
const plain = projectToPage({ audio_options: { clip_sfx_volume: 0.9 }, look_options: { panel_color: "green" }, cta_options: { position: "top" },
  footage_items: [{ path: "C:\\b.mp4", sfx: 4 }] });
assert.deepEqual([plain.ducking, plain.clipSound, plain.panelColor, plain.accentColor, plain.cta, plain.media[0].sfx],
  [false, 30, "#0E7A3B", "#FFD400", { enabled: false, text: "", position: "bottom" }, 0.3], "out-of-range values are brought back");
assert.equal(projectToPage({ clean_footage_mode: "blur" }).cleanMode, "off");
assert.equal(back.affiliateLink, "https://s.shopee.vn/old");
assert.equal(projectToPage({}).template, "ban-tin");
assert.equal(projectToPage({ background: "X".repeat(64) }).background, null);

// Nothing is kept until there is something to keep.
const blank = projectToPage({});
assert.equal(meaningful(blank), false);
assert.equal(meaningful({ ...blank, scripts: [{ text: "  ", use: true }] }), false);
for (const change of [{ name: "x" }, { sku: "1" }, { source: "x" }, { affiliateLink: "x" }, { media: [{ path: "C:\\a.jpg", video: true }] }]) {
  assert.equal(meaningful({ ...blank, ...change }), true, JSON.stringify(change));
}

// Comparing ignores key order, bookkeeping and the host's renders.
assert.equal(stableJson({ b: 1, a: [{ d: 2, c: 1 }] }), stableJson({ a: [{ c: 1, d: 2 }], b: 1 }));
assert.ok(sameContent({ name: "a", revision: 1, renders: [] }, { revision: 9, name: "a", updated_at: 5, renders: [{ run: "x" }] }));
assert.ok(!sameContent({ name: "a" }, { name: "b" }));
assert.ok(sameDir("C:\\Videos\\DubFlow Output\\Ban hang - A [1]", "c:\\videos\\dubflow output\\ban hang - a [1]\\"));
assert.ok(!sameDir("", ""));

// A change made elsewhere: what this page changed wins, everything else takes the newer project.
const synced = { revision: 1, name: "A", price: "1", sku_id: "S" };
const server = { revision: 2, name: "A", price: "2", sku_id: "S2", renders: [{ run: "r" }] };
const local = { revision: 1, name: "B", price: "1", sku_id: "S" };
assert.deepEqual(mergeConflict(server, synced, local), { revision: 2, name: "B", price: "2", sku_id: "S2", renders: [{ run: "r" }] });

assert.deepEqual(parseProject({ dir: "D:\\o\\Ban hang - A [1]", project: { revision: 1, name: "A" } }), { dir: "D:\\o\\Ban hang - A [1]", project: { revision: 1, name: "A" } });
assert.equal(parseProject({ dir: "", project: { revision: 1 } }), null);
assert.equal(parseProject({ dir: "x", project: {} }), null);
assert.deepEqual(parseProjectList([{ dir: "d", name: "A", sku_id: "S", updated_at: 5, footage: 2, renders: 1 }, { dir: 3 }]),
  [{ dir: "d", name: "A", sku: "S", updatedAt: 5, footage: 2, renders: 1 }]);
assert.equal(projectLabel({ name: " ", sku: "" }), "Chưa đặt tên");
assert.equal(projectLabel({ name: "Nồi", sku: "NC5L" }), "Nồi [NC5L]");
assert.equal(parseRuns([{ dir: "a", project: "D:\\o\\Ban hang - A [1]" }, { dir: "b" }]).map((run) => run.project).join("|"), "D:\\o\\Ban hang - A [1]|");

// The sync: made on the first change worth keeping, saved by revision after the last edit, merged on a conflict.
{
  const calls = [];
  const pending = [];
  const store = new Map();
  let current = { ...blank };
  const applied = [];
  const states = [];
  let disk = null;
  const invoke = async (command, args) => {
    calls.push([command, args]);
    if (command === "product_project_create") {
      disk = { ...args.project, revision: 1, id: "sku-000000000001" };
      return { dir: "D:\\o\\DubFlow Output\\Ban hang - A [S]", project: disk };
    }
    if (command === "product_project_save") {
      if (args.baseRevision !== disk.revision) return { saved: false, project: disk };
      disk = { ...args.project, revision: disk.revision + 1 };
      return { saved: true, revision: disk.revision };
    }
    if (command === "product_project_read") return { dir: args.dir, project: disk };
    throw new Error(command);
  };
  const opened = [];
  const sync = createProjectSync({
    invoke, read: () => current, apply: (next) => { applied.push(next); current = next; }, root: () => "D:\\o", origins: new Map(),
    state: (state) => states.push(state), opened: (dir) => opened.push(dir),
    storage: { getItem: (key) => store.get(key) ?? null, setItem: (key, value) => store.set(key, value), removeItem: (key) => store.delete(key) },
    timers: { set: (handler, ms) => { pending.push([handler, ms]); return pending.length; }, clear: () => undefined },
    now: () => 0,
  });
  await sync.flush();
  assert.equal(calls.length, 0, "a blank page makes no project");
  current = { ...blank, name: "A", sku: "S" };
  sync.changed();
  assert.equal(pending.at(-1)[1], SAVE_DELAY_MS);
  await sync.flush();
  assert.equal(calls[0][0], "product_project_create");
  assert.equal(calls[0][1].root, "D:\\o");
  assert.equal(sync.dir(), "D:\\o\\DubFlow Output\\Ban hang - A [S]");
  assert.equal(store.get(OPEN_PROJECT_KEY), sync.dir(), "the open project is remembered");
  assert.deepEqual(opened, [sync.dir()]);
  await sync.flush();
  assert.equal(calls.length, 1, "nothing changed, nothing saved");
  current = { ...current, price: "99k" };
  await sync.flush();
  assert.deepEqual([calls[1][0], calls[1][1].baseRevision, calls[1][1].project.price], ["product_project_save", 1, "99k"]);
  // An MCP client changes the shop while the page changes the price again.
  disk = { ...disk, shop_name: "Shop MCP", revision: disk.revision + 1 };
  current = { ...current, price: "88k" };
  await sync.flush();
  const saves = calls.filter(([command]) => command === "product_project_save");
  assert.deepEqual(saves.map(([, args]) => args.baseRevision), [1, 2, 3], "refused once, then saved over the newer revision");
  assert.equal(applied.at(-1).shopName, "Shop MCP", "the other change is shown");
  assert.equal(applied.at(-1).price, "88k", "and this page's change is kept");
  assert.deepEqual([disk.shop_name, disk.price], ["Shop MCP", "88k"]);
  assert.match(states.find((state) => state.kind === "warn").text, /nơi khác/);
  // Back on the page after an MCP change, with nothing unsaved: the project is shown as it is now.
  disk = { ...disk, name: "A2", revision: disk.revision + 1 };
  await sync.refresh();
  assert.equal(applied.at(-1).name, "A2");
  await sync.close();
  assert.equal(sync.dir(), "");
  assert.equal(store.has(OPEN_PROJECT_KEY), false);
  assert.equal(opened.at(-1), "");
  assert.equal(await sync.open("D:\\o\\DubFlow Output\\Ban hang - A [S]"), true);
  assert.equal(sync.dir(), "D:\\o\\DubFlow Output\\Ban hang - A [S]");
}

// A save that fails is shown, and the next change tries again.
{
  const states = [];
  let fail = true;
  const sync = createProjectSync({
    invoke: async (command) => {
      if (fail) throw new Error("Thư mục lưu kết quả không tồn tại");
      return command === "product_project_create" ? { dir: "D:\\x", project: { revision: 1 } } : { saved: true, revision: 2 };
    },
    read: () => ({ ...projectToPage({}), name: "B" }), apply: () => undefined, root: () => null, origins: new Map(),
    state: (state) => states.push(state), opened: () => undefined, storage: null,
    timers: { set: () => 1, clear: () => undefined },
  });
  await sync.flush();
  assert.equal(states.at(-1).kind, "error");
  assert.match(states.at(-1).text, /Chưa lưu được dự án: .*không tồn tại/);
  fail = false;
  await sync.flush();
  assert.equal(sync.dir(), "D:\\x");
}

console.log("product project tests passed");
