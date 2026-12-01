import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { AGENT_NAV, callTime, navOfTool } from "../src/features/agent/model.ts";

// Where Claude works over MCP (Issue #1004): the rail's busy dot follows the tool's page.
assert.equal(navOfTool("search_sources"), "nav-discover");
assert.equal(navOfTool("create_product_video"), "nav-product");
assert.equal(navOfTool("queue_dubbing_job"), "nav-queue");
assert.equal(navOfTool("make_shorts"), "nav-queue", "Shorts, Đổi khung and Gói đăng bài are panels of a finished video in Hàng đợi");
assert.equal(navOfTool("create_compilation"), "nav-compilation");
assert.equal(navOfTool("save_edit"), "nav-edit");
assert.equal(navOfTool("render_rough_cut"), "nav-docu", "any other tool is a Phim tài liệu tool");
assert.equal(navOfTool(null), "nav-docu");

// Every page the dot can go to is a rail item.
const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
for (const id of AGENT_NAV) assert.ok(html.includes(`id="${id}"`), id);
// The Cài đặt tab and its pane.
for (const id of ["settings-tab-agent", "settings-pane-agent", "agent-mcp-code", "agent-mcp-desktop", "agent-mcp-current", "agent-mcp-recent"]) {
  assert.ok(html.includes(`id="${id}"`), id);
}

assert.equal(callTime("not a time"), "");
assert.equal(callTime(undefined), "");
assert.match(callTime("2026-11-28T10:05:00Z"), /^\d{2}:\d{2}$/);

// "Sao chép" never looks dead: the clipboard first, the legacy copy when the clipboard refuses, and false
// (the button then selects the box for Ctrl+C) only when neither took the text.
{
  const { copyText, COPIED, COPY_BY_HAND, NOTHING_TO_COPY } = await import("../src/shell/copy.ts");
  const written = [];
  assert.equal(await copyText("claude mcp add", { clipboard: { writeText: async (text) => { written.push(text); } }, execCopy: () => assert.fail("not needed") }), true);
  assert.deepEqual(written, ["claude mcp add"]);
  const legacy = [];
  assert.equal(await copyText("x", { clipboard: { writeText: async () => { throw new Error("Document is not focused."); } }, execCopy: (text) => { legacy.push(text); return true; } }), true);
  assert.deepEqual(legacy, ["x"], "a refused clipboard falls back to the legacy copy");
  assert.equal(await copyText("x", { clipboard: null, execCopy: () => false }), false);
  assert.equal(await copyText("x", { clipboard: null, execCopy: () => { throw new Error("no"); } }), false);
  assert.equal(await copyText("", { clipboard: { writeText: async () => assert.fail("nothing to copy") } }), false);
  assert.ok(COPIED && COPY_BY_HAND && NOTHING_TO_COPY);
  // Both MCP panels (Cài đặt › Agent AI and Phim tài liệu › Claude) go through it, with the box to select.
  for (const path of ["../src/features/agent/view.ts", "../src/features/docu/view.ts"]) {
    const source = readFileSync(new URL(path, import.meta.url), "utf8");
    assert.equal((source.match(/wireCopyButton\(\$\(button\), \(\) => \$<HTMLTextAreaElement>\(field\)\.value, idle, \(\) => \$<HTMLTextAreaElement>\(field\)\)/g) ?? []).length, 1, path);
    assert.doesNotMatch(source, /navigator\.clipboard/, `${path} copies only through wireCopyButton`);
  }
}

console.log("agent tests passed");
