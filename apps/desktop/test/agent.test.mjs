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
for (const id of ["settings-tab-agent", "settings-pane-agent", "agent-mcp-code", "agent-mcp-desktop", "agent-mcp-codex", "agent-mcp-codex-install",
  "agent-mcp-copy-codex", "agent-mcp-codex-state", "agent-mcp-antigravity", "agent-mcp-antigravity-install", "agent-mcp-copy-antigravity",
  "agent-mcp-antigravity-state", "agent-mcp-antigravity-field", "agent-mcp-current", "agent-mcp-recent"]) {
  assert.ok(html.includes(`id="${id}"`), id);
}

assert.equal(callTime("not a time"), "");
assert.equal(callTime(undefined), "");
assert.match(callTime("2026-11-28T10:05:00Z"), /^\d{2}:\d{2}$/);

// Cài đặt › Agent AI (MCP) shows what the agent is doing first: a status card (now, where, for how long), then its
// last calls with page, project and outcome; the connection steps are folded below.
{
  const { agentRows, agentStatus, elapsed, PAGE_NAMES, projectName, RECENT_SHOWN, rowsSummary } = await import("../src/features/agent/model.ts");
  const label = (text) => text.replace("sc_022", "cảnh 22");
  for (const id of AGENT_NAV) assert.ok(html.includes(`<span>${PAGE_NAMES[id]}</span>`), `${id} is named as on the rail`);
  assert.equal(projectName("D:\\Docu\\Phim tai lieu - Three Gorges\\"), "Phim tai lieu - Three Gorges");
  assert.equal(projectName("/runs/run-1"), "run-1");
  assert.equal(projectName(null), "");
  const at = Date.parse("2026-12-09T10:00:00Z");
  assert.equal(elapsed("2026-12-09T09:59:48Z", at), "12 giây");
  assert.equal(elapsed("2026-12-09T09:57:00Z", at), "3 phút");
  assert.equal(elapsed("2026-12-09T08:55:00Z", at), "1 giờ 5 phút");
  assert.equal(elapsed("2026-12-09T08:00:00Z", at), "2 giờ");
  assert.equal(elapsed("later", at), "");

  const never = agentStatus(null, at, label);
  assert.equal(never.state, "never");
  assert.equal(never.nav, null);
  assert.match(never.detail, /Kết nối Claude, Codex hoặc Antigravity/);
  const call = (tool, text, extra = {}) => ({ tool, label: text, project: null, started: "2026-12-09T09:59:00Z", message: "", ...extra });
  const busy = agentStatus({ updated: "x", current: call("render_rough_cut", "Dựng bản nháp", { project: "D:\\Docu\\Đập Tam Hiệp", started: "2026-12-09T09:59:48Z" }), recent: [] }, at, label);
  assert.equal(busy.state, "busy");
  assert.equal(busy.title, "Đang làm: Dựng bản nháp");
  assert.equal(busy.nav, "nav-docu");
  assert.match(busy.detail, /^Phim tài liệu · Đập Tam Hiệp · bắt đầu \d{2}:\d{2}, đã chạy 12 giây$/);
  // The agent that sent the call (Codex, Claude) is named once its server knows it (1.2.32 on).
  const codexBusy = agentStatus({ updated: "x", current: call("render_rough_cut", "Dựng bản nháp", { client: "Codex" }), recent: [] }, at, label);
  assert.equal(codexBusy.title, "Codex đang làm: Dựng bản nháp");
  const recent = [
    call("replace_timeline_clip", "Thay lát cắt sc_022", { finished: "2026-12-09T09:59:30Z", state: "done", project: "D:\\Docu\\Đập", message: "Dựng lại bản nháp để thấy thay đổi" }),
    call("discover_videos", "Tìm video trên bilibili", { state: "failed", message: "bilibili: Platform requires verification in its browser." }),
  ];
  const idle = agentStatus({ updated: "x", current: null, recent }, at, label);
  assert.equal(idle.state, "idle");
  assert.equal(idle.nav, "nav-docu", "the last call's page");
  assert.match(idle.detail, /^Lệnh cuối lúc \d{2}:\d{2} \(Phim tài liệu\): Thay lát cắt cảnh 22$/);
  assert.equal(agentStatus({ updated: "x", current: null, recent: [] }, at, label).detail, "Agent đã kết nối, chưa gửi lệnh nào.");
  assert.match(agentStatus({ updated: "x", current: null, recent: [{ ...recent[0], client: "Codex" }] }, at, label).detail, /^Lệnh cuối của Codex lúc \d{2}:\d{2} \(Phim tài liệu\)/);

  const rows = agentRows({ updated: "x", current: null, recent }, label);
  assert.deepEqual(rows.map(({ time, ...row }) => row), [
    { nav: "nav-docu", page: "Phim tài liệu", label: "Thay lát cắt cảnh 22", project: "Đập", failed: false, note: "Dựng lại bản nháp để thấy thay đổi", client: "" },
    { nav: "nav-discover", page: "Khám phá", label: "Tìm video trên bilibili", project: "", failed: true, note: "bilibili: Platform requires verification in its browser.", client: "" },
  ]);
  assert.ok(rows.every((row) => /^\d{2}:\d{2}$/.test(row.time)));
  assert.equal(rowsSummary(rows), "2 lệnh gần nhất · 1 lỗi");
  assert.equal(rowsSummary(rows.slice(0, 1)), "1 lệnh gần nhất");
  assert.equal(rowsSummary([]), "");
  assert.equal(agentRows({ updated: "x", current: null, recent: Array.from({ length: 30 }, () => recent[0]) }, label).length, RECENT_SHOWN);
  assert.deepEqual(agentRows(null, label), []);

  // The pane's order: status card, Gần đây, then the folded connection with each copy button beside its box.
  const pane = html.slice(html.indexOf('id="settings-pane-agent"'), html.indexOf('id="settings-pane-update"'));
  const order = ["agent-mcp-status", "agent-mcp-recent", "agent-mcp-connect", "agent-mcp-code", "agent-mcp-desktop", "agent-mcp-codex-install", "agent-mcp-codex-state",
    "agent-mcp-codex", "agent-mcp-antigravity-install", "agent-mcp-antigravity-state", "agent-mcp-antigravity"].map((id) => pane.indexOf(`id="${id}"`));
  assert.ok(order.every((index, i) => index > 0 && (i === 0 || index > order[i - 1])), `pane order ${order}`);
  assert.match(pane, /<details id="agent-mcp-connect"/);
  assert.match(pane, /<strong id="agent-mcp-current" role="status" aria-live="polite">/, "only the title is announced, not the ticking time");
  const view = readFileSync(new URL("../src/features/agent/view.ts", import.meta.url), "utf8");
  assert.match(view, /connect\.open = status\.state === "never"/, "the connection opens only until the agent has been seen");
  const main = readFileSync(new URL("../src/main.ts", import.meta.url), "utf8");
  assert.match(main, /mountAgentSettings\(invoke, \(nav\) => \{\r?\n  closeSettings\(\);\r?\n  \$\(`#\$\{nav\}`\)\.click\(\);/);
  assert.match(main, /item\.title = id === busy \? `\$\{client \|\| "Agent"\} đang làm: \$\{label\}`/, "the rail names the agent at work");
  // Each one-click agent asks the host for <client>_mcp_connection and <client>_mcp_install.
  assert.match(view, /invoke\(`\$\{client\}_mcp_connection`\)/);
  assert.match(view, /invoke\(`\$\{client\}_mcp_install`\)/);
}

// The MCP server names the agent of each call (Codex, Claude); older servers name none.
{
  const { parseMcpActivity } = await import("../src/features/docu/model.ts");
  const activity = parseMcpActivity({ updated: "x", current: { tool: "narrate", label: "Tạo lời đọc", started: "t", client: " Codex " },
    recent: [{ tool: "narrate", label: "Tạo lời đọc", started: "t", state: "done" }, { tool: "narrate", label: "x", started: "t", client: 7 }] });
  assert.equal(activity.current.client, "Codex");
  assert.equal(activity.recent[0].client, undefined);
  assert.equal(activity.recent[1].client, undefined, "only a name");
}

// Codex (ChatGPT app, Codex CLI, IDE extension share ~/.codex/config.toml) and Antigravity (app, CLI, IDE read
// ~/.gemini/config/mcp_config.json and need mcp(dubflow/*) allowed): one click writes DubFlow's server with every tool and
// no prompt; the row says whether the agent runs this DubFlow, another one, or with less than full access.
{
  const { clientInstalled, clientView, MCP_CLIENTS, parseClientConnection, parseClientState } = await import("../src/features/agent/model.ts");
  assert.deepEqual(MCP_CLIENTS, ["codex", "antigravity"]);
  const path = "C:\\Users\\u\\.codex\\config.toml";
  assert.deepEqual(parseClientState({ state: "other", path, version: "1.2.30" }), { state: "other", path, version: "1.2.30", error: "", held: false });
  assert.equal(parseClientState({ state: "limited", path, held: true }).held, true);
  assert.equal(parseClientState({ state: "everything" }), null);
  assert.equal(parseClientState(null), null);
  const connection = parseClientConnection("codex", { config: "[mcp_servers.dubflow]\n", codex: { state: "missing", path } });
  assert.equal(connection.config, "[mcp_servers.dubflow]\n");
  assert.equal(connection.state.state, "missing");
  assert.equal(parseClientConnection("antigravity", { config: "{}", codex: { state: "current" } }).state, null, "each agent reads its own key");
  assert.equal(parseClientConnection("codex", { config: "" }), null);
  assert.equal(parseClientConnection("codex", { config: "x" }).state, null, "an unknown state shows the add button");
  const at = (state, extra = {}) => ({ state, path, version: "1.2.32", error: "", held: false, ...extra });
  assert.equal(clientView("codex", at("current")).action, "Ghi lại vào Codex");
  assert.match(clientView("codex", at("current")).text, /^Codex đã kết nối .*toàn quyền: mọi công cụ, chạy không cần hỏi lại/);
  assert.match(clientView("codex", at("other", { version: "1.2.30" })).text, /^Codex đang chạy DubFlow 1\.2\.30\./);
  assert.equal(clientView("codex", at("other")).action, "Cập nhật Codex");
  assert.equal(clientView("codex", at("limited")).action, "Cập nhật Codex");
  assert.match(clientView("codex", at("unreadable", { error: "sai cú pháp" })).text, /Không đọc được .*config\.toml: sai cú pháp$/);
  assert.match(clientView("codex", null).text, /Codex chưa có DubFlow\. Bấm Thêm vào Codex \(DubFlow ghi vào ~\/\.codex\/config\.toml,/);
  assert.equal(clientView("codex", null).action, "Thêm vào Codex");
  assert.match(clientView("antigravity", null).text, /^Antigravity chưa có DubFlow\. Bấm Thêm vào Antigravity \(DubFlow ghi vào ~\/\.gemini\/config\/mcp_config\.json và cho phép mcp\(dubflow\/\*\)/);
  assert.equal(clientView("antigravity", null).action, "Thêm vào Antigravity");
  assert.match(clientView("antigravity", at("limited")).text, /chưa toàn quyền \(chưa cho phép mcp\(dubflow\/\*\)/);
  assert.match(clientView("antigravity", at("limited", { held: true })).text, /quy tắc Ask hoặc Deny của bạn .*Settings › Permissions của Antigravity/,
    "a rule the user set is theirs to change: DubFlow does not remove it");
  assert.equal(clientView("antigravity", at("current")).action, "Ghi lại vào Antigravity");
  const done = clientInstalled("codex", { path, backup: `${path}.dubflow-bak`, replaced: true, codex: { state: "current", path, version: "1.2.32" } });
  assert.match(done.said, /^Đã ghi vào .*config\.toml \(bản trước: .*config\.toml\.dubflow-bak\)\. Mở lại Codex/);
  assert.equal(done.state.state, "current");
  assert.doesNotMatch(clientInstalled("codex", { path, backup: null, codex: null }).said, /bản trước/);
  const gemini = "C:\\Users\\u\\.gemini\\config";
  const added = clientInstalled("antigravity", { path: `${gemini}\\mcp_config.json`, backup: null, grant: "mcp(dubflow/*)",
    allowed_in: [`${gemini}\\config.json`], antigravity: { state: "current", path: `${gemini}\\mcp_config.json`, version: "1.2.34" } });
  assert.match(added.said, /^Đã ghi vào .*mcp_config\.json; cho phép mcp\(dubflow\/\*\) trong .*config\.json\. Mở lại Antigravity/);
  assert.equal(added.state.state, "current");
}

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
