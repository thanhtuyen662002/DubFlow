import { formatFeatures, parseFeatures, SPEEDS, type Focus, type MediaItem } from "./model.ts";
import { DEFAULT_ACCENT, DEFAULT_PANEL, hexColour, isCtaPosition, type CtaPosition } from "./sound_look.ts";
import { normalizeSubtitleOptions, type SubtitleOptions } from "./subtitles.ts";
import type { PriceDisplay } from "./layout.ts";

/**
 * Bán hàng SKU projects (ADR-0065): what the page holds for one product, kept in `product.json` in the project's folder
 * and saved as the user works. The host (`product_project.rs`) checks and stores every value; this side maps the page to
 * the project and back, refuses links off the allowlist before sending them, and merges a change made elsewhere (an MCP
 * client) instead of overwriting it.
 */

type Invoke = <T>(command: string, args?: Record<string, unknown>) => Promise<T>;

/** The project the page had open, reopened when the app starts again. */
export const OPEN_PROJECT_KEY = "dubflow.product.openProject.v1";
export const SAVE_DELAY_MS = 800;

export type Platform = "shopee" | "tiktok_shop" | "manual";
export const PLATFORMS: ReadonlyArray<{ id: Platform; label: string }> = [
  { id: "manual", label: "Tự nhập" }, { id: "shopee", label: "Shopee" }, { id: "tiktok_shop", label: "TikTok Shop" },
];

/** The owner's allowlists (ADR-0065), the same as `product_project.rs` and `product/project.py`. */
export const SHOPEE_HOSTS = ["shopee.vn", "*.shopee.vn", "s.shopee.vn", "shope.ee", "shp.ee", "vn.shp.ee", "coll.shopee.vn", "affiliate.shopee.vn",
  "shopee.com.vn"] as const;
export const TIKTOK_HOSTS = ["*.tiktok.com", "vt.tiktok.com", "vm.tiktok.com", "shop.tiktok.com", "seller-vn.tiktok.com", "affiliate.tiktok.com",
  "affiliate-vn.tiktok.com"] as const;
export const SOURCE_HOSTS = ["1688.com", "*.1688.com", "taobao.com", "*.taobao.com", "tmall.com", "*.tmall.com"] as const;
export const PRODUCT_LINK_HOSTS: readonly string[] = [...SHOPEE_HOSTS, ...TIKTOK_HOSTS, ...SOURCE_HOSTS];
export const AFFILIATE_LINK_HOSTS: readonly string[] = [...SHOPEE_HOSTS, ...TIKTOK_HOSTS];
/** Where reference photos may be downloaded from (the image CDNs of those pages). */
export const MEDIA_HOSTS = ["*.susercontent.com", "cf.shopee.vn", "*.tiktokcdn.com", "*.tiktokcdn-us.com", "*.tiktokcdn-eu.com", "*.ibyteimg.com",
  "*.ttwstatic.com", "*.alicdn.com", "cloud.video.taobao.com"] as const;

const WHITE_SPACE = "\\t\\n\\v\\f\\r \\u0085\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000";
const EDGE_SPACE = new RegExp(`^[${WHITE_SPACE}]+|[${WHITE_SPACE}]+$`, "g");
const ANY_SPACE = new RegExp(`[${WHITE_SPACE}]`);

export function hostAllowed(host: string, patterns: readonly string[]): boolean {
  return patterns.some((pattern) => pattern.startsWith("*.")
    ? host.length > pattern.length - 1 && host.endsWith(pattern.slice(1))
    : host === pattern);
}

/**
 * An https link on `patterns`, read on the text the way the host reads it: `https://`, a host of ASCII letters, digits,
 * dots and hyphens (no user, password, port or percent-encoding), no whitespace, control character or backslash, at
 * most 2048 bytes. `""` stays empty; anything else is null.
 */
