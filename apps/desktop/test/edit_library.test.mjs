import assert from "node:assert/strict";
import {
  ageGroup, countByKind, exportFolder, fileTitle, filterEntries, fold, folderOf, forgetFile, isVideoPath, MAX_RECENT, mergeEntries, parseLibrary, parseRecent,
  pathKey, rememberFile, sizeLabel, distinctTitles,
} from "../src/features/edit/library.ts";

// The host's list keeps only the other pages' videos, well formed.
const library = parseLibrary([
  { path: "D:\\Out\\Ban hang - Noi\\run-1\\video-1.mp4", kind: "product", title: "Nồi · video 1", modified: 300, size_bytes: 9_800_000 },
  { path: "D:\\Out\\Tong hop - Top\\run-1\\compilation.mp4", kind: "compilation", title: " ", modified: 200 },
  { path: "D:\\Out\\x\\final_vi.mp4", kind: "job", title: "queue videos come from the page", modified: 1 },
  { path: "", kind: "docu" }, null, "x",
]);
assert.deepEqual(library.map((entry) => [entry.kind, entry.title, entry.sizeBytes]), [["product", "Nồi · video 1", 9_800_000], ["compilation", "compilation", undefined]]);
assert.deepEqual(parseLibrary({}), []);

// Remembered files: newest first, once each whatever the case, at most MAX_RECENT; bad storage is empty.
assert.deepEqual(parseRecent("not json"), []);
assert.deepEqual(parseRecent('[{"path":"C:\\\\a.txt"},{"path":"C:\\\\b.MOV","modified":5}]').map((entry) => [entry.title, entry.kind, entry.modified]), [["b", "file", 5]]);
let recent = rememberFile([], "C:\\Videos\\Clip.mp4", 10);
recent = rememberFile(recent, "D:\\Other.mkv", 20);
recent = rememberFile(recent, "c:/videos/clip.MP4", 30);
assert.deepEqual(recent.map((entry) => [entry.path, entry.modified]), [["c:/videos/clip.MP4", 30], ["D:\\Other.mkv", 20]]);
assert.deepEqual(forgetFile(recent, "d:\\other.MKV").map((entry) => entry.path), ["c:/videos/clip.MP4"]);
let many = [];
for (let index = 0; index < MAX_RECENT + 5; index += 1) many = rememberFile(many, `C:\\v${index}.mp4`, index);
assert.equal(many.length, MAX_RECENT);
assert.equal(many[0].path, `C:\\v${MAX_RECENT + 4}.mp4`);

// One list, newest first; a remembered file that is a DubFlow video shows as that video.
const job = { path: "D:\\Out\\Phim - vi\\run-1\\final_vi.mp4", kind: "job", title: "Phim", modified: 250, jobId: "j1" };
const merged = mergeEntries([job], library, [{ path: "d:/out/ban hang - noi/run-1/VIDEO-1.mp4", kind: "file", title: "video-1", modified: 400 }, ...recent]);
assert.deepEqual(merged.map((entry) => [entry.kind, entry.modified]), [["product", 400], ["file", 30], ["job", 250], ["compilation", 200], ["file", 20]].sort((a, b) => b[1] - a[1]));
assert.deepEqual(countByKind(merged), { all: 5, job: 1, product: 1, compilation: 1, docu: 0, file: 2 });

// Filter by source; search ignores case and Vietnamese marks, and matches folders.
assert.deepEqual(filterEntries(merged, "file", "").map((entry) => entry.kind), ["file", "file"]);
assert.deepEqual(filterEntries(merged, "all", "noi video").map((entry) => entry.kind), ["product"]);
assert.deepEqual(filterEntries(merged, "all", "NỒI").map((entry) => entry.kind), ["product"]);
assert.deepEqual(filterEntries(merged, "all", "tong hop").map((entry) => entry.kind), ["compilation"]);
assert.deepEqual(filterEntries(merged, "job", "noi"), []);
assert.equal(fold("Đập Tam Hiệp"), "dap tam hiep");

// Headings by age, sizes, names.
const now = new Date(2026, 10, 4, 15, 0, 0);
const at = (days, hours = 12) => new Date(2026, 10, 4 - days, hours).getTime() / 1000;
assert.deepEqual([at(0, 1), at(1), at(5), at(9), 0].map((seconds) => ageGroup(seconds, now)), ["Hôm nay", "Hôm qua", "7 ngày qua", "Trước đó", "Trước đó"]);
assert.deepEqual([sizeLabel(9_800_000), sizeLabel(2_500_000_000), sizeLabel(undefined), sizeLabel(10)], ["9 MB", "2,3 GB", "", "1 MB"]);
assert.equal(fileTitle("D:\\Videos\\Phim hay.final.mp4"), "Phim hay.final");
assert.equal(folderOf("D:\\Videos\\a.mp4"), "D:\\Videos");
assert.equal(exportFolder("D:\\Videos\\DubFlow Output\\a - vi\\run-1\\final_vi.mp4", null), "D:\\Videos\\DubFlow Output\\a - vi\\run-1");
assert.equal(exportFolder("D:\\Videos\\a.mp4", "D:\\Resource\\Edited"), "D:\\Resource\\Edited", "Cài đặt’s results folder wins");
assert.equal(exportFolder("D:\\Videos\\a.mp4", "  "), "D:\\Videos");
assert.equal(pathKey("C:/A/b.MP4"), "c:\\a\\b.mp4");
assert.ok(isVideoPath("x.MKV") && !isVideoPath("x.srt"));

