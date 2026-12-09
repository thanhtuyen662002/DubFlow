import { parseMcp, parseMcpActivity, readable } from "../docu/model.ts";
import { AGENT_NAV, agentRows, agentStatus, PAGE_NAMES, rowsSummary } from "./model.ts";
import { wireCopyButton } from "../../shell/copy.ts";

type Invoke = <T>(command: string, args?: Record<string, unknown>) => Promise<T>;

const $ = <T extends HTMLElement = HTMLElement>(selector: string): T => {
  const element = document.querySelector<T>(selector);
  if (!element) throw new Error(`Missing element ${selector}`);
  return element;
};

function element<K extends keyof HTMLElementTagNameMap>(tag: K, className: string, text = ""): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

/**
 * Cài đặt › Agent AI (MCP) (Issue #1004): what the agent is doing first (the call running now, where and for how
 * long, then the last calls with their page, project and outcome), and how to connect Claude to all of DubFlow
 * folded below. The same host commands as the Phim tài liệu page's panel. `openPage` goes to a rail page.
 */
export function mountAgentSettings(invoke: Invoke, openPage?: (nav: (typeof AGENT_NAV)[number]) => void): void {
  const pane = $("#settings-pane-agent");
  const connect = $<HTMLDetailsElement>("#agent-mcp-connect");
  for (const [button, field, idle] of [["#agent-mcp-copy-code", "#agent-mcp-code", "Sao chép lệnh"],
    ["#agent-mcp-copy-desktop", "#agent-mcp-desktop", "Sao chép cấu hình"]] as const) {
    wireCopyButton($(button), () => $<HTMLTextAreaElement>(field).value, idle, () => $<HTMLTextAreaElement>(field));
  }
  void invoke("docu_mcp_connection").then((value) => {
    const connection = parseMcp(value);
    if (!connection) return;
    $<HTMLTextAreaElement>("#agent-mcp-code").value = connection.claudeCode;
    $<HTMLTextAreaElement>("#agent-mcp-desktop").value = connection.claudeDesktop;
  }).catch(() => {
    $("#agent-mcp-connect-note").textContent = "Bản DubFlow này không có máy chủ MCP đi kèm.";
  });

  const openButton = $<HTMLButtonElement>("#agent-mcp-open");
  let openNav: (typeof AGENT_NAV)[number] | null = null;
  openButton.addEventListener("click", () => { if (openNav) openPage?.(openNav); });
  // The connection steps start open until the agent has been seen once; after that the user's choice stands.
  let connectDecided = false;

  async function poll(): Promise<void> {
    if (pane.hidden || pane.closest<HTMLElement>("[hidden]")) return;
    let activity = null;
    try {
      activity = parseMcpActivity(await invoke("docu_mcp_activity"));
    } catch {
      return;
    }
    const status = agentStatus(activity, Date.now(), readable);
    $("#agent-mcp-status").dataset.state = status.state;
    $("#agent-mcp-current").textContent = status.title;
    $("#agent-mcp-detail").textContent = status.detail;
    openNav = openPage ? status.nav : null;
    openButton.hidden = openNav === null;
    if (openNav) openButton.textContent = `Mở ${PAGE_NAMES[openNav]}`;
    if (!connectDecided) {
      connect.open = status.state === "never";
      connectDecided = true;
    }
    const rows = agentRows(activity, readable);
    $("#agent-mcp-count").textContent = rowsSummary(rows);
    $("#agent-mcp-empty").hidden = rows.length > 0;
    $("#agent-mcp-recent").replaceChildren(...rows.map((row) => {
      const item = element("li", row.failed ? "failed" : "done");
      const time = element("time", "", row.time);
      const page = element("span", "agent-mcp-page", row.page);
      const call = element("div", "agent-mcp-call");
      call.append(element("span", "agent-mcp-label", row.label));
      const about = [row.project, row.note].filter(Boolean).join(" · ");
      if (about) call.append(element("small", "", about));
      const state = element("span", "agent-mcp-state", row.failed ? "Lỗi" : "Xong");
      item.append(time, page, call, state);
      return item;
    }));
  }
  window.setInterval(() => void poll(), 3000);
  // Opening the tab shows the latest at once.
  $("#settings-tab-agent").addEventListener("click", () => window.setTimeout(() => void poll(), 0));
}