export function allowedUrl(value: unknown, patterns: readonly string[]): string | null {
  const text = (typeof value === "string" ? value : "").replace(EDGE_SPACE, "");
  if (!text) return "";
  if (new TextEncoder().encode(text).length > 2048 || ANY_SPACE.test(text) || /[\p{Cc}\\]/u.test(text)) return null;
  if (text.slice(0, 8).toLowerCase() !== "https://") return null;
  const host = text.slice(8).split(/[/?#]/, 1)[0] ?? "";
  if (!/^[A-Za-z0-9.-]+$/.test(host)) return null;
  return hostAllowed(host.toLowerCase(), patterns) ? text : null;
}

/** A project as stored; the page reads and changes only the fields it shows and keeps every other one as it is. */
export type ProjectDoc = Record<string, unknown> & { revision: number };

/** What the page shows of a project. */
export type PageState = {
  name: string; price: string; features: string; audience: string; notes: string; source: string;
  sku: string; platform: Platform; productUrl: string; affiliateLink: string; shopName: string; commission: string;
  media: MediaItem[]; scripts: Array<{ text: string; use: boolean }>;
  voiceId: string; speed: number; template: string; background: string | null; focus: Focus;
  music: string | null; volumePercent: number; mastering: string;
  /** "Làm sạch hình" (#1110): off, cover or crop. */
  cleanMode: string;
  /** #1113: "Tự giảm nhạc khi có giọng đọc", "Tiếng gốc của clip" (0–30 %), Bản tin's colours and the CTA label. */
  ducking: boolean; clipSound: number; panelColor: string; accentColor: string;
  cta: { enabled: boolean; text: string; position: CtaPosition };
  /** "Hiệu ứng phụ đề" (#1141), `subtitle_options` as stored. */
  subtitles: SubtitleOptions;
  /** #1168, in `look_options`: "Hiển thị giá" and Toàn màn hình's "Vùng an toàn 9:16". */
  priceDisplay: PriceDisplay; safeArea: boolean;
};

const BOOKKEEPING = new Set(["schema_version", "id", "revision", "created_at", "updated_at", "updated_by", "renders"]);

const text = (value: unknown): string => (typeof value === "string" ? value : "");
const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);
const record = (value: unknown): Record<string, unknown> => (value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {});

/** A photo or clip path as the project compares them (Windows paths ignore case). */
export function pathKey(path: string): string {
  return path.replace(EDGE_SPACE, "").toLowerCase();
}

/** Whether two folder paths name the same project (Windows paths ignore case; the host may list a resolved spelling). */
export function sameDir(a: string | null | undefined, b: string | null | undefined): boolean {
  return Boolean(a && b) && pathKey(String(a)).replace(/[\\/]+$/, "") === pathKey(String(b)).replace(/[\\/]+$/, "");
}

/** JSON with object keys sorted, to compare two values whatever order their keys were written in. */
export function stableJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(",")}]`;
  if (value && typeof value === "object") {
    return `{${Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${stableJson((value as Record<string, unknown>)[key])}`).join(",")}}`;
  }
  return JSON.stringify(value ?? null);
}

/** Whether two projects differ in anything but the bookkeeping and the host's render history. */
export function sameContent(a: Record<string, unknown>, b: Record<string, unknown>): boolean {
  const keys = new Set([...Object.keys(a), ...Object.keys(b)].filter((key) => !BOOKKEEPING.has(key)));
  return [...keys].every((key) => stableJson(a[key]) === stableJson(b[key]));
}

/**
 * The page over `base` (the project as last saved or read): the page's fields replace the project's, every other field
 * is kept. A link off the allowlist keeps the saved one and is named in `invalid`. A photo or clip the project already
 * has keeps its id, origin, page and match check; a new one gets the origin it was added with (`origins`, by path).
 */
