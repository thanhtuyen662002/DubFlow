/**
 * The SKU match gate on the Bán hàng page (ADR-0065, #1109): each photo or clip of a project is compared with the
 * project's reference photos by the user's vision AI (`engine/dubflow/product/match.py`, started by the host).
 *
 * The checks and the reference photos are written only by the host (`product_match.rs`); the page shows them and asks
 * for the user's explicit confirmation where the gate would stop a render. {@link blockedBy} is the host's own rule
 * (`product_match.rs::blocked`): footage from outside the user's folders must be MATCH or WARNING, or confirmed.
 */
import { pathKey } from "./project.ts";

export type MatchStatus = "UNCHECKED" | "MATCH" | "WARNING" | "MISMATCH" | "ERROR" | "SKIPPED";
export type FootageMatch = { id: string; path: string; origin: string; use: boolean; status: MatchStatus; reason: string; confidence: number; override: boolean };
export type Reference = { file: string; sha256: string; w: number; h: number };
export type MatchProgress = { state: "NONE" | "RUNNING" | "COMPLETED" | "FAILED" | "CANCELLED"; done: number; total: number; message: string; errorCode: string };
export type MatchRequest = { id: string; projectDir: string; footageIds: string[] | null };

/** Where footage came from when the gate requires its check (`match.py::EXTERNAL_ORIGINS`). */
export const EXTERNAL_ORIGINS: readonly string[] = ["discover", "1688", "taobao", "queue", "shopee"];
export const CONFIRM_RENDER = "Tôi đã tự kiểm tra khớp mẫu, vẫn dựng";
export const CONFIRM_USE = "Tôi đã tự kiểm tra khớp mẫu, vẫn dùng";
const STATUSES: readonly MatchStatus[] = ["UNCHECKED", "MATCH", "WARNING", "MISMATCH", "ERROR", "SKIPPED"];

const record = (value: unknown): Record<string, unknown> => (value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {});
const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);
const text = (value: unknown): string => (typeof value === "string" ? value : "");

/** The project's photos and clips with their checks, by lower-case path. */
export function matchesOf(project: unknown): Map<string, FootageMatch> {
  const found = new Map<string, FootageMatch>();
  for (const item of list(record(project).footage_items).map(record)) {
    const path = text(item.path);
    if (!path) continue;
    const check = record(item.match);
    const status = STATUSES.find((known) => known === check.status) ?? "UNCHECKED";
    found.set(pathKey(path), {
      id: text(item.id), path, origin: text(item.origin) || "local", use: item.use !== false, status, reason: text(check.reason_vi),
      confidence: typeof check.confidence === "number" ? check.confidence : 0, override: check.override === true,
    });
  }
  return found;
}

export function referencesOf(project: unknown): Reference[] {
  return list(record(project).reference_images).map(record).filter((item) => /^reference\/[A-Za-z0-9._-]+$/.test(text(item.file)))
    .map((item) => ({ file: text(item.file), sha256: text(item.sha256), w: Number(item.w) || 0, h: Number(item.h) || 0 }));
}

/** A reference photo's file on disk, inside the project folder. */
export function referencePath(dir: string, file: string): string {
  return `${dir.replace(/[\\/]+$/, "")}\\${file.replace(/\//g, "\\")}`;
}

/** The label on a photo or clip; null when there is nothing to say (no reference photos, nothing checked). */
export function badge(match: FootageMatch | undefined, hasReferences: boolean): { text: string; kind: "ok" | "warn" | "bad" | "none" } | null {
  if (!match) return null;
  if (match.override && match.status !== "MATCH") return { text: "Đã tự xác nhận", kind: "ok" };
  switch (match.status) {
    case "MATCH": return { text: "Khớp mẫu", kind: "ok" };
    case "WARNING": return { text: "Cần xem lại", kind: "warn" };
    case "MISMATCH": return { text: "Không khớp", kind: "bad" };
    case "ERROR": return { text: "Lỗi kiểm định", kind: "bad" };
    default: return hasReferences ? { text: "Chưa kiểm định", kind: "none" } : null;
  }
}