// Same titles get their date; unique ones stay as they are.
const twins = distinctTitles([{ title: "Nồi · video 1", modified: new Date(2026, 10, 2, 0, 14).getTime() / 1000 },
  { title: "Nồi · video 1", modified: new Date(2026, 10, 1, 23, 11).getTime() / 1000 }, { title: "Khác", modified: 5 }]);
assert.deepEqual(twins.map((entry) => entry.title), ["Nồi · video 1 · 02/11 00:14", "Nồi · video 1 · 01/11 23:11", "Khác"]);

// A card's corner buttons sit side by side: Đổi tên (names.ts adds it to the card) moves left of
// Bỏ khỏi danh sách / Xóa dự án, so the delete button can always be clicked.
{
  const { readFileSync } = await import("node:fs");
  const css = readFileSync(new URL("../src/styles.css", import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const rule = (selector) => {
    const found = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter(([, sel]) => sel.split(",").some((part) => part.trim() === selector));
    assert.ok(found.length, `${selector} has a rule`);
    return Object.fromEntries(found.flatMap(([, , body]) => body.split(";").map((decl) => decl.split(":").map((part) => part.trim())).filter(([name, value]) => name && value)));
  };
  const px = (value) => Number(String(value).replace(/px$/, ""));
  const forget = rule(".el-forget");
  const rename = rule(".el-card > .rename-btn");
  const shifted = rule(".el-card:has(> .el-forget) > .rename-btn");
  assert.equal(forget.top, rename.top, "both buttons on one line");
  assert.ok(px(shifted.right) >= px(forget.right) + px(forget.width), `Đổi tên (right ${shifted.right}) clears the delete button (right ${forget.right}, ${forget.width} wide)`);
  assert.ok(px(forget["z-index"]) >= 1 && px(rename["z-index"]) >= 1, "both above the card's Chỉnh sửa overlay");
  const view = readFileSync(new URL("../src/features/edit/library_view.ts", import.meta.url), "utf8");
  const names = readFileSync(new URL("../src/shell/names.ts", import.meta.url), "utf8");
  assert.match(view, /element\("button", "el-forget el-delete"\)/);
  assert.match(names, /closest<HTMLElement>\("li, \.el-card"\)/, "Đổi tên is a direct child of the card, like the delete button");
}

// Every page is named in the title bar with one line about it, and none repeats its name in its body: Khám phá,
// Bán hàng, Chỉnh sửa and Cài đặt like Hàng đợi, Lồng tiếng, Ghép video and Phim tài liệu.
{
  const { readFileSync } = await import("node:fs");
  const read = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
  const html = read("../index.html");
  const main = read("../src/main.ts");
  const view = read("../src/features/edit/library_view.ts");
  const css = read("../src/styles.css").replace(/\/\*[\s\S]*?\*\//g, "");
  assert.equal([...html.matchAll(/<h1\b/g)].length, 1, "the title bar's h1 is the only one");
  assert.match(html, /<h1 id="page-title">/);
  assert.doesNotMatch(html + view, /class="eyebrow"|<h1\b(?! id="page-title")/, "no page head in a page's body");
  assert.doesNotMatch(css, /\.header-title\s*\{\s*visibility:\s*hidden/, "no page hides the title bar's name");
  const block = main.slice(main.indexOf("const VIEW_HEADINGS"), main.indexOf("};", main.indexOf("const VIEW_HEADINGS")));
  const headings = Object.fromEntries([...block.matchAll(/^\s+(\w+): \["([^"]+)", "([^"]*)"\],$/gm)].map(([, view, title, meta]) => [view, { title, meta }]));
  assert.deepEqual(Object.keys(headings).sort(), ["compilation", "discover", "docu", "edit", "media", "product", "queue"]);
  for (const [name, { meta }] of Object.entries(headings)) if (name !== "queue") assert.ok(meta.length > 0, `${name} says what it is for`);
  assert.equal(headings.discover.title, "Khám phá");
  assert.match(headings.discover.meta, /footage sạch/);
  assert.match(main, /const SETTINGS_HEADING: \[string, string\] = \["Cài đặt", "Áp dụng cho mọi video mới/);
  for (const name of ["openSettings", "closeSettings"]) {
    const body = main.slice(main.indexOf(`function ${name}(`), main.indexOf("\n}\n", main.indexOf(`function ${name}(`)));
    assert.match(body, /showHeading\(\);/, `${name} names the page in the title bar`);
  }
  assert.match(html, /id="settings-dialog"[^>]*aria-label="Cài đặt"/, "Cài đặt keeps its accessible name without a heading");
}

console.log("edit library: ok");
