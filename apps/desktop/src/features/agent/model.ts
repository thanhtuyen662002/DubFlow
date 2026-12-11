import type { McpActivity } from "../docu/model.ts";

/**
 * DubFlow's MCP server drives the whole app (#994–#1002): which page each of its tools works on, so the rail's busy
 * dot sits where Claude is working (Issue #1004). A tool missing here is a Phim tài liệu tool.
 */
const PAGES: ReadonlyArray<readonly [string, readonly string[]]> = [
  ["nav-discover", ["search_sources", "list_footage_suffixes", "get_trends", "suggest_keywords", "discover_videos", "download_video"]],
  ["nav-product", ["list_vietnamese_voices", "create_product_video", "get_product_video", "list_product_videos", "list_product_projects",
    "get_product_project", "create_product_project", "update_product_project", "verify_product_match", "export_product_post_package",
    "list_affiliate_candidates", "mark_affiliate_candidate"]],
  ["nav-queue", ["queue_dubbing_job", "get_dubbing_job", "list_dubbing_jobs", "list_dubbed_videos", "get_dubbed_video", "make_shorts",
    "make_landscape_16x9", "package_video", "get_video_job", "cancel_video_job", "suggest_post"]],
  ["nav-compilation", ["create_compilation", "get_compilation", "list_compilations"]],
  ["nav-edit", ["get_edit", "save_edit", "get_edit_job"]],
];

/** The rail items a busy dot can sit on. */
export const AGENT_NAV = ["nav-discover", "nav-product", "nav-queue", "nav-compilation", "nav-edit", "nav-docu"] as const;

export function navOfTool(tool: string | null | undefined): (typeof AGENT_NAV)[number] {
  const found = PAGES.find(([, tools]) => tools.includes(String(tool)));
  return (found?.[0] ?? "nav-docu") as (typeof AGENT_NAV)[number];
}

/** "14:05" for a call's ISO time (local), "" when there is none. */
export function callTime(iso: string | undefined): string {
  const at = Date.parse(String(iso ?? ""));
  if (Number.isNaN(at)) return "";
  const date = new Date(at);
  return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
}

type AgentNav = (typeof AGENT_NAV)[number];

/** The rail's names for the pages an agent works on. */
export const PAGE_NAMES: Readonly<Record<AgentNav, string>> = {
  "nav-discover": "Khám phá", "nav-product": "Bán hàng", "nav-queue": "Lồng tiếng", "nav-compilation": "Ghép video",
  "nav-edit": "Chỉnh sửa", "nav-docu": "Phim tài liệu",
};

/** A project's folder name from its path, "" for none. */
export function projectName(path: string | null | undefined): string {
  return String(path ?? "").split(/[\\/]+/).filter(Boolean).at(-1) ?? "";
}