export function pageToProject(base: ProjectDoc | null, page: PageState, origins: ReadonlyMap<string, string>): {
  project: Record<string, unknown>; invalid: string[];
} {
  const invalid: string[] = [];
  const link = (value: string, patterns: readonly string[], key: string, message: string): string => {
    const found = allowedUrl(value, patterns);
    if (found !== null) return found;
    invalid.push(message);
    return text(base?.[key]);
  };
  const known = new Map(list(base?.footage_items).map(record).filter((item) => typeof item.path === "string")
    .map((item) => [pathKey(item.path as string), item]));
  const footage = page.media.map((item) => {
    const previous = known.get(pathKey(item.path));
    return {
      ...(previous ?? { origin: origins.get(pathKey(item.path)) ?? "local" }), path: item.path, use: item.video, clean: item.clean === true,
      sfx: typeof item.sfx === "number" ? item.sfx : null,
    };
  });
  return {
    invalid,
    project: {
      ...(base ?? {}),
      name: page.name, price: page.price, features: parseFeatures(page.features), target_audience: page.audience, extra_notes: page.notes,
      source_text: page.source, sku_id: page.sku, source_platform: page.platform,
      product_url: link(page.productUrl, PRODUCT_LINK_HOSTS, "product_url",
        "Link sản phẩm chưa lưu: cần link https của Shopee, TikTok Shop, 1688, Taobao hoặc Tmall."),
      affiliate_link: link(page.affiliateLink, AFFILIATE_LINK_HOSTS, "affiliate_link",
        "Link affiliate chưa lưu: cần link https của Shopee (shopee.vn, s.shopee.vn, shope.ee, shp.ee…) hoặc TikTok Shop."),
      shop_name: page.shopName, commission_rate: page.commission,
      footage_items: footage, scripts: page.scripts.map((script) => ({ text: script.text, use: script.use })),
      voice_id: page.voiceId, speed: page.speed, template: page.template, background: page.background,
      background_focus: { x: page.focus.x, y: page.focus.y }, music: page.music, music_volume: Math.round(page.volumePercent) / 100,
      mastering_level: page.mastering, clean_footage_mode: page.cleanMode,
      audio_options: { auto_ducking: page.ducking, clip_sfx_volume: Math.round(page.clipSound) / 100 },
      look_options: { panel_color: page.panelColor, accent_color: page.accentColor, price_display: page.priceDisplay, safe_area: page.safeArea },
      cta_options: { enabled: page.cta.enabled, text: page.cta.text, position: page.cta.position },
      subtitle_options: normalizeSubtitleOptions(page.subtitles),
    },
  };
}