/** The tooltip of a label: the AI's reason and how sure it was. */
export function badgeTitle(match: FootageMatch): string {
  const sure = match.status === "MATCH" || match.status === "WARNING" || match.status === "MISMATCH" ? ` (độ tin cậy ${match.confidence}/1000)` : "";
  const confirmed = match.override ? " Bạn đã tự xác nhận khớp mẫu." : "";
  return `${match.reason || "Chưa kiểm định khớp mẫu SKU."}${sure}${confirmed}`.trim();
}

/** The photos and clips among `visuals` a render would be stopped for (the host's rule, `product_match.rs::blocked`). */
export function blockedBy(project: unknown, visuals: readonly string[]): FootageMatch[] {
  if (!referencesOf(project).length) return [];
  const matches = matchesOf(project);
  return visuals.map((path) => matches.get(pathKey(path))).filter((match): match is FootageMatch => Boolean(match))
    .filter((match) => EXTERNAL_ORIGINS.includes(match.origin) && !match.override && match.status !== "MATCH" && match.status !== "WARNING");
}

export function parseMatchStatus(value: unknown): MatchProgress {
  const status = record(value);
  const state = (["RUNNING", "COMPLETED", "FAILED", "CANCELLED"] as const).find((known) => known === status.state) ?? "NONE";
  const number = (item: unknown): number => (typeof item === "number" && Number.isFinite(item) ? item : 0);
  return { state, done: number(status.done), total: number(status.total), message: text(status.message).slice(0, 400), errorCode: text(status.error_code) };
}

/** take_inbox's match check requests (inbox.rs already checked them), checked again. */
export function parseMatchRequests(value: unknown): MatchRequest[] {
  return list(value).map(record).filter((item) => item.kind === "product_match" && /^mcp-[0-9a-z-]{8,64}$/.test(text(item.id)) && text(item.project_dir))
    .map((item) => ({
      id: text(item.id), projectDir: text(item.project_dir),
      footageIds: Array.isArray(item.footage_ids) ? item.footage_ids.filter((id): id is string => typeof id === "string" && /^f-[0-9a-f]{8}$/i.test(id)) : null,
    }));
}

/** An agent's product render with Tối ưu hậu kỳ (#1115) or the profile's cloud voice (Issue #1147), MCP
 * create_product_video through the inbox: the page's request as `product.rs` reads it, without the app's own choices
 * (inbox.rs::RENDER_KEYS), and the run's own voice service and key. */
export type RenderRequest = {
  id: string; request: Record<string, unknown>;
  voiceService: "profile" | "vibi" | "elevenlabs" | null; voiceKey: number | null;
};

/** The request keys an agent may send (inbox.rs::RENDER_KEYS). */
export const RENDER_KEYS: readonly string[] = ["name", "price", "voiceId", "variants", "visuals", "music", "musicVolume", "background",
  "template", "features", "focus", "speed", "outputRoot", "mastering", "projectDir", "cleanFootage", "audio", "cta", "subtitles",
  "priceDisplay", "safeArea"];

/** take_inbox's product render requests (inbox.rs already checked them), checked again. */
export function parseRenderRequests(value: unknown): RenderRequest[] {
  return list(value).map(record).filter((item) => item.kind === "product_render" && /^mcp-[0-9a-z-]{8,64}$/.test(text(item.id))
    && !!item.request && typeof item.request === "object" && !Array.isArray(item.request)
    && Object.keys(item.request as object).every((key) => RENDER_KEYS.includes(key)))
    .map((item) => ({ id: text(item.id), request: item.request as Record<string, unknown>, ...runVoice(item) }));
}

/** A run's own cloud voice from the inbox (inbox.rs::run_voice): "profile" follows the tool's switch. */
export function runVoice(item: Record<string, unknown>): { voiceService: "profile" | "vibi" | "elevenlabs" | null; voiceKey: number | null } {
  const service = item.voice_service === "profile" || item.voice_service === "vibi" || item.voice_service === "elevenlabs" ? item.voice_service : null;
  const key = typeof item.voice_key === "number" && Number.isInteger(item.voice_key) && item.voice_key >= 1 && item.voice_key <= 10 ? item.voice_key : null;
  return { voiceService: service, voiceKey: service ? key : null };
}

/** "2/5 ảnh và clip" while a check runs. */
export function progressText(progress: MatchProgress): string {
  return progress.state === "RUNNING" && progress.total ? `${progress.message} (${progress.done}/${progress.total})` : progress.message;
}
