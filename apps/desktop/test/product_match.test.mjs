import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  badge, badgeTitle, blockedBy, CONFIRM_RENDER, CONFIRM_USE, EXTERNAL_ORIGINS, matchesOf, parseMatchRequests, parseMatchStatus, parseRenderRequests,
  progressText, referencePath, referencesOf, RENDER_KEYS,
} from "../src/features/product/match.ts";

// The SKU match gate on the Bán hàng page (#1109): labels, the render gate, the host's status and the agent's requests.
const project = {
  reference_images: [{ file: "reference/0a1b2c3d4e5f6071.jpg", sha256: "a".repeat(64), w: 1080, h: 1080 }, { file: "../evil.jpg", sha256: "b" }],
  footage_items: [
    { id: "f-00000001", path: "C:\\Clips\\Match.mp4", origin: "discover", use: true, match: { status: "MATCH", reason_vi: "Đúng mẫu.", confidence: 920, override: false } },
    { id: "f-00000002", path: "C:\\Clips\\warn.mp4", origin: "1688", use: true, match: { status: "WARNING", reason_vi: "AI chưa chắc chắn.", confidence: 450, override: false } },
    { id: "f-00000003", path: "C:\\Clips\\other.mp4", origin: "taobao", use: false, match: { status: "MISMATCH", reason_vi: "Khác màu nắp.", confidence: 880, override: false } },
    { id: "f-00000004", path: "C:\\Clips\\new.mp4", origin: "queue", use: true, match: { status: "UNCHECKED", reason_vi: "", confidence: 0, override: false } },
    { id: "f-00000005", path: "C:\\Clips\\mine.mp4", origin: "local", use: true, match: { status: "UNCHECKED" } },
    { id: "f-00000006", path: "C:\\Clips\\sure.mp4", origin: "discover", use: true, match: { status: "MISMATCH", reason_vi: "Khác.", confidence: 700, override: true } },
    { id: "f-00000007", path: "C:\\Clips\\broken.mp4", origin: "discover", use: true, match: { status: "ERROR", reason_vi: "Không đọc được clip." } },
    { id: "f-00000008", path: "C:\\Clips\\odd.mp4", match: { status: "BOGUS" } },
  ],
};

// only the host's own reference names are shown
assert.deepEqual(referencesOf(project).map((item) => item.file), ["reference/0a1b2c3d4e5f6071.jpg"]);
assert.equal(referencePath("D:\\Out\\Ban hang - A [A]\\", "reference/x.jpg"), "D:\\Out\\Ban hang - A [A]\\reference\\x.jpg");

const matches = matchesOf(project);
assert.equal(matches.get("c:\\clips\\match.mp4").status, "MATCH", "found by lower-case path");
assert.equal(matches.get("c:\\clips\\odd.mp4").status, "UNCHECKED", "an unknown status is unchecked");
assert.equal(matches.get("c:\\clips\\odd.mp4").origin, "local", "no origin is the user's own file");

// labels
const labelOf = (path, has = true) => badge(matches.get(path.toLowerCase()), has);
assert.deepEqual(labelOf("C:\\Clips\\Match.mp4"), { text: "Khớp mẫu", kind: "ok" });
assert.deepEqual(labelOf("C:\\Clips\\warn.mp4"), { text: "Cần xem lại", kind: "warn" });
assert.deepEqual(labelOf("C:\\Clips\\other.mp4"), { text: "Không khớp", kind: "bad" });
assert.deepEqual(labelOf("C:\\Clips\\broken.mp4"), { text: "Lỗi kiểm định", kind: "bad" });
assert.deepEqual(labelOf("C:\\Clips\\sure.mp4"), { text: "Đã tự xác nhận", kind: "ok" });
assert.deepEqual(labelOf("C:\\Clips\\new.mp4"), { text: "Chưa kiểm định", kind: "none" });
assert.equal(labelOf("C:\\Clips\\new.mp4", false), null, "no reference photos, nothing to say");
assert.equal(badge(undefined, true), null);
assert.equal(badgeTitle(matches.get("c:\\clips\\other.mp4")), "Khác màu nắp. (độ tin cậy 880/1000)");
assert.equal(badgeTitle(matches.get("c:\\clips\\sure.mp4")), "Khác. (độ tin cậy 700/1000) Bạn đã tự xác nhận khớp mẫu.");
assert.equal(badgeTitle(matches.get("c:\\clips\\mine.mp4")), "Chưa kiểm định khớp mẫu SKU.");