/** The page's fields from a stored project. */
export function projectToPage(doc: Record<string, unknown>): PageState {
  const focus = record(doc.background_focus);
  const [audio, look, cta] = [record(doc.audio_options), record(doc.look_options), record(doc.cta_options)];
  const number = (value: unknown, fallback: number): number => (typeof value === "number" && Number.isFinite(value) ? value : fallback);
  const platform = PLATFORMS.find((item) => item.id === doc.source_platform)?.id ?? "manual";
  const speed = number(doc.speed, 1);
  return {
    name: text(doc.name), price: text(doc.price), features: formatFeatures(list(doc.features).filter((item): item is string => typeof item === "string")),
    audience: text(doc.target_audience), notes: text(doc.extra_notes), source: text(doc.source_text),
    sku: text(doc.sku_id), platform, productUrl: text(doc.product_url), affiliateLink: text(doc.affiliate_link), shopName: text(doc.shop_name),
    commission: text(doc.commission_rate),
    media: list(doc.footage_items).map(record).filter((item) => typeof item.path === "string" && item.path)
      .map((item) => ({
        path: item.path as string, video: item.use !== false, clean: item.clean === true,
        sfx: typeof item.sfx === "number" && Number.isFinite(item.sfx) ? Math.min(0.3, Math.max(0, item.sfx)) : null,
      })),
    scripts: list(doc.scripts).map(record).map((item) => ({ text: text(item.text), use: item.use !== false })),
    voiceId: text(doc.voice_id), speed: SPEEDS.reduce((best, item) => (Math.abs(item - speed) < Math.abs(best - speed) ? item : best), 1),
    template: text(doc.template) || "ban-tin", background: typeof doc.background === "string" && /^[0-9a-f]{64}$/.test(doc.background) ? doc.background : null,
    focus: { x: number(focus.x, 0.5), y: number(focus.y, 0.5) },
    music: typeof doc.music === "string" && doc.music ? doc.music : null, volumePercent: Math.round(number(doc.music_volume, 0.15) * 100),
    mastering: text(doc.mastering_level) || "off",
    cleanMode: ["cover", "crop"].includes(text(doc.clean_footage_mode)) ? text(doc.clean_footage_mode) : "off",
    ducking: audio.auto_ducking === true,
    clipSound: Math.round(Math.min(0.3, Math.max(0, number(audio.clip_sfx_volume, 0))) * 100),
    panelColor: hexColour(look.panel_color) ?? DEFAULT_PANEL, accentColor: hexColour(look.accent_color) ?? DEFAULT_ACCENT,
    cta: { enabled: cta.enabled === true, text: text(cta.text), position: isCtaPosition(cta.position) ? cta.position : "bottom" },
    subtitles: normalizeSubtitleOptions(doc.subtitle_options),
    // absent in a project from before #1168: from the start and off, as it rendered then
    priceDisplay: look.price_display === "ending" || look.price_display === "hidden" ? look.price_display : "always",
    safeArea: look.safe_area === true,
  };
}

/** Whether the page holds enough to keep as a project: a name, SKU, link, description, photo/clip or script. */
export function meaningful(page: PageState): boolean {
  return [page.name, page.sku, page.source, page.productUrl, page.affiliateLink].some((value) => value.trim())
    || page.media.length > 0 || page.scripts.some((script) => script.text.trim());
}

/**
 * A save that found the project changed elsewhere: the fields this page changed since it last synced (`local` against
 * `synced`) win, every other field takes the newer stored value (`server`).
 */
export function mergeConflict(server: ProjectDoc, synced: Record<string, unknown>, local: Record<string, unknown>): Record<string, unknown> {
  const merged: Record<string, unknown> = { ...server };
  for (const key of Object.keys(local)) {
    if (BOOKKEEPING.has(key)) continue;
    if (stableJson(local[key]) !== stableJson(synced[key])) merged[key] = local[key];
  }
  return merged;
}

export function parseProject(value: unknown): { dir: string; project: ProjectDoc } | null {
  const reply = record(value);
  const project = record(reply.project);
  if (typeof reply.dir !== "string" || !reply.dir || typeof project.revision !== "number") return null;
  return { dir: reply.dir, project: project as ProjectDoc };
}

export type ProjectSummary = { dir: string; name: string; sku: string; updatedAt: number; footage: number; renders: number };

export function parseProjectList(value: unknown): ProjectSummary[] {
  return list(value).map(record).filter((item) => typeof item.dir === "string" && item.dir).map((item) => ({
    dir: item.dir as string, name: text(item.name), sku: text(item.sku_id),
    updatedAt: typeof item.updated_at === "number" ? item.updated_at : 0,
    footage: typeof item.footage === "number" ? item.footage : 0, renders: typeof item.renders === "number" ? item.renders : 0,
  }));
}

/** "Nồi chiên 5L [NC5L]" in the project list; a project with no name yet says so. */
export function projectLabel(item: { name: string; sku: string }): string {
  return `${item.name.trim() || "Chưa đặt tên"}${item.sku.trim() ? ` [${item.sku.trim()}]` : ""}`;
}

/** "14:05" of a time in milliseconds, for "Đã lưu lúc …". */
export function savedAt(ms: number): string {
  const when = new Date(ms);
  return `${String(when.getHours()).padStart(2, "0")}:${String(when.getMinutes()).padStart(2, "0")}`;
}