/** How long since an ISO time: "12 giây", "3 phút", "1 giờ 5 phút"; "" when it is unknown. */
export function elapsed(iso: string | undefined, now: number): string {
  const at = Date.parse(String(iso ?? ""));
  if (Number.isNaN(at)) return "";
  const seconds = Math.max(0, Math.round((now - at) / 1000));
  if (seconds < 60) return `${seconds} giây`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} phút`;
  const hours = Math.floor(minutes / 60);
  return minutes % 60 ? `${hours} giờ ${minutes % 60} phút` : `${hours} giờ`;
}

/** The calls shown under "Gần đây". */
export const RECENT_SHOWN = 15;

/** One finished call, as the Agent pane lists it; `client` is the agent that sent it ("Codex", "Claude", or ""). */
export type AgentRow = { time: string; nav: AgentNav; page: string; label: string; project: string; failed: boolean; note: string; client: string };

/**
 * The last calls, newest first: when, on which page, what (in plain words), for which project, and how it ended. A
 * failed call shows its error in full and a finished one its next step, so neither hides behind a hover.
 */
export function agentRows(activity: McpActivity | null, label: (text: string) => string): AgentRow[] {
  return (activity?.recent ?? []).slice(0, RECENT_SHOWN).map((call) => {
    const nav = navOfTool(call.tool);
    return { time: callTime(call.finished ?? call.started), nav, page: PAGE_NAMES[nav], label: label(call.label),
      project: projectName(call.project), failed: call.state === "failed", note: call.message.trim(), client: call.client ?? "" };
  });
}

/** What the agent is doing, in the pane's status card. */
export type AgentStatus = { state: "never" | "busy" | "idle"; title: string; detail: string; nav: AgentNav | null };

export function agentStatus(activity: McpActivity | null, now: number, label: (text: string) => string): AgentStatus {
  if (!activity) {
    return { state: "never", title: "Chưa có hoạt động nào từ agent.", nav: null,
      detail: "Kết nối Claude hoặc Codex theo hướng dẫn bên dưới, rồi nhờ agent làm việc trong DubFlow: việc đang làm sẽ hiện ở đây." };
  }
  const current = activity.current;
  if (current) {
    const nav = navOfTool(current.tool);
    const since = [callTime(current.started) && `bắt đầu ${callTime(current.started)}`, elapsed(current.started, now) && `đã chạy ${elapsed(current.started, now)}`]
      .filter(Boolean).join(", ");
    return { state: "busy", title: `${current.client ? `${current.client} đang làm` : "Đang làm"}: ${label(current.label)}`, nav,
      detail: [PAGE_NAMES[nav], projectName(current.project), since].filter(Boolean).join(" · ") };
  }
  const last = activity.recent[0];
  return { state: "idle", title: "Không làm gì lúc này.", nav: last ? navOfTool(last.tool) : null,
    detail: last ? `Lệnh cuối${last.client ? ` của ${last.client}` : ""} lúc ${callTime(last.finished ?? last.started)} (${PAGE_NAMES[navOfTool(last.tool)]}): ${label(last.label)}` : "Agent đã kết nối, chưa gửi lệnh nào." };
}

/**
 * Codex (the ChatGPT desktop app, Codex CLI and its IDE extension share `~/.codex/config.toml`): whether it runs this
 * DubFlow with every tool and no prompt (`current`), asks first or leaves tools out (`limited`), runs another
 * DubFlow (`other`, with its `version`), has no DubFlow (`missing`) or its file could not be read (`unreadable`).
 */
export type CodexState = { state: "current" | "limited" | "other" | "missing" | "unreadable"; path: string; version: string; error: string };
export type CodexConnection = { config: string; codex: CodexState | null };

const CODEX_STATES = ["current", "limited", "other", "missing", "unreadable"] as const;

export function parseCodexState(value: unknown): CodexState | null {
  const info = value && typeof value === "object" ? value as Record<string, unknown> : null;
  const state = CODEX_STATES.find((name) => name === info?.state);
  if (!info || !state) return null;
  const text = (key: string) => typeof info[key] === "string" ? info[key] as string : "";
  return { state, path: text("path"), version: text("version"), error: text("error") };
}

/** The host's `codex_mcp_connection`: the table to paste and what Codex reads now. */
export function parseCodexConnection(value: unknown): CodexConnection | null {
  const info = value && typeof value === "object" ? value as Record<string, unknown> : null;
  return info && typeof info.config === "string" && info.config ? { config: info.config, codex: parseCodexState(info.codex) } : null;
}

/** What the Codex row says, and its button: add, update or write again. */
export function codexView(codex: CodexState | null): { text: string; action: string } {
  const where = codex?.path || "~/.codex/config.toml";
  switch (codex?.state) {
    case "current":
      return { text: "Codex đã kết nối với bản DubFlow này, toàn quyền: mọi công cụ, chạy không cần hỏi lại.", action: "Ghi lại vào Codex" };
    case "limited":
      return { text: "Codex đang chạy DubFlow này nhưng chưa toàn quyền (hỏi trước khi chạy, thiếu công cụ hoặc đang tắt). Bấm Cập nhật Codex để mở hết.",
        action: "Cập nhật Codex" };
    case "other":
      return { text: `Codex đang chạy ${codex.version ? `DubFlow ${codex.version}` : "một bản DubFlow khác"}. Bấm Cập nhật Codex để dùng bản này.`,
        action: "Cập nhật Codex" };
    case "unreadable":
      return { text: `Không đọc được ${where}${codex.error ? `: ${codex.error}` : ""}`, action: "Thêm vào Codex" };
    default:
      return { text: `Codex chưa có DubFlow. Bấm Thêm vào Codex (DubFlow ghi vào ${where}, giữ nguyên phần còn lại) hoặc tự dán cấu hình dưới đây vào tệp đó.`,
        action: "Thêm vào Codex" };
  }
}

/** The answer to "Thêm vào Codex": where it was written, the backup, and what Codex reads now. */
export function codexInstalled(value: unknown): { said: string; codex: CodexState | null } {
  const info = value && typeof value === "object" ? value as Record<string, unknown> : {};
  const path = typeof info.path === "string" ? info.path : "config.toml";
  const backup = typeof info.backup === "string" && info.backup ? ` (bản trước: ${info.backup})` : "";
  return { said: `Đã ghi vào ${path}${backup}. Mở lại Codex hoặc ứng dụng ChatGPT để dùng.`, codex: parseCodexState(info.codex) };
}

/** "8 lệnh gần nhất · 1 lỗi" over the rows shown. */
export function rowsSummary(rows: readonly AgentRow[]): string {
  if (!rows.length) return "";
  const failed = rows.filter((row) => row.failed).length;
  return `${rows.length} lệnh gần nhất${failed ? ` · ${failed} lỗi` : ""}`;
}