// the render gate: external footage must be MATCH or WARNING, or confirmed; the user's own files are never stopped
assert.deepEqual(EXTERNAL_ORIGINS, ["discover", "1688", "taobao", "queue", "shopee"]);
const all = project.footage_items.map((item) => item.path.toUpperCase());
assert.deepEqual(blockedBy(project, all).map((item) => item.id), ["f-00000003", "f-00000004", "f-00000007"]);
assert.deepEqual(blockedBy({ ...project, reference_images: [] }, all), [], "no reference photos, no gate");
assert.deepEqual(blockedBy(project, ["C:\\Elsewhere\\x.mp4"]), [], "a clip the project does not list");
assert.equal(CONFIRM_RENDER, "Tôi đã tự kiểm tra khớp mẫu, vẫn dựng");
assert.equal(CONFIRM_USE, "Tôi đã tự kiểm tra khớp mẫu, vẫn dùng");

// the host's status file
assert.deepEqual(parseMatchStatus(null), { state: "NONE", done: 0, total: 0, message: "", errorCode: "" });
const running = parseMatchStatus({ state: "RUNNING", done: 2, total: 5, message: "Đang kiểm định khớp mẫu", error_code: 7 });
assert.deepEqual(running, { state: "RUNNING", done: 2, total: 5, message: "Đang kiểm định khớp mẫu", errorCode: "" });
assert.equal(progressText(running), "Đang kiểm định khớp mẫu (2/5)");
assert.equal(progressText(parseMatchStatus({ state: "FAILED", message: "Khóa API không hợp lệ", error_code: "KEY" })), "Khóa API không hợp lệ");
assert.equal(parseMatchStatus({ state: "EVIL", done: Number.NaN, message: "x".repeat(900) }).message.length, 400);

// an agent's requests from take_inbox, checked again
assert.deepEqual(parseMatchRequests([
  { kind: "product_match", id: "mcp-20261204-120000-abcd", project_dir: "D:\\Out\\Ban hang - A [A]", footage_ids: ["f-0000000a", "bad", 3] },
  { kind: "product_match", id: "mcp-20261204-120001-abcd", project_dir: "D:\\Out\\Ban hang - B [B]", footage_ids: null },
  { kind: "product_match", id: "../x", project_dir: "D:\\Out" },
  { kind: "product_match", id: "mcp-20261204-120002-abcd", project_dir: "" },
  { kind: "dub", id: "mcp-20261204-120003-abcd", project_dir: "D:\\Out" },
]), [
  { id: "mcp-20261204-120000-abcd", projectDir: "D:\\Out\\Ban hang - A [A]", footageIds: ["f-0000000a"] },
  { id: "mcp-20261204-120001-abcd", projectDir: "D:\\Out\\Ban hang - B [B]", footageIds: null },
]);
assert.deepEqual(parseMatchRequests("nope"), []);

// an agent's product render with Tối ưu hậu kỳ (#1115): the same keys inbox.rs lets through
{
  const rust = readFileSync(new URL("../src-tauri/src/inbox.rs", import.meta.url), "utf8");
  const keys = /const RENDER_KEYS: \[&str; (\d+)\] = \[([^\]]*)\];/.exec(rust);
  assert.ok(keys);
  assert.deepEqual([...keys[2].matchAll(/"([A-Za-z]+)"/g)].map((match) => match[1]), [...RENDER_KEYS]);
  assert.equal(Number(keys[1]), RENDER_KEYS.length);
  const request = { name: "Nồi", voiceId: "v", variants: 3, visuals: [], mastering: "balanced", cta: { text: "Mua ngay" } };
  assert.deepEqual(parseRenderRequests([
    { kind: "product_render", id: "mcp-20261204-120000-abcd", request },
    { kind: "product_render", id: "mcp-20261204-120001-abcd", request: { ...request, cpuOnly: true } },
    { kind: "product_render", id: "mcp-20261204-120002-abcd", request: [request] },
    { kind: "product_render", id: "../x", request },
    { kind: "product_match", id: "mcp-20261204-120003-abcd", request },
  ]), [{ id: "mcp-20261204-120000-abcd", request, voiceService: null, voiceKey: null }]);
  assert.deepEqual(parseRenderRequests(null), []);
  // Issue #1147: a render's own cloud voice (a key only with a service)
  assert.deepEqual(parseRenderRequests([
    { kind: "product_render", id: "mcp-20261204-120004-abcd", request, voice_service: "elevenlabs", voice_key: 2 },
    { kind: "product_render", id: "mcp-20261204-120005-abcd", request, voice_service: "openai", voice_key: 2 },
  ]).map((item) => [item.voiceService, item.voiceKey]), [["elevenlabs", 2], [null, null]]);
}

console.log("product match tests passed");