export type SyncState = { kind: "none" | "saving" | "saved" | "error" | "warn"; text: string };

/**
 * Keeps the open project in step with the page: a change is saved {@link SAVE_DELAY_MS} after the last edit (one save at
 * a time, compare-and-swap on the revision); a project changed elsewhere is merged ({@link mergeConflict}) and shown,
 * then saved again. Nothing is created until the page holds something worth keeping ({@link meaningful}).
 */
export function createProjectSync(options: {
  invoke: Invoke;
  read(): PageState;
  /** Show a project's fields (after opening it, or after merging a change made elsewhere). */
  apply(page: PageState): void;
  /** Where a new project goes (the folder that gets "DubFlow Output"); null for the default. */
  root(): string | null;
  state(state: SyncState): void;
  /** The open project changed (opened, created or closed). */
  opened(dir: string): void;
  /** Origins of photos and clips added since the last save, by lower-case path. */
  origins: Map<string, string>;
  storage?: Pick<Storage, "getItem" | "setItem" | "removeItem"> | null;
  timers?: { set(handler: () => void, ms: number): number; clear(id: number): void };
  now?(): number;
}) {
  const timers = options.timers ?? { set: (handler, ms) => window.setTimeout(handler, ms), clear: (id) => window.clearTimeout(id) };
  const storage = options.storage === undefined ? safeStorage() : options.storage;
  const now = options.now ?? Date.now;
  let dir = "";
  let synced: ProjectDoc | null = null;
  let timer = 0;
  let saving: Promise<void> | null = null;
  let again = false;

  function remember(value: string): void {
    try {
      if (value) storage?.setItem(OPEN_PROJECT_KEY, value);
      else storage?.removeItem(OPEN_PROJECT_KEY);
    } catch {
      // Reopening the last project is a convenience only.
    }
  }

  function adopt(next: { dir: string; project: ProjectDoc }): void {
    dir = next.dir;
    synced = next.project;
    remember(dir);
    options.apply(projectToPage(next.project));
    options.origins.clear();
    options.state({ kind: "saved", text: `Đã mở dự án (lưu lần cuối lúc ${savedAt(Number(next.project.updated_at) || now())}).` });
    options.opened(dir);
  }

  async function saveOnce(): Promise<void> {
    const page = options.read();
    if (!dir) {
      if (!meaningful(page)) {
        options.state({ kind: "none", text: "Dự án được tạo và tự lưu khi bạn nhập tên, mã SKU, link, mô tả hoặc thêm ảnh/clip." });
        return;
      }
      const { project, invalid } = pageToProject(null, page, options.origins);
      options.state({ kind: "saving", text: "Đang tạo dự án…" });
      const made = parseProject(await options.invoke<unknown>("product_project_create", { root: options.root(), project }));
      if (!made) throw new Error("Không tạo được dự án");
      dir = made.dir;
      synced = made.project;
      options.origins.clear();
      remember(dir);
      options.opened(dir);
      options.state(invalid.length ? { kind: "warn", text: invalid.join(" ") }
        : { kind: "saved", text: `Đã tạo dự án và lưu lúc ${savedAt(now())}.` });
      return;
    }
    const base = synced as ProjectDoc;
    const { project, invalid } = pageToProject(base, page, options.origins);
    if (sameContent(project, base)) {
      if (invalid.length) options.state({ kind: "warn", text: invalid.join(" ") });
      return;
    }
    options.state({ kind: "saving", text: "Đang lưu…" });
    const reply = record(await options.invoke<unknown>("product_project_save", { dir, project, baseRevision: base.revision }));
    if (reply.saved === true && typeof reply.revision === "number") {
      synced = { ...project, revision: reply.revision } as ProjectDoc;
      options.origins.clear();
      options.state(invalid.length ? { kind: "warn", text: invalid.join(" ") } : { kind: "saved", text: `Đã lưu lúc ${savedAt(now())}.` });
      return;
    }
    const server = record(reply.project);
    if (typeof server.revision !== "number") throw new Error("Không đọc được dự án sau khi lưu");
    // Changed elsewhere (an MCP client): keep this page's changes over the newer project, show it, save again.
    const merged = mergeConflict(server as ProjectDoc, base, project);
    synced = server as ProjectDoc;
    options.apply(projectToPage(merged));
    options.state({ kind: "warn", text: "Dự án vừa được sửa ở nơi khác (ví dụ trợ lý AI qua MCP); đã gộp với thay đổi của bạn." });
    again = true;
  }

  /** Saves now (after any save in flight); resolves once the page is saved or the save failed (shown in the state). */
  function flush(): Promise<void> {
    if (timer) {
      timers.clear(timer);
      timer = 0;
    }
    if (saving) {
      again = true;
      return saving;
    }
    saving = (async () => {
      let rounds = 0;
      do {
        again = false;
        try {
          await saveOnce();
        } catch (error) {
          options.state({ kind: "error", text: `Chưa lưu được dự án: ${String(error).slice(0, 200)}` });
          again = false;
        }
      } while (again && ++rounds < 5);
    })().finally(() => { saving = null; });
    return saving;
  }

  return {
    dir: () => dir,
    project: () => synced,
    /** The page changed: save shortly. */
    changed(): void {
      if (timer) timers.clear(timer);
      timer = timers.set(() => { timer = 0; void flush(); }, SAVE_DELAY_MS);
    },
    flush,
    /** Open a project folder (the page's pending changes are saved first). */
    async open(target: string): Promise<boolean> {
      await flush();
      try {
        const found = parseProject(await options.invoke<unknown>("product_project_read", { dir: target }));
        if (!found) throw new Error("product.json không hợp lệ");
        adopt(found);
        return true;
      } catch (error) {
        options.state({ kind: "error", text: `Không mở được dự án: ${String(error).slice(0, 200)}` });
        return false;
      }
    },
    /** A project the host just made (from an earlier run). */
    adopt,
    /**
     * The open project as the host just wrote it (reference photos, a match confirmation: fields the page does not
     * edit): the page's next save is based on it. Nothing on the page changes.
     */
    took(project: ProjectDoc): void {
      if (dir) synced = project;
    },
    /** Back on the page: a project changed elsewhere meanwhile is shown (merged with any change not yet saved). */
    async refresh(message = "Đã cập nhật thay đổi được lưu ở nơi khác (ví dụ trợ lý AI qua MCP)."): Promise<void> {
      if (!dir || saving || timer || !synced) return;
      try {
        const found = parseProject(await options.invoke<unknown>("product_project_read", { dir }));
        if (!found || found.project.revision === synced.revision || !sameDir(found.dir, dir)) return;
        const { project } = pageToProject(synced, options.read(), options.origins);
        if (sameContent(project, synced)) {
          adopt(found);
          options.state({ kind: "saved", text: message });
        } else {
          await flush();
        }
      } catch {
        // The next save reports a project that cannot be read.
      }
    },
    /** Stop following the open project (saved first); the next meaningful change starts a new one. */
    async close(): Promise<void> {
      await flush();
      dir = "";
      synced = null;
      remember("");
      options.origins.clear();
      options.opened("");
      options.state({ kind: "none", text: "Dự án được tạo và tự lưu khi bạn nhập tên, mã SKU, link, mô tả hoặc thêm ảnh/clip." });
    },
    /** The project open when the app was last closed, if any. */
    remembered(): string {
      try {
        return storage?.getItem(OPEN_PROJECT_KEY) ?? "";
      } catch {
        return "";
      }
    },
    forget(): void {
      remember("");
    },
  };
}

function safeStorage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}
